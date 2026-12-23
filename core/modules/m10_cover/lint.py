"""M10 封面文字与生图 Prompt 契约 Lint（原子步 10.8，含 G3/G4 实证硬闸，全函数 CC < 30）。"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from shared import redlines
from shared.contract import paths

from modules.m10_cover.vault import BIGHEAD_FORMS, SLOTS, TYPOGRAPHY_SPECS

XHS_BANNED_TERMS: tuple[str, ...] = (
    "深度解析", "底层逻辑", "赋能", "颠覆认知", "效率翻倍", "全网最全", "保姆级干货",
    "家人们", "宝子们", "全网最低", "必爆", "100%", "日赚", "躺赚", "白捡",
    "刷爆卡", "刷爆", "吓死人", "坑惨90%人",
)

BANNED_FACE_LIGHTING: tuple[str, ...] = (
    "DSLR", "85mm portrait", "85mm f/1.4", "studio softbox", "beauty dish", "airbrushed skin",
)

BANNED_CYBER_SLOP: tuple[str, ...] = (
    "shattered glass", "blue sparks", "lightning bolts", "hud ticks", "3d github logo", "neon wireframe head",
)

# G4 硬闸：禁止在 AI 生图 Prompt 里正向指令画人物白边/贴纸描边（白边由本地 border.py 唯一施加）；
# 否定句（如「不要给人物描白边或贴纸边框」）通过 _has_positive_phrase 自动豁免。
WHITE_BORDER_IN_PROMPT_PHRASES: tuple[str, ...] = (
    "纯白描边",
    "白色描边",
    "描白边",
    "加白边",
    "纯白贴纸描边",
    "人物外圈白边",
    "贴纸白边",
    "white sticker border",
    "white outline around person",
    "white outline around the person",
    "white cutout border",
)

CODE_LEAK_RE = re.compile(
    r"\b(?:R[1-4]_[a-z0-9_]+|L[1-5]_[a-z0-9_]+|M(?:0[1-9]|1[0-8])|T0[1-9]|W[1-8]|TR-(?:0[1-9]|1[0-5]))\b"
)

NEGATION_PREFIX_RE = re.compile(
    r"(?:DO NOT|DON'T|ZERO|NO|WITHOUT|NEVER|NOT|NON-|禁止|不要|不加|无|严禁|切忌)\s*[^.!?\n;。；，,]{0,40}$",
    re.IGNORECASE,
)

FORBIDDEN_EMPTY_STYLE_RE = re.compile(
    r"clean minimalist|zero clutter|sterile empty",
    re.IGNORECASE,
)


def cjk_units(s: str) -> int:
    """每个汉字或连续英文/数字词元记 1 个单位（与验收脚本一致）。"""
    return len(re.findall(r"[\u4e00-\u9fff]", s)) + len(re.findall(r"[A-Za-z0-9]+", s))


def _has_positive_phrase(prompt: str, phrase: str) -> bool:
    for m in re.finditer(re.escape(phrase), prompt, re.IGNORECASE):
        before = prompt[max(0, m.start() - 60) : m.start()]
        if not NEGATION_PREFIX_RE.search(before):
            return True
    return False


def has_positive_white_border_instruction(prompt: str) -> str | None:
    """G4 硬闸检测：若 image_prompt 含正向画白边/人物贴纸描边指令返回命中短语，允许否定句。"""
    for phrase in WHITE_BORDER_IN_PROMPT_PHRASES:
        if _has_positive_phrase(prompt, phrase):
            return phrase
    return None


def _lint_copy_fields(meta: dict[str, Any], anti_spoiler_blacklist: list[str] | None) -> list[dict[str, str]]:
    errors: list[dict[str, str]] = []
    hl = str(meta.get("headline") or "").strip()
    note_title = str(meta.get("note_title") or "").strip()
    kicker = meta.get("kicker")
    labels = list(meta.get("labels") or [])
    cands = list(meta.get("headline_candidates") or [])

    u = cjk_units(hl)
    if not (2 <= u <= 6 or (hl.rstrip().endswith(("?", "？")) and u <= 14)):
        errors.append({"code": "HEADLINE_BUDGET", "message": f"主标题字数不合规则: {hl!r} ({u} units)"})
    if len(cands) < 10 or not all(str(x.get("why") or "").strip() for x in cands):
        errors.append({"code": "CANDIDATES_INCOMPLETE", "message": f"候选不足 10 条或缺少理由: {len(cands)}"})
    if hl not in [str(x.get("text") or "").strip() for x in cands]:
        errors.append({"code": "HEADLINE_NOT_IN_CANDIDATES", "message": f"主标题不在候选列表中: {hl!r}"})

    if not note_title or len(note_title) > 20:
        errors.append({"code": "NOTE_TITLE_LEN", "message": f"笔记标题长度超限: {note_title!r} ({len(note_title)})"})
    if hl and hl in note_title:
        errors.append({"code": "NOTE_TITLE_COPIES_HEADLINE", "message": f"笔记标题照抄了主标题: {note_title!r}"})
    if kicker and len(str(kicker)) > 10:
        errors.append({"code": "KICKER_LEN", "message": f"引题超 10 字: {kicker!r}"})
    if len(labels) > 2 or any(len(str(x)) > 6 for x in labels):
        errors.append({"code": "LABELS_INVALID", "message": f"场景标签数量或字数超限: {labels}"})

    all_text = " ".join([hl, note_title, str(kicker or "")] + [str(x) for x in labels])
    if rl_hits := redlines.scan(all_text, scope="cover"):
        errors.append({"code": "REDLINE_HIT", "message": f"命中红线词: {rl_hits[:5]}"})
    for term in XHS_BANNED_TERMS:
        if term in all_text:
            errors.append({"code": "XHS_BANNED_TERM", "message": f"命中平台禁词: {term}"})
    for sp in (anti_spoiler_blacklist or []):
        sp_s = str(sp).strip()
        if sp_s and sp_s.lower() in all_text.lower():
            errors.append({"code": "SPOILER_LEAK", "message": f"封面文字剧透了黑名单工具名: {sp_s}"})
    return errors


def _lint_draws_structure(draws: list[dict[str, Any]], history_forms: set[str] | None) -> list[dict[str, str]]:
    errors: list[dict[str, str]] = []
    if len(draws) != 3:
        errors.append({"code": "DRAW_COUNT", "message": f"抽卡数应为 3，实际 {len(draws)}"})
    if {d.get("slot") for d in draws} != set(SLOTS):
        errors.append({"code": "SLOTS_MISMATCH", "message": f"槽位不完整: {[d.get('slot') for d in draws]}"})
    for d in draws:
        if d.get("slot") == "proportion_bighead" and d.get("form_id") not in BIGHEAD_FORMS:
            errors.append({"code": "BIGHEAD_INVALID", "message": f"大小头槽位用了非大小头形态: {d.get('form_id')}"})
    if history_forms:
        overlap = {d.get("form_id") for d in draws} & set(history_forms)
        if overlap:
            errors.append({"code": "HISTORY_OVERLAP", "message": f"抽中了近期已用形态: {sorted(overlap)}"})
    if len({d.get("typography") for d in draws}) != 3 or any(d.get("typography") not in TYPOGRAPHY_SPECS for d in draws):
        errors.append({"code": "TYPOGRAPHY_INVALID", "message": f"3 张字体造型必须互不相同且在 A–F 中: {[d.get('typography') for d in draws]}"})
    if len({d.get("trigger") for d in draws}) != 3:
        errors.append({"code": "TRIGGER_DUPLICATE", "message": f"3 张触发点必须互不相同: {[d.get('trigger') for d in draws]}"})
    return errors


def _lint_single_draw_prompt(
    idx: int,
    d: dict[str, Any],
    hl: str,
    rp_dir: Path,
    em_dir: Path,
) -> list[dict[str, str]]:
    errors: list[dict[str, str]] = []
    refs = [Path(r).resolve() for r in (d.get("refs") or [])]
    if sum(r.parent == rp_dir for r in refs) < 1:
        errors.append({"code": "REFS_REAL_PHOTO_SHORT", "message": f"抽卡{idx} 缺少真人锚点照 real_anchor_01"})
    if sum(r.parent == em_dir for r in refs) < 1:
        errors.append({"code": "REFS_MASTER_SHORT", "message": f"抽卡{idx} 缺少表情母版"})
    if not all(r.exists() for r in refs):
        errors.append({"code": "REFS_MISSING_FILE", "message": f"抽卡{idx} 存在不存在的参考照"})
    if any("real_anchor_05" in str(r) for r in refs):
        errors.append({"code": "RETIRED_ANCHOR", "message": f"抽卡{idx} 使用了已退役的 real_anchor_05"})

    pr = str(d.get("prompt") or "")
    if not (f"「{hl}」" in pr or f'"{hl}"' in pr or f"“{hl}”" in pr):
        errors.append({"code": "PROMPT_MISSING_HEADLINE", "message": f"抽卡{idx} prompt 未原样包含主标题「{hl}」"})
    if "不要出现其他任何文字" not in pr and "no other text" not in pr.lower():
        errors.append({"code": "PROMPT_MISSING_TEXT_GUARD", "message": f"抽卡{idx} prompt 缺少只渲染引号内文字声明"})
    if "iPhone" not in pr:
        errors.append({"code": "PROMPT_MISSING_IPHONE", "message": f"抽卡{idx} prompt 缺少 iPhone 平光要求"})
    if FORBIDDEN_EMPTY_STYLE_RE.search(pr):
        errors.append({"code": "PROMPT_FORBIDDEN_EMPTY", "message": f"抽卡{idx} prompt 出现禁用空洞极简词"})
    if wb_hit := has_positive_white_border_instruction(pr):
        errors.append({"code": "PROMPT_WHITE_BORDER_INSTRUCT", "message": f"抽卡{idx} prompt 禁止正向要求画白边（由本地 border.py 施加）: {wb_hit}"})
    for phrase in BANNED_FACE_LIGHTING:
        if _has_positive_phrase(pr, phrase):
            errors.append({"code": "PROMPT_BANNED_LIGHTING", "message": f"抽卡{idx} prompt 出现禁用打光词: {phrase}"})
    for slop in BANNED_CYBER_SLOP:
        if _has_positive_phrase(pr, slop):
            errors.append({"code": "PROMPT_CYBER_SLOP", "message": f"抽卡{idx} prompt 出现禁用赛博垃圾词: {slop}"})
    if m_code := CODE_LEAK_RE.search(pr):
        errors.append({"code": "PROMPT_CODE_LEAK", "message": f"抽卡{idx} prompt 泄漏内部编号: {m_code.group(0)}"})
    return errors


def lint_cover_meta(
    meta: dict[str, Any],
    *,
    anti_spoiler_blacklist: list[str] | None = None,
    history_forms: set[str] | None = None,
) -> list[dict[str, str]]:
    """对 M10 产出做全量 G3/G4 契约与红线检查，返回错误列表（空列表 = 通过）。"""
    errors = _lint_copy_fields(meta, anti_spoiler_blacklist)
    draws = list(meta.get("draws") or [])
    errors.extend(_lint_draws_structure(draws, history_forms))

    hl = str(meta.get("headline") or "").strip()
    p = paths()
    rp_dir = Path(p["real_photos"]).resolve()
    em_dir = Path(p["expression_masters"]).resolve()
    for idx, d in enumerate(draws):
        errors.extend(_lint_single_draw_prompt(idx, d, hl, rp_dir, em_dir))
    return errors
