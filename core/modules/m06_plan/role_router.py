"""M06 模态/模板路由、B-roll 匹配、3D 模具选择与插画资产单期去重深模块。"""
from __future__ import annotations

import hashlib
import json
import logging
import re
from pathlib import Path
from typing import Any, Callable

from modules.m06_plan import style_assets
from modules.m06_plan.beat_grouper import (
    _CTA_KEYWORDS,
    _PAIN_KEYWORDS,
    _PUNCHLINE_KEYWORDS,
    _RE_EN_ENTITY,
    _RE_TOKEN,
    _classify_beat_type,
    _clean_text,
    _derive_short_label,
    _find_matching_verified_facts,
    _opt_bool,
    extract_spoken_number_tokens,
)
from shared import contract
from shared.copy_rules import (
    DOMAIN_GATED_FREDTALK,
    HARDCODED_UNSAFE_FREDTALK,
    check_fredtalk_domain_gate,
)
from shared.llm import chat_json as _default_chat_json
from shared.qc_thresholds import max_fullscreen_aroll_cuts_for_duration
from shared.template_registry import is_numeric_template

DEFAULT_MAX_AUTO_ILLUSTRATIONS = 4
TUTORIAL_TRACKS: frozenset[str] = frozenset({"karl", "qiuzhi", "tutorial"})
TUTORIAL_BROLL_TARGET_RATIO: float = 0.60

ALL_3D_MOLDS: tuple[str, ...] = (
    "ED_3D_DominoBars",
    "ED_3D_FlipBox",
    "ED_3D_Terminal",
    "ED_3D_PhoneStage",
    "ED_3D_ChipCore",
    "ED_3D_ToggleDeck",
    "ED_3D_PipelineTrack",
    "ED_3D_VaultCoins",
    "ED_3D_BalanceScale",
    "ED_3D_RadarDial",
)
_FALLBACK_3D_MOLDS: tuple[str, ...] = ("ED_3D_DominoBars", "ED_3D_FlipBox", "ED_3D_Terminal")
_THREE_SLOT_3D_MOLDS: frozenset[str] = frozenset({"ED_3D_FlipBox", "ED_3D_PipelineTrack"})


def _beat_supports_three_slot_mold(beat: dict[str, Any]) -> bool:
    """三槽 3D 模具（ED_3D_FlipBox / ED_3D_PipelineTrack）要求口播至少包含 2 个独立分句/要点或 >=36 汉字，杜绝单句塞 3 格。"""
    txt = str(beat.get("text") or "")
    clause_cnt = len([c for c in re.split(r"[，,。！？!?；;：:]|(?:先|再|最后|接着|然后|、)", txt) if len(c.strip()) >= 3])
    han_cnt = len(re.findall(r"[\u4e00-\u9fff]", txt))
    return clause_cnt >= 2 or han_cnt >= 36

_3D_MOLD_RULES: dict[str, dict[str, Any]] = {
    "ED_3D_DominoBars": {
        "keywords": ("多维", "同比", "环比", "阶梯", "排名", "柱状", "对比", "指标", "占比", "数据", "增长", "营收", "利润", "毛利", "涨幅", "下降"),
        "beat_types": ("number", "compare"),
        "prefer_chassis": "paper",
        "numeric_bonus": True,
    },
    "ED_3D_FlipBox": {
        "keywords": ("定价", "方案包", "套餐", "权益", "分层", "拆解", "机制", "模式", "模块", "套件", "档位", "版本", "规格", "清单"),
        "beat_types": ("process", "claim", "compare"),
        "prefer_chassis": "blue",
        "numeric_bonus": False,
    },
    "ED_3D_Terminal": {
        "keywords": ("代码", "命令", "部署", "接口", "终端", "开源", "脚本", "github", "git", "cli", "python", "sdk", "api", "仓库", "本地运行", "docker", "树莓派"),
        "beat_types": ("example", "process"),
        "prefer_chassis": "dark",
        "numeric_bonus": False,
    },
    "ED_3D_PhoneStage": {
        "keywords": ("app", "小程序", "手机", "手机端", "移动端", "界面演示", "界面", "短视频", "触控", "客户端", "掌上", "扫码", "交互"),
        "beat_types": ("example", "process"),
        "prefer_chassis": "blue",
        "numeric_bonus": False,
    },
    "ED_3D_ChipCore": {
        "keywords": ("模型", "算力", "架构", "推理", "芯片", "算法", "引擎", "神经网络", "传感器", "边缘计算", "处理器", "视觉识别", "大模型", "gpu", "npu", "ai视觉", "影像识别"),
        "beat_types": ("example", "claim", "process"),
        "prefer_chassis": "dark",
        "numeric_bonus": False,
    },
    "ED_3D_ToggleDeck": {
        "keywords": ("配置", "参数", "开关", "策略切换", "策略", "切换", "权衡选项", "选项", "阈值", "调优", "预设", "调节", "控温", "刻度", "档位"),
        "beat_types": ("process", "compare"),
        "prefer_chassis": "paper",
        "numeric_bonus": False,
    },
    "ED_3D_PipelineTrack": {
        "keywords": ("工作流", "自动化", "流水线", "端到端", "步骤流转", "流转", "串联", "巡检", "闭环", "流程", "步骤", "环节", "管线", "工序", "调度", "分诊", "自动生成", "自动"),
        "beat_types": ("process", "example"),
        "prefer_chassis": "blue",
        "numeric_bonus": False,
    },
    "ED_3D_VaultCoins": {
        "keywords": ("成本", "预算", "营收", "roi", "资产", "安全风控", "风控", "回本", "变现", "利润", "毛利", "费用", "投入", "回报", "资金", "结算", "账单", "定价"),
        "beat_types": ("number", "claim"),
        "prefer_chassis": "paper",
        "numeric_bonus": True,
    },
    "ED_3D_BalanceScale": {
        "keywords": ("对比取舍", "取舍", "优劣势", "优劣", "轻重", "误区", "正解", "对比", "反而", "更关键", "值得", "差距", "平衡", "权衡", "风险", "收益", "其实"),
        "beat_types": ("compare", "punchline", "claim"),
        "prefer_chassis": "paper",
        "numeric_bonus": False,
    },
    "ED_3D_RadarDial": {
        "keywords": ("增速", "评分", "渗透率", "完成度", "实时监控", "实时", "监控", "看板", "预警", "准确率", "召回率", "检出率", "仪表", "雷达", "误差", "精度", "稳定", "萃取率"),
        "beat_types": ("number", "claim"),
        "prefer_chassis": "dark",
        "numeric_bonus": True,
    },
}

_ED_NON_NUMERIC_POOL: tuple[str, ...] = (
    "ED_L02_BleedRight",
    "ED_L03_BleedLeft",
    "ED_L04_MagazineSplitV",
    "ED_L05_DiagonalClash",
    "ED_L06_PosterColumn",
    "ED_L08_TicketTheater",
    "ED_L09_GridRadar",
    "ED_L10_PaperFeedMachine",
    "ED_L11_EditorialWindow",
    "ED_L12_DualPropAct",
    "ED_L13_UIFocus",
    "ED_L14_PromptPaperCard",
)
_NUMERIC_2D_FT_POOL: tuple[str, ...] = (
    "ED_L07_GiantStatSculpture",
    "T14e-StatTriplet-3x4",
    "T14b-SpecLand-3x4",
    "T14d-ValueShift-3x4",
    "T15a-ScoreBars-3x4",
)
_OVERFLOW_3D_NON_NUMERIC: tuple[str, ...] = (
    "ED_3D_FlipBox",
    "ED_3D_BalanceScale",
    "ED_3D_ToggleDeck",
    "ED_3D_PhoneStage",
    "ED_3D_ChipCore",
    "ED_3D_PipelineTrack",
    "ED_3D_Terminal",
)


def _get_available_3d_molds() -> list[str]:
    try:
        from modules.m07_mg import editorial_renderer as _er

        fn = getattr(_er, "available_3d_molds", None)
        if callable(fn):
            avail = [str(m) for m in (fn() or ()) if str(m) in ALL_3D_MOLDS]
            if avail:
                return list(dict.fromkeys(avail))
    except Exception as exc:  # noqa: BLE001
        logging.warning("[m06] 获取 available_3d_molds 失败，回退默认 3 套 3D 模具: %s", exc)
    return list(_FALLBACK_3D_MOLDS)


def _beat_has_own_number(beat: dict[str, Any]) -> bool:
    """严格判定：仅当拍自身口播说出有意义数字且命中核查台账时，才允许路由至数字模板。"""
    vfacts = beat.get("verified_facts") or []
    if not vfacts:
        return False
    return bool(extract_spoken_number_tokens(str(beat.get("text") or "")))


def _select_3d_molds(
    beats: list[dict[str, Any]],
    mg_candidates: list[dict[str, Any]],
    avail_molds: list[str],
    *,
    tutorial_mode: bool = False,
) -> dict[int, str]:
    eligible_molds = [m for m in avail_molds if m in _3D_MOLD_RULES]
    if not eligible_molds or not mg_candidates:
        return {}
    if len(beats) >= 40:
        cap = len(eligible_molds)
    elif len(beats) >= 16:
        cap = max(4, len(beats) // 5)
    elif len(beats) >= 10:
        cap = 3
    else:
        cap = 2
    if tutorial_mode:
        cap = min(cap, 2)
    max_picks = min(len(eligible_molds), len(mg_candidates), cap)
    if max_picks <= 0:
        return {}

    min_score_gate = 3.2 if tutorial_mode else 2.2
    scored: list[tuple[float, int, str]] = []
    for b in mg_candidates:
        bi = int(b["beat_idx"])
        low = str(b.get("text") or "").lower()
        bt = str(b.get("beat_type") or "")
        own_num = _beat_has_own_number(b)
        n_vf = len(b.get("verified_facts") or []) if own_num else 0
        dur = float(b.get("duration_s") or 4.5)
        dur_bonus = -abs(dur - 4.6) * 0.20

        for mold_id in eligible_molds:
            if is_numeric_template(mold_id) and not own_num:
                continue
            if mold_id in _THREE_SLOT_3D_MOLDS and not _beat_supports_three_slot_mold(b):
                continue
            rule = _3D_MOLD_RULES[mold_id]
            kw_hits = sum(2.0 for k in rule["keywords"] if k in low)
            has_numeric_anchor = bool(rule.get("numeric_bonus")) and n_vf > 0
            if kw_hits < 2.0 and not has_numeric_anchor:
                continue
            bt_bonus = 1.5 if bt in rule["beat_types"] else 0.0
            num_bonus = (2.0 * min(2, n_vf)) if has_numeric_anchor else 0.0
            total = kw_hits + bt_bonus + num_bonus + dur_bonus
            if total >= min_score_gate:
                scored.append((total, bi, mold_id))

    scored.sort(key=lambda x: (-x[0], x[1], x[2]))
    chosen: dict[int, str] = {}
    used_molds: set[str] = set()
    for _sc, bi, mid in scored:
        if len(chosen) >= max_picks:
            break
        if bi in chosen or mid in used_molds:
            continue
        if (bi - 1) in chosen or (bi + 1) in chosen:
            continue
        chosen[bi] = mid
        used_molds.add(mid)
    return chosen


def _extract_source_entities(seg: dict[str, Any]) -> set[str]:
    blob = " ".join([
        str(seg.get("desc") or ""),
        str(seg.get("credit") or ""),
        " ".join(str(v) for v in (seg.get("visible") or [])),
    ])
    ents: set[str] = set()
    for m in _RE_EN_ENTITY.findall(blob):
        low = m.lower()
        if low in ("github", "webui", "rest", "api", "asmr", "mp4", "demo", "live", "b-roll"):
            continue
        ents.add(low)
        if len(low) >= 8:
            ents.add(low[:6])
    return ents


def _first_mention_idx(beats: list[dict[str, Any]], entities: set[str]) -> int:
    if not entities:
        return 0
    for b in beats:
        compact = re.sub(r"\s+", "", str(b["text"]).lower())
        if any(ent in compact for ent in entities):
            return int(b["beat_idx"])
    return 0


def _score_broll_match(beat: dict[str, Any], seg: dict[str, Any], unlock_idx: int) -> float:
    bidx = int(beat["beat_idx"])
    if bidx == 0 or bidx < unlock_idx:
        return -1.0
    if float(seg.get("seg_duration_s", 0.0)) + 0.08 < float(beat["duration_s"]):
        return -1.0

    q_txt = str(beat["text"])
    d_txt = " ".join([str(seg.get("desc") or ""), str(seg.get("credit") or ""), " ".join(str(v) for v in (seg.get("visible") or []))])
    q_compact = re.sub(r"\s+", "", q_txt.lower())
    d_compact = re.sub(r"\s+", "", d_txt.lower())

    score = 0.0
    if any(e in q_compact for e in _extract_source_entities(seg)):
        score += 4.2
    q_toks = {t.lower() for t in _RE_TOKEN.findall(q_txt)}
    d_toks = {t.lower() for t in _RE_TOKEN.findall(d_txt)}
    q_bi = {q_compact[i : i + 2] for i in range(len(q_compact) - 1) if re.match(r"[\u4e00-\u9fff]{2}", q_compact[i : i + 2])}
    d_bi = {d_compact[i : i + 2] for i in range(len(d_compact) - 1) if re.match(r"[\u4e00-\u9fff]{2}", d_compact[i : i + 2])}
    score += min(4.0, len(q_toks & d_toks) * 1.4 + len(q_bi & d_bi) * 0.75)

    for cue_words in (("界面", "操作", "webui", "演示"), ("特写", "实拍", "实验", "过程"), ("数据", "图表", "监控", "看板")):
        if any(cw in d_compact for cw in cue_words) and any(cw in q_compact for cw in cue_words):
            score += 1.2
            break

    w, h = int(seg.get("width") or 1920), int(seg.get("height") or 1080)
    has_subs = bool(seg.get("has_burned_subs"))
    if not has_subs:
        score += 1.6
    elif w > h and seg.get("subs_crop_bottom_ratio"):
        score += 0.8
    elif has_subs and h > w:
        score -= 3.5

    return round(score + float(seg.get("quality", 0.85)) * 0.8, 3)


def _detect_tutorial_mode(
    ep: Path | None,
    opts: dict[str, Any],
    all_segs: list[dict[str, Any]],
    duration_s: float,
) -> tuple[bool, float, float]:
    available_broll_s = round(
        sum(max(0.0, float(g.get("seg_duration_s") or (float(g.get("end_s", 0.0)) - float(g.get("start_s", 0.0))))) for g in all_segs),
        3,
    )
    mode_opt = str(opts.get("mode") or "").strip().lower()
    track_opt = str(opts.get("track") or "").strip().lower()
    explicit_tut = _opt_bool(opts, "tutorial_mode", False) or mode_opt == "tutorial" or track_opt in TUTORIAL_TRACKS

    topic_track = ""
    if ep is not None:
        topic_p = contract.ep_path(ep, "topic")
        if topic_p.exists():
            try:
                t_obj = json.loads(topic_p.read_text(encoding="utf-8"))
                if isinstance(t_obj, dict):
                    topic_track = str(t_obj.get("track") or "").strip().lower()
            except Exception:
                pass

    abundant_real_broll = duration_s > 0 and (available_broll_s / max(1.0, duration_s)) >= TUTORIAL_BROLL_TARGET_RATIO and len(all_segs) >= 4
    tutorial_mode = explicit_tut or (topic_track in TUTORIAL_TRACKS) or abundant_real_broll

    if "broll_target_ratio" in opts and str(opts["broll_target_ratio"]).strip() != "":
        target_ratio = max(0.0, min(0.95, float(opts["broll_target_ratio"])))
    else:
        target_ratio = TUTORIAL_BROLL_TARGET_RATIO if tutorial_mode else 0.35
    return tutorial_mode, target_ratio, available_broll_s


def _assign_broll_beats(
    beats: list[dict[str, Any]],
    all_segs: list[dict[str, Any]],
    duration_s: float,
    *,
    tutorial_mode: bool,
    broll_target_ratio: float,
) -> float:
    n = len(beats)
    unlock_by_src = {g["source_id"]: _first_mention_idx(beats, _extract_source_entities(g)) for g in all_segs}
    scored_pairs: list[tuple[float, int, dict[str, Any]]] = []
    min_broll_score = 1.8 if tutorial_mode else 4.2
    for b in beats[1 : max(2, n - 1)]:
        if not tutorial_mode and (len(b["verified_facts"]) >= 2 or any(k in b["text"].lower() for k in ("git clone", "命令部署", "终端运行"))):
            continue
        for g in all_segs:
            sc = _score_broll_match(b, g, unlock_by_src[g["source_id"]])
            if sc >= min_broll_score:
                scored_pairs.append((sc, int(b["beat_idx"]), g))

    scored_pairs.sort(key=lambda x: (-x[0], x[1], x[2]["source_id"], str(x[2].get("seg_id") or "")))
    used_sources: set[str] = set()
    used_seg_ids: set[str] = set()
    used_beats: set[int] = set()
    assigned_s = 0.0

    if tutorial_mode:
        target_broll_s = duration_s * max(broll_target_ratio, TUTORIAL_BROLL_TARGET_RATIO)
        max_broll_beats = max(2, n - 2)
        for allow_multi in (False, True):
            for sc, bidx, g in scored_pairs:
                if len(used_beats) >= max_broll_beats or (allow_multi and assigned_s >= target_broll_s):
                    break
                seg_id = str(g.get("seg_id") or "")
                if bidx in used_beats or not seg_id or seg_id in used_seg_ids or (not allow_multi and g["source_id"] in used_sources):
                    continue
                used_sources.add(g["source_id"])
                used_seg_ids.add(seg_id)
                used_beats.add(bidx)
                beats[bidx].update({"kind": "broll", "pip": True, "broll_seg": g, "broll_score": sc})
                assigned_s += float(beats[bidx]["duration_s"])
        return assigned_s

    max_broll = max(2, min(12, len({g["source_id"] for g in all_segs}), n // 4))
    for sc, bidx, g in scored_pairs:
        if len(used_beats) >= max_broll:
            break
        seg_id = str(g.get("seg_id") or "")
        if bidx in used_beats or g["source_id"] in used_sources or (seg_id and seg_id in used_seg_ids):
            continue
        if (bidx - 1) in used_beats and (bidx - 2) in used_beats:
            continue
        used_sources.add(g["source_id"])
        if seg_id:
            used_seg_ids.add(seg_id)
        used_beats.add(bidx)
        beats[bidx].update({"kind": "broll", "pip": True, "broll_seg": g, "broll_score": sc})
        assigned_s += float(beats[bidx]["duration_s"])
    return assigned_s


def _select_aroll_beats(
    beats: list[dict[str, Any]],
    reserved_3d: dict[int, str],
    duration_s: float,
    broll_assigned_s: float,
    tutorial_mode: bool,
) -> tuple[set[int], float, int]:
    n = len(beats)
    max_aroll_cuts = max_fullscreen_aroll_cuts_for_duration(duration_s)
    high_broll = tutorial_mode and (broll_assigned_s / max(1.0, duration_s)) >= 0.50
    target_aroll_dur = duration_s * (0.16 if high_broll else 0.305)
    min_aroll_ratio = 0.08 if high_broll else 0.25

    selected: set[int] = set()
    aroll_dur = 0.0
    if n >= 4 and beats[-1]["duration_s"] <= 5.8 and beats[-1]["kind"] == "mg" and (n - 1) not in reserved_3d:
        selected.add(n - 1)
        aroll_dur += beats[-1]["duration_s"]

    pool: list[tuple[float, int]] = []
    for b in beats[1:]:
        bi = int(b["beat_idx"])
        if bi in selected or bi in reserved_3d or b["kind"] != "mg" or b["duration_s"] > 5.8:
            continue
        sc = 0.0
        txt = b["text"]
        if any(k in txt for k in ("我觉得", "其实", "实际上", "关键", "注意", "建议", "本质", "误区", "容易", "核心", "总结", "记住", "为什么", "到底")):
            sc += 4.0
        if b["beat_type"] in ("claim", "cta", "punchline"):
            sc += 2.2
        sc += -3.0 if b["verified_facts"] else 2.0
        sc += 0.6 if 3.2 <= b["duration_s"] <= 5.5 else 0.0
        pool.append((sc, bi))

    pool.sort(key=lambda x: (-x[0], x[1]))
    for _sc, bi in pool:
        if len(selected) >= max_aroll_cuts or aroll_dur >= target_aroll_dur:
            break
        if (bi - 1) in selected or (bi + 1) in selected:
            continue
        if (aroll_dur + beats[bi]["duration_s"]) / max(1.0, duration_s) > 0.36:
            continue
        selected.add(bi)
        aroll_dur += beats[bi]["duration_s"]

    if aroll_dur / max(1.0, duration_s) < min_aroll_ratio and n >= 8:
        for _sc, bi in pool:
            if bi in selected or len(selected) >= max_aroll_cuts or (bi - 1) in selected or (bi + 1) in selected:
                continue
            if (aroll_dur + beats[bi]["duration_s"]) / max(1.0, duration_s) <= 0.37:
                selected.add(bi)
                aroll_dur += beats[bi]["duration_s"]
                if aroll_dur / max(1.0, duration_s) >= (min_aroll_ratio + 0.01):
                    break

    for bi in selected:
        beats[bi].update({"kind": "aroll_full", "pip": False, "template_id": None, "sticker_label": _derive_short_label(beats[bi]["text"])})
    return selected, aroll_dur, max_aroll_cuts


def _pick_template_for_beat(beat: dict[str, Any], used_tpls: set[str]) -> str | None:
    txt = beat["text"].lower()
    bt = beat["beat_type"]
    own_num = _beat_has_own_number(beat)
    prefs: list[str] = []
    if any(k in txt for k in ("提示词", "prompt", "参数", "设置", "界面", "点击", "勾选")):
        prefs.extend(["ED_L13_UIFocus", "ED_L14_PromptPaperCard"])
    if any(k in txt for k in ("模板", "框架", "流程", "步骤", "清单", "公式")):
        prefs.extend(["ED_L14_PromptPaperCard", "ED_L13_UIFocus"])
    if own_num and bt == "number":
        prefs.extend(_NUMERIC_2D_FT_POOL)
    if any(k in txt for k in _CTA_KEYWORDS):
        prefs.extend(["ED_L10_PaperFeedMachine", "ED_L11_EditorialWindow"])
    if any(k in txt for k in _PUNCHLINE_KEYWORDS):
        prefs.extend(["ED_L11_EditorialWindow", "ED_L12_DualPropAct"])
    if any(k in txt for k in _PAIN_KEYWORDS) and any(k in txt for k in ("公共", "撞", "一样", "其他用户", "雷同")):
        prefs.extend(["ED_L09_GridRadar", "ED_L04_MagazineSplitV"])
    if bt == "compare" or any(k in txt for k in ("两条", "要不然", "对比")):
        prefs.extend(["ED_L05_DiagonalClash", "ED_L12_DualPropAct"])
    if bt == "process":
        prefs.extend(["ED_L08_TicketTheater", "ED_L06_PosterColumn", "ED_L04_MagazineSplitV"])

    prefs.extend(_ED_NON_NUMERIC_POOL)
    if own_num:
        prefs.extend(_NUMERIC_2D_FT_POOL)

    for cand in prefs:
        if cand in HARDCODED_UNSAFE_FREDTALK or cand in used_tpls:
            continue
        if is_numeric_template(cand) and not own_num:
            continue
        if cand == "T14e-StatTriplet-3x4" and len(beat.get("verified_facts") or []) < 2:
            continue
        if cand in DOMAIN_GATED_FREDTALK and check_fredtalk_domain_gate(cand, beat["text"]):
            continue
        used_tpls.add(cand)
        return cand
    return None


def _assign_chassis_alternation(beats: list[dict[str, Any]]) -> None:
    chassis_cycle = ("blue", "paper", "dark")
    prev_ch: str | None = "blue"
    for b in beats[1:]:
        if b["kind"] == "aroll_full":
            b["chassis"] = "dark"
            prev_ch = None
            continue
        if b["kind"] == "broll":
            ch = "dark" if prev_ch != "dark" else "blue"
            b["chassis"] = ch
            prev_ch = ch
            continue
        tid = str(b["template_id"])
        if tid in _3D_MOLD_RULES:
            pref = str(_3D_MOLD_RULES[tid]["prefer_chassis"])
        elif tid in ("T20o-StatSlam-3x4", "T14e-StatTriplet-3x4", "ED_L03_BleedLeft", "ED_L04_MagazineSplitV", "ED_L06_PosterColumn", "ED_L07_GiantStatSculpture", "ED_L09_GridRadar", "ED_L10_PaperFeedMachine"):
            pref = "paper"
        else:
            pref = "blue"
        if prev_ch and pref == prev_ch:
            pref = next((alt for alt in chassis_cycle if alt != prev_ch), pref)
        b["chassis"] = pref
        prev_ch = pref


def _assign_roles_generic(
    beats: list[dict[str, Any]],
    all_segs: list[dict[str, Any]],
    verified_facts: list[dict[str, str]],
    allowed_nums: set[str],
    duration_s: float,
    *,
    available_3d_molds: list[str] | None = None,
    tutorial_mode: bool = False,
    broll_target_ratio: float = 0.35,
) -> list[dict[str, Any]]:
    """通用模态与模板路由器：严格 `max_reuse==1`、仅当拍说数字才允许数字模板、兼容 B-roll >=60%。"""
    n = len(beats)
    for b in beats:
        vfacts = _find_matching_verified_facts(b["text"], verified_facts, allowed_nums)
        b.update({
            "verified_facts": vfacts,
            "beat_type": _classify_beat_type(b["text"], int(b["beat_idx"]), n, vfacts),
            "kind": "mg",
            "pip": int(b["beat_idx"]) != 0,
            "broll_seg": None,
            "template_id": None,
            "chassis": None,
        })

    beats[0].update({"kind": "mg", "pip": False, "template_id": "ED_L01_DepthHero", "chassis": "blue"})
    broll_assigned_s = _assign_broll_beats(
        beats, all_segs, duration_s, tutorial_mode=tutorial_mode, broll_target_ratio=broll_target_ratio
    )

    mg_candidates = [b for b in beats[1 : max(2, n - 1)] if b["kind"] == "mg"]
    avail_3d = available_3d_molds if available_3d_molds is not None else _get_available_3d_molds()
    reserved_3d = _select_3d_molds(beats, mg_candidates, avail_3d, tutorial_mode=tutorial_mode)
    for bi, tid in reserved_3d.items():
        beats[bi]["template_id"] = tid

    aroll_selected, aroll_dur, max_aroll_cuts = _select_aroll_beats(
        beats, reserved_3d, duration_s, broll_assigned_s, tutorial_mode
    )
    used_tpls: set[str] = {str(b["template_id"]) for b in beats if b.get("template_id")}

    def _can_convert_to_aroll(bi: int) -> bool:
        return (
            bi > 0
            and beats[bi]["kind"] == "mg"
            and (bi - 1) not in aroll_selected
            and (bi + 1) not in aroll_selected
            and beats[bi]["duration_s"] <= 6.0
            and len(aroll_selected) < max_aroll_cuts
            and (aroll_dur + beats[bi]["duration_s"]) / max(1.0, duration_s) <= 0.40
        )

    for bi in range(1, n):
        b = beats[bi]
        if b["kind"] != "mg" or b.get("template_id"):
            continue
        picked = _pick_template_for_beat(b, used_tpls)
        if picked is not None:
            b["template_id"] = picked
            continue
        if _can_convert_to_aroll(bi):
            aroll_selected.add(bi)
            aroll_dur += b["duration_s"]
            b.update({"kind": "aroll_full", "pip": False, "template_id": None, "sticker_label": _derive_short_label(b["text"])})
            continue
        donor_bi = next(
            (
                j for j in range(1, n)
                if j != bi
                and beats[j]["kind"] == "mg"
                and beats[j].get("template_id")
                and not str(beats[j]["template_id"]).startswith("ED_3D_")
                and not is_numeric_template(str(beats[j]["template_id"]))
                and _can_convert_to_aroll(j)
            ),
            None,
        )
        if donor_bi is not None:
            freed_tpl = str(beats[donor_bi]["template_id"])
            aroll_selected.add(donor_bi)
            aroll_dur += beats[donor_bi]["duration_s"]
            beats[donor_bi].update({"kind": "aroll_full", "pip": False, "template_id": None, "sticker_label": _derive_short_label(beats[donor_bi]["text"])})
            b["template_id"] = freed_tpl
            continue

        own_num = _beat_has_own_number(b)
        supports_3slot = _beat_supports_three_slot_mold(b)
        unused_3d = [
            m for m in avail_3d
            if m in _3D_MOLD_RULES
            and m not in used_tpls
            and (own_num or not is_numeric_template(m))
            and (supports_3slot or m not in _THREE_SLOT_3D_MOLDS)
        ]
        if not unused_3d:
            unused_3d = [
                m for m in avail_3d
                if m in _3D_MOLD_RULES and m not in used_tpls and (own_num or not is_numeric_template(m))
            ]
        if not unused_3d:
            # 极端全 MG 超长溢出保护：优先保 max_reuse == 1 零模板复用，再使用剩余未用 3D 模具
            unused_3d = [m for m in avail_3d if m in _3D_MOLD_RULES and m not in used_tpls]
        if unused_3d:
            low_b = str(b.get("text") or "").lower()
            bt_b = str(b.get("beat_type") or "")
            chosen_3d = min(
                unused_3d,
                key=lambda mid: (
                    -(sum(2.0 for kw in _3D_MOLD_RULES[mid]["keywords"] if kw in low_b) + (1.5 if bt_b in _3D_MOLD_RULES[mid]["beat_types"] else 0.0)),
                    _OVERFLOW_3D_NON_NUMERIC.index(mid) if mid in _OVERFLOW_3D_NON_NUMERIC else 99,
                    mid,
                ),
            )
            used_tpls.add(chosen_3d)
            b["template_id"] = chosen_3d
            continue
        b["template_id"] = "ED_L02_BleedRight"

    _assign_chassis_alternation(beats)
    return beats


def _draft_illustration_spec(
    beat: dict[str, Any],
    *,
    use_llm: bool = True,
    chat_fn: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    text = str(beat.get("text") or "")
    intent = str(beat.get("intent") or "")
    hex_digest = hashlib.md5(f"{text}|{intent}".encode("utf-8")).hexdigest()[:6]
    alpha_slug = "".join(chr(ord("a") + int(ch, 16)) for ch in hex_digest)
    spec_id = f"auto_woodcut_{alpha_slug}"
    tags = list(dict.fromkeys([t for t in _RE_TOKEN.findall(f"{text} {intent}") if len(t) >= 2]))[:10]
    desc = _clean_text(intent or text, 28)
    subject_en = (
        "A chunky vintage editorial mechanical object symbolizing the concept, "
        "in Prussian cobalt blue, aged newsprint beige, warm charcoal, and vermilion coral accents, "
        "bold ink outlines and diagonal woodcut cross-hatching"
    )
    degraded_reason: str | None = None
    if use_llm:
        caller = chat_fn or _default_chat_json
        try:
            prompt = (
                "把下面中文短视频画面意象转成一个**单一孤立实物物件**的英文木刻版画描述（绝不含文字/字母/数字/场景背景）。\n"
                f"口播：{text}\n意图：{intent}\n"
                '只输出 JSON：{"id":"snake_case_id","desc":"<=20字中文物件描述","subject_en":"25-45 words English single isolated object description"}'
            )
            resp = caller(prompt, tier="fast", timeout=35, retries=0)
            if isinstance(resp, dict) and resp.get("subject_en"):
                raw_id = re.sub(r"[^a-z_]+", "_", str(resp.get("id") or spec_id).lower()).strip("_")[:28]
                if raw_id:
                    spec_id = raw_id
                desc = _clean_text(str(resp.get("desc") or desc), 28)
                subject_en = str(resp["subject_en"]).strip()
            else:
                degraded_reason = "bespoke_illustration_llm_empty_subject"
        except Exception as exc:  # noqa: BLE001
            degraded_reason = f"bespoke_illustration_llm_error:{type(exc).__name__}:{exc}"
            logging.warning("[m06] 拍 #%s 插画描述 LLM 生成失败，记录 degraded_reason: %s", beat.get("beat_idx"), exc)

    spec_out: dict[str, Any] = {
        "id": spec_id,
        "file": f"{spec_id}.png",
        "tags": tags or ["editorial", "woodcut"],
        "desc": desc,
        "subject_en": subject_en,
    }
    if degraded_reason:
        spec_out["degraded_reason"] = degraded_reason
    return spec_out


def _batch_resolve_and_generate_illustrations(
    beats: list[dict[str, Any]],
    manifest: dict[str, Any],
    *,
    use_llm: bool = True,
    auto_generate: bool = True,
    max_auto_illustrations: int = DEFAULT_MAX_AUTO_ILLUSTRATIONS,
    min_score: float = 3.0,
    chat_fn: Callable[..., Any] | None = None,
) -> tuple[dict[tuple[int, int], str], dict[str, Any], list[str]]:
    cap = max(0, int(max_auto_illustrations)) if auto_generate else 0
    used_ids: set[str] = set()
    used_keys: set[str] = set()
    slot_assignments: dict[tuple[int, int], str] = {}
    pending_slots: list[tuple[int, int, dict[str, Any]]] = []

    def _register_used(cid: str, asset_key: str = "") -> None:
        if cid:
            used_ids.add(cid)
            k = asset_key or style_assets.normalize_illustration_key(cid)
            if k:
                used_keys.add(k)

    def _try_match_slot(b: dict[str, Any], slot_no: int, extra_excl: set[str]) -> None:
        bidx = int(b["beat_idx"])
        excl_keys = set(used_keys) | {k for ex in extra_excl if (k := style_assets.normalize_illustration_key(ex))}
        matched = style_assets.match_illustration_for_beat(
            str(b.get("text") or ""),
            str(b.get("intent") or ""),
            exclude_ids=used_ids | extra_excl,
            exclude_keys=excl_keys,
            strict_exclude=True,
            manifest=manifest,
        )
        score = float(matched.get("score", 0.0)) if isinstance(matched, dict) else 0.0
        if (matched is None or score < min_score) and cap > 0 and len(pending_slots) < cap:
            pending_slots.append((bidx, slot_no, b))
            return
        if matched is not None:
            cid = str(matched["id"])
            _register_used(cid, str(matched.get("asset_key") or ""))
            slot_assignments[(bidx, slot_no)] = cid
            return
        slot_assignments[(bidx, slot_no)] = ""

    for b in beats:
        if str(b.get("kind") or "") != "mg":
            continue
        tid = str(b.get("template_id") or "")
        if not tid.startswith("ED_L"):
            continue
        bidx = int(b["beat_idx"])
        _try_match_slot(b, 0, set())
        if tid == "ED_L12_DualPropAct":
            first_id = slot_assignments.get((bidx, 0))
            _try_match_slot(b, 1, {first_id} if first_id else set())

    auto_generated_ids: list[str] = []
    if pending_slots:
        specs: list[dict[str, Any]] = []
        slot_to_spec_id: dict[tuple[int, int], str] = {}
        seen_spec_ids: set[str] = set(used_ids)
        for bidx, slot_no, b in pending_slots:
            spec = _draft_illustration_spec(b, use_llm=use_llm, chat_fn=chat_fn)
            base_id = str(spec["id"])
            cand_id = base_id
            suffix_idx = 0
            while cand_id in seen_spec_ids:
                suffix_idx += 1
                cand_id = f"{base_id}_{chr(ord('a') + (suffix_idx % 26))}"
            if cand_id != base_id:
                spec = {**spec, "id": cand_id, "file": f"{cand_id}.png"}
            seen_spec_ids.add(cand_id)
            specs.append(spec)
            slot_to_spec_id[(bidx, slot_no)] = cand_id

        res = style_assets.ensure_bespoke_illustrations(specs, max_workers=2)
        if res.get("failed"):
            logging.warning("[m06] 批量自动补图部分失败: %s", res.get("failed"))
        manifest = style_assets.load_manifest()
        generated_set = set(res.get("generated") or [])
        manifest_ids = {str(it.get("id")) for it in manifest.get("items", []) if isinstance(it, dict)}

        for bidx, slot_no, b in pending_slots:
            sid = slot_to_spec_id[(bidx, slot_no)]
            skey = style_assets.normalize_illustration_key(sid)
            if (sid in generated_set or sid in manifest_ids) and sid not in used_ids and skey not in used_keys:
                slot_assignments[(bidx, slot_no)] = sid
                _register_used(sid, skey)
                if sid in generated_set:
                    auto_generated_ids.append(sid)
            else:
                matched = style_assets.match_illustration_for_beat(
                    str(b.get("text") or ""),
                    str(b.get("intent") or ""),
                    exclude_ids=used_ids,
                    exclude_keys=used_keys,
                    strict_exclude=True,
                    manifest=manifest,
                )
                if matched is not None:
                    cid = str(matched["id"])
                    _register_used(cid, str(matched.get("asset_key") or ""))
                    slot_assignments[(bidx, slot_no)] = cid
                else:
                    slot_assignments[(bidx, slot_no)] = ""

    return slot_assignments, manifest, auto_generated_ids
