@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0.."
if not defined GGYY_PORT set GGYY_PORT=8765
start "GGYY Backend" cmd /c "powershell -NoProfile -ExecutionPolicy Bypass -Command \"$env:GGYY_NO_BROWSER='1'; & '%~dp0bootstrap.ps1' -Mode serve\""
cd /d "%~dp0..\frontend"
pnpm dev --host 127.0.0.1 --port 5173
