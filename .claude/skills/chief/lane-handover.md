# Lane handed over or released

Loaded on demand from the `/chief` skill (`SKILL.md`, the event-handling step).

The owner moved a running session into or out of your care from the launcher's session menu. It reaches you as an event in the same mailbox batch, never as typed text. Contract: `docs/chief-mailbox.md`, "Lane handover events".

```
- lane handed to chief <repo>#<n> (<agent>) session=<sid> kind=lane-handed id=<id> dispatch=-
- lane released from chief <repo>#<n> (<agent>) session=<sid> kind=lane-released id=<id> dispatch=<id or ->
```

**Handed.** The session is already marked chief-managed, so its turn ends reach you from now on.

- Read where it stands (`chief_ops.py exchange <sid>`) and the issue. The owner started it, so it has no dispatch brief: what he told it stands.
- Record it: `chief_ops.py plan lane <repo> building --item "#<n>" --session <sid>`, plus `plan add` with `--status building` when the issue has no queue row. One lane per repo: when the repo already has a live lane, keep that row and say in the queue row's note that a second session runs.
- From then on it is a lane like any you dispatched: verify its claims, nudge it, close it out. It counts against the worker cap. Never dispatch the same issue again.

**Released.** The session's turn ends go back to the owner. It is his now, and it is still running.

- `chief_ops.py plan drop-lane <repo>`, only when that lane row names this session, and `plan remove <repo>#<n>`.
- Never stop it, type into it, sweep its worktree or dispatch its issue again. A turn-end event of its own that was already in the mailbox is acked with no action.

Journal either one (`chief_ops.py note`), then ack.
