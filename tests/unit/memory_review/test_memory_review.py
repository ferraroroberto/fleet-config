"""/memory-review's helper on a synthetic Claude home: inventory counts, the
clear/envelope routing rule, archive moves that never delete, index edits, the
archive log, the owner read-back, and no memory text or credential on stdout.

Run from the repo root: `.venv/Scripts/python.exe tests/unit/memory_review/test_memory_review.py`  (also invoked by tests/run_acceptance.py)
"""

from __future__ import annotations

import contextlib
import io
import json
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent.parent.parent
sys.path.insert(0, str(REPO / ".claude" / "skills" / "memory-review"))
import memory_review as mr

sys.path.insert(0, str(REPO / "tests" / "_lib"))
from check_harness import CheckHarness

_h = CheckHarness()
check = _h.check

DATE = "2026-02-01"
CRED = "ghp_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8"
SECRET_TEXT = "private memory sentence"
LIVE, DEAD = "C--proj-alive", "C--gone-store"


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def seed(root: Path) -> Path:
    home = root / "home"
    (root / "drive" / "proj-alive").mkdir(parents=True)
    live = home / "projects" / LIVE / "memory"
    for name in ("a", "b", "c", "e", "f"):
        write(live / f"{name}.md", f"---\nname: {name}\ntype: project\n---\n{SECRET_TEXT} {name}\n")
    write(live / "d.md", f"---\nname: d\n---\ntoken = {CRED}\n")
    write(live / "MEMORY.md", "".join(f"- [{n}]({n}.md) — hook\n" for n in "abcdeg"))
    write(home / "projects" / DEAD / "memory" / "h.md", "old\n")
    write(home / "projects" / DEAD / "memory" / "MEMORY.md", "- [h](h.md) — x\n")
    (home / "projects" / "C--empty" / "memory").mkdir(parents=True)
    prior = [{"store": LIVE, "file": "e.md", "class": "stale", "applied": {"action": "kept"},
              "owner_review": {"decision": "keep", "note": "still true", "default": "archive"}}]
    state = home / "hooks" / "state" / "memory-review"
    write(state / "memory-review-2026-01-01.json", json.dumps(prior))
    # A later run the owner never reviewed must not hide the earlier call.
    write(state / "memory-review-2026-01-15.json", json.dumps([{"store": LIVE, "file": "e.md", "class": "stale"}]))
    write(state / "memory-review-2026-01-20.json", "{not json")
    return home


def run(home: Path, root: Path, *argv: str) -> tuple:
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = mr.main(["--claude-home", str(home), "--date", DATE, "--drive-root", str(root / "drive"), *argv])
    return code, out.getvalue()


def row(file: str, cls: str, conf: str = "high", store: str = LIVE) -> dict:
    return {"store": store, "file": file, "class": cls, "confidence": conf,
            "evidence": "docs/x.md:1" if cls != "keep" else "", "action": "archive", "summary": f"s-{file}"}


def classified(root: Path, rows: list) -> str:
    path = root / f"classified-{len(rows)}.json"
    path.write_text(json.dumps(rows), encoding="utf-8")
    return str(path)


def stdout_is_clean(text: str, label: str) -> None:
    check(CRED not in text and SECRET_TEXT not in text, f"{label}: no memory text or credential on stdout")


def check_inventory_and_routing(root: Path, home: Path) -> dict:
    code, out = run(home, root, "inventory")
    check(code == 0, "inventory exits 0")
    check("stores=2 empty_memory_dirs=1 memories=7 dead_stores=1" in out, f"inventory manifest counts: {out}")
    check("index_missing_targets=1 unindexed=1 credential_files=1 with_prior=1 unreadable_prior_reviews=1" in out, f"inventory problems: {out}")
    stdout_is_clean(out, "inventory")

    code, out = run(home, root, "merge", classified(root, [row("a.md", "bad")]))
    check(code == 2 and "class must be" in out, "merge rejects an unknown class")
    code, out = run(home, root, "merge", classified(root, [row("zz.md", "stale")]))
    check(code == 2 and "not in the inventory" in out, "merge rejects a file not in the inventory")

    rows = [row("a.md", "stale"), row("b.md", "keep"), row("c.md", "stale", "low"), row("d.md", "junk"),
            row("e.md", "stale"), row("h.md", "stale", store=DEAD)]
    code, out = run(home, root, "merge", classified(root, rows))
    check(code == 0, f"merge exits 0: {out}")
    review = {r["file"]: r for r in json.loads((home / "hooks/state/memory-review" / f"memory-review-{DATE}.json")
                                               .read_text(encoding="utf-8"))}
    check(review["a.md"]["route"] == "clear", "high-confidence stale on a live store is clear-cut")
    check(review["b.md"]["route"] == "keep", "keep stays keep")
    check(review["c.md"]["route"] == "envelope", "low confidence goes to the owner")
    check(review["d.md"]["route"] == "envelope" and CRED not in json.dumps(review["d.md"]),
          "a credential shape is never auto-applied and its summary is replaced")
    check(review["e.md"]["route"] == "envelope" and review["e.md"]["default"] == "keep",
          "an earlier owner decision wins the default and blocks auto-apply")
    check(review["h.md"]["route"] == "envelope" and review["h.md"]["default"] == "retire-store",
          "a dead store is proposed for retirement, never retired on its own")
    check(review["f.md"]["route"] == "unclassified", "a memory no classifier returned stays unclassified")
    return review


def check_apply(root: Path, home: Path) -> None:
    review_path = home / "hooks/state/memory-review" / f"memory-review-{DATE}.json"
    live = home / "projects" / LIVE / "memory"
    before = review_path.read_bytes()
    code, out = run(home, root, "apply", "--source", "clear", "--dry-run")
    check(code == 0 and "would-archive=1" in out, f"dry run reports the move: {out}")
    check((live / "a.md").is_file() and review_path.read_bytes() == before, "dry run changes nothing")

    code, out = run(home, root, "apply", "--source", "clear")
    archived = home / "memory-archive" / DATE / LIVE / "a.md"
    check(code == 0 and archived.is_file() and not (live / "a.md").exists(), "apply moves into the dated archive")
    check("(a.md)" not in (live / "MEMORY.md").read_text(encoding="utf-8"), "apply removes the index line")
    check("(b.md)" in (live / "MEMORY.md").read_text(encoding="utf-8"), "apply keeps the other index lines")
    log = json.loads((home / "memory-archive" / DATE / "archive-log.json").read_text(encoding="utf-8"))
    check(len(log) == 1 and log[0]["index_lines_removed"] and log[0]["class"] == "stale", "the move is logged")
    code, out = run(home, root, "apply", "--source", "clear")
    check("nothing=0" in out, "a second apply does not move anything again")
    code, out = run(home, root, "merge", classified(root, [row("a.md", "keep")]))
    check(code == 2 and "REFUSED" in out, "merge will not rebuild a review that has applied rows")
    try:
        mr.archive_one(mr.Paths(home, DATE), {"file": "../x.md", "store": LIVE, "id": "x", "class": "junk"},
                       live, "t", False)
        check(False, "a file name with a path is refused")
    except ValueError:
        pass


def check_envelope_and_readback(root: Path, home: Path) -> None:
    state = home / "hooks/state/memory-review"
    code, out = run(home, root, "envelope")
    ops = json.loads((state / f"memory-review-{DATE}.envelope-ops-1.json").read_text(encoding="utf-8"))
    check(code == 0 and len(ops) == 4 and all(o["op"] == "set" and o["path"].startswith("rows/") for o in ops),
          f"envelope writes one set op per unclear row: {len(ops)}")
    e_doc = next(o for o in ops if o["data"]["file"] == "e.md")["data"]
    check("still true" in e_doc["reason"] and e_doc["decision"] == "keep", "the earlier owner note is shown")
    check(CRED not in json.dumps(ops), "no credential reaches the page")

    docs = [{"id": o["path"].split("/")[1], "data": {**o["data"]}} for o in ops]
    by_file = {d["data"]["file"]: d for d in docs}
    by_file["c.md"]["data"].update(decision="archive", note="agree")
    by_file["d.md"]["data"].update(decision="rewrite")
    del docs[docs.index(by_file["h.md"])]
    (root / "decisions.json").write_text(json.dumps(docs), encoding="utf-8")
    code, out = run(home, root, "readback", str(root / "decisions.json"), "--slug", "s1")
    check(code == 2 and "REFUSED" in out, "read-back refuses a page not marked done")
    code, out = run(home, root, "readback", str(root / "decisions.json"), "--slug", "s1", "--done")
    check(code == 0 and "changed=1" in out and "default=2" in out and "not_returned=1" in out, f"read-back counts: {out}")

    code, out = run(home, root, "apply", "--source", "owner")
    check("archived=1" in out and "kept=1" in out and "needs-hand=1" in out, f"owner decisions applied: {out}")
    check(not (home / "projects" / LIVE / "memory" / "c.md").exists(), "an owner archive moves the file")
    check((home / "projects" / DEAD / "memory" / "h.md").is_file(), "a row the owner did not return is untouched")
    code, out = run(home, root, "record", "--store", LIVE, "--file", "d.md", "--action", "merged", "--archive")
    check(code == 0 and (home / "memory-archive" / DATE / LIVE / "d.md").is_file(), "record --archive moves it")
    review = json.loads((state / f"memory-review-{DATE}.json").read_text(encoding="utf-8"))
    c_row = next(r for r in review if r["file"] == "c.md")
    check(c_row["owner_review"]["note"] == "agree", "the owner's note is stored on the row")

    code, out = run(home, root, "digest")
    check(code == 0 and "Not classified this run: 1" in out, f"digest counts the unclassified: {out}")
    stdout_is_clean(out, "digest")
    archived = sum(1 for _ in (home / "memory-archive" / DATE).rglob("*.md"))
    remaining = sum(1 for p in (home / "projects").rglob("*.md") if p.name != "MEMORY.md")
    check(archived + remaining == 7, f"every memory is either in place or archived: {archived}+{remaining}")


def check_resolve_project(root: Path) -> None:
    drive = root / "drive2"
    (drive / "Users" / "x" / ".claude" / "my-repo").mkdir(parents=True)
    check(mr.resolve_project("C--Users-x--claude-my-repo", drive) == drive / "Users" / "x" / ".claude" / "my-repo",
          "a dotted folder and a hyphenated name resolve")
    check(mr.resolve_project("C--Users-y", drive) is None, "a missing folder is a dead store")
    check(mr.resolve_project("weird", drive) is None, "a name that is not a path is a dead store")


def main() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        home = seed(root)
        check_inventory_and_routing(root, home)
        check_apply(root, home)
        check_envelope_and_readback(root, home)
        check_resolve_project(root)
    _h.report_and_exit("test_memory_review")


if __name__ == "__main__":
    main()
