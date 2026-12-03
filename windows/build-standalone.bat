@echo off
setlocal
cd /d "%~dp0"

echo [1/3] Preparando detector...
where cl >nul 2>nul
if not errorlevel 1 (
    call build-windows-msvc.bat
    if errorlevel 1 exit /b 1
) else (
    where x86_64-w64-mingw32-gcc >nul 2>nul
    if not errorlevel 1 (
        call build-windows.bat
        if errorlevel 1 exit /b 1
    ) else (
        if exist jade_sound.dll (
            echo Usando jade_sound.dll incluida (cross-compilada com as ultimas mudancas).
        ) else (
            echo ERRO: sem compilador e sem jade_sound.dll.
            echo Instale o MSYS2 / Visual Studio ou use o pacote com a DLL ja gerada.
            exit /b 1
        )
    )
)
if not exist jade_sound.dll (
    echo ERRO: jade_sound.dll nao foi gerada.
    exit /b 1
)

echo [2/3] Preparando PyInstaller...
python -m PyInstaller --version >nul 2>nul
if errorlevel 1 (
    python -m pip install --quiet pyinstaller
    if errorlevel 1 (
        echo ERRO: nao foi possivel instalar o PyInstaller.
        exit /b 1
    )
)

echo [3/3] Gerando executavel unico...
python -m PyInstaller --onefile --clean --noconfirm ^
  --name jade-mod ^
  --add-data "jade_sound.dll;." ^
  --add-data "skill-sounds.json;." ^
  --add-data "jade-settings.json;." ^
  --add-data "sons/*;sons" ^
  --hidden-import=skill_sound_daemon ^
  --hidden-import=configurador ^
  --hidden-import=injetar_windows ^
  jade_mod.py

echo.
echo OK: dist\jade-mod.exe
