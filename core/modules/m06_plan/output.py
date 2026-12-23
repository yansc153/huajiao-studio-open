"""Step 6.7: Assemble edl.v8 JSON, validate via shared.contract, and write plan/shot_table.md + plan/shot_table.csv."""
from __future__ import annotations

import csv
from pathlib import Path
from typing import Any

from shared import contract

SHOT_TABLE_COLUMNS: tuple[str, ...] = (
    "shot_id",
    "start_s",
    "end_s",
    "duration_s",
    "spoken_text",
    "visual_intent",
    "aspect",
    "modality",
    "asset_or_template_id",
    "qa_note",
    "status",
)


def compute_stats(segments: list[dict[str, Any]], duration_s: float) -> dict[str, Any]:
    """Compute exact EDL stats strictly from segments (error < 0.001)."""
    seg_dur_sum = sum(max(0.0, float(s["end"]) - float(s["start"])) for s in segments)
    denom = max(float(duration_s) if duration_s > 0 else seg_dur_sum, 1e-6)
    mg_dur = sum(max(0.0, float(s["end"]) - float(s["start"])) for s in segments if s["kind"] == "mg")
    broll_dur = sum(max(0.0, float(s["end"]) - float(s["start"])) for s in segments if s["kind"] == "broll")
    mg_ratio = round(mg_dur / denom, 4)
    broll_ratio = round(broll_dur / denom, 4)
    mg_templates = {
        s["mg"]["template_id"]
        for s in segments
        if s["kind"] == "mg" and s.get("mg") and s["mg"].get("template_id")
    }
    aroll_count = sum(1 for s in segments if s["kind"] == "aroll_full")
    broll_segs = [
        s["broll"]["seg_id"]
        for s in segments
        if s["kind"] == "broll" and s.get("broll") and s["broll"].get("seg_id")
    ]
    broll_reuse = len(broll_segs) - len(set(broll_segs))
    return {
        "mg_ratio": mg_ratio,
        "broll_ratio": broll_ratio,
        "mg_template_count": len(mg_templates),
        "aroll_full_count": aroll_count,
        "broll_reuse_count": broll_reuse,
    }


def refresh_edl_stats(edl: dict[str, Any]) -> dict[str, Any]:
    """Force-recompute edl['stats'] from edl['segments'] in place and return edl."""
    segments = edl.get("segments") or []
    duration_s = float(edl.get("duration_s") or 0.0)
    if duration_s <= 0.0 and segments:
        duration_s = max(float(s["end"]) for s in segments)
    prev_stats = edl.get("stats") if isinstance(edl.get("stats"), dict) else {}
    new_stats = compute_stats(segments, duration_s)
    for opt_k in ("broll_target_ratio", "available_broll_s", "broll_gap_s", "broll_gap_note", "tutorial_mode", "copy_source", "llm_refined_ratio", "round2_rewritten", "degraded_reason"):
        if opt_k in prev_stats:
            new_stats[opt_k] = prev_stats[opt_k]
    edl["stats"] = new_stats
    return edl


def build_edl(
    ep_id: str,
    duration_s: float,
    segments: list[dict[str, Any]],
    *,
    rounds: int,
    critic_model: str = "shared.llm:vision",
) -> dict[str, Any]:
    """Build schema-compliant edl.v8 dict with exact segment-derived stats."""
    scores = [float(s["score"]) for s in segments if isinstance(s.get("score"), (int, float))]
    if scores and len(scores) == len(segments):
        min_sc = round(min(scores), 2)
        mean_sc = round(sum(scores) / len(scores), 2)
    else:
        min_sc = 0.0
        mean_sc = 0.0
        if not str(critic_model).startswith("unscored"):
            critic_model = "unscored: 视觉评分缺失，0 分不是评分"
    edl = {
        "schema": "edl.v8",
        "ep_id": ep_id,
        "duration_s": round(float(duration_s), 3),
        "fps": 30,
        "segments": segments,
        "stats": compute_stats(segments, duration_s),
        "critic": {
            "rounds": int(max(1, min(3, rounds))),
            "min_score": min_sc,
            "mean_score": mean_sc,
            "model": critic_model,
        },
    }
    return refresh_edl_stats(edl)


def _md_escape(text: str) -> str:
    return (text or "").replace("|", "｜").replace("\n", " ").strip()


def _csv_clean(text: str) -> str:
    return (text or "").replace("\r", " ").replace("\n", " ").strip()


def _source_aspect_map(ep: Path | None) -> dict[str, str]:
    if ep is None:
        return {}
    inv_p = contract.ep_path(ep, "inventory")
    if not inv_p.exists():
        return {}
    try:
        inv = contract.read(ep, "inventory")
    except Exception:
        return {}
    out: dict[str, str] = {}
    for src in inv.get("sources") or []:
        sid = str(src.get("source_id") or "")
        w = int(src.get("width") or 0)
        h = int(src.get("height") or 0)
        if sid and w > 0 and h > 0:
            out[sid] = "16:9" if w > h else ("3:4" if abs(w / h - 0.75) < 0.08 else "9:16")
    return out


def build_shot_rows(
    segments: list[dict[str, Any]],
    beat_texts: dict[int, str],
    *,
    ep: Path | None = None,
) -> list[dict[str, Any]]:
    """Build normalized director shot table rows with the fixed 11 columns."""
    aspect_by_src = _source_aspect_map(ep)
    rows: list[dict[str, Any]] = []
    for seg in segments:
        idx = int(seg["idx"])
        t0 = float(seg["start"])
        t1 = float(seg["end"])
        dur = round(max(0.0, t1 - t0), 3)
        kind = str(seg["kind"])
        spoken = _csv_clean(beat_texts.get(idx, "") or str(seg.get("spoken_text") or ""))
        intent = _csv_clean(str(seg.get("intent") or ""))
        reason = _csv_clean(str(seg.get("reason") or ""))
        sc = seg.get("score")
        sc_note = f"score={float(sc):.1f}" if isinstance(sc, (int, float)) else "unscored"
        if kind == "broll" and seg.get("broll"):
            br = seg["broll"]
            sid = str(br.get("source_id") or "")
            asset = f"{br.get('seg_id', sid)} ({float(br.get('src_in', 0)):.1f}-{float(br.get('src_out', 0)):.1f}s)"
            aspect = aspect_by_src.get(sid, "unknown")
            status = "有真原片"
        elif kind == "mg" and seg.get("mg"):
            asset = str(seg["mg"].get("template_id") or "")
            aspect = "3:4"
            status = "用 MG 补位" if asset else "无可用素材缺口"
        elif kind == "aroll_full":
            asset = "aroll_full"
            aspect = "3:4"
            status = "有真原片"
        else:
            asset = ""
            aspect = "3:4"
            status = "无可用素材缺口"
        qa_note = f"{sc_note}; {reason}" if reason else sc_note
        rows.append({
            "shot_id": f"S{idx:02d}",
            "start_s": f"{t0:.3f}",
            "end_s": f"{t1:.3f}",
            "duration_s": f"{dur:.3f}",
            "spoken_text": spoken,
            "visual_intent": intent,
            "aspect": aspect,
            "modality": kind,
            "asset_or_template_id": asset,
            "qa_note": qa_note,
            "status": status,
        })
    return rows


def format_shot_table(
    segments: list[dict[str, Any]],
    beat_texts: dict[int, str],
    *,
    ep: Path | None = None,
    stats: dict[str, Any] | None = None,
) -> str:
    """Format `plan/shot_table.md` Markdown table with the fixed 11 columns."""
    rows = build_shot_rows(segments, beat_texts, ep=ep)
    header = " | ".join(SHOT_TABLE_COLUMNS)
    sep = " | ".join("---" for _ in SHOT_TABLE_COLUMNS)
    lines = [
        "# 分镜规划表（M06 · 可审可改）",
        "",
    ]
    if isinstance(stats, dict) and ("broll_gap_s" in stats or "broll_target_ratio" in stats):
        br_pct = round(float(stats.get("broll_ratio") or 0.0) * 100.0, 1)
        tgt_pct = round(float(stats.get("broll_target_ratio") or 0.0) * 100.0, 1)
        gap_s = float(stats.get("broll_gap_s") or 0.0)
        avail_s = float(stats.get("available_broll_s") or 0.0)
        note = str(stats.get("broll_gap_note") or "").strip()
        lines.append(
            f"> 真录屏/B-roll 覆盖：实际 `{br_pct:.1f}%`（目标 `{tgt_pct:.1f}%` · 可用真素材 `{avail_s:.1f}s` · `broll_gap_s={gap_s:.2f}s`）"
        )
        if note:
            lines.append(f"> 缺口说明：{note}")
        lines.append("")
    lines.extend([
        f"| {header} |",
        f"| {sep} |",
    ])
    for r in rows:
        lines.append("| " + " | ".join(_md_escape(str(r[c])) for c in SHOT_TABLE_COLUMNS) + " |")
    lines.append("")
    return "\n".join(lines)


def write_shot_table_csv(
    csv_path: Path,
    segments: list[dict[str, Any]],
    beat_texts: dict[int, str],
    *,
    ep: Path | None = None,
) -> Path:
    """Write Excel-friendly UTF-8 BOM `plan/shot_table.csv` with the fixed 11 columns."""
    rows = build_shot_rows(segments, beat_texts, ep=ep)
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    with csv_path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(SHOT_TABLE_COLUMNS))
        writer.writeheader()
        for r in rows:
            writer.writerow(r)
    return csv_path


def write_outputs(
    ep: Path,
    edl: dict[str, Any],
    beat_texts: dict[int, str],
) -> tuple[Path, Path]:
    """Refresh stats, validate & write `plan/edl.json`, `plan/shot_table.md`, and `plan/shot_table.csv`."""
    refresh_edl_stats(edl)
    edl_path = contract.write(ep, "edl", edl)
    tbl_path = contract.ep_path(ep, "shot_table")
    tbl_path.parent.mkdir(parents=True, exist_ok=True)
    tbl_path.write_text(
        format_shot_table(edl["segments"], beat_texts, ep=ep, stats=edl.get("stats")),
        encoding="utf-8",
    )
    csv_path = tbl_path.parent / "shot_table.csv"
    write_shot_table_csv(csv_path, edl["segments"], beat_texts, ep=ep)
    return edl_path, tbl_path
