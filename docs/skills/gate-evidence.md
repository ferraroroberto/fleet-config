# Gate evidence (a green bound to the tree it ran against)

`skills/_lib/gate_evidence.py` replaces "green this session" (a remembered pass) with a pass bound to a content hash of the whole working tree. `run --label <L> -- <argv>` runs the gate itself (so the exit code is observed, not reported), hashes the tree before and after, and records `{cmd, exit, wtree, utc}` only when the two agree; a tree that changed mid-run, or an unhashable one, drops any earlier record for the label instead of leaving a stale pass. `check --label <L> [--expect-cmd]` prints exactly one of `FRESH` / `STALE` (changed paths named on stderr) / `MISSING` / `UNKNOWN`. The hash copies the index (`rev-parse --git-path index`, so linked worktrees work) to a temp file, points `GIT_INDEX_FILE` at it, and runs `git add -A` + `git write-tree`: the real index is never touched, committing identical content stays `FRESH`, any edit or new untracked non-ignored file goes `STALE`, ignored files (`.env`, `.venv`) never count. Evidence lives at `rev-parse --git-path gate-evidence.json`, outside the working tree and per worktree. `GIT_INDEX_FILE` has no `-c` form, so `git_run.run_git` gained a keyword-only `extra_env` that layers under `git_env()` — `GIT_OPTIONAL_LOCKS=0` cannot be dropped. Consumers: `/issue-finish` step 3 runs the gate through `run --label gate`; step 3c's no-double-run, step 5's skip-the-CI-wait and `/e2e`'s dedupe rule each ask `check`, and `/e2e` records its slice as `e2e-<tier>`. Anything but `FRESH` means re-run once or watch CI — it fails closed. `check-red --label red` is the inverse question for a bug fix: `run` also records a failing exit, and `check-red` prints `RED` only when that record failed (not exit 0, not 127 "never started") on a tree other than the current one, i.e. the new test was seen red before the fix; `NOT_RED`, `SAME_TREE`, `MISSING` and `UNKNOWN` all fail closed, and `pr_body/check.py` turns them into the `red-first` rule. Each `run` also logs one gate event (label, exit, a hash of the working tree) for the [lane log](../chief/lane-log.md), which counts a lane's reds from them; a failed write never changes the gate's result. Tested end to end against temp repos and a linked worktree (`tests/e2e/test_gate_evidence.py`).

## The cheap checks before the queue

`run --label gate` first does the part of a gate that takes seconds (`skills/_lib/gate_cheap/checks.py`), so a lane does not wait minutes for a slot and then fail on a lint. It runs in the repo being gated, whatever the gate command is, so every repo that gates through the helper has it with nothing to adopt:

- **byte-compile** of the Python files that differ from the default branch or are untracked, except under a `fixtures` folder;
- **the fast ratchets** the repo's `.fleet.toml` enables, with the repo's own interpreter and its own scripts or installed package. The list is `FAST` in that file. `security`, `personal_data`, `design_lint`, `clean_tree`, `test_value` and `untrack_pull` are left to the gate: they are slow, start something, or need the gate's own run.

One `GATE_CHEAP=` line on stderr ends it:

| State | Meaning | Then |
|---|---|---|
| `pass` | every check passed | the gate queues |
| `none` | nothing to check | the gate queues |
| `unknown` | nothing failed, and the checks under `not_confirmed=` did not answer | the gate queues and settles them |
| `fail` | the checks under `failed=` found something, printed above the line | the run ends with exit 1: no slot, no gate host |

A failure is recorded like an early stop (below), so `check` answers `MISSING` and nothing ships on it. The lane log keeps it under the label `gate-cheap`, apart from the full gate's runs and times. The full gate is unchanged: it runs all of these checks again and is the only merge verdict. `run --no-cheap` goes straight to the queue, for a finding the repo's own gate does not enforce.

The static ratchet can sort imports in place. The line `the static ratchet edited files in place, commit them:` then names the files, and the gate runs on the edited tree. A gate started by another gate, and any other label, has no cheap checks. Tested in `tests/unit/gate_cheap/test_gate_cheap.py`.

## One full gate per lane

A lane fixes with the failed and affected tests, run directly, and gates once at the end. A direct run takes no gate slot. In this repo that is a test file run on its own, or `FLEET_GATE_ONLY=<unit>[,<unit>]` with `tests/run_acceptance.py`, using the names after `FAILED UNIT`.

`run --label gate` holds a lane to that. It refuses, before the cheap checks and the queue, when the last recorded run of the same command already judged exactly this tree, pass or fail. Nothing runs, the record stays as it is, the exit is 6 and the last line is `EVIDENCE=refused label=gate reason=already_judged verdict=passed|failed`. Exit 6 is neither a pass nor a red gate: `check` still gives the answer.

- **`run --flake-check` repeats the same tree on purpose**: a failure that looks like a flake, a failure whose cause was outside the tree (a full disk, a missing package), or an independent reviewer's own run.
- **A run that reached no verdict may be repeated without a mark**: the cheap checks stopped it, the box lock stayed busy or a check was not confirmed (exit 3), it timed out (124), never started (127) or was killed. So may a pass whose Mac nightly state is still `unknown`, and a tree that could not be hashed.
- **A gate narrowed by `FLEET_GATE_ONLY` is refused under this label** (`reason=narrowed`), marked or not, because its pass would stand for the whole gate.
- Only the label's last record counts, so a tree gated, changed and changed back can be gated again. Other labels and a gate started inside a gate are never refused.

Tested in `tests/unit/gate_cheap/test_gate_cheap.py`.

## Waiting for a gate slot

`run` first queues until few enough other gates run and enough TCP ports are free, printing what it waits for and one `PORT_GUARD=ok|unknown|timeout|nested` line on stderr. The tree is hashed after the wait, so an edit made while queued does not void the evidence. The rules and the two settings are in [box-load-lock.md](box-load-lock.md).

## The stage marker

While a gate runs, `gate-inflight/<pid>.json` in the hooks-state folder holds `pid`, `repo`, `label`, `started` and `phase`. `phase` is `cheap` while the cheap checks run, then `queued` once the gate asks for a slot or a host. It stays `queued` for the rest of the run, so whether the gate is waiting or running is read from the slot files and the stage keys. `run` gives the command that file's path in `FLEET_GATE_STAGE_FILE`, and a runner calls `fleet_core.gate_stage.stage(name, index, total)` as each stage starts, which adds `stage`, `stage_index` (from 1), `stage_total` and `stage_started`.

- **No stage keys means the stage is unknown:** the gate is still queued or in its cheap checks (`phase` says which it reached), its runner never writes one, or it runs on a gate host.
- **It never changes the result.** With no marker named the helper does nothing. A failed `phase` or stage write is logged as a warning, and the earlier value is dropped where the file can still be written, so a reader is not left with a finished one.
- **The runner keeps the path to itself** (`gate_stage.take()`), so a run its own checks start cannot write this gate's stage.

`tests/run_acceptance.py` has up to three: `fast units`, `slower units` (`units` on a machine with no fast tier) and `closing checks`. They are the blocks it really runs in: ratchets and test suites run side by side inside a block, so there is no ratchet stage. Tested in `tests/unit/repo/test_gate_stage.py`.

## Running on a gate host

`run --label gate` can run the gate on another machine instead of here (`skills/_lib/gate_remote/`). app-launcher's Settings > Chief decide it, read once per gate from `GET /api/board/chief/settings`:

| Setting | Effect |
|---|---|
| Run gates on other machines: Off | every gate runs here |
| When this PC is busy | a gate that would wait for a local slot goes to the first free host |
| Always | a host is asked first, also when a slot is free |
| Gate hosts | the machines asked, in order; the `mac` host known only from `MAC_PREMERGE_HOST` comes last |
| Max gates at once on this PC | the slot limit, for every mode |

A setting that cannot be read or used keeps today's value (off, 2 gates) and prints a `GATE_SETTINGS ... default: <why>` line.

Only the repo's own gate is sent: the label is `gate`, the repo has a `[ci.remote_gate]` table, and the run reports no per-unit history (`--units`, `run_acceptance.py`) and has no `--timeout-s`. A gate started inside a gate stays with its parent. The host runs the commands of that table, not the command passed to `run`; how a host works and how to add one is project-scaffolding's `docs/testing/remote-gate-hosts.md`.

Every gate-bearing repo has the table. One whose gate cannot run off this PC has only `skip_reason = "..."` in it, and the route line prints that reason. A repo is also kept here while a ratchet it enables is in neither `commands` nor `not_run`, and the line names the ratchet, so one added later is never silently missing from a remote pass.

**A queued gate asks again.** When every host was busy or unreachable and the gate waits for a local slot, it asks each host every 30 seconds whether it is idle (one short SSH command) and goes to the first that is. If another gate gets there first, it returns to its old place in the queue, with the time already waited counted. After any other unknown it stays here. The tree is hashed again when it leaves, so an edit made while queued is what the host tests.

- **A pass or a fail** counts only for exactly the tree hashed here. A fail is a red gate, with the end of the host's log on stderr.
- **Unknown** is never a result. A host that is busy, unreachable or not set up is skipped for the next one; any other unknown (a tree mismatch, a run past its time) ends the search. The gate then goes to the normal queue here.
- **Two things still run here after a host's pass**: each ratchet the table lists in `not_run` (the personal data ratchet's terms never leave this PC), and the probe fake ratchet where the repo enables it, because the Mac nightly line below is read from its output. If one does not pass, the whole gate runs here.

Every decision prints one `GATE_ROUTE=<alias|local> ...` line on stderr. The record gains `where` (the alias, or `local`), and for a host `not_run` (stages and tests it did not run), `skipped` (its own count, `unknown` when no pytest run reported) and `ran_here`. `check` accepts such a record like any other and names the gaps on stderr: `where=<alias> not_run=<n>`, then one `NOT_RUN=` line each. A host's address is never printed or recorded. Tested in `tests/unit/gate_remote/test_gate_remote.py`.

### Where gates ran

Every run of the helper, local or routed, adds its host, tree, wall time (without the queue), exit and the stages a host left to this PC to the [lane event stream](../chief/lane-log.md), which keeps 30 days. A failed write is reported on stderr and never fails the gate.

- `check` ends with `GATE_HOST=<alias|local|unknown> wall=<s>s` on stderr. `/issue-finish` puts that line in the PR's Validation section. `unknown` is a record from before the host was kept.
- `gate_evidence.py history --since <YYYY-MM-DD>` prints the runs and the median time per host, and the merges that relied on each: a merge counts for the host whose gate passed exactly its tree. `unmatched` means no logged gate passed that tree, never that the gate was local.

## The Mac nightly line

The probe fake ratchet (project-scaffolding's `docs/ratchets/testing/probe-fake-ratchet.md`) prints `MAC_NIGHTLY: unverified (...)` when a branch's diff touches a declared probe module: per-platform fakes passed, no Mac ran. That is a state beside the gate result, never part of it. `run` passes the command's stdout through unchanged, reads it for that line and keeps what it saw beside the label's record, including for a run whose pass is not recorded. `mac-nightly [--label gate]` answers `MAC_NIGHTLY=unverified` followed by `**Mac nightly:** unverified (<paths>)` (the line a finish report and PR body carry), `MAC_NIGHTLY=none` (claim nothing; there is no "verified"), or `MAC_NIGHTLY=unknown` (exit 2): a repo that enables `[probe_fake_ratchet]` whose gate output was never read, was not read to its end, came from a failed run or belongs to another tree. For a gate that ran on a host, the line is read from the probe ratchet run here. A repo that does not enable the ratchet is `none` without any record, since nothing there prints the line. `pr_body/check.py` holds the PR body to the same answer.

## A partly run suite

A suite that passed some checks and skipped others (a missing fixture, a privilege this account lacks) exits `PARTLY_EXIT` (4, `tests/_lib/check_harness.py`). That is its own state, never a pass or a skip: the gate prints `PARTLY RUN  <unit>` and counts it in the `Partly run:` column of its summary line, the unit's ledger row has `status: partly`, and `gate_evidence run` lists it under `partly_run` in the record, adds `partly_run=<n>` to its `EVIDENCE=` line and names it beside `check`'s `FRESH`. It does not fail the gate. A suite that ran nothing is still a skip.

## The fast tier and the early stop

`tests/run_acceptance.py` runs its units in two blocks. The fast tier is every unit whose recorded median is 10 seconds or less over its last 20 gate runs that did not fail, read from the per-unit ledger below; `tests/acceptance/run_history/fast_tier.py` works it out at the start of each run, so no list of fast units exists to maintain. Everything else follows, a unit with no recorded time included. A machine with no ledger has no fast tier and runs the units as listed.

- **A red fast unit stops the run after the fast tier.** The whole tier still runs, past a unit that raises too, so the closing `EARLY STOP` and `FAILED UNIT` lines name every fast failure. The temp folder, global git config and runtime write checks around the run still close it; the two checks that judge a whole run (clone spawn parity, test value) do not run.
- **An early stop is a failure, never a pass.** The runner exits 1 and leaves its reason in the file named by `FLEET_GATE_EARLY_STOP`. `gate_evidence run` then records a failure with that reason in `early_stop`, whatever the exit code was, and ends its line with `result=failed,early_stop`. `check` answers `MISSING` for such a record on every tree, so `/issue-finish` never ships on it. A merge needs a full run.
- **`run_acceptance.py --no-fail-fast` runs everything**, for diagnosis. The weekly burst's fresh-clone run and `clone_baseline.py refresh` always pass it, because they measure every unit. A run narrowed by `FLEET_GATE_ONLY` has no fast tier.

## The parallel run

Inside each of the two blocks the units run side by side in worker processes (`tests/acceptance/run_history/parallel.py`), slowest first by recorded median; a unit with no recorded time starts early, since it may be the longest. A worker is a process, not a thread, because the checks patch the environment, `sys.stdout` and `subprocess` in place.

- **Each worker has its own temp folder and its own hooks-state folder** (`hooks/state/gate-run/w<N>`), so a leftover folder still names its unit and two units never meet there.
- **Units that share something else run one at a time**, in a serial lane beside the others. They are declared, each with its reason, in `tests/acceptance/run_history/shared_state.py`. A new unit that writes outside its temp folder or binds a port it picked earlier needs a row there; a row that names no unit stops the run.
- **The checks around the run stay serial and last**: temp folder leaks, the global git config, clone spawn parity, the test value ratchet and the runtime write probe.
- **The worker count** is two for every three cores, at most 8, scaled down by how busy the CPU is when the run starts, to a quarter of the cores on a full machine and never under 2. A load that cannot be read counts as a full machine. `--workers N` sets it. While another gate holds worker tokens the load is not read: the shared limit below does the scaling.
- **The output is the serial run's**: each unit's lines, unit report rows and spawn counts come out whole and in the listed order, however the units finished. A finished unit's lines can wait for an earlier one, so while they do the run says on stderr, once a minute, how many units finished and which are running.
- **A worker that dies fails the unit it was running**; it is replaced and the other units still run.
- **`run_acceptance.py --serial` runs every unit in one process**, one after another, to tell a clash between units from a real failure. A run narrowed by `FLEET_GATE_ONLY` is always serial.

Tested in `tests/unit/unit_history/test_parallel_run.py`.

## One worker limit for all gates

Two gates may run at once, and together they run at most two workers for every three cores (10 on 16 cores). `gate_evidence.py run` puts every gate that holds a slot under this limit (`skills/_lib/gate_workers/`); the number of gates at once is a separate limit and does not change.

- **A worker runs only while it holds a token.** A token is an OS lock on one of the files in `<hooks state>/gate-workers/`, so there are never more than the limit, and a gate that dies gives its tokens back at once.
- **Each gate has a share**: the limit divided by the gates allowed at once. It may hold more while no other gate is short of its share, so a gate on its own is not slowed by a neighbour that is not there.
- **This repo's gate** takes a token for each unit and gives it back when the unit ends, so the split follows the other gate within a unit's length.
- **A gate that runs `pytest -n`** gets a small pytest plugin (`gate_workers/on_path/fleet_gate_workers.py`), named in `PYTEST_PLUGINS`, when its repo's `.venv` has pytest-xdist. Nothing to adopt. The plugin lowers the worker count to the tokens it gets and holds them until that pytest ends, since xdist cannot change the count later. It waits up to 15 seconds for its share, then starts with what it has, and never starts with none. It prints `GATE_WORKERS=<n> asked=<n> limit=<n> waited=<s>s`.
- **Not counted**: a serial stage, which has no workers, a gate started without the helper, and what a worker starts itself, which its token covers.
- **`GATE_WORKERS=unknown`** means the tokens could not be read or written. The gate then runs outside the limit, and says so.

Tested in `tests/unit/gate_workers/test_gate_workers.py`.

## Per-unit run history

`run --units` (implied when the command runs `run_acceptance.py`) also records how each unit of the gate did, so a unit's time, outcome and process spawns can be compared across runs. The gate reports to temp files named by `FLEET_GATE_UNIT_REPORT` and `FLEET_GATE_SPAWN_REPORT`: `tests/acceptance/run_history/unit_report.py` writes one line per unit (a check function or a standalone suite file, never one `check()` call) and publishes the running unit in `FLEET_GATE_UNIT`; `skills/_lib/unit_history/spawn_probe/sitecustomize.py`, on `PYTHONPATH` for the run, counts every `subprocess.Popen` in any Python process of the gate's tree under that unit. Afterwards `unit_history/ledger.py` (this repo's ledger location over the vendored `unit_history/unit_ledger.py`) appends one `unit` row per unit and one `run` row to `<hooks state>/gate-unit-ledger.jsonl` (gitignored with the rest of `hooks/state/`): run id, UTC time, label, the tree hash the run started on, status (`pass` / `fail` / `skip`), seconds and spawns, plus, for a failed unit only, `output`: the last 8,000 characters of what it printed on stdout and stderr (or the traceback it raised), so a red unit can be diagnosed from the ledger without a manual repro. The child also gets `FLEET_GATE_WTREE`, the tree hash the run started on. `FLEET_GATE_ONLY=<unit>[,<unit>]` makes the dispatcher run and report only those units, which is how a new test's red-before-fix record is taken on the pre-fix tree. With `FLEET_GATE_COVERAGE_REPORT` and `FLEET_GATE_COVERAGE_ROOT` set, the probe's coverage half records the lines each unit ran in files under the root (`sys.monitoring`, each line reported once per unit); the weekly burst uses it to build the coverage map. The spawn figure is a floor: a child started with `-I`/`-S` or a scrubbed environment is not seen. A ledger write failure is reported on stderr and never changes the gate's exit code. `python skills/_lib/unit_history/cli.py summary [--runs N]` prints counts and seconds for the last N runs: total seconds, spawns, unit count, the failing units, and the per-unit medians of the top 20. Tested in `tests/unit/unit_history/test_unit_history.py`.

`run --timeout-s <S>` ends the command's whole process tree once it has run `S` seconds and exits 124, so a caller can tell a run that never finished from a pass or a plain fail; the weekly burst uses it for its leg ceiling. Inside the gate, each standalone suite file gets the same bound from `tests/acceptance/shared.py` (`SUITE_TIMEOUT_S`, 60 minutes): a suite still running then has its tree ended and fails with that reason, so one stuck suite cannot hold the gate open with no output. A suite that arms `CheckHarness.arm_stall_dump` (today only the three `test_branch_residue` suites, after 1200 s) writes every thread's stack to a temp file that outlives that tree kill; the gate prints its path and head under the suite's result, and keeps the file only when a dump was written.
