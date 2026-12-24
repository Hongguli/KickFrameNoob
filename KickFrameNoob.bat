@echo off
rem Starts KickFrame Noob. The first time, it installs the
rem three Python parts it needs (PySide6, PyAV, numpy - about 300 MB, once).
where pythonw >nul 2>nul
if errorlevel 1 (
    echo Python is not installed. Get it from https://www.python.org/downloads/
    echo and tick "Add python.exe to PATH" in the installer. Full steps: README.md
    pause
    exit /b 1
)
python -c "import PySide6, av, numpy" >nul 2>nul
if errorlevel 1 (
    echo Installing PySide6, PyAV and numpy - one time only, a few minutes...
    python -m pip install --user PySide6 av numpy
    if errorlevel 1 (
        echo The install didn't work. See the message above.
        pause
        exit /b 1
    )
)
start "" pythonw "%~dp0app.py" %*
