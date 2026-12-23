"""花椒原创 0.35s 杂志风数字章节牌（01–05）规格与快速渲染工具。

严格锁定 shared/palette.json 配色（深海军蓝 #2B4D8A 底 + 琥珀黄 #E5B633 / 暖米纸 #DDD4C0 巨号数字 + 极细标尺/印记线），
严禁墨绿展厅底色、严禁 alpha dissolve 软叠化，仅配合 motion_contract.json 5–6f 斜切/百叶快切。
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw

from shared.contract import palette
from shared.copy_rules import strip_spoken_fillers

CHAPTER_SLATE_DURATION_S: float = 0.35
CHAPTER_SLATE_NUMBERS: tuple[str, ...] = ("01", "02", "03", "04", "05")
CHAPTER_SLATE_TRANSITIONS: tuple[str, ...] = ("E3_RAZOR_SLANT_WIPE", "E4_SHUTTER_SPLIT_OVERLAP")


def _hex_to_rgb(h: str) -> tuple[int, int, int]:
    c = h.strip().lstrip("#")
    return (int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16))


def normalize_chapter_number(raw: int | str) -> str:
    if isinstance(raw, int):
        n = max(1, min(5, raw))
        return f"{n:02d}"
    s = str(raw or "01").strip()
    digits = "".join(ch for ch in s if ch.isdigit())
    n = max(1, min(5, int(digits))) if digits else 1
    return f"{n:02d}"


def build_chapter_slate_spec(
    number: int | str,
    title: str,
    *,
    subtitle: str = "",
    transition: str = "E3_RAZOR_SLANT_WIPE",
) -> dict[str, Any]:
    """构建符合 palette.json 与 motion_contract.json 契约的 0.35s 章节牌规格对象。"""
    pal = palette()
    num_str = normalize_chapter_number(number)
    tr = transition if transition in CHAPTER_SLATE_TRANSITIONS else CHAPTER_SLATE_TRANSITIONS[0]
    cleaned_title = strip_spoken_fillers(str(title or "")).lstrip("那然后其实就是所以 ").strip()
    if not cleaned_title:
        cleaned_title = f"第 {int(num_str)} 步"
    return {
        "template_id": "ED_L15_ChapterSlate",
        "number": num_str,
        "title": cleaned_title[:16],
        "subtitle": str(subtitle or "SECTION BRIEF").strip()[:28],
        "duration_s": CHAPTER_SLATE_DURATION_S,
        "transition": tr,
        "uses_alpha_dissolve": False,
        "colors": {
            "bg": pal["blue"],
            "number": pal["amber"],
            "ruler": pal["paper"],
            "accent": pal["coral"],
            "ink": pal["paper"],
        },
    }


def render_chapter_slate_image(
    number: int | str,
    title: str,
    out_path: Path,
    *,
    subtitle: str = "HUAJIAO EDITORIAL · SECTION",
    size: tuple[int, int] = (1080, 1440),
) -> Path:
    """使用 PIL 直接渲染高锐度 3:4 花椒深海军蓝杂志风数字章节牌静帧（0.35s 净空清场版式）。"""
    from modules.m08_compose.stage import load_font

    pal = palette()
    spec = build_chapter_slate_spec(number, title, subtitle=subtitle)
    w, h = size
    bg_rgb = _hex_to_rgb(pal["blue"])
    bg_deep = (max(0, bg_rgb[0] - 12), max(0, bg_rgb[1] - 16), max(0, bg_rgb[2] - 24))
    amber_rgb = _hex_to_rgb(pal["amber"])
    paper_rgb = _hex_to_rgb(pal["paper"])
    coral_rgb = _hex_to_rgb(pal["coral"])

    # 深海军蓝细微径向杂志底
    im = Image.new("RGB", (w, h), bg_rgb)
    dr = ImageDraw.Draw(im)
    # 角落轻微加深框线 + 极细刊头标尺
    dr.rectangle((36, 36, w - 37, h - 37), outline=(paper_rgb[0], paper_rgb[1], paper_rgb[2]), width=2)
    dr.rectangle((48, 48, w - 49, h - 49), outline=bg_deep, width=1)

    # 顶部刊头与极细刻度标尺
    f_mono = load_font(size=24, kind="mono")
    dr.ellipse((74, 82, 90, 98), fill=coral_rgb)
    dr.text((108, 76), f"{spec['subtitle']} // {spec['number']}", font=f_mono, fill=paper_rgb)
    dr.line([(74, 128), (w - 74, 128)], fill=paper_rgb, width=2)
    for tick_x in range(74, w - 70, 36):
        tick_h = 14 if ((tick_x - 74) // 36) % 5 == 0 else 7
        dr.line([(tick_x, 128), (tick_x, 128 + tick_h)], fill=paper_rgb, width=2)

    # 中心巨号杂志数字（01–05）
    f_num = load_font(size=410, kind="mono")
    num_txt = spec["number"]
    nb = dr.textbbox((0, 0), num_txt, font=f_num)
    nw, nh = nb[2] - nb[0], nb[3] - nb[1]
    nx = (w - nw) // 2 - nb[0]
    ny = 415 - nb[1]
    # 轻印记深蓝投影 + 琥珀黄巨号数字
    dr.text((nx + 10, ny + 12), num_txt, font=f_num, fill=bg_deep)
    dr.text((nx, ny), num_txt, font=f_num, fill=amber_rgb)

    # 中部极细标尺印记线 + 朱红短杠
    rule_y = 852
    dr.line([(120, rule_y), (w - 120, rule_y)], fill=paper_rgb, width=3)
    dr.rectangle((w // 2 - 46, rule_y - 4, w // 2 + 46, rule_y + 4), fill=coral_rgb)

    # 章节短标题（暖米纸色，居中清晰）
    f_title = load_font(size=78, kind="headline")
    title_txt = spec["title"]
    tb = dr.textbbox((0, 0), title_txt, font=f_title)
    tx = (w - (tb[2] - tb[0])) // 2 - tb[0]
    ty = 918 - tb[1]
    dr.text((tx, ty), title_txt, font=f_title, fill=paper_rgb)

    # 底部极细印记线与章节标记（不泄露内部时长参数）
    dr.line([(74, h - 118), (w - 74, h - 118)], fill=paper_rgb, width=2)
    dr.text((74, h - 98), f"PART {spec['number']} · SECTION", font=f_mono, fill=paper_rgb)
    dr.text((w - 270, h - 98), "HUAJIAO STUDIO", font=f_mono, fill=amber_rgb)

    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    im.save(out_path)
    return out_path
