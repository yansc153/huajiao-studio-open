"""方案 A 舞台几何与派生色板唯一真相源（SSOT）。

职责：
1. 统一画布尺寸、安全区 `SAFE_ZONE_3X4`、圆窗 `CIRCLE_PIP_3X4` 与字幕带 `SUBTITLE_BAND_3X4` 坐标定义。
2. 从 `shared/palette.json` 唯一色板动态派生纸面高光、暗纸底与细线色值，杜绝跨模块硬编码 hex 漂移。
3. 本模块仅依赖 `shared.contract`，彻底打破 `m09_qc.constants ↔ m08_compose.stage ↔ m06_plan` 循环依赖。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from shared.contract import palette


@dataclass(frozen=True)
class RectPx:
    """像素矩形区域 (x, y, w, h)。"""

    x: int
    y: int
    w: int
    h: int

    @property
    def right(self) -> int:
        return self.x + self.w

    @property
    def bottom(self) -> int:
        return self.y + self.h

    def as_list(self) -> list[int]:
        return [self.x, self.y, self.w, self.h]

    def as_tuple(self) -> tuple[int, int, int, int]:
        return (self.x, self.y, self.w, self.h)


CANVAS_3X4: tuple[int, int] = (1080, 1440)
CANVAS_9X16: tuple[int, int] = (1080, 1920)
BURNED_SUB_DEFAULT_CROP_RATIO: float = 0.16
MAX_BURNED_SUB_CROP_RATIO: float = 0.22

# 3:4 (1080x1440) 零碰撞安全区（B 区底边 832 高于圆窗顶边 848 留 16px 缓冲）
EYEBROW_BAND_3X4 = RectPx(56, 52, 954, 76)
B_ZONE_3X4 = RectPx(24, 148, 1032, 684)
CIRCLE_PIP_3X4 = RectPx(56, 848, 224, 224)
# PiP 跨镜避让安全位（均距安全框 (58, 148, 960, 1080) 内缩 >=16px）
CIRCLE_PIP_BOTTOM_LEFT_3X4 = RectPx(76, 836, 224, 224)
CIRCLE_PIP_TOP_RIGHT_3X4 = RectPx(718, 168, 224, 224)
CIRCLE_PIP_BOTTOM_RIGHT_3X4 = RectPx(718, 836, 224, 224)
PIP_CORNER_RECTS_3X4: dict[str, RectPx] = {
    "bottom_left": CIRCLE_PIP_BOTTOM_LEFT_3X4,
    "top_right": CIRCLE_PIP_TOP_RIGHT_3X4,
    "bottom_right": CIRCLE_PIP_BOTTOM_RIGHT_3X4,
}
SUBTITLE_BAND_3X4 = RectPx(64, 1136, 952, 72)
CONTENT_SAFE_BOX_3X4 = RectPx(58, 148, 960, 1080)

SAFE_ZONE_3X4: dict[str, Any] = {
    "canvas": CANVAS_3X4,
    "eyebrow_band": EYEBROW_BAND_3X4,
    "b_zone": B_ZONE_3X4,
    "circle_pip": CIRCLE_PIP_3X4,
    "pip_corners": PIP_CORNER_RECTS_3X4,
    "subtitle_band": SUBTITLE_BAND_3X4,
    "content_box": CONTENT_SAFE_BOX_3X4,
}

DEFAULT_CANVAS_3X4: tuple[int, int] = CANVAS_3X4
DEFAULT_PIP_RECT_3X4: tuple[int, int, int, int] = CIRCLE_PIP_3X4.as_tuple()
DEFAULT_SUBTITLE_BAND_3X4: tuple[int, int, int, int] = SUBTITLE_BAND_3X4.as_tuple()


def hex_to_rgba(color: str, alpha: int = 255) -> tuple[int, int, int, int]:
    """十六进制颜色转 RGBA 元组。"""
    c = color.strip().lstrip("#")
    if len(c) == 6:
        return (int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16), alpha)
    if len(c) == 8:
        return (int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16), int(c[6:8], 16))
    return (255, 255, 255, alpha)


def rgb_to_hex(r: int, g: int, b: int) -> str:
    """RGB 分量转大写 6 位十六进制色值。"""
    return f"#{max(0, min(255, int(r))):02X}{max(0, min(255, int(g))):02X}{max(0, min(255, int(b))):02X}"


def shift_hex_rgb(base_hex: str, dr: int, dg: int, db: int) -> str:
    """基于权威色板基色按 RGB 偏移派生同色系明暗色值（不写死外部 hex literal）。"""
    r, g, b, _ = hex_to_rgba(base_hex, 255)
    return rgb_to_hex(r + dr, g + dg, b + db)


def derive_plan_a_palette(pal: dict[str, str] | None = None) -> dict[str, str]:
    """从 `shared/palette.json` 构造完整方案 A 舞台色表（零硬编码 hex）。"""
    p = pal if pal is not None else palette()
    paper = str(p["paper"]).upper()
    return {
        "blue": str(p["blue"]).upper(),
        "paper": paper,
        "paper_hi": shift_hex_rgb(paper, 13, 14, 17),
        "paper_soft": shift_hex_rgb(paper, -10, -12, -14),
        "hairline": shift_hex_rgb(paper, -34, -38, -42),
        "dark": str(p["dark"]).upper(),
        "coral": str(p["coral"]).upper(),
        "gold": str(p["amber"]).upper(),
        "ink": str(p["ink"]).upper(),
        "ring_white": rgb_to_hex(255, 255, 255),
    }


__all__ = [
    "RectPx",
    "CANVAS_3X4",
    "CANVAS_9X16",
    "BURNED_SUB_DEFAULT_CROP_RATIO",
    "MAX_BURNED_SUB_CROP_RATIO",
    "EYEBROW_BAND_3X4",
    "B_ZONE_3X4",
    "CIRCLE_PIP_3X4",
    "CIRCLE_PIP_BOTTOM_LEFT_3X4",
    "CIRCLE_PIP_TOP_RIGHT_3X4",
    "CIRCLE_PIP_BOTTOM_RIGHT_3X4",
    "PIP_CORNER_RECTS_3X4",
    "SUBTITLE_BAND_3X4",
    "CONTENT_SAFE_BOX_3X4",
    "SAFE_ZONE_3X4",
    "DEFAULT_CANVAS_3X4",
    "DEFAULT_PIP_RECT_3X4",
    "DEFAULT_SUBTITLE_BAND_3X4",
    "hex_to_rgba",
    "rgb_to_hex",
    "shift_hex_rgb",
    "derive_plan_a_palette",
]
