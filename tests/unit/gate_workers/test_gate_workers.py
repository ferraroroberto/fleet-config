"""Tests for the worker limit that all gates on this machine share (skills/_lib/gate_workers/).

Real processes stand in for concurrent gates: each runs the gate's own worker pool or takes tokens as the pytest
plugin does, and logs when its workers ran, so the overlap is counted across gates.

Run: `.venv/Scripts/python.exe tests/unit/gate_workers/test_gate_workers.py` (also invoked by tests/run_acceptance.py)
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import types
from pathlib import Path
from typing import Dict, List
from unittest import mock

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO / "skills" / "_lib"))
sys.path.insert(0, str(REPO / "tests" / "_lib"))
import gate_workers  # noqa: E402
from check_harness import CheckHarness  # noqa: E402
from gate_workers.on_path import fleet_gate_tokens as tokens  # noqa: E402
from no_window import NO_WINDOW  # noqa: E402
from throwaway_dir import temp_dir  # noqa: E402

_h = CheckHarness()
check = _h.check

ON_PATH = Path(tokens.__file__).parent
WAIT_S = 120

# argv: <spans file> <units> <seconds each>. A gate whose pool has more workers than its share.
GATE = f"""
import json, os, sys, time
from pathlib import Path
for part in ("skills/_lib", "tests"):
    sys.path.insert(0, str(Path({str(REPO)!r}) / part))
from acceptance.run_history.parallel import Pool
from gate_workers.on_path import fleet_gate_tokens
spans, units, seconds = [], int(sys.argv[2]), float(sys.argv[3])
class Timed(Pool):
    def _run_on(self, number, name):
        started = time.time()
        time.sleep(seconds)
        spans.append([started, time.time()])
        return {{"unit": name}}
with Timed([], 6, os.environ, (), {{}}, fleet_gate_tokens.from_env(os.environ)) as pool:
    list(pool.run([f"u{{n}}" for n in range(units)]))
Path(sys.argv[1]).write_text(json.dumps(spans), encoding="utf-8")
"""


def most_at_once(spans: List[List[float]]) -> int:
    edges = sorted([(start, 1) for start, _ in spans] + [(end, -1) for _, end in spans])
    now = most = 0
    for _, step in edges:
        now += step
        most = max(most, now)
    return most


def env_line(folder: Path, limit: int, share: int) -> Dict[str, str]:
    for name in tokens.file_names(limit):
        (folder / name).touch()
    return {tokens.ENV: f"{limit};{share};{folder}"}


def run_gates(folder: Path, env: Dict[str, str], units: List[int]) -> List[List[List[float]]]:
    outs = [folder / f"spans.{n}.json" for n in range(len(units))]
    gates = [subprocess.Popen([sys.executable, "-c", GATE, str(out), str(count), "0.4"], env={**os.environ, **env},
                              creationflags=NO_WINDOW) for out, count in zip(outs, units)]
    codes = [gate.wait(WAIT_S) for gate in gates]
    check(codes == [0] * len(units), f"the stand-in gates ran to their end ({codes})")
    return [json.loads(out.read_text(encoding="utf-8")) for out in outs]


def plugin_result(env: Dict[str, str], asked: object, **option: object) -> tuple:
    """`(maxprocesses, names of the plugin variables left)` after the plugin saw `pytest -n <asked>`."""
    fake_pytest = types.ModuleType("pytest")
    fake_pytest.hookimpl = lambda **_kw: (lambda fn: fn)
    fake_pytest.Config = object
    sys.modules.pop("fleet_gate_workers", None)
    with mock.patch.dict(os.environ, env), mock.patch.dict(sys.modules, {"pytest": fake_pytest}), \
            mock.patch.object(sys, "path", [str(ON_PATH), *sys.path]):
        import fleet_gate_workers as plugin
        plugin.SETTLE_SECONDS = 0.0
        options = types.SimpleNamespace(**{"numprocesses": asked, "maxprocesses": None, "collectonly": False,
                                           "usepdb": False, **option})
        plugin.pytest_cmdline_main(types.SimpleNamespace(option=options))
        left = [os.environ.get(name) for name in (tokens.ENV, "PYTEST_PLUGINS")]
        for token in plugin._held:
            plugin._tokens.release(token)
    return options.maxprocesses, left


with temp_dir("gate_workers_") as tmp:
    env = env_line(tmp, 4, 2)
    spans = run_gates(tmp, env, [12, 12])
    both = most_at_once(spans[0] + spans[1])
    check(both == 4, f"two gates that want 6 workers each never run more than the limit together ({both} of 4)")

    alone = run_gates(tmp, env, [8])[0]
    check(most_at_once(alone) == 4, f"a gate on its own may use the whole limit ({most_at_once(alone)})")

    first, second = (tokens.from_env(dict(env)) for _ in range(2))
    held = [first.take(0) for _ in range(4)]
    check(all(held) and second.take(0) is None and second.in_use(), "a gate that comes later finds every token taken")
    short = tokens._try(tmp / "short.0")
    first.release(held.pop())
    check(first.take(0) is None, "a gate over its share takes no token while another is short of its own")
    got = second.take(0)
    check(got is not None, "the short gate gets the token that came free")
    tokens._free(short)
    second.release(got)
    held.append(first.take(0))
    check(held[-1] is not None, "with nobody short, a gate goes over its share again")
    for token in held:
        first.release(token)

    dying = subprocess.run([sys.executable, "-c", f"import sys, os; sys.path.insert(0, {str(ON_PATH)!r})\n"
                            "import fleet_gate_tokens as t\nk = t.from_env(os.environ)\n"
                            "held = [k.take(0) for _ in range(4)]\nos._exit(0 if all(held) else 1)"],
                           env={**os.environ, **env}, creationflags=NO_WINDOW, timeout=WAIT_S)
    check(dying.returncode == 0 and not first.in_use(), "a gate that dies gives its tokens back at once")

    named = {**env, "PYTEST_PLUGINS": "their_plugin,fleet_gate_workers"}
    check(plugin_result(named, 3) == (3, [None, "their_plugin"]),
          "pytest -n 3 keeps its 3 workers, and a pytest it starts is not asked to load the plugin")
    check(plugin_result(named, 9)[0] == 4 and plugin_result(named, "auto")[0] == 4, "a larger or automatic count stops at the limit")
    held = [first.take(0) for _ in range(3)]
    check(plugin_result(named, 3)[0] == 1, "pytest -n 3 runs one worker when one token is left")
    for token in held:
        first.release(token)
    check(plugin_result(named, 0)[0] is None and plugin_result(named, 3, collectonly=True)[0] is None,
          "a serial or collect-only run takes no token")
    (tmp / "token.0").unlink()
    check(plugin_result(named, 3)[0] is None, "a limit that cannot be read leaves the run as asked")

    repo, notes = tmp / "repo", []
    repo.mkdir()
    made = gate_workers.env_for(repo, 2, {}, notes.append, tmp / "made")
    limit, share, folder = made[tokens.ENV].split(";")
    check(list(made) == [tokens.ENV] and int(share) == max(1, int(limit) // 2) and Path(folder, "token.0").is_file() and not notes,
          f"a repo without xdist gets the limit alone, half of it as its share ({made})")
    (repo / ".venv" / "Lib" / "site-packages" / "xdist").mkdir(parents=True)
    made = gate_workers.env_for(repo, 2, {"PYTHONPATH": "src", "PYTEST_PLUGINS": "theirs"}, notes.append, tmp / "made")
    check(made["PYTHONPATH"] == os.pathsep.join(["src", str(ON_PATH)]) and made["PYTEST_PLUGINS"] == "theirs,fleet_gate_workers",
          "a repo with xdist also gets the plugin, after what was already set")
    (tmp / "a_file").touch()
    check(gate_workers.env_for(repo, 2, {}, notes.append, tmp / "a_file") == {} and "GATE_WORKERS=unknown" in notes[0],
          "a token folder that cannot be made is said, and the gate runs without the limit")

check([gate_workers.limit_for(cores) for cores in (1, 8, 16)] == [2, 5, 10], "the limit follows the core count")

_h.report_and_exit("test_gate_workers")
