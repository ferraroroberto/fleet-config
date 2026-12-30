"""The `design_lint` command line — one subcommand per lens, JSON on stdout.

Deliberately the only place that knows about argparse, spec-file locations, and
the scaffold root: every lens above is importable and unit-tested without it.
The subcommand names are the public surface /design-sync
invoke, so they never change when the internals are rearranged. `checklist` is
the one that prints Markdown: the spec's `review` rules, for `/issue-finish`.

`--surface` picks the spec and the lens set: `web-app` (the default) reads
`design.md` + `design.dark.md`, `web-page` reads `design.web.md`. `--spec`
names the spec file instead of the user-scope copy. A spec that is not there
is its own outcome, `spec_status: not_found` with exit 3, never an empty lint
that would read as clean.

`--publisher DIR` is for the repo the shared components are authored in:
`contracts` then judges the component files under DIR as the repo's own source,
where an app's run skips its copies of them. A first `published-components` row
says how many files that was; none is exit 3.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Dict, List, Optional

from .accepted import apply_accepted
from .adoption import adoption
from .contracts import contracts, without_app_checks
from .files import app_files, published_files, read_text
from .filing import filing
from .opt_in import mark_opt_in
from .siblings import siblings
from .spec import parse_spec
from .spec_rules import review_checklist
from .tokens import app_props, map_tokens
from .vendored import vendored
from .web_page import adopted_only, web_contracts, web_tokens, without_build_copies

WEB_APP = "web-app"
WEB_PAGE = "web-page"
SPEC_NOT_FOUND_EXIT = 3
NO_COMPONENTS_EXIT = 3


def _spec_paths(args: argparse.Namespace) -> List[Path]:
    """The spec files this run reads, in order: light then dark, or the one web-page spec."""
    home = Path.home() / ".claude"
    if args.surface == WEB_PAGE:
        return [Path(args.spec) if args.spec else home / "design.web.md"]
    return [Path(args.spec) if args.spec else home / "design.md",
            Path(args.spec_dark) if args.spec_dark else home / "design.dark.md"]


def _print_checklist(args: argparse.Namespace) -> int:
    """Print the rules that need an eye, per spec file. `design.web.md` is not
    tagged, so its answer is to read it whole, never an empty checklist."""
    paths = _spec_paths(args)
    absent = [str(p) for p in paths if not p.is_file()]
    if absent:
        print(f"spec not found: {', '.join(absent)}")
        return SPEC_NOT_FOUND_EXIT
    if args.surface == WEB_PAGE:
        print(f"{paths[0].name} carries no lint/review tags: read the whole file")
        return SPEC_NOT_FOUND_EXIT
    for path in paths:
        listed = review_checklist(read_text(path), args.match)
        print(f"# {path.name}\n\n{listed or 'no review rule matches'}\n")
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Deterministic design-system lint for /design-sync v2.")
    ap.add_argument("command", choices=["tokens", "adoption", "contracts", "vendored", "siblings", "all", "checklist"])
    ap.add_argument("root", nargs="?", default=".", help="target repo root (`checklist` reads only the spec)")
    ap.add_argument("--surface", choices=[WEB_APP, WEB_PAGE], default=WEB_APP,
                    help="which spec and lens set: a web app (design.md) or a web page (design.web.md)")
    ap.add_argument("--spec", help="spec file (default: the user-scope copy under ~/.claude)")
    ap.add_argument("--spec-dark", help="dark spec file for a web app (default: ~/.claude/design.dark.md)")
    # no-drive-path-exempt: fleet-root default for this machine; a flag or config overrides it
    ap.add_argument("--scaffold", default="E:/automation/project-scaffolding",
                    help="project-scaffolding root for the vendored byte-compare")
    ap.add_argument("--match", action="append", metavar="TERM",
                    help="checklist: only the rules that name this term (repeatable)")
    ap.add_argument("--publisher", metavar="DIR",
                    help="contracts: judge the shared components this repo publishes from DIR, relative to the root")
    args = ap.parse_args(argv)
    if args.publisher and (args.command != "contracts" or args.surface != WEB_APP):
        ap.error("--publisher only applies to `contracts` on the web-app surface")
    if args.command == "checklist":
        return _print_checklist(args)

    root = Path(args.root).resolve()
    if not root.is_dir():
        print(json.dumps({"error": f"not a directory: {root}"}))
        return 2

    web_page = args.surface == WEB_PAGE
    # A static site may be published from `docs/`; its index.html says so.
    docs_served = web_page and (root / "docs" / "index.html").is_file()
    css_files = app_files(root, (".css",), docs_served)
    html_files = app_files(root, (".html",), docs_served)
    js_files = app_files(root, (".js",), docs_served)
    if args.publisher:
        css_files, html_files, js_files = (published_files(root, args.publisher, (s,)) for s in (".css", ".html", ".js"))
        if not css_files:
            print(json.dumps({"error": f"no component stylesheet found under {args.publisher}"}))
            return NO_COMPONENTS_EXIT

    out: Dict[str, object] = {}
    if args.command in ("tokens", "contracts", "all"):
        paths = _spec_paths(args)
        absent = [str(p) for p in paths if not p.is_file()]
        if absent:
            print(json.dumps({"surface": args.surface, "spec_status": "not_found", "spec": absent}))
            return SPEC_NOT_FOUND_EXIT
        texts = [read_text(p) for p in paths]
        specs = [parse_spec(t) for t in texts]
        out["surface"] = args.surface
        out["spec"] = [str(p) for p in paths]
    if args.command in ("tokens", "all"):
        app, main_file = app_props(root, css_files)
        out["tokens"] = (web_tokens(texts[0], specs[0], app, main_file) if web_page
                         else map_tokens(specs[0], specs[1], app, main_file))
    if args.command in ("adoption", "all"):
        out["adoption"] = adoption(root, css_files)
    if args.command in ("contracts", "all"):
        found = (web_contracts(root, css_files, html_files, js_files, specs[0]) if web_page
                 else contracts(root, css_files, html_files, js_files, specs[0], specs[1], bool(args.publisher)))
        found = apply_accepted(root, found)
        if args.publisher:
            found = without_app_checks(found)
            found.insert(0, {"id": "published-components", "status": "PASS", "evidence": None,
                             "detail": f"judged {len(css_files)} CSS, {len(html_files)} HTML and {len(js_files)} JS "
                                       f"component file(s) under {args.publisher}"})
        out["contracts"] = mark_opt_in(found)
    if args.command in ("vendored", "all"):
        report = vendored(root, Path(args.scaffold), args.surface)
        out["vendored"] = adopted_only(report) if web_page else report
    if args.command in ("siblings", "all"):
        dupes = siblings(root, js_files)
        out["siblings"] = without_build_copies(root, dupes) if web_page else dupes

    if args.command == "all":
        out["filing"] = filing(root, args.surface, out["contracts"], out["vendored"])
    else:
        out = out[args.command]  # type: ignore[assignment]
    print(json.dumps(out, indent=2, ensure_ascii=True))
    return 0
