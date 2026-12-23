"""M09 布局、排片、圆窗、入点与资产去重质检子模块。"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from shared.contract import ContractError, ep_path, read
from shared.media import dhash, frame_at, hamming
from shared.style_assets import normalize_illustration_key
from shared.template_registry import extract_visible_text_fields

from .constants import (
    AROLL_MAX_CONSECUTIVE_SEGS,
    AROLL_MAX_CONTINUOUS_S,
    AROLL_MAX_SINGLE_S,
    BROLL_DEDUP_MIN_HAMMING,
    DEFAULT_CANVAS_3X4,
    DEFAULT_PIP_RECT_3X4,
    ENTRY_EARLY_JUMP_MAX_S,
    FULLSCREEN_AROLL_RATIO_RANGE,
    ILLUSTRATION_MAX_USES_PER_ASSET,
    MG_MAX_DURATION_RATIO,
    MG_MAX_USES_PER_TEMPLATE,
    MICRO_EVENT_DEMO_TEMPLATES,
    MICRO_EVENT_MAX_GAP_S,
    MICRO_EVENT_MIN_SEG_DUR_S,
    PIP_FACE_MIN_PASS_RATIO,
    STEP_KEYWORD_EARLY_MAX_S,
    max_fullscreen_aroll_cuts_for_duration,
)


def _prop_values_text(obj: Any, tid: str = "") -> str:
    """只提取 props 里的真实可见值文本（忽略技术键名）。"""
    if tid and isinstance(obj, dict):
        return " ".join(v for _k, v in extract_visible_text_fields(tid, obj))
    if isinstance(obj, dict):
        skip_keys = {"motions", "chassis", "illustration", "illustration2", "focus_index", "resultIndex", "hero", "decimals", "highlight"}
        return " ".join(_prop_values_text(v) for k, v in obj.items() if k not in skip_keys)
    if isinstance(obj, list):
        return " ".join(_prop_values_text(v) for v in obj)
    if isinstance(obj, bool) or obj is None:
        return ""
    return str(obj)


def check_broll_dedup_dhash(video_path: Path, edl: dict[str, Any], render_map: dict[str, Any] | None = None) -> dict[str, Any]:
    rmap_by_idx = {int(s["idx"]): s for s in render_map.get("segments", [])} if render_map else {}
    broll_segs = [s for s in edl.get("segments", []) if s.get("kind") == "broll"]
    hashes: list[tuple[int, str]] = []
    for seg in broll_segs:
        idx = int(seg["idx"])
        img = frame_at(video_path, (float(seg["start"]) + float(seg["end"])) / 2.0)
        if img is None:
            continue
        rmap_seg = rmap_by_idx.get(idx)
        h, w = img.shape[:2]
        if rmap_seg and len(rmap_seg.get("main_rect", [])) == 4:
            x, y, rw, rh = [int(round(v)) for v in rmap_seg["main_rect"]]
            x1, y1, x2, y2 = max(0, x), max(0, y), min(w, x + rw), min(h, y + rh)
            if x2 > x1 + 8 and y2 > y1 + 8:
                img = img[y1:y2, x1:x2]
        else:
            img = img[int(h * 0.1) : int(h * 0.9), int(w * 0.1) : int(w * 0.9)]
        hashes.append((idx, dhash(img)))

    collisions: list[dict[str, Any]] = []
    min_dist: int | None = None
    for i, (idx_i, h_i) in enumerate(hashes):
        for idx_j, h_j in hashes[i + 1 :]:
            dist = hamming(h_i, h_j)
            min_dist = dist if min_dist is None else min(min_dist, dist)
            if dist < BROLL_DEDUP_MIN_HAMMING:
                collisions.append({"seg_a": idx_i, "seg_b": idx_j, "hamming": dist})

    source_ids = [str((seg.get("broll") or {}).get("source_id") or "") for seg in broll_segs if (seg.get("broll") or {}).get("source_id")]
    dup_sources = sorted({sid for sid in source_ids if source_ids.count(sid) > 1})
    if dup_sources:
        collisions.append({"duplicate_source_ids": dup_sources})
    return {
        "id": "broll_dedup_dhash",
        "name": "B-roll 全片去重 (dHash + source_id)",
        "pass": len(collisions) == 0 and not dup_sources,
        "value": {"collisions": len(collisions), "min_hamming": min_dist, "duplicate_source_ids": dup_sources},
        "threshold": f"全片 hamming >= {BROLL_DEDUP_MIN_HAMMING} 且 source_id 不重复",
        "note": f"checked={len(hashes)}; collisions={collisions[:5]}; duplicate_source_ids={dup_sources}",
    }


def _detect_face_in_crop(crop: np.ndarray) -> bool:
    if crop is None or crop.size == 0:
        return False
    gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
    ch, cw = gray.shape[:2]
    if min(ch, cw) < 240:
        scale = 240.0 / float(max(min(ch, cw), 1))
        gray = cv2.resize(gray, (int(cw * scale), int(ch * scale)), interpolation=cv2.INTER_CUBIC)
    gray = cv2.equalizeHist(gray)
    cascade_dir = Path(cv2.data.haarcascades)
    for xml in ("haarcascade_frontalface_default.xml", "haarcascade_frontalface_alt2.xml"):
        p = cascade_dir / xml
        if not p.exists():
            continue
        faces = cv2.CascadeClassifier(str(p)).detectMultiScale(gray, scaleFactor=1.1, minNeighbors=3, minSize=(40, 40))
        if len(faces) > 0:
            return True
    return False


def check_pip_face(video_path: Path, video_info: dict[str, Any], edl: dict[str, Any], render_map: dict[str, Any] | None = None) -> dict[str, Any]:
    pip_segs = [s for s in edl.get("segments", []) if s.get("pip")]
    if not pip_segs:
        return {"id": "pip_face_present", "name": "圆窗有脸检测", "pass": True, "value": "no_pip_segments", "threshold": f"face_ratio >= {PIP_FACE_MIN_PASS_RATIO:.0%}", "note": "EDL 无 pip=true 段，跳过"}
    rmap_by_idx = {int(s["idx"]): s for s in render_map.get("segments", [])} if render_map else {}
    sx = int(video_info.get("width", DEFAULT_CANVAS_3X4[0])) / float(DEFAULT_CANVAS_3X4[0])
    sy = int(video_info.get("height", DEFAULT_CANVAS_3X4[1])) / float(DEFAULT_CANVAS_3X4[1])
    sampled = pip_segs[:: max(1, len(pip_segs) // 8)][:8]
    detected, checked = 0, 0
    for seg in sampled:
        idx = int(seg["idx"])
        img = frame_at(video_path, (float(seg["start"]) + float(seg["end"])) / 2.0)
        if img is None:
            continue
        checked += 1
        if idx in rmap_by_idx:
            pip_rect = rmap_by_idx[idx].get("pip_rect")
            if not pip_rect:
                continue
            rx, ry, rw, rh = [int(round(v)) for v in pip_rect]
        else:
            rx, ry = int(round(DEFAULT_PIP_RECT_3X4[0] * sx)), int(round(DEFAULT_PIP_RECT_3X4[1] * sy))
            rw, rh = int(round(DEFAULT_PIP_RECT_3X4[2] * sx)), int(round(DEFAULT_PIP_RECT_3X4[3] * sy))
        x1, y1, x2, y2 = max(0, rx), max(0, ry), min(img.shape[1], rx + rw), min(img.shape[0], ry + rh)
        if x2 > x1 + 10 and y2 > y1 + 10 and _detect_face_in_crop(img[y1:y2, x1:x2]):
            detected += 1
    ratio = (detected / float(checked)) if checked > 0 else 0.0
    return {
        "id": "pip_face_present",
        "name": "圆窗有脸检测",
        "pass": bool(checked > 0 and ratio >= PIP_FACE_MIN_PASS_RATIO),
        "value": {"detected": detected, "checked": checked, "ratio": round(ratio, 3)},
        "threshold": f"face_ratio >= {PIP_FACE_MIN_PASS_RATIO:.0%}",
        "note": "默认圆窗坐标源自 shared/geometry.py:SAFE_ZONE_3X4",
    }


def check_aroll_fullscreen(edl: dict[str, Any]) -> dict[str, Any]:
    total_dur = max(0.001, float(edl.get("duration_s", 0.0)))
    ordered = sorted(edl.get("segments", []), key=lambda s: float(s["start"]))
    aroll_segs = [s for s in ordered if s.get("kind") == "aroll_full"]
    count = len(aroll_segs)
    ratio = sum(max(0.0, float(s["end"]) - float(s["start"])) for s in aroll_segs) / total_dur
    max_cuts = max_fullscreen_aroll_cuts_for_duration(total_dur)
    lo, hi = FULLSCREEN_AROLL_RATIO_RANGE

    max_single_s, max_continuous_s, max_consec_segs = 0.0, 0.0, 0
    cur_run, cur_segs, prev_end = 0.0, 0, None
    for s in ordered:
        if s.get("kind") == "aroll_full":
            st, en = float(s["start"]), float(s["end"])
            d = max(0.0, en - st)
            max_single_s = max(max_single_s, d)
            if prev_end is not None and (st - prev_end) <= 0.05:
                cur_run += d
                cur_segs += 1
            else:
                cur_run, cur_segs = d, 1
            max_continuous_s = max(max_continuous_s, cur_run)
            max_consec_segs = max(max_consec_segs, cur_segs)
            prev_end = en
        else:
            cur_run, cur_segs, prev_end = 0.0, 0, None

    ok = (
        count <= max_cuts
        and lo <= ratio <= hi
        and max_single_s <= AROLL_MAX_SINGLE_S + 1e-3
        and max_continuous_s <= AROLL_MAX_CONTINUOUS_S + 1e-3
        and max_consec_segs <= AROLL_MAX_CONSECUTIVE_SEGS
    )
    return {
        "id": "aroll_fullscreen",
        "name": "真人全屏次数、占比与连续时长",
        "pass": bool(ok),
        "value": {"count": count, "ratio": round(ratio, 4), "max_single_s": round(max_single_s, 3), "max_continuous_s": round(max_continuous_s, 3), "max_consecutive_segs": max_consec_segs},
        "threshold": f"count <= {max_cuts}, ratio in [{lo:.1%}, {hi:.0%}], single <= {AROLL_MAX_SINGLE_S:.1f}s, continuous <= {AROLL_MAX_CONTINUOUS_S:.1f}s, consecutive_segs <= {AROLL_MAX_CONSECUTIVE_SEGS}",
        "note": "阈值源自 shared/qc_thresholds.py",
    }


def check_mg_ratio(edl: dict[str, Any], limit: float | None = None) -> dict[str, Any]:
    effective_limit = float(limit) if limit is not None else MG_MAX_DURATION_RATIO
    total_dur = max(0.001, float(edl.get("duration_s", 0.0)))
    mg_dur = sum(max(0.0, float(s["end"]) - float(s["start"])) for s in edl.get("segments", []) if s.get("kind") == "mg")
    ratio = mg_dur / total_dur
    return {
        "id": "mg_ratio",
        "name": f"MG 时长占比 (<= {effective_limit:.0%})",
        "pass": bool(ratio <= effective_limit + 1e-6),
        "value": round(ratio, 4),
        "threshold": f"<= {effective_limit:.0%}",
        "note": f"mg_dur={mg_dur:.2f}s/{total_dur:.2f}s; limit_source={'explicit' if limit is not None else 'default'}",
    }


def check_mg_template_unique(edl: dict[str, Any]) -> dict[str, Any]:
    counts: dict[str, int] = {}
    for s in edl.get("segments", []):
        if s.get("kind") == "mg" and s.get("mg"):
            tid = str(s["mg"].get("template_id") or "").strip()
            if tid:
                counts[tid] = counts.get(tid, 0) + 1
    dups = {k: v for k, v in counts.items() if v > MG_MAX_USES_PER_TEMPLATE}
    return {
        "id": "mg_template_unique",
        "name": "MG 单模板全片不复用",
        "pass": len(dups) == 0,
        "value": {"unique_templates": len(counts), "duplicates": dups},
        "threshold": f"每个 MG 模板全片 <= {MG_MAX_USES_PER_TEMPLATE} 次",
        "note": f"total_mg_segs={sum(counts.values())}; duplicates={dups}",
    }


def check_mg_number_settled(ep: Path, video_path: Path, edl: dict[str, Any]) -> dict[str, Any]:
    mg_by_idx: dict[int, dict[str, Any]] = {}
    if ep_path(ep, "mg_manifest").exists():
        try:
            mg_by_idx = {int(item["edl_idx"]): item for item in read(ep, "mg_manifest").get("items", [])}
        except (ContractError, OSError, ValueError, KeyError):
            pass
    checked, unsettled = 0, []
    for s in edl.get("segments", []):
        if s.get("kind") != "mg" or not s.get("mg"):
            continue
        mg = s["mg"]
        tid = str(mg.get("template_id") or "")
        if tid == "ED_L01_DepthHero":
            continue
        if not re.search(r"\d", _prop_values_text(mg.get("props"), tid) + " " + str(mg.get("facts_ref") or "")):
            continue
        idx, t0, t1 = int(s["idx"]), float(s["start"]), float(s["end"])
        settle_s = float(mg_by_idx.get(idx, {}).get("settle_s", 0.0))
        if settle_s <= 0.0:
            cues = mg.get("cues") or []
            settle_s = max((max(0.0, float(c.get("t") or 0.0) - t0) for c in cues), default=min(1.5, max(0.5, (t1 - t0) * 0.4)))
        t_chk = min(t1 - 0.35, t0 + settle_s + 0.35)
        if t_chk <= t0:
            continue
        f1, f2 = frame_at(video_path, t_chk), frame_at(video_path, min(t1 - 0.05, t_chk + 0.3))
        if f1 is None or f2 is None:
            continue
        checked += 1
        h, w = f1.shape[:2]
        r1 = cv2.cvtColor(f1[int(h * 0.12) : int(h * 0.56), int(w * 0.05) : int(w * 0.95)], cv2.COLOR_BGR2GRAY).astype(np.float32)
        r2 = cv2.cvtColor(f2[int(h * 0.12) : int(h * 0.56), int(w * 0.05) : int(w * 0.95)], cv2.COLOR_BGR2GRAY).astype(np.float32)
        mad = float(np.mean(np.abs(r1 - r2)))
        if mad > 4.5:
            unsettled.append({"idx": idx, "t": round(t_chk, 2), "mad": round(mad, 2)})
    return {
        "id": "mg_number_settled",
        "name": "数字类 MG 口播落点已定格",
        "pass": len(unsettled) == 0,
        "value": {"checked": checked, "unsettled_count": len(unsettled)},
        "threshold": "落点后 MAD <= 4.5（已定格）",
        "note": f"unsettled={unsettled[:6]}",
    }


def check_transition_plan_zero_dissolve(ep: Path) -> dict[str, Any]:
    tp_path = Path(ep) / "work" / "m08" / "transition_plan.json"
    if not tp_path.exists():
        return {"id": "transition_plan_zero_dissolve", "name": "转场规划零半透明叠化", "pass": True, "skipped": True, "value": "skipped", "threshold": "alpha_dissolve_count == 0", "note": "work/m08/transition_plan.json 不存在，跳过检查"}
    try:
        data = json.loads(tp_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return {"id": "transition_plan_zero_dissolve", "name": "转场规划零半透明叠化", "pass": False, "value": "corrupt_json", "threshold": "alpha_dissolve_count == 0", "note": f"JSON 解析失败: {exc}"}

    declared: int | None = None
    if isinstance(data, dict):
        raw_decl = data.get("alpha_dissolve_count")
        declared = int(raw_decl) if isinstance(raw_decl, (int, float)) and not isinstance(raw_decl, bool) else None
        items = data.get("transitions") if isinstance(data.get("transitions"), list) else []
    elif isinstance(data, list):
        items = data
    else:
        return {"id": "transition_plan_zero_dissolve", "name": "转场规划零半透明叠化", "pass": False, "value": "invalid_root", "threshold": "alpha_dissolve_count == 0", "note": "transition_plan.json 根节点必须为 dict 或 list"}

    bad_entries = [
        int(it.get("boundary_idx", i))
        for i, it in enumerate(items)
        if isinstance(it, dict) and (bool(it.get("uses_alpha_dissolve")) or "dissolve" in str(it.get("engine") or "").lower() or "crossfade" in str(it.get("engine") or "").lower())
    ]
    anim_ms = sorted(float(it.get("duration_ms") or 0.0) for it in items if isinstance(it, dict) and float(it.get("duration_ms") or 0.0) > 0)
    median_ms = round(anim_ms[len(anim_ms) // 2], 1) if anim_ms else 0.0
    mc_path = Path(__file__).resolve().parents[2] / "shared" / "motion_contract.json"
    ms_target = 200.0
    if mc_path.is_file():
        try:
            ms_target = float(json.loads(mc_path.read_text(encoding="utf-8")).get("transition_median_ms_max", 200.0))
        except (OSError, ValueError, json.JSONDecodeError):
            pass
    return {
        "id": "transition_plan_zero_dissolve",
        "name": "转场规划零半透明叠化",
        "pass": bool(len(bad_entries) == 0 and (declared is None or declared == 0)),
        "value": {"alpha_dissolve_count": len(bad_entries), "declared": declared, "transitions_count": len(items), "median_ms": median_ms, "speed_target_ok": median_ms <= ms_target},
        "threshold": f"alpha_dissolve_count == 0 (建议中位时长 <= {ms_target:.0f}ms)",
        "note": f"bad_boundaries={bad_entries[:8]}; median_ms={median_ms}",
    }


def check_overlays_valid(ep: Path, edl: dict[str, Any] | None = None) -> dict[str, Any]:
    ov_path = Path(ep) / "plan" / "overlays.json"
    if not ov_path.exists():
        return {"id": "overlays_valid", "name": "透明叠加层合法性与安全区避让", "pass": True, "skipped": True, "value": "skipped", "threshold": "格式合法、无重复文案、零安全区越界", "note": "plan/overlays.json 不存在，跳过检查"}

    from modules.m08_compose.aroll_studio import classify_aroll_style
    from modules.m08_compose.overlays import load_overlays_plan, render_overlay_widget_rgba, validate_overlay_safezone

    try:
        items = load_overlays_plan(ep)
    except ValueError as exc:
        return {"id": "overlays_valid", "name": "透明叠加层合法性与安全区避让", "pass": False, "value": "invalid", "threshold": "格式合法、无重复文案、零安全区越界", "note": str(exc)}

    seg_by_idx, aroll_rank, total_arolls = {}, {}, 0
    if edl:
        segs = edl.get("segments") or []
        seg_by_idx = {int(s["idx"]): s for s in segs}
        arolls = [s for s in segs if s.get("kind") == "aroll_full"]
        total_arolls = len(arolls)
        aroll_rank = {int(s["idx"]): r for r, s in enumerate(arolls)}

    zone_errors: list[dict[str, Any]] = []
    for it in items:
        s_idx = int(it["seg_idx"])
        seg = seg_by_idx.get(s_idx)
        if seg is None or str(seg.get("kind") or "") not in ("aroll_full", "broll"):
            continue
        kind = str(seg.get("kind") or "")
        tier = classify_aroll_style(seg, aroll_rank.get(s_idx, 0), max(1, total_arolls))[0] if kind == "aroll_full" else ""
        _rgba, rect = render_overlay_widget_rgba(it, seg_kind=kind, aroll_tier=tier)
        errs = validate_overlay_safezone(rect, kind, aroll_tier=tier)
        if errs:
            zone_errors.append({"seg_idx": s_idx, "widget": it.get("widget"), "errs": errs})
    return {
        "id": "overlays_valid",
        "name": "透明叠加层合法性与安全区避让",
        "pass": len(zone_errors) == 0,
        "value": {"items": len(items), "zone_errors": len(zone_errors)},
        "threshold": "格式合法、无重复文案、零安全区越界",
        "note": f"zone_errors={zone_errors[:6]}",
    }


def check_entry_no_early_jump(ep: Path, edl: dict[str, Any], render_map: dict[str, Any] | None = None) -> dict[str, Any]:
    """B-roll / MG 入点零抢跑校验：入点不得早于口播首词 >0.15s，步骤关键词须在段首 0.60s 内开口。"""
    ep = Path(ep)
    if not ep_path(ep, "words").exists():
        return {"id": "entry_no_early_jump", "name": "B-roll / MG 入点零抢跑校验", "pass": True, "skipped": True, "value": "skipped", "threshold": f"edl_start - spoken_start >= -{ENTRY_EARLY_JUMP_MAX_S:.2f}s", "note": "cut/words.json 不存在，跳过入点抢跑检查"}

    wdata = read(ep, "words")
    sents_by_id = {str(s["sid"]): s for s in (wdata.get("sentences") or [])}
    words_list = wdata.get("words") or []
    rmap_by_idx = {int(s["idx"]): s for s in render_map.get("segments", [])} if render_map else {}
    trans_start_by_idx: dict[int, float] = {}
    tp_path = ep / "work" / "m08" / "transition_plan.json"
    if tp_path.exists():
        try:
            tp_data = json.loads(tp_path.read_text(encoding="utf-8"))
            items = tp_data.get("transitions") if isinstance(tp_data, dict) else tp_data
            fps = float(edl.get("fps") or 30.0)
            for it in items or []:
                if isinstance(it, dict) and "cur_idx" in it and "f_start" in it:
                    trans_start_by_idx[int(it["cur_idx"])] = float(it["f_start"]) / fps
        except (OSError, ValueError, json.JSONDecodeError):
            pass

    def _first_spoken_time(sids: list[str]) -> float | None:
        for sid in sids:
            s = sents_by_id.get(str(sid))
            if not s:
                continue
            st = float(s.get("start", 0.0))
            wr = s.get("word_range")
            if isinstance(wr, list) and len(wr) == 2 and words_list and 0 <= int(wr[0]) < len(words_list):
                return min(st, float(words_list[int(wr[0])].get("start", st)))
            return st
        return None

    def _find_phrase_word_start(phrase: str, t_lo: float, t_hi: float) -> float | None:
        seg_ws = [w for w in words_list if t_lo - 0.10 <= float(w.get("start", -1.0)) <= t_hi + 0.10]
        joined, char_times = "", []
        for w in seg_ws:
            wst = float(w.get("start", t_lo))
            for ch in str(w.get("w") or ""):
                joined += ch
                char_times.append(wst)
        pos = joined.find(phrase)
        return char_times[pos] if 0 <= pos < len(char_times) else None

    violations, checked, worst_lead_s = [], 0, 0.0
    for seg in edl.get("segments", []):
        kind, idx = str(seg.get("kind") or ""), int(seg.get("idx", 0))
        if kind not in ("broll", "mg") or idx == 0:
            continue
        spoken_start = _first_spoken_time([str(x) for x in (seg.get("sentence_ids") or [])])
        if spoken_start is None:
            continue
        checked += 1
        edl_start, edl_end = float(seg.get("start", 0.0)), float(seg.get("end", 0.0))
        delta_edl = round(edl_start - spoken_start, 3)
        worst_lead_s = min(worst_lead_s, delta_edl)
        if delta_edl < -ENTRY_EARLY_JUMP_MAX_S:
            violations.append({"idx": idx, "kind": kind, "reason": "edl_early_jump", "edl_start": round(edl_start, 3), "spoken_start": round(spoken_start, 3), "delta_s": delta_edl})
        vis_t = trans_start_by_idx.get(idx)
        if vis_t is None and idx in rmap_by_idx and rmap_by_idx[idx].get("visual_start_s") is not None:
            vis_t = float(rmap_by_idx[idx]["visual_start_s"])
        if vis_t is not None:
            delta_vis = round(vis_t - spoken_start, 3)
            worst_lead_s = min(worst_lead_s, delta_vis)
            if delta_vis < -ENTRY_EARLY_JUMP_MAX_S:
                violations.append({"idx": idx, "kind": kind, "reason": "visual_early_jump", "visual_start": round(vis_t, 3), "spoken_start": round(spoken_start, 3), "delta_s": delta_vis})
        if kind == "mg" and isinstance(seg.get("mg"), dict):
            props_blob = _prop_values_text(seg["mg"].get("props"), str(seg["mg"].get("template_id") or ""))
            for step_kw in ("第一步", "第二步", "第三步", "第四步", "第五步"):
                if step_kw in props_blob:
                    kw_t = _find_phrase_word_start(step_kw, edl_start, edl_end)
                    if kw_t is not None and (kw_t - edl_start) > STEP_KEYWORD_EARLY_MAX_S:
                        violations.append({"idx": idx, "kind": kind, "reason": "step_keyword_early_jump", "keyword": step_kw, "edl_start": round(edl_start, 3), "keyword_spoken_at": round(kw_t, 3), "early_by_s": round(kw_t - edl_start, 3)})

    return {
        "id": "entry_no_early_jump",
        "name": "B-roll / MG 入点零抢跑校验",
        "pass": len(violations) == 0,
        "value": {"checked": checked, "violation_count": len(violations), "worst_lead_s": round(worst_lead_s, 3)},
        "threshold": f"edl_start/visual_start - spoken_start >= -{ENTRY_EARLY_JUMP_MAX_S:.2f}s 且步骤卡触发词 <= +{STEP_KEYWORD_EARLY_MAX_S:.2f}s",
        "note": f"violations={violations[:8]}",
    }


def check_illustration_asset_unique(edl: dict[str, Any]) -> dict[str, Any]:
    illus_keys = ("illustration", "illustration2", "illus", "illus2", "illustration_left", "illustration_right")
    usage: dict[str, dict[str, Any]] = {}
    total_refs = 0
    for seg in edl.get("segments") or []:
        if seg.get("kind") != "mg":
            continue
        props = (seg.get("mg") or {}).get("props")
        if not isinstance(props, dict):
            continue
        idx = int(seg.get("idx", -1))
        for field in illus_keys:
            raw_val = str(props.get(field) or "").strip()
            if not raw_val:
                continue
            total_refs += 1
            asset_key = normalize_illustration_key(raw_val)
            if not asset_key:
                continue
            entry = usage.setdefault(asset_key, {"asset": raw_val, "key": asset_key, "segments": [], "raw_values": []})
            entry["segments"].append(idx)
            if raw_val not in entry["raw_values"]:
                entry["raw_values"].append(raw_val)
    conflicts = [{"asset": i["asset"], "key": i["key"], "count": len(i["segments"]), "segments": i["segments"], "raw_values": i["raw_values"]} for i in usage.values() if len(i["segments"]) > ILLUSTRATION_MAX_USES_PER_ASSET]
    return {
        "id": "illustration_asset_unique",
        "name": "插画资产单期零复用硬闸",
        "pass": len(conflicts) == 0,
        "value": {"total_refs": total_refs, "unique_assets": len(usage), "max_reuse": max((len(i["segments"]) for i in usage.values()), default=0), "conflict_count": len(conflicts)},
        "threshold": f"max_uses_per_illustration <= {ILLUSTRATION_MAX_USES_PER_ASSET}",
        "note": f"conflicts={conflicts[:8]}",
    }


def check_demo_micro_events(edl: dict[str, Any]) -> dict[str, Any]:
    checked, violations, worst_gap_s = 0, [], 0.0
    for seg in edl.get("segments") or []:
        dur = max(0.0, float(seg.get("end", 0.0)) - float(seg.get("start", 0.0)))
        if dur <= MICRO_EVENT_MIN_SEG_DUR_S:
            continue
        kind = str(seg.get("kind") or "")
        tid = str((seg.get("mg") or {}).get("template_id") or "") if kind == "mg" else ""
        if not (kind == "broll" or tid in MICRO_EVENT_DEMO_TEMPLATES):
            continue
        checked += 1
        idx = int(seg.get("idx", -1))
        raw_evs = seg.get("micro_events")
        if not isinstance(raw_evs, list) or not raw_evs:
            worst_gap_s = max(worst_gap_s, dur)
            violations.append({"idx": idx, "kind": kind, "template_id": tid, "dur_s": round(dur, 3), "reason": "missing_micro_events", "max_gap_s": round(dur, 3)})
            continue
        ts = sorted(float(ev.get("t_rel", 0.0)) for ev in raw_evs if isinstance(ev, dict) and "t_rel" in ev)
        if not ts:
            worst_gap_s = max(worst_gap_s, dur)
            violations.append({"idx": idx, "dur_s": round(dur, 3), "reason": "empty_timestamps", "max_gap_s": round(dur, 3)})
            continue
        seg_max_gap = max([ts[0], *(ts[i + 1] - ts[i] for i in range(len(ts) - 1)), max(0.0, dur - ts[-1])])
        worst_gap_s = max(worst_gap_s, seg_max_gap)
        if seg_max_gap > MICRO_EVENT_MAX_GAP_S + 0.05:
            violations.append({"idx": idx, "kind": kind, "template_id": tid, "dur_s": round(dur, 3), "event_count": len(ts), "max_gap_s": round(seg_max_gap, 3), "reason": "stagnant_gap_exceeds_limit"})
    return {
        "id": "demo_micro_events",
        "name": "演示长镜微事件间隔硬闸",
        "pass": len(violations) == 0,
        "value": {"checked": checked, "violation_count": len(violations), "worst_gap_s": round(worst_gap_s, 3)},
        "threshold": f"seg_dur > {MICRO_EVENT_MIN_SEG_DUR_S:.1f}s -> max_stagnant_gap <= {MICRO_EVENT_MAX_GAP_S:.1f}s",
        "note": f"violations={violations[:8]}",
    }
