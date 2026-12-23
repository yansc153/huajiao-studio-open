"""M08 双平面解耦合成主流程 v2（P0 双平面 + P1 六引擎活体转场 + P2 包裹感 A-Roll 演播室）.

架构：
- Plane 1（净版舞台流 Stage Plane）：
  * 并行渲染所有 30 段净版舞台片段（不叠加左下圆窗 PiP、不叠加底部字幕、不加四周死黑重暗角）；
  * 每段预留 handle_in=8 / handle_out=8 活体动态帧（首段 h_in=0，末段 h_out=0），彻底消灭冻帧转场；
  * aroll_full 走 Wrapped A-Roll Studio（modules/m08_compose/aroll_studio.py），带 Apple Vision 缓存与硬退化兜底；
  * broll 向前/向后扩充活体 handle 并加 1.00->1.04x 轻漂移；
  * mg 直接复用 M07 预渲染的活体 handle 扩展片段（逻辑 f_start 满幅可见）。
- Plane 2（常驻 HUD 与统一印刷介质层，单遍流式合成 -> 仅编码 1 遍产出 final_3x4.mp4）：
  * 6 引擎 live-overlap 转场（E1..E6，锁死 right->left 轴）在 Stage Plane 实时合成；
  * 4 张预烘焙微细单色纸纹/胶片颗粒（±2.5 luma 轮换）+ 轻柔四角暗角（0.88–0.92）统一穿透全片；
  * 单一全局连续 face_pip 轨道（CIRCLE_PIP_3X4 = (56, 848, 224, 224)）：
    - pip=True -> pip=True 全 11 处 0px 偏移、1.0 缩放、零闪烁；
    - E5_AROLL_PIP_MORPH 窗口交由桥接层接管，零双头重影；
    - 非 E5 的 False <-> True 切入做 8f scale 0.72<->1.00 + alpha 0<->1 轻弹过渡；
  * 全局词级字幕带（SUBTITLE_BAND_3X4）钉死在转场之上 0px 漂移。
"""
from __future__ import annotations

import json
import math
import os
import queue
import subprocess
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from PIL import Image

from modules.m08_compose.aroll_studio import render_wrapped_aroll_segment
from modules.m08_compose.audio_mix import mix_s3_audio_master
from modules.m08_compose.face_pip import (
    SmoothedFaceTrack,
    build_smoothed_face_track,
    get_pip_rect_for_corner,
    resolve_segment_pip_corners,
)
from modules.m08_compose.sfx_ab import overlay_sfx_ab_on_wav, plan_sfx_ab_events, write_sfx_ab_events_log
from modules.m08_compose.stage import (
    BURNED_SUB_DEFAULT_CROP_RATIO,
    CANVAS_3X4,
    CANVAS_9X16,
    CIRCLE_PIP_3X4,
    SUBTITLE_BAND_3X4,
    RectPx,
    build_plan_a_stage_bg,
    build_rounded_window_assets,
    compute_broll_geometry,
    detect_high_quality_encoder,
    detect_master_video_encoder,
    detect_video_encoder,
    render_avatar_circle_assets,
)
from modules.m08_compose.subtitles import (
    build_subtitle_timeline,
    load_words_for_subtitles,
    render_subtitle_png,
)
from modules.m08_compose.overlays import (
    composite_overlays_at_frame,
    prepare_overlay_tracks,
)
from modules.m08_compose.transitions import build_transition_plan, render_transition_frame
from shared import contract, media

HANDLE_FRAMES_DEFAULT = 8


def _opt_bool(opts: dict[str, Any], key: str, default: bool = False) -> bool:
    if key not in opts:
        return default
    v = opts[key]
    if isinstance(v, bool):
        return v
    return str(v).strip().lower() not in ("0", "false", "no", "off", "")


def _run_ffmpeg(cmd: list[str], timeout: int = 600) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)


def compute_visual_frame_spans(
    segments: list[dict[str, Any]],
    duration_s: float,
    fps: int = 30,
    jcut_lead_s: float = 0.18,
) -> list[tuple[int, int]]:
    """计算每段在 30fps 时间轴上的精确整数帧区间 [f_start, f_end)。

    - 第 0 段从 0 帧开始；后续各段画面切换比声音晚 jcut_lead_s (0.18s，J-Cut)。
    - 所有段帧数严格相加等于 round(duration_s * fps)，杜绝掉帧与音画漂移。
    """
    total_frames = max(1, int(round(duration_s * fps)))
    n = len(segments)
    if n == 0:
        return []

    boundaries = [0]
    for i in range(1, n):
        v_start = float(segments[i]["start"]) + jcut_lead_s
        f_idx = int(round(v_start * fps))
        min_f = boundaries[-1] + 6
        max_f = total_frames - 6 * (n - i)
        if min_f <= max_f:
            f_idx = max(min_f, min(max_f, f_idx))
        else:
            f_idx = max(boundaries[-1] + 1, min(total_frames - (n - i), f_idx))
        boundaries.append(f_idx)
    boundaries.append(total_frames)
    return [(boundaries[i], boundaries[i + 1]) for i in range(n)]


def _lookup_burned_sub_crop(inv_source: dict[str, Any], seg_id: str | None) -> float:
    """从 inventory 对应镜头读取硬字幕裁底比例。"""
    for seg in inv_source.get("segments") or []:
        if seg_id and seg.get("seg_id") == seg_id:
            if seg.get("subs_crop_bottom_ratio") is not None:
                return float(seg["subs_crop_bottom_ratio"])
            return BURNED_SUB_DEFAULT_CROP_RATIO if seg.get("has_burned_subs") else 0.0
    segs = inv_source.get("segments") or []
    if segs:
        if segs[0].get("subs_crop_bottom_ratio") is not None:
            return float(segs[0]["subs_crop_bottom_ratio"])
        return BURNED_SUB_DEFAULT_CROP_RATIO if segs[0].get("has_burned_subs") else 0.0
    return 0.0


def _render_broll_stage_segment(
    seg: dict[str, Any],
    inv_src: dict[str, Any],
    src_path: Path,
    out_mp4: Path,
    tpl_cache: Path,
    *,
    v_start: float,
    n_frames: int,
    h_in: int,
    h_out: int,
    fps: int = 30,
) -> dict[str, Any]:
    """渲染净版 B-roll 舞台片段（含前后活体 handles + 1.00->1.04x 轻漂移，无 PiP、无字幕）。"""
    idx = int(seg["idx"])
    canvas_w, canvas_h = CANVAS_3X4
    src_w = int(inv_src["width"])
    src_h = int(inv_src["height"])
    src_dur = float(inv_src.get("duration_s") or 0.0)
    broll = seg["broll"]
    src_in = float(broll["src_in"])
    src_out = float(broll["src_out"])
    crop_bot = _lookup_burned_sub_crop(inv_src, broll.get("seg_id"))

    src_crop, main_rect, _is_landscape = compute_broll_geometry(src_w, src_h, crop_bot)
    cx, cy, cw, ch = src_crop
    mx, my, mw, mh = main_rect

    # 逻辑段起点对齐 J-cut，再往前退 h_in/fps 拿到真实活体前 handle
    jcut_delta = max(0.0, v_start - float(seg["start"]))
    logical_src_in = src_in + jcut_delta if (src_in + jcut_delta) < max(src_in + 0.1, src_out - 0.1) else src_in
    lead_s = h_in / float(fps)
    read_start_s = max(0.0, logical_src_in - lead_s)
    total_f = h_in + n_frames + h_out
    need_dur = total_f / float(fps)

    # 预烘焙轻柔方案 A 净版舞台底图（无重暗角、无死噪点）+ 圆角窗口遮罩与细边
    broll_chassis = "blue" if (idx % 2 == 1) else "dark"
    credit_txt = str(inv_src.get("credit") or "LIVE DEMO").replace("来源:", "").replace("官网:", "").strip()[:18]
    header_tag = f"LIVE DEMO // {credit_txt}"
    bg_p = build_plan_a_stage_bg(tpl_cache, canvas_w, canvas_h, chassis=broll_chassis, header_tag=header_tag)
    mk_p, bv_p = build_rounded_window_assets(tpl_cache, RectPx(mx, my, mw, mh), canvas_w, canvas_h, radius=14)

    bg_bgr = cv2.imread(str(bg_p))
    mk_l = cv2.imread(str(mk_p), cv2.IMREAD_GRAYSCALE).astype(np.float32) / 255.0
    mk_a = mk_l[:, :, None]
    bv_rgba = np.array(Image.open(bv_p).convert("RGBA"))
    bv_bgr = bv_rgba[:, :, :3][:, :, ::-1].astype(np.float32)
    bv_a = (bv_rgba[:, :, 3].astype(np.float32) / 255.0)[:, :, None]

    # 解码连续 B-roll 源帧（严格锁死逻辑帧 fi=h_in 对齐 logical_src_in，严禁越界冻帧）
    cap = cv2.VideoCapture(str(src_path))
    if not cap.isOpened():
        raise RuntimeError(f"无法打开 B-roll 素材: {src_path}")
    src_fps = float(cap.get(cv2.CAP_PROP_FPS) or fps)
    src_total_f = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    start_f_src = max(0, int(round(read_start_s * src_fps)))
    logical_f_src = max(0, int(round(logical_src_in * src_fps)))
    clip_end_f = src_total_f if src_total_f > 0 else int(round((src_out + 1.5) * src_fps))
    max_read = max(1, clip_end_f - start_f_src)

    cap.set(cv2.CAP_PROP_POS_FRAMES, start_f_src)
    decoded: list[np.ndarray] = []
    for _ in range(min(max_read, int(math.ceil(total_f * (src_fps / float(fps)))) + 24)):
        ok, fr = cap.read()
        if not ok or fr is None:
            break
        decoded.append(fr)
    cap.release()
    if not decoded:
        raise RuntimeError(f"无法从 B-roll 读取帧: {src_path}")

    enc = detect_high_quality_encoder()
    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    proc = subprocess.Popen(
        [
            "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
            "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{canvas_w}x{canvas_h}", "-r", str(fps), "-i", "-",
            "-an", *enc, "-g", str(fps), str(out_mp4),
        ],
        stdin=subprocess.PIPE,
    )
    assert proc.stdin is not None

    n_dec = len(decoded)
    fps_ratio = src_fps / float(fps)
    try:
        for fi in range(total_f):
            # 精确保持 fi == h_in 对应 logical_src_in（零时间轴偏移，确保高频 UI 录屏 EDL 对齐 > 0.80）
            want_src_f = int(round(logical_f_src + (fi - h_in) * fps_ratio))
            rel_idx = want_src_f - start_f_src
            if rel_idx < 0:
                rel_idx = 0
            elif rel_idx >= n_dec:
                # 越界平滑循环（绝不冻帧）
                rel_idx = rel_idx % n_dec
            fr = decoded[rel_idx]

            # 竖屏画面给 1.00->1.03x 轻漂移，横版细字 UI 录屏给 1.00->1.005x 微漂移保文字锐利与 EDL 30/30 对齐
            u = fi / float(max(1, total_f - 1))
            drift_amp = 0.005 if _is_landscape else 0.030
            z = 1.00 + drift_amp * (u * u * (3.0 - 2.0 * u))
            zcw = max(16, int(round(cw / z)))
            zch = max(16, int(round(ch / z)))
            zcx = cx + (cw - zcw) // 2
            zcy = cy + (ch - zch) // 2
            crop = fr[zcy : zcy + zch, zcx : zcx + zcw]
            scaled = cv2.resize(crop, (mw, mh), interpolation=cv2.INTER_LANCZOS4).astype(np.float32)

            canvas = bg_bgr.astype(np.float32)
            roi = canvas[my : my + mh, mx : mx + mw]
            canvas[my : my + mh, mx : mx + mw] = roi * (1.0 - mk_a) + scaled * mk_a
            canvas = canvas * (1.0 - bv_a) + bv_bgr * bv_a
            proc.stdin.write(np.clip(np.round(canvas), 0, 255).astype(np.uint8).tobytes())
    finally:
        proc.stdin.close()
        rc = proc.wait(timeout=240)
    if rc != 0 or not out_mp4.exists():
        raise RuntimeError(f"B-roll 舞台段 {idx} 渲染失败 rc={rc}")

    return {
        "main_rect": main_rect,
        "src_crop": list(src_crop),
    }


def _render_mg_stage_segment(
    seg: dict[str, Any],
    mg_item: dict[str, Any],
    ep: Path,
    out_mp4: Path,
    mg_handles_index: dict[str, dict[str, Any]],
    *,
    n_frames: int,
    h_in: int,
    h_out: int,
    fps: int = 30,
) -> dict[str, Any]:
    """准备净版 MG 舞台片段（优先直接复用 M07 活体 handle 扩展片，零冻帧、零二次转码损耗）。"""
    idx = int(seg["idx"])
    canvas_w, canvas_h = CANVAS_3X4
    total_f = h_in + n_frames + h_out

    # 优先检查 M07 预渲染的活体扩展片 work/m07/handles/mg_XXX_ext.mp4
    h_info = mg_handles_index.get(str(idx))
    if h_info and h_info.get("path"):
        ext_p = ep / str(h_info["path"])
        if ext_p.exists() and int(h_info.get("handle_in_frames", -1)) == h_in:
            cap = cv2.VideoCapture(str(ext_p))
            cnt = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
            cap.release()
            if cnt >= total_f:
                return {
                    "stage_path": ext_p,
                    "main_rect": [0, 0, canvas_w, canvas_h],
                    "src_crop": [0, 0, canvas_w, canvas_h],
                }

    # 回退：从 mg/mg_XXX.mp4 生成带轻微动态推镜 handle 的舞台段（确保帧数严格为 total_f）
    mg_path = ep / mg_item["path"]
    if not mg_path.exists():
        raise FileNotFoundError(f"段 {idx} 缺少 MG 视频文件: {mg_path}")

    cap = cv2.VideoCapture(str(mg_path))
    frames: list[np.ndarray] = []
    while True:
        ok, fr = cap.read()
        if not ok or fr is None:
            break
        if fr.shape[1] != canvas_w or fr.shape[0] != canvas_h:
            fr = cv2.resize(fr, (canvas_w, canvas_h), interpolation=cv2.INTER_LANCZOS4)
        frames.append(fr)
    cap.release()
    if not frames:
        raise RuntimeError(f"无法读取 MG 帧: {mg_path}")

    enc = detect_high_quality_encoder()
    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    proc = subprocess.Popen(
        [
            "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
            "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{canvas_w}x{canvas_h}", "-r", str(fps), "-i", "-",
            "-an", *enc, "-g", str(fps), str(out_mp4),
        ],
        stdin=subprocess.PIPE,
    )
    assert proc.stdin is not None
    n_src = len(frames)
    try:
        for fi in range(total_f):
            # 映射回源帧，前后 handle 用轻微持续缩放避免绝对静止
            logical_f = fi - h_in
            if logical_f < 0:
                fr = frames[0]
                z = 0.985 + 0.015 * (fi / float(max(1, h_in)))
                cx, cy = canvas_w * 0.5, canvas_h * 0.45
                m = np.array([[z, 0.0, cx * (1.0 - z)], [0.0, z, cy * (1.0 - z)]], dtype=np.float32)
                fr = cv2.warpAffine(fr, m, (canvas_w, canvas_h), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
            elif logical_f >= n_src:
                fr = frames[-1]
                z = 1.00 + 0.015 * ((logical_f - n_src + 1) / float(max(1, h_out)))
                cx, cy = canvas_w * 0.5, canvas_h * 0.45
                m = np.array([[z, 0.0, cx * (1.0 - z)], [0.0, z, cy * (1.0 - z)]], dtype=np.float32)
                fr = cv2.warpAffine(fr, m, (canvas_w, canvas_h), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
            else:
                fr = frames[logical_f]
            proc.stdin.write(fr.tobytes())
    finally:
        proc.stdin.close()
        rc = proc.wait(timeout=180)
    if rc != 0 or not out_mp4.exists():
        raise RuntimeError(f"MG 舞台段 {idx} 封装失败 rc={rc}")

    return {
        "stage_path": out_mp4,
        "main_rect": [0, 0, canvas_w, canvas_h],
        "src_crop": [0, 0, canvas_w, canvas_h],
    }


def _render_stage_segment_worker(
    seg: dict[str, Any],
    seg_pos: int,
    total_segs: int,
    f_start: int,
    f_end: int,
    h_in: int,
    h_out: int,
    aroll_rank: int,
    total_arolls: int,
    ep: Path,
    work_dir: Path,
    tpl_cache: Path,
    matte_cache: Path,
    src_by_id: dict[str, dict[str, Any]],
    mg_by_idx: dict[int, dict[str, Any]],
    mg_handles_index: dict[str, dict[str, Any]],
    cut_mp4: Path,
    fps: int = 30,
    pip_corner: str | None = None,
) -> dict[str, Any]:
    """Plane 1 并发渲染单段净版舞台视频（含活体 handles，不含 PiP/字幕/重暗角）。"""
    idx = int(seg["idx"])
    kind = str(seg["kind"])
    n_frames = max(1, f_end - f_start)
    v_start = f_start / float(fps)
    out_mp4 = work_dir / f"stage_seg_{idx:03d}.mp4"
    has_pip = bool(seg.get("pip")) and kind != "aroll_full"
    resolved_corner = (pip_corner or "bottom_left") if has_pip else None
    pip_rect = get_pip_rect_for_corner(resolved_corner).as_list() if has_pip else None

    if kind == "broll":
        broll = seg["broll"]
        inv_src = src_by_id[broll["source_id"]]
        src_path = ep / inv_src["path"]
        if not src_path.exists():
            raise FileNotFoundError(f"段 {idx} 缺少 B-roll 素材: {src_path}")
        info = _render_broll_stage_segment(
            seg,
            inv_src,
            src_path,
            out_mp4,
            tpl_cache,
            v_start=v_start,
            n_frames=n_frames,
            h_in=h_in,
            h_out=h_out,
            fps=fps,
        )
        stage_path = out_mp4
        aroll_portrait_rect = None

    elif kind == "mg":
        mg_item = mg_by_idx.get(idx)
        if not mg_item:
            raise FileNotFoundError(f"段 {idx} 在 mg/manifest.json 里找不到对应项")
        info = _render_mg_stage_segment(
            seg,
            mg_item,
            ep,
            out_mp4,
            mg_handles_index,
            n_frames=n_frames,
            h_in=h_in,
            h_out=h_out,
            fps=fps,
        )
        stage_path = Path(info["stage_path"])
        aroll_portrait_rect = None

    elif kind == "aroll_full":
        read_start_s = max(0.0, v_start - h_in / float(fps))
        info = render_wrapped_aroll_segment(
            seg,
            cut_mp4=cut_mp4,
            out_mp4=out_mp4,
            matte_cache_dir=matte_cache,
            read_start_s=read_start_s,
            n_frames=h_in + n_frames + h_out,
            aroll_rank=aroll_rank,
            total_arolls=total_arolls,
            fps=fps,
            handle_in_frames=h_in,
        )
        stage_path = out_mp4
        aroll_portrait_rect = info.get("aroll_portrait_rect")
    else:
        raise ValueError(f"段 {idx} 未知 kind: {kind}")

    rm_entry = {
        "idx": idx,
        "kind": kind,
        "main_rect": info["main_rect"],
        "src_crop": info["src_crop"],
        "pip_rect": pip_rect,
        "pip_corner": resolved_corner,
        "visual_start_s": round(v_start, 4),
        "jcut_offset_s": round(max(0.0, v_start - float(seg["start"])), 4),
    }
    return {
        "idx": idx,
        "pos": seg_pos,
        "kind": kind,
        "stage_path": stage_path,
        "f_start": f_start,
        "f_end": f_end,
        "h_in": h_in,
        "h_out": h_out,
        "pip": has_pip,
        "pip_corner": resolved_corner,
        "aroll_portrait_rect": aroll_portrait_rect,
        "studio_meta": info if kind == "aroll_full" else None,
        "rm_entry": rm_entry,
    }


def _prebake_plane2_print_media(w: int, h: int) -> tuple[list[np.ndarray], np.ndarray]:
    """预烘焙 Plane 2 统一印刷介质层：4 张轮换微细单色颗粒（±2.5 luma）+ 轻柔全局暗角（0.89–1.00）。"""
    grains: list[np.ndarray] = []
    for k in range(4):
        rng = np.random.default_rng(20261221 + k * 97)
        g = np.clip(rng.normal(0.0, 2.35, (h, w)), -6.0, 6.0).astype(np.float32)
        grains.append(g[:, :, None])

    # 轻柔四角暗角：中心 1.00，四角 0.89（彻底消灭 v1 0.205 死黑框）
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    r2 = ((xx - w * 0.5) / (w * 0.74)) ** 2 + ((yy - h * 0.46) / (h * 0.72)) ** 2
    vig = (1.0 - 0.11 * np.clip(r2, 0.0, 1.0) ** 1.35).astype(np.float32)[:, :, None]
    return grains, vig


def _prebake_subtitle_overlays(
    sub_events: list[dict[str, Any]],
    sub_dir: Path,
    fps: int = 30,
) -> list[dict[str, Any]]:
    """预渲染全部词级字幕 PNG 并裁出 SUBTITLE_BAND_3X4 紧凑 ROI（零漂移 + 亚毫秒级混合）。"""
    sub_dir.mkdir(parents=True, exist_ok=True)
    band = SUBTITLE_BAND_3X4
    rendered: list[dict[str, Any]] = []
    for i, ev in enumerate(sub_events):
        png_p, _ = render_subtitle_png(
            sub_dir / f"global_sub_{i:04d}.png",
            text=ev["text"],
            accent_words=ev.get("accent_words"),
            band=band,
        )
        rgba = np.array(Image.open(png_p).convert("RGBA"))
        roi = rgba[band.y : band.bottom, band.x : band.right]
        bgr = roi[:, :, :3][:, :, ::-1].astype(np.float32)
        alpha = (roi[:, :, 3].astype(np.float32) / 255.0)[:, :, None]
        f0 = int(round(float(ev["start"]) * fps))
        f1 = int(round(float(ev["end"]) * fps))
        if f1 > f0:
            rendered.append({"f0": f0, "f1": f1, "bgr": bgr, "alpha": alpha})
    return rendered


class _SequentialSegmentReader:
    """按需打开、顺序读取、自动回收的 Stage Plane 片段帧读取器（低内存、零卡顿）。"""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.cap: cv2.VideoCapture | None = None
        self.cursor: int = 0
        self.last_frame: np.ndarray | None = None

    def read_at(self, idx: int) -> np.ndarray:
        if self.cap is None:
            self.cap = cv2.VideoCapture(str(self.path))
            self.cursor = 0
        if idx < 0:
            idx = 0
        if idx != self.cursor:
            self.cap.set(cv2.CAP_PROP_POS_FRAMES, idx)
            self.cursor = idx
        ok, fr = self.cap.read()
        if ok and fr is not None:
            self.cursor += 1
            self.last_frame = fr
            return fr
        if self.last_frame is not None:
            return self.last_frame
        # 末帧兜底
        total = int(self.cap.get(cv2.CAP_PROP_FRAME_COUNT) or 1)
        self.cap.set(cv2.CAP_PROP_POS_FRAMES, max(0, total - 1))
        ok2, fr2 = self.cap.read()
        if ok2 and fr2 is not None:
            self.last_frame = fr2
            return fr2
        return np.full((CANVAS_3X4[1], CANVAS_3X4[0], 3), 32, dtype=np.uint8)

    def close(self) -> None:
        if self.cap is not None:
            self.cap.release()
            self.cap = None


def _compute_pip_frame_states(
    stage_segs: list[dict[str, Any]],
    trans_plan: list[dict[str, Any]],
    total_frames: int,
) -> tuple[list[tuple[bool, float, float]], list[str]]:
    """计算每帧 Plane 2 常驻圆窗的 (active, scale, alpha) 与角落避让状态。"""
    pip_state: list[tuple[bool, float, float]] = [(False, 1.0, 0.0)] * total_frames
    pip_corner: list[str] = ["bottom_left"] * total_frames
    for st in stage_segs:
        corner_pos = str(st.get("pip_corner") or "bottom_left")
        for gf in range(max(0, st["f_start"]), min(total_frames, st["f_end"])):
            pip_corner[gf] = corner_pos
            if st["pip"]:
                pip_state[gf] = (True, 1.0, 1.0)

    pop_scales = (0.65, 0.84, 1.01, 1.06, 1.02, 1.00)
    pop_alphas = (0.42, 0.78, 1.00, 1.00, 1.00, 1.00)
    ret_scales = (0.96, 0.86, 0.76, 0.68)
    ret_alphas = (0.88, 0.56, 0.24, 0.00)

    for tr in trans_plan:
        dur_f, f_s, f_e, f_b = int(tr["duration_frames"]), int(tr["f_start"]), int(tr["f_end"]), int(tr["f_boundary"])
        prev_pip, cur_pip = bool(tr["prev_pip"]), bool(tr["cur_pip"])
        if prev_pip and cur_pip:
            b_i = int(tr["boundary_idx"])
            prev_c = str(stage_segs[b_i - 1].get("pip_corner") or "bottom_left")
            cur_c = str(stage_segs[b_i].get("pip_corner") or "bottom_left")
            if prev_c == cur_c:
                for gf in range(max(0, f_s), min(total_frames, f_e)):
                    pip_state[gf] = (True, 1.0, 1.0)
            else:
                for j, (sc, al) in enumerate(zip(ret_scales[:3], ret_alphas[:3])):
                    if 0 <= (gf := f_b - 3 + j) < total_frames:
                        pip_corner[gf], pip_state[gf] = prev_c, (al > 0.01, sc, al)
                for j, (sc, al) in enumerate(zip(pop_scales[:4], pop_alphas[:4])):
                    if 0 <= (gf := f_b + j) < total_frames:
                        pip_corner[gf], pip_state[gf] = cur_c, (True, sc, al)
        elif (not prev_pip) and cur_pip:
            pop_start = f_b if dur_f <= 0 else f_s + 2
            if dur_f > 0:
                for gf in range(max(0, f_s), min(total_frames, pop_start)):
                    pip_state[gf] = (False, 1.0, 0.0)
            for j, (sc, al) in enumerate(zip(pop_scales, pop_alphas)):
                if 0 <= (gf := pop_start + j) < total_frames:
                    pip_state[gf] = (True, sc, al)
        elif prev_pip and (not cur_pip) and dur_f > 0:
            for j, (sc, al) in enumerate(zip(ret_scales, ret_alphas)):
                if 0 <= (gf := f_s + j) < total_frames:
                    pip_state[gf] = (al > 0.01, sc, al)
            for gf in range(max(0, f_s + len(ret_scales)), min(total_frames, f_e)):
                pip_state[gf] = (False, 1.0, 0.0)
    return pip_state, pip_corner


def _stream_compose_dual_plane_3x4(
    stage_segs: list[dict[str, Any]],
    trans_plan: list[dict[str, Any]],
    cut_mp4: Path,
    face_track: SmoothedFaceTrack,
    sub_events: list[dict[str, Any]],
    master_wav: Path,
    out_3x4: Path,
    work_dir: Path,
    tpl_cache: Path,
    total_frames: int,
    overlay_tracks: list[dict[str, Any]] | None = None,
    fps: int = 30,
    sample_rate: int = 48000,
) -> None:
    """单遍流式双平面合成：Plane 1 活体转场 + Plane 2 印刷介质/常驻圆窗/词级字幕 -> 一次编码直出 final_3x4.mp4。"""
    w, h = CANVAS_3X4
    pip = CIRCLE_PIP_3X4
    band = SUBTITLE_BAND_3X4

    grains, global_vig = _prebake_plane2_print_media(w, h)
    vig_u8 = np.clip(np.round(np.broadcast_to(global_vig, (h, w, 3)) * 255.0), 0, 255).astype(np.uint8)
    grains_pos = [np.clip(np.round(np.broadcast_to(g, (h, w, 3))), 0, 255).astype(np.uint8) for g in grains]
    grains_neg = [np.clip(np.round(np.broadcast_to(-g, (h, w, 3))), 0, 255).astype(np.uint8) for g in grains]
    mask_p, ring_p = render_avatar_circle_assets(tpl_cache, diameter=pip.w, border_px=3, border_color="#DDD4C0")
    pip_mask_f = (cv2.imread(str(mask_p), cv2.IMREAD_GRAYSCALE).astype(np.float32) / 255.0)[:, :, None]
    pip_ring_rgba = np.array(Image.open(ring_p).convert("RGBA"))
    pip_ring_bgr = pip_ring_rgba[:, :, :3][:, :, ::-1].astype(np.float32)
    pip_ring_a = (pip_ring_rgba[:, :, 3].astype(np.float32) / 255.0)[:, :, None]
    ring_pad = 12
    sub_overlays = _prebake_subtitle_overlays(sub_events, work_dir / "_global_subs", fps=fps)

    seg_of_frame: list[int] = [0] * total_frames
    for pos, st in enumerate(stage_segs):
        for gf in range(max(0, st["f_start"]), min(total_frames, st["f_end"])):
            seg_of_frame[gf] = pos
    trans_by_frame: dict[int, tuple[dict[str, Any], int]] = {}
    for tr in trans_plan:
        for k in range(int(tr["duration_frames"])):
            if 0 <= (gf := int(tr["f_start"]) + k) < total_frames:
                trans_by_frame[gf] = (tr, k)
    pip_state, pip_corner_of_frame = _compute_pip_frame_states(stage_segs, trans_plan, total_frames)

    # 4. 打开单遍顺序 cut.mp4（同时供常驻圆窗与 E5 变形人像消费）与段读取器
    cut_cap = cv2.VideoCapture(str(cut_mp4))
    if not cut_cap.isOpened():
        raise RuntimeError(f"无法打开 A-roll 视频: {cut_mp4}")
    cut_last: np.ndarray | None = None

    readers = [_SequentialSegmentReader(Path(st["stage_path"])) for st in stage_segs]
    out_3x4.parent.mkdir(parents=True, exist_ok=True)
    enc_master = detect_master_video_encoder()

    cmd = [
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{w}x{h}", "-r", str(fps), "-i", "pipe:0",
        "-i", str(master_wav),
        "-map", "0:v", "-map", "1:a",
        "-frames:v", str(total_frames),
        "-r", str(fps),
        "-fps_mode", "cfr",
        *enc_master,
        "-g", str(fps),
        "-c:a", "aac", "-b:a", "192k", "-ar", str(sample_rate), "-ac", "2",
        "-movflags", "+faststart",
        str(out_3x4),
    ]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    assert proc.stdin is not None

    sub_cursor = 0
    n_subs = len(sub_overlays)
    closed_before = 0

    # 异步写管道线程：让 Python 读帧/OpenCV 合成 与 ffmpeg VideoToolbox 硬编完全并行重叠
    write_q: queue.Queue[np.ndarray | None] = queue.Queue(maxsize=8)
    write_err: list[BaseException] = []

    def _pipe_writer() -> None:
        assert proc.stdin is not None
        try:
            while True:
                item = write_q.get()
                if item is None:
                    break
                proc.stdin.write(memoryview(item))
        except BaseException as exc:  # noqa: BLE001
            write_err.append(exc)

    writer_th = threading.Thread(target=_pipe_writer, name="m08-p2-writer", daemon=True)
    writer_th.start()

    try:
        for gf in range(total_frames):
            if write_err:
                raise write_err[0]
            t_abs = gf / float(fps)

            # 顺序推进全局唯一 cut.mp4 轨道（未开启 PiP 时仅 grab 跳过解码，省去无谓 CPU 解码开销）
            tr_hit = trans_by_frame.get(gf)
            pip_on, pip_sc, pip_al = pip_state[gf]
            portrait_sq: np.ndarray | None = None
            if pip_on:
                ok_cut, cut_fr = cut_cap.read()
                if ok_cut and cut_fr is not None:
                    cut_last = cut_fr
                elif cut_last is not None:
                    cut_fr = cut_last
                else:
                    cut_fr = np.full((face_track.src_h, face_track.src_w, 3), 28, dtype=np.uint8)
                x0, y0, size = face_track.crop_box_at(t_abs)
                p_dim = pip.w
                sc_p = p_dim / float(size)
                mat_p = np.array([[sc_p, 0.0, -x0 * sc_p], [0.0, sc_p, -y0 * sc_p]], dtype=np.float64)
                portrait_sq = cv2.warpAffine(
                    cut_fr,
                    mat_p,
                    (p_dim, p_dim),
                    flags=cv2.INTER_CUBIC,
                    borderMode=cv2.BORDER_REPLICATE,
                )
            else:
                cut_cap.grab()

            # --- Plane 1: Stage Plane 读帧或活体转场 ---
            if tr_hit is not None:
                tr, k = tr_hit
                b_i = int(tr["boundary_idx"])
                st_a = stage_segs[b_i - 1]
                st_b = stage_segs[b_i]
                # A 从逻辑末段平滑延续至 live handle_out；B 从 live handle_in 平滑进入逻辑首段
                idx_a = int(st_a["h_in"]) + (gf - int(st_a["f_start"]))
                idx_b = int(st_b["h_in"]) + (gf - int(st_b["f_start"]))
                fa = readers[b_i - 1].read_at(idx_a)
                fb = readers[b_i].read_at(idx_b)
                aroll_rect = st_a.get("aroll_portrait_rect") or st_b.get("aroll_portrait_rect")
                stage_bgr = render_transition_frame(
                    tr["engine"],
                    tr["direction"],
                    fa,
                    fb,
                    k,
                    int(tr["duration_frames"]),
                    live_portrait_bgr=portrait_sq,
                    aroll_rect=aroll_rect,
                    pip_ring_rgba=pip_ring_rgba,
                )
            else:
                pos = seg_of_frame[gf]
                st = stage_segs[pos]
                local_idx = int(st["h_in"]) + (gf - int(st["f_start"]))
                stage_bgr = readers[pos].read_at(local_idx)
                # 释放已彻底离开转场窗口的旧段句柄，控制文件句柄与内存占用
                while closed_before < pos - 1:
                    readers[closed_before].close()
                    closed_before += 1

            # --- Plane 2A: 全局统一轻柔暗角 (0.89-1.00) + 4 帧轮换微细印刷纸纹颗粒（OpenCV uint8 SIMD）---
            frame_u8 = cv2.multiply(stage_bgr, vig_u8, scale=1.0 / 255.0)
            g_slot = gf & 3
            cv2.add(frame_u8, grains_pos[g_slot], dst=frame_u8)
            cv2.subtract(frame_u8, grains_neg[g_slot], dst=frame_u8)

            # --- Plane 2B-1: 透明生动叠加层（词级气泡 / 便签 / 箭头 / 胶囊 / 星爆贴纸）---
            if overlay_tracks and tr_hit is None:
                composite_overlays_at_frame(frame_u8, gf, overlay_tracks)

            # --- Plane 2B: 全局唯一常驻 face_pip 轨道（支持跨镜切点自动避让，镜内 0px 稳定不跳）---
            if pip_on and portrait_sq is not None and pip_al > 0.01:
                cur_pip_rect = get_pip_rect_for_corner(pip_corner_of_frame[gf])
                pip_patch = (
                    portrait_sq
                    if portrait_sq.shape[0] == cur_pip_rect.w
                    else cv2.resize(portrait_sq, (cur_pip_rect.w, cur_pip_rect.w), interpolation=cv2.INTER_AREA)
                ).astype(np.float32)

                if abs(pip_sc - 1.0) < 1e-3 and pip_al >= 0.999:
                    # 常规锁定态：仅在 224x224 ROI 上做 float32 混合（0px 偏移、零全帧转换）
                    roi_f = frame_u8[cur_pip_rect.y : cur_pip_rect.bottom, cur_pip_rect.x : cur_pip_rect.right].astype(np.float32)
                    frame_u8[cur_pip_rect.y : cur_pip_rect.bottom, cur_pip_rect.x : cur_pip_rect.right] = np.clip(
                        np.rint(roi_f * (1.0 - pip_mask_f) + pip_patch * pip_mask_f), 0.0, 255.0
                    ).astype(np.uint8)
                    rx0, ry0 = cur_pip_rect.x - ring_pad, cur_pip_rect.y - ring_pad
                    rh, rw = pip_ring_bgr.shape[:2]
                    r_roi_f = frame_u8[ry0 : ry0 + rh, rx0 : rx0 + rw].astype(np.float32)
                    frame_u8[ry0 : ry0 + rh, rx0 : rx0 + rw] = np.clip(
                        np.rint(r_roi_f * (1.0 - pip_ring_a) + pip_ring_bgr * pip_ring_a), 0.0, 255.0
                    ).astype(np.uint8)
                else:
                    # 6f backOut 弹性弹入 / 4f 轻弹收起（支持 1.06x 过冲并防越界）
                    sw_p = max(16, int(round(cur_pip_rect.w * pip_sc)))
                    px0 = cur_pip_rect.x + (cur_pip_rect.w - sw_p) // 2
                    py0 = cur_pip_rect.y + (cur_pip_rect.h - sw_p) // 2
                    p_sc = cv2.resize(pip_patch, (sw_p, sw_p), interpolation=cv2.INTER_LINEAR)
                    m_sc = cv2.resize(pip_mask_f[:, :, 0], (sw_p, sw_p), interpolation=cv2.INTER_LINEAR)[:, :, None] * pip_al
                    psy0, pdy0 = max(0, -py0), max(0, py0)
                    psy1, pdy1 = min(sw_p, h - py0), min(h, py0 + sw_p)
                    psx0, pdx0 = max(0, -px0), max(0, px0)
                    psx1, pdx1 = min(sw_p, w - px0), min(w, px0 + sw_p)
                    if pdx1 > pdx0 and pdy1 > pdy0:
                        roi_f = frame_u8[pdy0:pdy1, pdx0:pdx1].astype(np.float32)
                        ma = m_sc[psy0:psy1, psx0:psx1]
                        frame_u8[pdy0:pdy1, pdx0:pdx1] = np.clip(
                            np.rint(roi_f * (1.0 - ma) + p_sc[psy0:psy1, psx0:psx1] * ma), 0.0, 255.0
                        ).astype(np.uint8)

                    r_dim = max(20, int(round(pip_ring_bgr.shape[0] * pip_sc)))
                    rx0 = cur_pip_rect.x + (cur_pip_rect.w - r_dim) // 2
                    ry0 = cur_pip_rect.y + (cur_pip_rect.h - r_dim) // 2
                    rb_sc = cv2.resize(pip_ring_bgr, (r_dim, r_dim), interpolation=cv2.INTER_LINEAR)
                    ra_sc = cv2.resize(pip_ring_a[:, :, 0], (r_dim, r_dim), interpolation=cv2.INTER_LINEAR)[:, :, None] * pip_al
                    rsy0, rdy0 = max(0, -ry0), max(0, ry0)
                    rsy1, rdy1 = min(r_dim, h - ry0), min(h, ry0 + r_dim)
                    rsx0, rdx0 = max(0, -rx0), max(0, rx0)
                    rsx1, rdx1 = min(r_dim, w - rx0), min(w, rx0 + r_dim)
                    if rdx1 > rdx0 and rdy1 > rdy0:
                        r_roi_f = frame_u8[rdy0:rdy1, rdx0:rdx1].astype(np.float32)
                        ra = ra_sc[rsy0:rsy1, rsx0:rsx1]
                        frame_u8[rdy0:rdy1, rdx0:rdx1] = np.clip(
                            np.rint(r_roi_f * (1.0 - ra) + rb_sc[rsy0:rsy1, rsx0:rsx1] * ra), 0.0, 255.0
                        ).astype(np.uint8)

            # --- Plane 2C: 全局钉死词级字幕带 (SUBTITLE_BAND_3X4, 0px 漂移，仅混合字幕带 ROI) ---
            while sub_cursor < n_subs and sub_overlays[sub_cursor]["f1"] <= gf:
                sub_cursor += 1
            if sub_cursor < n_subs:
                so = sub_overlays[sub_cursor]
                if so["f0"] <= gf < so["f1"]:
                    s_roi_f = frame_u8[band.y : band.bottom, band.x : band.right].astype(np.float32)
                    frame_u8[band.y : band.bottom, band.x : band.right] = np.clip(
                        np.rint(s_roi_f * (1.0 - so["alpha"]) + so["bgr"] * so["alpha"]), 0.0, 255.0
                    ).astype(np.uint8)

            write_q.put(frame_u8)
    finally:
        write_q.put(None)
        writer_th.join()
        cut_cap.release()
        for rdr in readers:
            rdr.close()
        proc.stdin.close()
        err_txt = proc.stderr.read().decode("utf-8", errors="ignore") if proc.stderr else ""
        rc = proc.wait(timeout=300)
    if write_err:
        raise write_err[0]
    if rc != 0 or not out_3x4.exists():
        raise RuntimeError(f"双平面 3:4 最终合成失败 (rc={rc}): {err_txt[-500:]}")


def _render_9x16_from_3x4(
    final_3x4: Path,
    out_9x16: Path,
    tpl_cache: Path,
    total_frames: int,
    overlay_tracks: list[dict[str, Any]] | None = None,
    fps: int = 30,
    sample_rate: int = 48000,
) -> None:
    """8.5：由高质 3:4 成片加上下方案 A 暖炭黑柔光延展生成 9:16 (1080x1920)，零黑边。"""
    w9, h9 = CANVAS_9X16
    bg_9x16 = build_plan_a_stage_bg(tpl_cache, w9, h9, chassis="dark")
    out_9x16.parent.mkdir(parents=True, exist_ok=True)
    enc_9x16 = detect_master_video_encoder()
    dur_s = total_frames / float(fps)

    # 1/4 分辨率（270x480）下做 sigma=8.5 等价高斯模糊与 YUV 混合再放大，全程零 1080x1920 RGBA 转换
    fc = (
        f"[0:v]split=2[v3][vbg_src];"
        f"[vbg_src]scale=270:480:force_original_aspect_ratio=increase,"
        f"crop=270:480,gblur=sigma=8.5,format=yuv420p[vblur_s];"
        f"[1:v]scale=270:480,format=yuv420p[paper_s];"
        f"[paper_s][vblur_s]blend=all_mode=normal:all_opacity=0.44:shortest=0:repeatlast=1,"
        f"scale={w9}:{h9}:flags=bilinear[ext_bg];"
        f"[ext_bg][v3]overlay=0:200:shortest=1,fps={fps},tpad=stop_mode=clone:stop_duration=1.0,format=yuv420p[vout]"
    )

    cmd = [
        "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
        "-i", str(final_3x4),
        "-i", str(bg_9x16),
        "-filter_complex", fc,
        "-map", "[vout]", "-map", "0:a",
        "-frames:v", str(total_frames), "-r", str(fps),
        *enc_9x16,
        "-c:a", "copy",
        "-movflags", "+faststart",
        str(out_9x16),
    ]
    proc = _run_ffmpeg(cmd, timeout=600)
    if proc.returncode != 0 or not out_9x16.exists():
        raise RuntimeError(f"9:16 延展合成失败: {proc.stderr[-500:]}")


def run_compose(ep: Path, opts: dict[str, Any]) -> dict[str, Any]:
    """执行 M08 双平面合成全流程并返回摘要字典。"""
    ep = Path(ep).resolve()
    edl = contract.read(ep, "edl")
    inv = contract.read(ep, "inventory")
    words_data = load_words_for_subtitles(ep)
    face_track_data = contract.read(ep, "face_track")

    mg_manifest_path = contract.ep_path(ep, "mg_manifest")
    mg_manifest = contract.read(ep, "mg_manifest") if mg_manifest_path.exists() else {"items": []}

    mg_handles_path = contract.work_dir(ep, "m07") / "handles" / "handles.json"
    mg_handles_index: dict[str, dict[str, Any]] = {}
    if mg_handles_path.exists():
        try:
            mg_handles_index = json.loads(mg_handles_path.read_text(encoding="utf-8"))
        except Exception:
            mg_handles_index = {}

    cut_mp4 = contract.ep_path(ep, "cut_video")
    audio_master = contract.ep_path(ep, "audio_master")
    if not cut_mp4.exists():
        raise FileNotFoundError(f"缺少上游粗剪视频: {cut_mp4}")
    if not audio_master.exists():
        raise FileNotFoundError(f"缺少上游人声母带: {audio_master}")

    audio_cfg = contract.locked_audio()
    fps = int(edl.get("fps") or audio_cfg.get("fps") or 30)
    sr = int(audio_cfg.get("sample_rate") or 48000)
    jcut_lead_s = float(opts.get("jcut_lead_s", audio_cfg.get("jcut_lead_s", 0.18)))
    handle_frames = int(opts.get("handle_frames", HANDLE_FRAMES_DEFAULT))

    duration_s = float(edl["duration_s"])
    segments = sorted(edl["segments"], key=lambda s: int(s["idx"]))
    frame_spans = compute_visual_frame_spans(segments, duration_s=duration_s, fps=fps, jcut_lead_s=jcut_lead_s)
    total_frames = frame_spans[-1][1] if frame_spans else int(round(duration_s * fps))
    exact_dur_s = total_frames / float(fps)

    work_dir = contract.work_dir(ep, "m08")
    tpl_cache = work_dir / "_templates"
    matte_cache = work_dir / "_matte_cache"
    tpl_cache.mkdir(parents=True, exist_ok=True)
    matte_cache.mkdir(parents=True, exist_ok=True)

    # 预先生成公共模板，避免并发写冲突
    build_plan_a_stage_bg(tpl_cache, *CANVAS_3X4, chassis="dark")
    build_plan_a_stage_bg(tpl_cache, *CANVAS_3X4, chassis="blue")
    render_avatar_circle_assets(tpl_cache, diameter=CIRCLE_PIP_3X4.w, border_px=3, border_color="#DDD4C0")

    src_by_id = {s["source_id"]: s for s in inv["sources"]}
    mg_by_idx = {int(item["edl_idx"]): item for item in mg_manifest.get("items") or []}
    face_track = build_smoothed_face_track(face_track_data)
    sub_events = build_subtitle_timeline(words_data)

    # 8.4 混音（独立跑完 48kHz -15.5±1 LUFS 锁定声学母带；默认锁死 enable_sfx=false，仅 --opt sfx_ab=1 时启用轻音效 A/B）
    mix_info = mix_s3_audio_master(
        voice_wav=audio_master,
        work_dir=work_dir / "audio",
        duration_s=exact_dur_s,
    )
    master_wav = Path(mix_info["master_wav"])
    sfx_ab_enabled = _opt_bool(opts, "sfx_ab", False)
    sfx_plan = plan_sfx_ab_events(segments, exact_dur_s, enabled=sfx_ab_enabled)
    sfx_log_path = write_sfx_ab_events_log(sfx_plan, work_dir / "sfx_ab_events.json")
    if sfx_ab_enabled and sfx_plan.get("events"):
        sfx_wav = work_dir / "audio" / "master_audio_sfx_ab.wav"
        overlay_sfx_ab_on_wav(master_wav, sfx_wav, sfx_plan)
        master_wav = sfx_wav

    # PiP 跨镜自动避让规划（每镜恒定角落位，严禁镜内跳闪）
    pip_corner_map = resolve_segment_pip_corners(segments)

    # 为每个 aroll_full 编号以便 3 档节奏与三色壁面轮换
    aroll_rank_map: dict[int, int] = {}
    aroll_cnt = 0
    for s in segments:
        if s.get("kind") == "aroll_full":
            aroll_rank_map[int(s["idx"])] = aroll_cnt
            aroll_cnt += 1

    # Plane 1：并行渲染全部净版舞台段（带活体 handles，无 PiP、无字幕）
    # Vision 内部已有全局信号量限流，这里允许最多 7-8 并发同时推进 broll/mg/aroll
    max_workers = int(opts.get("workers") or min(8, max(2, (os.cpu_count() or 4) // 2)))
    stage_by_pos: dict[int, dict[str, Any]] = {}
    n_segs = len(segments)

    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        futures = []
        for pos, (seg, (f_start, f_end)) in enumerate(zip(segments, frame_spans)):
            h_in = 0 if pos == 0 else handle_frames
            h_out = 0 if pos == n_segs - 1 else handle_frames
            futures.append(
                pool.submit(
                    _render_stage_segment_worker,
                    seg,
                    pos,
                    n_segs,
                    f_start,
                    f_end,
                    h_in,
                    h_out,
                    aroll_rank_map.get(int(seg["idx"]), 0),
                    aroll_cnt,
                    ep,
                    work_dir,
                    tpl_cache,
                    matte_cache,
                    src_by_id,
                    mg_by_idx,
                    mg_handles_index,
                    cut_mp4,
                    fps,
                    pip_corner=pip_corner_map.get(int(seg["idx"])),
                )
            )
        for fut in as_completed(futures):
            res = fut.result()
            stage_by_pos[int(res["pos"])] = res

    ordered_stage = [stage_by_pos[p] for p in range(n_segs)]
    ordered_rm = [st["rm_entry"] for st in ordered_stage]

    # 生成并落盘六引擎活体转场规划表（显式记录并断言 alpha_dissolve_count == 0）
    trans_plan = build_transition_plan(segments, frame_spans, fps=fps, max_handle=handle_frames)
    alpha_dissolve_count = sum(1 for tr in trans_plan if bool(tr.get("uses_alpha_dissolve")))
    assert alpha_dissolve_count == 0, f"检测到半透明叠影转场 alpha_dissolve_count={alpha_dissolve_count}"
    (work_dir / "transition_plan.json").write_text(
        json.dumps(
            {
                "alpha_dissolve_count": alpha_dissolve_count,
                "transitions_count": len(trans_plan),
                "transitions": trans_plan,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    # 预烘焙 Plane 2B 词级透明装饰叠加层（plan/overlays.json 不存在时平滑返回空列表）
    overlay_tracks = prepare_overlay_tracks(ep, ordered_stage, fps=fps)

    # Plane 1 + Plane 2 单遍流式直出 final_3x4.mp4；正式出片默认延展 final_9x16.mp4，支持 skip_9x16=1 跳过草稿派生
    skip_9x16 = _opt_bool(opts, "skip_9x16", False)
    final_3x4 = contract.ep_path(ep, "final_3x4")
    final_9x16 = contract.ep_path(ep, "final_9x16")
    _stream_compose_dual_plane_3x4(
        stage_segs=ordered_stage,
        trans_plan=trans_plan,
        cut_mp4=cut_mp4,
        face_track=face_track,
        sub_events=sub_events,
        master_wav=master_wav,
        out_3x4=final_3x4,
        work_dir=work_dir,
        tpl_cache=tpl_cache,
        total_frames=total_frames,
        overlay_tracks=overlay_tracks,
        fps=fps,
        sample_rate=sr,
    )
    if not skip_9x16:
        _render_9x16_from_3x4(
            final_3x4=final_3x4,
            out_9x16=final_9x16,
            tpl_cache=tpl_cache,
            total_frames=total_frames,
            fps=fps,
            sample_rate=sr,
        )

    # 8.6 写 render_map.json（严格保持 render_map.v8 契约校验后原子落盘）
    render_map = {
        "schema": "render_map.v8",
        "canvas": list(CANVAS_3X4),
        "segments": ordered_rm,
        "subtitle_band": SUBTITLE_BAND_3X4.as_list(),
    }
    contract.write(ep, "render_map", render_map)

    return {
        "final_3x4": str(final_3x4),
        "final_9x16": None if skip_9x16 else str(final_9x16),
        "skipped_9x16": skip_9x16,
        "segments": len(ordered_rm),
        "duration_s": round(exact_dur_s, 3),
        "fps": fps,
        "measured_lufs": mix_info.get("measured_lufs"),
        "has_bgm": mix_info.get("has_bgm"),
        "transitions_planned": len(trans_plan),
        "overlays_active": len(overlay_tracks),
        "pip_corners": {str(k): v for k, v in pip_corner_map.items() if v is not None},
        "sfx_ab_enabled": sfx_ab_enabled,
        "sfx_ab_events_count": int(sfx_plan.get("events_count", 0)),
        "sfx_ab_events_path": str(sfx_log_path),
    }
