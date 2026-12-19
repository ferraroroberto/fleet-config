"""Tests for `ui_proof capture` in skills/_lib/ui_proof: arguments, probes and the hand-off to the store.

Playwright is not in this repo's venv, so the browser child (`shoot.py`) is replaced by a stub that
writes the same `shots.json` contract; what is under test is everything around it: the viewport and
theme arguments (phone 390x844 and desktop 1280x900, light and dark by default), the distinct
failures (no interpreter, no Playwright, app not answering, a leg that failed), staging into the
checkout's own `.proof/`, and the scratch folder going away afterwards.

Capture artefacts are covered too: `shoot.py`'s leg runs against a fake browser (phone legs open with
touch and tap; the pointer is off the clicked element at screenshot time), and real config provisioning
of a second checkout shows which settings are blank reaching the proof page the judge reads.

Run: `E:/automation/fleet-config/.venv/Scripts/python.exe tests/web_review/test_ui_proof_capture.py`  (also invoked by tests/run_acceptance.py)
"""

from __future__ import annotations

import argparse
import contextlib
import http.server
import io
import json
import sys
import tempfile
import threading
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(REPO / "skills" / "_lib"))
from git_run import run_git  # noqa: E402
from ui_proof import blanked, capture_run, cli, shoot, store, walkthrough  # noqa: E402
from worktree import worktree_config  # noqa: E402

sys.path.insert(0, str(REPO / "tests" / "_lib"))
from check_harness import CheckHarness  # noqa: E402
from git_fixtures import init_repo  # noqa: E402
from throwaway_dir import remove_dir  # noqa: E402

_h = CheckHarness()
check = _h.check

STUB = '''\
import json, sys
from pathlib import Path
a = sys.argv[1:]
def vals(flag): return [a[i + 1] for i, x in enumerate(a) if x == flag]
out = Path(vals("--out")[0])
Path(out.parent / "argv.json").write_text(json.dumps(a), encoding="utf-8")
shots = []
for spec in vals("--viewport"):
    label = spec.partition("=")[0]
    for theme in vals("--theme"):
        if label == "broken":
            shots.append({"viewport": label, "theme": theme, "error": "boom"})
            continue
        png = out / f"{label}-{theme}.png"
        png.write_bytes(b"\\x89PNG\\r\\n\\x1a\\nfake")
        shots.append({"viewport": label, "theme": theme, "screenshot": str(png)})
(out / "shots.json").write_text(json.dumps(shots), encoding="utf-8")
'''


def run(*argv: str):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        code = cli.main(list(argv))
    return code, buf.getvalue()


class Quiet(http.server.BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802 — http.server's hook name
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"ok")

    def log_message(self, *_args: object) -> None:
        pass


# Viewport arguments: the two names map to their sizes, a bare size labels itself, a bad one is refused.
check(capture_run.parse_viewport("phone") == ("phone", "390x844"), "phone is 390x844")
check(capture_run.parse_viewport("desktop") == ("desktop", "1280x900"), "desktop is 1280x900")
check(capture_run.parse_viewport("390x844") == ("390x844", "390x844"), "a bare size labels itself")
check(capture_run.parse_viewport("tablet=820x1180") == ("tablet", "820x1180"), "label=size is kept")
for bad in ("huge", "a-b=10x10", "phone=big"):
    try:
        capture_run.parse_viewport(bad)
        check(False, f"{bad!r} must be refused")
    except ValueError:
        check(True, f"{bad!r} is refused")

server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Quiet)
threading.Thread(target=server.serve_forever, daemon=True).start()
url = f"http://127.0.0.1:{server.server_address[1]}/"
repo = init_repo(empty_commit=False)
stub_dir = Path(tempfile.mkdtemp(prefix="ui_proof_stub_"))
real = (capture_run._interpreter, capture_run._has_playwright, capture_run.SHOOT)
try:
    (repo / "README.md").write_text("x\n", encoding="utf-8")
    (repo / ".gitignore").write_text(".proof/\n", encoding="utf-8")
    run_git(["-C", str(repo), "add", "-A"])
    run_git(["-C", str(repo), "commit", "-q", "-m", "base"])
    run_git(["-C", str(repo), "checkout", "-q", "-b", "feat/9-sheet"])
    root = repo / ".proof"

    # No interpreter, then no Playwright under it: each its own reason, nothing staged.
    code, raw = run("capture", str(repo), "--phase", "after", "--url", url, "--state", "home.sheet")
    check(code == 1 and "PLAYWRIGHT_MISSING no .venv python" in raw, f"no .venv python is its own reason — {raw!r}")
    capture_run._interpreter = lambda _repo: Path(sys.executable)
    capture_run._has_playwright = lambda _python: False
    code, raw = run("capture", str(repo), "--phase", "after", "--url", url, "--state", "home.sheet")
    check(code == 1 and "playwright is not importable" in raw, f"missing Playwright is its own reason — {raw!r}")

    # An app that does not answer is not a browser failure.
    capture_run._has_playwright = lambda _python: True
    code, raw = run("capture", str(repo), "--phase", "after", "--url", "http://127.0.0.1:9/", "--state", "home.sheet")
    check(code == 1 and "APP_UNREACHABLE" in raw, f"an unreachable app is named — {raw!r}")
    code, raw = run("capture", str(repo), "--phase", "after", "--url", url, "--state", "s", "--viewport", "huge")
    check(code == 2 and "CAPTURED=none" in raw, f"a bad viewport is refused before any browser starts — {raw!r}")

    # Defaults: phone and desktop, light and dark, staged under this checkout's .proof/.
    (stub_dir / "shoot.py").write_text(STUB, encoding="utf-8")
    capture_run.SHOOT = stub_dir / "shoot.py"
    code, raw = run("capture", str(repo), "--phase", "after", "--url", url, "--state", "home.sheet", "--click", "#open")
    staging = root / "_branch" / "feat-9-sheet"
    legs = sorted(p.name for p in staging.glob("after-*.png"))
    check(code == 0 and legs == ["after-home.sheet-desktop-dark.png", "after-home.sheet-desktop-light.png",
                                 "after-home.sheet-phone-dark.png", "after-home.sheet-phone-light.png"],
          f"capture stages phone and desktop, light and dark — {raw!r} {legs}")
    check(not [p for p in root.iterdir() if p.name.startswith(".shots-")], "the scratch folder is removed")
    data = json.loads((staging / "proof.json").read_text(encoding="utf-8"))
    check({(r["state"], r["viewport"], r["theme"]) for r in data["after"]}
          == {("home.sheet", v, t) for v in ("phone", "desktop") for t in ("light", "dark")},
          "proof.json records state, viewport and theme per leg")

    # Explicit viewports and themes reach the browser child as given, with the clicks in order.
    code, raw = run("capture", str(repo), "--phase", "before", "--url", url, "--state", "home.sheet",
                    "--viewport", "390x844", "--theme", "dark", "--click", "#open", "--click", ".tab-2")
    check(code == 0 and (staging / "before-home.sheet-390x844-dark.png").is_file()
          and not (staging / "before-home.sheet-390x844-light.png").exists(),
          f"--viewport and --theme narrow the legs — {raw!r}")
    argv = json.loads((root / "argv.json").read_text(encoding="utf-8"))
    check(argv.count("--viewport") == 1 and "390x844=390x844" in argv and argv.count("--theme") == 1
          and [argv[i + 1] for i, x in enumerate(argv) if x == "--click"] == ["#open", ".tab-2"],
          f"the child gets the size, the theme and the clicks in order — {argv}")

    # A failed leg is reported by name and the others still land.
    code, raw = run("capture", str(repo), "--phase", "before", "--url", url, "--state", "x",
                    "--viewport", "broken=100x100", "--viewport", "phone", "--theme", "light")
    check(code == 1 and "failed_legs=broken-light" in raw and (staging / "before-x-phone-light.png").is_file(),
          f"a failed leg is named while the rest are kept — {raw!r}")

    # Nothing outside this checkout, nothing tracked.
    status = run_git(["-C", str(repo), "status", "--porcelain"]).stdout.strip()
    check(status == "", f"the tree stays clean — got {status!r}")
finally:
    capture_run._interpreter, capture_run._has_playwright, capture_run.SHOOT = real
    server.shutdown()
    for path in (repo, stub_dir):
        remove_dir(path)



class FakePage:
    """Just enough of a Playwright page: one clickable box, and where the pointer is when the shot is taken."""

    BOX = (100, 200, 260, 248)

    def __init__(self) -> None:
        self.calls: list = []
        self.pointer = None
        self.over_clicked_at_shot = None
        self.mouse = self

    def click(self, _selector: str) -> None:
        self.calls.append("click")
        self.pointer = (180, 224)

    def tap(self, _selector: str) -> None:
        self.calls.append("tap")
        self.pointer = (180, 224)

    def move(self, x: int, y: int) -> None:
        self.calls.append("move")
        self.pointer = (x, y)

    def screenshot(self, path: str) -> None:
        self.calls.append("screenshot")
        left, top, right, bottom = self.BOX
        self.over_clicked_at_shot = left <= self.pointer[0] <= right and top <= self.pointer[1] <= bottom

    def __getattr__(self, _name: str):
        return lambda *_a, **_k: None


class FakeBrowser:
    def __init__(self) -> None:
        self.page, self.context = FakePage(), {}

    def new_context(self, **kwargs):
        self.context = kwargs
        return self

    def new_page(self) -> FakePage:
        return self.page

    def close(self) -> None:
        pass


args = argparse.Namespace(url="http://x/", out=".", click=["#row"], wait_ms=0, theme_storage_key="")
for label, width, is_phone in (("phone", 390, True), ("390x844", 390, True), ("desktop", 1280, False),
                               ("tablet", 820, False)):
    fake = FakeBrowser()
    shoot._leg(fake, args, label, {"width": width, "height": 844}, "light")
    check((fake.context.get("has_touch", False), fake.context.get("is_mobile", False)) == (is_phone, is_phone),
          f"{label}: touch and mobile are {is_phone} — {fake.context}")
    check(fake.page.over_clicked_at_shot is False,
          f"{label}: the pointer is not over the clicked element at screenshot time — {fake.page.pointer}")
    check(fake.page.calls == ["tap" if is_phone else "click", "move", "screenshot"],
          f"{label}: a phone taps, a desktop clicks, then the pointer leaves — {fake.page.calls}")


# A worktree blanks machine-bound settings and removes secrets; the page names them per state. The two
# checkouts are plain folders with the store's git lookups stubbed: the provisioning, capture and render are real.
base = Path(tempfile.mkdtemp(prefix="ui_proof_blank_"))
primary, side = base / "primary", base / "wt"
real_store = (store.checkout_roots, store.current_branch)
try:
    (primary / "config").mkdir(parents=True)
    side.mkdir()
    (primary / ".fleet.toml").write_text('[worktree]\nsecret_config_keys = ["token"]\n', encoding="utf-8")
    (primary / "config" / "app.json").write_text(json.dumps(
        {"fleet_dir": "C:\somewhere\private-folder", "roots": ["C:\one"], "token": "s3cret",
         "name": "app", "nested": {"data_dir": "D:\data", "unset": ""}}), encoding="utf-8")
    check(blanked.blanked_settings(primary, primary) == [], "the primary checkout has nothing blank")
    with contextlib.redirect_stderr(io.StringIO()):
        worktree_config.copy_runtime_config(primary, side)
    expected = ["fleet_dir", "nested.data_dir", "roots", "token"]
    named = blanked.blanked_settings(side, primary)
    check(named == expected, f"the blanked and removed keys are named — {named}")
    store.checkout_roots = lambda _repo: (side / ".proof", primary / ".proof")
    store.current_branch = lambda _repo: "fix/9-wt"

    shot = base / "shot.png"
    shot.write_bytes(b"\x89PNG\r\n\x1a\nfake")
    ok, line = store.capture(side, "after", None, store.parse_images([f"home:phone-light={shot}"]))
    check(ok and "blanked=" + ",".join(expected) in line, f"the capture line names them — {line!r}")
    folder = side / ".proof" / "_branch" / "fix-9-wt"
    data = store.load_data(folder)
    check(data["after"][0].get("blanked") == expected, f"the capture records them — {data['after']}")
    page = walkthrough.render("app", 9, data, folder)
    section = page[page.index("<section>"):]
    brief = section[section.find("<li>"):section.find("</li>")]
    check(0 <= section.find("<li>") < section.find("<img") and all(k in brief for k in expected)
          and "raise no doubt" in brief,
          f"the state's section hands the judge the list and how to treat it before its screenshots — {brief!r}")
    check("s3cret" not in page and "private-folder" not in page, "only key names reach the page, never values")

    # A config that cannot be compared is unknown, never "nothing blank" and never a licence to stay quiet.
    (side / "config" / "app.json").write_text("{", encoding="utf-8")
    ok, line = store.capture(side, "after", None, store.parse_images([f"home:phone-light={shot}"]))
    page = walkthrough.render("app", 9, store.load_data(folder), folder)
    check("blanked=unknown" in line and "could not be established" in page and "raise no doubt" not in page,
          f"an unreadable config reads unknown — {line!r}")
    check(blanked.judge_note([{"state": "home"}]) == "", "no blank setting, no note")
finally:
    store.checkout_roots, store.current_branch = real_store
    remove_dir(base)


_h.report_and_exit("ui_proof_capture")
