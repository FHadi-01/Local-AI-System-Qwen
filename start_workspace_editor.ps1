[CmdletBinding()]
param(
    [string]$Workspace = (Join-Path $PSScriptRoot 'work')
)

$ErrorActionPreference = 'Stop'
Write-Host "Starting G.W.E.N. with file creation and editing enabled in: $Workspace"
Write-Host 'Files in this workspace can be changed by the model. Review its edits.'
& (Join-Path $PSScriptRoot 'start_webui.ps1') -SelfRepair:$false -Workspace $Workspace -AllowWrite -AllowOverwrite
