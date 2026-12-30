"""Local usage and rework statistics; no external dependencies."""
from __future__ import annotations

import datetime as dt
import json
import math
from collections import Counter
from pathlib import Path
from typing import Any


def normalize_usage(raw: dict[str, Any] | None) -> dict[str, int] | None:
    if not isinstance(raw, dict):
        return None
    aliases = {
        'input_tokens': ('input_tokens', 'prompt_tokens', 'promptTokenCount', 'input'),
        'cached_tokens': ('cached_tokens', 'cached_input_tokens', 'cachedContentTokenCount', 'cached', 'cache_read_tokens', 'cache_read_input_tokens'),
        'output_tokens': ('output_tokens', 'completion_tokens', 'candidatesTokenCount', 'candidates'),
        'thinking_tokens': ('thinking_tokens', 'reasoning_output_tokens', 'thoughtsTokenCount', 'thoughts'),
        'total_tokens': ('total_tokens', 'totalTokenCount', 'total'),
    }
    counts = {}
    for key, names in aliases.items():
        for name in names:
            value = raw.get(name)
            if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value):
                counts[key] = max(0, int(value))
                break
    if not counts:
        models = raw.get('models')
        usages = [normalize_usage(model.get('tokens')) for model in models.values()
                  if isinstance(model, dict)] if isinstance(models, dict) else []
        usages = [usage for usage in usages if usage is not None]
        return {key: sum(usage[key] for usage in usages) for key in aliases} if usages else None
    counts.setdefault('total_tokens', sum(counts.get(key, 0) for key in
                                        ('input_tokens', 'output_tokens', 'thinking_tokens')))
    return {key: counts.get(key, 0) for key in aliases}


def load_runs(path: Path, *, days: int | None = None, limit: int | None = None) -> list[dict[str, Any]]:
    if days is not None and days <= 0:
        raise ValueError('days 必须大于 0')
    if limit is not None and limit <= 0:
        raise ValueError('limit 必须大于 0')
    now = dt.datetime.now(dt.timezone.utc)
    rows = []
    if not path.exists():
        return rows
    with path.open(encoding='utf-8') as stream:
        for line in stream:
            try:
                row = json.loads(line)
                if not isinstance(row, dict):
                    continue
                if days is not None:
                    ts = dt.datetime.fromisoformat(row['ts'].replace('Z', '+00:00'))
                    ts = ts.replace(tzinfo=dt.timezone.utc) if ts.tzinfo is None else ts
                    if ts < now - dt.timedelta(days=days):
                        continue
                rows.append(row)
            except (ValueError, KeyError, TypeError, AttributeError):
                continue
    return rows[-limit:] if limit is not None else rows


def summarize_runs(rows: list[dict[str, Any]]) -> dict[str, Any]:
    tokens = dict.fromkeys(('runs_with_usage', 'input_tokens', 'cached_tokens', 'output_tokens',
                            'thinking_tokens', 'total_tokens'), 0)
    roles, models = {}, {}
    seen = set()
    codex_runs = resumes = 0
    verdicts = dict.fromkeys(('approved', 'revise', 'block'), 0)
    duration = 0.0
    ok = 0
    for row in rows:
        role, model = str(row.get('role') or 'unknown'), str(row.get('model') or 'unknown')
        value = row.get('duration_seconds', 0)
        seconds = max(0, value) if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) else 0
        success = int(row.get('ok') is True)
        duration += seconds
        ok += success
        usage = normalize_usage(row.get('usage'))
        if usage is not None:
            tokens['runs_with_usage'] += 1
            for key, value in usage.items():
                tokens[key] += value
        for groups, name in ((roles, role), (models, model)):
            group = groups.setdefault(name, dict(runs=0, ok=0, avg_duration_seconds=0,
                                                 total_tokens=0, cached_tokens=0, efforts=Counter()))
            group['runs'] += 1
            group['ok'] += success
            group['avg_duration_seconds'] += seconds
            group['total_tokens'] += (usage or {}).get('total_tokens', 0)
            group['cached_tokens'] += (usage or {}).get('cached_tokens', 0)
            group['efforts'][str(row.get('effort') or 'unknown')] += 1
        if role.startswith('codex'):
            codex_runs += 1
            thread = row.get('thread_id')
            resumes += int(row.get('mode') == 'resume' or
                           ('mode' not in row and bool(thread) and thread in seen))
            if thread:
                seen.add(thread)
        if 'claude' in role or 'opus' in role:
            if row.get('verdict') in verdicts:
                verdicts[row['verdict']] += 1
    for groups in (roles, models):
        for group in groups.values():
            group['avg_duration_seconds'] = round(group['avg_duration_seconds'] / group['runs'], 2)
    by_role = {name: {key: value for key, value in roles[name].items() if key != 'efforts'}
               for name in sorted(roles)}
    by_model = [dict(model=name, **{key: (dict(value) if key == 'efforts' else value) for key, value in group.items() if key != 'cached_tokens'})
                for name, group in sorted(models.items(), key=lambda item: (-item[1]['runs'], item[0]))]
    tokens['cache_hit_pct'] = round(tokens['cached_tokens'] / tokens['input_tokens'] * 100, 1) if tokens['input_tokens'] else None
    rate = round(resumes / codex_runs * 100, 1) if codex_runs else 0.0
    insights = []
    expensive = sum(group['runs'] for name, group in models.items() if 'opus' in name.lower() or '6.3-astra' in name)
    has_light = any(any(part in name.lower() for part in ('sonnet', 'sol', 'luna')) for name in models)
    if rows and (expensive / len(rows) >= 0.6 or (expensive / len(rows) >= 0.5 and not has_light)):
        pct = round(expensive / len(rows) * 100)
        insights.append(f'高阶模型（Opus / 6.3-astra）占比 {pct}%（{expensive}/{len(rows)}），常规任务可分流至 Sonnet / Sol / Luna。')
    if tokens['cache_hit_pct'] is not None:
        insights.append(f"缓存命中率 {tokens['cache_hit_pct']:.1f}%，连续任务可复用会话与稳定上下文。")
    if rate >= 30:
        insights.append('Codex 返工率偏高，派发前补齐验收条件与必要上下文。')
    if tokens['runs_with_usage'] < len(rows):
        insights.append('部分历史记录缺少 token 用量，升级后的新运行将补齐统计。')
    return dict(total_runs=len(rows), ok_runs=ok, failed_runs=len(rows) - ok,
                success_rate_pct=round(ok / len(rows) * 100, 1) if rows else 0.0,
                total_duration_seconds=round(duration, 2), avg_duration_seconds=round(duration / len(rows), 2) if rows else 0.0,
                tokens=tokens, rework=dict(codex_runs=codex_runs, codex_resume_runs=resumes,
                codex_rework_rate_pct=rate, claude_verdicts=verdicts), by_role=by_role, by_model=by_model, insights=insights)


def format_stats(summary: dict[str, Any]) -> str:
    tokens, rework = summary['tokens'], summary['rework']
    lines = [f"运行次数  {summary['total_runs']}  成功率 {summary['success_rate_pct']:.1f}%",
             f"耗时秒数  {summary['total_duration_seconds']:.2f}  平均 {summary['avg_duration_seconds']:.2f}"]
    if tokens['runs_with_usage']:
        hit = f"{tokens['cache_hit_pct']:.1f}%" if tokens['cache_hit_pct'] is not None else '—'
        lines += [f"Token     {tokens['total_tokens']}  输入 {tokens['input_tokens']}  输出 {tokens['output_tokens']}  思考 {tokens['thinking_tokens']}",
                  f"缓存      {tokens['cached_tokens']}  命中率 {hit}"]
    else:
        lines.append('尚无 token 统计')
    lines += [f"Codex返工 {rework['codex_resume_runs']}/{rework['codex_runs']}  {rework['codex_rework_rate_pct']:.1f}%",
              'Claude    ' + '  '.join(f'{key} {value}' for key, value in rework['claude_verdicts'].items()),
              f"{'模型':<30} {'次数':>3} {'Token':>10}"]
    lines += [f"{model['model']:<32} {model['runs']:>5} {(str(model['total_tokens']) if tokens['runs_with_usage'] else '—'):>10}"
              for model in summary['by_model'][:5]]
    lines += ['建议      ' + insight for insight in summary['insights']]
    return '\n'.join(lines)
