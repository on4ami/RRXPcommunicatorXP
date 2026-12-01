@echo off
setlocal
cd /d "%~dp0"

python -c "import struct,sys; sys.exit(0 if sys.version_info[:2] == (3,4) and struct.calcsize('P') == 4 else 1)"
if errorlevel 1 (
    echo ERROR: Use 32-bit Python 3.4 on Windows XP to build this edition.
    exit /b 1
)

python -c "import PyInstaller,sys; sys.exit(0 if PyInstaller.__version__ == '3.2.1' else 1)"
if errorlevel 1 (
    echo ERROR: Install PyInstaller 3.2.1 for this Python before building.
    exit /b 1
)

python -c "import pythoncom,win32com.client"
if errorlevel 1 (
    echo ERROR: Install the matching 32-bit pywin32 package before building.
    exit /b 1
)

python -m PyInstaller --noconfirm --clean --onefile --windowed ^
  --name RRXP_XP --hidden-import=pythoncom --hidden-import=pywintypes ^
  --hidden-import=win32timezone --hidden-import=win32com.client rrxp_xp.py
if errorlevel 1 (
    echo ERROR: PyInstaller failed.
    exit /b 1
)

echo Built dist\RRXP_XP.exe
