@echo off
rem Keep python and exit on the same parsed line so cmd.exe never re-reads this .cmd after self-uninstall.
rem `call ... %%errorlevel%%` expands ERRORLEVEL at runtime (after python exits).
where python >nul 2>nul
if errorlevel 1 goto :USE_PY
python "%~dp0save-mode" %* & call exit /b %%errorlevel%%
:USE_PY
py -3 "%~dp0save-mode" %* & call exit /b %%errorlevel%%
