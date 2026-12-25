@echo off
set FS_ESL_HOST=127.0.0.1
set FS_ESL_PORT=8021
set CCIS_BASE=http://127.0.0.1:8134
set CCIS_SCREEN_EXT=1000
"C:\Program Files\Python312\python.exe" "%~dp0esl_controller.py"
