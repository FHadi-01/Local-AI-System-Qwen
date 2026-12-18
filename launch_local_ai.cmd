@echo off
setlocal
cd /d "%~dp0"
where pwsh.exe >nul 2>&1
if not errorlevel 1 (
  pwsh.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0start_local_ai.ps1" --interactive --agent
) else (
  powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0start_local_ai.ps1" --interactive --agent
)
if errorlevel 1 pause
