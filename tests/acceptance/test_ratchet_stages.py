"""Tests for tests/acceptance/ratchet_stages.py, one table row per ratchet.

Three layers, the same for every row:
  1. exit-code mapping, pure -- 0 passes; 1, 2 and 3 all fail; 3 is NOT CONFIRMED
     and never a SKIP, which is what `shared.SKIP_EXIT` would make of it under
     `_subprocess_unit_check`.
  2. the check function itself, with the script's run stubbed -- the reported
     line and the (failures, total) it hands the gate.
  3. the row's steps end to end on a throwaway git tree with the real script:
     a baselined tree passes, a new hit fails naming where it is, reverting passes
     again, and a tree the script cannot read is exit 3.

Each script's own detection rules are the scaffold's tests and are not repeated
here. A ratchet the gate gains gets one row in `CASES`; the run fails while a stage
has none. The instruction ratchet also holds this repo's own S-04 config.
"""
# test-value-exempt: wiring of vendored ratchets; the detection rules are tested in the scaffold

from __future__ import annotations

import importlib
import os
import shutil
import subprocess
import sys
import tempfile
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import Mapping, Optional, Union

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tests"))
from acceptance import ratchet_stages as stages  # noqa: E402

sys.path.insert(0, str(REPO / "tests" / "_lib"))
from check_harness import CheckHarness  # noqa: E402
from git_fixtures import run_git  # noqa: E402
from ratchet_gate_fixtures import (  # noqa: E402
    assert_check_function,
    assert_exit_mapping,
    run_ratchet,
)
from throwaway_dir import remove_dir  # noqa: E402

_h = CheckHarness()
check = _h.check

Files = Mapping[str, Union[str, bytes, None]]


@dataclass
class Step:
    """One run of the real script: write `files` (None deletes), run with `args`, expect `code`
    with every `needles` string in the output and no `absent` one."""

    what: str
    code: int
    needles: tuple = ()
    files: Files = field(default_factory=dict)
    args: tuple = ()
    absent: tuple = ()
    env: Optional[dict] = None
    in_process: bool = False


@dataclass
class Case:
    """One ratchet: `finding` is the output the stubbed check must echo, `tree` the tracked files
    the steps start from."""

    finding: str
    tree: Files
    steps: list


def table(name: str, extra: str = "") -> Files:
    return {".fleet.toml": f"[{name}_ratchet]\nenabled = true\n{extra}"}


INIT = Step("--init baselines the tree", 0, args=("--init",))
CLEAN = Step("a clean tree passes against its baseline", 0)
NO_BASELINE = Step("enabled but no baseline file fails", 1)


def comment_case() -> Case:
    one = "x = 1  # kept for #12\n"
    back = {"pkg/a.py": one}
    return Case("pkg/a.py: 2 reference(s), baseline 1", {**table("comment"), **back}, [
        NO_BASELINE, INIT, CLEAN,
        Step("a new comment reference fails naming the file", 1, ("pkg/a.py",), {"pkg/a.py": one + "y = 2  # added by #13\n"}),
        Step("reverting passes again", 0, files=back),
        Step("a reference inside a string does not count", 0, files={"pkg/a.py": one + "LABEL = 'issue #14'\n"}),
        Step("a Python file that does not tokenize exits 3 naming it", 3, ("pkg/a.py",), {"pkg/a.py": "x = (\n"}),
    ])


def conventions_case() -> Case:
    config = ('rules = ["no-window", "logging-not-print", "no-drive-path", "git-wrapper", "subprocess-timeout"]\n'
              'print_paths = ["lib/"]\ngit_wrappers = ["lib/git_run.py"]\n')
    base = "import subprocess\n\n\ndef old():\n    subprocess.run(['tool'])\n"
    seeded = {
        "no-window": "\n\ndef new():\n    subprocess.run(['other'])\n",
        "logging-not-print": "\n\ndef new():\n    print('diagnostic')\n",
        "no-drive-path": "\n\nROOT = 'E:/data'\n",
        "git-wrapper": "\n\ndef new():\n    subprocess.run(['git', 'status'], creationflags=0)\n",
    }
    steps = [Step("enabled but no baseline file fails, in-process", 1, in_process=True), INIT,
             Step("a baselined hit passes", 0)]
    for rule, extra in seeded.items():
        steps.append(Step(f"a new {rule} violation fails naming the file and the rule", 1, ("tool.py", f"[{rule}]"),
                          {"lib/tool.py": base + extra}))
        steps.append(Step(f"reverting the {rule} violation passes again", 0, files={"lib/tool.py": base}))
    steps.append(Step("an unparseable tracked file exits 3 naming the file, in-process", 3, ("tool.py",),
                      {"lib/tool.py": "def broken(:\n"}, in_process=True))
    return Case("src/a.py:3: [no-window] subprocess spawn without creationflags",
                {**table("conventions", config), "lib/git_run.py": "", "lib/tool.py": base}, steps)


def dead_code_case() -> Case:
    base = "def used():\n    return 1\n\n\ndef legacy():\n    return 2\n\n\nVALUE = used()\n"
    uncalled = base + "\n\ndef orphan():\n    return 3\n"
    return Case("src/a.py:3 legacy", {**table("dead_code"), "pkg/a.py": base}, [
        NO_BASELINE, INIT,
        Step("the baselined definition passes", 0),
        Step("a new uncalled function fails naming it", 1, ("pkg/a.py", "orphan"), {"pkg/a.py": uncalled}),
        Step("calling it passes again", 0, files={"pkg/a.py": uncalled + "\n\nOTHER = orphan()\n"}),
        Step("an unparseable tracked file exits 3 naming the file", 3, ("pkg/a.py",), {"pkg/a.py": "def broken(:\n"}),
    ])


def doc_refs_case() -> Case:
    text = "# Doc\n\nRun `scripts/real.py` first, then `scripts/old.py`.\n"
    return Case("docs/a.md:3: path `scripts/gone.py` does not exist",
                {**table("doc_refs"), "scripts/real.py": "print('hi')\n", "README.md": text}, [
        NO_BASELINE, INIT,
        Step("a baselined dangling reference passes", 0),
        Step("a new missing path fails naming the doc and the path", 1, ("README.md", "scripts/missing.py"),
             {"README.md": text + "\nSee `scripts/missing.py`.\n"}),
        Step("reverting passes again", 0, files={"README.md": text}),
        Step("a reference inside a code fence does not count", 0,
             files={"README.md": text + "\n```\nscripts/missing.py\n```\n"}),
        Step("an unclosed fence exits 3 naming the doc", 3, ("README.md",),
             {"README.md": "# Doc\n\n```\nscripts/missing.py\n"}),
    ])


def docs_case() -> Case:
    readme = "# Tool\n\nWhat it does, in the present tense.\n"
    clean = "# Clean\n\nNo history here.\n"
    tree = {**table("docs"), "README.md": readme, "docs/legacy.md": "# Legacy\n\nAdded in #12.\n",
            "docs/clean.md": clean}
    return Case("docs/a.md: 2 markers, baseline 1", tree, [
        NO_BASELINE, INIT,
        Step("a baselined marker does not fail", 0),
        Step("an added issue reference fails naming the file and the reference, not the baselined one", 1,
             ("docs/clean.md", "#34"), {"docs/clean.md": "# Clean\n\nFixed in #34.\n"}, absent=("legacy.md",)),
        Step("a new changelog heading fails by name", 1, ("README.md",),
             {"docs/clean.md": clean, "README.md": "# Tool\n\n## Changelog\n"}),
        Step("an unclosed fence exits 3 naming the file", 3, ("docs/clean.md",),
             {"README.md": readme, "docs/clean.md": "# Clean\n\n```\nopen forever\n"}),
    ])


def glossary_case() -> Case:
    tree = {**table("glossary"), "docs/fleet-glossary.md": "# Words\n\n**Widget**: A thing.\\\n_Avoid_: gizmo\n",
            "notes.md": "A widget.\n"}
    return Case("notes.md:1: [avoided-word] `gizmo`", tree, [
        INIT,
        Step("a new avoided word fails naming the file and the word", 1, ("notes.md", "gizmo"), {"notes.md": "A gizmo.\n"}),
        Step("reverting passes again", 0, files={"notes.md": "A widget.\n"}),
        Step("a missing fleet glossary exits 3", 3, files={"docs/fleet-glossary.md": None}),
    ])


def instruction_case() -> Case:
    one = "# Rules\n\nDouble-check your answer before replying.\n"
    return Case("CLAUDE.md: R-03 2 hit(s), baseline 1", {**table("instruction"), "CLAUDE.md": one}, [
        NO_BASELINE, INIT, CLEAN,
        Step("a new rule hit fails naming the file and the rule", 1, ("CLAUDE.md", "R-03"),
             {"CLAUDE.md": one + "\nRe-verify your work afterwards.\n"}),
        Step("reverting passes again", 0, files={"CLAUDE.md": one}),
        Step("a hit inside a code fence does not count", 0, files={"CLAUDE.md": one + "\n```\nRe-verify your work.\n```\n"}),
        Step("an unclosed fence exits 3 naming the file", 3, ("CLAUDE.md",),
             {"CLAUDE.md": "# Rules\n\n```\nDouble-check your answer before replying.\n"}),
    ])


def personal_data_case(scratch: Path) -> Case:
    # A synthetic term list outside the tree; the handle no tracked text holds, so `handle-default`
    # is measured in a tree with no origin remote.
    term, terms = "zzsyntheticterm", scratch / "terms.toml"
    values = {"names": [term], "handles": ["zzsynthetichandle"], "emails": [], "domains": [], "apps": []}
    terms.write_text("".join(f"{k} = {v}\n" for k, v in values.items()), encoding="utf-8")
    env = {**os.environ, "PERSONAL_DATA_TERMS": str(terms)}
    no_terms = {**os.environ, "PERSONAL_DATA_TERMS": str(scratch / "absent.toml")}
    return Case("notes.md:1: [term-name]", {**table("personal_data"), "notes.md": "Nobody here.\n"}, [
        Step("--init baselines the tree", 0, args=("--init",), env=env),
        Step("a new finding fails by file, line and rule without the matched text", 1, ("notes.md:1: [term-name]",),
             {"notes.md": f"Ask {term}.\n"}, absent=(term,), env=env),
        Step("reverting passes again", 0, files={"notes.md": "Nobody here.\n"}, env=env),
        Step("no term list exits 3", 3, ("NOT CONFIRMED",), env=no_terms),
    ])


def request_budget_case() -> Case:
    config = 'server_paths = ["*.py"]\n'
    head = table("request_budget", config)[".fleet.toml"]
    loop = "import time\n\n\ndef watch():\n    while True:\n        time.sleep(1)\n"
    idle = "def idle():\n    return 1\n"
    declared = head + ('\n[[request_budget.loops]]\npath = "watcher.py"\nfunction = "watch"\n'
                       'interval_s = 1\nwhy = "reads hardware state while nobody is viewing"\n')
    return Case("src/a.py:3: unwatched-loop", {**table("request_budget", config), "watcher.py": idle}, [
        NO_BASELINE, INIT, CLEAN,
        Step("a new 1 s loop fails naming the file and the rule", 1, ("watcher.py", "unwatched-loop"), {"watcher.py": loop}),
        Step("reverting passes again", 0, files={"watcher.py": idle}),
        Step("a declared loop passes", 0, files={"watcher.py": loop, ".fleet.toml": declared}),
        Step("an unparseable tracked file exits 3 naming the file", 3, ("watcher.py",),
             {".fleet.toml": head, "watcher.py": "def broken(:\n"}),
    ])


def _without_scanner(name: str) -> dict:
    """This environment with every `PATH` folder that holds `name` removed, so the script cannot
    find it on `PATH` (it also looks beside its interpreter, where the venv keeps no scanner but ruff)."""
    env = dict(os.environ)
    keep = [d for d in env.get("PATH", "").split(os.pathsep) if d and not shutil.which(name, path=d)]
    env["PATH"] = os.pathsep.join(keep)
    return env


def security_case() -> Case:
    clean = "import ssl\n\nCONTEXT = ssl.create_default_context()\n"
    bad = "import ssl\n\nCONTEXT = ssl._create_unverified_context()\n"
    listed = '[security_ratchet]\nenabled = true\ntools = [{}]\nrequirements = []\n'
    # Only ruff is listed until the last step: fast, and no network.
    return Case("ruff:S323 app.py:3", {".fleet.toml": listed.format('"ruff"'), "app.py": clean}, [
        Step("--init baselines the clean tree", 0, args=("--init",)),
        Step("a new High finding beyond the baseline fails naming rule and file", 1, ("S323", "app.py"), {"app.py": bad}),
        Step("removing the finding passes again", 0, files={"app.py": clean}),
        Step("a listed scanner that cannot be found is exit 3 (NOT RUN)", 3, ("NOT RUN",),
             {".fleet.toml": listed.format('"ruff", "pip-audit"')}, env=_without_scanner("pip-audit")),
    ])


def start_here_case() -> Case:
    start = ("# Start here\n\n## 1. Install\n\n```powershell\nrun it\n```\n\n"
             "- **Check:** it prints a version.\n- **If it fails:** run it again.\n\n"
             "## For an agent\n\nWork the steps in order.\n")
    quick = "# Quick reference\n\nHow it works.\n"
    tree = {**table("start_here"), "README.md": "# App\n\nInstall: [start here](docs/start-here.md).\n",
            "docs/start-here.md": start, "docs/quick-reference.md": quick}
    return Case("pages-present: docs/start-here.md", tree, [
        INIT,
        Step("a missing quick reference beyond the baseline fails naming the page", 1, ("docs/quick-reference.md",),
             {"docs/quick-reference.md": None}),
        Step("adding the page passes again", 0, files={"docs/quick-reference.md": quick}),
        Step("an unreadable page exits 3", 3, ("NOT CONFIRMED",), {"docs/quick-reference.md": b"\xff\xfe\x00bad"}),
    ])


def port_host_case() -> Case:
    clean = "PORT = None\n"
    return Case("app.py:1: [port-literal]", {**table("port_host"), "app.py": clean}, [
        NO_BASELINE, INIT, CLEAN,
        Step("a new port literal fails naming the file and the rule", 1, ("app.py", "port-literal"),
             {"app.py": "PORT = 8765\n"}),
        Step("reverting passes again", 0, files={"app.py": clean}),
    ])


def clean_tree_case() -> Case:
    quiet, writes = "pass\n", "open('left.txt', 'w').close()\n"
    tree = {**table("clean_tree", 'smoke = ["{python}", "smoke.py"]\n'), "smoke.py": quiet}
    return Case("tree-write: left.txt", tree, [
        NO_BASELINE, INIT, CLEAN,
        Step("a start that writes into the tree fails naming the path", 1, ("left.txt",), {"smoke.py": writes}),
        Step("a quiet start passes again", 0, files={"smoke.py": quiet, "left.txt": None}),
        Step("a start that exits non-zero exits 3", 3, ("NOT CONFIRMED",), {"smoke.py": "raise SystemExit(1)\n"}),
    ])


def _clone_block() -> str:
    # 15 lines, ~150 tokens: over jscpd's min_lines=10 / min_tokens=100 defaults.
    return "".join(f"value_{i} = compute({i}, 'label_{i}') + offset_{i}\n" for i in range(15))


def static_case(scratch: Path) -> Case:
    # A prerequisite that cannot run is exit 3 -- here, git on PATH and no npx.
    bare = scratch / "empty-path"
    bare.mkdir()
    no_npx = {**os.environ, "PATH": os.pathsep.join([str(bare), str(Path(shutil.which("git") or "").parent)])}
    tree = {**table("static"), "clean.py": "import os\n\nprint(os.name)\n", "legacy.py": "import json\n\nVALUE = 1\n"}
    return Case("new: unused:F401:x.py:os", tree, [
        NO_BASELINE, INIT,
        Step("a baselined unused import does not fail", 0),
        Step("a new unused import fails naming the file and symbol, not the baselined one", 1,
             ("[unused] fresh.py", "`re`"), {"fresh.py": "import re\n\nVALUE = 2\n"}, absent=("legacy.py",)),
        Step("a new duplicate block fails naming the file pair", 1, ("[duplicate block] dup_a.py <-> dup_b.py",),
             {"fresh.py": None, "dup_a.py": _clone_block(), "dup_b.py": _clone_block()}),
        Step("--allow-additions baselines the new duplicate", 0, args=("--update-baseline", "--allow-additions")),
        Step("the baselined duplicate no longer fails", 0),
        Step("a missing npx exits 3, never 0", 3, ("npx",), env=no_npx),
    ])


def structure_case() -> Case:
    big, small = "x = 1\n" * 110, "def short():\n    pass\n"
    long_fn = "\n\ndef long_one():\n" + "    y = 1\n" * 100
    tree = {**table("structure", "max_file_lines = 100\n"), "pkg/big.py": big, "pkg/small.py": small}
    return Case("[file size] src/a.py has 1200 lines", tree, [
        NO_BASELINE, INIT, CLEAN,
        Step("one line appended to a baselined file fails naming the file and the rule", 1,
             ("pkg/big.py", "repo-layout.md#file-size"), {"pkg/big.py": big + "x = 1\n"}),
        Step("reverting passes again", 0, files={"pkg/big.py": big}),
        Step("a 101-line function fails naming it and the rule", 1, ("long_one", "repo-layout.md#function-length"),
             {"pkg/small.py": small + long_fn}),
        Step("removing the function passes again", 0, files={"pkg/small.py": small}),
        Step("a Python file that does not parse exits 3 naming it", 3, ("pkg/small.py",),
             {"pkg/small.py": "def broken(:\n"}),
    ])


def write(root: Path, files: Files) -> None:
    for rel, content in files.items():
        path = root / rel
        if content is None:
            path.unlink()
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            path.write_bytes(content)
        else:
            path.write_text(content, encoding="utf-8")


def run_step(stage: stages.Stage, root: Path, step: Step) -> tuple[int, str]:
    if step.in_process:
        done = stages.run_here([sys.executable, "-m", stage.module, "--root", str(root), *step.args])
        return done.returncode, done.stdout
    return run_ratchet(SimpleNamespace(MODULE=stage.module), root, *step.args, env=step.env, timeout=600)


def run_case(stage: stages.Stage, case: Case) -> None:
    root = Path(tempfile.mkdtemp(prefix=f"ratchet-stage-{stage.name}-"))
    try:
        run_git(root, "init", "-q", check=check)
        write(root, case.tree)
        run_git(root, "add", "-A", check=check)
        for step in case.steps:
            write(root, step.files)
            code, out = run_step(stage, root, step)
            check(code == step.code and all(n in out for n in step.needles) and not any(a in out for a in step.absent),
                  f"{stage.name}: {step.what} (want exit {step.code} naming {step.needles}), got {code}: {out}")
    finally:
        remove_dir(root)


def check_repeat_excludes() -> None:
    """This repo's S-04 config, in-process with the git listing stubbed."""
    fleet_toml = (REPO / ".fleet.toml").read_text(encoding="utf-8")
    fleet = tomllib.loads(fleet_toml)
    vendored_docs = {e["dest"] for e in fleet["vendored"].values()
                     if e["dest"].startswith("docs/") and e["dest"].endswith(".md")}
    excluded = set(fleet["instruction_ratchet"].get("repeated_text_exclude", []))
    check(excluded == vendored_docs,
          "[instruction_ratchet] repeated_text_exclude is exactly the [vendored] docs/ pages: "
          f"add {sorted(vendored_docs - excluded)}, remove {sorted(excluded - vendored_docs)}")

    ratchet = importlib.import_module(stages.STAGES["instruction"].module)
    shared = "every session pays for restated words so a page points at the one place that owns them\n"
    vendored_doc = "docs/ratchets/code/conventions-ratchet.md"
    root = Path(tempfile.mkdtemp(prefix="instruction-ratchet-repeat-"))
    try:
        ratchet.tracked_files = lambda _root: ["docs/authored.md", vendored_doc]
        cfg = ratchet.parse_config(fleet_toml)
        compared = [ratchet.Doc("global-CLAUDE.md", "claude-md", shared, len(shared))]

        write(root, {vendored_doc: shared, "docs/authored.md": "Unrelated text.\n"})
        hits = ratchet.repeat_hits(root, cfg, compared)
        check(not hits, f"text shared with a vendored page is no repeat, got {hits}")

        write(root, {"docs/authored.md": shared})
        found = ratchet.repeat_hits(root, cfg, compared).get("global-CLAUDE.md", [])
        check(len(found) == 1 and found[0].rule == "S-04" and "docs/authored.md" in found[0].text,
              f"a repeat between two authored files still fails S-04, got {found}")
    finally:
        remove_dir(root)


scratch = Path(tempfile.mkdtemp(prefix="ratchet-stages-scratch-"))
try:
    CASES = {
        "comment": comment_case(), "conventions": conventions_case(), "dead_code": dead_code_case(),
        "doc_refs": doc_refs_case(), "docs": docs_case(), "glossary": glossary_case(),
        "instruction": instruction_case(), "personal_data": personal_data_case(scratch),
        "request_budget": request_budget_case(), "security": security_case(), "start_here": start_here_case(),
        "static": static_case(scratch), "structure": structure_case(),
        "port_host": port_host_case(), "clean_tree": clean_tree_case(),
    }
    check(set(CASES) == set(stages.STAGES), f"every stage has a case, and no more: {set(CASES) ^ set(stages.STAGES)}")
    # static's end-to-end steps need ruff and jscpd; a machine without them fails, never skips.
    ruff = subprocess.run([sys.executable, "-m", "ruff", "--version"], capture_output=True, stdin=subprocess.DEVNULL,
                          timeout=60)
    check(ruff.returncode == 0 and shutil.which("npx") is not None,
          "prerequisite: ruff in this interpreter and npx (Node) on PATH")
    for name, stage in stages.STAGES.items():
        case = CASES[name]
        fn_name = f"_{name}_ratchet_check"
        assert_exit_mapping(stage, check)
        assert_check_function(stages, fn_name, check, finding=case.finding, in_process=stage.in_process)
        check(getattr(stages, fn_name).__name__ == fn_name, f"{name}: the check keeps its unit name")
        run_case(stage, case)
    check_repeat_excludes()
finally:
    remove_dir(scratch)

_h.report_and_exit("test_ratchet_stages")
