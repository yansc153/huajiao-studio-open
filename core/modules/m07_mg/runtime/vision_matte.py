"""Apple Vision cutout, JQQ hard-edge die-cut sticker masks, and streaming ED_L01 compositor."""
from __future__ import annotations

import math
from pathlib import Path
from typing import Any, Callable

import cv2
import numpy as np
from PIL import Image

from shared.style_assets import resolve_illustration_path
from modules.m07_mg.runtime.chromium import detect_m07_video_encoder, safe_ffmpeg_pipe
from shared import contract


def extract_person_matte_vision(frame_bgr: np.ndarray) -> np.ndarray | None:
    """Use macOS Apple Vision `VNGenerateForegroundInstanceMaskRequest` via direct Quartz CVPixelBuffer readout."""
    try:
        import Quartz  # type: ignore
        import Vision  # type: ignore

        ok, buf = cv2.imencode(".jpg", frame_bgr, [int(cv2.IMWRITE_JPEG_QUALITY), 90])
        if not ok:
            return None
        data = Quartz.CFDataCreate(None, buf.tobytes(), len(buf))
        src = Quartz.CGImageSourceCreateWithData(data, None)
        cg_img = Quartz.CGImageSourceCreateImageAtIndex(src, 0, None)

        req = Vision.VNGenerateForegroundInstanceMaskRequest.alloc().init()
        handler = Vision.VNImageRequestHandler.alloc().initWithCGImage_options_(cg_img, None)
        success, _err = handler.performRequests_error_([req], None)
        if not success or not req.results():
            return None
        obs = req.results()[0]
        instances = obs.allInstances()
        if instances is None or instances.count() == 0:
            return None
        pb, _err2 = obs.generateScaledMaskForImageForInstances_fromRequestHandler_error_(
            instances, handler, None
        )
        if pb is None:
            return None

        Quartz.CVPixelBufferLockBaseAddress(pb, Quartz.kCVPixelBufferLock_ReadOnly)
        try:
            w = Quartz.CVPixelBufferGetWidth(pb)
            h = Quartz.CVPixelBufferGetHeight(pb)
            bpr = Quartz.CVPixelBufferGetBytesPerRow(pb)
            base = Quartz.CVPixelBufferGetBaseAddress(pb)
            arr = np.frombuffer(base.as_buffer(h * bpr), dtype=np.float32).reshape((h, bpr // 4))[:, :w]
            mask = np.clip(arr * 255.0, 0, 255).astype(np.uint8)
        finally:
            Quartz.CVPixelBufferUnlockBaseAddress(pb, Quartz.kCVPixelBufferLock_ReadOnly)

        if mask.shape != frame_bgr.shape[:2]:
            mask = cv2.resize(mask, (frame_bgr.shape[1], frame_bgr.shape[0]), interpolation=cv2.INTER_LINEAR)
        return mask
    except Exception:
        return None


def build_jqq_sticker_masks(
    matte_u8: np.ndarray,
    *,
    outline_px: int = 6,
    shadow_dx: int = 10,
    shadow_dy: int = 10,
    erode_px: int = 1,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Build JQQ hard-edge die-cut sticker masks from an 8-bit foreground matte.

    Returns (fg_core_f32, outline_f32, shadow_f32) in [0, 1].
    """
    h, w = matte_u8.shape[:2]
    bin_mask = (matte_u8 >= 132).astype(np.uint8) * 255
    k_close = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))
    bin_mask = cv2.morphologyEx(bin_mask, cv2.MORPH_CLOSE, k_close)
    k_erode = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))
    eroded = cv2.erode(bin_mask, k_erode, iterations=max(1, int(erode_px)))
    fg_core = cv2.GaussianBlur(eroded, (3, 3), 0.55).astype(np.float32) / 255.0

    k_sz = max(3, outline_px * 2 + 1)
    k_dil = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k_sz, k_sz))
    dilated = cv2.dilate(eroded, k_dil, iterations=1)
    outline = cv2.GaussianBlur(dilated, (3, 3), 0.65).astype(np.float32) / 255.0

    shadow = np.zeros_like(outline)
    sx0 = max(0, -shadow_dx)
    dx0 = max(0, shadow_dx)
    sx1 = min(w, w - shadow_dx)
    dx1 = dx0 + (sx1 - sx0)
    sy0 = max(0, -shadow_dy)
    dy0 = max(0, shadow_dy)
    sy1 = min(h, h - shadow_dy)
    dy1 = dy0 + (sy1 - sy0)
    if dx1 > dx0 and dy1 > dy0:
        shadow[dy0:dy1, dx0:dx1] = outline[sy0:sy1, sx0:sx1]

    return fg_core, outline, shadow


def apply_jqq_sticker_outline(
    frame_bgr: np.ndarray,
    matte_u8: np.ndarray,
    *,
    outline_px: int = 6,
    shadow_dx: int = 10,
    shadow_dy: int = 10,
    outline_bgr: tuple[float, float, float] = (209.0, 226.0, 234.0),
    shadow_bgr: tuple[float, float, float] = (22.0, 24.0, 24.0),
    bg_bgr: np.ndarray | None = None,
) -> np.ndarray:
    """Composite JQQ hard-edge die-cut sticker (shadow + outline + person) onto bg_bgr (or black)."""
    fg_core, outline_m, shadow_m = build_jqq_sticker_masks(
        matte_u8,
        outline_px=outline_px,
        shadow_dx=shadow_dx,
        shadow_dy=shadow_dy,
    )
    canvas = bg_bgr.astype(np.float32).copy() if bg_bgr is not None else np.zeros_like(frame_bgr, dtype=np.float32)
    sh_c = np.array(shadow_bgr, dtype=np.float32)
    ol_c = np.array(outline_bgr, dtype=np.float32)
    sh_a = (shadow_m * 0.90)[:, :, None]
    canvas = canvas * (1.0 - sh_a) + sh_c[None, None, :] * sh_a
    ol_a = outline_m[:, :, None]
    canvas = canvas * (1.0 - ol_a) + ol_c[None, None, :] * ol_a
    fg_a = fg_core[:, :, None]
    canvas = canvas * (1.0 - fg_a) + frame_bgr.astype(np.float32) * fg_a
    return np.clip(np.round(canvas), 0, 255).astype(np.uint8)


def make_framed_shoulder_badge(
    illus_path: Path | None,
    *,
    max_side: int = 228,
    border_col: tuple[int, int, int] = (234, 226, 209),
) -> np.ndarray | None:
    """Create a crisp vintage die-cut shoulder badge (RGBA) with #EAE2D1 backing & #181816 shadow."""
    if illus_path is None or not illus_path.is_file():
        return None
    with Image.open(illus_path) as bim:
        bim = bim.convert("RGBA")
        bim.thumbnail((max_side - 28, max_side - 28), Image.Resampling.LANCZOS)
        arr = np.array(bim)
    ih, iw = arr.shape[:2]
    pad = 16
    out = np.zeros((ih + pad * 2, iw + pad * 2, 4), dtype=np.uint8)
    out[pad : pad + ih, pad : pad + iw] = arr
    alpha = out[:, :, 3]
    bin_a = (alpha > 40).astype(np.uint8) * 255
    k_dil = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (15, 15))
    sticker_a = cv2.dilate(bin_a, k_dil, iterations=1)
    sticker_a = cv2.GaussianBlur(sticker_a, (3, 3), 0.6)

    sh_a = np.zeros_like(sticker_a)
    sh_a[7:, 7:] = sticker_a[:-7, :-7]

    canvas = np.zeros_like(out, dtype=np.float32)
    sa = (sh_a.astype(np.float32) / 255.0) * 0.72
    canvas[:, :, 0] = 24.0 * sa
    canvas[:, :, 1] = 24.0 * sa
    canvas[:, :, 2] = 22.0 * sa
    canvas[:, :, 3] = sa * 255.0

    ba = sticker_a.astype(np.float32) / 255.0
    for c, val in enumerate(border_col):
        canvas[:, :, c] = canvas[:, :, c] * (1.0 - ba) + val * ba
    canvas[:, :, 3] = np.clip(canvas[:, :, 3] * (1.0 - ba) + ba * 255.0, 0, 255)

    fa = out[:, :, 3].astype(np.float32) / 255.0
    for c in range(3):
        canvas[:, :, c] = canvas[:, :, c] * (1.0 - fa) + out[:, :, c].astype(np.float32) * fa
    canvas[:, :, 3] = np.clip(canvas[:, :, 3] * (1.0 - fa) + fa * 255.0, 0, 255)
    return np.clip(np.round(canvas), 0, 255).astype(np.uint8)


def alpha_blit_rgba(canvas_bgr_f32: np.ndarray, badge_rgba: np.ndarray, x: int, y: int, opacity: float = 1.0) -> None:
    h, w = canvas_bgr_f32.shape[:2]
    bh, bw = badge_rgba.shape[:2]
    sy0, dy0 = max(0, -y), max(0, y)
    sy1, dy1 = min(bh, h - y), min(h, y + bh)
    sx0, dx0 = max(0, -x), max(0, x)
    sx1, dx1 = min(bw, w - x), min(w, x + bw)
    if dx1 <= dx0 or dy1 <= dy0:
        return
    b_bgr = badge_rgba[sy0:sy1, sx0:sx1, :3][:, :, ::-1].astype(np.float32)
    b_a = (badge_rgba[sy0:sy1, sx0:sx1, 3].astype(np.float32) / 255.0)[:, :, None] * float(opacity)
    canvas_bgr_f32[dy0:dy1, dx0:dx1] = (
        canvas_bgr_f32[dy0:dy1, dx0:dx1] * (1.0 - b_a) + b_bgr * b_a
    )


def _sample_geometry_scalars(
    cut_mp4: Path,
    seg_start: float,
    n_frames: int,
) -> tuple[float | None, float | None, tuple[int, int] | None]:
    """Low-memory pre-pass sampling up to 5 frames for median head crown Y and center X."""
    cap = cv2.VideoCapture(str(cut_mp4))
    if not cap.isOpened():
        return None, None, None
    try:
        src_fps = float(cap.get(cv2.CAP_PROP_FPS) or 30.0)
        start_f = int(round(max(0.0, seg_start) * src_fps))
        step = max(1, n_frames // 4)
        sample_offsets = list(range(0, n_frames, step))[:5]
        crowns: list[float] = []
        centers: list[float] = []
        src_shape: tuple[int, int] | None = None
        for off in sample_offsets:
            cap.set(cv2.CAP_PROP_POS_FRAMES, start_f + off)
            ok, fr = cap.read()
            if not ok or fr is None:
                continue
            src_shape = (fr.shape[0], fr.shape[1])
            m = extract_person_matte_vision(fr)
            if m is None or float((m > 128).mean()) <= 0.08:
                continue
            ys, xs = np.where(m > 140)
            if len(ys) > 200:
                cy_min = float(ys.min())
                crowns.append(cy_min)
                head_band = (ys >= cy_min) & (ys <= cy_min + 220)
                if np.any(head_band):
                    centers.append(float(np.median(xs[head_band])))
        crown = float(np.median(crowns)) if crowns else None
        center = float(np.median(centers)) if centers else None
        return crown, center, src_shape
    finally:
        cap.release()


def _resolve_optional_badge(props: dict[str, Any], key: str, max_side: int) -> np.ndarray | None:
    """Resolve optional shoulder badge strictly from props (zero hard-coded EP11 asset IDs)."""
    val = props.get(key)
    if not val:
        return None
    return make_framed_shoulder_badge(resolve_illustration_path(str(val)), max_side=max_side)


def _load_static_anchor_fallback() -> tuple[tuple[np.ndarray, np.ndarray] | None, tuple[int, int] | None, float | None, float | None]:
    try:
        rp_dir = Path(contract.paths()["real_photos"])
        anchor = next((p for p in sorted(rp_dir.iterdir()) if "real_anchor_01" in p.name), None)
        if anchor and anchor.is_file():
            fr_a = cv2.imread(str(anchor))
            if fr_a is not None:
                m_a = extract_person_matte_vision(fr_a)
                if m_a is not None:
                    ys, xs = np.where(m_a > 140)
                    crown = float(ys.min()) if len(ys) > 200 else None
                    cx = float(np.median(xs)) if len(ys) > 200 else None
                    return (fr_a, m_a), (fr_a.shape[0], fr_a.shape[1]), crown, cx
    except (OSError, KeyError, RuntimeError, ValueError):
        pass
    return None, None, None, None


def _open_cut_capture(cut_mp4: Path | None, seg_start: float, use_video: bool, measured_crown: float | None) -> cv2.VideoCapture | None:
    if not (use_video and measured_crown is not None and cut_mp4 is not None):
        return None
    cap = cv2.VideoCapture(str(cut_mp4))
    if cap.isOpened():
        src_fps = float(cap.get(cv2.CAP_PROP_FPS) or 30.0)
        cap.set(cv2.CAP_PROP_POS_FRAMES, int(round(max(0.0, seg_start) * src_fps)))
        return cap
    cap.release()
    return None


def _smooth_matte_ema(fr_raw: np.ndarray, m_raw: np.ndarray, ema_m: np.ndarray | None, prev_gray: np.ndarray | None) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    cur_gray = cv2.cvtColor(fr_raw, cv2.COLOR_BGR2GRAY).astype(np.float32)
    mf = m_raw.astype(np.float32)
    if ema_m is None or prev_gray is None or prev_gray.shape != cur_gray.shape:
        next_ema = mf
    else:
        w_prev = np.where(np.abs(cur_gray - prev_gray) > 20.0, 0.10, 0.32).astype(np.float32)
        next_ema = (1.0 - w_prev) * mf + w_prev * ema_m
    return np.clip(np.round(next_ema), 0, 255).astype(np.uint8), next_ema, cur_gray


def render_depth_hero_composite(
    bg_frame_provider: Callable[[int], np.ndarray],
    n_frames: int,
    out_mp4: Path,
    *,
    cut_mp4: Path | None,
    seg_start: float,
    props: dict[str, Any],
    fps: int = 30,
    metrics_out: dict[str, Any] | None = None,
) -> None:
    """Streaming single-frame-level compositor for ED_L01_DepthHero (eliminates multi-GB RAM spikes)."""
    w, h = 1080, 1440
    right_badge = _resolve_optional_badge(props, "illustration", max_side=236)
    left_badge = _resolve_optional_badge(props, "illustration2", max_side=224)

    yy_g, xx_g = np.mgrid[0:h, 0:w]
    halftone_dots = (((yy_g % 8) - 3.5) ** 2 + ((xx_g % 8) - 3.5) ** 2 <= 2.35 ** 2).astype(np.float32)

    use_video = bool(cut_mp4 and cut_mp4.is_file())
    measured_crown: float | None = None
    measured_cx: float | None = None
    src_shape: tuple[int, int] | None = None
    if use_video and cut_mp4 is not None:
        measured_crown, measured_cx, src_shape = _sample_geometry_scalars(cut_mp4, seg_start, n_frames)

    static_pair: tuple[np.ndarray, np.ndarray] | None = None
    if not use_video or measured_crown is None:
        static_pair, st_shape, st_crown, st_cx = _load_static_anchor_fallback()
        if st_shape is not None:
            src_shape = st_shape
        if st_crown is not None:
            measured_crown, measured_cx = st_crown, st_cx

    target_crown_y = 544.0
    src_crown_y = measured_crown if measured_crown is not None else 232.0
    src_head_cx = measured_cx if measured_cx is not None else ((src_shape[1] * 0.5) if src_shape else 960.0)
    actual_scale = 1.15
    if src_shape is not None:
        sh0 = src_shape[0]
        need_scale = (h - target_crown_y + 24.0) / max(320.0, float(sh0) - src_crown_y)
        actual_scale = float(np.clip(max(1.14, need_scale), 1.14, 1.20))

    overlap_samples_px: list[int] = []
    headline_bottom_y = 668
    outline_bgr = np.array([209.0, 226.0, 234.0], dtype=np.float32)  # #EAE2D1
    shadow_bgr = np.array([22.0, 24.0, 24.0], dtype=np.float32)      # #181816

    cap = _open_cut_capture(cut_mp4, seg_start, use_video, measured_crown)

    enc_args = detect_m07_video_encoder(bitrate="12M", crf=14)
    cmd = [
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{w}x{h}", "-r", str(fps), "-i", "-",
        "-an", *enc_args,
        "-fps_mode", "cfr", "-r", str(fps),
        "-movflags", "+faststart", str(out_mp4),
    ]

    # Small streaming window (max 2 frames buffered for 15Hz matte interpolation)
    buffered_fr: np.ndarray | None = None
    buffered_m: np.ndarray | None = None
    last_good_fr: np.ndarray | None = None
    last_good_m: np.ndarray | None = None
    prev_m: np.ndarray | None = None
    ema_m: np.ndarray | None = None
    prev_gray: np.ndarray | None = None

    def _read_next_src() -> np.ndarray | None:
        nonlocal last_good_fr
        if cap is None:
            return None
        ok, fr = cap.read()
        if ok and fr is not None:
            last_good_fr = fr
            return fr
        return last_good_fr

    def _compute_matte(fr: np.ndarray) -> np.ndarray | None:
        nonlocal last_good_m
        m = extract_person_matte_vision(fr)
        if m is not None and float((m > 128).mean()) > 0.08:
            last_good_m = m
            return m
        return last_good_m

    try:
        with safe_ffmpeg_pipe(cmd, timeout_s=240, label="ED_L01_DepthHero ffmpeg") as proc:
            assert proc.stdin is not None
            for i in range(n_frames):
                t = i / float(fps)
                canvas = bg_frame_provider(i).astype(np.float32)

                fr_raw: np.ndarray | None = None
                m_raw: np.ndarray | None = None
                if cap is not None:
                    if i % 2 == 0:
                        if buffered_fr is not None:
                            fr_raw = buffered_fr
                            m_raw = buffered_m
                            buffered_fr = None
                            buffered_m = None
                        else:
                            fr_raw = _read_next_src()
                            if fr_raw is not None:
                                m_raw = _compute_matte(fr_raw)
                        if m_raw is not None:
                            prev_m = m_raw
                    else:
                        # Odd frame: peek next even frame matte to linearly interpolate at 15Hz
                        cur_odd = _read_next_src()
                        next_even = _read_next_src()
                        if next_even is not None:
                            buffered_fr = next_even
                            buffered_m = _compute_matte(next_even)
                        fr_raw = cur_odd
                        if prev_m is not None and buffered_m is not None:
                            m_raw = ((prev_m.astype(np.float32) + buffered_m.astype(np.float32)) * 0.5).astype(np.uint8)
                        else:
                            m_raw = prev_m if prev_m is not None else buffered_m
                elif static_pair is not None:
                    fr_raw, m_raw = static_pair

                if fr_raw is not None and m_raw is not None:
                    m_u8, ema_m, prev_gray = _smooth_matte_ema(fr_raw, m_raw, ema_m, prev_gray)

                    lift = (1.0 - min(1.0, t / 0.25)) ** 3 * 14.0
                    tx = (w * 0.5) - src_head_cx * actual_scale
                    ty = (target_crown_y + lift) - src_crown_y * actual_scale
                    mat = np.array([[actual_scale, 0.0, tx], [0.0, actual_scale, ty]], dtype=np.float32)

                    fr_w = cv2.warpAffine(fr_raw, mat, (w, h), flags=cv2.INTER_LANCZOS4, borderMode=cv2.BORDER_REPLICATE)
                    m_w = cv2.warpAffine(m_u8, mat, (w, h), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT, borderValue=0)

                    fg_core, outline_m, shadow_m = build_jqq_sticker_masks(m_w, outline_px=6, shadow_dx=10, shadow_dy=10)
                    if i % 10 == 0:
                        ys_c = np.where(fg_core > 0.5)[0]
                        if len(ys_c) > 0:
                            overlap_samples_px.append(max(0, headline_bottom_y - int(ys_c.min())))

                    gray3 = cv2.cvtColor(cv2.cvtColor(fr_w, cv2.COLOR_BGR2GRAY), cv2.COLOR_GRAY2BGR).astype(np.float32)
                    ghost_col = np.clip(gray3 * 0.72 + np.array([58.0, 68.0, 74.0], dtype=np.float32), 0, 255)
                    drift_x = int(round(math.sin(t * 2.1) * 16))
                    for dx in (-265 - drift_x, 265 + drift_x):
                        sx0 = max(0, -dx)
                        dx0 = max(0, dx)
                        sx1 = min(w, w - dx)
                        dx1 = dx0 + (sx1 - sx0)
                        if dx1 > dx0:
                            ag = fg_core[:, sx0:sx1] * halftone_dots[:, dx0:dx1] * 0.34
                            ag3 = ag[:, :, None]
                            canvas[:, dx0:dx1] = canvas[:, dx0:dx1] * (1.0 - ag3) + ghost_col[:, sx0:sx1] * ag3

                    sh_a = (shadow_m * 0.90)[:, :, None]
                    canvas = canvas * (1.0 - sh_a) + shadow_bgr[None, None, :] * sh_a
                    ol_a = outline_m[:, :, None]
                    canvas = canvas * (1.0 - ol_a) + outline_bgr[None, None, :] * ol_a
                    fg_a = fg_core[:, :, None]
                    canvas = canvas * (1.0 - fg_a) + fr_w.astype(np.float32) * fg_a

                pop = 0.88 + 0.12 * min(1.0, t / 0.25)
                bob_l = int(round(math.sin(t * 2.5) * 11))
                bob_r = int(round(math.cos(t * 2.7) * 11))
                if left_badge is not None:
                    alpha_blit_rgba(canvas, left_badge, 24, 690 + bob_l, opacity=pop)
                if right_badge is not None:
                    alpha_blit_rgba(canvas, right_badge, w - right_badge.shape[1] - 24, 678 + bob_r, opacity=pop)

                u = i / float(max(1, n_frames - 1))
                z = 1.00 + 0.06 * (u * u * (3.0 - 2.0 * u))
                if z > 1.0005:
                    zw = w / z
                    zh = h / z
                    zx0 = (w - zw) * 0.5
                    zy0 = (h - zh) * 0.44
                    zm = np.array([[z, 0.0, -zx0 * z], [0.0, z, -zy0 * z]], dtype=np.float32)
                    canvas = cv2.warpAffine(canvas, zm, (w, h), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)

                proc.stdin.write(np.clip(np.round(canvas), 0, 255).astype(np.uint8).tobytes())
    finally:
        if cap is not None:
            cap.release()

    if not out_mp4.exists():
        raise RuntimeError(f"ED_L01_DepthHero 未产出文件: {out_mp4}")

    if metrics_out is not None and overlap_samples_px:
        med_ov = float(np.median(overlap_samples_px))
        metrics_out["ed_l01_head_overlap_px"] = int(round(med_ov))
        metrics_out["ed_l01_crown_y_px"] = int(round(headline_bottom_y - med_ov))
        metrics_out["ed_l01_scale"] = round(actual_scale, 3)
