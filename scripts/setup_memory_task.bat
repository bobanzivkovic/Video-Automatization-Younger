@echo off
REM Create Windows Task Scheduler task to run memory consolidation nightly at 02:00
REM Run this file once as Administrator to register the scheduled task.

set PYTHON=C:\Users\boban\AppData\Local\Python\pythoncore-3.14-64\python.exe
set SCRIPT=C:\Users\boban\video-automation\scripts\consolidate_memory.py
set LOGFILE=C:\Users\boban\video-automation\logs\memory_consolidation.log

REM Create logs dir if missing
if not exist "C:\Users\boban\video-automation\logs" mkdir "C:\Users\boban\video-automation\logs"

REM Delete existing task if present (clean reinstall)
schtasks /delete /tn "VideoAutomation-MemoryConsolidate" /f 2>nul

REM Create the task: runs daily at 02:00, only if on AC power (adjust /IT if you want battery too)
schtasks /create ^
  /tn "VideoAutomation-MemoryConsolidate" ^
  /tr "\"%PYTHON%\" \"%SCRIPT%\" >> \"%LOGFILE%\" 2>&1" ^
  /sc daily ^
  /st 02:00 ^
  /ru "%USERNAME%" ^
  /rl limited ^
  /f

echo.
echo Task registered. Verify with:
echo   schtasks /query /tn "VideoAutomation-MemoryConsolidate" /fo list
echo.
pause
