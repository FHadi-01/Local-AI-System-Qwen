# Local inference optimization profile
# Process settings in setup.ps1 are applied only to the isolated Ollama server.
# This optional script selects an existing, OEM-provided Windows power plan.
[CmdletBinding()]
param([ValidateSet('Status','Turbo','Balanced','Restore')][string]$Mode='Status')
$ErrorActionPreference='Stop'
$record=Join-Path $PSScriptRoot 'outputs\previous-power-plan.txt'
$plans=powercfg /list | Out-String
$active=powercfg /getactivescheme | Out-String
Write-Host $active.Trim()
if($Mode -eq 'Status'){Write-Host $plans;exit 0}
$guidPattern='[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}'
$current=[regex]::Match($active,$guidPattern).Value
if(!$current){throw 'Could not read active power plan.'}
if($Mode -eq 'Restore'){
    if(!(Test-Path -LiteralPath $record)){throw 'No prior power-plan record found.'}
    $target=(Get-Content -LiteralPath $record -Raw).Trim()
    if($target -notmatch ('^'+$guidPattern+'$') -or $plans -notlike "*$target*"){throw 'Prior plan is not present.'}
}else{
    if($Mode -eq 'Turbo'){
        Add-Type -Namespace LocalAi -Name Power -MemberDefinition '[System.Runtime.InteropServices.DllImport("kernel32.dll")] public static extern bool GetSystemPowerStatus(out PowerStatus status); [System.Runtime.InteropServices.StructLayout(System.Runtime.InteropServices.LayoutKind.Sequential)] public struct PowerStatus {public byte ACLineStatus;public byte BatteryFlag;public byte BatteryLifePercent;public byte SystemStatusFlag;public uint BatteryLifeTime;public uint BatteryFullLifeTime;}'
        $status=New-Object LocalAi.Power+PowerStatus
        if(![LocalAi.Power]::GetSystemPowerStatus([ref]$status) -or $status.ACLineStatus -ne 1){throw 'Turbo requires confirmed AC power.'}
        $gpu=(& nvidia-smi --query-gpu=temperature.gpu,utilization.gpu --format=csv,noheader,nounits 2>$null | Select-Object -First 1) -split ','
        if($LASTEXITCODE -ne 0 -or $gpu.Count -ne 2 -or [int]$gpu[0].Trim() -ge 80 -or [int]$gpu[1].Trim() -ge 85){throw 'Wait until GPU is cool and free of heavy work.'}
    }
    $line=$plans -split "`r?`n" | Where-Object {$_ -match "\($Mode\)"} | Select-Object -First 1
    if(!$line){throw "No installed $Mode plan found. Use the OEM control app instead."}
    $target=[regex]::Match($line,$guidPattern).Value
    if(!(Test-Path -LiteralPath $record)){New-Item -ItemType Directory -Path (Split-Path $record) -Force|Out-Null;Set-Content -LiteralPath $record -Value $current -Encoding utf8}
}
if($target -eq $current){Write-Host 'Requested plan already active.';exit 0}
powercfg /setactive $target
if($LASTEXITCODE -ne 0){throw "Power plan change failed (exit $LASTEXITCODE). Use Armoury Crate or Windows Settings."}
$result=powercfg /getactivescheme | Out-String
if($result -notlike "*$target*"){throw 'Power plan change was not verified.'}
Write-Host $result.Trim()
