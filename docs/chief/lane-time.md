# Lane time (where the time of a lane goes)

A speed change is judged by a measure taken before it and after it with the same method. `skills/_lib/lane_time/cli.py` is that method. It reads this machine's records and changes nothing.

## Measure, fix, measure

1. **Measure** before touching anything: `--out <folder>` keeps the report and the per-lane data.
2. **Fix** one thing that the report ranks as costing time.
3. **Measure again** once enough lanes have run on the fix, with the same window length and the same `--repos`, and compare the two reports. A window that mixes runs from before and after the fix says nothing.

```powershell
$py = '.venv/Scripts/python.exe'   # from the fleet-config checkout
& $py skills/_lib/lane_time/cli.py --out <folder>                       # last 14 days, six busiest repos
& $py skills/_lib/lane_time/cli.py --since <YYYY-MM-DD> --until <YYYY-MM-DD> --repos app-launcher,fleet-config
& $py skills/_lib/lane_time/cli.py --public                             # safe to paste into an issue
```

`--public` carries no path, hostname or session id, and names tests by file name only; it still names repos, so drop a private repo with `--repos` before posting. `raw.json` under `--out` is machine-local and is never committed. Exit 3 means no lane was found.

## Method

- A **lane** is a Claude Code session whose first prompt runs an issue skill, in a transcript of at least 300 kB. It ends shortly after its merge.
- Every moment of a lane has **one** activity, so overlapping work counts once. A wait on a background run counts as that run. Idle time is left out of the shares.
- **Verification** is the local gate, e2e, targeted tests, baseline refresh, Mac check and CI.
- **Red rate** comes from the recorded gate outcomes (`lane-events.jsonl`), which name a checkout by hash: a run in a checkout that is neither a repo's primary folder nor a measured lane's worktree has an unknown repo.
- **Slowest stages** come from the unit ledger, each repo's `verify-progress-history.log` and the gate logs saved in session temp folders. CI history comes from `gh run list`.

## What limits a comparison

A source that cannot be read is reported as `unknown`, never as zero. The sources also expire, so an old window measures less than it did at the time: phase histories keep each repo's last 20 runs, recorded gate outcomes 30 days, and saved gate logs go when temp folders are cleaned. Save each report with `--out` when it is taken rather than re-measuring the past. Lanes on other machines and other harnesses are not measured.
