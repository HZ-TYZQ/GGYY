@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0.."
rem Use Windows PowerShell default modules even when launched from pwsh.
set "PSModulePath="
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0bootstrap.ps1" -Mode cli %*
exit /b %errorlevel%
