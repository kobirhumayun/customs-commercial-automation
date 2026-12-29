@echo off
setlocal
set "RESULT=1"
pushd "%~dp0.." || goto finish
uv run --no-project python -B -m project.launcher --check-all %*
set "RESULT=%errorlevel%"
popd
:finish
rem Explorer closes its CMD window immediately after this script exits.
powershell.exe -NoProfile -NonInteractive -Command ^
  "if ([Console]::IsInputRedirected -or [Console]::IsOutputRedirected) { exit 1 };" ^
  "$shell = Get-CimInstance Win32_Process -Filter ('ProcessId=' + $PID);" ^
  "$cmd = Get-CimInstance Win32_Process -Filter ('ProcessId=' + $shell.ParentProcessId);" ^
  "if ($cmd.CommandLine -match '\s/c\b' -and (Get-Process -Id $cmd.ParentProcessId).ProcessName -eq 'explorer') { exit 0 }; exit 1"
if not errorlevel 1 pause
exit /b %RESULT%
