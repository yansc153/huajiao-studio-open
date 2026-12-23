"""M09 质检：独立成片物理质检、EDL 画面对齐、联系表与 qc.json 输出。

注意：质检只负责如实报告，判 FAIL 时也正常返回（退出码 0），把结果写在 status 里。
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from shared.contract import ep_path, read, write
from shared.media import probe

from .alignment import run_edl_alignment
from .checks import run_all_checks
from .constants import EDL_ALIGNMENT_MIN_RATIO
from .contact_sheet import generate_contact_sheet


def _opt_bool(opts: dict[str, Any], key: str, default: bool = False) -> bool:
    if key not in opts:
        return default
    v = opts[key]
    if isinstance(v, bool):
        return v
    return str(v).strip().lower() not in ("0", "false", "no", "off", "")


def run(ep: Path, opts: dict[str, Any]) -> dict[str, Any]:
    """M09 入口：读取成片与 EDL，产出 qc/qc.json 与 qc/contact_sheet.jpg。"""
    ep = Path(ep)
    edl = read(ep, "edl")

    final_video = ep_path(ep, "final_3x4")
    if not final_video.exists():
        raise FileNotFoundError(f"缺少成片文件: {final_video}")

    render_map: dict[str, Any] | None = None
    rmap_path = ep_path(ep, "render_map")
    if rmap_path.exists():
        render_map = read(ep, "render_map")

    video_info = probe(final_video)
    duration = float(video_info.get("duration", 0.0))

    # 9.2 EDL 对齐
    edl_alignment, _align_details = run_edl_alignment(
        ep=ep,
        final_video=final_video,
        edl=edl,
        render_map=render_map,
    )

    # 9.1 物理与结构检查（含 edl_alignment 检查项）
    mg_ratio_opt = opts.get("mg_ratio")
    mg_ratio_limit = (
        float(mg_ratio_opt)
        if mg_ratio_opt is not None and str(mg_ratio_opt).strip() != ""
        else None
    )
    allow_missing_9x16 = (
        _opt_bool(opts, "allow_missing_9x16", False)
        or _opt_bool(opts, "skip_9x16", False)
    )
    checks = run_all_checks(
        ep=ep,
        final_video=final_video,
        video_info=video_info,
        edl=edl,
        alignment=edl_alignment,
        render_map=render_map,
        mg_ratio_limit=mg_ratio_limit,
        allow_missing_9x16=allow_missing_9x16,
    )

    # 9.3 联系表（每 4 秒抽 1 帧，宽度 >= 1200）
    cs_path = ep_path(ep, "contact_sheet")
    generate_contact_sheet(
        video_path=final_video,
        duration=duration,
        edl=edl,
        out_path=cs_path,
    )

    # 9.4 汇总并写入 qc.json：所有检查都过且对齐率 >= 90% 才算 PASS
    total = int(edl_alignment["total"])
    matched = int(edl_alignment["matched"])
    align_ok = total > 0 and (matched / float(total)) >= EDL_ALIGNMENT_MIN_RATIO
    all_ok = align_ok and all(bool(c["pass"]) for c in checks)
    status = "PASS" if all_ok else "FAIL"

    qc_payload: dict[str, Any] = {
        "schema": "qc.v8",
        "status": status,
        "checks": checks,
        "edl_alignment": edl_alignment,
        "contact_sheet": "qc/contact_sheet.jpg",
    }
    write(ep, "qc", qc_payload)

    passed_cnt = sum(1 for c in checks if c["pass"])
    return {
        "status": status,
        "checks_passed": passed_cnt,
        "checks_total": len(checks),
        "edl_alignment": edl_alignment,
        "contact_sheet": "qc/contact_sheet.jpg",
    }
