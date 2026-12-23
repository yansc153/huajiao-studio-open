"""P2-B v2.1 Wrapped A-Roll Studio（全幅 1080×1440 动态 Z 轴四层包裹感演播室）.

保留已验证的 6px 实心贴纸描边、三壁面轮换与 _matte_cache/ 复用，升级两处肉眼级动效：
1. hero_quote：
   - 头后双色巨字前 0.40s 从人物头后向外切片爆出（scale 0.82 -> 1.05 -> 1.00 + 5 条水平切片错位合拢）
   - 全段摄像机缓推加大至 1.00 -> 1.10x（背景 0.55x 视差增强 2.5D 包裹纵深）
2. breakdown：
   - 肩侧三节点流图随口播逐个弹性弹入：0.15s 第 1 节点 -> 虚线绘制 -> 0.85s 第 2 节点 -> 1.55s 版画徽章 + 第 3 节点
   - 告别全帧静态死贴图，全部文案由 sticker_label 与当前段口播动态提取驱动！
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import subprocess
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageOps

from shared.style_assets import match_illustration_for_beat
from modules.m08_compose.stage import (
    CANVAS_3X4,
    RectPx,
    detect_high_quality_encoder,
    load_font,
)
from shared.copy_rules import (
    check_copy_phrase_issues,
    extract_semantic_phrases,
    trim_semantic_phrase,
    wrap_chinese_no_split,
)

# 限制同时并发的 Apple Vision ANE 推理数，避免多段并行时显存/ANE 过载同时跑满硬件吞吐
_VISION_MAX_CONCURRENCY = 4
_VISION_SEMAPHORE = threading.BoundedSemaphore(_VISION_MAX_CONCURRENCY)

# 方案 A 三色演播室壁面色板（RGB）
_STUDIO_PALETTES: dict[str, dict[str, tuple[int, int, int]]] = {
    "blue": {
        "outer": (35, 63, 114),
        "peak": (48, 84, 146),
        "ink": (234, 226, 209),
        "accent": (229, 182, 51),
        "coral": (207, 98, 59),
        "muted": (183, 196, 220),
        "dot": (221, 212, 192),
        "outline": (234, 226, 209),
        "card_bg": (234, 226, 209),
        "card_ink": (27, 26, 24),
    },
    "paper": {
        "outer": (210, 200, 180),
        "peak": (225, 217, 199),
        "ink": (27, 26, 24),
        "accent": (43, 77, 138),
        "coral": (207, 98, 59),
        "muted": (90, 85, 76),
        "dot": (27, 26, 24),
        "outline": (246, 241, 232),
        "card_bg": (34, 34, 32),
        "card_ink": (234, 226, 209),
    },
    "dark": {
        "outer": (31, 31, 29),
        "peak": (42, 42, 39),
        "ink": (234, 226, 209),
        "accent": (229, 182, 51),
        "coral": (207, 98, 59),
        "muted": (169, 159, 140),
        "dot": (221, 212, 192),
        "outline": (234, 226, 209),
        "card_bg": (221, 212, 192),
        "card_ink": (27, 26, 24),
    },
}

_ROMAN_ISSUES = ("I", "II", "III", "IV", "V", "VI", "VII", "VIII", "IX", "X", "XI", "XII")

_BANNED_AROLL_FALLBACKS = ("深度真相", "互动收尾", "开场钩子", "内容赛道", "过渡总结", "行动号召")
_AROLL_STOP_WORDS = ("展示", "强调", "真人", "出镜", "口播", "镜头", "全屏", "画面")


def _extract_aroll_chunks(seg: dict[str, Any], exclude: set[str] | None = None) -> list[str]:
    excl = exclude or set()
    src_txt = f"{seg.get('intent') or ''} {seg.get('spoken_text') or ''}".strip()
    out: list[str] = []
    for c in extract_semantic_phrases(src_txt, min_len=2, max_len=4, max_items=10):
        if c in excl or c in out:
            continue
        if any(b in c for b in _BANNED_AROLL_FALLBACKS):
            continue
        if any(sw in c for sw in _AROLL_STOP_WORDS):
            continue
        if check_copy_phrase_issues(c):
            continue
        out.append(c)
    return out


def split_aroll_hero_lines(seg: dict[str, Any]) -> tuple[str, str, str]:
    """为 aroll_full 头后双色巨字动态拆出互不重复的语义完整双行短语 (l1, l2, kicker)，严禁按固定字数硬劈双字词。"""
    import re

    raw_label = str(seg.get("sticker_label") or "").strip()
    if any(sep in raw_label for sep in ("/", "｜", "|", "\n")):
        parts = [p.strip() for p in re.split(r"[/｜|\n]+", raw_label) if p.strip()]
        if len(parts) >= 2:
            l1 = trim_semantic_phrase(parts[0], 4)
            l2 = trim_semantic_phrase(parts[1], 4)
            if any(b in l1 for b in _BANNED_AROLL_FALLBACKS):
                l1 = ""
            if any(b in l2 for b in _BANNED_AROLL_FALLBACKS):
                l2 = ""
            if l1 and l2 and l1 != l2:
                return l1, l2, "FIELD INSIGHT"

    # 无显式分隔符时优先用不断词折行（绝不使用 raw_label[:4] / raw_label[4:8] 劈开双字词）
    wrapped = wrap_chinese_no_split(raw_label, max_chars_per_line=4) if raw_label else []
    clean_l1 = (
        trim_semantic_phrase(wrapped[0], 4)
        if wrapped and not any(b in wrapped[0] for b in _BANNED_AROLL_FALLBACKS)
        else ""
    )
    chunks = _extract_aroll_chunks(seg, exclude={clean_l1} if clean_l1 else set())
    if not clean_l1 and chunks:
        clean_l1 = chunks[0]
        chunks = chunks[1:]
    l2 = ""
    if len(wrapped) >= 2:
        cand_l2 = trim_semantic_phrase(wrapped[1], 4)
        if cand_l2 and cand_l2 != clean_l1 and not any(b in cand_l2 for b in _BANNED_AROLL_FALLBACKS):
            l2 = cand_l2
    if not l2:
        for ch in chunks:
            if ch != clean_l1 and len(ch) >= 2:
                l2 = ch
                break
    if not l2:
        l2 = "一线实测"
    return (clean_l1 or "实测观察"), l2, "FIELD INSIGHT"


def _split_aroll_display_label(seg: dict[str, Any]) -> tuple[str, str]:
    """拆分 sticker_label 的主副段（支持 l1/l2 格式，按语义词界保留完整短语）。"""
    import re

    raw = str(seg.get("sticker_label") or "").strip()
    if any(sep in raw for sep in ("/", "｜", "|", "\n")):
        parts = [p.strip() for p in re.split(r"[/｜|\n]+", raw) if p.strip()]
        if len(parts) >= 2:
            return trim_semantic_phrase(parts[0], 5), trim_semantic_phrase(parts[1], 6)
        if parts:
            return trim_semantic_phrase(parts[0], 5), ""
    if not raw or any(b in raw for b in _BANNED_AROLL_FALLBACKS):
        chunks = _extract_aroll_chunks(seg)
        return (chunks[0] if chunks else "一线实测"), ""
    return trim_semantic_phrase(raw, 6) or "一线实测", ""


def classify_aroll_style(
    seg: dict[str, Any],
    aroll_rank: int,
    total_arolls: int,
) -> tuple[str, str]:
    """决定当前 aroll_full 段的 (tier, chassis)（按位置、时长与序号轮换，零 EP 专属硬编码）。"""
    seg_dur = float(seg.get("end", 0.0) or 0.0) - float(seg.get("start", 0.0) or 0.0)
    if aroll_rank == 0 or aroll_rank == total_arolls - 1 or (aroll_rank % 3 == 0):
        tier = "hero_quote"
    elif aroll_rank % 3 == 1 and (seg_dur <= 0.0 or seg_dur >= 3.2):
        # 短于 3.2s 的快切镜头不硬塞三节点 breakdown，避免未弹完就切走出现悬空虚线
        tier = "breakdown"
    else:
        tier = "breath"

    chassis_cycle = ("blue", "paper", "dark", "blue", "paper", "dark", "blue", "paper", "blue")
    chassis = chassis_cycle[aroll_rank % len(chassis_cycle)]
    return tier, chassis


def _try_load_cached_matte(
    matte_mp4: Path,
    meta_json: Path,
    n_frames: int,
    sw: int,
    sh: int,
    *,
    expected_source: dict[str, Any] | None = None,
) -> tuple[list[np.ndarray] | None, dict[str, Any] | None]:
    if not (matte_mp4.exists() and meta_json.exists() and matte_mp4.stat().st_size > 1024):
        return None, None
    try:
        meta = json.loads(meta_json.read_text(encoding="utf-8"))
        if int(meta.get("n_frames", 0)) != n_frames:
            return None, None
        if expected_source is not None:
            for k, v in expected_source.items():
                if meta.get(k) != v:
                    return None, None
        if meta.get("degraded"):
            meta["cache_hit"] = True
            return None, meta
        mcap = cv2.VideoCapture(str(matte_mp4))
        mattes: list[np.ndarray] = []
        while len(mattes) < n_frames:
            ok, mfr = mcap.read()
            if not ok or mfr is None:
                break
            gray = mfr[:, :, 0] if mfr.ndim == 3 else mfr
            if gray.shape != (sh, sw):
                gray = cv2.resize(gray, (sw, sh), interpolation=cv2.INTER_LINEAR)
            mattes.append(gray)
        mcap.release()
        if len(mattes) == n_frames:
            meta["cache_hit"] = True
            return mattes, meta
    except (OSError, ValueError, KeyError, json.JSONDecodeError, cv2.error):
        pass
    return None, None


def _read_cut_segment_frames(cut_mp4: Path, read_start_s: float, n_frames: int, fps: int, seg_idx: int) -> list[np.ndarray]:
    cap = cv2.VideoCapture(str(cut_mp4))
    src_fps = float(cap.get(cv2.CAP_PROP_FPS) or fps)
    total_src = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    start_f = max(0, int(round(read_start_s * src_fps)))
    if total_src > 0:
        start_f = min(start_f, max(0, total_src - 1))
    cap.set(cv2.CAP_PROP_POS_FRAMES, start_f)
    src_frames: list[np.ndarray] = []
    for _ in range(n_frames):
        ok, fr = cap.read()
        if ok and fr is not None:
            src_frames.append(fr)
        elif src_frames:
            src_frames.append(src_frames[-1].copy())
    cap.release()
    if not src_frames:
        raise RuntimeError(f"无法读取 cut.mp4 段 {seg_idx} 帧 (t={read_start_s:.3f}s)")
    return src_frames


def _extract_or_load_matte_sequence(
    cut_mp4: Path,
    read_start_s: float,
    n_frames: int,
    fps: int,
    matte_cache_dir: Path,
    seg_idx: int,
) -> tuple[list[np.ndarray], list[np.ndarray] | None, dict[str, Any]]:
    """读取源帧并提取（或从强绑定源指纹的磁盘缓存秒读）15Hz Apple Vision + 自适应 EMA 灰度遮罩序列。"""
    matte_cache_dir.mkdir(parents=True, exist_ok=True)
    st = cut_mp4.stat()

    src_frames = _read_cut_segment_frames(cut_mp4, read_start_s, n_frames, fps, seg_idx)

    sh, sw = src_frames[0].shape[:2]
    read_start_key = round(float(read_start_s), 4)
    expected_source = {
        "source_name": cut_mp4.name,
        "source_size": int(st.st_size),
        "source_mtime_ns": int(st.st_mtime_ns),
        "read_start_s": read_start_key,
        "n_frames": int(n_frames),
        "sw": int(sw),
        "sh": int(sh),
    }
    key_raw = (
        f"{cut_mp4.name}|{st.st_size}|{st.st_mtime_ns}|"
        f"{read_start_key:.4f}|{n_frames}|{sw}x{sh}|{fps}|v3"
    )
    sha = hashlib.sha1(key_raw.encode("utf-8")).hexdigest()[:16]
    matte_mp4 = matte_cache_dir / f"aroll_{sha}_{seg_idx:03d}.mp4"
    meta_json = matte_cache_dir / f"aroll_{sha}_{seg_idx:03d}.json"

    # 仅允许精确源指纹哈希 + 元数据字段全匹配命中（严禁无哈希 glob 跨片撞车）
    mattes_hit, meta_hit = _try_load_cached_matte(
        matte_mp4, meta_json, n_frames, sw, sh, expected_source=expected_source
    )
    if meta_hit is not None:
        return src_frames, mattes_hit, meta_hit

    # 3. 15Hz Apple Vision 并行推理（多帧并发 + 全局信号量限流，跑满 ANE 且保边缘质量完全一致）
    from modules.m07_mg.editorial_renderer import _extract_foreground_matte_vision

    sample_indices = list(range(0, n_frames, 2))
    if n_frames > 1 and sample_indices[-1] != n_frames - 1:
        sample_indices.append(n_frames - 1)

    raw_mattes: list[np.ndarray | None] = [None] * n_frames
    vision_ok = 0

    def _infer_one(idx_f: int) -> tuple[int, np.ndarray | None]:
        with _VISION_SEMAPHORE:
            return idx_f, _extract_foreground_matte_vision(src_frames[idx_f])

    if len(sample_indices) <= 2:
        for idx_f in sample_indices:
            _, m = _infer_one(idx_f)
            if m is not None:
                raw_mattes[idx_f] = m
                vision_ok += 1
    else:
        n_vworkers = min(_VISION_MAX_CONCURRENCY, len(sample_indices))
        with ThreadPoolExecutor(max_workers=n_vworkers) as vpool:
            for idx_f, m in vpool.map(_infer_one, sample_indices):
                if m is not None:
                    raw_mattes[idx_f] = m
                    vision_ok += 1

    if vision_ok == 0:
        meta = {
            **expected_source,
            "degraded": True,
            "reason": "vision_unavailable",
            "cache_hit": False,
        }
        tmp_meta = meta_json.with_name(f".{meta_json.name}.tmp.{os.getpid()}.{threading.get_ident()}")
        tmp_meta.write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp_meta, meta_json)
        return src_frames, None, meta

    for i in range(n_frames):
        if raw_mattes[i] is None:
            pm = raw_mattes[i - 1] if i > 0 else None
            nm = raw_mattes[i + 1] if i + 1 < n_frames else None
            if pm is not None and nm is not None:
                raw_mattes[i] = ((pm.astype(np.float32) + nm.astype(np.float32)) * 0.5).astype(np.uint8)
            elif pm is not None:
                raw_mattes[i] = pm
            elif nm is not None:
                raw_mattes[i] = nm
            else:
                raw_mattes[i] = np.zeros((sh, sw), dtype=np.uint8)

    ema_m: np.ndarray | None = None
    prev_gray: np.ndarray | None = None
    prev_crown_y: float | None = None
    bad_streak = 0
    degraded = False
    degrade_reason = ""
    crown_ys: list[float] = []
    head_cxs: list[float] = []
    fg_ratios: list[float] = []
    final_mattes: list[np.ndarray] = []

    for i, (fr, m) in enumerate(zip(src_frames, raw_mattes)):
        assert m is not None
        cur_gray = cv2.cvtColor(fr, cv2.COLOR_BGR2GRAY).astype(np.float32)
        mf = m.astype(np.float32)
        if ema_m is None or prev_gray is None:
            ema_m = mf
        else:
            diff = np.abs(cur_gray - prev_gray)
            w_prev = np.where(diff > 20.0, 0.10, 0.32).astype(np.float32)
            ema_m = (1.0 - w_prev) * mf + w_prev * ema_m
        prev_gray = cur_gray
        m_u8 = np.clip(np.round(ema_m), 0, 255).astype(np.uint8)
        final_mattes.append(m_u8)

        fg_mask = m_u8 > 128
        fg_r = float(fg_mask.mean())
        fg_ratios.append(fg_r)
        ys, xs = np.where(fg_mask)
        crown_y = float(ys.min()) if len(ys) > 100 else -1.0
        bad_frame = (fg_r < 0.12) or (fg_r > 0.78) or (crown_y < 0.0)
        if not bad_frame and prev_crown_y is not None:
            if abs(crown_y - prev_crown_y) / float(sh) > 0.06:
                bad_frame = True
        if bad_frame:
            bad_streak += 1
            if bad_streak >= 3:
                degraded = True
                degrade_reason = f"3_consec_bad_at_f{i}_fg={fg_r:.3f}_crown={crown_y:.1f}"
        else:
            bad_streak = 0
            prev_crown_y = crown_y
            crown_ys.append(crown_y)
            if i % 6 == 0:
                hb = (ys >= crown_y) & (ys <= crown_y + 220)
                if np.any(hb):
                    head_cxs.append(float(np.median(xs[hb])))

    meta = {
        **expected_source,
        "degraded": degraded,
        "reason": degrade_reason,
        "src_crown_y": round(float(np.median(crown_ys)), 2) if crown_ys else round(sh * 0.22, 2),
        "src_head_cx": round(float(np.median(head_cxs)), 2) if head_cxs else round(sw * 0.50, 2),
        "fg_ratio_mean": round(float(np.mean(fg_ratios)), 4) if fg_ratios else 0.0,
        "cache_hit": False,
    }

    if not degraded:
        matte_enc = detect_high_quality_encoder()
        tmp_mp4 = matte_mp4.with_name(f".{matte_mp4.stem}.tmp.{os.getpid()}.{threading.get_ident()}.mp4")
        p = subprocess.Popen(
            [
                "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
                "-f", "rawvideo", "-pix_fmt", "gray", "-s", f"{sw}x{sh}", "-r", str(fps), "-i", "-",
                "-an", *matte_enc, str(tmp_mp4),
            ],
            stdin=subprocess.PIPE,
        )
        assert p.stdin is not None
        for m_u8 in final_mattes:
            p.stdin.write(memoryview(m_u8))
        p.stdin.close()
        rc_m = p.wait(timeout=120)
        if rc_m == 0 and tmp_mp4.exists():
            os.replace(tmp_mp4, matte_mp4)
        elif tmp_mp4.exists():
            tmp_mp4.unlink(missing_ok=True)

    tmp_meta = meta_json.with_name(f".{meta_json.name}.tmp.{os.getpid()}.{threading.get_ident()}")
    tmp_meta.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp_meta, meta_json)
    return src_frames, (None if degraded else final_mattes), meta


def _spring_pop(dt: float, freq: float = 15.5, damp: float = 0.46) -> float:
    """欠阻尼弹性曲线：0 -> ~1.08 过冲 -> 1.00 稳落。"""
    if dt <= 0.0:
        return 0.0
    wd = freq * math.sqrt(max(0.01, 1.0 - damp * damp))
    env = math.exp(-damp * freq * dt)
    return 1.0 - env * (math.cos(wd * dt) + (damp * freq / wd) * math.sin(wd * dt))


def _blit_rgba_scaled(
    canvas_bgr: np.ndarray,
    patch_rgba: np.ndarray,
    cx: float,
    cy: float,
    scale: float,
    opacity: float = 1.0,
) -> None:
    """按中心点 (cx, cy) 将 RGBA 贴片弹性缩放并合成到 BGR float32 画布上。"""
    if opacity <= 0.01 or scale <= 0.05:
        return
    h, w = canvas_bgr.shape[:2]
    ph, pw = patch_rgba.shape[:2]
    sw = max(4, int(round(pw * scale)))
    sh = max(4, int(round(ph * scale)))
    scaled = patch_rgba if (sw == pw and sh == ph) else cv2.resize(patch_rgba, (sw, sh), interpolation=cv2.INTER_LINEAR)
    x0 = int(round(cx - sw * 0.5))
    y0 = int(round(cy - sh * 0.5))
    sy0, dy0 = max(0, -y0), max(0, y0)
    sy1, dy1 = min(sh, h - y0), min(h, y0 + sh)
    sx0, dx0 = max(0, -x0), max(0, x0)
    sx1, dx1 = min(sw, w - x0), min(w, x0 + sw)
    if dx1 <= dx0 or dy1 <= dy0:
        return
    bgr = scaled[sy0:sy1, sx0:sx1, :3][:, :, ::-1].astype(np.float32)
    al = (scaled[sy0:sy1, sx0:sx1, 3].astype(np.float32) / 255.0)[:, :, None] * float(opacity)
    canvas_bgr[dy0:dy1, dx0:dx1] = canvas_bgr[dy0:dy1, dx0:dx1] * (1.0 - al) + bgr * al


def _composite_hero_sliced_burst(
    canvas_bgr: np.ndarray,
    hero_rgba: np.ndarray,
    y_band: tuple[int, int],
    t_rel: float,
) -> None:
    """头后巨字前 0.40s 切片爆出：scale 0.82 -> 1.05 -> 1.00 + 5 条水平切片错位合拢。"""
    h, w = canvas_bgr.shape[:2]
    y_top, y_bot = y_band
    band_h = max(20, y_bot - y_top)

    if t_rel <= 0.0:
        # Handle pre-roll 期保持 0.82x + 轻微切片张力，保证逻辑首帧非空且转场自然
        sc = 0.82
        slice_frac = 1.0
    elif t_rel < 0.40:
        u = t_rel / 0.40
        # 欠阻尼回弹：0.82 -> 1.05 (峰值约 u=0.58) -> 1.00
        sp = _spring_pop(t_rel, freq=14.8, damp=0.48)
        sc = 0.82 + 0.18 * sp
        slice_frac = max(0.0, (1.0 - min(1.0, u / 0.78)) ** 2.1)
    else:
        sc = 1.00
        slice_frac = 0.0

    # 快速通道：落定后直接整块合成
    if abs(sc - 1.0) < 1e-3 and slice_frac < 1e-3:
        roi = hero_rgba[y_top:y_bot, :]
        bgr = roi[:, :, :3][:, :, ::-1].astype(np.float32)
        al = (roi[:, :, 3].astype(np.float32) / 255.0)[:, :, None]
        canvas_bgr[y_top:y_bot, :] = canvas_bgr[y_top:y_bot, :] * (1.0 - al) + bgr * al
        return

    # 围绕巨字中心缩放
    crop = hero_rgba[y_top:y_bot, :]
    cx, cy = w * 0.5, (y_top + y_bot) * 0.5
    sw = max(16, int(round(w * sc)))
    sh = max(16, int(round(band_h * sc)))
    scaled = cv2.resize(crop, (sw, sh), interpolation=cv2.INTER_LINEAR)

    # 放入画布同尺寸临时图层，再做 5 条水平切片错位合拢
    layer = np.zeros((h, w, 4), dtype=np.uint8)
    x0 = int(round(cx - sw * 0.5))
    y0 = int(round(cy - sh * 0.5))
    sy0, dy0 = max(0, -y0), max(0, y0)
    sy1, dy1 = min(sh, h - y0), min(h, y0 + sh)
    sx0, dx0 = max(0, -x0), max(0, x0)
    sx1, dx1 = min(sw, w - x0), min(w, x0 + sw)
    if dx1 > dx0 and dy1 > dy0:
        layer[dy0:dy1, dx0:dx1] = scaled[sy0:sy1, sx0:sx1]

    n_slices = 5
    span_y0 = max(0, dy0)
    span_y1 = min(h, dy1)
    sl_h = max(1, (span_y1 - span_y0 + n_slices - 1) // n_slices)
    for si in range(n_slices):
        r0 = span_y0 + si * sl_h
        r1 = min(span_y1, r0 + sl_h)
        if r1 <= r0:
            continue
        dx = int(round((56.0 if si % 2 == 0 else -56.0) * slice_frac))
        sl = layer[r0:r1, :]
        if dx != 0:
            shifted = np.zeros_like(sl)
            if dx > 0:
                shifted[:, dx:] = sl[:, :-dx]
            else:
                shifted[:, :dx] = sl[:, -dx:]
            sl = shifted
        bgr = sl[:, :, :3][:, :, ::-1].astype(np.float32)
        al = (sl[:, :, 3].astype(np.float32) / 255.0)[:, :, None]
        canvas_bgr[r0:r1, :] = canvas_bgr[r0:r1, :] * (1.0 - al) + bgr * al


def _build_z0_z1_studio_assets(
    w: int,
    h: int,
    chassis: str,
    tier: str,
    seg: dict[str, Any],
    aroll_rank: int,
) -> dict[str, Any]:
    """构建 Z0 演播室纹理墙 + 动态 Z1 图层资产（头后巨字 RGBA / 肩侧三节点 + 版画徽章）+ Z3 点缀。"""
    pal = _STUDIO_PALETTES[chassis]
    outer = np.array(pal["outer"], dtype=np.float32)
    peak = np.array(pal["peak"], dtype=np.float32)

    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    dist = np.sqrt(((xx - w * 0.5) / (w * 0.85)) ** 2 + ((yy - h * 0.36) / (h * 0.65)) ** 2)
    glow = np.clip(1.0 - dist * 0.62, 0.0, 1.0) ** 1.2
    rgb = outer[None, None, :] + glow[:, :, None] * (peak - outer)[None, None, :]

    dot_grid = (((yy.astype(np.int32) % 36) == 18) & ((xx.astype(np.int32) % 36) == 18))
    dot_col = np.array(pal["dot"], dtype=np.float32)
    rgb[dot_grid] = rgb[dot_grid] * 0.84 + dot_col * 0.16

    if tier == "hero_quote":
        halo_r = np.sqrt(((xx - w * 0.5) / 480.0) ** 2 + ((yy - 680.0) / 420.0) ** 2)
        halo_w = np.clip(1.0 - halo_r, 0.0, 1.0) ** 1.6
        dots = ((((yy % 10) - 4.5) ** 2 + ((xx % 10) - 4.5) ** 2) <= 2.4 ** 2).astype(np.float32)
        h_alpha = (halo_w * dots * 0.16)[:, :, None]
        accent_rgb = np.array(pal["accent"], dtype=np.float32)
        rgb = rgb * (1.0 - h_alpha) + accent_rgb[None, None, :] * h_alpha

    im = Image.fromarray(np.clip(np.round(rgb), 0, 255).astype(np.uint8))
    dr = ImageDraw.Draw(im)

    label = str(seg.get("sticker_label") or "").strip() or "核心观点"
    issue = _ROMAN_ISSUES[aroll_rank % len(_ROMAN_ISSUES)]

    text_bottom_y = 690
    hero_rgba: np.ndarray | None = None
    hero_band: tuple[int, int] = (110, 740)
    breakdown_items: list[dict[str, Any]] = []
    coral_bgr = np.array(pal["coral"][::-1], dtype=np.float32)
    has_evidence_wall = isinstance(seg.get("evidence_wall"), dict) and bool(seg["evidence_wall"].get("images"))
    z3_rgba = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    dr3 = ImageDraw.Draw(z3_rgba)

    if tier == "hero_quote":
        # 单独绘制头后巨字 RGBA 图层，供前 0.40s 切片弹开爆出（严禁固定兜底词撞车！）
        l1, l2, kicker = split_aroll_hero_lines(seg)
        h_im = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        hdrw = ImageDraw.Draw(h_im)

        f_k = load_font(size=28, kind="mono")
        k_bb = hdrw.textbbox((0, 0), f"✦  {kicker}  ✦", font=f_k)
        hdrw.text(((w - (k_bb[2] - k_bb[0])) // 2, 124), f"✦  {kicker}  ✦", font=f_k, fill=(*pal["muted"], 255))

        sz1 = 204 if len(l1) <= 4 else 166
        f1 = load_font(size=sz1, kind="headline")
        b1 = hdrw.textbbox((0, 0), l1, font=f1)
        x1 = (w - (b1[2] - b1[0])) // 2 - b1[0]
        y1 = 192 - b1[1]
        hdrw.text((x1 + 8, y1 + 10), l1, font=f1, fill=(20, 20, 18, 225))
        hdrw.text((x1, y1), l1, font=f1, fill=(*pal["ink"], 255))

        sz2 = 208 if len(l2) <= 4 else 174
        f2 = load_font(size=sz2, kind="headline")
        b2 = hdrw.textbbox((0, 0), l2, font=f2)
        x2 = (w - (b2[2] - b2[0])) // 2 - b2[0]
        y2 = 434 - b2[1]
        hdrw.text((x2 + 8, y2 + 10), l2, font=f2, fill=(20, 20, 18, 225))
        hdrw.text((x2, y2), l2, font=f2, fill=(*pal["accent"], 255))
        text_bottom_y = y2 + b2[3]
        bar_y0 = min(706, text_bottom_y + 10)
        bar_y1 = min(722, text_bottom_y + 24)
        hdrw.rounded_rectangle((110, bar_y0, w - 110, bar_y1), radius=7, fill=(*pal["coral"], 255))

        hero_rgba = np.array(h_im)
        hero_band = (110, min(h, bar_y1 + 18))

    elif tier == "breakdown":
        # 顶部主标题保留在墙面，肩侧 3 节点 + 木刻版画做独立 RGBA 贴片随口播逐个弹入（排除与主标题重复词，零 EP 硬编码）
        main_lbl, sub_lbl = _split_aroll_display_label(seg)
        l1_b, l2_b, _ = split_aroll_hero_lines(seg)
        bd_title = main_lbl
        nodes: list[str] = []
        for cand in (sub_lbl[:4] if sub_lbl else "", l2_b, l1_b):
            c = cand.strip()[:4]
            if not c or c == bd_title or c in nodes:
                continue
            if len(c) >= 2 and (c in bd_title or bd_title in c):
                continue
            if any(b in c for b in _BANNED_AROLL_FALLBACKS):
                continue
            nodes.append(c)
        if len(nodes) < 3:
            for ch in _extract_aroll_chunks(seg, exclude=set(nodes) | {bd_title}):
                if len(ch) >= 2 and (ch in bd_title or bd_title in ch):
                    continue
                nodes.append(ch[:4])
                if len(nodes) >= 3:
                    break
        for pad_lbl in ("核心要点", "关键环节", "一线实测"):
            if len(nodes) >= 3:
                break
            if pad_lbl not in nodes:
                nodes.append(pad_lbl)
        nodes = nodes[:3]
        f_title = load_font(size=92, kind="headline")
        bt = dr.textbbox((0, 0), bd_title, font=f_title)
        tx = (w - (bt[2] - bt[0])) // 2 - bt[0]
        dr.text((tx, 124 - bt[1]), bd_title, font=f_title, fill=pal["ink"])
        dr.rounded_rectangle((330, 238, 750, 246), radius=4, fill=pal["coral"])

        node_rects = [
            (54, 304, 314, 386),
            (766, 304, 1026, 386),
            (54, 424, 314, 506),
        ]
        node_times = (0.15, 0.85, 1.55)
        f_nd = load_font(size=36, kind="headline")

        for idx_n, (txt_n, (x0, y0, x1, y1), pop_t) in enumerate(zip(nodes, node_rects, node_times)):
            pad = 12
            cw = (x1 - x0) + pad * 2
            ch = (y1 - y0) + pad * 2
            card_im = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
            cdr = ImageDraw.Draw(card_im)
            cdr.rounded_rectangle((pad + 6, pad + 6, cw - pad + 6, ch - pad + 6), radius=12, fill=(20, 20, 18, 225))
            cdr.rounded_rectangle(
                (pad, pad, cw - pad, ch - pad),
                radius=12,
                fill=(*pal["card_bg"], 255),
                outline=(*(pal["coral"] if idx_n == 2 else (27, 26, 24)), 255),
                width=3,
            )
            bn = cdr.textbbox((0, 0), txt_n, font=f_nd)
            nx = pad + ((x1 - x0) - (bn[2] - bn[0])) // 2 - bn[0]
            ny = pad + ((y1 - y0) - (bn[3] - bn[1])) // 2 - bn[1]
            cdr.text((nx, ny), txt_n, font=f_nd, fill=(*pal["card_ink"], 255))
            breakdown_items.append(
                {
                    "kind": "node",
                    "idx": idx_n,
                    "rgba": np.array(card_im),
                    "cx": (x0 + x1) * 0.5,
                    "cy": (y0 + y1) * 0.5,
                    "pop_t": pop_t,
                }
            )

        # 右肩木刻版画徽章：与第 3 节点同在 1.55s 弹簧弹入
        matched = match_illustration_for_beat(str(seg.get("intent") or "") + " " + label)
        if matched and Path(matched["abs_path"]).is_file():
            with Image.open(matched["abs_path"]) as ill:
                ill = ill.convert("RGBA")
                ill.thumbnail((220, 220), Image.Resampling.LANCZOS)
                bw, bh = 256, 256
                badge_im = Image.new("RGBA", (bw, bh), (0, 0, 0, 0))
                bdr = ImageDraw.Draw(badge_im)
                bdr.rounded_rectangle((14, 14, bw - 6, bh - 6), radius=18, fill=(20, 20, 18, 220))
                bdr.rounded_rectangle((8, 8, bw - 12, bh - 12), radius=18, fill=(*pal["card_bg"], 255), outline=(27, 26, 24, 255), width=3)
                badge_im.paste(ill, ((bw - ill.width) // 2 - 2, (bh - ill.height) // 2 - 2), ill)
                breakdown_items.append(
                    {
                        "kind": "badge",
                        "idx": 3,
                        "rgba": np.array(badge_im),
                        "cx": 784 + 110.0,
                        "cy": 412 + 110.0,
                        "pop_t": 1.55,
                    }
                )
        text_bottom_y = 510

    else:
        pill_lbl, pill_sub = _split_aroll_display_label(seg)
        kicker = pill_sub or "FIELD NOTE"
        # 证据墙模式移除右上大号罗马水印（避免在深蓝底上形成不明灰蓝悬浮块并越过 x=968 安全区）
        if not has_evidence_wall:
            f_big_num = load_font(size=240, kind="mono")
            bn = dr.textbbox((0, 0), issue, font=f_big_num)
            wm_col = tuple(int(pal["peak"][c] * 0.72 + pal["ink"][c] * 0.28) for c in range(3))
            dr.text((w - (bn[2] - bn[0]) - 64, 152 - bn[1]), issue, font=f_big_num, fill=wm_col)

        f_pill = load_font(size=42, kind="headline")
        bp = dr.textbbox((0, 0), pill_lbl, font=f_pill)
        pw = (bp[2] - bp[0]) + 72
        ph = 76
        px0, py0 = 64, 178
        # 证据墙模式下将标签与副标放到前景层 Z3（不受 dim_bg 压暗），并提升副标对比度为暖米白
        target_dr = dr3 if has_evidence_wall else dr
        alpha_s = (255,) if has_evidence_wall else ()
        target_dr.rounded_rectangle((px0 + 6, py0 + 6, px0 + pw + 6, py0 + ph + 6), radius=12, fill=(20, 20, 18, *alpha_s))
        target_dr.rounded_rectangle((px0, py0, px0 + pw, py0 + ph), radius=12, fill=(*pal["card_bg"], *alpha_s), outline=(27, 26, 24, *alpha_s), width=3)
        target_dr.ellipse((px0 + 20, py0 + 28, px0 + 38, py0 + 46), fill=(*pal["coral"], *alpha_s))
        target_dr.text((px0 + 50, py0 + (ph - (bp[3] - bp[1])) // 2 - bp[1]), pill_lbl, font=f_pill, fill=(*pal["card_ink"], *alpha_s))

        f_sub = load_font(size=24 if has_evidence_wall else 22, kind="headline" if pill_sub else "mono")
        sub_col = (*pal["ink"], 255) if has_evidence_wall else pal["muted"]
        target_dr.text((68, 270), kicker, font=f_sub, fill=sub_col)
        text_bottom_y = 300

    # Z3 钉死前景层（不随 bg_z 视差缩放裁切！）：顶部杂志刊头（收于 x<=948 安全区内）
    f_mono = load_font(size=22, kind="mono")
    dr3.ellipse((58, 70, 72, 84), fill=(*pal["coral"], 255))
    hdr = f"STUDIO NOTE // {issue}"
    dr3.text((86, 64), hdr, font=f_mono, fill=(*pal["ink"], 255))
    bb_h = dr3.textbbox((86, 64), hdr, font=f_mono)
    bb_i = dr3.textbbox((0, 0), issue, font=f_mono)
    issue_right = 946 if has_evidence_wall else (w - 64)
    issue_x = issue_right - (bb_i[2] - bb_i[0])
    if bb_h[2] + 24 < issue_x - 16:
        dr3.line([(bb_h[2] + 24, 77), (issue_x - 16, 77)], fill=(*pal["muted"], 255), width=2)
    dr3.text((issue_x, 64), issue, font=f_mono, fill=(*pal["coral"], 255))
    if not has_evidence_wall:
        mark_col = (*pal["coral"], 210)
        dr3.line([(66, 734), (94, 734)], fill=mark_col, width=3)
        dr3.line([(80, 720), (80, 748)], fill=mark_col, width=3)
        dr3.rectangle((998, 724, 1020, 746), outline=(*pal["ink"], 170), width=2)
        dr3.ellipse((1005, 731, 1013, 739), fill=mark_col)

    return {
        "wall_bgr": cv2.cvtColor(np.array(im), cv2.COLOR_RGB2BGR),
        "z3_rgba": np.array(z3_rgba),
        "hero_rgba": hero_rgba,
        "hero_band": hero_band,
        "breakdown_items": breakdown_items,
        "coral_bgr": coral_bgr,
        "text_bottom_y": text_bottom_y,
        "tier": tier,
        "chassis": chassis,
    }


# 默认人脸五官核心保护区（1080×1440 画布中居中宽松中景人物头脸区间，证据卡片严禁压入）
DEFAULT_FACE_PROTECT_RECT: tuple[int, int, int, int] = (356, 510, 368, 390)


def _rects_overlap(a: tuple[int, int, int, int], b: tuple[int, int, int, int]) -> bool:
    ax0, ay0, aw, ah = a
    bx0, by0, bw, bh = b
    return not (ax0 + aw <= bx0 or bx0 + bw <= ax0 or ay0 + ah <= by0 or by0 + bh <= ay0)


def build_evidence_wall_cards(
    seg: dict[str, Any],
    w: int = CANVAS_3X4[0],
    h: int = CANVAS_3X4[1],
    *,
    face_protect_rect: tuple[int, int, int, int] = DEFAULT_FACE_PROTECT_RECT,
) -> list[dict[str, Any]]:
    """为 aroll_full 构造肩后两侧暖米纸细边证据墙卡片；无真实图片素材时返回空列表安全降级，严禁遮挡人脸。"""
    ew = seg.get("evidence_wall")
    if not isinstance(ew, dict):
        return []
    raw_imgs = ew.get("images") or []
    captions = ew.get("captions") or []
    if not isinstance(raw_imgs, list) or not raw_imgs:
        return []

    valid_pairs: list[tuple[Path, str]] = []
    for i, raw_p in enumerate(raw_imgs):
        p = Path(str(raw_p or "").strip())
        if p.is_file():
            cap_txt = str(captions[i]).strip()[:12] if i < len(captions) else ""
            valid_pairs.append((p, cap_txt))
        if len(valid_pairs) >= 2:
            break

    # 无真实有效素材时安全降级，不强行乱拼占位图
    if not valid_pairs:
        return []

    fx0, fy0, fw, fh = face_protect_rect
    fx1 = fx0 + fw
    # 两侧安全槽位严格在人脸保护区之外（左槽 <= fx0 - 16，右槽 >= fx1 + 16）
    left_max_w = max(140, min(256, fx0 - 38))
    right_max_w = max(140, min(256, (w - fx1) - 38))
    slot_specs = (
        {"side": "left", "max_w": left_max_w, "cx": max(left_max_w * 0.5 + 18, fx0 - 18 - left_max_w * 0.5), "cy": 618.0, "angle": -6.0, "pop_t": 0.14},
        {"side": "right", "max_w": right_max_w, "cx": min(w - right_max_w * 0.5 - 18, fx1 + 18 + right_max_w * 0.5), "cy": 618.0, "angle": 6.0, "pop_t": 0.34},
    )

    cards: list[dict[str, Any]] = []
    f_cap = load_font(size=22, kind="headline")
    for idx_c, ((img_p, cap_txt), slot) in enumerate(zip(valid_pairs, slot_specs)):
        try:
            with Image.open(img_p) as src_im:
                src_rgb = ImageOps.exif_transpose(src_im).convert("RGB")
        except (OSError, ValueError):
            continue

        cw = int(slot["max_w"])
        ch = int(round(cw * 1.24))
        border = 10
        cap_h = 38 if cap_txt else 10
        inner_w = max(60, cw - border * 2)
        inner_h = max(80, ch - border * 2 - cap_h)
        fitted = ImageOps.fit(src_rgb, (inner_w, inner_h), method=Image.Resampling.LANCZOS)

        # 花椒暖米纸细边（#DDD4C0）+ 纸纹框线（#BBAE96）+ 轻纸影
        card = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
        dr = ImageDraw.Draw(card)
        dr.rounded_rectangle(
            (0, 0, cw - 1, ch - 1),
            radius=14,
            fill=(221, 212, 192, 255),
            outline=(187, 174, 150, 255),
            width=3,
        )
        card.paste(fitted, (border, border))
        if cap_txt:
            bb = dr.textbbox((0, 0), cap_txt, font=f_cap)
            tx = (cw - (bb[2] - bb[0])) // 2 - bb[0]
            ty = ch - cap_h + max(2, (cap_h - (bb[3] - bb[1])) // 2) - bb[1]
            dr.text((tx, ty), cap_txt, font=f_cap, fill=(27, 26, 24, 255))

        rot = card.rotate(float(slot["angle"]), expand=True, resample=Image.Resampling.BICUBIC)
        # 轻柔纸影层
        pad = 16
        framed = Image.new("RGBA", (rot.width + pad * 2, rot.height + pad * 2), (0, 0, 0, 0))
        sh = Image.new("RGBA", rot.size, (0, 0, 0, 0))
        sh_a = rot.getchannel("A").point(lambda a: int(a * 0.34))
        sh.paste((16, 20, 28, 255), (0, 0), sh_a)
        sh = sh.filter(ImageFilter.GaussianBlur(radius=7))
        framed.alpha_composite(sh, (pad + 4, pad + 8))
        framed.alpha_composite(rot, (pad, pad))

        # 再次校验旋转后包围盒不侵入人脸保护区；若擦边则向画布外侧微推
        bw_f, bh_f = framed.size
        cx = float(slot["cx"])
        cy = float(slot["cy"])
        if slot["side"] == "left":
            max_cx = fx0 - 8 - rot.width * 0.5
            cx = min(cx, max(rot.width * 0.5 + 8, max_cx))
        else:
            min_cx = fx1 + 8 + rot.width * 0.5
            cx = max(cx, min(w - rot.width * 0.5 - 8, min_cx))

        bbox = (
            int(round(cx - rot.width * 0.5)),
            int(round(cy - rot.height * 0.5)),
            rot.width,
            rot.height,
        )
        # 若极端情况下仍与人脸区相交则等比缩小到安全外侧
        if _rects_overlap(bbox, face_protect_rect):
            avail = max(80, (fx0 - 20) if slot["side"] == "left" else (w - fx1 - 20))
            shrink = min(0.88, avail / float(max(1, rot.width)))
            nw = max(48, int(round(bw_f * shrink)))
            nh = max(48, int(round(bh_f * shrink)))
            framed = framed.resize((nw, nh), Image.Resampling.LANCZOS)
            rw_s = int(round(rot.width * shrink))
            rh_s = int(round(rot.height * shrink))
            cx = (rw_s * 0.5 + 10.0) if slot["side"] == "left" else (w - rw_s * 0.5 - 10.0)
            bbox = (int(round(cx - rw_s * 0.5)), int(round(cy - rh_s * 0.5)), rw_s, rh_s)

        cards.append(
            {
                "side": slot["side"],
                "source_path": str(img_p),
                "caption": cap_txt,
                "rgba": np.array(framed),
                "cx": round(cx, 1),
                "cy": round(cy, 1),
                "bbox": bbox,
                "pop_t": float(slot["pop_t"]),
                "overlaps_face": _rects_overlap(bbox, face_protect_rect),
            }
        )
    return cards


def composite_evidence_wall(
    bg_u8: np.ndarray,
    cards: list[dict[str, Any]],
    t_rel: float,
    *,
    dim_bg: float = 0.78,
) -> np.ndarray:
    """在背景适度压暗后，将肩后暖米纸证据卡片弹性合成到 Z1 层（位于人物抠像 Z2 之后）。"""
    if not cards:
        return bg_u8
    dim_clamped = max(0.50, min(0.95, float(dim_bg)))
    out_f = bg_u8.astype(np.float32) * dim_clamped
    for c in cards:
        dt = t_rel - float(c.get("pop_t", 0.12))
        if dt > -0.04:
            sp = _spring_pop(max(0.0, dt), freq=14.5, damp=0.52)
            sc = 0.84 + 0.16 * sp
            op = min(1.0, max(0.25, (dt + 0.04) / 0.16))
            _blit_rgba_scaled(out_f, c["rgba"], float(c["cx"]), float(c["cy"]), sc, op)
    return np.clip(np.rint(out_f), 0.0, 255.0).astype(np.uint8)


def render_evidence_wall_preview_frame(
    seg: dict[str, Any],
    person_bgr: np.ndarray,
    person_matte: np.ndarray,
    *,
    chassis: str = "blue",
    t_rel: float = 1.0,
) -> tuple[np.ndarray, list[dict[str, Any]]]:
    """渲染单帧 aroll_full 抠像证据墙验收帧（Z0 深海军蓝压暗墙 -> Z1 暖米纸证据卡 -> Z2 真人前景抠像 -> Z3 刊头）。"""
    from modules.m07_mg.editorial_renderer import build_jqq_sticker_masks

    w, h = CANVAS_3X4
    pal = _STUDIO_PALETTES.get(chassis, _STUDIO_PALETTES["blue"])
    assets = _build_z0_z1_studio_assets(w, h, chassis, "breath", seg, 0)
    bg_u8 = assets["wall_bgr"].copy()

    cards = build_evidence_wall_cards(seg, w, h)
    dim_bg = float((seg.get("evidence_wall") or {}).get("dim_bg", 0.78)) if isinstance(seg.get("evidence_wall"), dict) else 0.78
    if cards:
        bg_u8 = composite_evidence_wall(bg_u8, cards, t_rel, dim_bg=dim_bg)

    # 人物前景紧贴底边 y=1440 出血（裁净底边 4% 灰桌沿，移除底边闭合描边，耳周/发际 matte 收缩 2px，描边 5px）
    sh, sw = person_bgr.shape[:2]
    fg_mask_full = person_matte > 128
    ys_full, _xs_full = np.where(fg_mask_full)
    eff_sh = int(round(sh * 0.96)) if (len(ys_full) > 80 and int(ys_full.max()) >= sh - 8) else sh
    person_crop = person_bgr[:eff_sh, :]
    matte_crop = person_matte[:eff_sh, :]

    fg_mask = matte_crop > 128
    ys, xs = np.where(fg_mask)
    src_crown_y = float(ys.min()) if len(ys) > 80 else eff_sh * 0.22
    src_head_cx = float(np.median(xs[ys <= src_crown_y + 220])) if len(ys) > 80 else sw * 0.50
    target_crown_y = 572.0
    target_bottom_y = float(h) + 8.0
    base_scale = float(np.clip((target_bottom_y - target_crown_y) / max(320.0, float(eff_sh) - src_crown_y), 0.78, 1.12))
    tx = (w * 0.5) - src_head_cx * base_scale
    ty = target_crown_y - src_crown_y * base_scale
    mat = np.array([[base_scale, 0.0, tx], [0.0, base_scale, ty]], dtype=np.float32)

    fr_w = cv2.warpAffine(person_crop, mat, (w, h), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)
    m_w = cv2.warpAffine(matte_crop, mat, (w, h), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT, borderValue=0)
    # 底部复制延伸 28px 后再生成贴纸轮廓，再裁回 h，彻底消除底部水平闭合描边
    pad_bot = 28
    m_pad = cv2.copyMakeBorder(m_w, 0, pad_bot, 0, 0, cv2.BORDER_REPLICATE)
    fg_core_p, outline_p, shadow_p = build_jqq_sticker_masks(m_pad, outline_px=5, shadow_dx=8, shadow_dy=8, erode_px=2)
    fg_core = fg_core_p[:h, :]
    outline_m = outline_p[:h, :]
    shadow_m = shadow_p[:h, :]

    canvas_f = bg_u8.astype(np.float32)
    shadow_bgr = np.array([22.0, 24.0, 24.0], dtype=np.float32)
    outline_bgr = np.array(pal["outline"][::-1], dtype=np.float32)
    canvas_f += (shadow_bgr[None, None, :] - canvas_f) * (shadow_m * 0.85)[:, :, None]
    canvas_f += (outline_bgr[None, None, :] - canvas_f) * outline_m[:, :, None]
    canvas_f += (fr_w.astype(np.float32) - canvas_f) * fg_core[:, :, None]

    z3_rgba = assets["z3_rgba"]
    if z3_rgba is not None:
        z3_bgr = z3_rgba[:, :, :3][:, :, ::-1].astype(np.float32)
        z3_a = (z3_rgba[:, :, 3].astype(np.float32) / 255.0)[:, :, None]
        canvas_f = canvas_f * (1.0 - z3_a) + z3_bgr * z3_a

    return np.clip(np.rint(canvas_f), 0.0, 255.0).astype(np.uint8), cards


def _draw_breakdown_connectors(
    canvas_bgr: np.ndarray,
    t_rel: float,
    coral_bgr: np.ndarray,
    *,
    has_node3: bool = True,
) -> None:
    """按目标节点弹入进度绘制虚线连线（绝不提前画出悬空断线）。"""
    col = (int(coral_bgr[0]), int(coral_bgr[1]), int(coral_bgr[2]))
    # 1. 节点 1 -> 节点 2 水平虚线（随节点 2 @ 0.85s 同步推进）
    if t_rel > 0.62:
        p1 = min(1.0, (t_rel - 0.62) / 0.28)
        x_max = int(round(324 + (756 - 324) * p1))
        for sx in range(324, x_max, 22):
            ex = min(x_max, sx + 12)
            if ex > sx:
                cv2.line(canvas_bgr, (sx, 345), (ex, 345), col, thickness=4, lineType=cv2.LINE_AA)
    # 2. 节点 1 -> 节点 3 竖向虚线（仅在存在第 3 节点且 @ 1.55s 即将弹入时绘制）
    if has_node3 and t_rel > 1.48:
        p2 = min(1.0, (t_rel - 1.48) / 0.18)
        y_max = int(round(392 + (422 - 392) * p2))
        for sy in range(392, y_max, 10):
            ey = min(y_max, sy + 5)
            if ey > sy:
                cv2.line(canvas_bgr, (184, sy), (184, ey), col, thickness=4, lineType=cv2.LINE_AA)


def _render_degraded_aroll(
    src_frames: list[np.ndarray],
    out_mp4: Path,
    chassis: str,
    seg: dict[str, Any],
    aroll_rank: int,
    fps: int,
) -> dict[str, Any]:
    """硬退化兜底：暖调校准满宽竖景框 RectPx(0, 300, 1080, 960) + 顶部刊头 + 底部 #181816 台座。"""
    w, h = CANVAS_3X4
    pal = _STUDIO_PALETTES[chassis]
    box = RectPx(0, 300, 1080, 960)

    bg = Image.new("RGB", (w, h), pal["outer"])
    dr = ImageDraw.Draw(bg)
    dr.rectangle((0, box.bottom, w, h), fill=(24, 24, 22))
    dr.line([(0, box.bottom), (w, box.bottom)], fill=pal["coral"], width=4)
    label = str(seg.get("sticker_label") or "核心观点").strip()
    issue = _ROMAN_ISSUES[aroll_rank % len(_ROMAN_ISSUES)]
    f_m = load_font(size=24, kind="mono")
    f_h = load_font(size=72, kind="headline")
    dr.ellipse((58, 54, 72, 68), fill=pal["coral"])
    dr.text((88, 48), f"STUDIO // {issue}", font=f_m, fill=pal["ink"])
    bt = dr.textbbox((0, 0), label, font=f_h)
    dr.text(((w - (bt[2] - bt[0])) // 2 - bt[0], 148 - bt[1]), label, font=f_h, fill=pal["ink"])
    bg_bgr = cv2.cvtColor(np.array(bg), cv2.COLOR_RGB2BGR)

    sh, sw = src_frames[0].shape[:2]
    target_ar = box.w / float(box.h)
    cw = min(sw, int(round(sh * target_ar)))
    cx = max(0, (sw - cw) // 2)
    cy, ch = 0, sh

    enc = detect_high_quality_encoder()
    cmd = [
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{w}x{h}", "-r", str(fps), "-i", "-",
        "-an", *enc, "-g", str(fps), str(out_mp4),
    ]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    assert proc.stdin is not None
    n_frames = len(src_frames)
    try:
        for i, fr in enumerate(src_frames):
            canvas = bg_bgr.copy()
            u = i / float(max(1, n_frames - 1))
            z = 1.00 + 0.08 * u
            zcw = int(round(cw / z))
            zch = int(round(ch / z))
            zcx = max(0, min(sw - zcw, cx + (cw - zcw) // 2))
            zcy = max(0, min(sh - zch, cy + (ch - zch) // 2))
            crop = cv2.resize(fr[zcy : zcy + zch, zcx : zcx + zcw], (box.w, box.h), interpolation=cv2.INTER_LANCZOS4)
            canvas[box.y : box.bottom, box.x : box.right] = crop
            proc.stdin.write(canvas.tobytes())
    finally:
        proc.stdin.close()
        rc = proc.wait(timeout=180)
    if rc != 0 or not out_mp4.exists():
        raise RuntimeError(f"退化兜底 A-roll 渲染失败 rc={rc}")

    return {
        "main_rect": box.as_list(),
        "src_crop": [cx, cy, cw, ch],
        "aroll_portrait_rect": [220, 420, 640, 640],
        "degraded": True,
        "chassis": chassis,
        "tier": "fallback_vertical",
        "head_overlap_px": 0,
    }


def render_wrapped_aroll_segment(
    seg: dict[str, Any],
    cut_mp4: Path,
    out_mp4: Path,
    matte_cache_dir: Path,
    *,
    read_start_s: float,
    n_frames: int,
    aroll_rank: int,
    total_arolls: int,
    fps: int = 30,
    handle_in_frames: int = 0,
) -> dict[str, Any]:
    """渲染单段 1080×1440 动态 Wrapped A-Roll Studio 净版舞台片段（含活体 handles，不含字幕/圆窗）。"""
    idx = int(seg["idx"])
    w, h = CANVAS_3X4
    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    tier, chassis = classify_aroll_style(seg, aroll_rank, total_arolls)
    pal = _STUDIO_PALETTES[chassis]

    src_frames, mattes, matte_meta = _extract_or_load_matte_sequence(
        cut_mp4=cut_mp4,
        read_start_s=read_start_s,
        n_frames=n_frames,
        fps=fps,
        matte_cache_dir=matte_cache_dir,
        seg_idx=idx,
    )

    if mattes is None or matte_meta.get("degraded"):
        return _render_degraded_aroll(src_frames, out_mp4, chassis, seg, aroll_rank, fps)

    assets = _build_z0_z1_studio_assets(w, h, chassis, tier, seg, aroll_rank)
    wall_u8 = assets["wall_bgr"]
    z3_rgba = assets["z3_rgba"]
    hero_rgba = assets["hero_rgba"]
    hero_band = assets["hero_band"]
    breakdown_items = assets["breakdown_items"]
    coral_bgr = assets["coral_bgr"]
    evidence_cards = build_evidence_wall_cards(seg, w, h)
    ew_cfg = seg.get("evidence_wall") if isinstance(seg.get("evidence_wall"), dict) else {}
    evidence_dim_bg = float(ew_cfg.get("dim_bg", 0.78)) if evidence_cards else 1.0

    sh, sw = src_frames[0].shape[:2]
    src_crown_y = float(matte_meta.get("src_crown_y", sh * 0.22))
    src_head_cx = float(matte_meta.get("src_head_cx", sw * 0.50))
    target_crown_y = 584.0 if tier == "hero_quote" else 612.0
    # 以底台暗带上方 (1356px) 为底边基准自适应缩放：近景机位自动回缩至 0.72-0.80 保留完整双肩，远景保持 0.95-1.05
    need_scale = (1356.0 - target_crown_y) / max(320.0, float(sh) - src_crown_y)
    base_scale = float(np.clip(need_scale, 0.72, 1.05))

    outline_bgr = np.array(pal["outline"][::-1], dtype=np.float32)
    shadow_bgr = np.array([22.0, 24.0, 24.0], dtype=np.float32)

    # Z3 钉死层分两段紧凑 ROI（顶部刊头 52..108 与肩外侧点缀 716..752），零全帧冗余混合
    z3_slices: list[tuple[int, int, np.ndarray, np.ndarray]] = []
    z3_bands = ((44, 340), (712, 756)) if evidence_cards else ((44, 112), (712, 756))
    if z3_rgba is not None:
        for b0, b1 in z3_bands:
            sub = z3_rgba[b0:b1, :]
            zys = np.where(sub[:, :, 3] > 0)[0]
            if len(zys) > 0:
                zy0 = b0 + int(zys.min())
                zy1 = b0 + int(zys.max()) + 1
                z3_crop = z3_rgba[zy0:zy1, :]
                z3_slices.append((
                    zy0,
                    zy1,
                    z3_crop[:, :, :3][:, :, ::-1].astype(np.float32),
                    (z3_crop[:, :, 3].astype(np.float32) / 255.0)[:, :, None],
                ))

    enc = detect_high_quality_encoder()
    cmd = [
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{w}x{h}", "-r", str(fps), "-i", "-",
        "-an", *enc, "-g", str(fps), str(out_mp4),
    ]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    assert proc.stdin is not None

    overlap_samples: list[int] = []
    text_bot_y = int(assets["text_bottom_y"])
    # 温和呼吸感微推镜，避免推进成怼脸大头
    zoom_amp = 0.035 if tier == "hero_quote" else 0.030
    from modules.m07_mg.editorial_renderer import build_jqq_sticker_masks

    # 人物区域垂直混合起点（人物头顶在 target_crown_y>=584，顶部 ~500px 无需全帧 float32 合成）
    fg_y_floor = max(0, int(target_crown_y) - 64)
    bar_tint = np.array([192.0, 212.0, 221.0], dtype=np.float32)
    hero_y0, hero_y1 = hero_band

    try:
        for i, (fr_raw, m_raw) in enumerate(zip(src_frames, mattes)):
            u = i / float(max(1, n_frames - 1))
            t_rel = (i - handle_in_frames) / float(fps)
            ease_u = u * u * (3.0 - 2.0 * u)
            zoom = 1.00 + zoom_amp * ease_u

            # Z0 基础纹理墙 + 可选肩后证据墙（Z1 层，位于人物抠像之后，无素材时安全降级跳过）+ Z1 动态图元
            bg_u8 = wall_u8.copy()
            if evidence_cards:
                bg_u8 = composite_evidence_wall(bg_u8, evidence_cards, t_rel, dim_bg=evidence_dim_bg)
            if tier == "hero_quote" and hero_rgba is not None:
                band_f = bg_u8[0:hero_y1, :].astype(np.float32)
                _composite_hero_sliced_burst(band_f, hero_rgba[:hero_y1, :], (hero_y0, hero_y1), t_rel)
                bg_u8[0:hero_y1, :] = np.clip(np.rint(band_f), 0.0, 255.0).astype(np.uint8)
            elif tier == "breakdown":
                has_n3 = sum(1 for it in breakdown_items if it.get("kind") == "node") >= 3
                _draw_breakdown_connectors(bg_u8, t_rel, coral_bgr, has_node3=has_n3)
                # 节点与徽章全部位于 y < 680，仅在该带区混合
                bd_f = bg_u8[0:680, :].astype(np.float32)
                for item in breakdown_items:
                    dt = t_rel - float(item["pop_t"])
                    if dt > -0.02:
                        sp = _spring_pop(max(0.0, dt), freq=15.5, damp=0.46)
                        sc = 0.56 + 0.44 * sp
                        op = min(1.0, max(0.0, (dt + 0.02) / 0.12))
                        bob = math.sin(max(0.0, dt) * 2.5 + float(item["idx"])) * 4.5 if dt > 0.25 else 0.0
                        _blit_rgba_scaled(bd_f, item["rgba"], float(item["cx"]), float(item["cy"]) + bob, sc, op)
                bg_u8[0:680, :] = np.clip(np.rint(bd_f), 0.0, 255.0).astype(np.uint8)

            # Z0+Z1 背景 0.55x 视差缓推（uint8 warpAffine 释放 GIL 且比 float32 快 ~3x）
            bg_z = 1.00 + (zoom_amp * 0.55) * ease_u
            if bg_z > 1.0005:
                bw_z, bh_z = w / bg_z, h / bg_z
                bx0, by0 = (w - bw_z) * 0.5, (h - bh_z) * 0.38
                bm = np.array([[bg_z, 0.0, -bx0 * bg_z], [0.0, bg_z, -by0 * bg_z]], dtype=np.float32)
                canvas_u8 = cv2.warpAffine(bg_u8, bm, (w, h), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
            else:
                canvas_u8 = bg_u8

            # Z2 真人半身抠像（1.00 -> 1.10x / 1.09x 明显推镜 + 6px 实心贴纸描边 + 12px 偏移影）
            cur_scale = base_scale * zoom
            tx = (w * 0.5) - src_head_cx * cur_scale
            ty = (target_crown_y - 14.0 * ease_u) - src_crown_y * cur_scale
            mat = np.array([[cur_scale, 0.0, tx], [0.0, cur_scale, ty]], dtype=np.float32)

            fr_w = cv2.warpAffine(fr_raw, mat, (w, h), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)
            m_w = cv2.warpAffine(m_raw, mat, (w, h), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT, borderValue=0)

            fg_core, outline_m, shadow_m = build_jqq_sticker_masks(m_w, outline_px=6, shadow_dx=12, shadow_dy=12)

            # 源片顶边平切断头保护：当原片头发紧贴上沿被平切时 (src_crown_y <= 28px)，
            # 沿平切横边抹掉硬描边/投影并轻度羽化 12px，杜绝「裁纸刀水平切头贴纸感」
            if src_crown_y <= 28.0:
                y_flat = int(round(max(0.0, ty)))
                fade_end = min(h, y_flat + 26)
                ol_fade = np.ones((max(0, fade_end - y_flat), 1), dtype=np.float32)
                if len(ol_fade) > 0:
                    ramp_n = len(ol_fade)
                    ramp = np.clip((np.arange(ramp_n, dtype=np.float32) - ramp_n * 0.35) / max(1.0, ramp_n * 0.65), 0.0, 1.0)
                    outline_m[:y_flat, :] = 0.0
                    shadow_m[:y_flat, :] = 0.0
                    outline_m[y_flat:fade_end, :] *= ramp[:, None]
                    shadow_m[y_flat:fade_end, :] *= ramp[:, None]
                fg_fend = min(h, y_flat + 12)
                if fg_fend > y_flat:
                    f_ramp = np.linspace(0.0, 1.0, fg_fend - y_flat, dtype=np.float32)
                    fg_core[y_flat:fg_fend, :] *= f_ramp[:, None]

            if i % 15 == 0 and tier == "hero_quote":
                ys_c = np.where(fg_core > 0.5)[0]
                if len(ys_c) > 0:
                    overlap_samples.append(max(0, text_bot_y - int(ys_c.min())))

            # 仅对人物垂直范围 [y_start:h, :] 做 float32 边缘精混（保持像素级边缘质量，零冗余顶部计算）
            ys_nz = np.where(outline_m > 0.01)[0]
            y_start = min(fg_y_floor, int(ys_nz.min())) if len(ys_nz) > 0 else fg_y_floor
            roi_c = canvas_u8[y_start:h, :].astype(np.float32)
            sh_a = (shadow_m[y_start:h, :] * 0.88)[:, :, None]
            roi_c += (shadow_bgr[None, None, :] - roi_c) * sh_a
            ol_a = outline_m[y_start:h, :][:, :, None]
            roi_c += (outline_bgr[None, None, :] - roi_c) * ol_a
            fg_a = fg_core[y_start:h, :][:, :, None]
            roi_c += (fr_w[y_start:h, :].astype(np.float32) - roi_c) * fg_a
            canvas_u8[y_start:h, :] = np.clip(np.rint(roi_c), 0.0, 255.0).astype(np.uint8)

            bot_f = canvas_u8[1336:1440, :].astype(np.float32)
            canvas_u8[1336:1440, :] = np.clip(
                np.rint(bot_f * 0.35 + shadow_bgr[None, None, :] * 0.65), 0.0, 255.0
            ).astype(np.uint8)
            line_f = canvas_u8[1334:1337, :].astype(np.float32)
            canvas_u8[1334:1337, :] = np.clip(
                np.rint(bar_tint[None, None, :] * 0.45 + line_f * 0.55), 0.0, 255.0
            ).astype(np.uint8)

            for zy0, zy1, z3_bgr_roi, z3_a_roi in z3_slices:
                zr = canvas_u8[zy0:zy1, :].astype(np.float32)
                canvas_u8[zy0:zy1, :] = np.clip(
                    np.rint(zr * (1.0 - z3_a_roi) + z3_bgr_roi * z3_a_roi), 0.0, 255.0
                ).astype(np.uint8)

            proc.stdin.write(memoryview(canvas_u8))
    finally:
        proc.stdin.close()
        rc = proc.wait(timeout=240)
    if rc != 0 or not out_mp4.exists():
        raise RuntimeError(f"Wrapped A-Roll Studio 渲染失败 seg={idx} rc={rc}")

    face_box_size = int(round(min(540, max(360, 460 * base_scale))))
    face_box_x = max(0, (w - face_box_size) // 2)
    face_box_y = max(480, int(round(target_crown_y - 24)))
    aroll_portrait_rect = [face_box_x, face_box_y, face_box_size, face_box_size]

    src_crop_w = min(sw, int(round(w / base_scale)))
    src_crop_h = min(sh, int(round((h - target_crown_y + src_crown_y * base_scale) / base_scale)))
    src_crop_x = max(0, min(sw - src_crop_w, int(round(src_head_cx - src_crop_w * 0.5))))
    src_crop_y = max(0, min(sh - src_crop_h, 0))

    return {
        "main_rect": [0, 0, w, h],
        "src_crop": [src_crop_x, src_crop_y, src_crop_w, src_crop_h],
        "aroll_portrait_rect": aroll_portrait_rect,
        "degraded": False,
        "chassis": chassis,
        "tier": tier,
        "head_overlap_px": int(round(float(np.median(overlap_samples)))) if overlap_samples else 0,
        "evidence_wall_count": len(evidence_cards),
        "matte_cache_hit": bool(matte_meta.get("cache_hit", False)),
    }
