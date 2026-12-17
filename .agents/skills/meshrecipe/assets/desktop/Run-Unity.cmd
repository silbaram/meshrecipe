@echo off
setlocal
cd /d "%~dp0" || exit /b 1
call "%~dp0Paths.cmd"
set "PROJECT=%~dp0EngineTests\MeshRecipeUnity"
if not exist "%~dp0Runs" mkdir "%~dp0Runs"
if /i "%~1"=="run" goto :player
if not exist "%MR_UNITY%" (
  echo Unity 6000.7.0f1 not found. Edit Paths.cmd.
  exit /b 2
)
set "METHOD=MeshRecipeBuild.RebuildPlayer"
if /i "%~1"=="reimport" set "METHOD=MeshRecipeBuild.Build"
echo Building standalone player. See Runs\Unity-build.log
start "" /wait "%MR_UNITY%" -batchmode -quit -projectPath "%PROJECT%" -executeMethod %METHOD% -logFile "%~dp0Runs\Unity-build.log"
if errorlevel 1 exit /b 1
if /i "%~1"=="build" exit /b 0
:player
if not exist "%PROJECT%\Build\MeshRecipeUnity.exe" exit /b 3
echo Measuring the scene. Leave the player open. Results go to Runs\Unity.
start "" /wait "%PROJECT%\Build\MeshRecipeUnity.exe" -force-d3d11 -screen-fullscreen 0 -screen-width 1920 -screen-height 1080 -logFile "%~dp0Runs\Unity-player.log"
exit /b %errorlevel%
