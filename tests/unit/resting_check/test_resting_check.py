"""Unit tests for skills/_lib/resting_check (fleet-config#2419), against real throwaway git repos.

Run: `.venv/Scripts/python.exe tests/unit/resting_check/test_resting_check.py`  (also invoked by tests/run_acceptance.py)
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent.parent.parent
sys.path.insert(0, str(REPO / "skills" / "_lib"))
from resting_check import branch_diff, checks  # noqa: E402
from resting_check import check as cli  # noqa: E402

sys.path.insert(0, str(REPO / "tests" / "_lib"))
from check_harness import CheckHarness  # noqa: E402
from git_fixtures import make_upstream_and_clone, run_git  # noqa: E402
from throwaway_dir import remove_dir  # noqa: E402

_h = CheckHarness()
check = _h.check

MANIFEST = '[vendored]\nnav = { src = "static/nav", sha = "aaa", dest = "app/static/_vendored/nav" }\n'
BASE_FILES = {
    ".fleet.toml": MANIFEST,
    "app/static/_vendored/nav/nav.js": "export function navInit() {}\n",
    "app/store.py": "def load_rows(path):\n    return []\n",
    "app/web/util.js": "export function formatDate(d) { return d; }\nconst slugify = (s) => s;\n",
    "src/ports.py": "def free_port():\n    return 0\n",
    "README.md": "# demo\nPorts come from `src/ports.py`.\n",
}


def write(root: Path, files: dict) -> None:
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")


def fresh(tmp: Path) -> Path:
    """A clone whose `main` holds BASE_FILES, checked out on a feature branch."""
    _, work = make_upstream_and_clone(tmp, check)
    write(work, BASE_FILES)
    run_git(work, "add", "-A", check=check)
    run_git(work, "commit", "-q", "-m", "base", check=check)
    run_git(work, "checkout", "-q", "-b", "feat", check=check)
    return work


def case(name: str):
    tmp = Path(tempfile.mkdtemp(prefix=f"resting_{name}_"))
    return tmp, fresh(tmp)


def diff_of(work: Path):
    d = branch_diff.read(work, "main")
    check(not isinstance(d, str), f"the diff reads: {d}")
    return d


# --- question 4: a vendored file edited in place is a fact, not a hint
tmp, work = case("q4")
write(work, {"app/static/_vendored/nav/nav.js": "export function navInit() { hack(); }\n"})
state, edits, _ = checks.q4_state(work, "main")
check(state == "yes" and edits == [("app/static/_vendored/nav/nav.js", "nav")], "an uncommitted vendored edit is Q4 yes, named")
run_git(work, "commit", "-qam", "edit", check=check)
check(checks.q4_state(work, "main")[0] == "yes", "a committed vendored edit is Q4 yes")
write(work, {".fleet.toml": MANIFEST.replace('"aaa"', '"bbb"')})
result = checks.vendored_edits(work, diff_of(work))
check(result.edits == [] and result.revendored == ["nav"], "the same edit with the component's sha moved is a re-vendor, not an edit")
check(checks.q4_state(work, "main")[0] == "no", "a re-vendor is Q4 no")
remove_dir(tmp)

tmp, work = case("q4new")
write(work, {"app/static/_vendored/nav/extra.css": ".x{}\n"})
check(checks.q4_state(work, "main")[1] == [("app/static/_vendored/nav/extra.css", "nav")], "a new untracked file in a vendored dest counts")
write(work, {".fleet.toml": "[vendored\n"})
state, _, reason = checks.q4_state(work, "main")
check(state == "unknown" and ".fleet.toml" in reason, "a malformed manifest is unknown, never no")
remove_dir(tmp)

tmp, work = case("q4none")
write(work, {"app/store.py": "def load_rows(path):\n    return [1]\n"})
check(checks.q4_state(work, "main")[0] == "no", "a diff outside every vendored dest is Q4 no")
(work / ".fleet.toml").unlink()
check(checks.q4_state(work, "main")[0] == "no", "a repo with no manifest vendors nothing: Q4 no")
state, _, reason = checks.q4_state(work, "no-such-ref")
check(state == "unknown" and "merge-base" in reason, "an unresolvable base is unknown, never no")
remove_dir(tmp)

# --- question 2: a doc naming a changed code file that the diff left alone is a hint
tmp, work = case("q2")
write(work, {"src/ports.py": "def free_port():\n    return 1\n"})
check(checks.mirror_hints(work, diff_of(work)) == [("src/ports.py", "README.md")], "README naming the changed file is hinted")
write(work, {"README.md": "# demo\nPorts come from `src/ports.py`, now 1.\n"})
check(checks.mirror_hints(work, diff_of(work)) == [], "no hint once the doc is in the diff too")
remove_dir(tmp)

# --- question 3: a new top-level function whose name is already defined elsewhere is a hint
tmp, work = case("q3")
write(work, {
    "app/report.py": "import os\n\ndef load_rows(p):\n    return []\n\ndef main():\n    pass\n",
    "app/web/page.js": "function formatDate(d) { return d; }\nexport const slugify = async (s) => s;\nconst fresh = (x) => x;\n",
    "tests/test_store.py": "def load_rows(p):\n    return []\n",
})
dups = checks.dup_names(work, diff_of(work))
check(("load_rows", "app/report.py", "app/store.py:1") in dups, "a Python def repeating an existing one is hinted with where")
check(("formatDate", "app/web/page.js", "app/web/util.js:1") in dups, "a JS function declaration repeating one is hinted")
check(("slugify", "app/web/page.js", "app/web/util.js:2") in dups, "a JS arrow const repeating one is hinted")
check(not any(d[0] in ("main", "fresh") for d in dups), "a common entry name or a unique name is not hinted")
check(not any(d[1].startswith("tests/") for d in dups), "a test file's helpers are not hinted")
remove_dir(tmp)

tmp, work = case("q3edit")
write(work, {"app/store.py": "def load_rows(path, limit):\n    return []\n", "app/other.py": "def load_rows(p):\n    return []\n"})
run_git(work, "add", "-A", check=check)
run_git(work, "commit", "-qm", "dup", check=check)
run_git(work, "checkout", "-q", "-b", "feat2", check=check)
write(work, {"app/store.py": "def load_rows(path, limit=0):\n    return []\n"})
d =branch_diff.read(work, "feat")
check(not isinstance(d, str) and checks.dup_names(work, d) == [], "re-signing a function the file already defined is not a new copy")
remove_dir(tmp)

# --- the CLI: one fact per line, exit 3 when any part is unknown
tmp, work = case("cli")
write(work, {"app/static/_vendored/nav/nav.js": "x\n"})
lines, complete = cli.report(work, "main")
check(complete and "RESTING_Q4=yes" in lines and "VENDORED_EDIT=app/static/_vendored/nav/nav.js component=nav" in lines,
      "the report prints Q4 and each edit")
check(any(line.startswith("RESTING_Q2_HINTS=") for line in lines) and any(line.startswith("RESTING_Q3_HINTS=") for line in lines),
      "the report prints both hint counts")
lines, complete = cli.report(work, "no-such-ref")
check(not complete and all("unknown" in line for line in lines), "an unreadable diff makes every part unknown")
check(cli.main([str(work), "--base", "no-such-ref"]) == 3, "the CLI exits 3 on unknown")
remove_dir(tmp)

_h.report_and_exit("test_resting_check")
