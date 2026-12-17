// config.data.js — the data behind the fleet config & convention map. GENERATED
// by .claude/skills/config-map/build_data.py — DO NOT hand-edit. Edit each source
// it derives from (install.ps1, skills/, hooks/, settings.template.json,
// codex-hooks.json, each repo's .claude/skills) or the hand-maintained
// architecture/config.residual.json, then regenerate:
//   E:/automation/fleet-config/.venv/Scripts/python.exe .claude/skills/config-map/build_data.py
// Loaded as plain JS (works under file://, no CORS): sets window.CONFIG.
// The body is strict JSON so Python (build_data.py + the drift test in
// tests/run_acceptance.py) can read it too: strip "window.CONFIG =" + trailing ";".
// Contains only wiring/structure — never a secret value from settings.json.
window.CONFIG = {
  "agents": [
    {
      "key": "claude",
      "nm": "Claude Code",
      "ic": "🟧"
    },
    {
      "key": "codex",
      "nm": "Codex",
      "ic": "🔷"
    },
    {
      "key": "pi",
      "nm": "Pi",
      "ic": "🥧"
    },
    {
      "key": "copilot",
      "nm": "Copilot",
      "ic": "🐙"
    },
    {
      "key": "agy",
      "nm": "Antigravity",
      "ic": "🌌"
    }
  ],
  "matrix": [
    {
      "cls": "Global instructions",
      "sub": "the always-on context file",
      "cells": {
        "claude": "~/.claude/CLAUDE.md",
        "codex": "~/.codex/AGENTS.md",
        "pi": "~/.pi/agent/AGENTS.md",
        "copilot": "~/.copilot/copilot-instructions.md",
        "agy": "— (IDE, no home file)"
      }
    },
    {
      "cls": "Design system",
      "sub": "design.md + design.dark.md + design.web.md",
      "cells": {
        "claude": "~/.claude/design.md",
        "codex": "via ~/.claude",
        "pi": "via ~/.claude",
        "copilot": "via ~/.claude",
        "agy": "—"
      }
    },
    {
      "cls": "Skills",
      "sub": "auto-scanned SKILL.md dir",
      "cells": {
        "claude": "~/.claude/skills",
        "codex": "~/.agents/skills",
        "pi": "~/.agents/skills",
        "copilot": "~/.copilot/skills",
        "agy": "❌ plugin-only (#160)"
      }
    },
    {
      "cls": "Hooks",
      "sub": "lifecycle code + wiring",
      "cells": {
        "claude": "~/.claude/hooks",
        "codex": "~/.codex/hooks",
        "pi": "❌ no hook surface",
        "copilot": "❌ no hook surface",
        "agy": "❌ (IDE)"
      }
    },
    {
      "cls": "Statusline",
      "sub": "session footer",
      "cells": {
        "claude": "statusline-command.ps1",
        "codex": "native TUI footer (config.toml)",
        "pi": "extensions/statusline.ts",
        "copilot": "❌",
        "agy": "❌"
      }
    },
    {
      "cls": "Settings / permissions",
      "sub": "tool config",
      "cells": {
        "claude": "settings.json (holds secrets)",
        "codex": "config.toml",
        "pi": "settings.json (tool-managed)",
        "copilot": "config.json (tool-managed)",
        "agy": "VS Code settings"
      }
    }
  ],
  "skills_universal": [
    {
      "nm": "codebase-audit",
      "ds": "Audit a codebase's resting state against its CLAUDE.md and senior-dev standards and propose a deterministic gate rule for each ki…",
      "scope": "repo"
    },
    {
      "nm": "design-review",
      "ds": "Score a running web app's rendered design in-browser (phone/desktop, light/dark) with rubric, fresh-context judge, ledger diff, n…",
      "scope": "repo"
    },
    {
      "nm": "design-sync",
      "ds": "Check a web app against the fleet design system with the deterministic design_lint helper — token drift (light + dark), component…",
      "scope": "repo"
    },
    {
      "nm": "docs-shots",
      "ds": "Judgment + orchestration for a repo's visual-docs screenshots — decides which features a diff touched (or takes named/all feature…",
      "scope": "repo"
    },
    {
      "nm": "downstream-sync",
      "ds": "Hand a local copy's own features back to its outside source repo as specs — list local work the source lacks (read-only), owner p…",
      "scope": "repo"
    },
    {
      "nm": "e2e",
      "ds": "Decide, run, and maintain a repo's end-to-end tests proportionate to the diff — deterministic classify_e2e routing where adopted,…",
      "scope": "repo"
    },
    {
      "nm": "e2e-audit",
      "ds": "Audit a repo's e2e/regression suite (redundancy, bloat, coverage gaps, gate time, failure history) against project-scaffolding's…",
      "scope": "repo"
    },
    {
      "nm": "handoff-commit",
      "ds": "Generate a copy-paste prompt handing off a GitHub commit to another LLM to apply the same change to a sister project.",
      "scope": "repo"
    },
    {
      "nm": "issue-add",
      "ds": "Turn a rough idea, brain-dump, or transcript into a well-formed GitHub issue — researches the codebase, drafts it as a senior dev…",
      "scope": "repo"
    },
    {
      "nm": "issue-batch",
      "ds": "Fan out GitHub issues to parallel background sub-agents — one per issue, in git worktrees when several hit the same repo.",
      "scope": "fleet"
    },
    {
      "nm": "issue-finish",
      "ds": "Finish an issue — confirm acceptance, update docs/README, run the gate, push, open a closing PR, treat CI as advisory (skip only…",
      "scope": "repo"
    },
    {
      "nm": "issue-finish-batch",
      "ds": "Ship reviewed branches in parallel — fan out one easy-tier agent per branch running /issue-finish (push, PR, merge, delete, tray…",
      "scope": "fleet"
    },
    {
      "nm": "issue-grill",
      "ds": "Interview the owner in rounds of numbered decisions, each with a recommended answer, until every decision for a large or fuzzy id…",
      "scope": "repo"
    },
    {
      "nm": "issue-start",
      "ds": "Start work on a GitHub issue — pick it, sync main, cut a feature branch, load project context, then present a plan (enhancements)…",
      "scope": "repo"
    },
    {
      "nm": "issue-yolo",
      "ds": "One-shot the GitHub-issue workflow end-to-end — file the issue, cut the branch, build, validate hard (including an independent fr…",
      "scope": "repo"
    },
    {
      "nm": "perf-review",
      "ds": "Measure how fast a running fleet web app loads on a phone — a throttled phone-profile load (cold and warm) plus GET-only endpoint…",
      "scope": "repo"
    },
    {
      "nm": "propagate-vendored",
      "ds": "Re-vendor project-scaffolding components byte-for-byte into every adopter in its [vendored] manifest — one PR per repo with every…",
      "scope": "repo"
    },
    {
      "nm": "quick",
      "ds": "Trunk-based lane for changes below the issue threshold — one capped, verified, conventional commit pushed directly to the default…",
      "scope": "repo"
    },
    {
      "nm": "restart-webapp",
      "ds": "\"Safely restart the current project's webapp and verify the new build is live.\"",
      "scope": "repo"
    },
    {
      "nm": "retro",
      "ds": "Reviews one agent session for mistakes and friction, labels each finding mechanical (file a check) or judgement (file a rule), pr…",
      "scope": "repo"
    },
    {
      "nm": "screen",
      "ds": "Attach screenshots from E:\\downloads\\snaps without manual copy-paste.",
      "scope": "repo"
    },
    {
      "nm": "slides",
      "ds": "Two-phase HTML presentation builder that replaces PowerPoint.",
      "scope": "repo"
    },
    {
      "nm": "upstream-sync",
      "ds": "Port an outside source repo's merged work into the local copy built from it — survey items since the `.fleet.toml` `[upstream]` w…",
      "scope": "repo"
    }
  ],
  "skills_fleet": [
    {
      "nm": "audit-fleet",
      "ds": "Run /codebase-audit across every repo in the E:\\automation fleet in one pass, emitting one monthly digest of proposed gate rules…",
      "sched": true
    },
    {
      "nm": "chief",
      "ds": "Brain of the app-launcher Board chat mode (app-launcher#245), injected as the launcher-spawned chief session's first prompt.",
      "sched": false
    },
    {
      "nm": "cleanup-fleet",
      "ds": "Take one bucket of audit findings (a label like documentation, drift, or bug) and fan out one background agent per repo to fix ev…",
      "sched": false
    },
    {
      "nm": "cleanup-fleet-all",
      "ds": "Unattended, all-bucket sibling of /cleanup-fleet — builds, validates, and ships every open cleanup issue across all nine queued a…",
      "sched": true
    },
    {
      "nm": "config-map",
      "ds": "Regenerate the fleet config &amp; convention map (introspect install.ps1, the skill/hook dirs, a per-repo git sweep; render to archit…",
      "sched": true
    },
    {
      "nm": "context-audit",
      "ds": "Audit the fleet's always-on context surface — CLAUDE.md token budgets, skill-description word counts, and single-home-by-altitude…",
      "sched": true
    },
    {
      "nm": "context-purge",
      "ds": "Compress the fleet's markdown context files — CLAUDE.md files and SKILL.md files — removing prose while preserving every directiv…",
      "sched": true
    },
    {
      "nm": "design-sweep",
      "ds": "Run /design-sync across every FastAPI + static-PWA web app in the E:\\automation fleet in one pass, emitting one combined digest (…",
      "sched": true
    },
    {
      "nm": "fleet-10x",
      "ds": "Ask every active fleet repo \"how could this app be 10x better, even at twice the effort?\" — one read-only Sonnet researcher per r…",
      "sched": false
    },
    {
      "nm": "fleet-health",
      "ds": "Weekly hardware health checkup of every fleet machine — capture each box's resource envelope through its own hub, diff against la…",
      "sched": true
    },
    {
      "nm": "handover-distill",
      "ds": "Distill the chief's append-only handover log into a short current-state file plus a dated archive, so a chief session starts on t…",
      "sched": true
    },
    {
      "nm": "insights-weekly",
      "ds": "Diff Claude Code's newest /insights report against the previous one (via the local LLM hub) into a concise weekly \"what changed\"…",
      "sched": true
    },
    {
      "nm": "inspiration-scan",
      "ds": "Daily digest of ideas from followed newsletters, YouTube channels and X accounts — drop seen items, score the rest through the lo…",
      "sched": true
    },
    {
      "nm": "learning-log",
      "ds": "Weekly learning log + forward horizon + productivity stats distilled from the fleet's GitHub work stream (merged PRs and closed i…",
      "sched": true
    },
    {
      "nm": "memory-review",
      "ds": "Monthly review of every agent memory store — classify each memory (keep, stale, superseded, duplicate, contradiction, promote, ju…",
      "sched": true
    },
    {
      "nm": "perf-sweep",
      "ds": "Weekly phone-speed check of every fleet web app, one at a time — runs /perf-review's measure and file for each, then prints one d…",
      "sched": true
    },
    {
      "nm": "prompt-audit",
      "ds": "Audits every fleet instruction file (CLAUDE.md, AGENTS.md, rules, SKILL.md) against the vendors' current prompting guides — first…",
      "sched": true
    },
    {
      "nm": "retro-fleet",
      "ds": "Mine every Claude Code, Codex and Pi session log on this machine for errors that keep coming back, propose a check for each recur…",
      "sched": true
    },
    {
      "nm": "sota-watch",
      "ds": "Recurring state-of-the-art watch over the fleet's adopted tooling, model, and practice choices — walk the watchlist, deep-researc…",
      "sched": true
    },
    {
      "nm": "system-map",
      "ds": "Regenerate the fleet architecture map (crawl every repo under E:\\automation, render to architecture/system-map.png) and post the…",
      "sched": true
    },
    {
      "nm": "weekly-burst",
      "ds": "Run the weekly burst — the burn, load and wall-clock acceptance units, a fresh-clone hermetic re-run of the whole gate (which als…",
      "sched": true
    }
  ],
  "skills_repo": [
    {
      "repo": "accounting-quarterly",
      "items": [
        "close-quarter"
      ]
    },
    {
      "repo": "app-launcher",
      "items": [
        "verify-app-launcher"
      ]
    },
    {
      "repo": "app-launcher-lite",
      "items": [
        "verify"
      ]
    },
    {
      "repo": "content-management",
      "items": [
        "check-ip",
        "demo-video",
        "newsletter-triage",
        "podcast",
        "schedule-autoheal"
      ]
    },
    {
      "repo": "facilitation-suite",
      "items": [
        "analyze-session",
        "verify-facilitation-suite"
      ]
    },
    {
      "repo": "grocery-shopping-automation",
      "items": [
        "supermarket-benchmark"
      ]
    },
    {
      "repo": "life-os",
      "items": [
        "_recap",
        "_shared",
        "_template",
        "writing-style"
      ]
    },
    {
      "repo": "life-os-private",
      "items": [
        "alt-text",
        "finance",
        "geek-out",
        "general",
        "health",
        "house",
        "ip-check",
        "is-this-ai",
        "job",
        "journal-daily",
        "journal-weekly",
        "meeting-prep",
        "roast-posts",
        "school",
        "slides",
        "sparring-private",
        "sparring-work",
        "visual-muse"
      ]
    },
    {
      "repo": "local-llm-hub",
      "items": [
        "frontier-refresh",
        "mac-results"
      ]
    },
    {
      "repo": "stream-deck",
      "items": [
        "streamdeck-deploy"
      ]
    },
    {
      "repo": "task-os",
      "items": [
        "disk-cleanup",
        "verify-task-os"
      ]
    }
  ],
  "hooks": [
    {
      "nm": "chief_handover_sessionstart",
      "ev": "SessionStart",
      "block": false,
      "reach": "Claude only",
      "ds": "SessionStart hook — hand the standing fleet chief its last written run log"
    },
    {
      "nm": "index_lock_sessionstart",
      "ev": "SessionStart",
      "block": false,
      "reach": "Claude only",
      "ds": "SessionStart hook — report any fleet repo sitting on a stranded"
    },
    {
      "nm": "pre_commit_no_ai_trailer",
      "ev": "PreToolUse · Bash·PowerShell",
      "block": true,
      "reach": "Claude + Codex",
      "ds": "Block an AI attribution trailer on its way into git history or GitHub."
    },
    {
      "nm": "main_commit_guard",
      "ev": "PreToolUse · Bash·PowerShell",
      "block": true,
      "reach": "Claude only",
      "ds": "Refuse `git commit` on a repo's default branch."
    },
    {
      "nm": "gh_body_file_guard",
      "ev": "PreToolUse · Bash",
      "block": false,
      "reach": "Claude + Codex",
      "ds": "Nudge away from the two cross-shell payload traps that mangle GitHub bodies."
    },
    {
      "nm": "bash_cmdexe_syntax_guard",
      "ev": "PreToolUse · Bash",
      "block": true,
      "reach": "Claude + Codex",
      "ds": "Reject or nudge cmd.exe-only syntax passed to the Bash tool."
    },
    {
      "nm": "bash_windows_path_guard",
      "ev": "PreToolUse · Bash",
      "block": true,
      "reach": "Claude + Codex",
      "ds": "Block unquoted Windows drive-letter backslash paths in Bash commands."
    },
    {
      "nm": "secret_scan_guard",
      "ev": "PreToolUse · Bash·PowerShell·Read·Grep",
      "block": true,
      "reach": "Claude + Codex",
      "ds": "Block a live secret before it is committed, published to GitHub, or printed."
    },
    {
      "nm": "safe_kill_guard",
      "ev": "PreToolUse · Bash·PowerShell",
      "block": true,
      "reach": "Claude + Codex",
      "ds": "Block dangerous kill / push / commit-bypass / restart patterns."
    },
    {
      "nm": "venv_discipline",
      "ev": "PreToolUse · Bash·PowerShell",
      "block": true,
      "reach": "Claude + Codex",
      "ds": "Enforce the project's `.venv` discipline."
    },
    {
      "nm": "ui_proof_merge_guard",
      "ev": "PreToolUse · Bash·PowerShell",
      "block": true,
      "reach": "Claude only",
      "ds": "Refuse `gh pr merge` on a UX diff that has no `.proof/&lt;PR&gt;/index.html`."
    },
    {
      "nm": "context_filter_hook",
      "ev": "PreToolUse · Bash·PowerShell",
      "block": true,
      "reach": "Claude + Codex",
      "ds": "PreToolUse adapter for the local fleet context filter."
    },
    {
      "nm": "docs_dated_filename_guard",
      "ev": "PreToolUse · Write",
      "block": true,
      "reach": "Claude + Codex",
      "ds": "Block dated retrospective filenames under a `docs/` directory."
    },
    {
      "nm": "block_askuserquestion_chief",
      "ev": "PreToolUse · AskUserQuestion",
      "block": true,
      "reach": "Claude only",
      "ds": "Block `AskUserQuestion` from a chief-managed worker."
    },
    {
      "nm": "telegram_file_reply_guard",
      "ev": "PreToolUse · mcp__plugin_telegram_telegram__reply",
      "block": true,
      "reach": "Claude only",
      "ds": "Refuse a Telegram file reply outside the sender's private chat."
    },
    {
      "nm": "branch_before_edit_guard",
      "ev": "PreToolUse · Edit·Write·MultiEdit",
      "block": true,
      "reach": "Claude + Codex",
      "ds": "Block an edit on the default branch from a launcher-"
    },
    {
      "nm": "py_syntax_check",
      "ev": "PostToolUse · Edit·Write·MultiEdit",
      "block": true,
      "reach": "Claude + Codex",
      "ds": "Check every surviving Python target after a successful shared edit event."
    },
    {
      "nm": "hub_bypass_warn",
      "ev": "PostToolUse · Edit·Write·MultiEdit",
      "block": false,
      "reach": "Claude + Codex",
      "ds": "Nudge away from re-implementing the local LLM hub with an inline `claude -p`."
    },
    {
      "nm": "browser_stealth_lint",
      "ev": "PostToolUse · Edit·Write·MultiEdit",
      "block": false,
      "reach": "Claude + Codex",
      "ds": "Nudge when a browser-launch file is missing the anti-bot stealth kwargs."
    },
    {
      "nm": "edit_checks",
      "ev": "PostToolUse · Edit·Write·MultiEdit",
      "block": false,
      "reach": "Claude only",
      "ds": ""
    },
    {
      "nm": "notify_on_idle",
      "ev": "Notification",
      "block": false,
      "reach": "Claude only",
      "ds": "Ping Telegram when a live session needs attention — so you can stop babysitting."
    },
    {
      "nm": "session_state",
      "ev": "UserPromptSubmit",
      "block": false,
      "reach": "Claude only",
      "ds": "Persist per-session state for the Fleet Board."
    },
    {
      "nm": "chief_waiter_stop",
      "ev": "Stop",
      "block": true,
      "reach": "Claude only",
      "ds": "Stop hook: the chief may not end a turn with work in flight and no waiter armed."
    },
    {
      "nm": "restart_and_verify_webapp",
      "ev": "/restart-webapp (slash command)",
      "block": false,
      "reach": "Claude only",
      "ds": "Project-aware: kill the webapp PID, bring the webapp back, verify the new build."
    },
    {
      "nm": "conversation_capture",
      "ev": "Stop (opt-in per project)",
      "block": false,
      "reach": "Claude + Codex",
      "ds": "Opt-in Stop capture for native Claude/Codex/Copilot/agy stored transcripts."
    },
    {
      "nm": "session_index",
      "ev": "SessionStart (opt-in per project)",
      "block": false,
      "reach": "Claude only",
      "ds": "SessionStart hook — lazily index settled conversation captures."
    }
  ],
  "hooks_helpers": [
    {
      "nm": "_lib",
      "ds": "Shared helpers for the fleet-config hooks."
    },
    {
      "nm": "backup_private",
      "ds": "Thin CLI entry point for the daily fleet-private backup engine."
    },
    {
      "nm": "chief_inbox",
      "ds": "Chief inbox: a chief-managed worker's turn-end becomes a wake event."
    },
    {
      "nm": "codex_attention",
      "ds": "Notify Telegram when Codex is genuinely waiting for user input."
    },
    {
      "nm": "context_filter",
      "ds": "Local command-output compression for the fleet hook layer."
    },
    {
      "nm": "context_filter_cli",
      "ds": "CLI entrypoint for the fleet context filter."
    },
    {
      "nm": "conversation_index",
      "ds": "Tier-1 conversation index — a cheap, searchable layer over raw captures."
    },
    {
      "nm": "conversation_search",
      "ds": "Ranked full-text search over captured conversations."
    },
    {
      "nm": "conversation_title",
      "ds": "Set or clear the owner's title on one captured conversation."
    },
    {
      "nm": "hook_dispatch",
      "ds": "Run several hook modules in one process and answer once."
    },
    {
      "nm": "notify_complete",
      "ds": "Deterministic skill-completion Telegram ping — one canonical format per skill."
    },
    {
      "nm": "notify_send",
      "ds": "Fleet-wide Telegram notifier - fire a real, bot-identity notification."
    },
    {
      "nm": "session_state_codex",
      "ds": "Codex adapter for the Fleet Board session-state writer."
    },
    {
      "nm": "session_state_pi",
      "ds": "Pi adapter for the Fleet Board session-state writer."
    },
    {
      "nm": "work_summary",
      "ds": "Deterministic work-summary for a merged PR — file/LOC shape, no LLM."
    }
  ],
  "conventions": [
    {
      "ic": "📜",
      "nm": "global-CLAUDE.md",
      "reach": "all 4 agents",
      "ds": "Working method, conventions, git/PR pipeline, fleet doctrine &amp; gotchas — one file symlinked into every agent home."
    },
    {
      "ic": "🎨",
      "nm": "design.md + design.dark.md + design.web.md",
      "reach": "Claude (others via ~/.claude)",
      "ds": "Canonical visual identity + the floating bottom-tab nav contract for every web app; design.web.md is the contract for web pages."
    },
    {
      "ic": "🏔️",
      "nm": "single-home by altitude",
      "reach": "rule",
      "ds": "Universal → global-CLAUDE.md · shape-specific → project-scaffolding · instance → the repo's own CLAUDE.md. Enforced weekly by /context-audit."
    },
    {
      "ic": "📐",
      "nm": "project-scaffolding",
      "reach": "governance master",
      "ds": "The canonical scaffold every sister repo derives its CLAUDE.md from — conventions flow up, never diverge."
    }
  ],
  "coverage": {
    "total": 34,
    "claude_md": "33/34",
    "fleet_toml": "34/34"
  },
  "principles": [
    [
      "One source",
      "edit in fleet-config, live in every agent home via junctions"
    ],
    [
      "Derive, don't declare",
      "the map introspects install.ps1 + the dirs — it can't go stale"
    ],
    [
      "Describe vs enforce",
      "config-map is the weekly photo · /context-audit flags the drift"
    ],
    [
      "Degrade per agent",
      "hooks, statusline &amp; design bottom out at each agent's surface"
    ]
  ]
};
