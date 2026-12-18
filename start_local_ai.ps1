[CmdletBinding(PositionalBinding=$false)]
param(
    [ValidateSet('Ollama', 'LMStudio')][string]$Backend = 'Ollama',
    [switch]$WorkspaceModels = $true,
    [ValidateRange(1024,16384)][int]$Context = 4096,
    [ValidateRange(1024,65535)][int]$Port = 11438,
    [Parameter(ValueFromRemainingArguments=$true)][string[]]$HarnessArguments
)

$ErrorActionPreference = 'Stop'
$python = Get-Command python -ErrorAction SilentlyContinue
if (-not $python) { throw 'Python is not in PATH. Install Python 3.10+ and rerun.' }
$script = Join-Path $PSScriptRoot 'agent_harness.py'
if (-not (Test-Path -LiteralPath $script -PathType Leaf)) { throw "Harness not found: $script" }

$previous = @{}
foreach ($key in @('OLLAMA_HOST', 'LOCAL_AI_OLLAMA_URL', 'LOCAL_AI_OPENAI_URL', 'LOCAL_AI_CONTEXT')) {
    $previous[$key] = @{ present = (Test-Path -LiteralPath "Env:\$key"); value = [Environment]::GetEnvironmentVariable($key, 'Process') }
}
try {
    & (Join-Path $PSScriptRoot 'setup.ps1') -Backend $Backend -WorkspaceModels:$WorkspaceModels -NoPull -Context $Context -Port $Port
    $env:OLLAMA_HOST = "http://127.0.0.1:$Port"
    $env:LOCAL_AI_OLLAMA_URL = $env:OLLAMA_HOST
    $env:LOCAL_AI_CONTEXT = [string]$Context
    if ($Backend -eq 'LMStudio') { $env:LOCAL_AI_OPENAI_URL = 'http://127.0.0.1:1234/v1' }
    if ($Context -ne 4096 -and $HarnessArguments -notcontains '--context') { $HarnessArguments = @('--context', [string]$Context) + @($HarnessArguments) }
    & $python.Source $script @HarnessArguments
    $result = $LASTEXITCODE
} finally {
    foreach ($key in $previous.Keys) {
        if ($previous[$key].present) { [Environment]::SetEnvironmentVariable($key, $previous[$key].value, 'Process') }
        else { Remove-Item -LiteralPath "Env:\$key" -ErrorAction SilentlyContinue }
    }
}
exit $result
