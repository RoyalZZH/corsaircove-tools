@echo off
setlocal
pushd "%~dp0" || exit /b 1
python -B -X utf8 "src\launcher.py" %*
set "result=%errorlevel%"
if not "%result%"=="0" pause
popd
exit /b %result%
