"""M07 MG 渲染执行器、缓存管理与成片质检。"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from shared.style_assets import resolve_illustration_path
from modules.m07_mg.editorial_renderer import (
    _slice_mp4_frames,
    is_editorial_template,
    render_editorial_mp4,
    validate_editorial_props,
)
from modules.m07_mg.runtime.chromium import detect_m07_video_encoder, ensure_tool_path, find_bin
from modules.m07_mg.validator import MGValidationError, get_template_spec, validate_props
from modules.m08_compose.face_pip import resolve_segment_pip_corner
from shared import media
from shared.contract import ep_path, paths


class MGRenderError(RuntimeError):
    """MG 渲染或成片硬校验失败时抛出，始终包含 template_id 和具体原因。"""


_LOADED_SCRIPTS: dict[str, Any] = {}
_LOADED_SCRIPTS_LOCK = threading.Lock()
_ILLUS_KEYS = ("illustration", "illus", "illustration2", "illus2")


def _atomic_copy(src: Path, dst: Path) -> None:
    """并发安全的原子缓存写盘（同目录临时文件 + os.replace）。"""
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.parent / f".{dst.name}.tmp.{os.getpid()}.{threading.get_ident()}"
    try:
        shutil.copy2(src, tmp)
        os.replace(tmp, dst)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def _ensure_tool_path() -> dict[str, str]:
    return ensure_tool_path()


def _load_fredtalk_script(script_name: str) -> Any:
    """从 paths()['mg_render_script'] 动态加载 fredtalk-3x4 脚本模块（线程安全）。"""
    with _LOADED_SCRIPTS_LOCK:
        if script_name in _LOADED_SCRIPTS:
            return _LOADED_SCRIPTS[script_name]
        scripts_dir = Path(paths()["mg_render_script"])
        script_path = scripts_dir / f"{script_name}.py"
        if not script_path.exists():
            raise FileNotFoundError(f"找不到 FredTalk 脚本: {script_path}")
        if str(scripts_dir) not in sys.path:
            sys.path.insert(0, str(scripts_dir))
        spec = importlib.util.spec_from_file_location(f"fredtalk_{script_name}", script_path)
        if spec is None or spec.loader is None:
            raise ImportError(f"无法加载 FredTalk 脚本模块: {script_path}")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        _LOADED_SCRIPTS[script_name] = mod
        return mod


def _file_fingerprint(p: Path | None) -> dict[str, Any] | None:
    if p is None or not p.is_file():
        return None
    st = p.stat()
    return {
        "name": p.name,
        "size": int(st.st_size),
        "mtime_ns": int(st.st_mtime_ns),
    }


def _collect_asset_fingerprints(
    props: dict[str, Any],
    *,
    cut_mp4: Path | None = None,
    extra_files: list[Path] | None = None,
) -> list[dict[str, Any]]:
    deps: list[dict[str, Any]] = []
    if isinstance(props, dict):
        for key in _ILLUS_KEYS:
            raw = props.get(key)
            if not raw:
                continue
            cand = Path(str(raw))
            resolved = cand.resolve() if cand.is_file() else resolve_illustration_path(str(raw))
            fp = _file_fingerprint(resolved)
            if fp is not None:
                deps.append({"key": key, **fp})
    if cut_mp4 is not None:
        fp_cut = _file_fingerprint(Path(cut_mp4))
        if fp_cut is not None:
            deps.append({"key": "cut_mp4", **fp_cut})
    for idx, ef in enumerate(extra_files or []):
        fp_ef = _file_fingerprint(Path(ef))
        if fp_ef is not None:
            deps.append({"key": f"extra_{idx}", **fp_ef})
    return deps


def compute_cache_key(
    template_id: str,
    props: dict[str, Any],
    rel_cues: list[float],
    duration_s: float,
    *,
    cut_mp4: Path | None = None,
    extra_files: list[Path] | None = None,
) -> str:
    """按 template_id + props + 依赖插画/cut_mp4 (size, mtime_ns) + 相对 cues + 时长计算确定性哈希。"""
    payload = {
        "template_id": template_id,
        "props": props,
        "asset_deps": _collect_asset_fingerprints(props, cut_mp4=cut_mp4, extra_files=extra_files),
        "cues": [round(float(c), 3) for c in rel_cues],
        "duration_s": round(float(duration_s), 3),
    }
    canon = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canon.encode("utf-8")).hexdigest()[:16]


def convert_cues_to_relative(raw_cues: list[dict[str, Any]] | None, seg_start: float) -> list[float]:
    """把 EDL 绝对时间轴 cues 换算成相对段开头的秒数（按 index 升序）。"""
    if not raw_cues:
        return []
    ordered = sorted(raw_cues, key=lambda c: int(c["index"]))
    return [round(max(0.0, float(c["t"]) - float(seg_start)), 3) for c in ordered]


def _probe_ok_for_spec(pr: dict[str, Any], target_duration_s: float) -> bool:
    return (
        pr.get("has_video") is True
        and pr.get("has_audio") is False
        and (pr.get("width"), pr.get("height")) == (1080, 1440)
        and abs(float(pr.get("r_fps", 0)) - 30.0) < 0.01
        and abs(float(pr.get("avg_fps", 0)) - 30.0) < 0.05
        and abs(float(pr.get("duration", 0)) - target_duration_s) <= 0.034
    )


def _measure_main_canvas_ink_ratio(img: np.ndarray | None) -> float:
    """与 M09 check_mg_and_opening_non_empty 同口径计算主画面墨迹占比（排除安全区边与圆窗/字幕带）。"""
    if img is None or img.size == 0:
        return 0.0
    h, w = img.shape[:2]
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    mask = np.ones((h, w), dtype=bool)
    mask[: int(h * 0.06), :] = False
    mask[int(h * 0.80) :, :] = False
    mask[:, : int(w * 0.04)] = False
    mask[:, int(w * 0.96) :] = False
    vals = gray[mask] if gray[mask].size > 0 else gray.ravel()
    med = float(np.median(vals))
    return float((np.abs(vals.astype(np.float32) - med) > 22.0).mean())


def _trim_fredtalk_low_ink_head(
    mp4_path: Path,
    target_duration_s: float,
    template_id: str,
) -> bool:
    """针对 FredTalk T* 片段：若 t=0.15s 首帧稀疏（ink < 0.020）而 0.40s–0.65s 已成形（ink >= 0.030），
    自动裁掉前导淡入空帧并尾帧静帧补齐至精确 target_duration_s，兑现方案 A 零淡入骨感入场。"""
    if not str(template_id or "").startswith("T") or target_duration_s < 1.2:
        return False
    head_ink = _measure_main_canvas_ink_ratio(media.frame_at(mp4_path, 0.15))
    if head_ink >= 0.020:
        return False
    trim_offset: float | None = None
    for cand_t in (0.40, 0.50, 0.60, 0.65):
        if cand_t >= target_duration_s - 0.5:
            break
        if _measure_main_canvas_ink_ratio(media.frame_at(mp4_path, cand_t)) >= 0.030:
            trim_offset = round(max(0.15, cand_t - 0.15), 3)
            break
    if trim_offset is None:
        return False

    env = _ensure_tool_path()
    ffmpeg_bin = find_bin("ffmpeg")
    pad_s = round(trim_offset + 0.15, 3)
    enc_args = detect_m07_video_encoder(bitrate="12M", crf=18)
    with tempfile.TemporaryDirectory(prefix="m07_headtrim_") as tmp:
        tmp_out = Path(tmp) / "trimmed.mp4"
        cmd = [
            ffmpeg_bin, "-y", "-hide_banner", "-loglevel", "error",
            "-ss", f"{trim_offset:.3f}",
            "-i", str(mp4_path),
            "-an",
            "-vf", f"fps=30,scale=1080:1440,tpad=stop_mode=clone:stop_duration={pad_s}",
            "-fps_mode", "cfr", "-r", "30",
            "-t", f"{target_duration_s:.3f}",
            *enc_args,
            "-movflags", "+faststart",
            str(tmp_out),
        ]
        proc = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=120, check=False)
        if proc.returncode != 0 or not tmp_out.exists():
            return False
        shutil.copy2(tmp_out, mp4_path)
    return True


def ensure_muted_and_normalized(
    mp4_path: Path,
    target_duration_s: float,
    template_id: str,
) -> dict[str, Any]:
    """确保输出严格满足 1080×1440、30fps CFR、无音轨（-an）、时长 = 段长 ±1 帧，并对低墨 FredTalk 首帧去空入场。"""
    _trim_fredtalk_low_ink_head(mp4_path, target_duration_s, template_id)
    env = _ensure_tool_path()
    ffmpeg_bin = find_bin("ffmpeg")
    pr = media.probe(mp4_path)
    if _probe_ok_for_spec(pr, target_duration_s):
        return pr

    needs_reencode = (
        (pr.get("width"), pr.get("height")) != (1080, 1440)
        or abs(float(pr.get("r_fps", 0)) - 30.0) >= 0.01
        or abs(float(pr.get("avg_fps", 0)) - 30.0) >= 0.05
        or abs(float(pr.get("duration", 0)) - target_duration_s) > 0.034
    )

    with tempfile.TemporaryDirectory(prefix="m07_norm_") as tmp:
        tmp_out = Path(tmp) / "norm.mp4"
        if not needs_reencode and pr.get("has_audio"):
            cmd = [
                ffmpeg_bin, "-y", "-hide_banner", "-loglevel", "error",
                "-i", str(mp4_path),
                "-an", "-c:v", "copy", "-movflags", "+faststart",
                str(tmp_out),
            ]
        else:
            vf_parts = ["fps=30", "scale=1080:1440"]
            actual_dur = float(pr.get("duration", 0))
            if actual_dur < target_duration_s - 0.034:
                pad_s = round(target_duration_s - actual_dur + 0.1, 3)
                vf_parts.append(f"tpad=stop_mode=clone:stop_duration={pad_s}")
            enc_args = detect_m07_video_encoder(bitrate="12M", crf=18)
            cmd = [
                ffmpeg_bin, "-y", "-hide_banner", "-loglevel", "error",
                "-i", str(mp4_path),
                "-an",
                "-vf", ",".join(vf_parts),
                "-fps_mode", "cfr", "-r", "30",
                "-t", f"{target_duration_s:.3f}",
                *enc_args,
                "-movflags", "+faststart",
                str(tmp_out),
            ]
        proc = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=120, check=False)
        if proc.returncode != 0 or not tmp_out.exists():
            raise MGRenderError(
                f"template_id={template_id!r} ffmpeg 规范化/静音失败: {proc.stderr[-500:]}"
            )
        shutil.copy2(tmp_out, mp4_path)

    pr2 = media.probe(mp4_path)
    if not _probe_ok_for_spec(pr2, target_duration_s):
        raise MGRenderError(
            f"template_id={template_id!r} 输出规格校验失败: "
            f"size=({pr2.get('width')}x{pr2.get('height')}), "
            f"r_fps={pr2.get('r_fps')}, avg_fps={pr2.get('avg_fps')}, "
            f"has_audio={pr2.get('has_audio')}, "
            f"duration={pr2.get('duration')} (目标 {target_duration_s:.3f}s)"
        )
    return pr2


def _check_editorial_safezone_and_motion(
    mp4_path: Path,
    duration_s: float,
    template_id: str,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Editorial / 3D equivalent QC: canvas non-empty std, inter-frame variance, bottom margin ink check."""
    sample_ts = sorted({
        round(min(max(0.0, t), max(0.0, duration_s - 0.05)), 3)
        for t in (0.0, duration_s * 0.25, duration_s * 0.55, duration_s * 0.85, max(0.0, duration_s - 0.08))
    })
    frames: list[np.ndarray] = []
    for ts in sample_ts:
        fr = media.frame_at(mp4_path, ts)
        if fr is not None:
            frames.append(fr)

    if len(frames) < 2:
        err = f"template_id={template_id!r} 等效质检抽帧不足 ({len(frames)})"
        return (
            {"passed": False, "error": err},
            {"passed": False, "error": err},
        )

    stds = [float(f.std()) for f in frames]
    min_std = min(stds)
    max_std = max(stds)

    # Bottom safe-zone (y >= 1230): detect crisp hard text edges via Sobel magnitude ratio
    bottom_edge_ratios: list[float] = []
    for f in frames:
        gray = cv2.cvtColor(f[1230:, :], cv2.COLOR_BGR2GRAY)
        gx = cv2.Sobel(gray, cv2.CV_32F, 1, 0, ksize=3)
        gy = cv2.Sobel(gray, cv2.CV_32F, 0, 1, ksize=3)
        mag = np.hypot(gx, gy)
        bottom_edge_ratios.append(float((mag > 45.0).mean()))
    max_bottom_edge = max(bottom_edge_ratios) if bottom_edge_ratios else 0.0

    # For ED_3D_*, verify WebGL region (y=260..860) is actually drawn (non-flat)
    stage_stds = [float(f[260:860, 80:1000].std()) for f in frames]
    canvas_non_empty = max(stage_stds) > 12.0 if template_id.startswith("ED_3D_") else max_std > 12.0

    sz_passed = bool(canvas_non_empty and (max_bottom_edge <= 0.04))
    safezone_report = {
        "passed": sz_passed,
        "mode": "editorial_3d_equiv" if template_id.startswith("ED_3D_") else "editorial_2d_equiv",
        "sampled_frames": len(frames),
        "min_frame_std": round(min_std, 2),
        "max_frame_std": round(max_std, 2),
        "max_stage_std": round(max(stage_stds), 2),
        "canvas_non_empty": bool(canvas_non_empty),
        "bottom_margin_edge_ratio": round(max_bottom_edge, 5),
    }

    pair_diffs: list[float] = []
    for i in range(1, len(frames)):
        d = np.abs(frames[i].astype(np.int16) - frames[i - 1].astype(np.int16)).mean()
        pair_diffs.append(float(d))
    max_diff = max(pair_diffs) if pair_diffs else 0.0
    tail_diff = pair_diffs[-1] if pair_diffs else 0.0

    flicker_report = {
        "passed": bool(max_diff > 0.02 and tail_diff < 35.0),
        "mode": "editorial_variance_equiv",
        "max_pair_mean_diff": round(max_diff, 3),
        "tail_pair_mean_diff": round(tail_diff, 3),
        "pair_diffs": [round(x, 3) for x in pair_diffs],
    }
    return safezone_report, flicker_report


def check_rendered_video(
    mp4_path: Path,
    duration_s: float,
    rel_cues: list[float],
    template_id: str,
    *,
    run_fredtalk_verifiers: bool = True,
) -> dict[str, Any]:
    """首帧非纯黑、最后卡点后非空白（std > 6），并按模板类型执行 FredTalk 或等效 Editorial/3D 质检。"""
    f0 = media.frame_at(mp4_path, 0.0)
    if f0 is None:
        raise MGRenderError(f"template_id={template_id!r} 无法读取首帧 (t=0.0s): {mp4_path}")
    f0_mean = float(f0.mean())
    if f0_mean <= 12.0:
        raise MGRenderError(
            f"template_id={template_id!r} 首帧过暗/纯黑: mean={f0_mean:.2f} <= 12.0"
        )

    last_cue_rel = max(rel_cues) if rel_cues else 0.0
    check_t = min(last_cue_rel + 0.3, max(0.0, duration_s - 0.05))
    fr = media.frame_at(mp4_path, check_t)
    if fr is None:
        raise MGRenderError(f"template_id={template_id!r} 无法读取卡点后帧 (t={check_t:.3f}s): {mp4_path}")
    fr_std = float(fr.std())
    if fr_std <= 6.0:
        raise MGRenderError(
            f"template_id={template_id!r} 最后卡点后画面空白: t={check_t:.3f}s, std={fr_std:.2f} <= 6.0"
        )

    report: dict[str, Any] = {
        "first_frame_mean": round(f0_mean, 2),
        "post_cue_t": round(check_t, 3),
        "post_cue_std": round(fr_std, 2),
        "safezone": None,
        "flicker": None,
    }

    if is_editorial_template(template_id):
        sz_rep, fl_rep = _check_editorial_safezone_and_motion(mp4_path, duration_s, template_id)
        report["safezone"] = sz_rep
        report["flicker"] = fl_rep
        return report

    if run_fredtalk_verifiers:
        _ensure_tool_path()
        try:
            sz_mod = _load_fredtalk_script("verify_safezone")
            report["safezone"] = sz_mod.verify_single_mp4(mp4_path)
        except Exception as exc:  # noqa: BLE001
            report["safezone"] = {"passed": False, "error": f"{type(exc).__name__}: {exc}"}
            raise MGRenderError(
                f"template_id={template_id!r} verify_safezone 执行失败: {type(exc).__name__}: {exc}"
            ) from exc
        try:
            fl_mod = _load_fredtalk_script("verify_flicker")
            report["flicker"] = fl_mod.verify_flicker_mp4(mp4_path)
        except Exception as exc:  # noqa: BLE001
            report["flicker"] = {"passed": False, "error": f"{type(exc).__name__}: {exc}"}
            raise MGRenderError(
                f"template_id={template_id!r} verify_flicker 执行失败: {type(exc).__name__}: {exc}"
            ) from exc

    return report


def _try_reuse_mg_cache(
    cached_mp4: Path,
    cached_ext: Path,
    out_mp4: Path,
    ext_out_mp4: Path | None,
    *,
    use_handles: bool,
    seg_duration: float,
) -> bool:
    if not (cached_mp4.exists() and cached_mp4.stat().st_size > 4096):
        return False
    if use_handles and not (cached_ext.exists() and cached_ext.stat().st_size > 4096):
        return False
    try:
        c_pr = media.probe(cached_mp4)
        if not _probe_ok_for_spec(c_pr, seg_duration):
            return False
        if cached_mp4.resolve() != out_mp4.resolve():
            shutil.copy2(cached_mp4, out_mp4)
        if use_handles and ext_out_mp4 is not None and cached_ext.resolve() != ext_out_mp4.resolve():
            shutil.copy2(cached_ext, ext_out_mp4)
        return True
    except (OSError, RuntimeError, ValueError, KeyError):
        return False


def _render_fredtalk_segment(
    template_id: str,
    props: Any,
    rel_cues: list[float],
    seg_duration: float,
    out_mp4: Path,
    *,
    edl_idx: int,
    catalog: dict[str, Any],
    render_fn: Any | None,
    use_handles: bool,
    ext_out_mp4: Path | None,
    h_in: int,
    h_out: int,
    n_frames: int,
    fps: int,
) -> None:
    fn = render_fn
    if fn is None:
        rt_mod = _load_fredtalk_script("render_3x4")
        fn = rt_mod.render_component_3x4
    try:
        if use_handles and ext_out_mp4 is not None:
            skip_lead = 8 if template_id == "T20o-StatSlam-3x4" else 2
            total_ext_frames = h_in + n_frames + h_out
            head_probe_pad = 18 if template_id.startswith("T") else 0
            render_dur = round((total_ext_frames + skip_lead + head_probe_pad + 2) / float(fps), 3)
            shifted_cues = [round(c + (h_in + skip_lead) / float(fps), 3) for c in rel_cues] if rel_cues else None
            raw_ext = ext_out_mp4.with_name(ext_out_mp4.stem + "_raw.mp4")
            fn(
                template_id,
                raw_ext,
                props=props,
                duration_s=render_dur,
                cues=shifted_cues,
                auto_sanitize=False,
                clamp_chars=False,
                use_cache=True,
                use_prebundle=True,
                verify=False,
                catalog=catalog,
            )
            if not raw_ext.exists():
                raise MGRenderError(f"template_id={template_id!r} 未产出扩展视频 {raw_ext}")
            if template_id.startswith("T"):
                head_t = (skip_lead + h_in) / float(fps) + 0.15
                if _measure_main_canvas_ink_ratio(media.frame_at(raw_ext, head_t)) < 0.020:
                    for extra_s in (0.25, 0.35, 0.45, 0.55):
                        if _measure_main_canvas_ink_ratio(media.frame_at(raw_ext, head_t + extra_s)) >= 0.030:
                            skip_lead += int(round(extra_s * fps))
                            break
            _slice_mp4_frames(raw_ext, ext_out_mp4, start_frame=skip_lead, n_frames=total_ext_frames, fps=fps)
            _slice_mp4_frames(ext_out_mp4, out_mp4, start_frame=h_in, n_frames=n_frames, fps=fps)
            raw_ext.unlink(missing_ok=True)
        else:
            fn(
                template_id,
                out_mp4,
                props=props,
                duration_s=seg_duration,
                cues=rel_cues if rel_cues else None,
                auto_sanitize=False,
                clamp_chars=False,
                use_cache=True,
                use_prebundle=True,
                verify=False,
                catalog=catalog,
            )
    except MGValidationError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise MGRenderError(f"template_id={template_id!r} (edl_idx={edl_idx}) 渲染失败: {exc}") from exc


def render_mg_segment(
    seg: dict[str, Any],
    out_mp4: Path,
    *,
    catalog: dict[str, Any],
    cache_dir: Path,
    render_fn: Any | None = None,
    run_fredtalk_verifiers: bool = True,
    ep: Path | None = None,
    handle_in_frames: int = 0,
    handle_out_frames: int = 0,
    ext_out_mp4: Path | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """渲染单段 EDL MG，按前缀双路由：ED_* 走方案 A 杂志/3D 插件渲染器，T* 走 FredTalk 3:4。"""
    edl_idx = int(seg["idx"])
    start = float(seg["start"])
    end = float(seg["end"])
    seg_duration = round(end - start, 3)
    fps = 30
    h_in = max(0, int(handle_in_frames))
    h_out = max(0, int(handle_out_frames))
    n_frames = max(1, int(round(seg_duration * fps)))
    use_handles = (ext_out_mp4 is not None) and (h_in > 0 or h_out > 0)

    mg_cfg = seg.get("mg")
    if not isinstance(mg_cfg, dict):
        raise MGRenderError(f"edl_idx={edl_idx} kind=mg 但缺少 mg 配置对象")

    template_id = str(mg_cfg.get("template_id") or "").strip()
    if not template_id:
        raise MGRenderError(f"edl_idx={edl_idx} 缺少 template_id")

    if seg_duration <= 0.0:
        raise MGRenderError(
            f"template_id={template_id!r} (edl_idx={edl_idx}) 段长非法: end({end}) - start({start}) = {seg_duration}"
        )

    props = mg_cfg.get("props")
    raw_cues = mg_cfg.get("cues") or []
    rel_cues = convert_cues_to_relative(raw_cues, start)

    editorial = is_editorial_template(template_id)

    if editorial:
        try:
            spec = validate_editorial_props(template_id, props)
        except ValueError as exc:
            raise MGValidationError(str(exc)) from exc
    else:
        spec = get_template_spec(template_id, catalog=catalog)
        validate_props(template_id, props, spec)

    cut_mp4 = ep_path(ep, "cut_video") if (editorial and template_id == "ED_L01_DepthHero" and ep is not None) else None

    pip_corner = resolve_segment_pip_corner(seg) if editorial else None
    has_bl_pip = (pip_corner == "bottom_left") if editorial else False
    render_props = (
        {**props, "_pip_corner": pip_corner, "_has_bottom_left_pip": has_bl_pip}
        if editorial
        else props
    )

    cache_props = dict(props)
    if editorial:
        cache_props["_renderer_ver"] = "planA_v25_5cuts"
        cache_props["_pip_corner"] = pip_corner
        cache_props["_has_bottom_left_pip"] = has_bl_pip
    if use_handles:
        cache_props["_handles"] = [h_in, h_out]
    if editorial and template_id == "ED_L01_DepthHero":
        cache_props["_seg_start"] = round(start, 3)

    cache_key = compute_cache_key(
        template_id,
        cache_props,
        rel_cues,
        seg_duration,
        cut_mp4=cut_mp4,
    )
    cache_dir.mkdir(parents=True, exist_ok=True)
    cached_mp4 = cache_dir / f"{template_id}_{cache_key}.mp4"
    cached_ext = cache_dir / f"{template_id}_{cache_key}_ext.mp4"
    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    if use_handles and ext_out_mp4 is not None:
        ext_out_mp4.parent.mkdir(parents=True, exist_ok=True)

    _ensure_tool_path()
    extra_metrics: dict[str, Any] = {}
    cache_hit = _try_reuse_mg_cache(
        cached_mp4, cached_ext, out_mp4, ext_out_mp4, use_handles=use_handles, seg_duration=seg_duration
    )

    if not cache_hit:
        if editorial and render_fn is None:
            try:
                render_editorial_mp4(
                    template_id,
                    render_props,
                    rel_cues,
                    seg_duration,
                    out_mp4,
                    edl_idx=edl_idx,
                    seg_start=start,
                    cut_mp4=cut_mp4,
                    handle_in_frames=h_in if use_handles else 0,
                    handle_out_frames=h_out if use_handles else 0,
                    ext_out_mp4=ext_out_mp4 if use_handles else None,
                    metrics_out=extra_metrics,
                )
            except Exception as exc:  # noqa: BLE001
                raise MGRenderError(
                    f"template_id={template_id!r} (edl_idx={edl_idx}) 方案 A 杂志渲染失败: {exc}"
                ) from exc
        else:
            _render_fredtalk_segment(
                template_id,
                props,
                rel_cues,
                seg_duration,
                out_mp4,
                edl_idx=edl_idx,
                catalog=catalog,
                render_fn=render_fn,
                use_handles=use_handles,
                ext_out_mp4=ext_out_mp4,
                h_in=h_in,
                h_out=h_out,
                n_frames=n_frames,
                fps=fps,
            )

        if not out_mp4.exists():
            raise MGRenderError(
                f"template_id={template_id!r} (edl_idx={edl_idx}) 渲染完成但未产出文件: {out_mp4}"
            )

    pr = ensure_muted_and_normalized(out_mp4, seg_duration, template_id)

    checks = check_rendered_video(
        out_mp4,
        float(pr["duration"]),
        rel_cues,
        template_id,
        run_fredtalk_verifiers=(run_fredtalk_verifiers and not editorial),
    )

    if not cache_hit and cached_mp4.resolve() != out_mp4.resolve():
        _atomic_copy(out_mp4, cached_mp4)
    if not cache_hit and use_handles and ext_out_mp4 is not None and ext_out_mp4.exists():
        if cached_ext.resolve() != ext_out_mp4.resolve():
            _atomic_copy(ext_out_mp4, cached_ext)

    settle_s = float(spec.get("settle_time_s") or 0.0)
    manifest_item = {
        "edl_idx": edl_idx,
        "template_id": template_id,
        "path": f"mg/mg_{edl_idx:03d}.mp4",
        "duration_s": round(float(pr["duration"]), 3),
        "settle_s": settle_s,
        "muted": True,
    }
    debug_info = {
        "edl_idx": edl_idx,
        "template_id": template_id,
        "cache_key": cache_key,
        "cache_hit": cache_hit,
        "target_duration_s": seg_duration,
        "actual_duration_s": round(float(pr["duration"]), 3),
        "rel_cues": rel_cues,
        "handle_in_frames": h_in if use_handles else 0,
        "handle_out_frames": h_out if use_handles else 0,
        "ext_path": str(ext_out_mp4.relative_to(ep)) if (use_handles and ext_out_mp4 is not None and ep is not None) else None,
        "metrics": extra_metrics,
        "checks": checks,
    }
    return manifest_item, debug_info
