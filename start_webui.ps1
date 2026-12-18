[CmdletBinding()]
param(
    [switch]$AllowWrite,
    [switch]$AllowOverwrite,
    [switch]$DisableWebTools,
    [switch]$DisableDownloads,
    [string]$Workspace = (Join-Path $PSScriptRoot 'work')
)

$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
if ($AllowOverwrite -and -not $AllowWrite) { throw '-AllowOverwrite requires -AllowWrite.' }
if ($DisableDownloads -and $DisableWebTools) { throw '-DisableDownloads requires web tools to be enabled.' }
$webPython = Join-Path $root 'webui\.venv\Scripts\python.exe'
$mcpPython = Join-Path $root 'mcp\.venv\Scripts\python.exe'
$webCli = Join-Path $root 'webui\.venv\Scripts\open-webui.exe'
if (-not (Test-Path $webCli) -or -not (Test-Path $mcpPython)) {
    throw 'Run .\setup_webui.ps1 once before starting the WebUI.'
}
& (Join-Path $PSScriptRoot 'webui\.venv\Scripts\python.exe') (Join-Path $PSScriptRoot 'webui\install_token_speed_hud.py')
if ($LASTEXITCODE -ne 0) { throw 'Could not install the token speed HUD into Open WebUI.' }

# Reuse the private Ollama server if it is already serving models. Starting a
# second server on its port fails and can leave an otherwise healthy WebUI down.
$ollamaReady = $false
try {
    $null = Invoke-WebRequest 'http://127.0.0.1:11438/api/tags' -UseBasicParsing -TimeoutSec 3
    $ollamaReady = $true
} catch {}
if (-not $ollamaReady) {
    & (Join-Path $root 'setup.ps1') -Backend Ollama -NoPull -Port 11438
    if ($LASTEXITCODE -ne 0) { throw 'Could not prepare the local Ollama server.' }
}

$data = Join-Path $env:LOCALAPPDATA 'LocalAIHarness\open-webui'
$logs = Join-Path $root 'outputs'
New-Item -ItemType Directory -Force -Path $data, $logs | Out-Null
$env:DATA_DIR = $data
$env:OLLAMA_BASE_URL = 'http://127.0.0.1:11438'
$secretPath = Join-Path $data 'webui_secret_key.txt'
if (-not (Test-Path -LiteralPath $secretPath)) {
    $random = [Security.Cryptography.RandomNumberGenerator]::Create()
    try {
        $bytes = [byte[]]::new(48)
        $random.GetBytes($bytes)
        [System.IO.File]::WriteAllText($secretPath, [Convert]::ToBase64String($bytes), [System.Text.UTF8Encoding]::new($false))
    } finally { $random.Dispose() }
}
$env:WEBUI_SECRET_KEY = (Get-Content -LiteralPath $secretPath -Raw).Trim()
$webOut = Join-Path $logs 'open-webui.out.log'
$webErr = Join-Path $logs 'open-webui.err.log'
$mcpOut = Join-Path $logs 'mcp-server.out.log'
$mcpErr = Join-Path $logs 'mcp-server.err.log'
$metricsOut = Join-Path $logs 'hardware-metrics.out.log'
$metricsErr = Join-Path $logs 'hardware-metrics.err.log'
$mcpPort = 8767

$web = Get-NetTCPConnection -LocalPort 3000 -State Listen -ErrorAction SilentlyContinue
if (-not $web) {
    Start-Process -FilePath $webCli -ArgumentList @('serve','--host','127.0.0.1','--port','3000') `
        -WorkingDirectory $root -WindowStyle Hidden -RedirectStandardOutput $webOut -RedirectStandardError $webErr | Out-Null
}
$mcp = Get-NetTCPConnection -LocalPort $mcpPort -State Listen -ErrorAction SilentlyContinue
if (-not $mcp) {
    # Keep any existing MCP endpoint untouched; expose the expanded server on
    # its own port so the old connection can remain configured in Open WebUI.
    $mcpArgs = @('"{0}"' -f (Join-Path $root 'local_ai_mcp.py'), '--workspace', '"{0}"' -f $Workspace, '--port', [string]$mcpPort)
    if ($AllowWrite) { $mcpArgs += '--allow-write' }
    if ($AllowOverwrite) { $mcpArgs += '--allow-overwrite' }
    if (-not $DisableWebTools) { $mcpArgs += '--allow-web'; if (-not $DisableDownloads) { $mcpArgs += '--allow-download' } }
    Start-Process -FilePath $mcpPython -ArgumentList $mcpArgs -WorkingDirectory $root -WindowStyle Hidden `
        -RedirectStandardOutput $mcpOut -RedirectStandardError $mcpErr | Out-Null
}
$metricsScript = Join-Path $root 'hardware_metrics.py'
$metrics = Get-NetTCPConnection -LocalPort 8766 -State Listen -ErrorAction SilentlyContinue
if ($metrics) {
    $metricsOwnerId = $metrics[0].OwningProcess
    $metricsOwner = Get-CimInstance Win32_Process -Filter "ProcessId=$metricsOwnerId" -ErrorAction SilentlyContinue
    if (-not $metricsOwner -or $metricsOwner.CommandLine -notlike "*$metricsScript*") {
        throw 'Port 8766 is occupied by a different process. The hardware sampler was left untouched.'
    }
    $historyVersion = 0
    try {
        $health = Invoke-RestMethod 'http://127.0.0.1:8766/health' -TimeoutSec 2
        $historyVersion = [int]$health.history_version
    } catch {}
    if ($historyVersion -ne 1) {
        Stop-Process -Id $metricsOwnerId -Force
        $stopDeadline = (Get-Date).AddSeconds(5)
        do {
            Start-Sleep -Milliseconds 200
            $metrics = Get-NetTCPConnection -LocalPort 8766 -State Listen -ErrorAction SilentlyContinue
        } until (-not $metrics -or (Get-Date) -ge $stopDeadline)
        if ($metrics) { throw 'The old hardware sampler did not release port 8766.' }
    }
}
if (-not $metrics) {
    Start-Process -FilePath $webPython -ArgumentList @('"{0}"' -f $metricsScript) `
        -WorkingDirectory $root -WindowStyle Hidden -RedirectStandardOutput $metricsOut -RedirectStandardError $metricsErr | Out-Null
}

$deadline = (Get-Date).AddSeconds(90)
do {
    Start-Sleep -Milliseconds 1000
    $uiReady = $false; $mcpReady = $false; $metricsReady = $false
    try { $null = Invoke-WebRequest 'http://127.0.0.1:3000' -UseBasicParsing -TimeoutSec 2; $uiReady = $true } catch {}
    try { $mcpReady = [bool](Get-NetTCPConnection -LocalPort $mcpPort -State Listen -ErrorAction SilentlyContinue) } catch {}
    try { $health = Invoke-RestMethod 'http://127.0.0.1:8766/health' -TimeoutSec 2; $metricsReady = ($health.history_version -eq 1) } catch {}
} until (($uiReady -and $mcpReady -and $metricsReady) -or (Get-Date) -ge $deadline)
if (-not $uiReady -or -not $mcpReady -or -not $metricsReady) { throw "Services did not start. Check logs under $logs." }
Write-Host 'Open WebUI: http://127.0.0.1:3000'
Write-Host "MCP tools:  http://127.0.0.1:$mcpPort/mcp"
if (-not $DisableWebTools) { Write-Host 'Web tools:  search_web, read_webpage' }
if (-not $DisableDownloads) { Write-Host 'Downloads:  workspace downloads/ (documents up to 25 MiB)' }
Write-Host 'Hardware:   http://127.0.0.1:8766/metrics'
Write-Host 'In Open WebUI, create your local account, then Settings > Admin Settings > Integrations > Tools > Add MCP; use the MCP URL above.'
Start-Process 'http://127.0.0.1:3000'


