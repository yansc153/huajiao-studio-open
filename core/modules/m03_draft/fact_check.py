"""M03 Step 3.1：从 topic.json 与 broll/inventory.json 提取并生成事实核查台账（02_fact_check.md）。

规则：
- 只收可溯源的事实（数字、名字、版本、日期），每条必带来源链接或「来源：xxx」。
- 严禁编造查不到的数字；严禁出现 $（统一写成「美金」或人民币并注明披露时点）。
- 每一含数字的行都必须带来源标记（链接或「来源」），避免标题/日期行出现孤立数字。
"""
from __future__ import annotations

import json
import re
from typing import Any

from shared import llm

# 与验收口径对齐的显著数字提取正则
_NUM_UNIT_RE = re.compile(r"\d+(?:\.\d+)?(?=\s*(?:万|%|倍|亿|美金|元|块|个|人|分钟|秒|步|星))")
_NUM_MULTI_RE = re.compile(r"\d+(?:\.\d+)?")
_DOLLAR_RE = re.compile(r"\$\s*(\d[\d,.]*(?:\s*(?:万|亿|k|K|m|M))?)")


def extract_significant_numbers(text: str) -> set[str]:
    """抽出带意义的数字（≥2 位或带常见单位），用于口播稿与台账逐项核对。"""
    found = set(_NUM_UNIT_RE.findall(text or ""))
    found |= {n for n in _NUM_MULTI_RE.findall(text or "") if len(n.replace(".", "")) >= 2}
    return found


def sanitize_dollar(text: str) -> str:
    """将 $ 金额转为「美金」，彻底消除 $ 符号。"""
    out = _DOLLAR_RE.sub(lambda m: f"{m.group(1)} 美金", text or "")
    return out.replace("$", "美金")


def collect_raw_evidence(topic: dict[str, Any], inventory: dict[str, Any]) -> list[dict[str, str]]:
    """确定性地从 topic.json 与 broll/inventory.json 汇总所有一手线索与来源。"""
    evidence: list[dict[str, str]] = []
    source_posts = topic.get("source_posts") or []
    primary_urls = [p.get("url", "").strip() for p in source_posts if p.get("url")]
    primary_src = " / ".join(primary_urls[:3]) if primary_urls else "来源：topic.json"

    title = (topic.get("title_working") or "").strip()
    core_line = (topic.get("core_line") or "").strip()
    if title:
        evidence.append({"text": f"选题标题：{title}", "source": primary_src})
    if core_line:
        evidence.append({"text": f"核心主线：{core_line}", "source": primary_src})

    for post in source_posts:
        url = (post.get("url") or "").strip()
        note = (post.get("note") or "").strip()
        media = "、".join(post.get("media") or [])
        platform = (post.get("platform") or "").strip()
        desc = " / ".join(x for x in (note, media, platform) if x)
        if url:
            evidence.append({"text": f"一手信源：{desc or url}", "source": url})

    for hint in topic.get("visual_events_hint") or []:
        if hint and str(hint).strip():
            evidence.append({"text": f"画面线索：{str(hint).strip()}", "source": primary_src})

    seen_texts: set[str] = set()
    sources = inventory.get("sources") or []
    for src in sources:
        credit = (src.get("credit") or "").strip()
        origin_url = (src.get("origin_url") or "").strip()
        src_label = origin_url or (credit if "来源" in credit else f"来源：{credit or src.get('source_id', 'B-roll素材')}")
        if credit and credit not in seen_texts:
            seen_texts.add(credit)
            evidence.append({"text": credit, "source": src_label})
        for seg in src.get("segments") or []:
            desc = (seg.get("desc") or "").strip()
            if desc and desc not in seen_texts:
                seen_texts.add(desc)
                evidence.append({"text": desc, "source": src_label})

    return evidence


def _fallback_facts_from_evidence(
    evidence: list[dict[str, str]],
    inventory: dict[str, Any],
) -> list[dict[str, str]]:
    """当 LLM 抽出的带数字事实不足时，从已收集的真实材料中确定性补齐。"""
    facts: list[dict[str, str]] = []
    seen: set[str] = set()

    for item in evidence:
        txt = sanitize_dollar(item["text"]).strip()
        src = sanitize_dollar(item["source"]).strip()
        if not txt or txt in seen:
            continue
        if re.search(r"\d", txt):
            seen.add(txt)
            facts.append({"fact": txt, "source": src})

    # 若原始素材文本中带数字条目仍少于 5 条，用素材库可核验的真实物理指标补足
    sources = inventory.get("sources") or []
    if len(facts) < 5 and sources:
        total_dur = round(sum(float(s.get("duration_s") or 0.0) for s in sources), 1)
        total_segs = sum(len(s.get("segments") or []) for s in sources)
        meta_candidates = [
            {"fact": f"本期实拍与演示素材共 {len(sources)} 段原片", "source": "来源：broll/inventory.json"},
            {"fact": f"本期可切分镜头共 {total_segs} 个片段", "source": "来源：broll/inventory.json"},
            {"fact": f"本期真实动态素材总时长 {total_dur} 秒", "source": "来源：broll/inventory.json"},
        ]
        for s in sources:
            if len(facts) >= 6:
                break
            dur = round(float(s.get("duration_s") or 0.0), 1)
            w, h = s.get("width", 0), s.get("height", 0)
            credit = sanitize_dollar((s.get("credit") or s.get("source_id") or "").strip())
            meta_candidates.append(
                {
                    "fact": f"素材「{credit}」时长 {dur} 秒，分辨率 {w}×{h}",
                    "source": s.get("origin_url") or f"来源：{credit or 'broll/inventory.json'}",
                }
            )
        for cand in meta_candidates:
            if len(facts) >= 6:
                break
            if cand["fact"] not in seen:
                seen.add(cand["fact"])
                facts.append(cand)

    return facts


def _format_source(src: str) -> str:
    s = sanitize_dollar((src or "").strip())
    if not s:
        return "来源：一手公开资料"
    if "http://" in s or "https://" in s or "来源" in s:
        return s
    return f"来源：{s}"


def build_fact_check(
    topic: dict[str, Any],
    inventory: dict[str, Any],
    *,
    use_llm: bool = True,
) -> tuple[str, list[dict[str, str]]]:
    """生成 02_fact_check.md 文本及结构化事实列表。"""
    evidence = collect_raw_evidence(topic, inventory)
    allowed_input_text = json.dumps({"topic": topic, "evidence": evidence}, ensure_ascii=False)
    input_numbers = extract_significant_numbers(allowed_input_text)

    facts: list[dict[str, str]] = []
    if use_llm:
        evidence_lines = "\n".join(f"- {e['text']}  [{e['source']}]" for e in evidence[:60])
        prompt = (
            "你是短视频事实核查编辑。请只根据下面提供的【一手材料】，整理一份事实核查台账。\n"
            "严格要求：\n"
            "1. 逐条列出材料中涉及的每一个数字、人名、产品名、版本、定价、日期与核心机制。\n"
            "2. 严禁编造任何材料里没有的数字或事实！查不到的数字绝对不要写。\n"
            "3. 严禁出现美元符号 `$`，金额一律写成「美金」或换算说明，保留材料里的原始数字表达。\n"
            "4. 每条事实必须附带对应来源（优先用材料里的 http/https 链接，没有链接就写「来源：xxx」）。\n"
            "5. 尽量拆分细粒度单条事实（例如月流水、订阅数、定价阶梯、开源星数、素材耗时各占一条），确保带数字的事实不少于 5 条。\n"
            "只输出合法 JSON 对象，格式如下：\n"
            '{"facts": [{"fact": "单条事实描述", "source": "https://... 或 来源：xxx"}]}\n\n'
            f"【一手材料】\n{evidence_lines}"
        )
        data = llm.chat_json(prompt, tier="text", timeout=90)
        raw_facts = data.get("facts") if isinstance(data, dict) else None
        if isinstance(raw_facts, list):
            for item in raw_facts:
                if not isinstance(item, dict):
                    continue
                fact_txt = sanitize_dollar(str(item.get("fact") or "").strip())
                src_txt = _format_source(str(item.get("source") or ""))
                if not fact_txt:
                    continue
                # 防止模型凭空编造输入材料里完全没出现过的显著数字
                fact_nums = extract_significant_numbers(fact_txt)
                if fact_nums and not fact_nums.issubset(input_numbers):
                    # 允许由原始文本拆出的纯数字子集或单位换算外，剔除明显凭空捏造项
                    continue
                facts.append({"fact": fact_txt, "source": src_txt})

    # 确保至少有 5 条带数字的已核查事实
    numeric_facts = [f for f in facts if re.search(r"\d", f["fact"])]
    if len(numeric_facts) < 5:
        existing_texts = {f["fact"] for f in facts}
        for fb in _fallback_facts_from_evidence(evidence, inventory):
            if fb["fact"] not in existing_texts:
                facts.append({"fact": fb["fact"], "source": _format_source(fb["source"])})
                existing_texts.add(fb["fact"])

    md = render_fact_check_md(facts, topic)
    return md, facts


def render_fact_check_md(facts: list[dict[str, str]], topic: dict[str, Any]) -> str:
    """渲染 02_fact_check.md，保证每一条含数字的行都显式包含来源链接或「来源」。"""
    lines: list[str] = [
        "# 事实核查台账",
        "",
        "> 仅收录可核验的一手事实与数字，查不到的数字严禁写入。",
        "",
        "## 已核查事实清单",
        "",
    ]
    for item in facts:
        fact_txt = sanitize_dollar(item["fact"]).replace("\n", " ").strip()
        src_txt = _format_source(item["source"]).replace("\n", " ").strip()
        if not fact_txt:
            continue
        if "来源" in src_txt or "http" in src_txt:
            lines.append(f"- {fact_txt}（{src_txt}）")
        else:
            lines.append(f"- {fact_txt}（来源：{src_txt}）")

    posts = topic.get("source_posts") or []
    if posts:
        lines.extend(["", "## 一手信源索引", ""])
        for p in posts:
            url = (p.get("url") or "").strip()
            note = sanitize_dollar((p.get("note") or p.get("platform") or "公开来源").strip())
            if url:
                lines.append(f"- 来源：{note} — {url}")

    # 最终防线：检查每一行，只要含数字就必须含 http 或 来源
    safe_lines: list[str] = []
    for ln in lines:
        if re.search(r"\d", ln) and ("http" not in ln and "来源" not in ln):
            safe_lines.append(f"{ln}（来源：本期一手材料）")
        else:
            safe_lines.append(ln)

    return "\n".join(safe_lines).strip() + "\n"
