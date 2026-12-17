@echo off
setlocal
cd /d "%~dp0" || exit /b 1
if not exist "Runs" mkdir "Runs"
echo Verifying a fresh copy. This will build and run three engines sequentially.
echo See Runs\verification.log for progress. Leave test windows open.
call "%~dp0Check.cmd" --files --run --repeat 3 --images --gpu 3070 >"Runs\verification.log" 2>&1
set "RESULT=%errorlevel%"
type "Runs\verification.log"
if "%RESULT%"=="0" echo All three engine tests passed. Keep the full Runs folder.
if not "%RESULT%"=="0" echo Test stopped. See Runs\verification.log and the latest session.json in Runs\Summaries.
if "%~1"=="" pause
exit /b %RESULT%
