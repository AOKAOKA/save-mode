@echo off
rem Run from a temporary copy so uninstalling the skill cannot delete the batch file mid-run.
if defined SM_IN_TMP goto :RUN_PY
setlocal
set "SM_IN_TMP=1"
set "SM_ORIG_DIR=%~dp0"
set "SM_TMP=%TEMP%\save-mode-run-%RANDOM%-%RANDOM%.cmd"
copy /y "%~f0" "%SM_TMP%" >nul
call "%SM_TMP%" %*
set "SM_RC=%errorlevel%"
del /q "%SM_TMP%" >nul 2>nul
endlocal & exit /b %SM_RC%

:RUN_PY
where python >nul 2>nul
if %errorlevel%==0 (
  python "%SM_ORIG_DIR%save-mode" %*
) else (
  py -3 "%SM_ORIG_DIR%save-mode" %*
)
