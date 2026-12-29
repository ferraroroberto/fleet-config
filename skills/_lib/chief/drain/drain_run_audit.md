Issue: __REF__, an audit-managed findings issue (__KIND__).

Work only this one issue: do not continue to the repo's other open audit issues, drain dispatches each with its own brief.

There is no plan gate for any audit bucket: build straight away, and stop and report only before deleting a feature, a dataset or user data; list every other judgment call in the PR body instead.

1. Read the issue and the repo's CLAUDE.md. Fix every unchecked finding you can fix within this repo. A finding that turns out wrong, or that only the owner can carry out: say why in a comment on the issue, leave it unchecked and carry on.
2. Verify with the repo's own gate (and its e2e routing via /e2e). Where the repo declares a safe restart recipe, use it after merge and confirm the new build is live.
3. Ship through /issue-finish (squash merge on green). If every finding is fixed and proven on main, the issue may close; otherwise use "Part of" and leave it open with what remains.
4. Delete your own merged branch. No screenshots or images on GitHub. End with a one-paragraph summary; skip the Telegram ping.
