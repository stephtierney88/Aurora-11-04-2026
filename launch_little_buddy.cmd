@echo off
setlocal
cd /d "%~dp0"
if not defined AURORA_PYTHON if exist "%~dp0.venv\Scripts\python.exe" set "AURORA_PYTHON=%~dp0.venv\Scripts\python.exe"
if not defined AURORA_PYTHON if exist "C:\Anaconda\envs\aurora\python.exe" set "AURORA_PYTHON=C:\Anaconda\envs\aurora\python.exe"
if not defined AURORA_PYTHON for /f "delims=" %%P in ('where python 2^>nul') do if not defined AURORA_PYTHON set "AURORA_PYTHON=%%P"
if not exist "%AURORA_PYTHON%" (
  echo Little Buddy needs Python 3.12 or 3.11 with Tk.
  echo In the starter ZIP, run Setup.cmd. Otherwise see README_LITTLE_BUDDY.md.
  exit /b 1
)
if "%AURORA_CINDER_WINDOW%"=="1" if "%~1"=="--live-ink" if "%~2"=="" if exist "%AURORA_PYTHON:python.exe=pythonw.exe%" (
  start "" "%AURORA_PYTHON:python.exe=pythonw.exe%" -B "%~dp0aurora_little_buddy.py" --live-ink
  exit /b 0
)
if "%~1"=="" if exist "%AURORA_PYTHON:python.exe=pythonw.exe%" (
  start "" "%AURORA_PYTHON:python.exe=pythonw.exe%" -B "%~dp0aurora_little_buddy.py"
  exit /b 0
)
"%AURORA_PYTHON:pythonw.exe=python.exe%" -B "%~dp0aurora_little_buddy.py" %*
exit /b %errorlevel%
