@echo off
setlocal EnableExtensions DisableDelayedExpansion
cd /d "%~dp0" || exit /b 1
call "%~dp0Paths.cmd"
set "PROJECT=%~dp0EngineTests\MeshRecipeUnreal\MeshRecipeUnreal.uproject"
set "EDITOR=%MR_UE%\Engine\Binaries\Win64\UnrealEditor.exe"
rem UE interprets backslash escape sequences in Python paths.
set "TOOLS=%~dp0EngineTests\tools"
set "TOOLS=%TOOLS:\=/%"
set "PYTHON=%MR_UE%\Engine\Binaries\ThirdParty\Python3\Win64\python.exe"
if not exist "%EDITOR%" (
  echo Unreal Editor 5.5 not found. Set MR_UE or edit Paths.cmd.
  exit /b 2
)
if not exist "%PYTHON%" (
  echo Python bundled with Unreal Engine not found.
  exit /b 2
)
set "MR_IMPORT_ID=%RANDOM%%RANDOM%%RANDOM%"
if not exist "%~dp0Runs\Import\Unreal" mkdir "%~dp0Runs\Import\Unreal"
call "%~dp0Run-Unreal.cmd" build
if errorlevel 1 exit /b 1
cd /d "%~dp0" || exit /b 1
"%PYTHON%" -B EngineTests\tools\prepare_assets.py --metadata-only
if errorlevel 1 exit /b 1
start "" /wait "%EDITOR%" "%PROJECT%" -ExecutePythonScript="%TOOLS%/unreal_import.py" -unattended -nop4 -nosplash -NoLiveCoding -d3d11 -abslog="%~dp0Runs\Import\Unreal\import.log"
if errorlevel 1 exit /b 1
"%PYTHON%" -B "%TOOLS%/unreal_finalize_materials.py" --check-import
if errorlevel 1 exit /b 1
start "" /wait "%EDITOR%" "%PROJECT%" -ExecutePythonScript="%TOOLS%/unreal_finalize_materials.py" -unattended -nop4 -nosplash -NoLiveCoding -d3d11 -abslog="%~dp0Runs\Import\Unreal\materials.log"
if errorlevel 1 exit /b 1
"%PYTHON%" -B "%TOOLS%/unreal_finalize_materials.py" --activate
exit /b %errorlevel%
