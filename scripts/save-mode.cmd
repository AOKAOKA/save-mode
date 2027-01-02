@echo off
where python >nul 2>nul
if %errorlevel%==0 (
  python "%~dp0save-mode" %*
) else (
  py -3 "%~dp0save-mode" %*
)
