@echo off
rem `exit` without /b exits the cmd.exe process directly using the current ERRORLEVEL.
rem Keeping it on the same line avoids re-reading this .cmd after uninstall deletes the directory.
where python >nul 2>nul
if errorlevel 1 goto :USE_PY
python "%~dp0save-mode" %* & exit
:USE_PY
py -3 "%~dp0save-mode" %* & exit
