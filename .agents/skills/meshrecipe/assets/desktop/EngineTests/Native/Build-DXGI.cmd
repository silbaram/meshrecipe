@echo off
setlocal
cd /d "%~dp0" || exit /b 1
where cl.exe >nul 2>&1
if errorlevel 1 (
  echo Run in the x64 Native Tools Command Prompt for VS 2022.
  exit /b 1
)
cl.exe /nologo /std:c++17 /O2 /MT /EHsc /LD MeshRecipeDxgi.cpp dxgi.lib /link /OUT:MeshRecipeDxgi.dll /MACHINE:X64
if errorlevel 1 exit /b 1
copy /y "MeshRecipeDxgi.dll" "..\MeshRecipeUnity\Assets\Plugins\x86_64\MeshRecipeDxgi.dll"
