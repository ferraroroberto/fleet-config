"""Acceptance checks for `safe_kill_guard.py`'s git and protected-port refusals.

The force-push guard decides on the ref being pushed, and the bypass-flag
check reads real `git` arguments rather than words on the line; both are
driven through the hook module's own predicates. The protected-port check
runs the whole hook against the tracked registry template.
"""
from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Tuple

from acceptance.hook_cases.inproc import run_in_process
from acceptance.shared import HOOKS, REPO, _Checker, remove_dir


def _safe_kill_template_port_checks() -> Tuple[int, int]:
    """A fresh install, which has only the tracked template, protects both session hosts.

    The hook matrix reads this machine's `projects.toml` when one exists, so it
    cannot see a port the template is missing.
    """
    check = _Checker()
    env = {"CLAUDE_HOOKS_PROJECTS_TOML": str(REPO / "hooks" / "projects.toml.example")}
    for port, host in ((8446, "app-launcher"), (8466, "app-launcher-lite")):
        cmd = f"Get-NetTCPConnection -LocalPort {port} | ForEach-Object {{ Stop-Process -Id $_.OwningProcess -Force }}"
        code, _out, err = run_in_process(
            "safe_kill_guard", {"tool_name": "PowerShell", "tool_input": {"command": cmd}}, extra_env=env)
        check(f"template ports: kill on :{port} ({host} session host) -> blocked",
              code == 2 and f"protected port {port}" in err, f"exit={code} stderr={err!r}")
    return check.failures, check.total


def _safe_kill_scheduled_restart_checks() -> Tuple[int, int]:
    """A bare tray restart dies with the scheduled run that issues it (fleet-config#2154).

    Whole-hook payloads: refused with `FLEET_SCHEDULED_RUN=1`, allowed without
    it, and the detached restart path allowed inside a scheduled run.
    """
    check = _Checker()
    template = str(REPO / "hooks" / "projects.toml.example")

    def verdict(tool: str, command: str, scheduled: bool, registry: str = template) -> Tuple[int, str]:
        env = {"CLAUDE_HOOKS_PROJECTS_TOML": registry, "FLEET_SCHEDULED_RUN": "1" if scheduled else ""}
        code, _out, err = run_in_process(
            "safe_kill_guard", {"tool_name": tool, "tool_input": {"command": command}}, extra_env=env)
        return code, err

    ps = "C:/Windows/System32/WindowsPowerShell/v1.0/powershell.exe"
    helper = ("E:/automation/fleet-config/.venv/Scripts/python.exe "
              "E:/automation/fleet-config/skills/_lib/scheduled/detached_restart.py --cwd E:/automation/app -- ")
    recipe = ps + """ -NoProfile -Command "& './tray.bat' --restart\""""
    bare = [
        ("Bash", "cd /e/automation/app && ./tray.bat --restart 2>&1 | tail -5"),
        ("Bash", recipe),
        ("Bash", "cmd //c tray.bat --restart"),
        ("PowerShell", r"& 'E:\automation\app\tray.bat' --restart"),
        ("PowerShell", r".\tray.bat --restart"),
        ("PowerShell", r"Start-Process -FilePath .\tray.bat -ArgumentList '--restart'"),
        ("PowerShell", r'cmd /c "cd /d E:\automation\app && call tray.bat --restart"'),
    ]
    for tool, command in bare:
        code, err = verdict(tool, command, scheduled=True)
        check(f"scheduled restart: {tool} {command!r} -> block, naming the detached path",
              code == 2 and "detached_restart.py" in err, f"exit={code} stderr={err!r}")
        code, err = verdict(tool, command, scheduled=False)
        check(f"scheduled restart: {tool} {command!r} -> allow outside a scheduled run",
              code == 0, f"exit={code} stderr={err!r}")

    allowed = [
        ("Bash", helper + recipe),
        ("Bash", helper + "./tray.bat --restart"),
        ("PowerShell", "& " + helper + recipe),
        ("PowerShell", "Start-Process python -ArgumentList 'detached_restart.py -- tray.bat --restart'"),
        ("Bash", 'grep -n "tray.bat --restart" CLAUDE.md'),
        ("Bash", 'git commit -m "docs: run tray.bat --restart"'),
        ("PowerShell", r".\tray.bat"),
    ]
    for tool, command in allowed:
        code, err = verdict(tool, command, scheduled=True)
        check(f"scheduled restart: {tool} {command!r} -> allow inside a scheduled run",
              code == 0, f"exit={code} stderr={err!r}")

    with tempfile.TemporaryDirectory(prefix="scheduled_restart_") as folder:
        registry = Path(folder) / "projects.toml"
        registry.write_text('[global]\nscheduled_restart_commands = ["serve.cmd --bounce"]\n', encoding="utf-8")
        code, err = verdict("PowerShell", r".\serve.cmd --bounce", True, str(registry))
        check("scheduled restart: a configured command -> block", code == 2, f"exit={code} stderr={err!r}")
        code, err = verdict("PowerShell", r".\tray.bat --restart", True, str(registry))
        check("scheduled restart: the config replaces the default list", code == 0, f"exit={code} stderr={err!r}")

    return check.failures, check.total


def _safe_kill_force_push_unit_checks() -> Tuple[int, int]:
    """The force-push guard decides on the *ref being pushed* (fleet-config#562).

    The predicate used to be a word-boundary search for `main`/`master` across
    the whole command line, so `git push --force origin
    chore/rename-main-config-loader` was refused — a legitimate feature-branch
    force-push the module's own docstring promises to allow. A fleet-wide guard
    blocking valid work is the expensive kind of wrong (#464/#472 reverted a
    hook within the hour for it), so the branch-name-contains-main case is
    pinned here alongside the protections it must not weaken.
    """
    sys.path.insert(0, str(HOOKS))
    import safe_kill_guard as skg  # noqa: E402

    check = _Checker()
    push = "git " + "push"  # split so this file's own text isn't a force-push line
    here = REPO

    def blocked(cmd: str) -> bool:
        return skg.forced_push_hits_protected(cmd, here)

    check("force-push: --force origin main -> blocked", blocked(f"{push} --force origin main"))
    check("force-push: -f origin master -> blocked", blocked(f"{push} -f origin master"))
    check("force-push: --force-with-lease origin HEAD:main -> blocked",
          blocked(f"{push} --force-with-lease origin HEAD:main"))
    check("force-push: +refs/heads/master refspec -> blocked",
          blocked(f"{push} --force origin +refs/heads/master"))
    check("force-push: short-flag cluster -fu origin main -> blocked",
          blocked(f"{push} -fu origin main"))
    check("force-push: chained after another command -> blocked",
          blocked(f"git status && {push} --force origin main"))

    # A leading `+` forces that one refspec with no flag at all (fleet-config#960).
    check("force-push: flagless +HEAD:main -> blocked (#960)", blocked(f"{push} origin +HEAD:main"))
    check("force-push: flagless +main -> blocked (#960)", blocked(f"{push} origin +main"))
    check("force-push: flagless +refs/heads/master among plain refspecs -> blocked (#960)",
          blocked(f"{push} origin feature/x +refs/heads/master"))
    check("force-push: flagless +feature/x -> allowed (own branch) (#960)",
          not blocked(f"{push} origin +feature/x"))
    check("force-push: flagless + only forces its own refspec: plain main beside +feature -> allowed (#960)",
          not blocked(f"{push} origin main +feature/x"))
    check("force-push: flagless push reports only the +refspecs (#960)",
          skg._parse_forced_push(f"{push} origin main +HEAD:feature/x") == (["+HEAD:feature/x"], None))

    # Git's global options sit between `git` and `push` (fleet-config#1275).
    gpush = "git -C /some/repo " + "push"
    check("force-push: -C <dir> --force origin main -> blocked (#1275)",
          blocked(f"{gpush} --force origin main"))
    check("force-push: -c k=v -f origin master -> blocked (#1275)",
          blocked("git -c push.default=current " + "push -f origin master"))
    check("force-push: --git-dir=<d> and --work-tree <d> before push -> blocked (#1275)",
          blocked("git --git-dir=/r/.git --work-tree /r " + "push --force origin main"))
    check("force-push: quoted -C path with a space -> blocked (#1275)",
          blocked('git -C "/some repo" ' + "push --force origin main"))
    check("force-push: -C <dir> to a branch NAMED *-main-* -> allowed (#562 holds)",
          not blocked(f"{gpush} --force origin feature/main-thing"))
    check("force-push: -C <dir> with no force flag -> not a forced push",
          skg._parse_forced_push(f"{gpush} origin main") is None)
    check("force-push: a force flag on another git subcommand is not a push",
          skg._parse_forced_push("git -C /r checkout -f main") is None)

    # Only a `git` in command position counts, the reading the other rules use (fleet-config#2266).
    check("force-push: naming the push in an echo or a search -> allowed",
          not blocked(f"echo {push} --force origin main")
          and not blocked(f'rg "{push} -f origin main" docs/'))
    check("force-push: nested shell string -> blocked", blocked(f'bash -c "{push} -f origin main"'))
    for prefix in ("timeout 60 ", "nice -n 10 ", "$out = ", "$out=", "If ($true) { "):
        check(f"force-push: behind {prefix.strip()!r} -> still blocked",
              blocked(f"{prefix}{push} --force origin main"))

    check("force-push: feature branch -> allowed", not blocked(f"{push} --force origin feature/foo"))
    check("force-push: branch whose NAME contains 'main' -> allowed (the #562 false positive)",
          not blocked(f"{push} --force origin chore/rename-main-config-loader"))
    check("force-push: branch whose name contains 'master' -> allowed",
          not blocked(f"{push} --force origin fix/12-master-list-parser"))
    check("force-push: a src-side 'main' pushed onto a feature ref -> allowed",
          not blocked(f"{push} --force origin main:feature/staging-main"))
    check("force-push: no force flag -> not a forced push at all",
          skg._parse_forced_push(f"{push} origin main") is None)
    check("force-push: --foo is not the short -f (no false positive)",
          skg._parse_forced_push(f"{push} --foo origin main") is None)

    check("force-push: refspec-less push reports an empty list, not a guess",
          skg._parse_forced_push(f"{push} --force origin") == ([], None))
    check("destination_branch: strips + and refs/heads/, keeps the dst side",
          skg.destination_branch("+refs/heads/main") == "main"
          and skg.destination_branch("HEAD:refs/heads/master") == "master"
          and skg.destination_branch("feature/x") == "feature/x")

    _safe_kill_refspecless_push_cases(check, skg, push)
    _safe_kill_redirection_cases(check, skg, push)

    return check.failures, check.total


def _safe_kill_redirection_cases(check: _Checker, skg: Any, push: str) -> None:
    """A shell redirection is neither a refspec nor a command boundary."""
    # "Checked out on main" is stubbed: the refspec-less cases above cover the real
    # lookup, and these are about parsing, so they need no git process.
    real_branch = skg._current_branch
    skg._current_branch = lambda _cwd: "main"
    try:
        for tail in ("--force origin 2>&1", "-f origin >log 2>&1", "--force 2>/dev/null",
                     "--force > log", "2>&1 --force origin main", "&>log --force origin main",
                     "--force origin main>log", "--force origin >> 'my log.txt'"):
            check(f"force-push: redirected push on main {tail!r} -> blocked",
                  skg.forced_push_hits_protected(f"{push} {tail}", REPO))
        check("force-push: redirected feature-branch force push -> allowed",
              not skg.forced_push_hits_protected(f"{push} --force origin feature-x 2>&1", REPO))
        check("force-push: a here-string fed to a nested shell is still read -> blocked",
              skg.forced_push_hits_protected(f'bash <<< "{push} -f origin main"', REPO))
        check("named kill: a redirect does not break the selecting pipeline -> blocked",
              skg.named_kill("Get-Process foo 2>&1 | Stop-Process") is not None)
    finally:
        skg._current_branch = real_branch


def _safe_kill_refspecless_push_cases(check: _Checker, skg: Any, push: str) -> None:
    """A force push with no refspec is judged by the branch checked out where it runs."""
    # Refspec-less force push falls back to the checked-out branch of `cwd`.
    tmp = Path(tempfile.mkdtemp(prefix="fc-push-"))
    try:
        subprocess.run(["git", "-C", str(tmp), "init", "-b", "main"], capture_output=True)
        check("force-push: refspec-less push on main -> blocked via the checked-out branch",
              skg.forced_push_hits_protected(f"{push} --force origin", tmp))
        subprocess.run(["git", "-C", str(tmp), "checkout", "-b", "feat/x"], capture_output=True)
        check("force-push: refspec-less push on a feature branch -> allowed",
              not skg.forced_push_hits_protected(f"{push} --force origin", tmp))
        # `-C <dir>` names the repo the push runs in — the branch comes from it,
        # not from the payload cwd (fleet-config#1275).
        other = Path(tempfile.mkdtemp(prefix="fc-push-cwd-"))
        try:
            subprocess.run(["git", "-C", str(tmp), "symbolic-ref", "HEAD", "refs/heads/main"], capture_output=True)
            check("force-push: refspec-less -C <repo on main> from another cwd -> blocked (#1275)",
                  skg.forced_push_hits_protected(f"git -C {tmp} " + "push --force", other))
            subprocess.run(["git", "-C", str(other), "init", "-b", "main"], capture_output=True)
            subprocess.run(["git", "-C", str(tmp), "symbolic-ref", "HEAD", "refs/heads/feat/y"], capture_output=True)
            check("force-push: refspec-less -C <repo on a feature branch> while cwd is on main -> allowed (#1275)",
                  not skg.forced_push_hits_protected(f"git -C {tmp} " + "push --force", other))
            subprocess.run(["git", "-C", str(tmp), "symbolic-ref", "HEAD", "refs/heads/main"], capture_output=True)
            check("force-push: relative -C resolves against the payload cwd (#1275)",
                  skg.forced_push_hits_protected(f"git -C {tmp.name} " + "push --force", tmp.parent))
            posix = tmp.as_posix()
            if len(posix) > 2 and posix[1] == ":":
                msys = f"/{posix[0].lower()}{posix[2:]}"
                check("force-push: refspec-less Git Bash -C /<drive>/... path resolves to the repo -> blocked",
                      skg.forced_push_hits_protected(f"git -C {msys} " + "push --force", other))
        finally:
            remove_dir(other)
        check("_current_branch: unresolvable cwd reports '' (fails open, never guesses)",
              skg._current_branch(tmp / "not-a-repo-here") == "")
    finally:
        remove_dir(tmp)


def _safe_kill_git_bypass_unit_checks() -> Tuple[int, int]:
    """The bypass-flag check reads real `git` arguments, not words on the line (fleet-config#1303).

    The old line regex refused any command mentioning the flag after the word
    `git` - including a read-only `rg` for that phrase over `docs/`. Command-
    position parsing must keep refusing every real invocation, so the
    protections are pinned beside the false positive.
    """
    sys.path.insert(0, str(HOOKS))
    import safe_kill_guard as skg  # noqa: E402

    check = _Checker()
    nv = "--no-" + "verify"
    gs = "--no-gpg-" + "sign"
    gpg = "commit.gpg" + "sign=false"

    def flagged(cmd: str) -> bool:
        return skg.git_bypass_flag(cmd) is not None

    check("bypass: plain commit with the flag -> blocked", flagged(f"git commit {nv} -m hi"))
    check("bypass: flag after the message -> blocked", flagged(f'git commit -m "hi" {nv}'))
    check("bypass: push with the flag -> blocked", flagged(f"git push {nv}"))
    check("bypass: --no-gpg-sign -> blocked", flagged(f"git commit {gs} -m hi"))
    check("bypass: -c gpgsign=false before the subcommand -> blocked", flagged(f"git -c {gpg} commit -m hi"))
    check("bypass: global -C <dir> before the subcommand does not hide it", flagged(f"git -C /r commit {nv}"))
    check("bypass: chained after another command -> blocked", flagged(f"git add -A && git commit {nv}"))
    check("bypass: env assignment before git -> blocked", flagged(f"GIT_X=1 git commit {nv}"))
    check("bypass: git.exe by path -> blocked", flagged(f'"C:/Program Files/Git/bin/git.exe" commit {nv}'))
    check("bypass: PowerShell call operator -> blocked", flagged(f"& git commit {nv}"))
    check("bypass: nested shell string -> blocked", flagged(f'bash -c "git commit {nv}"'))
    check("bypass: nested shell with a quoted separator -> blocked", flagged(f'bash -c "git add .; git commit {nv}"'))
    check("bypass: xargs prefix -> blocked", flagged(f"echo x | xargs git commit {nv}"))
    check("bypass: flag in a nested shell string via env prefix -> blocked", flagged(f"env FOO=1 git commit {nv}"))

    check("bypass: a PowerShell string assigned to a variable stays data",
          not flagged(f'$m = "git commit {nv}"'))
    for prefix in ("timeout 60 ", "$r = "):
        check(f"bypass: behind {prefix.strip()!r} -> blocked", flagged(f"{prefix}git commit {nv}"))

    check("bypass: rg for the phrase over docs/ -> allowed (the #1303 false positive)",
          not flagged(f'rg "git commit {nv}" docs/'))
    check("bypass: grep for the flag after a pipe -> allowed",
          not flagged(f"git log --oneline | grep -- {nv}"))
    check("bypass: echo of the phrase -> allowed", not flagged(f"echo git commit {nv}"))
    check("bypass: flag inside a commit message -> allowed", not flagged(f'git commit -m "document {nv}"'))
    check("bypass: ordinary commit and push -> allowed",
          not flagged("git commit -m hi") and not flagged("git push origin feat/x"))
    check("bypass: a longer unrelated flag is not the bypass flag", not flagged(f"git commit {nv}-hooks"))
    check("bypass: quoted string handed to a non-shell command -> allowed",
          not flagged(f'python -c "print(1)" "git commit {nv}"'))

    return check.failures, check.total
