@echo off
chcp 65001 >nul
title 社群 AI 平台 - 实时监控终端
cd /d "%~dp0"

echo.
echo   ============================================
echo     社群 AI 平台 - 实时监控终端
echo   ============================================
echo.

REM 检查 rich
python -c "import rich" 2>nul
if errorlevel 1 (
  echo   [需要安装 rich] 正在装...
  python -m pip install rich --quiet
  if errorlevel 1 (
    echo.
    echo   安装失败。手动执行: pip install rich
    pause
    exit /b 1
  )
)

REM 先确保平台在跑
python -c "import urllib.request,sys; urllib.request.urlopen('http://127.0.0.1:8945/api/health',timeout=2)" 2>nul
if errorlevel 1 (
  echo   [平台没在跑] 正在启动...
  start "" /min python "%~dp0启动器.py"
  timeout /t 6 >nul
)

python "%~dp0监控终端.py" --port 8945

echo.
echo   已退出。
pause
