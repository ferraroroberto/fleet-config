# Port burst sampler

A Windows ephemeral-port warning (System log, Tcpip 4231 for TCP or 4266 for UDP) heals within minutes, usually before anyone looks. `skills/_lib/port_sampler/` is the always-on sampler that keeps the last 24 hours of socket counts, so a burst can be attributed to a process and a port from data. It needs no elevation, opens no socket, changes no machine setting and stops no process.

## What a sample holds

One JSON line a minute. `TIME_WAIT` lasts about two minutes, so no burst falls between two samples.

- `time_wait` and `groups`: the `TIME_WAIT` count, grouped by side, port, owning process and local or network. The 25 largest groups are kept and `other` counts the rest.
  - `side: client`: this machine called `port`. `target` names the local process listening there.
  - `side: server`: this machine served `port`. The owner is the listening process, or the remembered one once the listener has closed.
  - `side: pair` (`port: 0`): both ports are ephemeral, both ends local and no listener is left. A new asyncio event loop on Windows builds such a pair, so a process creating loops in a loop shows up here.
- `callers`: for each client port and for the pairs, which processes were seen holding live connections there since the last sample.
- `held`: the processes holding the most other TCP sockets. `bound`: bound but unconnected sockets, which also take ephemeral ports and which only `netstat -anoq` lists. `udp`: UDP endpoints per process.
- `states`: TCP rows per state. `polls`: how many times the table was read for this sample (about 110 when healthy).

A process is named as `image [repo] script`, where the repo is the folder that owns the `.venv` it runs from. No other argument and no path is stored.

## Owners, and what "unknown" means

Windows reports no owner for a `TIME_WAIT` socket (owner PID 0). The sampler therefore reads the TCP table every 0.5 s and remembers who held each connection while it was live. A connection that opened and closed between two reads is `unknown`; it is never guessed. For an unknown group, read `callers`: during a burst some of its connections are caught live, and the process behind them stands out there.

A `bound` or `udp` source that could not be read is recorded as `{"error": ...}`, not as zero.

## Commands

Run them from the repo root.

```powershell
& .venv/Scripts/python.exe skills/_lib/port_sampler/cli.py start          # background, no window
& .venv/Scripts/python.exe skills/_lib/port_sampler/cli.py install-logon  # start again at every logon
& .venv/Scripts/python.exe skills/_lib/port_sampler/cli.py status         # RUNNING, STALE or NOT_RUNNING
& .venv/Scripts/python.exe skills/_lib/port_sampler/cli.py report --at 2026-01-02T12:20:00Z
```

`report --at <time>` prints the samples within 5 minutes of an event (`--window` changes that); a time without an offset is read as UTC, so convert the event log's local time first. Without `--at` it prints the five samples with the most `TIME_WAIT`. `NO_DATA` means nothing is known about that time (the sampler was not running, or it is older than 24 hours), not that there was no burst.

`uninstall-logon` removes the Startup-folder entry. The same start mechanism as the [host stall probe](stall-probe.md), shared in `skills/_lib/fleet_core/logon_process.py`.

## Where it lives

`~/.claude/hooks/state/port-sampler/` (machine-local, never committed): `samples-<hour>.jsonl` files, deleted after 24 hours, plus `sampler.log` for read failures and `startup.log` for the logon launch. A code change takes effect at the next logon, or after the running process is ended.
