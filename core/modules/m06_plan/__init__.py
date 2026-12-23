"""M06 智能画面规划（导演大脑）：输入 words.json + inventory.json + 02_fact_check.md + MG 库，
分层完成 6.1 理解口播 → 6.2 MG 建索引 → 6.3 候选召回 → 6.4 全局排片 → 6.5 MG 填参 → 6.6 视觉自审 → 6.7 输出。
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from shared import contract

from .beats import correct_spoken_lexicon, segment_script_into_beats
from .candidates import build_candidates, flatten_inventory
from .critic import evaluate_segments_vision
from .mg_index import build_or_load_mg_index, load_mg_catalog
from .mg_props import fill_mg_batch
from .output import build_edl, write_outputs
from .solver import solve_global_plan


def _materialize_segments(
    beats: list[dict[str, Any]],
    chosen: dict[int, dict[str, Any]],
    candidates_by_beat: dict[int, list[dict[str, Any]]],
    mg_catalog: dict[str, dict[str, Any]],
    fact_check_text: str,
    words_list: list[dict[str, Any]],
    mg_cache: dict[tuple[int, str], dict[str, Any] | None],
    banned: set[tuple[int, str]],
    *,
    use_llm: bool,
) -> tuple[list[dict[str, Any]], bool]:
    """Build EDL segments from solver assignment; fill MG props in one batch (Step 6.5)."""
    segments: list[dict[str, Any]] = []
    needs_resolve = False

    to_fill = [
        (b, mg_catalog[chosen[int(b["beat_idx"])]["template_id"]])
        for b in beats
        if chosen[int(b["beat_idx"])]["kind"] == "mg"
        and (int(b["beat_idx"]), chosen[int(b["beat_idx"])]["template_id"]) not in mg_cache
    ]
    if to_fill:
        filled = fill_mg_batch(to_fill, fact_check_text, words_list, use_llm=use_llm)
        mg_cache.update(filled)

    for b in beats:
        bidx = int(b["beat_idx"])
        cand = chosen[bidx]
        kind = cand["kind"]

        seg: dict[str, Any] = {
            "idx": bidx,
            "start": round(float(b["start"]), 3),
            "end": round(float(b["end"]), 3),
            "sentence_ids": list(b["sentence_ids"]),
            "kind": kind,
            "beat_type": b["beat_type"],
            "intent": b["intent"],
            "reason": str(cand.get("reason", "")).strip() or f"全局规划选择 {cand['cand_id']}",
            "pip": kind != "aroll_full",
            "broll": None,
            "mg": None,
        }
        if len(seg["reason"]) < 4:
            seg["reason"] = f"匹配本拍视觉意图：{seg['reason']}"

        if kind == "broll":
            seg["broll"] = {
                "source_id": cand["source_id"],
                "seg_id": cand["seg_id"],
                "src_in": round(float(cand["src_in"]), 3),
                "src_out": round(float(cand["src_out"]), 3),
            }
        elif kind == "mg":
            tid = cand["template_id"]
            top3 = b.get("mg_top3") or []
            top_ids = [str(item.get("id")) for item in top3]
            if top_ids:
                if tid in top_ids:
                    rejected = [i for i in top_ids if i != tid]
                    seg["reason"] = f"{seg['reason']} 入选{tid}，拒绝{'、'.join(rejected) if rejected else '无'}"
                else:
                    seg["reason"] = f"{seg['reason']} 前三{'、'.join(top_ids)}未入选，实选{tid}"
            mg_obj = mg_cache.get((bidx, tid))
            if mg_obj is None:
                banned.add((bidx, cand["cand_id"]))
                needs_resolve = True
                continue
            seg["mg"] = mg_obj

        segments.append(seg)

    return segments, needs_resolve


def _opt_bool(opts: dict[str, Any], key: str, default: bool) -> bool:
    if key not in opts:
        return default
    v = opts[key]
    if isinstance(v, bool):
        return v
    return str(v).strip().lower() not in ("0", "false", "no", "off", "")


def run(ep: Path, opts: dict[str, Any] | None = None) -> dict[str, Any]:
    opts = opts or {}
    use_llm = _opt_bool(opts, "use_llm", True)
    use_vision = _opt_bool(opts, "use_vision", use_llm)
    mode = str(opts.get("mode", "editorial")).strip().lower() or "editorial"
    if mode != "classic":
        from .editorial_planner import run_editorial_plan

        return run_editorial_plan(ep, opts)
    if "mg_ratio" in opts:
        mg_ratio = float(opts["mg_ratio"])
    else:
        mg_ratio = 1.0
    if not 0.05 <= mg_ratio <= 1.0:
        raise ValueError(f"不支持的 opts.mg_ratio={mg_ratio!r}，只允许 0.05–1.0")

    words_data = contract.read(ep, "words")
    corpus_parts = []
    for key in ("script", "script_draft", "fact_check"):
        p = contract.ep_path(ep, key)
        if p.exists():
            corpus_parts.append(p.read_text(encoding="utf-8"))
    words_data, lexicon_report = correct_spoken_lexicon(words_data, "\n".join(corpus_parts))
    if lexicon_report["applied"]:
        wc_path = contract.work_dir(ep, "m06") / "words_corrected.json"
        wc_path.write_text(json.dumps(words_data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"[m06] lexicon applied={lexicon_report['applied']} skipped={lexicon_report['skipped']}", flush=True)
    inventory = contract.read(ep, "inventory")
    fc_path = contract.ep_path(ep, "fact_check")
    fact_check_text = fc_path.read_text(encoding="utf-8") if fc_path.exists() else ""

    duration_s = float(words_data["duration_s"])
    ep_id = str(words_data.get("ep_id") or ep.name)
    words_list = words_data.get("words") or []

    all_segs = flatten_inventory(inventory)
    src_path_by_id = {src["source_id"]: src["path"] for src in inventory.get("sources", [])}

    import time
    t0 = time.time()
    # Step 6.2: Build or load cached MG index
    mg_catalog = load_mg_catalog()
    mg_index = build_or_load_mg_index(ep, use_llm=use_llm)
    print(f"[m06] 6.2 mg_index done ({len(mg_index)} tpls) in {time.time() - t0:.1f}s", flush=True)

    # Step 6.1: Understand full script -> director beats
    t1 = time.time()
    beats = segment_script_into_beats(
        words_data,
        broll_count=len(all_segs),
        fact_check_text=fact_check_text,
        inventory=inventory,
    )
    beat_texts = {int(b["beat_idx"]): b["text"] for b in beats}
    print(f"[m06] 6.1 beats done ({len(beats)} beats) in {time.time() - t1:.1f}s", flush=True)

    # Step 6.3: Candidate retrieval per beat
    t2 = time.time()
    candidates_by_beat = build_candidates(
        beats,
        inventory,
        mg_index,
        fact_check_text=fact_check_text,
        use_llm=use_llm,
        top_k_broll=16,
        top_k_mg=10,
    )
    print(f"[m06] 6.3 candidates done in {time.time() - t2:.1f}s", flush=True)

    # Ensure feasibility: if top-10 B-roll is too tight for unique assignment, widen B-roll pool
    try:
        solve_global_plan(beats, candidates_by_beat, duration_s, max_mg_ratio=mg_ratio)
    except RuntimeError:
        # top-10 候选池排不下：扩大池子重新召回（保持 LLM 语义匹配，禁止静默降级为词法匹配）
        print("[m06] 6.3 top-10 候选池不可行，扩大到全量镜头重新召回", flush=True)
        candidates_by_beat = build_candidates(
            beats,
            inventory,
            mg_index,
            fact_check_text=fact_check_text,
            use_llm=use_llm,
            top_k_broll=max(20, len(all_segs)),
            top_k_mg=15,
        )

    penalties: dict[tuple[int, str], float] = {}
    banned: set[tuple[int, str]] = set()
    mg_cache: dict[tuple[int, str], dict[str, Any] | None] = {}
    score_cache: dict[tuple[int, str], tuple[float, str]] = {}

    best_segments: list[dict[str, Any]] = []
    best_rank: tuple[bool, int, float, float] | None = None
    rounds_done = 0
    prev_best_rank: tuple[bool, int, float, float] | None = None
    critic_note = ""

    # Step 6.4 -> 6.5 -> 6.6 loop (max 3 critic rounds, early-stop if Round 2 stalls)
    for round_idx in range(1, 4):
        rounds_done = round_idx

        # Inner loop: solve (6.4) + fill MG props (6.5) until all chosen MGs pass strict validation
        segments: list[dict[str, Any]] = []
        for _mg_try in range(8):
            chosen = solve_global_plan(
                beats,
                candidates_by_beat,
                duration_s,
                max_mg_ratio=mg_ratio,
                penalties=penalties,
                banned=banned,
            )
            segments, needs_resolve = _materialize_segments(
                beats,
                chosen,
                candidates_by_beat,
                mg_catalog,
                fact_check_text,
                words_list,
                mg_cache,
                banned,
                use_llm=use_llm,
            )
            if not needs_resolve:
                break
        else:
            raise RuntimeError("Step 6.5 MG 参数填充在多次重排后仍无法满足所有约束")

        # Step 6.6: Render storyboard & VLM self-critique
        _board_path, scores, _reasons = evaluate_segments_vision(
            ep,
            segments,
            beat_texts,
            src_path_by_id,
            score_cache,
            use_vision=use_vision,
        )

        sc_vals = [scores[int(s["idx"])] for s in segments if int(s["idx"]) in scores]
        vision_note = str(scores.pop("_note", "") or "")
        if vision_note or len(sc_vals) != len(segments):
            critic_note = vision_note or "视觉评分不完整，不伪造分数"
            print(f"[m06] 6.6 视觉评分不可用，保留故事板不伪造分数: {critic_note}", flush=True)
            best_segments = segments
            best_rank = (False, 0, 0.0, 0.0)
            break
        min_sc = min(sc_vals) if sc_vals else 0.0
        mean_sc = (sum(sc_vals) / len(sc_vals)) if sc_vals else 0.0

        # 低于 7 分的拍重排。全片都到 7 分就停。
        below_7 = sum(1 for v in sc_vals if v < 7.0)
        rank = (min_sc >= 7.0, -below_7, round(mean_sc, 4), round(min_sc, 4))
        if best_rank is None or rank > best_rank:
            best_segments = segments
            best_rank = rank

        if min_sc >= 7.0:
            break

        # Early-stop if Round 2 made zero progress vs Round 1 (pool exhausted for missing shots)
        if round_idx >= 2 and prev_best_rank is not None and best_rank == prev_best_rank:
            break
        prev_best_rank = best_rank

        # Down-weight low-scoring candidates for next round
        low_segs = [s for s in segments if scores[int(s["idx"])] < 7.0]
        for s in low_segs:
            bidx = int(s["idx"])
            ckey = (
                f"broll:{s['broll']['seg_id']}"
                if s["kind"] == "broll" and s.get("broll")
                else (f"mg:{s['mg']['template_id']}" if s["kind"] == "mg" and s.get("mg") else "aroll_full")
            )
            penalties[(bidx, ckey)] = penalties.get((bidx, ckey), 0.0) + 4.5
            banned.add((bidx, ckey))

    # Step 6.7: Assemble and write edl.json + shot_table.md
    edl = build_edl(
        ep_id=ep_id,
        duration_s=duration_s,
        segments=best_segments,
        rounds=rounds_done,
        critic_model=(f"unscored: {critic_note}" if critic_note else ("shared.llm:vision" if use_vision else "offline")),
    )
    edl_path, tbl_path = write_outputs(ep, edl, beat_texts)
    return {
        "edl": str(edl_path),
        "shot_table": str(tbl_path),
        "segments": len(edl["segments"]),
        "stats": edl["stats"],
        "critic": edl["critic"],
        "lexicon": lexicon_report,
    }
