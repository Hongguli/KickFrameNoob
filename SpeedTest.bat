@echo off
rem Drag a video onto this file: it measures how fast this PC jumps to a frame in it
rem with 2 / 4 / 8 / 16 decoder threads (what letting go of a drag waits for).
rem Takes about a minute. The results are also saved in cache\speedtest.txt
if "%~1"=="" (
    echo Drag a video file onto SpeedTest.bat to test it.
    pause
    exit /b 1
)
python "%~dp0app.py" --speedtest %*
pause
