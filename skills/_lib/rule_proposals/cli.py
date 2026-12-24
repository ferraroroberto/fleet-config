"""File an audit run's rule proposals (`core.py` states the rules).

  known [--repo R]...      one `KNOWN=<name>|state=...|repo=...` line per proposal already filed
                           (project-scaffolding always included), or `KNOWN=none`.
                           Reuse these names. `--classes` adds one `CLASS=<name>|kind=...` line per
                           class the codebase audit has a reading of (`CLASS=unknown` when unreadable).
  file --proposals F... [--dry-run] [--max N] [--out DIGEST.md]
                           print the digest section and a `RULE_PROPOSALS=` line
  audit --from PATH... --audited N [--dry-run] [--date D] [--out DIGEST.md] [--state-out LINES.txt]
                           the codebase audit's run (`classes.py` states the rules): print the
                           digest section and an `AUDIT_CLASSES=` line. PATH is a proposal file or
                           a folder of `*.proposals.json`; N is the repos audited. `--state-out`
                           gets the `class:` lines for the digest state, and is not written when
                           the previous state could not be read.

A proposal file is `{"proposals": [{"name", "kind", "verdict": "check"|"taste",
"enforcer", "matches", "false_positives", "owner_repo", "reason",
"evidence": [{"repo", "at": "path:line"}]}]}`. A `check` needs enforcer, matches and
false_positives; `taste` needs reason.
`audit` takes `"kind": "security"|"bug"` and `"verdict": "check"|"one-off"`; a `one-off` needs a
reason, and a bug one `what`, `fix` and `quote` on every evidence item.

Exit 0; 1 when an entry was incomplete or something could not be filed or read;
2 when a proposal file cannot be read (nothing is filed).
"""

from __future__ import annotations

import argparse
import datetime
import json
import sys
from pathlib import Path
from typing import Optional

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import audit_issue  # noqa: E402
from fleet_core.utf8_stdio import ensure_utf8_stdio  # noqa: E402

from rule_proposals import classes, core  # noqa: E402


def read_entries(paths: list[Path]) -> list[object]:
    """Every entry of every file. Raises `ValueError` on a file that is not a proposal file."""
    entries: list[object] = []
    for path in paths:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        if not isinstance(data, dict) or not isinstance(data.get("proposals"), list):
            raise ValueError(f"{path.name} has no 'proposals' list")
        entries += data["proposals"]
    return entries


def cmd_known(repos: list[str], with_classes: bool = False, gh: core.Gh = audit_issue.gh,
              issues: classes.Issues = audit_issue) -> int:
    failed = found = 0
    if with_classes:
        state = classes.load_state(issues)
        failed += state is None
        rows = [f"CLASS={name}|kind={row['kind']}" for name, row in sorted(state["classes"].items())] if state else []
        print("\n".join(rows) or ("CLASS=unknown" if state is None else "CLASS=none"))
    for repo in dict.fromkeys((core.SCAFFOLD, *repos)):
        try:
            known = core.list_known(repo, gh)
        except (SystemExit, ValueError, KeyError, TypeError):
            print(f"KNOWN=unknown|repo={repo}")
            failed += 1
            continue
        found += len(known)
        for name, row in sorted(known.items()):
            print(f"KNOWN={name}|state={row['state'].lower()}|repo={repo}")
    if not found and not failed:
        print("KNOWN=none")
    return 1 if failed else 0


def cmd_file(paths: list[Path], dry_run: bool, max_new: int, out: Optional[Path],
             gh: core.Gh = audit_issue.gh) -> int:
    try:
        entries = read_entries(paths)
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        print(f"RULE_PROPOSALS=unknown reason={type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    proposals, invalid = core.merge(entries)
    rows = core.file_proposals(proposals, gh, dry_run, max_new)
    section = "\n".join(core.digest_lines(rows, invalid)) + "\n"
    if out is not None:
        out.write_text(section, encoding="utf-8")  # runtime-write-exempt: the caller names this run's digest file
    print(section)
    if dry_run:
        for row in rows:
            if row["outcome"] == "would-create":
                print(f"--- would file on {row['target']}: rule-proposal: {row['name']}\n{row['body']}")
    print(core.summary_line(rows, invalid))
    return 1 if invalid or any(r["outcome"] == "unknown" for r in rows) else 0


def cmd_audit(sources: list[Path], audited: int, dry_run: bool, today: str, out: Optional[Path],
              state_out: Optional[Path], gh: core.Gh = audit_issue.gh, issues: classes.Issues = audit_issue) -> int:
    try:
        paths = [p for s in sources for p in (sorted(s.glob("*.proposals.json")) if s.is_dir() else [s])]
        entries = read_entries(paths)
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        print(f"AUDIT_CLASSES=unknown reason={type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    result = classes.run(entries, audited, today, gh, issues, dry_run)
    section = "\n".join(result["digest"]) + "\n"
    if out is not None:
        out.write_text(section, encoding="utf-8")  # runtime-write-exempt: the caller names this run's digest file
    if state_out is not None and result["state_lines"] is not None:
        text = "\n".join(result["state_lines"]) + "\n"
        state_out.write_text(text, encoding="utf-8")  # runtime-write-exempt: the caller names this run's state file
    print(section)
    for name, body in result["bodies"]:
        print(f"--- would file on {core.SCAFFOLD}: rule-proposal: {name}\n{body}")
    print(result["summary"])
    return 1 if result["failed"] else 0


def main(argv: Optional[list[str]] = None) -> int:
    ensure_utf8_stdio()
    parser = argparse.ArgumentParser(description="Rule proposals from the model-judged audits.")
    sub = parser.add_subparsers(dest="cmd", required=True)
    known = sub.add_parser("known")
    known.add_argument("--repo", action="append", default=[])
    known.add_argument("--classes", action="store_true", help="also list the codebase audit's finding classes")
    file_ = sub.add_parser("file")
    file_.add_argument("--proposals", type=Path, nargs="+", required=True)
    file_.add_argument("--dry-run", action="store_true", help="read existing proposals, write nothing")
    file_.add_argument("--max", type=int, default=core.MAX_NEW, dest="max_new")
    file_.add_argument("--out", type=Path, default=None, help="also write the digest section here")
    audit = sub.add_parser("audit")
    audit.add_argument("--from", type=Path, nargs="+", required=True, dest="sources")
    audit.add_argument("--audited", type=int, required=True, help="repos audited this run, clean ones included")
    audit.add_argument("--dry-run", action="store_true", help="read GitHub, write nothing to it")
    audit.add_argument("--date", type=datetime.date.fromisoformat, default=datetime.date.today())
    audit.add_argument("--out", type=Path, default=None, help="also write the digest section here")
    audit.add_argument("--state-out", type=Path, default=None, help="write the class lines of the digest state here")
    args = parser.parse_args(argv)
    if args.cmd == "known":
        return cmd_known(args.repo, args.classes)
    if args.cmd == "audit":
        return cmd_audit(args.sources, args.audited, args.dry_run, args.date.isoformat(), args.out, args.state_out)
    return cmd_file(args.proposals, args.dry_run, args.max_new, args.out)


if __name__ == "__main__":
    sys.exit(main())
