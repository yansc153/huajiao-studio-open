"""M10 封面模块入口（原子步 10.1–10.16）。

接口见 contracts/INTERFACE.md：
    def run(ep: Path, opts: dict) -> dict
"""
from __future__ import annotations

import json
import hashlib
import shutil
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from shared import contract

from modules.m10_cover.border import apply_white_border_in_place
from modules.m10_cover.copywriter import (
    analyze_and_generate_copy,
    build_draw_prompt,
    build_horizontal_prompt,
)
from modules.m10_cover.gen import (
    apply_fallback_local_text,
    check_consistency_vision,
    check_face_vision,
    check_ocr_vision,
    generate_image_with_fallback,
)
from modules.m10_cover.judge import score_cover_180px
from modules.m10_cover.lint import lint_cover_meta


def _sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    h.update(p.read_bytes())
    return h.hexdigest()


def _load_pass_marker(p: Path, prompt_sha: str) -> dict[str, Any] | None:
    """同提示词生成且逐字校验通过过的产物直接复用，避免重抽浪费与跨次不一致。"""
    mp = p.with_name(p.name + ".passed.json")
    if not mp.exists() or not p.exists():
        return None
    try:
        m = json.loads(mp.read_text(encoding="utf-8"))
    except Exception:
        return None
    if m.get("prompt_sha") != prompt_sha or _sha256_file(p) != m.get("sha"):
        return None
    return m


def _write_pass_marker(p: Path, prompt: str, extra: dict[str, Any]) -> None:
    mp = p.with_name(p.name + ".passed.json")
    payload = {
        "prompt_sha": hashlib.sha256(prompt.encode("utf-8")).hexdigest(),
        "sha": _sha256_file(p),
        **extra,
    }
    mp.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
from modules.m10_cover.vault import (
    load_history_forms,
    pick_orthogonal_cover_specs,
    pick_typographies_for_draws,
    seed_from_text,
    select_refs_for_card,
)


def _read_script_and_topic(ep: Path) -> tuple[str, dict[str, Any] | None]:
    script_p = contract.ep_path(ep, "script")
    if not script_p.exists():
        raise contract.ContractError(f"缺少上游定稿文件: {script_p}")
    script_text = script_p.read_text(encoding="utf-8")

    topic: dict[str, Any] | None = None
    topic_p = contract.ep_path(ep, "topic")
    if topic_p.exists():
        topic = contract.read(ep, "topic")
    return script_text, topic


def _load_hard_history_forms(history_file: str | Path | None) -> set[str]:
    if not history_file:
        return set()
    hp = Path(history_file)
    if not hp.is_file():
        return set()
    try:
        data = json.loads(hp.read_text(encoding="utf-8"))
        return {str(x).strip() for x in (data.get("recent_forms") or []) if str(x).strip()}
    except Exception:
        return set()


def _run_single_draw_3x4(
    idx: int,
    d: dict[str, Any],
    *,
    ep: Path,
    cover_dir: Path,
    headline: str,
    reuse_existing: bool,
) -> Path:
    """10.9–10.11 单张 3:4 候选抽卡 + 查脸 + OCR + 180px 评分（最多 3 次重抽）。"""
    cand_path = cover_dir / f"cand_{idx:02d}_{d['form_id'].lstrip('#')}.png"
    refs_p = [Path(r) for r in d["refs"]]
    real_anchor = refs_p[0]
    prompt_sha = hashlib.sha256(d["prompt"].encode("utf-8")).hexdigest()
    marker = _load_pass_marker(cand_path, prompt_sha)
    if marker:
        d["engine"] = str(marker.get("engine") or "cache")
        d["attempts"] = 0
        d["face_check"] = marker.get("face_check")
        d["ocr_text"] = marker.get("ocr_text")
        d["ocr_match"] = True
        d["path"] = str(cand_path.relative_to(ep))
        d["score_180px"] = score_cover_180px(cand_path)["score_180px"]
        return cand_path
    if reuse_existing and cand_path.exists():
        last_face = check_face_vision(cand_path, real_anchor)
        last_ocr = check_ocr_vision(cand_path, headline)
        d["engine"] = "gemini-web-media"
        d["attempts"] = 1
        d["face_check"] = last_face
        d["ocr_text"] = last_ocr["ocr_text"] if last_ocr else None
        d["ocr_match"] = bool(last_ocr["ocr_match"]) if last_ocr else False
        d["path"] = str(cand_path.relative_to(ep))
        d["score_180px"] = score_cover_180px(cand_path)["score_180px"]
        if d["face_check"] and d["face_check"].get("passed") and d["ocr_match"]:
            _write_pass_marker(cand_path, d["prompt"], {
                "engine": "gemini-web-media",
                "face_check": last_face,
                "ocr_text": d["ocr_text"],
            })
        return cand_path

    last_engine = "gflow"
    last_face: dict[str, Any] | None = None
    last_ocr: dict[str, Any] | None = None
    attempts = 0
    last_err: str | None = None
    for attempt in range(1, 4):
        attempts = attempt
        try:
            gen_res = generate_image_with_fallback(d["prompt"], refs_p, cand_path, aspect="3:4")
        except Exception as exc:  # noqa: BLE001
            last_err = str(exc)
            if cand_path.exists():
                last_engine = "cached_prev"
                last_face = check_face_vision(cand_path, real_anchor)
                last_ocr = check_ocr_vision(cand_path, headline)
                break
            continue
        last_engine = str(gen_res["engine"])
        last_face = check_face_vision(cand_path, real_anchor)
        last_ocr = check_ocr_vision(cand_path, headline)
        if last_face["passed"] and last_ocr["ocr_match"]:
            break

    if not cand_path.exists() or last_face is None:
        d["engine"] = "failed"
        d["attempts"] = attempts
        d["face_check"] = {"passed": False, "reason": last_err or "generation_failed"}
        d["ocr_match"] = False
        d["score_180px"] = 0.0
        return cand_path

    d["engine"] = last_engine
    d["attempts"] = attempts
    d["face_check"] = last_face
    d["ocr_text"] = last_ocr["ocr_text"] if last_ocr else None
    d["ocr_match"] = bool(last_ocr["ocr_match"]) if last_ocr else False
    d["path"] = str(cand_path.relative_to(ep))
    d["score_180px"] = score_cover_180px(cand_path)["score_180px"]
    if d["face_check"] and d["face_check"].get("passed") and d["ocr_match"]:
        _write_pass_marker(cand_path, d["prompt"], {
            "engine": last_engine,
            "face_check": last_face,
            "ocr_text": d["ocr_text"],
        })
    return cand_path


def _run_horizontal_draw(
    aspect_label: str,
    prompt_h: str,
    path_h: Path,
    *,
    horiz_refs: list[Path],
    real_anchor: Path,
    headline: str,
) -> tuple[str, dict[str, Any]]:
    """10.12 单张横版（4:3 / 16:9）衍生生图 + 查脸 + OCR（最多 3 次）。"""
    marker = _load_pass_marker(path_h, hashlib.sha256(prompt_h.encode("utf-8")).hexdigest())
    if marker:
        return aspect_label, {
            "face_passed": True,
            "ocr_text": marker.get("ocr_text"),
            "ocr_match": True,
        }
    h_face: dict[str, Any] | None = None
    h_ocr: dict[str, Any] | None = None
    for _attempt in range(1, 4):
        generate_image_with_fallback(prompt_h, horiz_refs, path_h, aspect=aspect_label)
        h_face = check_face_vision(path_h, real_anchor)
        h_ocr = check_ocr_vision(path_h, headline)
        if h_face["passed"] and h_ocr["ocr_match"]:
            break
    if not (h_face and h_face["passed"] and h_ocr and h_ocr["ocr_match"]):
        raise RuntimeError(
            f"10.12 横版封面 {aspect_label} 连续 3 次未同时通过查脸与逐字 OCR"
            f"（face={h_face}，ocr={h_ocr.get('ocr_text') if h_ocr else None}），拒绝交付"
        )
    _write_pass_marker(path_h, prompt_h, {"face": h_face, "ocr_text": h_ocr["ocr_text"]})
    return aspect_label, {
        "face_passed": h_face["passed"],
        "ocr_text": h_ocr["ocr_text"],
        "ocr_match": True,
    }


def run(ep: Path, opts: dict) -> dict:
    """运行 M10 封面模块。

    opts:
      - mode: "dry_run"（默认，只跑 10.1–10.8）或 "live"（跑全部 16 步）
      - history_file: 可选 JSON 路径，格式 {"recent_forms": ["#02", ...]}
    """
    ep = Path(ep).resolve()
    mode = str(opts.get("mode") or "dry_run").strip().lower()
    if mode not in ("dry_run", "live"):
        raise ValueError(f"不支持的 opts.mode={mode!r}，只允许 dry_run 或 live")

    history_file = opts.get("history_file")

    # 10.1–10.3 读定稿，锁定主体与防剧透黑名单，出 10 个大字候选、笔记标题、引题与标签
    script_text, topic = _read_script_and_topic(ep)
    copy_cache_path = contract.work_dir(ep, "m10") / "copy_data.json"
    if mode == "live" and copy_cache_path.is_file() and str(opts.get("reuse_copy", "true")).lower() not in ("0", "false", "no"):
        copy_data = json.loads(copy_cache_path.read_text(encoding="utf-8"))
    else:
        copy_data = analyze_and_generate_copy(script_text, topic=topic)
        if mode == "live":
            copy_cache_path.write_text(json.dumps(copy_data, ensure_ascii=False, indent=2), encoding="utf-8")

    # 10.4–10.6 合并历史形态、三槽位抽形态与触发点、选字体造型与参考照
    history_forms = load_history_forms(ep, history_file=history_file)
    hard_history = _load_hard_history_forms(history_file)
    seed = seed_from_text(script_text[:500] + copy_data["headline"])
    specs = pick_orthogonal_cover_specs(
        seed_idx=seed,
        exclude_forms=set(history_forms),
        hard_exclude_forms=hard_history,
    )
    typographies = pick_typographies_for_draws(specs)

    draws: list[dict[str, Any]] = []
    for idx, (sp, typo) in enumerate(zip(specs, typographies)):
        refs = select_refs_for_card(sp, card_idx=idx)
        prompt = build_draw_prompt(copy_data=copy_data, spec=sp, typography=typo)
        draws.append({
            "slot": sp["lane"],
            "form_id": sp["form"],
            "trigger": sp["trigger"],
            "typography": typo,
            "prompt": prompt,
            "refs": refs,
            "engine": "none_dry_run",
            "attempts": 0,
            "ocr_text": None,
            "ocr_match": None,
            "face_check": None,
            "score_180px": None,
            "path": None,
        })

    meta: dict[str, Any] = {
        "schema": "cover_meta.v8",
        "mode": mode,
        "headline": copy_data["headline"],
        "headline_candidates": copy_data["headline_candidates"],
        "note_title": copy_data["note_title"],
        "kicker": copy_data.get("kicker"),
        "labels": copy_data.get("labels") or [],
        "brand_on_cover": copy_data.get("brand_on_cover"),
        "draws": draws,
        "selected": {
            "draw_idx": None,
            "path_3x4": None,
            "path_4x3": None,
            "path_16x9": None,
        },
        "white_border_px": {},
        "fallback_local_text": False,
        "history_forms": history_forms,
    }

    # 10.8 Lint + 红线扫描
    lint_errors = lint_cover_meta(
        meta,
        anti_spoiler_blacklist=copy_data.get("anti_spoiler_blacklist"),
        history_forms=hard_history or set(history_forms),
    )
    if lint_errors:
        raise ValueError("10.8 封面 Lint 未通过: " + "; ".join(f"[{e['code']}] {e['message']}" for e in lint_errors))

    if mode == "dry_run":
        out_meta = contract.write(ep, "cover_meta", meta)
        return {
            "mode": "dry_run",
            "headline": meta["headline"],
            "note_title": meta["note_title"],
            "forms": [d["form_id"] for d in draws],
            "cover_meta": str(out_meta),
        }

    # ===== LIVE 模式：10.9–10.16 =====
    cover_dir = contract.ep_path(ep, "cover_3x4").parent
    cover_dir.mkdir(parents=True, exist_ok=True)
    work = contract.work_dir(ep, "m10")
    cand_paths: list[Path] = []

    # 10.9 并发生成 3 张 3:4 封面 + 10.10 查脸 + 10.15 OCR（不通过重抽，最多 3 次）
    reuse_existing = str(opts.get("reuse_existing_cands", "false")).lower() in ("1", "true", "yes")
    with ThreadPoolExecutor(max_workers=min(2, len(draws))) as ex:
        cand_paths = list(
            ex.map(
                lambda pair: _run_single_draw_3x4(
                    pair[0],
                    pair[1],
                    ep=ep,
                    cover_dir=cover_dir,
                    headline=meta["headline"],
                    reuse_existing=reuse_existing,
                ),
                enumerate(draws),
            )
        )
    if not any(cp.exists() for cp in cand_paths):
        raise RuntimeError("10.9 全部 3 张 3:4 候选封面生成失败，拒绝交付")

    # 10.11 选第 1 名（优先 OCR 与查脸都通过者，再按 180px 分数降序）；落选移入 cover/_rejected/
    def _rank_key(i: int) -> tuple[int, int, float]:
        d = draws[i]
        return (
            1 if d["ocr_match"] else 0,
            1 if (d["face_check"] or {}).get("passed") else 0,
            float(d["score_180px"] or 0.0),
        )

    winner_idx = max(range(len(draws)), key=_rank_key)
    winner_draw = draws[winner_idx]
    winner_src = cand_paths[winner_idx]

    # 10.15 若冠军 3 次重抽仍未通过 OCR，才启用本地补字兜底并标记 fallback_local_text=True
    if not winner_draw["ocr_match"]:
        apply_fallback_local_text(winner_src, meta["headline"])
        meta["fallback_local_text"] = True
        re_ocr = check_ocr_vision(winner_src, meta["headline"])
        winner_draw["ocr_text"] = re_ocr["ocr_text"]
        winner_draw["ocr_match"] = re_ocr["ocr_match"]
        if not winner_draw["ocr_match"]:
            raise RuntimeError(f"10.15 本地补字后 OCR 仍不匹配（读到: {winner_draw['ocr_text']}），拒绝交付")

    if not (winner_draw["face_check"] or {}).get("passed"):
        raise RuntimeError(
            f"10.10 冠军封面查脸未通过: {winner_draw['face_check']}，拒绝交付"
        )

    path_3x4 = contract.ep_path(ep, "cover_3x4")
    path_4x3 = contract.ep_path(ep, "cover_4x3")
    path_16x9 = contract.ep_path(ep, "cover_16x9")

    shutil.copy2(winner_src, path_3x4)
    winner_draw["path"] = str(path_3x4.relative_to(ep))

    rej_dir = cover_dir / "_rejected"
    rej_dir.mkdir(parents=True, exist_ok=True)
    for idx, cp in enumerate(cand_paths):
        if idx != winner_idx and cp.exists():
            dst = rej_dir / cp.name
            shutil.move(str(cp), str(dst))
            draws[idx]["path"] = str(dst.relative_to(ep))
        elif idx == winner_idx and cp.exists() and cp.resolve() != path_3x4.resolve():
            cp.unlink()

    # 10.12 横版：拿第 1 名当第 1 张参考图，再加真人照，原生生成 4:3 和 16:9
    rp_dir = Path(contract.paths()["real_photos"]).resolve()
    real_refs = [Path(r) for r in winner_draw["refs"] if Path(r).resolve().parent == rp_dir]
    horiz_refs = [path_3x4] + real_refs[:2]

    prompt_4x3 = build_horizontal_prompt(copy_data=copy_data, typography=winner_draw["typography"], aspect="4:3")
    prompt_16x9 = build_horizontal_prompt(copy_data=copy_data, typography=winner_draw["typography"], aspect="16:9")

    horiz_tasks = (
        ("4:3", prompt_4x3, path_4x3),
        ("16:9", prompt_16x9, path_16x9),
    )
    horizontal_checks: dict[str, dict[str, Any]] = {}
    with ThreadPoolExecutor(max_workers=2) as ex:
        for aspect_label, h_info in ex.map(
            lambda t: _run_horizontal_draw(
                t[0], t[1], t[2], horiz_refs=horiz_refs, real_anchor=real_refs[0], headline=meta["headline"]
            ),
            horiz_tasks,
        ):
            horizontal_checks[aspect_label] = h_info

    # 10.13 三比例一致性检查（未通过直接拒绝交付）
    consistency = check_consistency_vision(path_3x4, path_4x3, path_16x9, meta["headline"])
    (work / "consistency.json").write_text(json.dumps(consistency, ensure_ascii=False, indent=2), encoding="utf-8")
    if not consistency.get("consistent"):
        raise RuntimeError(f"10.13 三比例一致性校验未通过: {consistency.get('reason')}，拒绝交付")

    # 10.14 本地抠图描 6–8px #FFFFFF 白边并实测（强制校验 cutout_ok == True）
    wb_results: dict[str, float] = {}
    for label, p_img in (("3x4", path_3x4), ("4x3", path_4x3), ("16x9", path_16x9)):
        res_wb = apply_white_border_in_place(p_img, border_px=7)
        if res_wb.get("cutout_ok") is not True:
            raise RuntimeError(
                f"10.14 {label} 抠图白边硬闸未通过（cutout_ok={res_wb.get('cutout_ok')}）: "
                f"{res_wb.get('error', 'Vision cutout failed')}，拒绝交付"
            )
        wb_results[label] = float(res_wb["p75_px"])

    meta["selected"] = {
        "draw_idx": winner_idx,
        "path_3x4": str(path_3x4.relative_to(ep)),
        "path_4x3": str(path_4x3.relative_to(ep)),
        "path_16x9": str(path_16x9.relative_to(ep)),
    }
    bad_borders = {k: v for k, v in wb_results.items() if v < 6.0}
    if bad_borders:
        raise RuntimeError(f"10.14 白边实测不足 6px: {bad_borders}，拒绝交付")
    meta["white_border_px"] = wb_results
    meta["horizontal_checks"] = horizontal_checks

    # 10.16 写 cover_meta.json
    out_meta = contract.write(ep, "cover_meta", meta)
    return {
        "mode": "live",
        "headline": meta["headline"],
        "winner_idx": winner_idx,
        "winner_form": winner_draw["form_id"],
        "score_180px": winner_draw["score_180px"],
        "white_border_px": wb_results,
        "consistency": consistency,
        "cover_meta": str(out_meta),
    }
