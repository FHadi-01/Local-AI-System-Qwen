"""Repeated, request-local Ollama tuning comparison. Does not change defaults."""
import json
import argparse
import statistics
import subprocess
import time
import urllib.request
import msvcrt
from datetime import datetime, timezone
from pathlib import Path
from local_ai_benchmark import CASES, SYSTEM, BENCH_TOOL, TOOL_PROMPT, TOOL_RESULT, _check_json, _check_tool

BASE = 'http://127.0.0.1:11438'
OUT = Path(__file__).parent / 'outputs' / ('performance-compare-' + datetime.now().strftime('%Y%m%d-%H%M%S') + '.json')
PROFILES = {'baseline': {}, 'batch128': {'num_batch': 128}, 'batch1024': {'num_batch': 1024}, 'threads4': {'num_thread': 4}}
MODELS = ['qwen3.5:4b', 'local-qwen3.5-9b:latest']
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--confirm', action='store_true', help='Compare baseline and batch1024 after a full 256-token warmup')
parser.add_argument('--stable', action='store_true', help='Warm each runner for at least 20 seconds and record continuous GPU telemetry')
parser.add_argument('--baseline-only', action='store_true')
parser.add_argument('--tag', default='')
parser.add_argument('--context', type=int, default=4096)
parser.add_argument('--port', type=int, default=11438)
parser.add_argument('--model', action='append')
args = parser.parse_args()
BASE = f'http://127.0.0.1:{args.port}'
if args.model:
    MODELS = args.model
# Windows releases this lock on process exit, including interruption.
OUT.parent.mkdir(exist_ok=True)
lock_file = open(Path(__file__).parent / 'outputs' / 'performance-compare.lock', 'a+b')
lock_file.seek(0)
lock_file.write(b'0')
lock_file.flush()
lock_file.seek(0)
try:
    msvcrt.locking(lock_file.fileno(), msvcrt.LK_NBLCK, 1)
except OSError:
    raise SystemExit('Another performance comparison is running; wait for it to finish.')
if args.confirm:
    PROFILES = {key: PROFILES[key] for key in ('baseline', 'batch1024')}
if args.baseline_only:
    PROFILES = {'baseline': {}}
SPEED = 'Write a detailed technical explanation of how a hash table handles collisions, resizing, and lookup. Include examples. Continue for at least 800 words.'
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

def api(path, body=None):
    req = urllib.request.Request(BASE + path, data=json.dumps(body).encode() if body is not None else None, headers={'Content-Type': 'application/json'})
    with opener.open(req, timeout=180) as response:
        result = json.load(response)
    if 'error' in result:
        raise RuntimeError(result['error'])
    return result

def gpu():
    result = subprocess.run(['nvidia-smi', '--query-gpu=temperature.gpu,memory.used,power.draw,clocks.sm,clocks.mem,utilization.gpu', '--format=csv,noheader,nounits'], capture_output=True, text=True, timeout=5)
    return result.stdout.strip()

def request(model, profile, messages, budget=320, tools=None):
    options = dict(num_ctx=args.context, temperature=0, seed=42, num_predict=budget, **PROFILES[profile])
    body = dict(model=model, messages=messages, stream=False, think=False, keep_alive='10m', options=options)
    if tools:
        body['tools'] = tools
    started = time.perf_counter()
    started_epoch = time.time()
    raw = api('/api/chat', body)
    stats = {key: raw.get(key) for key in ['eval_count', 'eval_duration', 'prompt_eval_count', 'prompt_eval_duration', 'load_duration', 'total_duration', 'done_reason']}
    stats.update(started_epoch=started_epoch, ended_epoch=time.time(), wall_seconds=time.perf_counter()-started, tokens_per_second=raw['eval_count'] / (raw['eval_duration']/1e9))
    return raw['message'], stats

def messages(prompt):
    return [{'role': 'system', 'content': SYSTEM}, {'role': 'user', 'content': prompt}]

def save():
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(json.dumps(report, indent=2), encoding='utf-8')

report = dict(created_at=datetime.now(timezone.utc).isoformat(), endpoint=BASE, version=api('/api/version'), profiles=PROFILES,
              conditions=dict(context=args.context, temperature=0, seed=42, thinking=False, quality_budget=320, speed_budget=256,
                              repetitions=3, confirmation=args.confirm, warmup_tokens=256 if args.confirm else 16, speed_prompt=SPEED, gpu_columns='temperature C,memory MiB,power W,SM MHz,memory MHz,utilization percent',
                              power_plan=subprocess.run(['powercfg', '/getactivescheme'],capture_output=True,text=True).stdout.strip()), runs=[])
print('REPORT ' + str(OUT), flush=True)
report['conditions'].update(tag=args.tag, stable_warmup_seconds=20 if args.stable else None)
telemetry = None
telemetry_file = None
if args.stable:
    telemetry_file = open(OUT.with_suffix('.gpu.csv'), 'w', encoding='utf-8')
    telemetry = subprocess.Popen(['nvidia-smi', '--query-gpu=timestamp,pstate,temperature.gpu,power.draw,enforced.power.limit,clocks.sm,clocks.mem,utilization.gpu,clocks_event_reasons.active,clocks_event_reasons.sw_power_cap,clocks_event_reasons.sw_thermal_slowdown,clocks_event_reasons.hw_power_brake_slowdown', '--format=csv,nounits', '-lms', '200'], stdout=telemetry_file, stderr=subprocess.STDOUT, creationflags=subprocess.CREATE_NO_WINDOW)
    report['telemetry_file'] = str(OUT.with_suffix('.gpu.csv'))
try:
    for model in MODELS:
        for repeat, order in enumerate([['baseline','batch128','threads4','batch1024'], ['batch1024','threads4','batch128','baseline'], ['threads4','baseline','batch1024','batch128']], 1):
            for profile in order:
                if profile not in PROFILES:
                    continue
                for loaded in api('/api/ps')['models']:
                    api('/api/generate', dict(model=loaded['name'], keep_alive=0))
                time.sleep(2)
                # Identical warmup, fresh runner and cache for every profile/repetition.
                request(model, profile, [{'role':'user','content': SPEED}] if args.confirm else messages('Say ready.'), 256 if args.confirm else 16)
                if args.stable:
                    warm_started = time.monotonic()
                    while time.monotonic() - warm_started < 20:
                        request(model, profile, [{'role':'user','content': SPEED}], 256)
                        snapshot = gpu()
                        if float(snapshot.split(',')[0]) >= 82:
                            raise RuntimeError('Stopped at conservative 82 C GPU temperature guard')
                row = dict(model=model, profile=profile, repeat=repeat, before_gpu=gpu(), residency=api('/api/ps'), quality=[])
                report['runs'].append(row)
                _, row['speed'] = request(model, profile, [{'role':'user','content':SPEED}], 256)
                for case in CASES:
                    msg, stats = request(model, profile, messages(case['prompt']))
                    passed, detail = _check_json(msg.get('content'), case['expected'])
                    row['quality'].append(dict(id=case['id'], passed=passed and not msg.get('tool_calls'), detail=detail, response=msg.get('content'), stats=stats))
                history = messages(TOOL_PROMPT)
                msg, stats = request(model, profile, history, tools=[BENCH_TOOL])
                passed, detail, call = _check_tool(msg)
                row['quality'].append(dict(id='tool_call', passed=passed, detail=detail, stats=stats))
                if passed:
                    history += [msg, {'role':'tool','tool_name':'lookup_inventory','content':json.dumps(TOOL_RESULT)}]
                    msg, stats = request(model, profile, history, tools=[BENCH_TOOL])
                    passed, detail = _check_json(msg.get('content'), TOOL_RESULT)
                    row['quality'].append(dict(id='tool_result', passed=passed and not msg.get('tool_calls'), detail=detail, response=msg.get('content'), stats=stats))
                else:
                    row['quality'].append(dict(id='tool_result',passed=False,detail='Skipped: invalid call'))
                row['after_gpu'] = gpu()
                row['passed'] = sum(bool(q['passed']) for q in row['quality'])
                save()
                print(f"{model} {profile} repeat={repeat} speed={row['speed']['tokens_per_second']:.2f} tokens={row['speed']['eval_count']} quality={row['passed']}/7 GPU={row['after_gpu']}", flush=True)
    report['summary'] = []
    for model in MODELS:
        for profile in PROFILES:
            rows = [r for r in report['runs'] if r['model']==model and r['profile']==profile]
            rates = [r['speed']['tokens_per_second'] for r in rows]
            report['summary'].append(dict(model=model,profile=profile,median_tps=statistics.median(rates),min_tps=min(rates),max_tps=max(rates),passed=sum(r['passed'] for r in rows),total=21))
    report['status']='complete'
except Exception as exc:
    report['status']='error'
    report['error']=str(exc)
    raise
finally:
    if telemetry is not None:
        telemetry.terminate()
        telemetry.wait(timeout=10)
        telemetry_file.close()
    save()
