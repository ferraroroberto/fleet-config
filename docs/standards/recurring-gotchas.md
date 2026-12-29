# Recurring gotchas

The full entries behind `global-CLAUDE.md`'s "Recurring gotchas" list, which keeps one rule per entry under the same title and points here. Section markers such as *(Claude Code only — skip on other agents)* keep their meaning.

## Git Bash strips backslashes in `settings.json` commands *(Claude Code only — skip on other agents)*

Claude Code executes `settings.json` commands (statusLine, hooks) through **Git Bash**, which treats `\` as an escape — Windows paths in command strings must use **forward slashes** (`C:/Windows/...`) or they silently mangle (`C:\Windows` → `C:Windows`). Codex invokes the Python hook modules directly (no Git Bash, no `run-hook.ps1` shim). Working command form:

```
C:/Windows/System32/WindowsPowerShell/v1.0/powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -File C:/Users/rober/.claude/<script>.ps1
```

## A trailing backslash before a closing double-quote escapes it, not closes it

In Git Bash, `\"` inside a double-quoted string is an escaped literal `"`, not a quote-closer — a Windows path argument that ends in a bare backslash right before its closing `"` (e.g. `"E:\automation\foo\"`) never actually closes that string. Quote parity then shifts for the rest of the command, and a later quoted argument lands unquoted with its own backslashes silently stripped — the symptom shows on the *second* path, the defect is the trailing backslash on the *first*. Never end a double-quoted Windows path argument with a bare trailing backslash — drop it or use a forward slash.

## Windows PowerShell in spawned commands (any agent)

- **Avoid `pwsh`** — the PATH `pwsh` is a 0-byte WindowsApps reparse stub that fails non-interactively. Use the absolute path `C:/Windows/System32/WindowsPowerShell/v1.0/powershell.exe`.
- **Never call native `cmd.exe /c` from Git Bash.** MSYS rewrites the single-slash switch to `C:/`, so cmd opens interactively and never runs the command. Use the PowerShell tool/absolute `powershell.exe` path; if Bash must call cmd, the MSYS-safe spelling is `cmd.exe //c`.
- **PowerShell scripts reading the agent's stdin JSON** read the whole stream explicitly — `$input` is unreliable across the shell → powershell.exe pipe — and **as UTF-8 on both legs**: `[Console]::In` decodes with the OEM code page (ibm850) and `$payload | python` encodes with `$OutputEncoding` (us-ascii in 5.1), so every non-ASCII codepoint arrives as `?`. Use `(New-Object IO.StreamReader([Console]::OpenStandardInput(), (New-Object Text.UTF8Encoding $false))).ReadToEnd()` and set `$OutputEncoding` to the same BOM-less encoding before piping on; avoid changing the console's code page through `[Console]::InputEncoding`, which needs a console a windowless hook may not have and alters the shared console. One exception, same page only: 5.1 writes a piped native child's stdin through `Console.InputEncoding`, which on a code-page-65001 console (what a pwsh 7 parent hands down) prepends a UTF-8 BOM that `json.loads` rejects, so a hook spawned under such a console read `{}` and failed open (Claude Code itself spawns hooks on an OEM-page console, so its live sessions were unaffected) — `run-hook.ps1` swaps in the BOM-less UTF-8 instance only when the page is already 65001. The Python side decodes `sys.stdin.buffer` as `utf-8-sig` too, since piped text stdin defaults to cp1252 (see `hooks/run-hook.ps1`, `_lib.read_stdin_json`). When the command only forwards stdin to Python, skip the pipe: `& python.exe hook.py` with no pipeline input inherits the raw stdin bytes, in 5.1 and PowerShell 7 alike (`hooks/agents/copilot/fleet-context-filter.json`; Copilot CLI runs its `powershell` hook key under PowerShell 7 — verified live on 1.0.83 — where the old pipe gave cp850 mojibake instead of `?`). Output has the mirror problem: `Write-Host` and native-command capture use the console code page, so a script printing non-ASCII writes UTF-8 bytes to `[Console]::OpenStandardOutput()` (see `statusline-command.ps1`). Never set `[Console]::OutputEncoding` from a child of an agent's terminal — it changes the shared console's code page.
- `[math]::Round(x) + '%'` parses as arithmetic and throws — cast first: `[string][math]::Round(x) + '%'`.
- **Keep `.ps1` files that 5.1 runs ASCII-only.** Windows PowerShell 5.1 reads script source in the ANSI code page (Windows-1252 here), so an em-dash, arrow or smart quote is mis-decoded and breaks a string terminator further down; the script dies with a misleading "missing terminator" or "missing closing brace". PowerShell 7 reads UTF-8, so the same file works when tested under `pwsh` and fails only on the 5.1 path that hooks and the status line use. Use `--`, `->` and straight quotes; a check for any character above 127 in `*.ps1` catches it before push.
- **The absolute `powershell.exe` is 5.1, not 7.** PowerShell 7-only parameters and operators (`-SkipCertificateCheck` on `Invoke-RestMethod`/`Invoke-WebRequest`, `??`, the ternary) fail there. A health probe that swallows the parameter error in a catch-all reports every healthy service as down at once; when every target fails together, suspect the probe first, and never let a catch-all turn a tooling error into a service verdict. Use the PowerShell tool (PowerShell 7) for PS7 syntax.

## PYTHONPATH for out-of-tree Python scripts

`& .\.venv\Scripts\python.exe <script-outside-project>` importing project packages fails with `ModuleNotFoundError` — Python sets `sys.path[0]` to the *script's* dir, not CWD, so `cd`-ing in doesn't help. Prepend `$env:PYTHONPATH = (Get-Location).Path;` (Windows) / `PYTHONPATH=$(pwd)` (POSIX). Better when the script can live in-tree (gitignored scratch is fine): `& .\.venv\Scripts\python.exe -m <module.path>` from the repo root — `-m` adds CWD to `sys.path`, no env var.

## Windows Python: UTF-8 stdout under capture

Piped/redirected stdout makes Python fall back to cp1252, so emoji/box-drawing `print()` throws `UnicodeEncodeError` and exits 1 — even though it works in a real terminal. Set `$env:PYTHONUTF8 = "1"` under capture; durable code fix: `sys.stdout.reconfigure(encoding="utf-8")` (and stderr) at entry points.

**The silent variant, when the reader decodes UTF-8:** characters cp1252 *can* encode don't throw. They leave as cp1252 bytes (an em dash becomes `0x97`), and a UTF-8 reader shows U+FFFD. stderr's `backslashreplace` handler turns everything else into `\uXXXX` text. That is how hook refusals reached Claude Code garbled whenever the session lacked `PYTHONIOENCODING`. `_lib.block()` and `_lib.warn()` now write Claude-bound plain text as UTF-8, reconfiguring the stream just before exit.

**The inverse, in any process that sets `PYTHONUTF8`:** `subprocess.run(..., text=True)` decodes the *child's* output as UTF-8, but native Windows console tools (`schtasks`, `netsh`, `sc`, `tasklist`, `wmic`, `reg`, `ipconfig`, …) emit the OEM code page (cp850 here), which is not valid UTF-8. It doesn't raise — `proc.stdout` comes back empty/`None`, so an `if not proc.stdout: return None` guard reads it as "the query failed" and the feature degrades silently. Pin decoding at every such call site — `encoding="oem", errors="replace"` (`replace` so one odd byte costs a character, not the whole feature) — never inherit `text=True`'s ambient locale. Reproduces only *inside* the app: from any terminal there is no `PYTHONUTF8`, so identical code looks healthy.

**Corollary:** a helper that returns `None` on failure must **log** the failure — a dead query must never be indistinguishable from a quiet system.

## Browser automation must not look like a bot

Automation against a third-party site must present as a real human Chrome session (past captchas on detection; social platforms risk account lockouts):

- Strip the automation infobar: `ignore_default_args=["--enable-automation", "--enable-blink-features=IdleDetection"]`.
- `navigator.webdriver` must read `undefined` — `add_init_script` with `Object.defineProperty(navigator, 'webdriver', {get: () => undefined});` (not just a CLI flag).
- Real Chrome (`channel="chrome"`), not bundled Chromium.
- Persistent profile, viewport 1280×900, `--disable-blink-features=AutomationControlled`.
- Also `--disable-features=Translate`, `--no-default-browser-check`, `--no-first-run`.
- `chromium_sandbox=True` on `launch` / `launch_persistent_context` — Playwright's default (`False`) injects `--no-sandbox`, which pops Chrome's *"the `--no-sandbox` flag you are using is not supported"* infobar, itself a bot tell.

**Single source per project:** launch kwargs + init-script live in one helper (e.g. `config/chrome_launch.py`, `automation/browser.py`); every module imports it — never re-inline launch args. If the user reports a captcha or "unusual activity", suspect a stealth regression first.

**Narrow first-party screenshot exception:** when the target is one of our own local apps and the only output is a screenshot, the launch is exempt from the stealth profile and may use Chrome Headless Shell. The shared map renderer prefers it and falls back to full Chrome; a headed visual gate or capture engine promising user-Chrome pixel fidelity may deliberately retain full Chrome. Does not apply to third-party sites or logged-in browser automation. For an agent-controlled loopback HTTPS context, use `ignore_https_errors=True` (Playwright) or `--ignore-certificate-errors --test-type` (Chrome CLI), scoped only to `localhost` / `127.0.0.1` / `::1`. Read `browser_scheme` + `webapp_port` from `hooks/projects.toml`; do not guess the protocol.

**Browser URL:** tooling that cannot set a per-context certificate bypass — including the user's normal Chrome — opens `https://$FLEET_BROWSER_HOST:<webapp_port>` so the Tailscale certificate hostname matches. `FLEET_BROWSER_HOST` is the hostname only and stays in the agent's environment, never committed; plain-HTTP apps use loopback. Do not install a Tailscale leaf in the Windows trust store: trust does not repair its intentional loopback hostname mismatch.

## Shared Chrome profiles: serialize access, never kill a live holder

A persistent Chrome profile allows one live instance; a second launch gets Playwright's *"Opening in existing browser session"* and dies. Never "self-heal" by killing the holder — it's usually a legitimately-running sibling job. **Wait** with exponential backoff (60→120→240→480 s), re-attempting each cycle; raise a precise error only after the schedule (a >15-min holder is hung). On Windows the lock is a live-process kernel object, **not** the POSIX `SingletonLock`/`Cookie`/`Socket` files — deleting those does nothing. Put detect-holder + wait-with-backoff in one helper every session imports; never re-inline a launch-with-retry.

## GitHub's `Closes #N` keyword matches on substrings, not standalone clauses

GitHub's issue-closing parser (`close(s|d)?` / `fix(es|ed)?` / `resolve(s|d)?` + `#N`) matches anywhere in the text, including mid-sentence — "Closes #N findings for …" auto-closed a tracking issue mid-migration. When a PR advances one finding of a multi-PR issue without finishing it, avoid the keyword entirely — "Part of #N", "Addresses one of #N's findings", "Progresses #N" — and reserve the literal `Closes #N` / `Fixes #N` for the one PR that actually finishes the issue.

## Three clocks — normalise to UTC before correlating GitHub state with local logs

`gh` JSON timestamps (`closedAt`, `createdAt`, `mergedAt`) are **UTC**, suffixed `Z`. This host is **`+0200` in summer, `+0100` in winter** (Europe/Brussels — read the offset, never hardcode it). An app-launcher job log's `[h:mm:ss]` prefix is **elapsed since run start**, not a wall clock at all (`fleet-config`'s `skills/_lib/claude_progress.py:282`, off `time.monotonic`); only the `<run_id>` directory name is a local wall-clock stamp, so a line's real time is `run_id + elapsed`. Normalise everything to UTC *before* comparing, and state the conversion in the working notes — getting it wrong fails **silently**, yielding a confidently-wrong story rather than an error.

**The same shape without clocks:** when a claim is "tool X reported the wrong thing at time T", reconstruct what X could *observe* at T. Re-running X now answers a different question and will cheerfully agree with you.

## Subprocess spawns must suppress the console window (Windows)

Any `subprocess.Popen`/`.run`/`.call`/`.check_output`/`.check_call` launching an external executable (ffmpeg, ssh, docker, tailscale, nvidia-smi, clip, a helper script, …) must pass `creationflags=subprocess.CREATE_NO_WINDOW` on Windows — parents with no console of their own (pythonw, a tray app, a scheduled task, a daemon) otherwise flash a new console window per spawn. Default to suppressing; only omit it when the window is meant to be visible (rare — a deliberately-opened interactive terminal).

```python
creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
```
For a long-lived child that later needs `CTRL_BREAK_EVENT` or graceful termination, combine with a process group:
```python
if sys.platform == "win32":
    kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
```
`DETACHED_PROCESS` and `CREATE_NO_WINDOW` are mutually exclusive — never combine them. Repos with 3+ call sites factor this into one `_no_window_flags()` / `NO_WINDOW` helper (see `local-llm-hub/scripts/_lib.py`, `whatsapp-radar/src/subprocess_flags.py`) rather than repeating the ternary at every call site.

## A fleet-wide `git status` sweep strands 0-byte index locks unless it sets `GIT_OPTIONAL_LOCKS=0`

`git status` takes `.git/index.lock` purely to write back a refreshed **stat cache** — an optimisation, not part of producing the output. Measured on this host, and narrower than it is usually stated: of `status --porcelain=v2 --branch`, `diff --name-only HEAD`, `diff --name-only --cached HEAD`, `ls-files --others`, `rev-parse --verify` and `symbolic-ref`, **only `status` takes it** — so a fleet reader that never runs `status` is not a creator, and the `(and diff, and friends)` phrasing carried in older docstrings overstates the surface. `status --porcelain=v2 --branch` holds the lock for **4–6 ms starting ~75% of the way through a ~30 ms run**, on **40 of the fleet's 42 repos**. Kill the process inside that window and it leaves exactly a **0-byte `index.lock`** and nothing else touched. With `GIT_OPTIONAL_LOCKS=0` the lock is **never created at all** — while a real write still takes the real index lock and still refuses when one is held, which is correct and must stay (`tests/unit/repo/test_git_run.py` drives both halves).

**Why it is worse than it sounds:** a stale lock is **invisible to every read**. `git status --porcelain`, `git fetch`, `git rev-list` and an already-up-to-date `git pull --ff-only` all exit 0 with correct output while the repo cannot `add`, `commit`, `pull` or `stash`. So no sweep reports `UNKNOWN` and no non-zero exit fires. On 2026-08-01 that hid the condition across nine repos for **fifteen days**. On 2026-09-20 it recurred across **23 repos stamped to the same instant**: two `git merge --ff-only` calls printed `Updating <old>..<new>` and *failed*, the next command in each chain read the old HEAD, and two tray restarts then verified and reported the **old** `git_sha` as live — twenty minutes believing two merges were deployed when they were not.

**The fleet-wide fingerprint is a parallel fan-out, not a loop.** Repo scans start together and run for near-identical durations, so their lock windows **overlap in real time**; one tree-kill in that band strands most of the wave at once, every lock stamped within a single Windows file-time tick. The 2026-09-20 creator was `app-launcher`'s Board/Coding poll — `/api/claude-code/git-status` fanning `git status` across every child of `projects_dir` (which defaults to `E:/automation`) through a `run_git` that passed no `env=`. The one repo left clean was the *slowest* one, whose lock window fell outside the band the other 40 shared — so "most repos, not all" is the expected shape, and **the clean repo is not evidence of an innocent process**.

**The rules.** Every `git` spawn goes through the tier's wrapper — `_lib.run_git` in `hooks/`, `git_run.run_git` / `run_git_bytes` in `skills/_lib/` and `.claude/skills/*` — because that wrapper is where `git_env()`'s `GIT_OPTIONAL_LOCKS=0` lives; a raw `subprocess.run(["git", …])` opts back out invisibly, still exiting 0 with the right answer. `tests/run_acceptance.py`'s `git_wrapper` check enforces this statically, and **any repo that reads git state fleet-wide needs the same gate over its own tree** — the check's blind spot is its tree scope, never its logic. Detection is `skills/_lib/index_lock.py` (five verdicts, `stale` vs `stale_unconfirmed` kept apart); the short-interval tripwire is `hooks/index_lock_sessionstart.py`, which sweeps the whole fleet rather than the session's cwd precisely because the clean repo is where you are most likely to be sitting.

**Never delete a lock on agent authority.** It is another process's file. Report it; the owner decides. The 2026-09-20 clear-out was 22 removals on explicit instruction, each re-verified 0-byte and `stale` with no `git` process running.

## Untracking a live config deletes it on pull

Untracking a machine-local file in a merge — `git rm --cached` plus a `.gitignore` line, or a rename to `<name>.sample` — is correct for the repo, and it **deletes the live copy from every checkout that later fast-forwards over it**. Git removes a working-tree file whose path the incoming commit drops from the index, even though the path is ignored afterwards. The pull exits 0 and `git status` reads clean, because the file is now both absent and ignored; the first sign is whatever reads the config next.

On 2026-09-28 the `/cleanup-fleet-all` lane for an `automation` audit finding (commit 7118da7) fixed the audit finding "machine-local JSON configs are tracked" exactly that way, and its own `land-primary` fast-forward took nine live configs out of the `automation` primary. The nightly Folder Searcher job failed the next day on a missing config. The gate and the reviewer never saw it: the lane built in a worktree, and the loss only happens at the primary's fast-forward. Recovery is `git show <untracking-commit>^:<path>` into the primary for each lost file; once ignored, a restored file is never recommitted.

**The rules.** Every fast-forward of a live checkout goes through `skills/_lib/untrack_guard.py` (`fast-forward <repo> [--ref <ref>]`, or `guarded_fast_forward()` in-process), never a bare `git pull` — it preserves each live file the range deletes or renames away and puts back the ones that are ignored afterwards, reporting them as `RESTORED_UNTRACKED=` / `KEPT_ASIDE=`. A change that untracks a file names each path in its PR body. Any other repo that syncs live checkouts needs the same guard over its own pulls.

## Windows ephemeral port exhaustion takes down the whole fleet at once

Symptom: **all** local web apps unresponsive at once (any subset of app-launcher/home-automation/whatsapp-radar/voice-transcriber/local-llm-hub), dead 1–4 min, self-heals with no restart, no code change. Simultaneity across independent processes is the tell — a shared kernel resource, not one app's diff. Cause: dynamic port range `49152–65535` (16,384 ports), `TcpTimedWaitDelay` unset → every closed outbound connection parks in `TIME_WAIT` ~120 s; a burst drains the range and **no process on the box can open an outbound socket** until it drains.

**Diagnose in one minute:**
```powershell
Get-WinEvent -FilterHashtable @{LogName='System'; ProviderName='Tcpip'} -MaxEvents 20 | Select TimeCreated, Id, Message
Get-NetTCPConnection | Group-Object State | Sort-Object Count -Descending
netsh int ipv4 show dynamicport tcp
```
Event IDs 4231 (TCP)/4266 (UDP) = "ephemeral port space ... all such ports being in use". Windows rate-limits these, so absence doesn't rule it out — corroborate with the `TIME_WAIT` count (a normal afternoon on this host oscillates ~325–800, routinely the top state).

**A 4231/4266 with low port use is not a run-out.** Before chasing a burst or pooling, check that something actually filled the range. Effective range = dynamic size minus the excluded ports inside it (`netsh int ipv4 show excludedportrange protocol=tcp`, and again for `udp`). On this host Hyper-V reservations exclude about 1,460 of the 16,384 per protocol, which leaves about 14,900 usable. Compare that with the sockets held at the event (`Get-NetTCPConnection` counts `Bound` sockets, which `netstat` leaves out). If those are only hundreds to low thousands, read the hub's saved socket trace for TCPIP event 1519, a failed port reservation. It names the calling process and protocol, and that call is the trigger, not a victim of a full range. On this host each traced 4231/4266 coincides, within about 2 s, with exactly one failed 1519 of the same protocol (reservation type 16, start port 0, one port, `STATUS_INVALID_PARAMETER`), while the same traces show tens to low hundreds of TCP ports held, under 2% of the range. Pooling does not fix that kind of event. Find out what the reserving process is doing instead.

**After the burst has passed:** `skills/_lib/port_sampler/cli.py report --at <utc>` prints the per-minute `TIME_WAIT` counts by process and port around the event. It keeps 24 hours ([port-sampler.md](../operations/port-sampler.md)).

**Overlapping lane gates are held back:** `gate_evidence.py run` queues each gate on a concurrency bound and on port use ([box-load-lock.md](../skills/box-load-lock.md)). A test run started without it is not queued.

**Known burst causes:** a poller with no backoff, a retry with no backoff, a health check with no session reuse, and an ad-hoc browser capture walk that opens a browser context per screenshot — a fresh context has an empty HTTP cache, so every module and stylesheet is fetched again and each closed connection leaves a `TIME_WAIT` socket on the target port (one such walk left 180–258 on one disposable port and took every local app's outbound sockets down). Count them by port: `netstat -n -p tcp | Select-String TIME_WAIT | Select-String ':<port> '`. The walk's fix is one reused context and page, bounded parallelism, and `TIME_WAIT` on the target port held under about 40 (`tests/e2e/_paced_browser.py` in a repo that vendors it; the rule is the scaffold's `docs/testing/playwright-ui-testing.md`, "One paced, reused browser for every walk"). A worker brief that drives a browser carries that point (`.claude/skills/chief/dispatch-brief.md`).

**Fix hierarchy — cheapest and most targeted first:**
1. Fix the leak: stop whatever opens short-lived outbound connections in a burst/loop (see the known causes above).
2. Pool connections: module-level `requests.Session` (or equivalent), never a bare `requests.get`/`urlopen` per call inside a loop; back off a failing endpoint instead of retrying at full rate; never point an e2e suite at a live production app.
3. Last resort, machine-level, needs elevation + a reboot — **The owner's call, never applied unattended by an agent:** `TcpTimedWaitDelay = 30` at `HKLM\SYSTEM\CurrentControlSet\Services\Tcpip\Parameters` (valid 30–300), ~4x effective capacity without touching the range. Re-measure its effect on the Windows 11 stack after applying, don't assume it.

**Never narrow the range downward** — `netsh int ipv4 set dynamicport tcp start=10000` (seen circulated, wrong) hands out this machine's 16 fixed listeners as ephemeral ports: cloudflared `20241-3`, tailscaled `40746`, OneDrive `42050`, MouseWithoutBorders `15100/1`, llama-server `18093`, StreamDeck `28196/8`, MSI services `26822/32683/33683`, logioptionsplus `19010`, hwinfo `10000` — turning a visible, self-healing outage into intermittent bind failures far harder to diagnose. Safe floor on this host if the range must widen: `netsh int ipv4 set dynamicport tcp start=44000 num=21535` (clears every observed fixed listener) — still machine-level tuning, still the owner's call.

## A check's reading is not the system's state

Three measurements that report something other than what they seem to.

**A pipe reports the last command's exit code.** `some-gate 2>&1 | tail -40; echo $?` prints `tail`'s exit code, not the gate's: Git Bash has no `pipefail` by default, and a background wrapper around the same pipe reports the same false 0. A failing gate then reads as a pass, the most expensive signal to invert. Redirect to a file and read the exit code first (`some-gate > out.log 2>&1; echo $?; tail -40 out.log`), or read `${PIPESTATUS[0]}`. When a verification result contradicts what the tool just printed, suspect the measurement before the tool.

**Purging git history: refresh tags before verifying.** After a history rewrite (`filter-repo` or similar, force-push, `reset --hard`, `reflog expire`, `gc --prune=now`), `git fetch origin --prune` does not move a tag that already exists locally. A stale tag keeps pointing at a pre-rewrite commit, keeps its objects alive, and the post-purge check still finds the purged text although the remote is clean. Run `git fetch origin --tags --force --prune`, then `reflog expire --expire=now --all` and `gc --prune=now` again. Verify with both `git log --all -S<text>` and `git grep -I <text> $(git rev-list --all)`; the grep is the one that catches a tag-held object. A force-push does not finish a purge on GitHub either: pre-rewrite commits stay reachable through `refs/pull/*` until GitHub Support removes them, so keep the repo private until they confirm. Rewriting history and rotating the exposed credential stay the owner's decisions, never an unattended fix.

**Count a tray's processes by its `.venv` path.** Two traps make a raw process count lie. Several fleet apps run their own tray at once, so `Get-CimInstance Win32_Process | Where CommandLine -like '*launcher.py tray*'` returns every app's tray, not one. And a Python 3.14 venv `pythonw.exe` re-execs the base interpreter, so one `tray.bat` launch is two processes, the venv stub and a base-interpreter child, both carrying the `.venv` path in their command line. A healthy single tray is a four-process chain: tray stub, tray base interpreter, uvicorn parent, uvicorn child (the listener). Scope by the repo's `.venv` path in `CommandLine` (which is why `tray_lifecycle.ps1` `detect`/`reclaim` match on it, not on the image path), and confirm the build with `/api/version` `git_sha` == `HEAD`; four apps' trays read as eight orphans of one app is the classic misread.

## A fast computer hides waste

Symptom: an app is quick on the development machine and slow, or unusable, on a slower one — a keystroke that takes seconds, a page that never settles, requests that wait far longer than the work they do. Nothing is broken; the same code answered in tens of milliseconds on the fast machine. The cause is waste that the fast machine absorbs: a client that polls its own server on overlapping timers and keeps polling on a hidden tab, a loop that wakes every second for data nobody is reading, a directory walk or full re-parse on every request, or one shared thread pool so a slow fan-out makes the hot polls queue behind it. On a slower machine with several sessions open, the queue grows until every answer waits behind every other. Most fleet apps had these habits because they were written and tested on the fast machine.

**Diagnose with two measurements, not a feeling.** An idle sample per app: the CPU seconds per minute and the processes started per minute of its own process tree with nobody using it. And a request count per minute with the tab visible and again with it hidden: an app that sends requests while hidden is polling for nobody. `/perf-sweep` records the idle sample each week and flags a rise; the scaffold's request-budget runtime probe counts the visible and hidden requests (budget: hidden is zero).

**Fix pattern.** Polls go through the vendored `poll` helper (self-scheduling and single-flight, nothing armed while hidden, one catch-up read on the return), never a `setInterval` that reaches the server. Server work runs in named pools by class of work (hot polls, heavy reads, user actions, fan-out scans), never the shared default pool. Every request reports where its time went through the vendored request-timing middleware (`queue_ms`, `worker_ms`, `total_ms`), so a queue shows up as queue time. A background loop that wakes faster than every 5 s, or starts a process on each pass, is declared with its reason. The reference is project-scaffolding's `docs/webapp/polling-budget.md` and its request-budget ratchet.

**The rules.** A new web app that polls adopts the polling budget and the request-budget ratchet before it ships, and is judged on the idle sample and the hidden-tab count, never on how it feels on the machine it was built on. A baselined hit is burned down to zero, not left as the new normal.
