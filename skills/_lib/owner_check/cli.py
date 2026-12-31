"""`owner_check` command line: the one entry point every skill and the chief call.

Each command prints `KEY=value` lines. `classify`/`finish` exit 0 for none, 1 for
required, 3 for unknown (an input could not be read, or a write did not land),
2 for a refused call. `gate` exits 0 clear, 1 blocked, 3 unknown. `mark`, `amend`,
`clear`, `ensure-labels` and `backfill` exit 0 when every write landed, 3 otherwise;
`mark` and `amend` exit 2 for a note with no exact step (`step.py`); `note`
exits 2 for an empty answer or an issue with no owner label.
Contract: `docs/owner-check.md`.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Sequence

_LIB = Path(__file__).resolve().parent.parent
if str(_LIB) not in sys.path:
    sys.path.insert(0, str(_LIB))
import ux_surface  # noqa: E402
from fleet_core.utf8_stdio import ensure_utf8_stdio  # noqa: E402
from ui_proof import merge_gate  # noqa: E402

from owner_check import backfill, block, github, reclassify, repair, rule, step  # noqa: E402

EXIT_NONE, EXIT_REQUIRED, EXIT_REFUSED, EXIT_UNKNOWN = 0, 1, 2, 3


def _today() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def _ref(text: str) -> tuple:
    """Parse `<repo>#<N>` or `<owner>/<repo>#<N>` into a bare `(repo, N)`.

    The github seam prefixes the fleet owner itself, so a qualified ref keeps only
    its repo; a different owner is refused rather than silently read as ours.
    """
    expected = f"expected <repo>#<N> or <owner>/<repo>#<N>, got {text!r}"
    name, sep, num = text.partition("#")
    parts = name.split("/")
    if not sep or not num.isdigit() or len(parts) > 2 or not all(parts):
        raise argparse.ArgumentTypeError(expected)
    if len(parts) == 2 and parts[0] != github.OWNER:
        raise argparse.ArgumentTypeError(
            f"owner {parts[0]!r} is not the fleet owner {github.OWNER!r}; {expected}")
    return parts[-1], int(num)


def _pr_arg(text: str) -> tuple:
    """Parse `<N>`, a PR in the issue's own repo, or `<repo>#<N>` for one in another, as `(repo or None, N)`."""
    return (None, int(text)) if text.isdigit() else _ref(text)


def _print_reasons(reasons: Sequence[str]) -> None:
    for reason in reasons:
        print(f"REASON={reason}")


def cmd_classify(args: argparse.Namespace) -> int:
    try:
        body = Path(args.body_file).read_text(encoding="utf-8")
    except OSError as exc:
        print(f"OWNER_CHECK=unknown reason=cannot read {args.body_file}: {exc}")
        return EXIT_UNKNOWN
    decision = rule.decide(args.label, args.title, body)
    draft = step.draft_step(body)
    try:
        _check_draft(draft)
    except ValueError as exc:
        print(f"OWNER_CHECK=refused reason={exc}")
        return EXIT_REFUSED
    print(f"OWNER_CHECK={decision.verdict}")
    _print_reasons(decision.reasons)
    if decision.verdict != rule.REQUIRED:
        return EXIT_NONE
    if not (draft["run"] and draft["expect"]):
        print("ASK=add under the Owner validation line, one per line: '- run: <where>: <literal command, URL or "
              f"screen>' (where: {', '.join(step.WHERE)}) and '- expect: <what success looks like>'")
    return EXIT_REQUIRED


def _check_draft(draft: dict) -> None:
    """Refuse whatever the draft already says of the owner step if it is vague."""
    problem = step.try_problem(str(draft["try"]))
    if problem:
        raise ValueError(f"the draft's try {problem}")
    for text in draft["run"]:
        step.parse_run(text)
    if draft["expect"]:
        problem = step.expect_problem(str(draft["expect"]))
        if problem:
            raise ValueError(f"the draft's expect {problem}")


def _finish_refusal(args: argparse.Namespace) -> Optional[str]:
    """Why `finish` writes nothing, or None. Checked before any read or write."""
    if args.verified is None:
        return "--verified is required: yes, scheduled, or no with a --gap per unprovable criterion"
    if args.verified != rule.VERIFIED_NO:
        return "--gap only goes with --verified no" if args.gap else None
    if not args.gap:
        return ("--verified no needs a --gap <class>:<criterion> per criterion the session cannot prove, "
                f"class one of {', '.join(rule.OWNER_CLASSES)}; prove the rest with the gate, the repro, "
                f"{'; '.join(rule.PROOF_TOOLS)} and pass --verified yes")
    try:
        args.gaps = [rule.parse_gap(text) for text in args.gap]
    except ValueError as exc:
        # security-exempt: our own argument message, returned to whoever typed the argument
        return str(exc)
    return None


def _proof_exists_for(repo: str, files: Sequence[Tuple[str, str]]) -> Tuple[Optional[bool], str]:
    """Can `ui_proof` answer `fresh` for these PR files: `(yes, no or None when it cannot be told, why)`.

    It answers `n/a` for a repo with no design-gated UX surface and for a diff that
    touches none of it, so asking for `fresh` there could never be met. The surface
    is read from a local checkout of the PR's repo, never from the PR body.
    """
    checkout, _slug, why = merge_gate.resolve_checkout(Path.cwd(), f"{github.OWNER}/{repo}")
    if checkout is None:
        return None, why
    found = ux_surface.trigger(checkout, changed=[path for _status, path in files])
    if not found.applies:
        return False, "no design-gated UX surface"
    if found.touched == "no":
        return False, "the diff touches no UX surface"
    return True, ""


def cmd_finish(args: argparse.Namespace) -> int:
    repo, number = args.ref
    refusal = _finish_refusal(args)
    if refusal:
        print(f"OWNER_CHECK=refused APPLIED=no reason={refusal}")
        return EXIT_REFUSED
    pr_repo, pr = args.pr
    pr_repo = pr_repo or repo
    pr_link = github.pr_url(pr_repo, pr)
    try:
        issue = github.fetch_issue(repo, number)
        files = github.pr_files(pr_repo, pr)
        proven = rule.ux_proven(github.pr_body(pr_repo, pr))
    except github.GhError as exc:
        print(f"OWNER_CHECK=unknown reason=could not read the issue or PR: {exc}")
        return EXIT_UNKNOWN
    if args.verified == rule.VERIFIED_SCHEDULED:
        print("SCHEDULED_READ=chief reason=a criterion only a later scheduled run can show")
    surface = rule.unproven_surface(issue["labels"], files, proven)
    if surface:
        provable, why = _proof_exists_for(pr_repo, files)
        if provable is None:
            print(f"OWNER_CHECK=unknown reason=adds a new page or view ({surface}) and cannot tell whether it "
                  f"needs visual proof: {why}")
            return EXIT_UNKNOWN
        if provable:
            print(f"OWNER_CHECK=refused APPLIED=no reason=adds a new page or view ({surface}) with no visual proof; "
                  "a browser proves it, not the owner: run it and put VISUAL_PROOF=fresh in the PR body, then re-run")
            return EXIT_REFUSED
        print(f"VISUAL_PROOF=n/a surface={surface} reason={why}")
    decision = rule.decide(issue["labels"], issue["title"], issue["body"], files, args.verified,
                           getattr(args, "gaps", ()))
    label = block.LABELS[block.VALIDATE_AFTER]
    if decision.verdict == rule.NONE:
        print("OWNER_CHECK=none")
        return _retract_own_mark(repo, number, issue, pr_link)
    _print_reasons(decision.reasons)
    if label in issue["labels"] and block.open_block(issue["comments"], block.VALIDATE_AFTER):
        print(f"OWNER_CHECK=required APPLIED=already label={label}")
        return EXIT_REQUIRED
    if not args.try_text:
        print("OWNER_CHECK=required APPLIED=no reason=--try is required when the rule says required; re-run with it")
        return EXIT_REFUSED
    try:
        run = step.parse_step(args.run, args.expect, args.try_text)
    except ValueError as exc:
        print(f"OWNER_CHECK=required APPLIED=no reason={exc}")
        return EXIT_REFUSED
    proof = [pr_link, *args.proof]
    body = block.format_block(block.VALIDATE_AFTER, "; ".join(decision.reasons), args.try_text,
                              proof, _today(), run=run, expect=args.expect)
    try:
        github.mark(repo, number, block.VALIDATE_AFTER, body)
    except github.GhError as exc:
        print(f"OWNER_CHECK=unknown reason=required, but the label or comment did not land: {exc}")
        return EXIT_UNKNOWN
    print(f"OWNER_CHECK=required APPLIED=yes label={label}")
    return EXIT_REQUIRED


def _retract_own_mark(repo: str, number: int, issue: dict, pr_link: str) -> int:
    """A `none` re-run drops the label an earlier `finish` for the same PR put on.

    Only a validate-after note whose proof leads with this PR's url is `finish`'s own;
    a hand mark or another PR's note is left for the Board.
    """
    label = block.LABELS[block.VALIDATE_AFTER]
    proof = (block.open_block(issue["comments"], block.VALIDATE_AFTER) or {}).get("proof") or []
    if label not in issue["labels"] or not proof or proof[0] != pr_link:
        return EXIT_NONE
    body = block.format_block(block.CLEARED, "a later finish for the same PR found no owner-check reason", "",
                              (pr_link,), _today(),
                              answer="re-run of owner_check finish: none; the earlier mark is retracted",
                              ends=block.VALIDATE_AFTER)
    try:
        github.clear(repo, number, [label], body)
    except github.GhError as exc:
        print(f"RETRACTED=unknown reason=the earlier mark could not be removed: {exc}")
        return EXIT_UNKNOWN
    print(f"RETRACTED=yes label={label}")
    return EXIT_NONE


def cmd_gate(args: argparse.Namespace) -> int:
    repo, number = args.ref
    try:
        issue = github.fetch_issue(repo, number)
    except github.GhError as exc:
        print(f"OWNER_GATE=unknown reason=could not read the issue: {exc}")
        return EXIT_UNKNOWN
    if block.LABELS[block.BEFORE_START] not in issue["labels"]:
        print("OWNER_GATE=clear")
        return EXIT_NONE
    note = block.open_block(issue["comments"], block.BEFORE_START)
    reason = note.get("reason") if note else "labelled needs-owner with no owner-check block"
    print(f"OWNER_GATE=blocked reason={reason}")
    if note:
        if note.get("try"):
            print(f"TRY={note['try']}")
        for line in note.get("run", []):
            print(f"RUN={line['where']}: {line['text']}")
        if note.get("expect"):
            print(f"EXPECT={note['expect']}")
    return EXIT_REQUIRED


def cmd_mark(args: argparse.Namespace) -> int:
    repo, number = args.ref
    for name, value in (("reason", args.reason), ("try", args.try_text)):
        if not value.strip():
            print(f"MARKED=refused reason=--{name} is empty; a label with no {name} shows on the Board as "
                  "'details unknown'")
            return EXIT_REFUSED
    if args.kind == block.BEFORE_START:
        problem = block.vague_action(args.try_text)
        if problem:
            print(f"MARKED=refused reason=--try {problem}; name what the owner does, where, "
                  "and which answer unblocks the work (an agent's own decision goes to the chief)")
            return EXIT_REFUSED
    try:
        run = step.parse_step(args.run, args.expect, args.try_text)
    except ValueError as exc:
        print(f"MARKED=refused reason={exc}")
        return EXIT_REFUSED
    body = block.format_block(args.kind, args.reason, args.try_text, args.proof, _today(),
                              related=args.related, run=run, expect=args.expect)
    try:
        label = github.mark(repo, number, args.kind, body)
    except github.GhError as exc:
        print(f"MARKED=unknown reason={exc}")
        return EXIT_UNKNOWN
    print(f"MARKED={repo}#{number} label={label}")
    return EXIT_NONE


def cmd_amend(args: argparse.Namespace) -> int:
    """Add the exact step to an open item's note; its reason, proof and date stay."""
    repo, number = args.ref
    try:
        run = step.parse_step(args.run, args.expect, args.try_text)
    except ValueError as exc:
        print(f"AMENDED=refused reason={exc}")
        return EXIT_REFUSED
    try:
        issue = github.fetch_issue(repo, number)
        kinds = [kind for kind in block.open_kinds(issue["labels"]) if args.kind in (None, kind)]
        if len(kinds) > 1:
            print(f"AMENDED=refused reason={repo}#{number} carries both owner labels; "
                  f"name the note with --kind {' or --kind '.join(kinds)}")
            return EXIT_REFUSED
        note = block.open_block(issue["comments"], kinds[0]) if kinds else None
        kept = step.github_answer(str(note.get("try", ""))) if note and not args.try_text else None
        if kept:
            print(f"AMENDED=refused reason=the note's try {kept}; replace it with --try")
            return EXIT_REFUSED
        if not note:
            print(f"AMENDED=refused reason={repo}#{number} has no open owner-check note"
                  f"{f' of kind {args.kind}' if args.kind else ''}; write one with mark, or run repair first")
            return EXIT_REFUSED
        body = block.format_block(kinds[0], str(note.get("reason", "")), args.try_text or str(note.get("try", "")),
                                  note.get("proof", []), str(note.get("since", "")),
                                  related=note.get("related", []), run=run, expect=args.expect)
        github.note(repo, number, body)
    except github.GhError as exc:
        print(f"AMENDED=unknown reason={exc}")
        return EXIT_UNKNOWN
    print(f"AMENDED={repo}#{number}")
    return EXIT_NONE


def cmd_note(args: argparse.Namespace) -> int:
    """The owner answered pending with a note: post it; labels and the standing note stay."""
    repo, number = args.ref
    if not args.answer.strip():
        print("NOTED=refused reason=--answer is empty; there is no note to post")
        return EXIT_REFUSED
    try:
        issue = github.fetch_issue(repo, number)
        kinds = block.open_kinds(issue["labels"])
        if not kinds:
            print(f"NOTED=refused reason={repo}#{number} carries no owner label, so nothing is pending on it")
            return EXIT_REFUSED
        github.note(repo, number, block.format_block(block.NOTE, "answered on the Board, still pending", "", (),
                                                     _today(), answer=args.answer))
    except github.GhError as exc:
        print(f"NOTED=unknown reason={exc}")
        return EXIT_UNKNOWN
    print(f"NOTED={repo}#{number} kept={','.join(block.LABELS[kind] for kind in kinds)}")
    return EXIT_NONE


def cmd_clear(args: argparse.Namespace) -> int:
    repo, number = args.ref
    try:
        issue = github.fetch_issue(repo, number)
        body = block.format_block(block.CLEARED, "answered on the Board", "", (), _today(),
                                  answer=args.answer)
        removed = github.clear(repo, number, issue["labels"], body)
    except github.GhError as exc:
        print(f"CLEARED=unknown reason={exc}")
        return EXIT_UNKNOWN
    print(f"CLEARED={repo}#{number} removed={','.join(removed) or 'none'}")
    return _clear_siblings(repo, number, issue, args.answer)


def _clear_siblings(repo: str, number: int, issue: dict, answer: str) -> int:
    """`list` merged same-`try` items into this one's Board lines, so its answer clears them too.

    `clear` drops every owner label, so each labelled kind's siblings are matched
    against that kind's own note. A sibling is written once: two writes would
    leave GitHub's lagging list deciding what the second one sees.
    """
    matched: Dict[int, List[str]] = {}
    try:
        for kind in block.open_kinds(issue["labels"]):
            note = block.open_block(issue["comments"], kind)
            for sibling in github.same_try_siblings(repo, number, kind, note) if note else []:
                matched.setdefault(sibling, []).append(kind)
        for sibling, kinds in matched.items():
            body = block.format_block(block.CLEARED, f"answered on the Board with {repo}#{number} (same try)",
                                      "", (), _today(), answer=answer, ends=kinds[0] if len(kinds) == 1 else "")
            github.clear(repo, sibling, [block.LABELS[kind] for kind in kinds], body)
            print(f"MERGED_CLEARED with={repo}#{number} also={repo}#{sibling}")
    except github.GhError as exc:
        print(f"CLEARED=unknown reason=a merged same-try item did not clear: {exc}")
        return EXIT_UNKNOWN
    return EXIT_NONE


def cmd_list(args: argparse.Namespace) -> int:
    result = github.list_items(args.repo or None)
    repaired = [] if args.no_repair else repair.heal(result["items"], _today())
    result["items"] = github.merge_same_try(result["items"])
    if args.json:
        print(json.dumps(result, indent=1))
    else:
        for line in repaired:
            print(line)
        for it in result["items"]:
            print(f"OWNER_ITEM {it['kind']} {it['ref']} since={it['since'] or '?'} note={it['note']} "
                  f"reason={it['reason'] or '(no block)'}"
                  + (f" merged={','.join(it['merged'])}" if it.get('merged') else ""))
        for miss in result["unknown"]:
            print(f"UNKNOWN={miss['repo']} reason={miss['reason']}")
        print(f"ITEMS={len(result['items'])} UNKNOWN={len(result['unknown'])}")
    failed = result["unknown"] or any(it["note"] == github.NOTE_UNKNOWN for it in result["items"])
    return EXIT_UNKNOWN if failed else EXIT_NONE


def cmd_ensure_labels(args: argparse.Namespace) -> int:
    try:
        repos = args.repo or github.fleet_repo_names()
    except RuntimeError as exc:
        print(f"LABELS=unknown reason={exc}")
        return EXIT_UNKNOWN
    failed = 0
    for repo in repos:
        for label in block.LABEL_STYLE:
            try:
                github.ensure_label(repo, label)
            except github.GhError as exc:
                failed += 1
                print(f"FAILED={repo} label={label} reason={exc}")
    print(f"LABELS=done repos={len(repos)} failed={failed}")
    return EXIT_UNKNOWN if failed else EXIT_NONE


def _collect_backfill(args: argparse.Namespace) -> tuple:
    audit = backfill.parse_audit_list(Path(args.list).read_text(encoding="utf-8")) if args.list else []
    ruled: List[backfill.Item] = []
    unknown: List[str] = []
    if args.since:
        try:
            repos = args.repo or github.fleet_repo_names()
        except RuntimeError as exc:
            return audit, ruled, [f"* {exc}"]
        for repo in repos:
            try:
                ruled += backfill.rule_candidates(repo, github.closed_issues(repo), args.since, args.until)
            except (github.GhError, ValueError) as exc:
                unknown.append(f"{repo} {exc}")
    return audit, ruled, unknown


def _backfill_one(item: backfill.Item, apply: bool) -> str:
    """One item's outcome word: planned, skipped, marked or failed."""
    backfill.resolve_anchor(item, github.is_pull_request)
    if not item.numbers:
        return "skipped:all-prs"
    issue = github.fetch_issue(item.repo, item.anchor)
    if block.open_kinds(issue["labels"]) or block.latest_block(issue["comments"]):
        return "skipped:has-owner-check"
    if not apply:
        return "planned"
    reason = "; ".join([backfill.BACKFILL_REASON, *(r.split(" (")[0] for r in item.reasons)])
    body = block.format_block(block.VALIDATE_AFTER, reason, backfill.BACKFILL_TRY, issue["prs"],
                              _today(), related=item.related)
    github.mark(item.repo, item.anchor, block.VALIDATE_AFTER, body)
    return "marked"


def _reclassify_one(item: dict, apply: bool) -> str:
    """One validate-after item's outcome line under the current rule."""
    repo, number = item["repo"], item["number"]
    issue = github.fetch_issue(repo, number)
    if block.LABELS[block.BEFORE_START] in issue["labels"]:
        return f"RECLASS keep {item['ref']} reason=also needs-owner; left alone"
    verdict = reclassify.reclassify(item, issue, github.pr_files)
    if verdict.state == reclassify.UNKNOWN:
        return f"RECLASS unknown {item['ref']} reason={verdict.why}"
    if verdict.state == reclassify.KEEP:
        return f"RECLASS keep {item['ref']} reason={'; '.join(verdict.kept)}"
    words = "; ".join(reclassify.DROPPED_WORDS[key] for key in verdict.dropped) or "no reason fires"
    if apply:
        label = block.LABELS[block.VALIDATE_AFTER]
        cleared = block.format_block(block.CLEARED, "re-checked under the tightened owner-check rule", "", (),
                                     _today(), answer=f"no owner-check reason fires any more: {words}")
        github.clear(repo, number, [label], cleared)
    return f"RECLASS {'cleared' if apply else 'would-clear'} {item['ref']} dropped={words}"


def cmd_reclassify(args: argparse.Namespace) -> int:
    result = github.list_items(args.repo or None)
    todo = [it for it in result["items"] if it["kind"] == block.VALIDATE_AFTER]
    counts = {"keep": 0, "clear": 0, "unknown": len(result["unknown"])}
    for item in todo:
        try:
            line = _reclassify_one(item, args.apply)
        except github.GhError as exc:
            line = f"RECLASS unknown {item['ref']} reason={exc}"
        print(line)
        word = line.split()[1]
        counts["clear" if word in ("cleared", "would-clear") else "keep" if word == "keep" else "unknown"] += 1
    for miss in result["unknown"]:
        print(f"UNKNOWN={miss['repo']} reason={miss['reason']}")
    print(f"RECLASSIFY={'applied' if args.apply else 'dry-run'} before={len(todo)} "
          f"clear={counts['clear']} keep={counts['keep']} unknown={counts['unknown']}")
    return EXIT_UNKNOWN if counts["unknown"] else EXIT_NONE


def cmd_repair(args: argparse.Namespace) -> int:
    result = github.list_items(args.repo or None)
    todo = [it for it in result["items"] if not it["block"]]
    counts = {"planned": 0, "repaired": 0, "unbuildable": 0, "skipped": 0, "unknown": len(result["unknown"])}
    for item in todo:
        try:
            line = repair.repair_one(item, args.apply, _today())
        except github.GhError as exc:
            line = f"REPAIR unknown {item['ref']} reason={exc}"
        print(line)
        counts[line.split()[1]] += 1
    for miss in result["unknown"]:
        print(f"UNKNOWN={miss['repo']} reason={miss['reason']}")
    fixable = counts["repaired"] + counts["planned"]
    skipped = f" skipped={counts['skipped']}" if counts["skipped"] else ""
    print(f"REPAIR={'applied' if args.apply else 'dry-run'} before={len(todo)} repairable={fixable} "
          f"unbuildable={counts['unbuildable']} unknown={counts['unknown']}{skipped}")
    return EXIT_UNKNOWN if counts["unbuildable"] or counts["unknown"] else EXIT_NONE


def cmd_backfill(args: argparse.Namespace) -> int:
    audit, ruled, unknown = _collect_backfill(args)
    items = backfill.merge(audit, ruled)
    counts: dict = {}
    for item in items:
        try:
            outcome = _backfill_one(item, args.apply)
        except github.GhError as exc:
            outcome = "failed"
            unknown.append(f"{item.repo}#{item.anchor} {exc}")
        counts.setdefault(item.repo, {}).setdefault(outcome, 0)
        counts[item.repo][outcome] += 1
        related = f" related={','.join(item.related)}" if item.related else ""
        print(f"ITEM {outcome} {item.repo}#{item.anchor if item.numbers else '-'} source={item.source}{related}")
    for repo in sorted(counts):
        print(f"REPO {repo} " + " ".join(f"{k}={v}" for k, v in sorted(counts[repo].items())))
    for miss in unknown:
        print(f"UNKNOWN={miss}")
    print(f"BACKFILL={'applied' if args.apply else 'dry-run'} items={len(items)} unknown={len(unknown)}")
    return EXIT_UNKNOWN if unknown else EXIT_NONE


def _step_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--run", action="append", default=[],
                        help=f"<where>: <literal command, URL or screen>; where one of {', '.join(step.WHERE)}; repeat")
    parser.add_argument("--expect", default="", help="what success looks like")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="owner_check", description=__doc__.splitlines()[0])
    sub = p.add_subparsers(dest="cmd", required=True)

    c = sub.add_parser("classify", help="the rule over an issue draft (/issue-add)")
    c.add_argument("--body-file", required=True)
    c.add_argument("--title", default="")
    c.add_argument("--label", action="append", default=[])
    c.set_defaults(func=cmd_classify)

    f = sub.add_parser("finish", help="after merge: decide, then label + block when required (/issue-finish)")
    f.add_argument("ref", type=_ref)
    f.add_argument("--pr", type=_pr_arg, required=True,
                   help="<N> in the issue's repo, or <repo>#<N> when the PR shipped in another one")
    f.add_argument("--verified", choices=(rule.VERIFIED_YES, rule.VERIFIED_SCHEDULED, rule.VERIFIED_NO),
                   default=None,
                   help="yes = the original repro / acceptance re-ran and passed in this session; "
                        "scheduled = all of it did except a criterion only a later scheduled run shows; "
                        "no = a --gap names each criterion only the owner can prove")
    f.add_argument("--gap", action="append", default=[],
                   help=f"<class>:<criterion>, class one of {', '.join(rule.OWNER_CLASSES)} (with --verified no)")
    f.add_argument("--try", dest="try_text", default="")
    _step_args(f)
    f.add_argument("--proof", action="append", default=[])
    f.set_defaults(func=cmd_finish)

    g = sub.add_parser("gate", help="refuse to start a needs-owner issue (/issue-start)")
    g.add_argument("ref", type=_ref)
    g.set_defaults(func=cmd_gate)

    m = sub.add_parser("mark", help="label + block by hand (chief, back-fill)")
    m.add_argument("ref", type=_ref)
    m.add_argument("--kind", required=True, choices=(block.VALIDATE_AFTER, block.BEFORE_START))
    m.add_argument("--reason", required=True)
    m.add_argument("--try", dest="try_text", required=True)
    _step_args(m)
    m.add_argument("--proof", action="append", default=[])
    m.add_argument("--related", action="append", default=[])
    m.set_defaults(func=cmd_mark)

    am = sub.add_parser("amend", help="add the exact step to an open note, keeping its reason and date")
    am.add_argument("ref", type=_ref)
    am.add_argument("--kind", choices=(block.VALIDATE_AFTER, block.BEFORE_START),
                    help="which note to amend; required when the issue carries both labels")
    am.add_argument("--try", dest="try_text", default="", help="replace the try text too")
    _step_args(am)
    am.set_defaults(func=cmd_amend)

    cl = sub.add_parser("clear", help="the owner answered on the Board: drop the label, post the cleared block")
    cl.add_argument("ref", type=_ref)
    cl.add_argument("--answer", required=True)
    cl.set_defaults(func=cmd_clear)

    nt = sub.add_parser("note", help="the owner answered pending with a note: post it, keep the label")
    nt.add_argument("ref", type=_ref)
    nt.add_argument("--answer", required=True)
    nt.set_defaults(func=cmd_note)

    ls = sub.add_parser("list", help="every open owner item across the fleet")
    ls.add_argument("--repo", action="append", default=[])
    ls.add_argument("--json", action="store_true")
    ls.add_argument("--no-repair", action="store_true", help="read only: write no missing note")
    ls.set_defaults(func=cmd_list)

    el = sub.add_parser("ensure-labels", help="create both labels in every fleet repo (idempotent)")
    el.add_argument("--repo", action="append", default=[])
    el.set_defaults(func=cmd_ensure_labels)

    rc = sub.add_parser("reclassify", help="re-run the rule over every open needs-validation item (dry run unless --apply)")
    rc.add_argument("--repo", action="append", default=[])
    rc.add_argument("--apply", action="store_true")
    rc.set_defaults(func=cmd_reclassify)

    rp = sub.add_parser("repair", help="write the missing note on every labelled issue with none (dry run unless --apply)")
    rp.add_argument("--repo", action="append", default=[])
    rp.add_argument("--apply", action="store_true")
    rp.set_defaults(func=cmd_repair)

    b = sub.add_parser("backfill", help="label shipped-but-unvalidated work once (dry run unless --apply)")
    b.add_argument("--list", default=None, help="audit list file of repo#N items")
    b.add_argument("--since", default=None, help="rule dry run over issues closed from this date (YYYY-MM-DD)")
    b.add_argument("--until", default=_today())
    b.add_argument("--repo", action="append", default=[])
    b.add_argument("--apply", action="store_true")
    b.set_defaults(func=cmd_backfill)
    return p


def main(argv: Optional[Sequence[str]] = None) -> int:
    ensure_utf8_stdio()
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
