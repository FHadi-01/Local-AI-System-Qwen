[CmdletBinding()]
param(
    [ValidateSet('Fast', 'Balanced', 'Quality', 'All')][string]$Profile = 'Balanced',
    [ValidateSet('Ollama', 'LMStudio')][string]$Backend = 'Ollama',
    [switch]$WorkspaceModels = $true,
    [switch]$NoPull,
    [switch]$IncludeQuality,
    [switch]$ImportExisting9B,
    [string]$Existing9BPath,
    [switch]$HealthCheck,
    [ValidateRange(1024, 16384)][int]$Context = 4096,
    [ValidateRange(1024,65535)][int]$Port = 11438
)

$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$base = "http://127.0.0.1:$Port"
$lmBase = 'http://127.0.0.1:1234'

function Invoke-LocalApi([string]$Uri, [object]$Body, [int]$TimeoutSec = 5) {
    if ($null -eq $Body) { Invoke-RestMethod -Uri $Uri -TimeoutSec $TimeoutSec }
    else { Invoke-RestMethod -Uri $Uri -Method Post -ContentType 'application/json' -Body (ConvertTo-Json -InputObject $Body -Depth 20 -Compress) -TimeoutSec $TimeoutSec }
}

function Get-NvidiaSnapshot {
    if (-not (Get-Command nvidia-smi -ErrorAction SilentlyContinue)) { return $null }
    try {
        $line = @(& nvidia-smi '--query-gpu=name,memory.total,memory.free,utilization.gpu,temperature.gpu' '--format=csv,noheader,nounits' 2>$null)[0]
        if ($LASTEXITCODE -ne 0 -or -not $line) { return $null }
        $p = $line -split ',' | ForEach-Object { $_.Trim() }
        if ($p.Count -ne 5) { return $null }
        [pscustomobject]@{ Name = $p[0]; Total = [int]$p[1]; Free = [int]$p[2]; Util = [int]$p[3]; Temp = [int]$p[4] }
    } catch { $null }
}

function Get-OllamaModels {
    $tags = Invoke-LocalApi "$base/api/tags"
    @($tags.models | ForEach-Object { if ($_.name) { [string]$_.name } elseif ($_.model) { [string]$_.model } })
}

function Get-Existing9B {
    $path = if ($Existing9BPath) { $Existing9BPath } else { Join-Path $env:USERPROFILE '.lmstudio\models\novelaide\Qwen3.5-9B-Q4_K_M-GGUF\Qwen3.5-9B-Q4_K_M.gguf' }
    if (-not (Test-Path -LiteralPath $path -PathType Leaf)) {
        if ($Existing9BPath) { throw "Specified GGUF does not exist: $path" }
        return $null
    }
    $f = Get-Item -LiteralPath $path
    if ($f.Extension -ne '.gguf' -or $f.Length -lt 1MB) { throw 'Existing model must be a nonempty GGUF file.' }
    return $f
}

function Write-ModelDetails([string]$Name) {
    $show = Invoke-LocalApi "$base/api/show" @{ model = $Name } 20
    $caps = @($show.capabilities) -join ', '
    if (-not $caps) { $caps = 'not reported' }
    Write-Host "  $Name : family=$($show.details.family), quant=$($show.details.quantization_level), capabilities=$caps"
    return $show
}

function Assert-AvailableDisk([string]$ModelDirectory, [double]$MinimumGiB) {
    $drive = [System.IO.DriveInfo]::new([System.IO.Path]::GetPathRoot([System.IO.Path]::GetFullPath($ModelDirectory)))
    if ($drive.AvailableFreeSpace -lt ($MinimumGiB * 1GB)) { throw "Insufficient disk space on $($drive.Name): need at least $MinimumGiB GiB free before this model operation." }
}

function Invoke-Pull([string]$Name, [double]$DiskGiB) {
    if (@(Get-OllamaModels) -contains $Name) { Write-Host "Already installed: $Name" }
    else {
        Assert-AvailableDisk $modelDirectory $DiskGiB
        Write-Host "Downloading $Name to the local Ollama store (several GB)."
        & $ollama.Source pull $Name
        if ($LASTEXITCODE -ne 0) { throw "Ollama pull failed for $Name (exit $LASTEXITCODE). Retry setup after checking network/disk and Ollama logs." }
        if (@(Get-OllamaModels) -notcontains $Name) { throw "Pull completed but API inventory did not list $Name." }
    }
    $null = Write-ModelDetails $Name
}

$gpu = Get-NvidiaSnapshot
if ($gpu) { Write-Host "GPU: $($gpu.Name), $($gpu.Free)/$($gpu.Total) MiB free; utilization $($gpu.Util)%; temperature $($gpu.Temp) C." }
else { Write-Warning 'GPU headroom could not be read; model health checks will not start automatically.' }
$existing = Get-Existing9B
if ($existing) { Write-Host ('Existing 9B GGUF: {0} ({1:N2} GiB). It will not be downloaded again automatically.' -f $existing.FullName, ($existing.Length / 1GB)) }

if ($Backend -eq 'LMStudio') {
    if ($ImportExisting9B -or $IncludeQuality) { throw 'Ollama import/download options cannot be used with -Backend LMStudio.' }
    try { $available = Invoke-LocalApi "$lmBase/v1/models" } catch { $available = $null }
    if (-not $available) {
        $lms = Get-Command lms -ErrorAction SilentlyContinue
        if (-not $lms) { throw 'LM Studio is not serving on http://127.0.0.1:1234. Open its Developer tab and start a localhost-only server, then retry.' }
        & $lms.Source server start --bind 127.0.0.1 --port 1234
        if ($LASTEXITCODE -ne 0) { throw "LM Studio server start failed (exit $LASTEXITCODE); start the local server in the Developer tab manually." }
        $available = Invoke-LocalApi "$lmBase/v1/models" $null 15
    }
    $models = @($available.data | ForEach-Object { $_.id } | Where-Object { $_ })
    if ($models.Count -eq 0) { throw 'LM Studio API is reachable but lists no model IDs. Load the existing 9B GGUF with a 4K context and auto GPU offload, then rerun.' }
    Write-Host 'LM Studio API models:'
    $models | ForEach-Object { Write-Host "  $_" }
    Write-Host "LM Studio local endpoint: $lmBase/v1"
    if ($HealthCheck) { Write-Warning 'No LM Studio inference was run: the app owns GPU and context settings. Use the harness smoke check after confirming model fit.' }
    return
}

$ollama = Get-Command ollama -ErrorAction SilentlyContinue
if (-not $ollama) { throw 'Install Ollama from https://ollama.com/download/windows, or use -Backend LMStudio.' }
if ($ImportExisting9B -and -not $existing) { throw 'No existing 9B GGUF found. Supply its path with -Existing9BPath.' }

# Process-scoped profile only; the inherited profile remains with a newly started server.
# No registry, power, or OEM settings are modified.
$settings = [ordered]@{
    OLLAMA_HOST = "127.0.0.1:$Port"
    OLLAMA_NUM_PARALLEL = '1'
    OLLAMA_MAX_LOADED_MODELS = '1'
    OLLAMA_CONTEXT_LENGTH = [string]$Context
    OLLAMA_FLASH_ATTENTION = '1'
    OLLAMA_KV_CACHE_TYPE = 'q8_0'
    OLLAMA_KEEP_ALIVE = '10m'
    OLLAMA_NO_CLOUD = '1'
    CUDA_CACHE_DISABLE = '0'
    CUDA_CACHE_PATH = (Join-Path $root 'cache\cuda')
    CUDA_CACHE_MAXSIZE = '2147483648'
}
$modelDirectory = if ($WorkspaceModels) { Join-Path $root 'models' } elseif ($env:OLLAMA_MODELS) { $env:OLLAMA_MODELS } else { Join-Path $env:USERPROFILE '.ollama\models' }
$modelDirectory = [System.IO.Path]::GetFullPath($modelDirectory)
if ($WorkspaceModels) { $settings['OLLAMA_MODELS'] = $modelDirectory }
$previous = @{}
foreach ($key in $settings.Keys) {
    $previous[$key] = @{ present = (Test-Path -LiteralPath "Env:\$key"); value = [Environment]::GetEnvironmentVariable($key, 'Process') }
}

try {
    New-Item -ItemType Directory -Path $settings.CUDA_CACHE_PATH -Force | Out-Null
    foreach ($key in $settings.Keys) { [Environment]::SetEnvironmentVariable($key, [string]$settings[$key], 'Process') }
    $server = $null
    try { $server = Invoke-LocalApi "$base/api/version" $null 2 } catch {}
    if ($server) {
        Write-Warning 'An existing Ollama server will be reused. Its environment/store settings are unchanged; restart it yourself to apply this profile.'
        if ($WorkspaceModels) { Write-Warning "Existing server may not use $modelDirectory. Verify its store before large downloads." }
    } else {
        if ($WorkspaceModels) { New-Item -ItemType Directory -Path $modelDirectory -Force | Out-Null }
        $logDirectory = Join-Path $root 'outputs'
        New-Item -ItemType Directory -Path $logDirectory -Force | Out-Null
        $stamp = Get-Date -Format 'yyyyMMdd-HHmmss-fff'
        $stdout = Join-Path $logDirectory "ollama-serve-$stamp.out.log"
        $stderr = Join-Path $logDirectory "ollama-serve-$stamp.err.log"
        Write-Host "Starting Ollama on localhost: one loaded model, one request, $Context context, Flash Attention and q8 KV cache."
        $process = Start-Process -FilePath $ollama.Source -ArgumentList 'serve' -WindowStyle Hidden -PassThru -RedirectStandardOutput $stdout -RedirectStandardError $stderr
        $deadline = (Get-Date).AddSeconds(60)
        while ((Get-Date) -lt $deadline) {
            try { $server = Invoke-LocalApi "$base/api/version" $null 2; if ($server) { break } } catch {}
            if ($process.HasExited) { break }
            Start-Sleep -Milliseconds 500
        }
        if (-not $server) { throw "Ollama did not become reachable. Logs: $stderr and $stdout" }
    }
    Write-Host "Connected to Ollama $($server.version) at $base. New-server model-store path: $modelDirectory"
    $installed = @(Get-OllamaModels)

    if ($ImportExisting9B -or $existing) {
        $custom = 'local-qwen3.5-9b:latest'
        if ($installed -notcontains $custom) {
            Assert-AvailableDisk $modelDirectory ([math]::Ceiling(($existing.Length / 1GB) * 1.5))
            $logDirectory = Join-Path $root 'outputs'
            New-Item -ItemType Directory -Path $logDirectory -Force | Out-Null
            $modelfile = Join-Path $logDirectory 'Modelfile.local-qwen3.5-9b'
            $source = $existing.FullName.Replace('\', '/')
            if ($source.Contains('"') -or $source.Contains("`r") -or $source.Contains("`n")) { throw 'Invalid GGUF source path.' }
            $modelfileText = 'FROM "{0}"{1}RENDERER qwen3.5{1}PARSER qwen3.5{1}PARAMETER num_ctx {2}{1}' -f $source, [Environment]::NewLine, $Context
            [System.IO.File]::WriteAllText($modelfile, $modelfileText, [System.Text.UTF8Encoding]::new($false))
            Write-Host "Importing existing GGUF as $custom (local copy, no second download)."
            & $ollama.Source create $custom -f $modelfile
            if ($LASTEXITCODE -ne 0) { throw "Ollama GGUF import failed (exit $LASTEXITCODE). Use original GGUF in LM Studio if import is unsupported." }
            if (@(Get-OllamaModels) -notcontains $custom) { throw "Import reported success but $custom is missing from model inventory." }
        }
        $show = Write-ModelDetails $custom
        if (@($show.capabilities) -notcontains 'tools') { Write-Warning 'Imported model does not report tools capability; do not assume it is agent ready.' }
    }

    if (-not $NoPull) {
        Invoke-Pull 'qwen3.5:4b' 6
        if ($Profile -eq 'All') { Invoke-Pull 'qwen3.5:2b' 4 }
        $wantQuality = ($Profile -in @('Quality', 'All')) -or $IncludeQuality -or ($Profile -eq 'Balanced' -and $gpu -and $gpu.Free -ge 7000)
        if ($wantQuality) {
            if ($existing) { Write-Host 'Skipping a second 9B download: existing GGUF found. Use -ImportExisting9B or -Backend LMStudio.' }
            else {
                if ($null -eq $gpu -or $gpu.Free -lt 7000) { Write-Warning 'Quality model is requested for download; present GPU headroom does not establish that it fits.' }
                Invoke-Pull 'qwen3.5:9b' 10
            }
        } elseif ($Profile -eq 'Balanced') { Write-Host '9B download deferred: free VRAM is below the 7,000 MiB initial threshold or unknown.' }
    }
    $installed = @(Get-OllamaModels)
    if ($installed.Count -eq 0) { Write-Warning 'Ollama server is reachable, but no model is installed. Rerun setup without -NoPull, import existing GGUF, or select LM Studio.' }
    else { Write-Host 'Installed models:'; $installed | ForEach-Object { Write-Host "  $_" } }

    if ($HealthCheck) {
        $fresh = Get-NvidiaSnapshot
        $loaded = @((Invoke-LocalApi "$base/api/ps").models | Where-Object { $_ })
        $candidate = $null
        if ($loaded.Count -gt 0) { Write-Warning 'Health check skipped because Ollama already has a model loaded.' }
        elseif (-not $fresh -or $fresh.Temp -ge 85 -or $fresh.Util -ge 80) { Write-Warning 'Health check skipped because GPU headroom/temperature is unknown or GPU is busy/hot.' }
        else {
            if ($installed -contains 'qwen3.5:4b' -and $fresh.Free -ge 4800) { $candidate = 'qwen3.5:4b' }
            elseif ($installed -contains 'qwen3.5:2b' -and $fresh.Free -ge 3500) { $candidate = 'qwen3.5:2b' }
            elseif ($installed -contains 'local-qwen3.5-9b:latest' -and $fresh.Free -ge 5800 -and $Context -le 4096) { $candidate = 'local-qwen3.5-9b:latest' }
            elseif ($installed -contains 'qwen3.5:9b' -and $fresh.Free -ge 7000) { $candidate = 'qwen3.5:9b' }
            if (-not $candidate) { Write-Warning 'Health check skipped: no installed test model passes this conservative free-VRAM guard.' }
        }
        if ($candidate) {
            Write-Host "Performing short inference health check on $candidate..."
            $reply = Invoke-LocalApi "$base/api/chat" @{ model = $candidate; messages = @(@{role='user'; content='Reply with READY and nothing else.'}); stream = $false; think = $false; keep_alive = 0; options = @{ num_ctx = $Context; num_predict = 32; temperature = 0 } } 240
            if (-not $reply.done -or -not $reply.message.content) { throw 'Inference health check did not return a completed nonempty response.' }
            $seconds = [double]$reply.eval_duration / 1e9
            if ($seconds -gt 0) { Write-Host ('Inference returned {0} generated tokens at {1:N1} tokens/sec.' -f $reply.eval_count, ($reply.eval_count / $seconds)) }
            Write-Host 'Short inference health check passed (transport and completion; not a quality/agent benchmark).'
        }
    }
    Write-Host 'Setup scan complete. Run .\start_local_ai.ps1 with harness arguments to launch.'
} finally {
    foreach ($key in $settings.Keys) {
        if ($previous[$key].present) { [Environment]::SetEnvironmentVariable($key, $previous[$key].value, 'Process') }
        else { Remove-Item -LiteralPath "Env:\$key" -ErrorAction SilentlyContinue }
    }
}
