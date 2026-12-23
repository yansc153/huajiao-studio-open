"""S3 混音模块（8.4）：audio_master.wav + 锁定参数 BGM，输出 -15.5±1 LUFS 立体声母带，零音效。

所有音频参数均从 shared.contract.locked_audio() 与 shared.contract.paths() 动态读取，禁止写死。

旧代码出处：
- `_skills/huajiao-studio/scripts/audio_engine.py`:
  measure_ebu_loudness, _build_two_pass_loudnorm_filter, mix_s3_audio_master
"""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path
from typing import Any

from shared.contract import locked_audio, paths


class AudioMixError(RuntimeError):
    """混音或响度标准化失败。"""


def _run_ffmpeg(cmd: list[str], timeout: int = 300) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)


def measure_ebu_loudness(audio_path: Path) -> dict[str, float | None]:
    """用 FFmpeg ebur128 测量综合响度 LUFS 与真峰值。出处：audio_engine.py:measure_ebu_loudness。"""
    proc = _run_ffmpeg(
        ["ffmpeg", "-hide_banner", "-i", str(audio_path), "-af", "ebur128=peak=true", "-f", "null", "-"],
        timeout=120,
    )
    stderr = proc.stderr or ""
    i_matches = re.findall(r"I:\s*(-?[\d\.]+)\s*LUFS", stderr)
    tp_matches = re.findall(r"Peak:\s*(-?[\d\.]+)\s*dBFS", stderr)
    return {
        "lufs": round(float(i_matches[-1]), 2) if i_matches else None,
        "true_peak_dbfs": round(float(tp_matches[-1]), 2) if tp_matches else None,
    }


def _build_two_pass_loudnorm_filter(
    in_wav: Path,
    target_lufs: float,
    tp: float = -1.2,
    lra: float = 6.0,
    prefix_filters: str = "",
) -> str:
    """Two-Pass 线性 loudnorm，保留人声动态。出处：audio_engine.py:_build_two_pass_loudnorm_filter。"""
    base_ln = f"loudnorm=I={target_lufs:.1f}:TP={tp:.1f}:LRA={lra:.1f}"
    measure_af = f"{prefix_filters},{base_ln}:print_format=json" if prefix_filters else f"{base_ln}:print_format=json"
    proc = _run_ffmpeg(
        ["ffmpeg", "-hide_banner", "-i", str(in_wav), "-af", measure_af, "-f", "null", "-"],
        timeout=180,
    )
    txt = (proc.stderr or "") + "\n" + (proc.stdout or "")
    s_idx = txt.rfind("{")
    e_idx = txt.rfind("}")
    if s_idx != -1 and e_idx > s_idx:
        try:
            m = json.loads(txt[s_idx : e_idx + 1])
            mi, mtp, mlra, mth, moff = (
                m["input_i"],
                m["input_tp"],
                m["input_lra"],
                m["input_thresh"],
                m["target_offset"],
            )
            if all(str(v).lower() not in ("-inf", "inf", "nan") for v in (mi, mtp, mlra, mth, moff)):
                ln2 = (
                    f"{base_ln}:measured_I={mi}:measured_TP={mtp}:"
                    f"measured_LRA={mlra}:measured_thresh={mth}:offset={moff}:linear=true"
                )
                return f"{prefix_filters},{ln2}" if prefix_filters else ln2
        except Exception:
            pass
    return f"{prefix_filters},{base_ln}" if prefix_filters else base_ln


def mix_s3_audio_master(
    voice_wav: Path,
    work_dir: Path,
    duration_s: float,
    bgm_path: Path | None = None,
    out_wav: Path | None = None,
) -> dict[str, Any]:
    """按 locked_audio.json 锁定参数混音：人声标准化 + BGM 高通/低通/口袋EQ/侧链闪避/相对-10.5dB，零音效。

    出处：改编自 audio_engine.py:mix_s3_audio_master。
    """
    cfg = locked_audio()
    sr = int(cfg["sample_rate"])
    ln_cfg = cfg["loudnorm"]
    target_lufs = float(ln_cfg["target_lufs"])
    tol_lufs = float(ln_cfg["tolerance_lufs"])
    bgm_cfg = cfg["bgm"]

    if bgm_path is None:
        bgm_key = str(bgm_cfg.get("file_key") or "bgm")
        p_bgm = paths().get(bgm_key)
        bgm_path = Path(p_bgm) if p_bgm else None

    work_dir = Path(work_dir)
    work_dir.mkdir(parents=True, exist_ok=True)
    voice_norm_wav = work_dir / "voice_norm.wav"
    master_wav = out_wav or (work_dir / "master_audio.wav")

    # 1) 检查 M05 人声是否已近目标响度（偏差 <= 0.8 LUFS 时跳过冗余第 2 遍纯人声 loudnorm，
    #    仅做格式/采样率/时长对齐，保留混入 BGM 后的最终单次母带响度校准）
    v_prefix = (
        f"aformat=sample_rates={sr}:channel_layouts=stereo,"
        f"apad=whole_dur={duration_s:.6f},atrim=duration={duration_s:.6f},asetpts=PTS-STARTPTS"
    )
    in_meas = measure_ebu_loudness(voice_wav)
    in_lufs = in_meas.get("lufs")
    skip_voice_ln = in_lufs is not None and abs(float(in_lufs) - target_lufs) <= 0.8
    if skip_voice_ln:
        v_af = v_prefix
    else:
        v_af = _build_two_pass_loudnorm_filter(
            voice_wav,
            target_lufs=target_lufs,
            tp=-1.2,
            lra=6.0,
            prefix_filters=v_prefix,
        )
    proc_vn = _run_ffmpeg(
        [
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-i",
            str(voice_wav),
            "-af",
            v_af,
            "-ar",
            str(sr),
            "-ac",
            "2",
            "-c:a",
            "pcm_s16le",
            str(voice_norm_wav),
        ],
        timeout=240,
    )
    if proc_vn.returncode != 0 or not voice_norm_wav.exists():
        raise AudioMixError(f"人声响度标准化失败: {proc_vn.stderr[-400:]}")

    has_bgm = bool(bgm_path is not None and bgm_path.exists())
    if not has_bgm:
        proc_copy = _run_ffmpeg(
            [
                "ffmpeg",
                "-hide_banner",
                "-loglevel",
                "error",
                "-y",
                "-i",
                str(voice_norm_wav),
                "-t",
                f"{duration_s:.6f}",
                "-ar",
                str(sr),
                "-ac",
                "2",
                "-c:a",
                "pcm_s16le",
                str(master_wav),
            ],
            timeout=120,
        )
        if proc_copy.returncode != 0 or not master_wav.exists():
            raise AudioMixError(f"无 BGM 母带输出失败: {proc_copy.stderr[-300:]}")
        meas = measure_ebu_loudness(master_wav)
        return {
            "master_wav": str(master_wav),
            "has_bgm": False,
            "measured_lufs": meas["lufs"],
            "measured_tp_dbfs": meas["true_peak_dbfs"],
            "sfx_count": 0,
            "skipped_voice_loudnorm": skip_voice_ln,
            "input_voice_lufs": in_lufs,
        }

    # 2) BGM 链：高通 + 低通 + 口袋 EQ + loudnorm 到同基准 + relative_db (-10.5dB) + 侧链闪避 + 混音
    hpf = int(bgm_cfg["hpf_hz"])
    lpf = int(bgm_cfg["lpf_hz"])
    pocket_hz = int(bgm_cfg["pocket_eq_hz"])
    pocket_gain = float(bgm_cfg["pocket_eq_gain_db"])
    rel_db = float(bgm_cfg["relative_db"])
    sc_cfg = bgm_cfg["sidechain"]
    sc_thr = float(sc_cfg["threshold"])
    sc_ratio = float(sc_cfg["ratio"])
    sc_atk = int(sc_cfg["attack_ms"])
    sc_rel = int(sc_cfg["release_ms"])
    fade_out_s = max(0.0, duration_s - 0.55)

    fc = (
        f"[0:a]asplit=2[v_main][v_sc];"
        f"[1:a]aformat=sample_rates={sr}:channel_layouts=stereo,"
        f"atrim=duration={duration_s:.6f},asetpts=PTS-STARTPTS,"
        f"highpass=f={hpf}:poles=2,lowpass=f={lpf},"
        f"equalizer=f=180:t=q:w=1.2:g=-3.0,"
        f"equalizer=f={pocket_hz}:t=o:w=2.0:g={pocket_gain:.1f},"
        f"loudnorm=I={target_lufs:.1f}:TP=-2.0:LRA=11,"
        f"volume={rel_db:.1f}dB,"
        f"afade=t=in:st=0:d=0.15,afade=t=out:st={fade_out_s:.4f}:d=0.55[bgm_bed];"
        f"[bgm_bed][v_sc]sidechaincompress="
        f"threshold={sc_thr}:ratio={sc_ratio}:attack={sc_atk}:release={sc_rel}:knee=5[bgm_mix];"
        f"[v_main][bgm_mix]amix=inputs=2:duration=first:normalize=0[amaster]"
    )

    raw_mix_wav = work_dir / "master_mix_raw.wav"
    proc_mix = _run_ffmpeg(
        [
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-i",
            str(voice_norm_wav),
            "-stream_loop",
            "-1",
            "-i",
            str(bgm_path),
            "-filter_complex",
            fc,
            "-map",
            "[amaster]",
            "-t",
            f"{duration_s:.6f}",
            "-ar",
            str(sr),
            "-ac",
            "2",
            "-c:a",
            "pcm_s16le",
            str(raw_mix_wav),
        ],
        timeout=300,
    )
    if proc_mix.returncode != 0 or not raw_mix_wav.exists():
        raise AudioMixError(f"S3 混音失败: {proc_mix.stderr[-500:]}")

    # 3) 实测成片混音响度；若偏离目标超过容差的一半，做一次线性微调确保稳落 -15.5±1.0 LUFS
    meas = measure_ebu_loudness(raw_mix_wav)
    if meas["lufs"] is None or abs(meas["lufs"] - target_lufs) > (tol_lufs * 0.6):
        final_ln = _build_two_pass_loudnorm_filter(raw_mix_wav, target_lufs=target_lufs, tp=-1.2, lra=6.0)
        proc_fin = _run_ffmpeg(
            [
                "ffmpeg",
                "-hide_banner",
                "-loglevel",
                "error",
                "-y",
                "-i",
                str(raw_mix_wav),
                "-af",
                final_ln,
                "-t",
                f"{duration_s:.6f}",
                "-ar",
                str(sr),
                "-ac",
                "2",
                "-c:a",
                "pcm_s16le",
                str(master_wav),
            ],
            timeout=240,
        )
        if proc_fin.returncode != 0 or not master_wav.exists():
            raise AudioMixError(f"成片响度校准失败: {proc_fin.stderr[-400:]}")
        meas = measure_ebu_loudness(master_wav)
    else:
        raw_mix_wav.replace(master_wav)

    return {
        "master_wav": str(master_wav),
        "has_bgm": True,
        "measured_lufs": meas["lufs"],
        "measured_tp_dbfs": meas["true_peak_dbfs"],
        "sfx_count": 0,
        "skipped_voice_loudnorm": skip_voice_ln,
        "input_voice_lufs": in_lufs,
    }
