import os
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


class P2P3Tests(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ, {"TRIPLUS_SECRETS_FILE": ""})
        env.start()
        self.addCleanup(env.stop)

    def test_codex_native_flags_exec_and_resume(self):
        from triplus.codex import run_codex_task
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            image = root / 'screen.png'
            image.write_bytes(b'image')
            for resume in (None, 'thread-123'):
                with self.subTest(resume=resume), patch('triplus.codex.subprocess.run', return_value=subprocess.CompletedProcess([], 0, '', '')) as run:
                    rc, result = run_codex_task(model='gpt-6.1-sol', workdir=root, prompt='inspect',
                        images=[image], verbosity='low', reasoning_summary='concise', effort='high',
                        resume_thread_id=resume, codex_bin='codex', cfg=DEFAULT_CONFIG, telemetry_override='')
                self.assertEqual(rc, 0, result)
                cmd = run.call_args_list[0].args[0]
                for flag, value in (('--effort', 'high'), ('--verbosity', 'low'),
                                    ('--reasoning-summary', 'concise'), ('-i', str(image))):
                    self.assertEqual(cmd[cmd.index(flag) + 1], value)
                self.assertFalse(any('model_reasoning_effort' in arg for arg in cmd))
                self.assertEqual(cmd[-3:] if resume else cmd[-1:], ['--', resume, '-'] if resume else ['-'])
                if resume:
                    self.assertIn('sandbox_mode="workspace-write"', cmd)
                self.assertLess(cmd.index('-i'), cmd.index('--') if resume else len(cmd) - 1)

    def test_codex_image_boundaries_and_option_validation(self):
        import copy
        from triplus.codex import run_codex_task
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            forbidden = root / 'credentials'
            forbidden.mkdir()
            secret = forbidden / 'key.png'
            secret.write_bytes(b'secret')
            cfg = copy.deepcopy(DEFAULT_CONFIG)
            cfg['executor']['forbidden_paths'] = [str(forbidden)]
            kwargs = dict(model='gpt-6.1-sol', workdir=root, prompt='test', cfg=cfg, codex_bin='codex', telemetry_override='')
            with patch('triplus.codex.subprocess.run') as run:
                for img in (root / 'missing.png', root, secret, Path.home() / '.ssh' / 'key.png'):
                    rc, result = run_codex_task(**kwargs, images=[img])
                    self.assertEqual(rc, 2)
                    self.assertIn('--image 校验失败', result['error'])
                for options in ({'verbosity': 'invalid'}, {'reasoning_summary': 'invalid'}):
                    self.assertEqual(run_codex_task(**kwargs, **options)[0], 2)
                cfg['executor']['default_verbosity'] = 'invalid'
                self.assertEqual(run_codex_task(**kwargs)[0], 2)
                run.assert_not_called()
            try:
                (root / 'link.png').symlink_to(secret)
            except OSError:
                self.skipTest('symlink creation unavailable')
            with patch('triplus.codex.subprocess.run') as run:
                rc, result = run_codex_task(**kwargs, verbosity='low', images=[root / 'link.png'])
                self.assertEqual(rc, 2)
                self.assertIn('--image 校验失败', result['error'])
                run.assert_not_called()

    def test_windows_agy_command_line_clamp(self):
        from triplus import opus
        for prompt in ('"' * 60000, '\\" ' * 20000):
            with patch.object(opus.os, 'name', 'nt'), \
                 patch.object(opus, 'windows_subprocess_kwargs', return_value={}), \
                 patch.object(opus.subprocess, 'run', return_value=subprocess.CompletedProcess([], 0, '{}', '')) as run:
                rc, result = opus.invoke_agy(model_id='claude-sonnet-5-5', full_prompt=prompt,
                    was_truncated=False, max_chars=64000, mode='plan', timeout_seconds=10,
                    workdir=None, conversation_id=None, loaded_cfg=DEFAULT_CONFIG, agy_bin='agy.exe')
            self.assertEqual(rc, 0, result)
            cmd = run.call_args.args[0]
            self.assertLessEqual(len(subprocess.list2cmdline(cmd)), 32000)
            self.assertTrue(cmd[-1].startswith('--print='))
            self.assertTrue(any('WinError 206' in w for w in result['warnings']))

    def test_cache_read_token_alias(self):
        from triplus.stats import normalize_usage
        from triplus.security import redact_sensitive
        usage = dict(input_tokens=100, cache_read_tokens=70, output_tokens=20)
        self.assertEqual(normalize_usage(usage)['cached_tokens'], 70)
        self.assertEqual(redact_sensitive(usage), usage)
        for value in ('secret', -1, True):
            self.assertNotIn('cache_read_tokens', redact_sensitive(dict(cache_read_tokens=value)))

    def test_doctor_optional_status_keeps_ok(self):
        import copy
        from triplus import doctor
        cfg = copy.deepcopy(DEFAULT_CONFIG)
        cfg['gemini']['cli_fallback']['enabled'] = False
        with patch.object(doctor, 'find_agy_binary', return_value=None), \
             patch.object(doctor, 'find_codex_binary', return_value=None), \
             patch.object(doctor, 'find_gemini_binary', return_value=None):
            report = doctor.run_doctor(probe_quota=False, cfg=cfg)
        check = next(c for c in report['checks'] if c['name'] == 'gemini_cli')
        self.assertIs(check['ok'], False)
        self.assertEqual(check['status'], 'SKIP')
        self.assertEqual(check['detail'], '已关闭自动兜底且未安装独立 gemini CLI（可选）')
        self.assertIn('[SKIP] gemini_cli', doctor.format_doctor(report))
        self.assertTrue(all(c['status'] in ('PASS', 'SKIP', 'FAIL') for c in report['checks']))
        with patch.object(doctor, 'find_agy_binary', return_value=None), \
             patch.object(doctor, 'find_codex_binary', return_value=None), \
             patch.object(doctor, 'find_gemini_binary', return_value='gemini'), \
             patch.object(doctor, '_cmd_line', return_value=(False, 'broken')):
            report = doctor.run_doctor(probe_quota=False, cfg=cfg)
        check = next(c for c in report['checks'] if c['name'] == 'gemini_cli')
        self.assertIs(check['ok'], False)
        self.assertEqual(check['status'], 'FAIL')

    def test_cli_new_flags_forwarding(self):
        import contextlib
        import io
        from triplus import cli
        parsed = cli.build_parser().parse_args(['codex', '--model', 'gpt-6.1-sol', '--workdir', '.',
            '--prompt', 'look', '-i', 'a.png', '--image', 'b.png', '--verbosity', 'high', '--reasoning-summary', 'none'])
        with patch.object(cli, 'run_codex_task', return_value=(0, {'ok': True})) as run, contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(parsed.func(parsed), 0)
        self.assertEqual(run.call_args.kwargs['images'], ['a.png', 'b.png'])
        self.assertEqual(run.call_args.kwargs['verbosity'], 'high')
        self.assertEqual(run.call_args.kwargs['reasoning_summary'], 'none')
        for flags, age in (([], 60), (['--fresh'], 0)):
            parsed = cli.build_parser().parse_args(['route', *flags])
            with patch.object(cli, 'collect_snapshot', return_value={}) as collect, contextlib.redirect_stdout(io.StringIO()):
                parsed.func(parsed)
            self.assertEqual(collect.call_args.kwargs['max_age_seconds'], age)
        parsed = cli.build_parser().parse_args(['quota', '--max-age', '45'])
        self.assertEqual(parsed.max_age, 45)

    def test_quota_cache_hit_refresh_expiry_and_thresholds(self):
        import datetime as dt
        import json
        from triplus import quota
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            cache, runs = root / 'cache.json', root / 'runs.jsonl'
            with patch.object(quota, 'fetch_antigravity_quota', return_value={'ok': True}) as ag, \
                 patch.object(quota, 'fetch_codex_quota', return_value={'ok': False}) as cx, \
                 patch.object(quota, '_write_widget_snapshot'), \
                 patch.object(quota, 'find_agy_binary', return_value='agy'), \
                 patch.object(quota, 'find_codex_binary', return_value='codex'), \
                 patch.object(quota, 'find_gemini_binary', return_value=None):
                kwargs = dict(cfg=DEFAULT_CONFIG, cache_file=cache, runs_file=runs, max_age_seconds=60)
                first = quota.collect_snapshot(**kwargs)
                self.assertFalse(first['from_cache'])
                self.assertTrue(cache.is_file())
                runs.write_text(json.dumps(dict(role='codex-executor', ok=True, model='gpt-6.1-sol')) + '\n', encoding='utf-8')
                with patch.object(quota.subprocess, 'run') as run, patch.object(quota.subprocess, 'Popen') as popen:
                    second = quota.collect_snapshot(**kwargs)
                    run.assert_not_called()
                    popen.assert_not_called()
                self.assertTrue(second['from_cache'])
                self.assertEqual(second['stats_summary']['total_runs'], 1)
                self.assertEqual(len(second['recent_runs']), 1)
                self.assertEqual(ag.call_count, 1)
                self.assertEqual(cx.call_count, 1)
                for overrides in (dict(max_age_seconds=0), dict(warn_threshold=25), dict(crit_threshold=5)):
                    self.assertFalse(quota.collect_snapshot(**(kwargs | overrides))['from_cache'])
                self.assertEqual(ag.call_count, 4)
                for timestamp in ((dt.datetime.now(dt.timezone.utc) - dt.timedelta(seconds=120)).isoformat(),
                                  (dt.datetime.now(dt.timezone.utc) + dt.timedelta(seconds=120)).isoformat()):
                    stale = dict(first, collected_at_utc=timestamp)
                    cache.write_text(json.dumps(stale), encoding='utf-8')
                    self.assertFalse(quota.collect_snapshot(**kwargs)['from_cache'])
                for invalid in ('not json', '[]', '{"antigravity": null}', '{"antigravity": {"ok": true}, "collected_at_utc": 1}'):
                    cache.write_text(invalid, encoding='utf-8')
                    self.assertFalse(quota.collect_snapshot(**kwargs)['from_cache'])
                # Failed probes never replace the last usable snapshot.
                saved = cache.read_bytes()
                ag.return_value = {'ok': False}
                quota.collect_snapshot(**(kwargs | dict(max_age_seconds=0)))
                self.assertEqual(cache.read_bytes(), saved)
                self.assertEqual(sorted(p.name for p in root.iterdir()), ['cache.json', 'runs.jsonl'])

    def test_quota_cache_environment_disablement_and_explicit_binaries(self):
        import os
        from triplus import quota
        from triplus.config import resolve_quota_cache_path
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            cache = root / 'cache.json'
            with patch.dict(os.environ, TRIPLUS_QUOTA_CACHE_FILE=''), \
                 patch.object(quota, 'fetch_antigravity_quota', return_value={'ok': True}) as ag, \
                 patch.object(quota, 'fetch_codex_quota', return_value={'ok': False}), \
                 patch.object(quota, '_write_widget_snapshot'), \
                 patch.object(quota, 'find_agy_binary', return_value=None), \
                 patch.object(quota, 'find_codex_binary', return_value=None), \
                 patch.object(quota, 'find_gemini_binary', return_value=None):
                self.assertIsNone(resolve_quota_cache_path())
                self.assertEqual(resolve_quota_cache_path(override=cache), cache)
                for _ in range(2):
                    self.assertFalse(quota.collect_snapshot(cfg=DEFAULT_CONFIG, runs_file=root / 'runs', max_age_seconds=60)['from_cache'])
                self.assertEqual(ag.call_count, 2)
                self.assertFalse(cache.exists())
                with patch.dict(os.environ, TRIPLUS_QUOTA_CACHE_FILE=str(cache)):
                    quota.collect_snapshot(cfg=DEFAULT_CONFIG, agy_bin='custom-agy', runs_file=root / 'runs')
                    self.assertFalse(cache.exists())
                    quota.collect_snapshot(cfg=DEFAULT_CONFIG, runs_file=root / 'runs')
                    self.assertTrue(cache.exists())
                    self.assertTrue(quota.collect_snapshot(cfg=DEFAULT_CONFIG, runs_file=root / 'runs', max_age_seconds=60)['from_cache'])

    def test_standalone_dashboard_stats_xss_and_inline_omission(self):
        from triplus.quota import render_html
        from triplus.stats import summarize_runs
        stats = summarize_runs([])
        stats['total_runs'] = '</script><img src=x onerror=alert(1)>'
        snap = dict(stats_summary=stats)
        standalone = render_html(snap, mode='standalone')
        inline = render_html(snap, mode='inline')
        self.assertIn('运行与效率统计（最近 100 次）', standalone)
        self.assertNotIn('运行与效率统计（最近 100 次）', inline)
        self.assertIn('尚无 token 字段（新运行自动采集）', standalone)
        self.assertNotIn('</script><img', standalone)
        self.assertIn('\\u003c/script\\u003e', standalone)
        for value in ('s.total_runs', 's.success_rate_pct', 'rw.codex_resume_runs', 'rw.codex_runs',
                      'rw.codex_rework_rate_pct', 'verdicts.approved', 'verdicts.revise', 'verdicts.block',
                      'tokens.total_tokens', 'tokens.input_tokens', 'tokens.output_tokens'):
            self.assertIn('${esc(' + value + ')}', standalone)

    def test_codex_default_options_and_explicit_override(self):
        import copy
        from triplus.codex import run_codex_task
        cfg = copy.deepcopy(DEFAULT_CONFIG)
        cfg['executor'].update(default_verbosity='medium', default_reasoning_summary='detailed')
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            for overrides, expected in (({}, ('medium', 'detailed')),
                                        (dict(verbosity='high', reasoning_summary='none'), ('high', 'none'))):
                with patch('triplus.codex.subprocess.run', return_value=subprocess.CompletedProcess([], 0, '', '')) as run:
                    rc, result = run_codex_task(model='gpt-6.1-sol', workdir=root, prompt='task',
                        cfg=cfg, telemetry_override='', codex_bin='codex', **overrides)
                self.assertEqual(rc, 0, result)
                cmd = run.call_args_list[0].args[0]
                self.assertEqual(cmd[cmd.index('--verbosity') + 1], expected[0])
                self.assertEqual(cmd[cmd.index('--reasoning-summary') + 1], expected[1])

    def test_quota_cache_write_failure_is_nonfatal_and_cleans_temp(self):
        from triplus import quota
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            cache = root / 'cache.json'
            with patch.object(quota, 'fetch_antigravity_quota', return_value={'ok': True}), \
                 patch.object(quota, 'fetch_codex_quota', return_value={'ok': False}), \
                 patch.object(quota, '_write_widget_snapshot'), \
                 patch.object(quota.os, 'replace', side_effect=PermissionError):
                result = quota.collect_snapshot(cfg=DEFAULT_CONFIG, agy_bin='agy', codex_bin='',
                    gemini_bin='', cache_file=cache, runs_file=root / 'runs')
            self.assertTrue(result['antigravity']['ok'])
            self.assertFalse(result['from_cache'])
            self.assertEqual(list(root.iterdir()), [])

    def test_gemini_default_quota_check_uses_ttl(self):
        import copy
        from triplus import opus, quota
        cfg = copy.deepcopy(DEFAULT_CONFIG)
        cfg['quota']['cache_ttl_seconds'] = 42
        raw = dict(exit_code=0, parsed_outer=dict(status='SUCCESS', response='done'),
                   duration_seconds=0, warnings=[], stderr_tail=[])
        with patch.object(opus, 'find_agy_binary', return_value='agy'), \
             patch.object(opus, 'find_gemini_binary', return_value='gemini'), \
             patch.object(quota, 'collect_snapshot', return_value={'antigravity': {'ok': True}}) as collect, \
             patch.object(opus, 'invoke_agy', return_value=(0, raw)):
            rc, result = opus.run_gemini_task(prompt='task', cfg=cfg, check_quota=True, telemetry_override='')
        self.assertEqual(rc, 0, result)
        self.assertEqual(collect.call_args.kwargs['max_age_seconds'], 42)

    def test_dashboard_token_aggregates_survive_redaction(self):
        import json
        from triplus.quota import render_html
        from triplus.security import redact_sensitive
        from triplus.stats import summarize_runs
        summary = summarize_runs([dict(role='codex-executor', ok=True,
            usage=dict(input_tokens=100, cache_read_tokens=70, output_tokens=20))])
        expected = dict(summary['tokens'])
        summary['tokens'].update(access_token='secret', refresh_token='secret', cached_token='secret')
        cleaned = redact_sensitive(dict(stats_summary=summary))
        self.assertEqual(cleaned['stats_summary']['tokens'], expected)
        html = render_html(dict(stats_summary=summary), mode='standalone')
        snap = json.loads(html.split('let SNAP = ', 1)[1].split(';\n', 1)[0])
        self.assertEqual(snap['stats_summary']['tokens']['runs_with_usage'], 1)
        self.assertEqual(snap['stats_summary']['tokens']['cache_hit_pct'], 70)
        self.assertNotIn('secret', html)

    def test_relative_image_resolves_against_workdir(self):
        from triplus.codex import run_codex_task
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            img = root / 'shot.png'
            img.write_bytes(b'\x89PNG\r\n\x1a\n')
            with patch('triplus.codex.Path.cwd', return_value=Path.home()), \
                 patch('triplus.codex.subprocess.run', return_value=subprocess.CompletedProcess([], 0, '', '')) as run:
                rc, result = run_codex_task(model='gpt-6.1-terra', workdir=root, prompt='check ui',
                    images=['shot.png'], cfg=DEFAULT_CONFIG, telemetry_override='', codex_bin='codex')
            self.assertEqual(rc, 0, result)
            cmd = run.call_args_list[0].args[0]
            self.assertEqual(cmd[cmd.index('-i') + 1], str(img))
