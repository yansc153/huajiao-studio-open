"""M03 Step 3.2–3.4：看着真素材写口播初稿 + 红线/数字自检 + 30 秒口喷弹药卡。

旧代码搬运说明：
- 机器标签清理（MACHINE_TAG_RE / strip_machine_tags）与字数统计（count_han）
  参考并改编自 `_skills/huajiao-studio/scripts/step4_script_engine.py`（`strip_machine_tags`）。
- 爆款开场与收尾硬门禁（PRESS_RELEASE_OPENERS / LOW_AROUSAL_CLOSERS / check_viral_gates）
  参考并改编自 `_skills/huajiao-studio/scripts/script_viral_gate.py`（`evaluate_viral_gates`）。
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from shared import contract, llm, redlines

from .fact_check import extract_significant_numbers, sanitize_dollar

# 源自 _skills/huajiao-studio/scripts/step4_script_engine.py :: MACHINE_TAG_RE
MACHINE_TAG_RE = re.compile(
    r"(\[[^\]]{1,30}\]|【[^】]{1,30}】|\(\d{1,2}:\d{2}(?:-\d{1,2}:\d{2})?\)|^\s*#{1,6}\s+|\*\*|__|`)",
    re.MULTILINE,
)

# 源自 _skills/huajiao-studio/scripts/script_viral_gate.py :: PRESS_RELEASE_OPENERS / LOW_AROUSAL_CLOSERS
PRESS_RELEASE_OPENERS: tuple[str, ...] = (
    "凌晨",
    "刚刚发布",
    "今天分享",
    "最近很火",
    "今天给大家",
    "刚放了一个",
    "刚放了个",
    "今天我们来聊",
    "大家好",
    "哈喽",
    "欢迎来到",
)

LOW_AROUSAL_CLOSERS: tuple[str, ...] = (
    "真希望",
    "希望以后",
    "希望后面",
    "总而言之",
    "综上所述",
    "期待未来",
    "总的来说",
    "今天就聊到这",
    "今天差不多就到这",
    "下期见",
    "我们下期见",
    "拜拜",
    "点赞关注不迷路",
)

_HAN_RE = re.compile(r"[\u4e00-\u9fff]")
_SENT_SPLIT_RE = re.compile(r"(?<=[。！？!?])\s*|\n+")

CPS_TARGET = 6.0
MIN_DRAFT_HAN = 200
MAX_DRAFT_HAN = 900


def count_han(text: str) -> int:
    return len(_HAN_RE.findall(text or ""))


def strip_machine_tags(text: str) -> str:
    """清除口播正文里的机器标签、Markdown 符号和美元符号。

    改编自 `_skills/huajiao-studio/scripts/step4_script_engine.py` :: `strip_machine_tags`。
    """
    out = MACHINE_TAG_RE.sub("", text or "")
    out = sanitize_dollar(out)
    out = re.sub(r"^\s*[-*•]\s+", "", out, flags=re.MULTILINE)
    out = re.sub(r"^\s*\d+[.、]\s*", "", out, flags=re.MULTILINE)
    out = out.replace("——", "，").replace("—", "，").replace(";", "，").replace("；", "，")
    lines = [ln.strip() for ln in out.splitlines() if ln.strip()]
    return "\n".join(lines)


def compute_target_chars(inventory: dict[str, Any]) -> tuple[int, float]:
    """按 B-roll 所有镜头时长之和 × 6 字/秒计算目标字数，钳制在 [200, 900]。"""
    total_s = 0.0
    for src in inventory.get("sources") or []:
        segs = src.get("segments") or []
        if segs:
            total_s += sum(max(0.0, float(seg.get("end_s", 0)) - float(seg.get("start_s", 0))) for seg in segs)
        else:
            total_s += max(0.0, float(src.get("duration_s") or 0.0))
    raw_chars = int(round(total_s * CPS_TARGET))
    clamped = max(MIN_DRAFT_HAN, min(MAX_DRAFT_HAN, raw_chars))
    return clamped, round(total_s, 2)


def load_style_context(track: str) -> dict[str, str]:
    """从 shared.contract.paths() 读取 ray-kepu / ray-kb、author_profile 与花椒正向真实样本。"""
    p = contract.paths()

    # 仅加载口播 skill，严禁加载 human-writing
    skill_dir = Path(p["ray_kb"]) if track == "karl" else Path(p["ray_kepu"])
    skill_md_path = skill_dir / "SKILL.md"
    skill_md = skill_md_path.read_text(encoding="utf-8")[:3500] if skill_md_path.exists() else ""

    profile_path = Path(p["author_profile"])
    author_profile = profile_path.read_text(encoding="utf-8")[:3000] if profile_path.exists() else ""

    # 优先加载 author_profile.md 点名的正向真实录音样本
    samples: list[str] = []
    sample_dir = Path(p["voice_samples_dir"])
    listed_paths = re.findall(r"`?(/[^\s`]+huajiao_voice_samples/[^\s`]+\.md)`?", author_profile)
    candidate_files: list[Path] = [Path(lp) for lp in listed_paths if Path(lp).exists()]
    if not candidate_files and sample_dir.exists():
        # 回退：只取不含 EP06（反面警示）的样本
        candidate_files = sorted(
            f for f in sample_dir.glob("*.md") if "EP06" not in f.name
        )[:2]

    for sf in candidate_files[:2]:
        txt = sf.read_text(encoding="utf-8")
        # 截取真实口播原文段，避免引入对照稿
        if "## 2." in txt:
            txt = txt.split("## 2.", 1)[0]
        samples.append(f"【真实样本：{sf.name}】\n{txt.strip()[:1800]}")

    return {
        "skill_name": "ray-kb" if track == "karl" else "ray-kepu",
        "skill_md": skill_md,
        "author_profile": author_profile,
        "voice_samples": "\n\n".join(samples),
    }


def check_viral_gates(spoken: str) -> list[str]:
    """检查开场钩子与结尾唤醒度（改编自 script_viral_gate.py::evaluate_viral_gates）。"""
    issues: list[str] = []
    sents = [s.strip() for s in _SENT_SPLIT_RE.split(spoken.strip()) if s.strip() and count_han(s) >= 2]
    if not sents:
        return ["口播正文为空"]
    first = sents[0]
    for op in PRESS_RELEASE_OPENERS:
        if op in first:
            issues.append(f"首句含禁止起手式「{op}」，需直接上画面或反差结果")
    tail = " ".join(sents[-2:]) if len(sents) >= 2 else sents[-1]
    for cl in LOW_AROUSAL_CLOSERS:
        if cl in tail:
            issues.append(f"结尾含低唤醒收尾词「{cl}」，需改为锋利判断或评论互动")
    return issues


def audit_draft(
    spoken: str,
    fact_check_md: str,
    *,
    min_han: int = MIN_DRAFT_HAN,
    max_han: int = MAX_DRAFT_HAN,
) -> dict[str, Any]:
    """执行 Step 3.3 全量审查：红线扫描、数字对台账、G2 字数硬闸、爆款门禁。"""
    han_count = count_han(spoken)
    redline_hits = redlines.scan(spoken, scope="spoken")
    fc_nums = extract_significant_numbers(fact_check_md)
    spoken_nums = extract_significant_numbers(spoken)
    missing_nums = sorted(spoken_nums - fc_nums)
    viral_issues = check_viral_gates(spoken)
    han_in_range = min_han <= han_count <= max_han

    ok = (
        han_in_range
        and not redline_hits
        and not missing_nums
        and not viral_issues
    )
    return {
        "ok": ok,
        "han_count": han_count,
        "han_range": [min_han, max_han],
        "han_in_range": han_in_range,
        "redline_hits": redline_hits,
        "missing_numbers": missing_nums,
        "viral_issues": viral_issues,
    }


def _summarize_broll(inventory: dict[str, Any]) -> str:
    lines: list[str] = []
    for src in (inventory.get("sources") or [])[:25]:
        sid = src.get("source_id", "")
        dur = round(float(src.get("duration_s") or 0.0), 1)
        descs = [seg.get("desc", "") for seg in (src.get("segments") or []) if seg.get("desc")]
        desc = descs[0] if descs else (src.get("credit") or "")
        lines.append(f"- {sid} ({dur}s): {desc}")
    return "\n".join(lines)


def generate_draft_and_ammo(
    topic: dict[str, Any],
    inventory: dict[str, Any],
    fact_check_md: str,
    *,
    min_han: int | None = None,
    max_han: int | None = None,
) -> tuple[str, dict[str, Any]]:
    """生成 02_script_draft.md（8 拍弹药卡 + 完整口播初稿），采用 Condition B 精简领域词 Prompt + G2 字数硬闸。"""
    track = str(topic.get("track") or "sevenjoey")
    target_han, total_broll_s = compute_target_chars(inventory)
    hard_min = int(min_han) if min_han is not None else MIN_DRAFT_HAN
    hard_max = int(max_han) if max_han is not None else MAX_DRAFT_HAN
    aim_low = max(hard_min + 20, min(hard_max - 60, target_han - 120))
    aim_high = min(hard_max - 20, max(aim_low + 60, target_han))
    skill_name = "ray-kb" if track == "karl" else "ray-kepu"
    allowed_nums = sorted(extract_significant_numbers(fact_check_md))
    broll_summary = _summarize_broll(inventory)

    # Phase 2 盲评消融胜出的 Condition B 极简领域词 Prompt（-92.5% Token，88.0/100 盲评）
    system_prompt = (
        f"你是花椒的短视频口播主编（{skill_name}，像身边跑通产线的极客同桌直接转屏幕聊天）。\n"
        "高阶语感与硬底线：\n"
        "1. 0 秒直接进画面/结果反差（禁寒暄、禁媒体通稿起手式、禁低唤醒许愿收尾）；一题一核。\n"
        "2. 具体工具名、实测参数、操作步骤与台账数字先行；比喻半句封喉（<=18字），短句自然呼吸，禁分号/破折号/书面三连排比。\n"
        "3. 零红线：禁 `$`（用美金/元）、禁 `不是…而是…`、禁 AI 套话、禁竞品平台词（公众号/视频号）、禁进群/私信/加微信；软承接仅用「老地方 / 放在下面了 / 整理好了 / 实操笔记」。\n"
        "4. 阿拉伯数字 100% 锁死在核查台账白名单内；非台账概数用中文口语词（如几分钟、两三步）。\n"
        "5. 正文纯口播逐句换行，严禁编号、加粗、小标题或括号提示。"
    )

    base_prompt = (
        f"【选题】标题：{topic.get('title_working', '')} | 一题一核：{topic.get('core_line', '')} | 轨道：{track}\n"
        f"【核查台账（数字白名单：{allowed_nums}）】\n{fact_check_md}\n\n"
        f"【可用真 B-roll（{total_broll_s}s）】\n{broll_summary}\n\n"
        f"【G2 字数硬闸】正文汉字数严格落在 {aim_low}–{aim_high} 字（硬边界 {hard_min}–{hard_max} 字）。\n\n"
        '只输出 JSON：{"ammo_beats": ["8拍弹药卡，每拍1句"], "spoken_draft": "完整口播正文（每句换行）"}'
    )

    data = llm.chat_json(base_prompt, system=system_prompt, tier="text", timeout=120)
    ammo_beats = _normalize_ammo_beats(data.get("ammo_beats"))
    spoken = strip_machine_tags(str(data.get("spoken_draft") or ""))
    audit = audit_draft(spoken, fact_check_md, min_han=hard_min, max_han=hard_max)

    # 最多 2 轮定向修复（含 G2 字数硬闸）
    for _ in range(2):
        if audit["ok"]:
            break
        problems: list[str] = []
        if audit["han_count"] < hard_min:
            problems.append(f"G2 字数不足（当前 {audit['han_count']} 字 < {hard_min}，必须扩写到 {aim_low}-{aim_high} 字）")
        elif audit["han_count"] > hard_max:
            problems.append(f"G2 字数超标（当前 {audit['han_count']} 字 > {hard_max}，必须精简到 {aim_low}-{aim_high} 字）")
        if audit["redline_hits"]:
            problems.append(f"命中红线：{audit['redline_hits']}，必须全部改写消除")
        if audit["missing_numbers"]:
            problems.append(
                f"以下阿拉伯数字不在事实核查台账里：{audit['missing_numbers']}。"
                f"请改为台账白名单数字 {allowed_nums} 或改用中文口语词，或删去未核实数字。"
            )
        if audit["viral_issues"]:
            problems.extend(audit["viral_issues"])

        fix_prompt = (
            "下面口播初稿未通过自动审查，请只针对问题逐条修复，保持极客同桌大白话语感：\n"
            "【待修问题】\n- " + "\n- ".join(problems) + "\n\n"
            f"【台账数字白名单】{allowed_nums}\n"
            f"【当前口播初稿】\n{spoken}\n\n"
            '只输出修复后 JSON：{"ammo_beats": [...8句...], "spoken_draft": "..."}'
        )
        data = llm.chat_json(fix_prompt, system=system_prompt, tier="text", timeout=120)
        if data.get("ammo_beats"):
            ammo_beats = _normalize_ammo_beats(data.get("ammo_beats"))
        spoken = strip_machine_tags(str(data.get("spoken_draft") or ""))
        audit = audit_draft(spoken, fact_check_md, min_han=hard_min, max_han=hard_max)

    if not audit["ok"]:
        raise RuntimeError(f"M03 初稿未通过审查：{audit}")

    draft_md = render_script_draft_md(ammo_beats, spoken)
    meta = {
        "track": track,
        "skill_used": skill_name,
        "broll_total_s": total_broll_s,
        "target_han": target_han,
        "actual_han": audit["han_count"],
        "ammo_beats_count": len(ammo_beats),
        "redline_hits": len(audit["redline_hits"]),
        "missing_numbers": audit["missing_numbers"],
    }
    return draft_md, meta


def _normalize_ammo_beats(raw: Any) -> list[str]:
    beats: list[str] = []
    if isinstance(raw, list):
        for item in raw:
            s = sanitize_dollar(str(item or "")).strip()
            s = re.sub(r"^\s*\d+[.、)\]]\s*", "", s)
            if s:
                beats.append(s)
    return beats[:8]


def render_script_draft_md(ammo_beats: list[str], spoken_draft: str) -> str:
    """渲染固定两段结构的 02_script_draft.md。"""
    beat_lines = [f"{i}. {b}" for i, b in enumerate(ammo_beats, 1)]
    return (
        "## 一、30 秒口喷弹药卡\n\n"
        + "\n".join(beat_lines)
        + "\n\n"
        + "## 二、口播初稿\n\n"
        + spoken_draft.strip()
        + "\n"
    )
