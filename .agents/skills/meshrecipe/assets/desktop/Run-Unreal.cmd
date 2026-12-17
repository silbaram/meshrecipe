@echo off
setlocal
cd /d "%~dp0" || exit /b 1
call "%~dp0Paths.cmd"
set "PROJECT=%~dp0EngineTests\MeshRecipeUnreal\MeshRecipeUnreal.uproject"
set "EDITOR=%MR_UE%\Engine\Binaries\Win64\UnrealEditor.exe"
if not exist "%~dp0Runs" mkdir "%~dp0Runs"
if not exist "%EDITOR%" (
  echo Unreal Editor 5.5 not found. Edit Paths.cmd.
  exit /b 2
)
if /i "%~1"=="run" goto :player
call "%MR_UE%\Engine\Build\BatchFiles\Build.bat" MeshRecipeTestsEditor Win64 Development -Project="%PROJECT%" -WaitMutex -NoHotReloadFromIDE -Log="%~dp0Runs\Unreal-build.log"
if errorlevel 1 exit /b 1
if /i "%~1"=="build" exit /b 0
:player
if not exist "%~dp0EngineTests\MeshRecipeUnreal\Content\asset-config.json" (
  echo Please run Reimport-Unreal.cmd first.
  exit /b 3
)
set "MR_FLAGS="
if /i "%~2"=="auto" set "MR_FLAGS=-MRAuto"
echo Measuring the scene. Leave the game open. Results go to Runs\Unreal.
start "" /wait "%EDITOR%" "%PROJECT%" /Game/BenchmarkMap -game %MR_FLAGS% -windowed -ResX=1920 -ResY=1080 -ForceRes -d3d11 -NoVSync -NoSound -unattended -nop4 -nosplash -NoLiveCoding -abslog="%~dp0Runs\Unreal-player.log"
exit /b %errorlevel%
