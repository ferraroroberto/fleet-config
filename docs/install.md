# Install mechanics

The first-run quickstart lives in [`README.md`](../README.md#install). This is
the durable detail: the two link kinds `install.ps1` creates, the other
surfaces this repo ships beside `hooks/` and `skills/`, and the recipes for
migrating an agent home that already holds real files.

## What `install.ps1` links, and how

`install.ps1` exposes the repo's contents inside the supported **agent homes** — `~/.claude` (Claude Code), `~/.agents` (the cross-agent skills location), `~/.codex` ([Codex](https://developers.openai.com/codex/)'s own home), `~/.pi/agent` ([Pi](https://github.com/parallel-web/pi)'s config dir), and `~/.copilot` ([GitHub Copilot CLI](https://docs.github.com/en/copilot/github-copilot-in-the-cli)) — via two link kinds:

- **Junctions** for the directory entries. Cross-volume OK, no admin. `hooks/` is junctioned into **both** `~/.claude` and `~/.codex`, `skills/` into `~/.claude/skills` + `~/.agents/skills` (Codex+Pi) + `~/.copilot/skills` (Copilot), `hooks/agents/pi/extensions/` into `~/.pi/agent/extensions` for Pi's footer extension, and `scripts/tray/` into `~/.claude/tray` — the one machine-local `tray_lifecycle.ps1` every fleet `tray.bat` calls by path — so every agent (and every tray) loads the *same live files* and nothing can drift between them.
- **Symlinks** for the single-file entries (`global-CLAUDE.md` → `~/.claude/CLAUDE.md`, `~/.codex/AGENTS.md`, `~/.pi/agent/AGENTS.md`, and `~/.copilot/copilot-instructions.md`; `codex-hooks.json` → `~/.codex/hooks.json`; `statusline-command.ps1`). Cross-volume file linking on Windows requires admin or Developer Mode, so the installer self-elevates with **one UAC prompt** the first time it needs to create them. Reinstalls that find the symlinks already in place stay UAC-free.
- **Generated copies.** `~/.gemini/GEMINI.md` and `~/.gemini/AGENTS.md` (Antigravity's global rules) are not links: agy cuts each file at 24,000 bytes and `global-CLAUDE.md` is larger, so `install.ps1` writes it as two parts split at a `##` heading (`skills/_lib/agy_rules/`), only when the `agy` CLI is on the machine. An empty file is replaced, a file or link holding anything else is reported `BLOCKED`, and a second run changes nothing. See [cross-agent-parity.md](cross-agent-parity.md).
- **Moved and retired links.** A link the manifest records this installer creating is re-pointed (`REPOINT`) when its repo source moved, even while it dangles after a pull deleted the old folder, and removed (`RETIRED`) when its surface is no longer shipped. A link someone pointed elsewhere by hand is reported `BLOCKED` and left alone.

## Codex terminal footer opt-in

Codex owns its terminal footer through `[tui].status_line` in `~/.codex/config.toml`. The ordinary install leaves that user customization alone. To add the fleet's supported native fields, run this from the primary checkout:

```powershell
.\install.ps1 -ConfigureCodexStatusline
```

The switch runs `codex_statusline.py`, which appends only missing items in this order: `context-used`, `model`, `current-dir`, `git-branch`, `five-hour-limit`, `weekly-limit`. Existing items keep their order, and comments, `tui.terminal_title`, and unrelated settings retain their bytes. Re-running the command is an idempotent no-op. A malformed config fails without replacing the file. The switch is refused in scoped/worktree install mode so a transient checkout cannot change user-home configuration.

The two limit items use Codex's own account data and rendering. An unavailable window is omitted instead of displayed as zero, and the TUI elides lower-priority trailing items when the terminal is too narrow. Use `/statusline` in a fresh terminal to inspect or reorder the active items and `/status` to compare the available windows. The [official OpenAI developer-command reference](https://learn.chatgpt.com/docs/developer-commands#configure-footer-items-with-statusline) confirms that `/statusline` updates the footer immediately and persists it to `tui.status_line`.

This config affects the Codex terminal TUI only. It does not customize the Codex desktop conversation UI, and it does not add custom colors, thresholds, or a replacement renderer; theme colors and layout remain native Codex behavior.

## Grok status line opt-in

Grok Build's status line is off until `~/.grok/config.toml` sets `[ui.status_line]`. To use the fleet's row, run this from the primary checkout:

```powershell
.\install.ps1 -ConfigureGrokStatusline
```

The switch runs `grok_statusline.py --apply`, which appends this table when the file has no `[ui.status_line]`:

```toml
[ui.status_line]
type = "command"
command = "<repo>/.venv/Scripts/python.exe <repo>/grok_statusline.py"
```

Every other byte of the file is kept, line endings included. A row the user already set, of any type, is left alone and reported as `status=kept-user-row`; re-running after a successful add reports `status=unchanged`. `grok_statusline.py --check` reports what `--apply` would do without writing. A malformed config fails without replacing the file, and the switch is refused in scoped/worktree install mode. Grok reads the row at startup, so start a new Grok session to see it.

What the row shows, and why it never shows a Grok limit: [`docs/cross-agent-parity.md`](cross-agent-parity.md).

## Codex model policy opt-in

Run this from the primary checkout to apply the fleet's managed Codex defaults:

```powershell
.\install.ps1 -ConfigureCodexModelPolicy
```

The command validates the checked-in role layers and asks the installed Codex CLI to load a disposable generated catalog before it changes `~/.codex/config.toml`. It atomically reconciles only the owned main-thread and `[agents]` keys, preserving unrelated settings and comments. The generated catalog preserves the installed CLI's required model metadata while filtering the picker to Luna, Terra, Sol, and Astra. Sol is the new-thread default; Astra remains an explicit human choice.

The named roles are `easy` (Luna/xhigh), `normal` (Terra/high), and `hard` (Sol/high). They deliberately set no rollout/thinking budget; a model turn may use its native limits. Context capacity is model-controlled, not a role setting: the installed Codex catalog reports 272k default / 872k maximum for Luna, rather than 1M. Explicit per-spawn model or effort overrides retain Codex precedence. Invalid TOML, an unavailable model, or an unsupported catalog fails before the real config is written. Re-running is idempotent; open a fresh Codex terminal after applying it.

## Session retention opt-in

[Anthropic's session documentation](https://code.claude.com/docs/en/sessions) says Claude Code deletes local session files after 30 days by default and that `cleanupPeriodDays` controls that window. The [official OpenAI configuration reference](https://learn.chatgpt.com/docs/config-file/config-reference) exposes Codex `history.persistence = "save-all" | "none"` and says `history.max_bytes` drops oldest entries when set; the [developer-command reference](https://learn.chatgpt.com/docs/developer-commands?surface=cli) documents the native resume paths. The fleet pins a ten-year native-resume floor and removes Codex's byte cap with one idempotent command from the primary checkout:

```powershell
.\install.ps1 -ConfigureSessionRetention
```

The switch runs `session_retention.py` atomically. It changes only Claude's `cleanupPeriodDays` and `env.CLAUDE_CODE_SKIP_PROMPT_HISTORY` plus Codex's two history keys; other JSON values, TOML comments/order, permissions, and secrets survive. `--check` provides a read-only drift check. Scoped/worktree installation refuses this user-home mutation. Open fresh sessions after applying it. OpenAI's current configuration reference documents no separate day-based local pruning control for Codex, so that control is unavailable rather than silently assumed to match Claude's ten-year (3650-day) setting; `save-all` with no byte cap is the documented native guarantee, and the independent archive below supplies indefinite recovery.

These settings keep native sessions directly resumable for at least ten years (3650 days). The explicit-deletion-only archives described in [the private-backup guide](fleet-private-backup.md) provide the separate data-loss guarantee after native cleanup; provider-side retention is unrelated and unchanged.

## Scoped project discovery

`install.ps1` also inventories the registered checkouts in `hooks/projects.toml` and reconciles individual skill-directory links. The layout follows [project-scaffolding's portable project skills contract](https://github.com/ferraroroberto/project-scaffolding/blob/main/docs/agents/project-skills.md): keep the maintained source, link the complete directory into the missing native root at the same scope, and preserve existing real parents. `.claude/skills/<name>` gets a `.agents/skills/<name>` link for Codex/Pi; a real `.agents` source gets an inverse `.claude` link. Grok's native compatibility needs no `.grok` mirror. Existing user-home junctions remain compatible, including the `_lib` helper path used by global workflows; new project discovery never mirrors their parent containers.

Only direct, valid `SKILL.md` children are selected. `_lib`, `_private`, dot directories, runtime trees and helper containers receive no discovery link. The inventory compares frontmatter names and resolved sources across both roots, visible ancestors and user skills. Different sources sharing one name are collisions even when folder names differ. Matching user-created links are used without claiming ownership; real files/directories, changed targets and broken unowned links are preserved. A collision report calls for an explicit source selection or rename after comparing content. In particular, the real copies in `content-management/.agents/skills` are never replaced automatically.

A skill pack is the one source outside a checkout that is accepted. A `.claude/skills/<name>` or `.agents/skills/<name>` link at the checkout root that resolves to `<pack>/.claude/skills/<name>`, where `<pack>` has a root `skill-pack.toml`, belongs to the pack linker (`pack.py`): it is reported as `linked` with its pack and is never created, replaced or removed here, so a checkout or worktree gets no pack link from this tool. A root with no route is reported as `pack-missing`, which does not block. A record this tool holds for a route that now leads into a pack is dropped on install or uninstall, leaving the link. Any other link out of the checkout stays a collision.

```powershell
# Read-only: no model call, writes, trust changes or source-content output.
& E:/automation/fleet-config/.venv/Scripts/python.exe skills/_lib/scoped_discovery.py diagnose --registered
# Limit installation/removal to one checkout; user homes stay untouched.
.\install.ps1 -ProjectRoot E:/automation/fleet-config
.\uninstall.ps1 -ProjectRoot E:/automation/fleet-config
```

Diagnosis reports `needs-install`, `blocked`, or `unknown` separately from filesystem `ok`. Native discovery and instruction-reading remain unknown until independently probed; byte counts and a resolving pointer are not proof. `--repo <checkout>` limits the Python diagnostic; `--home <temporary-home>` supports isolated fixtures. Ordinary installation continues independent safe links while returning nonzero for any collision/unknown result. No setting or instruction fallback is silently rewritten.

Each checkout records only links it creates in its Git metadata directory, in `.fleet-config-discovery.json`; linked worktrees use their own `gitdir`, not the primary's manifest. Exact generated routes get an owned block in Git's local `info/exclude`, preserving user lines and existing private-context ignores. Because linked worktrees share that exclude file, each checkout has a separate block and edits take an exclusive lock. Removing one checkout's links leaves sibling blocks intact. An occupied lock, changed block or malformed manifest reports unknown and requires inspection; a block whose line endings alone were converted to CRLF (`pack.py` rewrites the whole file) counts as unchanged. Reinstallation is idempotent. Source removal removes only the unchanged owned link; altered entries retain their ownership record. Uninstall removes the link itself without recursion and keeps all real parent directories and sources. User-home uninstall now also checks recorded source identity before unlinking.

Every fresh clone/worktree needs its own installation against the sources actually present there. Run `install.ps1 -ProjectRoot <worktree>` after creation and `uninstall.ps1 -ProjectRoot <worktree>` before `worktree_claim.py remove-worktree`. Never link ignored primary private sources into a worktree. Running either PowerShell script from a linked worktree defaults to that checkout only. A moved checkout whose absolute link still reaches its old source is a collision: inspect and remove the unchanged owned old link with scoped uninstall, then reinstall against the moved source. Generated routes stay local through owned exact-path Git excludes; the installer never changes adopters' tracked ignore files.

`AGENTS.md` remains the short committed pointer to maintained `CLAUDE.md`, both at root and where package-specific instructions exist. Global instruction links remain single-source. The read-only report includes all discovered root/package instruction byte counts and the explicitly configured Codex limit/fallback fields; an unset limit is reported as requiring active-runtime verification. See [official instruction precedence and size behavior](https://learn.chatgpt.com/docs/agent-configuration/agents-md) and the native evidence in [cross-agent parity](cross-agent-parity.md).

Native verification is explicitly opt-in and creates only disposable synthetic repositories/skills. Run it with the normal permissions required for native sandbox startup on Windows:

```powershell
# Native skill catalogs and Codex prompt assembly; no external model turn.
& E:/automation/fleet-config/.venv/Scripts/python.exe skills/_lib/discovery_probe.py --run
# Full instruction proof: Claude compares the known global file locally on
# loopback with a dummy key; Codex uses the existing account and a real model
# to read exactly the two synthetic CLAUDE.md targets. No credential copies.
& E:/automation/fleet-config/.venv/Scripts/python.exe skills/_lib/discovery_probe.py --run --instruction-proof --codex-model-proof gpt-6-astra
```

No arguments returns `not-probed` and exit 2. Catalog mode requires Claude/Codex discovery and reports Pi/Grok capability limits separately. Adding `--instruction-proof` requires the target-reading proof too; without the explicit model option, Codex targets remain unknown and the command returns nonzero. Full mode requires both EOF assembly and a successful actual target read with an exact marker response. It never substitutes a local model, copies credentials, edits live settings, or transmits Claude's captured instructions externally. Only summary metadata survives cleanup. Synthetic scratch directories inherit the temp directory's ordinary Windows ACL so the native sandbox can read them; no existing directory's permissions are changed.

## Copilot CLI default model

A `copilot` run with no `--model` uses the CLI's saved `model` setting. `install.ps1` sets that setting to the id in `hooks/agents/copilot/default-model.txt` with `copilot config model`, so unpinned and hand-typed runs spend on the fleet's chosen model; change the file and re-run the installer to switch. It writes only when the saved value differs, never prints that value, and exits non-zero when a read-back does not confirm the write. Picking a model with `/model` inside a session saves a new default, which the next install run replaces. A machine without `copilot` on `PATH` is left alone. `uninstall.ps1` unsets the model only while it is still the one the installer set.

A fleet script that starts a Copilot run passes `--model` with a value read from that file or from its own configured setting, never an id typed at the call site; `tests/harness/test_copilot_pin.py` fails on a git-tracked one that does not. The one exception is a command a hook only prints for a person to run (conversation search's `copilot --resume={sid}` hint): nothing spawns it, so it runs under the saved default.

## Other installed surfaces

`scripts/tray/tray_lifecycle.ps1` is the master of the Windows tray-lifecycle helper — the detect → kill → reclaim → start → verify sequence every fleet tray's `tray.bat` shells out to. Where fleet-config is installed, every `tray.bat` calls it by the one stable, junctioned path (`%USERPROFILE%/.claude/tray/tray_lifecycle.ps1`) exposed by `install.ps1`, so a fix here is live everywhere the moment it merges. A computer with no fleet-config has no such path, so each app also carries a byte copy vendored from `project-scaffolding` (the `tray_lifecycle` component) that its `tray.bat` falls back to. A change here is copied byte-for-byte to the scaffold (its `tests/test_tray_lifecycle.py` fails while the two differ) and reaches the apps through `/propagate-vendored tray_lifecycle`; the app copies are never hand-edited. `project-scaffolding` also owns the helper's behavioral e2e harness and `docs/windows-tray.md`; `app/tray/single_instance.py` (imported Python, not a shelled helper) is vendored per-app the same way. `launch -Restart` reads the app's version endpoint before it stops anything and passes only when a *different* process then serves `HEAD` — the answer's `pid` where the app reports one, else the port owner's pid and creation time; an identity it cannot read is "not confirmed" (non-zero exit), never a pass. That process must also run from this checkout, because a second clone at the same commit gives the same answer: before stopping anything, a restart refuses when another checkout's process (its command line names a different repo root's `.venv` or `launcher.py`) listens on an owned port, and it fails when another checkout's process is the one serving afterwards. Only loopback and wildcard listeners count, so a listener bound to one other address on the same port number (Tailscale serving the tailnet) never blocks a restart or stands in for the webapp. Listeners are read from `netstat -ano`, not `Get-NetTCPConnection`, which can answer nothing for a live listener while other lookups run; a listener table that cannot be read fails the restart or reclaim, never reads as a free port. Detect and reclaim own a process by its command line, whatever spelling it was started from: the drive letter is not compared and either slash separates segments (a junctioned fleet root is reachable as `C:` and `E:`), while the path stays anchored at both ends so a sibling `<repo>-wt-N` checkout or another repo is never this repo's. Reclaim also owns this repo's `launcher.py session-host` with no `.venv` in its command line, whether the launcher sits at the repo root or under `<root>\scripts\` (the root spelling stays until the last repo has moved its launchers), but only on a port the caller lists, so a tray restart that leaves the session-host's port out never touches it; an owned holder still alive after the stop fails the reclaim (exit 1) and the restart. A restart stops each tray's whole process tree. An app whose tray tree holds servers that must outlive a restart passes `-SpareMatch <regex>`: a process in the tree whose command line matches, and everything it started, keeps its PID, and a pattern that does not parse refuses the restart before anything is stopped. It does not change the port reclaim, so a spared server's port stays off `-Ports`. A restart that never enters the script (Git Bash's `cmd.exe /c`) is invisible to it, so an app that needs to catch that wraps the restart with its own before/after check.

The Elgato Stream Deck plugin lives in its own repository, `ferraroroberto/stream-deck` (checked out at `E:/automation/stream-deck`); its own `streamdeck link` installs it, not `install.ps1`. Its build reads this repo's machine-local `hooks/projects.toml`.

## Migrating an existing agent home

If you already have `~/.claude/CLAUDE.md` or `~/.claude/statusline-command.ps1` as real files, the installer refuses with "rename it, then re-run". Move them aside, install, then delete:

```powershell
Move-Item $env:USERPROFILE\.claude\CLAUDE.md              $env:USERPROFILE\.claude\CLAUDE.md.old
Move-Item $env:USERPROFILE\.claude\statusline-command.ps1 $env:USERPROFILE\.claude\statusline-command.ps1.old
.\install.ps1   # UAC prompt
# verify both symlinks resolve to the repo, then:
Remove-Item $env:USERPROFILE\.claude\CLAUDE.md.old
Remove-Item $env:USERPROFILE\.claude\statusline-command.ps1.old
```

Same story for `~/.agents/skills` (the Codex location): if Codex previously *migrated* the skills there as real copies, the installer refuses to clobber the real directory. Move it aside, install, then delete:

```powershell
Move-Item $env:USERPROFILE\.agents\skills $env:USERPROFILE\.agents\skills.old
.\install.ps1   # creates the ~/.agents/skills junction (no UAC — junctions need none)
# verify ~/.agents/skills resolves to the repo, then:
Remove-Item $env:USERPROFILE\.agents\skills.old -Recurse -Force
```

Same for `~/.codex` if Codex was bootstrapped with hand-copied files (a real `AGENTS.md`, a real `hooks/` dir, a hand-written `hooks.json`). The installer refuses to clobber real files, so move them aside, install, then delete:

```powershell
Move-Item $env:USERPROFILE\.codex\AGENTS.md  $env:USERPROFILE\.codex\AGENTS.md.old
Move-Item $env:USERPROFILE\.codex\hooks      $env:USERPROFILE\.codex\hooks.old
Move-Item $env:USERPROFILE\.codex\hooks.json $env:USERPROFILE\.codex\hooks.json.old
.\install.ps1   # one UAC prompt for the AGENTS.md + hooks.json symlinks; the hooks/ + prompts/ junctions need none

# confirm every ~/.codex link resolves back to the repo before deleting the .old copies:
'AGENTS.md','hooks','prompts','hooks.json' | ForEach-Object {
    $p = "$env:USERPROFILE\.codex\$_"; "{0,-11} -> {1}" -f $_, (Get-Item $p -Force).Target
}

Remove-Item $env:USERPROFILE\.codex\AGENTS.md.old, $env:USERPROFILE\.codex\hooks.json.old -Force
Remove-Item $env:USERPROFILE\.codex\hooks.old -Recurse -Force
```

On the first install, keeping `codex-hooks.json` byte-identical to the `hooks.json` Codex already trusts means the symlink swap doesn't re-trigger Codex's hook-trust prompt. Later edits to the hook command strings can still require a one-time Codex trust confirmation, which is expected.
