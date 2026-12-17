@echo off
setlocal
cd /d "%~dp0" || exit /b 1
call "%~dp0Paths.cmd"
set "PYTHON=%MR_UE%\Engine\Binaries\ThirdParty\Python3\Win64\python.exe"
if exist "%PYTHON%" (
  "%PYTHON%" -B EngineTests\tools\check.py %*
) else (
  python -B EngineTests\tools\check.py %*
)
exit /b %errorlevel%
