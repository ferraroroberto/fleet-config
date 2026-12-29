"""chief_ops folder-trust preflight: a Claude lane never spawns into a folder Claude Code has not trusted,
a Neon lane never into a folder Antigravity has not trusted, and the model-default fallback that decides
whose trust a dispatch with no `--model` needs.

Fake Claude and Antigravity settings live in a throwaway directory; no live launcher, no real config, no `gh`.
The real `folder_trust.check` is restored here (the shared suite stubs it for every other file).

Run: `.venv/Scripts/python.exe tests/unit/chief_ops/test_folder_trust.py`  (also invoked by tests/run_acceptance.py)
"""
from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
import tempfile
from pathlib import Path

from _suite import REAL_FOLDER_TRUST_CHECK, _h, check, co  # noqa: E402
from throwaway_dir import remove_dir  # noqa: E402

# isort: split
from chief import dispatch, folder_trust  # noqa: E402
from chief.drain import drain  # noqa: E402

folder_trust.check = REAL_FOLDER_TRUST_CHECK

_TMP = Path(tempfile.mkdtemp(prefix="chief_folder_trust_"))
_ROOT = _TMP / "fleet"
_CONFIG_DIR = _TMP / "claude-home"
_CONFIG_DIR.mkdir()
_CONFIG = _CONFIG_DIR / ".claude.json"
_TOML = _TMP / "projects.toml"
_AGY_DIR = _TMP / "agy-cli"
_AGY_DIR.mkdir()
_AGY = _AGY_DIR / "settings.json"


def _key(path: Path) -> str:
    return str(path.resolve()).replace("\\", "/")


def _repo(name: str) -> Path:
    folder = _ROOT / name
    folder.mkdir(parents=True, exist_ok=True)
    return folder


_NAMES = ("trusted-repo", "denied-repo", "fresh-repo", "keyless-repo", "child-repo", "agy-repo", "agy-fresh")
_TOML.write_text("".join(f'[{n}]\ncwd_prefix = "{_repo(n).as_posix()}"\n\n' for n in _NAMES), encoding="utf-8")
os.environ["FLEET_PROJECTS_TOML"] = str(_TOML)
os.environ["CLAUDE_CONFIG_DIR"] = str(_CONFIG_DIR)
os.environ["ANTIGRAVITY_CLI_DIR"] = str(_AGY_DIR)


def _write(projects, extra=None):
    _CONFIG.write_text(json.dumps({"projects": projects, "secret": "do-not-print", **(extra or {})}), encoding="utf-8")


_write({
    _key(_repo("trusted-repo")): {"hasTrustDialogAccepted": True, "other": "x"},
    _key(_repo("denied-repo")): {"hasTrustDialogAccepted": False},
    _key(_repo("keyless-repo")): {"allowedTools": []},
    _key(_ROOT / "child-repo" / "sub"): {"hasTrustDialogAccepted": False},
})


# ---- the pure read --------------------------------------------------------------

check(folder_trust.check("trusted-repo") == ("trusted", ""), "a folder marked trusted is trusted")
check(folder_trust.check("denied-repo")[0] == "untrusted", "a folder marked not trusted is untrusted")
check(folder_trust.check("fresh-repo")[0] == "untrusted", "a folder with no entry at all is untrusted")
check(folder_trust.check("keyless-repo") == ("unknown", "trust key missing"), "an entry without the trust key is unknown")
check(folder_trust.check("no-such-repo")[0] == "unknown", "a repo that resolves to no folder is unknown")
check(folder_trust.check("denied-repo", "luna") == ("trusted", ""), "a Codex lane is out of scope, never checked")
check(folder_trust.check("denied-repo", "grok:grok-4.5") == ("trusted", ""), "a qualified Grok id is out of scope")
check(folder_trust.check("denied-repo", "grok") == ("trusted", ""), "another agent's alias is out of scope")
check(folder_trust.check("denied-repo", "codex:x") == ("trusted", ""), "a qualified non-Claude id is out of scope")
check(folder_trust.check("denied-repo", "opus")[0] == "untrusted", "a Claude tier is checked")

_write({_key(_ROOT): {"hasTrustDialogAccepted": True}})
check(folder_trust.check("fresh-repo")[0] == "trusted", "a trusted ancestor folder covers the repo")
_write({**{_key(_repo("child-repo")): {"hasTrustDialogAccepted": False}},
        _key(_ROOT): {"hasTrustDialogAccepted": True}})
check(folder_trust.check("child-repo")[0] == "trusted", "an explicit false on the folder yields to a trusted ancestor")

for label, text in (("malformed", "{not json"), ("not an object", "[1]"), ("no project table", '{"projects": 3}')):
    _CONFIG.write_text(text, encoding="utf-8")
    state, reason = folder_trust.check("trusted-repo")
    check(state == "unknown" and reason, f"a {label} config is unknown, never trusted")
_CONFIG.unlink()
state, reason = folder_trust.check("trusted-repo")
check(state == "unknown" and "unreadable" in reason and str(_TMP) not in reason,
      "a missing config is unknown and the reason names no path")
check(folder_trust.config_file({"CLAUDE_CONFIG_DIR": "X"}, Path("H")) == Path("X") / ".claude.json",
      "CLAUDE_CONFIG_DIR picks the config file")
check(folder_trust.config_file({}, Path("H")) == Path("H") / ".claude.json", "the home folder is the default")

# ---- the Antigravity read: the folder itself must be listed in trustedWorkspaces ----------

def _write_agy(listed):
    _AGY.write_text(json.dumps({"model": "do-not-print-agy", "trustedWorkspaces": listed}), encoding="utf-8")


def _win(path: Path, *, upper: bool = False) -> str:
    text = str(path.resolve()).replace("/", "\\")
    return text.upper() if upper else text


_write_agy([_win(_repo("agy-repo")), "E:\\somewhere\\else", 7])
check(folder_trust.check("agy-repo", "neon") == ("trusted", ""), "a listed folder is trusted for a Neon lane")
check(folder_trust.check("agy-repo", "NEON") == ("trusted", ""), "the family name is matched case-insensitively")
check(folder_trust.check("agy-repo", "agy:gemini-9-neon") == ("trusted", ""), "a qualified agy id is a Neon lane too")
check(folder_trust.check("agy-fresh", "neon") == ("untrusted", ""), "a folder missing from the list is untrusted")
check(folder_trust.check("agy-fresh", "agy:gemini-9-neon")[0] == "untrusted", "a qualified agy id is checked as well")
_write_agy([_win(_repo("agy-repo"), upper=True)])
check(folder_trust.check("agy-repo", "neon")[0] == "trusted", "the folder path matches case-insensitively")
_write_agy([_win(_repo("agy-repo")).replace("\\", "/") + "/"])
check(folder_trust.check("agy-repo", "neon")[0] == "trusted", "forward slashes and a trailing separator match")
_write_agy([_win(_ROOT)])
check(folder_trust.check("agy-repo", "neon")[0] == "untrusted", "a trusted parent does not cover the repo: agy asks again below it")
_write_agy([_win(_repo("agy-repo")) + "-wt-1"])
check(folder_trust.check("agy-repo", "neon")[0] == "untrusted", "a sibling folder sharing a name prefix is not the repo")
_write_agy([])
check(folder_trust.check("agy-repo", "neon")[0] == "untrusted", "an empty list trusts nothing")
_write({})
check(folder_trust.check("agy-repo", "opus")[0] == "untrusted" and folder_trust.check("agy-repo")[0] == "untrusted",
      "a Claude lane never reads agy's list, only Claude's config")
check(folder_trust.check("no-such-repo", "neon")[0] == "unknown", "a Neon lane for a repo that resolves to no folder is unknown")
for label, text in (("malformed", "{not json"), ("not an object", "[1]"), ("without the key", '{"model": "x"}'),
                    ("with a non-list key", '{"trustedWorkspaces": "E:\\a"}')):
    _AGY.write_text(text, encoding="utf-8")
    state, reason = folder_trust.check("agy-repo", "neon")
    check(state == "unknown" and reason and str(_TMP) not in reason, f"agy settings {label} are unknown, never trusted")
_AGY.unlink()
state, reason = folder_trust.check("agy-repo", "neon")
check(state == "unknown" and "unreadable" in reason and str(_TMP) not in reason,
      "missing agy settings are unknown and the reason names no path")
check(folder_trust.agy_settings_file({"ANTIGRAVITY_CLI_DIR": "X"}, Path("H")) == Path("X") / "settings.json",
      "ANTIGRAVITY_CLI_DIR picks the settings file")
check(folder_trust.agy_settings_file({}, Path("H")) == Path("H") / ".gemini" / "antigravity-cli" / "settings.json",
      "the home folder's antigravity-cli directory is the default")

# ---- cmd_dispatch: no spawn unless trusted --------------------------------------

_WRITE_BASE = {
    _key(_repo("trusted-repo")): {"hasTrustDialogAccepted": True},
    _key(_repo("denied-repo")): {"hasTrustDialogAccepted": False},
    _key(_repo("keyless-repo")): {"allowedTools": []},
}


def _dispatch(repo, model=None, settings=None):
    """`settings`: the launcher's chief settings (an Exception is raised as the read failing)."""
    calls = []

    def fake_request(base_url, path, method="GET", body=None, timeout=10.0):
        if path == "/api/board":  # the post-start read that waits for the lane to be listed
            return {"columns": {"claude_turn": [{"session_id": "spawned-1", "alive": True, "kind": "pty"}]}}
        if path == "/api/board/chief/settings":  # the saved Board default, read before the trust check
            if isinstance(settings, Exception):
                raise settings
            return {"settings": settings or {}}
        if path == "/api/config":  # the model catalog a `neon` family resolves against
            return {"model_catalog": {"antigravity": [{"value": "gemini-9-neon", "label": "Neon 9", "available": True}]}}
        calls.append((method, path, body))
        if path == "/api/board/issues/start":
            return {"session": {"session_id": "spawned-1"}}
        raise AssertionError(f"unexpected path {path}")

    saved = (dispatch.launcher._request, dispatch._dispatch_rail_refusal,
             dispatch.launcher.fetch_running_fleet_jobs, co.chief_managed.mark)
    dispatch.launcher._request = fake_request
    dispatch._dispatch_rail_refusal = lambda args, brief=None: (None, None)
    dispatch.launcher.fetch_running_fleet_jobs = lambda base_url: ([], "")
    co.chief_managed.mark = lambda *a, **k: {}
    args = argparse.Namespace(repo=repo, number=1, mode="start", model=model, brief_file=None, yolo_confirmed=False,
                              base_url=co.DEFAULT_BASE_URL, allow_during_fleet_job=False, effort=None,
                              owner_asked=False, plan_gate=False)
    try:
        with contextlib.redirect_stdout(io.StringIO()) as out:
            rc = dispatch.cmd_dispatch(args)
    finally:
        (dispatch.launcher._request, dispatch._dispatch_rail_refusal,
         dispatch.launcher.fetch_running_fleet_jobs, co.chief_managed.mark) = saved
    return rc, out.getvalue(), calls


_write(_WRITE_BASE)
rc, out, calls = _dispatch("denied-repo")
check(rc == 1 and "REFUSED=folder not trusted repo=denied-repo" in out and not calls,
      "dispatch to an untrusted folder is refused, no start call")
rc, out, calls = _dispatch("fresh-repo")
check(rc == 1 and "REFUSED=folder not trusted repo=fresh-repo" in out and not calls,
      "dispatch to a folder Claude has no entry for is refused")
rc, out, calls = _dispatch("keyless-repo")
check(rc == 1 and "REFUSED=folder trust unknown repo=keyless-repo reason=trust key missing" in out and not calls,
      "a missing trust key refuses as unknown")
rc, out, calls = _dispatch("trusted-repo")
check(rc == 0 and "DISPATCHED session=spawned-1" in out and calls == [("POST", "/api/board/issues/start", {"repo": "trusted-repo", "number": 1, "mode": "start"})],
      "a trusted folder dispatches as before")
rc, out, calls = _dispatch("denied-repo", "grok")
check(rc == 0 and [c[:2] for c in calls] == [("POST", "/api/board/issues/start")],
      "a lane of another agent is not refused for Claude's trust")
_CONFIG.write_text("{broken", encoding="utf-8")
rc, out, calls = _dispatch("trusted-repo")
check(rc == 1 and "REFUSED=folder trust unknown repo=trusted-repo reason=config malformed" in out and not calls,
      "an unreadable config refuses as unknown, nothing spawned")
check("do-not-print" not in out, "no other config value is printed")

# A Neon lane: refused before any start call, with the fix on a TRY= line; Claude's own trust is irrelevant to it.
_write(_WRITE_BASE)
_write_agy([_win(_repo("agy-repo"))])
rc, out, calls = _dispatch("agy-fresh", "neon")
check(rc == 1 and "REFUSED=folder not trusted repo=agy-fresh" in out and folder_trust.AGY_TRY in out and not calls,
      "a Neon dispatch into an untrusted folder is refused with a TRY= line, no start call")
check(out.splitlines()[0].startswith("MODEL_DEFAULT") is False and "do-not-print-agy" not in out,
      "the refusal prints no other agy setting")
rc, out, calls = _dispatch("agy-repo", "neon")
check(rc == 0 and "DISPATCHED session=spawned-1" in out and [c[:2] for c in calls] == [("POST", "/api/board/issues/start")]
      and "REFUSED" not in out, "a Neon dispatch into a listed folder starts as before")
rc, out, calls = _dispatch("trusted-repo", "neon")
check(rc == 1 and "REFUSED=folder not trusted repo=trusted-repo" in out and not calls,
      "Claude's trust does not stand in for agy's: a Claude-trusted folder agy has not seen is refused")
_AGY.write_text("{broken", encoding="utf-8")
rc, out, calls = _dispatch("agy-repo", "neon")
check(rc == 1 and "REFUSED=folder trust unknown repo=agy-repo reason=agy settings malformed" in out
      and folder_trust.AGY_TRY in out and not calls, "unreadable agy settings refuse as unknown, nothing spawned")
rc, out, calls = _dispatch("denied-repo", "opus")
check(rc == 1 and "REFUSED=folder not trusted repo=denied-repo" in out and "TRY=" not in out and not calls,
      "a Claude refusal keeps its one-line form")

# ---- drain: the row is left out, the rows behind it still dispatch --------------

_write(_WRITE_BASE)
check(drain.row_skip({"repo": "denied-repo", "ref": "#2"}, {"plan": []}, set(), set()) == "folder-not-trusted",
      "drain leaves an untrusted row out as folder-not-trusted")
check(drain.row_skip({"repo": "keyless-repo", "ref": "#2"}, {"plan": []}, set(), set()) == "folder-trust-unknown",
      "drain reports an unreadable trust state as folder-trust-unknown")
check(drain.row_skip({"repo": "denied-repo", "ref": "#2", "model": "luna"}, {"plan": []}, set(), set())
      != "folder-not-trusted", "drain does not check a Codex row")
_write_agy([_win(_repo("agy-repo"))])
check(drain.row_skip({"repo": "agy-fresh", "ref": "#2", "model": "neon"}, {"plan": []}, set(), set()) == "folder-not-trusted",
      "drain leaves a Neon row for an untrusted folder out")
check(drain.row_skip({"repo": "agy-repo", "ref": "#2", "model": "neon"}, {"plan": []}, set(), set()) != "folder-not-trusted",
      "drain keeps a Neon row for a listed folder")
_AGY.write_text("{broken", encoding="utf-8")
check(drain.row_skip({"repo": "agy-repo", "ref": "#2", "model": "neon"}, {"plan": []}, set(), set()) == "folder-trust-unknown",
      "drain reports unreadable agy settings as folder-trust-unknown")

# ---- no --model: the launcher's saved Board default stands in, and decides whose trust applies ----

_write(_WRITE_BASE)
_write_agy([_win(_repo("trusted-repo"))])
for _saved, _sent in (("claude:opus", "opus"), ("codex:gpt-9", "codex:gpt-9"),
                      ("agy:gemini-9-neon", "agy:gemini-9-neon"), ("grok:grok-4.7", "grok:grok-4.7")):
    rc, out, calls = _dispatch("trusted-repo", settings={"board_dispatch_model": _saved})
    check(rc == 0 and calls[0][2].get("model") == _sent and f"MODEL_DEFAULT=board model={_sent}" in out,
          f"no --model posts the saved Board default {_saved!r} and names it")
rc, out, calls = _dispatch("trusted-repo", "sonnet", settings={"board_dispatch_model": "codex:gpt-9"})
check(rc == 0 and calls[0][2].get("model") == "sonnet" and "MODEL_DEFAULT" not in out,
      "--model given wins over the saved default")
for _label, _settings, _reason in (
        ("unset", {"board_dispatch_model": ""}, "board-default-unset"),
        ("absent", {}, "board-default-unset"),
        ("unknown", {"board_dispatch_model": "claude:haiku-9"}, "board-default-unknown value='claude:haiku-9'"),
        ("unqualified", {"board_dispatch_model": "opus"}, "board-default-unknown value='opus'"),
        ("not a string", {"board_dispatch_model": 7}, "board-default-unknown value='7'"),
        ("unreachable", ConnectionRefusedError("down"), "launcher-unreachable error=ConnectionRefusedError"),
        ("null", {"board_dispatch_model": None}, "board-default-unset")):
    rc, out, calls = _dispatch("trusted-repo", settings=_settings)
    check(rc == 0 and "model" not in calls[0][2] and f"MODEL_DEFAULT=launcher reason={_reason}" in out,
          f"a {_label} Board default posts no model and names why")
rc, out, calls = _dispatch("denied-repo", settings={"board_dispatch_model": "codex:gpt-9"})
check(rc == 0 and calls[0][2].get("model") == "codex:gpt-9",
      "a saved non-Claude default is not refused for Claude's trust, like --model luna")
rc, out, calls = _dispatch("denied-repo", settings={"board_dispatch_model": "agy:gemini-9-neon"})
check(rc == 1 and "REFUSED=folder not trusted repo=denied-repo" in out and folder_trust.AGY_TRY in out and not calls,
      "a saved Antigravity default is refused for a folder agy has not trusted")
rc, out, calls = _dispatch("denied-repo", settings={"board_dispatch_model": "claude:opus"})
check(rc == 1 and "REFUSED=folder not trusted repo=denied-repo" in out and not calls,
      "a saved Claude default is still refused for an untrusted folder")

remove_dir(_TMP)

_h.report_and_exit("test_folder_trust")
