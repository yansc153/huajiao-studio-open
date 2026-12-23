"""M02 找片模块入口：视觉事件拆解 → 素材获取与转码 → 切镜头 → VLM 理解 → 硬字幕检测 → dHash 去重 → broll/inventory.json。"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from shared import contract

from .dedup import compute_middle_dhash, deduplicate_sources
from .describe import describe_segment
from .ingest import ingest_sources
from .shots import segment_video
from .subtitles import detect_burned_subs
from .visual_events import decompose_and_save


def run(ep: Path, opts: dict[str, Any]) -> dict[str, Any]:
    ep = Path(ep).resolve()
    opts = opts or {}

    # 2.1 读取 topic.json 并拆视觉事件 -> work/m02/visual_events.json
    topic = contract.read(ep, "topic")
    ve_payload = decompose_and_save(ep, topic, use_llm=True)

    # 2.2 获取素材并统一转为 30fps 无音轨 H.264 -> broll/sources/S01.mp4...
    source_records = ingest_sources(ep, opts, topic)

    work = contract.work_dir(ep, "m02")
    frames_dir = work / "frames"
    topic_core_line = str(topic.get("core_line") or "").strip()

    raw_sources: list[dict[str, Any]] = []
    existing_descs: set[str] = set()

    for rec in source_records:
        # 2.3 切镜头（1–12s）
        windows = segment_video(rec.abs_path, rec.duration_s, min_s=1.0, max_s=12.0)

        segments: list[dict[str, Any]] = []
        for idx, win in enumerate(windows, start=1):
            seg_id = f"{rec.source_id}_{idx:03d}"

            # 2.4 抽 3 帧并调用 VLM 看懂镜头
            vlm_info, frame_arrays = describe_segment(
                rec.abs_path,
                seg_id=seg_id,
                start_s=win.start_s,
                end_s=win.end_s,
                shot_action_complete=win.action_complete,
                credit=rec.credit,
                topic_core_line=topic_core_line,
                frames_dir=frames_dir,
                existing_descs=existing_descs,
            )

            # 2.5 硬字幕检测
            has_subs, crop_ratio = detect_burned_subs(frame_arrays)

            # 2.6 中间帧 dHash
            seg_dhash = compute_middle_dhash(rec.abs_path, win.start_s, win.end_s)

            seg_obj: dict[str, Any] = {
                "seg_id": seg_id,
                "start_s": round(win.start_s, 3),
                "end_s": round(win.end_s, 3),
                "desc": vlm_info["desc"],
                "visible": vlm_info["visible"],
                "motion": vlm_info["motion"],
                "action_complete": bool(vlm_info["action_complete"]),
                "best_moment_s": round(float(vlm_info["best_moment_s"]), 3),
                "quality": round(float(vlm_info["quality"]), 3),
                "has_burned_subs": bool(has_subs),
                "dhash": seg_dhash,
            }
            if has_subs:
                seg_obj["subs_crop_bottom_ratio"] = crop_ratio
            segments.append(seg_obj)

        raw_sources.append(
            {
                "source_id": rec.source_id,
                "path": rec.rel_path,
                "origin_url": rec.origin_url,
                "credit": rec.credit,
                "duration_s": rec.duration_s,
                "width": rec.width,
                "height": rec.height,
                "fps": rec.fps,
                "segments": segments,
            }
        )

    # 2.6 跨镜头 dHash 去重（≤4 留高质量）
    deduped_sources = deduplicate_sources(raw_sources, max_hamming=4)
    if not deduped_sources:
        raise RuntimeError("去重后没有剩余可用镜头")

    inventory = {
        "schema": "inventory.v8",
        "ep_id": str(topic["ep_id"]),
        "sources": deduped_sources,
    }
    inv_path = contract.write(ep, "inventory", inventory)

    total_segs = sum(len(s["segments"]) for s in deduped_sources)
    burned_count = sum(
        1 for s in deduped_sources for g in s["segments"] if g.get("has_burned_subs")
    )
    return {
        "inventory": str(inv_path),
        "visual_events": len(ve_payload.get("events") or []),
        "sources": len(deduped_sources),
        "segments": total_segs,
        "burned_subs_segments": burned_count,
    }
