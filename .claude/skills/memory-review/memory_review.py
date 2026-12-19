"""`/memory-review` helper: every deterministic step of the monthly memory review.

The skill body judges (classifier sub-agents, the review page); this module
counts, routes, moves and records. It never deletes a memory: a retired file is
moved into a dated archive folder outside the auto-loaded memory folders, its
index line is removed, and the move is logged. It never prints memory text: a
credential-shaped line is reported as a file name and a count.

Subcommands (all take `--claude-home`, default `~/.claude`, so tests run on a
synthetic tree):

  inventory           list every store, write `<date>.inventory.json`
  batches N           split the inventory into N classifier batch files
  merge F [F ...]     validate classifier output, route every row, write the review
  apply --source S    archive the rows of one source (`clear` or `owner`)
  envelope            write the page's database ops for the unclear rows
  published           record the page's slug and link
  readback F          attach the owner's page decisions to the review rows
  record              log a step the orchestrator did by hand (rewrite, merge...)
  digest              counts only, safe for Telegram

Contract: `docs/skills/memory-review.md`. Exit 0 ok, 2 bad input.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import re
import sqlite3
import sys
from collections import Counter
from collections.abc import Iterable
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "skills" / "_lib"))
from fleet_core import runtime_files
from fleet_core.hooks_state import atomic_write_text

CLASSES = ("keep", "stale", "superseded", "duplicate", "contradiction", "promote", "junk")
# Classes a run may apply on its own: each retires a memory whose content lives
# elsewhere (or nowhere true), so archiving it loses nothing.
AUTO_CLASSES = ("stale", "superseded", "duplicate", "junk")
DECISIONS = ("keep", "archive", "rewrite", "merge", "move", "promote", "retire-store")
DEFAULT_DECISION = {
    "keep": "keep", "stale": "archive", "superseded": "archive", "duplicate": "archive",
    "junk": "archive", "contradiction": "rewrite", "promote": "promote",
}
INDEX = "MEMORY.md"
STATE_DIRNAME = "memory-review"
ARCHIVE_DIRNAME = "memory-archive"
# A row id stays stable across runs so a page document and a review row match.
ID_LEN = 12

CREDENTIAL_PATTERNS = [re.compile(p) for p in (
    r"sk-[A-Za-z0-9_-]{20,}",
    r"gh[pousr]_[A-Za-z0-9]{30,}",
    r"github_pat_[A-Za-z0-9_]{20,}",
    r"xox[abprs]-[A-Za-z0-9-]{10,}",
    r"AKIA[0-9A-Z]{16}",
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----",
    r"\b\d{8,10}:[A-Za-z0-9_-]{35}\b",
    r"(?i)\b(password|passwd|secret|api[_-]?key|token)\b\s*[:=]\s*['\"]?[^\s'\"]{8,}",
)]
INDEX_LINK = re.compile(r"\]\(([^)]+)\)")


def now_iso() -> str:
    return dt.datetime.now(dt.UTC).replace(microsecond=0).isoformat()


def row_id(store: str, file: str) -> str:
    # security-exempt: a short stable memory id, not a signature; changing it would re-key every ledger entry
    return hashlib.sha1(f"{store}/{file}".encode(), usedforsecurity=False).hexdigest()[:ID_LEN]


class Paths:
    """Every location the helper reads or writes, rooted at one Claude home."""

    def __init__(self, home: Path, date: str, drive_root: Path | None = None) -> None:
        self.home = home
        self.drive_root = drive_root
        self.date = date
        self.projects = home / "projects"
        self.state = home / "hooks" / "state" / STATE_DIRNAME
        self.archive = home / ARCHIVE_DIRNAME / date

    def state_file(self, suffix: str) -> Path:
        return self.state / f"memory-review-{self.date}{suffix}"

    @property
    def review(self) -> Path:
        return self.state_file(".json")


def load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path: Path, data: Any) -> None:
    runtime_files.make_dirs(path.parent, parents=True, exist_ok=True)
    atomic_write_text(path, json.dumps(data, indent=1, ensure_ascii=False))


# ---------------------------------------------------------------- inventory

def resolve_project(store: str, drive_root: Path | None = None) -> Path | None:
    """The folder a store's encoded name stands for, or None when it is gone.

    Claude Code encodes a cwd by turning `:`, `\\`, `/` and `.` into `-`, so the
    name is ambiguous; walk the real filesystem trying each split. `drive_root`
    stands in for the drive (tests)."""
    parts = store.split("-")
    if len(parts) < 3 or len(parts[0]) != 1 or parts[1] != "":
        return None
    return _walk(drive_root or Path(f"{parts[0]}:/"), parts[2:])


def _walk(base: Path, tokens: list[str]) -> Path | None:
    if not tokens:
        return base if base.is_dir() else None
    for take in range(1, len(tokens) + 1):
        chunk = tokens[:take]
        name = "-".join(chunk)
        candidates = [name]
        if chunk[0] == "" and len(chunk) > 1:
            candidates.append("." + "-".join(chunk[1:]))
        for cand in candidates:
            if cand and (base / cand).is_dir():
                found = _walk(base / cand, tokens[take:])
                if found is not None:
                    return found
    return None


def credential_hits(text: str) -> int:
    return sum(len(p.findall(text)) for p in CREDENTIAL_PATTERNS)


def frontmatter(text: str) -> dict[str, str]:
    if not text.startswith("---"):
        return {}
    end = text.find("\n---", 3)
    out: dict[str, str] = {}
    for line in text[3:max(0, end)].splitlines():
        key, sep, val = line.strip().partition(":")
        if sep and key in ("name", "description", "type") and val.strip():
            out[key] = val.strip()
    return out


def index_targets(index_text: str) -> list[str]:
    return [m.group(1) for m in INDEX_LINK.finditer(index_text) if "/" not in m.group(1)]


def prior_rows(paths: Paths) -> tuple[dict[tuple[str, str], dict[str, Any]], int]:
    """(per memory: the newest earlier class and outcome plus the newest owner
    decision and note, count of review files that could not be read).

    The owner fields come from the newest review that has them, not merely the
    newest review: a later run the owner never reviewed must not hide an
    earlier call, or the next run would propose an overruled change again."""
    prior: dict[tuple[str, str], dict[str, Any]] = {}
    unreadable = 0
    if not paths.state.is_dir():
        return prior, unreadable
    for path in sorted(paths.state.glob("memory-review-*.json")):
        stem = path.name[len("memory-review-"):-len(".json")]
        if "." in stem or stem >= paths.date:
            continue
        try:
            rows = load_json(path)
        except (OSError, ValueError):
            unreadable += 1
            continue
        for row in rows if isinstance(rows, list) else []:
            entry = prior.setdefault((row.get("store", ""), row.get("file", "")), {})
            entry.update({"class": row.get("class"), "applied": (row.get("applied") or {}).get("action")})
            owner = row.get("owner_review")
            if owner and owner.get("decision"):
                entry.update({"review": stem, "owner_decision": owner["decision"],
                              "owner_note": owner.get("note", ""), "owner_default": owner.get("default")})
    return prior, unreadable


def scan_store(store_dir: Path, today: dt.date, drive_root: Path | None = None) -> dict[str, Any]:
    mem = store_dir / "memory"
    index_path = mem / INDEX
    index_text = index_path.read_text(encoding="utf-8", errors="replace") if index_path.is_file() else ""
    targets = index_targets(index_text)
    files = []
    for path in sorted(mem.glob("*.md")):
        if path.name == INDEX:
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        mtime = dt.datetime.fromtimestamp(path.stat().st_mtime, dt.UTC)
        meta = frontmatter(text)
        files.append({
            "file": path.name, "path": str(path), "bytes": path.stat().st_size,
            "modified": mtime.date().isoformat(), "age_days": (today - mtime.date()).days,
            "type": meta.get("type", ""), "indexed": path.name in targets,
            "credential_hits": credential_hits(text),
        })
    present = {f["file"] for f in files}
    project = resolve_project(store_dir.name, drive_root)
    return {
        "store": store_dir.name, "memory_dir": str(mem), "index_exists": index_path.is_file(),
        "project": str(project) if project else None,
        "index_missing_targets": sorted(t for t in set(targets) if t not in present),
        "unindexed": sorted(f["file"] for f in files if not f["indexed"]),
        "index_credential_hits": credential_hits(index_text),
        "files": files,
    }


def other_agents(home: Path) -> list[dict[str, Any]]:
    """Memory kept by the other harnesses, counted, never read. A store that
    cannot be opened is `unknown`, not empty."""
    user = home.parent
    out: list[dict[str, Any]] = []
    codex = user / ".codex" / "memories_1.sqlite"
    entry: dict[str, Any] = {"agent": "codex", "path": str(codex), "state": "absent"}
    if codex.is_file():
        try:
            con = runtime_files.connect_read_only(f"file:{codex.as_posix()}?mode=ro")
            try:
                entry["rows"] = con.execute("SELECT count(*) FROM stage1_outputs").fetchone()[0]
                entry["state"] = "counted"
            finally:
                con.close()
        except sqlite3.Error as exc:
            entry.update(state="unknown", reason=type(exc).__name__)
    out.append(entry)
    for agent, rel in (("pi", ".pi/agent/memory"), ("copilot", ".copilot/memory"),
                       ("antigravity", ".gemini/memory")):
        path = user / rel
        files = sum(1 for p in path.rglob("*") if p.is_file()) if path.is_dir() else 0
        out.append({"agent": agent, "path": str(path),
                    "state": "counted" if path.is_dir() else "absent", "files": files})
    return out


def cmd_inventory(paths: Paths, _args: argparse.Namespace) -> int:
    today = dt.date.fromisoformat(paths.date)
    scanned = [scan_store(d, today, paths.drive_root) for d in sorted(paths.projects.glob("*"))
               if (d / "memory").is_dir()]
    # Claude Code creates an empty memory folder for every cwd it ever opened;
    # only a folder holding a memory or an index is a store.
    stores = [s for s in scanned if s["files"] or s["index_exists"]]
    prior, unreadable = prior_rows(paths)
    for store in stores:
        for f in store["files"]:
            hint = prior.get((store["store"], f["file"]))
            if hint:
                f["prior"] = hint
    inv = {"date": paths.date, "stores": stores, "other_agents": other_agents(paths.home)}
    write_json(paths.state_file(".inventory.json"), inv)
    n_files = sum(len(s["files"]) for s in stores)
    print(f"MANIFEST: stores={len(stores)} empty_memory_dirs={len(scanned) - len(stores)} memories={n_files}"
          f" dead_stores={sum(1 for s in stores if not s['project'])}"
          f" index_missing_targets={sum(len(s['index_missing_targets']) for s in stores)}"
          f" unindexed={sum(len(s['unindexed']) for s in stores)}"
          f" credential_files={sum(1 for s in stores for f in s['files'] if f['credential_hits'])}"
          f" with_prior={sum(1 for s in stores for f in s['files'] if 'prior' in f)}"
          f" unreadable_prior_reviews={unreadable}")
    print(f"INVENTORY={paths.state_file('.inventory.json')}")
    return 0


# ---------------------------------------------------------------- batches

def cmd_batches(paths: Paths, args: argparse.Namespace) -> int:
    inv = load_json(paths.state_file(".inventory.json"))
    stores = sorted(inv["stores"], key=lambda s: -len(s["files"]))
    n = max(1, min(args.n, len(stores) or 1))
    groups: list[list[dict[str, Any]]] = [[] for _ in range(n)]
    for store in stores:
        min(groups, key=lambda g: sum(len(s["files"]) for s in g)).append(store)
    for k, group in enumerate(groups, 1):
        out = paths.state_file(f".batch-{k}.json")
        write_json(out, {"date": paths.date, "stores": group})
        print(f"BATCH={out} stores={len(group)} memories={sum(len(s['files']) for s in group)}")
    return 0


# ---------------------------------------------------------------- merge + routing

def route(row: dict[str, Any], store: dict[str, Any], prior: dict[str, Any]) -> tuple[str, str]:
    """(route, default decision) for one classified row.

    `clear` rows are applied by the run; `envelope` rows wait for the owner.
    An earlier owner decision that differs from this run's proposal wins the
    default and keeps the row out of `clear`."""
    proposed = "retire-store" if not store.get("project") else DEFAULT_DECISION[row["class"]]
    owner = prior.get("owner_decision")
    overruled = bool(owner) and owner != proposed
    default = owner if overruled else proposed
    if row["class"] == "keep" and not row["secret"] and store.get("project"):
        return ("keep", "keep") if not overruled else ("envelope", default)
    clear = (row["class"] in AUTO_CLASSES and row["confidence"] == "high"
             and row.get("evidence", "").strip() and not row["secret"]
             and store.get("project") and not overruled)
    return ("clear", proposed) if clear else ("envelope", default)


def validate(rows: Iterable[dict[str, Any]], known: dict[tuple[str, str], Any]) -> list[str]:
    errors = []
    for i, row in enumerate(rows):
        key = (row.get("store", ""), row.get("file", ""))
        if key not in known:
            errors.append(f"row {i}: not in the inventory")
        if row.get("class") not in CLASSES:
            errors.append(f"row {i}: class must be one of {CLASSES}")
        if row.get("confidence") not in ("high", "low"):
            errors.append(f"row {i}: confidence must be high or low")
        if row.get("class") != "keep" and not str(row.get("evidence", "")).strip():
            errors.append(f"row {i}: a non-keep class needs evidence")
    return errors


def cmd_merge(paths: Paths, args: argparse.Namespace) -> int:
    inv = load_json(paths.state_file(".inventory.json"))
    known = {(s["store"], f["file"]): (s, f) for s in inv["stores"] for f in s["files"]}
    rows: list[dict[str, Any]] = []
    for path in args.files:
        data = load_json(Path(path))
        rows.extend(data if isinstance(data, list) else data.get("rows", []))
    if paths.review.is_file() and not args.force and any(
            r.get("applied") for r in load_json(paths.review)):
        print(f"REFUSED={paths.review} already has applied rows; pass --force to rebuild it")
        return 2
    errors = validate(rows, known)
    keys = [(r.get("store"), r.get("file")) for r in rows]
    errors += [f"duplicate row for {k[0]}/{k[1]}" for k, c in Counter(keys).items() if c > 1]
    if errors:
        for e in errors:
            print(f"ERROR={e}")
        return 2
    by_key = {(r["store"], r["file"]): r for r in rows}
    review = []
    for key, (store, f) in known.items():
        src = by_key.get(key)
        row = {"id": row_id(*key), "store": key[0], "file": key[1], "type": f.get("type", ""),
               "secret": bool(f["credential_hits"]), "prior": f.get("prior")}
        if src is None:
            row.update({"class": "unclassified", "route": "unclassified", "default": "keep",
                        "summary": "", "evidence": "", "action": "", "confidence": ""})
        else:
            row.update({k: src.get(k, "") for k in ("summary", "class", "evidence", "action", "confidence")})
            row["route"], row["default"] = route(row, store, f.get("prior") or {})
        if row["secret"]:
            row["summary"] = "Credential-shaped text: open the file locally; not shown here."
        review.append(row)
    write_json(paths.review, review)
    counts = Counter(r["route"] for r in review)
    print(f"REVIEW={paths.review} rows={len(review)} " + " ".join(f"{k}={counts[k]}" for k in sorted(counts)))
    return 0


# ---------------------------------------------------------------- archive

def archive_one(paths: Paths, row: dict[str, Any], memory_dir: Path, round_label: str,
                dry_run: bool) -> dict[str, Any]:
    """Move one memory into the dated archive and drop its index lines.
    Refuses a file name with a path in it, so a row can never move anything
    outside its own store."""
    name = row["file"]
    if Path(name).name != name or name == INDEX:
        raise ValueError(f"refusing file name {name!r}")
    src = memory_dir / name
    if not src.is_file():
        return {"action": "missing", "round": round_label, "at": now_iso()}
    dest = paths.archive / row["store"] / name
    n = 1
    while dest.exists():
        dest = paths.archive / row["store"] / f"{name}.{n}"
        n += 1
    index_path = memory_dir / INDEX
    removed: list[str] = []
    kept_lines: list[str] = []
    if index_path.is_file():
        for line in index_path.read_text(encoding="utf-8").splitlines(keepends=True):
            (removed if name in index_targets(line) else kept_lines).append(line)
    entry = {"row": row["id"], "store": row["store"], "file": name, "class": row["class"],
             "confidence": row.get("confidence", ""), "reason": row.get("evidence", ""),
             "round": round_label, "moved_to": str(dest),
             "index_lines_removed": [ln.rstrip("\n") for ln in removed], "at": now_iso()}
    if dry_run:
        return {"action": "would-archive", "round": round_label, "to": str(dest), "at": entry["at"],
                "index_lines": len(removed)}
    runtime_files.make_dirs(dest.parent, parents=True, exist_ok=True)
    runtime_files.move(src, dest)
    if removed:
        atomic_write_text(index_path, "".join(kept_lines), newline="")
    log_path = paths.archive / "archive-log.json"
    log = load_json(log_path) if log_path.is_file() else []
    log.append(entry)
    write_json(log_path, log)
    return {"action": "archived", "round": round_label, "to": str(dest), "at": entry["at"]}


def store_dirs(paths: Paths) -> dict[str, Path]:
    return {d.name: d / "memory" for d in paths.projects.glob("*") if (d / "memory").is_dir()}


def rows_to_apply(review: list[dict[str, Any]], source: str) -> list[tuple[dict[str, Any], str]]:
    """(row, decision) pairs this source may apply. `owner` takes only rows the
    owner's pass covered; anything else is not the owner's decision yet."""
    out = []
    for row in review:
        if (row.get("applied") or {}).get("action") not in (None, "would-archive"):
            continue
        if source == "clear" and row["route"] == "clear":
            out.append((row, "archive"))
        elif source == "owner" and row["route"] == "envelope" and row.get("owner_review"):
            out.append((row, row["owner_review"]["decision"]))
    return out


def cmd_apply(paths: Paths, args: argparse.Namespace) -> int:
    review = load_json(paths.review)
    dirs = store_dirs(paths)
    label = f"{paths.date}-{args.source}"
    tally: Counter = Counter()
    for row, decision in rows_to_apply(review, args.source):
        mem = dirs.get(row["store"])
        if decision == "archive" and mem is not None:
            row["applied"] = archive_one(paths, row, mem, label, args.dry_run)
        elif decision == "retire-store" and mem is not None:
            row["applied"] = archive_one(paths, row, mem, label, args.dry_run)
            tally["store_index_left_for_hand"] += 1
        elif decision == "keep":
            row["applied"] = {"action": "kept", "round": label, "at": now_iso()}
        elif mem is None:
            row["applied"] = {"action": "missing-store", "round": label, "at": now_iso()}
        else:
            row["applied"] = {"action": "needs-hand", "decision": decision, "round": label, "at": now_iso()}
        tally[row["applied"]["action"]] += 1
    if not args.dry_run:
        write_json(paths.review, review)
    counts = " ".join(f"{k}={v}" for k, v in sorted(tally.items())) or "nothing=0"
    print(f"APPLY source={args.source} dry_run={args.dry_run} {counts}")
    return 0


# ---------------------------------------------------------------- envelope + readback

def group_of(row: dict[str, Any]) -> int:
    if row["class"] in ("contradiction", "promote"):
        return 0
    return 2 if row["default"] == "keep" else 1


def cmd_envelope(paths: Paths, _args: argparse.Namespace) -> int:
    review = load_json(paths.review)
    docs = []
    for row in review:
        if row["route"] != "envelope":
            continue
        prior = row.get("prior") or {}
        reason = row.get("evidence", "")
        if prior.get("owner_decision"):
            reason += f" | Your call on {prior['review']}: {prior['owner_decision']}"
            if prior.get("owner_note"):
                reason += f" ({prior['owner_note']})"
        docs.append({"path": f"rows/{row['id']}", "data": {
            "store": row["store"], "file": row["file"], "cls": row["class"],
            "conf": row["confidence"], "summary": row["summary"], "reason": reason,
            "proposed": row.get("action", ""), "default": row["default"],
            "decision": row["default"], "note": "", "touched": False, "grp": group_of(row)}})
    chunks = [docs[i:i + 50] for i in range(0, len(docs), 50)]
    for k, chunk in enumerate(chunks, 1):
        out = paths.state_file(f".envelope-ops-{k}.json")
        write_json(out, [{"op": "set", **d} for d in chunk])
        print(f"OPS={out} rows={len(chunk)}")
    print(f"ENVELOPE rows={len(docs)} chunks={len(chunks)}")
    return 0


def cmd_published(paths: Paths, args: argparse.Namespace) -> int:
    """Record where this run's review page lives, so the read-back finds it."""
    write_json(paths.state_file(".envelope.json"), {"slug": args.slug, "url": args.url, "at": now_iso()})
    print(f"ENVELOPE_RECORDED={paths.state_file('.envelope.json')}")
    return 0


def cmd_readback(paths: Paths, args: argparse.Namespace) -> int:
    """Attach the owner's decisions (a JSON list of `{id, data}` page documents)
    to the review rows. Refuses unless the page was marked done."""
    if not args.done:
        print("REFUSED=the page is not marked done; the owner's pass is not finished")
        return 2
    review = load_json(paths.review)
    by_id = {r["id"]: r for r in review if r["route"] == "envelope"}
    docs = load_json(Path(args.file))
    tally: Counter = Counter()
    for doc in docs:
        row = by_id.get(str(doc.get("id", "")).split("/")[-1])
        data = doc.get("data") or {}
        if row is None:
            tally["unknown_id"] += 1
            continue
        decision = data.get("decision", row["default"])
        if decision not in DECISIONS:
            tally["bad_decision"] += 1
            continue
        row["owner_review"] = {"envelope": args.slug, "default": row["default"], "decision": decision,
                               "note": data.get("note", ""), "touched": bool(data.get("touched")),
                               "at": now_iso()}
        tally["changed" if decision != row["default"] else "default"] += 1
    tally["not_returned"] = sum(1 for r in by_id.values() if "owner_review" not in r)
    write_json(paths.review, review)
    print("READBACK " + " ".join(f"{k}={v}" for k, v in sorted(tally.items())))
    return 0


def cmd_record(paths: Paths, args: argparse.Namespace) -> int:
    """Record a step done by hand; `--archive` also moves the memory out (a
    merge's source once its twin holds the content)."""
    review = load_json(paths.review)
    rid = row_id(args.store, args.file)
    for row in review:
        if row["id"] == rid:
            moved: dict[str, Any] = {}
            if args.archive:
                mem = store_dirs(paths).get(args.store)
                if mem is None:
                    print(f"ERROR=no store {args.store}")
                    return 2
                moved = archive_one(paths, row, mem, f"{paths.date}-hand", False)
            to = args.to or moved.get("to", "")
            row["applied"] = {"action": args.action, "round": f"{paths.date}-hand", "at": now_iso(),
                              **({"to": to} if to else {})}
            write_json(paths.review, review)
            print(f"RECORDED={rid} action={args.action}")
            return 0
    print(f"ERROR=no row for {args.store}/{args.file}")
    return 2


# ---------------------------------------------------------------- digest

def cmd_digest(paths: Paths, _args: argparse.Namespace) -> int:
    review = load_json(paths.review)
    inv = load_json(paths.state_file(".inventory.json"))
    classes = Counter(r["class"] for r in review)
    routes = Counter(r["route"] for r in review)
    applied = Counter((r.get("applied") or {}).get("action", "pending") for r in review
                      if r["route"] not in ("keep", "unclassified"))
    env = [r for r in review if r["route"] == "envelope"]
    lines = [
        f"Memory review {paths.date}: {len(review)} memories in {len(inv['stores'])} stores.",
        "Classes: " + ", ".join(f"{k} {classes[k]}" for k in (*CLASSES, "unclassified") if classes[k]) + ".",
        (f"Applied by the run: {routes['clear']} clear-cut; waiting for the owner: {len(env)}"
        f" ({sum(1 for r in env if r.get('owner_review'))} reviewed)."),
        "Outcomes: " + ", ".join(f"{k} {v}" for k, v in sorted(applied.items())) + ".",
        (f"Index problems: {sum(len(s['index_missing_targets']) for s in inv['stores'])} dead links,"
        f" {sum(len(s['unindexed']) for s in inv['stores'])} unindexed files."),
        f"Credential-shaped: {sum(1 for r in review if r['secret'])} files (named locally, never printed).",
    ]
    if routes["unclassified"]:
        lines.append(f"Not classified this run: {routes['unclassified']} (not confirmed, not kept).")
    print("\n".join(lines))
    return 0


# ---------------------------------------------------------------- cli

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--claude-home", default=str(Path.home() / ".claude"))
    p.add_argument("--date", default=dt.date.today().isoformat())
    p.add_argument("--drive-root", default="", help=argparse.SUPPRESS)
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("inventory")
    b = sub.add_parser("batches")
    b.add_argument("n", type=int)
    m = sub.add_parser("merge")
    m.add_argument("files", nargs="+")
    m.add_argument("--force", action="store_true")
    a = sub.add_parser("apply")
    a.add_argument("--source", choices=("clear", "owner"), required=True)
    a.add_argument("--dry-run", action="store_true")
    sub.add_parser("envelope")
    pub = sub.add_parser("published")
    pub.add_argument("--slug", required=True)
    pub.add_argument("--url", required=True)
    r = sub.add_parser("readback")
    r.add_argument("file")
    r.add_argument("--slug", required=True)
    r.add_argument("--done", action="store_true", help="the page's meta/status says done")
    rec = sub.add_parser("record")
    rec.add_argument("--store", required=True)
    rec.add_argument("--file", required=True)
    rec.add_argument("--action", required=True)
    rec.add_argument("--to", default="")
    rec.add_argument("--archive", action="store_true", help="also move the memory into the archive")
    sub.add_parser("digest")
    return p


COMMANDS = {"inventory": cmd_inventory, "batches": cmd_batches, "merge": cmd_merge,
            "apply": cmd_apply, "envelope": cmd_envelope, "published": cmd_published, "readback": cmd_readback,
            "record": cmd_record, "digest": cmd_digest}


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    args = build_parser().parse_args(argv)
    paths = Paths(Path(args.claude_home), args.date, Path(args.drive_root) if args.drive_root else None)
    try:
        return COMMANDS[args.cmd](paths, args)
    except FileNotFoundError as exc:
        print(f"ERROR=missing input: {exc.filename}")
        return 2


if __name__ == "__main__":
    sys.exit(main())
