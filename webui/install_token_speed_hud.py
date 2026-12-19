from pathlib import Path
import sys
import re

root = Path(__file__).resolve().parent.parent
source = root / 'webui' / 'token_speed_hud.js'
monitor_source = root / 'webui' / 'system_monitor.html'
monitor_js_source = root / 'webui' / 'system_monitor.js'
controls_source = root / 'webui' / 'model_controls.js'
package = root / 'webui' / '.venv' / 'Lib' / 'site-packages' / 'open_webui'
index = package / 'frontend' / 'index.html'
static = package / 'static'
if not source.is_file() or not monitor_source.is_file() or not monitor_js_source.is_file() or not controls_source.is_file() or not index.is_file() or not static.is_dir():
    print('Open WebUI is not installed yet; HUD injection skipped.', file=sys.stderr)
    raise SystemExit(1)
marker = '<!-- LOCAL_AI_TOKEN_SPEED_HUD -->'
tag = '<script defer src="/static/local-ai-token-speed-hud.js?v=25"></script>'
target = static / 'local-ai-token-speed-hud.js'
target.write_text(source.read_text(encoding='utf-8-sig'), encoding='utf-8')
(static / 'local-ai-system-monitor.html').write_text(monitor_source.read_text(encoding='utf-8-sig'), encoding='utf-8')
(static / 'local-ai-system-monitor.js').write_text(monitor_js_source.read_text(encoding='utf-8-sig'), encoding='utf-8')
(static / 'local-ai-model-controls.js').write_text(controls_source.read_text(encoding='utf-8-sig'), encoding='utf-8')
html = index.read_text(encoding='utf-8-sig')
if marker not in html:
    if '</head>' not in html.lower():
        raise SystemExit('Could not find </head> in the installed Open WebUI page.')
    pos = html.lower().rfind('</head>')
    html = html[:pos] + f'\t\t{marker}\n\t\t{tag}\n\t' + html[pos:]
else:
    html, count = re.subn(r'<script defer src="/static/local-ai-token-speed-hud\.js\?v=\d+"></script>', tag, html)
    if count == 0:
        raise SystemExit('HUD marker exists, but the injected script tag could not be refreshed.')
control_tag = '<script defer src="/static/local-ai-model-controls.js?v=1"></script>'
if 'local-ai-model-controls.js' not in html:
    html = html.replace('</head>', f'\t\t{control_tag}\n\t</head>')
index.write_text(html, encoding='utf-8')
print('Installed the compact chat control and system monitor page in Open WebUI.')
