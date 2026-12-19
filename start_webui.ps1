[CmdletBinding()]
param(
    [switch]$AllowWrite,
    [switch]$AllowOverwrite,
    [switch]$AllowCommands,
    [switch]$SelfRepair = $true,
    [switch]$StartFable,
    [switch]$DisableWebTools,
    [switch]$DisableDownloads,
    [string]$Workspace = (Join-Path $PSScriptRoot 'work')
)

$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
if ($SelfRepair) {
    if (-not $PSBoundParameters.ContainsKey('Workspace')) { $Workspace = $root }
    $AllowWrite = $true
    $AllowOverwrite = $true
    $AllowCommands = $true
}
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
$env:OPENAI_API_BASE_URL = 'http://127.0.0.1:8091/v1'
$env:OPENAI_API_KEY = 'none'
$env:WEBUI_NAME = 'Project G.W.E.N. 2.0'
# Open WebUI's built-in background reviewer saves durable memories. Users can
# inspect and delete entries in its settings; this does not train model weights.
$env:ENABLE_MEMORIES = 'true'
$env:ENABLE_MEMORY_SYSTEM_CONTEXT = 'true'
$env:ENABLE_MEMORY_BACKGROUND_REVIEW = 'true'
$env:MEMORIES_REVIEW_INTERVAL_TURNS = '10'
$env:ENABLE_CONTEXT_COMPACTION = 'true'
$env:CONTEXT_COMPACTION_TOKEN_THRESHOLD = '12000'
$env:CONTEXT_COMPACTION_TOKEN_CAP = '14000'
$env:CONTEXT_COMPACTION_RETENTION_PERCENTAGE = '25'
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
$fableModel = Join-Path $root 'models\qwen4-fable\Qwen4-35B-A3B-Fable-5-Coding-Distilled-GGUF-IQ2_XXS.gguf'
$fablePle = Join-Path $root 'models\qwen4-fable\engram\Qwen4-35B-A3B-engram-IQ4_NL.gguf_file'
$fableExpected = $StartFable -and (Test-Path $fableModel) -and (Test-Path $fablePle)
$fablePort = Get-NetTCPConnection -LocalPort 8091 -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1
if ($fableExpected -and $fablePort) {
    $fableContext = 0
    try { $fableContext = [int](Invoke-RestMethod 'http://127.0.0.1:8091/v1/models' -TimeoutSec 3).data[0].meta.n_ctx } catch {}
    $fableOwner = Get-CimInstance Win32_Process -Filter "ProcessId=$($fablePort.OwningProcess)" -ErrorAction SilentlyContinue
    if ($fableContext -lt 16384 -or $fableOwner.CommandLine -notmatch '(?:^|\s)-ngl\s+4(?:\s|$)') {
        if (-not $fableOwner -or $fableOwner.CommandLine -notlike "*$fableModel*") {
            throw 'Port 8091 is occupied by a server that does not use this project Fable model.'
        }
        Stop-Process -Id $fablePort.OwningProcess -Force
        $stopDeadline = (Get-Date).AddSeconds(10)
        do {
            Start-Sleep -Milliseconds 200
            $fablePort = Get-NetTCPConnection -LocalPort 8091 -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1
        } until (-not $fablePort -or (Get-Date) -ge $stopDeadline)
        if ($fablePort) { throw 'The previous Fable server did not release port 8091.' }
    }
}
if ($fableExpected -and -not $fablePort) {
    $fableScript = Join-Path $root 'start_qwen4_fable.ps1'
    Start-Process -FilePath 'pwsh.exe' -ArgumentList ('-NoProfile -File "{0}"' -f $fableScript) `
        -WorkingDirectory $root -WindowStyle Hidden -RedirectStandardOutput (Join-Path $logs 'qwen4-fable.out.log') -RedirectStandardError (Join-Path $logs 'qwen4-fable.err.log') | Out-Null
}
# Keep using the MCP endpoint already configured in Open WebUI. The previous
# 8767 split caused the launcher to wait for a second server that was not
# reachable, while the active tools server continued serving on 8765.
$mcpPort = 8765

$web = Get-NetTCPConnection -LocalPort 3000 -State Listen -ErrorAction SilentlyContinue
if (-not $web) {
    Start-Process -FilePath $webCli -ArgumentList @('serve','--host','127.0.0.1','--port','3000') `
        -WorkingDirectory $root -WindowStyle Hidden -RedirectStandardOutput $webOut -RedirectStandardError $webErr | Out-Null
}
$mcp = Get-NetTCPConnection -LocalPort $mcpPort -State Listen -ErrorAction SilentlyContinue
if ($mcp) {
    # A previously launched server keeps its original permissions. Never claim
    # that new workspace or write options took effect on an unrelated process.
    $ownerId = $mcp[0].OwningProcess
    $owner = Get-CimInstance Win32_Process -Filter "ProcessId=$ownerId" -ErrorAction SilentlyContinue
    $commandLine = if ($owner) { [string]$owner.CommandLine } else { '' }
    if ($commandLine -notlike '*local_ai_mcp.py*') {
        throw "Port $mcpPort is occupied by another process. It was left untouched."
    }
    if ($AllowWrite -or $AllowOverwrite -or $AllowCommands -or $PSBoundParameters.ContainsKey('Workspace') -or $DisableWebTools -or $DisableDownloads) {
        Stop-Process -Id $ownerId -Force
        $stopDeadline = (Get-Date).AddSeconds(10)
        do {
            Start-Sleep -Milliseconds 200
            $mcp = Get-NetTCPConnection -LocalPort $mcpPort -State Listen -ErrorAction SilentlyContinue
        } until (-not $mcp -or (Get-Date) -ge $stopDeadline)
        if ($mcp) { throw "The previous MCP server did not release port $mcpPort." }
        Write-Host 'Restarting the owned MCP server with the requested workspace tools.'
    } else {
        Write-Warning "Reusing the MCP server on port $mcpPort; its existing permissions may differ from launcher defaults."
    }
}
if (-not $mcp) {
    # Start the MCP endpoint on the port configured in Open WebUI.
    $mcpScript = Join-Path $root 'local_ai_mcp.py'
    $mcpArgs = @("`"$mcpScript`"", '--workspace', "`"$Workspace`"", '--port', [string]$mcpPort)
    if ($AllowWrite) { $mcpArgs += '--allow-write' }
    if ($AllowOverwrite) { $mcpArgs += '--allow-overwrite' }
    if ($AllowCommands) { $mcpArgs += '--allow-commands' }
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
$controlScript = Join-Path $root 'model_control.py'
$control = Get-NetTCPConnection -LocalPort 8768 -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1
if ($control) {
    $controlOwner = Get-CimInstance Win32_Process -Filter "ProcessId=$($control.OwningProcess)" -ErrorAction SilentlyContinue
    if (-not $controlOwner -or $controlOwner.CommandLine -notlike "*$controlScript*") { throw 'Port 8768 is occupied by another process.' }
}
if (-not $control) {
    Start-Process -FilePath $webPython -ArgumentList @("`"$controlScript`"") -WorkingDirectory $root -WindowStyle Hidden `
        -RedirectStandardOutput (Join-Path $logs 'model-control.out.log') -RedirectStandardError (Join-Path $logs 'model-control.err.log') | Out-Null
}

$deadline = (Get-Date).AddSeconds(180)
do {
    Start-Sleep -Milliseconds 1000
    $uiReady = $false; $mcpReady = $false; $metricsReady = $false; $controlReady = $false; $fableReady = -not $fableExpected
    try { $null = Invoke-WebRequest 'http://127.0.0.1:3000' -UseBasicParsing -TimeoutSec 2; $uiReady = $true } catch {}
    try { $mcpReady = [bool](Get-NetTCPConnection -LocalPort $mcpPort -State Listen -ErrorAction SilentlyContinue) } catch {}
    try { $health = Invoke-RestMethod 'http://127.0.0.1:8766/health' -TimeoutSec 2; $metricsReady = ($health.history_version -eq 1) } catch {}
    try { $health = Invoke-RestMethod 'http://127.0.0.1:8768/health' -TimeoutSec 2; $controlReady = ($health.version -eq 1) } catch {}
    if ($fableExpected) { try { $health = Invoke-RestMethod 'http://127.0.0.1:8091/health' -TimeoutSec 2; $fableReady = ($health.status -eq 'ok') } catch {} }
} until (($uiReady -and $mcpReady -and $metricsReady -and $controlReady -and $fableReady) -or (Get-Date) -ge $deadline)
if (-not $uiReady -or -not $mcpReady -or -not $metricsReady -or -not $controlReady -or -not $fableReady) { throw "Services did not start. Check logs under $logs." }
Write-Host 'Open WebUI: http://127.0.0.1:3000'
Write-Host "MCP tools:  http://127.0.0.1:$mcpPort/mcp"
if ($SelfRepair) { Write-Host "Self-repair workspace: $Workspace (file edits and predefined project checks enabled)" }
if (-not $DisableWebTools) { Write-Host 'Web tools:  search_web, read_webpage' }
if (-not $DisableDownloads) { Write-Host 'Downloads:  workspace downloads/ (documents up to 25 MiB)' }
Write-Host 'Hardware:   http://127.0.0.1:8766/metrics'
Write-Host 'Models:     Use the Models menu in G.W.E.N. to start, stop and view each model.'
Write-Host 'In Open WebUI, create your local account, then Settings > Admin Settings > Integrations > Tools > Add MCP; use the MCP URL above.'
Start-Process 'http://127.0.0.1:3000'


