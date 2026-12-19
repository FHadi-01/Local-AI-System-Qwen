[CmdletBinding()]
param()

$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$python = Get-Command python -ErrorAction SilentlyContinue
if (-not $python) { throw 'Python 3.12 is required. Install Python 3.12 and ensure python.exe is on PATH.' }
$version = & $python.Source -c 'import sys; sys.stdout.write(str(sys.version_info[0])+chr(46)+str(sys.version_info[1]))'
if ($LASTEXITCODE -ne 0) { throw 'Could not read the Python version. Check the Python installation and rerun.' }
if ($version -ne '3.12') { throw "Open WebUI setup expects Python 3.12; found $version. Install Python 3.12 and rerun." }

$webVenv = Join-Path $root 'webui\.venv'
$mcpVenv = Join-Path $root 'mcp\.venv'
if (-not (Test-Path (Join-Path $webVenv 'Scripts\python.exe'))) {
    & $python.Source -m venv $webVenv
    if ($LASTEXITCODE -ne 0) { throw 'Could not create the Open WebUI virtual environment.' }
}
if (-not (Test-Path (Join-Path $mcpVenv 'Scripts\python.exe'))) {
    & $python.Source -m venv $mcpVenv
    if ($LASTEXITCODE -ne 0) { throw 'Could not create the MCP virtual environment.' }
}

$webPython = Join-Path $webVenv 'Scripts\python.exe'
$mcpPython = Join-Path $mcpVenv 'Scripts\python.exe'
& $webPython -m pip install --upgrade pip open-webui psutil
if ($LASTEXITCODE -ne 0) { throw 'Open WebUI installation failed. Check your internet connection and rerun this script.' }
& $mcpPython -m pip install --upgrade pip 'mcp>=1.26,<2'
if ($LASTEXITCODE -ne 0) { throw 'MCP SDK installation failed. Check your internet connection and rerun this script.' }
$hudInstaller = Join-Path $root 'webui\install_token_speed_hud.py'
& $webPython $hudInstaller
if ($LASTEXITCODE -ne 0) { throw 'Could not install the token speed HUD into Open WebUI.' }
Write-Host 'Project G.W.E.N setup complete. Run start_webui.ps1 to launch the WebUI and MCP server.'

