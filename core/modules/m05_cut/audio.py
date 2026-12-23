"""M05 音频与粗剪 — 转码、波形 VAD、零漂移粗剪与锁定音频链。

旧代码出处说明：
  - transcode_cfr_master: 搬自 _skills/huajiao-studio/scripts/step5_record_ingest.py::transcode_cfr_master
  - _build_two_pass_loudnorm_filter: 搬自 _skills/huajiao-studio/scripts/audio_engine.py::_build_two_pass_loudnorm_filter
  - clean_voice_s3_chain: 搬自 _skills/huajiao-studio/scripts/audio_engine.py::clean_voice_s3_chain
    （按 v8 契约改写：全部参数从 shared.contract.locked_audio() 读取，alimiter="disabled" 时关闭限幅器）
  - detect_waveform_vad_segments: 搬自 _skills/huajiao-studio/scripts/audio_engine.py::detect_waveform_vad_segments
  - snap_words_to_waveform_vad: 搬自 _skills/huajiao-studio/scripts/audio_engine.py::snap_words_to_waveform_vad
  - build_frame_quantized_keep_spans: 搬自 _skills/huajiao-studio/scripts/audio_engine.py::build_frame_quantized_keep_spans
  - assemble_zero_drift_clean_aroll: 搬自 _skills/huajiao-studio/scripts/audio_engine.py::assemble_zero_drift_clean_aroll
  - read_wav_float / write_wav_float / measure_voice_spectral_stats / extract_room_tone_sample / measure_ebu_loudness:
    搬自 _skills/huajiao-studio/scripts/audio_engine.py 同名函数
"""
from __future__ import annotations

import json
import math
import re
import subprocess
import wave
from pathlib import Path
from typing import Any

import numpy as np

from shared import contract, media

ISOLATED_FILLER_TOKENS: frozenset[str] = frozenset({
    "然后",
    "然后呢",
    "基本上呢",
    "就是说",
    "呃",
    "嗯",
    "啊",
    "唔",
    "哎",
    "这个",
})

# 句首孤立「那」安全保护表：严禁切破以下正常词或其前导单字「那」
PROTECTED_NA_WORDS: frozenset[str] = frozenset({
    "那个",
    "那么",
    "哪怕",
    "那里",
    "那样",
    "那些",
    "那边",
    "那种",
    "那儿",
    "那会儿",
    "那时候",
    "那天",
    "那年",
    "那次",
    "那位",
    "那套",
    "那张",
    "那句",
    "那段",
    "那批",
})

PROTECTED_NA_NEXT_CHARS: frozenset[str] = frozenset(
    "个么怕里样些边种儿天时年次位套张句段批"
)

PROTECTED_NA_NEXT_BIGRAMS: frozenset[str] = frozenset({
    "会儿",
    "时候",
})

SENTENCE_END_PUNCT = tuple("。！？!?.…")
CLAUSE_PAUSE_PUNCT = tuple("，,；;：:")


class M05AudioError(RuntimeError):
    """M05 音频/转码/粗剪阶段错误。"""


def _ffmpeg_bin(name: str = "ffmpeg") -> str:
    return media.find_bin(name) or name


def _run_ffmpeg(cmd: list[str], timeout: int = 300) -> subprocess.CompletedProcess[str]:
    if cmd and cmd[0] in ("ffmpeg", "ffprobe"):
        cmd = [_ffmpeg_bin(cmd[0]), *cmd[1:]]
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)


def read_wav_float(wav_path: Path) -> tuple[int, np.ndarray]:
    """Read a 16-bit PCM WAV file into mono float64 samples in [-1.0, 1.0].

    出处: _skills/huajiao-studio/scripts/audio_engine.py::read_wav_float
    """
    with wave.open(str(wav_path), "rb") as wf:
        sr = wf.getframerate()
        nch = wf.getnchannels()
        sw = wf.getsampwidth()
        nframes = wf.getnframes()
        raw = wf.readframes(nframes)
    if sw != 2:
        raise M05AudioError(f"Expected 16-bit PCM WAV, got {sw * 8}-bit: {wav_path}")
    arr = np.frombuffer(raw, dtype=np.int16).astype(np.float64) / 32768.0
    if nch > 1:
        arr = arr.reshape(-1, nch).mean(axis=1)
    return sr, arr


def write_wav_float(wav_path: Path, sr: int, samples: np.ndarray, channels: int = 1) -> Path:
    """Write float64 samples in [-1.0, 1.0] as 16-bit PCM WAV.

    出处: _skills/huajiao-studio/scripts/audio_engine.py::write_wav_float
    """
    wav_path.parent.mkdir(parents=True, exist_ok=True)
    clipped = np.clip(samples, -1.0, 32767.0 / 32768.0)
    if channels == 2 and clipped.ndim == 1:
        pcm = np.repeat(clipped[:, None], 2, axis=1)
    elif channels == 1 and clipped.ndim == 2:
        pcm = clipped.mean(axis=1)
    else:
        pcm = clipped
    i16 = np.round(pcm * 32767.0).astype(np.int16)
    with wave.open(str(wav_path), "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(i16.tobytes())
    return wav_path


def measure_ebu_loudness(audio_path: Path) -> dict[str, float | None]:
    """Measure integrated LUFS, LRA, and True Peak dBFS via FFmpeg ebur128.

    出处: _skills/huajiao-studio/scripts/audio_engine.py::measure_ebu_loudness
    """
    proc = _run_ffmpeg(
        ["ffmpeg", "-hide_banner", "-nostats", "-i", str(audio_path), "-af", "ebur128=peak=true", "-f", "null", "-"],
        timeout=120,
    )
    stderr = proc.stderr or ""
    i_matches = re.findall(r"I:\s*(-?[\d\.]+)\s*LUFS", stderr)
    lra_matches = re.findall(r"LRA:\s*([\d\.]+)\s*LU", stderr)
    tp_matches = re.findall(r"Peak:\s*(-?[\d\.]+)\s*dBFS", stderr)
    return {
        "lufs": round(float(i_matches[-1]), 2) if i_matches else None,
        "lra": round(float(lra_matches[-1]), 2) if lra_matches else None,
        "true_peak_dbfs": round(float(tp_matches[-1]), 2) if tp_matches else None,
    }


def measure_voice_spectral_stats(wav_path: Path) -> dict[str, float]:
    """Measure P85 speech RMS, P15 noise floor, and 6-10kHz sibilance share.

    出处: _skills/huajiao-studio/scripts/audio_engine.py::measure_voice_spectral_stats
    """
    sr, x = read_wav_float(wav_path)
    hop = max(1, int(sr * 0.01))
    nf = len(x) // hop
    if nf < 2:
        return {"speech_p85_db": -20.0, "floor_p15_db": -60.0, "sibilance_share": 0.01}
    frames = x[: nf * hop].reshape(nf, hop)
    rms_db = 20.0 * np.log10(np.sqrt(np.mean(frames * frames, axis=1)) + 1e-12)
    p85 = float(np.percentile(rms_db, 85))
    p15 = float(np.percentile(rms_db, 15))

    active_idx = rms_db > (p85 - 18.0)
    if np.any(active_idx):
        active_sig = frames[active_idx].reshape(-1)
        spec = np.abs(np.fft.rfft(active_sig)) ** 2
        freqs = np.fft.rfftfreq(len(active_sig), 1.0 / sr)
        total_e = float(np.sum(spec)) + 1e-12
        sib_e = float(np.sum(spec[(freqs >= 6000.0) & (freqs <= 10000.0)]))
        sib_share = sib_e / total_e
    else:
        sib_share = 0.0

    return {
        "speech_p85_db": round(p85, 2),
        "floor_p15_db": round(p15, 2),
        "sibilance_share": round(sib_share, 4),
    }


# ---------------------------------------------------------------------------
# Step 5.1: 30fps CFR + 48kHz PCM Transcode
# ---------------------------------------------------------------------------

def transcode_cfr_master(
    media_path: Path,
    work_dir: Path,
    audio_cfg: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Transcode raw.mp4 to 30fps CFR MP4 (preserving original resolution) + 48kHz mono PCM WAV.

    出处: _skills/huajiao-studio/scripts/step5_record_ingest.py::transcode_cfr_master
    """
    cfg = audio_cfg or contract.locked_audio()
    target_fps = int(cfg["fps"])
    target_sr = int(cfg["sample_rate"])

    work_dir.mkdir(parents=True, exist_ok=True)
    raw_audio_48k = work_dir / "raw_audio_48k.wav"
    raw_cfr = work_dir / "raw_cfr.mp4"

    raw_probe = media.probe(media_path)
    if not raw_probe.get("has_audio"):
        raise M05AudioError(f"输入文件缺少音轨: {media_path}")

    # 1) 48kHz mono PCM WAV
    wav_cmd = [
        "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
        "-i", str(media_path), "-vn",
        "-ar", str(target_sr), "-ac", "1", "-c:a", "pcm_s16le",
        str(raw_audio_48k),
    ]
    proc = _run_ffmpeg(wav_cmd, timeout=300)
    if proc.returncode != 0 or not raw_audio_48k.exists():
        raise M05AudioError(f"48kHz PCM 提取失败: {proc.stderr[-500:]}")

    # 2) 30fps CFR MP4 preserving original resolution
    cfr_probe: dict[str, Any] | None = None
    cfr_path_out: Path | None = None
    if raw_probe.get("has_video"):
        vid_cmd = [
            "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
            "-i", str(media_path),
            "-fps_mode", "cfr",
            "-r", str(target_fps),
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p",
            "-ar", str(target_sr), "-ac", "1", "-c:a", "aac", "-b:a", "192k",
            "-movflags", "+faststart",
            str(raw_cfr),
        ]
        proc_v = _run_ffmpeg(vid_cmd, timeout=600)
        if proc_v.returncode != 0 or not raw_cfr.exists():
            raise M05AudioError(f"30fps CFR 转码失败: {proc_v.stderr[-500:]}")
        cfr_probe = media.probe(raw_cfr)
        cfr_path_out = raw_cfr

    wav_probe = media.probe(raw_audio_48k)
    return {
        "raw_cfr_path": cfr_path_out,
        "raw_audio_48k_path": raw_audio_48k,
        "raw_probe": raw_probe,
        "cfr_probe": cfr_probe,
        "wav_probe": wav_probe,
        "fps_locked": target_fps if cfr_path_out else None,
        "sample_rate": target_sr,
    }


# ---------------------------------------------------------------------------
# Step 5.4: Locked Audio Chain (Pre-stage + EQ + Two-Pass Linear Loudnorm)
# ---------------------------------------------------------------------------

def _build_two_pass_loudnorm_filter(
    in_wav: Path,
    target_lufs: float,
    tp: float = -1.2,
    lra: float = 6.0,
    prefix_filters: str = "",
) -> str:
    """Measure loudnorm stats in Pass 1 and return linear Two-Pass filter string.

    出处: _skills/huajiao-studio/scripts/audio_engine.py::_build_two_pass_loudnorm_filter
    """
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
            mi = m["input_i"]
            mtp = m["input_tp"]
            mlra = m["input_lra"]
            mth = m["input_thresh"]
            moff = m["target_offset"]
            if all(str(v).lower() not in ("-inf", "inf", "nan") for v in (mi, mtp, mlra, mth, moff)):
                ln2 = (
                    f"{base_ln}:measured_I={mi}:measured_TP={mtp}:"
                    f"measured_LRA={mlra}:measured_thresh={mth}:offset={moff}:linear=true"
                )
                return f"{prefix_filters},{ln2}" if prefix_filters else ln2
        except Exception:
            pass
    return f"{prefix_filters},{base_ln}" if prefix_filters else base_ln


def _eq_filters_from_locked(audio_cfg: dict[str, Any]) -> list[str]:
    """Build FFmpeg EQ filter strings strictly from locked_audio()['eq']."""
    eq_filters: list[str] = []
    for band in audio_cfg.get("eq") or []:
        freq = float(band["freq_hz"])
        gain = float(band["gain_db"])
        if freq < 500.0:
            q = 1.4
        elif freq <= 6000.0:
            q = 1.0
        else:
            q = 0.9
        eq_filters.append(f"equalizer=f={freq:g}:t=q:w={q}:g={gain:+.1f}")
    return eq_filters


def pre_stage_normalize_voice(
    raw_wav: Path,
    out_wav: Path,
    audio_cfg: dict[str, Any] | None = None,
) -> Path:
    """Bring raw microphone level to locked_audio()['voice_pre_lufs'] (-20.0 LUFS) via Two-Pass linear loudnorm.

    出处: _skills/huajiao-studio/scripts/audio_engine.py::pre_stage_normalize_voice
    """
    cfg = audio_cfg or contract.locked_audio()
    target_lufs = float(cfg["voice_pre_lufs"])
    target_sr = int(cfg["sample_rate"])
    out_wav.parent.mkdir(parents=True, exist_ok=True)
    ln_af = _build_two_pass_loudnorm_filter(raw_wav, target_lufs=target_lufs, tp=-2.0, lra=9.0)
    proc = _run_ffmpeg(
        [
            "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
            "-i", str(raw_wav),
            "-af", ln_af,
            "-ar", str(target_sr), "-ac", "1", "-c:a", "pcm_s16le",
            str(out_wav),
        ],
        timeout=240,
    )
    if proc.returncode != 0 or not out_wav.exists():
        raise M05AudioError(f"预标准化失败: {proc.stderr[-400:]}")
    return out_wav


def clean_voice_s3_chain(
    raw_wav: Path,
    out_wav: Path,
    audio_cfg: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Pre-stage (-20 LUFS) + adaptive afftdn + locked EQ + compressor (alimiter disabled per locked_audio).

    出处: _skills/huajiao-studio/scripts/audio_engine.py::clean_voice_s3_chain
    """
    cfg = audio_cfg or contract.locked_audio()
    target_sr = int(cfg["sample_rate"])
    out_wav.parent.mkdir(parents=True, exist_ok=True)
    pre_wav = out_wav.parent / f".{out_wav.stem}_pre20.wav"
    pre_stage_normalize_voice(raw_wav, pre_wav, audio_cfg=cfg)

    stats = measure_voice_spectral_stats(pre_wav)
    adaptive_nf = max(-60.0, min(-34.0, stats["floor_p15_db"] + 4.0))
    adaptive_nf = min(adaptive_nf, stats["speech_p85_db"] - 14.0)

    filters = [
        "highpass=f=90:poles=2",
        f"afftdn=nr=6:nf={adaptive_nf:.1f}:tn=1",
        *_eq_filters_from_locked(cfg),
        "deesser=i=0.15:m=0.35:f=0.45:s=o",
        "acompressor=threshold=-14dB:ratio=4.0:attack=4:release=50:knee=3",
        "acompressor=threshold=-21dB:ratio=2.2:attack=18:release=140:knee=6:makeup=2.0",
    ]
    # 严格遵守 locked_audio.json 的 alimiter 开关（默认 disabled，不挂 alimiter）
    if str(cfg.get("alimiter", "disabled")).lower() != "disabled":
        filters.append("alimiter=limit=0.89:attack=3:release=50:level=disabled")

    proc = _run_ffmpeg(
        [
            "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
            "-i", str(pre_wav),
            "-af", ",".join(filters),
            "-ar", str(target_sr), "-ac", "1", "-c:a", "pcm_s16le",
            str(out_wav),
        ],
        timeout=240,
    )
    pre_wav.unlink(missing_ok=True)
    if proc.returncode != 0 or not out_wav.exists():
        raise M05AudioError(f"人声音频链处理失败: {proc.stderr[-400:]}")

    post_stats = measure_voice_spectral_stats(out_wav)
    return {
        "out_wav": str(out_wav),
        "adaptive_nf_db": round(adaptive_nf, 2),
        "alimiter": str(cfg.get("alimiter", "disabled")),
        "pre_stats": stats,
        "post_stats": post_stats,
    }


def master_voice_loudnorm(
    clean_voice_wav: Path,
    out_wav: Path,
    exact_frames: int,
    audio_cfg: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Two-pass linear loudnorm to locked_audio()['loudnorm']['target_lufs'] (-15.5 LUFS), exact frame length.

    alimiter 保持关闭（locked_audio.alimiter == 'disabled'），且不加 BGM（BGM 由 M08 负责）。
    """
    cfg = audio_cfg or contract.locked_audio()
    target_sr = int(cfg["sample_rate"])
    target_fps = int(cfg["fps"])
    target_lufs = float(cfg["loudnorm"]["target_lufs"])
    samples_per_frame = target_sr // target_fps
    target_samples = exact_frames * samples_per_frame
    exact_dur = target_samples / float(target_sr)

    out_wav.parent.mkdir(parents=True, exist_ok=True)
    tmp_ln = out_wav.parent / f".{out_wav.stem}_ln.wav"

    ln_af = _build_two_pass_loudnorm_filter(
        clean_voice_wav,
        target_lufs=target_lufs,
        tp=-1.2,
        lra=6.0,
    )
    proc = _run_ffmpeg(
        [
            "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
            "-i", str(clean_voice_wav),
            "-af", ln_af,
            "-ar", str(target_sr), "-ac", "1", "-c:a", "pcm_s16le",
            str(tmp_ln),
        ],
        timeout=240,
    )
    if proc.returncode != 0 or not tmp_ln.exists():
        raise M05AudioError(f"两遍线性 loudnorm 失败: {proc.stderr[-400:]}")

    # 精确对齐采样点数 = exact_frames * (48000 / 30)，消除 loudnorm 内部重采样导致的几毫秒误差
    sr_out, x = read_wav_float(tmp_ln)
    tmp_ln.unlink(missing_ok=True)
    if len(x) > target_samples:
        x = x[:target_samples]
    elif len(x) < target_samples:
        x = np.pad(x, (0, target_samples - len(x)), mode="constant")
    write_wav_float(out_wav, sr_out, x, channels=1)

    meas = measure_ebu_loudness(out_wav)
    return {
        "out_wav": str(out_wav),
        "sample_rate": sr_out,
        "duration_s": round(exact_dur, 6),
        "measured_lufs": meas["lufs"],
        "measured_lra": meas["lra"],
        "measured_tp_dbfs": meas["true_peak_dbfs"],
    }


# ---------------------------------------------------------------------------
# Step 5.3: Dual-Threshold Waveform VAD + Word Boundary Snap + Zero-Drift Cut
# ---------------------------------------------------------------------------

def detect_waveform_vad_segments(
    wav_path: Path,
    frame_ms: float = 10.0,
    hop_ms: float = 5.0,
    hangover_ms: float = 55.0,
    min_speech_ms: float = 35.0,
    min_silence_ms: float = 120.0,
) -> dict[str, Any]:
    """Detect active speech intervals using broadband + 2-8kHz consonant hysteresis VAD.

    出处: _skills/huajiao-studio/scripts/audio_engine.py::detect_waveform_vad_segments
    """
    sr, x = read_wav_float(wav_path)
    total_dur = len(x) / max(1, sr)
    win_n = max(64, int(round(sr * frame_ms / 1000.0)))
    hop_n = max(32, int(round(sr * hop_ms / 1000.0)))
    if len(x) < win_n:
        return {
            "intervals": [(0.0, round(total_dur, 4))],
            "speech_p85_db": -20.0,
            "floor_p15_db": -60.0,
            "thr_enter_db": -39.0,
            "thr_hold_db": -43.0,
            "hop_s": hop_ms / 1000.0,
            "energy_db": np.array([-20.0]),
            "duration_s": total_dur,
        }

    n_frames = 1 + (len(x) - win_n) // hop_n
    idx = np.arange(win_n)[None, :] + (np.arange(n_frames) * hop_n)[:, None]
    frames = x[idx]
    rms_db = 20.0 * np.log10(np.sqrt(np.mean(frames * frames, axis=1)) + 1e-12)

    hann = np.hanning(win_n)[None, :]
    spec = np.abs(np.fft.rfft(frames * hann, axis=1)) ** 2
    freqs = np.fft.rfftfreq(win_n, 1.0 / sr)
    hi_mask = (freqs >= 2000.0) & (freqs <= 8000.0)
    hi_e = np.mean(spec[:, hi_mask], axis=1) / max(1.0, win_n)
    hi_db = 10.0 * np.log10(hi_e + 1e-12)

    speech_p85 = float(np.percentile(rms_db, 85))
    floor_p15 = float(np.percentile(rms_db, 15))
    hi_p85 = float(np.percentile(hi_db, 85))
    hi_p15 = float(np.percentile(hi_db, 15))

    if (speech_p85 - floor_p15) < 6.0:
        if speech_p85 > -45.0:
            return {
                "intervals": [(0.0, round(total_dur, 4))],
                "speech_p85_db": round(speech_p85, 2),
                "floor_p15_db": round(floor_p15, 2),
                "thr_enter_db": round(speech_p85 - 19.0, 2),
                "thr_hold_db": round(speech_p85 - 23.0, 2),
                "hop_s": hop_n / sr,
                "energy_db": rms_db,
                "duration_s": total_dur,
            }
        return {
            "intervals": [],
            "speech_p85_db": round(speech_p85, 2),
            "floor_p15_db": round(floor_p15, 2),
            "thr_enter_db": -45.0,
            "thr_hold_db": -48.0,
            "hop_s": hop_n / sr,
            "energy_db": rms_db,
            "duration_s": total_dur,
        }

    thr_enter = max(floor_p15 + 8.0, speech_p85 - 19.0)
    thr_hold = max(floor_p15 + 5.0, speech_p85 - 23.0)
    hi_hold = max(hi_p15 + 9.0, hi_p85 - 20.0)

    hang_frames = max(1, int(round(hangover_ms / hop_ms)))
    active = np.zeros(n_frames, dtype=bool)
    in_speech = False
    hang_left = 0

    for i in range(n_frames):
        above_enter = rms_db[i] >= thr_enter
        above_hold = (rms_db[i] >= thr_hold) or (hi_db[i] >= hi_hold)
        if not in_speech:
            if above_enter:
                in_speech = True
                hang_left = hang_frames
                active[i] = True
        else:
            if above_hold:
                hang_left = hang_frames
                active[i] = True
            elif hang_left > 0:
                hang_left -= 1
                active[i] = True
            else:
                in_speech = False

    raw_spans: list[tuple[float, float]] = []
    i = 0
    hop_s = hop_n / sr
    while i < n_frames:
        if active[i]:
            j = i
            while j < n_frames and active[j]:
                j += 1
            s_t = max(0.0, i * hop_s)
            e_t = min(total_dur, j * hop_s + (win_n / sr) * 0.5)
            raw_spans.append((s_t, e_t))
            i = j
        else:
            i += 1

    min_sil_s = min_silence_ms / 1000.0
    min_sp_s = min_speech_ms / 1000.0
    merged: list[tuple[float, float]] = []
    for s_t, e_t in raw_spans:
        if merged and (s_t - merged[-1][1]) < min_sil_s:
            merged[-1] = (merged[-1][0], max(merged[-1][1], e_t))
        else:
            merged.append((s_t, e_t))
    intervals = [(round(s_t, 4), round(e_t, 4)) for s_t, e_t in merged if (e_t - s_t) >= min_sp_s]

    return {
        "intervals": intervals or [(0.0, round(total_dur, 4))],
        "speech_p85_db": round(speech_p85, 2),
        "floor_p15_db": round(floor_p15, 2),
        "thr_enter_db": round(thr_enter, 2),
        "thr_hold_db": round(thr_hold, 2),
        "hop_s": hop_s,
        "energy_db": rms_db,
        "duration_s": total_dur,
    }


def extract_room_tone_sample(wav_path: Path, length_ms: float = 300.0) -> np.ndarray:
    """Extract the quietest real room-tone slice (~300ms) from the recording.

    出处: _skills/huajiao-studio/scripts/audio_engine.py::extract_room_tone_sample
    """
    sr, x = read_wav_float(wav_path)
    win = max(160, int(round(sr * length_ms / 1000.0)))
    if len(x) <= win:
        return x.copy() if len(x) else np.random.default_rng(42).normal(0.0, 1e-4, win)
    step = max(80, win // 4)
    best_rms = float("inf")
    best_start = 0
    for start in range(0, len(x) - win, step):
        seg = x[start : start + win]
        r = float(np.sqrt(np.mean(seg * seg)))
        if 1e-5 < r < best_rms:
            best_rms = r
            best_start = start
    if best_rms == float("inf"):
        return np.random.default_rng(6006).normal(0.0, 5e-4, win)
    return x[best_start : best_start + win].copy()


def _is_acoustic_valley(
    energy_db: np.ndarray,
    hop_s: float,
    t0: float,
    t1: float,
    thr_db: float,
    min_valley_s: float = 0.035,
) -> bool:
    if t1 <= t0 + min_valley_s * 0.5:
        return False
    i0 = max(0, int(math.floor(t0 / hop_s)))
    i1 = min(len(energy_db), int(math.ceil(t1 / hop_s)))
    if i1 <= i0:
        return False
    quiet_frames = energy_db[i0:i1] < thr_db
    best = 0
    cur = 0
    for q in quiet_frames:
        if q:
            cur += 1
            if cur > best:
                best = cur
        else:
            cur = 0
    return (best * hop_s) >= min_valley_s


def strip_leading_isolated_na(
    words: list[dict[str, Any]],
    *,
    vad: dict[str, Any] | None = None,
    enabled: bool = True,
    min_pause_before_s: float = 0.045,
    min_gap_after_s: float = 0.035,
    max_na_dur_s: float = 0.45,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    """仅在句首/停顿边界且后方有安全余量时切掉孤立口水词「那」，严禁切破正常词。"""
    if not words or not enabled:
        return list(words), [], {
            "enabled": bool(enabled),
            "stripped_count": 0,
            "timestamps": [],
            "protected_skipped_count": 0,
            "skipped_reasons": [],
        }

    energy_db = (vad or {}).get("energy_db")
    hop_s = float((vad or {}).get("hop_s") or 0.005)
    thr_hold = float((vad or {}).get("thr_hold_db") or -43.0)
    has_energy = isinstance(energy_db, np.ndarray) and len(energy_db) > 0

    kept: list[dict[str, Any]] = []
    excised: list[dict[str, Any]] = []
    timestamps: list[dict[str, Any]] = []
    skipped_reasons: list[dict[str, Any]] = []
    n = len(words)

    for idx, w in enumerate(words):
        raw_tok = str(w.get("word") or w.get("w") or "")
        tok = raw_tok.strip("，。！？、,.!?；;：: ")
        ws = float(w["start"])
        we = float(w["end"])
        dur = we - ws

        if tok in PROTECTED_NA_WORDS:
            skipped_reasons.append(
                {"word": tok, "start": round(ws, 4), "end": round(we, 4), "reason": "protected_compound_word"}
            )
            kept.append(w)
            continue

        if tok != "那":
            kept.append(w)
            continue

        prev_w = kept[-1] if kept else None
        next_w = words[idx + 1] if idx + 1 < n else None
        next2_w = words[idx + 2] if idx + 2 < n else None
        next_raw = str(next_w.get("word") or next_w.get("w") or "") if next_w else ""
        next_tok = next_raw.strip("，。！？、,.!?；;：: ")
        next2_raw = str(next2_w.get("word") or next2_w.get("w") or "") if next2_w else ""
        next2_tok = next2_raw.strip("，。！？、,.!?；;：: ")

        # 安全保护 1：紧跟正常词后缀（如「那」+「个/么/怕/里/样/些/边/种/儿/天/时」或双字「会儿/时候」），严禁切破
        if next_tok and (
            next_tok[0] in PROTECTED_NA_NEXT_CHARS
            or (next_tok + next2_tok)[:2] in PROTECTED_NA_NEXT_BIGRAMS
        ):
            skipped_reasons.append(
                {
                    "word": f"那+{next_tok}",
                    "start": round(ws, 4),
                    "end": round(we, 4),
                    "reason": "protected_next_char",
                }
            )
            kept.append(w)
            continue

        # 边界判定：句首 / 标点停顿 / 静默停顿边界
        prev_raw = str(prev_w.get("word") or prev_w.get("w") or "").rstrip() if prev_w else ""
        gap_before = (ws - float(prev_w["end"])) if prev_w is not None else 999.0
        is_boundary = (
            prev_w is None
            or prev_raw.endswith(SENTENCE_END_PUNCT)
            or prev_raw.endswith(CLAUSE_PAUSE_PUNCT)
            or gap_before >= min_pause_before_s
        )
        if not is_boundary:
            skipped_reasons.append(
                {"word": tok, "start": round(ws, 4), "end": round(we, 4), "reason": "not_sentence_or_pause_boundary"}
            )
            kept.append(w)
            continue

        # 时长安全上限：避免切掉与正文连读拉长的 token
        if dur > max_na_dur_s:
            skipped_reasons.append(
                {"word": tok, "start": round(ws, 4), "end": round(we, 4), "reason": "duration_too_long"}
            )
            kept.append(w)
            continue

        # 后方安全余量：时间间隙 / 声学谷底 / 强制对齐单字 token 边界（0.055s..max_na_dur_s）
        if next_w is None:
            right_safe = True
        else:
            gap_after = float(next_w["start"]) - we
            right_safe = gap_after >= min_gap_after_s
            if not right_safe and has_energy:
                right_safe = _is_acoustic_valley(
                    energy_db, hop_s, we - 0.010, float(next_w["start"]) + 0.010, thr_hold, min_valley_s=0.030
                )
            if not right_safe and gap_after >= -0.005 and 0.055 <= dur <= max_na_dur_s and len(tok) == 1:
                right_safe = True

        if not right_safe:
            skipped_reasons.append(
                {"word": tok, "start": round(ws, 4), "end": round(we, 4), "reason": "insufficient_trailing_margin"}
            )
            kept.append(w)
            continue

        item = {**w, "reason": "LEADING_ISOLATED_NA_EXCISED"}
        excised.append(item)
        timestamps.append(
            {
                "start": round(ws, 4),
                "end": round(we, 4),
                "dur_s": round(dur, 4),
                "next_word": next_tok,
            }
        )

    log = {
        "enabled": True,
        "stripped_count": len(excised),
        "timestamps": timestamps,
        "protected_skipped_count": len(skipped_reasons),
        "skipped_reasons": skipped_reasons,
    }
    return kept, excised, log


def snap_words_to_waveform_vad(
    words: list[dict[str, Any]],
    wav_path: Path,
    remove_isolated_fillers: bool = True,
    strip_leading_na: bool = True,
    onset_pad_s: float = 0.025,
    offset_pad_s: float = 0.035,
    min_filler_valley_s: float = 0.035,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    """Shrink Whisper-stretched word timestamps to true acoustic boundaries and excise isolated fillers.

    出处: _skills/huajiao-studio/scripts/audio_engine.py::snap_words_to_waveform_vad
    """
    if not words:
        return [], [], {
            "leading_na_cleanup": {
                "enabled": bool(strip_leading_na),
                "stripped_count": 0,
                "timestamps": [],
                "protected_skipped_count": 0,
                "skipped_reasons": [],
            }
        }

    vad = detect_waveform_vad_segments(wav_path, hangover_ms=20.0, min_silence_ms=35.0)
    intervals: list[tuple[float, float]] = vad["intervals"]
    energy_db: np.ndarray = vad["energy_db"]
    hop_s: float = vad["hop_s"]
    thr_hold: float = vad["thr_hold_db"]
    total_dur: float = vad["duration_s"]

    snapped_raw: list[dict[str, Any]] = []
    for w in words:
        ws = max(0.0, float(w["start"]))
        we = min(total_dur, max(ws + 0.02, float(w["end"])))
        overlaps: list[tuple[float, float]] = []
        for a_s, a_e in intervals:
            ov_s = max(ws, a_s)
            ov_e = min(we, a_e)
            if ov_e > ov_s + 0.015:
                overlaps.append((ov_s, ov_e))

        new_s, new_e = ws, we
        if overlaps:
            if len(overlaps) > 1:
                max_ov = max(oe - os_ for os_, oe in overlaps)
                filtered = [
                    (os_, oe) for os_, oe in overlaps
                    if (oe - os_) >= 0.045 or (oe - os_) >= 0.20 * max_ov
                ]
                if filtered:
                    overlaps = filtered
            real_s = overlaps[0][0]
            real_e = overlaps[-1][1]
            tok_clean = re.sub(r"\s+", "", str(w.get("word") or ""))
            if len(overlaps) > 1 and len(tok_clean) <= 2 and (we - ws) >= 0.35:
                real_s, real_e = overlaps[-1]
            if (real_s - ws) >= 0.06:
                new_s = max(ws, real_s - onset_pad_s)
            if (we - real_e) >= 0.06:
                new_e = min(we, real_e + offset_pad_s)
            if new_e <= new_s + 0.02:
                new_s, new_e = ws, we

        item = dict(w)
        item["orig_start"] = round(ws, 4)
        item["orig_end"] = round(we, 4)
        item["start"] = round(new_s, 4)
        item["end"] = round(new_e, 4)
        snapped_raw.append(item)

    # 先执行句首孤立「那」安全清理（独立开关与保护日志）
    after_na, excised_na, na_log = strip_leading_isolated_na(
        snapped_raw,
        vad=vad,
        enabled=strip_leading_na,
    )
    vad["leading_na_cleanup"] = na_log

    if not remove_isolated_fillers:
        return after_na, excised_na, vad

    kept: list[dict[str, Any]] = []
    dropped_fillers: list[dict[str, Any]] = list(excised_na)
    n = len(after_na)
    for idx, w in enumerate(after_na):
        tok = str(w.get("word") or "").strip("，。！？、,.!? ")
        ws, we = float(w["start"]), float(w["end"])
        prev_w = kept[-1] if kept else None
        next_w = after_na[idx + 1] if idx + 1 < n else None

        is_sentence_start = (
            prev_w is None
            or str(prev_w.get("word") or "").endswith(SENTENCE_END_PUNCT)
            or (ws - float(prev_w["end"])) >= 0.14
        )
        if tok in ISOLATED_FILLER_TOKENS and is_sentence_start and (we - ws) <= 0.45:
            left_ok = (prev_w is None) or _is_acoustic_valley(
                energy_db, hop_s, float(prev_w["end"]) - 0.01, ws + 0.015, thr_hold, min_filler_valley_s
            )
            right_ok = (next_w is None) or _is_acoustic_valley(
                energy_db, hop_s, we - 0.015, float(next_w["start"]) + 0.01, thr_hold, min_filler_valley_s
            )
            if left_ok and right_ok:
                dropped_fillers.append({**w, "reason": "ISOLATED_FILLER_EXCISED"})
                continue
        kept.append(w)

    return kept, dropped_fillers, vad


def _quantize_frame_floor(t: float, fps: int = 30) -> int:
    return max(0, int(math.floor(t * fps + 1e-6)))


def _quantize_frame_ceil(t: float, max_frames: int, fps: int = 30) -> int:
    return min(max_frames, max(1, int(math.ceil(t * fps - 1e-6))))


def _split_utterances_on_pauses(kept_utterances: list[dict[str, Any]], min_pause_cut: float) -> list[dict[str, Any]]:
    atomic_units: list[dict[str, Any]] = []
    for u in kept_utterances:
        words = u.get("words") or []
        if len(words) < 2:
            atomic_units.append(dict(u))
            continue
        cur_words, sub_groups = [words[0]], []
        for w in words[1:]:
            if float(w["start"]) - float(cur_words[-1]["end"]) >= min_pause_cut:
                sub_groups.append(cur_words)
                cur_words = [w]
            else:
                cur_words.append(w)
        sub_groups.append(cur_words)
        if len(sub_groups) == 1:
            atomic_units.append({**u, "start": float(cur_words[0]["start"]), "end": float(cur_words[-1]["end"])})
        else:
            for sg_idx, sg in enumerate(sub_groups):
                sub_text = "".join(str(x.get("word") or "") for x in sg)
                atomic_units.append({**u, "start": float(sg[0]["start"]), "end": float(sg[-1]["end"]), "words": sg, "text": sub_text or u.get("text", ""), "is_sub_split": sg_idx > 0})
    return atomic_units


def _carve_vad_silences(
    spans: list[dict[str, Any]],
    vad_intervals: list[tuple[float, float]],
    total_duration: float,
    intra_pad: float,
    fps_val: int,
) -> list[dict[str, Any]]:
    silences: list[tuple[float, float]] = []
    cur = 0.0
    for vs, ve in sorted(vad_intervals):
        if vs - cur >= 0.28:
            silences.append((cur, vs))
        cur = max(cur, ve)
    if total_duration - cur >= 0.28:
        silences.append((cur, total_duration))

    refined: list[dict[str, Any]] = []
    for sp in spans:
        sp_s, sp_e = float(sp["start"]), float(sp["end"])
        cut_sils = [(ss + intra_pad, se - intra_pad) for ss, se in silences if ss > sp_s + 0.12 and se < sp_e - 0.12 and (se - ss) >= 0.28]
        all_words = [w for ut in sp["utterances"] for w in (ut.get("words") or [])]
        valid_cuts = [(cs, ce) for cs, ce in cut_sils if ce > cs + 0.08 and not any(float(w["start"]) <= (cs + ce) * 0.5 <= float(w["end"]) for w in all_words)]
        if not valid_cuts:
            refined.append(sp)
            continue
        sub_cursor, end_f, pieces = int(sp["start_frame"]), int(sp["end_frame"]), []
        for cs, ce in valid_cuts:
            cf0, cf1 = _quantize_frame_ceil(cs, end_f, fps_val), _quantize_frame_floor(ce, fps_val)
            if cf0 - sub_cursor >= 4 and cf1 > cf0:
                pieces.append((sub_cursor, cf0))
                sub_cursor = cf1
        if end_f - sub_cursor >= 4:
            pieces.append((sub_cursor, end_f))
        if not pieces:
            refined.append(sp)
            continue
        for pf0, pf1 in pieces:
            ps, pe = pf0 / fps_val, pf1 / fps_val
            sub_utts = [ut for ut in sp["utterances"] if float(ut["end"]) > ps + 0.02 and float(ut["start"]) < pe - 0.02] or sp["utterances"][:1]
            refined.append({"start_frame": pf0, "end_frame": pf1, "start": round(ps, 6), "end": round(pe, 6), "utterances": sub_utts, "needs_reversal_pad": sp.get("needs_reversal_pad", False)})
    return refined


def build_frame_quantized_keep_spans(
    kept_utterances: list[dict[str, Any]],
    total_duration: float,
    vad_intervals: list[tuple[float, float]] | None = None,
    min_pause_cut: float = 0.22,
    intra_pad: float = 0.040,
    boundary_pad: float | None = None,
    reversal_pad: float | None = None,
    fps: int | None = None,
    excised_intervals: list[tuple[float, float]] | None = None,
) -> list[dict[str, Any]]:
    """Build 30fps integer-frame-quantized keep spans with locked sentence_pause_s (0.20s) breath pads."""
    cfg = contract.locked_audio()
    fps_val = int(fps or cfg["fps"])
    b_pad = float(boundary_pad if boundary_pad is not None else cfg["sentence_pause_s"])
    r_pad = float(reversal_pad if reversal_pad is not None else cfg["reversal_breath_pad_s"])
    if not kept_utterances:
        return []

    max_frames = max(1, int(round(total_duration * fps_val)))
    atomic_units = _split_utterances_on_pauses(kept_utterances, min_pause_cut)

    spans: list[dict[str, Any]] = []
    for idx, u in enumerate(atomic_units):
        u_s, u_e = max(0.0, float(u["start"])), min(total_duration, float(u["end"]))
        if u_e <= u_s + 0.02:
            continue
        is_rev = bool(u.get("is_reversal"))
        prev_text = str(atomic_units[idx - 1].get("text") or "") if idx > 0 else ""
        is_sent_boundary = idx > 0 and prev_text.rstrip().endswith(SENTENCE_END_PUNCT)
        lead_pad = r_pad * 0.55 if is_rev else (b_pad * 0.5 if is_sent_boundary else intra_pad)
        tail_pad = b_pad * 0.5 if str(u.get("text") or "").rstrip().endswith(SENTENCE_END_PUNCT) else intra_pad
        s_t, e_t = max(0.0, u_s - lead_pad), min(total_duration, u_e + tail_pad)
        if excised_intervals:
            for ex_s, ex_e in excised_intervals:
                if ex_e <= u_s + 0.02 and s_t < ex_e:
                    s_t = min(u_s, ex_e)
                if ex_s >= u_e - 0.02 and e_t > ex_s:
                    e_t = max(u_e, ex_s)
        f0 = _quantize_frame_floor(s_t, fps_val)
        f1 = max(min(max_frames, f0 + 4), _quantize_frame_ceil(e_t, max_frames, fps_val))

        if spans:
            prev_f1 = int(spans[-1]["end_frame"])
            prev_end_s, cur_start_s = prev_f1 / fps_val, f0 / fps_val
            crosses_excised = bool(excised_intervals and any(ex_s < cur_start_s + 0.01 and ex_e > prev_end_s - 0.01 for ex_s, ex_e in excised_intervals))
            if not crosses_excised and (f0 - prev_f1) / fps_val <= min_pause_cut:
                spans[-1]["end_frame"] = max(prev_f1, f1)
                spans[-1]["end"] = round(spans[-1]["end_frame"] / fps_val, 6)
                spans[-1]["utterances"].append(u)
                continue

        spans.append({"start_frame": f0, "end_frame": f1, "start": round(f0 / fps_val, 6), "end": round(f1 / fps_val, 6), "utterances": [u], "needs_reversal_pad": is_rev})

    return _carve_vad_silences(spans, vad_intervals, total_duration, intra_pad, fps_val) if (vad_intervals and spans) else spans


def assemble_zero_drift_clean_aroll(
    work_dir: Path,
    voice_cleaned_wav: Path,
    raw_cfr_mp4: Path | None,
    keep_spans: list[dict[str, Any]],
    audio_cfg: dict[str, Any] | None = None,
    crossfade_frames: int = 1,
) -> dict[str, Any]:
    """Assemble clean_voice.wav & clean_video_only.mp4 with EXACT 0-frame cumulative lip-sync drift.

    出处: _skills/huajiao-studio/scripts/audio_engine.py::assemble_zero_drift_clean_aroll
    """
    cfg = audio_cfg or contract.locked_audio()
    fps = int(cfg["fps"])
    target_sr = int(cfg["sample_rate"])
    tempo = float(cfg.get("tempo", 1.0))
    samples_per_frame = target_sr // fps

    if not keep_spans:
        raise M05AudioError("没有可保留的语音片段，无法组装粗剪")

    work_dir.mkdir(parents=True, exist_ok=True)
    clean_voice_wav = work_dir / "clean_voice.wav"
    clean_video_only = work_dir / "clean_video_only.mp4"

    sr, raw_samples = read_wav_float(voice_cleaned_wav)
    if sr != target_sr:
        raise M05AudioError(f"期望 {target_sr}Hz 音频，实际为 {sr}Hz")
    total_raw_frames = len(raw_samples) // samples_per_frame
    cf_frames = max(1, int(crossfade_frames))
    cf_samples = cf_frames * samples_per_frame

    u = np.linspace(0.0, 1.0, cf_samples, endpoint=False)
    fade_out = np.cos(0.5 * np.pi * u)
    fade_in = np.sin(0.5 * np.pi * u)

    room_tone = extract_room_tone_sample(voice_cleaned_wav, length_ms=300.0)

    norm_spans: list[dict[str, Any]] = []
    for sp in keep_spans:
        f0 = int(sp.get("start_frame", _quantize_frame_floor(float(sp["start"]), fps)))
        f1 = int(sp.get("end_frame", _quantize_frame_ceil(float(sp["end"]), total_raw_frames, fps)))
        f0 = max(0, min(total_raw_frames - 2, f0))
        f1 = max(f0 + 2, min(total_raw_frames, f1))
        if (f1 - f0) <= cf_frames + 1 and f1 + cf_frames <= total_raw_frames:
            f1 += cf_frames
        norm_spans.append({**sp, "start_frame": f0, "end_frame": f1, "start": f0 / fps, "end": f1 / fps})

    if norm_spans:
        last_sp = norm_spans[-1]
        lf0, lf1 = int(last_sp["start_frame"]), int(last_sp["end_frame"])
        seg_tail = raw_samples[lf0 * samples_per_frame : lf1 * samples_per_frame]
        if len(seg_tail) >= samples_per_frame * 8:
            frm_e = np.sqrt(np.mean(seg_tail.reshape(-1, samples_per_frame) ** 2, axis=1) + 1e-12)
            frm_db = 20.0 * np.log10(frm_e)
            tail_thr = max(-48.0, float(np.percentile(frm_db, 85)) - 20.0)
            voiced_idx = np.where(frm_db >= tail_thr)[0]
            if len(voiced_idx) > 0:
                new_len = min(len(frm_db), int(voiced_idx[-1]) + 4)
                if new_len >= max(4, cf_frames + 2) and (len(frm_db) - new_len) >= 4:
                    last_sp["end_frame"] = lf0 + new_len
                    last_sp["end"] = last_sp["end_frame"] / fps

    out_chunks: list[np.ndarray] = []
    video_frame_ranges: list[tuple[int, int]] = []
    span_out_start_frames: list[int] = []
    splice_out_frames: list[int] = []
    cur_out_frames = 0

    for idx, sp in enumerate(norm_spans):
        f0, f1 = int(sp["start_frame"]), int(sp["end_frame"])
        seg_audio = raw_samples[f0 * samples_per_frame : f1 * samples_per_frame].copy()
        seg_frames = f1 - f0

        if idx == 0:
            fi_n = min(int(sr * 0.008), len(seg_audio))
            seg_audio[:fi_n] *= np.linspace(0.0, 1.0, fi_n)
            out_chunks.append(seg_audio)
            video_frame_ranges.append((f0, f1))
            span_out_start_frames.append(0)
            cur_out_frames += seg_frames
        else:
            prev = out_chunks[-1]
            if len(prev) >= cf_samples and len(seg_audio) > cf_samples:
                prev[-cf_samples:] = prev[-cf_samples:] * fade_out + seg_audio[:cf_samples] * fade_in
                out_chunks.append(seg_audio[cf_samples:])
                video_frame_ranges.append((f0 + cf_frames, f1))
                splice_out_frames.append(max(0, cur_out_frames - cf_frames))
                span_out_start_frames.append(cur_out_frames - cf_frames)
                cur_out_frames += seg_frames - cf_frames
            else:
                out_chunks.append(seg_audio)
                video_frame_ranges.append((f0, f1))
                splice_out_frames.append(cur_out_frames)
                span_out_start_frames.append(cur_out_frames)
                cur_out_frames += seg_frames

    audio_1x = np.concatenate(out_chunks) if out_chunks else np.zeros(samples_per_frame * 2, dtype=np.float64)
    fo_n = min(int(sr * 0.010), len(audio_1x))
    if fo_n > 0:
        rt_tail = room_tone[:fo_n] if len(room_tone) >= fo_n else np.resize(room_tone, fo_n)
        ramp = np.linspace(1.0, 0.0, fo_n)
        audio_1x[-fo_n:] = audio_1x[-fo_n:] * ramp + rt_tail * (1.0 - ramp) * 0.25

    expected_1x_frames = sum(vf1 - vf0 for vf0, vf1 in video_frame_ranges)
    if len(audio_1x) != expected_1x_frames * samples_per_frame:
        raise M05AudioError(
            f"帧锁不一致: audio={len(audio_1x)} samples vs video={expected_1x_frames * samples_per_frame} samples"
        )

    write_wav_float(clean_voice_wav, sr, audio_1x, channels=1)
    clean_voice_dur = len(audio_1x) / float(sr)

    has_video = False
    if raw_cfr_mp4 is not None and raw_cfr_mp4.exists():
        v_parts: list[str] = []
        v_labels: list[str] = []
        for idx, (vf0, vf1) in enumerate(video_frame_ranges):
            v_parts.append(f"[0:v]trim=start_frame={vf0}:end_frame={vf1},setpts=PTS-STARTPTS[v{idx}]")
            v_labels.append(f"[v{idx}]")
        v_parts.append(f"{''.join(v_labels)}concat=n={len(video_frame_ranges)}:v=1:a=0,fps={fps}[vout]")

        fc_path = work_dir / ".clean_aroll_filter.txt"
        fc_path.write_text(";\n".join(v_parts), encoding="utf-8")
        proc_v = _run_ffmpeg(
            [
                "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
                "-i", str(raw_cfr_mp4),
                "-filter_complex_script", str(fc_path),
                "-map", "[vout]",
                "-fps_mode", "cfr", "-r", str(fps),
                "-t", f"{clean_voice_dur:.6f}",
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p",
                "-an",
                "-movflags", "+faststart",
                str(clean_video_only),
            ],
            timeout=600,
        )
        fc_path.unlink(missing_ok=True)
        if proc_v.returncode != 0 or not clean_video_only.exists():
            raise M05AudioError(f"零漂移视频粗剪组装失败: {proc_v.stderr[-400:]}")
        has_video = True

    # Re-project all kept words onto the post-cut timeline (monotonically clamped)
    mapped_words: list[dict[str, Any]] = []
    for idx, sp in enumerate(norm_spans):
        sp_start_s = float(sp["start"])
        sp_end_s = float(sp["end"])
        out_base_s = (span_out_start_frames[idx] / float(fps)) / tempo
        for u in sp["utterances"]:
            for w in u.get("words") or []:
                ws_raw = float(w["start"])
                we_raw = float(w["end"])
                if we_raw <= sp_start_s - 0.02 or ws_raw >= sp_end_s + 0.02:
                    continue
                ws = round(min(clean_voice_dur, out_base_s + max(0.0, ws_raw - sp_start_s) / tempo), 4)
                we = round(min(clean_voice_dur, out_base_s + max(0.0, we_raw - sp_start_s) / tempo), 4)
                if mapped_words and ws < mapped_words[-1]["start"]:
                    ws = mapped_words[-1]["start"]
                if we < ws:
                    we = ws
                mapped_words.append(
                    {
                        "w": str(w.get("word") or w.get("w") or "").strip(),
                        "start": ws,
                        "end": we,
                        "conf": round(float(w.get("prob", w.get("conf", 0.95))), 4),
                        "script_break_after": bool(w.get("script_break_after", False)),
                    }
                )

    mapped_words = [w for w in mapped_words if w["w"]]
    # Final monotonic guard
    for i in range(len(mapped_words)):
        mapped_words[i]["start"] = max(0.0, min(clean_voice_dur, mapped_words[i]["start"]))
        mapped_words[i]["end"] = max(mapped_words[i]["start"], min(clean_voice_dur, mapped_words[i]["end"]))
        if i > 0 and mapped_words[i]["start"] < mapped_words[i - 1]["start"]:
            mapped_words[i]["start"] = mapped_words[i - 1]["start"]
            if mapped_words[i]["end"] < mapped_words[i]["start"]:
                mapped_words[i]["end"] = mapped_words[i]["start"]

    audio_1x_dur = len(audio_1x) / float(sr)
    video_1x_dur = expected_1x_frames / float(fps)
    drift_ms = round(abs(audio_1x_dur - video_1x_dur) * 1000.0, 3)

    return {
        "clean_voice_wav": clean_voice_wav,
        "clean_video_only": clean_video_only if has_video else None,
        "total_duration_s": round(clean_voice_dur, 6),
        "video_frames": expected_1x_frames,
        "cuts_count": max(0, len(norm_spans) - 1),
        "splice_times_s": [round(f / float(fps), 4) for f in splice_out_frames],
        "cumulative_av_drift_ms": drift_ms,
        "mapped_words": mapped_words,
    }


def mux_cut_video_and_audio(
    clean_video_only: Path,
    audio_master_wav: Path,
    out_cut_mp4: Path,
    exact_frames: int,
    audio_cfg: dict[str, Any] | None = None,
) -> Path:
    """Mux frame-exact 30fps CFR video with mastered 48kHz audio into cut/cut.mp4."""
    cfg = audio_cfg or contract.locked_audio()
    fps = int(cfg["fps"])
    target_sr = int(cfg["sample_rate"])
    exact_dur = exact_frames / float(fps)
    out_cut_mp4.parent.mkdir(parents=True, exist_ok=True)

    proc = _run_ffmpeg(
        [
            "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
            "-i", str(clean_video_only),
            "-i", str(audio_master_wav),
            "-map", "0:v:0", "-map", "1:a:0",
            "-c:v", "copy",
            "-c:a", "aac", "-b:a", "192k", "-ar", str(target_sr),
            "-t", f"{exact_dur:.6f}",
            "-movflags", "+faststart",
            str(out_cut_mp4),
        ],
        timeout=300,
    )
    if proc.returncode != 0 or not out_cut_mp4.exists():
        raise M05AudioError(f"封装 cut.mp4 失败: {proc.stderr[-400:]}")
    return out_cut_mp4
