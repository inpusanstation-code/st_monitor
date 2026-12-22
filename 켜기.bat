@echo off
rem Start K2 line assistant. Checks the folder settings for this PC first; opens a setup page if they do not fit.
where python >nul 2>nul || (echo Python was not found. Install Python 3 first. & pause & exit /b 1)
python -B "%~dp0start.py"
