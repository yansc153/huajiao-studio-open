"""M06 词级悬浮贴件（overlay）极性校验、跨镜去重、微事件唯一性与章节牌深模块。"""
from __future__ import annotations

import math
import re
from typing import Any

from modules.m06_plan.beat_grouper import (
    _compute_word_tier_cues,
    _contains_meta_jargon,
    _derive_short_label,
    _extract_clean_micro_phrases,
    _find_matching_verified_facts,
    derive_chapter_slate_title,
)
from modules.m06_plan.mg_props import numbers_in, sanitize_text_value
from shared import redlines
from shared.copy_rules import (
    NEGATIVE_POLARITY_CUES,
    check_copy_phrase_issues,
    extract_spoken_number_tokens,
    is_negative_polarity_context,
    trim_semantic_phrase,
)
from shared.geometry import derive_plan_a_palette
from shared.qc_thresholds import MICRO_EVENT_DEMO_TEMPLATES
from shared.template_registry import extract_visible_text_fields

DEMO_MICRO_EVENT_TEMPLATES: frozenset[str] = frozenset(MICRO_EVENT_DEMO_TEMPLATES)

_CHAPTER_STEP_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("01", re.compile(r"(?:第一步|第1步|步骤一|首先先)")),
    ("02", re.compile(r"(?:第二步|第2步|步骤二)")),
    ("03", re.compile(r"(?:第三步|第3步|步骤三)")),
    ("04", re.compile(r"(?:第四步|第4步|步骤四)")),
    ("05", re.compile(r"(?:第五步|第5步|步骤五)")),
)

_MICRO_ACTION_LABELS: dict[str, str] = {
    "roi_zoom": "焦点推近",
    "highlight_line": "要点高亮",
    "cursor_move": "指针定位",
    "card_reveal": "要点展开",
}

_OVERLAY_WIDGET_CYCLE: tuple[str, ...] = (
    "check_note",
    "stat_pill",
    "hand_arrow",
    "spark_sticker",
    "speech_bubble",
)

_PAL = derive_plan_a_palette()
_ACCENT_CYCLE: tuple[str, ...] = (_PAL["coral"], _PAL["blue"], _PAL["gold"])


def plan_micro_events_for_segment(
    seg: dict[str, Any],
    spoken_text: str = "",
    llm_labels: list[str] | None = None,
) -> list[dict[str, Any]]:
    """为 >3.5s 的录屏/UI/演示镜规划微事件，并强制同镜 `label` 严格唯一（零自重复）。"""
    dur = max(0.0, float(seg.get("end", 0.0)) - float(seg.get("start", 0.0)))
    if dur <= 3.5:
        return []
    kind = str(seg.get("kind") or "")
    tid = str((seg.get("mg") or {}).get("template_id") or "") if kind == "mg" else ""
    if kind != "broll" and tid not in DEMO_MICRO_EVENT_TEMPLATES:
        return []

    n_events = max(2, int(math.ceil(dur / 2.2)))
    step = max(1.5, min(2.35, dur / float(n_events + 0.35)))
    ev_cycle = (
        ("card_reveal", "highlight_line", "highlight_line", "cursor_move")
        if tid == "ED_L14_PromptPaperCard"
        else ("roi_zoom", "highlight_line", "cursor_move", "card_reveal")
    )
    focus_rects = (
        [0.08, 0.16, 0.80, 0.22],
        [0.10, 0.40, 0.78, 0.20],
        [0.12, 0.62, 0.76, 0.18],
        [0.08, 0.28, 0.82, 0.24],
    )

    clean_llm_labels: list[str] = []
    seen_llm: set[str] = set()
    for raw_lb in (llm_labels or []):
        lb_s = sanitize_text_value(str(raw_lb or "")).strip().replace("$", "")
        if (
            2 <= len(lb_s) <= 12
            and lb_s not in seen_llm
            and not _contains_meta_jargon(lb_s)
            and not check_copy_phrase_issues(lb_s, spoken_text=spoken_text)
        ):
            seen_llm.add(lb_s)
            clean_llm_labels.append(lb_s)

    phrases = _extract_clean_micro_phrases(spoken_text, str(seg.get("intent") or ""))
    used_labels: set[str] = set()
    distinct_actions = ("焦点推近", "要点高亮", "指针定位", "要点展开", "细节核对", "收口确认")

    def _next_unique_label(ev_type: str, k: int) -> str:
        action = _MICRO_ACTION_LABELS.get(ev_type, "焦点定位")
        cands: list[str] = []
        if k < len(clean_llm_labels):
            cands.append(clean_llm_labels[k])
        for lb in clean_llm_labels:
            cands.append(lb)
        # 若 LLM 已给干净微事件标签，超出数量时直接用无残词动作标签补齐，绝不回退硬切口播残词
        if not clean_llm_labels and phrases:
            ph = phrases[k % len(phrases)]
            if len(f"{action}·{ph}") <= 12:
                cands.append(f"{action}·{ph}")
            for p_alt in phrases:
                for act in (action, *distinct_actions):
                    if len(f"{act}·{p_alt}") <= 12:
                        cands.append(f"{act}·{p_alt}")
        cands.extend([action, *distinct_actions])
        for c in cands:
            if c not in used_labels:
                used_labels.add(c)
                return c
        fb = f"{action}{k + 1}"
        used_labels.add(fb)
        return fb

    events: list[dict[str, Any]] = []
    t = round(min(1.2, max(0.45, step * 0.45)), 3)
    idx_ev = 0
    while t < dur - 0.35:
        ev_type = ev_cycle[idx_ev % len(ev_cycle)]
        events.append({
            "t_rel": round(t, 3),
            "type": ev_type,
            "rect": list(focus_rects[idx_ev % len(focus_rects)]),
            "label": _next_unique_label(ev_type, idx_ev),
        })
        t = round(t + step, 3)
        idx_ev += 1

    if events and (dur - events[-1]["t_rel"]) > 2.45:
        extra_t = round(min(dur - 0.55, events[-1]["t_rel"] + 2.0), 3)
        if extra_t > events[-1]["t_rel"] + 1.45:
            events.append({
                "t_rel": extra_t,
                "type": ev_cycle[idx_ev % len(ev_cycle)],
                "rect": list(focus_rects[idx_ev % len(focus_rects)]),
                "label": _next_unique_label(ev_cycle[idx_ev % len(ev_cycle)], idx_ev),
            })
    return events


def attach_chapter_slates(
    segments: list[dict[str, Any]],
    beat_texts: dict[int, str],
    refined_map: dict[int, dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    from modules.m07_mg.chapter_slate import CHAPTER_SLATE_DURATION_S, CHAPTER_SLATE_TRANSITIONS

    refined_map = refined_map or {}
    assigned_nums: set[str] = set()
    slate_count = 0
    for seg in segments:
        idx = int(seg["idx"])
        if idx == 0:
            continue
        txt = str(beat_texts.get(idx) or seg.get("intent") or "")
        for num_str, pat in _CHAPTER_STEP_PATTERNS:
            if num_str in assigned_nums or not pat.search(txt):
                continue
            assigned_nums.add(num_str)
            llm_ch = str((refined_map.get(idx) or {}).get("chapter_title") or "").strip().replace("$", "")
            if (
                4 <= len(llm_ch) <= 8
                and not _contains_meta_jargon(llm_ch)
                and not check_copy_phrase_issues(llm_ch, spoken_text=txt)
                and not redlines.scan(llm_ch, scope="spoken")
            ):
                short_title = llm_ch
            else:
                short_title = derive_chapter_slate_title(txt, num_str)
            seg["chapter_slate"] = {
                "number": num_str,
                "title": short_title,
                "duration_s": CHAPTER_SLATE_DURATION_S,
                "transition": CHAPTER_SLATE_TRANSITIONS[slate_count % len(CHAPTER_SLATE_TRANSITIONS)],
            }
            slate_count += 1
            break
    return segments


def _norm_key(s: str) -> str:
    return re.sub(r"[\s✓✗×/｜|：:·]+", "", str(s or "")).lower()


def _collect_neighbor_card_keys(segments: list[dict[str, Any]], seg_idx: int) -> set[str]:
    """收集邻近 ±1 拍 MG 卡片可见文案归一化集合，防止 overlay 与相邻卡跨镜复读。"""
    keys: set[str] = set()
    for s in segments:
        if abs(int(s.get("idx", -99)) - seg_idx) > 1 or s.get("kind") != "mg":
            continue
        mg = s.get("mg") or {}
        for _fk, txt in extract_visible_text_fields(str(mg.get("template_id") or ""), mg.get("props") or {}):
            nk = _norm_key(txt)
            if len(nk) >= 4:
                keys.add(nk)
    return keys


def _valid_overlay_phrase(raw: str, min_len: int, max_len: int, allowed_nums: set[str]) -> str:
    s = re.sub(r"\s+", " ", sanitize_text_value(str(raw or "")).replace("\n", " ").strip().replace("$", ""))
    if not s or len(s) < min_len or len(s) > max_len:
        return ""
    if _contains_meta_jargon(s) or redlines.scan(s, scope="spoken") or check_copy_phrase_issues(s):
        return ""
    if numbers_in(s) - allowed_nums:
        return ""
    return s


def _seg_overlay_labels(seg: dict[str, Any], txt: str) -> tuple[str, str]:
    raw_l = str(seg.get("sticker_label") or "").strip()
    if any(sep in raw_l for sep in ("/", "｜", "|")):
        parts = [p.strip() for p in re.split(r"[/｜|]+", raw_l) if p.strip() and not _contains_meta_jargon(p)]
        if len(parts) >= 2:
            return parts[0], parts[1]
        if parts:
            return parts[0], ""
    if raw_l and not _contains_meta_jargon(raw_l):
        return raw_l, ""
    return _derive_short_label(txt, "一线实测"), ""


def _pick_overlay_widget(rank: int, txt: str, kind: str, vfacts: list[dict[str, str]], broll_idx_cnt: int) -> str:
    if rank < len(_OVERLAY_WIDGET_CYCLE):
        return _OVERLAY_WIDGET_CYCLE[rank]
    if any(k in txt for k in ("第一步", "第二步", "核验", "瓶颈", "风险", "误区", "误差")):
        return "check_note"
    if vfacts:
        return "stat_pill"
    if kind == "broll":
        return "hand_arrow" if (broll_idx_cnt % 2 == 0) else "spark_sticker"
    return "speech_bubble" if (rank % 2 == 0) else "spark_sticker"


def _enforce_overlay_polarity(text: str, is_neg: bool) -> str:
    s = str(text or "").strip()
    if not s:
        return ""
    if is_neg:
        s = s.replace("✓", "✗")
        if not any(m in s for m in ("✗", "避坑", "误区", "别", "忌", "禁", "防", "崩", "差", "假")):
            s = f"✗{s}"
    return s


def _spark_sticker_candidates(label: str, label2: str, llm_ov_txt: str, llm_ov_sub: str, is_neg: bool) -> list[tuple[str, str]]:
    cands: list[tuple[str, str]] = []
    if llm_ov_txt and 4 <= len(llm_ov_txt) <= 12:
        cands.append((_enforce_overlay_polarity(llm_ov_txt, is_neg), llm_ov_sub if (llm_ov_sub and len(llm_ov_sub) <= 6) else ""))
    if llm_ov_sub and 4 <= len(llm_ov_sub) <= 8:
        cands.append((_enforce_overlay_polarity(llm_ov_sub, is_neg), ""))
    if label and label2 and 2 <= len(label) <= 5 and 2 <= len(label2) <= 5:
        cands.append((_enforce_overlay_polarity(f"{label}·{label2}", is_neg), ""))
    return cands


def _build_overlay_candidates(
    widget: str,
    label: str,
    label2: str,
    llm_ov_txt: str,
    llm_ov_sub: str,
    vfacts: list[dict[str, str]],
    allowed_nums: set[str],
    is_neg: bool,
    spoken_nums: set[str] | None = None,
) -> list[tuple[str, str]]:
    if widget == "spark_sticker":
        return _spark_sticker_candidates(label, label2, llm_ov_txt, llm_ov_sub, is_neg)
    mark = "✗" if is_neg else "✓"
    sub_default = "避坑提醒" if is_neg else "实测结论"
    cands: list[tuple[str, str]] = []
    if widget == "check_note":
        if llm_ov_txt and len(llm_ov_txt) >= 4:
            cands.append((_enforce_overlay_polarity(llm_ov_txt, is_neg), llm_ov_sub or sub_default))
        if label and label2:
            cands.append((f"{label}{mark} / {label2}{mark}", sub_default))
    elif widget == "stat_pill":
        anchored_vf = [f for f in vfacts if spoken_nums and f["num"] in spoken_nums]
        if anchored_vf and (sp_txt := _valid_overlay_phrase(f"{anchored_vf[0]['label'][:4]}{anchored_vf[0]['display']}", 4, 12, allowed_nums)):
            cands.append((_enforce_overlay_polarity(sp_txt, is_neg), "实测数据"))
        if llm_ov_txt and len(llm_ov_txt) >= 4:
            cands.append((_enforce_overlay_polarity(llm_ov_txt, is_neg), llm_ov_sub or sub_default))
        if label and label2:
            cands.append((_enforce_overlay_polarity(f"{label}·{label2}", is_neg), sub_default))
    elif widget == "hand_arrow":
        if llm_ov_txt and 4 <= len(llm_ov_txt) <= 12:
            cands.append((_enforce_overlay_polarity(llm_ov_txt, is_neg), llm_ov_sub))
        if label and label2:
            cands.append((_enforce_overlay_polarity(f"{label}·{label2}", is_neg), ""))
    else:
        if llm_ov_txt and len(llm_ov_txt) >= 4:
            cands.append((_enforce_overlay_polarity(llm_ov_txt, is_neg), llm_ov_sub or (label2 if label2 else sub_default)))
        if label and label2:
            cands.append((f"{label} {mark}", label2))
    return cands


def _build_overlays_plan(
    segments: list[dict[str, Any]],
    beat_texts: dict[int, str],
    words_list: list[dict[str, Any]],
    verified_facts: list[dict[str, str]],
    allowed_nums: set[str],
    ep_id: str,
    refined_map: dict[int, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """生成 8–12 条词级透明悬浮贴件：严格区分正反极性（反例用 ✗ 禁标 ✓）、全片唯一且与邻近卡跨镜去重。"""
    candidates = [s for s in segments if s["kind"] in ("aroll_full", "broll") and (s["end"] - s["start"]) >= 2.8]
    if not candidates:
        return {"schema": "overlays.planA.v1", "ep_id": ep_id, "items": []}

    target_count = max(8, min(12, len(candidates)))
    refined_map = refined_map or {}
    items: list[dict[str, Any]] = []
    used_texts: set[str] = set()
    aroll_side_flip, broll_idx_cnt = 0, 0
    broll_anchor_cycle = ("top_right", "bottom_right", "top_left", "mid_right")

    for rank, seg in enumerate(candidates[:target_count]):
        idx, kind = int(seg["idx"]), str(seg["kind"])
        st, en = float(seg["start"]), float(seg["end"])
        dur, txt = en - st, beat_texts.get(idx, "")
        ref = refined_map.get(idx) or {}
        label, label2 = _seg_overlay_labels(seg, txt)
        vfacts = _find_matching_verified_facts(txt, verified_facts, allowed_nums)
        is_neg = is_negative_polarity_context(txt) or is_negative_polarity_context(str(ref.get("overlay_text") or ""))
        widget = _pick_overlay_widget(rank, txt, kind, vfacts, broll_idx_cnt)

        if kind == "aroll_full":
            anchor = "right_shoulder" if (aroll_side_flip % 2 == 0) else "left_shoulder"
            aroll_side_flip += 1
        else:
            anchor = broll_anchor_cycle[broll_idx_cnt % len(broll_anchor_cycle)]
            broll_idx_cnt += 1

        llm_ov_txt = _valid_overlay_phrase(str(ref.get("overlay_text") or ""), 4, 12, allowed_nums)
        llm_ov_sub = _valid_overlay_phrase(str(ref.get("overlay_sub") or ""), 2, 8, allowed_nums)
        if is_neg and "✓" in llm_ov_txt:
            llm_ov_txt = llm_ov_txt.replace("✓", "✗")

        spoken_nums = extract_spoken_number_tokens(txt)
        cand_pairs = _build_overlay_candidates(widget, label, label2, llm_ov_txt, llm_ov_sub, vfacts, allowed_nums, is_neg, spoken_nums=spoken_nums)
        neighbor_keys = _collect_neighbor_card_keys(segments, idx)
        ov_text, ov_sub = "", ""
        for ct, cs in cand_pairs:
            ct_ok = _valid_overlay_phrase(ct, 4, 18, allowed_nums)
            if not ct_ok:
                continue
            nk = _norm_key(ct_ok)
            if nk in used_texts or nk in neighbor_keys:
                continue
            ov_text, ov_sub = ct_ok, (_valid_overlay_phrase(cs, 2, 10, allowed_nums) if cs else "")
            used_texts.add(nk)
            break

        if not ov_text:
            if not label2:
                continue
            fb_label = _enforce_overlay_polarity(f"{label}·{label2}", is_neg)
            if len(fb_label) < 4 or _norm_key(fb_label) in used_texts or _norm_key(fb_label) in neighbor_keys:
                continue
            ov_text, ov_sub = fb_label, ""
            used_texts.add(_norm_key(ov_text))

        cues = _compute_word_tier_cues(st, en, words_list, count=2)
        t_in = round(max(st + 0.32, min(en - 1.15, cues[0]["t"] + 0.12)), 3)
        t_out = round(min(en - 0.22, max(t_in + 1.10, t_in + min(2.6, dur * 0.62))), 3)
        items.append({
            "seg_idx": idx, "widget": widget, "t_in": t_in, "t_out": t_out, "anchor": anchor,
            "text": ov_text, "subtext": ov_sub, "accent": _PAL["coral"] if is_neg else _ACCENT_CYCLE[rank % len(_ACCENT_CYCLE)],
        })

    return {"schema": "overlays.planA.v1", "ep_id": ep_id, "items": items}
