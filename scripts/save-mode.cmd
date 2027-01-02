@echo off
rem Delayed expansion gives real exit code; plain `exit` terminates cmd.exe without batch-stack unwind
rem (avoids reopening this .cmd after uninstall deletes the skill directory).
setlocal EnableDelayedExpansion
where python >nul 2>nul
if errorlevel 1 (
  py -3 "%~dp0save-mode" %* & exit !errorlevel!
) else (
  python "%~dp0save-mode" %* & exit !errorlevel!
)
