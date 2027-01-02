@echo off
rem `exit` without /b exits the cmd.exe process directly using the current ERRORLEVEL.
rem Keeping it on the same line avoids re-reading this .cmd after uninstall deletes the directory.
where py >nul 2>nul
if errorlevel 1 goto TRY_PYTHON
py -3 -c "import sys;raise SystemExit(sys.version_info < (3,10))" >nul 2>nul
if not errorlevel 1 goto USE_PY
:TRY_PYTHON
where python >nul 2>nul
if errorlevel 1 goto NO_PYTHON
python -c "import sys;raise SystemExit(sys.version_info < (3,10))" >nul 2>nul
if errorlevel 1 goto NO_PYTHON
python "%~dp0save-mode" %* & exit
:USE_PY
py -3 "%~dp0save-mode" %* & exit
:NO_PYTHON
echo Save Mode requires Python 3.10 or newer. >&2
exit /b 1
