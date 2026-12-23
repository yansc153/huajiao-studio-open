"""m08_compose：按 plan/edl.json 合成 3:4 与 9:16 成片，并输出 final/render_map.json。

支持可选参数：
- skip_9x16=1：草稿看片模式，仅合成 final_3x4.mp4，跳过 9:16 延展派生（默认 0，正式出片双画幅）。
- workers=N：覆盖 Plane 1 并发渲染线程数。
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from modules.m08_compose.composer import run_compose


def run(ep: Path, opts: dict[str, Any] | None = None) -> dict[str, Any]:
    """M08 模块统一入口，接口见 contracts/INTERFACE.md。"""
    return run_compose(ep, opts or {})
