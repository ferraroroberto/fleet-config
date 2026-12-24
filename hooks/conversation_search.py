"""Ranked full-text search over captured conversations.

``conversation_capture`` writes one markdown capture per conversation and
``conversation_index`` digests each into ``index.md`` / ``index.json``. Those
answer *"what happened recently"* for one skill. This answers the other
question — *"which conversation was the one about X, out of everything, across
every skill"* — and hands back the identity needed to reopen it.

Four layers are searched, ranked in strict levels because they fail differently.
A better level always wins; inside a level only that level's own column score orders
rows, so a long capture or a word repeated in the body never lifts a row past a better
hit on a stronger layer. Ties go to the newest conversation.

  0. the owner's **title** holds every query term. The title is the strongest
     statement of what a conversation is about, and short, so it is its own column
     rather than a phrase lost inside a long digest.
  1. the owner's **title** holds some of the terms (the rest match elsewhere); then
     the digest **topic** of an *untitled* conversation, which the launcher shows as
     its title, so it is a title-level fit too.
  2. the rest of the **digest** (slug, summary — decisions / open loops on older
     entries) plus the topic of a titled conversation — dense and abstracted, so a
     match here is usually the conversation you meant.
  3. the **full capture text** — verbatim, so it finds the offhand detail no digest
     would ever mention ("the ferry booking reference"), and ranks last.

Tiers, not bm25 column weights or a blend: FTS5 ``bm25()`` saturates term frequency
within a column and normalises by the whole row's length, so a summed score let a
long body that repeats the word outrank a short owner title that is exactly the query.

Those levels order rows that hold every query word. A plain query also lists rows that
hold only some of them, a near spelling, or nothing at all, in the match tiers described
at ``EXACT`` below, so a search never goes empty while the index has rows.

Each ``--json`` row reports its ``match_tier`` (exact, partial, similar, closest), its
``tier`` (0-3, as numbered above, for an exact row; ``FALLBACK_TIER`` for any other) and
``rank``, the score that ordered it inside its level (lower is better). Tiers 0-1 mean
"a title-level fit"; relay callers read that. The sort inside tier 1 puts owner-title
rows before untitled-topic rows, so the order is finer than the reported tier.

Storage is a single SQLite **FTS5** database (stdlib, no dependency) for the
whole project, so one query spans every skill. It is a pure derivative of the
captures plus the index: **deleting it is always safe**, and the next indexer
run rebuilds it. That property is deliberate — it means this file can never
become the thing that loses data.

Kept up to date by :func:`sync`, called at the end of each
``conversation_index`` run (which the ``session_index`` SessionStart hook
already triggers lazily), so search is current without any new scheduling.

Usage (invoke the resolved Python path directly — a bare ``py``/``python`` is
not reliably on ``PATH`` here; see ``_lib.find_python_executable``)::

    …/python.exe hooks/conversation_search.py --project life-os --query "ferry licenses"
    …/python.exe hooks/conversation_search.py --project life-os --query "notion" --skill journal-daily
    …/python.exe hooks/conversation_search.py --project life-os --query "roast" --since 2026-07-01 --json
    …/python.exe hooks/conversation_search.py --project life-os --rebuild
"""

from __future__ import annotations

import argparse
import difflib
import heapq
import json
import logging
import re
import sqlite3
import sys
from pathlib import Path
from typing import Optional

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _lib  # noqa: E402
import runtime_files  # noqa: E402
from conversation.transcript_readers import native_id  # noqa: E402
from conversation_capture import (  # noqa: E402
    CaptureConfig,
    capture_config_from_project,
    parse_capture_header,
    strip_capture_header,
)

try:
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
    sys.stderr.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
except (AttributeError, ValueError):
    pass

logger = logging.getLogger("conversation_search")

DB_NAME = ".search.db"
# The indexer runs detached from SessionStart, so a query and a sync can overlap.
BUSY_TIMEOUT_MS = 5000
# Cap the body text stored per conversation. Keeps the db small and the FTS
# tokenizer fast; a match beyond this depth in a very long transcript is rare
# enough not to justify the size.
MAX_BODY_CHARS = 200_000

# How each harness reopens a conversation by id. Native resume is per-harness —
# a Claude session cannot be continued inside Codex — so this maps an agent to
# *its own* command rather than pretending one command fits all. An agent absent
# from this map yields no resume command, and the caller must present the
# conversation as readable-but-not-resumable rather than guessing.
RESUME_COMMANDS = {
    "claude": "claude --resume {sid}",
    "codex": "codex resume {sid}",
    "copilot": "copilot --resume={sid}",
    "antigravity": "agy --conversation={sid}",
}


def resume_command(agent: str, sid: str) -> str:
    """The command that reopens this conversation, or ``""`` when unknown."""
    if not native_id(sid):
        return ""
    template = RESUME_COMMANDS.get((agent or "").lower())
    return template.format(sid=sid) if template else ""


# ------------------------------------------------------------------ schema

# Bump on any change to the tables below: `connect` drops and recreates both on a
# mismatch, and the next `sync` repopulates them from the captures.
SCHEMA_VERSION = 1

_SCHEMA = (
    """
    CREATE TABLE conversations (
        id         INTEGER PRIMARY KEY,
        skill      TEXT NOT NULL,
        file       TEXT NOT NULL,
        path       TEXT NOT NULL UNIQUE,
        date       TEXT NOT NULL DEFAULT '',
        slug       TEXT NOT NULL DEFAULT '',
        sid        TEXT NOT NULL DEFAULT '',
        agent      TEXT NOT NULL DEFAULT '',
        title      TEXT NOT NULL DEFAULT '',
        topic      TEXT NOT NULL DEFAULT '',
        summary    TEXT NOT NULL DEFAULT '',
        decisions  TEXT NOT NULL DEFAULT '',
        open_loops TEXT NOT NULL DEFAULT '',
        turns      INTEGER NOT NULL DEFAULT 0,
        mtime      REAL NOT NULL DEFAULT 0
    )
    """,
    "CREATE VIRTUAL TABLE conv_fts USING fts5(title, topic, digest, body)",
)


def db_path(cfg: CaptureConfig) -> Path:
    """The project's search db — one file, covering every skill."""
    return cfg.root / cfg.conversations_dir / DB_NAME


def _schema_current(conn: sqlite3.Connection) -> bool:
    return conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION


def connect(path: Path) -> sqlite3.Connection:
    runtime_files.make_dirs(path.parent, parents=True, exist_ok=True)
    conn = runtime_files.connect_sqlite(path, timeout=BUSY_TIMEOUT_MS / 1000)
    # security-exempt: PRAGMA values cannot be bound; BUSY_TIMEOUT_MS is a module-level int constant
    conn.execute(f"PRAGMA busy_timeout={BUSY_TIMEOUT_MS}")
    if not _schema_current(conn):
        # The db is a pure derivative, so a stale or fresh one is rebuilt rather
        # than migrated. BEGIN IMMEDIATE plus the re-check makes a search and a
        # sync that open it together reset it exactly once.
        conn.execute("BEGIN IMMEDIATE")
        try:
            if not _schema_current(conn):
                conn.execute("DROP TABLE IF EXISTS conv_fts")
                conn.execute("DROP TABLE IF EXISTS conversations")
                for statement in _SCHEMA:
                    conn.execute(statement)
                # security-exempt: PRAGMA values cannot be bound; SCHEMA_VERSION is a module-level int constant
                conn.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
                logger.info("ℹ️ search db schema reset to v%d; the next sync repopulates it",
                            SCHEMA_VERSION)
            conn.commit()
        except sqlite3.Error:
            conn.rollback()
            raise
    return conn


# ------------------------------------------------------------------- sync


def _capture_paths(conv_dir: Path) -> "list[Path]":
    """The captures to search in one conversations dir: its own, plus ``archive/``.

    ``archive/`` is where an index decay (life-os ``_recap``) parks old captures
    so the indexer stops re-digesting them. They stay full-text searchable and
    resumable — only ``conversation_index.index_dir`` skips them, which is what
    keeps them out of the LLM digest. One level only: no
    deeper nesting is scanned.
    """
    paths = list(conv_dir.glob("*.md"))
    archive = conv_dir / "archive"
    if archive.is_dir():
        paths.extend(archive.glob("*.md"))
    return paths


def _build_row(path: Path, label: str, mtime: float, title: str,
               entry) -> "Optional[tuple[dict, str, str]]":
    """Read one capture into its ``conversations`` row plus FTS digest and body text.

    ``None`` when the file can't be read, so the caller skips it and keeps its row.
    """
    import conversation_index as ci

    try:
        text = path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return None
    fields = ci._digest_fields(entry.body) if entry else {}
    date, slug = ci._split_name(path.name)
    header = parse_capture_header(text)
    row = {
        "skill": label,
        "file": path.name,
        "path": str(path),
        "date": date,
        "slug": slug,
        "sid": (header.get("sid", "") if header else entry.sid if entry else ""),
        "agent": (header.get("agent", "") if header else entry.agent if entry else ""),
        "title": title,
        "topic": fields.get("topic", ""),
        "summary": fields.get("summary", ""),
        "decisions": fields.get("decisions", ""),
        "open_loops": fields.get("open_loops", ""),
        "turns": entry.turns if entry else 0,
        "mtime": mtime,
    }
    digest_text = " ".join(
        v for v in (slug, row["summary"], row["decisions"], row["open_loops"]) if v
    )
    return row, digest_text, strip_capture_header(text)[:MAX_BODY_CHARS]


def sync(cfg: CaptureConfig, *, rebuild: bool = False) -> int:
    """Bring the search db in line with the captures on disk. Returns # upserted.

    Incremental: a conversation is re-read only when its mtime moved or its user
    title (``titles.json``) changed. Rows whose
    capture has disappeared are dropped, so the db can't accumulate ghosts of
    deleted conversations. Archived ones (``archive/``) are kept — see
    :func:`_capture_paths`.

    Fail-open like the rest of this pipeline — a locked or corrupt db logs and
    returns 0 rather than breaking the indexer that called it (and since the db
    is a pure derivative, ``--rebuild`` always fixes it).
    """
    # Imported lazily: conversation_index imports this module for `sync`, so a
    # module-level import here would be circular.
    import conversation_index as ci

    try:
        conn = connect(db_path(cfg))
    except (sqlite3.Error, OSError) as exc:
        # OSError too: `connect` creates the parent directory, which can fail on
        # a read-only or missing tree. The hook path already swallows this, but
        # the standalone CLI would otherwise traceback instead of degrading.
        logger.error("search db unavailable: %s", exc)
        return 0

    upserted = 0
    try:
        # Write lock first, then read what is known: two overlapping syncs (the
        # indexer runs detached from SessionStart) would otherwise both see a
        # moved capture as new and the second insert would hit the first's row.
        conn.execute("BEGIN IMMEDIATE")
        if rebuild:
            conn.execute("DELETE FROM conversations")
            conn.execute("DELETE FROM conv_fts")
        known = {
            row[0]: (row[1], row[2])
            for row in conn.execute("SELECT path, mtime, title FROM conversations")
        }
        dirs = [
            (conv_dir, label, _capture_paths(conv_dir))
            for conv_dir, label in ci.conversations_dirs(cfg)
            if conv_dir.is_dir()
        ]
        # Drop rows whose capture is gone before any upsert, so a capture moved
        # between skills never has its old row alive beside its new one.
        seen = {str(path) for _, _, paths in dirs for path in paths if path.name != ci.INDEX_NAME}
        for stale in [p for p in known if p not in seen]:
            _delete(conn, stale)

        for conv_dir, label, paths in dirs:
            entries = ci.parse_index(conv_dir / ci.INDEX_NAME)
            # One sidecar per dir covers its archive/ too: archiving moves the
            # capture but keeps its filename, so its title still applies.
            titles = ci.read_titles(conv_dir)
            for path in paths:
                if path.name == ci.INDEX_NAME:
                    continue
                key = str(path)
                try:
                    mtime = path.stat().st_mtime
                except OSError:
                    continue
                title = titles.get(path.name, "")
                if (not rebuild and key in known and abs(known[key][0] - mtime) < 1
                        and known[key][1] == title):
                    continue
                built = _build_row(path, label, mtime, title, entries.get(path.name))
                if built is None:
                    continue
                row, digest_text, body_text = built
                _upsert(conn, row, digest_text, body_text)
                upserted += 1

        conn.commit()
    except sqlite3.Error as exc:
        logger.error("search sync failed: %s", exc)
        return 0
    finally:
        conn.close()
    return upserted


def _delete(conn: sqlite3.Connection, path: str) -> None:
    row = conn.execute("SELECT id FROM conversations WHERE path = ?", (path,)).fetchone()
    if row:
        conn.execute("DELETE FROM conv_fts WHERE rowid = ?", (row[0],))
        conn.execute("DELETE FROM conversations WHERE id = ?", (row[0],))


def _upsert(conn: sqlite3.Connection, row: dict, digest_text: str, body_text: str) -> None:
    """Replace this conversation's row and its FTS twin, keeping rowids aligned.

    ``conv_fts.rowid`` is always ``conversations.id`` — that join is the whole
    reason a contentless FTS table isn't used here; it keeps the ranked query a
    single statement.
    """
    _delete(conn, row["path"])
    cur = conn.execute(
        """INSERT INTO conversations
           (skill, file, path, date, slug, sid, agent, title, topic, summary, decisions,
            open_loops, turns, mtime)
           VALUES (:skill, :file, :path, :date, :slug, :sid, :agent, :title, :topic,
                   :summary, :decisions, :open_loops, :turns, :mtime)""",
        row,
    )
    conn.execute(
        "INSERT INTO conv_fts (rowid, title, topic, digest, body) VALUES (?, ?, ?, ?, ?)",
        (cur.lastrowid, row["title"], row["topic"], digest_text, body_text),
    )


# ------------------------------------------------------------------ query

# Ranking is strict levels, never a blend — see the module docstring. ``bm25()`` with
# every other column weighted 0 is a per-column score: negative when that column holds
# a query term, exactly 0 when it does not. Column order matches the ``conv_fts``
# schema: title, topic, digest, body. ``s_sum`` scores topic and digest together, the
# summary level.
_SCORES = (
    "bm25(conv_fts, 1.0, 0.0, 0.0, 0.0) AS s_title, "
    "bm25(conv_fts, 0.0, 1.0, 0.0, 0.0) AS s_topic, "
    "bm25(conv_fts, 0.0, 1.0, 1.0, 0.0) AS s_sum, "
    "bm25(conv_fts, 0.0, 0.0, 0.0, 1.0) AS s_body"
)
# 0 the owner title holds every term, 1 some terms, 2 an untitled conversation's topic
# (the title the launcher shows), 3 digest or a titled conversation's topic, 4 body.
_LEVEL = (
    "CASE WHEN all_title THEN 0 WHEN s_title < 0 THEN 1 "
    "WHEN title = '' AND s_topic < 0 THEN 2 WHEN s_sum < 0 THEN 3 ELSE 4 END"
)
# The reported ``tier``: levels 0 and 1 stay the title-level fits relay callers key on.
_TIER = "CASE lvl WHEN 0 THEN 0 WHEN 1 THEN 1 WHEN 2 THEN 1 WHEN 3 THEN 2 ELSE 3 END"
# Lower is better, like bm25 itself. Only the deciding level's own column counts.
_RANK = (
    "CASE lvl WHEN 0 THEN s_title WHEN 1 THEN s_title WHEN 2 THEN s_topic "
    "WHEN 3 THEN s_sum ELSE s_body END"
)
_ROW_COLS = ("skill, file, path, date, slug, sid, agent, title, topic, summary, decisions, "
             "open_loops, turns")


# Syntax FTS5 acts on. The operators are matched **uppercase only, and that is
# load-bearing** — FTS5 is case-sensitive about them, so ``salt OR pepper`` is a
# union while ``salt or pepper`` is three ordinary terms (verified against
# SQLite 3.50.4). Do NOT add ``re.IGNORECASE`` or lowercase these alternatives
# "for robustness": it would route every query containing a stray lowercase
# ``and``/``or``/``not``/``near`` down the raw path, where it is a term rather
# than an operator — so the common typed phrase silently stops prefix-matching,
# and a deliberate union is the only thing that still looks right. The ``\b``
# anchors matter for the same reason: without them ``NOTES`` matches ``NOT``
# and ``ANDROID`` matches ``AND``.
_FTS5_SYNTAX = re.compile(r'["*^():]|\b(?:AND|OR|NOT|NEAR)\b')


def _looks_like_fts5(query: str) -> bool:
    """True when the query carries syntax the user plainly meant for FTS5.

    The gate that keeps two audiences apart. Anyone reaching for an operator
    gets their query untouched; everyone else — the overwhelming majority,
    typing words into a search box — is routed through ``_quote_terms`` so an
    unfinished word can still match.
    """
    return bool(_FTS5_SYNTAX.search(query))


def _terms(query: str) -> "list[str]":
    """The query's words, with any double quote dropped so each can be quoted safely."""
    return [t for t in (t.replace('"', "") for t in query.split()) if t]


def _prefix(term: str) -> str:
    return f'"{term}"*'


def _quote_terms(query: str) -> str:
    """Re-express a query as quoted terms ANDed, every one a prefix.

    Quoting neutralises bare punctuation a user naturally types — ``notion:``,
    ``--resume``, ``what's`` — which is FTS5 *syntax* and would otherwise
    surface as a SQL error.

    The trailing ``*`` is what makes an unfinished word findable: FTS5 matches
    a bare term as a *complete token*, so ``head`` matches nothing until
    ``headphones`` is finished. People abbreviate anywhere in a query, not only
    the word under the cursor, so every term is a prefix: ``virtual comm`` finds
    "virtual communication".

    Quoting first is also what makes the prefix safe: a bare ``*`` is a hard
    FTS5 error ("unknown special query"), where ``"*"*`` and ``"--"*`` both
    parse and simply match nothing.
    """
    return " ".join(_prefix(t) for t in _terms(query))


def _ranked(conn: sqlite3.Connection, match: str, filters: "list[str]", fparams: list,
            limit: int) -> list:
    """Run the ranked query for one FTS5 expression, filtered and capped.

    Inner select: the per-column scores plus whether the owner title alone satisfies the
    whole expression (a column filter over the same expression). Middle: the level.
    Outer: tier, rank and the order. SQLite cannot reuse a select alias in a sibling
    column, hence the nesting. Each row starts with the conversation's id.
    """
    where = " AND ".join(["conv_fts MATCH ?", *filters])
    sql = (
        f"SELECT id, {_ROW_COLS}, {_RANK} AS rank, {_TIER} AS tier FROM ("
        f"SELECT *, {_LEVEL} AS lvl FROM ("
        f"SELECT c.id, c.skill, c.file, c.path, c.date, c.slug, c.sid, c.agent, c.title, "
        f"       c.topic, c.summary, c.decisions, c.open_loops, c.turns, c.mtime, {_SCORES}, "
        "       t.rid IS NOT NULL AS all_title "
        "FROM conv_fts JOIN conversations c ON c.id = conv_fts.rowid "
        "LEFT JOIN (SELECT rowid AS rid FROM conv_fts WHERE conv_fts MATCH ?) t ON t.rid = c.id "
        f"WHERE {where})) "
        "ORDER BY lvl, rank, date DESC, mtime DESC LIMIT ?"
    )
    # An expression that cannot take a title column filter (it parsed for the main
    # match, so this is rare) degrades to "no row has every term in its title" rather
    # than failing the search; `""` matches nothing.
    title_match = f"title : ({match})"
    try:
        conn.execute("SELECT 1 FROM conv_fts WHERE conv_fts MATCH ? LIMIT 1", (title_match,))
    except sqlite3.OperationalError:
        title_match = '""'
    # security-exempt: the variable parts are constant clauses with placeholders; every value is bound
    return conn.execute(sql, [title_match, match, *fparams, limit]).fetchall()


# ------------------------------------------------------------ match tiers
#
# The contract folder-explorer (``src/search_tiers.py``) and task-os
# (``src/tasks/search.py``) rank by, so the fleet's search boxes behave alike. A plain
# query's words are matched one by one, every word a prefix, and each row lands in one
# tier; tiers never interleave, best first:
#
#   exact    every word matches somewhere (the levels above order these rows).
#   partial  at least half the words match; more matched words first.
#   similar  at least half the words match counting near words: a letters-only word
#            of NEAR_MIN+ letters matches a vocabulary word one edit off (a swap of two
#            letters is one edit), two for a word of TWO_EDIT_MIN+ letters. Asked only
#            when the tiers above leave room under the limit.
#   closest  asked only when nothing above matched: the rows whose words look most
#            like the query's, else the newest rows, so the list is never empty while
#            the index holds a row the filters keep.
#
# A query with explicit FTS5 operators is exact-only: its author asked for that logic.

EXACT, PARTIAL, SIMILAR, CLOSEST = "exact", "partial", "similar", "closest"
# The numeric `tier` of a row that did not match every word. Above every layer tier, so
# a caller that acts on a title-level fit (tier 0-1) never acts on a guess.
FALLBACK_TIER = 4
# Shorter words have too many one-edit neighbours to be worth reading as a typo.
NEAR_MIN = 4
TWO_EDIT_MIN = 8
# Near words kept per query word, the nearest first; each one widens what matches.
MAX_NEAR = 40
CLOSEST_LIMIT = 20
# Vocabulary words a closest lookup keeps per query word.
CLOSEST_WORDS = 20
# How much longer or shorter than the query word a vocabulary word may be and still count as closest.
CLOSEST_LENGTH_SLACK = 3


def _needed(words: int) -> int:
    """Words a row must hold for ``partial`` or ``similar``: at least half of them."""
    return (words + 1) // 2


def _edits(a: str, b: str, cap: int) -> int:
    """Optimal-string-alignment distance from ``a`` to ``b``, or ``cap + 1`` once it exceeds ``cap``."""
    if abs(len(a) - len(b)) > cap:
        return cap + 1
    before: list = []
    prev = list(range(len(b) + 1))
    for i in range(1, len(a) + 1):
        cur = [i] + [0] * len(b)
        for j in range(1, len(b) + 1):
            cost = a[i - 1] != b[j - 1]
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + cost)
            if i > 1 and j > 1 and a[i - 1] == b[j - 2] and a[i - 2] == b[j - 1]:
                cur[j] = min(cur[j], before[j - 2] + 1)
        if min(cur) > cap:
            return cap + 1
        before, prev = prev, cur
    return prev[-1]


class _Vocabulary:
    """The index's own words, read once per search through an ``fts5vocab`` view.

    The view lives in the temp schema, so it is gone with the connection and the
    index needs no second table to stay in step.
    """

    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn
        self._by_length: "Optional[dict[int, list[str]]]" = None

    def _words(self, low: int, high: int) -> "list[str]":
        if self._by_length is None:
            self._conn.execute(
                "CREATE VIRTUAL TABLE IF NOT EXISTS temp.conv_vocab USING fts5vocab(main, conv_fts, row)")
            self._by_length = {}
            for (word,) in self._conn.execute("SELECT term FROM temp.conv_vocab"):
                self._by_length.setdefault(len(word), []).append(word)
        return [w for n in range(max(1, low), high + 1) for w in self._by_length.get(n, ())]

    def near(self, term: str) -> "list[str]":
        """Words one edit from ``term`` (two from a long one), nearest first; none for a short or non-letter term."""
        word = term.casefold()
        if len(word) < NEAR_MIN or not word.isalpha():
            return []
        cap = 2 if len(word) >= TWO_EDIT_MIN else 1
        found = [(d, abs(len(w) - len(word)), w)
                 for w in self._words(len(word) - cap, len(word) + cap)
                 if w != word and (d := _edits(word, w, cap)) <= cap]
        return [w for _, _, w in sorted(found)[:MAX_NEAR]]

    def closest(self, term: str) -> "list[tuple[str, float]]":
        """The words most like ``term`` with their similarity, 0 to 1, best first."""
        word = term.casefold()
        matcher = difflib.SequenceMatcher(b=word, autojunk=False)
        scored = []
        for w in self._words(len(word) - CLOSEST_LENGTH_SLACK, len(word) + CLOSEST_LENGTH_SLACK):
            matcher.set_seq1(w)
            if matcher.quick_ratio() > 0 and (score := matcher.ratio()) > 0:
                scored.append((score, w))
        return [(w, round(s, 3)) for s, w in heapq.nlargest(CLOSEST_WORDS, scored)]


def _row_ids(conn: sqlite3.Connection, match: str) -> "set[int]":
    return {r[0] for r in conn.execute("SELECT rowid FROM conv_fts WHERE conv_fts MATCH ?", (match,))}


def _either(words: "list[str]") -> str:
    return " OR ".join(f'"{w}"' for w in words)


def _ranked_ids(conn: sqlite3.Connection, ids: "list[int]", match: str, filters: "list[str]",
                fparams: list) -> list:
    """Rows among ``ids`` the filters keep, in level order for ``match``, which every one of them hits."""
    if not ids:
        return []
    marks = ", ".join("?" for _ in ids)
    return _ranked(conn, match, [*filters, f"c.id IN ({marks})"], [*fparams, *ids], len(ids))


def _fallback_tiers(conn: sqlite3.Connection, terms: "list[str]", filters: "list[str]",
                    fparams: list, room: int) -> "list[tuple[tuple, str]]":
    """The partial and similar rows for ``terms``, best first, at most ``room`` of them."""
    words, needed = len(terms), _needed(len(terms))
    hits = [_row_ids(conn, _prefix(t)) for t in terms]
    matched: "dict[int, int]" = {}
    for rows in hits:
        for rid in rows:
            matched[rid] = matched.get(rid, 0) + 1
    out: "list[tuple[tuple, str]]" = []
    partial = [rid for rid, m in matched.items() if needed <= m < words]
    if partial:
        ranked = _ranked_ids(conn, partial, " OR ".join(_prefix(t) for t in terms), filters, fparams)
        ranked.sort(key=lambda row: -matched[row[0]])
        out += [(row, PARTIAL) for row in ranked[:room]]
    if len(out) >= room:
        return out

    vocab = _Vocabulary(conn)
    near_words = [vocab.near(t) for t in terms]
    near: "dict[int, int]" = {}
    for exact_rows, nearby in zip(hits, near_words):
        for rid in (_row_ids(conn, _either(nearby)) - exact_rows) if nearby else ():
            near[rid] = near.get(rid, 0) + 1
    similar = [rid for rid, n in near.items() if matched.get(rid, 0) < needed <= matched.get(rid, 0) + n]
    if similar:
        expr = " OR ".join([*(_prefix(t) for t in terms), *(f'"{w}"' for ws in near_words for w in ws)])
        ranked = _ranked_ids(conn, similar, expr, filters, fparams)
        ranked.sort(key=lambda row: -(matched.get(row[0], 0) + near[row[0]]))
        out += [(row, SIMILAR) for row in ranked[:room - len(out)]]
    return out


def _closest(conn: sqlite3.Connection, terms: "list[str]", filters: "list[str]", fparams: list,
             limit: int) -> "list[tuple[tuple, str]]":
    """The rows whose words look most like the query's, else the newest rows."""
    vocab = _Vocabulary(conn)
    score: "dict[int, float]" = {}
    for term in terms:
        best: "dict[int, float]" = {}
        for word, similarity in vocab.closest(term):
            for rid in _row_ids(conn, f'"{word}"'):
                best[rid] = max(best.get(rid, 0.0), similarity)
        for rid, s in best.items():
            score[rid] = score.get(rid, 0.0) + s / len(terms)
    where = f"WHERE {' AND '.join(filters)}" if filters else ""
    rows = conn.execute(
        f"SELECT c.id, {', '.join('c.' + c.strip() for c in _ROW_COLS.split(','))}, c.mtime "
        f"FROM conversations c {where}", fparams).fetchall()
    # Newest first, then a stable sort by score keeps that order among equal scores.
    rows.sort(key=lambda r: (r[4], r[-1]), reverse=True)
    rows.sort(key=lambda r: -score.get(r[0], 0.0))
    # Rank stays "lower is better", like bm25: the negated similarity.
    return [((*r[:-1], -round(score.get(r[0], 0.0), 3), FALLBACK_TIER), CLOSEST)
            for r in rows[:min(limit, CLOSEST_LIMIT)]]


def search(
    cfg: CaptureConfig,
    query: str,
    *,
    skill: Optional[str] = None,
    since: Optional[str] = None,
    limit: int = 20,
) -> "list[dict]":
    """Ranked matches, best first, each with its match tier. ``[]`` when the db is absent."""
    path = db_path(cfg)
    if not path.exists():
        return []

    # A plain bag of words is rewritten up front rather than after a parse
    # failure: it parses fine, it just cannot match an unfinished word, so a
    # raw-first order would have no rescue path to reach. Decided before
    # the db is opened so an empty query costs nothing and leaks nothing.
    plain = not _looks_like_fts5(query)
    expr = _quote_terms(query) if plain else query
    if not expr.strip():
        return []

    try:
        conn = connect(path)
    except (sqlite3.Error, OSError) as exc:
        logger.error("search db unavailable: %s", exc)
        return []

    filters: "list[str]" = []
    fparams: list = []
    if skill:
        filters.append("c.skill = ?")
        fparams.append(skill)
    if since:
        filters.append("c.date >= ?")
        fparams.append(since)
    try:
        try:
            rows = _ranked(conn, expr, filters, fparams, limit)
        except sqlite3.OperationalError as exc:
            # Operator syntax FTS5 refused — a bare `*`, `notion:`, an
            # unbalanced paren. Re-read it literally instead of surfacing a
            # SQL error. Only the raw path can land here with a retry worth
            # running; a query already quoted would just fail identically.
            retry = _quote_terms(query)
            if retry == expr or not retry.strip():
                logger.error("unparseable query %r: %s", query, exc)
                return []
            plain = True
            try:
                rows = _ranked(conn, retry, filters, fparams, limit)
            except sqlite3.OperationalError as exc:
                logger.error("unparseable query %r: %s", query, exc)
                return []
        tiered = [(row, EXACT) for row in rows]
        if plain and len(tiered) < limit:
            terms = _terms(query)
            tiered += _fallback_tiers(conn, terms, filters, fparams, limit - len(tiered))
            if not tiered:
                tiered = _closest(conn, terms, filters, fparams, limit)
                logger.info("ℹ️ no word matched %r; listing the %d closest conversations",
                            query, len(tiered))
    except sqlite3.OperationalError as exc:
        logger.error("search failed for %r: %s", query, exc)
        return []
    finally:
        conn.close()

    cols = ["skill", "file", "path", "date", "slug", "sid", "agent",
            "title", "topic", "summary", "decisions", "open_loops", "turns", "rank", "tier"]
    out = []
    for row, match_tier in tiered:
        item = dict(zip(cols, row[1:]))
        if match_tier != EXACT:
            item["tier"] = FALLBACK_TIER
        item["match_tier"] = match_tier
        item["resume"] = resume_command(item["agent"], item["sid"])
        item["resumable"] = bool(item["resume"])
        out.append(item)
    return out


# -------------------------------------------------------------------- CLI


def _render(results: "list[dict]") -> str:
    if not results:
        return "no matches"
    lines = []
    for i, r in enumerate(results, 1):
        lines.append(f"{i}. [{r['skill']}] {r['date']} · {r['title'] or r['topic'] or r['slug']}")
        if r["summary"] and r["summary"].lower() != "none":
            lines.append(f"     summary: {r['summary']}")
        if r["decisions"] and r["decisions"].lower() != "none":
            lines.append(f"     decisions: {r['decisions']}")
        if r["open_loops"] and r["open_loops"].lower() != "none":
            lines.append(f"     open loops: {r['open_loops']}")
        lines.append(f"     file: {r['path']}")
        # An unresumable hit is stated as such — the transcript is gone or the
        # agent has no resume command. Never printed as a silent omission.
        lines.append(
            f"     resume: {r['resume']}" if r["resumable"]
            else "     resume: unavailable (unknown harness or session identity)"
        )
        lines.append("")
    return "\n".join(lines).rstrip()


def resolve_config(project: Optional[str], cwd: Optional[str]) -> Optional[CaptureConfig]:
    reg = _lib.load_registry()
    if project:
        match = next((p for p in reg.projects if p.name == project), None)
    else:
        match = _lib.detect_project(Path(cwd or "."), reg)
    return capture_config_from_project(match) if match else None


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(message)s", stream=sys.stderr)
    ap = argparse.ArgumentParser(description="Search captured conversations.")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--project", help="project name from projects.toml")
    g.add_argument("--cwd", help="resolve the project by a cwd path")
    ap.add_argument("--query", help="search terms")
    ap.add_argument("--skill", help="restrict to one skill")
    ap.add_argument("--since", help="only conversations on/after this YYYY-MM-DD")
    ap.add_argument("--limit", type=int, default=20)
    ap.add_argument("--json", action="store_true", help="machine-readable output")
    ap.add_argument("--rebuild", action="store_true",
                    help="drop and rebuild the index from captures, then exit")
    args = ap.parse_args()

    cfg = resolve_config(args.project, args.cwd)
    if cfg is None:
        print("project not found or not opted into capture", file=sys.stderr)
        return 1

    if args.rebuild:
        n = sync(cfg, rebuild=True)
        print(f"rebuilt — {n} conversation{'' if n == 1 else 's'} indexed")
        return 0

    if not args.query:
        ap.error("--query is required unless --rebuild is given")

    results = search(cfg, args.query, skill=args.skill, since=args.since, limit=args.limit)
    if args.json:
        print(json.dumps(results, indent=2, ensure_ascii=False))
    else:
        print(_render(results))
    return 0


if __name__ == "__main__":
    sys.exit(main())
