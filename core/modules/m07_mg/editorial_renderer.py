"""M07 Plan-A Editorial & 3D Renderer thin Facade.

All runtime plumbing, HTML/CSS/JS templates, and 3D molds live in:
- `modules/m07_mg/runtime/{chromium,registry,vision_matte}.py`
- `modules/m07_mg/web_2d/{shell.html,layouts/ed_l01..ed_l12.js}`
- `modules/m07_mg/web_3d/{stage_shell.html,rig.js,specs.json,molds/*.js}`

This module preserves every legacy public and internal export for seamless
compatibility with `m08_compose/aroll_studio.py` and existing tests.
"""
from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from modules.m07_mg.runtime.chromium import (
    chromium_launch_args as _chromium_launch_args,
    detect_m07_video_encoder,
    find_chromium_executable as _find_chromium_executable,
    font_file_uris as _font_file_uris,
    open_checked_page,
    safe_ffmpeg_pipe,
    slice_mp4_frames as _slice_mp4_frames,
)
from modules.m07_mg.runtime.registry import (
    ED_3D_SPECS,
    EDITORIAL_LAYOUTS,
    MOTION_PRIMITIVES,
    MOTION_TOKENS,
    PLAN_A_CHASSIS,
    available_3d_molds,
    build_editorial_3d_html as _build_editorial_3d_html,
    build_editorial_html as _build_editorial_html,
    img_to_data_url as _img_to_data_url,
    is_editorial_template,
    validate_editorial_props,
)
from modules.m07_mg.runtime.vision_matte import (
    apply_jqq_sticker_outline,
    build_jqq_sticker_masks,
    extract_person_matte_vision,
    render_depth_hero_composite,
)

# Backwards-compatible internal name imported by m08_compose/aroll_studio.py
_extract_foreground_matte_vision = extract_person_matte_vision


def _build_scene_html(
    template_id: str,
    props: dict[str, Any],
    rel_cues: list[float],
    duration_s: float,
    edl_idx: int,
) -> str:
    if template_id.startswith("ED_3D_"):
        return _build_editorial_3d_html(template_id, props, rel_cues, duration_s, edl_idx)
    return _build_editorial_html(template_id, props, rel_cues, duration_s, edl_idx)


def render_editorial_mp4(
    template_id: str,
    props: dict[str, Any],
    rel_cues: list[float],
    duration_s: float,
    out_mp4: Path,
    *,
    edl_idx: int = 0,
    seg_start: float = 0.0,
    cut_mp4: Path | None = None,
    fps: int = 30,
    handle_in_frames: int = 0,
    handle_out_frames: int = 0,
    ext_out_mp4: Path | None = None,
    metrics_out: dict[str, Any] | None = None,
    transparent: bool = False,
) -> Path:
    """Render any `ED_*` / `ED_3D_*` template deterministically to 1080×1440 30fps CFR muted MP4."""
    validate_editorial_props(template_id, props)
    exec_path = _find_chromium_executable()
    n_frames = max(1, int(round(duration_s * fps)))
    h_in = max(0, int(handle_in_frames))
    h_out = max(0, int(handle_out_frames))
    total_frames = h_in + n_frames + h_out

    out_mp4 = Path(out_mp4)
    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    target_mp4 = Path(ext_out_mp4) if (ext_out_mp4 is not None and (h_in > 0 or h_out > 0)) else out_mp4
    target_mp4.parent.mkdir(parents=True, exist_ok=True)

    html_str = _build_scene_html(template_id, props, rel_cues, duration_s, edl_idx)
    shot_kw: dict[str, Any] = {"type": "png", "omit_background": True} if transparent else {"type": "jpeg", "quality": 92}
    pipe_codec = "png" if transparent else "mjpeg"

    with tempfile.TemporaryDirectory(prefix="ed_render_") as td:
        html_path = Path(td) / "scene.html"
        html_path.write_text(html_str, encoding="utf-8")

        with open_checked_page(html_path, template_id=template_id, exec_path=exec_path) as handle:
            page = handle.page
            if template_id == "ED_L01_DepthHero":
                # Streaming single-frame decode + composite (no multi-GB Python frame lists)
                def _bg_provider(f_idx: int) -> np.ndarray:
                    t = (f_idx - h_in) / float(fps)
                    page.evaluate(f"window.__seek({t:.6f})")
                    handle.assert_ok(f"seek f={f_idx}")
                    img_bytes = page.screenshot(**({"type": "png"} if transparent else {"type": "jpeg", "quality": 92}))
                    arr = np.frombuffer(img_bytes, dtype=np.uint8)
                    bgr = cv2.imdecode(arr, cv2.IMREAD_COLOR)
                    if bgr is None:
                        raise RuntimeError(f"ED_L01_DepthHero 背景帧解码失败: f={f_idx}")
                    return bgr

                render_depth_hero_composite(
                    _bg_provider,
                    total_frames,
                    target_mp4,
                    cut_mp4=cut_mp4,
                    seg_start=max(0.0, seg_start - h_in / float(fps)),
                    props=props,
                    fps=fps,
                    metrics_out=metrics_out,
                )
            else:
                enc_args = detect_m07_video_encoder(bitrate="12M", crf=14)
                cmd = [
                    "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
                    "-f", "image2pipe", "-vcodec", pipe_codec, "-framerate", str(fps), "-i", "-",
                    "-an", *enc_args,
                    "-fps_mode", "cfr", "-r", str(fps),
                    "-movflags", "+faststart", str(target_mp4),
                ]
                with safe_ffmpeg_pipe(cmd, timeout_s=240, label=f"editorial pipe {template_id}") as proc:
                    assert proc.stdin is not None
                    for f_idx in range(total_frames):
                        t = (f_idx - h_in) / float(fps)
                        page.evaluate(f"window.__seek({t:.6f})")
                        if f_idx == 0 or f_idx == total_frames - 1 or (f_idx % 30 == 0):
                            handle.assert_ok(f"seek f={f_idx}")
                        frame_bytes = page.screenshot(**shot_kw)
                        proc.stdin.write(frame_bytes)

    if not target_mp4.exists():
        raise RuntimeError(f"editorial 渲染未产出文件: {target_mp4}")

    if target_mp4.resolve() != out_mp4.resolve():
        _slice_mp4_frames(target_mp4, out_mp4, start_frame=h_in, n_frames=n_frames, fps=fps)

    return out_mp4


render_editorial_clip = render_editorial_mp4


def render_editorial_still(
    template_id: str,
    props: dict[str, Any],
    rel_cues: list[float],
    duration_s: float,
    out_path: Path,
    *,
    edl_idx: int = 0,
    at_time_s: float | None = None,
) -> Path:
    """Fast single-frame still render (PNG or JPEG by suffix) with mandatory cleanup."""
    validate_editorial_props(template_id, props)
    exec_path = _find_chromium_executable()
    html_str = _build_scene_html(template_id, props, rel_cues, duration_s, edl_idx)
    if at_time_s is not None:
        settle_t = max(0.0, min(float(duration_s), float(at_time_s)))
    else:
        settle_t = min(
            max(0.2, duration_s - 0.15),
            max(duration_s * 0.72, (max(rel_cues) + 0.25) if rel_cues else 1.5),
        )

    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    img_type = "png" if out_path.suffix.lower() == ".png" else "jpeg"

    with tempfile.TemporaryDirectory(prefix="ed_still_") as td:
        html_path = Path(td) / "scene.html"
        html_path.write_text(html_str, encoding="utf-8")
        with open_checked_page(html_path, template_id=template_id, exec_path=exec_path) as handle:
            handle.page.evaluate(f"window.__seek({settle_t:.6f})")
            handle.assert_ok(f"still t={settle_t:.3f}")
            shot_kw: dict[str, Any] = {"path": str(out_path), "type": img_type}
            if img_type == "jpeg":
                shot_kw["quality"] = 88
            handle.page.screenshot(**shot_kw)
    return out_path


__all__ = [
    "ED_3D_SPECS",
    "EDITORIAL_LAYOUTS",
    "MOTION_PRIMITIVES",
    "MOTION_TOKENS",
    "PLAN_A_CHASSIS",
    "_build_editorial_3d_html",
    "_build_editorial_html",
    "_chromium_launch_args",
    "_extract_foreground_matte_vision",
    "_find_chromium_executable",
    "_font_file_uris",
    "_img_to_data_url",
    "_slice_mp4_frames",
    "apply_jqq_sticker_outline",
    "available_3d_molds",
    "build_jqq_sticker_masks",
    "extract_person_matte_vision",
    "is_editorial_template",
    "render_editorial_clip",
    "render_editorial_mp4",
    "render_editorial_still",
    "validate_editorial_props",
]
