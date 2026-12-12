@echo off
setlocal
cd /d "%~dp0"
if exist "settings.local.bat" call "settings.local.bat"
if exist ".venv\Scripts\python.exe" (
  ".venv\Scripts\python.exe" run.py
  goto :end
)
for %%V in (3.12 3.13 3.11 3.14) do (
  py -%%V -c "import sys" >nul 2>&1
  if not errorlevel 1 (
    py -%%V run.py
    goto :end
  )
)
python run.py
:end
if errorlevel 1 (
  echo Check the error above. Use 64-bit Python 3.12 and extract the entire ZIP before starting.
  pause
)
endlocal
