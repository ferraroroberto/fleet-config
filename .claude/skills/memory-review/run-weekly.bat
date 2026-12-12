@echo off
REM Monthly unattended /memory-review run, fired by an app-launcher Job (the
REM schedule is owned by app-launcher's config/jobs.json; the committed example
REM lives in its config/jobs.sample.json). Classifies every agent memory,
REM archives the clear-cut ones (never deletes), publishes the unclear ones on
REM a private review page and posts a counts-only Telegram digest.
REM bypassPermissions because a scheduled run has no human to answer prompts.
REM Optional %1 is forwarded as the skill argument (e.g. --dry-run).
cd /d E:\automation\fleet-config
E:\automation\fleet-config\.venv\Scripts\python.exe E:\automation\fleet-config\skills\_lib\claude_progress.py "/memory-review %~1" --permission-mode bypassPermissions
