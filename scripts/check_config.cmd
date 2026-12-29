@echo off
setlocal
pushd "%~dp0.." || exit /b 1
uv run --no-project python -B -m project.launcher --check-all %*
set "RESULT=%errorlevel%"
popd
exit /b %RESULT%
