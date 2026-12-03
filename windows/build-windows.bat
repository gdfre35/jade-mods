@echo off
setlocal
cd /d "%~dp0"

where x86_64-w64-mingw32-gcc >nul 2>nul
if not errorlevel 1 (
    x86_64-w64-mingw32-gcc -shared -O2 -Wall -o jade_sound.dll jade_sound.c -lws2_32 -lkernel32
    goto :done
)
if exist "C:\mingw64\bin\gcc.exe" (
    "C:\mingw64\bin\gcc.exe" -shared -O2 -Wall -o jade_sound.dll jade_sound.c -lws2_32 -lkernel32
    goto :done
)
if exist "C:\msys64\mingw64\bin\gcc.exe" (
    "C:\msys64\mingw64\bin\gcc.exe" -shared -O2 -Wall -o jade_sound.dll jade_sound.c -lws2_32 -lkernel32
    goto :done
)
echo ERRO: mingw-w64 nao encontrado.
echo Instale o MSYS2 (https://www.msys2.org) e rode: pacman -S mingw-w64-x86_64-gcc
echo Depois adicione C:\msys64\mingw64\bin ao PATH.
exit /b 1

:done
if errorlevel 1 exit /b 1
echo OK: jade_sound.dll
