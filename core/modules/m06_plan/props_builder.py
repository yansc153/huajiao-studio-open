"""M06 模板 props 构建、骨架剥离与注册表驱动全字段合并深模块。

特性：
1. 100% 消费 `shared/template_registry.py`（统一 Schema Hint、全字段合并与可见文本抽取）。
2. 彻底清除历史硬编码占位词（`环节1流转`/`结果输出`/`轻资产高复用`/`u_defaults`/`p_defaults`）。
3. 严禁全局 `verified_facts` 串题注入：数字模板只允许消费当拍 `beat["verified_facts"]`。
4. 数字卡展示规范化（确保 `T14e`/`ED_L07`/`T14b` 展示字符串内保留具体数字）。
"""
from __future__ import annotations

import math
import re
from typing import Any

from modules.m06_plan.beat_grouper import (
    _RE_EN_ENTITY,
    _clean_phrase_edges,
    _clean_text,
    _contains_meta_jargon,
    _derive_short_label,
    _extract_clauses,
    _strip_unverified_numbers,
    _visual_cjk_units,
)
from modules.m06_plan.mg_props import numbers_in, sanitize_text_value
from shared import redlines
from shared.copy_rules import check_copy_phrase_issues, find_hardcoded_fake_hits, trim_semantic_phrase
from shared.template_registry import (
    COMMON_META_FIELDS,
    build_llm_schema_hint,
    extract_visible_text_fields,
    get_template_spec,
    merge_llm_copy_fields,
)

# 永久禁止混入任何屏幕卡片的死模板占位词
FORBIDDEN_TEMPLATE_PLACEHOLDERS: tuple[str, ...] = (
    "环节1流转",
    "环节2流转",
    "环节3流转",
    "环节一自动推进",
    "环节二自动推进",
    "环节三自动推进",
    "结果输出",
    "轻资产高复用",
    "输入采集",
    "自动处理",
)


def _strip_redline_words(text: str) -> str:
    s = str(text or "")
    for hit in redlines.scan(s, scope="spoken"):
        tok = str(hit.get("match") or "")
        if tok and tok in s:
            s = s.replace(tok, "")
    return re.sub(r"\s{2,}", " ", s).strip()


def _safe_clauses(beat: dict[str, Any], allowed_nums: set[str]) -> tuple[list[str], str, str, str]:
    txt = str(beat.get("text") or "")
    raw_clauses = _extract_clauses(txt, allowed_nums)
    clauses = [_strip_redline_words(c) or "核心要点" for c in raw_clauses]
    lead = _clean_text(clauses[0], 10)
    sec = _clean_text(clauses[1] if len(clauses) > 1 else clauses[0], 12)
    short_title = _clean_text(_derive_short_label(txt, lead[:6]), 8)
    return clauses, lead, sec, short_title


def _beat_local_facts(beat: dict[str, Any], allowed_nums: set[str]) -> list[dict[str, str]]:
    """仅返回当拍自身口播命中台账的事实，严禁拼入全片 `verified_facts` 导致跨拍数字串题。"""
    return [f for f in (beat.get("verified_facts") or []) if f.get("num") in allowed_nums]


def _build_3d_flipbox_props(
    chassis: str, clauses: list[str], lead: str, sec: str, short_title: str,
) -> dict[str, Any]:
    raw_src = clauses[:3] if len(clauses) >= 3 else (clauses[:2] if len(clauses) >= 2 else [lead, sec])
    cards = []
    for i, raw_c in enumerate(raw_src):
        ct = _clean_text(raw_c, 6)
        cand_sub = _clean_text(clauses[i + 1] if (i + 1) < len(clauses) else "", 10)
        if not cand_sub or cand_sub == ct or ct in cand_sub or cand_sub in ct:
            cand_sub = ""
        cards.append({"title": ct, "sub": cand_sub})
    if len(cards) < 2:
        cards.append({"title": _clean_text(short_title or "核心动作", 6), "sub": ""})
    return {
        "chassis": chassis, "tag": "3D MECHANISM BOX", "title": _clean_text(f"{short_title}拆解", 10),
        "subtitle": _clean_text(sec, 14), "cards": cards[:3],
        "stamp": _clean_text(short_title, 5), "caption": _clean_text(lead, 18),
    }


def _build_3d_props(
    tid: str,
    beat: dict[str, Any],
    chassis: str,
    local_facts: list[dict[str, str]],
    clauses: list[str],
    lead: str,
    sec: str,
    short_title: str,
    fact_check_text: str,
    allowed_nums: set[str],
) -> dict[str, Any]:
    txt = str(beat.get("text") or "")
    vf0 = local_facts[0] if local_facts else None

    if tid == "ED_3D_DominoBars":
        tones = ("blue", "gold", "coral")
        bars = [
            {"label": _clean_text(f["label"], 6), "display": _clean_text(f["display"], 8), "tone": tones[i % 3], "hero": (i == 1)}
            for i, f in enumerate(local_facts[:3])
        ]
        if not bars:
            bars = [
                {"label": _clean_text(clauses[0], 6), "display": short_title[:5], "tone": "blue"},
                {"label": _clean_text(clauses[1] if len(clauses) > 1 else sec, 6), "display": _clean_text(sec, 6), "tone": "gold", "hero": True},
            ]
        return {"chassis": chassis, "tag": "3D METRIC STAGE", "title": _clean_text(f"{short_title}核心数据", 10), "subtitle": _clean_text(sec, 14), "bars": bars, "stamp": "实测数据"}

    if tid == "ED_3D_Terminal":
        repo_m = re.search(r"github\.com/([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)", fact_check_text)
        repo_slug = repo_m.group(1) if repo_m else ((_RE_EN_ENTITY.findall(txt) or ["open-source-kit"])[0])
        fc_bullets = [
            _clean_text(_strip_unverified_numbers(re.sub(r"[`*_]", "", ln).strip(" -*•"), allowed_nums), 24)
            for ln in fact_check_text.splitlines()
            if ln.strip().startswith(("-", "*")) and any(k in ln.lower() for k in ("webui", "windows", "mac", "python", "支持", "开源", "接入"))
        ]
        out_lines = [f"Cloning {repo_slug.split('/')[-1]}...", *(fc_bullets[:2] or [lead, sec])]
        return {
            "chassis": chassis,
            "tag": "3D TERMINAL STAGE",
            "title": _clean_text(repo_slug.split("/")[-1], 18),
            "subtitle": _clean_text(sec or "本地运行拆解", 14),
            "window_title": f"zsh · {repo_slug.split('/')[-1][:18]}",
            "command": f"git clone {repo_slug}"[:42],
            "output_lines": out_lines[:4],
            "caption": _clean_text(sec, 20),
        }

    if tid == "ED_3D_FlipBox":
        return _build_3d_flipbox_props(chassis, clauses, lead, sec, short_title)

    if tid == "ED_3D_PhoneStage":
        return {"chassis": chassis, "tag": "3D PHONE STAGE", "title": _clean_text(f"{short_title}演示", 10), "subtitle": _clean_text(sec, 14), "screen_title": _clean_text(lead, 10), "highlights": [_clean_text(c, 10) for c in clauses[:3]], "stamp": "实操演示", "caption": _clean_text(sec, 18)}

    if tid == "ED_3D_ChipCore":
        return {"chassis": chassis, "tag": "3D CHIP CORE", "title": _clean_text(f"{short_title}架构", 10), "subtitle": _clean_text(sec, 14), "core_label": _clean_text(vf0["display"] if vf0 else short_title, 8), "nodes": [_clean_text(c, 8) for c in (clauses[:4] or [short_title, sec])], "stamp": "架构拆解", "caption": _clean_text(lead, 18)}

    if tid == "ED_3D_ToggleDeck":
        toggles = [{"label": _clean_text(c, 8), "state": (i % 2 == 0)} for i, c in enumerate(clauses[:3])]
        if len(toggles) < 2:
            toggles.append({"label": _clean_text(sec or short_title, 8), "state": False})
        return {"chassis": chassis, "tag": "3D TOGGLE DECK", "title": _clean_text(f"{short_title}参数", 10), "subtitle": _clean_text(sec, 14), "toggles": toggles[:3], "stamp": "参数切换", "caption": _clean_text(lead, 18)}

    if tid == "ED_3D_PipelineTrack":
        p_clauses = list(clauses[:3])
        while len(p_clauses) < 3:
            p_clauses.append(p_clauses[-1] if p_clauses else short_title)
        steps = [{"title": _clean_text(c, 7), "sub": _clean_text(clauses[min(i + 1, len(clauses) - 1)], 10)} for i, c in enumerate(p_clauses[:3])]
        return {"chassis": chassis, "tag": "3D PIPELINE TRACK", "title": _clean_text(f"{short_title}步骤", 10), "subtitle": _clean_text(sec, 14), "steps": steps, "stamp": "步骤拆解", "caption": _clean_text(lead, 18)}

    if tid == "ED_3D_VaultCoins":
        metrics = [{"label": _clean_text(f["label"], 6), "display": _clean_text(f["display"], 8)} for f in local_facts[:3]]
        if not metrics:
            metrics = [{"label": _clean_text(short_title, 6), "display": _clean_text(lead, 8)}]
        return {"chassis": chassis, "tag": "3D VAULT STAGE", "title": _clean_text(f"{short_title}账本", 10), "subtitle": _clean_text(sec, 14), "metrics": metrics, "stamp": "实测数据", "caption": _clean_text(lead, 18)}

    if tid == "ED_3D_BalanceScale":
        return {"chassis": chassis, "tag": "3D BALANCE SCALE", "title": _clean_text(f"{short_title}取舍", 10), "subtitle": _clean_text(sec, 14), "left_label": _clean_text(clauses[0], 7), "right_label": _clean_text(clauses[1] if len(clauses) > 1 else sec, 7), "stamp": "权衡对比", "caption": _clean_text(lead, 18)}

    # ED_3D_RadarDial
    return {"chassis": chassis, "tag": "3D RADAR DIAL", "title": _clean_text(f"{short_title}看板", 10), "subtitle": _clean_text(sec, 14), "metric_value": _clean_text(vf0["display"] if vf0 else short_title, 10), "metric_label": _clean_text(vf0["label"] if vf0 else short_title, 8), "stamp": "指标核验", "caption": _clean_text(vf0["line"][:18] if vf0 else sec, 18)}


def _build_ft_single_stat(tid: str, local_facts: list[dict[str, str]], sec: str, short_title: str) -> dict[str, Any]:
    vf0 = local_facts[0] if local_facts else None
    if tid == "T20o-StatSlam-3x4":
        nv = float(vf0["num"]) if vf0 else 0.0
        unit_s = f" {vf0['unit']}" if (vf0 and vf0.get("unit")) else " 项"
        return {
            "value": int(nv) if nv.is_integer() else nv, "decimals": 0 if nv.is_integer() else 1,
            "unit": unit_s[:8], "caption": _clean_text(vf0["line"][:18] if vf0 else sec, 18),
            "title": _clean_text(vf0["label"] if vf0 else short_title, 10),
            "highlight": _clean_text(short_title[:4], 6), "enter": "cut", "exit": "none",
        }
    if tid == "T14b-SpecLand-3x4":
        nv = float(vf0["num"]) if vf0 else 0.0
        val = int(nv) if nv.is_integer() else nv
        unit_s = (vf0.get("unit") or "项") if vf0 else "项"
        return {
            "label": trim_semantic_phrase(vf0["label"] if vf0 else short_title, 8) or "核心指标",
            "value": val, "decimals": 0 if nv.is_integer() else 1, "prefix": "共", "suffix": f" {unit_s}"[:4],
            "unit": trim_semantic_phrase(sec or short_title, 10) or "核心规则",
            "meaning": _clean_text(vf0["line"][:14] if vf0 else f"{val}{unit_s}实测", 14),
            "highlight": f"{val}{unit_s}"[:6],
        }
    nv = float(vf0["num"]) if vf0 else 90.0
    val_num = int(nv) if nv.is_integer() else round(nv, 1)
    is_pct = bool(vf0 and "%" in str(vf0.get("unit") or ""))
    max_v = 100 if (is_pct or nv <= 100.0) else max(10, int(math.ceil(nv * 1.2)))
    z1, z2 = int(round(max_v * 0.4)), int(round(max_v * 0.75))
    raw_suf = (vf0.get("unit") or "%") if vf0 else "%"
    return {
        "value": val_num, "min": 0, "max": max_v, "decimals": 0 if float(val_num).is_integer() else 1,
        "prefix": "", "suffix": raw_suf[:4],
        "zones": [{"label": "低区间", "to": z1}, {"label": "中区间", "to": z2}, {"label": "高区间", "to": max_v}],
        "caption": _clean_text(vf0["line"][:22] if (vf0 and vf0.get("line")) else sec, 24),
    }


def _build_fredtalk_props(
    tid: str,
    local_facts: list[dict[str, str]],
    clauses: list[str],
    sec: str,
    short_title: str,
) -> dict[str, Any]:
    if tid in ("T20o-StatSlam-3x4", "T14b-SpecLand-3x4", "T14f-Gauge-3x4"):
        return _build_ft_single_stat(tid, local_facts, sec, short_title)
    if tid == "T14e-StatTriplet-3x4":
        stats = []
        for f in local_facts[:3]:
            nv = float(f["num"])
            val = int(nv) if nv.is_integer() else nv
            suf = (f["unit"] or "")[:4]
            unit_txt = trim_semantic_phrase(f"{val}{suf} {f['label']}", 10) or f"{val}{suf}"
            stats.append({"label": trim_semantic_phrase(f["label"], 6) or "核心项", "value": val, "decimals": 0 if nv.is_integer() else 1, "suffix": suf, "unit": unit_txt})
        return {"stats": stats, "hero": min(1, max(0, len(stats) - 1))}
    if tid == "T15a-ScoreBars-3x4":
        items = [{"label": trim_semantic_phrase(f["label"], 8) or "实测项", "value": int(float(f["num"])) if float(f["num"]).is_integer() else float(f["num"])} for f in local_facts[:2]]
        if len(items) < 2:
            items = [{"label": trim_semantic_phrase(clauses[0], 8) or "方案一", "value": 1}, {"label": trim_semantic_phrase(clauses[1] if len(clauses) > 1 else sec, 8) or "方案二", "value": 2}]
        u_bar = (local_facts[0].get("unit") or "项") if local_facts else "项"
        return {"items": items, "highlight": 0, "decimals": 0, "prefix": "约", "suffix": f" {u_bar}"[:4], "caption": _clean_text(sec, 16)}
    if len(local_facts) >= 2:
        v0, v1 = float(local_facts[0]["num"]), float(local_facts[1]["num"])
        n0, n1 = (int(v0) if v0.is_integer() else v0), (int(v1) if v1.is_integer() else v1)
        l0, l1 = trim_semantic_phrase(local_facts[0]["label"], 6) or "起点", trim_semantic_phrase(local_facts[1]["label"], 6) or "目标"
        u1 = (local_facts[1].get("unit") or "项")[:4]
    else:
        n0, n1, l0, l1, u1 = 1, 2, "起步", "进阶", "项"
    return {"label": trim_semantic_phrase(short_title, 10) or "数值变化", "from": {"name": l0, "value": n0}, "to": {"name": l1, "value": n1}, "decimals": 0, "prefix": "共", "suffix": f" {u1}"[:6], "deltaText": _clean_text(f"升至 {n1}{u1}", 10), "deltaKey": str(n1)}


def _build_2d_list_props(
    tid: str,
    beat: dict[str, Any],
    chassis: str,
    clauses: list[str],
    lead: str,
    sec: str,
    short_title: str,
    illus_id: str,
) -> dict[str, Any]:
    if tid == "ED_L08_TicketTheater":
        t_clauses = list(clauses[:3]) or [sec]
        while len(t_clauses) < 2:
            t_clauses.append(sec)
        tickets = [{"title": _clean_text(c, 7), "sub": _clean_text(clauses[min(i + 1, len(clauses) - 1)], 10)} for i, c in enumerate(t_clauses[:3])]
        return {"chassis": chassis, "tag": "AUTO PIPELINE", "title": _clean_text(f"{short_title}步骤", 8), "tickets": tickets, "stamp": "流程拆解", "illustration": illus_id, "motions": ["stamp", "swing", "cascade", "stroke", "grain"]}
    if tid == "ED_L09_GridRadar":
        grid_items = [{"title": trim_semantic_phrase(_clean_phrase_edges(c) or short_title, 5) or _derive_short_label(c, short_title), "sub": trim_semantic_phrase(_clean_phrase_edges(c) or short_title, 10) or short_title} for c in clauses[:4]]
        while len(grid_items) < 2:
            grid_items.append({"title": _clean_text(short_title, 5), "sub": _clean_text(sec, 10)})
        return {"chassis": chassis, "tag": "RISK RADAR", "title": _clean_text(f"{short_title}拆解", 8), "items": grid_items[:4], "focus_index": min(2, len(grid_items) - 1), "illustration": illus_id, "motions": ["slide", "float", "cascade", "reticle", "grain"]}
    if tid == "ED_L10_PaperFeedMachine":
        lines = [_clean_text(c, 14) for c in clauses[:3]]
        while len(lines) < 2:
            lines.append(_clean_text(sec, 14))
        return {"chassis": chassis, "tag": "RESOURCE FEED", "title": _clean_text(short_title, 8), "lines": lines[:3], "illustration": illus_id, "motions": ["feed", "float", "cascade", "grain"]}
    if tid == "ED_L13_UIFocus":
        ui_lines = [_clean_text(_clean_phrase_edges(c), 18) for c in clauses[:4] if _clean_phrase_edges(c)]
        while len(ui_lines) < 2:
            ui_lines.append(_clean_text(sec or lead, 18))
        seg_dur_u = max(2.0, float(beat.get("duration_s") or 4.2))
        mid_t = round(seg_dur_u * 0.48, 2)
        return {
            "chassis": "blue", "title": _clean_text(f"{short_title}焦点", 12), "kicker": "PROMPT STEP // 关键参数",
            "badge": "核心参数", "window_title": "WORKFLOW FOCUS · LIVE", "ui_lines": ui_lines[:4],
            "focus_regions": [
                {"rect": [0.10, 0.16, 0.80, 0.14], "row_index": 0, "t_start": 0.0, "t_end": mid_t, "label": ui_lines[0], "style": "box", "zoom": 1.20, "bg_luma": 40},
                {"rect": [0.10, 0.34, 0.80, 0.14], "row_index": 1, "t_start": mid_t, "t_end": round(seg_dur_u, 2), "label": ui_lines[1], "style": "highlight_bar", "zoom": 1.20, "bg_luma": 40},
            ],
            "motions": ["slide", "float", "grain"],
        }
    prompt_lines = [_clean_text(_clean_phrase_edges(c), 22) for c in clauses[:4] if _clean_phrase_edges(c)]
    while len(prompt_lines) < 2:
        prompt_lines.append(_clean_text(sec or lead, 22))
    return {"chassis": "blue", "title": _clean_text(f"{short_title}速查卡", 12), "role_badge": "PROMPT", "prompt_lines": prompt_lines[:4], "footer_note": "参数速查", "motions": ["slide", "float", "grain"]}


def _build_2d_props(
    tid: str,
    beat: dict[str, Any],
    chassis: str,
    local_facts: list[dict[str, str]],
    clauses: list[str],
    lead: str,
    sec: str,
    short_title: str,
    allowed_nums: set[str],
    illus_id: str,
    illus2_id: str,
) -> dict[str, Any]:
    if tid in ("ED_L08_TicketTheater", "ED_L09_GridRadar", "ED_L10_PaperFeedMachine", "ED_L13_UIFocus", "ED_L14_PromptPaperCard"):
        return _build_2d_list_props(tid, beat, chassis, clauses, lead, sec, short_title, illus_id)
    txt = str(beat.get("text") or "")
    vf0 = local_facts[0] if local_facts else None
    c0, c1 = clauses[0], (clauses[1] if len(clauses) > 1 else sec)

    if tid == "ED_L01_DepthHero":
        top_cand = _derive_short_label(txt, "核心拆解")[:4]
        pref = next((f for f in local_facts if _visual_cjk_units(f["display"]) <= 4.6), None)
        bot_cand = pref["display"] if pref else (_clean_text(c1, 5) if _visual_cjk_units(_clean_text(c1, 5)) <= 4.6 else top_cand)
        bot_cand = _strip_unverified_numbers(bot_cand, allowed_nums) or "一线实测"
        return {"chassis": chassis, "tag": "EDITORIAL BRIEF", "kicker": _clean_text(f"{top_cand}拆解", 9), "headline_top": top_cand[:4], "headline_bottom": bot_cand[:5], "stamp": "实测结论", "illustration": illus_id, "motions": ["slide", "brush", "stamp", "float", "grain"]}
    if tid == "ED_L02_BleedRight":
        return {"chassis": chassis, "tag": "CORE CONCEPT", "kicker": _clean_text(short_title, 8), "line1": _clean_text(c0, 6), "line2": _clean_text(c1, 6), "note": _clean_text(sec, 14), "badge": _clean_text(short_title, 5), "illustration": illus_id, "motions": ["slide", "stamp", "float", "grain"]}
    if tid == "ED_L03_BleedLeft":
        return {"chassis": chassis, "tag": "TARGET NICHE", "tape": _clean_text(short_title, 7), "line1": _clean_text(c0, 6), "line2": _clean_text(c1, 6), "note": _clean_text(sec, 14), "illustration": illus_id, "motions": ["slide", "swing", "float", "grain"]}
    if tid == "ED_L04_MagazineSplitV":
        tags = [_clean_text(c, 5) for c in clauses[:3]]
        while len(tags) < 2:
            tags.append(_clean_text(sec, 5))
        return {"chassis": chassis, "tag": "WORKFLOW PAIN", "line1": _clean_text(c0, 6), "line2": _clean_text(c1, 6), "tags": tags[:3], "illustration": illus_id, "motions": ["slide", "brush", "float", "cascade", "grain"]}
    if tid == "ED_L05_DiagonalClash":
        return {"chassis": chassis, "tag": "CONTRAST CLASH", "old_label": "传统做法", "old_text": _clean_text(c0, 9), "new_label": "实操改法", "new_text": _clean_text(c1, 9), "badge": _clean_text(short_title, 5), "illustration": illus_id, "motions": ["slide", "stamp", "float", "stroke", "grain"]}
    if tid == "ED_L06_PosterColumn":
        return {"chassis": chassis, "tag": "SIMPLE STEP", "column_word": _clean_text(short_title, 4), "line1": _clean_text(c0, 6), "line2": _clean_text(c1, 6), "note": _clean_text(sec, 14), "illustration": illus_id, "motions": ["slide", "swing", "float", "grain"]}
    if tid == "ED_L07_GiantStatSculpture":
        stat_val = _clean_text(vf0["display"] if vf0 else short_title, 10)
        stat_unit = _clean_text(vf0["unit"] if (vf0 and vf0.get("unit") and vf0["unit"] not in stat_val) else "实测", 8)
        sub_m = _clean_text(vf0["line"][:22] if vf0 else f"{stat_val} {sec}", 22)
        return {"chassis": chassis, "tag": "VERIFIED STAT", "label": _clean_text(vf0["label"] if vf0 else short_title, 12), "stat_value": stat_val, "unit": stat_unit, "sub_metric": sub_m, "stamp": "实测", "illustration": illus_id, "motions": ["slide", "stamp", "float", "stroke", "grain"]}
    if tid == "ED_L11_EditorialWindow":
        t2 = _clean_text(c1, 5)
        return {"chassis": chassis, "tag": "KEY VERDICT", "title": _clean_text(c0, 8), "window_title": "CORE INSIGHT", "body": _clean_text(c1, 16), "tags": [_clean_text(short_title, 5), t2 if t2 != short_title else "实测要点"], "illustration": illus_id, "motions": ["slide", "brush", "float", "stroke", "grain"]}
    return {"chassis": chassis, "tag": "TWO PATHS", "title": _clean_text(f"{short_title}对比", 8), "left_label": _clean_text(c0, 7), "right_label": _clean_text(c1, 7), "stamp": "差异对照", "illustration": illus_id, "illustration2": illus2_id, "motions": ["stamp", "swing", "float", "stroke", "grain"]}


def _build_generic_mg_props(
    beat: dict[str, Any],
    tid: str,
    chassis: str,
    verified_facts: list[dict[str, str]],
    allowed_nums: set[str],
    fact_check_text: str,
    illus_id: str,
    illus2_id: str,
) -> dict[str, Any]:
    """统一入口：仅使用当拍双锚定事实构建零占位词 props。"""
    del verified_facts  # 禁止全局 verified_facts 串题注入
    clauses, lead, sec, short_title = _safe_clauses(beat, allowed_nums)
    local_facts = _beat_local_facts(beat, allowed_nums)
    if tid.startswith("ED_3D_"):
        return _build_3d_props(tid, beat, chassis, local_facts, clauses, lead, sec, short_title, fact_check_text, allowed_nums)
    if tid.startswith("T"):
        return _build_fredtalk_props(tid, local_facts, clauses, sec, short_title)
    return _build_2d_props(tid, beat, chassis, local_facts, clauses, lead, sec, short_title, allowed_nums, illus_id, illus2_id)


def strip_legacy_copy_from_props(tid: str, props: dict[str, Any]) -> dict[str, Any]:
    """剥离已有 props 的全部旧文案字段，仅保留技术/结构骨架，防止旧文案泄漏。"""
    spec = get_template_spec(tid)
    meta_keep = spec.meta_fields if spec is not None else COMMON_META_FIELDS
    return {k: v for k, v in props.items() if k in meta_keep}


def _template_copy_schema_hint(tid: str) -> str:
    return build_llm_schema_hint(tid)


def _normalize_numeric_display_props(tid: str, props: dict[str, Any]) -> dict[str, Any]:
    """确保数字模板的展示文案字段保留具体数字，避免出现丢失数字的裸单位字符串。"""
    out = dict(props)
    if tid == "T14e-StatTriplet-3x4" and isinstance(out.get("stats"), list):
        fixed_stats = []
        for st in out["stats"]:
            if not isinstance(st, dict):
                continue
            sc = dict(st)
            val = sc.get("value")
            unit = str(sc.get("unit") or "").strip()
            suf = str(sc.get("suffix") or "").strip()
            if val is not None and unit and not re.search(r"\d", unit):
                sc["unit"] = f"{val}{suf} {unit}".strip()[:14]
            fixed_stats.append(sc)
        out["stats"] = fixed_stats
    elif tid == "ED_L07_GiantStatSculpture":
        sv = str(out.get("stat_value") or "").strip()
        sm = str(out.get("sub_metric") or "").strip()
        if sv and re.search(r"\d", sv) and sm and not re.search(r"\d", sm):
            combined = f"{sv} · {sm}"
            out["sub_metric"] = trim_semantic_phrase(combined, 24) if len(combined) > 24 else combined
    elif tid == "T14b-SpecLand-3x4":
        val = out.get("value")
        suf = str(out.get("suffix") or "").strip()
        meaning = str(out.get("meaning") or "").strip()
        if val is not None and meaning and not re.search(r"\d", meaning):
            combined = f"{val}{suf}：{meaning}".strip()
            out["meaning"] = trim_semantic_phrase(combined, 18) if len(combined) > 18 else combined
    return out


def _merge_llm_copy_into_props(
    tid: str,
    props: dict[str, Any],
    refined: dict[str, Any],
    allowed_nums: set[str],
) -> dict[str, Any]:
    """按 `shared/template_registry.py` 全量校验并合并 LLM 标量、数组与嵌套字典字段。"""
    def _validate(val: Any, max_len: int, no_truncate: bool, max_cjk_units: float | None) -> str | None:
        if not isinstance(val, str) or not val.strip():
            return None
        raw_s = sanitize_text_value(val).replace("\n", " ").strip().replace("$", "")
        if _contains_meta_jargon(raw_s):
            return None
        if any(ph in raw_s for ph in FORBIDDEN_TEMPLATE_PLACEHOLDERS):
            return None
        if max_cjk_units is not None and _visual_cjk_units(raw_s) > max_cjk_units:
            trimmed_u = trim_semantic_phrase(raw_s, max(2, int(max_cjk_units)))
            if not trimmed_u or _visual_cjk_units(trimmed_u) > max_cjk_units:
                return None
            raw_s = trimmed_u
        if no_truncate and len(raw_s) > max_len:
            trimmed_n = trim_semantic_phrase(raw_s, max_len)
            if not trimmed_n or len(trimmed_n) > max_len:
                return None
            raw_s = trimmed_n
        s = _clean_text(raw_s, max_len)
        if not s or "$" in s or redlines.scan(s, scope="spoken") or _contains_meta_jargon(s):
            return None
        if check_copy_phrase_issues(s, allow_long_sentence=(max_len > 10)):
            return None
        if find_hardcoded_fake_hits(s):
            return None
        if numbers_in(s) - allowed_nums:
            return None
        return s

    merged = merge_llm_copy_fields(tid, props, refined, _validate)
    return _normalize_numeric_display_props(tid, merged)


def dedupe_card_scalars(props: dict[str, Any]) -> None:
    """防止同卡出现标量复读（如 headline_bottom == stamp 或 kicker == badge）或空洞开场钩子。"""
    from shared.copy_rules import EMPTY_HOOK_KICKERS
    if str(props.get("kicker") or "").strip() in EMPTY_HOOK_KICKERS:
        props["kicker"] = "实操核心"
    hb, st = str(props.get("headline_bottom") or "").strip(), str(props.get("stamp") or "").strip()
    if hb and st and hb == st:
        props["stamp"] = "实测拆解"
    kk, bg = str(props.get("kicker") or "").strip(), str(props.get("badge") or "").strip()
    if kk and bg and kk == bg:
        props["badge"] = "实测"


def _bigram_jaccard_pair(a: str, b: str) -> float:
    ca = re.sub(r"[^\u4e00-\u9fffA-Za-z0-9]", "", a).lower()
    cb = re.sub(r"[^\u4e00-\u9fffA-Za-z0-9]", "", b).lower()
    sa = {ca[i : i + 2] for i in range(len(ca) - 1)} if len(ca) >= 2 else ({ca} if ca else set())
    sb = {cb[i : i + 2] for i in range(len(cb) - 1)} if len(cb) >= 2 else ({cb} if cb else set())
    return (len(sa & sb) / float(len(sa | sb))) if (sa and sb) else 0.0


def sanitize_card_array_pairs(props: dict[str, Any], tid: str = "") -> None:
    """清除数组卡片内 title 与 sub 同义/完全复读；对字符串数组仅当 len>min_items 时剔除与 title 重叠 >=0.45 的冗余行。"""
    for key in ("cards", "steps", "items", "tickets"):
        arr = props.get(key)
        if not isinstance(arr, list):
            continue
        for item in arr:
            if not isinstance(item, dict):
                continue
            t = str(item.get("title") or "").strip()
            s = str(item.get("sub") or "").strip()
            if t and s and (t == s or t in s or s in t or _bigram_jaccard_pair(t, s) >= 0.45):
                item["sub"] = ""

    spec = get_template_spec(tid) if tid else None
    min_by_key = {af.name: af.min_items for af in (spec.repeating_array_fields if spec else ())}
    anchors = [str(props.get(ak) or "").strip() for ak in ("title", "subtitle") if len(str(props.get(ak) or "").strip()) >= 4]
    if not anchors:
        return
    for key in ("prompt_lines", "ui_lines", "lines", "highlights"):
        arr = props.get(key)
        if not isinstance(arr, list):
            continue
        min_keep = min_by_key.get(key, 2)
        if len(arr) <= min_keep:
            continue
        kept: list[str] = []
        dropped = 0
        max_drop = len(arr) - min_keep
        for ln in arr:
            s = str(ln or "").strip()
            if dropped < max_drop and len(s) >= 4 and any(_bigram_jaccard_pair(a, s) >= 0.45 for a in anchors):
                dropped += 1
                continue
            kept.append(ln)
        if dropped > 0 and len(kept) >= min_keep:
            props[key] = kept
            if key == "ui_lines" and isinstance(props.get("focus_regions"), list):
                for ri, reg in enumerate(props["focus_regions"]):
                    if isinstance(reg, dict) and ri < len(kept):
                        reg["label"] = kept[ri]


def pick_unused_editorial_fallback(used_templates: set[str]) -> str:
    from shared.template_registry import all_template_ids, is_numeric_template
    preferred = (
        "ED_L14_PromptPaperCard", "ED_L13_UIFocus", "ED_L11_EditorialWindow",
        "ED_L10_PaperFeedMachine", "ED_L08_TicketTheater", "ED_L09_GridRadar",
        "ED_L06_PosterColumn", "ED_L04_MagazineSplitV", "ED_L03_BleedLeft",
        "ED_L05_DiagonalClash", "ED_L12_DualPropAct", "ED_L02_BleedRight",
    )
    for cand in preferred:
        if cand not in used_templates:
            return cand
    for cand in all_template_ids("2d") + all_template_ids("3d"):
        if cand not in used_templates and not is_numeric_template(cand) and cand != "ED_L01_DepthHero":
            return cand
    return "ED_L02_BleedRight"


def adapt_ref_for_fallback_template(ref: dict[str, Any], fb_tid: str) -> dict[str, Any]:
    """当 FredTalk 校验回退至 2D/3D 模板时，桥接已有 LLM 语义字段避免退回规则碎片。"""
    if not isinstance(ref, dict) or not ref:
        return {}
    out = dict(ref)
    title_src = str(ref.get("title") or ref.get("label") or ref.get("intent") or "").strip()
    body_src = str(ref.get("meaning") or ref.get("caption") or ref.get("deltaText") or ref.get("highlight") or title_src).strip()
    if title_src:
        out.setdefault("title", trim_semantic_phrase(title_src, 10))
        out.setdefault("kicker", trim_semantic_phrase(title_src, 8))
        out.setdefault("line1", trim_semantic_phrase(title_src, 6))
    if body_src:
        out.setdefault("line2", trim_semantic_phrase(body_src, 6))
        out.setdefault("note", trim_semantic_phrase(body_src, 14))
        out.setdefault("body", trim_semantic_phrase(body_src, 22))
        out.setdefault("subtitle", trim_semantic_phrase(body_src, 14))
    if fb_tid == "ED_L14_PromptPaperCard" and not out.get("prompt_lines"):
        lines = [x for x in (title_src, body_src, str(ref.get("highlight") or "").strip()) if x]
        if len(lines) >= 2:
            out["prompt_lines"] = lines[:3]
    return out


def _prop_visible_text(obj: Any, tid: str = "") -> str:
    if tid and isinstance(obj, dict):
        return " ".join(txt for _k, txt in extract_visible_text_fields(tid, obj))
    if isinstance(obj, dict):
        return " ".join(
            _prop_visible_text(v)
            for k, v in obj.items()
            if k not in COMMON_META_FIELDS
        )
    if isinstance(obj, list):
        return " ".join(_prop_visible_text(x) for x in obj)
    if isinstance(obj, str):
        return obj
    return ""
