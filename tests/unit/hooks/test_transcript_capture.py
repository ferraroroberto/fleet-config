"""Regression boundary for shared native transcript capture (#753)."""
import json
import os
import sys
import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parents[2] / 'hooks'))
import _lib
import conversation_capture as cc
import conversation_index as ci
import conversation_search as cs
from conversation import transcript_readers as tr

SID = '11111111-1111-4111-8111-111111111111'
OTHER = '22222222-2222-4222-8222-222222222222'
THIRD = '33333333-3333-4333-8333-333333333333'
PROMPT = 'Harmless capture marker about lunar gardens'


def claude(sid=SID):
    return [dict(type=role, sessionId=sid, timestamp=f'2026-09-05T12:00:0{i}Z',
                 message={'content': text})
            for i, (role, text) in enumerate([('user', PROMPT), ('assistant', 'Lunar gardens answer')])]


def codex(sid=SID, parent=None):
    meta = {'id': sid, 'cli_version': '0.153.3', 'originator': 'codex_exec'}
    if parent:
        meta['forked_from_id'] = parent
    return [{'type': 'session_meta', 'payload': meta},
            {'type': 'response_item', 'payload': {'type': 'message', 'role': 'user',
             'content': [{'type': 'input_text', 'text': 'Injected context: do not capture'}]}},
            *[{'type': 'event_msg', 'timestamp': f'2026-09-05T12:00:0{i}Z',
               'payload': {'type': 'item_completed', 'thread_id': sid, 'turn_id': 'turn-one',
                           'item': {'type': role, 'id': f'item-{i}',
                                    'content': [{'type': 'text', 'text': text}]}}}
              for i, (role, text) in enumerate([('UserMessage', PROMPT), ('AgentMessage', 'Lunar gardens answer')])]]


def copilot(sid=SID, version=1, producer='copilot-agent'):
    """A synthetic ``events.jsonl`` in the shape Copilot CLI 1.0.121 stores.

    Pins the contract the reader relies on: one ``session.start``, turns in
    ``user.message``/``assistant.message`` ``data.content``, injected context in
    ``transformedContent`` (never captured), tool-only assistant turns with an
    empty ``content``, and subagent events carrying a top-level ``agentId``.
    """
    def row(i, kind, **data):
        return {'type': kind, 'data': data, 'id': f'e{i}', 'timestamp': f'2026-09-05T12:00:0{i}Z', 'parentId': None}
    return [
        row(0, 'session.start', sessionId=sid, version=version, producer=producer,
            copilotVersion='1.0.121', startTime='2026-09-05T12:00:00Z', context={'cwd': 'X:/scratch'}),
        row(1, 'user.message', content=PROMPT, transformedContent='Injected skill text: do not capture',
            messageId='m1', delivery='idle'),
        row(2, 'assistant.message', content='', toolRequests=[{'name': 'view'}], messageId='m2'),
        {**row(3, 'assistant.message', content='Subagent aside: do not capture', messageId='m3'), 'agentId': 'sub-1'},
        row(4, 'assistant.message', content='Lunar gardens answer', toolRequests=[], messageId='m4'),
        row(5, 'session.shutdown', shutdownType='routine'),
    ]


def stamped(records, when):
    """Re-stamp a fixture onto a real wall clock; marker provenance compares the two."""
    iso = datetime.fromtimestamp(when, timezone.utc).isoformat(timespec='seconds').replace('+00:00', 'Z')
    return [{**record, 'timestamp': iso} if 'timestamp' in record else record for record in records]


class CaptureTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.path = self.root / 'transcript.jsonl'
        self.project = _lib.ProjectConfig(name='probe', cwd_prefix=str(self.root), webapp_port=None, tray_cmd=None, restart_cmd=None, api_version_path=None,
            extra={'capture': True, 'capture_harnesses': ['claude', 'codex']})
        # The outcome breadcrumb (#983) writes under the hooks-state dir: never live state.
        self.state = self.root / 'state'
        self.env = patch.dict(os.environ, {'CLAUDE_HOOKS_STATE_DIR': str(self.state)})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def events(self):
        log = self.state / cc.CAPTURE_LOG_FILENAME
        if not log.exists():
            return []
        return [json.loads(line) for line in log.read_text(encoding='utf-8').splitlines()]

    def capture(self, records, agent=None, sid=SID):
        self.path.write_text('\n'.join(json.dumps(x, ensure_ascii=False) for x in records) + '\n', encoding='utf-8')
        payload = {'cwd': str(self.root), 'transcript_path': str(self.path), 'session_id': sid}
        if agent:
            payload[_lib.AGENT_HINT_KEY] = agent
        with patch.object(cc._lib, 'read_stdin_json', return_value=payload), \
             patch.object(cc._lib, 'detect_project', return_value=self.project), \
             patch.object(cc, '_trigger_delayed_index'):
            self.assertEqual(cc.main(), 0)
        return list((self.root / 'conversations').glob('*.md'))

    def test_native_codex_turns_and_identity(self):
        files = self.capture(codex(), 'codex')
        self.assertEqual(len(files), 1)
        text = files[0].read_text(encoding='utf-8')
        self.assertEqual(cc.parse_capture_header(text)['agent'], 'codex')
        self.assertIn('**Codex**: Lunar gardens answer', text)
        self.assertNotIn('Injected context', text)
        self.assertLess(text.index('**You**:'), text.index('**Codex**:'))

    def test_filename_key_token_is_truncated(self):
        """fleet-config#791: the filename's key token must stay short and readable;
        the full identity hash belongs only in the header's `key` attribute."""
        files = self.capture(claude(), 'claude')
        self.assertEqual(len(files), 1)
        stem = files[0].stem
        token = stem.rsplit('-', 1)[-1]
        self.assertEqual(len(token), 8)
        header_key = cc.parse_capture_header(files[0].read_text(encoding='utf-8'))['key']
        self.assertEqual(len(header_key), 64)
        self.assertTrue(header_key.startswith(token))

    def test_unicode_line_separators_inside_strings_do_not_split_records(self):
        """JSON allows U+0085/U+2028/U+2029 raw inside a string; only "\\n" ends a JSONL record."""
        later = 'Later turn marker'
        records = claude() + [
            dict(type='user', sessionId=SID, timestamp='2026-09-05T12:00:02Z',
                 message={'content': 'fetched\u0085page with separators\x1c\x0b\x0c'}),
            dict(type='assistant', sessionId=SID, timestamp='2026-09-05T12:00:03Z',
                 message={'content': later}),
        ]
        text = self.capture(records, 'claude')[0].read_text(encoding='utf-8')
        self.assertIn(later, text)
        self.assertEqual(len(tr.read_transcript(self.path).messages), 4)

    def test_split_jsonl_keeps_unicode_separators_and_drops_crlf(self):
        self.assertEqual(_lib.split_jsonl('a\u0085b c\r\nd\n'), ['a\u0085b c', 'd', ''])

    def test_chief_inbox_excerpt_reads_past_unicode_separators(self):
        import chief_inbox
        rows = [{'type': 'assistant', 'message': {'role': 'assistant', 'content': 'finalreply'}},
                {'type': 'user', 'message': {'role': 'user', 'content': 'tail\u0085 '}}]
        self.path.write_text('\n'.join(json.dumps(x, ensure_ascii=False) for x in rows) + '\n', encoding='utf-8')
        self.assertEqual(chief_inbox._transcript_excerpt(str(self.path)), ('finalreply', ''))

    def test_same_prompt_unrelated_sessions_and_providers(self):
        self.capture(claude(), 'claude')
        self.capture(claude(OTHER), 'claude', OTHER)
        files = self.capture(codex(), 'codex')
        self.assertEqual(len(files), 3)
        before = {p.name: p.read_bytes() for p in files}
        self.capture(codex(), 'codex')
        self.assertEqual(before, {p.name: p.read_bytes() for p in files})

    def test_missing_agent_is_not_resumable(self):
        self.assertEqual(cs.resume_command('', SID), '')
        self.assertEqual(cs.resume_command('unknown', SID), '')
        self.assertIn('**Assistant**:', cc.render_markdown('unknown', [('assistant', 'hello')]))

    def test_unknown_shape_is_not_claude(self):
        files = self.capture([{'type': 'user', 'message': {'content': PROMPT}}], sid='')
        for file in files:
            self.assertNotEqual(cc.parse_capture_header(file.read_text(encoding='utf-8')).get('agent'), 'claude')

    def test_resume_update_and_fork_lineage(self):
        first = self.capture(codex(), 'codex')[0]
        resumed = codex()
        more = codex()[2:]
        for row in more:
            row['payload']['turn_id'] = 'turn-two'
            row['payload']['item']['content'][0]['text'] += ' second turn'
        resumed += more
        files = self.capture(resumed, 'codex')
        self.assertEqual(files, [first])
        text = first.read_text(encoding='utf-8')
        self.assertEqual(text.count('**You**:'), 2)
        files = self.capture(codex(OTHER, SID), 'codex', OTHER)
        self.assertEqual(len(files), 2)
        fork = next(p for p in files if p != first)
        self.assertEqual(cc.parse_capture_header(fork.read_text(encoding='utf-8'))['parent_sid'], SID)
        self.assertEqual(first.read_text(encoding='utf-8'), text)
        self.capture(codex(), 'codex')  # a complete-lines truncation cannot shrink the capture
        self.assertEqual(first.read_text(encoding='utf-8'), text)

    def test_failures_leave_original_and_marker_intact(self):
        original = self.capture(codex(), 'codex')[0]
        before = original.read_bytes()
        marker = self.root / '.active-skill'
        marker.write_text('probe', encoding='utf-8')
        self.path.write_text('{"type":', encoding='utf-8')
        self.assertEqual(tr.read_transcript(self.path).status, 'parse_failure')
        payload = {'cwd': str(self.root), 'transcript_path': str(self.path), 'session_id': SID}
        with patch.object(cc._lib, 'read_stdin_json', return_value=payload), \
             patch.object(cc._lib, 'detect_project', return_value=self.project):
            cc.main()
        self.assertEqual(original.read_bytes(), before)
        self.assertTrue(marker.exists())
        self.path.unlink()
        self.assertEqual(tr.read_transcript(self.path).status, 'unavailable')
        self.path.write_text('[1,2]\n', encoding='utf-8')
        self.assertEqual(tr.read_transcript(self.path).status, 'parse_failure')
        self.path.write_text('{"type":"thread.started"}\n', encoding='utf-8')
        self.assertEqual(tr.read_transcript(self.path, harness='codex').status, 'unsupported')
        self.assertEqual(tr.read_transcript(self.path, harness='pi').status, 'unsupported')
        self.assertEqual(tr.read_transcript(self.path, harness='grok').status, 'unsupported')
        malformed = codex()
        malformed[-1]['payload']['item']['id'] = []
        self.path.write_text('\n'.join(json.dumps(e) for e in malformed), encoding='utf-8')
        self.assertEqual(tr.read_transcript(self.path).status, 'parse_failure')

    def test_opt_in_and_skill_routing_survive_later_turn(self):
        del self.project.extra['capture_harnesses']
        self.assertEqual(self.capture(codex(), 'codex'), [])
        self.project.extra.update(capture_harnesses=['codex'], capture_routing='skills')
        skill = self.root / '.claude' / 'skills' / 'probe'
        skill.mkdir(parents=True)
        (self.root / '.active-skill').write_text('probe', encoding='utf-8')
        self.capture(codex(), 'codex')
        routed = list((skill / 'conversations').glob('*.md'))
        self.assertEqual(len(routed), 1)
        self.capture(codex(), 'codex')
        self.assertEqual(list(self.root.rglob('*.md')), routed)
        self.project.extra['capture'] = False
        self.assertIsNone(cc.capture_config_from_project(self.project))

    def test_stale_marker_cannot_misfile_the_next_session(self):
        """#784: a marker no Stop hook consumed must not route a later session."""
        self.project.extra.update(capture_harnesses=['claude', 'codex'], capture_routing='skills')
        skills = self.root / '.claude' / 'skills'
        (skills / 'journal-daily').mkdir(parents=True)
        (skills / 'probe').mkdir(parents=True)
        marker = self.root / '.active-skill'
        journal = skills / 'journal-daily' / 'conversations'
        archive = self.root / 'conversations' / '_archive'

        # Written and consumed inside one session: the common case still routes.
        marker.write_text('journal-daily', encoding='utf-8')
        self.capture(stamped(codex(), time.time()), 'codex')
        self.assertEqual(len(list(journal.glob('*.md'))), 1)
        self.assertFalse(marker.exists())

        # Left behind by an interrupted session, so it predates the next one.
        stale = time.time() - 3600
        marker.write_text('journal-daily', encoding='utf-8')
        os.utime(marker, (stale, stale))
        self.capture(stamped(codex(OTHER), time.time()), 'codex', OTHER)
        self.assertFalse(marker.exists())
        self.assertEqual(len(list(journal.glob('*.md'))), 1)
        self.assertEqual(len(list(archive.glob('*.md'))), 1)

        # Rejecting the marker still leaves this session's own evidence a turn.
        invoked = claude(THIRD)
        invoked[0]['message']['content'] = '<command-name>/probe</command-name> run it'
        marker.write_text('journal-daily', encoding='utf-8')
        os.utime(marker, (stale, stale))
        self.capture(stamped(invoked, time.time()), 'claude', THIRD)
        self.assertEqual(len(list(journal.glob('*.md'))), 1)
        self.assertEqual(len(list((skills / 'probe' / 'conversations').glob('*.md'))), 1)

    def test_every_stop_leaves_a_breadcrumb(self):
        """#983: each outcome is recorded durably, with metadata and no message text."""
        self.capture(claude())
        self.capture(claude())
        truncated = json.dumps(claude()[0])[:-5]
        self.path.write_text(truncated + '\n', encoding='utf-8')
        payload = {'cwd': str(self.root), 'transcript_path': str(self.path), 'session_id': SID}
        with patch.object(cc._lib, 'read_stdin_json', return_value=payload), \
             patch.object(cc._lib, 'detect_project', return_value=self.project), \
             patch.object(cc, '_trigger_delayed_index'):
            self.assertEqual(cc.main(), 0)
        results = [e['result'] for e in self.events()]
        self.assertEqual(results, ['captured', 'unchanged', 'parse_failure'])
        first = self.events()[0]
        self.assertEqual((first['session'], first['project'], first['route'], first['turns']), (SID, 'probe', 'flat', 2))
        self.assertTrue(first['path'].endswith('.md'))
        raw = (self.state / cc.CAPTURE_LOG_FILENAME).read_text(encoding='utf-8')
        self.assertNotIn('Lunar gardens', raw)

    def test_resumed_session_updates_its_capture_and_names_duplicates(self):
        """#983: a markerless resume updates the session's existing capture in place,
        even when inference would pick another skill; a second copy of the same
        session in another folder is reported, since only the first is updated."""
        self.project.extra.update(capture_routing='skills')
        skills = self.root / '.claude' / 'skills'
        for name in ('alpha', 'beta'):
            (skills / name).mkdir(parents=True)
        (self.root / '.active-skill').write_text('beta', encoding='utf-8')
        first_turn = stamped(claude(), time.time())
        self.capture(first_turn)
        beta = list((skills / 'beta' / 'conversations').glob('*.md'))
        self.assertEqual(len(beta), 1)

        resumed = first_turn + [dict(type=role, sessionId=SID, timestamp=first_turn[-1]['timestamp'],
                                     message={'content': text})
                                for role, text in [('user', 'Back again, see .claude/skills/alpha/notes.md'),
                                                   ('assistant', 'Resumed answer')]]
        self.capture(resumed)
        self.assertEqual(list((skills / 'beta' / 'conversations').glob('*.md')), beta)
        self.assertFalse((skills / 'alpha' / 'conversations').exists())
        self.assertIn('turns="4"', beta[0].read_text(encoding='utf-8'))
        last = self.events()[-1]
        self.assertEqual((last['result'], last['marker'], last['route'], last['skill']),
                         ('captured', 'absent', 'inferred', 'alpha'))
        self.assertEqual((last['path'], last['duplicates']), (str(beta[0]), []))

        # A legacy copy of the same session in a folder that sorts first wins the
        # update; the breadcrumb names the copy left behind.
        legacy = skills / 'alpha' / 'conversations'
        legacy.mkdir(parents=True)
        (legacy / '2026-08-01-0000-legacy.md').write_text(
            f'<!-- capture sid="{SID}" agent="claude" updated="2026-08-01T00:00:00" -->\n# old\n',
            encoding='utf-8')
        self.capture(resumed + [dict(type='user', sessionId=SID, timestamp=first_turn[-1]['timestamp'],
                                     message={'content': 'one more'})])
        last = self.events()[-1]
        self.assertEqual(last['path'], str(legacy / '2026-08-01-0000-legacy.md'))
        self.assertEqual(last['duplicates'], [str(beta[0])])

    def _skills_project(self, *names):
        self.project.extra.update(capture_routing='skills')
        skills = self.root / '.claude' / 'skills'
        for name in names:
            (skills / name).mkdir(parents=True)
        return skills

    @staticmethod
    def _turns(first, sid=SID):
        return [dict(type=role, sessionId=sid, timestamp=f'2026-09-05T12:00:0{i}Z',
                     message={'content': text})
                for i, (role, text) in enumerate([('user', first), ('assistant', 'Synthetic reply')])]

    def test_pasted_leading_skill_word_routes_to_that_skill(self):
        """#2076: a pasted handoff opening `/<skill>` never becomes a slash command."""
        skills = self._skills_project('alpha')
        for sid, first in ((SID, '<pasted_content id="x">\n/alpha synthetic handoff body\n</pasted_content>'),
                           (OTHER, '  /alpha synthetic handoff body')):
            self.capture(self._turns(first, sid), sid=sid)
        self.assertEqual(len(list((skills / 'alpha' / 'conversations').glob('*.md'))), 2)
        self.assertFalse((self.root / 'conversations' / '_archive').exists())
        last = self.events()[-1]
        self.assertEqual((last['route'], last['skill'], last['rule']), ('inferred', 'alpha', 'first_turn_slash'))

    def test_skill_word_not_leading_or_unknown_stays_in_archive(self):
        skills = self._skills_project('alpha')
        for sid, first in ((SID, 'Synthetic handoff that mentions /alpha later in the text'),
                           (OTHER, '/unknownskill synthetic handoff body'),
                           (THIRD, '/alphabet synthetic handoff body')):
            self.capture(self._turns(first, sid), sid=sid)
        self.assertEqual(len(list((self.root / 'conversations' / '_archive').glob('*.md'))), 3)
        self.assertFalse((skills / 'alpha' / 'conversations').exists())
        self.assertEqual({e['route'] for e in self.events()}, {'archive'})

    def test_archived_capture_moves_into_skill_once_inferred(self):
        """#2076: routing is sticky; the one move is root `_archive` -> inferred skill."""
        skills = self._skills_project('alpha', 'beta')
        first = self._turns('Synthetic opener with no skill hint')
        self.capture(first)
        archived = list((self.root / 'conversations' / '_archive').glob('*.md'))
        self.assertEqual(len(archived), 1)

        later = first + self._turns('see .claude/skills/alpha/notes.md')
        self.capture(later)
        moved = list((skills / 'alpha' / 'conversations').glob('*.md'))
        self.assertEqual([m.name for m in moved], [archived[0].name])
        self.assertEqual(list((self.root / 'conversations' / '_archive').glob('*.md')), [])
        self.assertIn('turns="4"', moved[0].read_text(encoding='utf-8'))

        # A skill-folder capture never moves again, whatever a later turn infers.
        self.capture(later + self._turns('see .claude/skills/beta/notes.md'))
        self.assertEqual([m.name for m in (skills / 'alpha' / 'conversations').glob('*.md')], [moved[0].name])
        self.assertFalse((skills / 'beta' / 'conversations').exists())

    def test_archived_capture_moves_even_when_content_unchanged(self):
        skills = self._skills_project('alpha')
        self.capture(self._turns('Synthetic opener with no skill hint'))
        archived = next((self.root / 'conversations' / '_archive').glob('*.md'))
        (self.root / '.active-skill').write_text('alpha', encoding='utf-8')
        with patch.object(cc, 'marker_is_current', return_value=True):
            self.capture(self._turns('Synthetic opener with no skill hint'))
        self.assertTrue((skills / 'alpha' / 'conversations' / archived.name).exists())
        self.assertFalse(archived.exists())

    def test_archived_capture_is_not_moved_over_an_existing_file(self):
        skills = self._skills_project('alpha')
        self.capture(self._turns('Synthetic opener with no skill hint'))
        archived = next((self.root / 'conversations' / '_archive').glob('*.md'))
        clash = skills / 'alpha' / 'conversations' / archived.name
        clash.parent.mkdir(parents=True)
        clash.write_text('unrelated', encoding='utf-8')
        self.capture(self._turns('see .claude/skills/alpha/notes.md'))
        self.assertEqual(clash.read_text(encoding='utf-8'), 'unrelated')
        self.assertTrue(archived.exists())

    def test_session_keyed_marker_is_not_taken_by_a_concurrent_session(self):
        """#2456: two sessions stopping in one checkout each route on their own marker."""
        skills = self._skills_project('alpha', 'beta')
        now = time.time()
        (self.root / f'.active-skill.{SID}').write_text('alpha', encoding='utf-8')
        # The other session stops first; it must neither consume nor adopt SID's marker.
        self.capture(stamped(self._turns('Synthetic opener one', OTHER), now), sid=OTHER)
        self.assertTrue((self.root / f'.active-skill.{SID}').exists())
        self.assertEqual(len(list((self.root / 'conversations' / '_archive').glob('*.md'))), 1)
        self.assertFalse((skills / 'alpha' / 'conversations').exists())
        self.capture(stamped(self._turns('Synthetic opener two', SID), now), sid=SID)
        self.assertEqual(len(list((skills / 'alpha' / 'conversations').glob('*.md'))), 1)
        self.assertFalse((self.root / f'.active-skill.{SID}').exists())
        self.assertEqual((self.events()[-1]['route'], self.events()[-1]['skill']), ('marker', 'alpha'))

    def test_session_keyed_marker_wins_over_the_shared_one_and_old_ones_are_swept(self):
        skills = self._skills_project('alpha', 'beta')
        now = time.time()
        shared = self.root / '.active-skill'
        shared.write_text('beta', encoding='utf-8')
        (self.root / f'.active-skill.{SID}').write_text('alpha', encoding='utf-8')
        dead = self.root / f'.active-skill.{THIRD}'
        dead.write_text('beta', encoding='utf-8')
        old = now - cc._MARKER_MAX_AGE_SECONDS - 60
        os.utime(dead, (old, old))
        self.capture(stamped(self._turns('Synthetic opener', SID), now), sid=SID)
        self.assertEqual(len(list((skills / 'alpha' / 'conversations').glob('*.md'))), 1)
        self.assertTrue(shared.exists())  # another session's shared marker is left for its own Stop
        self.assertFalse(dead.exists())

    def test_marker_provenance_falls_back_to_age_without_timestamps(self):
        """An unstamped source cannot prove provenance, so bound the marker by age."""
        undated = tr.Transcript('ok', 'codex', SID, entries=[{'type': 'session_meta'}])
        self.assertTrue(cc.marker_is_current(time.time(), undated))
        self.assertFalse(cc.marker_is_current(time.time() - cc._MARKER_MAX_AGE_SECONDS - 60, undated))
        dated = tr.Transcript('ok', 'claude', SID, entries=[{'timestamp': '2026-09-05T12:00:00Z'}])
        started = datetime(2026, 9, 5, 12, 0, tzinfo=timezone.utc)
        self.assertEqual(cc.transcript_start_time(dated.entries), started)
        self.assertTrue(cc.marker_is_current(started.timestamp() + 1, dated))
        self.assertFalse(cc.marker_is_current(started.timestamp() - 60, dated))

    def test_legacy_and_native_search_rebuild_preserves_originals(self):
        files = self.capture(codex(), 'codex')
        directory = files[0].parent
        legacy = directory / '2026-01-01-1200-legacy.md'
        legacy.write_text('Legacy lunar gardens\n\n**You**: lunar gardens\n', encoding='utf-8')
        unknown = directory / '2026-01-02-1200-unknown.md'
        unknown.write_text('lunar gardens\n\n' + cc.capture_header(OTHER, '', '') + '\n', encoding='utf-8')
        originals = {p: p.read_bytes() for p in directory.glob('*.md')}
        with patch.object(ci.hub_client, 'complete', return_value='Topic: lunar gardens\nSummary: none'):
            self.assertEqual(ci.index_dir(directory, 'probe', force=True), 3)
        indexed = ci.parse_index(directory / 'index.md')
        self.assertEqual(indexed[files[0].name].turns, 2)
        self.assertNotIn(cc.parse_capture_header(files[0].read_text(encoding='utf-8'))['key'],
                         ci._split_name(files[0].name)[1])
        cfg = cc.capture_config_from_project(self.project)
        self.assertEqual(cs.sync(cfg, rebuild=True), 3)
        hits = cs.search(cfg, 'lunar gardens')
        self.assertEqual(len(hits), 3)
        self.assertEqual(sum(h['resumable'] for h in hits), 1)
        self.assertEqual({p: p.read_bytes() for p in originals}, originals)
        cs.db_path(cfg).unlink()
        self.assertEqual(cs.sync(cfg, rebuild=True), 3)
        self.assertEqual({p: p.read_bytes() for p in originals}, originals)

    def test_native_identity_conflicts_and_missing_sid(self):
        self.capture(codex(), 'codex')
        self.assertEqual(tr.read_transcript(self.path, session_id=OTHER).status, 'parse_failure')
        self.assertEqual(tr.read_transcript(self.path, harness='claude').status, 'parse_failure')
        records = codex()
        records[0]['payload'].pop('id')
        self.capture(records, 'codex', '')
        normalized = tr.read_transcript(self.path, harness='codex')
        self.assertEqual(normalized.session_id, '')
        self.assertEqual(cs.resume_command(normalized.harness, normalized.session_id), '')
        self.assertEqual(cs.resume_command('codex', 'id; unexpected-command'), '')

    def test_event_mirrors_and_old_rollout_generation(self):
        records = codex()
        records += [records[-1], {'type': 'response_item', 'payload': {'role': 'assistant',
                     'content': [{'type': 'output_text', 'text': 'duplicate mirror'}]}}]
        files = self.capture(records, 'codex')
        self.assertEqual(files[0].read_text(encoding='utf-8').count('**Codex**:'), 1)
        old = [codex()[0], *[{'type': 'event_msg', 'payload': {'type': kind, 'message': text}}
               for kind, text in [('user_message', PROMPT), ('agent_message', 'old answer')]]]
        self.capture(old, 'codex')
        self.assertEqual(tr.read_transcript(self.path).messages, [('user', PROMPT), ('assistant', 'old answer')])

    def test_legacy_exact_sid_updates_but_prompt_match_does_not(self):
        directory = self.root / 'conversations'
        directory.mkdir()
        exact = directory / '2026-01-01-1200-old-11111111.md'
        exact.write_text('old\n\n' + cc.capture_header(SID, 'claude', '') + '\n**You**: old\n', encoding='utf-8')
        anonymous = directory / '2026-01-01-1201-other.md'
        anonymous.write_text(PROMPT, encoding='utf-8')
        files = self.capture(claude(), 'claude')
        self.assertEqual(set(files), {exact, anonymous})
        self.assertEqual(anonymous.read_text(encoding='utf-8'), PROMPT)
        self.assertIn('Lunar gardens answer', exact.read_text(encoding='utf-8'))

    def test_atomic_failure_preserves_prior_capture(self):
        original = self.capture(codex(), 'codex')[0]
        before = original.read_bytes()
        changed = codex()
        changed[-1]['payload']['item']['content'][0]['text'] = 'updated answer'
        # write_capture now goes through the shared `_lib.atomic_write_text`
        #, so the `os.replace` it calls is `_lib`'s, not
        # `conversation_capture`'s own import of the module.
        with patch.object(_lib.os, 'replace', side_effect=PermissionError('synthetic locked capture')):
            self.capture(changed, 'codex')
        self.assertEqual(original.read_bytes(), before)
        self.assertEqual(list(original.parent.glob(f'.{original.name}.*.tmp')), [])

    def test_sanitized_native_fixtures(self):
        fixture_dir = Path(__file__).parent.parent.parent / 'fixtures'
        for name, agent, turns in [('capture_claude.jsonl', 'claude', 4),
                                   ('capture_codex.jsonl', 'codex', 4),
                                   ('capture_codex_fork.jsonl', 'codex', 2)]:
            result = tr.read_transcript(fixture_dir / name)
            self.assertEqual(result.status, 'ok')
            self.assertEqual(result.harness, agent)
            self.assertEqual(len(result.messages), turns)
            self.assertEqual([role for role, _ in result.messages], ['user', 'assistant'] * (turns // 2))

    def test_codex_routes_by_transcript_inference_without_marker(self):
        """#785 acceptance #1: no marker at all -- Codex must still route by
        transcript inference, not fall straight to _archive."""
        self.project.extra.update(capture_harnesses=['codex'], capture_routing='skills')
        skill = self.root / '.claude' / 'skills' / 'journal-daily'
        skill.mkdir(parents=True)
        records = codex()
        records[2]['payload']['item']['content'][0]['text'] = (
            'Use the journal-daily skill from .claude/skills/journal-daily/SKILL.md.')
        self.capture(records, 'codex')
        routed = list((skill / 'conversations').glob('*.md'))
        self.assertEqual(len(routed), 1)
        self.assertFalse((self.root / 'conversations' / '_archive').exists())

    def test_claude_and_codex_render_identically_modulo_agent(self):
        """#785 acceptance #2: same conversation, differs only in agent/label."""
        messages = [('user', 'Please help me plan the trip'), ('assistant', 'Sure, where to?')]
        claude_doc = cc.render_markdown('d', messages, agent='claude')
        codex_doc = cc.render_markdown('d', messages, agent='codex')
        self.assertEqual(claude_doc.replace('Claude', 'X'), codex_doc.replace('Codex', 'X'))

    def test_copilot_turns_identity_and_per_project_opt_in(self):
        """#2461: a project listing copilot captures it; one that does not captures nothing."""
        self.assertEqual(self.capture(copilot()), [])
        self.assertEqual(self.events()[-1]['detail'], 'harness not allowed')
        self.project.extra['capture_harnesses'] = ['claude', 'copilot']
        files = self.capture(copilot())  # Copilot's Claude-format Stop payload carries no agent hint
        self.assertEqual(len(files), 1)
        text = files[0].read_text(encoding='utf-8')
        header = cc.parse_capture_header(text)
        self.assertEqual((header['agent'], header['sid'], header['turns']), ('copilot', SID, '2'))
        self.assertIn('**Copilot**: Lunar gardens answer', text)
        self.assertIn(f'**You**: {PROMPT}', text)
        for leaked in ('Injected skill text', 'Subagent aside'):
            self.assertNotIn(leaked, text)
        self.assertEqual(cs.resume_command('copilot', SID), f'copilot --resume={SID}')

    def test_copilot_resume_updates_same_capture(self):
        self.project.extra['capture_harnesses'] = ['copilot']
        first = self.capture(copilot())[0]
        resumed = copilot()
        resumed.insert(-1, {'type': 'session.resume', 'data': {}, 'id': 'r1', 'timestamp': '2026-09-05T12:01:00Z'})
        resumed.insert(-1, {'type': 'user.message', 'data': {'content': 'second turn'}, 'id': 'u2',
                            'timestamp': '2026-09-05T12:01:01Z'})
        resumed.insert(-1, {'type': 'assistant.message', 'data': {'content': 'second answer'}, 'id': 'a2',
                            'timestamp': '2026-09-05T12:01:02Z'})
        self.assertEqual(self.capture(resumed), [first])
        self.assertEqual(first.read_text(encoding='utf-8').count('**You**:'), 2)

    def test_copilot_schema_drift_is_unsupported_never_partial(self):
        def status(records, **kw):
            self.path.write_text(''.join(json.dumps(r) + '\n' for r in records), encoding='utf-8')
            return tr.read_transcript(self.path, **kw)
        self.assertEqual(status(copilot()).status, 'ok')
        self.assertEqual(status(copilot(version=2)).status, 'unsupported')
        self.assertEqual(status(copilot(producer='other')).status, 'unsupported')
        renamed = copilot()
        renamed[1]['data'] = {'text': PROMPT}  # content moved: a guess would drop the user turn
        self.assertEqual(status(renamed).status, 'unsupported')
        retyped = [{**r, 'type': r['type'].replace('assistant.message', 'assistant.reply')} for r in copilot()]
        self.assertEqual(status(retyped).status, 'unsupported')  # no turns understood
        self.assertEqual(status(copilot() + copilot()[:1]).status, 'parse_failure')  # two session.start
        self.assertEqual(status(copilot(), session_id=OTHER).status, 'parse_failure')  # hook/store identity
        self.assertEqual(status(copilot(), harness='claude').status, 'parse_failure')
        self.project.extra['capture_harnesses'] = ['copilot']
        self.assertEqual(self.capture(copilot(version=2)), [])
        self.assertEqual(self.events()[-1]['result'], 'unsupported')


if __name__ == '__main__':
    unittest.main()
