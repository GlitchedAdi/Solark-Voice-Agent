@echo off
cd /d "%~dp0"
if not exist .venv\installed (
  echo First run: installing. This downloads about 3.5 GB.
  powershell -NoProfile -ExecutionPolicy Bypass -File setup.ps1 || (pause & exit /b 1)
)
:run
.venv\Scripts\python.exe -m solark %*
if %errorlevel%==42 goto run
if errorlevel 1 pause
