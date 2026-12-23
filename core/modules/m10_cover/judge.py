"""M10 封面 180x240 缩略图评分与白边像素实测（原子步 10.11 / 10.14）。

旧代码出处说明：
- measure_white_border_px / _score_integrity_and_aspect / _score_title_readability_180px /
  _score_subject_framing / _score_visual_complexity / _score_deterministic_clarity / score_cover_180px
  搬自 `_skills/xhs-viral-cover-generator/scripts/judge_cover.py` 并按 v8 模块接口整理。
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageOps

THUMB_W, THUMB_H = 180, 240
MIN_STICKER_EDGE_PX = 6


# 出处：_skills/xhs-viral-cover-generator/scripts/judge_cover.py -> measure_white_border_px
def measure_white_border_px(im: Image.Image) -> dict[str, Any]:
    """实测下半区（人物所在区域）纯白 (#FFFFFF) 贴纸描边宽度（px）。"""
    arr = np.asarray(im.convert("RGB"), dtype=np.uint8)
    h, _, _ = arr.shape
    roi = arr[int(h * 0.35):, :, :]
    white = (roi[:, :, 0] >= 242) & (roi[:, :, 1] >= 242) & (roi[:, :, 2] >= 242)
    runs: list[int] = []
    step = max(1, roi.shape[0] // 140)
    for row in white[::step]:
        in_run = False
        r0 = 0
        for x, val in enumerate(row):
            if val and not in_run:
                in_run = True
                r0 = x
            elif not val and in_run:
                in_run = False
                length = x - r0
                if 4 <= length <= 28:
                    runs.append(length)
        if in_run:
            length = len(row) - r0
            if 4 <= length <= 28:
                runs.append(length)
    med_px = float(np.median(runs)) if runs else 0.0
    p75_px = float(np.percentile(runs, 75)) if runs else 0.0
    return {
        "samples": len(runs),
        "median_px": round(med_px, 2),
        "p75_px": round(p75_px, 2),
        "white_border_ok": len(runs) >= 20 and p75_px >= MIN_STICKER_EDGE_PX,
    }


# 出处：_skills/xhs-viral-cover-generator/scripts/judge_cover.py -> _score_integrity_and_aspect
def _score_integrity_and_aspect(im: Image.Image) -> tuple[float, dict[str, Any]]:
    w, h = im.size
    ratio = w / max(1, h)
    ratio_err = abs(ratio - 0.75)

    if ratio_err <= 0.02:
        ratio_pts = 8.0
    elif ratio_err <= 0.06:
        ratio_pts = 4.0
    else:
        ratio_pts = 0.0

    if w >= 1080 and h >= 1440:
        res_pts = 6.0
    elif w >= 720 and h >= 960:
        res_pts = 4.0
    elif w >= 360 and h >= 480:
        res_pts = 2.0
    else:
        res_pts = 0.5

    small = im.convert("L").resize((120, 160), Image.Resampling.BILINEAR)
    arr = np.asarray(small, dtype=np.float32)
    global_std = float(arr.std())
    flat_blocks = 0
    bh, bw = 40, 30
    for r in range(4):
        for c in range(4):
            blk = arr[r * bh:(r + 1) * bh, c * bw:(c + 1) * bw]
            if float(blk.std()) < 2.0:
                flat_blocks += 1

    if global_std < 6.0 or flat_blocks >= 14:
        block_pts = 0.0
    elif flat_blocks >= 10:
        block_pts = 2.0
    elif flat_blocks >= 6:
        block_pts = 4.0
    else:
        block_pts = 6.0

    score = round(ratio_pts + res_pts + block_pts, 2)
    return score, {
        "width": w,
        "height": h,
        "aspect_ratio": round(ratio, 4),
        "flat_blocks_16": flat_blocks,
        "global_std": round(global_std, 2),
    }


# 出处：_skills/xhs-viral-cover-generator/scripts/judge_cover.py -> _score_title_readability_180px
def _score_title_readability_180px(thumb_rgb: np.ndarray) -> tuple[float, dict[str, Any]]:
    top = thumb_rgb[:88, :, :]
    r = top[:, :, 0].astype(np.float32)
    g = top[:, :, 1].astype(np.float32)
    b = top[:, :, 2].astype(np.float32)
    luma = 0.299 * r + 0.587 * g + 0.114 * b

    yellow_mask = (r >= 195) & (g >= 175) & (b <= 125) & ((r - b) >= 85)
    sat = np.maximum(np.maximum(r, g), b) - np.minimum(np.minimum(r, g), b)
    white_mask = (r >= 218) & (g >= 218) & (b >= 218) & (sat <= 42)
    ink_mask = yellow_mask | white_mask

    ink_ratio = float(ink_mask.mean())
    yellow_ratio = float(yellow_mask.mean())

    p95 = float(np.percentile(luma, 95))
    p25 = float(np.percentile(luma, 25))
    contrast_delta = max(0.0, p95 - p25)
    if ink_ratio > 0.015:
        fg_luma = float(luma[ink_mask].mean())
        bg_vals = luma[~ink_mask]
        bg_luma = float(bg_vals.mean()) if bg_vals.size > 0 else 255.0
        effective_delta = max(contrast_delta * 0.6, fg_luma - bg_luma)
    else:
        effective_delta = contrast_delta * 0.45

    contrast_pts = min(12.0, max(0.0, (effective_delta - 25.0) / 145.0 * 12.0))

    if ink_ratio < 0.02:
        density_pts = ink_ratio / 0.02 * 2.0
    elif ink_ratio <= 0.07:
        density_pts = 2.0 + (ink_ratio - 0.02) / 0.05 * 6.5
    elif ink_ratio <= 0.44:
        density_pts = 10.0
    elif ink_ratio <= 0.72:
        density_pts = max(1.0, 10.0 - (ink_ratio - 0.44) / 0.28 * 9.0)
    else:
        density_pts = 0.0

    col_hits = ink_mask.mean(axis=0) > 0.04
    xs = np.where(col_hits)[0]
    span_ratio = float((xs[-1] - xs[0] + 1) / THUMB_W) if xs.size >= 2 else 0.0
    if 0.62 <= span_ratio <= 0.98 and ink_ratio <= 0.55:
        span_pts = 5.5
    elif 0.40 <= span_ratio < 0.62 and ink_ratio <= 0.55:
        span_pts = 3.5
    elif span_ratio > 0.20 and ink_ratio <= 0.65:
        span_pts = 1.8
    else:
        span_pts = 0.0

    yellow_bonus = 2.5 if (0.015 <= yellow_ratio <= 0.42) else (1.0 if yellow_ratio > 0.005 else 0.0)
    score = round(min(30.0, contrast_pts + density_pts + span_pts + yellow_bonus), 2)
    return score, {
        "ink_ratio": round(ink_ratio, 4),
        "yellow_ratio": round(yellow_ratio, 4),
        "contrast_delta": round(effective_delta, 1),
        "title_span_ratio": round(span_ratio, 3),
    }


# 出处：_skills/xhs-viral-cover-generator/scripts/judge_cover.py -> _score_subject_framing
def _score_subject_framing(thumb_rgb: np.ndarray, full_im: Image.Image) -> tuple[float, dict[str, Any]]:
    body = thumb_rgb[76:234, :, :]
    gray_body = (
        0.299 * body[:, :, 0].astype(np.float32)
        + 0.587 * body[:, :, 1].astype(np.float32)
        + 0.114 * body[:, :, 2].astype(np.float32)
    )
    body_std = float(gray_body.std())

    face_detected = False
    face_area_ratio = 0.0
    face_clipped = False
    try:
        import cv2  # type: ignore

        cascade_path = Path(cv2.data.haarcascades) / "haarcascade_frontalface_default.xml"
        if cascade_path.exists():
            med = full_im.convert("L").resize((360, 480), Image.Resampling.BILINEAR)
            clf = cv2.CascadeClassifier(str(cascade_path))
            faces = clf.detectMultiScale(
                np.asarray(med, dtype=np.uint8), scaleFactor=1.12, minNeighbors=4, minSize=(32, 32)
            )
            if len(faces) > 0:
                fx, fy, fw, fh = max(faces, key=lambda b: b[2] * b[3])
                face_detected = True
                face_area_ratio = float((fw * fh) / (360.0 * 480.0))
                if fx <= 4 or (fx + fw) >= 356 or fy <= 4:
                    face_clipped = True
    except Exception:
        pass

    border_pixels = np.concatenate([gray_body[:, :6].ravel(), gray_body[:, -6:].ravel()])
    bg_ref = float(np.median(border_pixels))
    salience = np.abs(gray_body - bg_ref) > 22.0
    subject_ratio = float(salience.mean())

    if body_std < 8.0:
        presence_pts = 0.0
    elif face_detected:
        if 0.02 <= face_area_ratio <= 0.28:
            presence_pts = 12.0
        elif face_area_ratio > 0.28:
            presence_pts = 9.0
        else:
            presence_pts = 8.0
    else:
        if 0.14 <= subject_ratio <= 0.78:
            presence_pts = 10.5
        elif 0.06 <= subject_ratio < 0.14 or 0.78 < subject_ratio <= 0.90:
            presence_pts = 7.0
        else:
            presence_pts = 3.0

    top_right_corner = thumb_rgb[:28, 152:, :]
    tr_luma = (
        0.299 * top_right_corner[:, :, 0].astype(np.float32)
        + 0.587 * top_right_corner[:, :, 1].astype(np.float32)
        + 0.114 * top_right_corner[:, :, 2].astype(np.float32)
    )
    tr_busy = float(tr_luma.std()) > 68.0
    if body_std < 8.0:
        bounds_pts = 1.0
    elif face_clipped:
        bounds_pts = 2.0
    elif tr_busy:
        bounds_pts = 5.5
    else:
        bounds_pts = 8.0

    score = round(min(20.0, presence_pts + bounds_pts), 2)
    return score, {
        "face_detected": face_detected,
        "face_area_ratio": round(face_area_ratio, 4),
        "face_clipped": face_clipped,
        "subject_ratio": round(subject_ratio, 3),
        "body_std": round(body_std, 2),
    }


# 出处：_skills/xhs-viral-cover-generator/scripts/judge_cover.py -> _score_visual_complexity
def _score_visual_complexity(thumb_rgb: np.ndarray) -> tuple[float, dict[str, Any]]:
    luma = (
        0.299 * thumb_rgb[:, :, 0].astype(np.float32)
        + 0.587 * thumb_rgb[:, :, 1].astype(np.float32)
        + 0.114 * thumb_rgb[:, :, 2].astype(np.float32)
    )
    overexp_ratio = float((luma > 244.0).mean())
    dead_black_ratio = float((luma < 6.0).mean())

    if overexp_ratio > 0.40 or dead_black_ratio > 0.85:
        exp_pts = 0.5
    elif overexp_ratio > 0.22:
        exp_pts = max(2.0, 10.0 - (overexp_ratio - 0.22) * 35.0)
    elif dead_black_ratio > 0.65:
        exp_pts = 5.0
    else:
        exp_pts = 10.0

    gx = np.abs(np.diff(luma, axis=1))
    gy = np.abs(np.diff(luma, axis=0))
    mean_grad = float(gx.mean() + gy.mean())
    if mean_grad < 3.0:
        clutter_pts = 0.5
    elif mean_grad < 8.0:
        clutter_pts = 5.0 + (mean_grad - 3.0) / 5.0 * 4.5
    elif mean_grad <= 58.0:
        clutter_pts = 10.0
    elif mean_grad <= 88.0:
        clutter_pts = max(1.0, 10.0 - (mean_grad - 58.0) / 30.0 * 9.0)
    else:
        clutter_pts = 0.0

    score = round(min(20.0, exp_pts + clutter_pts), 2)
    return score, {
        "overexposed_ratio": round(overexp_ratio, 4),
        "dead_black_ratio": round(dead_black_ratio, 4),
        "mean_gradient": round(mean_grad, 2),
    }


# 出处：_skills/xhs-viral-cover-generator/scripts/judge_cover.py -> _score_deterministic_clarity
def _score_deterministic_clarity(thumb_rgb: np.ndarray) -> float:
    top = thumb_rgb[:88, :, :]
    top_luma = (
        0.299 * top[:, :, 0].astype(np.float32)
        + 0.587 * top[:, :, 1].astype(np.float32)
        + 0.114 * top[:, :, 2].astype(np.float32)
    )
    lap = (
        top_luma[:-2, 1:-1] + top_luma[2:, 1:-1]
        + top_luma[1:-1, :-2] + top_luma[1:-1, 2:]
        - 4.0 * top_luma[1:-1, 1:-1]
    )
    lap_std = float(lap.std())
    if lap_std < 8.0:
        return round(lap_std / 8.0 * 2.5, 2)
    if lap_std <= 95.0:
        return round(min(10.0, 4.0 + (lap_std - 8.0) / 55.0 * 6.0), 2)
    return round(max(1.0, 10.0 - (lap_std - 95.0) / 60.0 * 8.0), 2)


# 出处：_skills/xhs-viral-cover-generator/scripts/judge_cover.py -> score_cover_180px
def score_cover_180px(image_path: Path) -> dict[str, Any]:
    """把 3:4 候选图缩到 180x240 评估可读性、构图、复杂度与白边，返回 0–100 总分。"""
    with Image.open(image_path) as raw:
        im = ImageOps.exif_transpose(raw).convert("RGB")

    d1, m1 = _score_integrity_and_aspect(im)
    thumb = im.resize((THUMB_W, THUMB_H), Image.Resampling.LANCZOS)
    thumb_rgb = np.asarray(thumb, dtype=np.uint8)

    d2, m2 = _score_title_readability_180px(thumb_rgb)
    d3, m3 = _score_subject_framing(thumb_rgb, im)
    d4, m4 = _score_visual_complexity(thumb_rgb)
    d5 = _score_deterministic_clarity(thumb_rgb)

    total = round(min(100.0, d1 + d2 + d3 + d4 + d5), 2)
    white_border = measure_white_border_px(im)
    return {
        "file": image_path.name,
        "path": str(image_path.resolve()),
        "score_180px": total,
        "dimensions": {
            "integrity_and_aspect": d1,
            "title_readability_180px": d2,
            "subject_framing_and_bounds": d3,
            "visual_complexity_control": d4,
            "clarity": d5,
        },
        "metrics": {**m1, **m2, **m3, **m4},
        "white_border": white_border,
    }
