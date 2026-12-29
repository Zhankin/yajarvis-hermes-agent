@echo off
setlocal DisableDelayedExpansion
pushd "%~dp0" || exit /b 1
set "bridgepy="
set "base=%HERMES_HOME%"
if not defined base set "base=%LOCALAPPDATA%\hermes%HERMES_DATA_DIR_SUFFIX%"
for %%R in ("%base%" "%LOCALAPPDATA%\hermes%HERMES_DATA_DIR_SUFFIX%" "%USERPROFILE%\.hermes%HERMES_DATA_DIR_SUFFIX%") do (
  for %%V in (venv .venv) do (
    if not defined bridgepy if exist "%%~fR\hermes-agent\%%V\Scripts\python.exe" (
      "%%~fR\hermes-agent\%%V\Scripts\python.exe" -IB -c "import sys; sys.exit(sys.version_info < (3,9))" >nul 2>&1
      if not errorlevel 1 set "bridgepy=%%~fR\hermes-agent\%%V\Scripts\python.exe"
    )
  )
  if not defined bridgepy for /d %%D in ("%%~fR\installs\*") do for /d %%E in ("%%~fD\environments\*") do (
    if exist "%%~fE\venv\Scripts\python.exe" (
      "%%~fE\venv\Scripts\python.exe" -IB -c "import sys; sys.exit(sys.version_info < (3,9))" >nul 2>&1
      if not errorlevel 1 set "bridgepy=%%~fE\venv\Scripts\python.exe"
    )
  )
)
if defined bridgepy (
  "%bridgepy%" -IB -X utf8 launch.py %*
  goto finish
)
py -3 -IB -c "import sys; sys.exit(sys.version_info < (3,9))" >nul 2>&1
if not errorlevel 1 (
  py -3 -IB -X utf8 launch.py %*
  goto finish
)
python -IB -X utf8 launch.py %*
:finish
set "rc=%errorlevel%"
popd
if "%~1"=="" pause
exit /b %rc%
