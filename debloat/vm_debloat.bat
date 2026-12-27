@echo off
rem  vm_debloat.bat                       remove MuMu bloat from running VMs via ADB
rem  vm_debloat.bat --system              complete system VM debloat (MuMu + AOSP/Google/telemetry)
rem  vm_debloat.bat --system --system-disk  also remove system APKs via root / KernelSU module
rem  vm_debloat.bat --hosts               install KernelSU systemless /system/etc/hosts blocklist
rem  vm_debloat.bat --keyboard            replace Sogou keyboard with Plektra, set up from plektra.zip
rem  vm_debloat.bat --browser             install Cromite as the default browser
rem  vm_debloat.bat --ksu-modules         install KernelSU module stack from debloat\ksu_modules.json
rem  vm_debloat.bat --base --all          patch base system.vdi so new VMs get everything by default
rem  vm_debloat.bat status --base         inspect base system.vdi provisioning payload
rem  vm_debloat.bat restore --base        clear base system.vdi provisioning payload
rem  vm_debloat.bat fixboot              rescue new VMs that hang on first boot
rem  vm_debloat.bat status --system       show package state without changing anything
rem  vm_debloat.bat restore --system      re-enable / reinstall removed system packages
rem  vm_debloat.bat -v 0                  target only VM index 0
setlocal
set "PY="
for %%P in (py.exe python.exe) do if not defined PY %%P -c "import sys; sys.exit(sys.version_info < (3, 8))" >nul 2>&1 && set "PY=%%P"
if not defined PY (echo Python 3.8 or newer is needed: https://www.python.org/downloads/ & set "RC=1" & goto :end)
set "A1=%~1"
if "%A1%"=="" (
  %PY% "%~dp0vm_debloat.py" apply
) else if "%A1:~0,1%"=="-" (
  %PY% "%~dp0vm_debloat.py" apply %*
) else (
  %PY% "%~dp0vm_debloat.py" %*
)
set "RC=%ERRORLEVEL%"
:end
setlocal EnableDelayedExpansion
set "C=!CMDCMDLINE!"
if not defined NOPAUSE if /i not "!C:/c=!"=="!C!" pause
exit /b %RC%
