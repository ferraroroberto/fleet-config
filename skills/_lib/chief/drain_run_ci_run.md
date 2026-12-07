Issue: __REF__, a red-CI issue (__KIND__): a workflow on the repo's default branch turned red, and the chief's drain opened this issue for it. There is no plan gate for this run: build straight away.

1. Read the issue for the workflow and the first failing run, then the repo's CLAUDE.md. Read the failed step with `gh run view <run-id> --log-failed`.
2. Fix the cause in this repo, with a regression test proven to fail on the pre-fix code where the failure is a code bug. If the cause is in project-scaffolding's workflow or outside this repo, change nothing here: comment on the issue naming the failing step and why, then stop.
3. Never re-run a workflow to make it green. Verify with the repo's own gate (and its e2e routing via /e2e); the workflow's next run on the default branch is the proof.
4. Ship through /issue-finish (squash merge on green) with "Part of" in the PR body, not "Closes": close the issue only once the workflow's next default-branch run passes. Where the repo declares a safe restart recipe, use it after merge and confirm the new build is live.
5. Delete your own merged branch. No screenshots or images on GitHub. End with a one-paragraph summary; skip the Telegram ping.
