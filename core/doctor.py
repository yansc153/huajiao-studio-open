#!/usr/bin/env python3
"""huajiao-edit 运行环境与依赖自检。

用法：
  python3 doctor.py
  python3 doctor.py --json

退出码：0 = 无必需项失败（可有 WARN）；1 = 存在必需项 FAIL。
"""
from __future__ import annotations

import argparse
import importlib
import json
import socket
import subprocess
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from shared import contract, media, redlines  # noqa: E402

REQUIRED_PKGS = (
    "jsonschema",
    "yaml",
    "requests",
    "PIL",
    "numpy",
    "cv2",
    "scipy",
    "jieba",
    "playwright",
)
OPTIONAL_MACOS_PKGS = ("mlx_whisper", "Vision", "Quartz", "Foundation")
REQUIRED_BINS = ("ffmpeg", "ffprobe", "node", "npx")
OPTIONAL_BINS = ("yt-dlp", "gflow")
REQUIRED_ASSETS = (
    "redlines_yaml",
    "bgm",
    "fonts_dir",
    "mg_project",
    "mg_catalog",
    "real_photos",
    "expression_masters",
    "illustrations_dir",
    "visual_style_dir",
    "check_prose",
)
OPTIONAL_ASSETS = ("publish_repo", "publish_root")
PALETTE_KEYS = ("blue", "paper", "dark", "coral", "amber", "ink")


def _check_port(host: str, port: int, timeout: float = 0.8) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _run_checks() -> list[dict[str, str]]:
    checks: list[dict[str, str]] = []

    def add(status: str, group: str, name: str, detail: str) -> None:
        checks.append({"status": status, "group": group, "name": name, "detail": detail})

    # 1. Python version
    vi = sys.version_info
    add(
        "PASS" if (vi.major, vi.minor) >= (3, 10) else "FAIL",
        "python",
        "version",
        f"{vi.major}.{vi.minor}.{vi.micro} ({sys.executable})",
    )

    # 2. Required / optional Python packages
    for mod in REQUIRED_PKGS:
        try:
            m = importlib.import_module(mod)
            ver = getattr(m, "__version__", "ok")
            add("PASS", "python_pkg", mod, str(ver))
        except Exception as exc:  # noqa: BLE001
            add("FAIL", "python_pkg", mod, f"missing: {exc}")

    for mod in OPTIONAL_MACOS_PKGS:
        try:
            importlib.import_module(mod)
            add("PASS", "python_opt", mod, "installed")
        except Exception as exc:  # noqa: BLE001
            add("WARN", "python_opt", mod, f"optional missing: {exc}")

    # 3. CLI binaries
    for b in REQUIRED_BINS:
        found = media.find_bin(b)
        add("PASS" if found else "FAIL", "bin", b, found or "not found")

    for b in OPTIONAL_BINS:
        found = media.find_bin(b)
        add("PASS" if found else "WARN", "bin_opt", b, found or "not found (optional)")

    # 4. Playwright Chromium
    try:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as pw:
            exec_p = Path(pw.chromium.executable_path)
        if exec_p.is_file():
            add("PASS", "browser", "playwright_chromium", str(exec_p))
        else:
            add("WARN", "browser", "playwright_chromium", f"executable missing: {exec_p}")
    except Exception as exc:  # noqa: BLE001
        add("WARN", "browser", "playwright_chromium", f"unavailable: {exc}")

    # 5. Local LLM / media gateway ports
    for port, label in ((image-mcp, "gemini_web_image-mcp"), (openai-compat, "ocx_proxy_openai-compat")):
        up = _check_port("127.0.0.1", port)
        add("PASS" if up else "WARN", "ports", label, "listening" if up else "closed (offline fallback needed)")

    # 6. contract.paths() key assets
    p = contract.paths()
    add("PASS" if Path(p["project_root"]).is_dir() else "FAIL", "paths", "project_root", p["project_root"])
    for key in REQUIRED_ASSETS:
        val = p.get(key)
        ok = bool(val) and Path(str(val)).exists()
        add("PASS" if ok else "FAIL", "assets", key, str(val or "<unset>"))
    for key in OPTIONAL_ASSETS:
        val = p.get(key)
        ok = bool(val) and Path(str(val)).exists()
        add("PASS" if ok else "WARN", "assets_opt", key, str(val or "<unset>"))

    # 7. palette.json & redlines.yaml
    try:
        pal = contract.palette()
        missing = [k for k in PALETTE_KEYS if k not in pal]
        add(
            "PASS" if not missing else "FAIL",
            "config",
            "palette.json",
            json.dumps(pal, ensure_ascii=False) if not missing else f"missing keys: {missing}",
        )
    except Exception as exc:  # noqa: BLE001
        add("FAIL", "config", "palette.json", str(exc))

    try:
        hits = redlines.scan("比特币", scope="sourcing")
        add("PASS" if hits else "FAIL", "config", "redlines.yaml", f"loaded (sourcing probe hits={len(hits)})")
    except Exception as exc:  # noqa: BLE001
        add("FAIL", "config", "redlines.yaml", str(exc))

    # 8. Global skill symlinks (--check read-only)
    link_script = ROOT / "scripts" / "link_skills.sh"
    if link_script.is_file():
        proc = subprocess.run(["bash", str(link_script), "--check"], capture_output=True, text=True, timeout=15)
        out = (proc.stdout or "") + (proc.stderr or "")
        issues = [ln.strip() for ln in out.splitlines() if "[DEAD]" in ln or "[RELINK]" in ln]
        if proc.returncode == 0 and not issues:
            add("PASS", "symlinks", "link_skills.sh", "all project symlinks healthy")
        else:
            add("WARN", "symlinks", "link_skills.sh", "; ".join(issues[:6]) or out.strip()[-200:])
    else:
        add("WARN", "symlinks", "link_skills.sh", f"missing: {link_script}")

    return checks


def main() -> int:
    ap = argparse.ArgumentParser(description="huajiao-edit self-check")
    ap.add_argument("--json", action="store_true", help="输出 JSON 格式报告")
    args = ap.parse_args()

    checks = _run_checks()
    fails = [c for c in checks if c["status"] == "FAIL"]
    warns = [c for c in checks if c["status"] == "WARN"]
    passes = [c for c in checks if c["status"] == "PASS"]

    summary: dict[str, Any] = {
        "status": "FAIL" if fails else ("WARN" if warns else "PASS"),
        "counts": {"PASS": len(passes), "WARN": len(warns), "FAIL": len(fails)},
        "checks": checks,
    }

    if args.json:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
    else:
        for c in checks:
            print(f"[{c['status']}] {c['group']}.{c['name']}: {c['detail']}")
        print(f"Summary: {summary['status']} (PASS={len(passes)}, WARN={len(warns)}, FAIL={len(fails)})")

    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
