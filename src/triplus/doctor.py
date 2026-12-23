"""Environment & health diagnostics (`triplus doctor`)."""

from __future__ import annotations

import json
import platform
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from . import __version__
from .config import default_config_path, find_agy_binary, find_codex_binary, find_gemini_binary, load_config, windows_powershell_path
from .quota import collect_snapshot
from .security import is_windows_batch_file, resolve_windows_batch_to_node, windows_subprocess_kwargs


def _cmd_line(args: list[str], timeout: int = 10) -> tuple[bool, str]:
    try:
        proc = subprocess.run(
            args, capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=timeout, check=False, **windows_subprocess_kwargs(),
        )
        out = (proc.stdout or proc.stderr or "").strip().splitlines()
        return proc.returncode == 0, (out[0] if out else f"rc={proc.returncode}")
    except Exception as exc:
        return False, str(exc)


def run_doctor(*, probe_quota: bool = True, cfg: dict[str, Any] | None = None) -> dict[str, Any]:
    checks: list[dict[str, Any]] = []

    checks.append(
        {
            "name": "python",
            "ok": sys.version_info >= (3, 10),
            "detail": f"Python {platform.python_version()} ({platform.system()} {platform.machine()})",
        }
    )

    cfg_path = default_config_path()
    try:
        loaded = cfg if cfg is not None else load_config()
        gcfg = loaded.get("gemini") or {}
        rcfg = loaded.get("reviewer") or {}
        ecfg = loaded.get("executor") or {}
        g_fams = len(gcfg.get("families") or {})
        c_fams = len(rcfg.get("families") or {})
        cx_models = sorted((ecfg.get("allowed_models") or {}).keys())
        down_pref = ecfg.get("downweighted_prefixes") or []
        checks.append(
            {
                "name": "config",
                "ok": True,
                "detail": (
                    f"{cfg_path} ({'已自定义' if cfg_path.is_file() else '使用内置默认'}) | "
                    f"Gemini {g_fams}族 / Claude {c_fams}族 / Codex {len(cx_models)}模型"
                    + (f" (降权: {','.join(down_pref)})" if down_pref else "")
                    + f" | 默认沙箱: {ecfg.get('default_sandbox')}"
                ),
            }
        )
    except Exception as exc:
        loaded = {}
        checks.append({"name": "config", "ok": False, "detail": f"配置解析失败: {exc}"})

    agy_bin = find_agy_binary(loaded)
    if agy_bin:
        ok_v, ver = _cmd_line([agy_bin, "--version"])
        checks.append({"name": "agy_cli", "ok": ok_v, "detail": f"{agy_bin} ({ver})"})
    else:
        checks.append({"name": "agy_cli", "ok": False, "detail": "未找到 agy（可设置 TRIPLUS_AGY_BIN）"})

    gemini_bin = find_gemini_binary(loaded)
    if gemini_bin:
        prefix = (resolve_windows_batch_to_node(Path(gemini_bin))
                  if is_windows_batch_file(gemini_bin) else [gemini_bin])
        ok_g, ver_g = _cmd_line([*prefix, "--version"]) if prefix else (False, "无法解析批处理入口")
        checks.append(
            {
                "name": "gemini_cli",
                "ok": ok_g,
                "detail": f"{gemini_bin} ({ver_g})",
            }
        )
    else:
        checks.append(
            {
                "name": "gemini_cli",
                "ok": False,
                "detail": "未检测到独立 gemini CLI（可选；安装 @google/gemini-cli 或设置 TRIPLUS_GEMINI_BIN 后可在 agy 额度不足时替代 Neon）",
            }
        )

    codex_bin = find_codex_binary(loaded)
    if codex_bin:
        ok_v, ver = _cmd_line([codex_bin, "--version"])
        ok_auth, auth_txt = _cmd_line([codex_bin, "login", "status"])
        checks.append({"name": "codex_cli", "ok": ok_v, "detail": f"{codex_bin} ({ver})"})
        checks.append({"name": "codex_auth", "ok": ok_auth, "detail": auth_txt})
    else:
        checks.append({"name": "codex_cli", "ok": False, "detail": "未找到 codex（可设置 TRIPLUS_CODEX_BIN）"})
        checks.append({"name": "codex_auth", "ok": False, "detail": "跳过（缺少 codex CLI）"})

    # Antigravity global skill/plugin discovery check
    gemini_cfg = Path.home() / ".gemini" / "config"
    reg_hits: list[str] = []
    for fname in ("skills.json", "plugins.json"):
        fpath = gemini_cfg / fname
        if fpath.is_file():
            try:
                content = fpath.read_text(encoding="utf-8")
                if "triplus" in content.lower():
                    reg_hits.append(str(fpath))
            except OSError:
                pass
    for dpath in (gemini_cfg / "plugins" / "triplus", gemini_cfg / "skills" / "triplus"):
        if dpath.exists():
            reg_hits.append(str(dpath))
    checks.append(
        {
            "name": "antigravity_registration",
            "ok": bool(reg_hits),
            "detail": ", ".join(reg_hits) if reg_hits else "未在 ~/.gemini/config/ 检测到 triplus 注册（运行 `triplus install` 注册）",
        }
    )

    gemini_skill = Path.home() / ".gemini" / "skills" / "triplus" / "SKILL.md"
    checks.append(
        {
            "name": "gemini_cli_skill",
            "ok": gemini_skill.is_file(),
            "detail": (
                str(gemini_skill)
                if gemini_skill.is_file()
                else "未注册到 ~/.gemini/skills/triplus（可选；运行 `triplus install --with-gemini-cli` 启用 Gemini CLI 主控接管）"
            ),
        }
    )

    if sys.platform == "win32":
        ps = windows_powershell_path()
        checks.append({"name": "windows_powershell", "ok": ps.is_file(), "detail": str(ps)})
        checks.append({
            "name": "windows_appdata_hint", "ok": True,
            "detail": "请自行检查 Microsoft Store Python 的 AppData 重定向："
                      "python -c \"import os, pathlib; print(pathlib.Path(os.environ.get('APPDATA','')).resolve())\"",
        })

    if sys.platform == "darwin":
        swiftc = shutil.which("swiftc")
        checks.append(
            {
                "name": "macos_swift_toolchain",
                "ok": bool(swiftc),
                "detail": swiftc or "未检测到 swiftc（仅构建原生 TriplusHUD.app 需要）",
            }
        )

    if probe_quota and loaded:
        snap = collect_snapshot(cfg=loaded)
        checks.append(
            {
                "name": "quota_antigravity",
                "ok": bool(snap["antigravity"]["ok"]),
                "detail": snap["compact_bar"] if snap["antigravity"]["ok"] else str(snap["antigravity"]["error"]),
            }
        )
        checks.append(
            {
                "name": "quota_codex",
                "ok": bool(snap["codex"]["ok"]),
                "detail": (
                    f"plan={snap['codex']['codex'].get('plan_type')}, allowed={snap['codex']['codex'].get('ordinary_usage_allowed')}"
                    if snap["codex"]["ok"]
                    else str(snap["codex"]["error"])
                ),
            }
        )

    for c in checks:
        c["status"] = "PASS" if c["ok"] else "FAIL"
        if c["name"] == "gemini_cli" and gemini_bin is None:
            c["status"] = "SKIP"
            if not ((loaded.get("gemini") or {}).get("cli_fallback") or {}).get("enabled", True):
                c["detail"] = "已关闭自动兜底且未安装独立 gemini CLI（可选）"
        elif c["name"] in ("gemini_cli_skill", "macos_swift_toolchain") and not c["ok"]:
            c["status"] = "SKIP"

    overall_ok = all(c["ok"] for c in checks if c["name"] not in ("macos_swift_toolchain", "gemini_cli", "gemini_cli_skill"))
    return {"version": __version__, "ok": overall_ok, "checks": checks}


def format_doctor(report: dict[str, Any]) -> str:
    lines = [f"Triplus Doctor v{report['version']}  |  状态: {'OK' if report['ok'] else 'DEGRADED'}", "-" * 68]
    for c in report["checks"]:
        mark = c.get("status") or ("PASS" if c["ok"] else "FAIL")
        lines.append(f"[{mark}] {c['name']:<26} {c['detail']}")
    return "\n".join(lines)
