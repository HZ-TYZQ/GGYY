@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\bootstrap.ps1" -Mode serve
if errorlevel 1 (
  echo.
  echo 启动遇到问题，请根据上方中文提示检查后重试。
  pause
  exit /b 1
)
