@echo off
REM Runs Quill OS Installer and Configuration without building an .exe (needs Python installed, no console window).
where pyw >nul 2>nul
if %errorlevel%==0 (
    start "" pyw "%~dp0qsetup.py" %*
    exit /b
)
py "%~dp0qsetup.py" %*
if errorlevel 1 pause
