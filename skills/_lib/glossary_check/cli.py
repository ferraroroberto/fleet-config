"""Which words in a text a glossary lists under `_Avoid_`, and the term to use.

`/issue-add` runs this on the owner's raw text and on its draft. The glossary
ratchet only reads tracked files, so an issue title or body never reaches it.

Output, one fact per line:

    FLEET_GLOSSARY=<path>
    REPO_GLOSSARY=<path>|none
    AVOIDED=<word as written> USE=<term> LINES=<n,n>
    GLOSSARY=clear|flagged|unknown reason=<why, for unknown>

Exit 0 for clear or flagged, 3 when it could not be established (a glossary or
the text could not be read). A repo without its own vendored fleet glossary is
checked against this repo's copy.

Run: `... skills/_lib/glossary_check/cli.py --repo <root> --text-file <file>`
"""

from __future__ import annotations

import argparse
import importlib
import sys
from dataclasses import replace
from pathlib import Path
from typing import Dict, List, Optional, Tuple

HOME_REPO = Path(__file__).resolve().parents[3]


# The package's glossary ratchet, so both read an entry and match a word the same way.
gr = importlib.import_module("fleet_ratchets.glossary_ratchet")


def resolve_paths(repo: Path) -> Tuple[Path, Optional[Path]]:
    """(fleet glossary, repo glossary or None), honouring the repo's `[glossary_ratchet]` paths."""
    configured = None
    if (repo / ".fleet.toml").is_file():
        configured, _ = gr.load_config(repo)
    cfg = configured or gr.Config(gr.DEFAULT_BASELINE, gr.DEFAULT_FLEET, gr.DEFAULT_REPO)
    if not (repo / cfg.fleet_glossary).is_file():
        cfg = replace(cfg, fleet_glossary=str(HOME_REPO / gr.DEFAULT_FLEET))
    own = repo / cfg.glossary
    return repo / cfg.fleet_glossary, own if own.is_file() else None


def _read(path: Path) -> str:
    text = gr.read_text(path.parent, path.name)
    if text is None:
        raise gr.NotConfirmed(f"{path} is missing or is not a text file")
    return text


def find_avoided(text: str, avoided: Dict[str, str]) -> List[Tuple[str, str, List[int]]]:
    """(word as first written, term to use, line numbers) per avoided word found, in order of appearance."""
    pattern = gr.avoided_pattern(avoided)
    if pattern is None:
        return []
    terms = {gr.words(word): term for word, term in avoided.items()}
    found: Dict[Tuple[str, ...], Tuple[str, str, List[int]]] = {}
    for number, line in enumerate(text.splitlines(), 1):
        for match in pattern.finditer(line):
            key = gr.words(match.group(0))
            if key not in terms and key and key[-1].endswith("s"):
                key = (*key[:-1], key[-1][:-1])
            lines = found.setdefault(key, (match.group(0), terms.get(key, "?"), []))[2]
            if number not in lines:
                lines.append(number)
    return list(found.values())


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Flag avoided glossary words in a text.")
    parser.add_argument("--repo", type=Path, default=Path("."), help="repo root (default: the current folder)")
    parser.add_argument("--text-file", type=Path, required=True, help="the raw text or the draft to read")
    args = parser.parse_args(argv)
    try:
        if not args.repo.is_dir():
            raise gr.NotConfirmed(f"{args.repo} is not a folder")
        fleet_path, repo_path = resolve_paths(args.repo.resolve())
        print(f"FLEET_GLOSSARY={fleet_path}")
        print(f"REPO_GLOSSARY={repo_path or 'none'}")
        glossaries = [gr.parse_glossary(_read(p), str(p)) for p in (fleet_path, repo_path) if p is not None]
        hits = find_avoided(_read(args.text_file.resolve()), gr.avoided_words(glossaries))
    except (gr.ConfigError, gr.NotConfirmed) as exc:
        print(f"GLOSSARY=unknown reason={exc}")
        return 3
    for word, term, lines in hits:
        print(f"AVOIDED={word} USE={term} LINES={','.join(map(str, lines))}")
    print(f"GLOSSARY={'flagged' if hits else 'clear'}")
    return 0


if __name__ == "__main__":
    # Terms and issue text can be non-ASCII; a cp1252 console would crash mid-report.
    for _stream in (sys.stdout, sys.stderr):
        _stream.reconfigure(encoding="utf-8")  # type: ignore[union-attr]  # real console streams are TextIOWrapper
    sys.exit(main())
