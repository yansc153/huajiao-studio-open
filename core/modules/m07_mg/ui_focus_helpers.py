"""花椒 3:4 原创 UI Focus 实操四件套与居中暖米纸卡几何/亮度/指针算法辅助模块。

所有色彩严格引用 `shared/palette.json`（深海军蓝、暖米纸感、琥珀黄、陶土红、炭墨）。
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from shared.copy_rules import wrap_chinese_no_split

CANVAS_W: int = 1080
CANVAS_H: int = 1440

# 3:4 竖版安全区常量（避开顶部标题栏、底部字幕带 y>=1080、右侧操作按钮危险区 x>=968 与左右边距）
SAFE_ZONE_3X4: dict[str, int] = {
    "left": 58,
    "right": 952,
    "top": 116,
    "bottom": 1044,
}

# UI Focus 内部舞台窗口边界（右缘 x=950 避开右侧平台 UI 危险区 x>=968，保留上方标题槽与下方字幕安全区）
UI_STAGE_BOX: dict[str, int] = {
    "x": 58,
    "y": 224,
    "w": 892,
    "h": 788,
}

# 2.5 倍黑白反相锐利指针规格（基准 24×28 -> 2.5x = 60×70，无浮夸波纹圈）
CURSOR_BASE_SIZE: tuple[int, int] = (24, 28)
CURSOR_SCALE_FACTOR: float = 2.5
CURSOR_SIZE_PX: tuple[int, int] = (
    int(round(CURSOR_BASE_SIZE[0] * CURSOR_SCALE_FACTOR)),
    int(round(CURSOR_BASE_SIZE[1] * CURSOR_SCALE_FACTOR)),
)

# 暖米纸感居中卡几何安全边界（左右严格对称 128px 留白，右缘 x=952 避开右侧 UI 危险区 x>=968）
PROMPT_CARD_BOUNDS: dict[str, int] = {
    "x": 128,
    "y": 156,
    "w": 824,
    "max_h": 856,
    "pad_x": 38,
    "pad_y": 34,
}


def compute_cursor_palette(bg_luma: float) -> dict[str, Any]:
    """按背景采样亮度（0–255）决定 2.5 倍锐利指针黑白反相配色。

    - 深色区（luma < 128）：黑底白边
    - 浅色区（luma >= 128）：白底黑边
    """
    luma = max(0.0, min(255.0, float(bg_luma)))
    if luma < 128.0:
        return {
            "mode": "dark_bg_black_fill_white_stroke",
            "fill": "#111111",
            "stroke": "#FFFFFF",
            "bg_luma": round(luma, 1),
            "scale": CURSOR_SCALE_FACTOR,
            "width_px": CURSOR_SIZE_PX[0],
            "height_px": CURSOR_SIZE_PX[1],
            "ripple_enabled": False,
        }
    return {
        "mode": "light_bg_white_fill_black_stroke",
        "fill": "#FFFFFF",
        "stroke": "#111111",
        "bg_luma": round(luma, 1),
        "scale": CURSOR_SCALE_FACTOR,
        "width_px": CURSOR_SIZE_PX[0],
        "height_px": CURSOR_SIZE_PX[1],
        "ripple_enabled": False,
    }


def sample_image_roi_luma(image_path: Path | str | None, rect: list[float] | tuple[float, ...]) -> float | None:
    """采样截图归一化 ROI `[x, y, w, h]` 区域的平均感知亮度（Rec.601, 0–255）。"""
    if not image_path:
        return None
    p = Path(str(image_path))
    if not p.is_file():
        return None
    try:
        with Image.open(p) as im:
            rgb = np.array(im.convert("RGB"), dtype=np.float32)
        h, w = rgb.shape[:2]
        rx, ry, rw, rh = [float(v) for v in rect[:4]]
        x0 = max(0, min(w - 1, int(round(rx * w))))
        y0 = max(0, min(h - 1, int(round(ry * h))))
        x1 = max(x0 + 1, min(w, int(round((rx + rw) * w))))
        y1 = max(y0 + 1, min(h, int(round((ry + rh) * h))))
        patch = rgb[y0:y1, x0:x1]
        if patch.size == 0:
            return None
        luma = 0.299 * patch[:, :, 0] + 0.587 * patch[:, :, 1] + 0.114 * patch[:, :, 2]
        return round(float(luma.mean()), 1)
    except Exception:
        return None


def eval_quadratic_bezier(
    p0: tuple[float, float],
    ctrl: tuple[float, float],
    p1: tuple[float, float],
    u: float,
) -> tuple[float, float]:
    """计算平滑二次贝塞尔曲线点（u in [0, 1]），用于 2.5 倍锐利指针轨迹。"""
    t = max(0.0, min(1.0, float(u)))
    inv = 1.0 - t
    x = inv * inv * p0[0] + 2.0 * inv * t * ctrl[0] + t * t * p1[0]
    y = inv * inv * p0[1] + 2.0 * inv * t * ctrl[1] + t * t * p1[1]
    return (round(x, 2), round(y, 2))


def compute_roi_zoom_transform(
    rect: list[float] | tuple[float, ...],
    stage_w: float = float(UI_STAGE_BOX["w"]),
    stage_h: float = float(UI_STAGE_BOX["h"]),
    *,
    requested_zoom: float | None = None,
    min_zoom: float = 1.12,
    max_zoom: float = 2.15,
    left_pad_px: float = 36.0,
) -> dict[str, float]:
    """根据归一化 ROI `[x, y, w, h]` 计算不越界且保留左内边距 >=36px 的平滑推近缩放与平移参数。"""
    rx = max(0.0, min(0.95, float(rect[0])))
    ry = max(0.0, min(0.95, float(rect[1])))
    rw = max(0.05, min(1.0 - rx, float(rect[2])))
    rh = max(0.05, min(1.0 - ry, float(rect[3])))

    if requested_zoom is not None and requested_zoom > 0:
        zoom = max(min_zoom, min(max_zoom, float(requested_zoom)))
    else:
        # 让焦点框推近到占舞台宽/高约 62%，手机端小字清晰可读
        auto_z = min(0.66 / max(0.20, rw), 0.58 / max(0.16, rh))
        zoom = max(min_zoom, min(max_zoom, auto_z))

    cx = (rx + rw * 0.5) * stage_w
    cy = (ry + rh * 0.5) * stage_h

    # 将焦点中心拉向舞台中心，并严卡边缘不露出底色黑边；同时确保缩放后左边缘至少留出 left_pad_px
    raw_tx = stage_w * 0.5 - cx * zoom
    raw_ty = stage_h * 0.5 - cy * zoom
    min_tx = stage_w * (1.0 - zoom)
    min_ty = stage_h * (1.0 - zoom)
    tx = max(min_tx, min(0.0, raw_tx))
    if rx * stage_w * zoom + tx < left_pad_px:
        tx = max(min_tx, min(0.0, left_pad_px - rx * stage_w * zoom))
    ty = max(min_ty, min(0.0, raw_ty))

    return {
        "zoom": round(zoom, 4),
        "tx": round(tx, 2),
        "ty": round(ty, 2),
        "focus_cx": round(cx, 2),
        "focus_cy": round(cy, 2),
    }


def resolve_focus_regions(
    raw_regions: list[dict[str, Any]],
    duration_s: float,
    *,
    screenshot_path: Path | str | None = None,
    default_luma: float = 48.0,
) -> list[dict[str, Any]]:
    """规范化 `focus_regions` 列表：补全时间区间、自动采样背景亮度、反相指针配色与推近参数。"""
    n = max(1, len(raw_regions))
    span = max(0.5, float(duration_s))
    resolved: list[dict[str, Any]] = []

    for idx, reg in enumerate(raw_regions):
        rect = reg.get("rect") or [0.1, 0.2, 0.7, 0.2]
        rx = max(0.0, min(0.95, float(rect[0])))
        ry = max(0.0, min(0.95, float(rect[1])))
        rw = max(0.05, min(1.0 - rx, float(rect[2])))
        rh = max(0.05, min(1.0 - ry, float(rect[3])))
        norm_rect = [round(rx, 4), round(ry, 4), round(rw, 4), round(rh, 4)]

        t0 = float(reg["t_start"]) if reg.get("t_start") is not None else round((idx / n) * span, 3)
        t1 = float(reg["t_end"]) if reg.get("t_end") is not None else round(((idx + 1) / n) * span, 3)
        if t1 <= t0:
            t1 = round(min(span, t0 + max(0.4, span / n)), 3)

        if reg.get("bg_luma") is not None:
            luma = float(reg["bg_luma"])
        else:
            sampled = sample_image_roi_luma(screenshot_path, norm_rect)
            luma = sampled if sampled is not None else float(default_luma)

        cursor = compute_cursor_palette(luma)
        zoom_tf = compute_roi_zoom_transform(
            norm_rect,
            requested_zoom=float(reg["zoom"]) if reg.get("zoom") is not None else None,
        )
        style = str(reg.get("style") or "box").strip().lower()
        if style not in ("box", "highlight_bar"):
            style = "box"

        resolved.append(
            {
                "index": idx,
                "rect": norm_rect,
                "t_start": round(t0, 3),
                "t_end": round(t1, 3),
                "label": str(reg.get("label") or "").strip(),
                "style": style,
                "bg_luma": cursor["bg_luma"],
                "cursor": cursor,
                "transform": zoom_tf,
            }
        )
    return resolved


def compute_prompt_card_layout(
    props: dict[str, Any],
    duration_s: float,
) -> dict[str, Any]:
    """为长提示词/AI回复暖米纸居中卡计算结构化小标题层级、语义断行、自适应字号、安全区边界与逐块扫亮时间窗。"""
    import re

    raw_lines = props.get("prompt_lines")
    lines_in: list[str] = []
    if isinstance(raw_lines, list) and raw_lines:
        for item in raw_lines:
            s = str(item or "").strip()
            if s:
                lines_in.append(s)
    elif isinstance(props.get("prompt_text"), str) and props["prompt_text"].strip():
        for para in props["prompt_text"].strip().splitlines():
            p = para.strip()
            if p:
                lines_in.append(p)

    if not lines_in:
        lines_in = ["（提示词正文）"]

    # 拆分「小标题：正文」结构以拉开清晰视觉层级，并保留 flat lines 兼容旧字段
    parsed_items: list[dict[str, Any]] = []
    wrapped_lines: list[str] = []
    body_wrap_chars = 22 if len(lines_in) <= 5 else 24
    for idx_i, raw_ln in enumerate(lines_in):
        m = re.match(r"^([^：:]{2,10})[：:]\s*(.+)$", raw_ln)
        if m:
            heading = m.group(1).strip()
            body = m.group(2).strip()
        else:
            heading = ""
            body = raw_ln
        body_wrapped = wrap_chinese_no_split(body, max_chars_per_line=body_wrap_chars) if len(body) > body_wrap_chars else [body]
        if not body_wrapped:
            body_wrapped = [body]
        parsed_items.append(
            {
                "index": idx_i,
                "badge": f"{idx_i + 1:02d}",
                "heading": heading,
                "body_lines": body_wrapped,
            }
        )
        wrapped_lines.extend(wrap_chinese_no_split(raw_ln, max_chars_per_line=body_wrap_chars) if len(raw_ln) > body_wrap_chars else [raw_ln])

    n_items = len(parsed_items)
    n_body_lines = sum(len(it["body_lines"]) for it in parsed_items)
    n_headings = sum(1 for it in parsed_items if it["heading"])

    header_h = 88
    footer_h = 56
    avail_body_h = PROMPT_CARD_BOUNDS["max_h"] - PROMPT_CARD_BOUNDS["pad_y"] * 2 - header_h - footer_h

    font_size = 27
    line_height = 40
    heading_h = 34
    item_gap = 18
    for cand_fs, cand_lh, cand_hh, cand_gap in (
        (29, 44, 36, 20),
        (27, 40, 34, 18),
        (25, 37, 32, 16),
        (23, 34, 30, 12),
        (21, 30, 28, 10),
    ):
        est_h = (
            n_body_lines * cand_lh
            + n_headings * cand_hh
            + max(0, n_items - 1) * cand_gap
            + n_items * 16
        )
        if est_h <= avail_body_h:
            font_size, line_height, heading_h, item_gap = cand_fs, cand_lh, cand_hh, cand_gap
            break
    else:
        font_size, line_height, heading_h, item_gap = 20, 28, 26, 8

    content_h = (
        n_body_lines * line_height
        + n_headings * heading_h
        + max(0, n_items - 1) * item_gap
        + n_items * 16
    )
    card_h = min(
        PROMPT_CARD_BOUNDS["max_h"],
        PROMPT_CARD_BOUNDS["pad_y"] * 2 + header_h + content_h + footer_h,
    )
    # 在安全区 [top=156, bottom=1012] 内垂直居中
    zone_top = PROMPT_CARD_BOUNDS["y"]
    zone_h = PROMPT_CARD_BOUNDS["max_h"]
    card_y = int(round(zone_top + max(0, (zone_h - card_h) * 0.5)))
    card_x = PROMPT_CARD_BOUNDS["x"]
    card_w = PROMPT_CARD_BOUNDS["w"]

    # 逐块/逐行暖黄扫亮时间表
    span = max(0.6, float(duration_s))
    raw_timings = props.get("highlight_timings")
    items_out: list[dict[str, Any]] = []
    for i, it in enumerate(parsed_items):
        if isinstance(raw_timings, list) and i < len(raw_timings) and isinstance(raw_timings[i], (list, tuple)) and len(raw_timings[i]) >= 2:
            t0, t1 = float(raw_timings[i][0]), float(raw_timings[i][1])
        else:
            t0 = round((i / max(1, n_items)) * span, 3)
            t1 = round(((i + 1) / max(1, n_items)) * span, 3)
        items_out.append({**it, "t_start": round(t0, 3), "t_end": round(t1, 3)})

    n_lines = len(wrapped_lines)
    line_windows: list[dict[str, Any]] = []
    for i, text in enumerate(wrapped_lines):
        t0 = round((i / max(1, n_lines)) * span, 3)
        t1 = round(((i + 1) / max(1, n_lines)) * span, 3)
        line_windows.append({"index": i, "text": text, "t_start": t0, "t_end": t1})

    return {
        "card_box": {
            "x": card_x,
            "y": card_y,
            "w": card_w,
            "h": card_h,
            "right": card_x + card_w,
            "bottom": card_y + card_h,
        },
        "safe_zone": dict(SAFE_ZONE_3X4),
        "within_safe_zone": (
            card_x >= SAFE_ZONE_3X4["left"]
            and (card_x + card_w) <= SAFE_ZONE_3X4["right"]
            and card_y >= SAFE_ZONE_3X4["top"]
            and (card_y + card_h) <= SAFE_ZONE_3X4["bottom"]
        ),
        "font_size": font_size,
        "line_height": line_height,
        "heading_height": heading_h,
        "item_gap": item_gap,
        "items": items_out,
        "lines": line_windows,
    }
