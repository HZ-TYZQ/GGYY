@echo off
setlocal
cd /d "%~dp0.."
if not defined GGYY_PYTHON set "GGYY_PYTHON=.venv\Scripts\python.exe"
"%GGYY_PYTHON%" -m backend.app.install_tts %*
exit /b %errorlevel%
