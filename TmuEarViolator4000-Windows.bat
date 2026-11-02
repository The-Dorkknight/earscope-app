@echo off
rem Double-click to run (Windows). Join the scope HNDEC-xxxx WiFi first.
cd /d "%~dp0"
where py >nul 2>nul && (py -3 src\earscope\ne3web.py %* & goto done)
where python >nul 2>nul && (python src\earscope\ne3web.py %* & goto done)
echo Python 3 is not installed. Get it from https://www.python.org/downloads/ (tick "Add to PATH").
:done
pause
