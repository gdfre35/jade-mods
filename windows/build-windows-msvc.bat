@echo off
setlocal
cd /d "%~dp0"

where cl >nul 2>nul
if errorlevel 1 (
    echo Visual Studio "Developer Command Prompt" nao detectado.
    echo Abra o "x64 Native Tools Command Prompt for VS" e rode este arquivo,
    echo ou use build-windows.bat com mingw-w64.
    exit /b 1
)

cl /nologo /LD /O2 /W3 /DWIN32_LEAN_AND_MEAN jade_sound.c /link /OUT:jade_sound.dll ws2_32.lib kernel32.lib
if errorlevel 1 exit /b 1
echo OK: jade_sound.dll
