@echo off
REM ---------------------------------------------------------------------------
REM  Builds QuillSetup.exe  (Quill OS Installer and Configuration, with the Quill OS icon).
REM  Run on Windows 10 or 11 with Python 3.8+ installed (tick "Add to PATH" and keep tcl/tk).
REM  The .exe appears in the "dist" folder.  Can't build?  Use launch.bat instead - same program.
REM ---------------------------------------------------------------------------
cd /d "%~dp0"

for %%F in (qsetup.py assets\quillos.ico) do (
    if not exist "%%F" (
        echo Missing file: %%F  - keep the whole QuillSetup folder together.
        pause
        exit /b 1
    )
)

echo [1/2] Installing PyInstaller ...
py -m pip install --upgrade pyinstaller
if errorlevel 1 goto :fail

echo [2/2] Building QuillSetup.exe ...
py -m PyInstaller --onefile --noconsole --clean --noconfirm --workpath "%TEMP%\QuillSetup_build" --specpath "%TEMP%\QuillSetup_build" --name QuillSetup ^
   --icon "%~dp0assets\quillos.ico" ^
   --add-data "%~dp0assets\quillos.ico;assets" ^
   --hidden-import tkinter --hidden-import tkinter.ttk --hidden-import tkinter.filedialog --hidden-import tkinter.messagebox ^
   "%~dp0qsetup.py"
if errorlevel 1 goto :fail

echo.
echo Done!  The program is:  %~dp0dist\QuillSetup.exe
echo Tip: keep QuillSetup.exe OUTSIDE the QuillOS folder - it deletes that folder when you update.
pause
exit /b 0

:fail
echo.
echo Something went wrong - read the messages above.  You can still run the tool with launch.bat.
pause
exit /b 1
