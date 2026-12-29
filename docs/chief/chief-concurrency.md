# Chief concurrency checklist

Check new or changed chief orchestration code against this list before it ships: `skills/_lib/chief/`, `chief_ops.py`, `chief_plan.py`, `chief_managed.py` and `hooks/chief_*.py`. The chief runs as many short processes (CLI verbs, hooks, waiters) beside live lanes, so any state, lookup or test can meet a second caller. Answer each item for the diff. "It does not apply" is an answer; an unchecked item is not.

## Shared state under locks

- [ ] Every read-modify-write of a state file loads, changes and writes inside one `state_lock(path)`, and publishes with `write_rows` or another atomic replace (`skills/_lib/fleet_core/state_rows.py`). `chief_plan.update` and `heal.update_ledger` are the shape to copy. Use that lock; do not hand-roll one.
- [ ] A decision that depends on the file is made inside the same lock as the write. A value read before the lock is stale by the time it is used.
- [ ] A file that exists and cannot be read is `unknown` and is not written over. `read_rows` returns an empty mapping for a bad file, so a writer that must keep existing rows uses `read_rows_checked` or a loader that raises.
- [ ] Nothing slow runs while the lock is held: no `gh`, `git`, HTTP call or other process. Waiters give up after `LOCK_TIMEOUT_SECONDS` (5 s). Do the slow work first, then take the lock and check the state again.
- [ ] The `TimeoutError` of a busy lock has a stated outcome. It is a subclass of `OSError`, so an `except OSError` around the write catches it too: log it, and never report the write as done.
- [ ] No loop releases a lock and takes it straight back. `state_lock` has no queue, so a waiter can lose every round. A lock held for long or re-taken often needs fair queueing, as `skills/_lib/box_lock.py` has ([box-load-lock.md](../skills/box-load-lock.md)).
- [ ] A lock held briefly finishes well inside `STALE_LOCK_AFTER_SECONDS` (30 s): past that age `state_lock` reclaims it unless the holder is confirmed alive. A lock held for long counts a holder it cannot probe as held and reclaims only one confirmed dead, as `box_lock.py` does.
- [ ] An item that exactly one reader may handle is claimed by an atomic rename, one file per item ([chief-mailbox.md](../chief-mailbox.md)).
- [ ] If two processes can run the same action, name what stops the second one. A `threading.Lock` stops nothing across processes. An action whose outcome is unconfirmed (a dispatch, a send) is not repeated blind.

## Single-flight lookups

- [ ] A cache filled from a thread pool computes each key once. `if key not in cache: cache[key] = lookup(key)` lets two threads that both miss run the lookup twice. Hold a per-key lock across the check and the set, and guard the table of locks itself, as `_once` in `skills/_lib/branch_residue.py` does.
- [ ] A failed lookup returns `unknown`, never an empty or passing answer.
- [ ] The number of `gh`, `git` and HTTP calls is a fact about the input, not about thread timing. The spawn budget fails a unit whose count rises ([ratchets.md](../ratchets.md)).
- [ ] A test holds the first lookup open until a second caller arrives (a barrier with a short timeout) and asserts one run. It fails without the lock. `tests/unit/repo/test_branch_residue.py` has the pattern.

## Timing-dependent tests

- [ ] A wait takes an injected `clock` and `sleep`, and the test drives them with a fake, as `box_lock.held` and `FakeClock` in `tests/unit/repo/test_box_lock.py` do. No assertion bounds wall-clock time that a loaded box can overrun.
- [ ] Threads and processes are ordered by an `Event`, a `Barrier` or a readiness file, never by a fixed `sleep`. Every wait has a generous timeout, and the test asserts the signal arrived before it reads what the signal guards.
- [ ] A watchdog or stall window counts from fixture readiness, not from process launch (`tests/_lib/readiness_clock.py`).
- [ ] A child process is reaped before its temporary directory is removed.
- [ ] The test sets every environment variable its result depends on, so an attended run and a scheduled run agree.
- [ ] A race fix is proven by a test that fails on the old code through one of these seams. A CPU burn (`tests/_lib/cpu_burn.py`) is only for a race whose cause no seam reaches.
- [ ] An intermittent unit is fixed, not rerun: one open flake keeps every lane's gate red. The fix commit carries `Flake-Fixed: <unit>`, so one later pass closes it.
