@echo off
title Install Daily Report
cd /d "%~dp0"
where py >nul 2>nul
if %errorlevel%==0 goto usepy
where python >nul 2>nul
if %errorlevel%==0 goto usepython
echo Python 3 was not found. Install it from python.org, then run this again.
goto done
:usepy
py -3 -m netdash.windows install
goto done
:usepython
python -m netdash.windows install
:done
echo.
pause
