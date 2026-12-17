@echo off
rem Edit these two paths for nonstandard installs, or set MR_UNITY and MR_UE in the shell.
if not defined MR_UNITY set "MR_UNITY=%ProgramFiles%\Unity\Hub\Editor\6000.7.0f1\Editor\Unity.exe"
if not exist "%MR_UNITY%" if exist "D:\tool\Unity\Hub\Editor\6000.7.0f1\Editor\Unity.exe" set "MR_UNITY=D:\tool\Unity\Hub\Editor\6000.7.0f1\Editor\Unity.exe"
if not defined MR_UE set "MR_UE=%ProgramFiles%\Epic Games\UE_5.5"
if not exist "%MR_UE%\Engine\Binaries\Win64\UnrealEditor.exe" if exist "D:\Program Files\Epic Games\UE_5.5\Engine\Binaries\Win64\UnrealEditor.exe" set "MR_UE=D:\Program Files\Epic Games\UE_5.5"
exit /b 0
