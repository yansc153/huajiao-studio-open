"""Step 6.5: Fill MG props, enforce fact-check numbers & redlines, align cues.

Sanitization and strict schema validation helpers are adapted from:
  - `_skills/huajiao-studio/scripts/fredtalk_bridge.py`:
    `sanitize_text_value`, `validate_props_strict`
"""
from __future__ import annotations

import json
import re
from typing import Any

import sys

from modules.m07_mg.validator import MGValidationError, validate_props as validate_props_m07
from shared import redlines
from shared.copy_rules import HARDCODED_UNSAFE_FREDTALK, find_hardcoded_fake_hits
from shared.llm import chat_json

_RE_NUM_UNIT = re.compile(r"\d+(?:\.\d+)?(?=\s*(?:万|%|倍|亿|美金|元|块|个|人|分钟|秒|步|星))")
_RE_NUM_ANY = re.compile(r"\d+(?:\.\d+)?")
_RE_INDEX_PREFIX = re.compile(r"^0([1-9])$")

_CN_DIGITS = {
    "01": "一", "02": "二", "03": "三", "04": "四", "05": "五",
    "06": "六", "07": "七", "08": "八", "09": "九", "10": "十",
}


def numbers_in(text: str) -> set[str]:
    """Extract numeric tokens using the same rules as acceptance checks."""
    out = set(_RE_NUM_UNIT.findall(text or ""))
    out |= {n for n in _RE_NUM_ANY.findall(text or "") if len(n.replace(".", "")) >= 2}
    return out


# Adapted from _skills/huajiao-studio/scripts/fredtalk_bridge.py: sanitize_text_value
def sanitize_text_value(text: str) -> str:
    """Strip banned characters (especially `$`) and clean whitespace."""
    if not isinstance(text, str):
        return text
    s = re.sub(r"\$\s*(\d+(?:\.\d+)?)", r"\1美金", text)
    s = s.replace("$", "美金").replace("＄", "美金")
    s = re.sub(r"\s+", " ", s).strip()
    return s


def _sanitize_disallowed_numbers(text: str, allowed_nums: set[str]) -> str:
    """Replace decorative or unverified numbers not present in fact-check."""
    if not isinstance(text, str):
        return text
    s = sanitize_text_value(text)
    if s in _CN_DIGITS and s not in allowed_nums:
        return _CN_DIGITS[s]
    m = _RE_INDEX_PREFIX.match(s)
    if m and s not in allowed_nums:
        return _CN_DIGITS.get(s, m.group(1))
    # Strip any remaining disallowed numeric tokens detected by numbers_in
    bad = numbers_in(s) - allowed_nums
    if bad:
        for bn in sorted(bad, key=len, reverse=True):
            s = s.replace(bn, "")
        s = re.sub(r"\s+", " ", s).strip()
    # Strip any redline words if accidentally generated
    for hit in redlines.scan(s, scope="spoken"):
        tok = hit.get("match", "")
        if tok and tok in s:
            s = s.replace(tok, "").strip()
    return s


def _clamp_str(val: str, max_chars: int | None) -> str:
    """Clean string without hard-slicing mid-sentence (overlength must fail validation or be abbreviated by LLM)."""
    del max_chars
    return sanitize_text_value(val)


def _coerce_value(val: Any, spec: dict[str, Any], allowed_nums: set[str]) -> Any:
    """Coerce and sanitize a single prop value against its props_schema spec."""
    t = spec.get("type", "string")
    if t == "string":
        s = str(val) if val is not None else ""
        s = _sanitize_disallowed_numbers(s, allowed_nums)
        if spec.get("enum") and s not in spec["enum"]:
            raise ValueError(f"枚举字段不匹配: {s!r} 不在允许枚举 {spec['enum']}")
        return _clamp_str(s, spec.get("max_chars"))
    if t == "number":
        try:
            num = float(val)
        except (TypeError, ValueError) as e:
            raise ValueError(f"数字字段无法解析: {val!r}") from e
        if num.is_integer():
            return int(num)
        return round(num, 2)
    if t == "boolean":
        return bool(val)
    if t == "array":
        items = val if isinstance(val, list) else ([val] if val is not None else [])
        max_i = int(spec.get("max_items", 20) or 20)
        item_schema = spec.get("item_schema")
        item_type = spec.get("item_type", "string")
        out: list[Any] = []
        for it in items[:max_i]:
            if isinstance(item_schema, dict):
                if isinstance(it, dict):
                    row: dict[str, Any] = {}
                    for ik, ispec in item_schema.items():
                        if ik in it:
                            row[ik] = _coerce_value(it[ik], ispec, allowed_nums)
                    out.append(row)
            elif item_type == "string":
                out.append(_clamp_str(_sanitize_disallowed_numbers(str(it), allowed_nums), spec.get("max_chars")))
            elif item_type == "number":
                try:
                    n = float(it)
                    out.append(int(n) if n.is_integer() else round(n, 2))
                except (TypeError, ValueError) as e:
                    raise ValueError(f"数组数字元素无法解析: {it!r}") from e
            else:
                out.append(it)
        # 项数不足 min_items 时不做占位补齐：留给 validate_props_strict 判「项数不足」
        return out
    if t == "object":
        sub = spec.get("schema") or spec.get("properties") or {}
        if not isinstance(val, dict):
            val = {}
        out_obj: dict[str, Any] = {}
        for sk, sspec in sub.items():
            if sk in val:
                out_obj[sk] = _coerce_value(val[sk], sspec, allowed_nums)
        return out_obj
    return val


# Adapted from _skills/huajiao-studio/scripts/fredtalk_bridge.py: validate_props_strict
def validate_props_strict(
    props: dict[str, Any],
    template: dict[str, Any],
    allowed_nums: set[str],
) -> list[str]:
    """Validate MG props against required fields, max_chars, `$`, redlines, and fact-check numbers."""
    errs: list[str] = []
    if not isinstance(props, dict):
        return ["props 必须是 dict"]
    ps = template.get("props_schema", {})
    for k, spec in ps.items():
        if not isinstance(spec, dict):
            continue
        if spec.get("required") and k not in props:
            errs.append(f"缺少必填字段 {k}")
        if k in props:
            v = props[k]
            if isinstance(v, str):
                if spec.get("required") and not v.strip():
                    errs.append(f"字段 {k} 为空")
                if spec.get("max_chars") and len(v) > int(spec["max_chars"]):
                    errs.append(f"字段 {k} 超长 ({len(v)} > {spec['max_chars']})")
                if len(v.strip()) == 1 and int(spec.get("max_chars") or 0) >= 6 and k in ("title", "label", "highlight", "tagline", "verdict", "caption"):
                    errs.append(f"字段 {k} 疑似残缺孤字 ({v!r})")
            if spec.get("type") == "array" and isinstance(v, list):
                min_i = spec.get("min_items")
                max_i = spec.get("max_items")
                if spec.get("required") and len(v) == 0:
                    errs.append(f"数组 {k} 不能为空")
                if min_i and len(v) < int(min_i):
                    errs.append(f"数组 {k} 项数不足 ({len(v)} < {min_i})")
                if max_i and len(v) > int(max_i):
                    errs.append(f"数组 {k} 项数过多 ({len(v)} > {max_i})")

    # 嵌套结构（含 item_schema）直接复用 M07 校验器，保证 M06 与下游 M07 规则完全一致
    tid = str(template.get("id", ""))
    if tid in HARDCODED_UNSAFE_FREDTALK:
        errs.append(f"模板 {tid} 含硬编码假数据，严禁选用")
    try:
        validate_props_m07(tid, props, template)
    except MGValidationError as e:
        errs.append(f"嵌套校验(M07规则): {e}")
    blob = json.dumps(props, ensure_ascii=False)
    fake_hits = find_hardcoded_fake_hits(props)
    if fake_hits:
        errs.append(f"包含禁止的模板默认假数据/串题占位词: {fake_hits[:4]}")
    if "$" in blob:
        errs.append("props 中包含禁用符号 $")
    rl_hits = redlines.scan(blob, scope="spoken")
    if rl_hits:
        errs.append(f"命中红线词: {rl_hits[:3]}")
    used_nums = numbers_in(blob)
    bad_nums = used_nums - allowed_nums
    if bad_nums:
        errs.append(f"包含未在核查台账中出现的数字: {sorted(bad_nums)}")
    for phrase in ("破亿",):
        if phrase in blob:
            errs.append(f"包含未入台账的夸大说法: {phrase}")
    return errs


def extract_facts_ref(props: dict[str, Any], fact_check_text: str) -> list[str]:
    """Return lines from 02_fact_check.md supporting numbers in props."""
    blob = json.dumps(props, ensure_ascii=False)
    nums = sorted(numbers_in(blob))
    if not nums:
        return []
    fc_lines = [ln.strip() for ln in fact_check_text.splitlines() if ln.strip() and not ln.strip().startswith("#")]
    refs: list[str] = []
    seen: set[str] = set()
    for n in nums:
        for ln in fc_lines:
            if n in ln and ln not in seen:
                refs.append(ln[:160])
                seen.add(ln)
                break
    return refs


def build_word_aligned_cues(
    beat: dict[str, Any],
    props: dict[str, Any],
    template: dict[str, Any],
    words_list: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Align cues[].t to spoken word timestamps in words.json within [beat.start, beat.end]."""
    b_start = float(beat["start"])
    b_end = float(beat["end"])
    cues_schema = template.get("cues_schema") or []
    n_cues = max(1, min(len(cues_schema) if isinstance(cues_schema, list) and cues_schema else 2, 4))

    # Words inside this beat
    in_words = [
        w for w in words_list
        if float(w.get("start", -1.0)) >= b_start - 0.05 and float(w.get("start", 99999.0)) <= b_end + 0.05
    ]

    # Try to align to spoken digits/numbers from props first
    prop_nums = sorted(numbers_in(json.dumps(props, ensure_ascii=False)), key=len, reverse=True)
    hit_times: list[float] = []
    for w in in_words:
        wt = str(w.get("w", ""))
        if any(ch.isdigit() for ch in wt) or any(pn in wt for pn in prop_nums):
            t_val = round(min(b_end, max(b_start, float(w["start"]))), 3)
            if not hit_times or abs(t_val - hit_times[-1]) >= 0.25:
                hit_times.append(t_val)

    # Fill remaining cue times evenly inside [b_start + 0.1, b_end - 0.1]
    span = max(0.1, b_end - b_start)
    if len(hit_times) < n_cues:
        for k in range(n_cues):
            t_even = round(min(b_end, max(b_start, b_start + span * ((k + 0.35) / (n_cues + 0.35)))), 3)
            if len(hit_times) < n_cues and all(abs(t_even - ht) >= 0.15 for ht in hit_times):
                hit_times.append(t_even)

    hit_times = sorted(hit_times)[:n_cues]
    if not hit_times:
        hit_times = [round(b_start + min(0.2, span * 0.2), 3)]

    return [{"index": idx, "t": t} for idx, t in enumerate(hit_times)]


def fill_mg_batch(
    items: list[tuple[dict[str, Any], dict[str, Any]]],
    fact_check_text: str,
    words_list: list[dict[str, Any]],
    *,
    use_llm: bool = True,
) -> dict[tuple[int, str], dict[str, Any] | None]:
    """Step 6.5 批量填参：一次 LLM 调用填多段，严格校验后附 cues 与 facts_ref。

    填参缺失或校验不过的项返回 None（调用方会禁用该 beat+template 组合并重排），
    绝不写入「核心要点」/0/[] 等占位内容。
    """
    if not use_llm:
        raise ValueError("MG props 填参必须使用 LLM；离线占位填充会产生假数据，已被禁止")
    out: dict[tuple[int, str], dict[str, Any] | None] = {}
    if not items:
        return out

    allowed_nums = numbers_in(fact_check_text)
    req_list = []
    for beat, tpl in items:
        ps = tpl.get("props_schema", {})
        schema_compact = {
            k: {
                key: v[key]
                for key in ("type", "required", "max_chars", "min_items", "max_items", "item_type", "item_schema", "enum")
                if isinstance(v, dict) and key in v
            }
            for k, v in ps.items()
            if isinstance(v, dict) and v.get("required")
        }
        req_list.append({
            "beat_idx": int(beat["beat_idx"]),
            "template_id": tpl["id"],
            "title": tpl.get("title", ""),
            "spoken": beat["text"],
            "intent": beat["intent"],
            "required_schema": schema_compact,
        })

    prompt = (
        "你是短视频动效文案填充专家。请一次性为下面每个 MG 项填写 required_schema 中的所有必填字段。\n"
        "硬规则：1) 不超 max_chars；2) 禁止 `$`（用美金/元）；3) 出现的数字必须全部来自允许集合 "
        f"{sorted(allowed_nums)}，禁止编造编号 01/02（用一/二代替）或无关数字；4) 无红线词；"
        "5) 口播里出现但未写入核查台账的数字，严禁写进任何字段；对不上台账的拍不要填数字。\n\n"
        f"待填列表：\n{json.dumps(req_list, ensure_ascii=False)}\n\n"
        f"核查台账节选：\n{fact_check_text[:1500]}\n\n"
        '只输出紧凑 JSON：{"items":[{"beat_idx":0,"template_id":"...","props":{...}}]}'
    )

    resp = chat_json(prompt, tier="fast", timeout=60)
    raw_items = resp.get("items", []) if isinstance(resp, dict) else (resp if isinstance(resp, list) else [])
    resp_by_key: dict[tuple[int, str], dict[str, Any]] = {}
    for it in raw_items:
        if isinstance(it, dict) and "beat_idx" in it and "template_id" in it and isinstance(it.get("props"), dict):
            resp_by_key[(int(it["beat_idx"]), str(it["template_id"]))] = it["props"]

    for beat, tpl in items:
        key = (int(beat["beat_idx"]), tpl["id"])
        cand_props = resp_by_key.get(key)
        if cand_props is None:
            print(f"[m06] 6.5 批量填参缺失 beat={key[0]} tpl={key[1]} → 禁用该组合等待重排",
                  file=sys.stderr, flush=True)
            out[key] = None
            continue
        ps = tpl.get("props_schema", {})
        coerced: dict[str, Any] = {}
        try:
            for k, spec in ps.items():
                if not isinstance(spec, dict):
                    continue
                if k in cand_props:
                    coerced[k] = _coerce_value(cand_props[k], spec, allowed_nums)
        except ValueError as e:
            print(f"[m06] 6.5 beat={key[0]} tpl={key[1]} 填参内容不可用({e}) → 禁用该组合等待重排",
                  file=sys.stderr, flush=True)
            out[key] = None
            continue
        errs = validate_props_strict(coerced, tpl, allowed_nums)
        if errs:
            print(f"[m06] 6.5 beat={key[0]} tpl={key[1]} 校验失败({'; '.join(errs)[:160]}) → 禁用该组合等待重排",
                  file=sys.stderr, flush=True)
            out[key] = None
            continue
        out[key] = {
            "template_id": tpl["id"],
            "props": coerced,
            "cues": build_word_aligned_cues(beat, coerced, tpl, words_list),
            "facts_ref": extract_facts_ref(coerced, fact_check_text),
        }
    return out
