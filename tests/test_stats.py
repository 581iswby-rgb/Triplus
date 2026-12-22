import contextlib
import datetime as dt
import io
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from triplus import cli, codex, opus
from triplus.security import redact_sensitive
from triplus.stats import format_stats, load_runs, normalize_usage, summarize_runs


class StatsTests(unittest.TestCase):
    def test_token_redaction(self):
        self.assertEqual(redact_sensitive({'usage': {'input_tokens': 10, 'total_tokens': 'secret',
                         'cached_tokens': -1, 'output_tokens': True}, 'access_token': 'secret'}),
                         {'usage': {'input_tokens': 10}})

    def test_usage_shapes(self):
        expected = dict(input_tokens=100, cached_tokens=40, output_tokens=20, thinking_tokens=5, total_tokens=125)
        for raw in (
            dict(input_tokens=100, cached_input_tokens=40, output_tokens=20, reasoning_output_tokens=5),
            dict(promptTokenCount=100, cachedContentTokenCount=40, candidatesTokenCount=20, thoughtsTokenCount=5),
            dict(prompt_tokens=100, cached_tokens=40, completion_tokens=20, thinking_tokens=5),
            dict(input_tokens=100, cached=40, output_tokens=20, thinking_tokens=5),
            {'models': {'a': {'tokens': dict(input=60, cached=30, candidates=10, thoughts=2)},
                        'b': {'tokens': dict(input=40, cached=10, candidates=10, thoughts=3)}}},
        ):
            with self.subTest(raw=raw):
                self.assertEqual(normalize_usage(raw), expected)
        self.assertEqual(normalize_usage({'totalTokenCount': 9})['total_tokens'], 9)
        self.assertEqual(normalize_usage({'input_tokens': -3})['input_tokens'], 0)
        self.assertEqual(normalize_usage({'input_tokens': 0})['total_tokens'], 0)

    def test_empty_usage(self):
        for raw in (None, {}, [], {'x': 3}, {'input_tokens': True}, {'input_tokens': '10'},
                    {'input_tokens': float('nan')}, {'models': {'a': {}}}):
            self.assertIsNone(normalize_usage(raw))

    def test_multiturn(self):
        events = [{'type': 'turn.completed', 'usage': {'input_tokens': 10, 'cached_input_tokens': 4,
                    'output_tokens': 2, 'reasoning_output_tokens': 1, 'total_tokens': 13}}] * 2
        events.append({'type': 'turn.completed'})
        parsed = codex.parse_events('\n'.join(map(json.dumps, events)))
        self.assertEqual(parsed['turn_count'], 3)
        self.assertEqual(parsed['usage']['input_tokens'], 20)
        self.assertEqual(normalize_usage(parsed['usage'])['total_tokens'], 26)
        self.assertEqual(codex.parse_events(json.dumps(events[0]))['usage'], events[0]['usage'])
        mixed = [
            {'type': 'turn.completed', 'usage': {'input_tokens': None, 'output_tokens': 'bad'}},
            {'type': 'turn.completed', 'usage': {'input_tokens': 7, 'output_tokens': 3}},
        ]
        self.assertEqual(normalize_usage(codex.parse_events('\n'.join(map(json.dumps, mixed)))['usage'])['total_tokens'], 10)

    def test_loading(self):
        now = dt.datetime.now(dt.timezone.utc)
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / 'runs.jsonl'
            self.assertEqual(load_runs(path), [])
            rows = [{'ts': (now - dt.timedelta(days=3)).isoformat()}, {'ts': 'bad'},
                    {'ts': (now - dt.timedelta(hours=1)).isoformat()},
                    {'ts': now.isoformat().replace('+00:00', 'Z')}]
            path.write_text('\ninvalid\n[]\nnull\n' + '\n'.join(map(json.dumps, rows)), encoding='utf-8')
            self.assertEqual(load_runs(path), rows)
            self.assertEqual(load_runs(path, days=1, limit=1), rows[-1:])
            self.assertEqual(load_runs(path, days=1), rows[-2:])
            for kwargs in ({'days': 0}, {'limit': -1}):
                with self.assertRaises(ValueError):
                    load_runs(path, **kwargs)

    def test_legacy_and_enriched_summary(self):
        rows = [dict(role='codex-executor', thread_id='a', ok=True, duration_seconds=2),
                dict(role='codex-executor', thread_id='a', ok=False, duration_seconds=4),
                dict(role='codex-executor', thread_id='a', mode='exec', ok=True, duration_seconds=3,
                     model='sol', effort='low', usage=dict(input_tokens=100, cached_tokens=25, output_tokens=20)),
                dict(role='codex-executor', thread_id='b', mode='resume', ok=True, duration_seconds=True),
                dict(role='opus-reviewer', verdict='approved', model='opus', ok=True),
                dict(role='claude-reviewer', verdict='revise'), dict(role='claude-reviewer', verdict='block')]
        summary = summarize_runs(rows)
        self.assertEqual(summary['total_runs'], 7)
        self.assertEqual(summary['ok_runs'], 4)
        self.assertEqual(summary['total_duration_seconds'], 9)
        self.assertEqual(summary['tokens']['cache_hit_pct'], 25)
        self.assertEqual(summary['tokens']['total_tokens'], 120)
        self.assertEqual(summary['rework']['codex_resume_runs'], 2)
        self.assertEqual(summary['rework']['codex_rework_rate_pct'], 50)
        self.assertEqual(summary['rework']['claude_verdicts'], dict(approved=1, revise=1, block=1))
        self.assertEqual(summary['by_role']['codex-executor']['runs'], 4)
        self.assertEqual(summary['by_model'][0]['model'], 'unknown')
        self.assertIn('历史', ' '.join(summary['insights']))
        self.assertIn('返工率偏高', ' '.join(summary['insights']))

    def test_empty_and_expensive_summary(self):
        summary = summarize_runs([])
        self.assertIsNone(summary['tokens']['cache_hit_pct'])
        self.assertIn('尚无 token 统计', format_stats(summary))
        self.assertIn('分流', ' '.join(summarize_runs([{'model': 'gpt-6.3-astra'}])['insights']))

    def test_cli(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / 'runs.jsonl'
            path.write_text(json.dumps(dict(ok=True, usage={'input_tokens': 10})), encoding='utf-8')
            for flag in ([], ['--json']):
                with contextlib.redirect_stdout(io.StringIO()) as out:
                    self.assertEqual(cli.main(['stats', '--runs-file', str(path), *flag]), 0)
                if flag:
                    self.assertEqual(json.loads(out.getvalue())['tokens']['total_tokens'], 10)
                else:
                    self.assertIn('运行次数', out.getvalue())
                    self.assertIn('Token', out.getvalue())
            with contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(cli.main(['stats', '--days', '0']), 2)
            with patch.object(cli, 'load_config', return_value={'telemetry': {'enabled': False}}), \
                    patch.object(cli, 'default_telemetry_path', return_value=path), \
                    contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(cli.main(['stats', '--json']), 0)
                self.assertEqual(json.loads(out.getvalue())['total_runs'], 1)

    def test_codex_telemetry(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td).resolve() / 'runs.jsonl'
            event = json.dumps({'type': 'turn.completed', 'usage': {'input_tokens': 10, 'output_tokens': 2}})
            with patch.object(codex.subprocess, 'run', return_value=subprocess.CompletedProcess([], 0, event, '')), \
                    patch.object(codex, 'git_summary', return_value={}):
                for resume in (None, 'thread-abc'):
                    rc, result = codex.run_codex_task(model='gpt-6.1-sol', prompt='test', workdir=Path(td).resolve(),
                        codex_bin='codex', resume_thread_id=resume, telemetry_override=str(path))
                    self.assertEqual(rc, 0, result)
            rows = load_runs(path)
            self.assertEqual([row['mode'] for row in rows], ['exec', 'resume'])
            self.assertEqual(rows[0]['turns'], 1)
            self.assertEqual(rows[0]['usage']['total_tokens'], 12)

    def test_agy_telemetry(self):
        raw = dict(exit_code=0, duration_seconds=1, warnings=[], stderr_tail=[], parsed_outer=dict(
            status='SUCCESS', conversation_id='new-id', response='done', structured_output={'verdict': 'approved'},
            usage={'promptTokenCount': 20, 'candidatesTokenCount': 5}))
        with tempfile.TemporaryDirectory() as td, patch.object(opus, 'invoke_agy', return_value=(0, raw)):
            path = Path(td).resolve() / 'runs.jsonl'
            for worker, kwargs in ((opus.run_opus_review, {}), (opus.run_gemini_task, {'backend': 'agy'})):
                for conversation in (None, 'old-id'):
                    rc, result = worker(prompt='test', workdir=Path(td).resolve(), conversation_id=conversation,
                        telemetry_override=str(path), **kwargs)
                    self.assertEqual(rc, 0, result)
            rows = load_runs(path)
            self.assertEqual([row['resumed'] for row in rows], [False, True, False, True])
            self.assertTrue(all(row['usage']['total_tokens'] == 25 for row in rows))

    def test_gemini_cli_telemetry(self):
        payload = dict(response='done', stats={'models': {'gemini': {'tokens': {'input': 30, 'candidates': 5}}}})
        with tempfile.TemporaryDirectory() as td, patch('subprocess.Popen') as popen:
            popen.return_value.returncode = 0
            popen.return_value.communicate.return_value = (json.dumps(payload), '')
            path = Path(td).resolve() / 'runs.jsonl'
            rc, result = opus.run_gemini_task(prompt='test', backend='gemini-cli', gemini_bin='gemini',
                workdir=Path(td).resolve(), telemetry_override=str(path))
            self.assertEqual(rc, 0, result)
            row = load_runs(path)[0]
            self.assertFalse(row['resumed'])
            self.assertEqual(row['usage']['total_tokens'], 35)
