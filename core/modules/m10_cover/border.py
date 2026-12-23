"""M10 封面本地人物抠图与 6–8px #FFFFFF 纯白贴纸描边（原子步 10.14）。

旧代码出处说明：
- _run_vision_matting / vision_cutout_rgba / apply_subtle_edge
  搬自 `_skills/xhs-viral-cover-generator/scripts/compose_cover.py` 并扩展原位对齐合图能力。
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageOps

from modules.m10_cover.judge import measure_white_border_px

MIN_STICKER_EDGE_PX = 6
MAX_STICKER_EDGE_PX = 8


# 出处：_skills/xhs-viral-cover-generator/scripts/compose_cover.py -> _run_vision_matting
def _run_vision_matting_with_bbox(img_path: Path) -> tuple[Image.Image, tuple[int, int, int, int]]:
    """使用 macOS Apple Vision 前景实例分割抠出人物 RGBA，并返回其在原图中的 bbox。"""
    src = ImageOps.exif_transpose(Image.open(img_path)).convert("RGB")
    import Quartz  # type: ignore
    import Vision  # type: ignore
    from Foundation import NSURL  # type: ignore

    url = NSURL.fileURLWithPath_(str(img_path.resolve()))
    req = Vision.VNGenerateForegroundInstanceMaskRequest.alloc().init()
    handler = Vision.VNImageRequestHandler.alloc().initWithURL_options_(url, None)
    ok, err = handler.performRequests_error_([req], None)
    if not ok or not req.results():
        raise RuntimeError(f"Vision foreground mask failed: {err}")
    obs = req.results()[0]
    pb, err2 = obs.generateScaledMaskForImageForInstances_fromRequestHandler_error_(
        obs.allInstances(), handler, None
    )
    if pb is None:
        raise RuntimeError(f"Scaled mask failed: {err2}")

    Quartz.CVPixelBufferLockBaseAddress(pb, Quartz.kCVPixelBufferLock_ReadOnly)
    try:
        w = Quartz.CVPixelBufferGetWidth(pb)
        h = Quartz.CVPixelBufferGetHeight(pb)
        bpr = Quartz.CVPixelBufferGetBytesPerRow(pb)
        base = Quartz.CVPixelBufferGetBaseAddress(pb)
        buf = np.frombuffer(base.as_buffer(h * bpr), dtype=np.float32).reshape((h, bpr // 4))[:, :w]
        mask_u8 = np.clip(buf * 255.0, 0, 255).astype(np.uint8)
    finally:
        Quartz.CVPixelBufferUnlockBaseAddress(pb, Quartz.kCVPixelBufferLock_ReadOnly)

    fg_ratio = float((mask_u8 > 20).mean())
    if fg_ratio > 0.992 or fg_ratio < 0.02:
        raise RuntimeError(f"Degenerate foreground mask for {img_path.name} (fg_ratio={fg_ratio:.4f})")

    mask = Image.fromarray(mask_u8).resize(src.size, Image.Resampling.LANCZOS)
    rgba = src.convert("RGBA")
    rgba.putalpha(mask)
    bbox = mask.point(lambda p: 255 if p > 20 else 0).getbbox()
    if bbox:
        return rgba.crop(bbox), bbox
    return rgba, (0, 0, src.width, src.height)


# 出处：_skills/xhs-viral-cover-generator/scripts/compose_cover.py -> vision_cutout_rgba
def vision_cutout_rgba(img_path: Path) -> Image.Image:
    """Native macOS Apple Vision 前景抠图，返回裁切后的人物 RGBA。"""
    rgba, _ = _run_vision_matting_with_bbox(img_path)
    return rgba


# 出处：_skills/xhs-viral-cover-generator/scripts/compose_cover.py -> apply_subtle_edge
def apply_subtle_edge(
    rgba: Image.Image,
    px: int,
    color: tuple[int, int, int, int] = (255, 255, 255, 255),
) -> Image.Image:
    """给 RGBA 抠图外圈描 px 像素纯白实边（#FFFFFF）。"""
    if px <= 0:
        return rgba
    pad = px + 6
    canvas = Image.new("RGBA", (rgba.width + pad * 2, rgba.height + pad * 2), (0, 0, 0, 0))
    alpha_padded = Image.new("L", canvas.size, 0)
    alpha_padded.paste(rgba.split()[3], (pad, pad))
    # 实心纯白描边：先二值化前景再膨胀，确保纯白边实测像素 >= px
    solid_alpha = alpha_padded.point(lambda v: 255 if v > 40 else 0)
    dil = solid_alpha.filter(ImageFilter.MaxFilter(px * 2 + 1)).filter(ImageFilter.GaussianBlur(0.5))
    outline = Image.new("RGBA", canvas.size, color)
    outline.putalpha(dil.point(lambda v: int(v * (color[3] / 255.0))))
    canvas.alpha_composite(outline)
    canvas.paste(rgba, (pad, pad), rgba)
    return canvas


def _alpha_paste(canvas: Image.Image, layer: Image.Image, x: int, y: int) -> None:
    src_x = max(0, -x)
    src_y = max(0, -y)
    dst_x = max(0, x)
    dst_y = max(0, y)
    if src_x >= layer.width or src_y >= layer.height or dst_x >= canvas.width or dst_y >= canvas.height:
        return
    canvas.alpha_composite(layer, dest=(dst_x, dst_y), source=(src_x, src_y))


def _build_foreground_label_suppress_mask(
    img_path: Path, width: int, height: int
) -> Image.Image | None:
    """用 Apple Vision OCR 识别下半区前景贴纸文字，生成抑制白边的多边形蒙版。"""
    try:
        import Vision  # type: ignore
        from Foundation import NSURL  # type: ignore

        url = NSURL.fileURLWithPath_(str(img_path.resolve()))
        req = Vision.VNRecognizeTextRequest.alloc().init()
        req.setRecognitionLevel_(Vision.VNRequestTextRecognitionLevelAccurate)
        req.setRecognitionLanguages_(["zh-Hans", "en-US"])
        handler = Vision.VNImageRequestHandler.alloc().initWithURL_options_(url, None)
        ok, _err = handler.performRequests_error_([req], None)
        if not ok or not req.results():
            return None

        mask = Image.new("L", (width, height), 0)
        draw = ImageDraw.Draw(mask)
        matched = False
        y_cutoff = int(height * 0.40)

        for obs in req.results():
            cand = obs.topCandidates_(1)
            if not cand:
                continue
            txt = str(cand[0].string()).strip()
            if len(txt) < 2:
                continue
            if not any("\u4e00" <= c <= "\u9fff" or c.isdigit() for c in txt):
                continue
            bb = obs.boundingBox()
            y_top = int((1.0 - bb.origin.y - bb.size.height) * height)
            if y_top < y_cutoff:
                continue
            pts = [
                (int(pt.x * width), int((1.0 - pt.y) * height))
                for pt in (
                    obs.topLeft(),
                    obs.topRight(),
                    obs.bottomRight(),
                    obs.bottomLeft(),
                )
            ]
            draw.polygon(pts, fill=255)
            matched = True

        if not matched:
            return None
        return mask.filter(ImageFilter.MaxFilter(57)).filter(ImageFilter.GaussianBlur(1.0))
    except Exception:
        return None


def apply_white_border_in_place(image_path: Path, border_px: int = 7) -> dict[str, Any]:
    """对 AI 生成的封面原位抠出前景人物，描 6–8px #FFFFFF 纯白边后贴回原坐标，并用 measure_white_border_px 实测。"""
    edge = max(MIN_STICKER_EDGE_PX, min(MAX_STICKER_EDGE_PX, int(border_px)))
    with Image.open(image_path) as raw:
        base_rgb = ImageOps.exif_transpose(raw).convert("RGB")

    suppress_full = _build_foreground_label_suppress_mask(
        image_path, base_rgb.width, base_rgb.height
    )

    # 尝试 Apple Vision 原位抠图并描 6–8px 纯白边
    try:
        cutout_rgba, (x0, y0, _x1, _y1) = _run_vision_matting_with_bbox(image_path)
        for try_px in (edge, MAX_STICKER_EDGE_PX):
            edged = apply_subtle_edge(cutout_rgba, try_px, color=(255, 255, 255, 255))
            pad = try_px + 6
            ox, oy = x0 - pad, y0 - pad
            if suppress_full is not None:
                canvas_suppress = Image.new("L", edged.size, 0)
                src_x0 = max(0, ox)
                src_y0 = max(0, oy)
                src_x1 = min(base_rgb.width, ox + edged.width)
                src_y1 = min(base_rgb.height, oy + edged.height)
                if src_x1 > src_x0 and src_y1 > src_y0:
                    crop_sup = suppress_full.crop((src_x0, src_y0, src_x1, src_y1))
                    canvas_suppress.paste(crop_sup, (src_x0 - ox, src_y0 - oy))
                orig_alpha = np.asarray(edged.split()[3], dtype=np.uint16)
                sup_alpha = np.asarray(canvas_suppress, dtype=np.uint16)
                new_alpha = ((orig_alpha * (255 - sup_alpha)) // 255).astype(np.uint8)
                edged.putalpha(Image.fromarray(new_alpha))
            composed = base_rgb.convert("RGBA")
            _alpha_paste(composed, edged, ox, oy)
            final_rgb = composed.convert("RGB")
            measured = measure_white_border_px(final_rgb)
            if measured["p75_px"] >= MIN_STICKER_EDGE_PX:
                if image_path.suffix.lower() == ".png":
                    final_rgb.save(image_path, "PNG")
                else:
                    final_rgb.save(image_path, "JPEG", quality=95)
                return {**measured, "applied_px": try_px, "cutout_ok": True}
        # 即便实测偏小也落盘最后一次描边结果并返回真实测值
        if image_path.suffix.lower() == ".png":
            final_rgb.save(image_path, "PNG")
        else:
            final_rgb.save(image_path, "JPEG", quality=95)
        return {**measured, "applied_px": MAX_STICKER_EDGE_PX, "cutout_ok": True}
    except Exception as exc:
        # Vision 抠图失败时返回原图白边实测值（绝不静默伪造）
        measured = measure_white_border_px(base_rgb)
        return {**measured, "applied_px": 0, "cutout_ok": False, "error": str(exc)}
