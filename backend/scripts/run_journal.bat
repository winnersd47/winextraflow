@echo off
REM WinExtraFlow — weekly trade journal -> VIP and free channels (Task Scheduler, Mondays)
REM Posts only where the journal changed since that channel's last post; a quiet
REM week or a catch-up run after a missed start sends nothing and says so.
cd /d C:\Users\v.serdyuk\Documents\AIGrowth\WinExtraFlow\backend
set PYTHONIOENCODING=utf-8
"C:\Users\v.serdyuk\AppData\Local\Programs\Python\Python313\python.exe" -X utf8 scripts\post_track_record.py --send >> scripts\content.log 2>&1
exit /b %ERRORLEVEL%
