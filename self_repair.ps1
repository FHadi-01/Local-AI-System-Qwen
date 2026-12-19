[CmdletBinding()]
param(
    [Parameter(Mandatory=$true, Position=0)][string]$Task,
    [string]$Workspace = $PSScriptRoot,
    [ValidateRange(2048,16384)][int]$Context = 16384,
    [string]$Model = 'local-qwen3.5-9b:latest'
)

$ErrorActionPreference = 'Stop'
if (-not (Test-Path -LiteralPath $Workspace -PathType Container)) { throw "Workspace does not exist: $Workspace" }
# A resident 4B model can make the router reject 9B even though Ollama can
# replace it. Release only this private server's other loaded models first.
$selectedOllamaModel = $Model -replace '^ollama/', ''
try {
    $resident = (Invoke-RestMethod 'http://127.0.0.1:11438/api/ps' -TimeoutSec 3).models
    foreach ($item in $resident) {
        if ($item.name -ne $selectedOllamaModel) {
            $body = @{ model = $item.name; keep_alive = 0 } | ConvertTo-Json
            $null = Invoke-RestMethod 'http://127.0.0.1:11438/api/generate' -Method Post -ContentType 'application/json' -Body $body -TimeoutSec 30
        }
    }
} catch { Write-Warning "Could not release a resident Ollama model: $_" }
$arguments = @('--agent', '--swarm', '--overwrite', '--allow-commands',
    '--workspace', (Resolve-Path -LiteralPath $Workspace).Path,
    '--context', [string]$Context, '--max-rounds', '8', '--max-tools', '32',
    '--time-budget', '1800', '--max-tokens', '1536')
if ($Model) { $arguments += @('--model', $Model) }
$arguments += $Task
& (Join-Path $PSScriptRoot 'start_local_ai.ps1') @arguments
exit $LASTEXITCODE
