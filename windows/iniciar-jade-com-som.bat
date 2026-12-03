@echo off
setlocal
cd /d "%~dp0"

where python >nul 2>nul
if errorlevel 1 (
    echo ERRO: Python nao encontrado no PATH.
    echo Instale Python 3 de https://www.python.org e marque "Add to PATH".
    exit /b 1
)

if not exist jade_sound.dll (
    echo jade_sound.dll nao encontrado; compilando...
    call build-windows.bat
    if errorlevel 1 exit /b 1
)

rem Ajustes do painel (jade-settings.json) => variaveis de ambiente.
python emit_env.py bat > "%TEMP%\jade-env.bat"
if errorlevel 1 exit /b 1
call "%TEMP%\jade-env.bat"

rem Daemon de audio (fora do jogo).
start "Jade Som - daemon" /min python "%~dp0skill_sound_daemon.py"

echo.
echo Mod de som carregado.
echo Se o jogo ja estiver aberto, injetando agora...
python "%~dp0injetar_windows.py" --wait 0
if errorlevel 1 (
    echo Jogo nao estava aberto. Inicie o jogo e rode:
    echo   python "%~dp0injetar_windows.py" --wait 120
)
echo.
echo Logs:
echo   %TEMP%\jade_sound.log  (detector)
echo   %TEMP%\jade_sound_daemon.log  (audio)
