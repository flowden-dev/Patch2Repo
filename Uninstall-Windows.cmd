@echo off
setlocal
where py.exe >nul 2>&1
if errorlevel 1 goto usepython
for %%V in (3.12 3.13 3.11) do (
    py -%%V -c "import struct; assert struct.calcsize('P') == 8" >nul 2>&1
    if not errorlevel 1 (
        py -%%V "%~dp0scripts\setup_windows.py" --uninstall %*
        goto done
    )
)
:usepython
python "%~dp0scripts\setup_windows.py" --uninstall %*
:done
if errorlevel 1 (
    echo.
    echo Removal did not finish. Review the message above.
    pause
    exit /b 1
)
pause
