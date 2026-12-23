"""M08 轻音效 A/B 开关模块（--opt sfx_ab=1，默认严格关闭 enable_sfx: false）。

硬约束：
1. 默认锁死 enable_sfx=false，绝不改动既有锁定音频链。
2. 开启 --opt sfx_ab=1 时，使用本地纯 NumPy 合成的轻柔低电平、零杂音短音效（click / ding / pop），
   峰值严格压控 <= -18.0 dBFS，仅打在 micro_events 关键高亮切换与数字章节牌入点。
3. 片尾最后 20.0 秒强制 0 音效，回归真诚口播收口。
4. 产出 sfx_ab_events.json 触发日志表（时间点、类型、关联事件、电平、尾 20s 校验结果）。
"""
from __future__ import annotations

import json
import math
import wave
from pathlib import Path
from typing import Any

import numpy as np

SFX_TAIL_SILENCE_S: float = 20.0
SFX_PEAK_CEILING_DBFS: float = -18.0
SFX_MIN_GAP_S: float = 0.45

_DEFAULT_LEVEL_DBFS: dict[str, float] = {
    "click": -21.0,
    "ding": -19.5,
    "pop": -20.5,
}

_EVENT_SFX_MAP: dict[str, tuple[str, int]] = {
    "chapter_slate": ("ding", 10),
    "card_reveal": ("pop", 7),
    "roi_zoom": ("pop", 6),
    "highlight_line": ("click", 5),
    "cursor_move": ("click", 3),
}


def synthesize_sfx_waveform(
    kind: str,
    *,
    sr: int = 48000,
    peak_dbfs: float | None = None,
) -> tuple[np.ndarray, float]:
    """本地合成零杂音轻柔短音效（click / ding / pop），峰值严格压控 <= -18.0 dBFS。"""
    k = str(kind or "click").strip().lower()
    if k not in _DEFAULT_LEVEL_DBFS:
        k = "click"
    target_db = min(SFX_PEAK_CEILING_DBFS, float(peak_dbfs if peak_dbfs is not None else _DEFAULT_LEVEL_DBFS[k]))
    target_amp = 10.0 ** (target_db / 20.0)

    if k == "ding":
        dur_s = 0.160
        n = max(64, int(round(sr * dur_s)))
        t = np.arange(n, dtype=np.float64) / float(sr)
        atk = np.minimum(1.0, t / 0.006)
        dec = np.exp(-22.0 * t)
        sig = (0.72 * np.sin(2.0 * math.pi * 880.0 * t) + 0.28 * np.sin(2.0 * math.pi * 1320.0 * t)) * atk * dec
    elif k == "pop":
        dur_s = 0.055
        n = max(64, int(round(sr * dur_s)))
        t = np.arange(n, dtype=np.float64) / float(sr)
        # 柔和上扫气泡音（320Hz -> 540Hz）+ 汉宁包络，零爆音
        phase = 2.0 * math.pi * (320.0 * t + 2000.0 * t * t)
        env = np.sin(math.pi * (t / dur_s)) ** 1.4
        sig = np.sin(phase) * env
    else:
        # click: 极轻柔阻尼按键触感（38ms）
        dur_s = 0.038
        n = max(64, int(round(sr * dur_s)))
        t = np.arange(n, dtype=np.float64) / float(sr)
        atk = np.minimum(1.0, t / 0.0025)
        dec = np.exp(-95.0 * t)
        sig = (0.68 * np.sin(2.0 * math.pi * 1750.0 * t) + 0.32 * np.sin(2.0 * math.pi * 3100.0 * t)) * atk * dec

    # 首尾 2ms 柔和归零，彻底杜绝零阶跳变爆音
    fade_n = min(n // 4, max(8, int(round(sr * 0.002))))
    sig[:fade_n] *= np.linspace(0.0, 1.0, fade_n)
    sig[-fade_n:] *= np.linspace(1.0, 0.0, fade_n)

    cur_peak = float(np.max(np.abs(sig))) + 1e-12
    sig = sig * (target_amp / cur_peak)
    actual_db = round(20.0 * math.log10(float(np.max(np.abs(sig))) + 1e-12), 2)
    return sig, actual_db


def plan_sfx_ab_events(
    segments: list[dict[str, Any]],
    duration_s: float,
    *,
    enabled: bool = False,
    tail_silence_s: float = SFX_TAIL_SILENCE_S,
) -> dict[str, Any]:
    """根据 EDL micro_events 与 chapter_slate 规划轻音效触发日志，强制片尾最后 20.0 秒 0 音效。"""
    dur = max(0.0, float(duration_s))
    tail_s = max(0.0, float(tail_silence_s))
    tail_cutoff_s = round(max(0.0, dur - tail_s), 4)

    if not enabled:
        return {
            "schema": "sfx_ab_events.v1",
            "enabled": False,
            "enable_sfx_default": False,
            "duration_s": round(dur, 4),
            "peak_ceiling_dbfs": SFX_PEAK_CEILING_DBFS,
            "tail_silence_s": tail_s,
            "tail_cutoff_s": tail_cutoff_s,
            "events_count": 0,
            "suppressed_tail_count": 0,
            "tail_20s_sfx_count": 0,
            "tail_20s_clean": True,
            "events": [],
        }

    candidates: list[dict[str, Any]] = []
    for seg in segments:
        idx = int(seg.get("idx", 0))
        seg_start = float(seg.get("start", 0.0))
        seg_end = float(seg.get("end", seg_start))

        # 1. 数字章节牌入点 -> ding
        slate = seg.get("chapter_slate")
        if isinstance(slate, dict) and slate.get("number"):
            sfx_kind, prio = _EVENT_SFX_MAP["chapter_slate"]
            candidates.append(
                {
                    "t_s": round(seg_start, 4),
                    "type": sfx_kind,
                    "source": "chapter_slate",
                    "seg_idx": idx,
                    "detail": f"chapter_{slate.get('number')}:{slate.get('title', '')}",
                    "peak_dbfs": _DEFAULT_LEVEL_DBFS[sfx_kind],
                    "_prio": prio,
                }
            )

        # 2. micro_events 关键高亮切换 -> click / pop
        for ev in seg.get("micro_events") or []:
            if not isinstance(ev, dict):
                continue
            ev_type = str(ev.get("type") or "").strip()
            if ev_type not in _EVENT_SFX_MAP:
                continue
            t_abs = seg_start + float(ev.get("t_rel", 0.0))
            if t_abs < seg_start - 0.01 or t_abs > seg_end + 0.01:
                continue
            sfx_kind, prio = _EVENT_SFX_MAP[ev_type]
            candidates.append(
                {
                    "t_s": round(t_abs, 4),
                    "type": sfx_kind,
                    "source": f"micro_event:{ev_type}",
                    "seg_idx": idx,
                    "detail": str(ev.get("label") or ev_type),
                    "peak_dbfs": _DEFAULT_LEVEL_DBFS[sfx_kind],
                    "_prio": prio,
                }
            )

    candidates.sort(key=lambda c: (c["t_s"], -c["_prio"]))

    # 强制片尾最后 20.0 秒（含 0.20s 尾音安全余量）0 音效，同时按 0.45s 最小间隔去重
    selected: list[dict[str, Any]] = []
    suppressed_tail = 0
    for cand in candidates:
        t_s = float(cand["t_s"])
        # 任何会触及尾 20.0s 静默区的触发点一律强清零
        if t_s >= (tail_cutoff_s - 0.20) or tail_cutoff_s <= 0.0:
            suppressed_tail += 1
            continue
        if selected and (t_s - float(selected[-1]["t_s"])) < SFX_MIN_GAP_S:
            if cand["_prio"] > selected[-1]["_prio"]:
                selected[-1] = cand
            continue
        selected.append(cand)

    events_out = [
        {
            "t_s": ev["t_s"],
            "type": ev["type"],
            "source": ev["source"],
            "seg_idx": ev["seg_idx"],
            "detail": ev["detail"],
            "peak_dbfs": round(min(SFX_PEAK_CEILING_DBFS, float(ev["peak_dbfs"])), 2),
        }
        for ev in selected
    ]
    tail_hits = sum(1 for ev in events_out if float(ev["t_s"]) >= tail_cutoff_s)

    return {
        "schema": "sfx_ab_events.v1",
        "enabled": True,
        "enable_sfx_default": False,
        "duration_s": round(dur, 4),
        "peak_ceiling_dbfs": SFX_PEAK_CEILING_DBFS,
        "tail_silence_s": tail_s,
        "tail_cutoff_s": tail_cutoff_s,
        "events_count": len(events_out),
        "suppressed_tail_count": suppressed_tail,
        "tail_20s_sfx_count": tail_hits,
        "tail_20s_clean": tail_hits == 0,
        "events": events_out,
    }


def write_sfx_ab_events_log(sfx_plan: dict[str, Any], out_path: Path) -> Path:
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(sfx_plan, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return out_path


def overlay_sfx_ab_on_wav(
    master_wav: Path,
    out_wav: Path,
    sfx_plan: dict[str, Any],
) -> dict[str, Any]:
    """将 sfx_plan 中的轻柔低电平短音效叠加到 16-bit PCM WAV 上，严格保证尾 20s 零修改与峰值压控。"""
    master_wav = Path(master_wav)
    out_wav = Path(out_wav)
    events = sfx_plan.get("events") or []
    if not sfx_plan.get("enabled") or not events:
        if master_wav.resolve() != out_wav.resolve():
            out_wav.parent.mkdir(parents=True, exist_ok=True)
            out_wav.write_bytes(master_wav.read_bytes())
        return {"applied_count": 0, "max_sfx_peak_dbfs": None, "out_wav": str(out_wav)}

    with wave.open(str(master_wav), "rb") as wf:
        nch = wf.getnchannels()
        sw = wf.getsampwidth()
        sr = wf.getframerate()
        nframes = wf.getnframes()
        raw = wf.readframes(nframes)
    if sw != 2:
        raise RuntimeError(f"SFX A/B 混音仅支持 16-bit PCM WAV，实际={sw * 8}-bit")

    arr = np.frombuffer(raw, dtype=np.int16).astype(np.float64) / 32768.0
    if nch > 1:
        arr = arr.reshape(-1, nch)
    else:
        arr = arr[:, None]

    total_samples = arr.shape[0]
    tail_cutoff_s = float(sfx_plan.get("tail_cutoff_s", max(0.0, total_samples / float(sr) - SFX_TAIL_SILENCE_S)))
    max_allowed_sample = max(0, min(total_samples, int(math.floor(tail_cutoff_s * sr))))

    wf_cache: dict[tuple[str, float], tuple[np.ndarray, float]] = {}
    applied = 0
    max_peak_db = -120.0
    for ev in events:
        k = str(ev.get("type") or "click")
        db = min(SFX_PEAK_CEILING_DBFS, float(ev.get("peak_dbfs", -20.0)))
        if (k, db) not in wf_cache:
            wf_cache[(k, db)] = synthesize_sfx_waveform(k, sr=sr, peak_dbfs=db)
        sig, actual_db = wf_cache[(k, db)]
        i0 = int(round(float(ev["t_s"]) * sr))
        i1 = i0 + len(sig)
        # 严格禁止尾 20s 任何采样被写入音效
        if i0 < 0 or i1 > max_allowed_sample:
            continue
        arr[i0:i1, :] += sig[:, None]
        applied += 1
        max_peak_db = max(max_peak_db, actual_db)

    clipped = np.clip(arr, -1.0, 32767.0 / 32768.0)
    i16 = np.round(clipped * 32767.0).astype(np.int16)
    out_wav.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(out_wav), "wb") as wf:
        wf.setnchannels(nch)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(i16.tobytes())

    return {
        "applied_count": applied,
        "max_sfx_peak_dbfs": round(max_peak_db, 2) if applied else None,
        "out_wav": str(out_wav),
    }
