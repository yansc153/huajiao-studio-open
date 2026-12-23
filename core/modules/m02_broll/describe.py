"""2.4 看懂每个镜头：抽 3 帧（开头、中间、结尾），调用 shared.llm.chat_json(tier='vision') 生成结构化描述。"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from shared import llm, media

VALID_MOTIONS = (
    "static",
    "pan_zoom",
    "action",
    "ui_interaction",
    "talking_head",
    "result_reveal",
)


def _cjk_count(text: str) -> int:
    return sum("\u4e00" <= ch <= "\u9fff" for ch in text)


def _extract_three_frames(
    video_path: Path,
    start_s: float,
    end_s: float,
    frames_dir: Path,
    seg_id: str,
) -> tuple[list[Path], list[Any]]:
    """抽取开头、中间、结尾 3 帧，保存为 JPEG 并同时返回 BGR 帧数组用于硬字幕检测。"""
    dur = max(0.05, end_s - start_s)
    t_start = min(end_s, start_s + dur * 0.12)
    t_mid = (start_s + end_s) / 2.0
    t_end = max(start_s, end_s - dur * 0.12)

    paths: list[Path] = []
    arrays: list[Any] = []
    frames_dir.mkdir(parents=True, exist_ok=True)
    for idx, t in enumerate((t_start, t_mid, t_end)):
        img = media.frame_at(video_path, t)
        if img is None:
            continue
        out = frames_dir / f"{seg_id}_{idx}.jpg"
        import cv2

        cv2.imwrite(str(out), img)
        paths.append(out)
        arrays.append(img)
    return paths, arrays


def _sanitize_vision_result(
    raw: Any,
    *,
    start_s: float,
    end_s: float,
    shot_action_complete: bool,
    credit: str,
) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raw = {}

    desc = str(raw.get("desc") or "").strip()
    desc = re.sub(r"\s+", " ", desc)

    visible_raw = raw.get("visible")
    if isinstance(visible_raw, list):
        visible = [str(v).strip() for v in visible_raw if str(v).strip()][:8]
    elif isinstance(visible_raw, str) and visible_raw.strip():
        visible = [visible_raw.strip()]
    else:
        visible = []
    if not visible:
        visible = [credit[:30] or "画面主体"]

    motion = str(raw.get("motion") or "action").strip()
    if motion not in VALID_MOTIONS:
        motion = "action"

    vlm_complete = raw.get("action_complete")
    if isinstance(vlm_complete, bool):
        action_complete = shot_action_complete and vlm_complete
    else:
        action_complete = shot_action_complete

    mid_s = round((start_s + end_s) / 2.0, 3)
    try:
        best_s = float(raw.get("best_moment_s", mid_s))
    except (TypeError, ValueError):
        best_s = mid_s
    # 若模型误给了相对时间（0..len），转为绝对时间；再严格夹紧到 [start_s, end_s]
    if best_s < start_s and 0.0 <= best_s <= (end_s - start_s):
        best_s = start_s + best_s
    best_s = round(min(end_s, max(start_s, best_s)), 3)

    try:
        quality = float(raw.get("quality", 0.75))
    except (TypeError, ValueError):
        quality = 0.75
    if quality > 1.0 and quality <= 100.0:
        quality = quality / 100.0
    quality = round(min(1.0, max(0.0, quality)), 3)

    return {
        "desc": desc,
        "visible": visible,
        "motion": motion,
        "action_complete": action_complete,
        "best_moment_s": best_s,
        "quality": quality,
    }


def describe_segment(
    video_path: Path,
    *,
    seg_id: str,
    start_s: float,
    end_s: float,
    shot_action_complete: bool,
    credit: str,
    topic_core_line: str,
    frames_dir: Path,
    existing_descs: set[str],
) -> tuple[dict[str, Any], list[Any]]:
    """抽 3 帧并用 VLM 描述该镜头，同时返回 3 帧 BGR 图像供硬字幕检测复用。"""
    frame_paths, frame_arrays = _extract_three_frames(video_path, start_s, end_s, frames_dir, seg_id)
    if not frame_paths:
        raise RuntimeError(f"无法从 {video_path} [{start_s}..{end_s}] 抽取视频帧")

    avoid_block = ""
    if existing_descs:
        recent = list(existing_descs)[-10:]
        avoid_block = f"\n已有其他镜头的描述（禁止重复或雷同）：{json.dumps(recent, ensure_ascii=False)}"

    prompt = (
        "你是短视频剪辑素材分析员。下面按时间顺序给出同一个镜头的 3 张画面（开头、中间、结尾）。\n"
        f"镜头编号：{seg_id}，时间区间：{start_s:.2f}s–{end_s:.2f}s，来源标注：{credit}\n"
        f"本期选题主线参考（仅作背景，画面里没出现的东西绝不许编造）：{topic_core_line}"
        f"{avoid_block}\n\n"
        "请只输出一个 JSON 对象，包含以下字段：\n"
        "- desc：中文一句话（12–40 字），具体写画面里正在发生什么、主体是谁、出现什么变化或文字，禁止写「产品演示」「视频画面」这类空话。\n"
        "- visible：字符串数组（1–5 项），列出画面里真实看得见的关键实体、界面模块或文字。\n"
        f"- motion：从这 6 个值里严格选一个：{list(VALID_MOTIONS)}。\n"
        "- action_complete：布尔值，这 3 帧呈现的动作在当前区间内是否基本完整（动作中途被切断则填 false）。\n"
        f"- best_moment_s：数字，最精彩/信息量最高的那一秒（必须在 {start_s:.2f} 到 {end_s:.2f} 之间）。\n"
        "- quality：0 到 1 之间的小数，综合清晰度、构图与可用性打分。\n"
    )

    raw = llm.chat_json(prompt, images=frame_paths, tier="vision", timeout=90)
    info = _sanitize_vision_result(
        raw,
        start_s=start_s,
        end_s=end_s,
        shot_action_complete=shot_action_complete,
        credit=credit,
    )

    # 确保描述为有效中文（≥6 字且至少 4 个汉字）且不与已有描述重复
    if len(info["desc"]) < 6 or _cjk_count(info["desc"]) < 4 or info["desc"] in existing_descs:
        retry_prompt = (
            prompt
            + f"\n注意：上一版描述「{info['desc']}」过短、缺少中文或与已有镜头重复。"
            "请换一个更具体、体现本镜头独特画面元素的中文一句话。"
        )
        raw2 = llm.chat_json(retry_prompt, images=frame_paths, tier="vision", timeout=90)
        info = _sanitize_vision_result(
            raw2,
            start_s=start_s,
            end_s=end_s,
            shot_action_complete=shot_action_complete,
            credit=credit,
        )

    # 兜底唯一性保障（避免极端情况下模型仍复读）
    if len(info["desc"]) < 6 or _cjk_count(info["desc"]) < 4:
        vis_hint = "、".join(info["visible"][:2])
        info["desc"] = f"画面展示{vis_hint}在{start_s:.1f}至{end_s:.1f}秒间的动态过程"
    if info["desc"] in existing_descs:
        vis_tag = info["visible"][0] if info["visible"] else f"{start_s:.1f}秒处"
        candidate = f"{info['desc']}（{vis_tag}，{start_s:.1f}–{end_s:.1f}秒）"
        if candidate in existing_descs:
            candidate = f"{info['desc']}（片段{seg_id}）"
        info["desc"] = candidate

    existing_descs.add(info["desc"])
    return info, frame_arrays
