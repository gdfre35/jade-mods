@echo off
setlocal
cd /d "%~dp0"

if not exist jade_bot_probe.dll (
    echo ERRO: jade_bot_probe.dll falta nesta pasta.
    exit /b 1
)

python -m PyInstaller --version >nul 2>nul
if errorlevel 1 (
    python -m pip install --quiet pyinstaller
    if errorlevel 1 (
        echo ERRO: nao foi possivel instalar o PyInstaller.
        exit /b 1
    )
)

python -m PyInstaller --onefile --clean --noconfirm ^
  --name jade-bot ^
  --add-data "bot-settings.json;." ^
  --add-data "jade_bot_probe.dll;." ^
  --hidden-import=jade_bot --hidden-import=injetar_windows ^
  bot_app.py

echo.
echo OK: dist\jade-bot.exe
