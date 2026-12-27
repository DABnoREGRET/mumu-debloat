@echo off
rem  cleanup.bat            delete MuMu logs, telemetry, ad caches and leftovers (safe to run again)
rem  cleanup.bat status     only show what would be deleted
setlocal
set "PY="
for %%P in (py.exe python.exe) do if not defined PY %%P -c "import sys; sys.exit(sys.version_info < (3, 8))" >nul 2>&1 && set "PY=%%P"
if not defined PY (echo Python 3.8 or newer is needed: https://www.python.org/downloads/ & set "RC=1" & goto :end)
set "A1=%~1"
if "%A1%"=="" (
  %PY% "%~dp0cleanup.py" apply
) else if "%A1:~0,1%"=="-" (
  %PY% "%~dp0cleanup.py" apply %*
) else (
  %PY% "%~dp0cleanup.py" %*
)
set "RC=%ERRORLEVEL%"
:end
setlocal EnableDelayedExpansion
set "C=!CMDCMDLINE!"
if not defined NOPAUSE if /i not "!C:/c=!"=="!C!" pause
exit /b %RC%
