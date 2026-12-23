"""M06 方案 A 通用视觉导演薄编排门面（<400L，每函数 CC < 35）。

职责编排（各深模块职责清晰、零循环依赖）：
- `beat_grouper.py`：语义句界合拍 + `jieba` 跨拍防劈词护栏 + 双锚定事实匹配
- `role_router.py`：B-roll 匹配、3D 模具选择、单模板不复用路由（仅当拍说数字才允许数字模板）、插画去重
- `pyramid_director.py`：两段式金字塔导演（Pass 1 EpisodePyramid + Pass 2 全字段映射 + 100% 完整性重试 + 确定性 Round 2）
- `props_builder.py`：消费 `shared/template_registry.py`，零占位词与全局数字串题
- `overlay_planner.py`：词级透明悬浮贴件极性校验、跨镜去重、唯一微事件与章节牌
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from modules.m06_plan import style_assets
from modules.m06_plan.beat_grouper import (
    BANNED_META_SCREEN_TERMS, _clean_lead_text, _clean_phrase_edges, _clean_text,
    _compute_word_tier_cues, _contains_meta_jargon, _derive_aroll_pair, _derive_short_label,
    _extract_clauses, _extract_verified_facts, _find_matching_verified_facts,
    _group_sentences_generic, _opt_bool, _strip_leading_fillers, _strip_unverified_numbers,
    _visual_cjk_units, derive_chapter_slate_title,
)
from modules.m06_plan.beats import correct_spoken_lexicon
from modules.m06_plan.candidates import compute_broll_window, flatten_inventory
from modules.m06_plan.critic import render_storyboard
from modules.m06_plan.mg_index import load_mg_catalog
from modules.m06_plan.mg_props import extract_facts_ref, numbers_in, validate_props_strict
from modules.m06_plan.output import build_edl, compute_stats, write_outputs
from modules.m06_plan.overlay_planner import (
    DEMO_MICRO_EVENT_TEMPLATES, _build_overlays_plan, attach_chapter_slates, plan_micro_events_for_segment,
)
from modules.m06_plan.props_builder import (
    _build_generic_mg_props, _merge_llm_copy_into_props, _prop_visible_text,
    _template_copy_schema_hint, adapt_ref_for_fallback_template, dedupe_card_scalars,
    pick_unused_editorial_fallback, sanitize_card_array_pairs, strip_legacy_copy_from_props,
)
from modules.m06_plan.pyramid_director import refine_editorial_copy_pyramid
from modules.m06_plan.role_router import (
    ALL_3D_MOLDS, DEFAULT_MAX_AUTO_ILLUSTRATIONS, TUTORIAL_BROLL_TARGET_RATIO, TUTORIAL_TRACKS,
    _assign_roles_generic, _batch_resolve_and_generate_illustrations, _detect_tutorial_mode,
    _draft_illustration_spec, _get_available_3d_molds, _select_3d_molds,
)
from modules.m07_mg.editorial_renderer import validate_editorial_props
from shared import contract, redlines
from shared.copy_rules import FILLER_STICKER_HEAD_RE, FOUR_CHAR_COUPLET_RE, check_copy_phrase_issues
from shared.llm import chat_json


def _safe_validate_editorial_props(tid: str, props: dict[str, Any]) -> None:
    try:
        validate_editorial_props(tid, props)
    except Exception as exc:  # noqa: BLE001
        if "缺少对应 JS 实现文件" in str(exc):
            return
        raise


def _scrub_redlines_recursive(obj: Any) -> Any:
    if isinstance(obj, str):
        s = obj
        for hit in redlines.scan(s, scope="spoken"):
            tok = str(hit.get("match") or "")
            if tok and tok in s:
                s = s.replace(tok, "")
        return s
    if isinstance(obj, list):
        return [_scrub_redlines_recursive(x) for x in obj]
    if isinstance(obj, dict):
        return {k: _scrub_redlines_recursive(v) for k, v in obj.items()}
    return obj


def _llm_refine_editorial_copy(
    beats: list[dict[str, Any]],
    fact_check_text: str,
    allowed_nums: set[str],
    *,
    strict: bool = True,
    batch_size: int = 14,
) -> dict[int, dict[str, Any]]:
    refined, _meta = refine_editorial_copy_pyramid(
        beats,
        fact_check_text,
        allowed_nums,
        strict=strict,
        batch_size=batch_size,
        chat_fn=chat_json,
    )
    return refined


def _choose_aroll_label(beat: dict[str, Any], ref: dict[str, Any], allowed_nums: set[str], used_pairs: set[str]) -> str:
    raw_llm_lbl = str(ref.get("sticker_label") or "").strip()
    spoken_txt = str(beat.get("text") or "")
    if any(sep in raw_llm_lbl for sep in ("/", "｜", "|")):
        parts = [p.strip() for p in re.split(r"[/｜|]+", raw_llm_lbl) if p.strip()]
        if len(parts) >= 2:
            p0, p1 = parts[0], parts[1]
            cand_pair = f"{p0}/{p1}"
            if (
                2 <= len(p0) <= 6
                and 2 <= len(p1) <= 6
                and (len(p0) + len(p1)) <= 10
                and not FOUR_CHAR_COUPLET_RE.match(cand_pair)
                and not FILLER_STICKER_HEAD_RE.match(p0)
                and not FILLER_STICKER_HEAD_RE.match(p1)
                and not _contains_meta_jargon(cand_pair)
                and not redlines.scan(cand_pair, scope="spoken")
                and not check_copy_phrase_issues(cand_pair, spoken_text=spoken_txt)
                and not (numbers_in(cand_pair) - allowed_nums)
                and cand_pair not in used_pairs
            ):
                used_pairs.add(cand_pair)
                return cand_pair
    return _derive_aroll_pair(spoken_txt, allowed_nums, used_pairs)


def _materialize_mg_segment(
    beat: dict[str, Any],
    ref: dict[str, Any],
    *,
    st: float,
    en: float,
    words_list: list[dict[str, Any]],
    verified_facts: list[dict[str, str]],
    allowed_nums: set[str],
    fact_check_text: str,
    mg_catalog: dict[str, Any],
    illus_id: str,
    illus2_id: str,
    used_templates: set[str],
    strip_for_llm: bool,
) -> tuple[str, dict[str, Any], list[dict[str, Any]]]:
    idx = int(beat["beat_idx"])
    tid = str(beat["template_id"])
    chassis = str(beat.get("chassis") or "paper")
    base_props = _build_generic_mg_props(
        beat, tid, chassis, verified_facts, allowed_nums, fact_check_text, illus_id, illus2_id
    )
    if ref:
        # 生产 LLM 模式下先从干净骨架合并，缺失必填字段再由规则骨架安全补齐结构字段
        if strip_for_llm:
            skeleton = strip_legacy_copy_from_props(tid, base_props)
            llm_merged = _merge_llm_copy_into_props(tid, skeleton, ref, allowed_nums)
            props = {**base_props, **llm_merged}
        else:
            props = _merge_llm_copy_into_props(tid, base_props, ref, allowed_nums)
    else:
        props = base_props

    props = _scrub_redlines_recursive(props)
    dedupe_card_scalars(props)
    sanitize_card_array_pairs(props, tid)
    blob = json.dumps(props, ensure_ascii=False)
    if "$" in blob:
        raise ValueError(f"Beat #{idx} ({tid}) props contains forbidden $")
    rl_hits = redlines.scan(blob, scope="spoken")
    if rl_hits:
        raise ValueError(f"Beat #{idx} ({tid}) hits redline: {rl_hits}")
    vis_text = _prop_visible_text(props, tid)
    bad_nums = numbers_in(vis_text) - allowed_nums
    if bad_nums:
        raise ValueError(f"Beat #{idx} ({tid}) has unverified numbers: {sorted(bad_nums)}")

    if tid.startswith("ED_"):
        _safe_validate_editorial_props(tid, props)
        early = tid.startswith("ED_3D_") or tid == "ED_L07_GiantStatSculpture" or bool(numbers_in(vis_text))
        return tid, props, _compute_word_tier_cues(st, en, words_list, count=3, early_settle=early)

    tpl = mg_catalog[tid]
    errs = validate_props_strict(props, tpl, allowed_nums)
    if errs:
        fb_tid = pick_unused_editorial_fallback(used_templates)
        tid = fb_tid
        props = _build_generic_mg_props(beat, tid, chassis, verified_facts, allowed_nums, fact_check_text, illus_id, "")
        if ref:
            bridged = adapt_ref_for_fallback_template(ref, fb_tid)
            props = _merge_llm_copy_into_props(tid, props, bridged, allowed_nums)
            dedupe_card_scalars(props)
        _safe_validate_editorial_props(tid, props)
        return tid, props, _compute_word_tier_cues(st, en, words_list, count=3, early_settle=True)

    return tid, props, _compute_word_tier_cues(st, en, words_list, count=2, early_settle=True)


def _build_segments_from_beats(
    beats: list[dict[str, Any]],
    refined_map: dict[int, dict[str, Any]],
    illus_assignments: dict[tuple[int, int], str],
    *,
    words_list: list[dict[str, Any]],
    verified_facts: list[dict[str, str]],
    allowed_nums: set[str],
    fact_check_text: str,
    mg_catalog: dict[str, Any],
    use_llm: bool,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    segments: list[dict[str, Any]] = []
    used_illus: set[str] = set()
    used_illus_keys: set[str] = set()
    used_aroll_pairs: set[str] = set()
    used_templates: set[str] = set()
    ed_3d_used: list[dict[str, Any]] = []

    def _claim_illus(raw_id: str) -> str:
        cid = str(raw_id or "").strip()
        if not cid:
            return ""
        ckey = style_assets.normalize_illustration_key(cid)
        if cid in used_illus or (ckey and ckey in used_illus_keys):
            return ""
        used_illus.add(cid)
        if ckey:
            used_illus_keys.add(ckey)
        return cid

    for b in beats:
        idx = int(b["beat_idx"])
        st, en = round(float(b["start"]), 3), round(float(b["end"]), 3)
        dur = round(en - st, 3)
        kind = str(b["kind"])
        ref = refined_map.get(idx) or {}
        intent = _clean_text(ref.get("intent") or f"{b['beat_type']}：{b['text'][:22]}", 32)
        if len(intent) < 4:
            intent = f"展示第{idx + 1}拍核心画面"
        seg: dict[str, Any] = {
            "idx": idx, "start": st, "end": en, "sentence_ids": list(b["sids"]),
            "kind": kind, "beat_type": str(b["beat_type"]), "intent": intent,
            "reason": "", "pip": bool(b["pip"]), "broll": None, "mg": None, "score": 0.0,
        }
        if kind == "aroll_full":
            chosen_lbl = _choose_aroll_label(b, ref, allowed_nums, used_aroll_pairs)
            seg["sticker_label"] = chosen_lbl
            seg["reason"] = f"真人全屏增强情绪与信任感（双行标签：{chosen_lbl}）"
        elif kind == "broll":
            g = b["broll_seg"]
            win = compute_broll_window(g, dur) or (float(g["start_s"]), float(g["end_s"]))
            seg["broll"] = {"source_id": g["source_id"], "seg_id": g["seg_id"], "src_in": round(float(win[0]), 3), "src_out": round(float(win[1]), 3)}
            seg["reason"] = f"声画对齐真 B-roll {g['source_id']}（语义匹配分 {b.get('broll_score', 7.0)}）"
        else:
            tid_raw = str(b["template_id"])
            illus_id = _claim_illus(illus_assignments.get((idx, 0), "")) if tid_raw.startswith("ED_L") else ""
            illus2_id = _claim_illus(illus_assignments.get((idx, 1), "")) if tid_raw == "ED_L12_DualPropAct" else ""
            tid, props, cues = _materialize_mg_segment(
                b, ref, st=st, en=en, words_list=words_list, verified_facts=verified_facts,
                allowed_nums=allowed_nums, fact_check_text=fact_check_text, mg_catalog=mg_catalog,
                illus_id=illus_id, illus2_id=illus2_id, used_templates=used_templates, strip_for_llm=use_llm,
            )
            used_templates.add(tid)
            if tid.startswith("ED_3D_"):
                ed_3d_used.append({"idx": idx, "template_id": tid, "start": st, "end": en})
            seg["mg"] = {"template_id": tid, "props": props, "cues": cues, "facts_ref": extract_facts_ref(props, fact_check_text)}
            seg["reason"] = f"两段式金字塔导演分配 {tid}（{b.get('chassis') or 'paper'}底色，词级三档卡点）"
        segments.append(seg)

    for i in range(len(segments) - 1):
        segments[i + 1]["start"] = segments[i]["end"]
    return segments, ed_3d_used


def run_editorial_plan(ep: Path, opts: dict[str, Any] | None = None) -> dict[str, Any]:
    """Run generic Plan-A Editorial planning for ANY episode and write edl.json + overlays.json + shot_table + storyboard."""
    ep = Path(ep)
    opts = opts or {}
    use_llm = _opt_bool(opts, "use_llm", True)
    allow_rule_copy_fallback = _opt_bool(opts, "allow_rule_copy_fallback", False)
    auto_gen_illus = _opt_bool(opts, "auto_generate_illustrations", True)
    raw_max_auto = opts.get("max_auto_illustrations", DEFAULT_MAX_AUTO_ILLUSTRATIONS)
    try:
        max_auto_illustrations = max(0, int(raw_max_auto))
    except (TypeError, ValueError) as exc:
        raise ValueError(f"非法的 opts.max_auto_illustrations={raw_max_auto!r}，必须是非负整数") from exc
    if max_auto_illustrations == 0:
        auto_gen_illus = False

    words_data = contract.read(ep, "words")
    corpus_parts = [p.read_text(encoding="utf-8") for key in ("script", "script_draft", "fact_check") if (p := contract.ep_path(ep, key)).exists()]
    words_data, lexicon_report = correct_spoken_lexicon(words_data, "\n".join(corpus_parts))
    if lexicon_report["applied"]:
        (contract.work_dir(ep, "m06") / "words_corrected.json").write_text(json.dumps(words_data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    inventory = contract.read(ep, "inventory")
    fc_path = contract.ep_path(ep, "fact_check")
    fact_check_text = fc_path.read_text(encoding="utf-8") if fc_path.exists() else ""
    duration_s = float(words_data["duration_s"])
    ep_id = str(words_data.get("ep_id") or ep.name)
    sentences = words_data.get("sentences") or []
    words_list = words_data.get("words") or []

    allowed_nums = numbers_in(fact_check_text)
    verified_facts = _extract_verified_facts(fact_check_text)
    all_segs = flatten_inventory(inventory)
    mg_catalog = load_mg_catalog()
    manifest = style_assets.load_manifest()

    tutorial_mode, broll_target_ratio, available_broll_s = _detect_tutorial_mode(ep, opts, all_segs, duration_s)
    beats = _group_sentences_generic(sentences, duration_s)
    beats = _assign_roles_generic(
        beats, all_segs, verified_facts, allowed_nums, duration_s,
        tutorial_mode=tutorial_mode, broll_target_ratio=broll_target_ratio,
    )

    pyramid_meta: dict[str, Any] = {}
    refined_map: dict[int, dict[str, Any]] = {}
    if use_llm:
        refined_map, pyramid_meta = refine_editorial_copy_pyramid(
            beats, fact_check_text, allowed_nums, strict=(not allow_rule_copy_fallback), chat_fn=chat_json,
        )

    llm_refined_ratio = round(len(refined_map) / max(1, len(beats)), 4)
    copy_source = "llm" if (use_llm and llm_refined_ratio >= 1.0) else "rule_fallback"

    illus_assignments, manifest, auto_generated_illus = _batch_resolve_and_generate_illustrations(
        beats, manifest, use_llm=use_llm, auto_generate=auto_gen_illus,
        max_auto_illustrations=max_auto_illustrations, chat_fn=chat_json,
    )

    segments, ed_3d_used = _build_segments_from_beats(
        beats, refined_map, illus_assignments, words_list=words_list, verified_facts=verified_facts,
        allowed_nums=allowed_nums, fact_check_text=fact_check_text, mg_catalog=mg_catalog, use_llm=use_llm,
    )

    sent_by_id = {str(s["sid"]): str(s["text"]) for s in sentences}
    beat_texts = {int(s["idx"]): "".join(sent_by_id.get(sid, "") for sid in s["sentence_ids"]) for s in segments}

    for s in segments:
        s_idx = int(s["idx"])
        llm_ml = (refined_map.get(s_idx) or {}).get("micro_labels")
        evs = plan_micro_events_for_segment(s, beat_texts.get(s_idx, ""), llm_labels=llm_ml if isinstance(llm_ml, list) else None)
        if evs:
            s["micro_events"] = evs
    attach_chapter_slates(segments, beat_texts, refined_map=refined_map)

    critic_name = "planA_pyramid_director" if (use_llm and copy_source == "llm") else "planA_rule_director"
    edl = build_edl(ep_id=ep_id, duration_s=duration_s, segments=segments, rounds=1, critic_model=critic_name)
    # 无条件重算 stats 保证往返相等，再附加元信息
    edl["stats"] = compute_stats(segments, duration_s)
    actual_broll_s = round(sum(max(0.0, float(s["end"]) - float(s["start"])) for s in segments if s.get("kind") == "broll"), 3)
    target_broll_s = round(duration_s * broll_target_ratio, 3)
    broll_gap_s = round(max(0.0, target_broll_s - actual_broll_s), 3)
    broll_gap_note = (
        f"真录屏目标占比 {int(round(broll_target_ratio * 100))}%（需 {target_broll_s:.1f}s），"
        f"实际分配 {actual_broll_s:.1f}s（可用真素材 {available_broll_s:.1f}s），"
        f"缺口 {broll_gap_s:.1f}s；未硬编假 B-roll，缺口段诚实由 MG/真人全屏补位"
        if broll_gap_s > 0.0
        else f"真录屏占比达标（实际 {actual_broll_s:.1f}s >= 目标 {target_broll_s:.1f}s，缺口 0.0s）"
    )
    edl["stats"].update({
        "tutorial_mode": tutorial_mode,
        "broll_target_ratio": round(broll_target_ratio, 4),
        "available_broll_s": available_broll_s,
        "broll_gap_s": broll_gap_s,
        "broll_gap_note": broll_gap_note,
        "copy_source": copy_source,
        "llm_refined_ratio": llm_refined_ratio,
        "round2_rewritten": int(pyramid_meta.get("round2_rewritten", 0)),
    })
    if use_llm and copy_source != "llm":
        edl["stats"]["degraded_reason"] = f"allow_rule_copy_fallback=True (llm_refined_ratio={llm_refined_ratio})"

    edl_path, tbl_path = write_outputs(ep, edl, beat_texts)

    overlays_plan = _build_overlays_plan(segments, beat_texts, words_list, verified_facts, allowed_nums, ep_id, refined_map=refined_map)
    overlays_path = ep / "plan" / "overlays.json"
    overlays_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_ov = overlays_path.with_suffix(".json.tmp")
    tmp_ov.write_text(json.dumps(overlays_plan, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp_ov.replace(overlays_path)

    if _opt_bool(opts, "render_storyboard", True):
        src_path_by_id = {src["source_id"]: src["path"] for src in inventory.get("sources", [])}
        render_storyboard(ep, segments, beat_texts, src_path_by_id)

    return {
        "edl": str(edl_path), "overlays": str(overlays_path), "overlay_count": len(overlays_plan["items"]),
        "shot_table": str(tbl_path), "segments": len(edl["segments"]), "ed_3d_used": ed_3d_used,
        "auto_generated_illustrations": auto_generated_illus, "max_auto_illustrations": max_auto_illustrations,
        "m06_generic": True, "critic_note": "planA_pyramid_director 未运行 VLM 视觉自审，score=0.0",
        "stats": edl["stats"], "critic": edl["critic"], "lexicon": lexicon_report,
    }


__all__ = [
    "ALL_3D_MOLDS", "BANNED_META_SCREEN_TERMS", "DEFAULT_MAX_AUTO_ILLUSTRATIONS", "DEMO_MICRO_EVENT_TEMPLATES",
    "TUTORIAL_BROLL_TARGET_RATIO", "TUTORIAL_TRACKS", "_assign_roles_generic", "_batch_resolve_and_generate_illustrations",
    "_build_generic_mg_props", "_build_overlays_plan", "_clean_lead_text", "_clean_phrase_edges", "_clean_text",
    "_compute_word_tier_cues", "_contains_meta_jargon", "_derive_aroll_pair", "_derive_short_label",
    "_detect_tutorial_mode", "_draft_illustration_spec", "_extract_clauses", "_extract_verified_facts",
    "_find_matching_verified_facts", "_get_available_3d_molds", "_group_sentences_generic", "_llm_refine_editorial_copy",
    "_merge_llm_copy_into_props", "_prop_visible_text", "_select_3d_molds", "_strip_leading_fillers",
    "_strip_unverified_numbers", "_template_copy_schema_hint", "_visual_cjk_units", "attach_chapter_slates",
    "chat_json", "derive_chapter_slate_title", "plan_micro_events_for_segment", "run_editorial_plan", "style_assets",
]
