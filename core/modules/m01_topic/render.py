"""M01 选题 — Step 1.4 (生成 topic_candidates.md + work/m01/candidates.json) 与 Step 1.5 (pick -> topic.json)。"""
from __future__ import annotations

import json
import os
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from shared import contract, redlines

from .scoring import DIMENSIONS, TRACK_LABELS, enforce_core_line_limit, sanitize_output_text, sanitize_slug

CANDIDATES_FILENAME = "candidates.json"
EP_ID_RE = re.compile(r"^EP[0-9]{2,3}_[A-Za-z0-9_]+$")


def _atomic_write_text(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, path)
    return path


def _format_media_line(cand: dict[str, Any]) -> str:
    media_items: list[str] = []
    for sp in cand.get("source_posts") or []:
        for m in sp.get("media") or []:
            media_items.append(str(m))
    base = "、".join(media_items) if media_items else "原帖附带视觉素材"
    note = cand.get("media_gate_note")
    if note:
        return f"{base}（{note}）"
    return base


def render_candidates_markdown(candidates: list[dict[str, Any]]) -> str:
    """Render exactly 3 candidate cards in the required Step 1.4 format."""
    if len(candidates) != 3:
        raise ValueError(f"Step 1.4 必须输出正好 3 张候选卡，当前为 {len(candidates)} 张")

    blocks: list[str] = ["# 本期候选选题卡", ""]
    for idx, cand in enumerate(candidates, 1):
        scores = cand["scores"]
        score_parts = [f"{label}：{scores[key]} 分" for key, label in DIMENSIONS]
        total_score = scores.get("total", sum(scores[k] for k, _ in DIMENSIONS))
        urls = [sp["url"] for sp in cand.get("source_posts") or [] if sp.get("url")]
        url_str = " / ".join(urls)
        track_label = TRACK_LABELS.get(cand.get("track", ""), cand.get("track_label") or "sevenjoey 故事拆解")

        title_clean = sanitize_output_text(cand["title_working"])
        core_clean = enforce_core_line_limit(cand["core_line"], fallback=title_clean)
        media_clean = sanitize_output_text(_format_media_line(cand))

        card_lines = [
            f"## 候选 {idx}",
            f"- 一句话选题：{title_clean}",
            f"- 核心主线：{core_clean}",
            f"- 5 维打分（总分 {total_score}/50 分）：{'；'.join(score_parts)}",
            f"- 原帖链接：{url_str}",
            f"- 原帖素材：{media_clean}",
            f"- 建议赛道：{track_label}",
            "",
        ]
        blocks.append("\n".join(card_lines))

    md = "\n".join(blocks).strip() + "\n"
    hits = redlines.scan(md)
    if hits:
        raise ValueError(f"topic_candidates.md 未通过红线扫描: {hits[:5]}")
    return md


def write_candidates_artifacts(
    ep: Path,
    candidates: list[dict[str, Any]],
    *,
    meta: dict[str, Any] | None = None,
) -> dict[str, Path]:
    """Step 1.4: Persist work/m01/candidates.json and topic_candidates.md (never writes topic.json)."""
    md_text = render_candidates_markdown(candidates)
    wdir = contract.work_dir(ep, "m01")
    cand_json_path = wdir / CANDIDATES_FILENAME
    payload = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "meta": meta or {},
        "candidates": candidates,
    }
    _atomic_write_text(cand_json_path, json.dumps(payload, ensure_ascii=False, indent=2))
    md_path = contract.ep_path(ep, "topic_candidates")
    _atomic_write_text(md_path, md_text)
    return {"candidates_md": md_path, "candidates_json": cand_json_path}


def generate_next_ep_id(slug: str, episodes_dir: Path | None = None) -> str:
    """Auto-generate EP{next_num:02d}_{EnglishSlug} from existing episodes in episodes_dir."""
    ep_root = episodes_dir or Path(contract.paths()["episodes_dir"])
    max_num = 0
    if ep_root.exists():
        for child in ep_root.iterdir():
            if not child.is_dir():
                continue
            m = re.match(r"^EP(\d+)(?:_|$)", child.name, re.IGNORECASE)
            if m:
                max_num = max(max_num, int(m.group(1)))
    next_num = max_num + 1
    clean_slug = sanitize_slug(slug, fallback="Topic")
    return f"EP{next_num:02d}_{clean_slug}"


def pick_candidate_to_topic(
    ep: Path,
    *,
    pick: int,
    ep_id: str | None = None,
    episodes_dir: Path | None = None,
) -> dict[str, Any]:
    """Step 1.5: Read work/m01/candidates.json and write picked candidate #N to topic.json."""
    if not (1 <= pick <= 3):
        raise ValueError(f"pick 必须在 1 到 3 之间，当前为 {pick}")

    cand_json_path = contract.work_dir(ep, "m01") / CANDIDATES_FILENAME
    if not cand_json_path.exists():
        raise FileNotFoundError(f"未找到 {cand_json_path}，请先不带 pick 运行 M01 生成候选卡")

    saved = json.loads(cand_json_path.read_text(encoding="utf-8"))
    candidates = saved.get("candidates") or []
    if len(candidates) < pick:
        raise IndexError(f"candidates.json 仅有 {len(candidates)} 条候选，无法选择 pick={pick}")

    picked = candidates[pick - 1]
    resolved_ep_id = (ep_id or "").strip()
    if resolved_ep_id:
        if not EP_ID_RE.match(resolved_ep_id):
            raise ValueError(f"传入的 ep_id 不符合契约格式 ^EP[0-9]{{2,3}}_[A-Za-z0-9_]+$: {resolved_ep_id}")
    else:
        resolved_ep_id = generate_next_ep_id(picked.get("slug") or "Topic", episodes_dir=episodes_dir)

    core_line = enforce_core_line_limit(picked["core_line"], fallback=picked["title_working"])
    title_working = sanitize_output_text(picked["title_working"])

    topic_obj: dict[str, Any] = {
        "schema": "topic.v8",
        "ep_id": resolved_ep_id,
        "title_working": title_working,
        "core_line": core_line,
        "track": picked["track"],
        "source_posts": picked["source_posts"],
        "visual_events_hint": picked.get("visual_events_hint") or [],
        "scores": picked.get("scores") or {},
        "picked_rank": pick,
        "created_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S"),
    }

    topic_path = contract.write(ep, "topic", topic_obj)
    return {
        "mode": "pick",
        "picked_rank": pick,
        "ep_id": resolved_ep_id,
        "topic_path": str(topic_path),
        "title_working": title_working,
        "track": picked["track"],
    }
