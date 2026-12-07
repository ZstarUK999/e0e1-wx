@echo off
setlocal DisableDelayedExpansion
set "PYTHONUTF8=1"

set "PYTHON=%~dp0.venv\Scripts\python.exe"
if not exist "%PYTHON%" set "PYTHON=python"

set "VERSION=0.0.0-dev"
if not "%~1"=="" set "VERSION=%~1"

"%PYTHON%" "%~dp0tools\build_exe.py" --mode debug --console --package --version "%VERSION%" --output-root "%~dp0build\debug"
exit /b %ERRORLEVEL%
