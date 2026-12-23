"""舞台几何、暖白纸背景模板、圆窗遮罩与编码器检测。

旧代码出处：
- `_skills/huajiao-studio/scripts/studio_contract.py`: RectPx, SAFE_ZONE_3X4, V7_* 色板常量
- `_skills/huajiao-studio/scripts/visual_stage.py`:
  hex_to_rgba, load_font, detect_video_encoder, build_obsidian_stage_templates,
  render_avatar_circle_assets
"""
from __future__ import annotations

import os
import subprocess
import threading
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from shared.contract import paths
from shared.geometry import (
    B_ZONE_3X4,
    BURNED_SUB_DEFAULT_CROP_RATIO,
    CANVAS_3X4,
    CANVAS_9X16,
    CIRCLE_PIP_3X4,
    CIRCLE_PIP_BOTTOM_LEFT_3X4,
    CIRCLE_PIP_BOTTOM_RIGHT_3X4,
    CIRCLE_PIP_TOP_RIGHT_3X4,
    EYEBROW_BAND_3X4,
    MAX_BURNED_SUB_CROP_RATIO,
    PIP_CORNER_RECTS_3X4,
    SAFE_ZONE_3X4,
    SUBTITLE_BAND_3X4,
    RectPx,
    derive_plan_a_palette,
    hex_to_rgba,
)

# 方案 A 四色油墨舞台色板（100% 源自 shared/palette.json，零硬编码 hex）
_PLAN_A_PAL = derive_plan_a_palette()
PLAN_A_BLUE_HEX = _PLAN_A_PAL["blue"]
PLAN_A_PAPER_HEX = _PLAN_A_PAL["paper"]
PLAN_A_PAPER_HI_HEX = _PLAN_A_PAL["paper_hi"]
PLAN_A_PAPER_SOFT_HEX = _PLAN_A_PAL["paper_soft"]
PLAN_A_HAIRLINE_HEX = _PLAN_A_PAL["hairline"]
PLAN_A_DARK_HEX = _PLAN_A_PAL["dark"]
PLAN_A_CORAL_HEX = _PLAN_A_PAL["coral"]
PLAN_A_GOLD_HEX = _PLAN_A_PAL["gold"]
PLAN_A_INK_HEX = _PLAN_A_PAL["ink"]
PLAN_A_RING_WHITE_HEX = _PLAN_A_PAL["ring_white"]

# 兼容 subtitles.py 仍在引用的旧导出常量名（映射到方案 A）
V7_PAPER_BG_HEX = PLAN_A_PAPER_HEX
V7_CORAL_LIGHT_HEX = PLAN_A_GOLD_HEX

_ENCODER_LOCK = threading.Lock()
_ASSET_GEN_LOCK = threading.Lock()
_HW_ENCODER_CACHE: list[str] | None = None
_HW_HQ_ENCODER_CACHE: list[str] | None = None
_HW_MASTER_ENCODER_CACHE: list[str] | None = None


def _atomic_save_png(im: Image.Image, target: Path) -> None:
    """并发安全原子写 PNG（同目录临时文件 + os.replace）。"""
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.parent / f".{target.stem}.tmp.{os.getpid()}.{threading.get_ident()}.png"
    try:
        im.save(tmp, format="PNG")
        os.replace(tmp, target)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def load_font(size: int = 42, kind: str = "headline") -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    """从 paths()['fonts_dir'] 加载中文字体。出处：visual_stage.py:load_font。"""
    fonts_dir = Path(paths()["fonts_dir"])
    if kind == "mono":
        candidates = [
            fonts_dir / "DIN2014-ExtraBold.otf",
            fonts_dir / "Alibaba-PuHuiTi-Heavy.ttf",
        ]
    else:
        candidates = [
            fonts_dir / "Alibaba-PuHuiTi-Heavy.ttf",
            fonts_dir / "Alibaba-PuHuiTi-Bold.ttf",
            fonts_dir / "NotoSansSC.ttf",
        ]
    for fp in candidates:
        if fp.exists():
            try:
                return ImageFont.truetype(str(fp), size=size)
            except OSError:
                continue
    return ImageFont.load_default()


def detect_video_encoder() -> list[str]:
    """检测本机 h264_videotoolbox 硬件编码器，不可用则回退 libx264（线程安全缓存）。"""
    global _HW_ENCODER_CACHE
    with _ENCODER_LOCK:
        if _HW_ENCODER_CACHE is not None:
            return list(_HW_ENCODER_CACHE)
    found: list[str] | None = None
    try:
        proc = subprocess.run(
            [
                "ffmpeg",
                "-hide_banner",
                "-loglevel",
                "error",
                "-y",
                "-f",
                "lavfi",
                "-i",
                f"color=c={PLAN_A_PAPER_HEX}:s=320x240:r=30:d=0.1",
                "-c:v",
                "h264_videotoolbox",
                "-q:v",
                "65",
                "-allow_sw",
                "1",
                "-pix_fmt",
                "yuv420p",
                "-f",
                "null",
                "-",
            ],
            capture_output=True,
            text=True,
            timeout=15,
        )
        if proc.returncode == 0:
            found = ["-c:v", "h264_videotoolbox", "-q:v", "65", "-allow_sw", "1", "-pix_fmt", "yuv420p"]
    except Exception:
        pass
    if found is None:
        found = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p"]
    with _ENCODER_LOCK:
        _HW_ENCODER_CACHE = found
        return list(_HW_ENCODER_CACHE)


def detect_high_quality_encoder() -> list[str]:
    """高码率近无损编码器（Plane 1 舞台中间片，减少多代压缩涂抹）。"""
    global _HW_HQ_ENCODER_CACHE
    with _ENCODER_LOCK:
        if _HW_HQ_ENCODER_CACHE is not None:
            return list(_HW_HQ_ENCODER_CACHE)
    base = detect_video_encoder()
    if "h264_videotoolbox" in base:
        found = ["-c:v", "h264_videotoolbox", "-b:v", "12M", "-allow_sw", "1", "-pix_fmt", "yuv420p"]
    else:
        found = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "14", "-pix_fmt", "yuv420p"]
    with _ENCODER_LOCK:
        _HW_HQ_ENCODER_CACHE = found
        return list(_HW_HQ_ENCODER_CACHE)


def detect_master_video_encoder() -> list[str]:
    """主成片（final_3x4 / final_9x16）编码参数：优先 VideoToolbox 硬编，严守 M09 <=9.5 Mbps 上限。"""
    global _HW_MASTER_ENCODER_CACHE
    with _ENCODER_LOCK:
        if _HW_MASTER_ENCODER_CACHE is not None:
            return list(_HW_MASTER_ENCODER_CACHE)
    base = detect_video_encoder()
    if "h264_videotoolbox" in base:
        found = [
            "-c:v", "h264_videotoolbox",
            "-b:v", "5800k", "-maxrate", "8500k", "-bufsize", "16000k",
            "-allow_sw", "1",
            "-pix_fmt", "yuv420p",
        ]
    else:
        found = [
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "19",
            "-maxrate", "8500k", "-bufsize", "16000k",
            "-pix_fmt", "yuv420p",
        ]
    with _ENCODER_LOCK:
        _HW_MASTER_ENCODER_CACHE = found
        return list(_HW_MASTER_ENCODER_CACHE)


def build_plan_a_stage_bg(
    cache_dir: Path,
    width: int = 1080,
    height: int = 1440,
    chassis: str = "dark",
    header_tag: str = "",
) -> Path:
    """预烘焙方案 A 轻柔边角舞台背景（v2 双平面净版：0.88–0.92 轻柔明暗过渡、不烘死静止噪点与死黑框）。"""
    cache_dir.mkdir(parents=True, exist_ok=True)
    safe_tag = "".join(ch for ch in (header_tag or "") if ch.isalnum() or "\u4e00" <= ch <= "\u9fff")[:18]
    tag_suffix = f"_{safe_tag}" if safe_tag else ""
    bg_path = cache_dir / f"planA_v2_{chassis}_bg_{width}x{height}{tag_suffix}.png"
    if bg_path.exists():
        return bg_path

    with _ASSET_GEN_LOCK:
        if bg_path.exists():
            return bg_path

        # 轻柔 0.88–0.92 四角/中心亮度比，彻底消除 v1 A-roll 0.205 重压黑框；统一动态印刷颗粒留给 Plane 2
        pal_map = {
            "dark": (np.array([33.0, 33.0, 31.0], dtype=np.float32), np.array([38.0, 38.0, 35.0], dtype=np.float32)),
            "blue": (np.array([38.0, 68.0, 122.0], dtype=np.float32), np.array([45.0, 79.0, 140.0], dtype=np.float32)),
            "paper": (np.array([214.0, 204.0, 184.0], dtype=np.float32), np.array([224.0, 215.0, 196.0], dtype=np.float32)),
        }
        outer_rgb, peak_rgb = pal_map.get(chassis, pal_map["dark"])

        yy, xx = np.mgrid[0:height, 0:width].astype(np.float32)
        cx, cy = width * 0.5, height * 0.38
        dist = np.sqrt(((xx - cx) / (width * 0.92)) ** 2 + ((yy - cy) / (height * 0.78)) ** 2)
        glow = np.clip(1.0 - dist * 0.65, 0.0, 1.0) ** 1.15

        rgb = outer_rgb[None, None, :] + glow[:, :, None] * (peak_rgb - outer_rgb)[None, None, :]
        arr = np.clip(np.round(rgb), 0, 255).astype(np.uint8)
        im = Image.fromarray(arr)

        if header_tag and height == 1440:
            dr = ImageDraw.Draw(im)
            ink_col = (27, 26, 24) if chassis == "paper" else (234, 226, 209)
            line_col = (187, 174, 150) if chassis == "paper" else (221, 212, 192)
            coral_col = (207, 98, 59)
            f_tag = load_font(size=24, kind="headline")
            dr.ellipse((56, 54, 70, 68), fill=coral_col)
            dr.text((84, 48), header_tag, font=f_tag, fill=ink_col)
            bb = dr.textbbox((84, 48), header_tag, font=f_tag)
            lx0 = min(920, bb[2] + 20)
            if lx0 < 980:
                dr.line([(lx0, 62), (980, 62)], fill=line_col, width=2)

        _atomic_save_png(im, bg_path)
    return bg_path


def build_warm_paper_stage_bg(cache_dir: Path, width: int = 1080, height: int = 1440) -> Path:
    """兼容旧接口名，默认输出方案 A 旧报米颗粒舞台背景（零刺眼纯白）。"""
    return build_plan_a_stage_bg(cache_dir, width=width, height=height, chassis="paper")


def build_shoulder_sticker_overlay(
    out_path: Path,
    label: str,
    illus_path: Path | None = None,
    kicker: str = "FIELD NOTE",
    canvas_w: int = 1080,
    canvas_h: int = 1440,
) -> Path:
    """为 aroll_full 真人全屏段落生成方案 A 左上肩头复古贴纸（旧报米纸条 + 普鲁士蓝顶栏 + 版画徽章，不压脸）。"""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    card_w, card_h = 336, 152
    card = Image.new("RGBA", (card_w, card_h), (0, 0, 0, 0))
    dr = ImageDraw.Draw(card)
    # 复古纸卡底 + 炭黑硬边
    dr.rounded_rectangle((0, 0, card_w - 1, card_h - 1), radius=12, fill=(221, 212, 192, 246), outline=(27, 26, 24, 255), width=3)
    # 普鲁士蓝顶栏
    dr.rounded_rectangle((3, 3, card_w - 4, 38), radius=9, fill=(43, 77, 138, 255))
    dr.rectangle((3, 24, card_w - 4, 38), fill=(43, 77, 138, 255))
    f_k = load_font(size=18, kind="mono")
    dr.ellipse((14, 15, 24, 25), fill=(207, 98, 59, 255))
    dr.text((32, 10), kicker[:14], font=f_k, fill=(234, 226, 209, 255))

    txt_x = 18
    if illus_path and illus_path.is_file():
        with Image.open(illus_path) as iim:
            iim = iim.convert("RGBA")
            iim.thumbnail((94, 94), Image.Resampling.LANCZOS)
            card.paste(iim, (14, 48 + (94 - iim.height) // 2), iim)
            txt_x = 116

    f_lbl = load_font(size=34, kind="headline")
    lbl_s = (label or "核心观点").strip()[:8]
    while len(lbl_s) > 2:
        bb = dr.textbbox((0, 0), lbl_s, font=f_lbl)
        if bb[2] - bb[0] <= (card_w - txt_x - 14):
            break
        f_lbl = load_font(size=max(22, f_lbl.size - 2), kind="headline")
        if f_lbl.size <= 22:
            break
    bb = dr.textbbox((0, 0), lbl_s, font=f_lbl)
    ty = 46 + max(0, (96 - (bb[3] - bb[1])) // 2) - bb[1]
    dr.text((txt_x, ty), lbl_s, font=f_lbl, fill=(27, 26, 24, 255))
    # 朱红底饰细线
    dr.rectangle((txt_x, card_h - 18, card_w - 20, card_h - 13), fill=(207, 98, 59, 255))

    # 轻微倾斜 -2.5° 并贴到全画幅左上肩头安全区（绝不遮挡面部与居中脸区）
    rot_card = card.rotate(2.5, expand=True, resample=Image.Resampling.BICUBIC)
    canvas = Image.new("RGBA", (canvas_w, canvas_h), (0, 0, 0, 0))
    # 柔和投影
    sh = Image.new("RGBA", rot_card.size, (0, 0, 0, 0))
    sh_alpha = rot_card.getchannel("A").point(lambda a: int(a * 0.32))
    sh.paste((24, 24, 22, 255), (0, 0), sh_alpha)
    sh = sh.filter(ImageFilter.GaussianBlur(radius=6))
    canvas.alpha_composite(sh, (42, 62))
    canvas.alpha_composite(rot_card, (36, 54))
    canvas.save(out_path)
    return out_path


def build_rounded_window_assets(
    cache_dir: Path,
    rect: RectPx,
    canvas_w: int = 1080,
    canvas_h: int = 1440,
    radius: int = 20,
) -> tuple[Path, Path]:
    """为暖白纸舞台上的主画面窗口生成圆角 alpha 遮罩和柔和投影/细边叠加层。

    出处：visual_stage.py:build_aroll_medium_stage_templates。
    """
    cache_dir.mkdir(parents=True, exist_ok=True)
    tag = f"{rect.x}_{rect.y}_{rect.w}x{rect.h}_r{radius}"
    mask_path = cache_dir / f"win_mask_{tag}.png"
    bevel_path = cache_dir / f"win_bevel_{tag}.png"

    if mask_path.exists() and bevel_path.exists():
        return mask_path, bevel_path

    with _ASSET_GEN_LOCK:
        if not mask_path.exists():
            ss = 2
            mk = Image.new("L", (rect.w * ss, rect.h * ss), 0)
            ImageDraw.Draw(mk).rounded_rectangle(
                (0, 0, rect.w * ss - 1, rect.h * ss - 1), radius=radius * ss, fill=255
            )
            _atomic_save_png(mk.resize((rect.w, rect.h), Image.Resampling.LANCZOS), mask_path)

        if not bevel_path.exists():
            ov = Image.new("RGBA", (canvas_w, canvas_h), (0, 0, 0, 0))
            sh = Image.new("RGBA", (canvas_w, canvas_h), (0, 0, 0, 0))
            ImageDraw.Draw(sh).rounded_rectangle(
                (rect.x - 2, rect.y + 8, rect.right + 2, rect.bottom + 12),
                radius=radius + 2,
                fill=(20, 20, 19, 48),
            )
            sh = sh.filter(ImageFilter.GaussianBlur(radius=14))
            win_mk = Image.open(mask_path).convert("L")
            sh_alpha = sh.getchannel("A")
            sh_alpha.paste(Image.new("L", (rect.w, rect.h), 0), (rect.x, rect.y), win_mk)
            sh.putalpha(sh_alpha)
            ov = Image.alpha_composite(ov, sh)
            dr = ImageDraw.Draw(ov)
            dr.rounded_rectangle(
                (rect.x, rect.y, rect.right - 1, rect.bottom - 1),
                radius=radius,
                outline=(230, 223, 216, 220),
                width=2,
            )
            _atomic_save_png(ov, bevel_path)

    return mask_path, bevel_path


def render_avatar_circle_assets(
    cache_dir: Path,
    diameter: int,
    border_px: int = 6,
    border_color: str = PLAN_A_RING_WHITE_HEX,
) -> tuple[Path, Path]:
    """生成抗锯齿 1:1 圆形遮罩和 6px 纯白硬边（带柔和外投影）。

    出处：visual_stage.py:render_avatar_circle_assets。
    """
    cache_dir.mkdir(parents=True, exist_ok=True)
    tag = f"circle_{diameter}_{border_px}px"
    mask_path = cache_dir / f"mask_{tag}.png"
    ring_path = cache_dir / f"ring_{tag}.png"
    if mask_path.exists() and ring_path.exists():
        return mask_path, ring_path

    with _ASSET_GEN_LOCK:
        if mask_path.exists() and ring_path.exists():
            return mask_path, ring_path
        ss = 2
        s = diameter * ss
        bp = border_px * ss
        pad = 12 * ss

        mk = Image.new("L", (s, s), 0)
        ImageDraw.Draw(mk).ellipse((bp // 2, bp // 2, s - bp // 2 - 1, s - bp // 2 - 1), fill=255)
        _atomic_save_png(mk.resize((diameter, diameter), Image.Resampling.LANCZOS), mask_path)

        ring_big = Image.new("RGBA", (s + pad * 2, s + pad * 2), (0, 0, 0, 0))
        sh = Image.new("RGBA", ring_big.size, (0, 0, 0, 0))
        ImageDraw.Draw(sh).ellipse(
            (pad, pad + 6 * ss, pad + s - 1, pad + s + 6 * ss - 1),
            fill=(0, 0, 0, 80),
        )
        sh = sh.filter(ImageFilter.GaussianBlur(radius=10 * ss))
        # 镂空圆内投影，绝不压暗人脸
        inner_mk = Image.new("L", ring_big.size, 0)
        ImageDraw.Draw(inner_mk).ellipse((pad + bp, pad + bp, pad + s - bp - 1, pad + s - bp - 1), fill=255)
        sh_a = sh.getchannel("A")
        sh_a.paste(Image.new("L", ring_big.size, 0), (0, 0), inner_mk)
        sh.putalpha(sh_a)
        ring_big = Image.alpha_composite(ring_big, sh)

        ImageDraw.Draw(ring_big).ellipse(
            (pad + bp // 2, pad + bp // 2, pad + s - bp // 2 - 1, pad + s - bp // 2 - 1),
            outline=hex_to_rgba(border_color, 255),
            width=bp,
        )
        _atomic_save_png(
            ring_big.resize((diameter + (pad // ss) * 2, diameter + (pad // ss) * 2), Image.Resampling.LANCZOS),
            ring_path,
        )
    return mask_path, ring_path


def _even(n: float, minimum: int = 2) -> int:
    v = max(minimum, int(round(n)))
    return v - (v % 2) if v > minimum else minimum


def _fit_top_biased(
    keep_w: int,
    keep_h: int,
    crop_x: int,
    crop_y: int,
    zone: RectPx,
) -> tuple[list[int], list[int]]:
    """把源裁切等比放进 B 区，顶边对齐，底边停在圆窗和字幕之上。"""
    max_bottom = min(zone.bottom, CIRCLE_PIP_3X4.y - 16, SUBTITLE_BAND_3X4.y - 8)
    max_h = max(32, max_bottom - zone.y)
    max_w = zone.w
    scale = min(max_w / float(keep_w), max_h / float(keep_h))
    dst_w = min(max_w, _even(keep_w * scale))
    dst_h = min(max_h, _even(keep_h * scale))
    if dst_w > max_w:
        dst_w = max_w - (max_w % 2)
    if dst_h > max_h:
        dst_h = max_h - (max_h % 2)
    # 偶数取整后若又撑破宽高比，按较短边回缩
    if keep_h > 0 and dst_w / float(dst_h) > (keep_w / float(keep_h)) * 1.02:
        dst_w = min(dst_w, _even(keep_w * (dst_h / float(keep_h))))
    elif keep_w > 0 and dst_h / float(dst_w) > (keep_h / float(keep_w)) * 1.02:
        dst_h = min(dst_h, _even(keep_h * (dst_w / float(keep_w))))
    dst_x = zone.x + max(0, (zone.w - dst_w) // 2)
    dst_y = zone.y
    return [crop_x, crop_y, keep_w, keep_h], [dst_x, dst_y, dst_w, dst_h]


def compute_broll_geometry(
    src_w: int,
    src_h: int,
    crop_bottom_ratio: float = 0.0,
) -> tuple[list[int], list[int], bool]:
    """计算原片 B-roll 在 1080x1440 方案 A 舞台上的 src_crop 和 main_rect。

    恢复 crop_bottom_ratio 裁底逻辑：当素材带外源烧录硬字幕（has_burned_subs=True）时，
    按 crop_bottom_ratio（上限 MAX_BURNED_SUB_CROP_RATIO=0.22）干净裁除底部字幕条；
    无硬字幕素材保持整帧原比例显示，且整体停在左下圆窗 (y=848) 之上 16px。
    返回 (src_crop [cx, cy, cw, ch], main_rect [x, y, w, h], is_landscape)。
    """
    ratio = max(0.0, min(MAX_BURNED_SUB_CROP_RATIO, float(crop_bottom_ratio or 0.0)))
    usable_w = max(32, min(src_w, _even(src_w)))
    usable_h = max(32, min(src_h, _even(src_h * (1.0 - ratio))))
    top_margin = 104  # 留出方案 A 顶部杂志标头空间
    safe_bottom = min(CIRCLE_PIP_3X4.y - 16, SUBTITLE_BAND_3X4.y - 8)  # 832
    avail_h = max(64, safe_bottom - top_margin)
    src_crop = [0, 0, usable_w, usable_h]
    is_landscape = usable_w > usable_h

    if is_landscape:
        pad_x = 24
        max_w = CANVAS_3X4[0] - pad_x * 2
        dst_w = max_w - (max_w % 2)
        dst_h = _even(dst_w * usable_h / float(usable_w))
        if dst_h > avail_h:
            scale = avail_h / float(usable_h)
            dst_h = min(avail_h, _even(usable_h * scale))
            dst_w = min(max_w, _even(usable_w * scale))
        dst_x = max(0, (CANVAS_3X4[0] - dst_w) // 2)
        dst_y = top_margin + max(0, (avail_h - dst_h) // 2)
        return src_crop, [dst_x, dst_y, dst_w, dst_h], True

    scale = min((CANVAS_3X4[0] - 48) / float(usable_w), avail_h / float(usable_h))
    dst_w = min(CANVAS_3X4[0] - 48, _even(usable_w * scale))
    dst_h = min(avail_h, _even(usable_h * scale))
    if usable_h > 0 and dst_w / float(dst_h) > (usable_w / float(usable_h)) * 1.02:
        dst_w = min(dst_w, _even(usable_w * (dst_h / float(usable_h))))
    elif usable_w > 0 and dst_h / float(dst_w) > (usable_h / float(usable_w)) * 1.02:
        dst_h = min(dst_h, _even(usable_h * (dst_w / float(usable_w))))
    dst_x = max(0, (CANVAS_3X4[0] - dst_w) // 2)
    dst_y = top_margin + max(0, (avail_h - dst_h) // 2)
    return src_crop, [dst_x, dst_y, dst_w, dst_h], False

def _gray(frame: np.ndarray) -> np.ndarray:
    if frame.ndim == 3:
        return cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    return frame


def _ink_mask(frame: np.ndarray) -> np.ndarray:
    """字和徽章。深底看亮笔，浅底看暗笔，彩色块也算。"""
    gray = _gray(frame)
    med = float(np.median(gray))
    if med < 100:
        ink = gray > max(48.0, med + 36.0)
    else:
        ink = gray < min(210.0, med - 28.0)
    if frame.ndim == 3:
        hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
        color = (hsv[:, :, 1] > 80) & (hsv[:, :, 2] > 70)
        ink = ink | color
    return ink


def _content_mask(frame: np.ndarray) -> np.ndarray:
    """比纯白或纯黑底更显眼的像素，用来判断一行有没有被切断。"""
    gray = _gray(frame)
    med = float(np.median(gray))
    if med < 100:
        content = gray > max(28.0, med + 18.0)
    else:
        content = gray < min(236.0, med - 12.0)
    if frame.ndim == 3:
        hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
        content = content | ((hsv[:, :, 1] > 40) & (hsv[:, :, 2] > 60))
    return content


def _runs(busy: np.ndarray, min_len: int = 3, merge_gap: int = 4) -> list[tuple[int, int]]:
    runs: list[tuple[int, int]] = []
    start: int | None = None
    for i, flag in enumerate(busy):
        if flag and start is None:
            start = i
        elif not flag and start is not None:
            if i - start >= min_len:
                runs.append((start, i - 1))
            start = None
    if start is not None and len(busy) - start >= min_len:
        runs.append((start, len(busy) - 1))
    merged: list[tuple[int, int]] = []
    for a, b in runs:
        if merged and a - merged[-1][1] <= merge_gap:
            merged[-1] = (merged[-1][0], b)
        else:
            merged.append((a, b))
    return merged


def _bands_in_columns(mask: np.ndarray, x0: int, x1: int, min_ink: int = 8) -> list[tuple[int, int]]:
    h, w = mask.shape[:2]
    lo = max(0, min(w - 1, int(x0)))
    hi = max(lo + 1, min(w, int(x1)))
    busy = mask[:, lo:hi].sum(axis=1) >= min_ink
    return _runs(busy, min_len=3, merge_gap=2)


def _col_runs(mask: np.ndarray, y0: int, y1: int, min_ink: int = 4) -> list[tuple[int, int]]:
    h = mask.shape[0]
    lo = max(0, min(h - 1, int(y0)))
    hi = max(lo + 1, min(h, int(y1)))
    busy = mask[lo:hi].sum(axis=0) >= min_ink
    return _runs(busy, min_len=3, merge_gap=6)


def _edge_cuts_run(runs: list[tuple[int, int]], edge: int, margin: int = 2) -> tuple[int, int] | None:
    for a, b in runs:
        if a - margin <= edge <= b + margin:
            return (a, b)
    return None


def _bottom_cuts_band(bands: list[tuple[int, int]], bottom: int) -> tuple[int, int] | None:
    """bottom 是裁切下沿，不含该行。字行必须整行在上或整行在下。"""
    for a, b in bands:
        if a < bottom <= b:
            return (a, b)
    return None


def _top_remnant(bands: list[tuple[int, int]], top: int) -> tuple[int, int] | None:
    """顶边切进一行时，这行算残行。完整标题即使贴顶也留下。"""
    heights = [b - a + 1 for a, b in bands if a > top + 2]
    typical = float(np.median(heights)) if heights else 18.0
    typical = max(12.0, typical)
    for a, b in bands:
        if a <= top + 1 and b >= top:
            visible = b - top + 1
            if visible >= max(40.0, typical) and visible >= typical * 0.9:
                continue
            if visible <= 16 or visible < typical * 0.78:
                return (a, b)
    return None


def _union_col_runs(frames: list[np.ndarray], y0: int, y1: int) -> list[tuple[int, int]]:
    width = 0
    busy: np.ndarray | None = None
    for frame in frames:
        if frame is None or getattr(frame, "size", 0) == 0:
            continue
        mask = _ink_mask(frame)
        width = mask.shape[1]
        cols = mask[max(0, y0):min(mask.shape[0], y1)].sum(axis=0) >= 4
        busy = cols if busy is None else (busy | cols)
    if busy is None:
        return []
    return _runs(busy, min_len=3, merge_gap=6)


def _clear_crop_x(
    runs: list[tuple[int, int]],
    crop_w: int,
    src_w: int,
    prefer_x: int,
) -> int | None:
    limit = src_w - crop_w
    if limit < 0:
        return None
    best: int | None = None
    for x in range(0, limit + 1, 2):
        if _edge_cuts_run(runs, x) or _edge_cuts_run(runs, x + crop_w - 1):
            continue
        if best is None or abs(x - prefer_x) < abs(best - prefer_x):
            best = x
    return best


def _best_effort_crop_x(
    runs: list[tuple[int, int]],
    crop_w: int,
    src_w: int,
    prefer_x: int,
) -> int:
    """两边不能同时落进缝时，优先保住左边的短标签和徽章。"""
    limit = max(0, src_w - crop_w)
    prefer_x = max(0, min(limit, prefer_x - prefer_x % 2))

    def score(x: int) -> tuple[int, int, int]:
        left = _edge_cuts_run(runs, x)
        right = _edge_cuts_run(runs, min(src_w - 1, x + crop_w - 1))
        cuts = int(left is not None) + int(right is not None)
        short_cut = 0
        for hit in (left, right):
            if hit is not None and hit[1] - hit[0] + 1 <= 220:
                short_cut += 1
        return (cuts, short_cut, abs(x - prefer_x))

    best = prefer_x
    best_score = score(prefer_x)
    for x in range(0, limit + 1, 2):
        cur = score(x)
        if cur < best_score:
            best = x
            best_score = cur
    if runs and runs[0][0] <= 48:
        left_score = score(0)
        if left_score[0] <= best_score[0]:
            best = 0
    left = _edge_cuts_run(runs, best)
    if left is not None and left[1] - left[0] + 1 <= 220:
        shifted = max(0, left[0] - 6)
        shifted -= shifted % 2
        if shifted + crop_w <= src_w and score(shifted)[0] <= best_score[0]:
            best = shifted
    return best


def _text_bands_in_columns(frame: np.ndarray, x0: int, x1: int) -> list[tuple[int, int]]:
    if frame is None or getattr(frame, "size", 0) == 0:
        return []
    return _bands_in_columns(_ink_mask(frame), x0, x1, min_ink=6)


def _aspect_size(crop_h: int, src_w: int) -> tuple[int, int]:
    target = B_ZONE_3X4.w / float(B_ZONE_3X4.h)
    crop_w = _even(min(src_w, max(32, int(round(crop_h * target)))))
    crop_h = min(crop_h, max(32, _even(crop_w / target)))
    crop_w = _even(min(src_w - (src_w % 2), max(32, int(round(crop_h * target)))))
    return crop_w, crop_h


def _looks_like_photo(frame: np.ndarray) -> bool:
    """实拍画面纹理铺满，不当成网页字行来裁。"""
    return float(_content_mask(frame).mean()) > 0.22


def _max_crop(src_w: int, src_h: int) -> tuple[int, int]:
    target = B_ZONE_3X4.w / float(B_ZONE_3X4.h)
    max_h = min(src_h, int(src_w / target))
    max_h = max(32, max_h - (max_h % 2))
    return _aspect_size(max_h, src_w)


def _content_columns(frame: np.ndarray, y0: int, y1: int) -> list[tuple[int, int]]:
    mask = _ink_mask(frame)
    h = mask.shape[0]
    lo = max(0, min(h - 1, int(y0)))
    hi = max(lo + 1, min(h, int(y1)))
    busy = mask[lo:hi].sum(axis=0) >= 3
    runs = _runs(busy, min_len=8, merge_gap=36)
    wide = [(a, b) for a, b in runs if b - a + 1 >= 80]
    return wide if len(wide) >= 3 else runs


def _gutter_bounds(cols: list[tuple[int, int]], i: int, j: int, src_w: int) -> tuple[int, int]:
    left = 0 if i == 0 else (cols[i - 1][1] + cols[i][0]) // 2
    right = src_w - 1 if j == len(cols) - 1 else (cols[j][1] + cols[j + 1][0]) // 2
    return left, right


def _bottom_gap(bands: list[tuple[int, int]], bottom: int, floor: int) -> int:
    hit = _bottom_cuts_band(bands, bottom)
    if hit is None:
        return bottom
    raised = max(floor, hit[0] - 2)
    return raised


def _column_crop_for_frame(frame: np.ndarray, src_w: int, src_h: int) -> list[int] | None:
    """多栏网页：窗口左右停在栏缝里，不切半个控件。"""
    cols = _content_columns(frame, 0, src_h)
    if len(cols) < 3:
        return None
    max_w, max_h = _max_crop(src_w, src_h)
    mask = _ink_mask(frame)
    best: tuple[int, int, int, int, int] | None = None
    for i in range(len(cols)):
        for j in range(i, len(cols)):
            left, right = _gutter_bounds(cols, i, j, src_w)
            span = right - left + 1
            if span < 240:
                continue
            crop_w = min(max_w, _even(span - 4))
            crop_h = _even(crop_w / (B_ZONE_3X4.w / float(B_ZONE_3X4.h)))
            if crop_h > max_h:
                crop_h = max_h
                crop_w, crop_h = _aspect_size(crop_h, src_w)
            if crop_w > span or crop_h < 32:
                continue
            x = left + max(0, (span - crop_w) // 2)
            x -= x % 2
            if x < left:
                x = left + (left % 2)
            if x + crop_w - 1 > right:
                x = max(0, right - crop_w + 1)
                x -= x % 2
            if x < 0 or x + crop_w > src_w:
                continue
            bands = _bands_in_columns(mask, x, x + crop_w, min_ink=6)
            bottom = min(src_h, crop_h)
            # 底边若切进字行，先试着把整行收进窗内；收不进就整行留在窗外。
            hit = _bottom_cuts_band(bands, bottom)
            if hit is not None and hit[1] + 3 <= src_h:
                need_h = _even(hit[1] + 4)
                need_w, need_h = _aspect_size(need_h, src_w)
                if need_w <= span and x + need_w <= src_w and x >= left and x + need_w - 1 <= right:
                    crop_w, crop_h = need_w, need_h
                    bottom = crop_h
                    bands = _bands_in_columns(mask, x, x + crop_w, min_ink=6)
            bottom = _bottom_gap(bands, min(src_h, crop_h), max(32, int(crop_h * 0.82)))
            if bottom < crop_h:
                crop_h = _even(bottom)
                crop_w, crop_h = _aspect_size(crop_h, src_w)
                if crop_w > span:
                    continue
                x = left + max(0, (span - crop_w) // 2)
                x -= x % 2
            cover = int(mask[:crop_h, x:x + crop_w].sum())
            # 丢掉最外侧窄栏，优先留下中间主表单。
            edge_penalty = 0
            if i == 0:
                edge_penalty += 1
            if j == len(cols) - 1:
                edge_penalty += 1
            score = (edge_penalty, -cover, -(j - i))
            if best is None or score < best[0]:
                best = (score, x, 0, crop_w, crop_h)
    if best is None:
        return None
    _, x, y, w, h = best
    return [int(x), int(y), int(w), int(h)]


def _cover_text_span(frame: np.ndarray, crop: list[int], src_w: int) -> list[int]:
    """单栏页面尽量把这一帧的字收进窗内。字比窗宽时，先保住左边的行首。"""
    cx, cy, cw, ch = [int(v) for v in crop]
    mask = _ink_mask(frame)
    y1 = min(mask.shape[0], cy + ch)
    cols = np.where(mask[cy:y1].sum(axis=0) >= 3)[0]
    if len(cols) == 0:
        return [cx, cy, cw, ch]
    left = int(cols.min())
    right = int(cols.max())
    if right - left + 20 <= cw:
        nx = left - 10
    else:
        nx = left - 10
    nx = max(0, min(src_w - cw, nx))
    nx -= nx % 2
    return [nx, cy, cw, ch]


def _shift_cut_label(frame: np.ndarray, crop: list[int], src_w: int) -> list[int]:
    """实拍画面上如果大字被窗边切断，就把窗挪过去把这个词收全。"""
    cx, cy, cw, ch = crop
    mask = _ink_mask(frame)
    runs = _col_runs(mask, cy, min(mask.shape[0], cy + ch))
    right = cx + cw - 1
    for a, b in runs:
        if a < right < b and 40 <= (b - a + 1) <= 820:
            need = min(src_w - cw, b + 8)
            need -= need % 2
            if 0 <= need <= src_w - cw:
                cx = need
            break
    left_hit = _edge_cuts_run(runs, cx)
    if left_hit is not None and left_hit[1] - left_hit[0] + 1 <= 220:
        cx = max(0, left_hit[0] - 6)
        cx -= cx % 2
    if cx + cw > src_w:
        cx = max(0, src_w - cw)
        cx -= cx % 2
    return [cx, cy, cw, ch]


def _finish_landscape_crop(
    frame: np.ndarray,
    crop: list[int],
    src_w: int,
    src_h: int,
) -> list[int]:
    """收尾：底边不留半行，左右边尽量停在字缝里。"""
    cx, cy, cw, ch = [int(v) for v in crop]
    mask = _ink_mask(frame)
    bands = [b for b in _bands_in_columns(mask, cx, cx + cw, min_ink=4) if b[1] - b[0] + 1 <= 80]
    bottom = min(src_h, cy + ch)
    hit = _bottom_cuts_band(bands, bottom)
    if hit is None and bottom < src_h:
        edge = mask[max(cy, bottom - 4):bottom, cx:cx + cw]
        below = mask[bottom:min(src_h, bottom + 10), cx:cx + cw]
        if edge.size and below.size and bool(edge.any()) and bool(below.any()):
            start = bottom - 1
            while start > cy and bool(mask[start, cx:cx + cw].any()):
                start -= 1
            hit = (start + 1, min(src_h - 1, bottom + 8))
    if hit is not None:
        room = hit[1] + 4
        grown_h = _even(min(src_h - cy, room - cy))
        grown_w, grown_h = _aspect_size(grown_h, src_w)
        if cy + grown_h <= src_h and grown_w <= src_w and hit[1] + 2 <= cy + grown_h and cx + grown_w <= src_w:
            # 整行能收进窗，且收进去之后底边不再切到下一行。
            nxt = [b for b in _bands_in_columns(mask, cx, cx + grown_w, min_ink=4) if b[1] - b[0] + 1 <= 80]
            if _bottom_cuts_band(nxt, cy + grown_h) is None:
                cw, ch = grown_w, grown_h
            else:
                ch = _even(max(32, hit[0] - 2 - cy))
                cw, ch = _aspect_size(ch, src_w)
        else:
            ch = _even(max(32, hit[0] - 2 - cy))
            cw, ch = _aspect_size(ch, src_w)
        if cx + cw > src_w:
            cx = max(0, src_w - cw)
            cx -= cx % 2

    runs = _word_runs_in_crop(frame, cy, min(src_h, cy + ch))
    if float(np.median(_gray(frame))) < 100:
        runs = runs + _chip_runs_in_crop(frame, cy, min(src_h, cy + ch))
    right = min(src_w - 1, cx + cw - 1)
    if runs and (_edge_cuts_run(runs, cx) or _edge_cuts_run(runs, right)):
        cleared = _clear_crop_x(runs, cw, src_w, cx)
        if cleared is not None:
            cx = cleared
        else:
            snapped = _gap_prefer_left(runs, cw, src_w, cx)
            # 左边已经贴着片源边缘时，不要再往右推，免得把片源里还在的字裁掉。
            if not (cx <= 8 and snapped > cx):
                cx = snapped
    cx -= cx % 2
    if cx + cw > src_w:
        cx = max(0, src_w - cw)
        cx -= cx % 2
    if cy + ch > src_h:
        ch = _even(src_h - cy)
        cw, ch = _aspect_size(ch, src_w)
    return [cx, cy, cw, ch]


def _chip_runs_in_crop(frame: np.ndarray, y0: int, y1: int) -> list[tuple[int, int]]:
    """深色页上的圆角按钮。字是灰的，边框也要整颗留在窗内或整颗留在窗外。"""
    gray = _gray(frame)
    lo = max(0, min(gray.shape[0] - 1, int(y0)))
    hi = max(lo + 1, min(gray.shape[0], int(y1)))
    ink = gray[lo:hi] > 36
    bands = _runs(ink.sum(axis=1) >= 8, min_len=8, merge_gap=2)
    runs: list[tuple[int, int]] = []
    for a, b in bands:
        if b - a + 1 > 90:
            continue
        row = ink[a:b + 1].sum(axis=0) >= 2
        for run in _runs(row, min_len=24, merge_gap=3):
            if 70 <= run[1] - run[0] + 1 <= 280:
                runs.append(run)
    return runs


def _word_runs_in_crop(frame: np.ndarray, y0: int, y1: int) -> list[tuple[int, int]]:
    """按行找字缝。整窗竖向相加会把上下行的字缝填死。"""
    gray = _gray(frame)
    dark = float(np.median(gray)) < 100
    ink = gray > 96 if dark else _ink_mask(frame)
    lo = max(0, min(gray.shape[0] - 1, int(y0)))
    hi = max(lo + 1, min(gray.shape[0], int(y1)))
    bands = _runs(ink[lo:hi].sum(axis=1) >= 3, min_len=2, merge_gap=2)
    runs: list[tuple[int, int]] = []
    for a, b in bands:
        row = ink[lo + a:lo + b + 1].sum(axis=0) >= 1
        for run in _runs(row, min_len=2, merge_gap=3):
            if run[1] - run[0] + 1 <= 720:
                runs.append(run)
    runs.sort()
    return runs


def _gap_prefer_left(
    runs: list[tuple[int, int]],
    crop_w: int,
    src_w: int,
    prefer_x: int,
) -> int:
    """一行比窗宽时，保住左边行首，把右边停在字缝里。"""
    limit = max(0, src_w - crop_w)
    prefer_x = max(0, min(limit, prefer_x - prefer_x % 2))
    prefer_left_cut = _edge_cuts_run(runs, prefer_x) is not None
    best = prefer_x
    best_score: tuple[int, int, int] | None = None
    for x in range(0, limit + 1, 2):
        left_cut = _edge_cuts_run(runs, x) is not None
        right_cut = _edge_cuts_run(runs, min(src_w - 1, x + crop_w - 1)) is not None
        if left_cut and not prefer_left_cut:
            continue
        score = (int(left_cut), int(right_cut), abs(x - prefer_x))
        if best_score is None or score < best_score:
            best = x
            best_score = score
    return best


def _dark_ui_chips(frame: np.ndarray) -> list[tuple[int, int]]:
    """深色网页上的圆角按钮。亮度很低，按一整排按钮来找。"""
    gray = _gray(frame)
    if float(np.median(gray)) >= 80:
        return []
    best: list[tuple[int, int]] = []
    for y0 in range(120, 280, 4):
        y1 = min(gray.shape[0], y0 + 58)
        if y1 - y0 < 36:
            break
        band = gray[y0:y1]
        busy = (band > 14).sum(axis=0) >= 3
        runs = [(a, b) for a, b in _runs(busy, min_len=64, merge_gap=8) if 64 <= b - a + 1 <= 300]
        if len(runs) > len(best):
            best = runs
    return best if len(best) >= 3 else []


def _bright_word_runs(frame: np.ndarray, y0: int, y1: int) -> list[tuple[int, int]]:
    """亮字按词切开。整条输入框边不算一个词。"""
    gray = _gray(frame)
    lo = max(0, min(gray.shape[0] - 1, int(y0)))
    hi = max(lo + 1, min(gray.shape[0], int(y1)))
    ink = gray[lo:hi] > 140
    runs: list[tuple[int, int]] = []
    for a, b in _runs(ink.sum(axis=0) >= 1, min_len=2, merge_gap=6):
        # 输入框右边线只有两三像素宽，不当成一个词。
        if 6 <= b - a + 1 <= 420:
            runs.append((a, b))
    return runs


def _prompt_word_runs(frame: np.ndarray) -> list[tuple[int, int]]:
    gray = _gray(frame)
    rows = [
        y for y in range(380, min(gray.shape[0] - 1, 560))
        if 36 < int((gray[y] > 150).sum()) < 980
    ]
    if not rows:
        return []
    return _bright_word_runs(frame, min(rows), max(rows) + 1)


def _edge_cuts_span(spans: list[tuple[int, int]], edge: int, side: str) -> bool:
    for a, b in spans:
        if side == "left" and a < edge <= b:
            return True
        if side == "right" and a <= edge < b:
            return True
    return False


def _dark_ui_present(frame: np.ndarray) -> bool:
    """深色网页：有一排按钮。片头 logo 不算。"""
    gray = _gray(frame)
    if float(np.median(gray)) >= 40:
        return False
    # 片头绿色 logo 也会被当成绿框，只认一整排按钮。
    return len(_dark_ui_chips(frame)) >= 4


def _fit_dark_ui_crop(
    frame: np.ndarray,
    crop: list[int],
    src_w: int,
    src_h: int,
) -> list[int]:
    """深色网页按整页取景：按钮、提示词和底下一行字都完整留在窗内。源片自己切掉的半行标题整行拿掉。"""
    cx, cy, cw, ch = [int(v) for v in crop]
    if frame is None or getattr(frame, "size", 0) == 0 or not _dark_ui_present(frame):
        return [cx, cy, cw, ch]
    gray = _gray(frame)

    # 源片顶边已经切掉半行标题时，把这半行整行留在窗外。
    if int((gray[0] > 70).sum()) > 160:
        title_bottom = 0
        for y in range(0, 100):
            if int((gray[y] > 70).sum()) > 16:
                title_bottom = y
            elif title_bottom and y > title_bottom + 2:
                break
        if 8 <= title_bottom <= 80:
            cy = title_bottom + 6
            cy -= cy % 2

    y0 = max(cy, 140)
    band = gray[y0:min(src_h, 1000)]
    cols = np.where((band > 22).sum(axis=0) >= 4)[0]
    title_cols = np.where((gray[cy:min(src_h, 140)] > 80).sum(axis=0) >= 2)[0]
    if len(cols) == 0 and len(title_cols) == 0:
        return [cx, cy, cw, ch]
    left = int(cols[0]) if len(cols) else int(title_cols[0])
    right = int(cols[-1]) if len(cols) else int(title_cols[-1])
    if len(title_cols):
        left = min(left, int(title_cols[0]))
        right = max(right, int(title_cols[-1]))
    # 源片左右已经切到内容时，从片源边缘起裁，不再往里切。
    left = 0 if left <= 8 else max(0, left - 12)
    right = src_w - 1 if right >= src_w - 8 else min(src_w - 1, right + 12)
    left -= left % 2
    if (right - left + 1) % 2:
        right = min(src_w - 1, right + 1)
    cw = right - left + 1
    ch = _even(src_h - cy)
    if ch < 32 or cw < 32:
        return [int(crop[0]), int(crop[1]), int(crop[2]), int(crop[3])]
    # 内容比铺满窗的裁切更窄时，仍用原来的窗宽，只把左右停在内容外面。
    aspect_w, aspect_h = _aspect_size(ch, src_w)
    if cw < aspect_w:
        extra = aspect_w - cw
        left = max(0, left - extra // 2)
        left -= left % 2
        if left + aspect_w > src_w:
            left = max(0, src_w - aspect_w)
            left -= left % 2
        cw = aspect_w
        ch = aspect_h
    return [int(left), int(cy), int(cw), int(ch)]


def safe_landscape_crop_for_frame(
    frame: np.ndarray,
    src_crop: list[int],
    src_w: int,
    src_h: int,
) -> list[int]:
    """这一帧如果顶边或底边切进半行字，就把这行整行留在窗外。左右切到字时挪进缝里。"""
    base = [int(v) for v in src_crop]
    if frame is None or getattr(frame, "size", 0) == 0:
        return base
    if _looks_like_photo(frame):
        return _shift_cut_label(frame, base, src_w)

    column_crop = _column_crop_for_frame(frame, src_w, src_h)
    cx, cy, cw, ch = column_crop if column_crop is not None else base
    if column_crop is None:
        cx, cy, cw, ch = _cover_text_span(frame, [cx, cy, cw, ch], src_w)
    cx = max(0, min(cx, max(0, src_w - cw)))
    cy = max(0, min(cy, max(0, src_h - 32)))

    guard = 0
    while guard < 8:
        bands = _text_bands_in_columns(frame, cx, cx + cw)
        remnant = _top_remnant(bands, cy)
        if remnant is None:
            break
        nxt = remnant[1] + 6
        nxt -= nxt % 2
        if nxt <= cy or nxt > 96:
            break
        cy = nxt
        guard += 1
    # 顶边还贴着上一行的底边细线时，再往下让一点。
    bands = _bands_in_columns(_content_mask(frame), cx, cx + cw, min_ink=6)
    for a, b in bands:
        if a <= cy + 2 and b - a + 1 <= 16:
            cy = b + 6
            cy -= cy % 2
            break

    bands = _text_bands_in_columns(frame, cx, cx + cw)
    bottom = min(src_h, cy + ch)
    hit = _bottom_cuts_band(bands, bottom)
    if hit is not None:
        # 能把整行收进窗内就加高，否则把这行整行留在窗外。
        grown_h = _even(min(src_h - cy, hit[1] + 4 - cy))
        grown_w, grown_h = _aspect_size(grown_h, src_w)
        if cy + grown_h <= src_h and grown_w <= src_w and column_crop is None:
            ch, cw = grown_h, grown_w
        else:
            bottom = max(cy + 32, hit[0] - 2)
            ch = _even(max(32, bottom - cy))
            cw, ch = _aspect_size(ch, src_w)

    runs = _col_runs(_ink_mask(frame), cy, min(src_h, cy + ch))
    if runs and column_crop is None:
        cleared = _clear_crop_x(runs, cw, src_w, cx)
        if cleared is not None:
            cx = cleared
        else:
            cx = _best_effort_crop_x(runs, cw, src_w, cx)
        cx, cy, cw, ch = _cover_text_span(frame, [cx, cy, cw, ch], src_w)
    cx -= cx % 2
    if cx + cw > src_w:
        cx = max(0, src_w - cw)
        cx -= cx % 2
    if cy + ch > src_h:
        ch = _even(src_h - cy)
        cw, ch = _aspect_size(ch, src_w)
    bands = _text_bands_in_columns(frame, cx, cx + cw)
    if bands:
        heights = [b - a + 1 for a, b in bands if b < src_h - 2]
        typical = float(np.median(heights)) if heights else 18.0
        last_a, last_b = bands[-1]
        if last_b >= src_h - 2 and (last_b - last_a + 1) < max(16.0, typical * 0.85) and cy + ch > last_a:
            ch = _even(max(32, last_a - 2 - cy))
            cw, ch = _aspect_size(ch, src_w)
            if column_crop is None:
                cx, cy, cw, ch = _cover_text_span(frame, [cx, cy, cw, ch], src_w)
    if cx + cw > src_w:
        cx = max(0, src_w - cw)
        cx -= cx % 2
    cx, cy, cw, ch = _finish_landscape_crop(frame, [cx, cy, cw, ch], src_w, src_h)
    cx, cy, cw, ch = _seal_landscape_crop(
        frame, [cx, cy, cw, ch], src_w, src_h, lock_x=column_crop is not None
    )
    if column_crop is None:
        cx, cy, cw, ch = _fit_dark_ui_crop(frame, [cx, cy, cw, ch], src_w, src_h)
    return [int(cx), int(cy), int(cw), int(ch)]


def _seal_text_mask(frame: np.ndarray) -> np.ndarray:
    """封边用的字模。深底去掉绿色描边，浅底留下深色字和彩色徽章。"""
    gray = _gray(frame)
    med = float(np.median(gray))
    if frame.ndim == 3:
        hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
    else:
        hsv = None
    if med < 100:
        ink = gray > 148
        if hsv is not None:
            green = (hsv[:, :, 1] > 70) & (hsv[:, :, 0] > 30) & (hsv[:, :, 0] < 100)
            ink = ink & ~green
    else:
        ink = gray < 150
        if hsv is not None:
            ink = ink | ((hsv[:, :, 1] > 70) & (hsv[:, :, 2] > 70))
    return ink


def _seal_word_runs(frame: np.ndarray, y0: int, y1: int) -> list[tuple[int, int]]:
    """按词切开。整行超过窗宽时，窗边只能停在词缝里。"""
    mask = _seal_text_mask(frame)
    lo = max(0, min(mask.shape[0] - 1, int(y0)))
    hi = max(lo + 1, min(mask.shape[0], int(y1)))
    runs: list[tuple[int, int]] = []
    for a, b in _runs(mask[lo:hi].sum(axis=1) >= 2, min_len=3, merge_gap=2):
        if b - a + 1 > 78:
            continue
        row = mask[lo + a:lo + b + 1].sum(axis=0) >= 1
        for ra, rb in _runs(row, min_len=2, merge_gap=3):
            if rb - ra + 1 <= 640:
                runs.append((ra, rb))
    gray = _gray(frame)
    if float(np.median(gray)) < 100:
        border = (gray > 36) & (gray < 130)
        for a, b in _runs(border[lo:hi].sum(axis=1) >= 8, min_len=16, merge_gap=2):
            if b - a + 1 > 80:
                continue
            row = border[lo + a:lo + b + 1].sum(axis=0) >= 2
            for ra, rb in _runs(row, min_len=40, merge_gap=4):
                if 70 <= rb - ra + 1 <= 320:
                    runs.append((ra, rb))
    return runs


def _seal_line_spans(frame: np.ndarray, y0: int, y1: int) -> list[tuple[int, int, int, int]]:
    """每行字的上下左右。贴着画幅边缘、又比旁边的行矮，算半行。"""
    mask = _seal_text_mask(frame)
    spans: list[tuple[int, int, int, int]] = []
    for a, b in _runs(mask.sum(axis=1) >= 3, min_len=4, merge_gap=2):
        if b < y0 or a >= y1 or b - a + 1 > 78:
            continue
        cols = np.where(mask[a:b + 1].sum(axis=0) >= 1)[0]
        if len(cols) == 0:
            continue
        spans.append((a, b, int(cols.min()), int(cols.max())))
    return spans


def _edge_cuts_inside(runs: list[tuple[int, int]], edge: int, side: str) -> bool:
    """窗边落在词或按钮内部才算切断。贴着片源边缘的起点不算新切。"""
    for a, b in runs:
        if side == "left":
            if a < edge <= b:
                return True
        elif a <= edge < b:
            return True
    return False


def _seal_visible_runs(frame: np.ndarray, y0: int, y1: int) -> list[tuple[int, int]]:
    """比封边字模更敏感，避免灰字按钮只露出半个词。"""
    gray = _gray(frame)
    lo = max(0, min(gray.shape[0] - 1, int(y0)))
    hi = max(lo + 1, min(gray.shape[0], int(y1)))
    if float(np.median(gray)) < 100:
        ink = gray > 112
        if frame.ndim == 3:
            hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
            green = (hsv[:, :, 1] > 36) & (hsv[:, :, 0] > 25) & (hsv[:, :, 0] < 105)
            ink = ink & ~green
    else:
        ink = _seal_text_mask(frame)
    runs: list[tuple[int, int]] = []
    for a, b in _runs(ink[lo:hi].sum(axis=1) >= 2, min_len=3, merge_gap=2):
        if b - a + 1 > 84:
            continue
        row = ink[lo + a:lo + b + 1].sum(axis=0) >= 1
        for ra, rb in _runs(row, min_len=2, merge_gap=4):
            if rb - ra + 1 <= 640:
                runs.append((ra, rb))
    runs.extend(_seal_word_runs(frame, y0, y1))
    return runs


def _column_gutter_window(
    frame: np.ndarray,
    crop: list[int],
    src_w: int,
    src_h: int,
) -> list[int]:
    """多栏窗的左右边停在栏缝。装不下的半栏整栏留在窗外。"""
    cx, cy, cw, ch = [int(v) for v in crop]
    cols = _content_columns(frame, cy, min(src_h, cy + ch))
    if len(cols) < 3:
        return [cx, cy, cw, ch]
    right = cx + cw - 1
    touched = [i for i, (a, b) in enumerate(cols) if not (b < cx or a > right)]
    if not touched:
        return [cx, cy, cw, ch]
    kept = [
        i for i in touched
        if cols[i][0] >= cx - 2 and cols[i][1] <= right + 2
    ]
    if not kept:
        kept = [max(touched, key=lambda i: min(cols[i][1], right) - max(cols[i][0], cx))]
    # 只留连续的完整栏，避免中间空一栏。
    best = [kept[0]]
    run = [kept[0]]
    for i in kept[1:]:
        if i == run[-1] + 1:
            run.append(i)
        else:
            if len(run) > len(best):
                best = run
            run = [i]
    if len(run) > len(best):
        best = run
    left_g, right_g = _gutter_bounds(cols, best[0], best[-1], src_w)
    span = right_g - left_g + 1
    if span >= cw and left_g <= cx and right_g >= right:
        return [cx, cy, cw, ch]
    new_w = min(cw, _even(max(32, span - 4)))
    new_h = ch
    if new_w < cw:
        new_w, new_h = _aspect_size(_even(new_w / (B_ZONE_3X4.w / float(B_ZONE_3X4.h))), src_w)
        if new_w > span:
            new_w = _even(max(32, span - 4))
            new_h = _even(new_w / (B_ZONE_3X4.w / float(B_ZONE_3X4.h)))
    x = left_g + max(0, (span - new_w) // 2)
    x -= x % 2
    if x < left_g:
        x = left_g + (left_g % 2)
    if x + new_w - 1 > right_g:
        x = max(0, right_g - new_w + 1)
        x -= x % 2
    if cy + new_h > src_h:
        new_h = _even(src_h - cy)
        new_w, new_h = _aspect_size(new_h, src_w)
    return [int(x), int(cy), int(new_w), int(new_h)]


def _looks_like_pointer(frame: np.ndarray, span: tuple[int, int, int, int]) -> bool:
    """鼠标箭头又亮又窄，不当成一行字。"""
    a, b, left, right = span
    if b - a + 1 > 36 or right - left + 1 > 40:
        return False
    patch = _gray(frame)[a:b + 1, left:right + 1]
    if patch.size == 0:
        return False
    return float(np.percentile(patch, 90)) >= 245 and float(np.median(patch)) < 80


def _trim_top_remnant_y(frame: np.ndarray, cy: int, ch: int, src_h: int, typical: float) -> int:
    guard = 0
    while guard < 6:
        spans = _seal_line_spans(frame, cy, min(src_h, cy + ch))
        remnant = None
        for a, b, _, _ in spans:
            if a <= cy + 24 and b >= cy:
                visible = b - max(a, cy) + 1
                height = b - a + 1
                if visible <= 16 or visible < typical * 0.72 or height < max(28.0, typical * 0.72) or (a <= 1 and height < 40):
                    remnant = (a, b)
                    break
        if remnant is None:
            break
        nxt = remnant[1] + 4
        nxt -= nxt % 2
        if nxt <= cy or nxt > cy + 80:
            break
        cy = nxt
        guard += 1
    return cy


def _fit_bottom_span(frame: np.ndarray, cx: int, cy: int, cw: int, ch: int, src_w: int, src_h: int, typical: float, lock_x: bool) -> tuple[int, int, int, int]:
    bottom = min(src_h, cy + ch)
    for a, b, _left, _right_x in _seal_line_spans(frame, cy, bottom):
        if not (a < bottom <= b or (b >= src_h - 1 and a < bottom and (b - a + 1) < typical * 0.82)):
            continue
        grown_w, grown_h = _aspect_size(_even(min(src_h - cy, b + 4 - cy)), src_w)
        grew = False
        if lock_x and cy + grown_h <= src_h and grown_w <= src_w:
            cols = _content_columns(frame, cy, min(src_h, cy + ch))
            touched = [i for i, (ca, cb) in enumerate(cols) if not (cb < cx or ca > cx + cw - 1)] if len(cols) >= 3 else []
            if touched:
                _lg, rg = _gutter_bounds(cols, touched[0], touched[-1], src_w)
                nxt = [s for s in _seal_line_spans(frame, cy, src_h) if s[0] >= cy + grown_h - 1]
                if cx + grown_w - 1 <= rg + 2 and (not nxt or nxt[0][0] >= cy + grown_h):
                    cx = max(0, min(cx, src_w - grown_w))
                    cx -= cx % 2
                    cw, ch, grew = grown_w, grown_h, True
        if not grew:
            cw, ch = _aspect_size(_even(max(32, a - 2 - cy)), src_w)
        break
    if cy + ch > src_h:
        cw, ch = _aspect_size(_even(src_h - cy), src_w)
    return cx, cy, cw, ch


def _extract_seal_text_runs(frame: np.ndarray, spans: list[tuple[int, int, int, int]], fallback_runs: list[tuple[int, int]]) -> list[tuple[int, int]]:
    gray = _gray(frame)
    text_runs: list[tuple[int, int]] = []
    for a, b, _left, _right in spans:
        if b - a + 1 > 48:
            continue
        for ra, rb in _seal_visible_runs(frame, a, b + 1):
            patch = gray[a : b + 1, ra : rb + 1]
            if patch.size and float(np.median(patch)) > 220:
                continue
            if frame.ndim == 3:
                hsv = cv2.cvtColor(frame[a : b + 1, ra : rb + 1], cv2.COLOR_BGR2HSV)
                if hsv.size and float(np.median(hsv[:, :, 1])) > 36 and 25 < float(np.median(hsv[:, :, 0])) < 105:
                    continue
            if patch.size and float(np.percentile(patch, 90)) >= 245 and (rb - ra + 1) <= 40 and float(np.median(patch)) < 80:
                continue
            text_runs.append((ra, rb))
    return text_runs or fallback_runs


def _search_narrowed_window(frame: np.ndarray, cy: int, cw: int, src_w: int, src_h: int) -> list[int] | None:
    for new_w in range(cw - 8, 639, -8):
        new_w, new_h = _aspect_size(_even(new_w / (B_ZONE_3X4.w / float(B_ZONE_3X4.h))), src_w)
        if new_h < 32 or cy + new_h > src_h:
            continue
        trial_runs = _seal_visible_runs(frame, cy, min(src_h, cy + new_h))
        trial_spans = _seal_line_spans(frame, cy, min(src_h, cy + new_h))
        for x in range(0, max(0, src_w - new_w) + 1, 2):
            right = min(src_w - 1, x + new_w - 1)
            if _edge_cuts_inside(trial_runs, x, "left") or _edge_cuts_inside(trial_runs, right, "right"):
                continue
            if all(not (right_x - left + 1 <= new_w and (left < x or right_x > right)) for _a, _b, left, right_x in trial_spans):
                return [x, cy, new_w, new_h]
    return None


def _seal_landscape_crop(
    frame: np.ndarray,
    crop: list[int],
    src_w: int,
    src_h: int,
    lock_x: bool = False,
) -> list[int]:
    """收尾：半行整行拿掉；能整行放进窗的字，左右都留全。"""
    cx, cy, cw, ch = [int(v) for v in crop]
    spans = _seal_line_spans(frame, 0, src_h)
    heights = [b - a + 1 for a, b, _, _ in spans if a > 8]
    typical = max(12.0, float(np.median(heights)) if heights else 18.0)

    cy = _trim_top_remnant_y(frame, cy, ch, src_h, typical)
    cx, cy, cw, ch = _fit_bottom_span(frame, cx, cy, cw, ch, src_w, src_h, typical, lock_x)

    if lock_x:
        if cx + cw > src_w:
            cx = max(0, src_w - cw)
            cx -= cx % 2
        return _column_gutter_window(frame, [cx, cy, cw, ch], src_w, src_h)

    runs = _seal_visible_runs(frame, cy, min(src_h, cy + ch))
    spans = _seal_line_spans(frame, cy, min(src_h, cy + ch))
    text_runs = _extract_seal_text_runs(frame, spans, runs)
    spans = [span for span in spans if not _looks_like_pointer(frame, span)]

    left_anchor = any(left <= 8 for _, _, left, _ in spans) or any(a <= 8 for a, _ in runs)
    limit = max(0, src_w - cw)
    start_x = 0 if left_anchor else max(0, min(limit, cx - cx % 2))
    candidates = list(range(0, limit + 1, 2)) if left_anchor else list(range(start_x, limit + 1, 2)) + list(range(start_x - 2, -1, -2))

    def _x_ok(x: int, require_fit: bool) -> bool:
        right = min(src_w - 1, x + cw - 1)
        if _edge_cuts_inside(text_runs, x, "left") or _edge_cuts_inside(text_runs, right, "right"):
            return False
        if any(right_x - left + 1 <= cw and (left < x or right_x > right) for _a, _b, left, right_x in spans):
            return False
        return True if not require_fit else not (_edge_cuts_inside(runs, x, "left") or _edge_cuts_inside(runs, right, "right"))

    chosen = next((x for x in candidates if 0 <= x <= limit and _x_ok(x, True)), None)
    if chosen is None:
        chosen = next((x for x in candidates if 0 <= x <= limit and _x_ok(x, False)), None)
    if chosen is None and cw < src_w:
        if narrowed := _search_narrowed_window(frame, cy, cw, src_w, src_h):
            return narrowed
    if chosen is not None:
        cx = chosen
    cx -= cx % 2
    if cx + cw > src_w:
        cx = max(0, src_w - cw)
        cx -= cx % 2
    return [cx, cy, cw, ch]


def write_landscape_safe_clip(
    src_path: Path,
    out_path: Path,
    start_t: float,
    n_frames: int,
    fps: int,
    base_crop: list[int],
    src_w: int,
    src_h: int,
    out_w: int,
    out_h: int,
    loop_span: float | None = None,
) -> Path:
    """按帧把横版窗裁成不切半行的画面，再交给原来的圆角窗合成。"""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
        "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{out_w}x{out_h}",
        "-r", str(fps), "-i", "-",
        "-an", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "16",
        str(out_path),
    ]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    assert proc.stdin is not None
    last: np.ndarray | None = None
    cap = None
    try:
        import cv2 as _cv2
        cap = _cv2.VideoCapture(str(src_path))
        src_fps = float(cap.get(_cv2.CAP_PROP_FPS) or fps or 30.0)
        total = int(cap.get(_cv2.CAP_PROP_FRAME_COUNT) or 0)
        for i in range(max(1, n_frames)):
            t = float(start_t) + i / float(fps)
            if loop_span and loop_span > 0.05:
                t = float(start_t) + ((t - float(start_t)) % loop_span)
            frame = None
            if cap is not None and cap.isOpened():
                idx = int(round(t * src_fps))
                if total > 0:
                    idx = max(0, min(total - 1, idx))
                cap.set(_cv2.CAP_PROP_POS_FRAMES, idx)
                ok, grabbed = cap.read()
                frame = grabbed if ok else None
            if frame is None:
                frame = last
            if frame is None:
                frame = np.zeros((src_h, src_w, 3), dtype=np.uint8)
            last = frame
            cx, cy, cw, ch = safe_landscape_crop_for_frame(frame, base_crop, src_w, src_h)
            crop = frame[cy:cy + ch, cx:cx + cw]
            if crop.size == 0:
                crop = frame
            win = cv2.resize(crop, (out_w, out_h), interpolation=cv2.INTER_LANCZOS4)
            proc.stdin.write(win.tobytes())
    finally:
        if cap is not None:
            cap.release()
        proc.stdin.close()
        rc = proc.wait(timeout=180)
    if rc != 0 or not out_path.exists():
        raise RuntimeError(f"横版取景预裁失败: {src_path}")
    return out_path


def fit_landscape_window_to_text(
    frames: list[np.ndarray],
    src_w: int,
    src_h: int,
) -> tuple[list[int], list[int]]:
    """横版窗铺满 B 区，顶边保留。底边和左右边停在字缝里，不切半行。"""
    zone = B_ZONE_3X4
    usable = [frame for frame in frames if frame is not None and getattr(frame, "size", 0)]
    ui = [frame for frame in usable if not _looks_like_photo(frame)]
    work = ui or usable
    crop_w, crop_h = _max_crop(src_w, src_h)
    prefer = max(0, (src_w - crop_w) // 2)
    prefer -= prefer % 2

    column_crops = []
    for frame in work:
        got = _column_crop_for_frame(frame, src_w, src_h)
        if got is not None:
            column_crops.append(got)
    if column_crops and len(column_crops) >= max(1, len(work) // 2):
        # 多栏页用第一帧的栏缝作底，后面每帧再按自己的缝重裁。
        crop_x, _, crop_w, crop_h = column_crops[0]
    else:
        runs = _union_col_runs(work, 0, crop_h) if work else []
        if runs:
            cleared = _clear_crop_x(runs, crop_w, src_w, prefer)
            crop_x = cleared if cleared is not None else _best_effort_crop_x(runs, crop_w, src_w, prefer)
        else:
            crop_x = prefer
        # 底边停在字缝。所有取样都切到同一行时，把窗底收到这行上面。
        for _ in range(12):
            cut = False
            for frame in work:
                bands = _text_bands_in_columns(frame, crop_x, crop_x + crop_w)
                if _bottom_cuts_band(bands, crop_h) is not None:
                    cut = True
                    break
            if not cut:
                break
            crop_h = _even(crop_h - 2)
            crop_w, crop_h = _aspect_size(crop_h, src_w)
            if runs:
                cleared = _clear_crop_x(runs, crop_w, src_w, crop_x)
                crop_x = cleared if cleared is not None else _best_effort_crop_x(runs, crop_w, src_w, crop_x)

    crop_x = int(crop_x) - int(crop_x) % 2
    if crop_x + crop_w > src_w:
        crop_x = max(0, src_w - crop_w)
        crop_x -= crop_x % 2
    main_w = zone.w - (zone.w % 2)
    main_h = zone.h - (zone.h % 2)
    return [crop_x, 0, crop_w, crop_h], [zone.x, zone.y, main_w, main_h]


def compute_aroll_full_geometry(
    src_w: int,
    src_h: int,
    face_cx: float | None = None,
    face_cy: float | None = None,
) -> tuple[list[int], list[int], bool]:
    """计算真人全屏 (aroll_full) 的宽松中景构图：看得见头顶和双肩，脸高 <= 40% 画幅。

    出处：visual_stage.py:render_stage_segment (fullscreen_aroll 16:9 宽松中景舞台窗逻辑)。
    """
    cx = float(face_cx) if face_cx is not None else src_w / 2.0
    if src_w > src_h:
        # 16:9 真人放进 16:10 暖白纸舞台宽松中景窗，保留 90%+ 横向视野（双肩与头顶完整）
        wr = RectPx(32, 220, 1016, 636)
        win_ar = wr.w / wr.h
        crop_h = _even(src_h)
        crop_w = min(_even(src_w), _even(crop_h * win_ar))
        crop_x = max(0, min(src_w - crop_w, int(round(cx - crop_w / 2.0))))
        crop_x -= crop_x % 2
        return [crop_x, 0, crop_w, crop_h], wr.as_list(), True

    # 原生竖屏真人：等比铺满 1080x1440
    cw_target, ch_target = CANVAS_3X4
    target_ar = cw_target / ch_target
    if (src_w / src_h) < target_ar:
        crop_w = _even(src_w)
        crop_h = min(_even(src_h), _even(crop_w / target_ar))
        cy = float(face_cy) if face_cy is not None else src_h * 0.45
        crop_y = max(0, min(src_h - crop_h, int(round(cy - crop_h * 0.42))))
        crop_y -= crop_y % 2
        return [0, crop_y, crop_w, crop_h], [0, 0, cw_target, ch_target], False
    crop_h = _even(src_h)
    crop_w = min(_even(src_w), _even(crop_h * target_ar))
    crop_x = max(0, min(src_w - crop_w, int(round(cx - crop_w / 2.0))))
    crop_x -= crop_x % 2
    return [crop_x, 0, crop_w, crop_h], [0, 0, cw_target, ch_target], False
