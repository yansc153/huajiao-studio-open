"""M04 Step 4.2–4.3：口喷整理（去废词保原话）+ Fact-Lock 数字逐一核对台账 + 红线清零。"""
from __future__ import annotations

import re
from typing import Any

from shared import llm, redlines

from .linter import FILLER_DENSITY_THRESHOLD, SPOKEN_FILLER_WORDS, lint_spoken_script

_HAN_RE = re.compile(r"[\u4e00-\u9fff]")
_NUM_UNIT_RE = re.compile(r"\d+(?:\.\d+)?(?=\s*(?:万|%|倍|亿|美金|元|块|个|人|分钟|秒|步|星))")
_NUM_MULTI_RE = re.compile(r"\d+(?:\.\d+)?")
_DOLLAR_RE = re.compile(r"\$\s*(\d[\d,.]*(?:\s*(?:万|亿|k|K|m|M))?)")
_MD_NOISE_RE = re.compile(r"(^\s*#{1,6}\s+|\*\*|__|`|^[-*•]\s+|^\d+[.、]\s*)", re.MULTILINE)

MIN_OVERLAP_RATIO = 0.60


def extract_significant_numbers(text: str) -> set[str]:
    """抽出带意义的数字（≥2 位或带常见单位），与验收口径一致。"""
    found = set(_NUM_UNIT_RE.findall(text or ""))
    found |= {n for n in _NUM_MULTI_RE.findall(text or "") if len(n.replace(".", "")) >= 2}
    return found


def sanitize_dollar(text: str) -> str:
    out = _DOLLAR_RE.sub(lambda m: f"{m.group(1)} 美金", text or "")
    return out.replace("$", "美金")


def han_overlap_ratio(final_text: str, riff_text: str) -> float:
    """计算定稿与原始口喷的汉字字符集重合比例。"""
    final_chars = set(_HAN_RE.findall(final_text or ""))
    riff_chars = set(_HAN_RE.findall(riff_text or ""))
    if not final_chars:
        return 0.0
    return len(final_chars & riff_chars) / len(final_chars)


def normalize_lines(raw_lines: list[str] | str) -> list[str]:
    """清理为一行一句的纯净口播句子列表。"""
    if isinstance(raw_lines, str):
        parts = raw_lines.splitlines()
    else:
        parts = [str(x) for x in raw_lines]

    out: list[str] = []
    for raw in parts:
        ln = sanitize_dollar(_MD_NOISE_RE.sub("", raw or "")).strip()
        if not ln:
            continue
        # 若一行里拼了多句，按句末标点再切开，保证一行一句
        for sub in re.split(r"(?<=[。！？!?])\s*", ln):
            s = sub.strip()
            if s:
                out.append(s)
    return out


def _normalize_changes(raw_changes: Any) -> list[dict[str, str]]:
    changes: list[dict[str, str]] = []
    if not isinstance(raw_changes, list):
        return changes
    for item in raw_changes:
        if not isinstance(item, dict):
            continue
        frm = str(item.get("from") or "").strip()
        to = str(item.get("to") or "").strip()
        reason = str(item.get("reason") or "").strip()
        if frm or to:
            changes.append({"from": frm, "to": to, "reason": reason or "按事实核查台账修正"})
    return changes


def audit_final_script(
    lines: list[str],
    riff_text: str,
    fact_check_md: str,
    *,
    track: str = "auto",
) -> dict[str, Any]:
    """检查定稿是否满足数字全在台账内、零红线、保留花椒原话（重合率 ≥ 60%），并附口播清垢报告。"""
    body = "\n".join(lines)
    fc_nums = extract_significant_numbers(fact_check_md)
    body_nums = extract_significant_numbers(body)
    missing_nums = sorted(body_nums - fc_nums)
    hits = redlines.scan(body, scope="spoken")
    overlap = round(han_overlap_ratio(body, riff_text), 4)
    spoken_lint = lint_spoken_script(lines, track=track)
    ok = bool(lines) and not missing_nums and not hits and overlap >= MIN_OVERLAP_RATIO
    return {
        "ok": ok,
        "missing_numbers": missing_nums,
        "redline_hits": hits,
        "overlap_ratio": overlap,
        "line_count": len(lines),
        "spoken_lint": spoken_lint,
    }


def polish_and_fact_lock(
    riff_text: str,
    fact_check_md: str,
    *,
    track: str = "auto",
) -> tuple[list[str], list[dict[str, str]], dict[str, Any]]:
    """执行 Step 4.2 + 4.3：去废话保原话 + Fact-Lock 数字核对，并带自动修复与确定性兜底。"""
    allowed_nums = sorted(extract_significant_numbers(fact_check_md))
    filler_list_str = " / ".join(SPOKEN_FILLER_WORDS)
    threshold_pct = FILLER_DENSITY_THRESHOLD * 100.0

    system_prompt = (
        "你是花椒短视频的口喷定稿编辑，只做「轻度顺句 + 口播清垢 + 事实数字锁死（Fact-Lock）」。\n"
        "核心铁律：\n"
        f"1. 【口播清垢·压口水词】最大程度保留花椒原话的用词、语气和情绪，严禁改写成书面语，但必须重点清理口水词集合（{filler_list_str}），将口水词字符密度压到 <= {threshold_pct:.1f}%，同时去掉结巴和重复句（保护正常词如「那个/那么/哪怕/那里/那样/那些/那边」）。\n"
        "2. 【短句节奏与 0–15s 开场闸】实测/教程稿尽量拆成 10–15 字一句的短句节奏，方便镜头切分与口播断气；0–15s 开场必须先亮结果/成品画面或核心反差，严禁「凌晨刚发布 / 今天分享 / 大家好」类新闻通稿或寒暄起手。\n"
        "3. 【顺手修 ASR 同音错字】参照事实核查台账里的产品名/人名/项目名，修正明显的语音识别错别字。\n"
        "4. 【Fact-Lock 数字逐一核对】对照【事实核查台账】逐个核查口喷里的每个数字：\n"
        "   - 若口喷把台账里的数字说错了（例如金额、峰值、星数、订阅数、百分比与台账不一致），必须改成台账里的准确值；\n"
        "   - 若口喷里出现了台账中完全没有的数字（例如未核实的售价、未核实的分钟数等），要么整句删掉，要么把非关键模糊数改成中文口语词（如「十几分钟」「几小时」），绝不能留下台账白名单之外的阿拉伯数字！\n"
        "   - 每一处数字修改或删除，必须如实记录到 changes 数组中，格式为 {\"from\":\"原说法\",\"to\":\"修改后说法或空串\",\"reason\":\"依据台账说明\"}。\n"
        "5. 【红线清零】严禁 `$`（写成「美金」或人民币）、严禁「不是…而是…」「不是…是…」对比否定句式、严禁竞品平台词和导流红线词；软承接仅允许「老地方 / 放在下面了 / 整理好了 / 实操笔记」。\n"
        "6. 【格式】定稿拆成「一行一句」的数组 lines，每行一句话，不含编号、不含标题、不含括号。"
    )

    user_prompt = (
        f"【事实核查台账（所有合法阿拉伯数字白名单：{allowed_nums}）】\n"
        f"{fact_check_md}\n\n"
        f"【花椒原始口喷】\n{riff_text}\n\n"
        "请只输出合法 JSON 对象：\n"
        "{\n"
        '  "lines": ["第一句", "第二句", "..."],\n'
        '  "changes": [{"from": "口喷原词/错数", "to": "台账准确值或(已删除)", "reason": "修改原因"}]\n'
        "}"
    )

    data = llm.chat_json(user_prompt, system=system_prompt, tier="text", timeout=120)
    lines = normalize_lines(data.get("lines") or [])
    changes = _normalize_changes(data.get("changes"))
    audit = audit_final_script(lines, riff_text, fact_check_md, track=track)

    # 最多 2 轮定向修复
    for _ in range(2):
        if audit["ok"]:
            break
        issues: list[str] = []
        if audit["missing_numbers"]:
            issues.append(
                f"以下阿拉伯数字不在核查台账中：{audit['missing_numbers']}。"
                f"请对照台账白名单 {allowed_nums} 修正错数，或删除未核实句子，或把非统计模糊数改为中文汉字，并把每处改动补录进 changes。"
            )
        if audit["redline_hits"]:
            issues.append(f"命中红线：{audit['redline_hits']}，必须改写消除且保持口语原味。")
        if audit["overlap_ratio"] < MIN_OVERLAP_RATIO:
            issues.append(
                f"与原始口喷汉字重合率过低（当前 {audit['overlap_ratio']:.2f} < {MIN_OVERLAP_RATIO:.2f}），"
                "请停止重写，直接沿用花椒原始口喷里的原词原句，只做去废词和数字修正。"
            )

        fix_prompt = (
            "上次整理的定稿未通过校验，请仅针对以下问题修复：\n- "
            + "\n- ".join(issues)
            + f"\n\n【台账白名单数字】{allowed_nums}"
            + "\n\n【当前定稿 lines】\n"
            + "\n".join(lines)
            + "\n\n【已有 changes】\n"
            + str(changes)
            + '\n\n请只输出修复后的 JSON：{"lines": [...], "changes": [...]}'
        )
        data = llm.chat_json(fix_prompt, system=system_prompt, tier="text", timeout=120)
        lines = normalize_lines(data.get("lines") or [])
        new_changes = _normalize_changes(data.get("changes"))
        if new_changes:
            changes = new_changes
        audit = audit_final_script(lines, riff_text, fact_check_md, track=track)

    # 确定性兜底：若仍残留未核实数字，删掉含该数字的句子并记入 changes
    if audit["missing_numbers"]:
        fc_nums = extract_significant_numbers(fact_check_md)
        kept: list[str] = []
        for ln in lines:
            bad = sorted(extract_significant_numbers(ln) - fc_nums)
            if bad:
                changes.append(
                    {
                        "from": ln,
                        "to": "",
                        "reason": f"含核查台账未收录数字 {bad}，按 Fact-Lock 规则整句删除",
                    }
                )
            else:
                kept.append(ln)
        lines = kept
        audit = audit_final_script(lines, riff_text, fact_check_md, track=track)

    if not audit["ok"]:
        raise RuntimeError(f"M04 定稿未通过审查：{audit}")

    return lines, changes, audit


def render_script_md(lines: list[str]) -> str:
    """渲染 02_script.md（标题无数字 + 空行 + 一行一句定稿正文）。"""
    return "# 定稿口播\n\n" + "\n".join(lines).strip() + "\n"
