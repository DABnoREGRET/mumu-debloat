@echo off
rem  debloat.bat            debloat MuMuPlayer (safe to run again)
rem  debloat.bat status     only show what would change
rem  debloat.bat restore    put the stock files back
setlocal
set "MODE=%~1"
if "%MODE%"=="" set "MODE=apply"
set "PY="
for %%P in (py.exe python.exe) do if not defined PY %%P -c "import sys; sys.exit(sys.version_info < (3, 8))" >nul 2>&1 && set "PY=%%P"
if not defined PY (echo Python 3.8 or newer is needed: https://www.python.org/downloads/ & set "RC=1" & goto :end)
%PY% "%~dp0debloat.py" %MODE% %2 %3 %4
set "RC=%ERRORLEVEL%"
:end
setlocal EnableDelayedExpansion
set "C=!CMDCMDLINE!"
if not defined NOPAUSE if /i not "!C:/c=!"=="!C!" pause
exit /b %RC%
