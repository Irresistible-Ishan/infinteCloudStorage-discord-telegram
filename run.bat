@echo off
setlocal
cd /d "%~dp0"
if not exist "%~dp0.venv\Scripts\pythonw.exe" (
  echo OrbitVault environment not found at "%~dp0.venv".
  echo Run: py -3 -m venv .venv ^&^& .venv\Scripts\pip install -r requirements.txt
  pause
  exit /b 1
)
start "" "%~dp0.venv\Scripts\pythonw.exe" -m orbitvault
endlocal
