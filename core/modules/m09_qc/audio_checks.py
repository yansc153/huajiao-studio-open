"""M09 音频质检子模块：集成响度（LUFS）与峰值测量。"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path
from typing import Any

from .constants import MASTER_LUFS_TOLERANCE, MASTER_TARGET_LUFS


def _measure_ebur128(video_path: Path) -> tuple[float | None, float | None]:
    """使用 ffmpeg ebur128 测量成片集成响度（LUFS）与 True Peak（dBFS）。"""
    proc = subprocess.run(
        ["ffmpeg", "-i", str(video_path), "-af", "ebur128=peak=true", "-f", "null", "-"],
        capture_output=True,
        text=True,
        timeout=180,
    )
    stderr = proc.stderr
    i_matches = re.findall(r"\bI:\s*(-?\d+(?:\.\d+)?)\s*LUFS", stderr)
    p_matches = re.findall(r"\bPeak:\s*(-?\d+(?:\.\d+)?)\s*dBFS", stderr)
    lufs = float(i_matches[-1]) if i_matches else None
    peak = float(p_matches[-1]) if p_matches else None
    return lufs, peak


def check_audio_loudness(video_path: Path) -> dict[str, Any]:
    """检查成片响度是否落在 shared/locked_audio.json 锁定范围（-15.5 ± 1.0 LUFS）。"""
    lufs, peak = _measure_ebur128(video_path)
    ok = lufs is not None and abs(lufs - MASTER_TARGET_LUFS) <= MASTER_LUFS_TOLERANCE
    return {
        "id": "audio_loudness",
        "name": "成片响度 (-15.5±1 LUFS)",
        "pass": bool(ok),
        "value": round(lufs, 2) if lufs is not None else None,
        "threshold": f"{MASTER_TARGET_LUFS} ± {MASTER_LUFS_TOLERANCE} LUFS",
        "note": f"peak_dbfs={peak}; 阈值源自 shared/locked_audio.json",
    }
