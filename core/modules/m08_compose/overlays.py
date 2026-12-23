"""M08 Plane-2B 透明生动叠加层（方案 A 词级弹性气泡 / 便签 / 手绘箭头 / 数字胶囊 / 星爆贴纸）.

设计铁律：
1. 独立读取 `plan/overlays.json`（无此文件时平滑跳过，老期与单测 100% 兼容）。
2. 首尾帧严格 100% 透明（`alpha == 0`），杜绝入出场跳闪：
   - 第 0 帧 & 末帧：完全透明；
   - 6 帧弹性蓄力弹入（scale 0.68 -> 1.07 -> 1.00）；
   - 可读停留期完全静止（防晃眼）；
   - 4 帧（0.7x 利落系数）弹性缩回退出。
3. 硬性安全区避让：
   - `aroll_full`：锁死左上/右上肩侧（x in [40..360] 或 [700..1040], y in [210..560]），绝对不碰人脸与颈部中轴；
   - 左下圆窗禁区 `CIRCLE_PIP_3X4 (56, 848, 224, 224)` + 16px 缓冲；
   - 底部字幕带禁区 `SUBTITLE_BAND_3X4 (64, 1136, 952, 72)` + 24px 缓冲。
4. 自动 `fit_font()` 缩字绝不截断，实底框 + 粗墨边 + 双层接触影确保在实拍/录屏上锐利可读。
"""
from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from modules.m08_compose.stage import (
    CANVAS_3X4,
    CIRCLE_PIP_3X4,
    PLAN_A_BLUE_HEX,
    PLAN_A_CORAL_HEX,
    PLAN_A_DARK_HEX,
    PLAN_A_GOLD_HEX,
    PLAN_A_INK_HEX,
    PLAN_A_PAPER_HI_HEX,
    SUBTITLE_BAND_3X4,
    RectPx,
    hex_to_rgba,
    load_font,
)

VALID_WIDGETS: frozenset[str] = frozenset({
    "speech_bubble",
    "check_note",
    "hand_arrow",
    "stat_pill",
    "spark_sticker",
})

# 四大硬性禁区（含安全缓冲）
FACE_CORRIDOR_AROLL = RectPx(360, 180, 340, 880)  # x: 360..700, y: 180..1060（人脸与胸肩中轴）
HERO_TYPO_FORBIDDEN = RectPx(0, 110, 1080, 625)   # y: 110..735（aroll_full 头后巨字与肩侧流图区）
PIP_FORBIDDEN = RectPx(
    CIRCLE_PIP_3X4.x - 16,
    CIRCLE_PIP_3X4.y - 16,
    CIRCLE_PIP_3X4.w + 32,
    CIRCLE_PIP_3X4.h + 32,
)
SUBTITLE_FORBIDDEN = RectPx(0, SUBTITLE_BAND_3X4.y - 24, CANVAS_3X4[0], CANVAS_3X4[1] - (SUBTITLE_BAND_3X4.y - 24))

# aroll_full 肩侧安全走廊：
# - breath 模式：左上/右上肩侧 (y: 210..560)
# - hero_quote / hero_typography / breakdown 模式：中下外侧无字区 (y: 760..1020)，彻底避开上方背景大字/流图、人脸中轴与底字幕带
AROLL_LEFT_ZONE = RectPx(40, 210, 320, 350)        # x: 40..360, y: 210..560
AROLL_RIGHT_ZONE = RectPx(700, 210, 340, 350)      # x: 700..1040, y: 210..560
AROLL_HERO_LEFT_ZONE = RectPx(28, 760, 330, 260)   # x: 28..358, y: 760..1020（aroll_full 无 PiP）
AROLL_HERO_RIGHT_ZONE = RectPx(702, 760, 340, 260) # x: 702..1042, y: 760..1020

_HERO_TYPO_TIERS = frozenset({"hero_quote", "hero_typography", "breakdown"})

# broll 角落/边侧安全区（避开左上眉标、左下圆窗、底部字幕）
BROLL_ANCHOR_ZONES: dict[str, RectPx] = {
    "top_right": RectPx(640, 148, 396, 190),
    "top_left": RectPx(44, 148, 396, 190),
    "mid_right": RectPx(660, 440, 376, 260),
    "bottom_right": RectPx(560, 816, 476, 260),
    "right_shoulder": RectPx(650, 196, 386, 250),
    "left_shoulder": RectPx(44, 196, 386, 250),
}


def _rects_overlap(a: RectPx, b: RectPx) -> bool:
    return not (a.right <= b.x or b.right <= a.x or a.bottom <= b.y or b.bottom <= a.y)


def validate_overlay_safezone(rect: RectPx, seg_kind: str, *, aroll_tier: str = "") -> list[str]:
    """校验叠加层像素外接框是否严格避让禁区，返回违规列表（空列表表示完全安全）。"""
    errs: list[str] = []
    w, h = CANVAS_3X4
    if rect.x < 16 or rect.y < 100 or rect.right > w - 16 or rect.bottom > h - 16:
        errs.append(f"out_of_canvas:{rect.as_list()}")
    if _rects_overlap(rect, SUBTITLE_FORBIDDEN):
        errs.append(f"overlaps_subtitle:{rect.as_list()}")
    if seg_kind == "aroll_full":
        if _rects_overlap(rect, FACE_CORRIDOR_AROLL):
            errs.append(f"overlaps_face:{rect.as_list()}")
        tier = str(aroll_tier or "").strip().lower()
        if tier in _HERO_TYPO_TIERS:
            if _rects_overlap(rect, HERO_TYPO_FORBIDDEN):
                errs.append(f"overlaps_hero_typography:{rect.as_list()}")
            in_hero_l = (rect.x >= 24 and rect.right <= 360 and rect.y >= 750 and rect.bottom <= 1040)
            in_hero_r = (rect.x >= 700 and rect.right <= 1048 and rect.y >= 750 and rect.bottom <= 1040)
            if not (in_hero_l or in_hero_r):
                errs.append(f"outside_aroll_lower_shoulders:{rect.as_list()}")
        else:
            if _rects_overlap(rect, PIP_FORBIDDEN):
                errs.append(f"overlaps_pip:{rect.as_list()}")
            in_left = (rect.x >= 40 and rect.right <= 360 and rect.y >= 210 and rect.bottom <= 560)
            in_right = (rect.x >= 700 and rect.right <= 1040 and rect.y >= 210 and rect.bottom <= 560)
            if not (in_left or in_right):
                errs.append(f"outside_aroll_shoulders:{rect.as_list()}")
    else:
        if _rects_overlap(rect, PIP_FORBIDDEN):
            errs.append(f"overlaps_pip:{rect.as_list()}")
    return errs


def compute_overlay_rect(
    anchor: str,
    seg_kind: str,
    box_w: int,
    box_h: int,
    *,
    aroll_tier: str = "",
) -> RectPx:
    """根据锚点、段类型与 A-roll 景深档位计算并硬钳位完全安全的外接框 RectPx。"""
    anc = str(anchor or "right_shoulder").strip().lower()
    if seg_kind == "aroll_full":
        tier = str(aroll_tier or "").strip().lower()
        if tier in _HERO_TYPO_TIERS:
            # 大字景深/流图模式：避开上方 y=110..735 大字区，自动锚定中下肩侧无字区 y=760..1020
            zone = AROLL_HERO_LEFT_ZONE if "left" in anc else AROLL_HERO_RIGHT_ZONE
            bw = min(box_w, zone.w)
            bh = min(box_h, zone.h)
            x = zone.x + (zone.w - bw) // 2
            y = zone.y + max(0, (zone.h - bh) // 2)
            x = max(zone.x, min(zone.right - bw, x))
            y = max(zone.y, min(zone.bottom - bh, y))
            return RectPx(int(x), int(y), int(bw), int(bh))

        zone = AROLL_LEFT_ZONE if "left" in anc else AROLL_RIGHT_ZONE
        bw = min(box_w, zone.w)
        bh = min(box_h, zone.h)
        x = zone.x + (zone.w - bw) // 2
        y = zone.bottom - bh - 4
        x = max(zone.x, min(zone.right - bw, x))
        y = max(zone.y, min(zone.bottom - bh, y))
        return RectPx(int(x), int(y), int(bw), int(bh))

    zone = BROLL_ANCHOR_ZONES.get(anc, BROLL_ANCHOR_ZONES["top_right"])
    bw = min(box_w, zone.w)
    bh = min(box_h, zone.h)
    if "right" in anc:
        x = zone.right - bw
    elif "left" in anc:
        x = zone.x
    else:
        x = zone.x + (zone.w - bw) // 2
    y = zone.y + (zone.h - bh) // 2
    rect = RectPx(int(x), int(y), int(bw), int(bh))

    # 硬保底：万一与 PIP 或字幕重叠，强制挪至安全右上/右下区
    if _rects_overlap(rect, PIP_FORBIDDEN) or _rects_overlap(rect, SUBTITLE_FORBIDDEN):
        safe_z = BROLL_ANCHOR_ZONES["top_right"]
        bw = min(bw, safe_z.w)
        bh = min(bh, safe_z.h)
        rect = RectPx(safe_z.right - bw, safe_z.y, bw, bh)
    return rect


def fit_font(
    draw: ImageDraw.ImageDraw,
    text: str,
    max_w: int,
    max_size: int = 38,
    min_size: int = 18,
    kind: str = "headline",
) -> tuple[ImageFont.FreeTypeFont | ImageFont.ImageFont, tuple[int, int, int, int]]:
    """自动缩字直到完整放入 max_w，绝不截断。"""
    txt = str(text or "").strip() or " "
    for sz in range(max_size, min_size - 1, -2):
        f = load_font(size=sz, kind=kind)
        bb = draw.textbbox((0, 0), txt, font=f)
        if (bb[2] - bb[0]) <= max_w:
            return f, bb
    f = load_font(size=min_size, kind=kind)
    return f, draw.textbbox((0, 0), txt, font=f)


def _spring_overshoot(u: float) -> float:
    """6f 弹性弹入曲线（带 ~7% 自然过冲，u in [0, 1]）。"""
    u = max(0.0, min(1.0, float(u)))
    if u <= 0.0:
        return 0.0
    if u >= 1.0:
        return 1.0
    # 欠阻尼 spring 映射到 0..1
    t = u * 0.40
    freq = 14.5
    damp = 0.50
    wd = freq * math.sqrt(max(0.01, 1.0 - damp * damp))
    val = 1.0 - math.exp(-damp * freq * t) * (math.cos(wd * t) + (damp * freq / wd) * math.sin(wd * t))
    return float(val)


def overlay_envelope(local_f: int, total_f: int, *, enter_f: int = 6, exit_f: int = 4) -> tuple[float, float, float]:
    """返回 (alpha, scale, draw_progress)。

    - local_f <= 0 或 local_f >= total_f - 1：严格返回 (0.0, 0.0, 0.0)（首尾帧 100% 透明）
    - 入场 6f 弹性蓄力过冲；停留期静止；出场 4f（0.7x 利落系数）收回。
    """
    if total_f <= 2 or local_f <= 0 or local_f >= total_f - 1:
        return 0.0, 0.0, 0.0

    # 紧凑短窗自适应收窄入出场，仍严保首尾帧为 0
    ef = min(enter_f, max(2, (total_f - 2) // 3))
    xf = min(exit_f, max(2, int(round(ef * 0.70))))

    if local_f <= ef:
        u = local_f / float(ef)
        sp = _spring_overshoot(u)
        alpha = min(1.0, u * 1.45)
        scale = 0.68 + 0.32 * sp
        draw_p = min(1.0, local_f / float(max(1, ef + 5)))
        return alpha, scale, draw_p

    rem = (total_f - 1) - local_f
    if rem <= xf:
        u = rem / float(xf)  # 1 -> 0
        ease = u * u * (3.0 - 2.0 * u)
        alpha = ease
        scale = 0.80 + 0.20 * ease
        return alpha, scale, 1.0

    # 停留期：稳定可读，前 6 帧继续完成手绘描边
    draw_p = min(1.0, local_f / float(max(1, ef + 6)))
    return 1.0, 1.0, draw_p


def _add_dual_contact_shadow(im: Image.Image) -> Image.Image:
    """为透明 RGBA 贴片叠加双层接触影（硬影 + 柔和扩散影）。"""
    w, h = im.size
    alpha = im.split()[3]
    canvas = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    # 远层柔影
    soft = Image.new("RGBA", (w, h), (18, 18, 16, 0))
    soft_a = alpha.point(lambda p: int(p * 0.30))
    soft.putalpha(soft_a)
    soft = soft.filter(ImageFilter.GaussianBlur(radius=6))
    canvas.alpha_composite(soft, (5, 9))
    # 近层硬接触影
    hard = Image.new("RGBA", (w, h), (20, 20, 18, 0))
    hard_a = alpha.point(lambda p: int(p * 0.68))
    hard.putalpha(hard_a)
    canvas.alpha_composite(hard, (4, 5))
    canvas.alpha_composite(im, (0, 0))
    return canvas


def _render_speech_bubble(
    text: str,
    subtext: str,
    accent: str,
    max_w: int,
    tail_side: str,
) -> Image.Image:
    """1. 旧报米圆角对话气泡 + 尖尾 + 3px 粗墨边 + 朱红勾选点。"""
    pad = 18
    inner_w = max(160, min(320, max_w - pad * 2))
    tmp = Image.new("RGBA", (inner_w + pad * 2, 220), (0, 0, 0, 0))
    dr = ImageDraw.Draw(tmp)

    has_sub = bool(subtext.strip())
    f_main, bm = fit_font(dr, text, max_w=inner_w - 64, max_size=34, min_size=20)
    f_sub, bs = fit_font(dr, subtext, max_w=inner_w - 46, max_size=20, min_size=15) if has_sub else (None, (0, 0, 0, 0))

    mw = bm[2] - bm[0]
    mh = bm[3] - bm[1]
    sw = (bs[2] - bs[0]) if has_sub else 0
    sh = (bs[3] - bs[1]) if has_sub else 0

    bw = max(170, min(inner_w, max(mw + 68, sw + 48)))
    bh = max(72, mh + (sh + 14 if has_sub else 0) + 34)
    tail_h = 18

    cw, ch = bw + pad * 2, bh + tail_h + pad * 2
    im = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)

    ink = hex_to_rgba(PLAN_A_INK_HEX, 255)
    paper = hex_to_rgba(PLAN_A_PAPER_HI_HEX, 255)
    acc = hex_to_rgba(accent or PLAN_A_CORAL_HEX, 255)

    x0, y0, x1, y1 = pad, pad, pad + bw, pad + bh
    # 尖尾指向说话人或画面中心
    if tail_side == "right":
        tx_base = x1 - 36
        tail_pts = [(tx_base - 14, y1 - 2), (tx_base + 14, y1 - 2), (tx_base + 22, y1 + tail_h)]
    else:
        tx_base = x0 + 36
        tail_pts = [(tx_base - 14, y1 - 2), (tx_base + 14, y1 - 2), (tx_base - 22, y1 + tail_h)]

    d.polygon(tail_pts, fill=paper, outline=ink)
    d.rounded_rectangle((x0, y0, x1, y1), radius=20, fill=paper, outline=ink, width=3)
    # 盖住尖尾上边与气泡底框接缝
    d.line([(tail_pts[0][0] + 2, y1 - 1), (tail_pts[1][0] - 2, y1 - 1)], fill=paper, width=5)
    d.line([tail_pts[0], tail_pts[2], tail_pts[1]], fill=ink, width=3)

    # 左侧朱红勾选圆点
    dot_r = 12
    dot_cx = x0 + 26
    dot_cy = y0 + (bh // 2 if not has_sub else 16 + mh // 2)
    d.ellipse((dot_cx - dot_r, dot_cy - dot_r, dot_cx + dot_r, dot_cy + dot_r), fill=acc)
    # 白色迷你勾选
    d.line(
        [(dot_cx - 5, dot_cy), (dot_cx - 1, dot_cy + 4), (dot_cx + 6, dot_cy - 4)],
        fill=(255, 252, 245, 255),
        width=3,
    )

    tx = x0 + 48
    ty = y0 + (14 if has_sub else (bh - mh) // 2) - bm[1]
    d.text((tx, ty), text, font=f_main, fill=ink)
    if has_sub and f_sub is not None:
        sy = y0 + 18 + mh + 8 - bs[1]
        d.text((tx, sy), subtext, font=f_sub, fill=hex_to_rgba("#5A554C", 255))

    return _add_dual_contact_shadow(im)


def _render_check_note(
    text: str,
    subtext: str,
    accent: str,
    max_w: int,
    draw_progress: float,
) -> Image.Image:
    """2. 微倾 -3° 复古便签贴纸 + 逐帧描边红叉/红勾。"""
    pad = 22
    raw_lines = [ln.strip() for ln in text.replace("｜", "/").replace("|", "/").split("/") if ln.strip()]
    if not raw_lines:
        raw_lines = [text.strip() or "核验点"]
    lines = raw_lines[:3]

    bw = max(190, min(286, max_w - pad * 2))
    row_h = 40
    header_h = 26 if subtext.strip() else 14
    bh = header_h + len(lines) * row_h + 24

    cw, ch = bw + pad * 2, bh + pad * 2
    im = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)

    ink = hex_to_rgba(PLAN_A_INK_HEX, 255)
    paper = hex_to_rgba(PLAN_A_PAPER_HI_HEX, 255)
    tape = hex_to_rgba(PLAN_A_GOLD_HEX, 235)
    acc = hex_to_rgba(accent or PLAN_A_CORAL_HEX, 255)

    x0, y0, x1, y1 = pad, pad, pad + bw, pad + bh
    d.rounded_rectangle((x0, y0, x1, y1), radius=10, fill=paper, outline=ink, width=3)
    # 顶部复古胶带条
    tape_w = 78
    tx0 = (x0 + x1 - tape_w) // 2
    d.rectangle((tx0, y0 - 8, tx0 + tape_w, y0 + 10), fill=tape, outline=ink, width=2)

    if subtext.strip():
        f_sub, bs = fit_font(d, subtext.strip(), max_w=bw - 28, max_size=18, min_size=14, kind="mono")
        d.text((x0 + 16, y0 + 14 - bs[1]), subtext.strip(), font=f_sub, fill=hex_to_rgba("#5A554C", 255))

    n_lines = len(lines)
    for i, ln in enumerate(lines):
        is_cross = ("✗" in ln) or ("×" in ln) or ("✕" in ln)
        is_check = ("✓" in ln) or ("✔" in ln)
        clean_ln = ln.replace("✗", "").replace("×", "").replace("✕", "").replace("✓", "").replace("✔", "").strip()
        ry = y0 + header_h + 10 + i * row_h
        # 细横线
        if i > 0:
            d.line([(x0 + 14, ry - 4), (x1 - 14, ry - 4)], fill=(187, 174, 150, 180), width=1)
        # 复选框
        bx, by, bs_sz = x0 + 16, ry + 6, 24
        d.rounded_rectangle((bx, by, bx + bs_sz, by + bs_sz), radius=5, fill=(245, 240, 228, 255), outline=ink, width=2)

        # 逐行描边进度
        seg_p = max(0.0, min(1.0, (draw_progress * n_lines) - i * 0.75))
        if seg_p > 0.05:
            if is_cross or (not is_check):
                # 两笔红叉渐显
                p1 = min(1.0, seg_p * 2.0)
                d.line(
                    [(bx + 4, by + 4), (bx + 4 + int(16 * p1), by + 4 + int(16 * p1))],
                    fill=acc,
                    width=4,
                )
                if seg_p > 0.5:
                    p2 = min(1.0, (seg_p - 0.5) * 2.0)
                    d.line(
                        [(bx + 20, by + 4), (bx + 20 - int(16 * p2), by + 4 + int(16 * p2))],
                        fill=acc,
                        width=4,
                    )
            else:
                # 两段红勾渐显
                p1 = min(1.0, seg_p * 2.0)
                d.line(
                    [(bx + 4, by + 13), (bx + 4 + int(6 * p1), by + 13 + int(6 * p1))],
                    fill=hex_to_rgba(PLAN_A_BLUE_HEX, 255),
                    width=4,
                )
                if seg_p > 0.5:
                    p2 = min(1.0, (seg_p - 0.5) * 2.0)
                    d.line(
                        [(bx + 10, by + 19), (bx + 10 + int(11 * p2), by + 19 - int(13 * p2))],
                        fill=hex_to_rgba(PLAN_A_BLUE_HEX, 255),
                        width=4,
                    )

        f_ln, bl = fit_font(d, clean_ln or ln, max_w=bw - 64, max_size=26, min_size=17)
        d.text((bx + bs_sz + 12, ry + (row_h - (bl[3] - bl[1])) // 2 - bl[1] - 2), clean_ln or ln, font=f_ln, fill=ink)

    rotated = im.rotate(3.0, resample=Image.Resampling.BICUBIC, expand=True)
    return _add_dual_contact_shadow(rotated)


def _render_hand_arrow(
    text: str,
    subtext: str,
    accent: str,
    max_w: int,
    tail_side: str,
    draw_progress: float,
) -> Image.Image:
    """3. 朱红/琥珀金手绘弧线箭头（按进度渐显描边）+ 尾标短标签（手机屏清晰大号版）。"""
    cw = max(280, min(368, max_w))
    ch = 196
    im = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)

    ink = hex_to_rgba(PLAN_A_INK_HEX, 255)
    # 手绘弧线箭头强制锁定朱红珊瑚或暖琥珀金，确保深暗底上高对比醒目可读
    arrow_hex = accent if str(accent or "").upper() in ("#CF623B", "#E5B633") else PLAN_A_CORAL_HEX
    acc = hex_to_rgba(arrow_hex, 255)
    paper = hex_to_rgba(PLAN_A_PAPER_HI_HEX, 255)

    # 若有短标注，放在箭尾侧醒目圆角签上
    label = (text or subtext).strip()
    if label:
        f_lb, bl = fit_font(d, label, max_w=cw - 44, max_size=32, min_size=20)
        lw = (bl[2] - bl[0]) + 36
        lh = (bl[3] - bl[1]) + 24
        lx0 = (cw - lw - 10) if tail_side == "left" else 10
        ly0 = 8
        d.rounded_rectangle((lx0 + 5, ly0 + 5, lx0 + lw + 5, ly0 + lh + 5), radius=12, fill=(20, 20, 18, 210))
        d.rounded_rectangle((lx0, ly0, lx0 + lw, ly0 + lh), radius=12, fill=paper, outline=ink, width=4)
        d.text((lx0 + 18 - bl[0], ly0 + 12 - bl[1]), label, font=f_lb, fill=ink)

    # 二次贝塞尔弧线箭头：加粗高对比度弧线 + 饱满箭头尖
    if tail_side == "left":
        p0 = (cw - 36, 86)
        p1 = (cw * 0.50, 162)
        p2 = (28, 134)
    else:
        p0 = (36, 86)
        p1 = (cw * 0.50, 162)
        p2 = (cw - 28, 134)

    n_steps = 30
    max_k = max(2, int(round(n_steps * max(0.05, min(1.0, draw_progress)))))
    pts: list[tuple[float, float]] = []
    for k in range(max_k + 1):
        u = k / float(n_steps)
        inv = 1.0 - u
        x = inv * inv * p0[0] + 2 * inv * u * p1[0] + u * u * p2[0]
        y = inv * inv * p0[1] + 2 * inv * u * p1[1] + u * u * p2[1]
        pts.append((x, y))

    if len(pts) >= 2:
        d.line(pts, fill=ink, width=16, joint="curve")
        d.line(pts, fill=acc, width=9, joint="curve")
        if draw_progress >= 0.70:
            tip = pts[-1]
            prev = pts[-2]
            ang = math.atan2(tip[1] - prev[1], tip[0] - prev[0])
            head_len = 30.0
            wing1 = (tip[0] - head_len * math.cos(ang - 0.54), tip[1] - head_len * math.sin(ang - 0.54))
            wing2 = (tip[0] - head_len * math.cos(ang + 0.54), tip[1] - head_len * math.sin(ang + 0.54))
            d.line([wing1, tip, wing2], fill=ink, width=16, joint="curve")
            d.line([wing1, tip, wing2], fill=acc, width=9, joint="curve")

    return im


def _render_stat_pill(
    text: str,
    subtext: str,
    accent: str,
    max_w: int,
) -> Image.Image:
    """4. 炭黑底 #1B1A18 + 暖琥珀金 #E5B633 醒目数字胶囊。"""
    pad = 16
    inner_w = max(170, min(330, max_w - pad * 2))
    tmp = Image.new("RGBA", (inner_w + pad * 2, 180), (0, 0, 0, 0))
    dr = ImageDraw.Draw(tmp)

    has_sub = bool(subtext.strip())
    f_main, bm = fit_font(dr, text, max_w=inner_w - 56, max_size=36, min_size=20)
    f_sub, bs = fit_font(dr, subtext, max_w=inner_w - 44, max_size=19, min_size=14) if has_sub else (None, (0, 0, 0, 0))

    mw = bm[2] - bm[0]
    mh = bm[3] - bm[1]
    sw = (bs[2] - bs[0]) if has_sub else 0
    sh = (bs[3] - bs[1]) if has_sub else 0

    bw = max(172, min(inner_w, max(mw + 64, sw + 44)))
    bh = max(68, mh + (sh + 12 if has_sub else 0) + 32)
    cw, ch = bw + pad * 2, bh + pad * 2

    im = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)

    bg = hex_to_rgba(PLAN_A_INK_HEX, 248)
    rim = hex_to_rgba(PLAN_A_PAPER_HI_HEX, 255)
    gold = hex_to_rgba(PLAN_A_GOLD_HEX, 255)
    dot_c = hex_to_rgba(accent or PLAN_A_CORAL_HEX, 255)

    x0, y0, x1, y1 = pad, pad, pad + bw, pad + bh
    d.rounded_rectangle((x0, y0, x1, y1), radius=20, fill=bg, outline=rim, width=3)
    # 左侧朱红脉冲点
    d.ellipse((x0 + 18, y0 + 24, x0 + 34, y0 + 40), fill=dot_c)
    tx = x0 + 44
    ty = y0 + (12 if has_sub else (bh - mh) // 2) - bm[1]
    d.text((tx, ty), text, font=f_main, fill=gold)
    if has_sub and f_sub is not None:
        sy = y0 + 16 + mh + 6 - bs[1]
        d.text((tx, sy), subtext, font=f_sub, fill=rim)

    return _add_dual_contact_shadow(im)


def _render_spark_sticker(
    text: str,
    subtext: str,
    accent: str,
    max_w: int,
) -> Image.Image:
    """5. 朱红/琥珀金复古星爆贴纸 + 4 道放射闪光线。"""
    dim = max(170, min(230, max_w))
    im = Image.new("RGBA", (dim, dim), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)

    cx, cy = dim * 0.5, dim * 0.5
    ink = hex_to_rgba(PLAN_A_INK_HEX, 255)
    fill_hex = accent or PLAN_A_CORAL_HEX
    fill_col = hex_to_rgba(fill_hex, 255)
    # 浅金背景用炭黑字，朱红/蓝底用米白字
    is_light = fill_hex.upper() in ("#E5B633", "#DDD4C0", "#EAE2D1")
    txt_col = ink if is_light else hex_to_rgba("#FFFDF8", 255)

    # 12 角复古锯齿星爆徽章
    n_pts = 12
    r_out = dim * 0.36
    r_in = dim * 0.28
    poly: list[tuple[float, float]] = []
    for i in range(n_pts * 2):
        ang = (i * math.pi / n_pts) - math.pi / 2.0
        r = r_out if (i % 2 == 0) else r_in
        poly.append((cx + r * math.cos(ang), cy + r * math.sin(ang)))
    d.polygon(poly, fill=fill_col, outline=ink)
    d.line([*poly, poly[0]], fill=ink, width=4, joint="curve")

    # 4 道放射闪光线（对角 45°/135°/225°/315°）
    for deg in (38, 142, 218, 322):
        rad = math.radians(deg)
        p_a = (cx + (r_out + 7) * math.cos(rad), cy + (r_out + 7) * math.sin(rad))
        p_b = (cx + (r_out + 22) * math.cos(rad), cy + (r_out + 22) * math.sin(rad))
        d.line([p_a, p_b], fill=ink, width=6)
        d.line([p_a, p_b], fill=hex_to_rgba(PLAN_A_GOLD_HEX, 255), width=3)

    f_main, bm = fit_font(d, text, max_w=int(r_in * 1.78), max_size=32, min_size=17)
    mw, mh = bm[2] - bm[0], bm[3] - bm[1]
    if subtext.strip():
        f_sub, bs = fit_font(d, subtext.strip(), max_w=int(r_in * 1.70), max_size=17, min_size=13)
        sw, sh = bs[2] - bs[0], bs[3] - bs[1]
        d.text((cx - mw / 2 - bm[0], cy - mh - 2 - bm[1]), text, font=f_main, fill=txt_col)
        d.text((cx - sw / 2 - bs[0], cy + 6 - bs[1]), subtext.strip(), font=f_sub, fill=txt_col)
    else:
        d.text((cx - mw / 2 - bm[0], cy - mh / 2 - bm[1]), text, font=f_main, fill=txt_col)

    return _add_dual_contact_shadow(im)


def render_overlay_widget_rgba(
    item: dict[str, Any],
    *,
    seg_kind: str = "aroll_full",
    aroll_tier: str = "",
    draw_progress: float = 1.0,
) -> tuple[np.ndarray, RectPx]:
    """将单条 overlay 配置渲染为紧凑 RGBA numpy 数组与安全画布坐标 RectPx。"""
    widget = str(item.get("widget") or "speech_bubble").strip().lower()
    if widget not in VALID_WIDGETS:
        widget = "speech_bubble"
    text = str(item.get("text") or "").strip()
    subtext = str(item.get("subtext") or "").strip()
    accent = str(item.get("accent") or PLAN_A_CORAL_HEX).strip()
    anchor = str(item.get("anchor") or "right_shoulder").strip().lower()

    max_w = 316 if seg_kind == "aroll_full" else 376
    tail_side = "right" if "left" in anchor else "left"

    if widget == "speech_bubble":
        im = _render_speech_bubble(text, subtext, accent, max_w=max_w, tail_side=tail_side)
    elif widget == "check_note":
        im = _render_check_note(text, subtext, accent, max_w=max_w, draw_progress=draw_progress)
    elif widget == "hand_arrow":
        im = _render_hand_arrow(text, subtext, accent, max_w=max_w, tail_side=tail_side, draw_progress=draw_progress)
    elif widget == "stat_pill":
        im = _render_stat_pill(text, subtext, accent, max_w=max_w)
    else:
        im = _render_spark_sticker(text, subtext, accent, max_w=min(220, max_w))

    rect = compute_overlay_rect(anchor, seg_kind, im.width, im.height, aroll_tier=aroll_tier)
    if im.width != rect.w or im.height != rect.h:
        im = im.resize((rect.w, rect.h), Image.Resampling.LANCZOS)
    return np.array(im, dtype=np.uint8), rect


def render_overlay_frame_rgba(
    item: dict[str, Any],
    local_frame: int,
    total_frames: int,
    *,
    seg_kind: str = "aroll_full",
    aroll_tier: str = "",
) -> tuple[np.ndarray, RectPx]:
    """按局部帧号渲染 1080×1440 局部贴片 RGBA（用于单测验证首尾零透明及逐帧动画）。"""
    alpha, scale, draw_p = overlay_envelope(local_frame, total_frames)
    rgba, rect = render_overlay_widget_rgba(item, seg_kind=seg_kind, aroll_tier=aroll_tier, draw_progress=draw_p)
    if alpha <= 0.001 or scale <= 0.05:
        return np.zeros((rect.h, rect.w, 4), dtype=np.uint8), rect
    out = rgba.copy()
    out[:, :, 3] = np.clip(np.round(out[:, :, 3].astype(np.float32) * alpha), 0, 255).astype(np.uint8)
    return out, rect


def _is_number(val: Any) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool)


def validate_overlays_plan_data(data: Any) -> list[dict[str, Any]]:
    """严格校验 overlays.json 内容；结构非法、缺必需字段或跨条 text 重复时直接抛 ValueError。"""
    if isinstance(data, dict):
        if "items" not in data:
            raise ValueError("plan/overlays.json 缺少必需字段: items")
        items = data["items"]
    elif isinstance(data, list):
        items = data
    else:
        raise ValueError("plan/overlays.json 根节点必须为 dict(含 items) 或 list")

    if not isinstance(items, list):
        raise ValueError("plan/overlays.json 的 items 必须为 list")

    seen_texts: dict[str, int] = {}
    validated: list[dict[str, Any]] = []
    required_keys = ("seg_idx", "widget", "t_in", "t_out", "anchor", "text")

    for i, it in enumerate(items):
        if not isinstance(it, dict):
            raise ValueError(f"plan/overlays.json items[{i}] 必须为对象")
        missing = [k for k in required_keys if k not in it or it.get(k) is None]
        if missing:
            raise ValueError(f"plan/overlays.json items[{i}] 缺少必需字段: {missing}")

        seg_idx = it["seg_idx"]
        if not isinstance(seg_idx, int) or isinstance(seg_idx, bool) or seg_idx < 0:
            raise ValueError(f"plan/overlays.json items[{i}].seg_idx 非法: {seg_idx!r}")

        widget = str(it["widget"]).strip().lower()
        if widget not in VALID_WIDGETS:
            raise ValueError(f"plan/overlays.json items[{i}].widget 非法: {widget!r}")

        t_in = it["t_in"]
        t_out = it["t_out"]
        if not _is_number(t_in) or not _is_number(t_out) or float(t_out) < float(t_in):
            raise ValueError(f"plan/overlays.json items[{i}] 时间窗口非法: t_in={t_in!r}, t_out={t_out!r}")

        anchor = str(it["anchor"]).strip()
        if not anchor:
            raise ValueError(f"plan/overlays.json items[{i}].anchor 不能为空")

        text = str(it["text"]).strip()
        if not text:
            raise ValueError(f"plan/overlays.json items[{i}].text 不能为空")

        if text in seen_texts:
            raise ValueError(
                f"plan/overlays.json 存在重复 text={text!r} (items[{seen_texts[text]}] 与 items[{i}])"
            )
        seen_texts[text] = i
        validated.append(it)

    return validated


def load_overlays_plan(ep: Path) -> list[dict[str, Any]]:
    """从 `plan/overlays.json` 加载词级透明装饰计划；仅在文件不存在时返回空列表。

    若文件存在但 JSON 损坏、缺少必需字段或存在跨条重复 text，则直接抛出 ValueError。
    """
    p = Path(ep) / "plan" / "overlays.json"
    if not p.exists():
        return []
    try:
        raw_text = p.read_text(encoding="utf-8")
        data = json.loads(raw_text)
    except Exception as exc:
        raise ValueError(f"plan/overlays.json 读取或 JSON 解析失败: {exc}") from exc
    return validate_overlays_plan_data(data)


def prepare_overlay_tracks(
    ep: Path,
    stage_segs: list[dict[str, Any]],
    *,
    fps: int = 30,
) -> list[dict[str, Any]]:
    """预烘焙所有 overlay 贴片并对齐到安全帧区间（避开段边转场），供 M08 逐帧亚毫秒级混合。"""
    raw_items = load_overlays_plan(ep)
    if not raw_items:
        return []

    seg_by_idx = {int(st["idx"]): st for st in stage_segs}
    tracks: list[dict[str, Any]] = []

    for item in raw_items:
        seg_idx = int(item.get("seg_idx", -1))
        st = seg_by_idx.get(seg_idx)
        if st is None:
            continue
        seg_kind = str(st.get("kind") or "")
        if seg_kind == "aroll_full":
            import re as _re
            ov_txt = "".join(_re.findall(r"[\u4e00-\u9fff]+", str(item.get("text") or "")))
            lbl_txt = "".join(_re.findall(r"[\u4e00-\u9fff]+", str(st.get("sticker_label") or "")))
            dup_hit = any(
                ov_txt[p : p + 2] in lbl_txt
                for p in range(max(0, len(ov_txt) - 1))
                if len(ov_txt[p : p + 2]) == 2
            ) if (len(ov_txt) >= 2 and len(lbl_txt) >= 2) else False
            if dup_hit:
                # 防止气泡贴纸与同段背景大字/标题重复出现同一词组
                print(f"[overlays] skip redundant overlay on seg={seg_idx}: text={item.get('text')!r} overlaps sticker_label={st.get('sticker_label')!r}")
                continue
        if seg_kind not in ("aroll_full", "broll"):
            continue

        f_seg_s = int(st["f_start"]) + 5
        f_seg_e = int(st["f_end"]) - 5
        if f_seg_e - f_seg_s < 16:
            continue

        f_in = max(f_seg_s, int(round(float(item.get("t_in", 0.0)) * fps)))
        f_out = min(f_seg_e, int(round(float(item.get("t_out", 0.0)) * fps)))
        if f_out - f_in < 14:
            # 自适应回落到段内中段窗口，保证至少 0.6s 清晰停留
            f_in = f_seg_s + 3
            f_out = min(f_seg_e, f_in + max(24, int((f_seg_e - f_seg_s) * 0.65)))
        if f_out - f_in < 12:
            continue

        widget = str(item.get("widget") or "speech_bubble").strip().lower()
        aroll_tier = str((st.get("studio_meta") or {}).get("tier") or "") if seg_kind == "aroll_full" else ""
        # 静态贴片只烘焙 1 张；描边动画（check_note / hand_arrow）预烘焙 6 档描边帧
        if widget in ("check_note", "hand_arrow"):
            stages: list[tuple[np.ndarray, np.ndarray]] = []
            rect_ref: RectPx | None = None
            for step in range(6):
                dp = (step + 1) / 6.0
                rgba, rect = render_overlay_widget_rgba(
                    item, seg_kind=seg_kind, aroll_tier=aroll_tier, draw_progress=dp
                )
                rect_ref = rect
                bgr = rgba[:, :, :3][:, :, ::-1].astype(np.float32)
                al = (rgba[:, :, 3].astype(np.float32) / 255.0)[:, :, None]
                stages.append((bgr, al))
            assert rect_ref is not None
        else:
            rgba, rect_ref = render_overlay_widget_rgba(
                item, seg_kind=seg_kind, aroll_tier=aroll_tier, draw_progress=1.0
            )
            bgr = rgba[:, :, :3][:, :, ::-1].astype(np.float32)
            al = (rgba[:, :, 3].astype(np.float32) / 255.0)[:, :, None]
            stages = [(bgr, al)]

        if validate_overlay_safezone(rect_ref, seg_kind, aroll_tier=aroll_tier):
            continue

        tracks.append(
            {
                "seg_idx": seg_idx,
                "seg_kind": seg_kind,
                "widget": widget,
                "f_in": f_in,
                "f_out": f_out,
                "rect": rect_ref,
                "stages": stages,
                "text": str(item.get("text") or ""),
                "anchor": str(item.get("anchor") or ""),
            }
        )

    return tracks


def composite_overlays_at_frame(
    frame_f: np.ndarray,
    gf: int,
    tracks: list[dict[str, Any]],
) -> None:
    """在 Plane-2B 上就地叠加当前帧活跃的弹性透明小件（支持 uint8 或 float32 BGR 画布）。"""
    if not tracks:
        return
    h, w = frame_f.shape[:2]
    is_u8 = frame_f.dtype == np.uint8

    for tr in tracks:
        f_in = int(tr["f_in"])
        f_out = int(tr["f_out"])
        if not (f_in <= gf < f_out):
            continue
        local_f = gf - f_in
        total_f = f_out - f_in
        alpha, scale, draw_p = overlay_envelope(local_f, total_f)
        if alpha <= 0.005 or scale <= 0.05:
            continue

        stages = tr["stages"]
        s_idx = min(len(stages) - 1, max(0, int(round(draw_p * (len(stages) - 1)))))
        bgr, al = stages[s_idx]
        rect: RectPx = tr["rect"]
        cx = rect.x + rect.w * 0.5
        cy = rect.y + rect.h * 0.5

        if abs(scale - 1.0) < 1e-3:
            al_eff = al * alpha
            roi = frame_f[rect.y : rect.bottom, rect.x : rect.right]
            blended = (roi.astype(np.float32) if is_u8 else roi) * (1.0 - al_eff) + bgr * al_eff
            frame_f[rect.y : rect.bottom, rect.x : rect.right] = (
                np.clip(np.rint(blended), 0.0, 255.0).astype(np.uint8) if is_u8 else blended
            )
        else:
            sw = max(8, int(round(rect.w * scale)))
            sh = max(8, int(round(rect.h * scale)))
            x0 = int(round(cx - sw * 0.5))
            y0 = int(round(cy - sh * 0.5))
            bgr_s = cv2.resize(bgr, (sw, sh), interpolation=cv2.INTER_LINEAR)
            al_s = cv2.resize(al[:, :, 0], (sw, sh), interpolation=cv2.INTER_LINEAR)[:, :, None] * alpha
            sy0, dy0 = max(0, -y0), max(0, y0)
            sy1, dy1 = min(sh, h - y0), min(h, y0 + sh)
            sx0, dx0 = max(0, -x0), max(0, x0)
            sx1, dx1 = min(sw, w - x0), min(w, x0 + sw)
            if dx1 > dx0 and dy1 > dy0:
                roi = frame_f[dy0:dy1, dx0:dx1]
                al_crop = al_s[sy0:sy1, sx0:sx1]
                blended = (roi.astype(np.float32) if is_u8 else roi) * (1.0 - al_crop) + bgr_s[sy0:sy1, sx0:sx1] * al_crop
                frame_f[dy0:dy1, dx0:dx1] = (
                    np.clip(np.rint(blended), 0.0, 255.0).astype(np.uint8) if is_u8 else blended
                )
