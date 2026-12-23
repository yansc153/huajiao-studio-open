"""2.5 硬字幕检测：照搬旧代码 _skills/huajiao-studio/scripts/highlight_miner.py::_detect_burned_sub_strip_gray。"""
from __future__ import annotations

import cv2
import numpy as np

MAX_SUBS_CROP_RATIO = 0.18


def _detect_burned_sub_strip_gray(gray: np.ndarray) -> bool:
    """来源：_skills/huajiao-studio/scripts/highlight_miner.py::_detect_burned_sub_strip_gray"""
    h, w = gray.shape
    if h < 80 or w < 80:
        return False
    y0 = int(h * 0.86)
    x0, x1 = int(w * 0.12), int(w * 0.88)
    strip = gray[y0:, x0:x1].astype(np.float32)
    bright_ratio = float((strip > 220).mean())
    gx = np.abs(np.diff(strip, axis=1))
    sharp_edge_ratio = float((gx > 60).mean())
    mid = gray[int(h * 0.40) : int(h * 0.60), x0:x1].astype(np.float32)
    mid_edge = float((np.abs(np.diff(mid, axis=1)) > 60).mean())
    return 0.015 <= bright_ratio <= 0.25 and sharp_edge_ratio >= 0.018 and sharp_edge_ratio > mid_edge * 1.45


def _estimate_crop_ratio(gray: np.ndarray) -> float:
    """在底部 18% 区域内定位硬字幕上边界，返回建议裁边比例（不超过 0.18）。"""
    h, w = gray.shape
    if h < 80 or w < 80:
        return 0.14
    x0, x1 = int(w * 0.12), int(w * 0.88)
    scan_top = int(h * (1.0 - MAX_SUBS_CROP_RATIO))
    band = gray[scan_top:, x0:x1].astype(np.float32)
    row_bright = (band > 220).mean(axis=1)
    row_edge = (np.abs(np.diff(band, axis=1)) > 60).mean(axis=1)
    active_rows = np.where((row_bright >= 0.015) & (row_edge >= 0.018))[0]
    if len(active_rows) == 0:
        return 0.14
    top_y = scan_top + int(active_rows[0])
    # 留 0.015 的安全余量，且严格限制在 [0.06, 0.18]
    ratio = (h - top_y) / float(h) + 0.015
    return round(min(MAX_SUBS_CROP_RATIO, max(0.06, ratio)), 3)


def detect_burned_subs(frames: list[np.ndarray]) -> tuple[bool, float]:
    """对镜头的采样帧（BGR 或灰度）做底部硬字幕检测，返回 (has_burned_subs, subs_crop_bottom_ratio)。"""
    crop_ratios: list[float] = []
    for frame in frames:
        if frame is None or frame.size == 0:
            continue
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY) if frame.ndim == 3 else frame
        if _detect_burned_sub_strip_gray(gray):
            crop_ratios.append(_estimate_crop_ratio(gray))
    if not crop_ratios:
        return False, 0.0
    return True, round(min(MAX_SUBS_CROP_RATIO, max(crop_ratios)), 3)
