@echo off
rem  kernelsu.bat           update KernelSU in the base image of all VMs (safe to run again)
rem  kernelsu.bat --purge   apply and delete stock VDI backup (non-restorable)
rem  kernelsu.bat purge     permanently delete stock VDI backup (non-restorable)
rem  kernelsu.bat status    show which KernelSU is there
rem  kernelsu.bat restore   put the stock image back
rem  kernelsu.bat app       update the KernelSU app in the VMs running now
setlocal
set "PY="
for %%P in (py.exe python.exe) do if not defined PY %%P -c "import sys; sys.exit(sys.version_info < (3, 8))" >nul 2>&1 && set "PY=%%P"
if not defined PY (echo Python 3.8 or newer is needed: https://www.python.org/downloads/ & set "RC=1" & goto :end)
set "A1=%~1"
if "%A1%"=="" (
  %PY% "%~dp0kernelsu.py" apply
) else if "%A1:~0,1%"=="-" (
  %PY% "%~dp0kernelsu.py" apply %*
) else (
  %PY% "%~dp0kernelsu.py" %*
)
set "RC=%ERRORLEVEL%"
:end
setlocal EnableDelayedExpansion
set "C=!CMDCMDLINE!"
if not defined NOPAUSE if /i not "!C:/c=!"=="!C!" pause
exit /b %RC%
