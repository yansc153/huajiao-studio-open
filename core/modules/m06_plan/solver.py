"""Step 6.4: Global shot-list optimization via MILP (scipy.optimize.milp) with fallback.

Solves across all beats simultaneously to maximize total semantic match score
subject to hard constraints:
  - Exactly 1 candidate selected per beat
  - Each B-roll `seg_id` used at most once globally (zero reuse)
  - Each B-roll `source_id` used at most once in the whole film
  - Total MG duration <= max_mg_ratio * duration_s (default 0.195 < 0.20)
  - At least min_mg_templates distinct MG templates (default 5)
  - At least min_num_mg_cov of numeric sentences covered by MG (default 0.42 >= 0.40)
  - Full-screen A-roll count in [min_aroll, max_aroll] (default [1, 2])
  - Full-screen A-roll duration ratio in FULLSCREEN_AROLL_RATIO_RANGE (same constant as M09)
  - Supports critic-driven candidate penalties and bans for re-planning rounds
"""
from __future__ import annotations

import math
from typing import Any

import numpy as np
from scipy.optimize import Bounds, LinearConstraint, milp

from shared.qc_thresholds import FULLSCREEN_AROLL_RATIO_RANGE

_LAST_MILP_STATUS = "n/a"


def _index_milp_variables(
    beats: list[dict[str, Any]],
    candidates_by_beat: dict[int, list[dict[str, Any]]],
) -> dict[str, Any] | None:
    n_beats = len(beats)
    var_map: list[tuple[int, int, dict[str, Any]]] = []
    beat_vars: dict[int, list[int]] = {i: [] for i in range(n_beats)}
    seg_vars: dict[str, list[int]] = {}
    src_vars: dict[str, list[int]] = {}
    mg_tpl_vars: dict[str, list[int]] = {}
    mg_tpl_beat: dict[str, dict[int, list[int]]] = {}
    mg_all_vars: list[tuple[int, float, int]] = []
    aroll_vars: list[int] = []
    aroll_dur_vars: list[tuple[int, float]] = []

    for i, b in enumerate(beats):
        cands = candidates_by_beat.get(b["beat_idx"], [])
        if not cands:
            return None
        for j, c in enumerate(cands):
            v = len(var_map)
            var_map.append((i, j, c))
            beat_vars[i].append(v)
            kind = c["kind"]
            if kind == "broll":
                seg_vars.setdefault(c["seg_id"], []).append(v)
                src_vars.setdefault(c["source_id"], []).append(v)
            elif kind == "mg":
                mg_tpl_vars.setdefault(c["template_id"], []).append(v)
                mg_tpl_beat.setdefault(c["template_id"], {}).setdefault(i, []).append(v)
                mg_all_vars.append((v, float(b["duration_s"]), int(b.get("num_sentence_count", 0))))
            elif kind == "aroll_full":
                aroll_vars.append(v)
                aroll_dur_vars.append((v, float(b["duration_s"])))

    return {
        "var_map": var_map,
        "beat_vars": beat_vars,
        "seg_vars": seg_vars,
        "src_vars": src_vars,
        "mg_tpl_vars": mg_tpl_vars,
        "mg_tpl_beat": mg_tpl_beat,
        "mg_all_vars": mg_all_vars,
        "aroll_vars": aroll_vars,
        "aroll_dur_vars": aroll_dur_vars,
    }


def _build_milp_objective_and_bounds(
    var_map: list[tuple[int, int, dict[str, Any]]],
    beats: list[dict[str, Any]],
    candidates_by_beat: dict[int, list[dict[str, Any]]],
    tpl_to_u: dict[str, int],
    n_vars: int,
    penalties: dict[tuple[int, str], float],
    banned: set[tuple[int, str]],
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    c_obj = np.zeros(n_vars, dtype=float)
    ub = np.ones(n_vars, dtype=float)
    lb = np.zeros(n_vars, dtype=float)
    for v, (i, _j, cand) in enumerate(var_map):
        bidx = beats[i]["beat_idx"]
        eff_score = float(cand["score"]) - float(penalties.get((bidx, cand["cand_id"]), 0.0))
        subj = str(cand.get("subject") or "")
        allow = set(beats[i].get("allow_subjects") or [])
        if cand.get("kind") == "broll" and subj and subj != "general" and subj in allow:
            eff_score += 4.0
        c_obj[v] = -eff_score
        if (bidx, cand["cand_id"]) in banned:
            if any((bidx, oc["cand_id"]) not in banned for oc in candidates_by_beat[bidx]):
                ub[v] = 0.0
    for u_idx in tpl_to_u.values():
        c_obj[u_idx] = -0.25
    return c_obj, lb, ub


def _solve_milp_once(
    beats: list[dict[str, Any]],
    candidates_by_beat: dict[int, list[dict[str, Any]]],
    duration_s: float,
    *,
    max_mg_ratio: float,
    min_mg_templates: int,
    min_num_mg_cov: float,
    min_aroll: int,
    max_aroll: int,
    penalties: dict[tuple[int, str], float],
    banned: set[tuple[int, str]],
) -> dict[int, dict[str, Any]] | None:
    n_beats = len(beats)
    if n_beats == 0:
        return {}

    indexed = _index_milp_variables(beats, candidates_by_beat)
    if indexed is None:
        return None
    var_map = indexed["var_map"]
    beat_vars = indexed["beat_vars"]
    seg_vars = indexed["seg_vars"]
    src_vars = indexed["src_vars"]
    mg_tpl_vars = indexed["mg_tpl_vars"]
    mg_tpl_beat = indexed["mg_tpl_beat"]
    mg_all_vars = indexed["mg_all_vars"]
    aroll_vars = indexed["aroll_vars"]
    aroll_dur_vars = indexed["aroll_dur_vars"]

    n_x = len(var_map)
    tpl_ids = sorted(mg_tpl_vars.keys())
    n_u = len(tpl_ids)
    tpl_to_u = {tid: n_x + idx for idx, tid in enumerate(tpl_ids)}
    n_vars = n_x + n_u

    c_obj, lb, ub = _build_milp_objective_and_bounds(
        var_map, beats, candidates_by_beat, tpl_to_u, n_vars, penalties, banned
    )

    rows: list[np.ndarray] = []
    con_lb: list[float] = []
    con_ub: list[float] = []

    def add_con(indices: list[int], coeffs: list[float], low: float, high: float) -> None:
        row = np.zeros(n_vars, dtype=float)
        for idx, val in zip(indices, coeffs):
            row[idx] += val
        rows.append(row)
        con_lb.append(low)
        con_ub.append(high)

    # 1. Exactly one candidate per beat
    for i in range(n_beats):
        add_con(beat_vars[i], [1.0] * len(beat_vars[i]), 1.0, 1.0)

    # 2. Each B-roll seg_id used at most once
    for seg_id, vlist in seg_vars.items():
        if len(vlist) > 1:
            add_con(vlist, [1.0] * len(vlist), 0.0, 1.0)

    # 3. Same source_id at most once in the whole film
    for _src, vlist in src_vars.items():
        if len(vlist) > 1:
            add_con(vlist, [1.0] * len(vlist), 0.0, 1.0)

    # 4. Total MG duration <= max_mg_ratio * duration_s
    if mg_all_vars:
        add_con(
            [v for v, _d, _nc in mg_all_vars],
            [d for _v, d, _nc in mg_all_vars],
            0.0,
            max_mg_ratio * duration_s,
        )

    # 5. Distinct MG templates: u_t <= sum_{tid=t} x_v, and sum u_t >= eff_min_tpl
    for tid, vlist in mg_tpl_vars.items():
        u_idx = tpl_to_u[tid]
        # u_t - sum(x_v) <= 0
        add_con([u_idx] + vlist, [1.0] + [-1.0] * len(vlist), -np.inf, 0.0)
        # 同一模板全片最多 1 次（禁止 T04f / T05g 等同片复用）
        if len(vlist) > 1:
            add_con(vlist, [1.0] * len(vlist), 0.0, 1.0)

    # 相邻拍不用同一模板
    for _tid, by_beat in mg_tpl_beat.items():
        for i in range(n_beats - 1):
            left = by_beat.get(i, [])
            right = by_beat.get(i + 1, [])
            if left and right:
                add_con(left + right, [1.0] * (len(left) + len(right)), 0.0, 1.0)

    eff_min_tpl = min(min_mg_templates, n_u)
    if eff_min_tpl > 0:
        add_con(list(tpl_to_u.values()), [1.0] * n_u, float(eff_min_tpl), float(n_u))

    # 6. Numeric sentence MG coverage >= ceil(min_num_mg_cov * total_num_sents)
    def _has_product_broll(b: dict[str, Any]) -> bool:
        allow = set(b.get("allow_subjects") or [])
        return any(
            c.get("kind") == "broll"
            and c.get("subject")
            and c.get("subject") != "general"
            and c.get("subject") in allow
            for c in candidates_by_beat.get(b["beat_idx"], [])
        )

    # 已经有合格产品界面的拍，不再被「数字句必须上 MG」拽走。
    total_num_sents = sum(
        int(b.get("num_sentence_count", 0)) for b in beats if not _has_product_broll(b)
    )
    if total_num_sents > 0 and mg_all_vars:
        num_mg_vars = [(v, nc) for v, _d, nc in mg_all_vars if nc > 0]
        max_possible_cov = sum(
            int(b.get("num_sentence_count", 0))
            for i, b in enumerate(beats)
            if any(c["kind"] == "mg" for c in candidates_by_beat[b["beat_idx"]])
        )
        req_num = min(max_possible_cov, int(math.ceil(min_num_mg_cov * total_num_sents)))
        if req_num > 0 and num_mg_vars:
            add_con(
                [v for v, _nc in num_mg_vars],
                [float(nc) for _v, nc in num_mg_vars],
                float(req_num),
                float(total_num_sents),
            )

    # 7. A-roll full count in [min_aroll, max_aroll]
    if aroll_vars:
        add_con(aroll_vars, [1.0] * len(aroll_vars), float(min_aroll), float(max_aroll))

    # 7b. 真人全屏时长占比与 M09 check_aroll_fullscreen 同一阈值（单一权威，两端不漂移）
    if aroll_dur_vars:
        lo_ratio, hi_ratio = FULLSCREEN_AROLL_RATIO_RANGE
        add_con(
            [v for v, _d in aroll_dur_vars],
            [d for _v, d in aroll_dur_vars],
            lo_ratio * duration_s,
            hi_ratio * duration_s,
        )

    A = np.vstack(rows)
    constraints = LinearConstraint(A, lb=np.array(con_lb), ub=np.array(con_ub))
    integrality = np.ones(n_vars, dtype=int)
    bounds = Bounds(lb=lb, ub=ub)

    res = milp(
        c=c_obj,
        integrality=integrality,
        bounds=bounds,
        constraints=constraints,
        options={"time_limit": 4.0, "mip_rel_gap": 0.02},
    )
    if res.x is None:
        global _LAST_MILP_STATUS
        _LAST_MILP_STATUS = f"status={res.status} {res.message}"
        return None

    chosen: dict[int, dict[str, Any]] = {}
    for v in range(n_x):
        if res.x[v] > 0.5:
            i, _j, cand = var_map[v]
            chosen[beats[i]["beat_idx"]] = cand

    if len(chosen) != n_beats:
        return None
    return chosen


def solve_global_plan(
    beats: list[dict[str, Any]],
    candidates_by_beat: dict[int, list[dict[str, Any]]],
    duration_s: float,
    *,
    max_mg_ratio: float = 1.0,
    min_mg_templates: int = 5,
    min_num_mg_cov: float = 0.42,
    min_aroll: int = 1,
    max_aroll: int = 2,
    penalties: dict[tuple[int, str], float] | None = None,
    banned: set[tuple[int, str]] | None = None,
) -> dict[int, dict[str, Any]]:
    """Step 6.4: Solve global shot assignment with progressive relaxation if tight."""
    pen = penalties or {}
    ban = banned or set()

    # 第三轮不清空禁用集合：critic 明令禁用的候选不允许偷偷回场
    relaxed_ratio = max_mg_ratio if max_mg_ratio >= 0.2 else max(0.199, max_mg_ratio + 0.004)
    attempts = [
        (max_mg_ratio, min_num_mg_cov, ban),
        (relaxed_ratio, 0.40, ban),
    ]
    for mg_r, num_cov, cur_ban in attempts:
        sol = _solve_milp_once(
            beats,
            candidates_by_beat,
            duration_s,
            max_mg_ratio=mg_r,
            min_mg_templates=min_mg_templates,
            min_num_mg_cov=num_cov,
            min_aroll=min_aroll,
            max_aroll=max_aroll,
            penalties=pen,
            banned=cur_ban,
        )
        if sol is not None:
            return sol
        print(f"[m06] 6.4 attempt mg_ratio<={mg_r} num_cov>={num_cov} failed: {_LAST_MILP_STATUS}", flush=True)

    raise RuntimeError(
        f"Step 6.4 全局排片 MILP 无可行解（{_LAST_MILP_STATUS}）：请检查 B-roll 数量或 MG 候选是否覆盖足够拍数"
    )
