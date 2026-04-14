@echo off
chcp 65001 >nul
setlocal

cd /d "%~dp0"

echo [1/5] 检查 Python...
python --version >nul 2>&1
if errorlevel 1 (
  echo 未检测到 python，请先安装 Python 3.10+ 并加入 PATH。
  pause
  exit /b 1
)

if not exist ".venv" (
  echo [2/5] 创建虚拟环境 .venv ...
  python -m venv .venv
  if errorlevel 1 (
    echo 虚拟环境创建失败。
    pause
    exit /b 1
  )
)

call ".venv\Scripts\activate.bat"

echo [3/5] 升级 pip...
python -m pip install -U pip

echo [4/5] 安装依赖...
python -m pip install -r requirements.txt
if errorlevel 1 (
  echo 依赖安装失败。
  pause
  exit /b 1
)

echo [5/5] 启动服务...
echo 正在启动 Flask 服务: http://127.0.0.1:5000
echo 按 Ctrl+C 可以停止服务。
python weibo_cookie_qr_server.py

endlocal
