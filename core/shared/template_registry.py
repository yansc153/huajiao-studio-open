"""统一模板字段注册表（SSOT）。

三合一驱动：
1. M06 LLM Prompt Schema Hint（全覆盖 2D / 3D / FredTalk 所有可见数组与标量字段，根治 3D 数组漏写）；
2. M06 全字段合并与规范化（按字段角色校验合并，绝不回漏规则切片/占位词）；
3. M09 可见文本全字段扫描与 `slot_stuffing` 精确槽位计数（严格区分 `repeating_array_fields` 与
   `singleton_structural_fields` / `meta_fields`，绝不误伤双面对比卡或终端卡）。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Callable


@dataclass(frozen=True)
class ScalarFieldSpec:
    name: str
    max_chars: int = 16
    hint: str = ""
    no_truncate: bool = False
    max_cjk_units: float | None = None
    is_numeric_display: bool = False


@dataclass(frozen=True)
class ArrayFieldSpec:
    name: str
    item_kind: str  # "str" | "dict"
    min_items: int = 2
    max_items: int = 4
    str_max_chars: int = 18
    sub_fields: tuple[ScalarFieldSpec, ...] = ()
    hint: str = ""
    preserve_extra_keys: tuple[str, ...] = ()


@dataclass(frozen=True)
class NestedDictFieldSpec:
    name: str
    sub_fields: tuple[ScalarFieldSpec, ...] = ()
    numeric_keys: tuple[str, ...] = ()
    hint: str = ""


@dataclass(frozen=True)
class TemplateSpec:
    template_id: str
    family: str  # "2d" | "3d" | "fredtalk"
    is_numeric: bool = False
    copy_fields: tuple[ScalarFieldSpec, ...] = ()
    repeating_array_fields: tuple[ArrayFieldSpec, ...] = ()
    nested_dict_fields: tuple[NestedDictFieldSpec, ...] = ()
    singleton_structural_fields: frozenset[str] = field(default_factory=frozenset)
    meta_fields: frozenset[str] = field(default_factory=frozenset)


COMMON_META_FIELDS: frozenset[str] = frozenset({
    "chassis",
    "motions",
    "illustration",
    "illustration2",
    "focus_index",
    "focus_regions",
    "resultIndex",
    "hero",
    "decimals",
    "tone",
    "max",
    "min",
    "state",
    "enter",
    "exit",
    "deltaKey",
    "bg_luma",
    "rect",
    "row_index",
    "t_start",
    "t_end",
    "style",
    "zoom",
    "zones",
    "number",
    "pip",
    "tag",
    "role_badge",
    "window_title",
    "prefix",
    "suffix",
})

COMMON_SINGLETON_FIELDS: frozenset[str] = frozenset({
    "subtitle",
    "caption",
    "stamp",
    "kicker",
    "badge",
    "tape",
    "column_word",
    "footer_note",
    "old_label",
    "new_label",
    "left_label",
    "right_label",
    "unit",
    "meaning",
    "highlight",
    "deltaText",
    "screen_title",
    "core_label",
    "command",
})


def _sf(
    name: str,
    max_chars: int = 16,
    hint: str = "",
    *,
    no_truncate: bool = False,
    max_cjk_units: float | None = None,
    is_numeric_display: bool = False,
) -> ScalarFieldSpec:
    return ScalarFieldSpec(
        name=name,
        max_chars=max_chars,
        hint=hint or f"{name}(<={max_chars}字)",
        no_truncate=no_truncate,
        max_cjk_units=max_cjk_units,
        is_numeric_display=is_numeric_display,
    )


def _spec(
    tid: str,
    family: str,
    *,
    is_numeric: bool = False,
    copy_fields: tuple[ScalarFieldSpec, ...] = (),
    repeating_array_fields: tuple[ArrayFieldSpec, ...] = (),
    nested_dict_fields: tuple[NestedDictFieldSpec, ...] = (),
    extra_singletons: tuple[str, ...] = (),
    extra_meta: tuple[str, ...] = (),
) -> TemplateSpec:
    return TemplateSpec(
        template_id=tid,
        family=family,
        is_numeric=is_numeric,
        copy_fields=copy_fields,
        repeating_array_fields=repeating_array_fields,
        nested_dict_fields=nested_dict_fields,
        singleton_structural_fields=COMMON_SINGLETON_FIELDS | frozenset(extra_singletons),
        meta_fields=COMMON_META_FIELDS | frozenset(extra_meta),
    )


TEMPLATE_REGISTRY: dict[str, TemplateSpec] = {
    # ---------------- 15 套 2.5D 版式 (ED_L01..ED_L15) ----------------
    "ED_L01_DepthHero": _spec(
        "ED_L01_DepthHero",
        "2d",
        copy_fields=(
            _sf("kicker", 12, "kicker(<=9字完整观点眉标)"),
            _sf("headline_top", 6, "headline_top(4-5字核心反差)", no_truncate=True, max_cjk_units=5.2),
            _sf("headline_bottom", 6, "headline_bottom(4-6字核心结论)", no_truncate=True, max_cjk_units=5.6),
            _sf("stamp", 6, "stamp(<=4字)", no_truncate=True),
        ),
    ),
    "ED_L02_BleedRight": _spec(
        "ED_L02_BleedRight",
        "2d",
        copy_fields=(
            _sf("kicker", 12, "kicker(<=8字)"),
            _sf("line1", 8, "line1(<=6字)", no_truncate=True),
            _sf("line2", 8, "line2(<=6字)", no_truncate=True),
            _sf("note", 18, "note(<=14字完整结论)"),
            _sf("badge", 6, "badge(<=5字)", no_truncate=True),
        ),
    ),
    "ED_L03_BleedLeft": _spec(
        "ED_L03_BleedLeft",
        "2d",
        copy_fields=(
            _sf("tape", 8, "tape(<=7字)"),
            _sf("line1", 8, "line1(<=6字)", no_truncate=True),
            _sf("line2", 8, "line2(<=6字)", no_truncate=True),
            _sf("note", 18, "note(<=14字完整结论)"),
        ),
    ),
    "ED_L04_MagazineSplitV": _spec(
        "ED_L04_MagazineSplitV",
        "2d",
        copy_fields=(
            _sf("line1", 8, "line1(<=6字)", no_truncate=True),
            _sf("line2", 8, "line2(<=6字)", no_truncate=True),
        ),
        repeating_array_fields=(
            ArrayFieldSpec("tags", "str", min_items=2, max_items=3, str_max_chars=6, hint="tags(2-3项短词每项<=5字)"),
        ),
    ),
    "ED_L05_DiagonalClash": _spec(
        "ED_L05_DiagonalClash",
        "2d",
        copy_fields=(
            _sf("old_label", 6, "old_label(<=5字)"),
            _sf("old_text", 12, "old_text(<=9字)"),
            _sf("new_label", 6, "new_label(<=5字)"),
            _sf("new_text", 12, "new_text(<=9字)"),
            _sf("badge", 6, "badge(<=5字)", no_truncate=True),
        ),
        extra_singletons=("old_text", "new_text"),
    ),
    "ED_L06_PosterColumn": _spec(
        "ED_L06_PosterColumn",
        "2d",
        copy_fields=(
            _sf("column_word", 5, "column_word(<=4字)", no_truncate=True),
            _sf("line1", 8, "line1(<=6字)", no_truncate=True),
            _sf("line2", 8, "line2(<=6字)", no_truncate=True),
            _sf("note", 18, "note(<=14字完整结论)"),
        ),
    ),
    "ED_L07_GiantStatSculpture": _spec(
        "ED_L07_GiantStatSculpture",
        "2d",
        is_numeric=True,
        copy_fields=(
            _sf("label", 14, "label(<=11字)"),
            _sf("stat_value", 10, "stat_value(<=10字本拍数字+单位)", is_numeric_display=True),
            _sf("unit", 12, "unit(<=8字)"),
            _sf("sub_metric", 24, "sub_metric(<=20字含具体数字语境)"),
            _sf("stamp", 6, "stamp(<=5字)", no_truncate=True),
        ),
    ),
    "ED_L08_TicketTheater": _spec(
        "ED_L08_TicketTheater",
        "2d",
        copy_fields=(
            _sf("title", 12, "title(<=8字)"),
            _sf("stamp", 6, "stamp(<=5字)", no_truncate=True),
        ),
        repeating_array_fields=(
            ArrayFieldSpec(
                "tickets",
                "dict",
                min_items=2,
                max_items=3,
                sub_fields=(_sf("title", 9), _sf("sub", 15)),
                hint="tickets(2-3项{title<=6字,sub<=12字})",
            ),
        ),
    ),
    "ED_L09_GridRadar": _spec(
        "ED_L09_GridRadar",
        "2d",
        copy_fields=(_sf("title", 12, "title(<=8字)"),),
        repeating_array_fields=(
            ArrayFieldSpec(
                "items",
                "dict",
                min_items=2,
                max_items=4,
                sub_fields=(_sf("title", 9), _sf("sub", 15)),
                hint="items(2-4项{title<=6字,sub<=12字})",
            ),
        ),
    ),
    "ED_L10_PaperFeedMachine": _spec(
        "ED_L10_PaperFeedMachine",
        "2d",
        copy_fields=(_sf("title", 12, "title(<=8字)"),),
        repeating_array_fields=(
            ArrayFieldSpec("lines", "str", min_items=2, max_items=3, str_max_chars=20, hint="lines(2-3项6-14字独立结论)"),
        ),
    ),
    "ED_L11_EditorialWindow": _spec(
        "ED_L11_EditorialWindow",
        "2d",
        copy_fields=(
            _sf("title", 12, "title(<=8字)"),
            _sf("body", 24, "body(<=18字完整结论)"),
        ),
        repeating_array_fields=(
            ArrayFieldSpec("tags", "str", min_items=2, max_items=2, str_max_chars=6, hint="tags(2项短词每项<=5字)"),
        ),
        extra_singletons=("body",),
    ),
    "ED_L12_DualPropAct": _spec(
        "ED_L12_DualPropAct",
        "2d",
        copy_fields=(
            _sf("title", 12, "title(<=8字)"),
            _sf("left_label", 8, "left_label(<=7字)"),
            _sf("right_label", 8, "right_label(<=7字)"),
            _sf("stamp", 6, "stamp(<=5字)", no_truncate=True),
        ),
    ),
    "ED_L13_UIFocus": _spec(
        "ED_L13_UIFocus",
        "2d",
        copy_fields=(
            _sf("title", 14, "title(<=10字)"),
            _sf("kicker", 18, "kicker(<=14字)"),
            _sf("badge", 6, "badge(<=5字)", no_truncate=True),
        ),
        repeating_array_fields=(
            ArrayFieldSpec("ui_lines", "str", min_items=2, max_items=4, str_max_chars=24, hint="ui_lines(2-3条完整要点<=22字)"),
        ),
    ),
    "ED_L14_PromptPaperCard": _spec(
        "ED_L14_PromptPaperCard",
        "2d",
        copy_fields=(
            _sf("title", 14, "title(<=10字)"),
            _sf("footer_note", 10, "footer_note(<=8字)"),
        ),
        repeating_array_fields=(
            ArrayFieldSpec("prompt_lines", "str", min_items=2, max_items=4, str_max_chars=28, hint="prompt_lines(2-4项实操参数行<=22字)"),
        ),
    ),
    "ED_L15_ChapterSlate": _spec(
        "ED_L15_ChapterSlate",
        "2d",
        copy_fields=(
            _sf("title", 12, "title(4-8字完整章节短标题)"),
            _sf("subtitle", 18, "subtitle(<=14字)"),
        ),
    ),
    # ---------------- 10 套 Three.js 3D 模具 (ED_3D_*) ----------------
    "ED_3D_DominoBars": _spec(
        "ED_3D_DominoBars",
        "3d",
        is_numeric=True,
        copy_fields=(
            _sf("title", 14, "title(<=10字)"),
            _sf("subtitle", 20, "subtitle(<=14字)"),
            _sf("stamp", 6, "stamp(<=5字)", no_truncate=True),
        ),
        repeating_array_fields=(
            ArrayFieldSpec(
                "bars",
                "dict",
                min_items=2,
                max_items=3,
                sub_fields=(_sf("label", 8), _sf("display", 10, is_numeric_display=True)),
                hint="bars(2-3项{label<=6字,display<=8字})",
                preserve_extra_keys=("tone", "hero"),
            ),
        ),
    ),
    "ED_3D_FlipBox": _spec(
        "ED_3D_FlipBox",
        "3d",
        copy_fields=(
            _sf("title", 14, "title(<=10字)"),
            _sf("subtitle", 20, "subtitle(<=14字)"),
            _sf("stamp", 6, "stamp(<=5字)", no_truncate=True),
            _sf("caption", 24, "caption(<=18字)"),
        ),
        repeating_array_fields=(
            ArrayFieldSpec(
                "cards",
                "dict",
                min_items=2,
                max_items=3,
                sub_fields=(_sf("title", 9), _sf("sub", 15)),
                hint="cards(2-3项{title<=6字,sub<=12字，每张title与sub互补禁复读})",
            ),
        ),
    ),
    "ED_3D_Terminal": _spec(
        "ED_3D_Terminal",
        "3d",
        copy_fields=(
            _sf("title", 18, "title(<=16字)"),
            _sf("subtitle", 20, "subtitle(<=14字)"),
            _sf("command", 46, "command(<=42字真实命令)"),
            _sf("caption", 24, "caption(<=18字)"),
        ),
        repeating_array_fields=(
            ArrayFieldSpec("output_lines", "str", min_items=2, max_items=4, str_max_chars=32, hint="output_lines(2-4行终端真实输出)"),
        ),
    ),
    "ED_3D_PhoneStage": _spec(
        "ED_3D_PhoneStage",
        "3d",
        copy_fields=(
            _sf("title", 14, "title(<=10字)"),
            _sf("subtitle", 20, "subtitle(<=14字)"),
            _sf("screen_title", 14, "screen_title(<=10字)"),
            _sf("stamp", 6, "stamp(<=5字)", no_truncate=True),
            _sf("caption", 24, "caption(<=18字)"),
        ),
        repeating_array_fields=(
            ArrayFieldSpec("highlights", "str", min_items=2, max_items=3, str_max_chars=16, hint="highlights(2-3条界面要点<=12字)"),
        ),
    ),
    "ED_3D_ChipCore": _spec(
        "ED_3D_ChipCore",
        "3d",
        copy_fields=(
            _sf("title", 14, "title(<=10字)"),
            _sf("subtitle", 20, "subtitle(<=14字)"),
            _sf("core_label", 10, "core_label(<=8字)"),
            _sf("stamp", 6, "stamp(<=5字)", no_truncate=True),
            _sf("caption", 24, "caption(<=18字)"),
        ),
        repeating_array_fields=(
            ArrayFieldSpec("nodes", "str", min_items=2, max_items=4, str_max_chars=12, hint="nodes(2-4个架构节点<=8字)"),
        ),
    ),
    "ED_3D_ToggleDeck": _spec(
        "ED_3D_ToggleDeck",
        "3d",
        copy_fields=(
            _sf("title", 14, "title(<=10字)"),
            _sf("subtitle", 20, "subtitle(<=14字)"),
            _sf("stamp", 6, "stamp(<=5字)", no_truncate=True),
            _sf("caption", 24, "caption(<=18字)"),
        ),
        repeating_array_fields=(
            ArrayFieldSpec(
                "toggles",
                "dict",
                min_items=2,
                max_items=3,
                sub_fields=(_sf("label", 10),),
                hint="toggles(2-3项{label:3-8字完整参数名,state:true/false})",
                preserve_extra_keys=("state",),
            ),
        ),
    ),
    "ED_3D_PipelineTrack": _spec(
        "ED_3D_PipelineTrack",
        "3d",
        copy_fields=(
            _sf("title", 14, "title(<=10字)"),
            _sf("subtitle", 20, "subtitle(<=14字)"),
            _sf("stamp", 6, "stamp(<=5字)", no_truncate=True),
            _sf("caption", 24, "caption(<=18字)"),
        ),
        repeating_array_fields=(
            ArrayFieldSpec(
                "steps",
                "dict",
                min_items=3,
                max_items=3,
                sub_fields=(_sf("title", 9), _sf("sub", 14)),
                hint="steps(3项{title<=7字具体动作,sub<=12字具体产物，禁写环节1流转})",
            ),
        ),
    ),
    "ED_3D_VaultCoins": _spec(
        "ED_3D_VaultCoins",
        "3d",
        is_numeric=True,
        copy_fields=(
            _sf("title", 14, "title(<=10字)"),
            _sf("subtitle", 20, "subtitle(<=14字)"),
            _sf("stamp", 6, "stamp(<=5字)", no_truncate=True),
            _sf("caption", 24, "caption(<=18字)"),
        ),
        repeating_array_fields=(
            ArrayFieldSpec(
                "metrics",
                "dict",
                min_items=1,
                max_items=3,
                sub_fields=(_sf("label", 8), _sf("display", 10, is_numeric_display=True)),
                hint="metrics(1-3项{label<=6字,display<=8字})",
            ),
        ),
    ),
    "ED_3D_BalanceScale": _spec(
        "ED_3D_BalanceScale",
        "3d",
        copy_fields=(
            _sf("title", 14, "title(<=10字)"),
            _sf("subtitle", 20, "subtitle(<=14字)"),
            _sf("left_label", 8, "left_label(<=7字)"),
            _sf("right_label", 8, "right_label(<=7字)"),
            _sf("stamp", 6, "stamp(<=5字)", no_truncate=True),
            _sf("caption", 24, "caption(<=18字)"),
        ),
    ),
    "ED_3D_RadarDial": _spec(
        "ED_3D_RadarDial",
        "3d",
        is_numeric=True,
        copy_fields=(
            _sf("title", 14, "title(<=10字)"),
            _sf("subtitle", 20, "subtitle(<=14字)"),
            _sf("metric_value", 12, "metric_value(<=10字本拍数字)", is_numeric_display=True),
            _sf("metric_label", 10, "metric_label(<=8字)"),
            _sf("stamp", 6, "stamp(<=5字)", no_truncate=True),
            _sf("caption", 24, "caption(<=18字)"),
        ),
    ),
    # ---------------- 14 套精选数据 FredTalk (CURATED_DATA_FREDTALK_15) ----------------
    "T20o-StatSlam-3x4": _spec(
        "T20o-StatSlam-3x4",
        "fredtalk",
        is_numeric=True,
        copy_fields=(
            _sf("title", 12, "title(<=9字)"),
            _sf("unit", 10, "unit(<=8字)"),
            _sf("caption", 22, "caption(<=18字含数字语境)"),
            _sf("highlight", 8, "highlight(<=6字)"),
        ),
    ),
    "T14e-StatTriplet-3x4": _spec(
        "T14e-StatTriplet-3x4",
        "fredtalk",
        is_numeric=True,
        copy_fields=(_sf("title", 12, "title(<=9字)"),),
        repeating_array_fields=(
            ArrayFieldSpec(
                "stats",
                "dict",
                min_items=2,
                max_items=3,
                sub_fields=(_sf("label", 8), _sf("unit", 12), _sf("suffix", 6)),
                hint="stats(2-3项{label<=6字,value:本拍数字,suffix:单位,unit:具体含义含数字<=10字})",
                preserve_extra_keys=("value", "decimals", "suffix"),
            ),
        ),
    ),
    "T14a-ABTimeRace-3x4": _spec(
        "T14a-ABTimeRace-3x4",
        "fredtalk",
        is_numeric=True,
        copy_fields=(
            _sf("title", 12, "title(<=10字)"),
            _sf("labelA", 10, "labelA(<=8字)"),
            _sf("labelB", 10, "labelB(<=8字)"),
            _sf("caption", 22, "caption(<=18字)"),
        ),
    ),
    "T14b-SpecLand-3x4": _spec(
        "T14b-SpecLand-3x4",
        "fredtalk",
        is_numeric=True,
        copy_fields=(
            _sf("label", 10, "label(<=8字)"),
            _sf("suffix", 6, "suffix(数字后单位如 套/种/张/%/秒)"),
            _sf("unit", 12, "unit(<=10字)"),
            _sf("meaning", 18, "meaning(<=14字含数字语境)"),
            _sf("highlight", 8, "highlight(<=6字数字+单位)"),
        ),
    ),
    "T14c-PriceLand-3x4": _spec(
        "T14c-PriceLand-3x4",
        "fredtalk",
        is_numeric=True,
        copy_fields=(
            _sf("label", 10, "label(<=8字)"),
            _sf("unit", 12, "unit(<=10字)"),
            _sf("meaning", 18, "meaning(<=14字)"),
            _sf("caption", 22, "caption(<=18字)"),
        ),
    ),
    "T14d-ValueShift-3x4": _spec(
        "T14d-ValueShift-3x4",
        "fredtalk",
        is_numeric=True,
        copy_fields=(
            _sf("label", 12, "label(<=10字)"),
            _sf("suffix", 6, "suffix(数字后单位如 套/种/项/%)"),
            _sf("deltaText", 14, "deltaText(<=10字跃迁结果)"),
        ),
        nested_dict_fields=(
            NestedDictFieldSpec("from", (_sf("name", 8),), numeric_keys=("value",), hint="from({name<=6字,value:数字})"),
            NestedDictFieldSpec("to", (_sf("name", 8),), numeric_keys=("value",), hint="to({name<=6字,value:数字})"),
        ),
    ),
    "T14f-Gauge-3x4": _spec(
        "T14f-Gauge-3x4",
        "fredtalk",
        is_numeric=True,
        copy_fields=(
            _sf("suffix", 6, "suffix(单位如 %/秒/倍)"),
            _sf("caption", 24, "caption(<=20字含数字语境)"),
        ),
    ),
    "T15a-ScoreBars-3x4": _spec(
        "T15a-ScoreBars-3x4",
        "fredtalk",
        is_numeric=True,
        copy_fields=(
            _sf("suffix", 6, "suffix(数字单位如 种/套/%)"),
            _sf("caption", 20, "caption(<=16字)"),
        ),
        repeating_array_fields=(
            ArrayFieldSpec(
                "items",
                "dict",
                min_items=2,
                max_items=4,
                sub_fields=(_sf("label", 10),),
                hint="items(2-4项{label<=8字,value:本拍数字})",
                preserve_extra_keys=("value",),
            ),
        ),
        extra_meta=("highlight",),
    ),
    "T15d-CostLedger-3x4": _spec(
        "T15d-CostLedger-3x4",
        "fredtalk",
        is_numeric=True,
        copy_fields=(_sf("title", 12, "title(<=10字)"), _sf("caption", 20, "caption(<=16字)")),
        repeating_array_fields=(
            ArrayFieldSpec(
                "items",
                "dict",
                min_items=2,
                max_items=4,
                sub_fields=(_sf("label", 10), _sf("amount", 10)),
                hint="items(2-4项{label<=8字,amount<=8字})",
            ),
        ),
    ),
    "T15e-TrendLine-3x4": _spec(
        "T15e-TrendLine-3x4",
        "fredtalk",
        is_numeric=True,
        copy_fields=(_sf("title", 12, "title(<=10字)"), _sf("caption", 20, "caption(<=16字)")),
    ),
    "T15f-DonutShare-3x4": _spec(
        "T15f-DonutShare-3x4",
        "fredtalk",
        is_numeric=True,
        copy_fields=(_sf("title", 12, "title(<=10字)"), _sf("caption", 20, "caption(<=16字)")),
        repeating_array_fields=(
            ArrayFieldSpec(
                "slices",
                "dict",
                min_items=2,
                max_items=4,
                sub_fields=(_sf("label", 8),),
                hint="slices(2-4项{label<=6字,value:数字})",
                preserve_extra_keys=("value",),
            ),
        ),
    ),
    "T15i-PlanTable-3x4": _spec(
        "T15i-PlanTable-3x4",
        "fredtalk",
        is_numeric=True,
        copy_fields=(_sf("title", 12, "title(<=10字)"), _sf("caption", 20, "caption(<=16字)")),
        repeating_array_fields=(
            ArrayFieldSpec(
                "plans",
                "dict",
                min_items=2,
                max_items=3,
                sub_fields=(_sf("name", 8), _sf("price", 8)),
                hint="plans(2-3项{name<=6字,price<=8字})",
            ),
        ),
    ),
    "T17b-TerminalRun-3x4": _spec(
        "T17b-TerminalRun-3x4",
        "fredtalk",
        is_numeric=False,
        copy_fields=(
            _sf("title", 16, "title(<=14字)"),
            _sf("command", 46, "command(<=42字)"),
            _sf("caption", 20, "caption(<=16字)"),
        ),
        repeating_array_fields=(
            ArrayFieldSpec("lines", "str", min_items=2, max_items=4, str_max_chars=32, hint="lines(2-4行终端输出)"),
        ),
    ),
    "T18d-RepoCard-3x4": _spec(
        "T18d-RepoCard-3x4",
        "fredtalk",
        is_numeric=False,
        copy_fields=(
            _sf("repo", 28, "repo(owner/name)"),
            _sf("desc", 24, "desc(<=20字)"),
            _sf("caption", 20, "caption(<=16字)"),
        ),
    ),
}

NUMERIC_TEMPLATES: frozenset[str] = frozenset(
    tid for tid, spec in TEMPLATE_REGISTRY.items() if spec.is_numeric
)


def get_template_spec(tid: str) -> TemplateSpec | None:
    return TEMPLATE_REGISTRY.get(str(tid or "").strip())


def all_template_ids(family: str | None = None) -> tuple[str, ...]:
    if family is None:
        return tuple(TEMPLATE_REGISTRY.keys())
    return tuple(tid for tid, s in TEMPLATE_REGISTRY.items() if s.family == family)


def is_numeric_template(tid: str) -> bool:
    return str(tid or "").strip() in NUMERIC_TEMPLATES


def build_llm_schema_hint(tid: str) -> str:
    """从注册表生成完整 LLM 字段提示（自动覆盖 2D/3D/FredTalk 全部标量、数组与嵌套字典字段）。"""
    spec = get_template_spec(tid)
    if spec is None:
        return "title(<=8字), line1(<=6字), line2(<=6字), stamp(<=5字)"
    parts: list[str] = []
    for sf in spec.copy_fields:
        parts.append(sf.hint)
    for af in spec.repeating_array_fields:
        parts.append(af.hint or af.name)
    for nd in spec.nested_dict_fields:
        parts.append(nd.hint or nd.name)
    return ", ".join(parts)


def extract_visible_text_fields(tid: str, props: dict[str, Any] | None) -> list[tuple[str, str]]:
    """按注册表抽取模板 props 中所有用户可见文本 `(field_path, text)`，跳过全部技术/元字段。"""
    if not isinstance(props, dict):
        return []
    spec = get_template_spec(tid)
    out: list[tuple[str, str]] = []

    if spec is not None:
        for sf in spec.copy_fields:
            val = props.get(sf.name)
            if isinstance(val, str) and val.strip():
                out.append((sf.name, val.strip()))
        # Numeric FredTalk templates may store numeric `value` paired with `suffix`
        if spec.is_numeric and "value" in props and props.get("value") is not None:
            v = props["value"]
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                suf = str(props.get("suffix") or props.get("unit") or "").strip()
                out.append(("value", f"{v}{suf}".strip()))
        for af in spec.repeating_array_fields:
            arr = props.get(af.name)
            if not isinstance(arr, list):
                continue
            for idx, item in enumerate(arr):
                if af.item_kind == "str":
                    if isinstance(item, str) and item.strip():
                        out.append((f"{af.name}[{idx}]", item.strip()))
                elif isinstance(item, dict):
                    parts: list[str] = []
                    for sub in af.sub_fields:
                        sv = item.get(sub.name)
                        if isinstance(sv, str) and sv.strip():
                            out.append((f"{af.name}[{idx}].{sub.name}", sv.strip()))
                            parts.append(sv.strip())
                    if "value" in af.preserve_extra_keys and item.get("value") is not None:
                        vv = item["value"]
                        if isinstance(vv, (int, float)) and not isinstance(vv, bool):
                            suf = str(item.get("suffix") or "").strip()
                            out.append((f"{af.name}[{idx}].value", f"{vv}{suf}".strip()))
        for nd in spec.nested_dict_fields:
            sub_d = props.get(nd.name)
            if not isinstance(sub_d, dict):
                continue
            for sub in nd.sub_fields:
                sv = sub_d.get(sub.name)
                if isinstance(sv, str) and sv.strip():
                    out.append((f"{nd.name}.{sub.name}", sv.strip()))
            for nk in nd.numeric_keys:
                nv = sub_d.get(nk)
                if isinstance(nv, (int, float)) and not isinstance(nv, bool):
                    out.append((f"{nd.name}.{nk}", str(nv)))
        return out

    # Fallback for unknown templates: walk dict skipping COMMON_META_FIELDS
    def _walk(obj: Any, prefix: str) -> None:
        if isinstance(obj, dict):
            for k, v in obj.items():
                if k in COMMON_META_FIELDS:
                    continue
                _walk(v, f"{prefix}.{k}" if prefix else str(k))
        elif isinstance(obj, list):
            for i, it in enumerate(obj):
                _walk(it, f"{prefix}[{i}]")
        elif isinstance(obj, str) and obj.strip():
            out.append((prefix, obj.strip()))

    _walk(props, "")
    return out


def count_repeating_slots(tid: str, props: dict[str, Any] | None) -> int:
    """精确统计模板重复阵列槽位数（仅计 `repeating_array_fields`，绝不误计 `subtitle/caption/stamp` 等单字段）。"""
    if not isinstance(props, dict):
        return 0
    spec = get_template_spec(tid)
    if spec is None:
        return 0
    total = 0
    for af in spec.repeating_array_fields:
        arr = props.get(af.name)
        if isinstance(arr, list):
            total += sum(1 for item in arr if item not in (None, "", {}))
    return total


_UNIT_LEAD_CHARS = frozenset("套种张项步次倍秒分时天月年元万亿%字条个款")


def _sync_numeric_suffix_with_unit(merged: dict[str, Any]) -> None:
    """防止数字卡 base_props 残留与 unit/highlight/meaning 矛盾的旧 suffix（如 highlight='5套' 但 suffix=' 秒'）。"""
    suf = str(merged.get("suffix") or "").strip()
    val = merged.get("value")
    val_s = str(int(val)) if isinstance(val, (int, float)) and not isinstance(val, bool) and float(val).is_integer() else (str(val) if val is not None else "")
    inferred = ""
    if val_s:
        for fk in ("highlight", "meaning", "unit", "caption", "deltaText"):
            txt = str(merged.get(fk) or "")
            m = re.search(rf"{re.escape(val_s)}\s*([{''.join(_UNIT_LEAD_CHARS)}])", txt)
            if m:
                inferred = m.group(1)
                break
    if not inferred:
        unit_s = str(merged.get("unit") or "").strip()
        if unit_s and unit_s[0] in _UNIT_LEAD_CHARS:
            inferred = unit_s[0]
    if inferred and suf and suf[0] in _UNIT_LEAD_CHARS and suf[0] != inferred:
        merged["suffix"] = f" {inferred}"


def _merge_single_array_field(
    af: ArrayFieldSpec,
    raw_arr: list[Any],
    base_arr: list[Any],
    validate_str: Callable[[Any, int, bool, float | None], str | None],
) -> list[Any] | None:
    if af.item_kind == "str":
        clean_strs = [v for item in raw_arr if (v := validate_str(item, af.str_max_chars, False, None)) is not None]
        return clean_strs[: af.max_items] if len(clean_strs) >= af.min_items else None
    clean_objs: list[dict[str, Any]] = []
    for idx, obj in enumerate(raw_arr):
        if not isinstance(obj, dict):
            continue
        new_obj: dict[str, Any] = {}
        valid_entry = True
        for sub in af.sub_fields:
            if sub.name in obj:
                sv = validate_str(obj.get(sub.name), sub.max_chars, sub.no_truncate, sub.max_cjk_units)
                if sv is not None:
                    new_obj[sub.name] = sv
                elif sub.name in ("title", "label", "name"):
                    valid_entry = False
                    break
        if not valid_entry or not new_obj:
            continue
        base_ref = base_arr[idx] if idx < len(base_arr) and isinstance(base_arr[idx], dict) else {}
        for ek in af.preserve_extra_keys:
            if ek in obj and obj[ek] is not None:
                new_obj[ek] = bool(obj[ek]) if ek == "state" else obj[ek]
            elif ek in base_ref:
                new_obj[ek] = base_ref[ek]
        clean_objs.append(new_obj)
    return clean_objs[: af.max_items] if len(clean_objs) >= af.min_items else None


def _merge_single_nested_dict(
    nd: NestedDictFieldSpec,
    raw_d: dict[str, Any],
    base_d: dict[str, Any],
    validate_str: Callable[[Any, int, bool, float | None], str | None],
) -> dict[str, Any] | None:
    out_d = dict(base_d)
    updated = False
    for sub in nd.sub_fields:
        if sub.name in raw_d:
            sv = validate_str(raw_d.get(sub.name), sub.max_chars, sub.no_truncate, sub.max_cjk_units)
            if sv is not None:
                out_d[sub.name] = sv
                updated = True
    for nk in nd.numeric_keys:
        if nk in raw_d and isinstance(raw_d[nk], (int, float)) and not isinstance(raw_d[nk], bool):
            out_d[nk] = raw_d[nk]
            updated = True
    return out_d if updated else None


def merge_llm_copy_fields(
    tid: str,
    base_props: dict[str, Any],
    refined: dict[str, Any],
    validate_str: Callable[[Any, int, bool, float | None], str | None],
) -> dict[str, Any]:
    """按注册表将 LLM 产出的标量、数组与嵌套字典字段全量校验并合并进 props（覆盖 2D/3D/FredTalk）。"""
    merged = dict(base_props)
    spec = get_template_spec(tid)
    if spec is None or not isinstance(refined, dict):
        return merged

    for sf in spec.copy_fields:
        if sf.name in refined:
            v = validate_str(refined.get(sf.name), sf.max_chars, sf.no_truncate, sf.max_cjk_units)
            if v is not None:
                merged[sf.name] = v

    if spec.is_numeric:
        for num_k in ("value", "valueA", "valueB"):
            nv = refined.get(num_k)
            if num_k in refined and isinstance(nv, (int, float)) and not isinstance(nv, bool):
                merged[num_k] = nv
        _sync_numeric_suffix_with_unit(merged)

    for af in spec.repeating_array_fields:
        raw_arr = refined.get(af.name)
        if isinstance(raw_arr, list) and raw_arr:
            base_arr = merged.get(af.name) if isinstance(merged.get(af.name), list) else []
            if (res := _merge_single_array_field(af, raw_arr, base_arr, validate_str)) is not None:
                merged[af.name] = res

    for nd in spec.nested_dict_fields:
        raw_d = refined.get(nd.name)
        if isinstance(raw_d, dict):
            base_d = merged.get(nd.name) if isinstance(merged.get(nd.name), dict) else {}
            if (res_d := _merge_single_nested_dict(nd, raw_d, base_d, validate_str)) is not None:
                merged[nd.name] = res_d

    # 4. Sync ED_L13_UIFocus focus_regions labels with updated ui_lines
    if tid == "ED_L13_UIFocus" and isinstance(merged.get("ui_lines"), list) and isinstance(merged.get("focus_regions"), list):
        ui_lines = merged["ui_lines"]
        updated_regs = []
        for ri, reg in enumerate(merged["focus_regions"]):
            if isinstance(reg, dict):
                reg_c = dict(reg)
                r_idx = int(reg_c.get("row_index", ri))
                if 0 <= r_idx < len(ui_lines):
                    reg_c["label"] = ui_lines[r_idx]
                updated_regs.append(reg_c)
        merged["focus_regions"] = updated_regs

    return merged


__all__ = [
    "ScalarFieldSpec",
    "ArrayFieldSpec",
    "NestedDictFieldSpec",
    "TemplateSpec",
    "COMMON_META_FIELDS",
    "COMMON_SINGLETON_FIELDS",
    "TEMPLATE_REGISTRY",
    "NUMERIC_TEMPLATES",
    "get_template_spec",
    "all_template_ids",
    "is_numeric_template",
    "build_llm_schema_hint",
    "extract_visible_text_fields",
    "count_repeating_slots",
    "merge_llm_copy_fields",
]
