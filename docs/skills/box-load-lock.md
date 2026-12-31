# Box load lock (burn proofs never overlap a gate)

A red-under-load proof runs CPU burners across the whole machine. Below-normal priority keeps scheduled jobs and live sessions responsive, but it does not protect another lane's browser e2e gate: the burn still starves the dev server and the browser enough to break 15-second page-load timeouts, so an unrelated gate goes red on tests that pass alone. Burns and gates therefore never overlap.

`skills/_lib/box_lock.py` is a box-wide advisory lock with two modes. A gate takes it **shared**: any number of gates run together. A burn takes it **exclusive**: it waits while any gate holds the lock, and a gate that starts during a burn waits for the burn to finish.

## How it works

- The lock is the directory `box-load-lock/` under the hooks-state root (`~/.claude/hooks/state/`, or `CLAUDE_HOOKS_STATE_DIR`). Each holder writes one marker, `<gate|burn>.<pid>.<token>.json`, holding pid, repo, mode and start time. It is machine-local and never committed.
- Mode and pid are in the filename, so who holds the lock is decided from a directory listing, never from reading a file another process may be writing.
- An acquirer writes its own marker first and then looks for a conflicting holder. If it finds one it removes its marker and retries after a jittered pause, so two racing acquirers can both back off but never both proceed.
- A marker whose pid is confirmed gone is reclaimed on the next look, so a crashed or hard-killed burn or gate frees the lock by itself.
- **A refused delete does not hold the lock.** Windows refuses to delete a file another process has open, and every look opens the markers. A holder or waiter retries its delete for about two seconds and logs the file name if it still fails. Its own next look then ignores the leftover and removes it, and other processes stop counting a marker older than 10 seconds whose process also has a queue ticket. A younger one counts as held, because a process taking the lock has both for an instant.
- **Unknown is held.** A pid the probe cannot settle, or a lock directory that cannot be listed, counts as a holder. It is never treated as free.
- **The queue is fair.** An acquirer that finds the lock busy takes a ticket, `wait.<gate|burn>.<pid>.<ns>.<token>.json`, and keeps it until it holds the lock or gives up. Everyone defers to an older ticket whose mode conflicts with theirs, and an acquirer with no ticket counts as newest. So a holder that releases and at once asks again, as the perf sweep does between apps, finds the waiting gate ahead of it: the gate takes the gap, and the sweep's next app waits for that gate. A ticket whose pid is confirmed gone is reclaimed like a dead holder; an unsettled pid keeps its place.
- **A gate inside a gate does not queue.** A shared holder names its marker in `FLEET_BOX_LOCK_HOLDER` for the processes it starts, and while that marker is live such a process gets the shared lock at once, with a marker of its own. The acceptance run needs this: its `new-test-value` check starts the runner again for a coverage run, and a burn queued in between waits for the outer run, so an inner run that waited for the burn would never start. A child whose parent has released the lock queues like any other.
- **Waiting is bounded** (30 minutes by default). On timeout the caller gets the holders named, never an indefinite hang.
- **A timeout is its own state.** The lock staying busy says nothing about the command it guarded, so every caller reports it as `UNKNOWN box_load_lock` with exit 3 and the command never runs. It is never a red gate.

## Who takes it

- `tests/_lib/cpu_burn.py` holds it exclusively for the whole burn. If it times out it exits 3 before starting any burner and prints the holders (`--lock-timeout-minutes` sets the wait).
- `skills/_lib/load_run/check.py`, `/issue-finish`'s load run, takes it exclusively for its burn and never waits: one look, and a held lock skips the run (`LOAD_RUN=skipped reason=another lane is gating (...)`). An unreadable lock state is `LOAD_RUN=unknown`.
- `tests/run_acceptance.py` holds it shared for the whole run. A timeout ends it with an `UNKNOWN  box_load_lock` line naming the holder and exit 3: no check ran, so nothing failed.
- A gate in another repo wraps its command:

```
E:/automation/fleet-config/.venv/Scripts/python.exe E:/automation/fleet-config/skills/_lib/box_lock.py run --mode shared --repo <name> -- <gate command>
```

`run` exits with the command's own code, or 3 (`UNKNOWN box_load_lock`, the command did not run) when the lock was not free in time. `box_lock.py status` lists the live holders.

## Port guard: gates queue for ports

Several lanes gating at once can use up the machine's ephemeral TCP ports, and then every local web app stops answering ([recurring-gotchas.md](../standards/recurring-gotchas.md)). So `gate_evidence.py run`, once its [cheap checks](gate-evidence.md) pass, takes a **gate slot** before it hashes the tree and starts the command (`skills/_lib/port_sampler/guard.py`). It waits while either setting is exceeded:

| Setting | Value | The gate waits while |
|---|---|---|
| bound | app-launcher's "Max gates at once on this PC"; `MAX_GATES` (2) when it cannot be read | that many gates already run through the helper |
| threshold | `PORT_LIMIT_PERCENT` (50), a constant in that file | more than this share of the dynamic TCP range is in use |

The slots use this lock's markers, tickets, arrival order and pid probe, with a counted acquire (`limit`), in their own folder `gate-slots/`. They are not in `box-load-lock/` because an acceptance run started by the helper takes that lock itself: with a burn queued in between, the run would wait for the burn and the burn for the run's own wrapper. A dead holder or waiter is dropped on the next look.

How many workers the running gates may use together is a separate limit ([gate-evidence.md](gate-evidence.md), "One worker limit for all gates").

A gate that would wait may run on another machine instead ([gate-evidence.md](gate-evidence.md), "Running on a gate host"), at the start or later, when a host frees while it waits; it then takes no slot. The bound is read once, when the gate starts.

A waiting gate prints a line at once and then every minute, naming the holders or the port reading, so it never looks like a hang. A gate waiting for ports keeps its place in the queue and holds no slot. One state line on stderr ends the wait, and the gate starts in every case:

- `PORT_GUARD=ok`: a slot was free and port use was under the threshold.
- `PORT_GUARD=unknown`: a slot was free, but port use could not be read (always so off Windows), so only the bound applied.
- `PORT_GUARD=timeout`: still over a limit after `MAX_WAIT_MINUTES` (45). The gate starts anyway and counts as running for those behind it. A slot folder that cannot be read counts as held and ends here too.
- `PORT_GUARD=nested`: a gate that already holds a slot started this one (`FLEET_GATE_SLOT`), so it does not wait for its own parent.

The wait never changes the gate's result, is not in its recorded seconds, and does not count against `--timeout-s`. The reading counts distinct local ports in the TCP table, `TIME_WAIT` included, against the range `netsh` reports. It leaves out bound but unconnected sockets, so it is a floor. A run started without the helper is not queued. The guard only reads: it changes no machine setting.

## Scheduling rule

The lock is the backstop; the chief's dispatch brief is the schedule. A brief that asks for a burn proof also tells the lane to hold the proof while another lane is gating (see the chief skill's `dispatch-brief.md`).
