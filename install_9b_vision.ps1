[CmdletBinding()]
param()
$ErrorActionPreference = 'Stop'
$model = 'qwen3.5:9b-q4_K_M'
$previousHost = $env:OLLAMA_HOST
try {
    & (Join-Path $PSScriptRoot 'setup.ps1') -NoPull
    $env:OLLAMA_HOST = '127.0.0.1:11438'
    Write-Host 'Downloading the complete 9B vision model (approximately 6.6 GB).'
    ollama pull $model
    if ($LASTEXITCODE -ne 0) { throw 'Model download failed. Check the Ollama server and your internet connection.' }
    $details = Invoke-RestMethod 'http://127.0.0.1:11438/api/show' -Method Post -ContentType 'application/json' -Body (@{model=$model} | ConvertTo-Json) -TimeoutSec 30
    if (@($details.capabilities) -notcontains 'vision') { throw 'The downloaded model did not report vision support.' }
    Write-Host "Installed $model with vision. Select it in G.W.E.N. to attach an image."
} finally {
    if ($null -eq $previousHost) { Remove-Item Env:OLLAMA_HOST -ErrorAction SilentlyContinue }
    else { $env:OLLAMA_HOST = $previousHost }
}
