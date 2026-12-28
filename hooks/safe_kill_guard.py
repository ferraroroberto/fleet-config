"""Block dangerous kill / push / commit-bypass / restart patterns.

Triggers on `PreToolUse` for `Bash` and `PowerShell`. Blocks:

  * Any kill selected by process name or command line, which also stops other
    lanes' processes: `Stop-Process -Name <any>`, `Get-Process <name> | Stop-Process`,
    a `Get-CimInstance Win32_Process` filter on name/command line feeding
    `Stop-Process` / `Terminate`, `taskkill /IM`, `pkill`, `killall`, `kill $(pgrep …)`.
    That includes the blanket `python(w?)` kill that would nuke the sister hubs
    (`pkill -f python`, `taskkill /IM python.exe`); one reader, in command
    position, owns them all.

  * Port-scoped kills targeting a port in `[global].never_kill_ports`
    (sister hubs like :8000 LLM hub, :8090 whisper, :8446 session-host), or the
    `webapp_port` of a project in `[global].never_kill_projects`.

  * Any kill, by pid, by tree (`taskkill /T`) or over a computed set, that would
    reach a live process of such a project or a session host, and the computed
    tree walks whose targets cannot be read first (`safe_kill/launcher_rule.py`).

  * `git push --force[-with-lease]` (or the short `-f`) to `main` or `master` —
    decided from the *refspec being pushed* (`HEAD:main`, `+refs/heads/master`,
    …), or from the checked-out branch when the push names none.

  * Git safety bypass flags: `--no-verify`, `--no-gpg-sign`,
    `-c commit.gpgsign=false`.

  * Taking the host down: `shutdown` with `/s /r /h /p /g`, `Stop-Computer`,
    `Restart-Computer`, `rundll32 powrprof.dll,…`, `psshutdown`, `wmic os call
    Win32Shutdown`/`Invoke-CimMethod … Shutdown`, and `powercfg` changes to the
    button or sleep actions — also launched through `Start-Process` or a nested
    shell. A target that is clearly another machine passes.

  * Inside a scheduled run (`FLEET_SCHEDULED_RUN=1`), a bare restart listed in
    `[global].scheduled_restart_commands` (default `tray.bat --restart`): the
    app it starts dies with the run. The same recipe run through
    `detached_restart.py` passes.

  * `tail -f /dev/null` with no `timeout` in front of it. Used as a sleep
    (`read -t 5 < <(tail -f /dev/null)`) or to hold stdin open
    (`tail -f /dev/null | prog`), it outlives its shell on Windows and the
    processes pile up. `timeout N tail -f /dev/null` ends itself and passes.

Allow-listed (passes through):
  * Kills by explicit PID: `Stop-Process -Id <n>`, `taskkill /PID <n> [/T]`, `kill <n>`,
    unless a protected process is among the targets.
  * Port-scoped kills against any other port —
    `Get-NetTCPConnection -LocalPort 8455 | ... Stop-Process` works fine.
  * `git push --force` to a feature branch (not main/master) — including one
    whose *name contains* `main`/`master`, e.g. `chore/rename-main-config-loader`.
  * A search, commit message, `echo` or `Get-Help` that only names a power
    command: the power rule reads commands in command position only.
"""

from __future__ import annotations

import os
import re
import socket
import subprocess
import sys
from pathlib import Path
from typing import Callable, Optional, Sequence

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _lib  # noqa: E402
from safe_kill import launcher_rule  # noqa: E402

# ----- commands in command position -----
# A line continuation, Bash `\` or PowerShell backtick before the newline: the
# next line's words still belong to the same command.
_LINE_CONTINUATION_RE = re.compile(r"[\\`]\r?\n")
_EVAL_SHELLS = {"eval", "iex", "invoke-expression"}
# After one of these, a nested shell's remaining words are the command it runs.
_NESTED_COMMAND_FLAGS = {"-c", "/c", "//c", "/k", "//k", "-command", "-commandwithargs"}
# Two levels covers `powershell -Command "cmd /c '…'"`, and stops a crafted
# command from recursing without end.
_NESTED_DEPTH = 2
# Wrappers that run the command after them, beyond `_lib.COMMAND_PREFIX_WORDS`.
_WRAPPER_WORDS = {"timeout"}
# A wrapper's own value argument (`timeout 60 …`, `nice -n 10 …`): never a command.
_DURATION_RE = re.compile(r"\d+(?:\.\d+)?[smhd]?")
# `$out = git …`: PowerShell runs the command on the right. Only a bare word or `&`
# is one; a quoted string or variable after `=` is a value and stays data.
_PS_ASSIGN_RE = re.compile(r"((?:^|[;&|({\n])[ \t]*)\$[A-Za-z_][\w:]*[ \t]*\+?=[ \t]*(?=[A-Za-z&])")
# A redirection (fd, operator, target) is no argument of its command, and the `&`
# in `2>&1` or `&>` separates nothing. Quoted runs, escaped characters and `<<<`
# match first and are kept: a here-string's word can be a command line.
_REDIRECTION_RE = re.compile(
    r"""(?P<keep>\\.|"(?:\\.|[^"\\])*"|'[^']*'|<<<)"""
    r"""|(?:(?<![^\s;&|(){}])(?:\d+|\*)|(?<!&)&(?=>))?"""
    r"""(?:>>|>\||>&|<&|<<-?|<>|>|<)"""
    r"""[ \t]*(?:"(?:\\.|[^"\\])*"|'[^']*'|[^\s;&|(){}<>"'])*"""
)


def command_stem(word: str) -> str:
    """The lowercased program name a command word runs: `C:/Windows/System32/shutdown.exe` → `shutdown`."""
    name = re.split(r"[\\/]", word)[-1].lower()
    return name[:-4] if name.endswith(".exe") else name


def _unquote_word(token: str) -> str:
    token = token.strip("`")
    return _lib._QUOTED_RUN_RE.sub(lambda m: m.group(1) if m.group(1) is not None else m.group(2), token)


# Statement boundaries; `|`, parentheses and braces only split commands, so a
# pipeline and its script blocks stay one statement.
_STATEMENT_SEPARATORS = {"&&", "||", ";", "&", "\n"}


def _scan_commands(cmd: str, _depth: int = 0) -> tuple[list[list[str]], list[list[list[str]]]]:
    """Every command `cmd` runs as `(commands, statements)`: the commands in reading
    order (each its unquoted words, command word first) and the same commands
    grouped by statement.

    The same reading as `_lib.runs_git_commit`, on its tokenizer: heredoc and here-string bodies are
    data, redirections are dropped, a quoted string is one word, and leading
    `VAR=value` / `$var =` assignments and `_lib.COMMAND_PREFIX_WORDS` or `timeout` (with their options
    and durations) are skipped so the command after them leads. Braces split
    commands too, so a PowerShell script block's first word is in command
    position. A nested shell's command line (`bash -c "…"`, `cmd //c …`,
    `iex '…'`) is read as well, as statements of its own.
    """
    text = _LINE_CONTINUATION_RE.sub(" ", _lib._PS_HERE_STRING_RE.sub("''", _lib.strip_heredoc_bodies(cmd)))
    text = _PS_ASSIGN_RE.sub(r"\1", text)
    text = _REDIRECTION_RE.sub(lambda m: m.group("keep") or " ", text)
    found: list[list[str]] = []
    statements: list[list[list[str]]] = []
    current: list[list[str]] = []
    raw: list[str] = []
    after_prefix = False
    for token in [*_lib._COMMIT_TOKEN_RE.findall(text), "\n"]:
        if token in _lib._COMMIT_SEPARATORS:
            if raw:
                words = [_unquote_word(t) for t in raw]
                found.append(words)
                current.append(words)
                if _depth < _NESTED_DEPTH:
                    for line in _nested_command_lines(raw, words):
                        nested_found, nested_statements = _scan_commands(line, _depth + 1)
                        found.extend(nested_found)
                        statements.extend(nested_statements)
            raw, after_prefix = [], False
            if token in _STATEMENT_SEPARATORS and current:
                statements.append(current)
                current = []
            continue
        if not raw:
            if _lib._COMMIT_ENV_ASSIGN_RE.match(token):
                continue
            if token.lower() in _lib.COMMAND_PREFIX_WORDS | _WRAPPER_WORDS:
                after_prefix = True
                continue
            if after_prefix and (token.startswith("-") or _DURATION_RE.fullmatch(token)):
                continue
        raw.append(token)
    return found, statements


def command_invocations(cmd: str) -> list[list[str]]:
    """Every command `cmd` runs, each as its unquoted words, command word first."""
    return _scan_commands(cmd)[0]


def command_statements(cmd: str) -> list[list[list[str]]]:
    """The commands `cmd` runs, grouped by statement."""
    return _scan_commands(cmd)[1]


def _nested_command_lines(raw: list[str], words: list[str]) -> list[str]:
    """The command lines a nested shell invocation runs: its quoted arguments,
    and everything after its command flag (`cmd //c shutdown …` is unquoted)."""
    stem = command_stem(words[0])
    if stem not in _lib.NESTED_SHELLS:
        return []
    lines = [word for token, word in zip(raw[1:], words[1:]) if token[:1] in "\"'"]
    rest: list[str] = []
    if stem in _EVAL_SHELLS:
        rest = raw[1:]
    else:
        for i, word in enumerate(words[1:], start=1):
            if word.lower() in _NESTED_COMMAND_FLAGS:
                rest = raw[i + 1:]
                break
    # One quoted word is already in `lines`; joined, it would read as one word.
    if rest and not (len(rest) == 1 and rest[0][:1] in "\"'"):
        lines.append(" ".join(rest))
    return lines


# ----- git safety bypasses -----
# Flagged only as arguments of a real `git` invocation at command position, so a
# read-only search that merely *mentions* a flag is not refused.
GIT_BYPASS_FLAGS = ("--no-verify", "--no-gpg-sign")
GIT_BYPASS_CONFIG = "commit.gpgsign=false"

# ----- git force-push to main/master -----
# The predicate is the *ref actually being pushed*, never a `main`/`master` word
# anywhere on the line. The old lookahead — `(?=[^\n;|&]*\b(?:main|master)\b)` —
# was a word-boundary search over the whole command, so it refused
# `git push --force origin chore/rename-main-config-loader`: a legitimate
# feature-branch force-push this module's own docstring promises to allow.
# A fleet-wide guard that blocks valid work is the expensive
# kind of wrong — an earlier over-broad force-push pattern was reverted within the hour for exactly that.
# Git's global options may sit between `git` and the subcommand
# (`git -C <dir> push …`), so a push is found by walking those
# options token by token (`_lib.GIT_GLOBAL_OPTS_WITH_VALUE`), not by a
# `git\s+push` adjacency regex. Only a `git` in command position counts, read by
# the same scanner as the bypass, kill and power rules.
# `--force`, `--force-with-lease[=ref]`, and short-flag clusters carrying `f`
# (`-f`, `-fu`, `-uf`). Anchored to a token start so `--foo` can't match.
FORCE_FLAG_RE = re.compile(
    r"(?:^|\s)(?:--force(?:-with-lease)?(?:=\S*)?|-[a-z]*f[a-z]*)(?=\s|$)",
    re.IGNORECASE,
)
PROTECTED_BRANCHES = {"main", "master"}

def _git_bypass_in_words(words: list[str]) -> Optional[str]:
    """The bypass flag among the arguments of the git invocation `words`, if any."""
    parsed = _lib.git_globals(words, 1)
    if any(value.lower() == GIT_BYPASS_CONFIG for value in parsed.config):
        return "-c " + GIT_BYPASS_CONFIG
    for j in range(parsed.subcommand + 1, len(words)):
        low = words[j].lower()
        if low in GIT_BYPASS_FLAGS:
            return low
        if low == "-c" and j + 1 < len(words) and words[j + 1].lower() == GIT_BYPASS_CONFIG:
            return "-c " + GIT_BYPASS_CONFIG
    return None


def git_bypass_flag(cmd: str) -> Optional[str]:
    """The git safety-bypass flag `cmd` passes to a real `git` invocation, or ``None``."""
    for words in command_invocations(cmd):
        if _lib.GIT_TOKEN_RE.search(words[0]) and (hit := _git_bypass_in_words(words)):
            return hit
    return None


# ----- keep-alives nothing ends -----
# `tail -f /dev/null` never writes, so no broken pipe or shell exit reaches it on
# Windows. Only `timeout` in front of it gives it an end, and the command scan
# drops wrapper words, so the bounded form is blanked out before scanning.
# A duration as a number, `$T`, `$(…)` or `$((…))`.
_TIMEOUT_DURATION = r"""\d+(?:\.\d+)?[smhd]?|"?\$(?:\(\([^\n]*?\)\)|\([^()\n]*\)|\{?\w+\}?)"?"""
_BOUNDED_TAIL_RE = re.compile(
    r"""\btimeout(?:\.exe)?(?:\s+(?:-s\s+\w+|-[^\s;&|()]+|""" + _TIMEOUT_DURATION + r"""))+"""
    r"""\s+(?:[^\s;&|()"']*/)?tail(?:\.exe)?\b"""
)
_FOLLOW_FLAG_RE = re.compile(r"--follow(?:=\S*)?|-[A-Za-z0-9]*[fF][A-Za-z0-9]*")
_KEEPALIVE_REFUSAL = (
    "Blocked: `tail -f /dev/null` with no `timeout` in front of it. On Windows it outlives "
    "the shell and stays running: `read -t N < <(tail -f /dev/null)` leaves one per pass. "
    "To wait N seconds run `timeout N tail -f /dev/null`; to hold a program's stdin open, "
    "`timeout N tail -f /dev/null | prog`; for a long wait, run the job in the background "
    "and use your harness's wait tool."
)


def unbounded_keepalive(cmd: str) -> bool:
    """True when `cmd` runs `tail -f /dev/null` with no `timeout` bounding it."""
    if "/dev/null" not in cmd:
        return False
    return any(
        command_stem(words[0]) == "tail"
        and "/dev/null" in words[1:]
        and any(_FOLLOW_FLAG_RE.fullmatch(w) for w in words[1:])
        for words in command_invocations(_BOUNDED_TAIL_RE.sub("bounded-tail", cmd))
    )


def destination_branch(refspec: str) -> str:
    """The branch a refspec writes to: `HEAD:main` → `main`, `+refs/heads/main`
    → `main`, `feature/x` → `feature/x`. The destination is the part after the
    last `:` (a refspec is `<src>:<dst>`), minus the force-`+` and the
    `refs/heads/` prefix."""
    dest = refspec.rsplit(":", 1)[-1].lstrip("+")
    prefix = "refs/heads/"
    return dest[len(prefix):] if dest.startswith(prefix) else dest


def _push_args(words: list[str]) -> Optional[tuple[list[str], Optional[str]]]:
    """For a `git [global options] push …` invocation: the words after `push` and
    the directory its global options name (``None`` when absent; several `-C`s
    compose, as in git). ``None`` when `words` isn't a push."""
    if not _lib.GIT_TOKEN_RE.search(words[0]):
        return None
    parsed = _lib.git_globals(words, 1)
    i = parsed.subcommand
    if i < len(words) and words[i].lower() == "push":
        return words[i + 1:], parsed.workdir or None
    return None


def _parse_forced_push(cmd: str) -> Optional[tuple[list[str], Optional[str]]]:
    """`(refspecs, -C dir)` of a forced `git push`, or ``None`` when `cmd` isn't one.

    An **empty refspec list** means the push named no refspec (`git push --force`,
    `git push -f origin`), so the destination is whatever branch is checked
    out — the caller resolves that separately rather than guessing.

    With no force flag, a refspec with a leading `+` is still forced, for that
    refspec alone (`git push origin +HEAD:main`), so only those refspecs are
    returned. Git's global options before `push` (`-C <dir>`, `-c k=v`,
    `--git-dir`, `--work-tree`) don't hide it.
    """
    for words in command_invocations(cmd):
        parsed = _push_args(words)
        if parsed is None:
            continue
        args, git_dir = parsed
        # First positional after `push` is the remote; the rest are refspecs.
        positional = [t for t in args if not t.startswith("-")]
        if FORCE_FLAG_RE.search(" ".join(args)):
            return positional[1:], git_dir
        plus = [r for r in positional[1:] if r.startswith("+")]
        if plus:
            return plus, git_dir
    return None


def _current_branch(cwd_path: Path) -> str:
    """The checked-out branch of `cwd_path`, or `""` when it can't be resolved.

    Only consulted for a forced push that names no refspec. Unresolvable is
    reported as unresolvable (empty string) — the caller then allows, the same
    fail-open every guard in this directory takes when it cannot establish a
    fact, rather than blocking on a guess.

    `symbolic-ref --short HEAD`, not `rev-parse --abbrev-ref HEAD`: it answers
    on an unborn branch (a fresh `git init` before the first commit, where
    rev-parse errors), and it reports *no branch* rather than the literal
    string `HEAD` when the tree is detached.
    """
    try:
        res = _lib.run_git(["-C", str(cwd_path), "symbolic-ref", "--short", "HEAD"], timeout=5)
    except (OSError, subprocess.SubprocessError):
        return ""
    return (res.stdout or "").strip() if res.returncode == 0 else ""


def forced_push_hits_protected(cmd: str, cwd_path: Path) -> bool:
    """True when `cmd` force-pushes to `main`/`master`."""
    parsed = _parse_forced_push(cmd)
    if parsed is None:
        return False
    refspecs, git_dir = parsed
    # A refspec-less push runs in the repo `-C` names, relative to the payload cwd.
    repo = cwd_path / _lib.msys_to_drive(git_dir) if git_dir else cwd_path
    targets = [destination_branch(r) for r in refspecs] or [_current_branch(repo)]
    return any(t.lower() in PROTECTED_BRANCHES for t in targets if t)


# ----- port-scoped kills (used to match `LocalPort N`) -----
LOCALPORT_RE = re.compile(r"-LocalPort\s+(\d+)", re.IGNORECASE)
NETSTAT_PORT_RE = re.compile(r":(\d{2,5})\b")

# Statement separators only — never `|`, which chains a single logical
# PowerShell pipeline (`Get-NetTCPConnection -LocalPort N | ... | Stop-Process`
# is one command whose `-LocalPort` clause and `Stop-Process` clause
# legitimately live in different pipe segments; heuristic 1 relies on that).
STATEMENT_SPLIT_RE = re.compile(r"[\n;]+|&&|\|\|")


def _scan_port_kills(cmd: str) -> list[int]:
    """Return the list of ports a port-scoped kill is targeting (heuristic)."""
    ports: list[int] = []

    # Heuristic 1: PowerShell `-LocalPort N` clauses anywhere a kill is present.
    if re.search(r"\bStop-Process\b", cmd, re.IGNORECASE) or re.search(r"\bkill\b", cmd, re.IGNORECASE):
        ports.extend(int(p) for p in LOCALPORT_RE.findall(cmd))

    # Heuristic 2: a netstat-y `:PORT` reference in the SAME statement as the
    # kill — not just anywhere on the line. Whole-command matching let a
    # PID-scoped kill that merely *mentions* a protected port in a later
    # clause ("Stop-Process -Id 1234 -Force; curl http://127.0.0.1:8446/")
    # get refused as though it targeted that port.
    for segment in STATEMENT_SPLIT_RE.split(cmd):
        if re.search(r"\bStop-Process\b", segment, re.IGNORECASE):
            ports.extend(int(p) for p in NETSTAT_PORT_RE.findall(segment))

    return ports


# ----- kills selected by process name or command line -----
# A lane that stops "its" throwaway server by name or command-line match also
# stops every other process that matches, other lanes' servers included. Only a
# kill by an explicit PID (or the project's own port, which resolves to PIDs) is
# safe. Read per statement in command position, so an `echo` or a search that
# merely names one of these is not refused; a selection made in an earlier
# statement (`$p = Get-Process x; $p | Stop-Process`) is not tracked.
PS_KILL_CMDLETS = {"stop-process", "spps", "kill"}
NAME_SELECTORS = {"get-process", "gps", "ps", "pgrep", "pidof"}
CIM_PROCESS_QUERIES = {"get-ciminstance", "gcim", "get-wmiobject", "gwmi"}
CIM_PROCESS_FILTER_RE = re.compile(r"\b(?:commandline|executablepath|name)\b")
_TASKKILL_IMAGE_FILTERS = ("imagename", "windowtitle")


def _long_param(arg: str, name: str, minimum: int) -> bool:
    """True when `arg` spells PowerShell parameter `name`, abbreviated to at least `minimum` letters."""
    spelled = arg.partition(":")[0].lower()
    return spelled.startswith("-") and len(spelled) - 1 >= minimum and name.startswith(spelled[1:])


def _selects_by_pid(stem: str, args: list[str]) -> bool:
    spelled = {a.partition(":")[0].lower() for a in args}
    return "-id" in spelled or (stem == "ps" and "-p" in spelled)


def _is_kill_sink(words: list[str]) -> bool:
    stem = command_stem(words[0])
    low = [w.lower() for w in words[1:]]
    if stem in PS_KILL_CMDLETS or stem == "remove-ciminstance":
        return True
    if stem in CIM_CMDLETS:
        return "terminate" in low
    return stem.endswith((".kill", ".terminate"))


def _taskkill_by_name(args: list[str]) -> bool:
    low = [a.lower() for a in args]
    for i, arg in enumerate(low):
        flag = _flag(arg)
        if flag == "im":
            return True
        if flag == "fi" and i + 1 < len(low) and low[i + 1].startswith(_TASKKILL_IMAGE_FILTERS):
            return True
    return False


def _statement_named_kill(statement: list[list[str]]) -> Optional[str]:
    """What the statement kills by name or command line, or None when it kills by PID or not at all."""
    sink = False
    selector: Optional[str] = None
    flat = " ".join(w.lower() for words in statement for w in words)
    for words in statement:
        stem = command_stem(words[0])
        args = words[1:]
        if stem in {"pkill", "killall"}:
            return stem
        if stem == "taskkill" and _taskkill_by_name(args):
            return "taskkill /IM"
        if stem in {"stop-process", "spps"} and any(_long_param(a, "name", 1) for a in args):
            return "Stop-Process -Name"
        if stem == "kill" and any(_long_param(a, "name", 2) for a in args):
            return "kill -Name"
        sink = sink or _is_kill_sink(words)
        if stem in NAME_SELECTORS and (stem in {"pgrep", "pidof"} or not _selects_by_pid(stem, args)):
            selector = selector or stem
        elif stem in CIM_PROCESS_QUERIES and "win32_process" in flat and CIM_PROCESS_FILTER_RE.search(flat):
            selector = selector or "a Win32_Process query on name or command line"
    if sink and selector:
        return "a kill fed by " + selector
    return None


def named_kill(cmd: str) -> Optional[str]:
    """The first kill in `cmd` that is selected by process name or command line, or None."""
    for statement in command_statements(cmd):
        hit = _statement_named_kill(statement)
        if hit:
            return hit
    return None


# ----- kills that would reach app-launcher or a session host -----
def _is_id_param(name: str) -> bool:
    return bool(name) and "id".startswith(name)


def _taskkill_pids(args: list[str]) -> list[str]:
    return [args[i + 1] for i, arg in enumerate(args[:-1]) if _flag(arg) == "pid"]


def _git_bash_kill(stem: str, args: list[str], bash: bool) -> bool:
    """Git Bash's own `kill` takes MSYS pids, a numbering of its own, unless `-W` is given."""
    return bash and stem == "kill" and not any(re.fullmatch(r"-[a-z]*W", a) for a in args)


def kill_targets(cmd: str, bash: bool) -> tuple[launcher_rule.Targets, bool]:
    """`(targets, loose)`: the pids the kills in `cmd` name, and whether some kill
    names none itself (`$_`, a variable, a piped object)."""
    targets = launcher_rule.Targets(set(), set(), set())
    loose = False
    for words in command_invocations(cmd):
        stem, args = command_stem(words[0]), words[1:]
        if stem == "taskkill":
            named, chosen = _taskkill_pids(args), targets.pids
            if any(_flag(a) == "t" for a in args):
                chosen = targets.roots
        elif stem in PS_KILL_CMDLETS and not _git_bash_kill(stem, args, bash):
            named, chosen = _param_values(args, _is_id_param), targets.pids
            named += [v for a in args if not a.startswith("-") for v in a.split(",")]
        elif _is_kill_sink(words) and stem != "kill":
            named, chosen = [], targets.pids
        else:
            continue
        literal = {int(v) for v in named if v.strip().isdigit()}
        chosen |= literal
        if not literal:
            loose = True
            if chosen is targets.roots:
                chosen |= launcher_rule.numbers(command_invocations(cmd))
    if loose:
        flat = " ".join(w for words in command_invocations(cmd) for w in words)
        targets.parents.update(launcher_rule.parent_literals(flat))
    return targets, loose


# ----- host power: off, restart, sleep, hibernate -----
# Unattended agent lanes run on this host; one that takes it down stops every
# other lane until someone is back at the machine. Each command is read in
# command position (`command_invocations`), so a search, a commit message
# or `Get-Help Stop-Computer` that only names one of these is not refused.
SHUTDOWN_ACTION_FLAGS = {"s", "r", "h", "p", "g", "sg"}
POWER_CMDLETS = {"stop-computer", "restart-computer"}
PSSHUTDOWN = {"psshutdown", "psshutdown64"}
WMI_POWER_METHODS = {"shutdown", "reboot", "win32shutdown", "win32shutdowntracker"}
CIM_CMDLETS = {"invoke-cimmethod", "invoke-wmimethod"}
# `powercfg /setacvalueindex <scheme> <subgroup> …`: the button and sleep
# subgroups, by alias and by GUID.
POWERCFG_SLEEP_SUBGROUPS = {
    "sub_buttons", "4f971e89-eebd-4455-a8de-9e59040e7347",
    "sub_sleep", "238c9fa8-0aad-41ed-83f4-97be242c8f20",
}
POWER_PROGRAMS = {"shutdown", "rundll32", "wmic", "powercfg"} | POWER_CMDLETS | PSSHUTDOWN | CIM_CMDLETS
LAUNCHERS = {"start-process", "saps", "start"}
# `Start-Process` parameter names, dropped before its target's own arguments
# are read, so `-ArgumentList` is not taken for a `shutdown` flag.
LAUNCHER_PARAMS = {
    "-filepath", "-argumentlist", "-args", "-wait", "-nonewwindow", "-passthru",
    "-windowstyle", "-verb", "-workingdirectory", "-credential", "-loaduserprofile",
}
_FLAG_RE = re.compile(r"(?:/{1,2}|-)([a-z]+)")


def _flag(word: str) -> Optional[str]:
    """`/s`, `//s` (Git Bash) or `-s` → `s`; anything else → None."""
    match = _FLAG_RE.fullmatch(word.lower())
    return match.group(1) if match else None


def _is_remote(target: str) -> bool:
    """True only for a literal machine name that is not this host. A variable
    or expression (`$env:COMPUTERNAME`, `$_`) is not clearly remote."""
    name = target.strip().strip("\\/").lower()
    if not name or name[0] in "$(@":
        return False
    own = {socket.gethostname().lower(), os.environ.get("COMPUTERNAME", "").lower()} - {""}
    return name not in ({".", "localhost", "127.0.0.1", "::1"} | own) and name.split(".")[0] not in own


def _all_remote(targets: list[str]) -> bool:
    return bool(targets) and all(_is_remote(t) for t in targets)


def _param_values(args: list[str], spells: Callable[[str], bool]) -> list[str]:
    """Comma-split values of the PowerShell parameter whose name `spells(name)`
    accepts, written `-Name value` or `-Name:value`."""
    values: list[str] = []
    for i, arg in enumerate(args):
        name, sep, inline = arg.partition(":")
        if not name.startswith("-") or not spells(name[1:].lower()):
            continue
        value = inline if sep else (args[i + 1] if i + 1 < len(args) else "")
        values.extend(v for v in value.split(",") if v.strip())
    return values


def _is_computername(name: str) -> bool:
    return name == "cn" or (len(name) >= 4 and "computername".startswith(name))


def _is_methodname(name: str) -> bool:
    return name in {"name", "mn"} or (len(name) >= 2 and "methodname".startswith(name))


def _powercfg_changes_sleep(args: list[str]) -> bool:
    low = [a.lower() for a in args]
    verb = next((f for f in map(_flag, low) if f), None)
    if verb in {"setacvalueindex", "setdcvalueindex"}:
        return any(a in POWERCFG_SLEEP_SUBGROUPS for a in low)
    if verb in {"change", "x"}:
        return any(a.lstrip("-/").startswith(("standby-timeout", "hibernate-timeout")) for a in low)
    return verb in {"hibernate", "h"}


def _power_hit(words: list[str]) -> Optional[str]:
    """The power command `words` runs against this host, or None."""
    stem = command_stem(words[0])
    args = words[1:]
    low = [a.lower() for a in args]
    flags = [_flag(a) for a in low]
    if stem == "shutdown":
        target = [low[i + 1] for i, f in enumerate(flags[:-1]) if f == "m"]
        hit = SHUTDOWN_ACTION_FLAGS.intersection(flags) and not _all_remote(target)
    elif stem in POWER_CMDLETS:
        hit = not _all_remote(_param_values(args, _is_computername))
    elif stem == "rundll32":
        hit = any("powrprof" in a for a in low)
    elif stem in PSSHUTDOWN:
        hit = "a" not in flags and not _all_remote([a for a in args if a.startswith("\\\\")])
    elif stem == "wmic":
        nodes = [a.split(":", 1)[1] for a in low if a.startswith(("/node:", "-node:"))]
        on_os = "os" in low or any("win32_operatingsystem" in a for a in low)
        hit = on_os and WMI_POWER_METHODS.intersection(low) and not _all_remote(nodes)
    elif stem in CIM_CMDLETS:
        methods = {m.lower() for m in _param_values(args, _is_methodname)}
        hit = WMI_POWER_METHODS & methods and not _all_remote(_param_values(args, _is_computername))
    elif stem == "powercfg":
        hit = _powercfg_changes_sleep(args)
    else:
        hit = False
    return words[0] if hit else None


def _launched_pieces(words: list[str]) -> list[str]:
    """What a `Start-Process`/`start` invocation hands to its target, target first.
    `-ArgumentList '/s','/t','0'` arrives as one word, so it is split here."""
    return [p for w in words[1:] for p in re.split(r"[\s,]+", w) if p and p.lower() not in LAUNCHER_PARAMS]


def _launched_power_hit(words: list[str]) -> Optional[str]:
    """The power command a `Start-Process`/`start` invocation launches, or None."""
    pieces = _launched_pieces(words)
    for i, piece in enumerate(pieces):
        if command_stem(piece) in POWER_PROGRAMS:
            return _power_hit(pieces[i:])
    return None


def host_power_command(cmd: str) -> Optional[str]:
    """The command in `cmd` that would power off, restart, sleep or hibernate
    this host, or None."""
    for words in command_invocations(cmd):
        if command_stem(words[0]) in LAUNCHERS:
            hit = _launched_power_hit(words)
        else:
            hit = _power_hit(words)
        if hit:
            return hit
    return None


# ----- bare restarts inside a scheduled run -----
# The scheduled runner owns every descendant in a kill-on-close job, so an app
# restarted plainly dies with the run. `detached_restart.py` starts the recipe
# outside that job. Which commands count as a restart is `projects.toml`
# `[global].scheduled_restart_commands`.
DETACHED_RESTART_HELPER = "detached_restart.py"
# Verbs that run the script named after them: `Start-Process`/`start`, cmd's
# `call` and PowerShell's dot-source.
SCRIPT_VERBS = LAUNCHERS | {"call", "."}


def bare_restart(cmd: str, patterns: Sequence[str]) -> Optional[str]:
    """The first of `patterns` (``"<script> <arg> …"``) that `cmd` runs directly,
    or None. A recipe handed to the detached helper is only an argument of the
    helper's interpreter, so it is not in command position and never matches."""
    for words in command_invocations(cmd):
        launched = command_stem(words[0]) in SCRIPT_VERBS
        pieces = _launched_pieces(words) if launched else words
        if launched and any(command_stem(p) == DETACHED_RESTART_HELPER for p in pieces):
            continue
        for start in range(len(pieces) if launched else 1):
            program = command_stem(pieces[start])
            args = {p.lower() for p in pieces[start + 1:]}
            for pattern in patterns:
                wanted = pattern.lower().split()
                if wanted and program == command_stem(wanted[0]) and args.issuperset(wanted[1:]):
                    return pattern
    return None


def _scheduled_restart_refusal(pattern: str) -> str:
    """The refusal, with the detached form of the refused recipe spelled out."""
    script, _, args = pattern.partition(" ")
    helper = Path(__file__).resolve().parents[1] / "skills" / "_lib" / "scheduled" / DETACHED_RESTART_HELPER
    recipe = f"""{_lib.WINDOWS_POWERSHELL} -NoProfile -Command "& './{script}' {args}\""""
    return (
        "Blocked: bare `" + pattern + "` inside a scheduled run (FLEET_SCHEDULED_RUN=1). The app it "
        "starts belongs to the run's job and dies when the run ends. Use the detached restart path: "
        f"{Path(sys.executable).as_posix()} {helper.as_posix()} --cwd <repo> -- {recipe}"
    )


def _protected_port_refusal(targeted: list[int]) -> Optional[str]:
    """Why a kill on the `targeted` ports is refused, or None."""
    reg = _lib.load_registry()
    apps = {p.webapp_port: p.name for p in reg.projects if p.name in reg.globals.never_kill_projects}
    for port in targeted:
        if port in apps:
            return (f"Blocked: kill targets :{port}, the live {apps[port]} web app, which runs the agent lanes. "
                    "To restart it, use its `tray.bat --restart`; for a test server, stop the pid you started.")
    hits = sorted(set(targeted) & set(reg.globals.never_kill_ports))
    if not hits:
        return None
    return ("Blocked: kill targets a protected port " + ", ".join(str(p) for p in hits)
            + " (sister hub — listed in projects.toml [global].never_kill_ports). "
            "Killing it would break unrelated apps.")


def main() -> None:
    payload = _lib.read_stdin_json()
    if _lib.tool_name(payload) not in {"Bash", "PowerShell"}:
        _lib.allow()

    cmd = _lib.command_string(payload)
    if not cmd:
        _lib.allow()

    # A harness with a single, shell-agnostic terminal tool (e.g. Grok or Codex) is
    # marked ambiguous: the command is read in command position either way, and
    # the port-scoped patterns below apply for both shells. A missed kill costs far
    # more than an over-eager block.
    tn = _lib.tool_name(payload)
    ambiguous = _lib.shell_is_ambiguous(payload)
    shell_note = " Shell unknown; checked PowerShell and Bash safety rules." if ambiguous else ""
    if ambiguous:
        _lib.logger.info("safe_kill_guard: shell unknown; applying both shell rule sets")

    # 1) Any kill selected by process name or command line, `python`/`pythonw` included
    by_name = named_kill(cmd)
    if by_name:
        _lib.block(
            "Blocked: kill selected by process name or command line (" + by_name + "). "
            "It also stops every other process that matches, other lanes' servers included "
            "(a blanket python kill takes out the sister hubs: local-llm-hub :8000, whisper :8090, "
            "session-host :8446). "
            "Record the PID of each throwaway process you start and stop only those: "
            "`Stop-Process -Id <pid>` / `taskkill /PID <pid>` / `kill <pid>`; "
            "for your own port, `Get-NetTCPConnection -LocalPort <PORT> | "
            "ForEach-Object { Stop-Process -Id $_.OwningProcess }`." + shell_note
        )

    # 2) Git bypass flags
    bypass = git_bypass_flag(cmd)
    if bypass:
        _lib.block(
            "Blocked: git safety bypass flag detected (matched: " + bypass + "). "
            "The user has not authorized `--no-verify` / `--no-gpg-sign`. "
            "Fix the underlying hook/signing problem instead of skipping it."
        )

    # 3) A keep-alive that would outlive the shell
    if unbounded_keepalive(cmd):
        _lib.block(_KEEPALIVE_REFUSAL)

    # 4) Force push to main/master
    if forced_push_hits_protected(cmd, _lib.cwd(payload)):
        _lib.block(
            "Blocked: `git push --force` targeting main/master. "
            "Force-pushing to a protected branch is destructive. "
            "If you really mean to do this, ask the user first."
        )

    # 5) Port-scoped kills against protected ports - PowerShell-only patterns
    targeted = _scan_port_kills(cmd) if (tn == "PowerShell" or ambiguous) else []
    port_refusal = _protected_port_refusal(targeted) if targeted else None
    if port_refusal:
        _lib.block(port_refusal + shell_note)

    # 6) A kill that would reach app-launcher or a session host
    targets, loose = kill_targets(cmd, bash=tn == "Bash" and not ambiguous)
    refusal, unconfirmed = launcher_rule.check(
        cmd, command_invocations(cmd), targets, loose, command_stem, _lib.load_registry)
    if refusal:
        _lib.block(refusal + shell_note)

    # 7) Powering off, restarting, sleeping or hibernating this host
    power = host_power_command(cmd)
    if power:
        _lib.block(
            "Blocked: `" + power + "` would power off, restart, sleep or hibernate this host. "
            "Unattended agent lanes run here, so an agent never takes the host down; "
            "ask the user to run it themselves. Naming the command in a search, "
            "message or `Get-Help` is fine; only running it is refused."
        )

    # 8) A restart that would die with the scheduled run issuing it
    if _lib.is_scheduled_run():
        restart = bare_restart(cmd, _lib.load_registry().globals.scheduled_restart_commands)
        if restart:
            _lib.block(_scheduled_restart_refusal(restart))

    if unconfirmed:
        _lib.warn(unconfirmed)
    _lib.allow()


if __name__ == "__main__":
    main()
