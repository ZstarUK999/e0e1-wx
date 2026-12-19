@echo off
setlocal DisableDelayedExpansion
set "PYTHONUTF8=1"

rem Release build: only players in tools\config\players.json can use it; no debug features.
rem Usage: build_release.bat 1.5.0

set "PYTHON=%~dp0.venv\Scripts\python.exe"
if not exist "%PYTHON%" set "PYTHON=python"

set "VERSION=0.0.0"
if not "%~1"=="" set "VERSION=%~1"

"%PYTHON%" "%~dp0tools\build_exe.py" --mode release --package --version "%VERSION%" --output-root "%~dp0build\release"
exit /b %ERRORLEVEL%
