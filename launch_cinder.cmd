@echo off
setlocal
set "AURORA_CINDER_WINDOW=1"
call "%~dp0launch_little_buddy.cmd" --live-ink
exit /b %errorlevel%
