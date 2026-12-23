"""M01 选题 — Step 1.3 (5 维打分 + 赛道判断 + LLM 提炼核心主线与红线清洗)。

旧代码出处声明（已复制到本模块并按 v8 契约重构，禁止 import 旧目录）：
- _skills/huajiao-studio/scripts/step2_scoring.py:
  - SPICY_ARCHETYPE_RULES, BLAND_TUTORIAL_SIGNALS, MASS_PAIN_SIGNALS,
    VISUAL_SPECTACLE_SIGNALS, DELIVERABLE_SIGNALS, SOCIAL_CURRENCY_SIGNALS,
    KARL_KA_SIGNALS, KARL_KB_SIGNALS, KARL_KC_SIGNALS
  - score_candidate_card (按 v8 规范改写为每维 0–10 分)
  - route_track (按 topic.schema.json 枚举收口为 karl / sevenjoey)
"""
from __future__ import annotations

import json
import re
from typing import Any

from shared import llm, redlines

DIMENSIONS: tuple[tuple[str, str], ...] = (
    ("mass_relevance", "大众体感半径"),
    ("visual_ceiling", "0–3 秒视觉上限"),
    ("deliverable_value", "可抄交付含金量"),
    ("reversal_density", "天然反转密度"),
    ("social_currency", "社交货币"),
)

TRACK_LABELS: dict[str, str] = {
    "karl": "karl 快节奏实测",
    "sevenjoey": "sevenjoey 故事拆解",
}

# Ported from step2_scoring.py
SPICY_ARCHETYPE_RULES: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    (
        "public_execution_pk",
        "公开处刑 / 同台打脸",
        ("对比", "横测", "盲测", "pk", "打脸", "实测对比", "吊打", "同题", "多模型", "翻车", "红灯", "arena", "benchmark", "tops"),
    ),
    (
        "price_zero_crash",
        "价格或门槛归零暴击",
        ("0成本", "零成本", "免费", "平替", "不用买", "省下", "归零", "降价", "开源平替", "几分钟跑通", "白嫖", "open source", "开源", "mrr", "solo"),
    ),
    (
        "extreme_counterintuitive_lab",
        "极限反常识实验",
        ("极限", "邪修", "赌局", "反常识", "离谱实验", "逆向", "暴力", "挑战", "硬核实测", "24小时", "黑客", "faceless"),
    ),
    (
        "48h_spectacle_reveal",
        "48h前沿奇观掀底牌",
        ("刚刚发布", "新发布", "炸裂", "演示", "demo", "仿生", "3d", "动效", "开源", "首发", "突破", "底牌", "奇观", "release", "launch", "new", "model"),
    ),
)

BLAND_TUTORIAL_SIGNALS = (
    "入门介绍", "基础功能介绍", "使用说明", "官方说明书", "常规更新日志", "安装步骤一览", "单工具介绍",
)

MASS_PAIN_SIGNALS = (
    "零成本", "0成本", "免费", "平替", "省钱", "省时", "早下班", "效率", "小白", "不用学",
    "不用买", "普通电脑", "笔记本", "审美", "质感", "视频", "video", "动效", "工作流", "提示词",
    "prompt", "skill", "agent", "开源", "open source", "实测", "对比", "翻车", "避坑", "3d",
    "短剧", "mrr", "solo", "founder", "benchmark", "gemini", "claude", "generator", "tool",
)

VISUAL_SPECTACLE_SIGNALS = (
    "3d", "动效", "视频", "video", "渲染", "动画", "前后对比", "对比", "盲测", "同台", "pk",
    "blender", "demo", "界面", "ui", "特效", "游戏", "实拍", "线稿", "成片", "benchmark", "faceless",
)

DELIVERABLE_SIGNALS = (
    "github", "开源", "open source", "仓库", "repo", "stars", "提示词", "prompt", "skill",
    "模板", "配置", "sop", "参数", "平替", "清单", "工作流", "教程", "代码", "工具", "tool", "generator",
)

SOCIAL_CURRENCY_SIGNALS = (
    "打脸", "翻车", "反常识", "离谱", "千万", "归零", "公开处刑", "盲测", "免费", "solo",
    "替代", "秒杀", "揭秘", "邪修", "避坑", "对比", "mrr", "stars", "tops", "benchmark", "faceless",
)

KARL_KA_SIGNALS = ("合集", "快闪", "神器", "个工具", "一键", "前后对比", "线稿", "秒切", "工具箱", "collection", "generator", "tool", "skill", "ppt")
KARL_KB_SIGNALS = ("横测", "盲测", "pk", "多模型", "同台", "价格对比", "单价", "打分", "三模型", "vs", "arena", "benchmark", "tops")
KARL_KC_SIGNALS = ("提示词", "prompt", "案例拆解", "模板", "sop", "工作流案例", "配方", "checklist", "open source", "开源")


def clamp_score(val: Any) -> int:
    try:
        n = int(round(float(val)))
    except (TypeError, ValueError):
        return 5
    return max(0, min(10, n))


def score_candidate_baseline(item: dict[str, Any]) -> dict[str, Any]:
    """Deterministic 5-dim 0–10 baseline scorer (ported & rescaled from step2_scoring.py:score_candidate_card)."""
    blob = f"{item.get('title', '')} {item.get('text', '')}"
    low = blob.lower()
    media_info = item.get("media_info") or {}
    video_count = int(media_info.get("video_count", 0))
    image_count = int(media_info.get("image_count", 0))
    has_demo = bool(media_info.get("has_demo_or_repo", False))
    likes = int(item.get("likes") or 0)
    is_bland = any(sig in blob for sig in BLAND_TUTORIAL_SIGNALS)
    has_hard_numbers = bool(re.search(r"\d+(?:\.\d+)?(?:万|倍|%|秒|分钟|元|美金|美元|k|w|x|fps|\s*stars|\s*mrr)", low))

    # 1. 大众体感半径 (0–10)
    mass_hits = sum(1 for k in MASS_PAIN_SIGNALS if k in low)
    dim_mass = 3 if (is_bland and mass_hits <= 2) else min(10, 4 + mass_hits * 2 + (1 if likes >= 3000 else 0))

    # 2. 0–3 秒视觉上限 (0–10)
    dim_visual = 2
    if video_count >= 1:
        dim_visual += 5
    elif image_count >= 2:
        dim_visual += 4
    elif image_count == 1:
        dim_visual += 2
    if has_demo:
        dim_visual += 2
    if sum(1 for k in VISUAL_SPECTACLE_SIGNALS if k in low) >= 1:
        dim_visual += 2
    dim_visual = min(10, dim_visual)

    # 3. 可抄交付含金量 (0–10)
    deliv_hits = sum(1 for k in DELIVERABLE_SIGNALS if k in low)
    dim_deliverable = min(10, (3 if has_demo else 0) + 2 + deliv_hits * 2)
    if is_bland and not has_demo:
        dim_deliverable = min(dim_deliverable, 4)

    # 4. 天然反转密度 (0–10)
    matched_arch: list[tuple[str, str, int]] = []
    for arch_id, arch_label, kws in SPICY_ARCHETYPE_RULES:
        hits = sum(1 for k in kws if k.lower() in low)
        if hits > 0:
            matched_arch.append((arch_id, arch_label, hits))
    if matched_arch and not (is_bland and max(h for _, _, h in matched_arch) <= 1):
        matched_arch.sort(key=lambda x: x[2], reverse=True)
        spicy_arch, spicy_label, best_hits = matched_arch[0]
        dim_reversal = min(10, 4 + best_hits * 2 + (2 if has_hard_numbers else 0))
    else:
        spicy_arch, spicy_label = "none_bland", "温吞单工具介绍"
        dim_reversal = 2

    # 5. 社交货币 (0–10)
    soc_hits = sum(1 for k in SOCIAL_CURRENCY_SIGNALS if k in low)
    dim_social = min(10, 3 + soc_hits * 2 + (2 if has_hard_numbers else 0) + (1 if likes >= 5000 else 0))
    if is_bland:
        dim_social = min(dim_social, 3)

    scores = {
        "mass_relevance": clamp_score(dim_mass),
        "visual_ceiling": clamp_score(dim_visual),
        "deliverable_value": clamp_score(dim_deliverable),
        "reversal_density": clamp_score(dim_reversal),
        "social_currency": clamp_score(dim_social),
    }
    scores["total"] = sum(scores.values())
    return {
        "scores": scores,
        "spicy_archetype": spicy_arch,
        "spicy_label": spicy_label,
    }


def route_track(item: dict[str, Any], spicy_archetype: str = "") -> str:
    """Route to karl or sevenjoey (ported from step2_scoring.py:route_track, constrained to topic.v8 enum)."""
    low = f"{item.get('title', '')} {item.get('text', '')}".lower()
    if any(k in low for k in ("solo founder", "mrr", "故事", "独立开发", "创业")):
        return "sevenjoey"
    kb_hits = sum(1 for k in KARL_KB_SIGNALS if k in low)
    kc_hits = sum(1 for k in KARL_KC_SIGNALS if k in low)
    ka_hits = sum(1 for k in KARL_KA_SIGNALS if k in low)
    if spicy_archetype == "public_execution_pk" or kb_hits >= 1 or (ka_hits + kc_hits) >= 2:
        return "karl"
    return "sevenjoey"


def sanitize_output_text(text: str) -> str:
    """Deterministically clean common redline triggers ($, contrast-negation, AI clichés) if any slip out."""
    s = str(text or "").strip()
    # Replace $ signs with 美元 (never leave $ in output)
    s = re.sub(r"\$\s*(\d+(?:\.\d+)?[kKmMwW]?)", r"\1美元", s)
    s = s.replace("$", "美元")
    # Remove contrast-negation patterns
    s = re.sub(r"不是([^，。！？\n]{1,18})[，,]?而是", r"跳过\1，直接", s)
    s = re.sub(r"(^|[，。！？\s])不是([^，。！？\n]{1,14})[，,]是", r"\1重点在于", s)
    # Remove any remaining banned words found by shared.redlines.scan
    hits = redlines.scan(s)
    for h in hits:
        if h.get("type") == "banned_word" and h.get("match"):
            s = re.sub(re.escape(h["match"]), "", s, flags=re.IGNORECASE)
    s = re.sub(r"\s{2,}", " ", s).strip()
    return s


def enforce_core_line_limit(core_line: str, fallback: str) -> str:
    """Ensure core_line is 6..80 chars and clean of redlines."""
    clean = sanitize_output_text(core_line).replace("\n", " ").strip()
    if len(clean) < 6:
        clean = sanitize_output_text(fallback).replace("\n", " ").strip()
    if len(clean) > 80:
        # Trim cleanly at punctuation if possible, else hard slice at 80
        cut = clean[:80]
        for sep in ("。", "，", "；", " "):
            pos = cut.rfind(sep)
            if pos >= 30:
                cut = cut[:pos]
                break
        clean = cut.rstrip("，,、；; ")
    if len(clean) < 6:
        clean = "围绕原帖真实演示拆解核心机制与实操价值"
    return clean[:80]


def sanitize_slug(raw_slug: str, fallback: str = "Topic") -> str:
    s = re.sub(r"[^A-Za-z0-9_]+", "_", str(raw_slug or "")).strip("_")
    s = re.sub(r"_+", "_", s)
    if not s or not re.match(r"^[A-Za-z0-9_]+$", s):
        s = re.sub(r"[^A-Za-z0-9_]+", "_", fallback).strip("_") or "Topic"
    return s[:36]


def _build_llm_prompt(items: list[dict[str, Any]]) -> str:
    payload = []
    for idx, it in enumerate(items, 1):
        payload.append(
            {
                "index": idx,
                "url": it["url"],
                "platform": it.get("platform", "web"),
                "text": it.get("text", "")[:400],
                "media": it.get("media") or [],
                "likes": it.get("likes", 0),
                "baseline_scores": it["baseline"]["scores"],
                "baseline_track": it["baseline_track"],
            }
        )
    return (
        "你是花椒短视频产线（AI 实战玩家人设）的 M01 选题编辑。\n"
        "请为以下每个候选素材逐一输出选题包装与 5 维打分（每维 0–10 整数），严格一题一核，禁止把两个无关素材拼成一题。\n\n"
        "5 维打分标准（每项 0–10 分）：\n"
        "- mass_relevance（大众体感半径）：普通职场人/创作者能否 1 秒听懂关自己什么事\n"
        "- visual_ceiling（0–3 秒视觉上限）：静音看前 3 秒有没有肉眼级奇观/演示/对比画面\n"
        "- deliverable_value（可抄交付含金量）：是否有开源仓库、工具、实测方法等可抄交付物\n"
        "- reversal_density（天然反转密度）：是否有价格/门槛暴击、实测打脸、反常识反转\n"
        "- social_currency（社交货币）：是否有转发谈资与评论区讨论点\n\n"
        "赛道二选一（只能填 karl 或 sevenjoey）：\n"
        "- karl：快节奏工具实测、开源拆解、模型横测对比\n"
        "- sevenjoey：故事拆解、个人开发/商业现象、前沿奇观深拆\n\n"
        "绝对红线（违反任意一条直接作废）：\n"
        "1. 严禁出现美元符号（用“美元”或“万美金”替代，绝对不要出现符号本身）\n"
        "2. 严禁使用对比否定句式（绝对不要写“不是A而是B”或“不是A是B”）\n"
        "3. 严禁出现 AI 套话：赋能、抓手、闭环、颠覆、革命性、降维打击、底层逻辑、值得注意的是、不仅如此、综上所述\n"
        "4. 严禁出现竞品平台词（公众号、视频号）和导流词（私信、进群、加微、扣1）\n"
        "5. core_line 必须是一句话因果主线，严格不超过 70 个汉字（硬上限 80 字）\n"
        "6. 只基于给定素材内容提炼，禁止编造链接或未给出的数字\n\n"
        f"候选素材列表：\n{json.dumps(payload, ensure_ascii=False, indent=2)}\n\n"
        "只输出一个 JSON 对象，格式如下：\n"
        "{\n"
        '  "items": [\n'
        "    {\n"
        '      "index": 1,\n'
        '      "title_working": "一句话中文选题标题（12–28字）",\n'
        '      "core_line": "一句话因果主线（不超过70字，一题一核）",\n'
        '      "track": "karl 或 sevenjoey",\n'
        '      "slug": "English_Slug_Like_StoryShort",\n'
        '      "visual_events_hint": ["画面1", "画面2", "画面3"],\n'
        '      "scores": {\n'
        '        "mass_relevance": 8,\n'
        '        "visual_ceiling": 9,\n'
        '        "deliverable_value": 8,\n'
        '        "reversal_density": 7,\n'
        '        "social_currency": 8\n'
        "      }\n"
        "    }\n"
        "  ]\n"
        "}"
    )


def score_and_enrich_candidates(candidates: list[dict[str, Any]], *, top_n: int = 3) -> list[dict[str, Any]]:
    """Step 1.3: Compute baseline 5-dim scores, shortlist top candidates, and enrich via shared.llm.chat_json."""
    if len(candidates) < top_n:
        raise ValueError(f"过滤后仅剩 {len(candidates)} 条有效候选，不足 {top_n} 条，无法生成 {top_n} 张候选卡")

    # Baseline scoring & pre-ranking (strict media pass first, then baseline total, then likes)
    for item in candidates:
        base = score_candidate_baseline(item)
        item["baseline"] = base
        item["baseline_track"] = route_track(item, base["spicy_archetype"])

    shortlist = sorted(
        candidates,
        key=lambda x: (
            0 if not x.get("degraded_media_gate") else 1,
            -x["baseline"]["scores"]["total"],
            -int(x.get("likes") or 0),
        ),
    )[: max(top_n, min(len(candidates), 6))]

    prompt = _build_llm_prompt(shortlist)
    llm_resp = llm.chat_json(prompt, tier="fast", timeout=60)
    llm_items = llm_resp.get("items") if isinstance(llm_resp, dict) else (llm_resp if isinstance(llm_resp, list) else [])
    if not llm_items:
        raise llm.LLMError("M01 选题打分 LLM 返回空 items，禁止静默退回基础分", kind="empty_content")
    by_index: dict[int, dict[str, Any]] = {}
    for entry in llm_items:
        if isinstance(entry, dict) and entry.get("index") is not None:
            try:
                by_index[int(entry["index"])] = entry
            except (TypeError, ValueError):
                pass

    enriched: list[dict[str, Any]] = []
    for idx, item in enumerate(shortlist, 1):
        llm_item = by_index.get(idx) or {}
        raw_scores = llm_item.get("scores") if isinstance(llm_item.get("scores"), dict) else {}
        base_scores = item["baseline"]["scores"]

        scores: dict[str, int] = {}
        for dim_key, _ in DIMENSIONS:
            scores[dim_key] = clamp_score(raw_scores.get(dim_key, base_scores[dim_key]))
        scores["total"] = sum(scores.values())

        track_raw = str(llm_item.get("track") or item["baseline_track"]).strip().lower()
        track = track_raw if track_raw in ("karl", "sevenjoey") else item["baseline_track"]

        fallback_title = sanitize_output_text(item.get("title") or item.get("text") or "AI 实战选题")[:40]
        title_working = sanitize_output_text(str(llm_item.get("title_working") or fallback_title))
        if len(title_working) < 2:
            title_working = fallback_title if len(fallback_title) >= 2 else "AI 工具实测选题"

        fallback_core = f"围绕{item.get('entity') or '原帖项目'}的真实演示与核心能力拆解，呈现可直接参考的实战结论"
        core_line = enforce_core_line_limit(str(llm_item.get("core_line") or ""), fallback=fallback_core)

        hints_raw = llm_item.get("visual_events_hint") or []
        visual_hints = [sanitize_output_text(str(h)) for h in hints_raw if str(h).strip()][:5]
        if not visual_hints:
            visual_hints = [f"{item.get('entity') or '原帖'}核心演示画面"]

        slug = sanitize_slug(str(llm_item.get("slug") or ""), fallback=str(item.get("entity_slug") or "Topic"))

        media_list = list(item.get("media") or [])
        if not media_list:
            mi = item.get("media_info") or {}
            media_list = (["video"] * int(mi.get("video_count", 0))) + (["image"] * int(mi.get("image_count", 0)))

        enriched.append(
            {
                "title_working": title_working,
                "core_line": core_line,
                "track": track,
                "track_label": TRACK_LABELS[track],
                "slug": slug,
                "scores": scores,
                "visual_events_hint": visual_hints,
                "source_posts": [
                    {
                        "url": item["url"],
                        "platform": item.get("platform") or "web",
                        "media": media_list,
                        "note": sanitize_output_text(item.get("note") or f"原帖点赞 {item.get('likes', 0)}"),
                    }
                ],
                "likes": int(item.get("likes") or 0),
                "degraded_media_gate": bool(item.get("degraded_media_gate")),
                "media_gate_note": str(item.get("media_gate_note") or ""),
            }
        )

    # Final ranking: strict media pass first, then total 5-dim score desc, then likes desc
    enriched.sort(
        key=lambda x: (
            0 if not x["degraded_media_gate"] else 1,
            -x["scores"]["total"],
            -x["likes"],
        )
    )
    top_candidates = enriched[:top_n]
    for rank, cand in enumerate(top_candidates, 1):
        cand["rank"] = rank
    return top_candidates
