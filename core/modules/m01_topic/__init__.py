"""M01 选题模块入口。

接口规范见 contracts/INTERFACE.md：
    def run(ep: Path, opts: dict) -> dict
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from shared import contract

from .render import pick_candidate_to_topic, write_candidates_artifacts
from .scoring import score_and_enrich_candidates
from .sourcing import fetch_online_sources, filter_and_dedup, load_from_source_file


def run(ep: Path, opts: dict[str, Any]) -> dict[str, Any]:
    """M01 选题入口：不带 pick 时输出 3 张候选卡；带 pick=N 时从 candidates.json 生成 topic.json。"""
    ep = Path(ep).resolve()
    opts = opts or {}

    pick_raw = opts.get("pick")
    if pick_raw is not None and str(pick_raw).strip() != "":
        pick_num = int(str(pick_raw).strip())
        ep_id_opt = str(opts["ep_id"]).strip() if opts.get("ep_id") is not None else None
        return pick_candidate_to_topic(ep, pick=pick_num, ep_id=ep_id_opt)

    # Step 1.1: 拉取候选
    warnings: list[str] = []
    source_file = opts.get("source_file")
    wdir = contract.work_dir(ep, "m01")
    if source_file is not None and str(source_file).strip() != "":
        raw_items = load_from_source_file(str(source_file).strip())
        is_source_file = True
    else:
        bm_file = Path(str(opts["bookmarks_file"])) if opts.get("bookmarks_file") else None
        raw_items = fetch_online_sources(work_dir=wdir, bookmarks_file=bm_file, warnings=warnings)
        is_source_file = False

    # Step 1.2: 去重 + 红线过滤 + media_richness_gate
    filtered = filter_and_dedup(
        raw_items,
        apply_recent_14d_dedup=not is_source_file,
        min_required=3,
    )

    # Step 1.3: 5 维打分 + LLM 提炼核心主线与赛道建议
    top3 = score_and_enrich_candidates(filtered["accepted"], top_n=3)

    # Step 1.4: 输出 topic_candidates.md 与 work/m01/candidates.json（不生成 topic.json）
    out_paths = write_candidates_artifacts(
        ep,
        top3,
        meta={
            "source_mode": "source_file" if is_source_file else "online",
            "raw_count": len(raw_items),
            "accepted_count": len(filtered["accepted"]),
            "dropped_count": len(filtered["dropped"]),
            "degraded_media_gate_used": filtered["degraded_used"],
            "warnings": warnings,
        },
    )

    next_cmd = f"python3 run.py --ep {ep} --step M01 --opt pick=1"
    result: dict[str, Any] = {
        "mode": "candidates",
        "raw_count": len(raw_items),
        "accepted_count": len(filtered["accepted"]),
        "dropped_count": len(filtered["dropped"]),
        "candidates_count": len(top3),
        "degraded_media_gate_used": filtered["degraded_used"],
        "candidates_md": str(out_paths["candidates_md"]),
        "candidates_json": str(out_paths["candidates_json"]),
    }
    if not contract.ep_path(ep, "topic").exists():
        result["status"] = "pending_human_pick"
        result["next_cmd"] = next_cmd
        if str(opts.get("halt_if_unpicked", "")).strip().lower() in ("1", "true", "yes"):
            raise contract.HumanCheckpointPending(
                f"已输出候选卡至 {out_paths['candidates_md']}，请人工选定后执行：{next_cmd}"
            )
    return result
