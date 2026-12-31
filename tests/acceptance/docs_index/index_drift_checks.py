"""`docs/ratchets.md` and `docs/agents/skills.md` stay in step with what they index.

Both pages are the one place a reader finds every check and every skill without
reading source, so a page that lags the tree reads as "this does not exist".
The ratchet index is compared with the `[*_ratchet]` tables in `.fleet.toml`,
the stage table and `*_ratchet_gate.py` files, each baseline's entry count, and the rule
registries of the packaged conventions and instruction ratchets. The skills index is compared with every skill directory under
`skills/` and `.claude/skills/`. Each comparison is a pure function over
collected facts, so the self-tests below prove a drifted input is reported.
The conventions rule list has the one owner `docs/ratchets.md`: a rule table or
an off-by-default list in another doc is reported, because a copy goes stale.
"""
from __future__ import annotations

import ast
import copy
import importlib.util
import json
import re
import tomllib
from pathlib import Path
from typing import Any, Callable, Dict, List, Set, Tuple

from acceptance.ratchet_stages import STAGES
from acceptance.shared import REPO, _Checker

RATCHETS_DOC = REPO / "docs" / "ratchets.md"
SKILLS_DOC = REPO / "docs" / "agents" / "skills.md"
SCAFFOLD_DOCS = "https://github.com/ferraroroberto/project-scaffolding/blob/main/docs/"
STAGE_TABLE = "tests/acceptance/ratchet_stages.py"
# Every ratchet table carries these; any other key is an option the index row names.
_STANDARD_KEYS = frozenset({"enabled", "baseline"})
_SKILL_TIERS = ("skills", ".claude/skills")
_SKILL_LINK = re.compile(r"\[`/([a-z0-9-]+)`\]\(([^)\s#]+)")
# Registered in the vendored script's RULES but never counted: R-15 only reads a SKILL.md description, which
# sits on line 1 where no heading scopes it and the file is agent-neutral, so its hits stay at "consider".
ADVISORY_RULES = frozenset({"R-15"})


def _section(doc: str, heading: str) -> str:
    """The body under `## <heading>`, up to the next level-two heading ('' when absent)."""
    parts = doc.split(f"\n## {heading}\n", 1)
    return parts[1].split("\n## ", 1)[0] if len(parts) == 2 else ""


def _rows(section: str) -> Dict[str, List[str]]:
    """Table rows keyed by their first cell with backticks stripped."""
    rows: Dict[str, List[str]] = {}
    for line in section.splitlines():
        if not line.startswith("| `"):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        rows[cells[0].strip("`")] = cells
    return rows


def _ticked(cell: str) -> Set[str]:
    return set(re.findall(r"`([^`]+)`", cell))


def _packaged_literal(module: str, name: str) -> Any:
    """A module-level literal from a `fleet-ratchets` module, read without importing it."""
    spec = importlib.util.find_spec(f"fleet_ratchets.{module}")
    if spec is None or not spec.origin:
        raise LookupError("fleet-ratchets is not installed in this venv; run pip install -r requirements.txt")
    for node in ast.parse(Path(spec.origin).read_text(encoding="utf-8")).body:
        targets = node.targets if isinstance(node, ast.Assign) else [node.target] if isinstance(node, ast.AnnAssign) else []
        if any(isinstance(t, ast.Name) and t.id == name for t in targets):
            return ast.literal_eval(node.value)
    raise LookupError(f"{name} not found in fleet_ratchets.{module}")


def _is_gate_test(path: Path) -> bool:
    """`test_<gate>.py` beside `<gate>.py` tests that gate; `test_value_ratchet_gate.py` alone is a gate."""
    return path.name.startswith("test_") and (path.parent / path.name[len("test_"):]).exists()


def _packaged_pages() -> Dict[str, str]:
    """`<name>_ratchet` -> its page under `docs/`, for every page the pinned package ships."""
    docs = Path(importlib.util.find_spec("fleet_ratchets").submodule_search_locations[0]) / "docs"
    return {p.stem.replace("-", "_"): p.relative_to(docs).as_posix() for p in docs.rglob("*-ratchet.md")}


def collect_ratchet_facts(repo: Path = REPO) -> Dict[str, Any]:
    """What the tree says the ratchets are; the index must agree with all of it."""
    fleet = tomllib.loads((repo / ".fleet.toml").read_text(encoding="utf-8"))
    tables = {k: v for k, v in fleet.items() if k.endswith("_ratchet") and isinstance(v, dict) and v.get("enabled")}
    counts = {}
    for name, table in tables.items():
        data = json.loads((repo / table["baseline"]).read_text(encoding="utf-8"))
        # The test-value baseline holds per-unit spawn budgets, which are a cost ceiling, not debt; its debt
        # is the open flakes it tolerates plus the units known not to be hermetic.
        listed = data.get("entries", data.get("paths"))  # the clean-tree baseline lists paths
        counts[name] = (len(listed) if listed is not None
                        else int(data.get("flake_count", 0)) + len(data.get("hermetic", [])))
    gates = {p.stem[: -len("_gate")]: p.relative_to(repo).as_posix()
             for p in (repo / "tests" / "acceptance").rglob("*_ratchet_gate.py") if not _is_gate_test(p)}
    if (repo / STAGE_TABLE).is_file():
        gates.update({f"{name}_ratchet": STAGE_TABLE for name in STAGES})
    return {
        "tables": tables,
        "counts": counts,
        "gates": gates,
        # The scaffold page of each ratchet sits in a group folder: the package's copy of the pages names
        # it, and the vendored copy's `src` where this repo has one.
        "pages": {**_packaged_pages(),
                  **{k[: -len("_doc")]: v["src"].removeprefix("docs/")
                     for k, v in fleet["vendored"].items() if k.endswith("_ratchet_doc")}},
        "conventions_known": set(_packaged_literal("conventions_ratchet", "RULES")),
        "instruction_enforced": set(_packaged_literal("instruction_ratchet", "RULES")) - ADVISORY_RULES,
        "instruction_advisory": set(ADVISORY_RULES),
        "instruction_audit": set(_packaged_literal("instruction_ratchet", "NOT_ENFORCED")),
    }


def _row_problems(name: str, cells: List[str], facts: Dict[str, Any]) -> List[str]:
    if len(cells) != 7:
        return [f"{name}: index row has {len(cells)} cells, expected 7"]
    _, fails_on, gate, options, baseline, entries, scaffold = cells
    table = facts["tables"][name]
    want_options = set(table) - _STANDARD_KEYS
    page = f"{name.replace('_', '-')}.md"
    want_link = f"{SCAFFOLD_DOCS}{facts['pages'].get(name, page)}"
    checks = [
        (bool(fails_on.strip("— ")), "'Fails on' is empty"),
        (gate.strip("`") == facts["gates"].get(name), f"gate is {gate}, tree has {facts['gates'].get(name)}"),
        (_ticked(options) == want_options, f"options {sorted(_ticked(options))} != .fleet.toml {sorted(want_options)}"),
        (baseline.strip("`") == table["baseline"], f"baseline is {baseline}, .fleet.toml has {table['baseline']}"),
        (entries == str(facts["counts"][name]), f"entries is {entries}, baseline holds {facts['counts'][name]}"),
        (want_link in scaffold, f"scaffold doc cell does not hold {want_link}"),
    ]
    return [f"{name}: {msg}" for ok, msg in checks if not ok]


def _conventions_problems(doc: str, facts: Dict[str, Any]) -> List[str]:
    rows = _rows(_section(doc, "Conventions rules"))
    known = facts["conventions_known"]
    enabled = set(facts["tables"].get("conventions_ratchet", {}).get("rules", []))
    listed_on = {r for r, c in rows.items() if len(c) > 1 and c[1] == "on"}
    out = [f"conventions rule {r} is not in the index" for r in sorted(known - set(rows))]
    out += [f"conventions rule {r} is indexed but the packaged ratchet has no such rule" for r in sorted(set(rows) - known)]
    if listed_on != enabled:
        out.append(f"conventions rules marked on {sorted(listed_on)} != .fleet.toml rules {sorted(enabled)}")
    out += [f"conventions rule {r} has no reason" for r, c in rows.items() if len(c) < 3 or not c[2].strip("— ")]
    return out


def _instruction_problems(doc: str, facts: Dict[str, Any]) -> List[str]:
    section = _section(doc, "Instruction rules")
    lines = {key: next((ln for ln in section.splitlines() if key in ln), "") for key in ("Enforced", "Advisory", "Left to")}
    out = []
    wanted = (("Enforced", facts["instruction_enforced"]), ("Advisory", facts["instruction_advisory"]),
              ("Left to", facts["instruction_audit"]))
    for key, want in wanted:
        got = set(re.findall(r"R-\d+", lines[key]))
        if got != want:
            out.append(f"instruction rules '{key}' list {sorted(got)} != packaged ratchet {sorted(want)}")
    return out


def ratchet_index_problems(doc: str, facts: Dict[str, Any]) -> List[str]:
    """Every way `docs/ratchets.md` disagrees with the collected facts."""
    rows = _rows(_section(doc, "Index"))
    sources = {"index rows": set(rows), ".fleet.toml tables": set(facts["tables"]),
               "gate files": set(facts["gates"])}
    everything = set().union(*sources.values())
    out = [f"{name}: missing from {where}" for name in sorted(everything)
           for where, names in sources.items() if name not in names]
    for name in sorted(set(rows) & set(facts["tables"])):
        out += _row_problems(name, rows[name], facts)
    return out + _conventions_problems(doc, facts) + _instruction_problems(doc, facts)


def collect_docs(repo: Path = REPO) -> Dict[str, str]:
    """Every doc that could restate the index: README, the instruction files and `docs/`, but not the owner.

    A `[vendored]` file is left out: it is the scaffold's page, byte for byte, and cannot be edited here.
    """
    paths = [repo / "README.md", repo / "CLAUDE.md", repo / "global-CLAUDE.md", *(repo / "docs").rglob("*.md")]
    fleet = tomllib.loads((repo / ".fleet.toml").read_text(encoding="utf-8"))
    vendored = {entry["dest"] for entry in fleet.get("vendored", {}).values()}
    return {p.relative_to(repo).as_posix(): p.read_text(encoding="utf-8")
            for p in paths if p != repo / "docs" / "ratchets.md" and p.relative_to(repo).as_posix() not in vendored}


def conventions_copy_problems(docs: Dict[str, str], facts: Dict[str, Any]) -> List[str]:
    """A second copy of the conventions rule list: a table keyed by two or more rules, or a line naming
    three or more of the rules left off. A doc may still name the rules its own subject is about."""
    known = facts["conventions_known"]
    off = known - set(facts["tables"].get("conventions_ratchet", {}).get("rules", []))
    out = []
    for name, text in sorted(docs.items()):
        keyed: Set[str] = set()
        for number, line in enumerate([*text.splitlines(), ""], 1):
            if line.startswith("|"):
                keyed |= _ticked(line.split("|")[1]) & known
            else:
                if len(keyed) > 1:
                    out.append(f"{name}: a table before line {number} lists conventions rules {sorted(keyed)}; "
                               "point to docs/ratchets.md instead")
                keyed = set()
            if len(_ticked(line) & off) > 2:
                out.append(f"{name}:{number}: lists the conventions rules left off; point to docs/ratchets.md instead")
    return out


def collect_skill_names(repo: Path = REPO) -> Set[str]:
    return {p.parent.name for tier in _SKILL_TIERS for p in (repo / tier).glob("*/SKILL.md")
            if not p.parent.name.startswith("_")}


def skills_index_problems(doc: str, names: Set[str], exists: Callable[[str], bool]) -> List[str]:
    """Every skill directory has one entry in `docs/agents/skills.md`, and every entry is a live skill and link."""
    links = dict(_SKILL_LINK.findall(doc))
    out = [f"skill /{n} has no docs/agents/skills.md entry" for n in sorted(names - set(links))]
    out += [f"docs/agents/skills.md lists /{n}, which has no skill directory" for n in sorted(set(links) - names)]
    out += [f"docs/agents/skills.md entry /{n} links to {t}, which does not exist" for n, t in sorted(links.items()) if not exists(t)]
    return out


def _report(check: _Checker, case: str, problems: List[str]) -> None:
    check(case, not problems, "\n".join(problems))


def _self_tests(check: _Checker, doc: str, facts: Dict[str, Any], skills_doc: str, names: Set[str]) -> None:
    """Each drift a scratch edit can introduce is reported, or a green above proves nothing."""
    mutations = {
        "a conventions rule turned on in .fleet.toml": lambda f: f["tables"]["conventions_ratchet"]["rules"].append("secret-compare"),
        "a new rule in the packaged ratchet": lambda f: f["conventions_known"].add("new-rule"),
        "a new [*_ratchet] table": lambda f: f["tables"].__setitem__("new_ratchet", {"enabled": True, "baseline": "x"}),
        "a new option key": lambda f: f["tables"]["docs_ratchet"].__setitem__("exclude", []),
        "a baseline burned down": lambda f: f["counts"].__setitem__("runtime_write_ratchet", f["counts"]["runtime_write_ratchet"] - 1),
        "a new instruction rule": lambda f: f["instruction_enforced"].add("R-99"),
        "an advisory instruction rule listed as enforced": lambda f: f["instruction_advisory"].clear(),
        "a ratchet gate file with no index row": lambda f: f["gates"].__setitem__("new_ratchet", "tests/acceptance/new_ratchet_gate.py"),
    }
    for label, mutate in mutations.items():
        drifted = copy.deepcopy(facts)
        mutate(drifted)
        check(f"docs_index: {label} without an index update is reported", bool(ratchet_index_problems(doc, drifted)))
    check("docs_index: a new skill directory without a docs/agents/skills.md entry is reported",
          bool(skills_index_problems(skills_doc, names | {"new-skill"}, lambda t: True)))
    check("docs_index: an entry for a removed skill is reported",
          bool(skills_index_problems(skills_doc + "\n- [`/gone`](skills/gone.md)", names, lambda t: True)))


def _copy_self_tests(check: _Checker, facts: Dict[str, Any]) -> None:
    known = facts["conventions_known"]
    off = sorted(known - set(facts["tables"]["conventions_ratchet"]["rules"]))
    table = "\n".join(f"| `{r}` | a hit |" for r in sorted(known)[:2])
    for label, text in (("a copied rule table", table),
                        ("a copied off-rule list", "Off: " + ", ".join(f"`{r}`" for r in off[:3]))):
        check(f"docs_index: {label} in another doc is reported",
              bool(conventions_copy_problems({"docs/other.md": text}, facts)))


def _docs_index_check() -> Tuple[int, int]:
    """The ratchet and skills index pages agree with the tree; returns (failures, total)."""
    check = _Checker()
    doc = RATCHETS_DOC.read_text(encoding="utf-8")
    skills_doc = SKILLS_DOC.read_text(encoding="utf-8")
    try:
        facts = collect_ratchet_facts()
    except (OSError, LookupError, KeyError, ValueError) as exc:
        check("docs_index: ratchet facts could be collected (NOT CONFIRMED)", False, repr(exc))
        return check.failures, check.total
    names = collect_skill_names()
    _report(check, "docs_index: docs/ratchets.md matches .fleet.toml, gates, baselines and rule registries",
            ratchet_index_problems(doc, facts))
    _report(check, "docs_index: docs/agents/skills.md lists every skill under skills/ and .claude/skills/",
            skills_index_problems(skills_doc, names, lambda t: (SKILLS_DOC.parent / t).is_file()))
    _report(check, "docs_index: no other doc restates the conventions rule list",
            conventions_copy_problems(collect_docs(), facts))
    _self_tests(check, doc, facts, skills_doc, names)
    _copy_self_tests(check, facts)
    return check.failures, check.total
