"""Step 6.1: Understand spoken script and segment sentences into 2.2–9.5s director beats.

Uses `shared.llm.chat_json` to read the entire script holistically and group
contiguous sentences into beats without splitting numbers, person names, or
product names. Deterministic post-processing guarantees:
  - exact timeline coverage [0.0, duration_s] with zero gaps/overlaps
  - every beat duration in [1.0, 8.0] seconds and average >= 2.5s
  - beat count stays compatible with available B-roll inventory size
  - >= 85% unique `intent` descriptions across all beats
"""
from __future__ import annotations

import json
import re
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from shared.llm import chat_json

BEAT_TYPES: tuple[str, ...] = (
    "claim",
    "number",
    "compare",
    "process",
    "example",
    "emotion",
    "punchline",
    "hook",
    "cta",
)

_RE_DIGIT = re.compile(r"\d")
_RE_UNSPLITTABLE = re.compile(r"第一.+第二|一是.+二是|要么.+要么|三条|三项|要不然.+要不然")
BEAT_MIN_S = 2.2
BEAT_MAX_S = 9.5

# 通用英文/专名 ASR 错字纠偏表。仅当目标词明确出现在当期口播稿或核查台账中才替换，时间戳不动。
_LEXICON_RULES: tuple[tuple[str, str, str], ...] = (
    ("Deepsec", "DeepSeek", "DeepSeek"),
    ("通知签问", "通义千问", "通义千问"),
    ("XLGPT", "ChatGPT", "ChatGPT"),
    ("Sripe", "Stripe", "Stripe"),
)

_RE_SUBJECT_TOKEN = re.compile(r"\b[A-Za-z][A-Za-z0-9._-]{3,28}\b")
_GENERIC_SUBJECT_STOPWORDS: frozenset[str] = frozenset({
    "github", "gitlab", "webui", "http", "https", "python", "windows", "macos", "linux",
    "docker", "video", "audio", "demo", "live", "rest", "api", "asmr", "mp4", "broll",
    "b-roll", "json", "html", "css", "javascript", "typescript", "youtube", "source",
    "credit", "screen", "camera", "model", "agent", "data", "tool", "tools", "open",
})


def _extract_subject_aliases(
    inventory: dict[str, Any] | None = None,
    fact_check_text: str = "",
) -> dict[str, str]:
    """从当期素材清单与事实台账动态提取专有主体词（规范化紧凑小写键 -> 原始显示名），零硬编码。"""
    subjects: dict[str, str] = {}
    blobs: list[str] = []
    if inventory:
        for src in inventory.get("sources") or []:
            blobs.append(str(src.get("credit") or ""))
            for seg in src.get("segments") or []:
                blobs.append(str(seg.get("desc") or ""))
                blobs.extend(str(v) for v in (seg.get("visible") or []))
    if fact_check_text:
        blobs.append(fact_check_text[:4000])
    for blob in blobs:
        for m in _RE_SUBJECT_TOKEN.findall(blob):
            low = m.lower()
            compact = re.sub(r"[^a-z0-9]", "", low)
            if len(compact) < 4 or low in _GENERIC_SUBJECT_STOPWORDS or compact in _GENERIC_SUBJECT_STOPWORDS:
                continue
            # Prefer longer/CamelCase casing or first seen
            subjects.setdefault(compact, compact)
    return subjects


def _match_subject_in_text(text: str, subjects: dict[str, str]) -> str:
    """在忽略空白与大小写的前提下，匹配文本中最长的当期专有主体词。"""
    if not text or not subjects:
        return ""
    compact = re.sub(r"\s+", "", text).lower()
    hits = [key for key in subjects if key in compact]
    if not hits:
        return ""
    hits.sort(key=len, reverse=True)
    return subjects[hits[0]]


def correct_spoken_lexicon(
    words_data: dict[str, Any],
    corpus: str,
    *,
    extra_rules: tuple[tuple[str, str, str], ...] | list[tuple[str, str, str]] | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """按当期台账/口播稿清洗 words.json 专名，保留 start/end。对不上的错字留空并记入报告。"""
    rules = list(_LEXICON_RULES)
    if extra_rules:
        rules.extend(extra_rules)
    applied: list[str] = []
    skipped: list[str] = []
    active: list[tuple[str, str]] = []
    for src, dst, needle in rules:
        if needle and needle in corpus:
            active.append((src, dst))
            applied.append(f"{src}→{dst}")
        else:
            skipped.append(f"{src}→{dst}（原文没有「{needle}」，未改）")

    def _apply(text: str) -> str:
        out = text
        for src, dst in active:
            out = out.replace(src, dst)
        return out

    words = []
    for raw_item in list(words_data.get("words") or []):
        item = dict(raw_item)
        item["w"] = _apply(str(item.get("w") or ""))
        words.append(item)

    sentences = []
    for sent in words_data.get("sentences") or []:
        s = dict(sent)
        s["text"] = _apply(str(s.get("text") or ""))
        sentences.append(s)

    cleaned = dict(words_data)
    cleaned["words"] = words
    cleaned["sentences"] = sentences
    return cleaned, {"applied": applied, "skipped": skipped}


def _compute_emphasis_score(
    start: float,
    end: float,
    beat_type: str,
    text: str,
    emphasis: list[dict[str, Any]],
    beat_idx: int,
    total_beats: int,
) -> float:
    """Score how well a beat fits a full-screen A-roll cutaway."""
    score = 0.0
    for em in emphasis:
        t = float(em.get("t", -1.0))
        if start <= t <= end:
            score = max(score, float(em.get("score", 0.5)) * 10.0)
    # Semantic/structural emphasis when emphasis peaks are sparse or absent
    if beat_type == "punchline":
        score += 7.5
    elif beat_type == "emotion":
        score += 7.0
    elif beat_type == "cta":
        score += 6.2
    elif beat_type == "hook" and beat_idx == 0:
        score += 4.5
    elif beat_type == "claim":
        score += 3.5

    if any(k in text for k in ("不值钱", "值钱的是", "执行力", "最有意思", "核心", "真相", "关键", "评论区", "我觉得")):
        score += 2.5
    # Slight preference for placing A-roll full in mid-late punchline/verdict zones rather than dry data reads
    if _RE_DIGIT.search(text):
        score -= 2.0
    if 0.65 <= (beat_idx / max(1, total_beats - 1)) <= 0.98:
        score += 1.0
    return round(score, 3)


def _merge_two_beats(a: dict[str, Any], b: dict[str, Any]) -> dict[str, Any]:
    sids = list(a["sentence_ids"]) + list(b["sentence_ids"])
    text = a["text"] + b["text"]
    # Prefer numeric/compare/process/punchline beat_type when merging
    prio = {"number": 5, "compare": 4, "process": 4, "punchline": 4, "hook": 3, "cta": 3, "example": 2, "emotion": 2, "claim": 1}
    bt = a["beat_type"] if prio.get(a["beat_type"], 0) >= prio.get(b["beat_type"], 0) else b["beat_type"]
    intent = a["intent"] if len(a["intent"]) >= len(b["intent"]) else b["intent"]
    data = list(dict.fromkeys(list(a.get("onscreen_data") or []) + list(b.get("onscreen_data") or [])))
    return {
        "sentence_ids": sids,
        "start": a["start"],
        "end": b["end"],
        "text": text,
        "beat_type": bt,
        "intent": intent,
        "onscreen_data": data,
    }


def _snap_beat_boundaries(bs: list[dict[str, Any]], duration_s: float) -> None:
    if not bs:
        return
    bs[0]["start"] = 0.0
    for i in range(len(bs) - 1):
        mid = round(float(bs[i]["end"]), 3)
        bs[i]["end"] = mid
        bs[i + 1]["start"] = mid
    bs[-1]["end"] = round(float(duration_s), 3)


def _split_overlong_beats(
    cleaned: list[dict[str, Any]],
    sent_by_id: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    split_out: list[dict[str, Any]] = []
    for b in cleaned:
        dur = b["end"] - b["start"]
        if dur <= BEAT_MAX_S or len(b["sentence_ids"]) <= 1:
            split_out.append(b)
            continue
        if _RE_UNSPLITTABLE.search(b["text"]) and dur <= BEAT_MAX_S:
            split_out.append(b)
            continue
        cur_sids: list[str] = []
        for sid in b["sentence_ids"]:
            cur_sids.append(sid)
            c_start = float(sent_by_id[cur_sids[0]]["start"])
            c_end = float(sent_by_id[cur_sids[-1]]["end"])
            if (c_end - c_start) >= 3.5:
                ctext = "".join(sent_by_id[x]["text"] for x in cur_sids)
                split_out.append({
                    "sentence_ids": list(cur_sids),
                    "start": c_start,
                    "end": c_end,
                    "text": ctext,
                    "beat_type": "number" if _RE_DIGIT.search(ctext) else b["beat_type"],
                    "intent": f"{b['intent']}（{ctext[:12]}）",
                    "onscreen_data": list(b.get("onscreen_data") or []),
                })
                cur_sids = []
        if cur_sids:
            c_start = float(sent_by_id[cur_sids[0]]["start"])
            c_end = float(sent_by_id[cur_sids[-1]]["end"])
            ctext = "".join(sent_by_id[x]["text"] for x in cur_sids)
            split_out.append({
                "sentence_ids": list(cur_sids),
                "start": c_start,
                "end": c_end,
                "text": ctext,
                "beat_type": "number" if _RE_DIGIT.search(ctext) else b["beat_type"],
                "intent": f"{b['intent']}（{ctext[:12]}）",
                "onscreen_data": list(b.get("onscreen_data") or []),
            })
    return split_out


def _merge_short_and_dense_beats(
    cleaned: list[dict[str, Any]],
    duration_s: float,
    max_beats: int,
) -> list[dict[str, Any]]:
    changed = True
    while changed and len(cleaned) > 1:
        changed = False
        for i, b in enumerate(cleaned):
            if (b["end"] - b["start"]) < BEAT_MIN_S:
                left_dur = (b["end"] - cleaned[i - 1]["start"]) if i > 0 else 999.0
                right_dur = (cleaned[i + 1]["end"] - b["start"]) if i + 1 < len(cleaned) else 999.0
                if left_dur <= right_dur and i > 0:
                    cleaned[i - 1] = _merge_two_beats(cleaned[i - 1], b)
                    cleaned.pop(i)
                    changed = True
                    break
                if i + 1 < len(cleaned):
                    cleaned[i] = _merge_two_beats(b, cleaned[i + 1])
                    cleaned.pop(i + 1)
                    changed = True
                    break
        _snap_beat_boundaries(cleaned, duration_s)

    while len(cleaned) > 8 and (len(cleaned) > max_beats or (duration_s / len(cleaned)) < 2.75):
        best_i = -1
        best_dur = 999.0
        for i in range(len(cleaned) - 1):
            merged_dur = cleaned[i + 1]["end"] - cleaned[i]["start"]
            if merged_dur <= BEAT_MAX_S and merged_dur < best_dur:
                penalty = 0.8 if (_RE_DIGIT.search(cleaned[i]["text"]) and _RE_DIGIT.search(cleaned[i + 1]["text"])) else 0.0
                if merged_dur + penalty < best_dur:
                    best_dur = merged_dur + penalty
                    best_i = i
        if best_i < 0:
            break
        cleaned[best_i] = _merge_two_beats(cleaned[best_i], cleaned[best_i + 1])
        cleaned.pop(best_i + 1)
        _snap_beat_boundaries(cleaned, duration_s)
    return cleaned


def _normalize_beats(
    raw_beats: list[dict[str, Any]],
    sentences: list[dict[str, Any]],
    duration_s: float,
    max_beats: int,
) -> list[dict[str, Any]]:
    """Repair LLM beat groupings to guarantee exact sentence coverage and duration bounds."""
    sent_by_id = {s["sid"]: s for s in sentences}
    sent_order = [s["sid"] for s in sentences]
    sid_to_pos = {sid: idx for idx, sid in enumerate(sent_order)}

    # 1. Reconstruct strictly ordered, non-overlapping sentence groups covering all sentences
    assigned: set[str] = set()
    cleaned: list[dict[str, Any]] = []
    for rb in raw_beats:
        sids = [sid for sid in (rb.get("sentence_ids") or []) if sid in sent_by_id and sid not in assigned]
        if not sids:
            continue
        sids.sort(key=lambda sid: sid_to_pos[sid])
        # Ensure contiguous range
        p0, p1 = sid_to_pos[sids[0]], sid_to_pos[sids[-1]]
        contig = [sent_order[p] for p in range(p0, p1 + 1) if sent_order[p] not in assigned]
        if not contig:
            continue
        for sid in contig:
            assigned.add(sid)
        bt = str(rb.get("beat_type", "claim")).strip().lower()
        if bt not in BEAT_TYPES:
            bt = "claim"
        intent = str(rb.get("intent", "")).strip()
        text = "".join(sent_by_id[sid]["text"] for sid in contig)
        if len(intent) < 4:
            intent = f"展示与「{text[:18]}」对应的直观画面"
        cleaned.append({
            "sentence_ids": contig,
            "start": float(sent_by_id[contig[0]]["start"]),
            "end": float(sent_by_id[contig[-1]]["end"]),
            "text": text,
            "beat_type": bt,
            "intent": intent,
            "onscreen_data": [str(x) for x in (rb.get("onscreen_data") or []) if str(x).strip()],
        })

    # Attach any missing sentences to nearest beat or create beat
    missing = [sid for sid in sent_order if sid not in assigned]
    if missing:
        for sid in missing:
            s = sent_by_id[sid]
            pos = sid_to_pos[sid]
            placed = False
            for b in cleaned:
                b_last = sid_to_pos[b["sentence_ids"][-1]]
                if b_last == pos - 1 and (float(s["end"]) - b["start"]) <= BEAT_MAX_S:
                    b["sentence_ids"].append(sid)
                    b["end"] = float(s["end"])
                    b["text"] += s["text"]
                    placed = True
                    break
            if not placed:
                cleaned.append({
                    "sentence_ids": [sid],
                    "start": float(s["start"]),
                    "end": float(s["end"]),
                    "text": s["text"],
                    "beat_type": "number" if _RE_DIGIT.search(s["text"]) else "claim",
                    "intent": f"展示「{s['text'][:18]}」对应的画面证据",
                    "onscreen_data": re.findall(r"\d+(?:\.\d+)?[%万亿倍美金元分钟秒]*", s["text"]),
                })

    cleaned.sort(key=lambda b: sid_to_pos[b["sentence_ids"][0]])

    _snap_beat_boundaries(cleaned, duration_s)
    cleaned = _split_overlong_beats(cleaned, sent_by_id)
    _snap_beat_boundaries(cleaned, duration_s)
    cleaned = _merge_short_and_dense_beats(cleaned, duration_s, max_beats)

    # 6. Guarantee >= 85% unique intents
    seen_intents: set[str] = set()
    for idx, b in enumerate(cleaned):
        intent = b["intent"].strip()
        if len(intent) < 4:
            intent = f"呈现「{b['text'][:16]}」的对应画面"
        if intent in seen_intents:
            snippet = b["text"][:14].strip()
            intent = f"{intent}·聚焦「{snippet}」"
            if intent in seen_intents:
                intent = f"{intent}（第{idx + 1}拍）"
        seen_intents.add(intent)
        b["intent"] = intent

    return cleaned


def _is_audience_or_close(text: str) -> bool:
    return any(k in text for k in ("评论区", "点赞", "收藏", "关注", "总结", "核心判断", "关键结论", "执行力"))


def _infer_layout(beat_type: str, text: str) -> str:
    if beat_type == "compare" or any(k in text for k in ("对比", "不如", "而不是")):
        return "compare"
    if beat_type == "number":
        return "stat"
    if beat_type == "process" or any(k in text for k in ("然后", "流程", "点下")):
        return "process"
    if any(k in text for k in ("两条", "三项", "第一", "一是")):
        return "list"
    return "concept"


def _infer_slots(text: str) -> int:
    if text.count("、") >= 2 or "三条" in text or "三项" in text:
        return 3
    if any(k in text for k in ("两条", "两个", "对比", "和你")):
        return 2
    return 1


def _source_cap_s(
    inventory: dict[str, Any],
    subjects: dict[str, str] | None = None,
) -> dict[str, float]:
    """Longest source duration that can legally cover a dynamically extracted product/entity beat."""
    subj_map = subjects if subjects is not None else _extract_subject_aliases(inventory)
    caps: dict[str, float] = {k: 0.0 for k in subj_map.values()}
    for src in inventory.get("sources") or []:
        blob = " ".join([
            str(src.get("credit") or ""),
            " ".join(str(seg.get("desc") or "") for seg in (src.get("segments") or [])),
        ])
        dur = float(src.get("duration_s") or 0.0)
        compact = re.sub(r"\s+", "", blob).lower()
        for key, label in subj_map.items():
            if key in compact:
                caps[label] = max(caps.get(label, 0.0), dur)
    return caps


def _rebuild_beat(
    template: dict[str, Any],
    sids: list[str],
    start: float,
    end: float,
    sent_by_id: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    text = "".join(str(sent_by_id[sid]["text"]) for sid in sids)
    return {
        "sentence_ids": list(sids),
        "start": round(float(start), 3),
        "end": round(float(end), 3),
        "text": text,
        "beat_type": template.get("beat_type") or "claim",
        "intent": str(template.get("intent") or "")[:40],
        "onscreen_data": list(template.get("onscreen_data") or []),
    }


def _isolate_product_name_beats(
    beats: list[dict[str, Any]],
    sentences: list[dict[str, Any]],
    inventory: dict[str, Any],
    *,
    fact_check_text: str = "",
) -> list[dict[str, Any]]:
    """当期专名/产品名那一句单独成拍，只要合并后长过所有能用的界面素材。

    名字说出口的那一句必须短到素材盖得住，界面才能落在这一句上。
    名字前面的因果句留在一起，不把界面提前放到还没说出名的句子上。
    """
    sent_by_id = {s["sid"]: s for s in sentences}
    subjects = _extract_subject_aliases(inventory, fact_check_text)
    caps = _source_cap_s(inventory, subjects)
    out: list[dict[str, Any]] = []
    for b in beats:
        text = str(b.get("text") or "")
        product = _match_subject_in_text(text, subjects)
        sids = [sid for sid in (b.get("sentence_ids") or []) if sid in sent_by_id]
        cap = caps.get(product, 0.0) if product else 0.0
        dur = float(b["end"]) - float(b["start"])
        if not product or cap <= 0 or dur <= cap + 0.05 or len(sids) <= 1:
            out.append(b)
            continue
        name_i = next(
            (i for i, sid in enumerate(sids) if product in re.sub(r"\s+", "", str(sent_by_id[sid]["text"])).lower()),
            -1,
        )
        if name_i < 0:
            out.append(b)
            continue
        before = sids[:name_i]
        name = [sids[name_i]]
        after = sids[name_i + 1:]
        name_start = float(sent_by_id[name[0]]["start"])
        after_start = float(sent_by_id[after[0]]["start"]) if after else float(b["end"])
        groups: list[tuple[list[str], float, float]] = []
        if before:
            groups.append((before, float(b["start"]), name_start))
        groups.append((name, name_start if before else float(b["start"]), after_start))
        if after:
            groups.append((after, after_start, float(b["end"])))
        # 短于 2.2 秒的碎片并回产品名那一拍，但并完仍必须盖得住。
        name_pos = 1 if before else 0
        changed = True
        while changed:
            changed = False
            for i, (g, gs, ge) in enumerate(list(groups)):
                if i == name_pos or (ge - gs) >= BEAT_MIN_S:
                    continue
                host = name_pos if abs(i - name_pos) == 1 else None
                if host is None:
                    continue
                hs, he = groups[host][1], groups[host][2]
                if (max(ge, he) - min(gs, hs)) > cap + 0.05:
                    continue
                merged_ids = (g + groups[host][0]) if i < host else (groups[host][0] + g)
                groups[host] = (merged_ids, min(gs, hs), max(ge, he))
                del groups[i]
                name_pos = host if i > host else host - 1
                changed = True
                break
        if any((ge - gs) < BEAT_MIN_S - 0.05 for _g, gs, ge in groups):
            out.append(b)
            continue
        name_g = groups[name_pos]
        if (name_g[2] - name_g[1]) > cap + 0.05:
            out.append(b)
            continue
        for g, gs, ge in groups:
            out.append(_rebuild_beat(b, g, gs, ge, sent_by_id))
        print(
            f"[m06] 产品名单独成拍 {product} {dur:.2f}s>{cap:.2f}s → "
            + " / ".join(f"{ge - gs:.2f}s" for _g, gs, ge in groups),
            flush=True,
        )
    return out


def annotate_director_contract(
    beats: list[dict[str, Any]],
    *,
    inventory: dict[str, Any] | None = None,
    fact_check_text: str = "",
) -> list[dict[str, Any]]:
    """每拍先写导演合同：章节、认知动作、主体、版式槽位、跨拍延续。专名说出口之前不解锁对应界面。"""
    subjects = _extract_subject_aliases(inventory, fact_check_text)
    active = "general"
    for idx, b in enumerate(beats):
        text = str(b.get("text") or "")
        hit_subj = _match_subject_in_text(text, subjects)
        if hit_subj:
            active = hit_subj
        if _is_audience_or_close(text) and not hit_subj:
            subject = "audience"
            allow = ["general"]
            active = "general"
        elif active != "general":
            subject = active
            allow = [active, "general"]
        else:
            subject = "general"
            allow = ["general"]
        layout = _infer_layout(str(b.get("beat_type") or "claim"), text)
        slots = _infer_slots(text)
        chapter = f"拍{idx + 1}"
        carry = beats[idx - 1].get("subject") if idx else ""
        b["subject"] = subject
        b["allow_subjects"] = allow
        b["layout"] = layout
        b["slot_count"] = slots
        b["chapter"] = chapter
        b["carry"] = carry or ""
        intent = str(b.get("intent") or "").strip()
        b["intent"] = f"{chapter}·{b.get('beat_type', 'claim')}·{subject}·{layout}×{slots} {intent}"[:80]
    return beats


def segment_script_into_beats(
    words_data: dict[str, Any],
    *,
    broll_count: int = 30,
    fact_check_text: str = "",
    inventory: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Step 6.1: Use LLM to understand full script and group sentences into 2–5s beats."""
    sentences = words_data["sentences"]
    duration_s = float(words_data["duration_s"])
    emphasis = words_data.get("emphasis") or []

    # Keep total beats calm (avg ~4.8s) and well below broll_count so solver never scrapes weak B-rolls
    max_beats = max(10, min(int(duration_s / 3.2), max(12, broll_count - 1)))
    target_beats = max(8, min(max_beats - 1, int(round(duration_s / 4.8))))

    # Normal scripts (<=60 sentences) go in 1 LLM call; longer scripts run chunks concurrently
    chunk_size = 55 if len(sentences) > 60 else len(sentences)
    chunks = [sentences[i:i + chunk_size] for i in range(0, len(sentences), chunk_size)]

    def _seg_chunk(args: tuple[int, list[dict[str, Any]]]) -> list[dict[str, Any]]:
        ci, ch = args
        ch_target = max(4, int(round(target_beats * len(ch) / max(1, len(sentences)))))
        sent_lines = [f"{s['sid']} {s['text']}" for s in ch]
        prompt = (
            f"你是短视频视觉导演。请把下面口播逐句（第{ci + 1}/{len(chunks)}段）按原顺序连续分成约 {ch_target} 拍（每拍2.2-9.5秒，数字/人名/产品名不拆开，并列对策、三项能力和同一因果句不要从中间切开）。\n"
            f"每拍标 beat_type（只能选 {list(BEAT_TYPES)}）、intent（<=16字，具体说明画面看什么且各拍不重复）、onscreen_data（数字/对比/步骤数组）。\n"
            + "\n".join(sent_lines)
            + '\n只输出紧凑 JSON：{"beats":[{"sentence_ids":["C01"],"beat_type":"hook","intent":"...","onscreen_data":[]}]}'
        )
        resp = chat_json(prompt, tier="fast", timeout=60)
        part = resp.get("beats", []) if isinstance(resp, dict) else (resp if isinstance(resp, list) else [])
        if not part:
            raise ValueError(f"Step 6.1 分拍 LLM 第 {ci + 1}/{len(chunks)} 段返回空列表，拒绝机械切拍兜底")
        return part

    raw_beats: list[dict[str, Any]] = []
    if len(chunks) == 1:
        raw_beats.extend(_seg_chunk((0, chunks[0])))
    else:
        with ThreadPoolExecutor(max_workers=min(3, len(chunks))) as ex:
            for part in ex.map(_seg_chunk, enumerate(chunks)):
                raw_beats.extend(part)

    beats = _normalize_beats(raw_beats, sentences, duration_s, max_beats=max_beats)
    if inventory:
        beats = _isolate_product_name_beats(beats, sentences, inventory, fact_check_text=fact_check_text)
    total = len(beats)
    for idx, b in enumerate(beats):
        b["beat_idx"] = idx
        b["duration_s"] = round(b["end"] - b["start"], 3)
        b["num_sentence_count"] = sum(
            1 for sid in b["sentence_ids"]
            if _RE_DIGIT.search(next(s["text"] for s in sentences if s["sid"] == sid))
        )
        b["has_digit"] = b["num_sentence_count"] > 0
        b["emphasis_score"] = _compute_emphasis_score(
            b["start"], b["end"], b["beat_type"], b["text"], emphasis, idx, total
        )
    return annotate_director_contract(beats, inventory=inventory, fact_check_text=fact_check_text)
