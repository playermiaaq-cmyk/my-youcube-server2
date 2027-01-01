@echo off
rem Starts the YouCube server on Windows without Docker
set "DIR=C:\youcube"
if not exist "%DIR%" mkdir "%DIR%"
cd /d "%DIR%" || goto :fail
set "UV_CACHE_DIR=%DIR%\uv-cache"
set "UV_PYTHON_INSTALL_DIR=%DIR%\python"
if not exist uv.exe (
  curl -fL -o uv.zip https://github.com/astral-sh/uv/releases/latest/download/uv-x86_64-pc-windows-msvc.zip || goto :fail
  tar -xf uv.zip || goto :fail
)
curl -fL -o setup.py https://raw.githubusercontent.com/playermiaaq-cmyk/my-youcube-server2/windows-start/windows/setup.py || goto :fail
uv.exe run --python 3.12 setup.py
:fail
pause
