"""The Copilot CLI never picks its own model (fleet-config#2444).

A `copilot` run with no `--model` spends on whatever the CLI has saved, so two
things are pinned here: `install.ps1` writes the one value in
`hooks/agents/copilot/default-model.txt` as that saved default (and
`uninstall.ps1` unsets it), and no runtime file starts a Copilot run without
passing a model it read from somewhere.

The scan sees spawns written in this repo. A command an agent types by hand is
covered only by the saved default. Both script steps run against a fake
`copilot` on PATH, so no model call is ever made.

Run: `.venv/Scripts/python.exe tests/harness/test_copilot_pin.py`  (also invoked by tests/run_acceptance.py)
"""

from __future__ import annotations

import ast
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(REPO / "tests" / "_lib"))
sys.path.insert(0, str(REPO / "skills" / "_lib"))
from check_harness import CheckHarness  # noqa: E402
from git_run import run_git  # noqa: E402

sys.path.insert(0, str(REPO / "hooks" / "agents" / "copilot"))
import subagent_models  # noqa: E402

_h = CheckHarness()
check = _h.check

POWERSHELL = "C:/Windows/System32/WindowsPowerShell/v1.0/powershell.exe"
MODEL_FILE = REPO / "hooks" / "agents" / "copilot" / "default-model.txt"
SCAN_DIRS = ("hooks/", "skills/", ".claude/skills/")
SCRIPT_SUFFIXES = {".ps1", ".bat", ".cmd", ".sh", ".js", ".cjs", ".mjs", ".md"}
EXE_NAMES = {"copilot", "copilot.exe", "copilot.cmd"}
# Subcommands and flags that answer locally and never reach a model.
NO_MODEL_ARGS = {"--version", "--help", "-h", "help", "config", "plugin", "update", "login", "logout"}
# A command line in a script or a skill: `copilot` followed by a flag that starts a run.
COMMAND_RE = re.compile(
    r"(?<![\w./-])copilot(?:\.exe|\.cmd)?[\"']?\s+"
    r"(?:-p|-i|-s|--prompt|--interactive|--autopilot|--allow-all[\w-]*|--no-ask-user|--resume|--continue|--acp)"
    r"(?![\w-])"
)
# Command templates a hook only prints for a person to run (conversation search's resume hint). Nothing
# spawns them, so they run under the saved default the installer sets, the same as a hand-typed command.
SHOWN_NOT_SPAWNED = {"copilot --resume={sid}"}
# `--model` taking a variable or a placeholder, not an id typed at the call site.
PINNED_RE = re.compile(r"--model[ =]+[\"']?[$%<]")


def _is_copilot_lookup(node: ast.AST) -> bool:
    """`shutil.which("copilot")` or a `copilot_exe()` helper."""
    if not isinstance(node, ast.Call):
        return False
    name = getattr(node.func, "attr", getattr(node.func, "id", ""))
    if name == "copilot_exe":
        return True
    first = node.args[0] if node.args else None
    return name == "which" and isinstance(first, ast.Constant) and first.value in EXE_NAMES


def _unpinned_argvs(tree: ast.AST) -> "list[int]":
    """Lines of the Copilot argv lists that do not carry `--model <variable>` themselves.

    A `--model` appended later under an `if` is refused on purpose: the branch
    that skips it is the run that falls back to the CLI's own default.
    """
    exe_names = {"copilot", "copilot_exe"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and _is_copilot_lookup(node.value):
            exe_names.update(t.id for t in node.targets if isinstance(t, ast.Name))
    lines = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            if (COMMAND_RE.match(node.value) and not PINNED_RE.search(node.value)
                    and node.value not in SHOWN_NOT_SPAWNED):
                lines.append(node.lineno)
        if not isinstance(node, ast.List) or len(node.elts) < 2:
            continue
        head, args = node.elts[0], node.elts[1:]
        is_exe = (isinstance(head, ast.Constant) and head.value in EXE_NAMES) or (
            isinstance(head, ast.Name) and head.id in exe_names)
        words = [a.value if isinstance(a, ast.Constant) and isinstance(a.value, str) else None for a in args]
        # Only a list that reads as a command line: a list of agent names can also start with "copilot".
        if not is_exe or words[0] is None or words[0] in NO_MODEL_ARGS:
            continue
        if not (words[0].startswith("-") or words[0] == "exec"):
            continue
        if not any(w == "--model" and i + 1 < len(words) and words[i + 1] is None for i, w in enumerate(words)):
            lines.append(node.lineno)
    return sorted(set(lines))


def _unpinned_lines(text: str) -> "list[int]":
    return [n for n, line in enumerate(text.splitlines(), 1)
            if COMMAND_RE.search(line) and not PINNED_RE.search(line)]


def unpinned_spawns(repo: Path) -> "list[str]":
    """Every unpinned Copilot run git tracks in the runtime trees and repo-root scripts, as `path:line`.

    Gitignored files are machine-local state, logs and synced copies, not this repo's code.
    """
    listed = run_git(["-C", str(repo), "ls-files", "-z"], check=True, timeout=60).stdout
    offenders = []
    for label in sorted(filter(None, listed.split("\0"))):
        path = repo / label
        suffixes = SCRIPT_SUFFIXES | {".py"}
        if "/" not in label:
            suffixes = suffixes - {".md"}
        elif not label.startswith(SCAN_DIRS):
            continue
        # A tracked file deleted but not yet staged is still listed.
        if path.suffix not in suffixes or not path.is_file():
            continue
        text = path.read_text(encoding="utf-8-sig", errors="replace")
        found = _unpinned_argvs(ast.parse(text)) if path.suffix == ".py" else _unpinned_lines(text)
        offenders += [f"{label}:{n}" for n in found]
    return offenders


# Each function is lifted out of its script by name, so the test drives the shipped text without
# running the rest of the installer against this machine's agent homes. One PowerShell process
# plays every scenario, each with its own fake CLI first on PATH.
_DRIVER = r"""
param($Repo, $Scenarios)
$ErrorActionPreference = 'Stop'
$RepoRoot = $Repo
foreach ($pair in @(@('install.ps1', 'Install-CopilotDefaultModel'), @('uninstall.ps1', 'Remove-CopilotDefaultModel'))) {
    $ast = [System.Management.Automation.Language.Parser]::ParseFile((Join-Path $Repo $pair[0]), [ref]$null, [ref]$null)
    $name = $pair[1]
    $fn = $ast.Find({ param($n) $n -is [System.Management.Automation.Language.FunctionDefinitionAst] -and
        $n.Name -eq $name }, $true)
    if ($fn) { Invoke-Expression $fn.Extent.Text }
}
foreach ($dir in Get-ChildItem -LiteralPath $Scenarios -Directory) {
    # The fake and System32 only, so the real CLI cannot be reached.
    $env:PATH = "$($dir.FullName);$env:SystemRoot\System32"
    $script:blocked = 0
    $out = try {
        if ($dir.Name.StartsWith('remove')) { Remove-CopilotDefaultModel 6>&1 } else { Install-CopilotDefaultModel 6>&1 }
    } catch { "ERROR $_" }
    Write-Output "== $($dir.Name) BLOCKED=$script:blocked $out"
}
"""

# `copilot config model [value]` and `config --rm model`: one stored value, an unset key exits 1,
# writes are logged. A `readonly` marker makes a write succeed without sticking.
_FAKE = """@echo off
if not "%1"=="config" exit /b 9
if "%~2"=="--rm" goto remove
if not "%~2"=="model" exit /b 9
if not "%~3"=="" goto write
if not exist "%~dp0state.txt" (echo not set 1>&2 & exit /b 1)
type "%~dp0state.txt"
exit /b 0
:write
>>"%~dp0writes.txt" echo %~3
if not exist "%~dp0readonly" >"%~dp0state.txt" echo %~3
exit /b 0
:remove
>>"%~dp0writes.txt" echo --rm
if not exist "%~dp0readonly" del "%~dp0state.txt"
exit /b 0
"""


def _run_scenarios(scenarios: "dict[str, tuple[str | None, bool]]") -> "dict[str, tuple[str, list[str], str | None]]":
    """`name -> (saved model, readonly)` in; `name -> (output, writes, model saved afterwards)` out."""
    with tempfile.TemporaryDirectory(prefix="copilot-pin-") as tmp:
        root = Path(tmp) / "scenarios"
        for name, (saved, readonly) in scenarios.items():
            folder = root / name
            folder.mkdir(parents=True)
            (folder / "copilot.cmd").write_text(_FAKE, encoding="ascii", newline="\r\n")
            if saved is not None:
                (folder / "state.txt").write_text(saved + "\n", encoding="ascii")
            if readonly:
                (folder / "readonly").write_text("", encoding="ascii")
        driver = Path(tmp) / "driver.ps1"
        driver.write_text(_DRIVER, encoding="utf-8")
        done = subprocess.run(
            [POWERSHELL, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(driver), str(REPO), str(root)],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        results = {}
        for name in scenarios:
            line = next((ln for ln in done.stdout.splitlines() if ln.startswith(f"== {name} ")),
                        f"no result: {done.stdout}{done.stderr}")
            writes_file, state_file = root / name / "writes.txt", root / name / "state.txt"
            writes = writes_file.read_text(encoding="ascii").split() if writes_file.exists() else []
            state = state_file.read_text(encoding="ascii").strip() if state_file.exists() else None
            results[name] = (line, writes, state)
        return results


# ---- the one value ----
model = MODEL_FILE.read_text(encoding="utf-8").strip() if MODEL_FILE.is_file() else ""
check(bool(model) and len(model.split()) == 1, f"{MODEL_FILE.relative_to(REPO)} holds exactly one model id")

# ---- the install and uninstall steps ----
if sys.platform != "win32":
    _h.skip("the Copilot default-model install and uninstall steps need Windows PowerShell")
else:
    other = "some-other-model"
    ran = _run_scenarios({
        "install-unset": (None, False), "install-other": (other, False), "install-pinned": (model, False),
        "install-stuck": (other, True), "remove-ours": (model, False), "remove-chosen": (other, False),
    })
    for name in ("install-unset", "install-other"):
        out, writes, state = ran[name]
        check(state == model and writes == [model] and "BLOCKED=0" in out,
              f"{name}: the configured model is written: {out!r} writes={writes}")
    out, writes, state = ran["install-pinned"]
    check(writes == [] and "BLOCKED=0" in out and "OK" in out, f"install writes nothing when already pinned: {out!r}")
    out, writes, state = ran["install-stuck"]
    check("UNKNOWN" in out and "BLOCKED=1" in out, f"a write that does not stick is not confirmed: {out!r}")
    check(other not in "".join(r[0] for r in ran.values()), "neither step prints the value the CLI had saved")
    out, writes, state = ran["remove-ours"]
    check(state is None and writes == ["--rm"], f"uninstall unsets the model install set: {out!r} writes={writes}")
    out, writes, state = ran["remove-chosen"]
    check(state == other and writes == [], f"uninstall leaves a model chosen since: {out!r} writes={writes}")

# ---- the sub-agent pins ----
pinned = {name: {"model": model} for name in ("explore", "research", "rubber-duck")}
with tempfile.TemporaryDirectory(prefix="copilot-subagents-") as tmp:
    settings = Path(tmp) / "settings.json"
    status = subagent_models.apply(settings, model)
    check(status == "INSTALL" and json.loads(settings.read_text(encoding="utf-8")) == {"subagents": {"agents": pinned}},
          f"the sub-agents are pinned where there are no settings yet: {status}")
    check(subagent_models.apply(settings, model) == "OK", "a second run writes nothing")
    mine = {"footer": {"a": 1}, "subagents": {"maxDepth": 2, "agents": {"explore": {"model": "x", "effortLevel": "low"}}}}
    settings.write_text(json.dumps(mine), encoding="utf-8")
    subagent_models.apply(settings, model)
    after = json.loads(settings.read_text(encoding="utf-8"))
    check(after["footer"] == {"a": 1} and after["subagents"]["maxDepth"] == 2
          and after["subagents"]["agents"]["explore"] == {"model": model, "effortLevel": "low"},
          f"other settings survive the pin: {after}")
    after["subagents"]["agents"]["research"] = {"model": "chosen-since"}
    settings.write_text(json.dumps(after), encoding="utf-8")
    subagent_models.remove(settings, model)
    after = json.loads(settings.read_text(encoding="utf-8"))
    check(after["subagents"] == {"maxDepth": 2, "agents": {"explore": {"effortLevel": "low"},
                                                          "research": {"model": "chosen-since"}}},
          f"uninstall removes only the pins it set: {after}")
    for broken in ("// a comment\n{}", '{"subagents": []}'):
        settings.write_text(broken, encoding="utf-8")
        check(subagent_models.apply(settings, model) == "UNKNOWN" and settings.read_text(encoding="utf-8") == broken,
              f"settings it cannot read are left alone and not reported as pinned: {broken!r}")
for script, call in (("install.ps1", "Install-CopilotSubagentModels"), ("uninstall.ps1", "Remove-CopilotSubagentModels")):
    lines = (REPO / script).read_text(encoding="utf-8-sig").splitlines()
    check(call in lines, f"{script} runs {call}")

# ---- the scan ----
for source, label in (
    ('import subprocess\nsubprocess.run(["copilot", "-p", prompt])\n', "a literal argv with no --model"),
    ('exe = shutil.which("copilot")\nargv = [exe, "-s", "--no-ask-user"]\n', "a looked-up executable"),
    ('argv = [copilot, "-p", p]\nif model:\n    argv += ["--model", model]\n', "a --model added only sometimes"),
    ('argv = ["copilot", "-p", p, "--model", "some-id"]\n', "a model id typed at the call site"),
    ('subprocess.run("copilot -p hi", shell=True)\n', "a shell command string"),
):
    check(bool(_unpinned_argvs(ast.parse(source))), f"scan reports {label}")
for source, label in (
    ('argv = ["copilot", "-p", p, "--model", model]\n', "a pinned argv"),
    ('exe = shutil.which("copilot")\nargv = [exe, "--version"]\n', "a version probe"),
    ('agents = ["copilot", "pi"]\n', "a list of agent names"),
):
    check(not _unpinned_argvs(ast.parse(source)), f"scan passes {label}")
check(_unpinned_lines("copilot -p 'hi' --allow-all\n") == [1], "scan reports an unpinned command line")
check(_unpinned_lines('& copilot.exe --model $model -p "hi"\ncopilot -p x --model $model\ncopilot config model\n') == [],
      "scan passes a pinned command line and a config read")

# Machine-local notes may quote a bare Copilot command; only what git tracks is the repo's own code.
with tempfile.TemporaryDirectory(prefix="copilot-pin-scan-") as tmp:
    root = Path(tmp)
    (root / "hooks" / "state").mkdir(parents=True)
    (root / ".gitignore").write_text("hooks/state/\n", encoding="ascii")
    (root / "hooks" / "state" / "notes.md").write_text("copilot -p 'hi'\n", encoding="ascii")
    (root / "hooks" / "tracked.md").write_text("copilot -p 'hi'\n", encoding="ascii")
    # The least git accepts as a repository, written here so the unit starts one process fewer than `git init` would.
    for part in ("objects", "refs"):
        (root / ".git" / part).mkdir(parents=True)
    (root / ".git" / "HEAD").write_text("ref: refs/heads/main\n", encoding="ascii")
    run_git(["-C", str(root), "add", ".gitignore", "hooks/tracked.md"], check=True, timeout=30)
    found = unpinned_spawns(root)
    check(found == ["hooks/tracked.md:1"], f"scan reads tracked files only, not gitignored state: {found}")

offenders = unpinned_spawns(REPO)
check(not offenders, "unpinned Copilot run (pass --model from hooks/agents/copilot/default-model.txt):\n"
      + "\n".join(offenders))

_h.report_and_exit("test_copilot_pin")
