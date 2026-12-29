"""Unit tests for skills/_lib/owner_check: the rule, the block format, the
back-fill parser and the CLI legs, with `gh` replaced by a fake -- no network
touched.

Run: `E:/automation/fleet-config/.venv/Scripts/python.exe tests/unit/owner_check/test_owner_check.py`  (also invoked by tests/run_acceptance.py)
"""

from __future__ import annotations

import contextlib
import io
import json
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent.parent.parent
sys.path.insert(0, str(REPO / "skills" / "_lib"))
from owner_check import backfill, block, cli, github, reclassify, repair, rule, step  # noqa: E402

sys.path.insert(0, str(REPO / "tests" / "_lib"))
from board_answer_checks import check_board_answer  # noqa: E402
from both_labels_checks import check_both_labels  # noqa: E402
from check_harness import CheckHarness  # noqa: E402
from cross_repo_checks import check_cross_repo  # noqa: E402
from lane_step_checks import check_lane_steps  # noqa: E402
from new_view_checks import check_new_view  # noqa: E402
from note_kind_checks import check_note_kind  # noqa: E402

_h = CheckHarness()
check = _h.check
ENH = ["enhancement"]
# A complete owner step, as every mark/finish/amend now needs one.
STEP = ["--run", "terminal: tray.bat --restart", "--expect", "the tray icon comes back"]


# ---- rule ----

d = rule.decide(ENH, "Results: tidy the export columns", "body")
check(d.verdict == rule.NONE and d.reasons == (), f"plain enhancement, no diff: none, got {d}")

d = rule.decide(["bug"], "Dictation: mic needs two taps", "")
check(d.verdict == rule.REQUIRED and "dictation" in d.reasons[0], f"live-only title on a bug is required, got {d}")

d = rule.decide(ENH, "Docs: mention the 390px iPhone viewport", "")
check(d.verdict == rule.REQUIRED, "iPhone in the title is a real-device check")

d = rule.decide(ENH, "Fix", "Tested on iPhone 390px and the loopback 127.0.0.1 report page")
check(d.verdict == rule.NONE, f"body words never fire (only the title is matched), got {d}")

check(rule.decide(ENH, "Sign-in: lock out after six wrong passwords", "").verdict == rule.NONE,
      "the app's own sign-in is drivable with test credentials: no owner check")
d = rule.decide(ENH, "Calendar: Google sign-in for the import", "")
check(any("third-party account" in r for r in d.reasons), f"a third-party sign-in fires, got {d}")
check(rule.decide(ENH, "Add OAuth for the mail sync", "").verdict == rule.REQUIRED, "OAuth still fires")
check(rule.decide(ENH, "Sign up for the newsletter provider", "").verdict == rule.REQUIRED, "a sign-up still fires")
check(rule.decide(["chore"], "Add OAuth for the mail sync", "").verdict == rule.NONE,
      "the account clause is enhancement-only")

check(rule.decide(ENH, "Tidy", "", [("added", "content/pages/privacy.html")]).verdict == rule.NONE,
      "a new page is browser-provable: never an owner reason")
check(rule.decide(ENH, "Tidy", "Owner validation: required", [("added", "content/pages/privacy.html")]).verdict
      == rule.REQUIRED, "an explicit required line still fires beside a new page")
US = rule.unproven_surface
check(US(ENH, [("added", "content/pages/privacy.html")], False) == "content/pages/privacy.html",
      "a new page without proof is an unproven surface")
check(US(ENH, [("added", "webapp/static/js/views/card.js")], False) is not None, "a new view module is one")
check(US(ENH, [("added", "webapp/static/conversation-view.js")], False) is not None, "a *-view.js module is one")
check(US(ENH, [("added", "webapp/static/views/new.html")], True) is None, "a proofed new view is not")
check(US(ENH, [("added", "app/webapp/static/_vendored/sign-in/README.md"),
               ("added", "app/webapp/static/_vendored/modal/modal.html")], False) is None,
      "a vendored README or file is not a new surface")
check(US(ENH, [("added", "webapp/static/links/links-merge.js")], False) is None, "a helper script is not a new surface")
check(US(ENH, [("added", "tests/fixtures/page.html")], False) is None, "a test fixture page is not a new surface")
check(US(["chore"], [("added", "webapp/static/views/new.html")], False) is None,
      "an added UI file only counts for enhancements")
check(US(ENH, [("modified", "webapp/static/views/app.html")], False) is None, "a modified UI file is not a new surface")
check(US(ENH, None, False) is None, "no diff, no surface")
check(rule.ux_proven("- UX: VISUAL_PROOF=fresh (kept locally)") and not rule.ux_proven("VISUAL_PROOF=stale")
      and not rule.ux_proven(""), "only a fresh VISUAL_PROOF line counts as proof")

d = rule.decide(["chore"], "Tidy", "", [("modified", "src/capture/wasapi_loop.py")])
check(any("live-input path" in r for r in d.reasons), "a live-input path fires for any type")

d = rule.decide(["chore"], "Tidy", "Owner validation: required — try it on the tower")
check(d.reasons == ("the issue says Owner validation: required",), f"explicit required fires alone, got {d}")

check(rule.decide(["bug"], "Fix crash", "", [], rule.VERIFIED_YES).verdict == rule.NONE,
      "a bug verified in-session needs nobody")
try:
    rule.decide(["bug"], "Fix crash", "", [], rule.VERIFIED_NO)
    check(False, "'no' with no named gap must raise: a generic could-not-verify is no reason")
except ValueError:
    pass
try:
    rule.decide(["bug"], "Fix crash", "", [], rule.VERIFIED_YES, gaps=[("device", "x")])
    check(False, "a gap with 'yes' must raise")
except ValueError:
    pass
for cls, phrase in rule.OWNER_CLASSES.items():
    d = rule.decide(["bug"], "Fix crash", "", [], rule.VERIFIED_NO, gaps=[(cls, "the overlay opens")])
    check(d.verdict == rule.REQUIRED and d.reasons == (rule.gap_reason(cls, "the overlay opens"),)
          and phrase in d.reasons[0] and "the overlay opens" in d.reasons[0],
          f"owner-only class {cls} is required with its reason text, got {d}")
check(rule.parse_gap(" Device : the  mic level moves ") == ("device", "the mic level moves"), "a gap parses")
for bad in ("device", "looks:fine", "taste:", ""):
    try:
        rule.parse_gap(bad)
        check(False, f"gap {bad!r} must be refused")
    except ValueError:
        pass

# Every misuse the owner found on 2026-11-13 is refused, naming the tool to use instead.
MISUSE = (
    ("taste:the cards match the screenshot of the mock-up", "class one of"),
    ("device:the composer fits at phone width", "WebKit phone profile"),
    ("device:Ctrl+Enter sends the prompt from the PC", "Playwright"),
    ("device:/admin/api/version reports the new build after a restart", "restart recipe"),
    ("owner-account:the tray restart brings the panel back", "restart recipe"),
    ("owner-account:launching a lane from the Board works", "launcher API"),
    ("third-party:CI runs green on the PR", "blocked-by"),
    ("third-party:waits for #123 to land", "blocked-by"),
    ("device:the overlay opens on the phone", "emulation"),
    ("physical:dark mode looks right on the panel", "design-review"),
    ("owner-account:the satellite pulls over ssh", "SSH"),
)
for text, tool in MISUSE:
    try:
        rule.parse_gap(text)
        check(False, f"lane-provable gap {text!r} must be refused")
    except ValueError as exc:
        check(tool in str(exc), f"refusal of {text!r} names {tool!r}, got {exc}")
check("taste" not in rule.OWNER_CLASSES, "taste is no owner class: a design choice is a plan-gate question")
for text in ("device:the on-screen keyboard does not cover the composer on a real iPhone",
             "device:the keyboard accessory row shows the dictate button",
             "device:background audio keeps playing with the phone locked",
             "device:PWA install adds the icon",
             "device:the car head unit reads the reply aloud",
             "physical:plug the USB hub into the tower",
             "owner-account:moving real mail to the archive folder in Outlook",
             "third-party:the accountant confirms the export opens"):
    try:
        rule.parse_gap(text)
    except ValueError as exc:
        check(False, f"an owner-only gap {text!r} is accepted, got {exc}")
# Gaps only the owner's hands can close, each accepted under the kind that says so.
NEW_KINDS = (
    "input-device:the pen draws a pressure-sensitive stroke and the eraser end clears it",
    "input-device:a stylus drag on the digitizer moves the card",
    "desktop-session:Ctrl+Alt+F9 starts the recording while the desktop is locked",
    "desktop-session:the third-party recording app captures the window on the interactive desktop",
    "second-machine:the installer runs on a clean second computer",
    "second-machine:another machine pulls the repo and starts the tray",
)
for text in NEW_KINDS:
    try:
        cls, _crit = rule.parse_gap(text)
        check(cls == text.partition(":")[0], f"{text!r} keeps its own kind")
    except ValueError as exc:
        check(False, f"an owner-only gap {text!r} is accepted, got {exc}")
# The old labels the lanes reworded these under still work for the same criteria.
for text in ("physical:the pen draws a stroke and a drag moves it on the digitizer",
             "physical:the installer runs on a clean second computer"):
    try:
        rule.parse_gap(text)
    except ValueError as exc:
        check(False, f"{text!r} stays accepted, got {exc}")
# A kind needs its own item named, and what an agent can automate is still refused.
NEW_KIND_MISUSE = (
    ("input-device:the card moves", "names no physical input device"),
    ("input-device:the pen button opens the menu in the screenshot", "design-review"),
    ("desktop-session:the overlay opens", "names no locked or interactive desktop"),
    ("desktop-session:the tray restart works while the desktop is locked", "restart recipe"),
    ("second-machine:the overlay opens", "names no second machine"),
    ("second-machine:a second machine pulls over ssh", "SSH"),
    ("second-machine:a clean second computer runs after waiting for #123", "blocked-by"),
)
for text, tool in NEW_KIND_MISUSE:
    try:
        rule.parse_gap(text)
        check(False, f"automatable gap {text!r} must be refused")
    except ValueError as exc:
        check(tool in str(exc), f"refusal of {text!r} names {tool!r}, got {exc}")
check(rule.recorded_gap(rule.gap_reason("device", "the mic level moves")) == ("device", "the mic level moves"),
      "a recorded gap reads back to its class and criterion")
for cls in ("input-device", "desktop-session", "second-machine"):
    check(rule.recorded_gap(rule.gap_reason(cls, "x")) == (cls, "x"), f"a recorded {cls} gap reads back")
check(rule.recorded_gap("the lane could not prove the cards match, because it needs a taste or judgement call")
      == ("taste", "the cards match"), "an old taste gap reads back by its old class name")
check(rule.recorded_gap("a hand-written reason") is None, "hand text is no recorded gap")
for path in ("src/mic/README.md", "src/mic/docs/setup.py", "tests/mic/test_loop.py", "src/camera/notes.MD"):
    check(rule.decide(["chore"], "Tidy", "", [("modified", path)]).verdict == rule.NONE,
          f"docs and tests under a live-input folder add no check ({path})")
check(rule.decide(["chore"], "Tidy", "", [("modified", "src/mic/loop.py")]).verdict == rule.REQUIRED,
      "code under a live-input folder still adds one")
check(rule.decide(["bug"], "Fix crash", "", [], rule.VERIFIED_SCHEDULED).verdict == rule.NONE,
      "a criterion only a later scheduled run can show is the chief's to read, not the owner's")
check(rule.decide(["bug"], "Android: nav label contrast", "", [], rule.VERIFIED_YES).verdict == rule.NONE,
      "a title word alone never asks the owner once the lane recorded in-session proof")
check(rule.decide(["bug"], "Android: nav label contrast", "", [], rule.VERIFIED_SCHEDULED).verdict == rule.NONE,
      "scheduled proof also silences a title word alone")
check(rule.decide(["chore"], "Dictation: fix", "", [("modified", "src/mic_loop.py")], rule.VERIFIED_YES).verdict
      == rule.REQUIRED, "a changed live-input path still needs the owner even when the lane verified what it could")
try:
    rule.decide([], "t", "", None, "maybe")
    check(False, "an unknown verification state must raise")
except ValueError:
    pass


# ---- block ----

body = block.format_block(block.VALIDATE_AFTER, "needs a real\ndevice", "open the overlay",
                          ["https://x/pr/1", "", "https://x/a"], "2026-11-01", related=["#2", "#3"])
check(body.startswith(block.MARKER + "\n**Owner check: validate after**"), f"block header, got {body!r}")
parsed = block.parse_block(body)
check(parsed is not None and parsed["kind"] == block.VALIDATE_AFTER, "round-trip kind")
check(parsed["reason"] == "needs a real device", "multi-line values collapse to one line")
check(parsed["proof"] == ["https://x/pr/1", "https://x/a"], f"proof list round-trips, got {parsed['proof']}")
check(parsed["related"] == ["#2", "#3"], "related list round-trips")
check("answer" not in parsed, "empty optional fields are left out")
check(block.parse_block("no marker here") is None, "no marker: no block")
check(block.parse_block(block.MARKER + "\n- kind: bogus\n") is None, "an unknown kind is not a block")
cleared = block.format_block(block.CLEARED, "answered", "", (), "2026-11-02", answer="works")
latest = block.latest_block(["chatter", body, "more chatter", cleared])
check(latest["kind"] == block.CLEARED and latest["answer"] == "works", "the newest block wins")
check(block.latest_block(["a", "b"]) is None, "no blocks: None")
check(block.open_kinds(["bug", "needs-owner", "needs-validation"]) == [block.VALIDATE_AFTER, block.BEFORE_START],
      "open kinds follow the labels")
try:
    block.format_block("later", "r", "t")
    check(False, "an unknown kind must raise")
except ValueError:
    pass


# ---- backfill ----

LIST = """# Back-fill list (fs#1 in a heading counts too)
Top: fs#402 copilot (#408 check) | al#10-12,#20 screen | life-os#385 voice; hub#7,#9
Others: email-archiver#108-110; robertoferraro#1,#2
"""
items = backfill.parse_audit_list(LIST)
refs = [(it.repo, it.numbers) for it in items]
check(("facilitation-suite", [402]) in refs, f"alias + the parenthesised #408 is not swallowed, got {refs}")
check(("app-launcher", [10, 11, 12, 20]) in refs, "range plus a ,#N continuation")
check(("local-llm-hub", [7, 9]) in refs, "';' splits items too")
check(("email-archiver", [108, 109, 110]) in refs, "plain range")
check(("facilitation-suite", [1]) in refs, "a ref in a heading still counts")
al = next(it for it in items if it.repo == "app-launcher")
check(al.anchor == 10 and al.related == ["#11", "#12", "#20"], "the anchor is the lowest number")
backfill.resolve_anchor(al, lambda repo, n: n in (10, 11))
check(al.anchor == 12 and al.related == ["#20"], f"leading PR numbers are dropped, got {al.numbers}")
gone = backfill.resolve_anchor(backfill.Item("x", [5], "audit"), lambda repo, n: True)
check(gone.numbers == [], "an item of only PRs has no anchor")

closed = [
    {"number": 1, "title": "Dictation: warn on silence", "body": "", "labels": ENH,
     "closedAt": "2026-10-05T10:00:00Z", "stateReason": "COMPLETED"},
    {"number": 2, "title": "Dictation: older", "body": "", "labels": ENH,
     "closedAt": "2026-09-01T10:00:00Z", "stateReason": "COMPLETED"},
    {"number": 3, "title": "Dictation: dropped", "body": "", "labels": ENH,
     "closedAt": "2026-10-05T10:00:00Z", "stateReason": "NOT_PLANNED"},
    {"number": 4, "title": "Plain tidy", "body": "", "labels": ENH,
     "closedAt": "2026-10-05T10:00:00Z", "stateReason": "COMPLETED"},
    {"number": 11, "title": "Camera: covered by the audit item", "body": "", "labels": ENH,
     "closedAt": "2026-10-05T10:00:00Z", "stateReason": "COMPLETED"},
]
ruled = backfill.rule_candidates("app-launcher", closed, "2026-10-02", "2026-11-01")
check([it.anchor for it in ruled] == [1, 11], f"window, completed-only and rule filter, got {[it.anchor for it in ruled]}")
merged = backfill.merge([backfill.Item("app-launcher", [10, 11, 12], "audit")], ruled)
check([(it.repo, it.anchor, it.source) for it in merged] == [("app-launcher", 10, "audit"), ("app-launcher", 1, "rule")],
      "a rule hit inside an audit item is dropped")


# ---- reclassify ----

def _item(reason, proof=("https://github.com/o/demo/pull/9",), block_=True):
    return {"repo": "demo", "number": 7, "ref": "demo#7", "reason": reason, "proof": list(proof), "block": block_}


def _iss(title="Lock out after six wrong passwords", labels=("enhancement",), body=""):
    return {"title": title, "labels": list(labels), "body": body}


def _re(item, issue, files=()):
    return reclassify.reclassify(item, issue, lambda repo, pr: list(files))


v = _re(_item(backfill.BACKFILL_REASON), _iss())
check(v.state == reclassify.CLEAR and v.dropped == ["backfill"], f"a back-fill-only entry clears, got {v}")
v = _re(_item("involves an account only the owner holds (sign-in); adds a new user-facing surface "
              "(app/webapp/static/_vendored/sign-in/README.md)"), _iss(),
        [("added", "app/webapp/static/_vendored/sign-in/README.md")])
check(v.state == reclassify.CLEAR and v.dropped == ["own-sign-in", "surface"],
      f"own sign-in + vendored README clear, got {v}")
v = _re(_item("adds a new page or view no UX proof covered (content/pages/privacy.html)"), _iss(),
        [("added", "content/pages/privacy.html")])
check(v.state == reclassify.CLEAR and v.dropped == ["surface"] and "browser-provable" in reclassify.DROPPED_WORDS["surface"],
      f"a new page with no proof clears: a browser proves it, not the owner, got {v}")
v = _re(_item("the lane could not verify the work in its own session"), _iss())
check(v.state == reclassify.CLEAR and v.dropped == ["generic"], f"a generic could-not-verify clears, got {v}")
v = _re(_item("the lane did not state that it verified the work in its own session"), _iss())
check(v.state == reclassify.CLEAR and v.dropped == ["generic"], f"a generic did-not-state clears, got {v}")
v = _re(_item(rule.gap_reason("device", "the mic level moves")), _iss())
check(v.state == reclassify.KEEP, "a named gap with an owner-only class is kept as recorded")
v = _re(_item("the lane could not prove the cards match, because it needs a taste or judgement call"), _iss())
check(v.state == reclassify.CLEAR and v.dropped == ["lane-provable"], f"an old taste gap clears, got {v}")
v = _re(_item("the lane could not prove the composer fits at phone width, because it needs "
              "a real device or live input (mic, camera, phone hardware)"), _iss())
check(v.state == reclassify.CLEAR and v.dropped == ["lane-provable"],
      f"an old device gap emulation covers clears, got {v}")
v = _re(_item("the lane could not prove the mic level moves, because it needs "
              "a real device or live input (mic, camera, phone hardware)"), _iss())
check(v.state == reclassify.KEEP, f"an old device gap on an allowlisted item is kept, got {v}")
v = _re(_item("the lane could not verify the work in its own session; needs a real device or live input (mic), "
              "which a session cannot drive"), _iss("Mic: tune the gain"))
check(v.state == reclassify.KEEP, f"a recorded device reason keeps the item beside a generic one, got {v}")
v = _re(_item("needs a real device or live input (android), which a session cannot drive"), _iss("Android: nav"))
check(v.state == reclassify.KEEP, "history never infers proof: a recorded device reason is never cleared")
v = _re(_item("a hand-written reason", proof=()), _iss())
check(v.state == reclassify.KEEP and v.kept == ["a hand-written reason"], "hand-written text is never re-derived")
v = _re(_item("needs a real device or live input (mic), which a session cannot drive", proof=()), _iss("Mic: tune"))
check(v.state == reclassify.UNKNOWN, "a rule reason with no PR to re-read is unknown, not cleared")
v = _re(_item("", block_=False), _iss())
check(v.state == reclassify.UNKNOWN, "an item with no block is unknown, not cleared")
# A criterion may itself hold "; ": the gap stays one reason, so its lane-provable half cannot escape the rule.
_semi = rule.GAP_PREFIX + " a real drag from the file manager; the tests dispatch synthetic drag events, because it needs " \
    + rule.OWNER_CLASSES["device"]
check(reclassify._split(_semi) == [_semi], f"a gap whose criterion holds '; ' is one reason, got {reclassify._split(_semi)}")
v = _re(_item(_semi), _iss())
check(v.state == reclassify.CLEAR and v.dropped == ["lane-provable"],
      f"a gap with '; ' in its criterion is judged whole and clears when lane-provable, got {v}")
_two = "; ".join([rule.gap_reason("device", "the mic level moves"), rule.gap_reason("owner-account", "the owner signs in")])
check(len(reclassify._split(_two)) == 2, f"two joined gaps still split into two reasons, got {reclassify._split(_two)}")


# ---- CLI against a fake gh ----

class FakeGh:
    def __init__(self, issue=None, files="", fail=None):
        self.calls = []
        self.issue = issue or {}
        self.files = files
        self.fail = fail or ()
        self.comments = []
        self.pr_body = ""

    def __call__(self, args):
        args = list(args)
        self.calls.append(args)
        key = " ".join(args[:2])
        if any(f in key for f in self.fail):
            raise github.GhError(f"boom: {key}")
        if key.startswith("issue view"):
            return json.dumps(self.issue)
        if key.startswith("api --paginate"):
            return self.files
        if key.startswith("api repos/") and "pulls/" in args[1]:
            return self.pr_body
        if key.startswith("issue comment"):
            path = args[args.index("--body-file") + 1]
            self.comments.append(Path(path).read_text(encoding="utf-8"))
        if key.startswith("issue list"):
            return json.dumps([{"number": 5, "title": "t", "state": "CLOSED", "url": "u",
                                "labels": [], "comments": [{"body": self.issue.get("_block", "")}]}])
        return ""

    def writes(self):
        return [c for c in self.calls if c[:2] in (["issue", "edit"], ["issue", "comment"], ["label", "create"])]


def run(argv, fake):
    original = github._gh
    github._gh = fake
    out = io.StringIO()
    try:
        with contextlib.redirect_stdout(out):
            code = cli.main(argv)
    finally:
        github._gh = original
    return code, out.getvalue()


def issue(labels=("bug",), title="Fix crash", body="", comments=()):
    return {"number": 7, "title": title, "body": body, "state": "CLOSED", "url": "u",
            "labels": [{"name": n} for n in labels], "comments": [{"body": c} for c in comments],
            "closedByPullRequestsReferences": []}


fake = FakeGh(issue(), "modified\tsrc/app.py\n")
code, out = run(["finish", "demo#7", "--pr", "9", "--verified", "yes"], fake)
check(code == 0 and "OWNER_CHECK=none" in out and not fake.writes(), f"verified bug: none, no writes ({code}, {out})")

fake = FakeGh(issue(), "modified\tsrc/app.py\n")
code, out = run(["finish", "demo#7", "--pr", "9", "--verified", "scheduled"], fake)
check(code == 0 and "SCHEDULED_READ=chief" in out and "OWNER_CHECK=none" in out and not fake.writes(),
      f"a criterion only a scheduled run shows: none, the chief reads it ({code}, {out})")

for argv, what in (([], "no --verified"), (["--verified", "no"], "no with no gap"),
                  (["--verified", "no", "--gap", "looks:fine"], "an unknown class"),
                  (["--verified", "no", "--gap", "device:"], "a class with no criterion"),
                  (["--verified", "yes", "--gap", "device:x"], "a gap with yes")):
    fake = FakeGh(issue(), "modified\tsrc/app.py\n")
    code, out = run(["finish", "demo#7", "--pr", "9", *argv, "--try", "open it"], fake)
    check(code == 2 and "OWNER_CHECK=refused APPLIED=no" in out and not fake.calls,
          f"{what}: refused (exit 2) before any read or write ({code}, {out})")

fake = FakeGh(issue(), "modified\tsrc/app.py\n")
code, out = run(["finish", "demo#7", "--pr", "9", "--verified", "no", "--gap", "device:the mic level moves",
                 "--try", "open it", *STEP, "--proof", "https://a"], fake)
check(code == 1 and "APPLIED=yes label=needs-validation" in out, f"required + try: marked ({code}, {out})")
check([c[:2] for c in fake.writes()] == [["label", "create"], ["issue", "comment"], ["issue", "edit"]],
      f"label ensured, the block posted, then the label applied: {fake.writes()}")
posted = block.parse_block(fake.comments[0])
check(posted["proof"] == ["https://github.com/ferraroroberto/demo/pull/9", "https://a"],
      f"the PR url leads the proof list, got {posted['proof']}")
check(posted["reason"] == rule.gap_reason("device", "the mic level moves") and posted["try"] == "open it",
      f"the named gap and try land in the block, got {posted}")

own = block.format_block(block.VALIDATE_AFTER, "the lane could not verify the work in its own session", "t",
                         ["https://github.com/ferraroroberto/demo/pull/9"], "2026-11-06")
fake = FakeGh(issue(labels=("chore", "needs-validation"), comments=(own,)), "modified\tsrc/app.py\n")
code, out = run(["finish", "demo#7", "--pr", "9", "--verified", "yes"], fake)
edit = next((c for c in fake.calls if c[:2] == ["issue", "edit"]), [])
check(code == 0 and "OWNER_CHECK=none" in out and "RETRACTED=yes label=needs-validation" in out
      and "--remove-label" in edit and block.parse_block(fake.comments[0])["kind"] == block.CLEARED,
      f"a none re-run for the same PR removes the label its earlier finish added ({code}, {out})")
other = block.format_block(block.VALIDATE_AFTER, "hand", "t", ["https://github.com/ferraroroberto/demo/pull/3"])
for comments, what in (((other,), "another PR's block"), ((), "a bare label with no block")):
    fake = FakeGh(issue(labels=("chore", "needs-validation"), comments=comments), "modified\tsrc/app.py\n")
    code, out = run(["finish", "demo#7", "--pr", "9", "--verified", "yes"], fake)
    check(code == 0 and "RETRACTED" not in out and not fake.writes(), f"{what} is left for the Board ({code}, {out})")
fake = FakeGh(issue(labels=("chore", "needs-validation"), comments=(own,)), "modified\tsrc/app.py\n",
              fail=("issue edit",))
code, out = run(["finish", "demo#7", "--pr", "9", "--verified", "yes"], fake)
check(code == 3 and "RETRACTED=unknown" in out, f"a retract that does not land is unknown ({code}, {out})")

already = block.format_block(block.VALIDATE_AFTER, "r", "t")
fake = FakeGh(issue(labels=("bug", "needs-validation"), comments=(already,)), "")
code, out = run(["finish", "demo#7", "--pr", "9", "--verified", "no", "--gap", "physical:x", "--try", "x"], fake)
check(code == 1 and "APPLIED=already" in out and not fake.writes(), "an already-marked issue is not marked twice")

fake = FakeGh(issue(), "", fail=("api --paginate",))
code, out = run(["finish", "demo#7", "--pr", "9", "--verified", "yes"], fake)
check(code == 3 and out.startswith("OWNER_CHECK=unknown"), f"an unreadable PR is unknown, never none ({code}, {out})")

fake = FakeGh(issue(), "", fail=("issue comment",))
code, out = run(["finish", "demo#7", "--pr", "9", "--verified", "no", "--gap", "physical:x", "--try", "x", *STEP], fake)
check(code == 3 and "did not land" in out, f"a write that fails is unknown, not marked ({code}, {out})")

gate_block = block.format_block(block.BEFORE_START, "needs the tower mic plugged in", "plug it in, answer yes")
code, out = run(["gate", "demo#7"], FakeGh(issue(labels=("enhancement", "needs-owner"), comments=(gate_block,))))
check(code == 1 and "OWNER_GATE=blocked reason=needs the tower mic plugged in" in out and "TRY=plug it in" in out,
      f"gate blocks with reason and try ({code}, {out})")
code, out = run(["gate", "demo#7"], FakeGh(issue(labels=("enhancement", "needs-owner"))))
check(code == 1 and "no owner-check block" in out, "a bare needs-owner label still blocks")
code, out = run(["gate", "demo#7"], FakeGh(issue(labels=("enhancement",))))
check(code == 0 and out.strip() == "OWNER_GATE=clear", "no label: clear")
code, out = run(["gate", "demo#7"], FakeGh(fail=("issue view",)))
check(code == 3 and out.startswith("OWNER_GATE=unknown"), "an unreadable issue is unknown at the gate")

fake = FakeGh(issue(labels=("needs-owner", "bug")))
code, out = run(["clear", "demo#7", "--answer", "done, plugged in"], fake)
edit = next(c for c in fake.calls if c[:2] == ["issue", "edit"])
check(code == 0 and "removed=needs-owner" in out and "--remove-label" in edit, f"clear drops the label ({out})")
check(block.parse_block(fake.comments[0])["answer"] == "done, plugged in", "clear posts the answer")

fake = FakeGh()
code, out = run(["mark", "demo#7", "--kind", "before-start", "--reason", "r", "--try",
                 "plug the tower mic in, then answer yes on the Board", *STEP, "--related", "#8"], fake)
check(code == 0 and "MARKED=demo#7 label=needs-owner" in out, f"mark applies the kind's label ({out})")
for vague in ("t", "TBD", "see the issue", "decide which way"):
    fake = FakeGh()
    code, out = run(["mark", "demo#7", "--kind", "before-start", "--reason", "r", "--try", vague, *STEP], fake)
    check(code == 2 and out.startswith("MARKED=refused") and not fake.calls,
          f"a before-start mark with no concrete owner action ({vague!r}) is refused ({code}, {out})")
fake = FakeGh()
code, out = run(["mark", "demo#7", "--kind", "validate-after", "--reason", "r", "--try", "t", *STEP], fake)
check(code == 0, "the concrete-action bar is for before-start marks only")
# "ask <someone>" alone says nothing, whoever it names; inside a concrete step it is just words.
for ask in ("ask the owner", "Ask someone."):
    check(block.vague_text(ask) is not None, f"{ask!r} is a placeholder")
check(block.vague_text("ask the owner which mic is plugged in") is None, "a sentence that opens with ask is not one")

with tempfile.TemporaryDirectory() as tmp:
    draft = Path(tmp) / "draft.md"
    draft.write_text("What & why\n", encoding="utf-8")
    code, out = run(["classify", "--body-file", str(draft), "--title", "Dictation: x", "--label", "enhancement"], FakeGh())
    check(code == 1 and "OWNER_CHECK=required" in out and "REASON=" in out, f"classify on a draft ({out})")
    code, out = run(["classify", "--body-file", str(Path(tmp) / "missing.md")], FakeGh())
    check(code == 3 and "OWNER_CHECK=unknown" in out, "an unreadable draft is unknown")

listed = FakeGh(issue())
listed.issue["_block"] = block.format_block(block.VALIDATE_AFTER, "why", "try it", ["https://p"], "2026-11-01")
original = github._gh
github._gh = listed
try:
    result = github.list_items(["demo"])
finally:
    github._gh = original
kinds = sorted(it["kind"] for it in result["items"])
check(kinds == [block.BEFORE_START, block.VALIDATE_AFTER] and result["unknown"] == [], f"one item per label, got {result}")
va = next(it for it in result["items"] if it["kind"] == block.VALIDATE_AFTER)
nb = next(it for it in result["items"] if it["kind"] == block.BEFORE_START)
check(va["reason"] == "why" and va["proof"] == ["https://p"], "the matching block fills the item")
check(nb["block"] is False and nb["reason"] == "", "a block of another kind is never borrowed")


def _row(number, try_text, kind=block.VALIDATE_AFTER):
    text = block.format_block(kind, "why", try_text, ["https://p"], "2026-11-0" + str(number % 9 + 1))
    return {"number": number, "title": f"t{number}", "state": "CLOSED", "url": "u", "labels": [],
            "comments": [{"body": text}]}


class FlowFake(FakeGh):
    """Three validate-after issues: two share one --try text, one differs."""

    def __call__(self, args):
        args = list(args)
        if args[:2] == ["issue", "list"]:
            if args[args.index("--label") + 1] != "needs-validation":
                return "[]"
            return json.dumps([_row(5, "archive one mail in Outlook"), _row(6, "archive one mail in Outlook"),
                               _row(8, "something else")])
        return super().__call__(args)


fake = FlowFake(issue(labels=("bug", "needs-validation"), comments=(_row(5, "archive one mail in Outlook")
                                                                   ["comments"][0]["body"],)))
code, out = run(["list", "--repo", "demo", "--json"], fake)
listed_items = json.loads(out)["items"]
refs = sorted(it["ref"] for it in listed_items)
merged = next((it for it in listed_items if it.get("merged")), {})
check(len(listed_items) == 2 and refs[1] == "demo#8" and merged.get("merged") in (["demo#5"], ["demo#6"]),
      f"identical --try in one repo merges into one Board line naming the other ref, got {listed_items}")
merged_away = github.merge_same_try([{"repo": "a", "ref": "a#1", "kind": "validate-after", "try": "x"},
                                     {"repo": "b", "ref": "b#1", "kind": "validate-after", "try": "x"},
                                     {"repo": "a", "ref": "a#2", "kind": "validate-after", "try": ""},
                                     {"repo": "a", "ref": "a#3", "kind": "validate-after", "try": ""}])
check(len(merged_away) == 4, f"other repos and empty --try never merge, got {merged_away}")
code, out = run(["clear", "demo#5", "--answer", "validated by owner"], fake)
edited = sorted(c[2] for c in fake.calls if c[:2] == ["issue", "edit"])
check(code == 0 and edited == ["5", "6"] and "also=demo#6" in out,
      f"clearing one merged line clears its siblings with the same --try ({code}, {out}, {edited})")

github._gh = FakeGh(fail=("issue list",))
try:
    result = github.list_items(["demo"])
finally:
    github._gh = original
check(result["items"] == [] and result["unknown"][0]["repo"] == "demo", "an unreadable repo is unknown, never empty")

class DisabledIssues(FakeGh):
    def __call__(self, args):
        if list(args[:2]) == ["issue", "list"]:
            raise github.GhError("the 'ferraroroberto/demo' repository has disabled issues")
        return super().__call__(args)


github._gh = DisabledIssues()
try:
    result = github.list_items(["demo"])
    closed_rows = github.closed_issues("demo")
finally:
    github._gh = original
check(result == {"items": [], "unknown": []} and closed_rows == [],
      f"a repo with Issues switched off holds no items and is not unknown, got {result}")

# ---- reclassify command ----

class ReclassFake(FakeGh):
    """One labelled backfill-only issue, plus one still-firing hand-written one."""

    def __call__(self, args):
        args = list(args)
        if args[:2] == ["issue", "list"]:
            label = args[args.index("--label") + 1]
            if label != "needs-validation":
                return "[]"
            rows = []
            for number, reason in ((5, backfill.BACKFILL_REASON), (6, "a hand-written reason")):
                text = block.format_block(block.VALIDATE_AFTER, reason, "t", ["https://github.com/ferraroroberto/demo/pull/9"],
                                          "2026-11-01")
                rows.append({"number": number, "title": "Lock out", "state": "CLOSED", "url": "u",
                             "labels": [], "comments": [{"body": text}]})
            return json.dumps(rows)
        return super().__call__(args)


fake = ReclassFake(issue(labels=("enhancement", "needs-validation")))
code, out = run(["reclassify", "--repo", "demo"], fake)
check(code == 0 and "RECLASS would-clear demo#5" in out and "RECLASS keep demo#6" in out
      and "RECLASSIFY=dry-run before=2 clear=1 keep=1 unknown=0" in out and not fake.writes(),
      f"a dry run counts and writes nothing ({code}, {out})")
fake = ReclassFake(issue(labels=("enhancement", "needs-validation")))
code, out = run(["reclassify", "--repo", "demo", "--apply"], fake)
cleared = block.parse_block(fake.comments[0]) if fake.comments else {}
check(code == 0 and "RECLASSIFY=applied before=2 clear=1 keep=1" in out and cleared.get("kind") == block.CLEARED
      and "back-fill-only" in cleared.get("answer", "") and len(fake.comments) == 1,
      f"apply clears with a public-safe cleared block ({code}, {out}, {fake.comments})")


# ---- a label never lands without a readable note ----

fake = FakeGh(issue(), "", fail=("issue comment",))
code, out = run(["mark", "demo#7", "--kind", "validate-after", "--reason", "r", "--try", "open it", *STEP], fake)
check(code == 3 and not any(c[:2] == ["issue", "edit"] for c in fake.calls),
      f"a note that does not land leaves no label behind ({code}, {fake.calls})")
fake = FakeGh(issue())
code, out = run(["mark", "demo#7", "--kind", "validate-after", "--reason", "r", "--try", "open it", *STEP], fake)
check([c[:2] for c in fake.writes()] == [["label", "create"], ["issue", "comment"], ["issue", "edit"]],
      f"the note is posted before the label is applied: {fake.writes()}")
for field, argv in (("reason", ["--reason", "  ", "--try", "open it on the tower"]),
                    ("try", ["--reason", "r", "--try", " "])):
    for kind in (block.VALIDATE_AFTER, block.BEFORE_START):
        fake = FakeGh(issue())
        code, out = run(["mark", "demo#7", "--kind", kind, *argv], fake)
        check(code == 2 and out.startswith("MARKED=refused") and field in out and not fake.calls,
              f"a {kind} mark with an empty {field} is refused before any write ({code}, {out})")


class RepairFake(FakeGh):
    """Labelled issues, per number: 5 no note, 6 a readable note, 8 needs-owner with no note and no checklist,
    9 a stale cleared note whose closing PR lists a step."""

    ISSUES = {
        5: ("needs-validation", "Intro\n\n## Acceptance criteria\n\n- [x] done thing\n- [ ] open the export page\n"
                                "- [ ] check the totals column\n", ()),
        6: ("needs-validation", "", (block.format_block(block.VALIDATE_AFTER, "why", "try it", (), "2026-11-01"),)),
        8: ("needs-owner", "No checklist here.", ()),
        9: ("needs-validation", "Plain body", (block.format_block(block.CLEARED, "answered", "", (), "2026-11-01",
                                                                  answer="ok"),)),
    }

    def __call__(self, args):
        args = list(args)
        key = " ".join(args[:2])
        if key.startswith(("issue list", "issue view")) or (key.startswith("api repos/") and "pulls/" in args[1]):
            self.calls.append(args)
        if key.startswith("issue list"):
            label = args[args.index("--label") + 1]
            return json.dumps([
                {"number": n, "title": f"t{n}", "state": "CLOSED", "url": "u", "labels": [],
                 "comments": [{"body": c} for c in comments]}
                for n, (lab, _body, comments) in self.ISSUES.items() if lab == label])
        if key.startswith("issue view"):
            number = int(args[2])
            lab, body, comments = self.ISSUES[number]
            data = issue(labels=("bug", lab), body=body, comments=comments)
            data["number"] = number
            if number == 9:
                data["closedByPullRequestsReferences"] = [{"url": "https://github.com/ferraroroberto/demo/pull/40"}]
            return json.dumps(data)
        if key.startswith("api repos/") and "pulls/" in args[1]:
            return "Summary\n\n- [ ] press Play once on the phone\n"
        return super().__call__(args)


fake = RepairFake()
code, out = run(["repair", "--repo", "demo"], fake)
check(code == 3 and "REPAIR planned demo#5" in out and "REPAIR planned demo#9" in out
      and "REPAIR unbuildable demo#8" in out and "demo#6" not in out
      and "REPAIR=dry-run before=3 repairable=2 unbuildable=1 unknown=0" in out and not fake.writes(),
      f"a dry run lists the unreadable items and writes nothing ({code}, {out})")
fake = RepairFake()
code, out = run(["repair", "--repo", "demo", "--apply"], fake)
notes = {int(c[2]): block.parse_block(fake.comments[i]) for i, c in
         enumerate(c for c in fake.calls if c[:2] == ["issue", "comment"])}
check(code == 3 and "REPAIR=applied before=3 repairable=2 unbuildable=1 unknown=0" in out and sorted(notes) == [5, 9]
      and not any(c[:2] == ["issue", "edit"] for c in fake.calls),
      f"apply writes a note on each buildable item and never touches a label or the unbuildable one ({code}, {out})")
check(notes[5]["kind"] == block.VALIDATE_AFTER and notes[5]["try"] == "open the export page; check the totals column"
      and notes[5]["reason"] == repair.REPAIR_REASON,
      f"the note's try comes from the issue's unticked acceptance items, got {notes[5]}")
check(notes[9]["try"].startswith("press Play once on the phone"),
      f"with no issue checklist the closing PR's unticked items are used, got {notes[9]}")
fake = RepairFake()
code, out = run(["repair", "--repo", "demo", "--apply"], fake)
check(github.OWNER in " ".join(fake.calls[0]) and "REPAIR=applied" in out, "repair addresses the fleet owner's repo")
check(repair.unticked("- [ ] a\n  * [ ] b\n- [x] c\n- [ ]\nno list") == ["a", "b"], "only unticked checklist lines are read")


# ---- ref parsing: bare and owner-qualified ----

for sub, extra in (("gate", []), ("mark", ["--kind", "validate-after", "--reason", "r", "--try", "open it on the tower", *STEP]),
                   ("clear", ["--answer", "ok"])):
    for ref in ("demo#7", f"{github.OWNER}/demo#7"):
        fake = FakeGh(issue(labels=("enhancement",)))
        code, out = run([sub, ref, *extra], fake)
        repos = [c[c.index("--repo") + 1] for c in fake.calls if "--repo" in c]
        check(repos and set(repos) == {f"{github.OWNER}/demo"},
              f"{sub} {ref}: gh is addressed as {github.OWNER}/demo, got {fake.calls} ({code}, {out})")
        check("could not read" not in out, f"{sub} {ref}: no read failure ({out})")

fake = FakeGh(issue(), "modified\tsrc/app.py\n")
code, out = run(["finish", f"{github.OWNER}/demo#7", "--pr", "9", "--verified", "yes"], fake)
check(code == 0 and "OWNER_CHECK=none" in out and all(
        c[c.index("--repo") + 1] == f"{github.OWNER}/demo" for c in fake.calls if "--repo" in c),
      f"finish takes the qualified ref too ({code}, {out}, {fake.calls})")

for bad in ("demo", "demo#", "#7", "demo#x", "a/b/demo#7", "/demo#7", f"{github.OWNER}/#7"):
    try:
        cli._ref(bad)
    except cli.argparse.ArgumentTypeError as exc:
        check("<repo>#<N>" in str(exc) and "<owner>/<repo>#<N>" in str(exc),
              f"malformed {bad!r} names both accepted forms, got {exc}")
    else:
        check(False, f"malformed {bad!r} must be rejected")
try:
    cli._ref("someone-else/demo#7")
except cli.argparse.ArgumentTypeError as exc:
    check("someone-else" in str(exc) and github.OWNER in str(exc), f"a foreign owner is its own error, got {exc}")
else:
    check(False, "a foreign owner must be rejected, not silently re-owned")
check(cli._ref(f"{github.OWNER}/demo#7") == ("demo", 7) and cli._ref("demo#7") == ("demo", 7),
      "both forms parse to the same bare (repo, number)")

# ---- the exact step: run lines and expect (fleet-config#2291) ----

_RUN = [{"where": "terminal", "text": 'python -m x --name "two  spaces"  C:\\a_b\\*c*'},
        {"where": "phone", "text": "https://host/app#devices"},
        {"where": "elevated", "text": "Write-Output `date`"}]
text = block.format_block(block.BEFORE_START, "r", "t", (), "2026-11-01", run=_RUN, expect="the panel shows green")
parsed = block.parse_block(text)
check(parsed["run"] == _RUN and parsed["expect"] == "the panel shows green",
      f"run lines round-trip with their own spacing and backticks, one line each, got {parsed}")
check(sum(line.startswith("- run: ") for line in text.splitlines()) == 3, f"one '- run:' line per command: {text}")
old = block.parse_block(f"{block.MARKER}\n**Owner check: validate after**\n\n- kind: validate-after\n- try: use it\n")
check(old["run"] == [] and old["expect"] == "" and old["try"] == "use it", f"the old note shape still reads, got {old}")

check(step.parse_run("plain terminal: .\\setup.bat -InPlace -WhatIf")
      == {"where": "terminal", "text": ".\\setup.bat -InPlace -WhatIf"}, "the long where names are accepted")
for good in ("terminal: start tray.bat", "terminal: python scripts/fleet_password.py --dry-run", "elevated: sc.exe query w32time", "browser: https://localhost:8445/board",
             "browser: localhost:8445", "phone: Home Automation > Devices > Blinds", "screen: Overmark tray menu"):
    try:
        step.parse_run(good)
    except ValueError as exc:
        check(False, f"a concrete run {good!r} is accepted, got {exc}")
for bad in ("tray.bat --restart", "cmd: tray.bat", "terminal:", "terminal: tbd",
            "terminal: run the documented elevated command", "elevated: the usual restart command",
            "terminal: see the issue", "screen: follow docs/room-polls.md", "terminal: setup.bat -MigrateFrom <old folder>",
            "terminal: Get-Item …", "terminal: Open the app and look", "terminal: tray.bat\nsetup.bat",
            "browser: the settings page", "phone: Settings", "terminal: set BOT_TOKEN=123456:abcdef"):
    try:
        step.parse_run(bad)
        check(False, f"vague run {bad!r} must be refused")
    except ValueError:
        pass
for bad in ("", "works", "it works as expected", "see the docs for the result"):
    check(step.expect_problem(bad) is not None, f"vague expect {bad!r} must be refused")
for fine in ("a toast shows the message id", "the pill is at the same screen position",
             "the issues page lists the new row"):
    check(step.expect_problem(fine) is None, f"a concrete expect {fine!r} passes")

_BAD_STEPS = (
    (["--expect", "the tray icon comes back"], "--run"),
    (["--run", "terminal: tray.bat --restart"], "--expect"),
    (["--run", "terminal: run the documented command", "--expect", "the tray icon comes back"], "documented"),
    (["--run", "terminal: tray.bat --restart", "--expect", "it works"], "--expect"),
)
for argv, named in _BAD_STEPS:
    fake = FakeGh(issue())
    code, out = run(["mark", "demo#7", "--kind", "validate-after", "--reason", "r", "--try", "open it", *argv], fake)
    check(code == 2 and out.startswith("MARKED=refused") and named in out and not fake.calls,
          f"mark without an exact step is refused before any write ({argv}, {code}, {out})")
    fake = FakeGh(issue(), "modified\tsrc/app.py\n")
    code, out = run(["finish", "demo#7", "--pr", "9", "--verified", "no", "--gap", "device:the mic level moves",
                     "--try", "open it", *argv], fake)
    check(code == 2 and "OWNER_CHECK=required APPLIED=no" in out and named in out and not fake.writes(),
          f"finish without an exact step writes nothing ({argv}, {code}, {out})")
    fake = FakeGh(issue())
    code, out = run(["amend", "demo#7", *argv], fake)
    check(code == 2 and out.startswith("AMENDED=refused") and not fake.calls, f"amend is refused too ({code}, {out})")
fake = FakeGh(issue())
code, out = run(["mark", "demo#7", "--kind", "validate-after", "--reason", "r",
                 "--try", "follow the documented command", *STEP], fake)
check(code == 2 and "--try" in out and not fake.calls, f"a try that sends him elsewhere is refused ({code}, {out})")

_OLD = block.format_block(block.BEFORE_START, "why", "sign up", ["https://p"], "2026-10-01", related=["demo#2"])
fake = FakeGh(issue(labels=("needs-owner",), comments=(_OLD,)))
code, out = run(["amend", "demo#7", "--run", "browser: https://example.com/signup",
                 "--expect", "the account page opens"], fake)
posted = block.parse_block(fake.comments[0]) if fake.comments else {}
check(code == 0 and "AMENDED=demo#7" in out and posted["run"] == [{"where": "browser", "text": "https://example.com/signup"}]
      and (posted["kind"], posted["reason"], posted["try"], posted["since"], posted["proof"], posted["related"])
      == (block.BEFORE_START, "why", "sign up", "2026-10-01", ["https://p"], ["demo#2"])
      and [c[:2] for c in fake.writes()] == [["issue", "comment"]],
      f"amend adds the step and keeps the note's own fields and labels ({code}, {out}, {posted})")
fake = FakeGh(issue(labels=("needs-owner",), comments=(posted and fake.comments[0],)))
code, out = run(["gate", "demo#7"], fake)
check(code == 1 and "RUN=browser: https://example.com/signup" in out and "EXPECT=the account page opens" in out,
      f"gate prints the step ({code}, {out})")
for stale in (issue(labels=("bug",), comments=(_OLD,)), issue(labels=("needs-owner",))):
    fake = FakeGh(stale)
    code, out = run(["amend", "demo#7", *STEP], fake)
    check(code == 2 and "AMENDED=refused" in out and not fake.writes(), f"amend needs an open note ({code}, {out})")

# classify asks for the step and refuses a vague one.
with tempfile.TemporaryDirectory() as tmp:
    draft = Path(tmp) / "body.md"

    def classify(text):
        draft.write_text(text, encoding="utf-8")
        return run(["classify", "--body-file", str(draft), "--title", "Mic: needs two taps", "--label", "bug"], FakeGh())

    head = "**Owner validation:** required — mic; try: tap the mic once\n"
    code, out = classify(head)
    check(code == 1 and "ASK=" in out, f"a required draft with no step is asked for it ({code}, {out})")
    code, out = classify(head + "- run: phone: https://host/app\n- expect: `the level meter moves`\n")
    check(code == 1 and "ASK=" not in out, f"a draft with a concrete step is not asked ({code}, {out})")
    for bad in ("**Owner validation:** required — mic; try: run the documented command\n",
                head + "- run: terminal: see the issue\n- expect: the level meter moves\n",
                head + "- run: phone: https://host/app\n- expect: works\n"):
        code, out = classify(bad)
        check(code == 2 and "OWNER_CHECK=refused" in out, f"a vague draft step is refused ({bad!r}, {code}, {out})")
    code, out = classify("Steps:\nrun: see the issue\n")
    check(code != 2, f"a run: line outside the owner block is not the owner's ({code}, {out})")


# ---- list repairs what it reads, and names what it cannot ----

fake = RepairFake()
code, out = run(["list", "--repo", "demo", "--json"], fake)
by_number = {it["number"]: it for it in json.loads(out)["items"]}
check(code == 0 and sorted(int(c[2]) for c in fake.calls if c[:2] == ["issue", "comment"]) == [5, 9]
      and not any(c[:2] == ["issue", "edit"] for c in fake.calls), f"list writes the missing notes itself ({code})")
check(by_number[5]["block"] and by_number[5]["note"] == github.NOTE_NO_RUN and by_number[5]["run"] == []
      and by_number[5]["try"] == "open the export page; check the totals column",
      f"a repaired item shows at once, still without a run, got {by_number[5]}")
check(by_number[8]["note"] == github.NOTE_UNREPAIRABLE and "concrete owner action" in by_number[8]["note_problem"]
      and not by_number[8]["block"], f"an unrepairable item is its own state with why, got {by_number[8]}")
fake = RepairFake()
code, out = run(["list", "--repo", "demo", "--no-repair"], fake)
check(code == 0 and not fake.writes() and "note=missing" in out, f"--no-repair only reads ({code}, {out})")


class HealDown(RepairFake):
    def __call__(self, args):
        if list(args[:2]) == ["issue", "view"]:
            raise github.GhError("boom")
        return super().__call__(args)


code, out = run(["list", "--repo", "demo", "--json"], HealDown())
check(code == 3 and {it["note"] for it in json.loads(out)["items"] if not it["block"]} == {github.NOTE_UNKNOWN},
      f"a repair GitHub did not answer is unknown, never unrepairable ({out})")

check_both_labels(check, run, FakeGh, issue)
check_cross_repo(check, run, FakeGh, issue, STEP)
check_new_view(check, run, FakeGh, issue)
check_note_kind(check, run, FakeGh, issue, STEP)
check_lane_steps(check, run, FakeGh, issue, STEP)
check_board_answer(check, run, FakeGh, issue)

_same = [{"repo": "a", "ref": f"a#{n}", "kind": "validate-after", "try": "x", "expect": "y",
          "run": [{"where": "terminal", "text": text}]} for n, text in ((1, "one"), (2, "two"), (3, "one"))]
merged_steps = github.merge_same_try(_same)
check([it["ref"] for it in merged_steps] == ["a#1", "a#2"] and merged_steps[0]["merged"] == ["a#3"],
      f"items with a different command never merge into one line, got {merged_steps}")

# ---- a note never spells out a machine path (fleet-config#2294) ----

for good in ("terminal: <root>\\demo\\tray.bat --restart", "terminal: notepad %USERPROFILE%\\notes.txt",
             "browser: https://localhost:8445/board"):
    try:
        step.parse_run(good)
    except ValueError as exc:
        check(False, f"a placeholder path or URL {good!r} is accepted, got {exc}")
_PATH_STEPS = (
    ["--run", "terminal: Q:\\fleet\\demo\\tray.bat --restart", "--expect", "the tray icon comes back"],
    ["--run", "terminal: pushd q:/fleet/demo", "--expect", "the tray icon comes back"],
    ["--run", "screen: open file:///Q:/fleet/page.html", "--expect", "the tray icon comes back"],
    [*STEP, "--try", "open Q:\\fleet\\demo and look"],
    ["--run", "terminal: tray.bat --restart", "--expect", "a file appears under Q:\\fleet\\demo"],
)
for argv in _PATH_STEPS:
    fake = FakeGh(issue())
    code, out = run(["mark", "demo#7", "--kind", "validate-after", "--reason", "r", "--try", "open it", *argv], fake)
    check(code == 2 and out.startswith("MARKED=refused") and "<root>" in out and "%USERPROFILE%" in out
          and not fake.calls, f"mark refuses a drive-letter path and names the placeholders ({argv}, {code}, {out})")

_h.report_and_exit("test_owner_check")
