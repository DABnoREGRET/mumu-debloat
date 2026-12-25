@echo off
rem  location.bat              open standalone Virtual Location map window
rem  location.bat -v 0         pre-select VM index 0
rem  location.bat --root DIR   specify MuMuPlayer folder
setlocal
set "PY="
for %%P in (py.exe python.exe) do if not defined PY %%P -c "import sys; sys.exit(sys.version_info < (3, 8))" >nul 2>&1 && set "PY=%%P"
if not defined PY (echo Python 3.8 or newer is needed: https://www.python.org/downloads/ & pause & exit /b 1)
%PY% "%~dp0location.py" %*
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" (
  setlocal EnableDelayedExpansion
  set "C=!CMDCMDLINE!"
  if not defined NOPAUSE if /i not "!C:/c=!"=="!C!" pause
)
exit /b %RC%
