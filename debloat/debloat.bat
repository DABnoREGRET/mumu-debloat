@echo off
rem  debloat.bat            debloat MuMuPlayer, then run cleanup.py (safe to run again)
rem  debloat.bat --purge    apply and permanently delete bloat (non-restorable)
rem  debloat.bat purge      permanently delete bloat and debloat_backup (non-restorable)
rem  debloat.bat status     only show what would change
rem  debloat.bat restore    put the stock files back
setlocal
set "PY="
for %%P in (py.exe python.exe) do if not defined PY %%P -c "import sys; sys.exit(sys.version_info < (3, 8))" >nul 2>&1 && set "PY=%%P"
if not defined PY (echo Python 3.8 or newer is needed: https://www.python.org/downloads/ & set "RC=1" & goto :end)
set "A1=%~1"
if "%A1%"=="" (
  %PY% "%~dp0debloat.py" apply
) else if "%A1:~0,1%"=="-" (
  %PY% "%~dp0debloat.py" apply %*
) else (
  %PY% "%~dp0debloat.py" %*
)
set "RC=%ERRORLEVEL%"
rem  after a good apply, delete logs, telemetry and ad caches
set "MODE=%A1%"
if "%MODE%"=="" set "MODE=apply"
if "%MODE:~0,1%"=="-" set "MODE=apply"
if not "%RC%"=="0" goto :end
if /i not "%MODE%"=="apply" goto :end
if not exist "%~dp0cleanup.py" goto :end
echo.
if /i "%A1%"=="apply" (%PY% "%~dp0cleanup.py" %*) else (%PY% "%~dp0cleanup.py" apply %*)
set "RC=%ERRORLEVEL%"
:end
setlocal EnableDelayedExpansion
set "C=!CMDCMDLINE!"
if not defined NOPAUSE if /i not "!C:/c=!"=="!C!" pause
exit /b %RC%
