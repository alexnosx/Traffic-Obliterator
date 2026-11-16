@echo off
title Home network dashboard
cd /d "%~dp0"
where py >nul 2>nul
if %errorlevel%==0 goto usepy
where python >nul 2>nul
if %errorlevel%==0 goto usepython
echo Python 3 was not found. Install it from python.org, then run this again.
goto failed
:usepy
py -3 -m netdash.web.server
goto finished
:usepython
python -m netdash.web.server
:finished
if %errorlevel%==0 goto done
:failed
echo.
pause
:done
