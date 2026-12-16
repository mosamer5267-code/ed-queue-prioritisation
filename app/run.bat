@echo off
cd /d "%~dp0"
where py >nul 2>nul && (set PY=py) || (set PY=python)
%PY% --version
%PY% -m pip install -r requirements.txt
if errorlevel 1 (echo. & echo INSTALL FAILED - copy the red text above and send it to me & pause & exit /b 1)
start "" http://127.0.0.1:5000
%PY% app.py
echo. & echo The app stopped. Copy any error above and send it to me.
pause
