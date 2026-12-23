"""M04 口播清垢 Linter：口水词密度闸、短句节奏统计、实测/教程轨 0–15s 开场闸。"""
from __future__ import annotations

import re
from typing import Any

# 九类高频口水词（按长度降序匹配，避免「也就是说」与「就是」重复计数）
SPOKEN_FILLER_WORDS: tuple[str, ...] = (
    "也就是说",
    "然后",
    "其实",
    "就是",
    "这个",
    "这种",
    "非常",
    "进行",
    "那",
)

FILLER_DENSITY_THRESHOLD: float = 0.01  # <= 1.0%
SHORT_SENTENCE_TARGET_RANGE: tuple[int, int] = (10, 15)
TUTORIAL_TRACKS: frozenset[str] = frozenset({"karl", "qiuzhi", "tutorial"})

# 正常实词保护：以下紧跟字组合中的「那」不是口水词
PROTECTED_NA_NEXT_CHARS: frozenset[str] = frozenset(
    "个么怕里样些边种儿会时年天次位套张句段批块家群帮堆"
)

FILLER_SUGGESTIONS: dict[str, str] = {
    "那": "直接删掉句首「那」，用实词直接起句",
    "然后": "删掉或改用「接着 / 下一步」",
    "其实": "直接删掉，亮出判断更有力",
    "就是": "删掉冗余「就是」，直接说动作或结论",
    "这个": "替换为具体对象名称，减少指代模糊",
    "这种": "替换为具体特征词，增强画面感",
    "非常": "换成具体数据、对比或直接删掉",
    "进行": "删掉「进行」，直接用动词（如「进行测试」→「测一遍」）",
    "也就是说": "删掉或压短成「换句话说 / 简单说」",
}

BLOCKED_OPENING_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("凌晨刚发布", re.compile(r"凌晨刚发布|刚刚发布|重磅发布|最新发布了")),
    ("今天分享", re.compile(r"今天(?:来|给大家|跟大家|带大家)?分享|今天(?:来|给大家)?聊(?:一下|一聊)")),
    ("大家好", re.compile(r"大家好|哈喽大家好|各位观众|欢迎来到|本期视频(?:我们|给大家)?")),
)

RESULT_OR_CONTRAST_PATTERN = re.compile(
    r"(?:效果|成品|对比|前后|直接看|先看|长这样|跑通|做出来|白搭|翻倍|炸裂|一秒|三步|公开|结果|演示|原图|秒出|点击|反差|踩坑|实测|打脸|干出|流水|截一张帧|没人点|省下|零成本|\d+(?:\.\d+)?(?:万|倍|%|秒|分钟|步|套|张|元|块|美金))"
)

_VISIBLE_CHAR_RE = re.compile(r"[\u4e00-\u9fffA-Za-z0-9]")
_SENTENCE_SPLIT_RE = re.compile(r"[。！？!?]+")
_CLAUSE_SPLIT_RE = re.compile(r"[，,、；;。！？!?]+")

# 按长度降序构造非重叠口水词匹配正则；单字「那」排除正常实词后缀
_FILLER_REGEX = re.compile(
    r"也就是说|然后|其实|就是|这个|这种|非常|进行|那(?![个么怕里样些边种儿会时年天次位套张句段批块家群帮堆])"
)


def _to_clean_lines(lines_or_text: list[str] | str) -> list[str]:
    if isinstance(lines_or_text, str):
        raw = lines_or_text.splitlines()
    else:
        raw = [str(x) for x in lines_or_text]
    return [ln.strip() for ln in raw if ln.strip() and not ln.strip().startswith("#")]


def _count_visible_chars(text: str) -> int:
    return len(_VISIBLE_CHAR_RE.findall(text or ""))


def lint_spoken_script(
    lines_or_text: list[str] | str,
    *,
    track: str = "auto",
    cps: float = 6.0,
) -> dict[str, Any]:
    """对口播定稿执行三项清垢检查：口水词密度、句均字数、0–15s 开场闸。"""
    lines = _to_clean_lines(lines_or_text)
    body = "\n".join(lines)
    total_chars = _count_visible_chars(body)

    # 1. 口水词扫描与密度统计
    filler_hits: list[dict[str, Any]] = []
    filler_by_word: dict[str, int] = {w: 0 for w in SPOKEN_FILLER_WORDS}
    filler_chars = 0

    for line_idx, line in enumerate(lines):
        for m in _FILLER_REGEX.finditer(line):
            word = m.group(0)
            pos = m.start()
            ctx_start = max(0, pos - 6)
            ctx_end = min(len(line), m.end() + 8)
            filler_hits.append(
                {
                    "word": word,
                    "line_idx": line_idx,
                    "char_pos": pos,
                    "context": line[ctx_start:ctx_end],
                    "suggestion": FILLER_SUGGESTIONS.get(word, "建议删减"),
                }
            )
            filler_by_word[word] = filler_by_word.get(word, 0) + 1
            filler_chars += len(word)

    filler_count = len(filler_hits)
    filler_density = round(filler_chars / max(1, total_chars), 5)
    filler_density_pct = round(filler_density * 100.0, 2)
    filler_hit_rate_pct = round((filler_count / max(1, total_chars)) * 100.0, 2)
    filler_exceeds = filler_density > FILLER_DENSITY_THRESHOLD

    # 2. 句均字数统计（按句末标点拆句 + 按逗号拆短句）
    sentences: list[tuple[int, str, int]] = []
    clauses_lens: list[int] = []
    for line_idx, line in enumerate(lines):
        for seg in _SENTENCE_SPLIT_RE.split(line):
            seg_s = seg.strip()
            c_len = _count_visible_chars(seg_s)
            if c_len > 0:
                sentences.append((line_idx, seg_s, c_len))
        for cl in _CLAUSE_SPLIT_RE.split(line):
            cl_len = _count_visible_chars(cl.strip())
            if cl_len > 0:
                clauses_lens.append(cl_len)

    avg_sentence_chars = round(
        sum(x[2] for x in sentences) / max(1, len(sentences)), 2
    ) if sentences else 0.0
    avg_clause_chars = round(
        sum(clauses_lens) / max(1, len(clauses_lens)), 2
    ) if clauses_lens else 0.0

    target_min, target_max = SHORT_SENTENCE_TARGET_RANGE
    long_sentences = [
        {
            "line_idx": line_idx,
            "char_count": c_len,
            "preview": seg[:24] + ("…" if len(seg) > 24 else ""),
            "suggestion": f"当前 {c_len} 字，建议拆成 {target_min}–{target_max} 字短句",
        }
        for line_idx, seg, c_len in sentences
        if c_len > target_max
    ]
    sentence_rhythm_ok = target_min <= avg_sentence_chars <= target_max if sentences else True

    # 3. 实测/教程轨 0–15s 开场闸
    norm_track = str(track or "auto").strip().lower()
    is_tutorial_track = norm_track in TUTORIAL_TRACKS
    window_target_chars = max(60, int(round(15.0 * float(cps))))
    opening_buf: list[str] = []
    acc_chars = 0
    for ln in lines:
        opening_buf.append(ln)
        acc_chars += _count_visible_chars(ln)
        if acc_chars >= window_target_chars:
            break
    opening_text = "".join(opening_buf)
    # 截取前 window_target_chars 个有效字符对应的前缀（保留标点用于正则可读性）
    opening_window = opening_text[: min(len(opening_text), window_target_chars + 30)]

    blocked_openers: list[dict[str, str]] = []
    for label, pat in BLOCKED_OPENING_PATTERNS:
        m = pat.search(opening_window)
        if m:
            blocked_openers.append({"label": label, "match": m.group(0)})

    has_result_or_contrast = bool(RESULT_OR_CONTRAST_PATTERN.search(opening_window))
    opening_warnings: list[str] = []
    if blocked_openers:
        labels = "、".join(b["match"] for b in blocked_openers)
        opening_warnings.append(
            f"0–15s 开场命中禁止的新闻通稿/寒暄起手：{labels}，请改为 0 秒直出成品画面或核心反差"
        )
    if is_tutorial_track and not has_result_or_contrast:
        opening_warnings.append(
            "实测/教程轨 0–15s 未检出明确结果/成品展示或核心反差锚点，建议开场先亮成品对比"
        )

    opening_passed = (not blocked_openers) and (not is_tutorial_track or has_result_or_contrast)

    warnings: list[str] = []
    if filler_exceeds:
        top_words = sorted(
            ((w, c) for w, c in filler_by_word.items() if c > 0),
            key=lambda kv: (-kv[1], kv[0]),
        )[:4]
        top_desc = "、".join(f"「{w}」×{c}" for w, c in top_words)
        warnings.append(
            f"口水词字符密度 {filler_density_pct:.2f}% 超过阈值 1.0%（共 {filler_count} 处/{filler_chars} 字：{top_desc}）"
        )
    if avg_sentence_chars > target_max:
        warnings.append(
            f"句均字数 {avg_sentence_chars:.1f} 字偏长（实测/教程目标 {target_min}–{target_max} 字短句节奏，共 {len(long_sentences)} 句超长）"
        )
    warnings.extend(opening_warnings)

    return {
        "total_chars": total_chars,
        "filler_count": filler_count,
        "filler_chars": filler_chars,
        "filler_density": filler_density,
        "filler_density_pct": filler_density_pct,
        "filler_hit_rate_pct": filler_hit_rate_pct,
        "filler_threshold_pct": round(FILLER_DENSITY_THRESHOLD * 100.0, 2),
        "filler_exceeds_threshold": filler_exceeds,
        "filler_by_word": {w: c for w, c in filler_by_word.items() if c > 0},
        "filler_hits": filler_hits,
        "sentence_count": len(sentences),
        "avg_sentence_chars": avg_sentence_chars,
        "avg_clause_chars": avg_clause_chars,
        "target_sentence_range": [target_min, target_max],
        "sentence_rhythm_ok": sentence_rhythm_ok,
        "long_sentences": long_sentences[:12],
        "opening_gate": {
            "track": norm_track,
            "is_tutorial_track": is_tutorial_track,
            "window_chars": _count_visible_chars(opening_window),
            "blocked_openers": blocked_openers,
            "has_result_or_contrast": has_result_or_contrast,
            "passed": opening_passed,
            "warnings": opening_warnings,
        },
        "warnings": warnings,
        "passed": (not filler_exceeds) and opening_passed,
    }
