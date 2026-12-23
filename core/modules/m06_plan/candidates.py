"""Step 6.3: Candidate retrieval per beat (B-roll top-5, MG top-5, A-roll full).

- B-roll: LLM semantic matching of beat (text, intent) against every eligible
  B-roll segment's (desc, visible, motion, credit), NEVER round-robin.
  Also enforces duration fit (`seg_dur >= beat_dur - 0.04`) and centers
  `[src_in, src_out]` around `best_moment_s`.
- MG: beat_type match + required data match + duration fit + lexical/semantic
  affinity (adapted from `_skills/huajiao-studio/scripts/fredtalk_bridge.py`
  `select_component_for_slot`).
- A-roll full: always included as a candidate, scored by emphasis/punchline.
"""
from __future__ import annotations

import hashlib
import json
import re
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from shared.copy_rules import (
    DOMAIN_GATED_FREDTALK,
    HARDCODED_UNSAFE_FREDTALK,
    check_fredtalk_domain_gate,
)
from shared.llm import chat_json

_RE_TOKEN = re.compile(r"[\u4e00-\u9fff]|[A-Za-z0-9]+")

# 方案 A 精选数据/图表/对比/终端类 FredTalk 组件
# 注意：T18c-ProductPage-3x4 因组件源码硬编码 https://clipflow.app 与假 SaaS 定价卡且不接受全字段 props，已永久封禁移出。
CURATED_DATA_FREDTALK_15: frozenset[str] = frozenset({
    "T20o-StatSlam-3x4",
    "T14e-StatTriplet-3x4",
    "T14a-ABTimeRace-3x4",
    "T14b-SpecLand-3x4",
    "T14c-PriceLand-3x4",
    "T14d-ValueShift-3x4",
    "T14f-Gauge-3x4",
    "T15a-ScoreBars-3x4",
    "T15d-CostLedger-3x4",
    "T15e-TrendLine-3x4",
    "T15f-DonutShare-3x4",
    "T15i-PlanTable-3x4",
    "T17b-TerminalRun-3x4",
    "T18d-RepoCard-3x4",
})


def _tokens(text: str) -> set[str]:
    return {t.lower() for t in _RE_TOKEN.findall(text or "") if t.strip()}


def compute_broll_window(seg: dict[str, Any], beat_dur: float) -> tuple[float, float] | None:
    """Compute [src_in, src_out] inside [start_s, end_s] centered on best_moment_s."""
    s0 = float(seg["start_s"])
    s1 = float(seg["end_s"])
    avail = s1 - s0
    if avail + 0.04 < beat_dur:
        return None
    dur = min(beat_dur, avail)
    best_m = float(seg.get("best_moment_s", (s0 + s1) / 2.0))
    src_in = best_m - dur / 2.0
    if src_in < s0:
        src_in = s0
    if src_in + dur > s1:
        src_in = max(s0, s1 - dur)
    src_out = min(s1, src_in + dur)
    if src_out <= src_in:
        return None
    return (round(src_in, 3), round(src_out, 3))


def flatten_inventory(inventory: dict[str, Any]) -> list[dict[str, Any]]:
    """Flatten inventory sources -> list of segment dicts with source metadata."""
    out: list[dict[str, Any]] = []
    for src in inventory.get("sources", []):
        for seg in src.get("segments", []):
            entry = dict(seg)
            entry["source_id"] = src["source_id"]
            entry["path"] = src["path"]
            entry["credit"] = src.get("credit", "")
            entry["width"] = int(src.get("width", 1920))
            entry["height"] = int(src.get("height", 1080))
            entry["seg_duration_s"] = round(float(seg["end_s"]) - float(seg["start_s"]), 3)
            out.append(entry)
    return out


def _llm_score_broll_for_beats(
    beats: list[dict[str, Any]],
    all_segs: list[dict[str, Any]],
) -> dict[int, dict[str, tuple[float, str]]]:
    """Use LLM in batches to semantically match beats against B-roll descriptions."""
    seg_catalog = [
        {
            "seg_id": g["seg_id"],
            "dur": g["seg_duration_s"],
            "desc": g["desc"],
            "visible": g.get("visible", []),
            "motion": g.get("motion", ""),
        }
        for g in all_segs
    ]
    results: dict[int, dict[str, tuple[float, str]]] = {b["beat_idx"]: {} for b in beats}

    batch_size = 15
    batches = [beats[start:start + batch_size] for start in range(0, len(beats), batch_size)]

    def _run_batch(batch: list[dict[str, Any]]) -> list[dict[str, Any]]:
        beat_items = [
            {
                "beat_idx": b["beat_idx"],
                "dur": b["duration_s"],
                "text": b["text"],
                "intent": b["intent"],
                "beat_type": b["beat_type"],
            }
            for b in batch
        ]
        prompt = (
            "你是短视频画面匹配导演。请根据每个口播节拍的口播文本和 intent，"
            "从下面 B-roll 镜头说明书中，为每一拍挑选语义最匹配的 5 个候选镜头（只挑 dur >= 该拍 dur - 0.04 的镜头），"
            "并给出 0–10 的画面对应分和一句简短理由（<=18字）。\n"
            "注意：严格看镜头 desc 和 visible 内容是否与口播画面对应，只有真实对应才给 8–10 分，绝对不要按顺序轮换。\n\n"
            f"B-roll 镜头库：\n{json.dumps(seg_catalog, ensure_ascii=False)}\n\n"
            f"口播节拍：\n{json.dumps(beat_items, ensure_ascii=False)}\n\n"
            '只输出紧凑 JSON：{"matches":[{"beat_idx":0,"candidates":[{"seg_id":"S01_001","score":8.5,"reason":"..."}]}]}'
        )
        resp = chat_json(prompt, tier="fast", timeout=60)
        return resp.get("matches", []) if isinstance(resp, dict) else []

    batch_matches: list[list[dict[str, Any]]]
    if len(batches) <= 1:
        batch_matches = [_run_batch(b) for b in batches]
    else:
        with ThreadPoolExecutor(max_workers=min(3, len(batches))) as ex:
            batch_matches = list(ex.map(_run_batch, batches))

    for matches in batch_matches:
        for m in matches:
            if not isinstance(m, dict):
                continue
            bidx = int(m.get("beat_idx", -1))
            if bidx not in results:
                continue
            for cand in m.get("candidates", []) or []:
                if not isinstance(cand, dict):
                    continue
                sid = str(cand.get("seg_id", ""))
                if not sid:
                    raise ValueError("LLM B-roll 匹配结果存在缺少 seg_id 的候选")
                if "score" not in cand:
                    raise ValueError(f"LLM B-roll 匹配候选 {sid} 缺少 score")
                sc = float(cand["score"])
                rsn = str(cand.get("reason", "")).strip()
                results[bidx][sid] = (max(0.0, min(10.0, sc)), rsn)
    return results


def _lexical_broll_score(beat: dict[str, Any], seg: dict[str, Any]) -> float:
    """Fallback/tie-breaker lexical overlap score in [0, 10]."""
    q = _tokens(beat["text"] + " " + beat["intent"] + " " + " ".join(beat.get("onscreen_data") or []))
    d = _tokens(seg["desc"] + " " + " ".join(seg.get("visible") or []) + " " + seg.get("credit", ""))
    if not q or not d:
        return 3.0
    overlap = len(q & d)
    ratio = overlap / max(4, min(len(q), len(d)))
    qual = float(seg.get("quality", 0.85))
    sub_penalty = 0.4 if seg.get("has_burned_subs") else 0.0
    return round(min(9.0, 2.5 + ratio * 7.5 + qual * 0.8 - sub_penalty), 3)


_BROLL_ADMIT_MIN = 6.5


_RE_SUBJECT_TOKEN = re.compile(r"\b[A-Za-z][A-Za-z0-9._-]{3,28}\b")
_GENERIC_SUBJECT_STOPWORDS: frozenset[str] = frozenset({
    "github", "gitlab", "webui", "http", "https", "python", "windows", "macos", "linux",
    "docker", "video", "audio", "demo", "live", "rest", "api", "asmr", "mp4", "broll",
    "b-roll", "json", "html", "css", "javascript", "typescript", "youtube", "source",
    "credit", "screen", "camera", "model", "agent", "data", "tool", "tools", "open",
})


def _source_subject(seg: dict[str, Any]) -> str:
    """动态提取镜头所属的专有产品/实体主体；无明显专名则返回 'general'。"""
    blob = " ".join([
        str(seg.get("credit") or ""),
        str(seg.get("desc") or ""),
        " ".join(str(v) for v in (seg.get("visible") or [])),
    ])
    hits: list[str] = []
    for m in _RE_SUBJECT_TOKEN.findall(blob):
        low = m.lower()
        compact = re.sub(r"[^a-z0-9]", "", low)
        if len(compact) < 4 or low in _GENERIC_SUBJECT_STOPWORDS or compact in _GENERIC_SUBJECT_STOPWORDS:
            continue
        hits.append(compact)
    if not hits:
        return "general"
    hits.sort(key=len, reverse=True)
    return hits[0]


def number_slot_blocked(text: str, fact_check_text: str = "") -> bool:
    """口播数字对不上台账，或属于未交代业务单位的悬空量级（如星标/无单位大数）时，不用数字槽。"""
    compact = re.sub(r"\s+", "", text or "")
    if not compact:
        return False
    # 未交代营收/业务语境的星标或粉丝量级词不进数字槽
    if re.search(r"\d+(?:\.\d+)?万(?:星|新|star)", compact, re.IGNORECASE):
        fc_low = (fact_check_text or "").lower()
        if not fc_low or ("星" not in fc_low and "star" not in fc_low):
            return True
    # 悬空「XX万」且无货币/营收/业务单位词，不进数字槽
    if re.search(r"\d+(?:\.\d+)?万(?![元美金块套单人台锅倍%个月年天小时分钟秒])", compact):
        if not any(
            k in compact
            for k in (
                "流水", "人民币", "营收", "收入", "利润", "成本", "预算",
                "订阅", "活跃", "用户", "销量", "样本", "估值", "市值",
            )
        ):
            return True
    if fact_check_text:
        allowed = {re.sub(r"[^0-9.]", "", n) for n in re.findall(r"\d+(?:\.\d+)?", fact_check_text)}
        for num in re.findall(r"\d+(?:\.\d+)?", compact):
            if len(num.replace(".", "")) >= 2 and num not in allowed:
                return True
    return False


def _score_mg_template(
    beat: dict[str, Any],
    tpl: dict[str, Any],
    fc_has_nums: bool,
    *,
    curated_only: bool = True,
    fact_check_text: str = "",
) -> tuple[float, str] | None:
    """Score MG template compatibility for a beat (adapted from fredtalk_bridge.select_component_for_slot)."""
    tid = str(tpl.get("id") or "")
    if tid in HARDCODED_UNSAFE_FREDTALK:
        return None
    if curated_only and tid.startswith("T") and tid not in CURATED_DATA_FREDTALK_15:
        return None
    # 强领域 FredTalk 组件（定价/账单/套餐/代码终端/仓库名片）必须命中当句口播关键词，禁止串题
    if tid in DOMAIN_GATED_FREDTALK:
        gate_err = check_fredtalk_domain_gate(tid, str(beat.get("text") or "") + " " + str(beat.get("intent") or ""))
        if gate_err:
            return None
    dur = beat["duration_s"]
    min_d = float(tpl.get("min_duration_s", 2.5))
    max_d = float(tpl.get("max_duration_s", 7.0))
    if not (min_d - 0.08 <= dur <= max_d + 0.08):
        return None
    if tpl.get("has_unsafe_numbers"):
        return None
    if tpl.get("uses_static_file"):
        # Avoid templates that expect external logos/images unless needed
        return None

    bt = beat["beat_type"]
    tpl_bts = tpl.get("beat_types") or []
    if bt not in tpl_bts:
        # Allow numeric beats to match hook/claim data templates if required_data == number
        if not (beat.get("has_digit") and tpl.get("required_data") == "number"):
            return None

    req_data = tpl.get("required_data", "concept")
    # If template requires numbers, beat must actually have numbers (and fact_check has numbers)
    if req_data == "number" and not (beat.get("has_digit") and fc_has_nums):
        return None
    if req_data == "number" and number_slot_blocked(str(beat.get("text") or ""), fact_check_text):
        return None

    score = 5.5
    if bt in tpl_bts:
        score += 1.5
        if tpl_bts and tpl_bts[0] == bt:
            score += 0.5

    # Strong boost when beat has digits and template showcases numbers/data
    if beat.get("has_digit") and req_data == "number":
        score += 2.2
    elif beat.get("has_digit"):
        score += 1.0
    elif bt in ("process", "demo", "transition"):
        # Non-numeric demo/process beats should strongly prefer real B-roll over generic concept MG
        score -= 2.0

    # Lexical affinity against summary, title, scene, keywords
    q_toks = _tokens(beat["text"] + " " + beat["intent"])
    t_text = " ".join([
        tpl.get("title", ""),
        tpl.get("scene", ""),
        tpl.get("summary", ""),
        " ".join(tpl.get("match_keywords") or []),
    ])
    t_toks = _tokens(t_text)
    overlap = len(q_toks & t_toks)
    score += min(1.8, overlap * 0.25)

    want_slots = int(beat.get("slot_count") or 0)
    have_slots = int(tpl.get("slot_count") or 0)
    if want_slots and have_slots:
        score -= min(1.6, abs(want_slots - have_slots) * 0.45)
    if beat.get("layout") and beat.get("layout") == tpl.get("layout"):
        score += 0.8

    # Duration comfort
    mid_d = (min_d + max_d) / 2.0
    score -= min(0.8, abs(dur - mid_d) * 0.15)

    # Deterministic small tie-breaker
    tie = int(hashlib.md5(f"{beat['beat_idx']}:{tpl['id']}".encode("utf-8")).hexdigest()[:4], 16) / 0xFFFF
    score = round(min(10.0, max(1.0, score + tie * 0.15)), 3)
    reason = f"MG模板「{tpl.get('title', tpl['id'])}」匹配{bt}节拍：{tpl.get('summary', '')[:30]}"
    return (score, reason)


def build_candidates(
    beats: list[dict[str, Any]],
    inventory: dict[str, Any],
    mg_index: dict[str, dict[str, Any]],
    *,
    fact_check_text: str = "",
    use_llm: bool = True,
    top_k_broll: int = 8,
    top_k_mg: int = 8,
    curated_only: bool = True,
) -> dict[int, list[dict[str, Any]]]:
    """Step 6.3: Return candidate list per beat_idx (B-roll + MG + aroll_full)."""
    all_segs = flatten_inventory(inventory)
    llm_scores = _llm_score_broll_for_beats(beats, all_segs) if use_llm else {b["beat_idx"]: {} for b in beats}
    fc_has_nums = bool(re.search(r"\d", fact_check_text))

    candidates_by_beat: dict[int, list[dict[str, Any]]] = {}

    for b in beats:
        bidx = b["beat_idx"]
        dur = b["duration_s"]
        cands: list[dict[str, Any]] = []

        # 1. B-roll：时长盖住拍长、主体已解锁、语义分够高才准入。不把低分镜头硬塞进来凑比例。
        allow = set(b.get("allow_subjects") or ["general"])
        broll_pool: list[tuple[float, dict[str, Any], tuple[float, float], str]] = []
        b_llm = llm_scores.get(bidx, {})
        for seg in all_segs:
            if _source_subject(seg) not in allow:
                continue
            win = compute_broll_window(seg, dur)
            if win is None:
                continue
            lex = _lexical_broll_score(b, seg)
            if seg["seg_id"] in b_llm:
                l_sc, l_rsn = b_llm[seg["seg_id"]]
                final_sc = round(0.75 * l_sc + 0.25 * lex + (0.2 if not seg.get("has_burned_subs") else -0.1), 3)
                reason = l_rsn
            else:
                final_sc = round(lex * 0.85, 3)
                reason = f"镜头「{seg['desc'][:26]}」与本拍口播语义相关"
            if not seg.get("action_complete", True):
                final_sc -= 2.5
            subj = _source_subject(seg)
            # 当期专名已经在这拍说出口，对应界面按主体准入。低分的无关镜头仍然不塞。
            if subj != "general" and subj in allow and final_sc < 7.2:
                final_sc = 7.2
                reason = f"{reason} 专名已说出口，界面按主体准入"
            if final_sc < _BROLL_ADMIT_MIN:
                continue
            broll_pool.append((final_sc, seg, win, reason))

        broll_pool.sort(key=lambda x: (-x[0], x[1]["seg_id"]))
        for sc, seg, (s_in, s_out), rsn in broll_pool[:top_k_broll]:
            cands.append({
                "cand_id": f"broll:{seg['seg_id']}",
                "kind": "broll",
                "score": sc,
                "reason": rsn,
                "source_id": seg["source_id"],
                "seg_id": seg["seg_id"],
                "src_in": s_in,
                "src_out": s_out,
                "path": seg["path"],
                "desc": seg["desc"],
                "subject": _source_subject(seg),
            })

        # 2. MG candidates
        mg_pool: list[tuple[float, dict[str, Any], str]] = []
        for tpl in mg_index.values():
            res = _score_mg_template(b, tpl, fc_has_nums, curated_only=curated_only, fact_check_text=fact_check_text)
            if res is None:
                continue
            sc, rsn = res
            mg_pool.append((sc, tpl, rsn))
        mg_pool.sort(key=lambda x: (-x[0], x[1]["id"]))
        b["mg_top3"] = [
            {"id": tpl["id"], "score": round(sc, 3), "title": tpl.get("title", tpl["id"])}
            for sc, tpl, _rsn in mg_pool[:3]
        ]
        for sc, tpl, rsn in mg_pool[:top_k_mg]:
            cands.append({
                "cand_id": f"mg:{tpl['id']}",
                "kind": "mg",
                "score": sc,
                "reason": rsn,
                "template_id": tpl["id"],
                "title": tpl.get("title", tpl["id"]),
            })

        # 3. A-roll full candidate (always present)
        aroll_sc = round(min(10.0, max(2.0, 3.0 + b.get("emphasis_score", 0.0) * 0.65)), 3)
        cands.append({
            "cand_id": "aroll_full",
            "kind": "aroll_full",
            "score": aroll_sc,
            "reason": f"真人全屏强调「{b['beat_type']}」高点情绪与观点直给",
        })

        candidates_by_beat[bidx] = cands

    return candidates_by_beat
