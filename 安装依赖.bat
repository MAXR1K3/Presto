@echo off
chcp 65001 >nul
cd /d "%~dp0"
python -m pip install -r requirements.txt
echo.
echo 安装完成，双击 mouse_switcher.pyw 运行
pause
