# `/handover-distill`

- **`/handover-distill`** — the chief appends to one log, and a session start has room for only a little of it, so a weekly pass (`.claude/skills/handover-distill/distill.py`) rewrites what the log says into a short current state. All files sit in the hooks state folder, machine-local and never committed:

| File | What it is |
|---|---|
| `chief-handover.md` | The live log. The chief appends to it with `chief_ops.py handover append` (append mode, one timestamped block per call); the pass reads it and never writes it, so it never refreshes the log either. |
| `chief-handover-archive/<date>.md` | The log's bytes at each pass (`-2`, `-3` on the same day), read back and compared by size and hash. Never overwritten or deleted. |
| `chief-handover-current.md` | Four sections: in-flight lanes, parked items with reasons, waiting on the owner, standing decisions with dates. Its top line says live data wins on facts. |
| `chief-handover-current.json` | The snapshot's byte length and hash, the archive's name and the time. |

**The pass.** It folds what was appended since the last pass into the previous current state, one local-hub completion per 200,000 characters (`claude_sonnet`; `--model` picks another). The completions have no tools, so text in the log can at worst spoil the summary. A reply without the four sections in order, cut off or too long is asked for up to twice more. A too-long one (over 5,200 characters) goes back to the model with the number of characters to cut, to 4,500 and then 4,050; nothing is ever truncated. A third bad one publishes nothing. Only when every part has folded is the log archived, so a failed run leaves no archive. Both files are replaced atomically under one lock, the current state first, and only if no other pass published meanwhile. `--full` rebuilds from the whole log, ignoring the previous state.

**Session start.** `hooks/chief_handover_sessionstart.py` injects the current state (at most 5,500 characters) plus the log after the recorded offset, 8,000 characters in all: the newest of the addition, saying how much is not shown. The offset is used only while the log's first bytes still hash the same, so the log must be appended to, never rewritten. With no current state, or a sidecar or current-state file that is unreadable or out of step with the log, it injects the log's last 8,000 characters. The text names the source used and why.

**When it runs.** A weekly app-launcher Job on `.claude/skills/handover-distill/run-weekly.bat`, with `"exit_outcomes": {"3": "deferred"}` on the Job so a skip shows as deferred. It calls `distill.py` directly, not `claude_progress.py`: there is no agent session to judge, and the exit code is the verdict. The pass writes nothing and exits 3 with `HANDOVER_DISTILL=skipped: chief busy (...)` when the log was written in the last 5 minutes, a plan lane or queue row is at `gate`, or a gate is running (a live `gate-inflight` marker; the plan has no merge status, and a merge follows its gate). A fact it cannot read gives `skipped: chief state unknown (...)`. Otherwise it prints `done`, `nothing` (no log, or nothing appended) or `failed reason=...` (exit 1).

A merge that is queued behind CI after its gate is not seen. That costs only a summary that still calls it in flight, because the pass never touches the live log.
