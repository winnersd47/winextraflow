@echo off
REM WinExtraFlow — daily article evolution (MQL5 articles -> Evolutionary Registry)
cd /d C:\Users\v.serdyuk\Documents\AIGrowth\WinExtraFlow\backend
set PYTHONIOENCODING=utf-8
"C:\Users\v.serdyuk\AppData\Local\Programs\Python\Python313\python.exe" -X utf8 scripts\evolve_articles.py --limit 20 >> scripts\evolution.log 2>&1
exit /b %ERRORLEVEL%
