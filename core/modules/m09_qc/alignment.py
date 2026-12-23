"""原子步 9.2：EDL 对齐检查。

逐段在中间时刻抽成片帧，与 EDL 指定的素材帧比对：
- 有 render_map.json 时：按 main_rect 和 src_crop 裁剪后调用 shared.media.similarity；
- 没有 render_map.json 时：将素材帧按等比缩放居中，在多个尺度上做归一化模板匹配（TM_CCOEFF_NORMED）；
- 相关系数 >= 0.55 算对上，整体对齐率 < 90% 判 FAIL。
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import cv2
import numpy as np

from shared.contract import ep_path, read
from shared.media import frame_at, probe, similarity

from .constants import EDL_ALIGNMENT_CORR_THRESHOLD


def _crop_rect(img: np.ndarray, rect: list[int | float]) -> np.ndarray | None:
    """按 [x, y, w, h] 安全裁剪图像。"""
    if img is None or len(rect) != 4:
        return None
    h, w = img.shape[:2]
    x, y, rw, rh = [int(round(v)) for v in rect]
    x1 = max(0, min(w - 1, x))
    y1 = max(0, min(h - 1, y))
    x2 = max(x1 + 1, min(w, x + max(1, rw)))
    y2 = max(y1 + 1, min(h, y + max(1, rh)))
    crop = img[y1:y2, x1:x2]
    return crop if crop.size > 0 else None


def _center_crop_aspect(img: np.ndarray, target_aspect: float) -> np.ndarray:
    """将源图居中裁剪到目标宽高比（用于全屏裁剪场景匹配）。"""
    h, w = img.shape[:2]
    cur_aspect = w / float(max(h, 1))
    if abs(cur_aspect - target_aspect) < 0.02:
        return img
    if cur_aspect > target_aspect:
        new_w = max(2, int(round(h * target_aspect)))
        x0 = (w - new_w) // 2
        return img[:, x0:x0 + new_w]
    new_h = max(2, int(round(w / target_aspect)))
    y0 = (h - new_h) // 2
    return img[y0:y0 + new_h, :]


def _multiscale_template_similarity(final_frame: np.ndarray, src_frame: np.ndarray) -> float:
    """无 render_map.json 时的多尺度等比模板匹配相关系数。

    将成片缩放到固定工作画布（宽 270px），将素材帧等比缩放到多个候选尺度，
    使用 cv2.TM_CCOEFF_NORMED 做模板匹配，并同时比对居中裁剪后的全幅相似度，
    取最高相关系数。
    """
    fh, fw = final_frame.shape[:2]
    sh, sw = src_frame.shape[:2]
    if fh < 16 or fw < 16 or sh < 16 or sw < 16:
        return -1.0

    work_w = 270
    work_h = max(16, int(round(work_w * fh / float(fw))))
    final_gray = cv2.resize(
        cv2.cvtColor(final_frame, cv2.COLOR_BGR2GRAY),
        (work_w, work_h),
        interpolation=cv2.INTER_AREA,
    )
    src_gray = cv2.cvtColor(src_frame, cv2.COLOR_BGR2GRAY)

    best_score = -1.0

    # 1. 多尺度等比缩放模板匹配（覆盖 letterbox / 卡片居中 / 缩放留白等布局）
    for scale in (1.0, 0.94, 0.85, 0.75, 0.65, 0.55):
        box_w = max(16, int(round(work_w * scale)))
        box_h = max(16, int(round(work_h * scale)))
        ratio = min(box_w / float(sw), box_h / float(sh))
        tw = max(16, int(round(sw * ratio)))
        th = max(16, int(round(sh * ratio)))
        if tw > work_w or th > work_h:
            continue
        tmpl = cv2.resize(src_gray, (tw, th), interpolation=cv2.INTER_AREA)
        if tmpl.std() < 1e-3:
            continue
        res = cv2.matchTemplate(final_gray, tmpl, cv2.TM_CCOEFF_NORMED)
        _, max_val, _, _ = cv2.minMaxLoc(res)
        if np.isfinite(max_val) and float(max_val) > best_score:
            best_score = float(max_val)

    # 2. 居中裁剪到成片宽高比后的整帧相似度（覆盖 16:9 素材全屏 center-crop 到 3:4）
    cropped_src = _center_crop_aspect(src_frame, fw / float(fh))
    cc_score = similarity(final_frame, cropped_src)
    if np.isfinite(cc_score) and cc_score > best_score:
        best_score = cc_score

    return best_score


def _resolve_source(
    ep: Path,
    seg: dict[str, Any],
    inv_by_id: dict[str, dict[str, Any]],
    mg_by_idx: dict[int, dict[str, Any]],
    dur_cache: dict[str, float],
) -> tuple[Path | None, float]:
    """根据 EDL 段信息解析源文件路径和源抽帧时刻。"""
    kind = seg.get("kind")
    idx = int(seg["idx"])
    start = float(seg["start"])
    end = float(seg["end"])
    dt = max(0.0, (end - start) / 2.0)

    def _safe_dur(p: Path, known: float | None = None) -> float:
        if known is not None and known > 0:
            return float(known)
        key = str(p)
        if key not in dur_cache:
            try:
                dur_cache[key] = float(probe(p).get("duration", 0.0))
            except Exception:
                dur_cache[key] = 0.0
        return dur_cache[key]

    if kind == "broll":
        broll = seg.get("broll") or {}
        src_info = inv_by_id.get(str(broll.get("source_id", "")))
        if not src_info:
            return None, 0.0
        p = ep / src_info["path"]
        if not p.exists():
            return None, 0.0
        src_in = float(broll.get("src_in", 0.0))
        src_dur = _safe_dur(p, src_info.get("duration_s"))
        t_src = src_in + dt
        if src_dur > 0.1:
            t_src = min(t_src, max(0.0, src_dur - 0.05))
        return p, max(0.0, t_src)

    if kind == "mg":
        mg_info = mg_by_idx.get(idx)
        if not mg_info:
            return None, 0.0
        p = ep / mg_info["path"]
        if not p.exists():
            return None, 0.0
        mg_dur = _safe_dur(p, mg_info.get("duration_s"))
        t_src = dt
        if mg_dur > 0.1:
            t_src = min(t_src, max(0.0, mg_dur - 0.05))
        return p, max(0.0, t_src)

    if kind == "aroll_full":
        p = ep_path(ep, "cut_video")
        if not p.exists():
            return None, 0.0
        cut_dur = _safe_dur(p)
        t_src = (start + end) / 2.0
        if cut_dur > 0.1:
            t_src = min(t_src, max(0.0, cut_dur - 0.05))
        return p, max(0.0, t_src)

    return None, 0.0


def _mask_rect_intersection(
    img: np.ndarray,
    main_rect: list[int | float],
    overlay_rect: list[int | float] | None,
) -> None:
    """将叠加层（左下圆窗 / 字幕条）与 main_rect 的交集区域置零，避免遮挡拉低相似度。"""
    if overlay_rect is None or len(overlay_rect) != 4:
        return
    mx, my, mw, mh = [int(round(v)) for v in main_rect]
    ox, oy, ow, oh = [int(round(v)) for v in overlay_rect]
    h, w = img.shape[:2]
    rx1 = max(0, ox - mx)
    ry1 = max(0, oy - my)
    rx2 = min(w, ox + ow - mx)
    ry2 = min(h, oy + oh - my)
    if rx2 > rx1 and ry2 > ry1:
        img[ry1:ry2, rx1:rx2] = 0


def _render_map_similarity(
    final_frame: np.ndarray,
    src_frame: np.ndarray,
    rmap_seg: dict[str, Any],
    subtitle_band: list[int | float] | None = None,
) -> float:
    """按 render_map 裁出主画面区并遮掉圆窗与字幕带后计算相似度。"""
    fc = _crop_rect(final_frame, rmap_seg["main_rect"])
    sc = _crop_rect(src_frame, rmap_seg["src_crop"])
    if fc is None or sc is None:
        return -1.0
    fc_m = fc.copy()
    sc_m = cv2.resize(sc, (fc_m.shape[1], fc_m.shape[0]), interpolation=cv2.INTER_AREA)
    pip_rect = rmap_seg.get("pip_rect")
    _mask_rect_intersection(fc_m, rmap_seg["main_rect"], pip_rect)
    _mask_rect_intersection(sc_m, rmap_seg["main_rect"], pip_rect)
    _mask_rect_intersection(fc_m, rmap_seg["main_rect"], subtitle_band)
    _mask_rect_intersection(sc_m, rmap_seg["main_rect"], subtitle_band)
    return similarity(fc_m, sc_m)


def _aroll_person_roi_similarity(
    final_frame: np.ndarray,
    src_frame: np.ndarray,
    t_src: float,
    face_samples: list[dict[str, Any]] | None = None,
) -> float:
    """Wrapped A-Roll Studio 专用人像 ROI 对齐校验：裁取源帧人脸+胸肩主躯干与成片前景做多尺度归一化相关。

    只用于 aroll_full 替换背景后整框分 < 0.55 的复核；若画面内容或口型时间戳不符，仍稳定低分拦截。
    """
    fh, fw = final_frame.shape[:2]
    sh, sw = src_frame.shape[:2]
    if fh < 64 or fw < 64 or sh < 64 or sw < 64:
        return -1.0

    # 从 face_track 取 t_src 附近的人脸中心与脸高，仅裁人脸+上胸核心前景（彻底避开房间背景墙）
    cx, cy, face_h = sw * 0.50, sh * 0.42, sh * 0.34
    if face_samples:
        best_s = min(face_samples, key=lambda s: abs(float(s.get("t", 0.0)) - t_src))
        if float(best_s.get("face_h", 0.0)) > 20.0:
            cx = float(best_s.get("cx", cx))
            cy = float(best_s.get("cy", cy))
            face_h = float(best_s.get("face_h", face_h))

    # 紧凑人脸核心 ROI（纯脸+眼口下颌内部，0% 房间背景墙、0% 底部字幕带遮挡）
    rx1 = max(0, int(round(cx - face_h * 0.44)))
    rx2 = min(sw, int(round(cx + face_h * 0.44)))
    ry1 = max(0, int(round(cy - face_h * 0.44)))
    ry2 = min(sh, int(round(cy + face_h * 0.48)))
    if rx2 - rx1 < 20 or ry2 - ry1 < 20:
        return -1.0

    src_roi = src_frame[ry1:ry2, rx1:rx2]
    src_roi_gray = cv2.cvtColor(src_roi, cv2.COLOR_BGR2GRAY)
    if float(src_roi_gray.std()) < 3.0:
        return -1.0

    # 成片搜索区：聚焦人物主体头肩区域 (y=30%..86%, x=12%..88%)，按工作宽度 360px 加速并降噪
    work_w = 360
    work_scale = work_w / float(fw)
    fy1, fy2 = int(round(fh * 0.30)), int(round(fh * 0.86))
    fx1, fx2 = int(round(fw * 0.12)), int(round(fw * 0.88))
    search_bgr = final_frame[fy1:fy2, fx1:fx2]
    sw_work = max(32, int(round(search_bgr.shape[1] * work_scale)))
    sh_work = max(32, int(round(search_bgr.shape[0] * work_scale)))
    search_gray = cv2.resize(
        cv2.cvtColor(search_bgr, cv2.COLOR_BGR2GRAY),
        (sw_work, sh_work),
        interpolation=cv2.INTER_AREA,
    )

    best_score = -1.0
    for s_factor in (0.90, 0.98, 1.06, 1.14, 1.22):
        tw = max(16, int(round(src_roi_gray.shape[1] * s_factor * work_scale)))
        th = max(16, int(round(src_roi_gray.shape[0] * s_factor * work_scale)))
        if tw >= sw_work or th >= sh_work:
            continue
        tmpl = cv2.resize(src_roi_gray, (tw, th), interpolation=cv2.INTER_AREA)
        if float(tmpl.std()) < 1e-3:
            continue
        res = cv2.matchTemplate(search_gray, tmpl, cv2.TM_CCOEFF_NORMED)
        _, max_val, _, _ = cv2.minMaxLoc(res)
        if np.isfinite(max_val) and float(max_val) > best_score:
            best_score = float(max_val)
    return best_score


def run_edl_alignment(
    ep: Path,
    final_video: Path,
    edl: dict[str, Any],
    render_map: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """执行 EDL 逐段中点帧对齐检查。

    返回:
        (edl_alignment_dict, details_list)
        其中 edl_alignment_dict 符合 qc.v8 schema: {matched, total, mismatched_idx}
    """
    inv_by_id: dict[str, dict[str, Any]] = {}
    if ep_path(ep, "inventory").exists():
        inv = read(ep, "inventory")
        inv_by_id = {str(s["source_id"]): s for s in inv.get("sources", [])}

    mg_by_idx: dict[int, dict[str, Any]] = {}
    if ep_path(ep, "mg_manifest").exists():
        mgm = read(ep, "mg_manifest")
        mg_by_idx = {int(item["edl_idx"]): item for item in mgm.get("items", [])}

    face_samples: list[dict[str, Any]] | None = None
    if ep_path(ep, "face_track").exists():
        try:
            ft = read(ep, "face_track")
            raw_s = ft.get("samples") or []
            valid_s = [s for s in raw_s if float(s.get("conf", 1.0)) >= 0.3 and float(s.get("face_h", 0.0)) > 20.0]
            face_samples = valid_s or raw_s
        except Exception:
            face_samples = None

    rmap_by_idx: dict[int, dict[str, Any]] = {}
    subtitle_band: list[int | float] | None = None
    if render_map:
        rmap_by_idx = {int(seg["idx"]): seg for seg in render_map.get("segments", [])}
        sb = render_map.get("subtitle_band")
        if isinstance(sb, list) and len(sb) == 4:
            subtitle_band = sb

    segments = edl.get("segments", [])
    dur_cache: dict[str, float] = {}
    matched = 0
    mismatched_idx: list[int] = []
    details: list[dict[str, Any]] = []

    for seg in segments:
        idx = int(seg["idx"])
        start = float(seg["start"])
        end = float(seg["end"])
        seg_dur = max(0.0, end - start)
        rmap_seg = rmap_by_idx.get(idx)

        # 读取 render_map 中每段实际输出起点 / J-cut 偏移，消除 0.18s 偏移盲区
        jcut_offset_s = 0.0
        if rmap_seg is not None:
            if rmap_seg.get("visual_start_s") is not None:
                v_start = float(rmap_seg["visual_start_s"])
                jcut_offset_s = max(0.0, v_start - start)
            elif rmap_seg.get("jcut_offset_s") is not None:
                jcut_offset_s = max(0.0, float(rmap_seg["jcut_offset_s"]))
                v_start = start + jcut_offset_s
            else:
                v_start = start
        else:
            v_start = start
        t_mid = v_start + seg_dur / 2.0

        src_path, t_src = _resolve_source(ep, seg, inv_by_id, mg_by_idx, dur_cache)
        if jcut_offset_s > 0.0 and seg.get("kind") in ("broll", "aroll_full"):
            t_src = t_src + jcut_offset_s
            if src_path is not None:
                s_key = str(src_path)
                s_dur = dur_cache.get(s_key, 0.0)
                if s_dur > 0.1:
                    t_src = min(t_src, max(0.0, s_dur - 0.05))
        final_frame = frame_at(final_video, t_mid)
        src_frame = frame_at(src_path, t_src) if src_path is not None else None

        # 短素材在 M08 中会循环播放，而在合成测试中可能用尾帧定格；两种合法时刻均检查取高分
        alt_frames: list[np.ndarray] = []
        if src_frame is not None:
            alt_frames.append(src_frame)
        if src_path is not None and seg.get("kind") == "broll":
            broll = seg.get("broll") or {}
            src_info = inv_by_id.get(str(broll.get("source_id", ""))) or {}
            src_in = float(broll.get("src_in", 0.0))
            src_dur = float(src_info.get("duration_s") or dur_cache.get(str(src_path), 0.0))
            dt = max(0.0, (end - start) / 2.0)
            if src_dur > 0.2 and (src_in + dt) >= (src_dur - 0.05):
                clip_span = max(0.1, src_dur - src_in)
                t_loop = src_in + (dt % clip_span)
                if abs(t_loop - t_src) > 0.08:
                    lf = frame_at(src_path, min(t_loop, max(0.0, src_dur - 0.05)))
                    if lf is not None:
                        alt_frames.append(lf)

        score = -1.0
        mode = "missing_frame"
        if final_frame is not None and alt_frames:
            rmap_seg = rmap_by_idx.get(idx)
            if rmap_seg is not None:
                mode = "render_map"
                score = max(
                    _render_map_similarity(final_frame, sf, rmap_seg, subtitle_band=subtitle_band)
                    for sf in alt_frames
                )
            else:
                mode = "template_match"
                score = max(_multiscale_template_similarity(final_frame, sf) for sf in alt_frames)

            # Wrapped A-Roll Studio 替换了背景墙：仅对 aroll_full 且整框分 < 0.55 时，按前景人像 ROI 复核口型与人物一致性
            if seg.get("kind") == "aroll_full" and (not np.isfinite(score) or score < EDL_ALIGNMENT_CORR_THRESHOLD):
                roi_score = max(
                    _aroll_person_roi_similarity(final_frame, sf, t_src, face_samples=face_samples)
                    for sf in alt_frames
                )
                if np.isfinite(roi_score) and roi_score > score:
                    score = roi_score
                    mode = f"{mode}+aroll_roi"

        is_match = bool(np.isfinite(score) and score >= EDL_ALIGNMENT_CORR_THRESHOLD)
        if is_match:
            matched += 1
        else:
            mismatched_idx.append(idx)

        details.append({
            "idx": idx,
            "kind": seg.get("kind"),
            "t_mid": round(t_mid, 3),
            "t_src": round(t_src, 3),
            "jcut_offset_s": round(jcut_offset_s, 4),
            "mode": mode,
            "score": round(float(score), 4) if np.isfinite(score) else -1.0,
            "matched": is_match,
        })

    alignment = {
        "matched": matched,
        "total": len(segments),
        "mismatched_idx": mismatched_idx,
    }
    return alignment, details
