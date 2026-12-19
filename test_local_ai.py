"""Offline regression checks: no server, model downloads or external commands."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from local_ai_tools import WorkspaceTools
from local_ai_runtime import Runtime, Route, ChatResult, classify_task, RoutingError, _base_url
from local_ai_agent import Agent
from types import SimpleNamespace
from local_web_tools import PublicWebTools
from github_tools import github_read
from local_ai_tools import ToolError


class ToolTests(unittest.TestCase):
    def test_github_read_rejects_untrusted_arguments(self):
        for owner, repo, view in [('bad/owner', 'repo', 'repository'), ('owner', '../repo', 'issues'),
                                   ('owner', 'repo', 'delete')]:
            with self.assertRaises(ToolError):
                github_read(owner, repo, view)
        with patch('github_tools.shutil.which', return_value='gh'), \
             patch('github_tools.subprocess.run', return_value=SimpleNamespace(returncode=0, stdout='{}')) as run:
            self.assertIn('untrusted', github_read('owner', 'repo', 'issues'))
            self.assertEqual(run.call_args.args[0][-1], 'repos/owner/repo/issues?state=open&per_page=20')

    def test_research_uses_bounded_sources_and_reports_failure(self):
        with tempfile.TemporaryDirectory(prefix='gwen-research-') as folder:
            web = PublicWebTools(Path(folder))
            with patch.object(web, 'search', return_value='1. Example\n   https://example.com/a'), \
                 patch.object(web, 'read_page', return_value='Source: https://example.com/a\nEvidence') as read:
                result = web.deep_research('a topic')
                self.assertIn('https://example.com/a', result)
                self.assertEqual(read.call_count, 1)
            with patch.object(web, 'search', return_value='No results'):
                self.assertIn('No readable sources', web.deep_research('a topic'))

    def test_permissions_and_calculator(self):
        with tempfile.TemporaryDirectory(prefix='local-ai-test-') as folder:
            root = Path(folder)
            tools = WorkspaceTools(root)
            self.assertEqual(tools.dispatch('calculate', {'expression':'17*23+41'}), '432')
            for expr in ['__import__("os")', '2**1000', '2/0', '1+']:
                self.assertTrue(tools.dispatch('calculate', {'expression':expr}).startswith('Tool error:'))
            self.assertIn('Wrote', tools.dispatch('write_file', {'path':'probe.txt','content':'ready\n'}))
            self.assertEqual((root/'probe.txt').read_bytes(), b'ready\n')
            self.assertIn('ready', tools.dispatch('read_file', {'path':'probe.txt'}))
            info = json.loads(tools.dispatch('file_info', {'path':'probe.txt'}))
            self.assertEqual(info['size_bytes'], 6)
            self.assertTrue(info['ends_with_newline'])
            for path in ['../outside.txt', 'C:/outside.txt', '.env', 'probe.txt:stream', 'NUL.txt']:
                self.assertTrue(tools.dispatch('write_file', {'path':path,'content':'no'}).startswith('Tool error:'))
            self.assertTrue(tools.dispatch('write_file', {'path':'probe.txt','content':'no'}).startswith('Tool error:'))
            self.assertTrue(tools.dispatch('run_project_check', {'check':'python_unittest'}).startswith('Tool error:'))
            self.assertEqual((root/'probe.txt').read_bytes(), b'ready\n')
            reader = WorkspaceTools(root, allow_write=False)
            self.assertIn('ready', reader.dispatch('read_file', {'path':'probe.txt'}))
            self.assertTrue(reader.dispatch('write_file', {'path':'extra.txt','content':'no'}).startswith('Tool error:'))
            editor = WorkspaceTools(root, allow_overwrite=True)
            self.assertIn('Edited', editor.dispatch('edit_file', {'path':'probe.txt','old_text':'ready','new_text':'verified'}))
            self.assertEqual((root/'probe.txt').read_bytes(), b'verified\n')
            (root/'probe.txt').write_bytes(b'verified')
            self.assertIn('Added LF', editor.dispatch('ensure_final_newline', {'path':'probe.txt','style':'LF'}))
            self.assertEqual((root/'probe.txt').read_bytes(), b'verified\n')

    def test_local_routes(self):
        self.assertEqual(classify_task('Fix a Python bug'), 'coding')
        self.assertEqual(classify_task('Compare two approaches'), 'reasoning')
        self.assertEqual(classify_task('Hi'), 'fast')
        self.assertEqual(classify_task('Look at this', image='img.png'), 'vision')
        self.assertEqual(classify_task('Write a file', tools=True), 'agent')
        self.assertEqual(_base_url('http://127.0.0.1:11437', False), 'http://127.0.0.1:11437')
        with self.assertRaises(RoutingError):
            _base_url('https://example.com', False)

    def test_swarm_phase_permissions(self):
        class FakeRuntime:
            timeout=10
            route_obj=Route('fake','ollama',4096,100,200,'mock')
            def route(self,*a,**kw): return [self.route_obj]
            def chat(self,route,messages,**kw):
                role = messages[0]['content'].split('CURRENT ROLE: ')[-1].split('.')[0]
                names={s['function']['name'] for s in (kw.get('tools') or [])}
                last=messages[-1]['role']
                def reply(content='',calls=None):
                    return ChatResult({'role':'assistant','content':content,'tool_calls':calls or []},{},route,'stop')
                def call(name,args): return reply(calls=[{'id':'1','function':{'name':name,'arguments':args}}])
                if role=='PLANNER':
                    assert not names
                    return reply('Create and verify the file.')
                if role=='RESEARCHER':
                    assert 'write_file' not in names
                    return reply('No existing file is needed.')
                if role=='WORKER':
                    assert 'write_file' in names
                    if last=='user': return call('write_file',{'path':'mock.txt','content':'verified\n'})
                    return reply('Created the file.')
                if role=='REVIEWER':
                    assert 'write_file' not in names and 'read_file' in names
                    if last=='user': return call('read_file',{'path':'mock.txt'})
                    assert 'verified' in messages[-1]['content']
                    return reply('VERDICT: PASS\nVerified.')
                if role=='TESTER':
                    assert 'write_file' not in names and 'read_file' in names
                    if last=='user': return call('read_file',{'path':'mock.txt'})
                    assert 'verified' in messages[-1]['content']
                    return reply('The file contains verified.')
                raise AssertionError(role)
        with tempfile.TemporaryDirectory(prefix='local-ai-swarm-') as folder:
            args=SimpleNamespace(agent=True,workspace=Path(folder),overwrite=False,allow_commands=False,think=False,task='auto',image=None,context=4096,force=False,model=None,no_benchmark=True,max_rounds=3,max_tools=8,time_budget=30,route_only=False,swarm=True,max_tokens=256,temperature=0.0,no_log=True)
            agent=Agent(FakeRuntime(),args)
            self.assertEqual(agent.run('Create mock.txt'), 'Verified.')
            self.assertEqual((Path(folder)/'mock.txt').read_bytes(), b'verified\n')
            self.assertEqual(agent.tool_count,3)

if __name__=='__main__':
    unittest.main(verbosity=2)
