import re
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from triplus.cli import build_parser
from triplus.config import DEFAULT_CONFIG
from triplus.context import (build_compact_context, parse_file_spec,
                             lock_markdown_blocks, unlock_markdown_blocks)
from triplus.opus import run_gemini_task
from triplus.routing import evaluate_route


class EfficiencyTests(unittest.TestCase):
    def test_uncertainty_routes(self):
        for uncertainty in ('low', 'medium', 'high'):
            rec = evaluate_route(tier='T2', uncertainty=uncertainty, cfg=DEFAULT_CONFIG)['recommendations']
            self.assertEqual(rec['claude']['family'], 'claude-opus-5-5' if uncertainty == 'high' else 'claude-sonnet-5-5')
            self.assertEqual(rec['codex']['model'], 'gpt-6.1-sol' if uncertainty == 'low' else 'gpt-6.3-astra')
            self.assertEqual(rec['gemini']['effort'], uncertainty)
        rec = evaluate_route(tier='T1', cfg=DEFAULT_CONFIG)['recommendations']
        self.assertEqual(rec['codex']['model'], 'gpt-6-luna')
        rec = evaluate_route(tier='T3', complexity='extreme', cfg=DEFAULT_CONFIG)['recommendations']
        self.assertEqual(rec['codex']['effort'], 'xhigh')
        self.assertEqual(rec['claude']['model'], 'claude-opus-5-5-high')
        with self.assertRaises(ValueError):
            evaluate_route(uncertainty='invalid', cfg=DEFAULT_CONFIG)

    def test_file_specs(self):
        self.assertEqual(parse_file_spec('C:\\work\\a.py:2-3'), ('C:\\work\\a.py', 2, 3))
        self.assertEqual(parse_file_spec('a.py'), ('a.py', None, None))
        for spec in ('a:0-1', 'a:3-2', 'a:1-x', ''):
            with self.assertRaises(ValueError):
                parse_file_spec(spec)

    def test_context_ranges_budget_and_boundaries(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td).resolve()
            root = base / 'repo'
            root.mkdir()
            (root / 'a').write_text('one\ntwo\nthree\n', encoding='utf-8')
            text, meta = build_compact_context(workdir=root, files=['a:2-3'])
            self.assertIn('(L2-L3)', text)
            self.assertIn('2: two', text)
            self.assertNotIn('one', text)
            self.assertEqual(meta['total_chars'], len(text))
            text, meta = build_compact_context(workdir=root, files=['a'], max_chars=20)
            self.assertLessEqual(len(text), 20)
            self.assertTrue(meta['truncated'])
            outside = base / 'outside'
            outside.write_text('secret', encoding='utf-8')
            for spec in ('../outside', str(outside)):
                with self.assertRaises(ValueError):
                    build_compact_context(workdir=root, files=[spec])
            try:
                (root / 'link').symlink_to(outside)
            except OSError:
                return
            with self.assertRaises(ValueError):
                build_compact_context(workdir=root, files=['link'])

    def test_git_diff(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            def git(*args):
                return subprocess.run(['git', '-C', str(root), *args], check=True, capture_output=True)
            git('init')
            (root / 'a').write_text('old\n', encoding='utf-8')
            git('add', 'a')
            text, meta = build_compact_context(workdir=root, include_diff=True, staged_only=True)
            self.assertTrue(meta['diff_included'])
            self.assertIn('+old', text)
            (root / 'a').write_text('new\n', encoding='utf-8')
            text, meta = build_compact_context(workdir=root, include_diff=True)
            self.assertIn('+new', text)
            self.assertIn('-old', text)
            self.assertTrue(meta['diff_included'])

    def test_markdown_roundtrip_and_integrity(self):
        for text in ('before\r\n```py\r\nx=1\r\n````\r\nafter',
                     '~~~\na|b\n~~~', '| A | B |\n| :--- | ---: |\n| 1 | 2 |\n',
                     'TRIPLUS_LOCKED_BLOCK_\n```\nx\n```\n'):
            locked, blocks = lock_markdown_blocks(text)
            self.assertTrue(blocks)
            self.assertEqual(unlock_markdown_blocks(locked, blocks), (text, [], []))
            key = next(iter(blocks))
            self.assertIn(key, unlock_markdown_blocks('', blocks)[1])
            self.assertIn(key, unlock_markdown_blocks(key * 2, blocks)[2])
        text = 'ordinary | pipe\nnot a separator\n'
        self.assertEqual(lock_markdown_blocks(text), (text, {}))

    def test_gemini_lock_both_backends(self):
        text = '```py\nx = 1\n```\n'
        def agy(**kwargs):
            key = re.search(r'\{\{TRIPLUS_LOCKED_BLOCK_\d+\}\}', kwargs['full_prompt'])[0]
            return 0, dict(exit_code=0, parsed_outer=dict(status='SUCCESS', response=key),
                           duration_seconds=0, warnings=[], stderr_tail=[])
        def gemini(**kwargs):
            _, raw = agy(**kwargs)
            raw['parsed'] = dict(status='success', errors=[], response=raw['parsed_outer']['response'],
                                 model=None, usage={}, session_id=None)
            raw['approval_mode'] = 'plan'
            return 0, raw
        for backend in ('agy', 'gemini-cli'):
            with patch('triplus.opus.invoke_agy', side_effect=agy), patch('triplus.opus.invoke_gemini_cli', side_effect=gemini):
                rc, result = run_gemini_task(prompt=text, backend=backend, lock_blocks=True,
                                             cfg=DEFAULT_CONFIG, telemetry_override='', agy_bin='agy')
            self.assertEqual(rc, 0)
            self.assertEqual(result['response'], text)
            self.assertTrue(result['locked_blocks']['integrity_ok'])

    def test_cli_context_reaches_workers(self):
        from triplus import cli
        import contextlib
        import io
        with tempfile.TemporaryDirectory() as td:
            work = Path(td).resolve()
            (work / 'a').write_text('target line', encoding='utf-8')
            for command, worker in (('claude', 'run_opus_review'), ('codex', 'run_codex_task')):
                args = [command, '--workdir', str(work), '--files', 'a', '--prompt', 'do task']
                if command == 'codex':
                    args += ['--model', 'gpt-6.1-sol']
                parsed = cli.build_parser().parse_args(args)
                with patch.object(cli, worker, return_value=(0, {'ok': True})) as call, contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(parsed.func(parsed), 0)
                payload = call.call_args.kwargs
                self.assertIn('target line', payload['prompt'] if command == 'codex' else payload['context_text'])
            parsed = cli.build_parser().parse_args(['claude', '--diff', '--prompt', 'task'])
            with patch.object(cli, 'run_opus_review') as call, contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(parsed.func(parsed), 2)
                call.assert_not_called()

    def test_gemini_missing_and_duplicate_warnings(self):
        for response in ('gone', '{{TRIPLUS_LOCKED_BLOCK_001}}' * 2):
            raw = dict(exit_code=0, parsed_outer=dict(status='SUCCESS', response=response),
                       duration_seconds=0, warnings=[], stderr_tail=[])
            with patch('triplus.opus.invoke_agy', return_value=(0, raw)):
                _, result = run_gemini_task(prompt='edit', context_text='~~~\nx\n~~~\n',
                                             lock_blocks=True, backend='agy', cfg=DEFAULT_CONFIG,
                                             telemetry_override='', agy_bin='agy')
            self.assertFalse(result['locked_blocks']['integrity_ok'])
            self.assertTrue(result['warnings'])

    def test_cli_flags(self):
        parser = build_parser()
        self.assertEqual(parser.parse_args(['route', '--uncertainty', 'low']).uncertainty, 'low')
        for command in ('claude', 'opus', 'codex'):
            args = [command, '--diff', '--files', 'a:1-2', '--workdir', '.']
            if command == 'codex':
                args += ['--model', 'gpt-6.1-sol']
            parsed = parser.parse_args(args)
            self.assertTrue(parsed.diff)
            self.assertEqual(parsed.files, ['a:1-2'])
        self.assertTrue(parser.parse_args(['gemini', '--lock-blocks']).lock_blocks)
