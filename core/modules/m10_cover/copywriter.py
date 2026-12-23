"""M10 封面文案引擎与生图 Prompt 编写（原子步 10.1 / 10.2 / 10.3 / 10.7）。

规则来源：
- paths()["cover_title_rules_v8"]（卡尔《AI 沃兹》10 张封面拆解规则）
- paths()["cover_title_engine"]（K1–K4 与 TR-01..TR-15）
- shared.redlines.scan（红线与 $ 零容忍）
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from shared import llm, redlines
from shared.contract import paths

from modules.m10_cover.lint import (
    BANNED_CYBER_SLOP,
    BANNED_FACE_LIGHTING,
    CODE_LEAK_RE,
    FORBIDDEN_EMPTY_STYLE_RE,
    XHS_BANNED_TERMS,
    cjk_units,
)
from modules.m10_cover.vault import TYPOGRAPHY_SPECS

MAJOR_BRANDS_ALLOWLIST: tuple[str, ...] = (
    "OpenAI", "ChatGPT", "GPT", "Sora", "Claude", "Anthropic", "Gemini", "Google",
    "DeepSeek", "Kimi", "通义千问", "Qwen", "豆包", "字节", "腾讯", "阿里", "苹果", "Apple",
    "英伟达", "NVIDIA", "马斯克", "奥特曼", "影视飓风", "Midjourney", "Flux", "Cursor",
)


def _read_optional_rule(path_key: str, max_chars: int = 2400) -> str:
    p = Path(paths()[path_key])
    if p.is_file():
        return p.read_text(encoding="utf-8", errors="ignore")[:max_chars]
    return ""


def _is_clean_text(text: str, blacklist: list[str] | None = None) -> tuple[bool, str]:
    if not text or not text.strip():
        return False, "empty"
    if redlines.scan(text, scope="cover"):
        return False, "redline"
    for term in XHS_BANNED_TERMS:
        if term in text:
            return False, f"xhs_banned:{term}"
    for sp in (blacklist or []):
        sp_s = str(sp).strip()
        if sp_s and sp_s.lower() in text.lower():
            return False, f"spoiler:{sp_s}"
    return True, ""


def _validate_copy_payload(data: dict[str, Any]) -> list[str]:
    errs: list[str] = []
    blacklist = [str(x).strip() for x in (data.get("anti_spoiler_blacklist") or []) if str(x).strip()]
    cands = data.get("headline_candidates") or []
    if not isinstance(cands, list) or len(cands) < 10:
        errs.append(f"headline_candidates 需要至少 10 条，当前 {len(cands) if isinstance(cands, list) else 0}")
    else:
        has_question = any(str(c.get("text") or "").rstrip().endswith(("?", "？")) for c in cands if isinstance(c, dict))
        if not has_question:
            errs.append("10 个大字候选里必须至少包含 1 个疑问句")
        for idx, c in enumerate(cands):
            if not isinstance(c, dict) or not str(c.get("text") or "").strip() or not str(c.get("why") or "").strip():
                errs.append(f"候选 #{idx + 1} 缺少 text/why")

    hl = str(data.get("headline") or "").strip()
    u = cjk_units(hl)
    if not (2 <= u <= 6 or (hl.rstrip().endswith(("?", "？")) and u <= 14)):
        errs.append(f"主标题字数不合规则: {hl!r} ({u} units，需 2-6 字，疑问句最多 14 字)")
    cand_texts = [str(c.get("text") or "").strip() for c in cands if isinstance(c, dict)]
    if hl not in cand_texts:
        errs.append("主标题必须是 headline_candidates 中的一条")
    ok_hl, r_hl = _is_clean_text(hl, blacklist)
    if not ok_hl:
        errs.append(f"主标题不合规({r_hl}): {hl!r}")

    note_title = str(data.get("note_title") or "").strip()
    if not note_title or len(note_title) > 20:
        errs.append(f"笔记标题长度需 1-20 字: {note_title!r}")
    if hl and hl in note_title:
        errs.append(f"笔记标题不许照抄或包含主标题: {note_title!r} 包含 {hl!r}")
    ok_nt, r_nt = _is_clean_text(note_title, blacklist)
    if not ok_nt:
        errs.append(f"笔记标题不合规({r_nt}): {note_title!r}")

    kicker = data.get("kicker")
    if kicker is not None:
        kicker_s = str(kicker).strip()
        if len(kicker_s) > 10:
            errs.append(f"小字引题超过 10 字: {kicker_s!r}")
        if kicker_s:
            ok_k, r_k = _is_clean_text(kicker_s, blacklist)
            if not ok_k:
                errs.append(f"引题不合规({r_k}): {kicker_s!r}")

    labels = data.get("labels") or []
    if not isinstance(labels, list) or len(labels) > 2:
        errs.append(f"场景标签需要 0-2 个，当前: {labels}")
    else:
        for lb in labels:
            lb_s = str(lb).strip()
            if not lb_s or len(lb_s) > 6:
                errs.append(f"场景标签需 1-6 字: {lb_s!r}")
            ok_l, r_l = _is_clean_text(lb_s, blacklist)
            if not ok_l:
                errs.append(f"场景标签不合规({r_l}): {lb_s!r}")

    brand = data.get("brand_on_cover")
    if brand is not None and str(brand).strip():
        b_low = str(brand).strip().lower()
        if not any(mb.lower() in b_low or b_low in mb.lower() for mb in MAJOR_BRANDS_ALLOWLIST):
            # 若不在大厂/知名人物清单中，则不作为 brand_on_cover
            data["brand_on_cover"] = None

    return errs


def _normalize_copy_payload(data: dict[str, Any]) -> dict[str, Any]:
    blacklist = [str(x).strip() for x in (data.get("anti_spoiler_blacklist") or []) if str(x).strip()]
    raw_cands = data.get("headline_candidates") or []
    cands: list[dict[str, Any]] = []
    for c in raw_cands:
        if not isinstance(c, dict):
            continue
        t = str(c.get("text") or "").strip().replace("$", "")
        why = str(c.get("why") or "").strip()
        try:
            sc = float(c.get("score", 80))
        except (TypeError, ValueError):
            sc = 80.0
        if t and why:
            cands.append({"text": t, "score": round(sc, 1), "why": why})

    hl = str(data.get("headline") or "").strip()
    valid_hl_cands = [
        c for c in cands
        if (2 <= cjk_units(c["text"]) <= 6)
        and _is_clean_text(c["text"], blacklist)[0]
    ]
    if hl not in [c["text"] for c in cands] or not (2 <= cjk_units(hl) <= 6) or not _is_clean_text(hl, blacklist)[0]:
        if valid_hl_cands:
            valid_hl_cands.sort(key=lambda x: -x["score"])
            hl = valid_hl_cands[0]["text"]
        elif cands:
            hl = cands[0]["text"]

    kicker = data.get("kicker")
    if kicker is not None:
        kicker = str(kicker).strip() or None
        if kicker and len(kicker) > 10:
            kicker = kicker[:10]

    labels = [str(x).strip()[:6] for x in (data.get("labels") or []) if str(x).strip()][:2]
    note_title = str(data.get("note_title") or "").strip()
    if len(note_title) > 20:
        note_title = note_title[:20]

    brand = data.get("brand_on_cover")
    brand_val = str(brand).strip() if brand and str(brand).strip() else None

    return {
        "subject_anchors": [str(x).strip() for x in (data.get("subject_anchors") or []) if str(x).strip()],
        "anti_spoiler_blacklist": blacklist,
        "brand_on_cover": brand_val,
        "topic_summary_en": str(data.get("topic_summary_en") or "AI automated workflow hardware and glowing cards").strip(),
        "topic_summary_zh": str(data.get("topic_summary_zh") or "AI 自动化工作流实测成果").strip(),
        "headline": hl,
        "headline_candidates": cands,
        "note_title": note_title,
        "kicker": kicker,
        "labels": labels,
    }


def analyze_and_generate_copy(script_text: str, topic: dict[str, Any] | None = None) -> dict[str, Any]:
    """执行原子步 10.1–10.3：Condition B 极简领域词 Prompt（-89.8% tok）+ G3 契约校验。"""
    topic_ctx = ""
    if topic:
        topic_ctx = f"\n选题参考：title={topic.get('title_working', '')} | core={topic.get('core_line', '')}\n"

    # Phase 2 盲评消融胜出的 Condition B 封面主创 Prompt（高杠杆审美原则 + 硬契约）
    base_prompt = f"""你是花椒短视频封面主创。按以下核心审美与 G3 契约完成封面文案策划（只输出合法 JSON）：
1. 钩子分工：主标题负责 180px 缩略图 0.5 秒一眼懂的名词结果钩子（2–6 字）；note_title（<=20 字）搜索关键词前置且绝不照抄/包含主标题完整字符串。
2. 防剧透与主体：subject_anchors 2–5 个直白领域词；小众工具名/网站名写入 anti_spoiler_blacklist 严禁上封面；仅大厂模型或知名人物作主看点时才填 brand_on_cover，否则 null。
3. 候选大字：产出 10 条 headline_candidates（含 text/score/why），至少 1 条疑问句（以「？」结尾）；headline 选其中得分最高的 2–6 字名词钩子。
4. 辅助文字：kicker（<=10 字交代场景）与 labels（0–2 个，每个 <=6 字具体卖点/数字承诺）。
5. 零红线：禁 `$`、禁导流/夸大/AI 空词、禁泄露黑名单工具名。

【口播定稿】
{script_text[:2800]}
{topic_ctx}
只输出 JSON：
{{"subject_anchors":["..."],"anti_spoiler_blacklist":["..."],"brand_on_cover":null,"topic_summary_en":"...","topic_summary_zh":"...","headline":"...","headline_candidates":[{{"text":"...","score":95,"why":"..."}}],"note_title":"...","kicker":"...","labels":["..."]}}"""

    prompt = base_prompt
    last_errors: list[str] = []
    for _ in range(3):
        raw = llm.chat_json(prompt, tier="text", timeout=90)
        if not isinstance(raw, dict):
            last_errors = ["LLM 返回不是 JSON 对象"]
            prompt = base_prompt + "\n\n上一次返回不是 JSON 对象，请只输出一个 JSON 对象。"
            continue
        norm = _normalize_copy_payload(raw)
        errs = _validate_copy_payload(norm)
        if not errs:
            return norm
        last_errors = errs
        prompt = (
            base_prompt
            + "\n\n【上一次输出未通过校验，请逐条修正并重新只输出 JSON】\n- "
            + "\n- ".join(errs)
        )

    raise ValueError("10.1–10.3 文案生成连续 3 次未通过校验: " + "; ".join(last_errors))


def _sanitize_scene_text(text: str) -> str:
    """清除场景描述中可能意外触发禁词或代码泄漏的片段。"""
    s = re.sub(FORBIDDEN_EMPTY_STYLE_RE, "rich editorial textured", text)
    s = CODE_LEAK_RE.sub("", s)
    for bad in (*BANNED_FACE_LIGHTING, *BANNED_CYBER_SLOP):
        s = re.sub(re.escape(bad), "", s, flags=re.IGNORECASE)
    return re.sub(r"\s{2,}", " ", s).strip()


def build_draw_prompt(
    *,
    copy_data: dict[str, Any],
    spec: dict[str, str],
    typography: str,
) -> str:
    """10.7 编写单张 3:4 AI 生图 Prompt（所有中文文字原样放在「」内，含字体造型、位置大小、iPhone 平光与收尾禁字句）。"""
    hl = copy_data["headline"]
    kicker = copy_data.get("kicker")
    labels = list(copy_data.get("labels") or [])
    topic_en = _sanitize_scene_text(copy_data.get("topic_summary_en") or "AI creative studio workflow")
    scene_en = _sanitize_scene_text(spec["scene"].replace("{topic}", topic_en))
    pose_en = _sanitize_scene_text(spec["pose"])
    typo_info = TYPOGRAPHY_SPECS[typography]

    proportion_note = ""
    if spec.get("proportion") == "big_head":
        proportion_note = "夸张 2.0–2.2 倍大头小身漫画感比例反差（头部放大、身躯紧凑、动势极强），"
    elif spec.get("proportion") == "giant_shoulders":
        proportion_note = "夸张宽肩休闲夹克/卫衣小头比例反差（亲切极客幽默感、严禁商务西装领带卖课风），"

    plan_a_bg_cycle = (
        "普鲁士钴蓝(#2B4D8A)深邃径向印刷底盘配细微旧报纸颗粒纹理",
        "暖炭黑(#222220)复古工作室胶片底盘配普鲁士蓝(#2B4D8A)与朱红珊瑚(#CF623B)印刷道具",
        "旧报米纸(#DDD4C0)复古拼贴印刷底盘配普鲁士钴蓝(#2B4D8A)与暖炭黑(#222220)层次块面",
    )
    form_num = int(re.sub(r"\D", "", str(spec.get("form") or "1")) or "1")
    plan_a_bg = plan_a_bg_cycle[form_num % len(plan_a_bg_cycle)]

    text_blocks: list[str] = []
    if kicker:
        text_blocks.append(
            f"- 小字引题：「{kicker}」——位于主标题正上方（画面顶部 6%–11% 高度，居中对齐），字号约为主标题的 1/3，旧报米白(#EAE2D1)粗黑体配暖炭黑细描边，清晰交代场景。"
        )
    text_blocks.append(
        f"- 主标题大字：「{hl}」——位于画面顶部 18%–28% 高度，横向占满画面 85%–95% 宽度，绝不压住人脸；"
        f"采用{typo_info['prompt_desc']}；文字背后背景做适度压暗或实色条托底，确保缩到 180×240 缩略图依然一眼看清。"
    )
    if labels:
        label_quoted = "、".join(f"「{lb}」" for lb in labels)
        text_blocks.append(
            f"- 场景标签：{label_quoted}——共 {len(labels)} 个实体感复古封签小标签，做成朱红珊瑚(#CF623B)印章贴纸或旧报米(#DDD4C0)炭黑框胶带标签，错落放在人物左右两侧中景，带真实纸张透视与光影、不遮挡人脸，字号醒目清晰。"
        )

    text_section = "\n".join(text_blocks)

    prompt = (
        f"3:4 竖版小红书高点击率 AI 复古杂志风创意封面（1080×1440）。\n"
        f"【统一方案 A 视觉色板与构图】整体主色调严格收敛在方案 A 四色印刷油墨体系：{plan_a_bg}，"
        f"辅以朱红珊瑚(#CF623B)复古封签贴纸、暖琥珀金(#E5B633)醒目大字（严禁刺眼荧光黄、严禁廉价赛博紫红霓虹）、以及少量木刻版画质感复古道具点缀（如小票终端、齿轮、胶片卷、蓝图卷轴）。"
        f"{proportion_note}场景设定：{scene_en} 画面中只有 1 个核心视觉奇观，主体冲击力强，层次丰富不杂乱。"
        f"穿搭与构图硬约束：人物穿日常休闲牛仔衬衫叠白 T 或深色卫衣配黑领夹麦（严禁商务西装领带）；人物半身从画面最底边自然延伸出画，严禁前景桌面横条切断腰部或遮挡/融化手部，双手手指须完整自然。\n"
        f"【人物长相与光线（CRITICAL LIGHTING ISOLATION & RAW IPHONE REALISM）】"
        f"参考图 #1（real_anchor_01）是唯一的人脸身份锚点，必须 100% 忠实还原这位戴黑框眼镜华裔男性创作者的真实骨相、五官比例、眼型、鼻梁、嘴型与下颌线；"
        f"参考图 #2（表情母版）仅用于借鉴肢体动作与表情幅度（动作：{pose_en}），严禁把参考图 #2 的人脸五官或光滑肤质混入人物面部。"
        f"人物面部与皮肤必须呈现 iPhone 后置主摄像头（24mm f/1.78）未修图原片直拍质感：室内普通顶灯/自然正面平行光均匀直打全脸（绝无左右阴阳脸或棚拍硬侧光）、光源略带生活化粗糙感，清晰可见真实毛孔、细微皮肤颗粒、轻微油光、自然眼纹与法令纹、真实胡茬与碎发；"
        f"严禁磨皮美颜、严禁棚拍柔光奶油肌、严禁 AI 塑胶蜡像脸、严禁暗部压脸（脸部必须明亮通透、绝不发暗）。"
        f"不要给人物描白边或贴纸边框（白边由后期程序统一处理）。\n"
        f"【画面文字排版（文字融入画面光影与透视）】\n"
        f"{text_section}\n"
        f"只渲染以上「」内的文字，同一词汇保持统一颜色严禁把词拆断成双色，画面里不要出现其他任何文字。"
    )
    return prompt


def build_horizontal_prompt(
    *,
    copy_data: dict[str, Any],
    typography: str,
    aspect: str,
) -> str:
    """10.12 横版（4:3 / 16:9）原生重构图 Prompt：第 1 张参考图是 3:4 冠军封面，再加真人照，原生横排大字不裁切。"""
    hl = copy_data["headline"]
    kicker = copy_data.get("kicker")
    labels = list(copy_data.get("labels") or [])
    typo_info = TYPOGRAPHY_SPECS[typography]
    size_desc = "1440×1080（4:3 横版）" if aspect == "4:3" else "1920×1080（16:9 B站横版）"

    text_parts: list[str] = []
    if kicker:
        text_parts.append(f"小字引题「{kicker}」（位于主标题正上方，字号为主标题 1/3，纯白粗体）")
    text_parts.append(
        f"主标题大字「{hl}」（放在左侧或顶部横版视觉重心区，横向饱满醒目、不遮挡人脸，沿用{typo_info['prompt_desc']}）"
    )
    if labels:
        label_quoted = "、".join(f"「{lb}」" for lb in labels)
        text_parts.append(f"场景标签 {label_quoted}（实体感朱红珊瑚#CF623B封签贴纸或旧报米#DDD4C0炭黑框胶带标签，错落分布在画面留白处不压脸）")

    return (
        f"{size_desc} 原生横版方案 A 复古杂志风 AI 封面重构图。\n"
        f"以第 1 张参考图（3:4 冠军封面）的创意构思、方案 A 四色印刷色彩体系（普鲁士蓝#2B4D8A / 暖炭黑#222220 / 旧报米#DDD4C0 / 朱红珊瑚#CF623B / 暖琥珀金#E5B633）、复古版画道具场景和人物表情为绝对主锚点，"
        f"同时用后续真人参考照锁定同一位戴眼镜华裔男性创作者的真实长相。\n"
        f"请将原竖版创意原生延展为横版黄金左右构图（严禁从竖版简单裁切或两侧加模糊黑边），画面左右完整饱满。\n"
        f"人物面部必须保持 iPhone 后置主摄像头未修图原片直拍质感：略带真实粗糙感的明亮平光、清晰毛孔与皮肤颗粒纹理、忠实还原真人参考照骨相与眼镜，严禁 AI 磨皮塑胶脸或暗部压脸；不要给人物描白边或贴纸边框（白边由后期程序统一处理）。\n"
        f"大字按横版重新排布：" + "；".join(text_parts) + "。\n"
        f"只渲染以上「」内的文字，画面里不要出现其他任何文字。"
    )
