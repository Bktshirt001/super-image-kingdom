@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
title Super Image Kingdom
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"

REM ---------- 0. 监听地址与端口（可用环境变量覆盖） ----------
if not defined SIK_HOST set "SIK_HOST=127.0.0.1"
if not defined SIK_PORT set "SIK_PORT=8765"
set "OPEN_HOST=%SIK_HOST%"
if "%SIK_HOST%"=="0.0.0.0" set "OPEN_HOST=127.0.0.1"
set "APP_URL=http://%OPEN_HOST%:%SIK_PORT%"

echo ============================================
echo    Super Image Kingdom  /  启动器
echo ============================================
echo.

REM ---------- 1. 找 Python ----------
set "PYCMD="
where python >nul 2>nul && set "PYCMD=python"
if not defined PYCMD (
  where py >nul 2>nul && set "PYCMD=py -3"
)
if not defined PYCMD (
  echo [错误] 未找到 Python。
  echo 请安装 Python 3.11 以上版本，安装时勾选 Add python.exe to PATH
  echo 下载地址：https://www.python.org/downloads/
  echo.
  pause
  exit /b 1
)
set "PYVER="
for /f "delims=" %%v in ('%PYCMD% -c "import sys;print(sys.version.split()[0])" 2^>nul') do set "PYVER=%%v"
if not defined PYVER (
  echo [错误] Python 存在但无法运行，可能是应用商店占位程序。
  echo 请从 python.org 安装正式版后重试。
  pause
  exit /b 1
)
echo [1/5] Python %PYVER%
echo.

REM ---------- 2. 虚拟环境 ----------
if not exist ".venv\Scripts\python.exe" (
  echo [2/5] 首次运行，创建虚拟环境...
  %PYCMD% -m venv .venv
  if not exist ".venv\Scripts\python.exe" (
    echo [错误] 创建虚拟环境失败。
    pause
    exit /b 1
  )
) else (
  echo [2/5] 虚拟环境已存在
)

REM ---------- 3. 依赖 ----------
if not exist ".venv\.deps_ok" (
  echo [3/5] 安装依赖，首次约 1 到 5 分钟...
  ".venv\Scripts\python.exe" -m pip install --upgrade pip -q
  ".venv\Scripts\python.exe" -m pip install -r sik-backend\requirements.txt -q
  if errorlevel 1 (
    echo.
    echo [错误] 依赖安装失败。如果是网络问题，先执行下面这行再重新双击：
    echo    set PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple
    pause
    exit /b 1
  )
  echo ok> ".venv\.deps_ok"
) else (
  echo [3/5] 依赖已就绪
)

REM ---------- 4. 初始化 ----------
echo [4/5] 检查数据目录与数据库...
".venv\Scripts\python.exe" sik-backend\scripts\bootstrap.py
if errorlevel 1 (
  echo.
  echo [错误] 初始化失败，说明见上方输出。
  pause
  exit /b 1
)

REM ---------- 5. 启动 ----------
echo.
echo [5/5] 启动服务：%APP_URL%
echo        保持本窗口打开；关闭窗口即停止服务，存档不会丢。
echo.
start "" /b powershell -NoProfile -WindowStyle Hidden -Command "Start-Sleep 4; Start-Process '%APP_URL%'"

cd sik-backend
"..\.venv\Scripts\python.exe" -m uvicorn src.main:app --host %SIK_HOST% --port %SIK_PORT% --workers 1
cd ..

echo.
echo 服务已停止。
pause
exit /b 0
