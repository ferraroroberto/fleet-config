"""Tests for hooks/private_names/: a public GitHub post may not name a private repo.

Name matching (whole words only, plain-word names qualified), reading `gh` posts out of a
command (target repo, inline text, body files, bodies the shell builds), the listing
cache (expiry, refresh, every unreadable answer staying unknown), and the refusal texts.
Every repo name is synthetic and no `gh` runs: `_lib.run_gh` is replaced.

Run: E:/sample/fleet-config/.venv/Scripts/python.exe tests/unit/hooks/test_private_names.py
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent.parent.parent
sys.path.insert(0, str(REPO / "hooks"))
import _lib  # noqa: E402
import secret_scan_guard  # noqa: E402
from private_names import listing, posts, rule  # noqa: E402

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

sys.path.insert(0, str(REPO / "tests" / "_lib"))
from check_harness import CheckHarness  # noqa: E402
from git_fixtures import init_repo  # noqa: E402
from throwaway_dir import remove_dir  # noqa: E402

_h = CheckHarness()
check = _h.check

GARDEN, NOTES = "acme/secret-garden", "acme/notes"
PRIVATE = frozenset({GARDEN, NOTES})

# ---- named_repos: whole words, and plain-word names only when qualified ----
for text, want in [
    ("behind: secret-garden", {GARDEN}),
    ("SECRET-GARDEN, widget", {GARDEN}),
    ("`secret-garden`.", {GARDEN}),
    ("acme/secret-garden", {GARDEN}),
    ("secret-garden#12", {GARDEN}),
    ("https://github.com/acme/secret-garden.git", {GARDEN}),
    ("E:/sample/secret-garden/app.py", {GARDEN}),
    (r"E:\sample\secret-garden-wt-12\app.py", {GARDEN}),
    ("secret-garden-tools and my-secret-garden", set()),
    ("the secret garden", set()),
    ("secret-garden.com and secret-garden.py", set()),
    ("notes on the release", set()),
    ("acme/notes and widget", {NOTES}),
    ("fixed in notes#3", {NOTES}),
    ("secret-garden and acme/notes", {GARDEN, NOTES}),
]:
    got = rule.named_repos(text, PRIVATE)
    check(got == want, f"named_repos({text!r}) finds {len(want)}, got {sorted(got)}")
check(rule.named_repos("secret-garden", PRIVATE, ["Secret-Garden"]) == set(), "an allowed name is prose on its own")
check(rule.named_repos("acme/secret-garden", PRIVATE, ["secret-garden"]) == {GARDEN},
      "an allowed name still counts when qualified")


def drive(cmd: str, cwd: Path, private=PRIVATE, why: str = "") -> str:
    with mock.patch.object(listing, "private_repos", return_value=(private, why)), \
            mock.patch.object(rule, "_settings", return_value=(True, ())):
        return rule.refusal(cmd, cwd, secret_scan_guard.read_body) or ""


tmp = Path(tempfile.mkdtemp(prefix="private_names_"))
public_repo, private_repo = init_repo(), init_repo()
try:
    for repo, slug in ((public_repo, "acme/widget"), (private_repo, GARDEN)):
        subprocess.run(["git", "-C", str(repo), "remote", "add", "origin", f"https://github.com/{slug}.git"],
                       check=True, capture_output=True)
    naming, clean = tmp / "naming.md", tmp / "clean.md"
    naming.write_text("table\n| secret-garden | x |\n", encoding="utf-8")
    clean.write_text("2 private repos\n", encoding="utf-8")
    payload = tmp / "input.json"
    payload.write_text(json.dumps({"body": "list:\nsecret-garden"}), encoding="utf-8")
    n, c = naming.as_posix(), clean.as_posix()
    pub, priv = public_repo.as_posix(), private_repo.as_posix()

    # ---- the target: origin, -R, a URL, GH_REPO, a followed cd, or unknown ----
    refused = [
        f"gh issue comment 5 --body-file {n}",
        f'cd "{priv}" && gh issue comment 5 -R acme/widget --body-file {n}',
        f"cd {pub}; gh pr edit 5 --body-file {n}",
        f"cd $SOMEWHERE_UNSET && gh issue comment 5 --body-file {n}",
        f"gh issue comment 5 -R $UNSET_REPO --body-file {n}",
        f"gh -R acme/widget issue comment 5 --body-file={n}",
        f"gh issue comment https://github.com/acme/widget/issues/5 -F{n}",
        f"GH_REPO=acme/widget gh issue comment 5 --body-file {n}",
        f"gh issue comment 5 -R {GARDEN} --body-file {n} && gh issue comment 6 -R acme/widget --body-file {n}",
        f"gh api repos/{{owner}}/{{repo}}/issues/5/comments -F body=@{n}",
        f"gh api -X PATCH /repos/acme/widget/pulls/5 --input {payload.as_posix()}",
        # ---- the text: titles, multi-line values, variables, and bodies the shell builds ----
        "gh issue create --title 'port secret-garden' --body x",
        "gh issue comment 5 --body \"line one\nsecret-garden\"",
        f'F="{n}"\ngh issue comment 5 --body-file "$F"',
        f'D={tmp.as_posix()}; F=$D/naming.md; gh issue comment 5 --body-file "$F"',
        "gh issue comment 5 --body \"$(cat <<'EOF'\nit's secret-garden\nEOF\n)\" -R acme/widget",
        f'gh issue comment 5 --body "$(cat {n})"',
        f"cat {n} | gh issue comment 5 --body-file -",
        f"cat > {tmp.as_posix()}/new.md <<'EOF'\nsecret-garden\nEOF\ngh issue comment 5 -F {tmp.as_posix()}/new.md",
        f"cat > {c} <<'EOF'\nsecret-garden\nEOF\ngh issue comment 5 -F {c}",
        "$body = @'\nsecret-garden\n'@\ngh issue comment 5 --body $body",
        f"gh issue comment 5 --body (Get-Content -Raw '{n}')",
        "URL=\"$(gh issue create --title \"x\" --body \"secret-garden\")\"",
        f"gh issue create --title t \\\n  --body-file {n}",
    ]
    for cmd in refused:
        text = drive(cmd, public_repo)
        check("names 1 private repo(s)" in text, f"refused: {cmd!r}, got {text[:80]!r}")
        check("garden" not in text.lower(), "the refusal never repeats the name")

    for cmd in [
        f"gh issue comment 5 --body-file {c}",
        f"cd '{priv}' && gh issue comment 5 --body-file {n}",
        f"gh issue comment 5 -R {GARDEN} --body-file {n}",
        f"gh issue comment https://github.com/{GARDEN}/issues/5 --body-file {n}",
        f"R={GARDEN}; gh issue comment 5 -R $R --body-file {n}",
        f"gh api repos/{GARDEN}/issues/5/comments -F body=@{n}",
        "gh api repos/acme/widget/issues/5 -X GET -f q=secret-garden",
        "gh api repos/acme/widget/actions/runs -f q=secret-garden",
        "gh issue list --search secret-garden",
        "gh pr edit 5 --add-label secret-garden",
        "gh issue view 5 -R acme/secret-garden && git log --grep secret-garden",
        "cd E:/sample/secret-garden-wt-1 && gh issue comment 5 -R acme/widget --body 'done'",
        "ls secret-garden && gh issue comment 5 --body 'done'",
    ]:
        check(drive(cmd, public_repo) == "", f"allowed: {cmd!r}, got {drive(cmd, public_repo)[:80]!r}")

    # ---- the real hook process, in each harness's refusal dialect ----
    fixtures = REPO / "tests" / "fixtures" / "private_names"
    launch = "import sys; sys.path.insert(0, sys.argv[1]); sys.argv = [sys.argv[2]]; import secret_scan_guard as g; g.main()"
    for harness, target, want in (("claude", "acme/widget", 2), ("codex", "acme/widget", 0), ("codex", GARDEN, 0)):
        done = subprocess.run(
            [sys.executable, "-c", launch, str(REPO / "hooks"), f"C:/sample/.{harness}/hooks/secret_scan_guard.py"],
            input=json.dumps({"hook_event_name": "PreToolUse", "tool_name": "Bash", "cwd": str(tmp), "tool_input": {
                "command": f"gh issue comment 5 -R {target} --body-file {(fixtures / 'naming_body.md').as_posix()}"}}),
            capture_output=True, text=True, encoding="utf-8", timeout=60, creationflags=_lib.NO_WINDOW,
            env={**os.environ, listing.PINNED_FILE_ENV: str(fixtures / "listing.json"), "PYTHONUTF8": "1"})
        said = json.loads(done.stdout or "{}").get("hookSpecificOutput", {})
        reason = done.stderr if harness == "claude" else said.get("permissionDecisionReason", "")
        denied = done.returncode == 2 or said.get("permissionDecision") == "deny"
        check(done.returncode == want and denied == (target != GARDEN)
              and ("names 1 private repo(s)" in reason) == denied and "garden" not in reason.lower(),
              f"{harness} process, target {target}: got exit {done.returncode} {done.stdout[:200]!r}")

    # ---- an unknown listing refuses with its own message; nothing else is touched ----
    text = drive(f"gh issue comment 5 --body-file {c}", public_repo, None, "`gh repo list` exited 1")
    check("visibility unknown" in text and "exited 1" in text and "names" not in text.split("(")[0],
          f"an unknown listing refuses distinctly, got {text[:120]!r}")
    check(drive("gh issue view 5 && git push", public_repo, None, "x") == "", "a non-post never needs the listing")

    # ---- the switch in projects.toml ----
    toml = tmp / "projects.toml"
    for body, want in (("[global]\n", (True, ())),
                       ("[global]\nprivate_name_guard = false\nprivate_name_allow = ['notes', 3]\n",
                        (False, ("notes",))),
                       ("not toml", (True, ()))):
        toml.write_text(body, encoding="utf-8")
        with mock.patch.dict(os.environ, {"CLAUDE_HOOKS_PROJECTS_TOML": str(toml)}):
            got = rule._settings()
        check((got[0], tuple(got[1])) == want, f"settings from {body!r} == {want}, got {got}")

    # ---- the listing cache ----
    def answer(code: int, rows) -> subprocess.CompletedProcess:
        return subprocess.CompletedProcess([], code, rows if isinstance(rows, str) else json.dumps(rows), "")

    state = tmp / "state"
    cache = state / listing.CACHE_NAME
    env = {k: v for k, v in os.environ.items() if k != listing.PINNED_FILE_ENV}
    env["CLAUDE_HOOKS_STATE_DIR"] = str(state)
    rows = [{"nameWithOwner": "Acme/Secret-Garden"}]

    def read_listing(**gh) -> tuple:
        with mock.patch.dict(os.environ, env, clear=True), mock.patch.object(_lib, "run_gh", **gh) as run:
            repos, why = listing.private_repos()
            return repos, why, run.call_count

    got = read_listing(return_value=answer(0, rows))
    check(got == (frozenset({GARDEN}), "", 1), f"no cache: listed once, lowercased, got {got}")
    got = read_listing(side_effect=OSError)
    check(got == (frozenset({GARDEN}), "", 0), f"a fresh cache answers without gh, got {got}")
    for label, stamp in (("expired", time.time() - listing.CACHE_TTL_S - 1), ("future-dated", time.time() + 900)):
        cache.write_text(json.dumps({"fetched_at": stamp, "repos": [NOTES]}), encoding="utf-8")
        got = read_listing(side_effect=OSError)
        check(got[0] is None and got[2] == 1, f"an {label} cache with gh unreachable is unknown, got {got}")
    cache.write_text("{broken", encoding="utf-8")
    for label, gh in {
        "gh missing": {"side_effect": FileNotFoundError},
        "a timeout": {"side_effect": subprocess.TimeoutExpired("gh", 1)},
        "a failure exit": {"return_value": answer(1, [])},
        "an empty list": {"return_value": answer(0, [])},
        "a garbled answer": {"return_value": answer(0, "<html>")},
        "a list cut off at the limit": {"return_value": answer(
            0, [{"nameWithOwner": f"acme/r{i}"} for i in range(listing.LIST_LIMIT)])},
    }.items():
        got = read_listing(**gh)
        check(got[0] is None and bool(got[1]), f"{label} leaves the listing unknown with a reason, got {got[1:]}")
    env[listing.PINNED_FILE_ENV] = str(tmp / "absent.json")
    check(read_listing(side_effect=OSError)[0] is None, "a missing pinned listing is unknown")

    check([posts.slug_of(t) for t in ("git@github.com:Acme/Widget.git\n", "https://github.com/acme/old.site",
                                      "github.com/acme/widget", "widget")]
          == ["acme/widget", "acme/old.site", "acme/widget", None], "slug_of reads remotes, URLs and slugs")
finally:
    for path in (tmp, public_repo, private_repo):
        remove_dir(path)

_h.report_and_exit("test_private_names")
