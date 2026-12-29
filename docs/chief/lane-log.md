# Lane log

Every merged lane leaves one row, so the fleet can judge whether a coding agent or model is faster or better. The log is machine-local, under the hooks-state folder (`CLAUDE_HOOKS_STATE_DIR` redirects it), and holds refs, counts, model ids and timestamps only: no titles, briefs, transcripts or paths.

## What is recorded

`lane-log.jsonl`, one row per merged lane:

| Field | Meaning |
|---|---|
| `ts` | when the merge was recorded |
| `repo`, `issue` | the lane's issue |
| `agent`, `model` | what the chief dispatched it on (`claude` / `opus`, `antigravity` / `agy:gemini-…`, `claude` / `default` when no model was named); `unknown` for a lane the chief did not start |
| `minutes` | from the lane's active-issue marker (`/issue-start`) to the merge |
| `gate_reds` | gate runs in the lane's working tree that exited non-zero after the marker was written |
| `steers` | messages the chief delivered to the lane's session with `chief_ops say` after the marker was written |
| `gate_reds`, `steers` unknown | `null` when the marker cannot establish the count (no working-tree key, no session id); the medians leave it out |
| `outcome` | `merged`; a lane is logged when its merge lands, so a lane that never merges leaves no row |

## Where each fact comes from

- The row is written by `active_issue.py remove`, which `/issue-finish` and `/issue-yolo` run only after a successful merge. A logging problem is reported on the log and never fails the remove.
- `lane-events.jsonl` holds the raw events a lane produces while it runs: one `gate` event per `gate_evidence.py run` (with the host it ran on, read by [`history`](../skills/gate-evidence.md)) and one `steer` event per delivered `chief_ops say`. It is trimmed to 30 days and 5,000 rows.
- Agent and model come from the chief's dispatch mark (`chief_managed.py`, `chief_ops.py dispatch`), found by the lane's session id. A lane started by hand has its reds counted from the gate runs; without a session id its steers are unknown.

## The weekly summary

`/learning-log` pastes `python skills/_lib/lane_log/cli.py summary --since <date> --public-repos-file <gather's list>` into its digest: lanes, median minutes, median gate reds and median steers per agent and model. The digest is public, so only rows on public repos count; if the public repo list cannot be read or is empty the output is `LANE_SUMMARY=unknown` and nothing is counted.
