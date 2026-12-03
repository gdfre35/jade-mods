@echo off
setlocal
cd /d "%~dp0"

if not exist jade_model_probe.dll (
    echo ERRO: jade_model_probe.dll falta nesta pasta.
    exit /b 1
)

python -m pip install --quiet pyinstaller UnityPy Pillow numpy scipy pyfqmr
if errorlevel 1 (
    echo ERRO: nao foi possivel instalar pyinstaller/UnityPy/Pillow.
    exit /b 1
)

python -m PyInstaller --onefile --clean --noconfirm ^
  --name jade-model ^
  --add-data "model-settings.txt;." ^
  --add-data "jade_model_probe.dll;." ^
  --hidden-import=injetar_model ^
  --hidden-import=model_patcher ^
  --hidden-import=UnityPy ^
  --hidden-import=numpy ^
  --hidden-import=scipy.spatial ^
  --hidden-import=pyfqmr ^
  --hidden-import=PIL.Image ^
  --hidden-import=tkinter.filedialog ^
  --hidden-import=tkinter.messagebox ^
  --hidden-import=tkinter.scrolledtext ^
  --collect-all=UnityPy ^
  --collect-all=numpy ^
  --collect-all=pyfqmr ^
  jade_model_tool.py

echo.
echo OK: dist\jade-model.exe
