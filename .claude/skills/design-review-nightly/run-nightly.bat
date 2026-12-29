@echo off
REM Nightly unattended full run of the design-review browser suite (about 34 minutes); a red run files one deduplicated issue.
REM Wired as an app-launcher Job (the schedule is owned by app-launcher's Jobs registry, not this file).
REM No model is involved, so this calls nightly.py directly; the exit code is nightly.py's: 0 green, 1 a walk failed,
REM 3 a run that could not be established. It must run in the primary checkout, on a clean main, with no lane gating at the same time.
cd /d E:\automation\fleet-config
E:\automation\fleet-config\.venv\Scripts\python.exe E:\automation\fleet-config\.claude\skills\design-review-nightly\nightly.py
