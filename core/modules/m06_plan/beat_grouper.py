"""M06 语义句界合拍、跨拍防劈词护栏与口播短语清洗深模块。"""
from __future__ import annotations

import re
from typing import Any

from modules.m06_plan.mg_props import numbers_in, sanitize_text_value
from shared.copy_rules import (
    DANGLING_HEAD_CHARS,
    UNSPLITTABLE_BIGRAMS,
    check_copy_phrase_issues,
    extract_semantic_phrases,
    is_valid_tail,
    strip_spoken_fillers,
    trim_semantic_phrase,
)

try:
    import jieba  # type: ignore[import-untyped]
except Exception:  # noqa: BLE001
    jieba = None

_RE_TOKEN = re.compile(r"[\u4e00-\u9fff]{2,4}|[A-Za-z][A-Za-z0-9._-]{1,24}|\d+(?:\.\d+)?%?")
_RE_NUM = re.compile(r"\d+(?:,\d{3})*(?:\.\d+)?(?:[%万亿倍个天小时分钟月年]|Stars?|美元|美金|人民币)?")
_RE_EN_ENTITY = re.compile(r"\b[A-Za-z][A-Za-z0-9._-]{2,24}\b")

_TRANSITION_STARTERS = (
    "所以", "但是", "不过", "其实", "顺着", "另外", "最后", "总结", "比如", "第一", "第二",
    "核心", "问题", "方法", "接下来", "而且", "那我", "那他", "那这", "这家", "以前", "大家",
    "我觉得", "我已经", "它有", "你也可以", "基本上",
)

_CODE_KEYWORDS = (
    "github", "git", "clone", "开源", "代码", "命令", "部署", "终端", "脚本", "python",
    "api", "cli", "sdk", "docker", "仓库", "安装", "编译", "接口", "树莓派", "硬件", "固件",
)
_COMPARE_KEYWORDS = (
    "对比", "以前", "现在", "两条", "要不然", "或者", "vs", "还是", "区别", "传统",
    "几小时", "几天", "几分钟", "优劣", "取舍", "误区", "正解", "反而", "差距", "提升",
)
_PROCESS_KEYWORDS = (
    "流程", "步骤", "自动", "一键", "按钮", "工作流", "流水线", "端到端", "巡检", "诊断",
    "问诊", "质检", "产线", "工序", "流转", "闭环", "调度", "分诊", "生成", "第一步", "第二步",
    "制造", "教学", "课程", "配音", "字幕", "剪辑",
)
_UNPACK_KEYWORDS = (
    "挂牌", "交易市场", "资产", "核心", "拆解", "机制", "模式", "架构", "分层", "套餐",
    "方案包", "权益", "定价", "模块", "套件", "规格", "医疗", "机器人", "供应链", "商业",
)
_PAIN_KEYWORDS = (
    "折磨", "问题", "坑", "撞", "一样", "公共", "耗时", "重复", "短板", "不好",
    "痛点", "雷同", "波动", "误差", "漏检", "瓶颈", "返工", "风险", "误报", "延误",
)
_CTA_KEYWORDS = (
    "笔记", "清单", "资料", "自取", "评论区", "点赞", "收藏", "关注", "地址", "仓库", "教程",
)
_PUNCHLINE_KEYWORDS = (
    "不值钱", "值钱", "执行力", "真相", "本质", "护城河", "差异化", "关键", "核心结论",
    "更关键", "决定", "上限", "落地", "业务流",
)

_STOP_SHORT_WORDS: frozenset[str] = frozenset({
    "这个", "那个", "这些", "那些", "因为", "所以", "但是", "不过", "其实", "已经",
    "还是", "可以", "能够", "需要", "直接", "完全", "非常", "真的", "我们", "他们",
    "你们", "自己", "什么", "怎么", "为什么", "如果", "只要", "然后", "而且", "或者",
    "就是", "没有", "不是", "这样", "那样", "一套", "一个", "很多", "大家", "里面",
})

# 严禁将内部脚本结构术语或硬编码兜底词放上成片屏幕
BANNED_META_SCREEN_TERMS: tuple[str, ...] = (
    "深度真相",
    "互动收尾",
    "开场钩子",
    "内容赛道",
    "全链痛点",
    "过渡总结",
    "行动号召",
    "赛道举例",
    "核心认知",
    "结构总结",
    "收尾互动",
    "开头引入",
    "痛点引出",
)

_CN_DIGIT_MAP: dict[str, int] = {
    "零": 0, "〇": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4,
    "五": 5, "六": 6, "七": 7, "八": 8, "九": 9,
}
_CN_UNIT_MAP: dict[str, int] = {"十": 10, "百": 100, "千": 1000}
_RE_CN_NUM = re.compile(r"[一二两三四五六七八九十百千万亿]+")
_RE_ARABIC_WITH_SCALE = re.compile(r"(\d+(?:\.\d+)?)\s*([万亿])")

_RE_INTENT_PREFIX = re.compile(r"^(?:claim|process|compare|evidence|hook|result|data|number|cta|list)\s*[：:]\s*", re.IGNORECASE)
_RE_LEADING_FILLER = re.compile(
    r"^(?:也就是说|所以说|一般而言|这个时候|接下来|然后|其实|就是|所以|那么|不过|另外|而且|下面|现在|我们|大家|那|你|我)[，,、：:\s]*"
)
_RE_LEADING_STEP = re.compile(r"^(?:第[一二三四五1-5]步|步骤[一二三四五1-5])[，,、：:\s]*")
_RE_LEADING_CONVO = re.compile(
    r"^(?:先别着急|别着急|就是|怎么才能做出|怎么才能|如何才能|怎么去|如何去|先把|先去|你要先|你先|我是把它直接叫成|我是直接|跑)[，,、：:\s]*"
)
_RE_MID_FILLER_TAIL = re.compile(
    r"(?:我是|你是|他是|她是|我们|你们|他们|这个|那个|这种|那种|就是|其实|然后|所以|因为|那|只|很|也|都|就|再|还|又|才|却|把|被|给|在|和|与|或|的|了|着|过)$"
)
_RE_MID_FRAGMENT_HEAD = re.compile(r"^(?:我是|你是|他是|那|这|多中|人点|象|的|了|和|与|在|把|被|给|只|很|也|都|就)")
_RE_BAD_MICRO_SUBSTR = ("任何", "为什么", "一般而言", "这个时候", "怎么", "他们", "我们", "你们", "我是", "你是", "他是", "人点", "多中")
_RE_STEP_IN_PHRASE = re.compile(r"第[一二三四五1-5]步|步骤[一二三四五1-5]")
_CHAPTER_STEP_FALLBACKS: tuple[str, ...] = (
    "核心思路拆解",
    "关键实操步骤",
    "进阶创意方法",
    "效果验收清单",
    "收口总结复盘",
)
_STEP_BOUNDARY_PREFIXES: tuple[str, ...] = (
    "第一步", "第二步", "第三步", "那第一步", "那第二步", "那第三步", "不同平台", "整个流程", "如果说",
)


def parse_chinese_numeral(raw: str) -> int | None:
    """将中文数字（含十/百/千/万/亿，如 五十三 / 十五万 / 两百）解析为整数。"""
    s = str(raw or "").strip()
    if not s or not all(ch in _CN_DIGIT_MAP or ch in _CN_UNIT_MAP or ch in ("万", "亿") for ch in s):
        return None
    if s in ("一", "二", "两", "三", "四", "五", "六", "七", "八", "九"):
        return _CN_DIGIT_MAP[s]

    def _parse_section(sec: str) -> int:
        total = 0
        num = 0
        for ch in sec:
            if ch in _CN_DIGIT_MAP:
                num = _CN_DIGIT_MAP[ch]
            elif ch in _CN_UNIT_MAP:
                unit = _CN_UNIT_MAP[ch]
                total += (num if num != 0 else 1) * unit
                num = 0
        return total + num

    total_all = 0
    rem = s
    if "亿" in rem:
        left, rem = rem.split("亿", 1)
        total_all += (_parse_section(left) or 1) * 100_000_000
    if "万" in rem:
        left, rem = rem.split("万", 1)
        total_all += (_parse_section(left) or 1) * 10_000
    if rem:
        total_all += _parse_section(rem)
    return total_all if total_all > 0 else None


def extract_spoken_number_tokens(text: str) -> set[str]:
    """统一复用 shared/copy_rules.py 数字解析器（支持中文十/百/千/万/亿、九成->90 及口语量词豁免）。"""
    from shared.copy_rules import extract_spoken_number_tokens as _shared_extract
    return _shared_extract(text) | set(numbers_in(str(text or "")))


def _contains_meta_jargon(text: str) -> bool:
    s = str(text or "").strip()
    return any(term in s for term in BANNED_META_SCREEN_TERMS)


def _visual_cjk_units(text: str) -> float:
    return sum(0.58 if ord(ch) <= 127 else 1.0 for ch in str(text or ""))


def _opt_bool(opts: dict[str, Any], key: str, default: bool) -> bool:
    if key not in opts:
        return default
    v = opts[key]
    if isinstance(v, bool):
        return v
    return str(v).strip().lower() not in ("0", "false", "no", "off", "")


def _clean_text(text: str, max_len: int = 24) -> str:
    s = sanitize_text_value(str(text or "")).replace("\n", " ").strip()
    s = re.sub(r"\s+", " ", s).replace("$", "")
    s = re.sub(r"不是(.{1,12})而是", r"\1，更看", s)
    s = strip_spoken_fillers(s)
    if len(s) > max_len or check_copy_phrase_issues(s, allow_long_sentence=(max_len > 10)):
        s = trim_semantic_phrase(s, max_len)
    return s.rstrip("，。、：；- ")


def _strip_leading_fillers(text: str) -> str:
    s = str(text or "").strip()
    fillers = (
        "那这个", "也就是说", "所以说", "实际上", "基本上", "比如说", "然后", "而且", "并且",
        "但是", "不过", "其实", "那我", "那他", "那这", "那就", "那", "就是", "像", "这个", "那个",
        "你得先去", "你也可以", "大家自己去", "页当中", "频", "有点像",
    )
    changed = True
    while changed and s:
        changed = False
        for fl in fillers:
            if s.startswith(fl) and len(s) > len(fl) + 2:
                s = s[len(fl) :].strip()
                changed = True
                break
    return s


def _strip_unverified_numbers(text: str, allowed_nums: set[str]) -> str:
    if not text:
        return text

    def _repl(m: re.Match[str]) -> str:
        tok = m.group(0)
        num_core = re.sub(r"[^0-9.]", "", tok)
        if not num_core:
            return tok
        if num_core in allowed_nums or num_core.rstrip("0").rstrip(".") in allowed_nums:
            return tok
        return ""

    cleaned = re.sub(r"\d+(?:,\d{3})*(?:\.\d+)?[%万亿倍个天小时分钟月年]?", _repl, text)
    return re.sub(r"\s{2,}", " ", cleaned).strip()


def _extract_verified_facts(fact_check_text: str) -> list[dict[str, str]]:
    facts: list[dict[str, str]] = []
    for raw_line in (fact_check_text or "").splitlines():
        line = sanitize_text_value(raw_line).strip(" -*•\t")
        if not line or line.startswith("#") or line.startswith(">"):
            continue
        clean_ln = re.sub(r"[`*_]", "", line)
        nums = re.findall(r"(\d+(?:,\d{3})*(?:\.\d+)?)\s*(万\+|万|亿|%|个|倍|Stars?|美金|元|条|月|秒|字|套|张|种)?", clean_ln)
        if not nums:
            continue
        label = ""
        if "：" in clean_ln:
            label = clean_ln.split("：", 1)[0].strip()
        elif ":" in clean_ln:
            label = clean_ln.split(":", 1)[0].strip()
        label = re.sub(r"（[^）]*）|\([^)]*\)", "", label).strip()[:8]
        for num_str, unit in nums:
            core = num_str.replace(",", "")
            if len(core) == 4 and core.startswith("202"):
                continue
            disp = f"{num_str}{unit}" if unit else num_str
            facts.append({
                "num": core,
                "display": disp,
                "unit": unit,
                "label": label or "实测数据",
                "line": clean_ln,
            })
    return facts


def _find_matching_verified_facts(
    beat_text: str,
    verified_facts: list[dict[str, str]],
    allowed_nums: set[str],
) -> list[dict[str, str]]:
    """严格匹配「本拍口播实说数字 ∩ 核查台账」事实（带量词单位一致性护栏，杜绝 6字 误匹配 6张）。"""
    hits: list[dict[str, str]] = []
    seen_num: set[str] = set()
    bt_nums = extract_spoken_number_tokens(beat_text)
    if not bt_nums:
        return hits

    unit_chars = "套种张项步次倍秒分时天月年元万亿%字条款"
    # 同数字存在多条台账事实（如 5秒 vs 5套）时，优先选单位与本拍口播匹配的条目
    def _unit_affinity(f: dict[str, str]) -> int:
        fu = str(f.get("unit") or "").strip()
        if not fu or fu[0] not in unit_chars:
            return 1
        m_exact = re.search(rf"{re.escape(f['num'])}\s*(?:个|来)?{re.escape(fu[0])}", beat_text)
        return 0 if m_exact else 2

    ordered_facts = sorted(verified_facts, key=_unit_affinity)
    for f in ordered_facts:
        fnum = f["num"]
        if fnum not in bt_nums or fnum not in allowed_nums or fnum in seen_num:
            continue
        f_unit = str(f.get("unit") or "").strip()
        if f_unit and f_unit[0] in unit_chars:
            m_bt = re.search(rf"{re.escape(fnum)}\s*(?:个|来)?([{unit_chars}])", beat_text)
            if m_bt and m_bt.group(1) != f_unit[0]:
                continue
        hits.append(f)
        seen_num.add(fnum)
    return hits


def _compute_word_tier_cues(
    start: float,
    end: float,
    words_list: list[dict[str, Any]],
    *,
    count: int = 3,
    early_settle: bool = False,
) -> list[dict[str, Any]]:
    dur = max(0.6, end - start)
    seg_words = [
        w for w in (words_list or [])
        if float(w.get("start", -1.0)) >= start - 0.05 and float(w.get("start", -1.0)) <= end - 0.05
    ]

    def _is_anchor(wtxt: str) -> bool:
        return bool(re.search(r"\d|[A-Za-z]{2,}|万|亿|%|倍|度|秒|分钟|小时|元|开源|自动|核心|关键|实测|对比|风险|误差|精准|稳定|提升|降低|流程|闭环", wtxt or ""))

    if seg_words:
        anchor_words = [w for w in seg_words if _is_anchor(str(w.get("w", "")))]
        first_key = anchor_words[0] if anchor_words else seg_words[min(2, len(seg_words) - 1)]
        mid_target = start + dur * (0.36 if early_settle else 0.44)
        sync_cand = (
            min(anchor_words, key=lambda w: abs(float(w["start"]) - mid_target))
            if anchor_words
            else min(seg_words, key=lambda w: abs(float(w["start"]) - mid_target))
        )
        late_target = start + dur * (0.58 if early_settle else 0.72)
        rev_cand = min(seg_words, key=lambda w: abs(float(w["start"]) - late_target))

        t_lead = max(start + 0.04, min(start + dur * 0.25, float(first_key["start"]) - 0.08))
        t_sync = max(t_lead + 0.18, min(end - 0.40, max(start + 0.08, float(sync_cand["start"]))))
        t_reveal = max(t_sync + 0.20, min(end - 0.16, float(rev_cand["start"]) + 0.05))
    else:
        t_lead = start + dur * 0.12
        t_sync = start + dur * (0.38 if early_settle else 0.44)
        t_reveal = start + dur * (0.62 if early_settle else 0.74)

    if early_settle:
        t_lead = min(t_lead, start + 0.28)
        t_sync = min(t_sync, start + min(0.78, dur * 0.35))
        t_reveal = min(t_reveal, start + min(1.08, dur * 0.48))

    raw = [round(t_lead, 3), round(t_sync, 3), round(t_reveal, 3)]
    for i in range(1, len(raw)):
        if raw[i] <= raw[i - 1] + 0.08:
            raw[i] = round(min(end - 0.10, raw[i - 1] + 0.18), 3)
    return [{"index": i, "t": raw[i]} for i in range(min(count, len(raw)))]


def _classify_beat_type(text: str, idx: int, total: int, verified_hits: list[dict[str, str]]) -> str:
    low = text.lower()
    if idx == 0:
        return "hook"
    if idx >= total - 1:
        return "punchline"
    if any(k in low for k in _CTA_KEYWORDS):
        return "cta"
    if any(k in low for k in _PUNCHLINE_KEYWORDS):
        return "punchline"
    if verified_hits and (len(verified_hits) >= 2 or bool(extract_spoken_number_tokens(text))):
        return "number"
    if any(k in low for k in _COMPARE_KEYWORDS):
        return "compare"
    if any(k in low for k in _PROCESS_KEYWORDS):
        return "process"
    if any(k in low for k in _CODE_KEYWORDS):
        return "example"
    return "claim"


def is_cross_beat_word_split(prev_text: str, next_text: str) -> bool:
    """检测相邻两拍边界是否劈开了一个双字或多字中文词（如 视|频、服|务）。"""
    a = str(prev_text or "").rstrip()
    b = str(next_text or "").lstrip()
    if not a or not b:
        return False
    # 标点结尾天然是安全边界
    if a[-1] in "，。！？、；：,.!?;:":
        return False
    pair = a[-1] + b[0]
    if not re.match(r"^[\u4e00-\u9fff]{2}$", pair):
        return False
    if pair in UNSPLITTABLE_BIGRAMS:
        return True
    if jieba is not None:
        window = a[-4:] + b[:4]
        split_pos = len(a[-4:])
        cur_pos = 0
        for tok in jieba.lcut(window):
            nxt_pos = cur_pos + len(tok)
            if cur_pos < split_pos < nxt_pos and len(tok) >= 2:
                return True
            cur_pos = nxt_pos
    return False


def _repair_cross_beat_splits(groups: list[list[dict[str, Any]]], max_beat_dur: float) -> list[list[dict[str, Any]]]:
    """当相邻组边界出现跨拍劈词时，优先移句或合并（放宽硬劈词容差），杜绝词中切刀。"""
    if len(groups) <= 1:
        return groups
    repaired: list[list[dict[str, Any]]] = [list(groups[0])]
    for raw_g in groups[1:]:
        g = list(raw_g)
        prev_txt = "".join(str(s["text"]) for s in repaired[-1])
        next_txt = "".join(str(s["text"]) for s in g)
        if is_cross_beat_word_split(prev_txt, next_txt):
            comb_dur = float(g[-1]["end"]) - float(repaired[-1][0]["start"])
            if comb_dur <= max_beat_dur + 2.2:
                repaired[-1].extend(g)
                continue
            # 1) 尝试把下一组首句左移进上一组（消除边界劈词且不制造新劈词）
            if len(g) > 1:
                cand_left = prev_txt + str(g[0]["text"])
                cand_right = "".join(str(s["text"]) for s in g[1:])
                if not is_cross_beat_word_split(cand_left, cand_right):
                    repaired[-1].append(g.pop(0))
                    repaired.append(g)
                    continue
            # 2) 尝试把上一组末句右移进下一组
            if len(repaired[-1]) > 1:
                cand_left2 = "".join(str(s["text"]) for s in repaired[-1][:-1])
                cand_right2 = str(repaired[-1][-1]["text"]) + next_txt
                if not is_cross_beat_word_split(cand_left2, cand_right2):
                    moved = repaired[-1].pop()
                    repaired.append([moved, *g])
                    continue
            # 3) 硬跨拍劈词放宽合并容差至 max_beat_dur + 3.8s
            if comb_dur <= max_beat_dur + 3.8:
                repaired[-1].extend(g)
                continue
        repaired.append(g)
    return repaired


def _repair_beat_splits_final(beats: list[dict[str, Any]], max_beat_dur: float) -> list[dict[str, Any]]:
    """在 _cap_beat_count 之后的最终拍级防劈词扫描：消除任何残留跨拍劈词边界。"""
    if len(beats) <= 1:
        return beats
    out: list[dict[str, Any]] = [dict(beats[0])]
    for b in beats[1:]:
        prev = out[-1]
        if is_cross_beat_word_split(str(prev["text"]), str(b["text"])):
            comb_dur = float(b["end"]) - float(prev["start"])
            if comb_dur <= max_beat_dur + 3.8:
                prev["sids"] = list(prev["sids"]) + list(b["sids"])
                prev["end"] = b["end"]
                prev["duration_s"] = round(float(prev["end"]) - float(prev["start"]), 3)
                prev["text"] = str(prev["text"]) + str(b["text"])
                continue
        out.append(dict(b))
    for idx, bt in enumerate(out):
        bt["beat_idx"] = idx
    return out


def _should_split_group(
    cur: list[dict[str, Any]],
    sent: dict[str, Any],
    *,
    is_opening: bool,
    target_avg: float,
    max_beat_dur: float,
) -> bool:
    txt = str(sent["text"]).strip()
    cur_start = 0.0 if is_opening else float(cur[0]["start"])
    cur_dur = float(cur[-1]["end"]) - cur_start
    next_dur = float(sent["end"]) - cur_start
    cur_tail_txt = str(cur[-1]["text"])
    if is_opening:
        if cur_dur >= 3.2 and not is_cross_beat_word_split(cur_tail_txt, txt) and (
            next_dur > 4.6 or any(txt.startswith(st) for st in _TRANSITION_STARTERS)
        ):
            return True
        return not (next_dur <= 4.5 or is_cross_beat_word_split(cur_tail_txt, txt))
    if is_cross_beat_word_split(cur_tail_txt, txt) and next_dur <= max_beat_dur + 1.8:
        return False
    return (
        any(txt.startswith(bp) for bp in _STEP_BOUNDARY_PREFIXES)
        or next_dur > max_beat_dur
        or (cur_dur >= target_avg - 0.65 and any(txt.startswith(st) for st in _TRANSITION_STARTERS))
        or (cur_dur >= target_avg and next_dur > target_avg + 0.8)
        or (cur_dur >= 2.2 and any(k in txt.lower() for k in ("github", "开源", "核心问题", "关键转折", "第一步", "第二步", "第三步", "最后总结")))
    )


def _cap_beat_count(beats: list[dict[str, Any]], max_beats: int = 44) -> list[dict[str, Any]]:
    step_protect = ("第一步", "第二步", "第三步", "那第一步", "那第二步", "那第三步", "整个流程", "如果说")
    while len(beats) > max_beats:
        best_i, best_dur = -1, 1e9
        for i in range(1, len(beats) - 1):
            nxt_txt = str(beats[i + 1]["text"]).strip()
            if any(nxt_txt.startswith(sp) for sp in step_protect):
                continue
            comb = beats[i]["duration_s"] + beats[i + 1]["duration_s"]
            if comb < best_dur:
                best_dur, best_i = comb, i
        if best_i < 0:
            break
        a, b = beats[best_i], beats[best_i + 1]
        a["sids"] = a["sids"] + b["sids"]
        a["end"] = b["end"]
        a["duration_s"] = round(a["end"] - a["start"], 3)
        a["text"] = a["text"] + b["text"]
        beats.pop(best_i + 1)
    for idx, b in enumerate(beats):
        b["beat_idx"] = idx
    return beats


def _group_sentences_generic(
    sentences: list[dict[str, Any]],
    duration_s: float,
) -> list[dict[str, Any]]:
    """通用导演合拍器：语义句界合拍 + jieba 跨拍防劈词护栏 + 长片拍数上限保护。"""
    if not sentences:
        raise ValueError("words.json 缺少 sentences，无法规划画面")

    n_s = len(sentences)
    if n_s <= 6:
        return [
            {
                "beat_idx": i,
                "sids": [str(s["sid"])],
                "start": round(0.0 if i == 0 else float(s["start"]), 3),
                "end": round(duration_s if i == n_s - 1 else float(s["end"]), 3),
                "duration_s": round((duration_s if i == n_s - 1 else float(s["end"])) - (0.0 if i == 0 else float(s["start"])), 3),
                "text": str(s["text"]),
            }
            for i, s in enumerate(sentences)
        ]

    if duration_s >= 220.0:
        target_avg, max_beat_dur = 5.4, 7.4
    elif duration_s >= 160.0:
        target_avg, max_beat_dur = 5.0, 6.6
    elif duration_s >= 90.0:
        target_avg, max_beat_dur = 4.6, 5.85
    else:
        target_avg, max_beat_dur = 4.2, 5.85

    groups: list[list[dict[str, Any]]] = []
    cur: list[dict[str, Any]] = []
    for sent in sentences:
        if not cur:
            cur.append(sent)
            continue
        if _should_split_group(cur, sent, is_opening=(not groups), target_avg=target_avg, max_beat_dur=max_beat_dur):
            groups.append(cur)
            cur = [sent]
        else:
            cur.append(sent)
    if cur:
        groups.append(cur)

    groups = _repair_cross_beat_splits(groups, max_beat_dur)

    merged: list[list[dict[str, Any]]] = []
    for g in groups:
        gdur = float(g[-1]["end"]) - float(g[0]["start"])
        if merged and gdur < 2.2:
            prev_dur = float(merged[-1][-1]["end"]) - float(merged[-1][0]["start"])
            if prev_dur + gdur <= 6.4:
                merged[-1].extend(g)
                continue
        merged.append(g)

    beats: list[dict[str, Any]] = []
    for idx, g in enumerate(merged):
        st = 0.0 if idx == 0 else float(g[0]["start"])
        en = float(duration_s) if idx == len(merged) - 1 else float(g[-1]["end"])
        beats.append({
            "beat_idx": idx,
            "sids": [str(s["sid"]) for s in g],
            "start": round(st, 3),
            "end": round(en, 3),
            "duration_s": round(en - st, 3),
            "text": "".join(str(s["text"]) for s in g),
        })
    for i in range(len(beats) - 1):
        beats[i + 1]["start"] = beats[i]["end"]
        beats[i + 1]["duration_s"] = round(beats[i + 1]["end"] - beats[i + 1]["start"], 3)
    capped = _cap_beat_count(beats, max_beats=44)
    return _repair_beat_splits_final(capped, max_beat_dur)


def _extract_clauses(text: str, allowed_nums: set[str]) -> list[str]:
    clean = _strip_unverified_numbers(sanitize_text_value(text), allowed_nums)
    phrases = extract_semantic_phrases(clean, min_len=2, max_len=8, max_items=6)
    if phrases:
        return phrases
    fb = trim_semantic_phrase(clean, 8)
    return [fb] if len(fb) >= 2 else ["核心要点"]


def _derive_short_label(text: str, fallback: str = "核心拆解") -> str:
    t = sanitize_text_value(text)
    for ph in extract_semantic_phrases(t, min_len=2, max_len=4, max_items=6):
        if ph not in _STOP_SHORT_WORDS and not _contains_meta_jargon(ph) and not check_copy_phrase_issues(ph):
            return ph
    for ph in extract_semantic_phrases(t, min_len=2, max_len=6, max_items=4):
        trimmed = trim_semantic_phrase(ph, 4)
        if 2 <= len(trimmed) <= 4 and trimmed not in _STOP_SHORT_WORDS and not _contains_meta_jargon(trimmed) and not check_copy_phrase_issues(trimmed):
            return trimmed
    fb = trim_semantic_phrase(fallback, 4)
    return fb if len(fb) >= 2 else "核心拆解"


def _is_valid_aroll_pair(p1: str, p2: str, spoken_text: str = "") -> bool:
    from shared.copy_rules import FILLER_STICKER_HEAD_RE, FOUR_CHAR_COUPLET_RE
    if not (2 <= len(p1) <= 4 and 2 <= len(p2) <= 4):
        return False
    pair = f"{p1}/{p2}"
    if FOUR_CHAR_COUPLET_RE.match(pair):
        return False
    if FILLER_STICKER_HEAD_RE.match(p1) or FILLER_STICKER_HEAD_RE.match(p2):
        return False
    if _contains_meta_jargon(pair) or check_copy_phrase_issues(pair, spoken_text=spoken_text):
        return False
    return True


def _derive_aroll_pair(text: str, allowed_nums: set[str], used_pairs: set[str]) -> str:
    from shared.copy_rules import FILLER_STICKER_HEAD_RE
    t = _strip_unverified_numbers(sanitize_text_value(text), allowed_nums)
    cand_words: list[str] = []
    seen_w: set[str] = set()
    for ph in extract_semantic_phrases(t, min_len=2, max_len=4, max_items=12):
        if ph in _STOP_SHORT_WORDS or _contains_meta_jargon(ph) or ph in seen_w or FILLER_STICKER_HEAD_RE.match(ph) or check_copy_phrase_issues(ph, spoken_text=text):
            continue
        seen_w.add(ph)
        cand_words.append(ph)
    if len(cand_words) < 2:
        for ph in extract_semantic_phrases(t, min_len=2, max_len=7, max_items=8):
            tr = trim_semantic_phrase(ph, 4)
            if 2 <= len(tr) <= 4 and tr not in _STOP_SHORT_WORDS and not _contains_meta_jargon(tr) and not FILLER_STICKER_HEAD_RE.match(tr) and tr not in seen_w and not check_copy_phrase_issues(tr, spoken_text=text):
                seen_w.add(tr)
                cand_words.append(tr)
    if not cand_words:
        cand_words = [_derive_short_label(t)]

    for i, p1 in enumerate(cand_words):
        for j, p2 in enumerate(cand_words):
            if i == j:
                continue
            pair = f"{p1}/{p2}"
            if _is_valid_aroll_pair(p1, p2, text) and pair not in used_pairs:
                used_pairs.add(pair)
                return pair

    p1 = cand_words[0][:4] if not FILLER_STICKER_HEAD_RE.match(cand_words[0]) else "实操"
    # 至少一侧保持 2-3 字非对称结构，绝不产出 4字/4字 对联壳
    for fb in ("实测", "要点", "核验", "结论", "避坑", "拆解", "关键", "方法"):
        if fb == p1:
            continue
        pair = f"{p1}/{fb}"
        if _is_valid_aroll_pair(p1, fb, text) and pair not in used_pairs:
            used_pairs.add(pair)
            return pair
    pair = f"{p1[:3]}/要点"
    used_pairs.add(pair)
    return pair


def _clean_lead_text(raw: str) -> str:
    s = _RE_INTENT_PREFIX.sub("", str(raw or "").strip()).strip()
    s = re.sub(r"^[，,。！？、；：\s]+", "", s)
    prev = None
    while s and s != prev:
        prev = s
        s = _RE_LEADING_FILLER.sub("", s)
        s = _RE_LEADING_STEP.sub("", s)
        s = _RE_LEADING_CONVO.sub("", s)
        s = s.strip("，,、：: ")
    return s


def _clean_phrase_edges(ph: str) -> str:
    s = str(ph or "").strip(" ，,。！？、；：:.-")
    prev = None
    while s and s != prev:
        prev = s
        s = _RE_LEADING_FILLER.sub("", s)
        s = _RE_MID_FRAGMENT_HEAD.sub("", s)
        s = _RE_MID_FILLER_TAIL.sub("", s)
        s = s.strip(" ，,。！？、；：:.-")
    return s


def _extract_clean_micro_phrases(spoken_text: str, intent: str = "") -> list[str]:
    raw = _RE_INTENT_PREFIX.sub("", str(spoken_text or intent or "").strip()).strip()
    if not raw:
        return []
    raw_clean = _clean_lead_text(raw)
    candidates: list[str] = []
    seen: set[str] = set()
    for src in (raw_clean, _RE_INTENT_PREFIX.sub("", str(intent or "").strip()).strip()):
        if not src:
            continue
        for cl in (p.strip() for p in re.split(r"[，,。！？!?；;\s]+", src) if p.strip()):
            c = _clean_lead_text(cl)
            for piece in re.split(r"(?:我是|你是|他是|就是|所以|然后|其实|而且|但是|不过|哪怕|如果|因为|也就是说|所以说)", c):
                pc = piece.strip()
                while len(pc) > 2 and pc[0] in DANGLING_HEAD_CHARS:
                    pc = pc[1:]
                for ph in extract_semantic_phrases(pc, min_len=2, max_len=6, max_items=6):
                    ph_c = _clean_phrase_edges(ph)
                    if (
                        len(ph_c) < 2
                        or ph_c in seen
                        or ph_c in _STOP_SHORT_WORDS
                        or _contains_meta_jargon(ph_c)
                        or _RE_STEP_IN_PHRASE.search(ph_c)
                        or not is_valid_tail(ph_c)
                        or check_copy_phrase_issues(ph_c)
                        or ph_c[0] in DANGLING_HEAD_CHARS
                        or any(bad in ph_c for bad in _RE_BAD_MICRO_SUBSTR)
                    ):
                        continue
                    seen.add(ph_c)
                    candidates.append(ph_c)
    return candidates


def derive_chapter_slate_title(text: str, number: str = "01") -> str:
    """提炼语义完整的 4–8 字章节牌短标题，先剥离句首口水词与步骤前缀，严禁 text[:4] 硬截。"""
    cleaned = _clean_lead_text(text)
    clean_cands: list[str] = []
    seen: set[str] = set()
    for piece in re.split(r"(?:我是|你是|他是|就是|所以|然后|其实|也就是说|所以说|怎么才能|如何才能|先别着急|别着急)", cleaned):
        pc = _clean_lead_text(piece)
        if not pc:
            continue
        for ph in extract_semantic_phrases(pc, min_len=2, max_len=8, max_items=10):
            ph_s = _clean_phrase_edges(_clean_lead_text(ph))
            if (
                len(ph_s) < 2
                or ph_s in seen
                or ph_s in _STOP_SHORT_WORDS
                or _contains_meta_jargon(ph_s)
                or _RE_STEP_IN_PHRASE.search(ph_s)
                or not is_valid_tail(ph_s)
                or check_copy_phrase_issues(ph_s)
                or any(bad in ph_s for bad in _RE_BAD_MICRO_SUBSTR)
            ):
                continue
            seen.add(ph_s)
            clean_cands.append(ph_s)

    for ph in clean_cands:
        if 4 <= len(ph) <= 8:
            return ph
    for i, a in enumerate(clean_cands):
        for b in clean_cands[i + 1 :]:
            if a in b or b in a:
                continue
            combo = f"{a}{b}"
            if 4 <= len(combo) <= 8 and is_valid_tail(combo) and not check_copy_phrase_issues(combo):
                return combo
    if clean_cands:
        kw = clean_cands[0]
        if 2 <= len(kw) <= 3:
            suffix = "实操" if number in ("01", "02") else "拆解"
            cand = f"{kw}{suffix}"
            if 4 <= len(cand) <= 8 and not check_copy_phrase_issues(cand):
                return cand
        trimmed = trim_semantic_phrase(kw, 8)
        if 4 <= len(trimmed) <= 8 and is_valid_tail(trimmed) and not check_copy_phrase_issues(trimmed):
            return trimmed
    try:
        idx_num = max(1, min(5, int(str(number).strip() or "1")))
    except ValueError:
        idx_num = 1
    return _CHAPTER_STEP_FALLBACKS[(idx_num - 1) % len(_CHAPTER_STEP_FALLBACKS)]
