@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo Installing build dependencies...
python -m pip install -r requirements.txt pyinstaller
echo Building HG installer and portable zip...
python build_installer.py --portable
echo.
echo Done: dist\installer\
pause
