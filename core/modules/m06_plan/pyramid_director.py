"""M06 两段式强模型金字塔导演（Pass 1 EpisodePyramid + Pass 2 全字段映射 + 确定性 Round 2 打回）。

核心原则（Phase 2 27 样本盲评消融 Condition B 实证胜出，-85.6% Token，88.0/100）：
- Pyramid Principle（金字塔结论先行，每卡只讲 1 个核心论点）
- Complementarity over Redundancy（屏幕卡片补全口播结构/实体，绝不复读口播）
- Cognitive Compression（压缩为 4–14 字短句，槽位数 <= 本拍独立要点）
- Entity-First（具体工具名、实测参数、动作词、双锚定数字优先，零抽象空词）
- Information Gain per Line（同卡每行增量推进，严禁同义车轱辘、跨镜复读与脱稿代词）
- Anti-Over-Symmetry（拒绝四字冒号壳与工整四字对联贴纸）
"""
from __future__ import annotations

import json
import logging
import re
from typing import Any, Callable

from modules.m06_plan.beat_grouper import (
    BANNED_META_SCREEN_TERMS,
    extract_spoken_number_tokens,
)
from modules.m06_plan.overlay_planner import DEMO_MICRO_EVENT_TEMPLATES, _CHAPTER_STEP_PATTERNS, is_negative_polarity_context
from modules.m06_plan.props_builder import FORBIDDEN_TEMPLATE_PLACEHOLDERS
from shared import redlines
from shared.copy_rules import (
    EMPTY_HOOK_KICKERS,
    FILLER_STICKER_HEAD_RE,
    check_copy_phrase_issues,
)
from shared.llm import chat_json as _default_chat_json
from shared.qc_thresholds import BULLET_SLOT_STUFFING_RATIO_MAX, BULLET_VERBATIM_4GRAM_P90_MAX
from shared.template_registry import build_llm_schema_hint, count_repeating_slots

# Phase 2 盲评消融胜出的 Condition B 精简领域词系统提示词（零特定期硬编码）
CONDITION_B_SYSTEM_PROMPT = (
    "你是短视频视觉总编，按以下六项信息设计原则撰写静音可读屏幕卡片（只输出合法 JSON）：\n"
    "1. Pyramid Principle：全片先立核心反差、分节弧线、有序步骤与避坑边界，每张卡独立完整、静音 30 秒也能读懂因果与动作。\n"
    "2. Complementarity over Redundancy：卡片做结构/实体/数字补全，严禁复读口播原句（非实体 4-gram 重合<=0.25）或机械截断半句。\n"
    "3. Cognitive Compression & Entity-First：具体工具名、实测参数、动作与本拍数字先行（例：30fps整数帧对齐、成本降60%）；禁止抽象空词（方法论/驱动力/分水岭/视觉张力/高效派生/质量极高）与空洞开场（别急着划走/先别划走）。\n"
    "4. Information Gain per Line：同卡字段（如 headline_bottom 与 stamp）及相邻卡片零复读；禁止脱稿代词开头（后者/前者/这个/这种/它/出来/任何），每条自带主语与结论。\n"
    "5. Anti-Over-Symmetry：禁止同卡 >=2 行四字冒号壳、禁止全阵列所有条目都恰好 4 个汉字、禁止四字对联贴纸（aroll sticker_label 必须非对称 2-5字/2-4字，len(上行)!=len(下行) 且总字数<=10），禁止 1 句硬塞多格（槽位数 <= 本拍独立论点数）。\n"
    "6. 硬底线：数字仅限「本拍 spoken_numbers ∩ 核查台账」交集且数字卡 suffix 必须与单位一致；零 `$`、零 `不是…而是…`、零红线词、零占位词（环节1流转/结果输出）；反例/痛点卡片与贴件必须标明 `✗` 或 `避坑`，绝不标 `✓`；禁止吞掉否定词反转句意。"
)

_AI_SLOP_PHRASES: tuple[str, ...] = (
    "强封面驱动差异", "实操方法论", "质感分水岭", "视觉张力", "高效派生", "质量极高",
    "效果极好", "极具张力", "打造极强点击吸引力", "方法论", "驱动力", "分水岭",
    "新范式", "矩阵化", "全景图", "天花板", "赋能层", "全链路", "干货直出",
    "核心前提", "稳妥起步", "无缝填入", "轻资产高复用",
)
_RE_FOUR_COLON = re.compile(r"^[\u4e00-\u9fff]{4}[：:]")
_RE_FOUR_COUPLET = re.compile(r"^[\u4e00-\u9fff]{4}\s*/\s*[\u4e00-\u9fff]{4}$")
_RE_EXACT_4_HAN = re.compile(r"^[\u4e00-\u9fff]{4}$")
_RE_DANGLING_PRONOUN_HEAD = re.compile(r"^(?:后者|前者|它|它们|这个|这种|那个|那种|一句话|这样|那样)")
_RE_NEGATION_SPOKEN = re.compile(r"(?:并不一样|千万别|绝对不要|不能直接|没有.{0,6}(?:塑料|AI感|后期|黑边))")
_RE_NEGATION_CARD = re.compile(r"(?:不|别|无|没|禁|拒|非|零|避坑|✗|×|防|去)")
_RE_ENTITY_MASK = re.compile(r"[A-Za-z0-9_.\-+%]+|\d+(?:\.\d+)?[万亿倍秒分时天月年个套张种条项步%]?")
_TERMINAL_TEMPLATES = frozenset({"ED_3D_Terminal", "T17b-TerminalRun-3x4"})


def _non_entity_4grams(text: str) -> set[str]:
    masked = _RE_ENTITY_MASK.sub("", str(text or ""))
    clean = re.sub(r"[^\u4e00-\u9fff]", "", masked)
    return {clean[i : i + 4] for i in range(len(clean) - 3)} if len(clean) >= 4 else set()


def _char_bigrams(text: str) -> set[str]:
    clean = re.sub(r"[^\u4e00-\u9fffA-Za-z0-9]", "", str(text or "")).lower()
    if len(clean) < 2:
        return {clean} if clean else set()
    return {clean[i : i + 2] for i in range(len(clean) - 1)}


def _jaccard(a: str, b: str) -> float:
    sa, sb = _char_bigrams(a), _char_bigrams(b)
    if not sa or not sb:
        return 0.0
    return len(sa & sb) / float(len(sa | sb))


def _collect_refined_lines(ref: dict[str, Any]) -> list[str]:
    """逐字段独立产出可见行（与 copy_checks.py:extract_visible_text_fields 完全对齐），确保卡内 title~sub 与 label~from.name 回声在 Round 2 即被检出。"""
    lines: list[str] = []
    skip = {"idx", "intent", "micro_labels", "chapter_title"}
    for k, v in ref.items():
        if k in skip:
            continue
        if isinstance(v, str) and v.strip():
            lines.append(v.strip())
        elif isinstance(v, list):
            for it in v:
                if isinstance(it, str) and it.strip():
                    lines.append(it.strip())
                elif isinstance(it, dict):
                    for sk in ("title", "sub", "label", "display", "unit", "name"):
                        sv = it.get(sk)
                        if isinstance(sv, str) and sv.strip():
                            lines.append(sv.strip())
        elif isinstance(v, dict):
            for sk in ("name", "title", "label", "value"):
                sv = v.get(sk)
                if isinstance(sv, str) and sv.strip():
                    lines.append(sv.strip())
    return lines


def build_episode_pyramid(
    beats: list[dict[str, Any]],
    fact_check_text: str,
    allowed_nums: set[str],
    *,
    chat_fn: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """Pass 1：通读全篇口播与核查台账，生成结构化 EpisodePyramid（双锚定每节实体与数字）。"""
    caller = chat_fn or _default_chat_json
    script_lines = [
        f"#{b['beat_idx']} ({b['kind']}): {str(b.get('text') or '')[:120]}"
        for b in beats
    ]
    prompt = (
        "请通读全篇口播与核查台账，输出全篇信息金字塔 JSON（EpisodePyramid）：\n"
        "- core_contrast：1 句核心反差（<=24字）\n"
        "- sections：把全片划分为 3–8 个连续主题节，每节含 beat_range([start_idx, end_idx])、heading(<=10字)、"
        "takeaway(<=22字)、grounded_entities(本节口播与台账同时出现的实体/参数列表)、grounded_numbers(仅本节口播与台账交集数字)\n"
        "- ordered_steps：有序实操步骤数组（每项 <=18字）\n"
        "- pitfall_boundaries：避坑边界数组（每项 <=18字）\n\n"
        f"【事实核查台账（合法数字={sorted(allowed_nums)[:30]}）】\n{fact_check_text[:1800]}\n\n"
        f"【全篇分拍口播】\n" + "\n".join(script_lines) + "\n\n"
        '只输出紧凑 JSON：{"core_contrast":"...","sections":[...],"ordered_steps":[...],"pitfall_boundaries":[...]}'
    )
    resp = caller(prompt, system=CONDITION_B_SYSTEM_PROMPT, tier="text", timeout=90, retries=1)
    if not isinstance(resp, dict) or not resp.get("sections"):
        return {
            "core_contrast": "",
            "sections": [],
            "ordered_steps": [],
            "pitfall_boundaries": [],
        }
    # 确定性过滤每节 grounded_numbers：只留本节口播窗口 ∩ allowed_nums
    beat_by_idx = {int(b["beat_idx"]): str(b.get("text") or "") for b in beats}
    for sec in resp.get("sections") or []:
        if not isinstance(sec, dict):
            continue
        br = sec.get("beat_range") or [0, len(beats) - 1]
        lo = int(br[0]) if isinstance(br, list) and len(br) >= 1 else 0
        hi = int(br[1]) if isinstance(br, list) and len(br) >= 2 else lo
        win_txt = " ".join(beat_by_idx.get(i, "") for i in range(lo, hi + 1))
        win_nums = extract_spoken_number_tokens(win_txt) & allowed_nums
        sec["grounded_numbers"] = sorted(win_nums)
    return resp


def _build_beat_brief_entry(beat: dict[str, Any], allowed_nums: set[str], neighbor_text: str) -> dict[str, Any]:
    tid = str(beat.get("template_id") or "")
    txt = str(beat.get("text") or "")
    spoken_nums = sorted(extract_spoken_number_tokens(neighbor_text) & allowed_nums)
    entry: dict[str, Any] = {
        "idx": int(beat["beat_idx"]),
        "kind": beat["kind"],
        "text": txt,
        "spoken_nums": spoken_nums,
        "polarity": "negative" if is_negative_polarity_context(txt) else "neutral_or_positive",
    }
    if beat["kind"] == "mg":
        entry["template_id"] = tid
        entry["need_fields"] = build_llm_schema_hint(tid)
        if tid in DEMO_MICRO_EVENT_TEMPLATES:
            entry["need_fields"] += ", micro_labels(3-4项不重复短标签每项4-10字)"
    elif beat["kind"] == "aroll_full":
        entry["need_fields"] = (
            "sticker_label('上行(2-5字)/下行(2-4字)'非对称自足观点，len(上行)!=len(下行)且两行总字<=10，严禁4字/4字对联与'这个/出来/任何'开头，保留否定词), "
            "overlay_text(5-11字自带主语与判断的完整短语，反例必须带✗或避坑且禁标✓，正面去AI感禁误标✗), overlay_sub(2-6字)"
        )
    else:
        entry["need_fields"] = (
            "overlay_text(5-11字自带主语与判断的完整短语，反例必须带✗或避坑且禁标✓，正面去AI感禁误标✗), overlay_sub(2-6字), "
            "micro_labels(3-4项不重复短标签每项4-10字)"
        )
    if any(pat.search(txt) for _num, pat in _CHAPTER_STEP_PATTERNS):
        entry["need_fields"] += ", chapter_title(4-8字完整章节短标题)"
    return entry


def _check_structural_shell_and_slots(ref: dict[str, Any], tid: str, txt: str, lines: list[str]) -> list[str]:
    issues: list[str] = []
    if tid not in _TERMINAL_TEMPLATES:
        if sum(1 for ln in lines if _RE_FOUR_COLON.match(ln)) >= 2:
            issues.append("four_char_colon_shell")
        slots = count_repeating_slots(tid, ref) if tid else 0
        if slots >= 3:
            clause_cnt = len([c for c in re.split(r"[，,。！？!?；;：:]|(?:先|再|最后|接着|然后|、)", txt) if len(c.strip()) >= 3])
            han_cnt = len(re.findall(r"[\u4e00-\u9fff]", txt))
            distinct_claims = max(1, clause_cnt, han_cnt // 14)
            if slots / float(distinct_claims) > BULLET_SLOT_STUFFING_RATIO_MAX:
                issues.append(f"slot_stuffing:{slots}/{distinct_claims}")
    # 检测数组条目全员恰好 4 字对称壳（4char_slot_shell）与 toggle_stub (<=2字)
    for arr_k in ("tickets", "items", "steps", "cards", "bars", "toggles"):
        arr = ref.get(arr_k)
        if not isinstance(arr, list) or len(arr) < 2:
            continue
        heads = [str(it.get("title") or it.get("label") or "").strip() for it in arr if isinstance(it, dict)]
        if len(heads) >= 2 and all(_RE_EXACT_4_HAN.match(h) for h in heads):
            issues.append(f"4char_slot_shell:{arr_k}")
        if arr_k == "toggles" and any(0 < len(h) <= 2 for h in heads):
            issues.append("toggle_stub")
    # 检测同卡标量复读（如 headline_bottom == stamp, kicker == badge）
    scalar_vals = [
        str(ref[k]).strip()
        for k in ("kicker", "headline_top", "headline_bottom", "title", "stamp", "badge", "line1", "line2")
        if isinstance(ref.get(k), str) and len(str(ref[k]).strip()) >= 2
    ]
    if len(scalar_vals) != len(set(scalar_vals)):
        issues.append("duplicate_scalar_in_card")
    if any(str(ref.get("kicker") or "").strip() == hk for hk in EMPTY_HOOK_KICKERS):
        issues.append("empty_hook_kicker")
    return issues


def _check_sticker_and_overlay_defects(ref: dict[str, Any], txt: str, lines: list[str]) -> list[str]:
    issues: list[str] = []
    stk = str(ref.get("sticker_label") or "").strip()
    if stk:
        if _RE_FOUR_COUPLET.match(stk):
            issues.append(f"four_char_couplet:{stk}")
        parts = [p.strip() for p in re.split(r"[/｜|]+", stk) if p.strip()]
        if (
            len(parts) < 2
            or any(FILLER_STICKER_HEAD_RE.match(p) for p in parts)
            or any(not (2 <= len(p) <= 6) for p in parts[:2])
            or (len(parts[0]) + len(parts[1]) > 10)
        ):
            issues.append(f"invalid_sticker:{stk}")
    ml = ref.get("micro_labels")
    if isinstance(ml, list):
        cleaned_ml = [str(x).strip() for x in ml if str(x).strip()]
        if len(cleaned_ml) != len(set(cleaned_ml)):
            issues.append("micro_labels_duplicate")
    ov_t = str(ref.get("overlay_text") or "")
    if is_negative_polarity_context(txt) and ("✓" in ov_t or (ov_t and not _RE_NEGATION_CARD.search(ov_t))):
        issues.append(f"overlay_polarity_missing_neg:{ov_t}")
    for ln in lines:
        if len(ln) <= 12 and check_copy_phrase_issues(ln, spoken_text=txt):
            issues.append(f"phrase_issue:{ln}")
            break
    return issues


def _diagnose_single_beat(
    ref: dict[str, Any],
    txt: str,
    win_txt: str,
    win_allowed: set[str],
    prev_lines: list[str],
    tid: str = "",
) -> tuple[list[str], list[str]]:
    lines = _collect_refined_lines(ref)
    blob = " ".join(lines)
    issues: list[str] = [f"ai_slop:{s}" for s in _AI_SLOP_PHRASES if s in blob]
    issues.extend(f"placeholder:{ph}" for ph in FORBIDDEN_TEMPLATE_PLACEHOLDERS if ph in blob)
    if redlines.scan(blob, scope="spoken") or "$" in blob:
        issues.append("redline_or_dollar")
    if any(m in blob for m in BANNED_META_SCREEN_TERMS):
        issues.append("meta_jargon")

    issues.extend(_check_structural_shell_and_slots(ref, tid, txt, lines))
    issues.extend(_check_sticker_and_overlay_defects(ref, txt, lines))

    if win_txt and lines:
        c4, s4 = _non_entity_4grams("".join(lines)), _non_entity_4grams(win_txt)
        if c4 and (len(c4 & s4) / float(len(c4))) > BULLET_VERBATIM_4GRAM_P90_MAX:
            issues.append(f"verbatim_4gram_overlap:{len(c4 & s4) / float(len(c4)):.2f}")

    for i in range(len(lines)):
        for j in range(i + 1, len(lines)):
            if len(lines[i]) >= 4 and len(lines[j]) >= 4 and _jaccard(lines[i], lines[j]) >= 0.45:
                issues.append(f"intra_redundancy(改写其中一条消除词重叠):{lines[i][:12]}~{lines[j][:12]}")
                break

    long_cur = [a for a in lines if len(a) >= 4]
    long_prev = [b for b in prev_lines if len(b) >= 4]
    if long_cur and long_prev and max(_jaccard(a, b) for a in long_cur for b in long_prev) >= 0.55:
        issues.append("cross_shot_redundancy")

    if unanchored := sorted(extract_spoken_number_tokens(blob) - win_allowed):
        issues.append(f"unanchored_numbers:{unanchored[:4]}")
    if any(_RE_DANGLING_PRONOUN_HEAD.match(ln) for ln in lines):
        issues.append("dangling_pronoun")
    if txt and _RE_NEGATION_SPOKEN.search(txt) and not _RE_NEGATION_CARD.search(blob):
        issues.append("negation_swallowed")
    return issues, lines


def diagnose_refined_beats(
    beats: list[dict[str, Any]],
    refined_map: dict[int, dict[str, Any]],
    allowed_nums: set[str],
) -> dict[int, list[str]]:
    """纯生产可用确定性诊断（零 held-out 裁判或真值泄漏），驱动 Round 2 定向重写。"""
    beat_by_idx = {int(b["beat_idx"]): b for b in beats}
    ordered_idxs = [int(b["beat_idx"]) for b in beats]
    diags: dict[int, list[str]] = {}
    prev_lines: list[str] = []

    for pos, idx in enumerate(ordered_idxs):
        ref = refined_map.get(idx)
        if not isinstance(ref, dict):
            continue
        win_idxs = [ordered_idxs[p] for p in range(max(0, pos - 1), min(len(ordered_idxs), pos + 2))]
        win_txt = " ".join(str(beat_by_idx[wi].get("text") or "") for wi in win_idxs)
        win_allowed = extract_spoken_number_tokens(win_txt) & allowed_nums
        tid = str(beat_by_idx[idx].get("template_id") or "")
        issues, lines = _diagnose_single_beat(
            ref, str(beat_by_idx[idx].get("text") or ""), win_txt, win_allowed, prev_lines, tid=tid
        )
        if issues:
            diags[idx] = issues
        prev_lines = lines
    return diags


def _call_batch_with_completeness(
    chunk: list[dict[str, Any]],
    pyramid: dict[str, Any],
    fact_check_text: str,
    allowed_nums: set[str],
    beat_by_idx: dict[int, dict[str, Any]],
    *,
    chat_fn: Callable[..., Any],
    strict: bool,
    errors: list[str],
    batch_label: str,
) -> dict[int, dict[str, Any]]:
    """执行单批 LLM 映射，并对缺失拍次自动做 <=5 拍子分批重试；严格模式绝不静默丢拍。"""
    out: dict[int, dict[str, Any]] = {}
    requested_idxs = [int(b["beat_idx"]) for b in chunk]

    def _run_sub(sub: list[dict[str, Any]], tag: str) -> None:
        brief = []
        for b in sub:
            bi = int(b["beat_idx"])
            nb_txt = " ".join(str(beat_by_idx[k]["text"]) for k in (bi - 1, bi, bi + 1) if k in beat_by_idx)
            brief.append(_build_beat_brief_entry(b, allowed_nums, nb_txt))
        pyr_compact = {
            "core_contrast": pyramid.get("core_contrast", ""),
            "ordered_steps": (pyramid.get("ordered_steps") or [])[:6],
            "pitfall_boundaries": (pyramid.get("pitfall_boundaries") or [])[:6],
        }
        prompt = (
            f"基于全篇金字塔为以下拍次生成屏幕卡片文案（{tag}），覆盖 need_fields 全部标量与数组字段：\n"
            f"【EpisodePyramid】\n{json.dumps(pyr_compact, ensure_ascii=False)}\n\n"
            f"【事实核查台账】\n{fact_check_text[:1500]}\n\n"
            f"【待生成拍次】\n{json.dumps(brief, ensure_ascii=False)}\n\n"
            '只输出紧凑 JSON：{"beats":[{"idx":0,"intent":"<=18字", ...对应need_fields全部字段}]}'
        )
        for tier_name, timeout_s, retries_n in (("text", 90, 1), ("fast", 60, 0)):
            try:
                resp = chat_fn(
                    prompt,
                    system=CONDITION_B_SYSTEM_PROMPT,
                    tier=tier_name,
                    timeout=timeout_s,
                    retries=retries_n,
                )
                items = resp.get("beats", []) if isinstance(resp, dict) else []
                added = 0
                for it in items:
                    if isinstance(it, dict) and "idx" in it:
                        out[int(it["idx"])] = it
                        added += 1
                if added > 0:
                    return
                errors.append(f"{tag} ({tier_name}): 返回空 beats")
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{tag} ({tier_name}): {exc}")

    _run_sub(chunk, batch_label)
    missing = [b for b in chunk if int(b["beat_idx"]) not in out]
    if missing and strict:
        sub_step = min(5, max(1, len(missing)))
        for si in range(0, len(missing), sub_step):
            _run_sub(missing[si : si + sub_step], f"{batch_label}-retry-{si // sub_step + 1}")
    # Only return items for requested indices
    return {k: v for k, v in out.items() if k in requested_idxs}


def refine_editorial_copy_pyramid(
    beats: list[dict[str, Any]],
    fact_check_text: str,
    allowed_nums: set[str],
    *,
    strict: bool = True,
    batch_size: int = 14,
    max_round2_passes: int = 3,
    chat_fn: Callable[..., Any] | None = None,
) -> tuple[dict[int, dict[str, Any]], dict[str, Any]]:
    """完整两段式金字塔导演入口：Pass 1 -> Pass 2 Round 1 (100% 完整性) -> 确定性 Round 2 定向打回重写。"""
    if not beats:
        return {}, {"pyramid": {}, "round2_rewritten": 0}

    caller = chat_fn or _default_chat_json
    beat_by_idx = {int(b["beat_idx"]): b for b in beats}
    errors: list[str] = []

    # Pass 1: EpisodePyramid
    try:
        pyramid = build_episode_pyramid(beats, fact_check_text, allowed_nums, chat_fn=caller)
    except Exception as exc:  # noqa: BLE001
        if strict:
            raise RuntimeError(
                f"[m06] Pass 1 EpisodePyramid 生成失败（LLM 观点提炼覆盖率不足 0/{len(beats)}）: {exc}"
            ) from exc
        pyramid = {"core_contrast": "", "sections": [], "ordered_steps": [], "pitfall_boundaries": []}

    # Pass 2 Round 1: Batched full-field mapping with 100% completeness sub-chunk retry
    out: dict[int, dict[str, Any]] = {}
    step = max(1, int(batch_size))
    chunks = [beats[i : i + step] for i in range(0, len(beats), step)]
    for ci, chunk in enumerate(chunks, start=1):
        part = _call_batch_with_completeness(
            chunk,
            pyramid,
            fact_check_text,
            allowed_nums,
            beat_by_idx,
            chat_fn=caller,
            strict=strict,
            errors=errors,
            batch_label=f"batch-{ci}/{len(chunks)}",
        )
        out.update(part)

    missing_final = [int(b["beat_idx"]) for b in beats if int(b["beat_idx"]) not in out]
    ratio = len(out) / max(1, len(beats))
    if strict and missing_final:
        raise RuntimeError(
            f"[m06] LLM 观点提炼覆盖率不足（{len(out)}/{len(beats)} = {ratio:.1%} < 100%，缺失拍={missing_final[:8]}），"
            f"生产态禁止静默回退机械切片！错误摘要: {' | '.join(errors[-3:])}；"
            "若仅需离线调试/干跑，请显式传入 --opt allow_rule_copy_fallback=1"
        )

    # Mandatory Deterministic Round 2 Targeted Rewrite (up to max_round2_passes)
    rewritten_total = 0
    for r2_pass in range(1, max(0, int(max_round2_passes)) + 1):
        diags = diagnose_refined_beats(beats, out, allowed_nums)
        if not diags:
            break
        failed_idxs = sorted(diags.keys())
        sub_step = 8
        for si in range(0, len(failed_idxs), sub_step):
            sub_idxs = failed_idxs[si : si + sub_step]
            fix_items = []
            for fi in sub_idxs:
                b = beat_by_idx[fi]
                nb_txt = " ".join(str(beat_by_idx[k]["text"]) for k in (fi - 1, fi, fi + 1) if k in beat_by_idx)
                entry = _build_beat_brief_entry(b, allowed_nums, nb_txt)
                entry["previous_draft"] = out.get(fi, {})
                entry["deterministic_defects"] = diags[fi]
                fix_items.append(entry)
            r2_prompt = (
                f"以下拍次未通过确定性质量门禁（Round 2 第 {r2_pass} 轮），请逐条彻底消除 deterministic_defects：\n"
                "- 禁止 AI 套话、四字冒号壳、四字阵列壳（4char_slot_shell：阵列条目标题不要清一色4字）、四字对联、占位词、跨拍数字串题、同卡/跨镜复读与脱稿代词开头；\n"
                "- 严禁引入 spoken_nums 以外的新数字，数字卡 suffix 须与单位一致；反例必须带 ✗ 或避坑且禁标 ✓；\n"
                "- 若含 intra_redundancy，重写 subtitle/items/highlights 使每行只讲全新增量事实，不复读标题；overlay_text 须 5-9 字自带主语与判断。\n\n"
                f"【事实核查台账】\n{fact_check_text[:1200]}\n\n"
                f"【待修复拍次】\n{json.dumps(fix_items, ensure_ascii=False)}\n\n"
                '只输出修复后的紧凑 JSON：{"beats":[{"idx":0,"intent":"<=18字", ...对应need_fields字段}]}'
            )
            try:
                resp = caller(r2_prompt, system=CONDITION_B_SYSTEM_PROMPT, tier="text", timeout=90, retries=0)
                for it in (resp.get("beats", []) if isinstance(resp, dict) else []):
                    if isinstance(it, dict) and "idx" in it and int(it["idx"]) in sub_idxs:
                        out[int(it["idx"])] = it
                        rewritten_total += 1
            except Exception as exc:  # noqa: BLE001
                logging.warning("[m06] Round 2 定向重写子批失败 (pass=%d): %s", r2_pass, exc)

    remaining_diags = diagnose_refined_beats(beats, out, allowed_nums)
    meta = {
        "pyramid": pyramid,
        "round2_rewritten": rewritten_total,
        "remaining_defect_beats": sorted(remaining_diags.keys()),
    }
    return out, meta
