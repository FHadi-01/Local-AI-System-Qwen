[CmdletBinding()]
param(
    [switch]$Download,
    [ValidateRange(2048,32768)][int]$Context = 16384
)
$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$modelDir = Join-Path $root 'models\qwen4-fable'
$model = Join-Path $modelDir 'Qwen4-35B-A3B-Fable-5-Coding-Distilled-GGUF-IQ2_XXS.gguf'
$ple = Join-Path $modelDir 'Qwen4-35B-A3B-engram-IQ4_NL.gguf_file'
$nestedPle = Join-Path $modelDir 'engram\Qwen4-35B-A3B-engram-IQ4_NL.gguf_file'
if (-not (Test-Path $ple) -and (Test-Path $nestedPle)) { $ple = $nestedPle }
$server = Get-Command llama-server -ErrorAction SilentlyContinue
if (-not $server) { $server = Get-Command llama-server.exe -ErrorAction SilentlyContinue }
if (-not $server) {
    $wingetRoot = Join-Path $env:LOCALAPPDATA 'Microsoft\WinGet\Packages'
    $server = Get-ChildItem -Path (Join-Path $wingetRoot 'ggml.llamacpp*') -Filter 'llama-server.exe' -Recurse -ErrorAction SilentlyContinue | Select-Object -First 1
}
if (-not $server) { throw 'Install a recent llama.cpp build with Qwen4 and --ple support, then ensure llama-server.exe is on PATH.' }
if ($Download -and (-not (Test-Path $model) -or -not (Test-Path $ple))) {
    $hf = Get-Command hf -ErrorAction SilentlyContinue
    if (-not $hf) { $hf = Get-Command hf.exe -ErrorAction SilentlyContinue }
    if (-not $hf) {
        $candidate = Join-Path $env:APPDATA 'Python\Python312\Scripts\hf.exe'
        if (Test-Path $candidate) { $hf = Get-Item $candidate }
    }
    if (-not $hf) { throw 'Install Hugging Face CLI (hf) before using -Download.' }
    New-Item -ItemType Directory -Force $modelDir | Out-Null
    & $hf.Source download banyohavlusu23/Qwen4-35B-A3B-Fable-5-Coding-Distilled-GGUF Qwen4-35B-A3B-Fable-5-Coding-Distilled-GGUF-IQ2_XXS.gguf --local-dir $modelDir
    if ($LASTEXITCODE -ne 0) { throw 'Model download failed.' }
    & $hf.Source download unsloth/Qwen4-35B-A3B-GGUF engram/Qwen4-35B-A3B-engram-IQ4_NL.gguf_file --local-dir $modelDir
    if ($LASTEXITCODE -ne 0) { throw 'Engram download failed.' }
    if ((Test-Path $nestedPle) -and -not (Test-Path $ple)) { $ple = $nestedPle }
}
if (-not (Test-Path $model) -or -not (Test-Path $ple)) { throw "Required GGUF files missing. Run .\start_qwen4_fable.ps1 -Download after installing hf CLI. Expected files in $modelDir" }
# One slot gives the entire context to a chat. Quantized KV limits the extra
# memory needed for longer prompts on this 8 GiB GPU.
$args = @('-m', $model, '--alias', 'qwen4-fable', '--ple', $ple,
    '-ot', 'per_layer_token_embd=CPU', '--n-cpu-moe', '99',
    '-c', [string]$Context, '-np', '1', '-ctk', 'q8_0', '-ctv', 'q8_0',
    '-fa', 'on', '-ngl', '4', '--jinja', '--host', '127.0.0.1', '--port', '8091')
$serverPath = if ($server -is [System.IO.FileInfo]) { $server.FullName } else { $server.Source }
& $serverPath @args
exit $LASTEXITCODE
