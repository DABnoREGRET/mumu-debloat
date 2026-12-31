@echo off
setlocal
set "NX=%~dp0MuMu-setup-nxmain-V1.8.24.6331-overseas-1216224210.exe"
set "M15=%~dp0MuMu-setup-mumu15-V15.8.24.6330-overseas-1216224517.exe"
set "M12=%~dp0MuMu-setup-nemux-V12.8.24.6329-overseas-1216224454.exe"
set "PV=6.8.24.0"
set "DST=C:\Program Files\Netease\MuMuPlayer"
set "INPUT="
if not "%~1"=="" (
  set "DST=%~1"
) else (
  echo Default install folder: %DST%
  set /p "INPUT=Install folder [Enter for default]: "
)
if defined INPUT set "DST=%INPUT:"=%"
if "%DST:~-1%"=="\" set "DST=%DST:~0,-1%"
echo Installing MuMuPlayer %PV% to: %DST%
set "COMMON=/from_orchestrator=1 /txn_id=00000000-0000-0000-0000-000000000000 /silent=1 /product_version=%PV% /auto_start=false /fchannel=gw-win-download /auto_run=false /D=%DST%"

for %%F in ("%DST%\configs\install_config.json" "%DST%\configs\main\install_config.json" "%DST%\nx_main\MuMuNxMain.exe" "%DST%\nx_main\MuMuNxMainCore.dll") do if exist %%F attrib -R %%F

"%NX%" /action=install_prepare %COMMON% || exit /b %ERRORLEVEL%
"%M15%" /action=install_prepare %COMMON% || exit /b %ERRORLEVEL%
if exist "%M12%" ("%M12%" /action=install_prepare %COMMON% || exit /b %ERRORLEVEL%)
"%M15%" /action=commit %COMMON% || exit /b %ERRORLEVEL%
if exist "%M12%" ("%M12%" /action=commit %COMMON% || exit /b %ERRORLEVEL%)
"%NX%" /action=commit %COMMON% || exit /b %ERRORLEVEL%

echo ALL_OK
