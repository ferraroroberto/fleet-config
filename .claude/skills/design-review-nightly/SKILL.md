---
name: design-review-nightly
description: Run the design-review browser suite in full (every walk, about 34 min) on clean main and file one deduplicated issue when it fails. E.g. "/design-review-nightly". No model; runs nightly unattended.
---

# design-review-nightly

Run `E:/automation/fleet-config/.venv/Scripts/python.exe .claude/skills/design-review-nightly/nightly.py` from the repo root, in the foreground, and report its last lines. It takes about 34 minutes; never start it while another lane is gating, and never in the background of a turn you then end. `--dry-run` prints the issue it would file and writes nothing.

Exit `0` green (a green night closes the open issue), `1` a walk failed (one issue is filed or updated), `3` not established: not on a clean `main`, a skipped or partly run walk, or a run past its ceiling. Design: [docs/skills/design-review-nightly.md](E:/automation/fleet-config/docs/skills/design-review-nightly.md).
