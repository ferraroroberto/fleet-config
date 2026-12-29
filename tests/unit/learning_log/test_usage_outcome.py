"""learning-log's private "Shipped and used" report: verdicts from seeded usage logs, which ids
count as new, the owner-only count, and no usage fact on stdout or in the public inputs.
`gh` and the Telegram send are fakes; every file is in a temp folder.

Run from the repo root: `.venv/Scripts/python.exe tests/unit/learning_log/test_usage_outcome.py`  (also invoked by tests/run_acceptance.py)
"""

from __future__ import annotations

import contextlib
import datetime as dt
import io
import json
import sqlite3
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent.parent.parent
sys.path.insert(0, str(REPO / ".claude" / "skills" / "learning-log"))
import gather  # noqa: E402
import usage_outcome as uo  # noqa: E402

sys.path.insert(0, str(REPO / "tests" / "_lib"))
from check_harness import CheckHarness  # noqa: E402

_h = CheckHarness()
check = _h.check

NOW = dt.datetime(2026, 5, 10, 12, 0, tzinfo=dt.timezone.utc)
MERGED = "2026-05-07T12:00:00Z"
BEFORE, AFTER = "2026-05-06T09:00:00Z", "2026-05-08T09:00:00Z"
UI_FILE = "app/webapp/static/page.js"
APP_TOML = '[vendored]\nusage_log = { src = "src/usage_log.py", sha = "x", dest = "src/usage_log.py" }\n'


def seed_log(root: Path, slug: str, rows: list, origins: dict | None = None,
             device: tuple = ("phone", "ios")) -> None:
    """A usage.sqlite3 with `(ts, kind, view_id, control_id)` rows from one `(device_class, os_class)`;
    `origins` maps row id -> who."""
    folder = root / slug
    folder.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(folder / "usage.sqlite3")
    with conn:
        conn.execute("CREATE TABLE events (id INTEGER PRIMARY KEY, ts TEXT, session_id TEXT, kind TEXT,"
                     " view_id TEXT, control_id TEXT, device_class TEXT, os_class TEXT)")
        conn.executemany("INSERT INTO events (ts, session_id, kind, view_id, control_id, device_class, os_class)"
                         " VALUES (?, 'visit-0001', ?, ?, ?, ?, ?)", [(*row, *device) for row in rows])
        if origins is not None:
            conn.execute("CREATE TABLE event_origins (event_id INTEGER PRIMARY KEY, origin TEXT)")
            conn.executemany("INSERT INTO event_origins VALUES (?, ?)", list(origins.items()))
    conn.close()


def patch(*added: str, removed: tuple = (), name: str = UI_FILE) -> dict:
    lines = [f"-{line}" for line in removed] + [f"+{line}" for line in added]
    return {"filename": name, "changes": len(lines), "patch": "\n".join(["@@ -1 +1 @@", *lines])}


def checkout(root: Path, repo: str, toml: str = APP_TOML) -> None:
    (root / repo).mkdir(parents=True, exist_ok=True)
    (root / repo / ".fleet.toml").write_text(toml, encoding="utf-8")


def feature(repo: str, number: int = 1) -> dict:
    return {"repo": repo, "number": number, "title": "feat: add it", "merged_at": MERGED,
            "url": f"https://github.com/sample/{repo}/pull/{number}"}


def verdict(fleet: Path, data: Path, repo: str, files: object) -> uo.Outcome | None:
    return uo.feature_outcome(feature(repo), fleet_root=fleet, now=NOW, data_root=data,
                              fetch=lambda *_: files)


def id_cases() -> None:
    found = uo.new_tracked_ids([patch(
        '<button data-track="export.open">', '<dialog data-track-view="export">',
        "btn.dataset.track = 'export.run';", "row({ label: 'x', track: 'export.row' });",
        "el.setAttribute('data-track', 'export.set');",
        "el.dataset.track = 'group.' + key;", """document.querySelector('[data-track="old.selector"]')""",
        '<button data-track="moved.one">', removed=('<button data-track="moved.one" >',),
    )])
    check(found == {(uo.CONTROL, "export.open"), (uo.VIEW, "export"), (uo.CONTROL, "export.run"),
                    (uo.CONTROL, "export.row"), (uo.CONTROL, "export.set")},
          f"new ids: every constant form, no built-up, selector or moved id; got {sorted(found)}")

    app = uo.App(("app/webapp/static/**",), ("app/webapp/static/vendor/**",), ("app/webapp/static/_vendored/nav",))
    check(uo.is_ui_file(UI_FILE, app), "a declared UI path counts")
    for name in ("app/webapp/static/_vendored/nav/nav.js", "app/webapp/static/vendor/lib.js",
                 "app/webapp/static/tests/page.js", "app/webapp/static/page.css", "src/server.js"):
        check(not uo.is_ui_file(name, app), f"{name} is not a UI file")


def verdict_cases(fleet: Path, data: Path) -> None:
    button = [patch('<button data-track="export.open">', '<dialog data-track-view="export">')]
    for repo in ("used", "unused", "quiet", "broken", "nolog", "owned", "lanes", "unrecorded"):
        checkout(fleet, repo)

    seed_log(data, "used", [(AFTER, "tap", None, "export.open"), (AFTER, "view", "export", None)])
    got = verdict(fleet, data, "used", button)
    check(got.status == uo.USED and dict(got.counts) == {"export.open": 1, "export (sheet)": 1} and got.days == 3,
          f"taps and sheet opens since the merge read used, got {got}")
    check(got.automated_possible, "a log with no origin table says automated use may be counted")

    seed_log(data, "unused", [(BEFORE, "tap", None, "export.open"), (AFTER, "tap", None, "other")])
    got = verdict(fleet, data, "unused", button)
    check(got.status == uo.NOT_USED, f"a live log with only a pre-merge tap reads not used yet, got {got}")

    seed_log(data, "quiet", [(BEFORE, "tap", None, "export.open")])
    got = verdict(fleet, data, "quiet", button)
    check((got.status, got.reason) == (uo.UNKNOWN, "nothing logged since the merge"), f"silent log is unknown, got {got}")

    (data / "broken").mkdir()
    (data / "broken" / "usage.sqlite3").write_bytes(b"not a database, " * 64)
    with contextlib.redirect_stderr(io.StringIO()):
        got = verdict(fleet, data, "broken", button)
    check((got.status, got.reason) == (uo.UNKNOWN, "usage log unreadable") and not got.counts,
          f"an unreadable log is unknown, never zero, got {got}")

    got = verdict(fleet, data, "nolog", button)
    check((got.status, got.reason) == (uo.UNKNOWN, "no usage log on this machine"), f"absent log, got {got}")
    check(not (data / "nolog").exists(), "reading an absent log creates nothing")

    tap = (AFTER, "tap", None, "export.open")
    seed_log(data, "owned", [tap, tap], origins={1: "owner", 2: "lane"})
    got = verdict(fleet, data, "owned", button)
    check(got.status == uo.USED and dict(got.counts)["export.open"] == 1 and not got.automated_possible,
          f"an origin log counts the owner's events only, got {got}")
    seed_log(data, "lanes", [tap, tap], origins={1: "lane", 2: "test"})
    got = verdict(fleet, data, "lanes", button)
    check(got.status == uo.NOT_USED, f"lane and test taps are not use, got {got}")
    seed_log(data, "unrecorded", [tap], origins={})
    got = verdict(fleet, data, "unrecorded", button)
    check((got.status, got.reason) == (uo.UNKNOWN, "only events of unrecorded origin"), f"unrecorded origin, got {got}")

    checkout(fleet, "content-management")
    seed_log(data, "recorder", [tap])
    check(verdict(fleet, data, "content-management", button).status == uo.USED, "content-management reads `recorder`")


def emulation_cases(fleet: Path, data: Path) -> None:
    """A phone or tablet running Windows is browser emulation; a log is read only from its cutoff on."""
    button = [patch('<button data-track="export.open">')]
    tap = (AFTER, "tap", None, "export.open")
    for kind in ("phone", "tablet"):
        repo = f"emulated-{kind}"
        checkout(fleet, repo)
        seed_log(data, repo, [tap], device=(kind, "windows"))
        got = verdict(fleet, data, repo, button)
        check((got.status, got.reason) == (uo.UNKNOWN, "nothing logged since the merge"),
              f"an emulated {kind} is neither use nor a sign of life, got {got}")
    checkout(fleet, "desk")
    seed_log(data, "desk", [tap], device=("desktop", "windows"))
    check(verdict(fleet, data, "desk", button).status == uo.USED, "a Windows desktop is a real device")

    cutoff = uo.LOG_TRUSTED_FROM["app-launcher-lite"]
    checkout(fleet, "app-launcher-lite")
    seed_log(data, "app-launcher-lite", [(AFTER, "tap", None, "export.open"), ("2030-01-01T00:00:00Z", "tap", None, "export.open")])
    got = verdict(fleet, data, "app-launcher-lite", button)
    check(cutoff > MERGED and got.status == uo.USED and dict(got.counts) == {"export.open": 1},
          f"rows after the cutoff count, rows before it do not, got {got}")
    got = verdict(fleet, data, "app-launcher-lite", [patch("let a = 1;")])
    check(got.reason == "no new tracked control", f"a PR with nothing to count keeps its own reason, got {got}")


def unmeasured_cases(fleet: Path, data: Path) -> None:
    check(verdict(fleet, data, "used", [patch("let a = 1;")]).reason == "no new tracked control", "no new id")
    cut = [{"filename": UI_FILE, "changes": 900}]
    check(verdict(fleet, data, "used", cut).reason == "PR diff unreadable", "a withheld patch is not 'no id'")
    check(verdict(fleet, data, "used", None).reason == "PR diff unreadable", "a failed gh read is unknown")
    asked: list = []
    uo.feature_outcome(feature("used"), fleet_root=fleet, now=NOW, data_root=data,
                       fetch=lambda *args: asked.append(args))
    check(asked == [("sample", "used", 1)], f"the account asked about is the PR URL's own, got {asked}")
    check(verdict(fleet, data, "used", [patch("x", name="src/a.py")]) is None, "no UI file: not a UI feature")
    checkout(fleet, "library", "[vendored]\n")
    check(verdict(fleet, data, "library", None) is None, "a repo without a usage log is left out")
    check(verdict(fleet, data, "missing", None).reason == "no local checkout", "no checkout is unknown")
    checkout(fleet, "typo", "[vendored\n")
    check(verdict(fleet, data, "typo", None).reason == "app declaration unreadable", "bad toml is unknown")


def privacy_cases(fleet: Path, data: Path, tmp: Path) -> None:
    """The CLI end to end: the report holds the section, stdout and the public inputs do not."""
    prs = [{**feature("used", 7), "bucket": gather.BUCKETS[0], "additions": 1, "deletions": 0},
           {**feature("used", 8), "title": "fix: not a feature", "bucket": "Bug fixes"}]
    out_dir = tmp / "out"
    out_dir.mkdir()
    features = gather.write_features_file(out_dir, prs)
    check([f["number"] for f in json.loads(features.read_text(encoding="utf-8"))] == [7], "features only")
    (out_dir / "digest.md").write_text("# Digest\n", encoding="utf-8")

    sent: list = []
    uo.send_telegram = lambda text: sent.append(text) or True
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = uo.main(["--features", str(features), "--digest", str(out_dir / "digest.md"), "--fleet-root",
                        str(fleet), "--data-root", str(data), "--state-dir", str(tmp / "state")],
                       fetch=lambda *_: [patch('<button data-track="export.open">')])
    reports = list((tmp / "state" / "learning-log").glob("*/report.md"))
    text = reports[0].read_text(encoding="utf-8") if reports else ""
    check(code == 0 and text.startswith("# Digest") and "## Shipped and used" in text and "export.open 1" in text,
          f"the private report is the digest plus the section, got {code} {text!r}")
    check(len(sent) == 1 and "export.open 1" in sent[0], "the section is what goes to Telegram")
    lines = out.getvalue().splitlines()
    check([line.split("=")[0] for line in lines] == ["USAGE_REPORT", "USAGE_TELEGRAM"] and "export" not in out.getvalue(),
          f"stdout carries the path and send state only, got {lines}")
    check("export" not in features.read_text(encoding="utf-8")
          and (out_dir / "digest.md").read_text(encoding="utf-8") == "# Digest\n",
          "nothing from the usage log lands in the public inputs")

    section = uo.render([uo.Outcome("a", 1, "t", uo.UNKNOWN, "no new tracked control"),
                         uo.Outcome("b", 2, "t", uo.UNKNOWN, "no new tracked control")])
    check("unknown: 2" in section and "no new tracked control: a#1, b#2" in section, f"grouped unknowns: {section}")
    check("No UI feature shipped" in uo.render([]), "an empty week says so")


def main() -> None:
    id_cases()
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        fleet, data = root / "fleet", root / "data"
        fleet.mkdir()
        data.mkdir()
        verdict_cases(fleet, data)
        unmeasured_cases(fleet, data)
        emulation_cases(fleet, data)
        privacy_cases(fleet, data, root)
    _h.report_and_exit("test_usage_outcome")


if __name__ == "__main__":
    main()
