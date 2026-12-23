"""2.6 去重：对镜头中间帧用 shared.media.dhash 计算指纹，任意两镜头 dhash 汉明距离 ≤4 只保留质量高的那个。"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from shared import media


def compute_middle_dhash(video_path: Path, start_s: float, end_s: float) -> str:
    """严格用 shared.media.frame_at + shared.media.dhash 对镜头中间帧计算 16 位 hex dHash。"""
    mid_t = (start_s + end_s) / 2.0
    frame = media.frame_at(video_path, mid_t)
    if frame is None:
        frame = media.frame_at(video_path, max(0.0, start_s))
    if frame is None:
        raise RuntimeError(f"无法读取中间帧计算 dHash: {video_path} @ {mid_t:.2f}s")
    return media.dhash(frame)


def deduplicate_sources(sources: list[dict[str, Any]], *, max_hamming: int = 4) -> list[dict[str, Any]]:
    """跨全部原片按 dHash 汉明距离 ≤ max_hamming 去重，保留 quality 更高的镜头，并重排 seg_id。"""
    flat: list[tuple[int, int, dict[str, Any]]] = []
    for s_idx, src in enumerate(sources):
        for g_idx, seg in enumerate(src["segments"]):
            flat.append((s_idx, g_idx, seg))

    # 按 quality 降序、时长降序排序，高分优先保留
    flat.sort(
        key=lambda item: (
            float(item[2].get("quality", 0.0)),
            float(item[2]["end_s"]) - float(item[2]["start_s"]),
            -item[0],
            -item[1],
        ),
        reverse=True,
    )

    kept_keys: set[tuple[int, int]] = set()
    kept_hashes: list[str] = []

    for s_idx, g_idx, seg in flat:
        h = seg["dhash"]
        if any(media.hamming(h, kh) <= max_hamming for kh in kept_hashes):
            continue
        kept_keys.add((s_idx, g_idx))
        kept_hashes.append(h)

    # 回填各原片，重排 seg_id（按时间顺序 S01_001, S01_002...）
    out_sources: list[dict[str, Any]] = []
    for s_idx, src in enumerate(sources):
        kept_segs = [
            seg for g_idx, seg in enumerate(src["segments"]) if (s_idx, g_idx) in kept_keys
        ]
        if not kept_segs:
            # 若整条原片的所有镜头都与更高质量的原片近似重复，则不登记空原片（inventory schema 要求 segments minItems=1）
            continue
        kept_segs.sort(key=lambda g: (float(g["start_s"]), float(g["end_s"])))
        sid = src["source_id"]
        renumbered: list[dict[str, Any]] = []
        for idx, seg in enumerate(kept_segs, start=1):
            new_seg = dict(seg)
            new_seg["seg_id"] = f"{sid}_{idx:03d}"
            renumbered.append(new_seg)
        new_src = dict(src)
        new_src["segments"] = renumbered
        out_sources.append(new_src)

    return out_sources
