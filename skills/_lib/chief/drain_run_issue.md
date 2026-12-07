Issue: __REF__, queued by the chief's __KIND__ trigger: the owner opened it and asked for it to run unattended, by a label or a schedule.

1. Read the issue and its comments, then the repo's CLAUDE.md. There is no plan gate (the brief's rule): post the plan as a short issue comment, then build straight through.
2. Verify with the repo's own gate (and its e2e routing via /e2e). Where the repo declares a safe restart recipe, use it after merge and confirm the new build is live.
3. Ship through /issue-finish (squash merge on green), with "Closes" only when the issue's acceptance is met.
4. Delete your own merged branch. No screenshots or images on GitHub. End with a one-paragraph summary; skip the Telegram ping.
