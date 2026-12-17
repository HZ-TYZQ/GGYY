@echo off
setlocal
cd /d "%~dp0"
chcp 65001 >nul
set PYTHONUTF8=1
if not defined GGYY_PORT set GGYY_PORT=8765
if not defined GGYY_PYTHON set "GGYY_PYTHON=.venv\Scripts\python.exe"
if not exist frontend\dist\index.html (
  echo 缺少前端构建产物，请先构建 frontend。
  pause
  exit /b 1
)
"%GGYY_PYTHON%" -m uvicorn backend.app.main:app --host 127.0.0.1 --port %GGYY_PORT%
if errorlevel 1 pause
