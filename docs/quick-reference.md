# Quick reference: how fleet-config works

fleet-config is the versioned home for the user-scope configuration of the coding agents on one machine: hooks, the two skill tiers, the global instructions, the status line and the fleet architecture map. The agent homes link to this checkout, so what is merged here is what every agent session loads. Installing it: [start-here.md](start-here.md).

## Processes

| Process | Started by | Does |
|---|---|---|
| A hook | the agent, on each matching event (a tool call, a prompt, a turn end) | reads the event as JSON on stdin, allows, nudges or refuses it, then exits |
| A skill helper | a skill, from the agent session | one short command under `skills/_lib/` that reads or changes fleet state |
| A scheduled skill | the app-launcher job that points at its `run-weekly.bat` | runs one skill headless through `skills/_lib/claude_progress.py` |
| The acceptance run | you or `/issue-finish`, through `skills/_lib/gate_evidence.py` | runs every hook case, helper test and ratchet, and records the result against the tree |

There is no long-running process of its own: nothing here listens, polls or needs a tray.

## Ports

| Port | Serves | Notes |
|---|---|---|
| none | | fleet-config declares no `port` in `.fleet.toml`; the app-launcher, the local-llm-hub and the other apps own their ports |

## Where state lives

| State | Location | Kept across an update |
|---|---|---|
| Registry of fleet repos | `hooks/projects.toml` (gitignored; `hooks/projects.toml.example` is the tracked template) | yes: the installer seeds it once and never overwrites it |
| Hook and lane state | `hooks/state/` (gitignored) | yes |
| Secrets | `.env` | yes, never committed |
| Installer manifest | `.fleet-config-installed.json` under the Claude home | yes: `uninstall.ps1` reads it to remove exactly what was added |
| Ratchet baselines | `.ratchets/*.json` (tracked) | yes: they only shrink |
| Live agent settings | the agent's own `settings.json`; `settings.template.json` is the tracked source to merge from | yes: never edited by an agent here |

## Restart matrix

| You changed | Restart |
|---|---|
| A hook module under `hooks/` | nothing for the code, since `~/.claude/hooks` is a junction to the checkout; a hook already running finishes with the old code |
| `settings.template.json` or the live `settings.json` | restart the agent (Claude Code) so it re-reads its hooks |
| A skill under `skills/` or `.claude/skills/` | nothing: the next invocation reads the new file |
| `global-CLAUDE.md` | nothing for the file; start a new agent session to load it |
| A link or an installed surface (a moved or new top-level entry) | run `.\install.ps1` again, then the matching restart above |
| `hooks/projects.toml` | nothing: hooks read it on each call |

The primary checkout is the live one, so a merge is live fleet-wide once the primary has fast-forwarded to it (through `skills/_lib/untrack_guard.py fast-forward`, never a bare pull). A linked worktree is never live. Compare `git rev-parse HEAD` in the primary with the merge commit before calling a change live. Never restart the app-launcher session host from here.

## Go deeper

- [hooks.md](agents/hooks.md): every hook, its event and what it refuses.
- [skills.md](agents/skills.md): both skill tiers and the `skills/_lib/` helpers.
- [ratchets.md](ratchets.md): the gate's baseline-and-ratchet stages.
- [cross-agent-parity.md](agents/cross-agent-parity.md): what each agent supports.
- [install.md](install.md): link mechanics, migrate, uninstall.
- [layout.md](layout.md): where new code goes.
