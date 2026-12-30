"""Unified CLI entrypoint for Triplus (`triplus`)."""

from __future__ import annotations

import argparse
import getpass
import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from . import __version__
from .codex import ALLOWED_VERBOSITIES, ALLOWED_REASONING_SUMMARIES, run_codex_task
from .config import (
    default_config_path,
    default_telemetry_path,
    find_gemini_binary,
    load_config,
    resolve_telemetry_path,
    windows_powershell_path,
    write_default_config,
)
from .context import build_compact_context
from .doctor import format_doctor, run_doctor
from .gemini_cli import ALLOWED_GEMINI_BACKENDS
from .opus import ALLOWED_GEMINI_MODES, ALLOWED_STAGES, run_gemini_task, run_opus_review
from .quota import collect_snapshot, format_summary, render_html
from .routing import CANONICAL_TASK_TYPES, CANONICAL_UNCERTAINTIES, evaluate_route, format_route
from .security import windows_subprocess_kwargs
from .stats import format_stats, load_runs, summarize_runs
from .catalog import SOURCES, discover_catalog, format_catalog
from .providers import test_provider_connection
from .secrets import KNOWN_PROVIDERS, delete_api_key, list_provider_statuses, set_api_key
from .web import serve_app, serve_dashboard


def _repo_root() -> Path:
    # Works both from source tree (`<repo>/src/triplus/cli.py`) and installed package
    here = Path(__file__).resolve()
    for parent in here.parents:
        if (parent / "plugin.json").is_file() and (parent / "skills" / "triplus" / "SKILL.md").is_file():
            return parent
    return here.parent


def _update_gemini_skills_json(skills_root: Path, *, remove: bool = False) -> Path:
    cfg_path = Path.home() / ".gemini" / "config" / "skills.json"
    if sys.platform == "win32" and remove and not cfg_path.exists():
        return cfg_path
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    data: dict[str, Any] = {"entries": []}
    if cfg_path.is_file():
        try:
            parsed = json.loads(cfg_path.read_text(encoding="utf-8"))
            if isinstance(parsed, dict):
                data = parsed
            elif sys.platform == "win32":
                raise ValueError(f"技能索引格式无效，已保留原文件：{cfg_path}")
        except json.JSONDecodeError:
            raise ValueError(f"无法解析现有 {cfg_path}，请先手动修复 JSON 格式。")

    entries = data.get("entries")
    if not isinstance(entries, list):
        if sys.platform == "win32" and "entries" in data:
            raise ValueError(f"技能索引 entries 应为数组，已保留原文件：{cfg_path}")
        entries = []

    target_str = str(skills_root.resolve())
    filtered = [
        e
        for e in entries
        if not (
            isinstance(e, dict)
            and isinstance(e.get("path"), str)
            and (
                Path(e["path"]).expanduser().resolve(strict=False) == Path(target_str)
                or (sys.platform != "win32" and "triplus" in e["path"].lower())
            )
        )
    ]
    if sys.platform == "win32" and remove and filtered == entries:
        return cfg_path
    if not remove:
        filtered.append({"path": target_str})
    data["entries"] = filtered

    cfg_path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return cfg_path


def _sync_gemini_cli_skill(skill_dir: Path, *, remove: bool = False) -> tuple[Path, str]:
    """Install or remove the Triplus Agent Skill under ~/.gemini/skills/triplus for Gemini CLI."""
    target = Path.home() / ".gemini" / "skills" / "triplus"
    marker = target / ".triplus-managed"
    resolved_src = skill_dir.resolve()

    def _is_managed_symlink() -> bool:
        if not target.is_symlink():
            return False
        try:
            return target.resolve(strict=False) == resolved_src
        except OSError:
            return False

    def _manifest() -> dict[str, str]:
        return {
            p.relative_to(target).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in target.rglob("*") if p != marker and p.is_file() and not p.is_symlink()
        }

    def _is_managed_copy() -> bool:
        if target.is_symlink() or not target.is_dir() or not marker.is_file() or marker.is_symlink():
            return False
        try:
            info = json.loads(marker.read_text(encoding="utf-8"))
            return (
                isinstance(info, dict)
                and info.get("managed_by") == "triplus"
                and info.get("source") == str(resolved_src)
                and not any(p.is_symlink() for p in target.rglob("*"))
                and info.get("files") == _manifest()
            )
        except (OSError, ValueError):
            return False

    if remove:
        if _is_managed_symlink():
            target.unlink()
            return target, "removed"
        if _is_managed_copy():
            shutil.rmtree(target)
            return target, "removed"
        if target.exists() or target.is_symlink():
            return target, "preserved-unmanaged"
        return target, "absent"

    if target.exists() or target.is_symlink():
        if _is_managed_symlink():
            return target, "linked"
        elif _is_managed_copy():
            shutil.rmtree(target)
        else:
            raise ValueError(f"检测到非 Triplus 管理的目录，已保留原样：{target}")

    target.parent.mkdir(parents=True, exist_ok=True)
    if sys.platform != "win32":
        try:
            target.symlink_to(resolved_src)
            return target, "linked"
        except OSError:
            pass
    shutil.copytree(resolved_src, target)
    marker.write_text(
        json.dumps({"managed_by": "triplus", "source": str(resolved_src), "files": _manifest()}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return target, "copied"


def _cmd_stats(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)
    path = Path(args.runs_file).expanduser() if args.runs_file else (resolve_telemetry_path(cfg) or default_telemetry_path())
    try:
        summary = summarize_runs(load_runs(path, days=args.days, limit=args.limit))
    except (ValueError, OSError) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    print(json.dumps(summary, ensure_ascii=False, indent=2) if args.json else format_stats(summary))
    return 0


def _cmd_quota(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)
    runs_override = Path(args.runs_file) if args.runs_file else None
    snap = collect_snapshot(
        cfg=cfg,
        warn_threshold=args.warn_threshold,
        crit_threshold=args.crit_threshold,
        timeout=args.timeout,
        runs_file=runs_override,
        max_age_seconds=args.max_age,
    )
    if args.html:
        doc = render_html(snap, mode=args.html_mode)
        if args.html == "-":
            sys.stdout.write(doc)
        else:
            out_path = Path(args.html)
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(doc, encoding="utf-8")

    if args.compact_bar:
        print(snap["compact_bar"])
    elif args.json:
        print(json.dumps(snap, ensure_ascii=False, indent=2))
    elif args.summary or not args.html:
        print(format_summary(snap))
    return 0 if (snap["antigravity"]["ok"] or snap["codex"]["ok"]) else 1


def _compact_context(args: argparse.Namespace) -> str:
    if not (args.diff or args.files or args.staged):
        return ""
    if not args.workdir:
        raise ValueError("--diff / --files / --staged 需要 --workdir")
    text, meta = build_compact_context(workdir=args.workdir, include_diff=args.diff or args.staged,
                                       staged_only=args.staged, files=args.files, max_chars=args.context_budget)
    for warning in meta["warnings"]:
        print(f"上下文: {warning}", file=sys.stderr)
    return text


def _cmd_opus(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)
    if args.prompt_file:
        brief = Path(args.prompt_file).read_text(encoding="utf-8")
    elif args.prompt == "-" or (args.prompt is None and not sys.stdin.isatty()):
        brief = sys.stdin.read()
    elif args.prompt:
        brief = args.prompt
    else:
        print(json.dumps({"ok": False, "error": "必须提供 --prompt、--prompt-file 或 stdin 内容"}, ensure_ascii=False))
        return 2

    context_text = Path(args.context_file).read_text(encoding="utf-8") if args.context_file else None
    try:
        compact = _compact_context(args)
    except ValueError as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 2
    context_text = "\n\n".join(part for part in (context_text, compact) if part) or None
    rc, result = run_opus_review(
        prompt=brief,
        stage=args.stage,
        backend=args.backend,
        effort=args.effort,
        model=getattr(args, "model", None),
        context_text=context_text,
        workdir=args.workdir,
        conversation_id=args.conversation,
        timeout=args.timeout,
        cfg=cfg,
        telemetry_override=args.telemetry_log,
    )
    encoded = json.dumps(result, ensure_ascii=False, indent=2)
    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(encoded, encoding="utf-8")
    print(encoded)
    return rc


def _cmd_codex(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)
    if args.prompt_file:
        prompt_text = Path(args.prompt_file).read_text(encoding="utf-8")
    elif args.prompt == "-" or (args.prompt is None and not sys.stdin.isatty()):
        prompt_text = sys.stdin.read()
    elif args.prompt:
        prompt_text = args.prompt
    else:
        print(json.dumps({"ok": False, "error": "必须提供 --prompt、--prompt-file 或 stdin 内容"}, ensure_ascii=False))
        return 2

    try:
        compact = _compact_context(args)
    except ValueError as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 2
    if compact:
        prompt_text += "\n\n=== 预打包上下文（直奔目标，勿全仓重搜） ===\n" + compact
    rc, result = run_codex_task(
        model=args.model,
        effort=args.effort,
        sandbox=args.sandbox,
        backend=args.backend,
        oss_provider=args.oss,
        allow_danger_full_access=args.allow_danger_full_access,
        workdir=args.workdir,
        add_dirs=args.add_dir,
        images=args.images,
        verbosity=args.verbosity,
        reasoning_summary=args.reasoning_summary,
        prompt=prompt_text,
        resume_thread_id=args.resume,
        ephemeral=args.ephemeral,
        timeout=args.timeout,
        events_out=args.events_out,
        cfg=cfg,
        telemetry_override=args.telemetry_log,
    )
    encoded = json.dumps(result, ensure_ascii=False, indent=2)
    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(encoded, encoding="utf-8")
    print(encoded)
    return rc


def _cmd_gemini(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)
    if args.prompt_file:
        brief = Path(args.prompt_file).read_text(encoding="utf-8")
    elif args.prompt == "-" or (args.prompt is None and not sys.stdin.isatty()):
        brief = sys.stdin.read()
    elif args.prompt:
        brief = args.prompt
    else:
        print(json.dumps({"ok": False, "error": "必须提供 --prompt、--prompt-file 或 stdin 内容"}, ensure_ascii=False))
        return 2

    context_text = Path(args.context_file).read_text(encoding="utf-8") if args.context_file else None
    rc, result = run_gemini_task(
        prompt=brief,
        model=args.model,
        effort=args.effort,
        task_type=args.task_type,
        mode=args.mode,
        backend=args.backend,
        check_quota=True if args.check_quota else None,
        allow_yolo=args.allow_yolo,
        cli_model=args.cli_model,
        lock_blocks=args.lock_blocks,
        context_text=context_text,
        workdir=args.workdir,
        conversation_id=args.conversation,
        timeout=args.timeout,
        cfg=cfg,
        telemetry_override=args.telemetry_log,
    )
    encoded = json.dumps(result, ensure_ascii=False, indent=2)
    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(encoded, encoding="utf-8")
    print(encoded)
    return rc


def _cmd_route(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)
    snap = None if args.no_quota else collect_snapshot(cfg=cfg, max_age_seconds=0.0 if args.fresh else float((cfg.get("quota") or {}).get("cache_ttl_seconds", 60)))
    try:
        plan = evaluate_route(
            task_type=args.task_type,
            tier=args.tier,
            complexity=args.complexity,
            uncertainty=args.uncertainty,
            quota_snapshot=snap,
            cfg=cfg,
            gemini_cli_available=bool(find_gemini_binary(cfg)),
        )
    except ValueError as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 2
    if args.json:
        print(json.dumps(plan, ensure_ascii=False, indent=2))
    else:
        print(format_route(plan))
    return 0


def _cmd_doctor(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)
    rep = run_doctor(probe_quota=not args.no_quota, cfg=cfg)
    if args.json:
        print(json.dumps(rep, ensure_ascii=False, indent=2))
    else:
        print(format_doctor(rep))
    return 0 if rep["ok"] else 1


def _cmd_dashboard(args: argparse.Namespace) -> int:
    return serve_dashboard(port=args.port, open_browser=not args.no_open)


def _cmd_hud(args: argparse.Namespace) -> int:
    palette = getattr(args, "palette", None)
    if sys.platform == "win32":
        override = os.environ.get("TRIPLUS_WIN_HUD_SCRIPT")
        script = Path(override).expanduser() if override else _repo_root() / "windows/TriplusHUD/TriplusHUD.ps1"
        if not script.is_file() or script.suffix.lower() != ".ps1":
            print(f"未找到 Windows 浮窗脚本 {script}。请使用 triplus dashboard。")
            return 1
        ps = windows_powershell_path()
        if not ps.is_file():
            print(f"未找到 Windows PowerShell：{ps}")
            return 1
        try:
            python = Path(sys.executable)
            if python.name.lower() == "pythonw.exe":
                python = python.with_name("python.exe")
            try:
                python = python.resolve()
            except OSError:
                pass
            cmd = [str(ps), "-NoProfile", "-STA", "-File", str(script.resolve())]
            if palette:
                cmd.extend(["-Palette", palette])
            proc = subprocess.Popen(
                cmd,
                env={**os.environ, "TRIPLUS_HUD_PYTHON": str(python)},
                encoding="utf-8", errors="replace", **windows_subprocess_kwargs(),
            )
            try:
                rc = proc.wait(timeout=1.5)
            except subprocess.TimeoutExpired:
                # GUI stayed running past startup; reap in background without blocking CLI.
                import threading
                threading.Thread(target=proc.wait, daemon=True).start()
                return 0
            if rc == 0:
                return 0
            if rc == 2:
                print(
                    "Windows 浮窗无法在当前受限语言模式或执行策略下启动（exit 2）；"
                    "请改用 `triplus quota --summary` 或 `triplus dashboard`。"
                )
            else:
                print(
                    f"Windows 浮窗启动后异常退出（exit {rc}）；"
                    "请改用 `triplus quota --summary` 或 `triplus dashboard`。"
                )
            return int(rc)
        except OSError as exc:
            print(f"无法启动 Windows 浮窗：{exc}；请改用 `triplus quota --summary` 或 `triplus dashboard`。")
            return 1
    if sys.platform != "darwin":
        print("原生浮窗 TriplusHUD.app 仅支持 macOS；其他平台请运行 `triplus dashboard` 打开本机同心圆环网页看板。")
        return 1
    root = _repo_root()
    candidates = [
        Path(os.environ["TRIPLUS_HUD_APP"]).expanduser() if os.environ.get("TRIPLUS_HUD_APP") else None,
        root / "dist" / "TriplusHUD.app",
        root.parent / "TriplusHUD.app",
        Path.home() / "Applications" / "TriplusHUD.app",
        Path("/Applications/TriplusHUD.app"),
    ]
    if args.build:
        build_script = root / "macos" / "TriplusHUD" / "build_hud.sh"
        if not build_script.is_file():
            print(f"未找到构建脚本: {build_script}")
            return 1
        proc = subprocess.run(["bash", str(build_script)], check=False)
        if proc.returncode != 0:
            return proc.returncode
        candidates.insert(0, root / "dist" / "TriplusHUD.app")

    mode = getattr(args, "mode", None)
    for c in candidates:
        if c and c.is_dir():
            cmd = ["open", "-n", str(c)]
            if mode or palette:
                cmd.append("--args")
            if mode:
                cmd.append(f"--{mode}")
            if palette:
                cmd.extend(["--palette", palette])
            subprocess.run(cmd, check=False)
            print(f"已启动 TriplusHUD: {c}" + (f" (mode={mode})" if mode else ""))
            return 0
    print("未找到已编译的 TriplusHUD.app，可运行 `triplus hud --build` 一键编译并启动。")
    return 1


def _cmd_config(args: argparse.Namespace) -> int:
    if args.action == "init":
        p = write_default_config(args.config, overwrite=args.force)
        print(f"配置文件就绪: {p}")
        return 0
    cfg = load_config(args.config)
    print(json.dumps({"path": str(default_config_path()), "config": cfg}, ensure_ascii=False, indent=2))
    return 0


def _cmd_install(args: argparse.Namespace) -> int:
    root = _repo_root()
    skills_dir = root / "skills"
    triplus_skill = skills_dir / "triplus"
    if not (triplus_skill / "SKILL.md").is_file():
        print(f"未在 {skills_dir} 找到 triplus/SKILL.md，请在 Triplus 仓库内运行。")
        return 1
    cfg_path = _update_gemini_skills_json(skills_dir, remove=False)
    print(f"已注册全局 Antigravity Skill 索引：{cfg_path} -> {skills_dir}")
    if getattr(args, "with_gemini_cli", False):
        try:
            target, action = _sync_gemini_cli_skill(triplus_skill, remove=False)
            print(f"已为 Gemini CLI 注册 Agent Skill（{action}）：{target}")
        except ValueError as exc:
            print(f"Gemini CLI Skill 注册跳过：{exc}")
            return 1
    elif find_gemini_binary() and not (Path.home() / ".gemini" / "skills" / "triplus" / "SKILL.md").is_file():
        print("提示：检测到本机已安装 Gemini CLI，可运行 `triplus install --with-gemini-cli` 启用 Gemini CLI 主控接管。")
    if args.init_config:
        c = write_default_config(overwrite=False)
        print(f"已确保默认配置存在：{c}")
    return 0


def _cmd_uninstall(args: argparse.Namespace) -> int:
    root = _repo_root()
    cfg_path = _update_gemini_skills_json(root / "skills", remove=True)
    print(f"已从 {cfg_path} 移除 Triplus 索引条目。")
    if getattr(args, "with_gemini_cli", False):
        target, status = _sync_gemini_cli_skill(root / "skills" / "triplus", remove=True)
        if status == "removed":
            print(f"已移除 Gemini CLI Agent Skill：{target}")
        elif status == "preserved-unmanaged":
            print(f"已保留非 Triplus 管理的目录：{target}")
    return 0


def _find_macos_hud_app() -> Path | None:
    root = _repo_root()
    candidates = [
        Path(os.environ["TRIPLUS_HUD_APP"]).expanduser() if os.environ.get("TRIPLUS_HUD_APP") else None,
        root / "dist" / "TriplusHUD.app",
        root.parent / "TriplusHUD.app",
        Path.home() / "Applications" / "TriplusHUD.app",
        Path("/Applications/TriplusHUD.app"),
    ]
    for c in candidates:
        if c and c.is_dir():
            return c
    return None


def _cmd_app(args):
    if (
        sys.platform == "darwin"
        and not (args.browser or args.headless or args.print_url or args.no_open or args.config)
        and args.port == 8765
    ):
        hud_app = _find_macos_hud_app()
        if hud_app is not None:
            subprocess.run(["open", "-n", str(hud_app), "--args", "--open-app"], check=False)
            print(f"已在原生窗口打开 Triplus Studio: {hud_app}（传 --browser 可改用浏览器打开）")
            return 0
    return serve_app(port=args.port, open_browser=not (args.no_open or args.headless)
                     and (args.browser or not args.print_url), print_url=args.print_url, config_path=args.config)


def _cmd_models(args):
    cfg = load_config(args.config)
    hidden = not args.no_hidden and cfg["executor"].get("include_hidden_models", True)
    catalog = discover_catalog(cfg=cfg, refresh=args.refresh, include_hidden=hidden,
                               source_filter=args.source)
    if args.json:
        print(json.dumps(catalog, ensure_ascii=False, indent=2))
    else:
        print(format_catalog(catalog, source_filter=args.source, include_hidden=hidden))
    return 0


def _cmd_auth(args):
    cfg = load_config(args.config)
    try:
        if args.action == "test":
            result = test_provider_connection(args.provider, cfg=cfg)
        else:
            if args.action == "set":
                key = sys.stdin.read() if args.stdin else getpass.getpass("API key: ")
                set_api_key(args.provider, key)
            elif args.action == "delete":
                delete_api_key(args.provider)
            statuses = list_provider_statuses(cfg)
            result = statuses[args.provider] if args.provider else statuses
    except (ValueError, OSError, EOFError, subprocess.SubprocessError):
        print(json.dumps({"ok": False, "error": "无法读写凭据，请检查输入和系统凭据存储"}, ensure_ascii=False))
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return int(result.get("ok") is False)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="triplus", description="Triplus 三方分层协同与实时额度平台 CLI")
    parser.add_argument("--version", action="version", version=f"triplus {__version__}")
    parser.add_argument("--config", help="自定义配置文件路径（默认 ~/.config/triplus/config.json）")
    sub = parser.add_subparsers(dest="command", required=True)

    app = sub.add_parser("app", help="启动本地 Triplus Studio")
    app.add_argument("--port", type=int, default=8765)
    for flag in ("no-open", "browser", "headless", "print-url"):
        app.add_argument("--" + flag, action="store_true")
    app.set_defaults(func=_cmd_app)

    models = sub.add_parser("models", help="发现 CLI 与 API 模型")
    models.add_argument("--source", choices=("all", *SOURCES), default="all")
    for flag in ("refresh", "no-hidden", "json"):
        models.add_argument("--" + flag, action="store_true")
    models.set_defaults(func=_cmd_models)

    auth = sub.add_parser("auth", help="管理系统凭据与测试 API 连接")
    actions = auth.add_subparsers(dest="action", required=True)
    for action in ("status", "set", "delete", "test"):
        cmd = actions.add_parser(action)
        cmd.add_argument("provider", choices=KNOWN_PROVIDERS, nargs="?" if action == "status" else None)
        if action == "set":
            cmd.add_argument("--stdin", action="store_true")
        cmd.add_argument("--json", action="store_true", help="输出 JSON（默认）")
        cmd.set_defaults(func=_cmd_auth)

    # stats
    p_stats = sub.add_parser("stats", help="查看本地运行用量与返工统计")
    p_stats.add_argument("--days", type=int)
    p_stats.add_argument("--limit", type=int)
    p_stats.add_argument("--runs-file")
    p_stats.add_argument("--json", action="store_true")
    p_stats.set_defaults(func=_cmd_stats)

    # quota
    p_q = sub.add_parser("quota", help="采集 Antigravity + Codex 实时剩余额度与同心圆环卡片")
    p_q.add_argument("--json", action="store_true")
    p_q.add_argument("--summary", action="store_true")
    p_q.add_argument("--compact-bar", action="store_true")
    p_q.add_argument("--html", metavar="PATH")
    p_q.add_argument("--html-mode", choices=["inline", "standalone"], default="inline")
    p_q.add_argument("--warn-threshold", type=float)
    p_q.add_argument("--crit-threshold", type=float)
    p_q.add_argument("--timeout", type=int)
    p_q.add_argument("--runs-file")
    p_q.add_argument("--max-age", type=float, default=None, help="允许复用最近 N 秒内的本地额度缓存（默认实时采集并刷新缓存）")
    p_q.set_defaults(func=_cmd_quota)

    # opus / claude (Claude family review gate)
    for cmd_name, cmd_help in (
        ("opus", "调用 Claude（默认 Opus 5.5，可选 Sonnet 5.5）只读方向与基调审核门禁"),
        ("claude", "调用 Claude 全系列（Opus 5.5 / Sonnet 5.5）只读审核门禁（同 opus）"),
    ):
        p_o = sub.add_parser(cmd_name, help=cmd_help)
        p_o.add_argument("--backend", choices=ALLOWED_GEMINI_BACKENDS, default="auto")
        p_o.add_argument("--stage", choices=ALLOWED_STAGES, default="kickoff")
        p_o.add_argument("--model", help="Claude 模型族或完整 ID（如 opus / sonnet / claude-sonnet-5-5-medium）")
        p_o.add_argument("--effort", choices=["low", "medium", "high"])
        p_o.add_argument("--prompt")
        p_o.add_argument("--prompt-file")
        p_o.add_argument("--context-file")
        p_o.add_argument("--workdir")
        p_o.add_argument("--conversation")
        p_o.add_argument("--timeout", type=int)
        p_o.add_argument("--telemetry-log")
        p_o.add_argument("--out")
        p_o.set_defaults(func=_cmd_opus)

    # gemini (all Antigravity Gemini models; defaults to 4 Neon, writing -> 4 Carbon)
    p_g = sub.add_parser("gemini", help="调用 Antigravity Gemini 全系列（默认 4 Neon，文字任务偏好 4 Carbon）")
    p_g.add_argument("--lock-blocks", action="store_true")
    p_g.add_argument("--model", help="模型族或完整 ID（neon/carbon/helium/hydrogen/orchestrator-neon/orchestrator-carbon 或完整 ID）")
    p_g.add_argument("--effort", choices=["low", "medium", "high", "xhigh"])
    p_g.add_argument("--task-type", help=f"任务类型（{', '.join(CANONICAL_TASK_TYPES)} 等；writing 默认选 4 Carbon）")
    p_g.add_argument("--mode", choices=ALLOWED_GEMINI_MODES, default="plan")
    p_g.add_argument("--backend", choices=ALLOWED_GEMINI_BACKENDS, default="auto", help="执行后端：auto（默认 agy，额度不足/限流时替代 Neon 切 gemini-cli）/ agy / gemini-cli")
    p_g.add_argument("--cli-model", help="显式指定 Gemini CLI 的 -m 模型名（默认省略，交由 Gemini CLI Auto 路由）")
    p_g.add_argument("--check-quota", action="store_true", help="调用前先检查 Antigravity 实时额度，低于警戒线直接切换 Gemini CLI")
    p_g.add_argument("--allow-yolo", action="store_true", help="仅配合 --mode auto 显式允许 Gemini CLI --approval-mode yolo（默认安全降级为 auto_edit）")
    p_g.add_argument("--prompt")
    p_g.add_argument("--prompt-file")
    p_g.add_argument("--context-file")
    p_g.add_argument("--workdir")
    p_g.add_argument("--conversation")
    p_g.add_argument("--timeout", type=int)
    p_g.add_argument("--telemetry-log")
    p_g.add_argument("--out")
    p_g.set_defaults(func=_cmd_gemini)

    # route (deterministic 3-family model + effort calculator)
    p_r = sub.add_parser("route", help="结合任务类型、等级、复杂度与实时额度计算三族推荐模型与思考强度")
    p_r.add_argument("--task-type", choices=CANONICAL_TASK_TYPES, default="general", help="任务类型（writing 默认选 4 Carbon，vision 默认选 gpt-6.1-terra）")
    p_r.add_argument("--uncertainty", choices=CANONICAL_UNCERTAINTIES)
    p_r.add_argument("--tier", choices=["T1", "T2", "T3"], default="T2", help="任务等级")
    p_r.add_argument("--complexity", choices=["low", "medium", "high", "extreme"], help="思考复杂度（默认随 tier 映射）")
    p_r.add_argument("--no-quota", action="store_true", help="离线计算（不实时拉取双端额度）")
    p_r.add_argument("--json", action="store_true")
    p_r.add_argument("--fresh", action="store_true", help="跳过本地短效额度缓存，强制实时采集")
    p_r.set_defaults(func=_cmd_route)

    # codex
    p_c = sub.add_parser("codex", help="按白名单与安全沙箱派发/返工 Codex 执行任务")
    p_c.add_argument("--backend", choices=("auto", "cli", "api"), default="auto")
    p_c.add_argument("--oss", choices=("ollama", "lmstudio"))
    p_c.add_argument("--model", required=True)
    p_c.add_argument("--effort")
    p_c.add_argument("-i", "--image", action="append", dest="images")
    p_c.add_argument("--verbosity", choices=list(ALLOWED_VERBOSITIES))
    p_c.add_argument("--reasoning-summary", choices=list(ALLOWED_REASONING_SUMMARIES))
    p_c.add_argument("--sandbox", choices=["read-only", "workspace-write", "danger-full-access"])
    p_c.add_argument("--allow-danger-full-access", action="store_true")
    p_c.add_argument("--workdir", required=True)
    p_c.add_argument("--add-dir", action="append", default=[])
    p_c.add_argument("--prompt")
    p_c.add_argument("--prompt-file")
    p_c.add_argument("--resume", metavar="THREAD_ID")
    p_c.add_argument("--ephemeral", action="store_true")
    p_c.add_argument("--timeout", type=int)
    p_c.add_argument("--events-out")
    p_c.add_argument("--telemetry-log")
    p_c.add_argument("--out")
    p_c.set_defaults(func=_cmd_codex)

    # doctor
    p_d = sub.add_parser("doctor", help="检查本机 CLI、登录态、配置、注册与额度接口健康")
    p_d.add_argument("--json", action="store_true")
    p_d.add_argument("--no-quota", action="store_true")
    p_d.set_defaults(func=_cmd_doctor)

    # dashboard
    p_w = sub.add_parser("dashboard", help="启动跨平台本机回环（127.0.0.1）实时同心圆环网页看板")
    p_w.add_argument("--port", type=int, default=8765)
    p_w.add_argument("--no-open", action="store_true")
    p_w.set_defaults(func=_cmd_dashboard)

    # hud
    p_h = sub.add_parser("hud", help="启动 Windows WPF 浮窗" if sys.platform == "win32" else "构建或启动原生 macOS 桌面浮窗/桌面小组件 TriplusHUD.app")
    p_h.add_argument("--build", action="store_true", help="先编译再启动")
    p_h.add_argument("--mode", choices=["desktop", "floating", "normal"], help="macOS 窗口层级：desktop（桌面小组件层）/ floating（置顶浮窗）/ normal（普通窗口）")
    p_h.add_argument("--palette", choices=["slate", "sage", "graphite", "plum", "triband"], help="桌面浮窗配色主题（macOS 与 Windows）")
    p_h.set_defaults(func=_cmd_hud)

    # config
    p_cfg = sub.add_parser("config", help="初始化或查看 Triplus 配置")
    p_cfg.add_argument("action", choices=["init", "show"], default="show", nargs="?")
    p_cfg.add_argument("--force", action="store_true")
    p_cfg.set_defaults(func=_cmd_config)

    # install / uninstall
    p_in = sub.add_parser("install", help="向 ~/.gemini/config/skills.json 注册本仓库的 Triplus Skill")
    p_in.add_argument("--init-config", action="store_true")
    p_in.add_argument("--with-gemini-cli", action="store_true", help="同时注册到 ~/.gemini/skills/triplus，供独立 Gemini CLI 主控接管")
    p_in.set_defaults(func=_cmd_install)

    p_un = sub.add_parser("uninstall", help="从 ~/.gemini/config/skills.json 移除 Triplus 索引")
    p_un.add_argument("--with-gemini-cli", action="store_true", help="同时移除由 Triplus 管理的 ~/.gemini/skills/triplus")
    p_un.set_defaults(func=_cmd_uninstall)

    for context_parser in (sub.choices["opus"], sub.choices["claude"], p_c):
        context_parser.add_argument("--diff", action="store_true")
        context_parser.add_argument("--staged", action="store_true")
        context_parser.add_argument("--files", action="append", default=[])
        context_parser.add_argument("--context-budget", type=int, default=24000)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
