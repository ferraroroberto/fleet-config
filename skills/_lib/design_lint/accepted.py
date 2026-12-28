"""Accepted design-drift exceptions — a repo's `[[design.accepted]]` table.

A contract finding can be accurate and its proposed fix still wrong for one
repo: local-llm-hub-lite's `app-icon-family` FAIL (no `brand_gen.render_set`
caller) is true, but its icons are byte-identical copies of upstream
local-llm-hub's generated set and the fork refuses the generator dependency.
With nowhere to record that verdict, `/design-sync` re-filed it on every run.

A repo declares the verdict once, in its own `.fleet.toml`. The minimal entry
accepts a repo-level finding, one with no evidence file such as
`rendered-leg`:

    [[design.accepted]]
    check  = "rendered-leg"
    reason = "no live instance on this host; the rendered leg runs in CI"

Adding `detail` pins it to that exact detail. A finding with an evidence file
needs `target` and `detail`:

    [[design.accepted]]
    check        = "app-icon-family"                # contracts id
    target       = "app_web/static/index.html"      # the finding's evidence file
    detail       = "shared brand_gen.render_set generator not adopted"
    reason       = "byte-identical copies of upstream's generated set"
    record       = "https://github.com/<owner>/<repo>/issues/23"   # optional
    identical_to = "../local-llm-hub"               # optional assertion ...
    paths        = ["app_web/static/icon-180.png"]  # ... re-checked every run

Three rules keep an exception from becoming permanent blindness:

- It matches only the exact `detail` it accepted, when it names one, apart
  from the line numbers after its paths: a contract detail embeds
  `<path>:<line>`, for more than one file at times, and an edit above a
  flagged element would otherwise strand the entry. A new problem in the same check
  changes the message, so the finding is raised again. An entry without
  `target` never matches a finding that has an evidence file.
- A declared assertion is re-verified every run: each path's committed blob
  must hash identical in both repos. A mismatch, or anything that stops the
  comparison being made at all (missing sibling repo, unreadable blob), keeps
  the finding raised — unknown is never accepted. The sibling path is relative
  to the primary checkout, also when a linked worktree is the one linted.
- Nothing is dropped. An accepted finding stays in the output as `ACCEPTED`;
  a declaration that matches nothing, or is malformed, becomes a WARN row.

Committed blobs, not the working tree, for the same reason as
`vendored_drift`: these checkouts store LF and check out CRLF, so a
filesystem read of a text file would differ from its own blob.

The same table also holds `/design-review` exceptions:
an entry with a `rule` key (a `design.rubric.toml` rule id) and no `check`
belongs to `design_review.filing` and is skipped here without a WARN row.
"""
from __future__ import annotations

import hashlib
import re
import subprocess
import sys
from pathlib import Path
from typing import List, Optional, Tuple

# Sibling top-level module in skills/_lib, reached as `files.py` reaches it.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import git_run  # noqa: E402
from fleet_core import fleet_toml  # noqa: E402

ROW_ID = "accepted-exception"
_REQUIRED = ("check", "reason")
# A `target` pins the entry to one evidence file, and then the exact `detail`
# is required too, as it always was.
_REQUIRED_WITH_TARGET = ("check", "target", "detail", "reason")
_LINE_SUFFIX_RE = re.compile(r":\d+$")
# The line number of any `path.ext:line` a detail names.
_PATH_LINE_RE = re.compile(r"(\.[A-Za-z]+):\d+")


def _row(detail: str) -> dict:
    return {"id": ROW_ID, "status": "WARN", "detail": detail, "evidence": ".fleet.toml"}


def accepted_array(root: Optional[Path], what: str) -> Tuple[List[object], Optional[str]]:
    """The raw `[[design.accepted]]` array of a repo's `.fleet.toml`, plus the one
    problem that stopped it loading (`what` names the kind of entry in the text).

    The one reader both `/design-sync` (`load_accepted`) and `/design-review`
    (`design_review.filing.load_accepted_rules`) parse their entries from, so a
    change to where the array lives lands in both. A missing file, `design`
    table or `accepted` key is `([], None)`."""
    if root is None:
        return [], None
    data, error = fleet_toml.load_checked(Path(root))
    if error:
        return [], f"could not read .fleet.toml, so no accepted {what} applies: {error}"
    design = (data or {}).get("design")
    raw = design.get("accepted") if isinstance(design, dict) else None
    if raw is None:
        return [], None
    if not isinstance(raw, list):
        return [], "[design] must hold an array of [[design.accepted]] tables"
    return raw, None


def load_accepted(root: Path) -> Tuple[List[dict], List[dict]]:
    """Valid `[[design.accepted]]` entries, plus a WARN row per unusable one.

    No `.fleet.toml`, or one without a `design` table, is `([], [])` — a repo
    that declares nothing behaves exactly as before."""
    raw, problem = accepted_array(root, "exception")
    if problem:
        return [], [_row(problem)]

    entries: List[dict] = []
    problems: List[dict] = []
    for index, entry in enumerate(raw, start=1):
        label = f"[[design.accepted]] #{index}"
        if not isinstance(entry, dict):
            problems.append(_row(f"{label} is not a table"))
            continue
        if "rule" in entry and "check" not in entry:
            # A `/design-review` rubric-rule exception:
            # read by `design_review.filing.load_accepted_rules`, not a
            # `design_lint` contract finding — neither a match nor a problem here.
            continue
        if "target" in entry:
            required = _REQUIRED_WITH_TARGET
        else:
            required = _REQUIRED + (("detail",) if "detail" in entry else ())
        missing = [k for k in required
                   if not isinstance(entry.get(k), str) or not entry[k].strip()]
        if missing:
            problems.append(_row(f"{label} ignored: missing {', '.join(missing)}"))
            continue
        if "identical_to" in entry or "paths" in entry:
            upstream, paths = entry.get("identical_to"), entry.get("paths")
            if not (isinstance(upstream, str) and upstream.strip()
                    and isinstance(paths, list) and paths
                    and all(isinstance(p, str) and p.strip() for p in paths)):
                problems.append(_row(f"{label} ignored: identical_to and paths go together "
                                     "(a repo path and a non-empty list of file paths)"))
                continue
        entries.append({**entry, "_label": label})
    return entries, problems


def _blob_sha256(repo: Path, path: str) -> Optional[str]:
    try:
        out = git_run.run_git_bytes(["-C", str(repo), "show", f"HEAD:{path}"], timeout=15)
    except (OSError, subprocess.SubprocessError):
        return None
    if out.returncode != 0:
        return None
    return hashlib.sha256(out.stdout).hexdigest()


def _sibling_base(root: Path) -> Path:
    """Where a relative `identical_to` starts from: `root`, or for a linked git
    worktree the same folder in the primary checkout. A worktree can sit
    anywhere (the update bot gates in a temp folder), so the repo's siblings are
    only beside the primary. Anything git cannot answer leaves `root`."""
    try:
        out = git_run.run_git(["-C", str(root), "rev-parse", "--path-format=absolute",
                               "--git-dir", "--git-common-dir", "--show-prefix"], timeout=15)
    except (OSError, subprocess.SubprocessError):
        return root
    lines = out.stdout.splitlines()
    if out.returncode != 0 or len(lines) < 2:
        return root
    git_dir, common_dir = Path(lines[0]), Path(lines[1])
    # Equal in a primary checkout; a bare repo has no checkout to sit beside.
    if git_dir == common_dir or common_dir.name != ".git":
        return root
    return common_dir.parent / (lines[2] if len(lines) > 2 else "")


def verify(root: Path, entry: dict) -> Tuple[str, str]:
    """(`pass` | `fail` | `unknown` | `none`, why) for an entry's assertion."""
    if "identical_to" not in entry:
        return "none", "no verifiable assertion declared"
    upstream = (_sibling_base(root) / entry["identical_to"]).resolve()
    if not upstream.is_dir():
        return "unknown", f"{entry['identical_to']} not found"
    mismatched: List[str] = []
    for path in entry["paths"]:
        ours, theirs = _blob_sha256(root, path), _blob_sha256(upstream, path)
        if ours is None or theirs is None:
            side = "this repo" if ours is None else entry["identical_to"]
            return "unknown", f"could not read committed {path} in {side}"
        if ours != theirs:
            mismatched.append(path)
    if mismatched:
        return "fail", (f"sha256 differs from {entry['identical_to']}: "
                        + ", ".join(mismatched))
    return "pass", (f"sha256 identical to {entry['identical_to']} for "
                    f"{len(entry['paths'])} path(s)")


def _without_lines(detail: str) -> str:
    """`detail` with every `path:line` number blanked, so an entry pins the
    message and the files but not where in them the elements sit."""
    return _PATH_LINE_RE.sub(r"\1:", detail)


def _matches(entry: dict, finding: dict) -> bool:
    """A targeted entry matches its file and its detail, line numbers aside, exact otherwise. One without `target`
    matches only a repo-level finding (no evidence file), and its detail only
    when it gives one."""
    if finding.get("status") not in ("WARN", "FAIL") or finding.get("id") != entry["check"]:
        return False
    evidence = _LINE_SUFFIX_RE.sub("", finding.get("evidence") or "")
    detail = _without_lines(finding.get("detail") or "")
    accepted = _without_lines(entry["detail"]) if "detail" in entry else detail
    if "target" not in entry:
        return not evidence and detail == accepted
    return evidence == entry["target"] and detail == accepted


def apply_accepted(root: Path, checks: List[dict]) -> List[dict]:
    """Mark findings covered by a live exception `ACCEPTED`, never drop them.

    A matched finding whose assertion fails or cannot be established keeps
    its WARN/FAIL status, with the reason appended to its detail. Declarations
    that match no finding, or cannot be used, are appended as WARN rows."""
    entries, out_rows = load_accepted(root)
    if not entries and not out_rows:
        return checks
    used = set()
    result: List[dict] = []
    for finding in checks:
        entry = next((e for e in entries
                      if e["_label"] not in used and _matches(e, finding)), None)
        if entry is None:
            result.append(finding)
            continue
        used.add(entry["_label"])
        state, why = verify(root, entry)
        if state in ("fail", "unknown"):
            result.append({
                **finding,
                "detail": (f"{finding['detail']} [accepted exception not applied, "
                           f"assertion {state}: {why}]"),
                "exception": {"state": f"verify-{state}", "why": why},
            })
            continue
        result.append({
            **finding,
            "status": "ACCEPTED",
            "accepted": {
                "raised_status": finding["status"],
                "reason": entry["reason"],
                "record": entry.get("record", ""),
                "verified": why,
            },
        })
    for entry in entries:
        if entry["_label"] not in used:
            scope = f"on {entry['target']}" if "target" in entry else "repo-level"
            out_rows.append(_row(
                f"{entry['_label']} ({entry['check']} {scope}) matched no "
                "current WARN/FAIL finding with that detail; update or remove it"))
    return result + out_rows
