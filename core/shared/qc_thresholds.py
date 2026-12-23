"""M06 / M08 / M09 共享质检与排片阈值唯一真相源（SSOT）。

职责：
1. 统一 `fullscreen_aroll_max_cuts`（消除 `persona_and_redlines.yaml` 10 / <=3 与 `constants.py` 9 三处冲突），
   兼容 `EP11_PlanA_v22`（9 次 / 137.6s → 上限 10）与长片（按 `max(9, ceil(duration_s / 15.0))` 缩放）。
2. 统一 `step_trigger_max_lead_s = 0.60`（兼容 `STEP_KEYWORD_EARLY_MAX_S`），从 `shared/locked_audio.json` 读取 FPS 与响度。
3. 仅依赖 `shared.contract` 与 `shared.geometry`，零反向模块依赖。
"""
from __future__ import annotations

import math

from shared.contract import locked_audio
from shared.geometry import (
    DEFAULT_CANVAS_3X4,
    DEFAULT_PIP_RECT_3X4,
    DEFAULT_SUBTITLE_BAND_3X4,
)

_LA = locked_audio()

# 1. 时长与帧率（源自 shared/locked_audio.json）
TARGET_FPS: float = float(_LA["fps"])
CFR_TOLERANCE_FPS: float = 0.5
DURATION_TOLERANCE_S: float = 0.5

# 2. 黑帧与冻帧
BLACK_FRAME_MEAN_MAX: float = 8.0
BLACK_FRAME_STD_MAX: float = 3.0
BLACK_FRAME_MAX_COUNT: int = 0

FREEZE_MAX_SEC: float = 1.40
FREEZE_MAD_THRESHOLD: float = 0.85
FREEZE_SCAN_FPS: int = 10

# 3. 音频响度（源自 shared/locked_audio.json）
MASTER_TARGET_LUFS: float = float(_LA["loudnorm"]["target_lufs"])
MASTER_LUFS_TOLERANCE: float = float(_LA["loudnorm"]["tolerance_lufs"])

# 4. B-roll 跨段去重 (dHash)
BROLL_DEDUP_MIN_HAMMING: int = 10
BROLL_DEDUP_WINDOW: int = 3

# 5. 圆窗人脸通过率
PIP_FACE_MIN_PASS_RATIO: float = 0.60

# 6. 真人全屏次数、占比、单镜及相邻连续总时长硬闸（唯一真相源）
FULLSCREEN_AROLL_RATIO_RANGE: tuple[float, float] = (0.025, 0.42)
FULLSCREEN_AROLL_MAX_CUTS: int = 9
FULLSCREEN_AROLL_SCALE_INTERVAL_S: float = 15.0
AROLL_MAX_SINGLE_S: float = 6.0
AROLL_MAX_CONTINUOUS_S: float = 6.5
AROLL_MAX_CONSECUTIVE_SEGS: int = 1


def max_fullscreen_aroll_cuts_for_duration(duration_s: float) -> int:
    """按成片总时长计算真人全屏最大允许次数：<=120s 上限 9 次，>120s 按每 15s 1 次线性缩放。"""
    if duration_s <= 120.0:
        return FULLSCREEN_AROLL_MAX_CUTS
    return max(FULLSCREEN_AROLL_MAX_CUTS, int(math.ceil(duration_s / FULLSCREEN_AROLL_SCALE_INTERVAL_S)))


# 7. MG 比例与防复用 / 非空 / OCR 硬闸
MG_MAX_DURATION_RATIO: float = 1.0
MG_MAX_USES_PER_TEMPLATE: int = 1
FORBIDDEN_ENGLISH_RESIDUE: tuple[str, ...] = ("UNLOCKED",)
NON_EMPTY_STD_MIN: float = 4.0
NON_EMPTY_INK_RATIO_MIN: float = 0.015
STILL_RATIO_MAX: float = 0.28

# 8. 9:16 抖音版无黑边
DOUYIN_BLACKBAR_BAND_RATIO: float = 0.10
DOUYIN_BLACKBAR_PURE_MEAN: float = 6.0
DOUYIN_BLACKBAR_PURE_STD: float = 1.8
DOUYIN_BLACKBAR_FLAT_MEAN: float = 14.0
DOUYIN_BLACKBAR_FLAT_STD: float = 0.6
DOUYIN_BLACKBAR_BAD_RATIO_LIMIT: float = 0.60

# 9. EDL 对齐
EDL_ALIGNMENT_CORR_THRESHOLD: float = 0.55
EDL_ALIGNMENT_MIN_RATIO: float = 0.90

# 10. 联系表
CONTACT_SHEET_INTERVAL_S: float = 4.0
CONTACT_SHEET_MIN_WIDTH: int = 1200

# 11. 码率与 3D 画布存活硬闸
MAX_BITRATE_MBPS: float = 9.5
ED_3D_CENTER_STD_MIN: float = 8.0
ED_3D_MIN_MOTION_DIFF: float = 0.5

# 12. 入点与步骤关键词抢跑硬闸（统一 0.60s）
ENTRY_EARLY_JUMP_MAX_S: float = 0.15
STEP_KEYWORD_EARLY_MAX_S: float = 0.60
STEP_TRIGGER_MAX_LEAD_S: float = STEP_KEYWORD_EARLY_MAX_S

# 13. 插画资产单期零复用硬闸
ILLUSTRATION_MAX_USES_PER_ASSET: int = 1

# 14. 演示长镜微事件间隔硬闸
MICRO_EVENT_MIN_SEG_DUR_S: float = 3.5
MICRO_EVENT_MAX_GAP_S: float = 2.5
MICRO_EVENT_DEMO_TEMPLATES: tuple[str, ...] = (
    "ED_L13_UIFocus",
    "ED_L14_PromptPaperCard",
    "ED_3D_Terminal",
    "ED_3D_PhoneStage",
    "ED_3D_PipelineTrack",
    "ED_3D_ToggleDeck",
)

# 15. 实证 Bullet Point 文案质量硬闸阈值（Phase 2/3 实证锁定）
BULLET_VERBATIM_4GRAM_P90_MAX: float = 0.25
BULLET_INTRA_CARD_JACCARD_MAX: float = 0.45
BULLET_SLOT_STUFFING_RATIO_MAX: float = 2.0

__all__ = [
    "TARGET_FPS",
    "CFR_TOLERANCE_FPS",
    "DURATION_TOLERANCE_S",
    "BLACK_FRAME_MEAN_MAX",
    "BLACK_FRAME_STD_MAX",
    "BLACK_FRAME_MAX_COUNT",
    "FREEZE_MAX_SEC",
    "FREEZE_MAD_THRESHOLD",
    "FREEZE_SCAN_FPS",
    "MASTER_TARGET_LUFS",
    "MASTER_LUFS_TOLERANCE",
    "BROLL_DEDUP_MIN_HAMMING",
    "BROLL_DEDUP_WINDOW",
    "DEFAULT_CANVAS_3X4",
    "DEFAULT_PIP_RECT_3X4",
    "DEFAULT_SUBTITLE_BAND_3X4",
    "PIP_FACE_MIN_PASS_RATIO",
    "FULLSCREEN_AROLL_RATIO_RANGE",
    "FULLSCREEN_AROLL_MAX_CUTS",
    "FULLSCREEN_AROLL_SCALE_INTERVAL_S",
    "AROLL_MAX_SINGLE_S",
    "AROLL_MAX_CONTINUOUS_S",
    "AROLL_MAX_CONSECUTIVE_SEGS",
    "max_fullscreen_aroll_cuts_for_duration",
    "MG_MAX_DURATION_RATIO",
    "MG_MAX_USES_PER_TEMPLATE",
    "FORBIDDEN_ENGLISH_RESIDUE",
    "NON_EMPTY_STD_MIN",
    "NON_EMPTY_INK_RATIO_MIN",
    "STILL_RATIO_MAX",
    "DOUYIN_BLACKBAR_BAND_RATIO",
    "DOUYIN_BLACKBAR_PURE_MEAN",
    "DOUYIN_BLACKBAR_PURE_STD",
    "DOUYIN_BLACKBAR_FLAT_MEAN",
    "DOUYIN_BLACKBAR_FLAT_STD",
    "DOUYIN_BLACKBAR_BAD_RATIO_LIMIT",
    "EDL_ALIGNMENT_CORR_THRESHOLD",
    "EDL_ALIGNMENT_MIN_RATIO",
    "CONTACT_SHEET_INTERVAL_S",
    "CONTACT_SHEET_MIN_WIDTH",
    "MAX_BITRATE_MBPS",
    "ED_3D_CENTER_STD_MIN",
    "ED_3D_MIN_MOTION_DIFF",
    "ENTRY_EARLY_JUMP_MAX_S",
    "STEP_KEYWORD_EARLY_MAX_S",
    "STEP_TRIGGER_MAX_LEAD_S",
    "ILLUSTRATION_MAX_USES_PER_ASSET",
    "MICRO_EVENT_MIN_SEG_DUR_S",
    "MICRO_EVENT_MAX_GAP_S",
    "MICRO_EVENT_DEMO_TEMPLATES",
    "BULLET_VERBATIM_4GRAM_P90_MAX",
    "BULLET_INTRA_CARD_JACCARD_MAX",
    "BULLET_SLOT_STUFFING_RATIO_MAX",
]
