"""M09 视频物理质检子模块：时长、CFR 30fps、黑帧、非预期冻帧、9:16 无黑边、非空、静帧占比、3D 画布存活与码率上限。"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from shared.contract import ContractError, ep_path, read
from shared.media import frame_at, probe

from .constants import (
    BLACK_FRAME_MAX_COUNT,
    BLACK_FRAME_MEAN_MAX,
    BLACK_FRAME_STD_MAX,
    CFR_TOLERANCE_FPS,
    DEFAULT_CANVAS_3X4,
    DEFAULT_PIP_RECT_3X4,
    DEFAULT_SUBTITLE_BAND_3X4,
    DOUYIN_BLACKBAR_BAD_RATIO_LIMIT,
    DOUYIN_BLACKBAR_BAND_RATIO,
    DOUYIN_BLACKBAR_FLAT_MEAN,
    DOUYIN_BLACKBAR_FLAT_STD,
    DOUYIN_BLACKBAR_PURE_MEAN,
    DOUYIN_BLACKBAR_PURE_STD,
    DURATION_TOLERANCE_S,
    ED_3D_CENTER_STD_MIN,
    ED_3D_MIN_MOTION_DIFF,
    EDL_ALIGNMENT_CORR_THRESHOLD,
    EDL_ALIGNMENT_MIN_RATIO,
    FREEZE_MAD_THRESHOLD,
    FREEZE_MAX_SEC,
    FREEZE_SCAN_FPS,
    MAX_BITRATE_MBPS,
    NON_EMPTY_INK_RATIO_MIN,
    NON_EMPTY_STD_MIN,
    STILL_RATIO_MAX,
    TARGET_FPS,
)


def check_duration(video_info: dict[str, Any], edl: dict[str, Any]) -> dict[str, Any]:
    actual = float(video_info.get("duration", 0.0))
    expected = float(edl.get("duration_s", 0.0))
    diff = abs(actual - expected)
    return {
        "id": "duration_match",
        "name": "成片时长对齐 EDL",
        "pass": bool(expected > 0 and diff <= DURATION_TOLERANCE_S),
        "value": round(actual, 3),
        "threshold": f"{expected:.3f} ± {DURATION_TOLERANCE_S}s",
        "note": f"diff={diff:.3f}s",
    }


def check_cfr_30fps(video_info: dict[str, Any]) -> dict[str, Any]:
    avg_fps = float(video_info.get("avg_fps", 0.0))
    r_fps = float(video_info.get("r_fps", 0.0))
    ok = abs(avg_fps - TARGET_FPS) <= CFR_TOLERANCE_FPS and abs(r_fps - avg_fps) <= CFR_TOLERANCE_FPS
    return {
        "id": "cfr_30fps",
        "name": "30fps 恒定帧率",
        "pass": bool(ok),
        "value": {"avg_fps": round(avg_fps, 3), "r_fps": round(r_fps, 3)},
        "threshold": f"{TARGET_FPS} ± {CFR_TOLERANCE_FPS} fps (CFR)",
        "note": "阈值源自 shared/qc_thresholds.py (locked_audio.json)",
    }


def check_black_frames(video_path: Path, duration: float) -> dict[str, Any]:
    black_ts: list[float] = []
    n_sec = max(1, int(duration))
    cap = cv2.VideoCapture(str(video_path))
    try:
        for sec in range(n_sec):
            t = min(sec + 0.5, max(0.0, duration - 0.05))
            cap.set(cv2.CAP_PROP_POS_MSEC, t * 1000.0)
            ok, img = cap.read()
            if not ok or img is None:
                continue
            gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
            if float(gray.mean()) < BLACK_FRAME_MEAN_MAX and float(gray.std()) < BLACK_FRAME_STD_MAX:
                black_ts.append(round(t, 2))
    finally:
        cap.release()
    return {
        "id": "black_frames",
        "name": "黑帧检测（每秒抽查）",
        "pass": len(black_ts) <= BLACK_FRAME_MAX_COUNT,
        "value": len(black_ts),
        "threshold": f"<= {BLACK_FRAME_MAX_COUNT} (mean<{BLACK_FRAME_MEAN_MAX}, std<{BLACK_FRAME_STD_MAX})",
        "note": f"sampled={n_sec}s; black_ts={black_ts[:10]}",
    }


def _collect_mg_exempt_windows(ep: Path, edl: dict[str, Any]) -> list[tuple[float, float]]:
    mg_by_idx: dict[int, dict[str, Any]] = {}
    if ep_path(ep, "mg_manifest").exists():
        mgm = read(ep, "mg_manifest")
        mg_by_idx = {int(item["edl_idx"]): item for item in mgm.get("items", [])}
    windows: list[tuple[float, float]] = []
    for seg in edl.get("segments", []):
        if seg.get("kind") != "mg":
            continue
        idx = int(seg["idx"])
        start, end = float(seg["start"]), float(seg["end"])
        settle_s = float(mg_by_idx.get(idx, {}).get("settle_s", 0.0))
        exempt_start = min(end, start + max(0.0, settle_s))
        if end > exempt_start:
            windows.append((exempt_start - 0.15, end + 0.15))
    return windows


def _is_exempt_window(t0: float, t1: float, exempt_windows: list[tuple[float, float]]) -> bool:
    return any(t0 >= w0 and t1 <= w1 for w0, w1 in exempt_windows)


def _region_median_mad(video_path: Path, t_start: float, dur: float, crop_expr: str = "", fps: float = 5.0) -> float | None:
    w, h = 160, 120
    frame_bytes = w * h
    cmd = [
        "ffmpeg", "-v", "error", "-ss", f"{max(0.0, t_start):.3f}", "-i", str(video_path),
        "-t", f"{max(0.3, dur):.3f}", "-vf", f"fps={fps},{crop_expr}boxblur=2:1,scale={w}:{h},format=gray",
        "-f", "rawvideo", "-pix_fmt", "gray", "-",
    ]
    proc = subprocess.run(cmd, capture_output=True, timeout=60)
    raw = proc.stdout
    n_frames = len(raw) // frame_bytes
    if n_frames < 2:
        return None
    mads: list[float] = []
    prev = np.frombuffer(raw[:frame_bytes], dtype=np.uint8).astype(np.float32)
    for i in range(1, n_frames):
        cur = np.frombuffer(raw[i * frame_bytes : (i + 1) * frame_bytes], dtype=np.uint8).astype(np.float32)
        mads.append(float(np.mean(np.abs(cur - prev))))
        prev = cur
    return float(np.median(mads)) if mads else None


def _check_static_source_exempt(
    ep: Path,
    video_path: Path,
    seg: dict[str, Any],
    rmap_seg: dict[str, Any] | None,
    inv_by_id: dict[str, dict[str, Any]],
    mg_by_idx: dict[int, Path],
    t0: float,
    dur: float,
) -> bool:
    kind = seg.get("kind")
    seg_t0 = float(seg["start"])
    idx = int(seg["idx"])
    if kind == "broll":
        broll = seg.get("broll") or {}
        src_info = inv_by_id.get(str(broll.get("source_id", "")))
        if not src_info:
            return False
        src_p = ep / src_info["path"]
        if not src_p.exists():
            return False
        src_dur = float(src_info.get("duration_s") or 0.0)
        src_in = float(broll.get("src_in", 0.0))
        rel_t = max(0.0, t0 - seg_t0)
        src_t0 = src_in + (rel_t % max(0.2, src_dur - src_in)) if src_dur > src_in + 0.2 else src_in
        src_mad = _region_median_mad(src_p, src_t0, min(dur, max(0.4, src_dur - src_t0)))
    elif kind == "mg":
        src_p = mg_by_idx.get(idx)
        if not src_p or not src_p.exists():
            return False
        src_mad = _region_median_mad(src_p, max(0.0, t0 - seg_t0), max(0.4, dur))
    else:
        return False
    if src_mad is None or src_mad >= FREEZE_MAD_THRESHOLD:
        return False
    pip_rect = rmap_seg.get("pip_rect") if rmap_seg else None
    if pip_rect and len(pip_rect) == 4:
        px, py, pw, ph = [max(0, int(round(v))) for v in pip_rect]
        if pw > 16 and ph > 16:
            pip_mad = _region_median_mad(video_path, t0, dur, crop_expr=f"crop={pw}:{ph}:{px}:{py},")
            if pip_mad is not None and pip_mad < 0.25:
                return False
    return True


def check_unexpected_freeze(
    ep: Path,
    video_path: Path,
    edl: dict[str, Any],
    render_map: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """非预期冻帧检测（主画面区逐段 MAD 扫描并与源素材及圆窗运动交叉核验）。"""
    w, h = 160, 120
    frame_bytes = w * h
    rmap_by_idx = {int(s["idx"]): s for s in render_map.get("segments", [])} if render_map else {}
    inv_by_id: dict[str, dict[str, Any]] = {}
    if ep_path(ep, "inventory").exists():
        inv_by_id = {str(s["source_id"]): s for s in read(ep, "inventory").get("sources", [])}
    mg_by_idx: dict[int, Path] = {}
    if ep_path(ep, "mg_manifest").exists():
        try:
            for item in read(ep, "mg_manifest").get("items", []):
                if item.get("path"):
                    mg_by_idx[int(item["edl_idx"])] = ep / str(item["path"])
        except (ContractError, OSError, ValueError, KeyError):
            pass
    exempt_windows = _collect_mg_exempt_windows(ep, edl)

    unexpected: list[dict[str, float]] = []
    static_source_exempt = 0
    max_run_s = 0.0
    scanned = 0

    for seg in edl.get("segments", []):
        seg_t0, seg_t1 = float(seg["start"]), float(seg["end"])
        idx = int(seg["idx"])
        rmap_seg = rmap_by_idx.get(idx)
        crop_expr = ""
        if rmap_seg and len(rmap_seg.get("main_rect", [])) == 4:
            x, y, rw, rh = [max(0, int(round(v))) for v in rmap_seg["main_rect"]]
            if rw > 16 and rh > 16:
                crop_expr = f"crop={rw}:{rh}:{x}:{y},"
        proc = subprocess.run(
            [
                "ffmpeg", "-v", "error", "-ss", f"{seg_t0:.3f}", "-i", str(video_path),
                "-t", f"{seg_t1 - seg_t0:.3f}", "-vf", f"fps={FREEZE_SCAN_FPS},{crop_expr}boxblur=2:1,scale={w}:{h},format=gray",
                "-f", "rawvideo", "-pix_fmt", "gray", "-",
            ],
            capture_output=True,
            timeout=120,
        )
        raw = proc.stdout
        n_frames = len(raw) // frame_bytes
        scanned += 1
        if n_frames < 3:
            continue

        prev = np.frombuffer(raw[:frame_bytes], dtype=np.uint8).astype(np.float32)
        run_start: int | None = None

        def _close_run(run: int | None, last_i: int) -> None:
            nonlocal max_run_s, static_source_exempt
            if run is None:
                return
            t0 = seg_t0 + run / float(FREEZE_SCAN_FPS)
            t1 = seg_t0 + last_i / float(FREEZE_SCAN_FPS)
            dur = t1 - t0
            if dur > FREEZE_MAX_SEC and not _is_exempt_window(t0, t1, exempt_windows):
                if _check_static_source_exempt(ep, video_path, seg, rmap_seg, inv_by_id, mg_by_idx, t0, dur):
                    static_source_exempt += 1
                    return
                unexpected.append({"idx": idx, "start": round(t0, 2), "end": round(t1, 2), "dur": round(dur, 2)})
                max_run_s = max(max_run_s, dur)

        for i in range(1, n_frames):
            cur = np.frombuffer(raw[i * frame_bytes : (i + 1) * frame_bytes], dtype=np.uint8).astype(np.float32)
            if float(np.mean(np.abs(cur - prev))) < FREEZE_MAD_THRESHOLD:
                if run_start is None:
                    run_start = i - 1
            else:
                _close_run(run_start, i - 1)
                run_start = None
            prev = cur
        _close_run(run_start, n_frames - 1)

    return {
        "id": "unexpected_freeze",
        "name": "非预期冻帧检测（主画面区）",
        "pass": len(unexpected) == 0,
        "value": len(unexpected),
        "threshold": f"<= {FREEZE_MAX_SEC}s (MAD<{FREEZE_MAD_THRESHOLD}, 主画面区)",
        "note": f"scanned={scanned}段; static_source_exempt={static_source_exempt}; max_unexpected_s={max_run_s:.2f}s; spans={unexpected[:5]}",
    }


def check_9x16_no_blackbar(ep: Path, *, allow_missing: bool = False) -> dict[str, Any]:
    p916 = ep_path(ep, "final_9x16")
    if not p916.exists():
        if allow_missing:
            return {"id": "douyin_9x16_no_blackbar", "name": "9:16 版无黑边", "pass": True, "skipped": True, "value": "skipped", "threshold": f"blackbar_frame_ratio < {DOUYIN_BLACKBAR_BAD_RATIO_LIMIT:.0%}", "note": "final_9x16.mp4 不存在（allow_missing=true 跳过）"}
        return {"id": "douyin_9x16_no_blackbar", "name": "9:16 版无黑边", "pass": False, "value": "missing", "threshold": f"blackbar_frame_ratio < {DOUYIN_BLACKBAR_BAD_RATIO_LIMIT:.0%}", "note": f"缺少 final_9x16.mp4: {p916}"}

    dur = float(probe(p916).get("duration", 0.0))
    if dur <= 0.1:
        return {"id": "douyin_9x16_no_blackbar", "name": "9:16 版无黑边", "pass": False, "value": "unreadable", "threshold": f"blackbar_frame_ratio < {DOUYIN_BLACKBAR_BAD_RATIO_LIMIT:.0%}", "note": "final_9x16.mp4 时长为 0 或无法解析"}

    sample_n, bad_frames, checked = 8, 0, 0
    for i in range(sample_n):
        img = frame_at(p916, dur * (0.10 + 0.80 * i / max(1, sample_n - 1)))
        if img is None:
            continue
        checked += 1
        gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
        bh = max(4, int(gray.shape[0] * DOUYIN_BLACKBAR_BAND_RATIO))

        def _is_bar(band: np.ndarray) -> bool:
            m, s = float(band.mean()), float(band.std())
            return (m < DOUYIN_BLACKBAR_PURE_MEAN and s < DOUYIN_BLACKBAR_PURE_STD) or (m < DOUYIN_BLACKBAR_FLAT_MEAN and s < DOUYIN_BLACKBAR_FLAT_STD)

        if _is_bar(gray[:bh, :]) or _is_bar(gray[-bh:, :]):
            bad_frames += 1

    bad_ratio = (bad_frames / float(checked)) if checked > 0 else 1.0
    return {
        "id": "douyin_9x16_no_blackbar",
        "name": "9:16 版无黑边",
        "pass": bool(checked > 0 and bad_ratio < DOUYIN_BLACKBAR_BAD_RATIO_LIMIT),
        "value": {"bad_frames": bad_frames, "checked": checked, "ratio": round(bad_ratio, 3)},
        "threshold": f"blackbar_frame_ratio < {DOUYIN_BLACKBAR_BAD_RATIO_LIMIT:.0%}",
        "note": "阈值源自 shared/qc_thresholds.py",
    }


def make_edl_alignment_check(alignment: dict[str, Any]) -> dict[str, Any]:
    matched, total = int(alignment["matched"]), int(alignment["total"])
    ratio = (matched / float(total)) if total > 0 else 0.0
    return {
        "id": "edl_alignment",
        "name": "EDL 逐段画面对齐",
        "pass": bool(total > 0 and ratio >= EDL_ALIGNMENT_MIN_RATIO),
        "value": round(ratio, 4),
        "threshold": f">= {EDL_ALIGNMENT_MIN_RATIO:.0%} (corr >= {EDL_ALIGNMENT_CORR_THRESHOLD})",
        "note": f"matched={matched}/{total}; mismatched_idx={alignment['mismatched_idx'][:10]}",
    }


def _frame_content_metrics(img: np.ndarray | None) -> tuple[float, float]:
    if img is None or img.size == 0:
        return 0.0, 0.0
    h, w = img.shape[:2]
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    mask = np.ones((h, w), dtype=bool)
    mask[: int(h * 0.06), :] = False
    mask[int(h * 0.80) :, :] = False
    mask[:, : int(w * 0.04)] = False
    mask[:, int(w * 0.96) :] = False
    sx, sy = w / float(DEFAULT_CANVAS_3X4[0]), h / float(DEFAULT_CANVAS_3X4[1])
    for rx, ry, rw, rh in (DEFAULT_PIP_RECT_3X4, DEFAULT_SUBTITLE_BAND_3X4):
        x1, y1 = max(0, int(round((rx - 14) * sx))), max(0, int(round((ry - 14) * sy)))
        x2, y2 = min(w, int(round((rx + rw + 14) * sx))), min(h, int(round((ry + rh + 14) * sy)))
        mask[y1:y2, x1:x2] = False
    vals = gray[mask] if gray[mask].size > 0 else gray.ravel()
    med = float(np.median(vals))
    return float(vals.std()), float((np.abs(vals.astype(np.float32) - med) > 22.0).mean())


def check_mg_and_opening_non_empty(video_path: Path, edl: dict[str, Any]) -> dict[str, Any]:
    empty_hits: list[dict[str, Any]] = []
    open_std, open_ink = _frame_content_metrics(frame_at(video_path, 0.05))
    checked = 1
    if open_std < NON_EMPTY_STD_MIN or open_ink < NON_EMPTY_INK_RATIO_MIN:
        empty_hits.append({"where": "opening_00:00", "t": 0.05, "std": round(open_std, 2), "ink": round(open_ink, 4)})
    for s in edl.get("segments", []):
        if s.get("kind") != "mg":
            continue
        idx, t0, t1 = int(s["idx"]), float(s["start"]), float(s["end"])
        for tag, ts in (("head", t0 + 0.15), ("tail", max(t0 + 0.15, t1 - 0.15))):
            st, ink = _frame_content_metrics(frame_at(video_path, ts))
            checked += 1
            if st < NON_EMPTY_STD_MIN or ink < NON_EMPTY_INK_RATIO_MIN:
                empty_hits.append({"where": f"mg#{idx}_{tag}", "t": round(ts, 2), "std": round(st, 2), "ink": round(ink, 4)})
    return {
        "id": "mg_and_opening_non_empty",
        "name": "00:00 开场帧及 MG 首尾帧主画面非空",
        "pass": len(empty_hits) == 0,
        "value": {"checked": checked, "empty_count": len(empty_hits), "opening_std": round(open_std, 2), "opening_ink": round(open_ink, 4)},
        "threshold": f"std >= {NON_EMPTY_STD_MIN} 且 ink_ratio >= {NON_EMPTY_INK_RATIO_MIN}",
        "note": f"empty_hits={empty_hits[:8]}",
    }


def check_still_ratio(video_path: Path) -> dict[str, Any]:
    w, h = 320, 426
    frame_bytes = w * h
    proc = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(video_path), "-vf", f"fps=12,scale={w}:{h},format=gray", "-f", "rawvideo", "-pix_fmt", "gray", "-"],
        capture_output=True,
        timeout=120,
    )
    raw = proc.stdout
    n_frames = len(raw) // frame_bytes
    if n_frames < 2:
        return {"id": "still_ratio", "name": "全片静帧占比 (still_ratio < 0.28)", "pass": False, "value": 1.0, "threshold": f"< {STILL_RATIO_MAX}", "note": "无法读取足够帧进行静帧分析"}
    diffs: list[float] = [0.0]
    prev = np.frombuffer(raw[:frame_bytes], dtype=np.uint8).astype(np.float32)
    for i in range(1, n_frames):
        cur = np.frombuffer(raw[i * frame_bytes : (i + 1) * frame_bytes], dtype=np.uint8).astype(np.float32)
        diffs.append(float(np.mean(np.abs(cur - prev))))
        prev = cur
    arr = np.array(diffs, dtype=np.float32)
    sr = float((arr < 0.5).mean())
    return {
        "id": "still_ratio",
        "name": "全片静帧占比 (still_ratio < 0.28)",
        "pass": bool(sr < STILL_RATIO_MAX),
        "value": round(sr, 4),
        "threshold": f"< {STILL_RATIO_MAX}",
        "note": f"low_ratio={float((arr < 2.0).mean()):.3f}, mean_energy={float(arr.mean()):.3f}, sampled_frames={n_frames}",
    }


def check_ed_3d_canvas_alive(video_path: Path, edl: dict[str, Any]) -> dict[str, Any]:
    ed3d_segs = [s for s in (edl.get("segments") or []) if s.get("kind") == "mg" and str((s.get("mg") or {}).get("template_id") or "").startswith("ED_3D_")]
    if not ed3d_segs:
        return {"id": "ed_3d_canvas_alive", "name": "3D 舞台画布存活与动态校验", "pass": True, "skipped": True, "value": "no_ed_3d_segments", "threshold": f"center std > {ED_3D_CENTER_STD_MIN} 且帧间 diff > {ED_3D_MIN_MOTION_DIFF}", "note": "EDL 无 ED_3D_* 段，跳过"}
    bad, details = [], []
    for s in ed3d_segs:
        idx, tid = int(s["idx"]), str((s.get("mg") or {}).get("template_id") or "")
        t0, t1 = float(s["start"]), float(s["end"])
        pad = min(0.5, max(0.2, t1 - t0) * 0.2)
        crops = []
        for ts in (t0 + pad, (t0 + t1) * 0.5, max(t0 + pad + 0.05, t1 - pad)):
            img = frame_at(video_path, ts)
            if img is not None:
                hh, ww = img.shape[:2]
                crops.append(img[int(hh * 0.18) : int(hh * 0.72), int(ww * 0.12) : int(ww * 0.88)])
        if len(crops) < 2:
            bad.append({"idx": idx, "template_id": tid, "reason": "insufficient_frames"})
            continue
        min_std = min(float(cv2.cvtColor(c, cv2.COLOR_BGR2GRAY).std()) for c in crops)
        max_diff = max(float(np.mean(np.abs(crops[i].astype(np.float32) - crops[i + 1].astype(np.float32)))) for i in range(len(crops) - 1))
        entry = {"idx": idx, "template_id": tid, "min_std": round(min_std, 2), "max_diff": round(max_diff, 2)}
        details.append(entry)
        if min_std <= ED_3D_CENTER_STD_MIN or max_diff <= ED_3D_MIN_MOTION_DIFF:
            bad.append(entry)
    return {
        "id": "ed_3d_canvas_alive",
        "name": "3D 舞台画布存活与动态校验",
        "pass": len(bad) == 0,
        "value": {"checked": len(ed3d_segs), "failed": len(bad), "details": details},
        "threshold": f"center std > {ED_3D_CENTER_STD_MIN} 且帧间 diff > {ED_3D_MIN_MOTION_DIFF}",
        "note": f"failed={bad[:6]}",
    }


def _probe_bitrate_mbps(video_path: Path) -> float | None:
    try:
        proc = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=bit_rate,duration,size", "-of", "json", str(video_path)],
            capture_output=True, text=True, timeout=30,
        )
        fmt = json.loads(proc.stdout or "{}").get("format") or {}
        if fmt.get("bit_rate") is not None and float(fmt["bit_rate"]) > 0:
            return float(fmt["bit_rate"]) / 1_000_000.0
        size, dur = float(fmt.get("size") or 0.0), float(fmt.get("duration") or 0.0)
        if size > 0 and dur > 0:
            return (size * 8.0 / dur) / 1_000_000.0
    except (subprocess.SubprocessError, OSError, ValueError, json.JSONDecodeError):
        pass
    return None


def check_bitrate_cap(ep: Path, final_video: Path | None = None, *, allow_missing_9x16: bool = False) -> dict[str, Any]:
    p34 = final_video or ep_path(ep, "final_3x4")
    p916 = ep_path(ep, "final_9x16")
    probe_fn = getattr(sys.modules.get("modules.m09_qc.checks"), "_probe_bitrate_mbps", _probe_bitrate_mbps)
    rates: dict[str, float | None] = {}
    over: list[str] = []
    for label, p in (("3x4", p34), ("9x16", p916)):
        if not p.exists():
            if label == "9x16" and allow_missing_9x16:
                continue
            rates[label] = None
            over.append(f"{label}:missing")
            continue
        mbps = probe_fn(p)
        rates[label] = round(mbps, 2) if mbps is not None else None
        if mbps is None or mbps > MAX_BITRATE_MBPS:
            over.append(f"{label}:{mbps if mbps is None else f'{mbps:.2f}Mbps'}")
    return {
        "id": "bitrate_cap",
        "name": f"成片码率上限 (<= {MAX_BITRATE_MBPS} Mbps)",
        "pass": len(over) == 0,
        "value": rates,
        "threshold": f"<= {MAX_BITRATE_MBPS} Mbps",
        "note": f"over={over}",
    }
