@echo off
rem Stop only what the start file started
python -B "%~dp0stop.py"
ping -n 3 127.0.0.1 >nul
