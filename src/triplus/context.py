"""Bounded, explicit context and lossless Markdown block placeholders."""
from __future__ import annotations

import re
import subprocess
from pathlib import Path
from typing import Any

from .security import validate_workdir_path, windows_subprocess_kwargs


def parse_file_spec(spec: str) -> tuple[str, int | None, int | None]:
    match = re.search(r":(\d+)-(\d+)$", spec)
    if match:
        start, end = map(int, match.groups())
        if not 1 <= start <= end or not spec[:match.start()]:
            raise ValueError(f"无效的文件范围: {spec}")
        return spec[:match.start()], start, end
    if re.search(r":[^/\\]*$", spec[2:] if re.match(r"^[A-Za-z]:[/\\]", spec) else spec):
        raise ValueError(f"无效的文件范围: {spec}")
    if not spec:
        raise ValueError("文件路径不能为空")
    return spec, None, None


def build_compact_context(*, workdir: str | Path, include_diff: bool = False,
                          staged_only: bool = False, files: list[str] | None = None,
                          max_chars: int = 24000) -> tuple[str, dict[str, Any]]:
    root = validate_workdir_path(workdir).resolve()
    if max_chars <= 0:
        raise ValueError("context-budget 必须大于 0")
    parts: list[str] = []
    meta: dict[str, Any] = dict(total_chars=0, budget_chars=max_chars, truncated=False,
                                files_included=[], diff_included=False, warnings=[])

    def add(text: str) -> bool:
        remaining = max_chars - sum(map(len, parts))
        if len(text) > remaining:
            meta['truncated'] = True
            marker = "\n[上下文已截断]\n"
            text = text[:max(0, remaining - len(marker))] + marker[:remaining]
        parts.append(text)
        return bool(text)

    for spec in files or []:
        name, start, end = parse_file_spec(spec)
        path = (root / name).resolve()
        if not path.is_relative_to(root):
            raise ValueError(f"文件越出工作目录: {name}")
        start = start or 1
        selected: list[str] = []
        size = 0
        last = start - 1
        try:
            with path.open(encoding='utf-8', errors='replace', newline='') as stream:
                for number, line in enumerate(stream, 1):
                    if end is not None and number > end:
                        break
                    if number < start:
                        continue
                    rendered = f"{number}: {line}"
                    selected.append(rendered[:max_chars - size])
                    size += len(rendered)
                    last = number
                    if size >= max_chars:
                        meta['truncated'] = True
                        break
        except OSError as exc:
            meta['warnings'].append(f"无法读取 {name}: {exc}")
            continue
        if add(f"=== FILE: {path.relative_to(root).as_posix()} (L{start}-L{last}) ===\n" + ''.join(selected) + '\n'):
            meta['files_included'].append(spec)
    if include_diff:
        try:
            outputs = []
            for option in ('--stat', '--unified=3'):
                proc = subprocess.run(['git', '-C', str(root), 'diff', *(['--cached'] if staged_only else []), option],
                                      capture_output=True, encoding='utf-8', errors='replace', timeout=10,
                                      **windows_subprocess_kwargs())
                if proc.returncode:
                    raise ValueError('git diff 不可用（请检查是否为 Git 仓库）')
                outputs.append(proc.stdout)
            if any(outputs):
                meta['diff_included'] = add('=== GIT DIFF ===\n' + '\n'.join(outputs))
            else:
                meta['warnings'].append('git diff 为空')
        except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
            meta['warnings'].append(str(exc))
    if meta['truncated']:
        meta['warnings'].append('上下文达到字符预算，已截断')
    text = ''.join(parts)
    meta['total_chars'] = len(text)
    return text, meta


_SEPARATOR = re.compile(r'^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)+\|?\s*$')


def lock_markdown_blocks(text: str) -> tuple[str, dict[str, str]]:
    lines = text.splitlines(keepends=True)
    prefix = 'TRIPLUS_LOCKED_BLOCK_'
    while prefix in text:
        prefix = '_' + prefix
    blocks: dict[str, str] = {}
    result = []
    i = 0
    while i < len(lines):
        end = i
        fence = re.match(r'^ {0,3}(`{3,}|~{3,})', lines[i])
        if fence:
            end = i + 1
            closing = re.compile(r'^ {0,3}' + re.escape(fence[1][0]) + '{' + str(len(fence[1])) + r',}\s*$')
            while end < len(lines):
                end += 1
                if closing.match(lines[end - 1]):
                    break
        elif i + 1 < len(lines) and '|' in lines[i] and _SEPARATOR.match(lines[i + 1]):
            end = i + 2
            while end < len(lines) and '|' in lines[end] and lines[end].strip():
                end += 1
        if end > i:
            key = '{{' + prefix + f'{len(blocks) + 1:03d}' + '}}'
            blocks[key] = ''.join(lines[i:end])
            result.append(key + '\n')
            i = end
        else:
            result.append(lines[i])
            i += 1
    return ''.join(result), blocks


def unlock_markdown_blocks(text: str, blocks: dict[str, str]) -> tuple[str, list[str], list[str]]:
    missing = [key for key in blocks if text.count(key) == 0]
    duplicates = [key for key in blocks if text.count(key) > 1]
    # Consume the placeholder's synthetic newline, preserving the original block ending.
    for key, block in blocks.items():
        text = text.replace(key + '\r\n', block).replace(key + '\n', block).replace(key, block)
    return text, missing, duplicates
