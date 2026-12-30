"""Deterministic operations helper for the fleet chief.

The chief's board reads, dispatches, steering, issue lookups and teardown
checks run through this one CLI rather than inline shell and Python. Its
safety rails are mechanism, not prose: `refuse_dispatch` is a pure,
unit-tested function that refuses an occupied-repo dispatch, an at/over-cap
dispatch or an unconfirmed `yolo` before `dispatch` issues the POST that
would launch a session, and `verify` wraps
`skills/_lib/dirty_tree_check.py` so a worker's self-reported state is
re-checked instead of trusted.

Talks to the app-launcher webapp (port 8445, over HTTPS or plain HTTP,
whichever that port serves — `chief/launcher_scheme.py`; loopback bypasses all
auth via `BearerTokenMiddleware`) via stdlib
`urllib.request` only — never a `curl` subprocess, so the "curl consumed
the loop's stdin" bug class cannot recur. Every request is routed through
one `_request()` that calls `assert_loopback` first: the tool refuses to
ever become a remote-control surface, even if a future caller passes a
`--base-url` override.

`issues` is one exception: it shells to `gh issue view` (no batched "view
many issues" API exists), one process per ref, `stdin=DEVNULL` +
`creationflags=NO_WINDOW`. The win there is "chief runs one command", not
"one HTTP request" — the multi-repo loop is finally something the tool
owns instead of the model re-typing it. `escalate` is the other: it shells
to `hooks/notify_send.py` (its own docstring documents exactly this
standalone-CLI usage) rather than re-implementing the transport here —
hooks/ and skills/_lib/ are two independent trees by convention, so this
crosses that boundary via subprocess, never an import.

Subcommands
-----------
  board [--base-url URL] [--json]
      The ~12-line phone-readable digest: column counts, one line per live
      session, PR/job cards, running fleet-wide jobs (`/api/jobs`),
      the Claude weekly and Gemini rate-limit lines, and a `grokbot=` token
      (`up` | `down` | `signed-out` | `unknown (reason)`; read-only, from
      `grokbot/status.py`). A count or reading that
      can't be established prints `?` with its reason, never `0`/`None`.

  sessions [--base-url URL] [--json]
      Repo occupancy — the "is this repo already busy" question asked
      before every dispatch. One line per live session; a repo with more than
      one ends each of its lines `MULTIPLE_SESSIONS=<n>`, and `--json` maps
      each repo to a list. The caller's own session card is excluded (and
      named, on the human-readable path) so this answers the same question
      `dispatch` asks — see `dispatch` below. A session list the Board could
      not read prints `OCCUPANCY=unknown reason=...` and exits 1, never an
      empty repo list.

  inbox [--count [--older-than SECS]] [--stale-after SECS]
      Mailbox v2 reader (contract: docs/chief-mailbox.md).
      Moves stale claims (unacked for `--stale-after`, default 900 s) back to
      the inbox root, then claims every pending event into
      `chief-inbox/.claimed/<claimed_at_ms>-<id>.json` and prints the batch
      (`INBOX=events n=N reoffered=R dropped=D`, one line per event with its
      `id`, the excerpt below, then `ACK=`). Nothing is deleted until `ack`,
      so a chief that dies mid-turn is re-offered the same ids: at-least-once,
      deduped by `id`. `INBOX=empty` when there is nothing. `--count` claims
      nothing and prints `PENDING=<n>` by the doc's file-name rule
      (`PENDING=unknown` + exit 1 when the directory can't be listed).

  ack <id> [<id> ...]
      Retires handled events: deletes each id's claimed (or re-offered) file.
      `ACKED=<n>`, plus `ACK_MISSING=<id>` and exit 1 for an id with no file.

  queue <repo#n>... [--where back|front] [--model M] [--weight W] [--after COND]
  file-queue <repo> --title T --body-file F --label TYPE --model M
             [--brief-extra F] [--where back|front|only] [--weight W] [--after COND]
      File, brief, queue and place in one command (`chief/file_queue.py`).
      `queue` takes filed issues (the Board's "Queue from the Board" message);
      `file-queue` creates the issue first. Each row gets the standard brief
      (`chief-briefs/` in the hooks state dir), `after no-lane:<repo>` and one
      `QUEUED=... POSITION=` line. `front` keeps the order given from position 1;
      `back` goes before the `plan tail` anchor, else to the end. A closed,
      unread, record or already planned ref prints `QUEUE_REFUSED=` (exit 1).

  drain [--dry-run] [--plan-file PATH] [--base-url URL]
      Run after `wake` every turn (`chief/drain/drain.py`). With
      Settings' `auto_drain` on, queues open audit-managed issues that need no
      owner step and dispatches queued rows into free slots in plan order: its
      own with the per-kind brief, a hand-queued one only with its `brief` file,
      its `after` met and a free repo (else `DRAIN_SKIPPED=<ref> reason=...`).
      An off, missing or unreadable switch prints `DRAIN=off reason=...` and does
      nothing; the first refusal or unconfirmed dispatch ends the drain, except
      a repo another dispatch is starting a lane in, which is skipped
      (`reason=repo-dispatch-in-flight`).

  autopilot [--dry-run] [--plan-file PATH] [--inbox DIR] [--base-url URL]
      Close out finished chief lanes without the chief (`chief/autopilot.py`).
      Reads the mailbox without claiming; a `turn-end` or
      `session-end` from a chief-managed lane whose issue a merged PR closed,
      whose report shows nothing missing (no `VISUAL_PROOF=`, `OWNER_CHECK=` or
      `MAC_PREMERGE=` line short of a pass, no step or question for the owner)
      and whose checkout verifies clean is claimed by id, then `stop`, `plan set
      --status merged`, `sweep --apply` and `ack` run in order; anything else
      stays for the chief. Then `drain` once; an unconfirmed dispatch is looked
      for on the Board, never dispatched again. Every action is journalled with
      `actor: autopilot`. One `AUTOPILOT_EVENT` line per worker event, then
      `AUTOPILOT=done|dry-run closed=N left=N unknown=N`.

  doctor [--checkout PATH] [--base-url URL]
      Read-only check of this machine's chief setup (`chief/doctor.py`): the
      install (commit vs `origin/main`, `.venv`, the `~/.claude` hooks and
      skills links, every `settings.json` hook command's target and slashes),
      each read verb timed against its expected line, the mailbox, doorbell
      and waiter heartbeats, and the last 24 h of launcher and hook log
      errors grouped by message. One `CHECK <area>.<name>=pass|fail|unknown`
      line per fact, then `DOCTOR=pass|fail|unknown fails=<n> unknowns=<n>`;
      exit 0 only on pass. Paths, user and host names are redacted. The
      diagnostics run that wraps it: `.claude/skills/chief/diagnostics.md`.

  heal record|rerun|outcome|show <job_id> [--run RUN] [--cause C]
       [--issue R#N] [--pr R#N] [--base-url URL]
      Job self-heal (`chief/heal.py`). With Settings'
      `chief_job_self_heal` on, `record` keeps a failed run's cause class and
      fix in the machine-local ledger (never job output) and prints
      `HEAL_REPEAT=` for a cause class seen again; `rerun` fires the job once,
      only when it is `rerun_safe` and the fix PR's merge commit is in the
      primary checkout's HEAD; `outcome` reads that re-run's result. An off,
      missing or unreadable switch prints `HEAL=off reason=...` and writes
      nothing.

  context [<sid>] [--base-url URL]
      Context-window use from the launcher (`/api/claude-code/sessions/<sid>/
      context`, the statusline's `NN%c`); default: the live chief. A null
      reading prints `percent=unknown` with its reason, never 0, and exits 1.

  compact-due [--base-url URL]
      `COMPACT_DUE percent=<n> threshold=<t>` at/over the Settings threshold,
      else `COMPACT_NOT_DUE ...` or `COMPACT_OFF`; an unreadable percentage is
      `COMPACT_DUE=unknown reason=...` (exit 1), never "not due". `inbox` prints
      the same line, but only when due or unknown and only to the live chief;
      `hooks/chief_waiter_stop.py` holds the chief's turn end on it.

  handover append "<text>" | --file F
      Add one timestamped `### <UTC time>` block to the end of the live handover
      log (`HANDOVER_APPENDED=<bytes>`, or `HANDOVER_APPEND=failed reason=...`,
      exit 1, for an empty text, an unreadable file or a state folder under a code
      folder). Append mode only: earlier bytes never change, so the distill's offset
      and hash still hold. It is what clears `self-compact`'s stale-log refusal;
      `/handover-distill` never writes the log.

  email inbox [--limit N] | open <id> [--out DIR] | done <id> [--keep-copy --folder-path P]
      The owner's Outlook Inbox (never the archive) through folder-explorer's service
      API, read-only except `done`. Each verb first reads the launcher's
      `/api/email/status` and prints `EMAIL=off reason=...` (exit 1) unless it says
      available. `inbox`: `EMAIL=ok count=N`, then one `date | sender | subject |
      attachments | id` line per mail. `open`: writes `mail.txt` and each attachment
      into a scratch folder and prints their paths, never the text. `done` archives one
      mail on the owner's explicit ask: `EMAIL_DONE=<id>` only when folder-explorer
      confirms that mail, `EMAIL_DONE=unknown` when it can't tell (list the Inbox
      again before retrying). A failing route prints `EMAIL=failed state=...`.

  lane-compact [--focus TEXT] [--fresh-within S] [--base-url URL]
      A chief-dispatched lane compacts its own session, run when
      `hooks/lane_compact` held its turn end at its context threshold. Refuses
      for the chief, outside a launcher session, without a handoff written to
      `hooks/state/lane-handoffs/<sid>.md` within `--fresh-within` (600s), and
      while a `gate_evidence.py run` is live in the caller's tree (an unknown
      gate state refuses too). Then posts `/compact <focus>` to its own input.

  self-compact [--threshold N] [--focus TEXT] [--fresh-within S] [--base-url URL]
      The chief's *automatic* compaction of itself. The
      threshold comes from app-launcher Settings (`/api/board/chief-settings`;
      0 = off), else 30 with the fallback named. Refuses,
      each with its own message, unless the caller is the live chief, the
      percentage is known and at/over the threshold, and the handover log and
      plan were both written within `--fresh-within` (600s). Then posts
      `/compact <focus>` to its own input and reports the delivery verdict.
      An operator-typed `/compact` never passes through here and is never
      gated.

  exchange <sid> [--tail N] [--base-url URL]
      Last assistant text for a live session, tailed to N chars (default
      2000). `<sid>` accepts either a full session id or the 8-char prefix
      `board`/`sessions` actually print -- resolved against the board's live
      session ids before the lookup. A prefix matching
      >=2 live sessions fails as `UNRESOLVABLE reason=...`, never a silent
      pick and never `session_not_found`; a prefix/id matching no live
      session passes through unchanged and still gets the real
      `UNAVAILABLE reason=session_not_found`.

  issues <repo#n> [<repo#n> ...] [--owner OWNER]
      One state-table row per ref via `gh issue view`; a per-ref `gh`
      failure becomes an `error:` row rather than aborting the rest.

  owner-checks [--repo R ...]
      Every open owner-check item fleet-wide, read from the
      `needs-validation` / `needs-owner` labels (`skills/_lib/owner_check/`):
      one `<kind> <repo>#<N> since=… note=… reason=…` line each, `UNKNOWN=<repo>`
      for a repo that could not be read (exit 1), then `OWNER_ITEMS=`. Reads
      only; `owner_check list` is what writes a missing note.

  dispatch <repo> <number> [--mode start|yolo] [--model M] [--effort E]
           [--brief-file PATH] [--yolo-confirmed] [--allow-during-fleet-job]
           [--base-url URL]
      Refuses (exit 1, no POST) on an occupied repo, an at/over-cap
      worker count, a session list the Board could not read
      (`REFUSED=sessions not read`), a Board answer that is a stale copy of
      any age (`REFUSED=sessions stale`), a second `--owner-asked` start at
      worker cap 0 while the first is not on the Board yet (a 120 s hold,
      `chief/owner_hold.py`), a repo another dispatch path (`dispatch`,
      `drain`, `autopilot`) is starting a lane in and the Board does not list
      yet (`REFUSED=repo busy: ...` plus
      `DISPATCH=skipped reason=repo-dispatch-in-flight`; a per-repo hold
      taken before the occupancy read and dropped once the Board lists the
      lane, `chief/repo_hold.py`; an unreadable hold refuses as
      `repo dispatch hold not confirmed`), `yolo` without
      `--yolo-confirmed`, a `--brief-file`
      that is missing, unreadable or empty, or an issue labelled
      `needs-owner` (`docs/owner-check.md`; an unreadable issue only prints
      `WARNING=owner-check-unknown`). It also reads `/api/jobs` and
      prints `WARNING=fleet-job-running job=<id>` for each running
      fleet-wide job (`FLEET_JOB_PATTERNS`), or `WARNING=fleet-jobs-unknown`
      when that can't be read. A fleet-wide brief (`/propagate-vendored`,
      `/cleanup-fleet`) is refused while one runs, or while that is unknown,
      unless `--allow-during-fleet-job`. Otherwise POSTs
      `/api/board/issues/start` and marks the new session chief-managed
      (`skills/_lib/chief_managed.py`) with a fresh
      `dispatch_id`, printed as `DISPATCH_ID=` and carried by every
      mailbox event that worker writes, so
      `hooks/notify_on_idle.py` can route its blocked-on-input
      notifications to chief instead of the human ping.

      Neither refusal counts the *calling* session, identified by the
      launcher's own `APP_LAUNCHER_SESSION_ID` stamp.
      The standing chief runs as an ordinary PTY in `fleet-config`, so
      counting its card would make that one repo — the repo the fleet's hooks,
      skills and runners live in — permanently undispatchable. Every *other* live
      session still occupies its repo: a second worker is refused exactly as
      before.

      `--brief-file` carries the lane's scope, queue and
      constraints *in its launch command* — the one channel a lane trusts as
      coming from the owner. The text rides the POST as `brief`; the launcher
      stores it in a file it owns and launches `/issue-<mode> <N> --brief
      <path>`, printed back as `LAUNCHED=`. A later `say`
      arrives as unsigned paste and can never grant shipping.

      `--effort low|medium|high|xhigh` rides the POST as `effort` and prints
      `EFFORT=<e> applied=yes` only when the launcher's response echoes it;
      otherwise `applied=not-confirmed` with the reason.

  chief-sid [--base-url URL]
      Prints `CHIEF_SID=<sid>` (or `none`) for the live standing chief —
      the lookup `notify_on_idle.py` shells out to before pushing a
      chief-managed worker's notification into chief's own session.

  say <sid> [--file PATH] [--verify] [--timeout SECS] [--poll-interval SECS]
      [--base-url URL]
      Sends `--file`'s content (or stdin) as session input. Never accepts
      prose as a bare CLI arg — `say` is a pure pipe, it never composes
      the brief. `--verify` polls the session's exchange
      after posting instead of trusting the endpoint's `{"ok": true}` — the
      endpoint can report success for a message that was never submitted.
      Four verdicts; only DELIVERED exits 0:

        DELIVERED  positive evidence only: the exchange advanced past a send
                   that was submitted immediately, or — for a `deferred` send
                   — the watcher's `last_input` confirms the submit. A
                   deferred send's exchange movement is never proof: the
                   target is mid-turn by definition.
        PENDING    delivery likely, unconfirmed: the target is mid-turn
                   (board says `working`, *or* it emitted output in the last
                   few seconds), its output age could not
                   be read at all, or the submit is with the deferred watcher
                   (`deferred`) which has not reported
                   within `--timeout` — no verdict reached; re-read the
                   session's `last_input` later. Exits 1.
        STRANDED   positively not delivered — either the exchange never
                   advanced on a target that is demonstrably quiet, or the
                   endpoint said so outright (`not_ingested`/`dropped`, or
                   the watcher's `defer_timeout`/`defer_vanished`/
                   `defer_unclear`/`defer_failed` on `last_input`). Never reached by
                   fallthrough: it always rests on positive evidence.
        UNKNOWN    the exchange could not be *read*. Genuinely unresolvable
                   — never merely "un-advanced", which is STRANDED.

      Every non-DELIVERED verdict carries the target's status and
      last-output age, and exits non-zero. Never auto-retries, on any
      verdict; a resent steer can double-execute a shipping command, so
      that is the caller's call. Plain `say` (no `--verify`) reports
      `FAILED` on a rejected POST rather than raising.

  stop <sid> [--kill] [--base-url URL]
      `quit` by default; `--kill` must be explicit.

  escalate [--file PATH]
      A visibly distinct, higher-priority Telegram ping ("chief needs
      The owner specifically") — routes to the `attention` category via
      `hooks/notify_send.py`, never a routine worker status.

  verify <repo> --expect merged|built [--branch NAME]
         [--default-branch NAME]
      Post-flight dirty-tree check (wraps `skills/_lib/dirty_tree_check.py`)
      — run by chief, never by the worker being checked,
      right before a worker's self-reported "shipped ✅" is trusted onward.
      `<repo>` is a fleet-registry name (resolved via
      `skills/_lib/fleet_core/fleet_repo_scan.py`) or a literal path. Exits 1 on
      STATUS=DIRTY *and* on STATUS=UNKNOWN (the repo could not be read, so
      the self-report is unverified — relaying it as verified would be the
      same false pass) so a caller can gate on the exit code, not just parse
      text. UNKNOWN is never reported as DIRTY.

  sweep [--apply] [--root DIR]
      The chief's worktree sweep: one line per
      `<repo>-wt-<N>` folder and per other registered worktree, with its class
      and evidence -- `finished` (clean, nothing beyond the default branch, a
      tree identical to one it carries since the lane forked, every patch
      already in it, or all of it in a merged PR),
      `in-use` (a live session's cwd or a live active-issue marker),
      `has-work` (dirty or unmerged -- the only class the chief asks about),
      `orphan-empty` (empty non-git folder) or `unknown` (not established) --
      then a SUMMARY line and one `SESSION` line per chief-managed
      `idle-finished` session with its issue state (`stoppable` when CLOSED,
      for `stop`). Read-only by default; `--apply` removes `finished` via
      `worktree_claim.remove_worktree` (one not named `<repo>-wt-*` is kept)
      and `orphan-empty` via `rmdir`, and a
      folder that will not go stays and is reported (exit 1). Never kills a
      process. The logic lives in `skills/_lib/chief/chief_sweep.py`.
      Without `--root` it also lists every fleet primary behind
      `origin/<default>` (one `BEHIND`/`UNKNOWN` line each, fetched fresh) and a
      `STALE_PRIMARIES=` summary, so a primary left behind by a wave stays
      visible until it is live. Read-only; landing is
      `skills/_lib/vendored_wave/primaries.py land`.

  plan <show|lane|drop-lane|add|set|move|remove|wait|ask|unwait|remind|fire-reminders|tail|clear> ...
      The only writer of `~/.claude/hooks/state/chief-plan.json`, the plan the
      Board's "Chief's plan" card renders. One line per update: `plan add app-launcher#N
      "title"`, `plan set app-launcher#N --status gate`, `plan lane
      app-launcher gate --item "#N"`, `plan wait "text" --ref repo#N`,
      `plan ask "question" --ref repo#N --detail ... --recommend ... --option
      "Label::desc" --recommended Label`, `plan unwait <id>`. `plan remind repo#N
      --when <ISO time | after-job:ID> --note "..."` stores a follow-up and `plan
      fire-reminders` (the launcher's call) turns a due one into one mailbox event.
      Validates the whole v1 document and replaces it atomically, or writes
      nothing and exits 2. The logic lives in `skills/_lib/chief_plan.py`, the
      contract in `docs/chief-plan.md`.

  note "<text>" [--kind K] [--ref repo#N]
      Journals one line for the Board's "since you last looked" card
      (`chief/journal.py`, format in `docs/chief-journal.md`): `NOTE=appended`,
      or `NOTE=skipped reason=duplicate` when it repeats the newest entry for
      the same kind + ref. Every `plan` transition journals itself; run `note`
      for a change no plan command covers.

`--verify`'s four-verdict classification is **not** here: the exchange-marker
parser, the precedence rules, the output-age measurement they rest on and the
verdict/reason rendering are one self-contained subsystem, and they live in
`skills/_lib/chief/steer_delivery.py`. This module fetches the
facts and prints the line; that one decides.

stdlib only, plus the `gh` CLI for `issues`.
"""

# The body lives in the `chief/` package beside this file, one module per
# concern (see `chief/__init__.py`). This file stays the entry point the chief
# calls by path and the import surface its tests and `send_file.py` use; a test
# that replaces a function patches the module that owns it (`chief.launcher`,
# `chief.mailbox`, `chief.rails`), reachable here as `chief_ops.launcher` etc.

from __future__ import annotations

import http.client
import logging
import sys
import urllib.error
from pathlib import Path
from typing import List, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent))
import chief_managed  # noqa: E402
from chief import cli, commands, compact, digest, dispatch, launcher, mailbox, rails  # noqa: E402
from chief.commands import (  # noqa: E402
    cmd_board,
    cmd_exchange,
    cmd_say,
    cmd_stop,
    cmd_verify,
)
from chief.compact import (  # noqa: E402
    format_context_line,
    resolve_compact_threshold,
    self_compact_refusal,
)
from chief.digest import _fmt_age, format_board_digest  # noqa: E402
from chief.dispatch import cmd_dispatch  # noqa: E402
from chief.launcher import (  # noqa: E402
    DEFAULT_BASE_URL,
    _request,
    assert_loopback,
    fetch_exchange_marker,
    fetch_issue_state,
    fetch_session_card,
    post_session_input,
)
from chief.mailbox import (  # noqa: E402
    CLAIM_READ_ATTEMPTS,
    CLAIM_READ_BACKOFF_SECONDS,
    CLAIM_STALE_SECONDS,
    CLAIMED_DIRNAME,
    INBOX_EVENT_TTL_SECONDS,
    LOGGER,
    _now_ms,
    ack_events,
    chief_inbox_dir,
    claim_mailbox,
    count_pending,
    format_mailbox_batch,
    reoffer_stale_claims,
    resolve_autopilot,
    resolve_wake_mode,
)
from chief.rails import (  # noqa: E402
    LAUNCHER_SESSION_ID_ENV_VAR,
    alive_worker_count,
    caller_session_id,
    find_chief_session,
    find_session_status,
    is_fleet_wide_brief,
    parse_issue_ref,
    refuse_dispatch,
    repo_occupancy,
    resolve_repo_path,
    resolve_session_id,
    running_fleet_jobs,
)
from fleet_core.utf8_stdio import ensure_utf8_stdio  # noqa: E402

ensure_utf8_stdio()

__all__ = [
    "chief_managed", "cli", "commands", "compact", "digest", "dispatch", "launcher", "mailbox", "rails",
    "cmd_board", "cmd_dispatch", "cmd_exchange", "cmd_say", "cmd_stop", "cmd_verify",
    "format_context_line", "resolve_compact_threshold", "self_compact_refusal",
    "_fmt_age", "format_board_digest",
    "DEFAULT_BASE_URL", "_request", "assert_loopback", "fetch_exchange_marker",
    "fetch_issue_state", "fetch_session_card", "post_session_input",
    "CLAIM_READ_ATTEMPTS", "CLAIM_READ_BACKOFF_SECONDS", "CLAIM_STALE_SECONDS",
    "CLAIMED_DIRNAME", "INBOX_EVENT_TTL_SECONDS", "LOGGER",
    "_now_ms", "ack_events", "chief_inbox_dir", "claim_mailbox",
    "count_pending", "format_mailbox_batch", "reoffer_stale_claims",
    "resolve_autopilot", "resolve_wake_mode",
    "LAUNCHER_SESSION_ID_ENV_VAR", "alive_worker_count", "caller_session_id",
    "find_chief_session", "find_session_status", "is_fleet_wide_brief", "parse_issue_ref",
    "refuse_dispatch", "repo_occupancy", "resolve_repo_path", "resolve_session_id",
    "running_fleet_jobs", "main",
]


def main(argv: Optional[List[str]] = None) -> int:
    args = cli.build_parser(__doc__).parse_args(argv)
    # Breadcrumbs go to stderr, so every command's stdout format is unchanged.
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    try:
        return args.func(args)
    except (ValueError, urllib.error.URLError, TimeoutError, ConnectionResetError,
            ConnectionAbortedError, http.client.HTTPException) as exc:
        failure = launcher.transport_failure(exc)
        if failure is not None:
            print(failure[0])
            return failure[1]
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
