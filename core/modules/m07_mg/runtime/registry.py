"""Dynamic registry, palette loader, fail-fast props validator, and HTML plugin assembler."""
from __future__ import annotations

import base64
import html as html_lib
import json
from pathlib import Path
from typing import Any

from shared.style_assets import resolve_illustration_path
from modules.m07_mg.runtime.chromium import font_file_uris
from shared import contract

_M07_DIR = Path(__file__).resolve().parents[1]
_WEB_2D_DIR = _M07_DIR / "web_2d"
_WEB_3D_DIR = _M07_DIR / "web_3d"
_VENDOR_THREE_JS = _M07_DIR / "vendor" / "three.min.js"

_DEFAULT_PALETTE: dict[str, str] = {
    "blue": "#2B4D8A",
    "paper": "#DDD4C0",
    "dark": "#222220",
    "coral": "#CF623B",
    "amber": "#E5B633",
    "ink": "#1B1A18",
}

MOTION_TOKENS: dict[str, Any] = {
    "anticipation_s": 0.08,
    "spring_overshoot": {"freq": 14.5, "damp": 0.50},
    "stagger_s": 0.055,
    "enter_exit_ratio": 0.70,
    "follow_through_s": 0.06,
}

MOTION_PRIMITIVES: tuple[str, ...] = (
    "M01", "M02", "M03", "M04", "M05", "M06", "M07", "M08", "M09", "M10",
)

_ROMAN: tuple[str, ...] = (
    "I", "II", "III", "IV", "V", "VI", "VII", "VIII", "IX", "X",
    "XI", "XII", "XIII", "XIV", "XV", "XVI", "XVII", "XVIII", "XIX", "XX",
    "XXI", "XXII", "XXIII", "XXIV", "XXV", "XXVI", "XXVII", "XXVIII", "XXIX", "XXX",
    "XXXI", "XXXII", "XXXIII", "XXXIV", "XXXV", "XXXVI",
)


def get_palette() -> dict[str, str]:
    """Load shared/palette.json if present, with contract fallback."""
    pal = dict(_DEFAULT_PALETTE)
    cand = contract.ROOT / "shared" / "palette.json"
    if cand.is_file():
        try:
            loaded = json.loads(cand.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                for k in _DEFAULT_PALETTE:
                    if isinstance(loaded.get(k), str) and loaded[k].strip():
                        pal[k] = loaded[k].strip()
        except Exception:
            pass
    return pal


def _build_chassis(pal: dict[str, str]) -> dict[str, dict[str, str]]:
    return {
        "blue": {
            "bg": pal["blue"],
            "bg_deep": "#213E73",
            "surface": "#234075",
            "surface_hi": "#34599B",
            "ink": "#FFFDF7",
            "ink_soft": "#F5EFE2",
            "muted": "#EAE2D1",
            "accent": pal["coral"],
            "gold": pal["amber"],
            "hairline": "rgba(221, 212, 192, 0.30)",
            "card_bg": "#EAE2D1",
            "card_ink": pal["ink"],
        },
        "paper": {
            "bg": pal["paper"],
            "bg_deep": "#D5CBB6",
            "surface": "#EAE2D1",
            "surface_hi": "#F2ECE0",
            "ink": pal["ink"],
            "ink_soft": "#2E2E2B",
            "muted": "#5A554C",
            "accent": pal["coral"],
            "gold": pal["blue"],
            "hairline": "#BBAE96",
            "card_bg": pal["dark"],
            "card_ink": "#EAE2D1",
        },
        "dark": {
            "bg": "#242422",
            "bg_deep": "#1C1C1A",
            "surface": "#2E2E2B",
            "surface_hi": "#3A3A36",
            "ink": "#EAE2D1",
            "ink_soft": pal["paper"],
            "muted": "#A99F8C",
            "accent": pal["coral"],
            "gold": pal["amber"],
            "hairline": "rgba(221, 212, 192, 0.24)",
            "card_bg": pal["paper"],
            "card_ink": pal["ink"],
        },
    }


PLAN_A_CHASSIS: dict[str, dict[str, str]] = _build_chassis(get_palette())

EDITORIAL_2D_LAYOUTS: dict[str, dict[str, Any]] = {
    "ED_L01_DepthHero": {
        "id": "ED_L01_DepthHero",
        "file": "ed_l01.js",
        "title": "开场人物景深爆击",
        "scene": "开场结果钩子",
        "pip_default": False,
        "settle_time_s": 1.6,
        "default_motions": ["M01", "M02", "M03", "M06", "M10"],
        "required_any": [("headline_top", "title"), ("headline_bottom", "highlight")],
    },
    "ED_L02_BleedRight": {
        "id": "ED_L02_BleedRight",
        "file": "ed_l02.js",
        "title": "左竖巨字+右下出血插画",
        "scene": "概念拆解",
        "pip_default": True,
        "settle_time_s": 1.5,
        "default_motions": ["M01", "M03", "M06", "M10"],
        "required_any": [("line1", "title"), ("line2", "highlight")],
    },
    "ED_L03_BleedLeft": {
        "id": "ED_L03_BleedLeft",
        "file": "ed_l03.js",
        "title": "左上出血插画+右下胶带结论",
        "scene": "比喻映射",
        "pip_default": True,
        "settle_time_s": 1.5,
        "default_motions": ["M01", "M05", "M06", "M10"],
        "required_any": [("line1", "title"), ("line2", "highlight")],
    },
    "ED_L04_MagazineSplitV": {
        "id": "ED_L04_MagazineSplitV",
        "file": "ed_l04.js",
        "title": "上下杂志分栏+朱红斜划线",
        "scene": "概念拆解",
        "pip_default": True,
        "settle_time_s": 1.5,
        "default_motions": ["M01", "M02", "M06", "M07", "M10"],
        "required_any": [("line1", "title"), ("line2", "highlight")],
    },
    "ED_L05_DiagonalClash": {
        "id": "ED_L05_DiagonalClash",
        "file": "ed_l05.js",
        "title": "斜切撞色新旧对决",
        "scene": "前后对比",
        "pip_default": True,
        "settle_time_s": 1.6,
        "default_motions": ["M01", "M03", "M06", "M08", "M10"],
        "required_any": [("old_text", "line1"), ("new_text", "line2")],
    },
    "ED_L06_PosterColumn": {
        "id": "ED_L06_PosterColumn",
        "file": "ed_l06.js",
        "title": "左主色竖条+右插画主舞台",
        "scene": "概念拆解",
        "pip_default": True,
        "settle_time_s": 1.5,
        "default_motions": ["M01", "M05", "M06", "M10"],
        "required_any": [("line1", "title"), ("line2", "highlight")],
    },
    "ED_L07_GiantStatSculpture": {
        "id": "ED_L07_GiantStatSculpture",
        "file": "ed_l07.js",
        "title": "超大数字雕塑+朱红方印",
        "scene": "硬核数据冲击",
        "pip_default": True,
        "settle_time_s": 1.4,
        "default_motions": ["M01", "M03", "M06", "M08", "M10"],
        "required_any": [("stat_value", "value"), ("label", "title")],
    },
    "ED_L08_TicketTheater": {
        "id": "ED_L08_TicketTheater",
        "file": "ed_l08.js",
        "title": "对角复古票据连弹剧场",
        "scene": "流程演进",
        "pip_default": True,
        "settle_time_s": 1.8,
        "default_motions": ["M03", "M05", "M07", "M08", "M10"],
        "required_any": [("title",)],
        "required_lists": ["tickets"],
    },
    "ED_L09_GridRadar": {
        "id": "ED_L09_GridRadar",
        "file": "ed_l09.js",
        "title": "复古多格阵+朱红准星锁焦",
        "scene": "结构清单",
        "pip_default": True,
        "settle_time_s": 1.7,
        "default_motions": ["M01", "M06", "M07", "M09", "M10"],
        "required_any": [("title",)],
        "required_lists": ["items"],
    },
    "ED_L10_PaperFeedMachine": {
        "id": "ED_L10_PaperFeedMachine",
        "file": "ed_l10.js",
        "title": "复古终端机器吐纸条",
        "scene": "机制透视",
        "pip_default": True,
        "settle_time_s": 1.7,
        "default_motions": ["M04", "M06", "M07", "M10"],
        "required_any": [("title",)],
        "required_lists": ["lines"],
    },
    "ED_L11_EditorialWindow": {
        "id": "ED_L11_EditorialWindow",
        "file": "ed_l11.js",
        "title": "杂志编号大标题+焦点细框窗",
        "scene": "工具开源卡",
        "pip_default": True,
        "settle_time_s": 1.5,
        "default_motions": ["M01", "M02", "M06", "M08", "M10"],
        "required_any": [("title",), ("body", "note")],
    },
    "ED_L12_DualPropAct": {
        "id": "ED_L12_DualPropAct",
        "file": "ed_l12.js",
        "title": "双插画对演+朱红裁定章",
        "scene": "误区反转",
        "pip_default": True,
        "settle_time_s": 1.7,
        "default_motions": ["M03", "M05", "M06", "M08", "M10"],
        "required_any": [("title",), ("left_label",), ("right_label",), ("stamp", "verdict")],
    },
    "ED_L13_UIFocus": {
        "id": "ED_L13_UIFocus",
        "file": "ed_l13_ui_focus.js",
        "title": "3:4 实操 UI Focus 四件套",
        "scene": "实操录屏焦点放大",
        "pip_default": True,
        "settle_time_s": 1.2,
        "default_motions": ["M01", "M06", "M10"],
        "required_any": [("title",)],
        "required_lists": ["focus_regions"],
    },
    "ED_L14_PromptPaperCard": {
        "id": "ED_L14_PromptPaperCard",
        "file": "ed_l14_prompt_card.js",
        "title": "暖米纸感长提示词居中卡",
        "scene": "长文本与AI回复抽出",
        "pip_default": True,
        "settle_time_s": 1.2,
        "default_motions": ["M01", "M06", "M10"],
        "required_any": [("title",), ("prompt_lines", "prompt_text")],
    },
    "ED_L15_ChapterSlate": {
        "id": "ED_L15_ChapterSlate",
        "file": "ed_l15_chapter_slate.js",
        "title": "0.35s 杂志风数字章节牌",
        "scene": "主段落清场切换",
        "pip_default": False,
        "settle_time_s": 0.15,
        "default_motions": ["M01", "M10"],
        "required_any": [("number",), ("title",)],
    },
}


def load_3d_specs() -> dict[str, dict[str, Any]]:
    """Dynamically load web_3d/specs.json so Wave 2 additions are picked up automatically."""
    specs_path = _WEB_3D_DIR / "specs.json"
    if not specs_path.is_file():
        return {}
    raw = json.loads(specs_path.read_text(encoding="utf-8"))
    out: dict[str, dict[str, Any]] = {}
    items = raw.get("molds") if isinstance(raw, dict) and "molds" in raw else raw
    if isinstance(items, dict):
        for tid, cfg in items.items():
            if not isinstance(cfg, dict):
                continue
            entry = dict(cfg)
            entry.setdefault("id", tid)
            entry["is_3d"] = True
            out[tid] = entry
    return out


def available_3d_molds() -> list[str]:
    """Return sorted mold IDs registered in web_3d/specs.json whose .js file exists."""
    specs = load_3d_specs()
    molds_dir = _WEB_3D_DIR / "molds"
    ready: list[str] = []
    for tid, cfg in specs.items():
        rel_file = str(cfg.get("file") or "").strip()
        if not rel_file:
            continue
        js_path = (molds_dir / rel_file) if not rel_file.startswith("molds/") else (_WEB_3D_DIR / rel_file)
        if js_path.is_file():
            ready.append(tid)
    return sorted(ready)


ED_3D_SPECS: dict[str, dict[str, Any]] = load_3d_specs()
EDITORIAL_LAYOUTS: dict[str, dict[str, Any]] = {**EDITORIAL_2D_LAYOUTS, **ED_3D_SPECS}


def is_editorial_template(template_id: str) -> bool:
    return str(template_id or "").startswith("ED_")


def _has_nonempty_text(val: Any) -> bool:
    if isinstance(val, list):
        return any(isinstance(x, str) and bool(x.strip()) for x in val)
    return isinstance(val, str) and bool(val.strip()) or isinstance(val, (int, float)) and not isinstance(val, bool)


def _validate_template_specific_props(template_id: str, props: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    if template_id == "ED_3D_DominoBars" and isinstance(props.get("bars"), list):
        for i, b in enumerate(props["bars"]):
            if not isinstance(b, dict):
                errors.append(f"bars[{i}] 必须是 object")
            else:
                if not _has_nonempty_text(b.get("label")):
                    errors.append(f"bars[{i}].label 不能为空")
                if not (_has_nonempty_text(b.get("display")) or _has_nonempty_text(b.get("value"))):
                    errors.append(f"bars[{i}] 缺少 display/value")
    elif template_id == "ED_3D_FlipBox" and isinstance(props.get("cards"), list):
        for i, c in enumerate(props["cards"]):
            if not isinstance(c, dict) or not _has_nonempty_text(c.get("title")):
                errors.append(f"cards[{i}].title 不能为空")
    elif template_id == "ED_3D_Terminal" and isinstance(props.get("output_lines"), list):
        if not all(_has_nonempty_text(x) for x in props["output_lines"]):
            errors.append("output_lines 元素必须为非空文本")
    elif template_id == "ED_L13_UIFocus" and isinstance(props.get("focus_regions"), list):
        for i, reg in enumerate(props["focus_regions"]):
            if not isinstance(reg, dict):
                errors.append(f"focus_regions[{i}] 必须是 object")
                continue
            rect = reg.get("rect")
            if not isinstance(rect, (list, tuple)) or len(rect) != 4:
                errors.append(f"focus_regions[{i}].rect 必须是 4 元归一化数组 [x, y, w, h]")
                continue
            try:
                rx, ry, rw, rh = [float(v) for v in rect]
            except (TypeError, ValueError):
                errors.append(f"focus_regions[{i}].rect 必须为数字")
                continue
            if not (0.0 <= rx < 1.0 and 0.0 <= ry < 1.0 and rw > 0.0 and rh > 0.0 and rx + rw <= 1.01 and ry + rh <= 1.01):
                errors.append(f"focus_regions[{i}].rect={rect} 超出归一化 [0,1] 边界")
    elif template_id == "ED_L14_PromptPaperCard":
        pl, pt = props.get("prompt_lines"), props.get("prompt_text")
        if not ((isinstance(pl, list) and any(_has_nonempty_text(x) for x in pl)) or (isinstance(pt, str) and bool(pt.strip()))):
            errors.append("缺少必填非空 prompt_lines 或 prompt_text")
    return errors


def validate_editorial_props(template_id: str, props: Any) -> dict[str, Any]:
    """Strict fail-fast validation for ED_* and ED_3D_* props (zero fake business defaults)."""
    from modules.m07_mg.validator import MGValidationError

    specs_3d = load_3d_specs()
    all_layouts = {**EDITORIAL_2D_LAYOUTS, **specs_3d}

    if template_id not in all_layouts:
        raise MGValidationError(f"未知方案 A 版式模板: {template_id!r}")
    spec = all_layouts[template_id]

    if spec.get("is_3d"):
        ready = available_3d_molds()
        if template_id not in ready:
            raise MGValidationError(f"3D 模具 {template_id!r} 缺少对应 JS 实现文件 (可用: {ready})")

    if not isinstance(props, dict):
        raise MGValidationError(f"template_id={template_id!r} props 必须是 dict")

    chassis = str(props.get("chassis") or "paper").strip().lower()
    if chassis not in PLAN_A_CHASSIS:
        raise MGValidationError(f"template_id={template_id!r} 非法 chassis={chassis!r}，只允许 blue/paper/dark")

    blob = json.dumps(props, ensure_ascii=False)
    if "$" in blob:
        raise MGValidationError(f"template_id={template_id!r} props 包含禁用符号 $")

    # Enforce required fields (zero EP11 fake data fallbacks)
    errors: list[str] = []
    for key_group in spec.get("required_any") or []:
        if isinstance(key_group, str):
            key_group = (key_group,)
        if not any(_has_nonempty_text(props.get(k)) for k in key_group):
            errors.append(f"缺少必填字段: {'/'.join(key_group)}")

    for k in spec.get("required_props") or []:
        v = props.get(k)
        if isinstance(v, list):
            if not v:
                errors.append(f"缺少必填非空数组字段: {k}")
        elif not _has_nonempty_text(v):
            errors.append(f"缺少必填字段: {k}")

    for k in spec.get("required_lists") or []:
        v = props.get(k)
        if not isinstance(v, list) or len(v) == 0:
            errors.append(f"缺少必填非空数组字段: {k}")

    errors.extend(_validate_template_specific_props(template_id, props))

    if errors:
        raise MGValidationError(f"template_id={template_id!r} props 校验失败: " + "; ".join(errors))

    return spec


def img_to_data_url(name_or_path: str | None) -> str:
    if not name_or_path:
        return ""
    p = resolve_illustration_path(str(name_or_path))
    if p is None or not p.is_file():
        return ""
    raw = p.read_bytes()
    ext = p.suffix.lower().lstrip(".")
    mime = "image/png" if ext == "png" else ("image/webp" if ext == "webp" else "image/jpeg")
    return f"data:{mime};base64,{base64.b64encode(raw).decode('ascii')}"


def _escape(val: Any) -> str:
    return html_lib.escape(str(val or ""), quote=True)


def _normalize_motions(raw_motions: list[str], default_motions: list[str]) -> list[str]:
    alias = {
        "slide": "M01", "brush": "M02", "stamp": "M03", "feed": "M04", "swing": "M05",
        "float": "M06", "cascade": "M07", "stroke": "M08", "reticle": "M09", "grain": "M10",
    }
    out: set[str] = set()
    for m in (raw_motions or default_motions):
        ms = str(m).strip()
        if ms.upper().startswith("M"):
            out.add(ms.upper())
        elif ms.lower() in alias:
            out.add(alias[ms.lower()])
    out.add("M06")
    out.add("M10")
    return sorted(out)


def _build_font_css() -> str:
    fonts = font_file_uris()
    lines: list[str] = []
    if fonts["heavy"]:
        lines.append(f"@font-face {{ font-family: 'EdHeavy'; src: url('{fonts['heavy']}'); font-weight: 900; }}")
    if fonts["semibold"]:
        lines.append(f"@font-face {{ font-family: 'EdSemi'; src: url('{fonts['semibold']}'); font-weight: 600; }}")
    if fonts["mono"]:
        lines.append(f"@font-face {{ font-family: 'EdMono'; src: url('{fonts['mono']}'); font-weight: 600; }}")
    return "\n".join(lines)


def _load_three_min_js() -> str:
    if not _VENDOR_THREE_JS.is_file():
        raise FileNotFoundError(f"缺少单文件 Three.js 依赖: {_VENDOR_THREE_JS}")
    return _VENDOR_THREE_JS.read_text(encoding="utf-8")


def _safe_json_for_script(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False).replace("</", "<\\/")


def _resolve_editorial_pip_state(props: dict[str, Any]) -> tuple[str | None, bool]:
    """Resolve optional PiP corner state for dynamic #footer-rail centering (default False = centered)."""
    raw_corner = props.get("_pip_corner") if "_pip_corner" in props else props.get("pip_corner")
    pip_corner = str(raw_corner).strip() if raw_corner else None
    if "_has_bottom_left_pip" in props:
        has_bl = bool(props.get("_has_bottom_left_pip"))
    elif "has_bottom_left_pip" in props:
        has_bl = bool(props.get("has_bottom_left_pip"))
    else:
        has_bl = pip_corner == "bottom_left"
    return pip_corner, has_bl


def build_editorial_html(
    template_id: str,
    props: dict[str, Any],
    rel_cues: list[float],
    duration_s: float,
    edl_idx: int = 0,
) -> str:
    """Assemble self-contained 1080×1440 2.5D HTML from web_2d/shell.html + layout plugin JS."""
    if template_id not in EDITORIAL_2D_LAYOUTS:
        raise ValueError(f"未知 2D 方案 A 版式模板: {template_id!r}")
    spec = EDITORIAL_2D_LAYOUTS[template_id]
    chassis_key = str(props.get("chassis") or "paper").strip().lower()
    if chassis_key not in PLAN_A_CHASSIS:
        chassis_key = "paper"
    pal = PLAN_A_CHASSIS[chassis_key]
    motions = _normalize_motions(list(props.get("motions") or []), list(spec["default_motions"]))

    cues = [round(float(c), 3) for c in (rel_cues or [])]
    if len(cues) < 3:
        span = max(1.0, float(duration_s))
        cues = [round(span * 0.12, 3), round(span * 0.42, 3), round(span * 0.72, 3)]

    illus_uri = img_to_data_url(props.get("illustration") or props.get("illus"))
    illus2_uri = img_to_data_url(props.get("illustration2") or props.get("illus2"))
    issue_mark = str(props.get("issue_mark") or _ROMAN[edl_idx % len(_ROMAN)])
    tag = str(props.get("tag") or "EDITORIAL")
    pip_corner, has_bl_pip = _resolve_editorial_pip_state(props)

    cfg = {
        "template_id": template_id,
        "chassis": chassis_key,
        "pal": pal,
        "palette": get_palette(),
        "props": props,
        "cues": cues,
        "duration": round(float(duration_s), 3),
        "motions": motions,
        "motion_tokens": MOTION_TOKENS,
        "illus": illus_uri,
        "illus2": illus2_uri,
        "tag": tag,
        "issue_mark": issue_mark,
        "pip_corner": pip_corner,
        "has_bottom_left_pip": has_bl_pip,
    }

    if template_id == "ED_L13_UIFocus":
        from modules.m07_mg.ui_focus_helpers import UI_STAGE_BOX, resolve_focus_regions

        shot_raw = props.get("screenshot") or props.get("screenshot_path")
        shot_uri = img_to_data_url(str(shot_raw)) if shot_raw else ""
        cfg["ui_focus"] = {
            "stage_box": dict(UI_STAGE_BOX),
            "screenshot_uri": shot_uri,
            "regions": resolve_focus_regions(
                list(props.get("focus_regions") or []),
                duration_s,
                screenshot_path=str(shot_raw) if shot_raw else None,
            ),
        }
    elif template_id == "ED_L14_PromptPaperCard":
        from modules.m07_mg.ui_focus_helpers import compute_prompt_card_layout

        pc_layout = compute_prompt_card_layout(props, duration_s)
        bg_raw = props.get("bg_image") or props.get("screenshot")
        pc_layout["bg_image_uri"] = img_to_data_url(str(bg_raw)) if bg_raw else ""
        cfg["prompt_card"] = pc_layout

    shell = (_WEB_2D_DIR / "shell.html").read_text(encoding="utf-8")
    layout_js = (_WEB_2D_DIR / "layouts" / spec["file"]).read_text(encoding="utf-8")

    return (
        shell
        .replace("/*__FONT_CSS__*/", _build_font_css())
        .replace("__BG__", pal["bg"])
        .replace("__BG_DEEP__", pal["bg_deep"])
        .replace("__SURFACE__", pal["surface"])
        .replace("__INK__", pal["ink"])
        .replace("__INK_SOFT__", pal["ink_soft"])
        .replace("__MUTED__", pal["muted"])
        .replace("__ACCENT__", pal["accent"])
        .replace("__GOLD__", pal["gold"])
        .replace("__HAIRLINE__", pal["hairline"])
        .replace("__CARD_BG__", pal["card_bg"])
        .replace("__CARD_INK__", pal["card_ink"])
        .replace("__STAMP_BG__", pal["card_bg"] if chassis_key != "paper" else "#EAE2D1")
        .replace("__TAG_ESC__", _escape(tag))
        .replace("__ISSUE_ESC__", _escape(issue_mark))
        .replace("/*__CFG_JSON__*/", _safe_json_for_script(cfg))
        .replace("/*__LAYOUT_JS__*/", layout_js)
    )


def build_editorial_3d_html(
    template_id: str,
    props: dict[str, Any],
    rel_cues: list[float],
    duration_s: float,
    edl_idx: int = 0,
) -> str:
    """Assemble self-contained 1080×1440 3D HTML from web_3d/stage_shell.html + rig.js + mold JS."""
    specs_3d = load_3d_specs()
    if template_id not in specs_3d:
        raise ValueError(f"未知 3D 模具模板: {template_id!r}")
    spec = specs_3d[template_id]
    rel_file = str(spec.get("file") or "").strip()
    mold_path = (_WEB_3D_DIR / "molds" / rel_file) if not rel_file.startswith("molds/") else (_WEB_3D_DIR / rel_file)
    if not mold_path.is_file():
        raise FileNotFoundError(f"缺少 3D 模具 JS 文件: {mold_path}")

    chassis_key = str(props.get("chassis") or "paper").strip().lower()
    if chassis_key not in PLAN_A_CHASSIS:
        chassis_key = "paper"
    pal = PLAN_A_CHASSIS[chassis_key]
    three_src = _load_three_min_js()
    rig_src = (_WEB_3D_DIR / "rig.js").read_text(encoding="utf-8")
    mold_src = mold_path.read_text(encoding="utf-8")

    cues = [round(float(c), 3) for c in (rel_cues or [])]
    if len(cues) < 3:
        span = max(1.0, float(duration_s))
        cues = [round(span * 0.14, 3), round(span * 0.42, 3), round(span * 0.70, 3)]

    issue_mark = str(props.get("issue_mark") or _ROMAN[edl_idx % len(_ROMAN)])
    tag = str(props.get("tag") or "3D STUDIO STAGE")
    pip_corner, has_bl_pip = _resolve_editorial_pip_state(props)

    cfg = {
        "template_id": template_id,
        "chassis": chassis_key,
        "pal": pal,
        "palette": get_palette(),
        "props": props,
        "cues": cues,
        "duration": round(float(duration_s), 3),
        "motion_tokens": MOTION_TOKENS,
        "tag": tag,
        "issue_mark": issue_mark,
        "pip_corner": pip_corner,
        "has_bottom_left_pip": has_bl_pip,
    }

    shell = (_WEB_3D_DIR / "stage_shell.html").read_text(encoding="utf-8")
    return (
        shell
        .replace("/*__FONT_CSS__*/", _build_font_css())
        .replace("__BG__", pal["bg"])
        .replace("__BG_DEEP__", pal["bg_deep"])
        .replace("__SURFACE__", pal["surface"])
        .replace("__INK__", pal["ink"])
        .replace("__INK_SOFT__", pal["ink_soft"])
        .replace("__MUTED__", pal["muted"])
        .replace("__ACCENT__", pal["accent"])
        .replace("__GOLD__", pal["gold"])
        .replace("__HAIRLINE__", pal["hairline"])
        .replace("__TAG_ESC__", _escape(tag))
        .replace("__ISSUE_ESC__", _escape(issue_mark))
        .replace("/*__THREE_JS__*/", three_src)
        .replace("/*__RIG_JS__*/", rig_src)
        .replace("/*__MOLD_JS__*/", mold_src)
        .replace("/*__CFG_JSON__*/", _safe_json_for_script(cfg))
    )
