# Lane handoff and compaction

A session the fleet chief dispatches (a *lane*) can run long enough to fill most of a 1M-token window. Claude Code compacts on its own only near the limit, at whatever moment that falls (possibly mid-gate), and keeps a generic summary; accuracy drops well before then. So a lane stops at a turn end once its context passes a per-model threshold, writes a handoff of its own, compacts, and gets the handoff back afterwards. It is the lane form of the chief's own threshold hold and handover re-injection, and rides the same two hook entries, so it needs no extra `settings.json` wiring.

## How it runs

1. **Reading.** `statusline-command.ps1` writes `hooks/state/session-context/<session_id>.json` on every render: `used_percentage`, `context_window_size` and `model_id`, straight from Claude Code's statusline payload. Files older than three days are swept by the same script. On Antigravity `agy_statusline.py` writes the same file from `agy`'s payload, keyed by its conversation id (the `session_id` of its hook payloads); its `used_percentage` is measured against `agy`'s auto-compaction ceiling, not the raw window ([payload notes](../agents/cross-agent-parity.md#antigravity-statusline)).
2. **Hold.** At every turn end `hooks/chief_waiter_stop.py` calls `lane_compact.stop_refusal()` for any session that is not the chief. It acts only for a launcher session listed in `chief-managed.json` whose snapshot is fresh (15 minutes) and at or over its threshold, and only when no gate is running in that lane's tree. It then holds the turn end once with the instruction to write the handoff to `hooks/state/lane-handoffs/<launcher-sid>.md` and run `chief_ops.py lane-compact`.
3. **Compact.** `chief_ops.py lane-compact` refuses for the chief, outside a launcher session, without a handoff written in the last 10 minutes, or while a gate runs in the caller's tree; otherwise it posts `/compact <focus>` to the lane's own input, which runs when the turn ends.
4. **Resume.** On the `compact` session start, `hooks/chief_handover_sessionstart.py` hands the handoff back through `additionalContext` (cut at 6,000 characters with a pointer to the file), in whatever repo the lane works. A handoff older than an hour is not re-injected, so an unrelated later `/compact` does not resurrect it. Antigravity fires no `SessionStart` after `/compact`, so there the first turn end after the queued compaction is held once more with the same text. That happens only when the lane's transcript shows `agy`'s `CHECKPOINT` step newer than the queued marker, so a `/compact` that never ran hands nothing back. `lane-compact-resumed/<sid>` makes it once per compaction.

The hold is debounced: one per 10 minutes per lane (`lane-compact-nudge/<sid>`), and none within 10 minutes of a queued compaction (`lane-compact-queued/<sid>`), because the percentage still reads high until the compaction runs.

## No compaction during a gate

`skills/_lib/gate_evidence.py run` keeps `hooks/state/gate-inflight/<pid>.json` (its pid and repo path) for the gate's lifetime. Both the hold and `lane-compact` treat a live marker whose repo contains the lane's working directory as a running gate; a marker whose pid is gone is ignored (and removed by the next gate), and an unreadable one counts as running, so the lane never compacts on a guess. A gate run outside the evidence helper is not seen.

## Thresholds

`hooks/lane_compact/thresholds.toml` is the one config, tracked so every machine gets the same values:

| Key | Meaning |
|---|---|
| `enabled` | `false` turns the hold off entirely |
| `default` | percentage used when nothing more specific matches |
| `[windows]` | by context-window size in tokens (`1000000 = 60`, `200000 = 75`) |
| `[models]` | by model id, exact first, then the longest matching prefix; wins over the window |

Values are percentages from 1 to 99; anything else is skipped and the next rule applies. `CLAUDE_AUTOCOMPACT_PCT_OVERRIDE` is not used: it can only lower Claude Code's own trigger and is not reliable on Windows, so the threshold check is ours.

## Failure modes

Every path fails open: no snapshot, a stale one, a null percentage (early in a session and right after `/compact`), an unreadable registry or config, or an exception in the check all allow the turn end and log why. The chief keeps its own Settings-driven threshold and `self-compact`; this path never runs for it.

The hold runs for Claude Code and Antigravity. On `agy` the `fleet-session-state` plugin runs `chief_waiter_stop` on `Stop`, `_lib.block()` answers with `{"decision": "continue"}`, and the background-task hold is skipped because `agy` wakes the lane itself ([evidence](../agents/cross-agent-parity.md#antigravity-lane-compact)). The snapshot exists only once the opt-in `agy` statusline is configured (`install.ps1 -ConfigureAgyStatusline`), and without it the hold fails open. So the launcher keeps setting `AGY_CLI_AUTO_COMPACT_OVERRIDE` for `agy` lanes: it is the backstop, and it also sets the ceiling the `agy` percentage is measured against. `agy` reports a 1,048,576-token window, which has no `[windows]` entry, so an `agy` lane gets `default` unless a `[models]` entry names its model. The other harnesses have no statusline snapshot, so their lanes are always allowed; see the parity gap in [cross-agent-parity.md](../agents/cross-agent-parity.md).
