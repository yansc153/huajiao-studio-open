"""M07 MG 渲染模块入口。

接口（contracts/INTERFACE.md）：
    run(ep: Path, opts: dict) -> dict
"""
from __future__ import annotations

import json
import queue
import threading
from pathlib import Path
from typing import Any

from shared import contract
from modules.m07_mg.editorial_renderer import is_editorial_template
from modules.m07_mg.renderer import render_mg_segment
from modules.m07_mg.runtime.chromium import find_chromium_executable, thread_chromium_session
from modules.m07_mg.validator import load_catalog

DEFAULT_MG_WORKERS = 4


def _parse_mg_workers(opts: dict[str, Any]) -> int:
    raw = opts.get("mg_workers", DEFAULT_MG_WORKERS)
    try:
        n = int(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"非法的 opts.mg_workers={raw!r}，必须是正整数") from exc
    return max(1, n)


def run(ep: Path, opts: dict[str, Any] | None = None) -> dict[str, Any]:
    """按 plan/edl.json 中 kind=mg 的段并行渲染 MG，产出 mg/mg_<idx>.mp4 与 mg/manifest.json。"""
    ep = Path(ep)
    opts = opts or {}

    edl = contract.read(ep, "edl")
    catalog = load_catalog()
    work = contract.work_dir(ep, "m07")
    cache_dir = Path(opts["cache_dir"]) if opts.get("cache_dir") else (work / "cache")
    run_verifiers = str(opts.get("verify", "true")).lower() not in ("0", "false", "no")
    mg_workers = _parse_mg_workers(opts)

    all_segments = sorted(edl["segments"], key=lambda s: int(s["idx"]))
    first_idx = int(all_segments[0]["idx"]) if all_segments else 0
    last_idx = int(all_segments[-1]["idx"]) if all_segments else 0
    default_handle = int(opts.get("handle_frames", 8))
    mg_segments = [s for s in all_segments if s["kind"] == "mg"]
    mg_dir = ep / "mg"
    mg_dir.mkdir(parents=True, exist_ok=True)
    handles_dir = work / "handles"
    handles_dir.mkdir(parents=True, exist_ok=True)

    has_editorial = any(
        is_editorial_template(str((s.get("mg") or {}).get("template_id") or ""))
        for s in mg_segments
    )
    exec_path = find_chromium_executable() if has_editorial else None

    results_by_idx: dict[int, tuple[dict[str, Any], dict[str, Any], Path | None, int, int]] = {}
    results_lock = threading.Lock()
    first_error: list[BaseException] = []
    stop_event = threading.Event()

    def _run_one(seg: dict[str, Any]) -> None:
        idx = int(seg["idx"])
        out_mp4 = mg_dir / f"mg_{idx:03d}.mp4"
        h_in = 0 if idx == first_idx else default_handle
        h_out = 0 if idx == last_idx else default_handle
        ext_mp4 = handles_dir / f"mg_{idx:03d}_ext.mp4" if (h_in > 0 or h_out > 0) else None
        item, info = render_mg_segment(
            seg,
            out_mp4,
            catalog=catalog,
            cache_dir=cache_dir,
            run_fredtalk_verifiers=run_verifiers,
            ep=ep,
            handle_in_frames=h_in,
            handle_out_frames=h_out,
            ext_out_mp4=ext_mp4,
        )
        with results_lock:
            results_by_idx[idx] = (item, info, ext_mp4, h_in, h_out)

    n_workers = min(mg_workers, len(mg_segments)) if mg_segments else 0
    if n_workers <= 1:
        with thread_chromium_session(exec_path=exec_path):
            for seg in mg_segments:
                _run_one(seg)
    else:
        task_q: queue.Queue[dict[str, Any]] = queue.Queue()
        for seg in mg_segments:
            task_q.put(seg)

        def _worker() -> None:
            with thread_chromium_session(exec_path=exec_path):
                while not stop_event.is_set():
                    try:
                        seg = task_q.get_nowait()
                    except queue.Empty:
                        break
                    try:
                        _run_one(seg)
                    except BaseException as exc:  # noqa: BLE001
                        with results_lock:
                            if not first_error:
                                first_error.append(exc)
                        stop_event.set()
                        break
                    finally:
                        task_q.task_done()

        threads = [threading.Thread(target=_worker, name=f"m07-worker-{i}", daemon=True) for i in range(n_workers)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        if first_error:
            raise first_error[0]

    items: list[dict[str, Any]] = []
    details: list[dict[str, Any]] = []
    handles_index: dict[str, dict[str, Any]] = {}
    cache_hits = 0

    for seg in mg_segments:
        idx = int(seg["idx"])
        item, info, ext_mp4, h_in, h_out = results_by_idx[idx]
        items.append(item)
        details.append(info)
        if ext_mp4 is not None and ext_mp4.exists():
            handles_index[str(idx)] = {
                "path": str(ext_mp4.relative_to(ep)),
                "handle_in_frames": h_in,
                "handle_out_frames": h_out,
                "metrics": info.get("metrics") or {},
            }
        if info["cache_hit"]:
            cache_hits += 1

    (handles_dir / "handles.json").write_text(
        json.dumps(handles_index, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    manifest = {
        "schema": "mg_manifest.v8",
        "items": items,
    }
    contract.write(ep, "mg_manifest", manifest)

    report_path = work / "verify_report.json"
    report_path.write_text(
        json.dumps({"items": details}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    verify_summary = []
    for d in details:
        ch = d["checks"]
        sz = ch.get("safezone") or {}
        fl = ch.get("flicker") or {}
        verify_summary.append(
            {
                "edl_idx": d["edl_idx"],
                "template_id": d["template_id"],
                "cache_hit": d["cache_hit"],
                "duration_s": d["actual_duration_s"],
                "first_frame_mean": ch["first_frame_mean"],
                "post_cue_std": ch["post_cue_std"],
                "safezone_passed": sz.get("passed"),
                "flicker_passed": fl.get("passed"),
            }
        )

    return {
        "rendered_count": len(items),
        "cache_hits": cache_hits,
        "mg_workers": n_workers,
        "manifest": "mg/manifest.json",
        "verify_summary": verify_summary,
    }
