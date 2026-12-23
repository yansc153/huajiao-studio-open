"""原子步 9.3：联系表生成（每 4 秒抽 1 帧拼网格，标时间和段号，宽度 >= 1200）。

网格拼图与缩略图拼接工具（每 4 秒抽 1 帧，用于快速人工审片）。
采样间隔按 v8 要求调整为 4 秒并标注 EDL 段号。
"""
from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from .constants import CONTACT_SHEET_INTERVAL_S, CONTACT_SHEET_MIN_WIDTH


def _find_segment_at(edl: dict[str, Any], t: float) -> tuple[int, str]:
    """查找时刻 t 对应的 EDL 段号与类型。"""
    segments = edl.get("segments", [])
    if not segments:
        return -1, "none"
    for seg in segments:
        if float(seg["start"]) <= t < float(seg["end"]):
            return int(seg["idx"]), str(seg.get("kind", ""))
    last = segments[-1]
    return int(last["idx"]), str(last.get("kind", ""))


def generate_contact_sheet(
    video_path: Path,
    duration: float,
    edl: dict[str, Any],
    out_path: Path,
    interval_s: float = CONTACT_SHEET_INTERVAL_S,
) -> Path:
    """按 interval_s（默认 4 秒）抽帧拼接联系表，保证总宽度 >= 1200px。"""
    timestamps: list[float] = []
    t = 0.0
    limit = max(0.05, duration - 0.05)
    while t < limit:
        timestamps.append(t)
        t += interval_s
    if not timestamps:
        timestamps = [0.0]

    frames: list[tuple[float, int, str, np.ndarray]] = []
    cap = cv2.VideoCapture(str(video_path))
    try:
        for ts in timestamps:
            cap.set(cv2.CAP_PROP_POS_MSEC, ts * 1000.0)
            ok, img = cap.read()
            if not ok or img is None:
                continue
            seg_idx, kind = _find_segment_at(edl, ts)
            frames.append((ts, seg_idx, kind, img))
    finally:
        cap.release()

    if not frames:
        # 兜底黑底占位图，确保文件可读且宽度 >= 1200
        canvas = np.zeros((400, CONTACT_SHEET_MIN_WIDTH, 3), dtype=np.uint8)
        cv2.putText(canvas, "NO FRAMES DECODED", (40, 200), cv2.FONT_HERSHEY_SIMPLEX, 1.5, (255, 255, 255), 2)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        cv2.imwrite(str(out_path), canvas)
        return out_path

    cols = min(5, max(1, len(frames)))
    rows = int(math.ceil(len(frames) / float(cols)))
    pad = 12
    label_h = 28

    # 保证总宽度 >= CONTACT_SHEET_MIN_WIDTH (1200)
    min_cell_w = int(math.ceil((CONTACT_SHEET_MIN_WIDTH - (cols + 1) * pad) / float(cols)))
    cell_w = max(260, min_cell_w)
    fh, fw = frames[0][3].shape[:2]
    cell_h = max(120, int(round(cell_w * fh / float(max(fw, 1)))))

    total_w = cols * cell_w + (cols + 1) * pad
    total_h = rows * (cell_h + label_h) + (rows + 1) * pad

    canvas = np.full((total_h, total_w, 3), 24, dtype=np.uint8)

    for idx, (ts, seg_idx, kind, img) in enumerate(frames):
        r = idx // cols
        c = idx % cols
        x0 = pad + c * (cell_w + pad)
        y0 = pad + r * (cell_h + label_h + pad)

        resized = cv2.resize(img, (cell_w, cell_h), interpolation=cv2.INTER_AREA)
        canvas[y0:y0 + cell_h, x0:x0 + cell_w] = resized

        # 标签条：时间戳 + 段号 + 类型
        ly0 = y0 + cell_h
        cv2.rectangle(canvas, (x0, ly0), (x0 + cell_w, ly0 + label_h), (40, 40, 40), -1)
        mm = int(ts // 60)
        ss = int(ts % 60)
        label = f"{mm:02d}:{ss:02d}  #{seg_idx} {kind}"
        cv2.putText(
            canvas,
            label,
            (x0 + 6, ly0 + 19),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.52,
            (235, 235, 235),
            1,
            cv2.LINE_AA,
        )

    out_path.parent.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(out_path), canvas, [int(cv2.IMWRITE_JPEG_QUALITY), 90])
    return out_path
