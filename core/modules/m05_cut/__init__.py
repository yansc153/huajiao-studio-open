"""M05 音频与粗剪：将 raw.mp4 处理为 30fps 恒定帧率粗剪、锁定音频链母带、逐字时间戳与人脸轨迹。

接口见 contracts/INTERFACE.md：
    run(ep: Path, opts: dict) -> dict
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from shared import contract, media

from . import audio, face, transcript


def _ensure_duration_ratio(
    kept_utterances: list[dict[str, Any]],
    all_utterances: list[dict[str, Any]],
    raw_duration: float,
    vad_intervals: list[tuple[float, float]] | None,
    sentence_pause_s: float,
    excised_intervals: list[tuple[float, float]] | None = None,
) -> list[dict[str, Any]]:
    """Build frame-quantized keep spans and guard against over-cutting (<55% of raw) or under-cutting (>98%)."""
    spans = audio.build_frame_quantized_keep_spans(
        kept_utterances,
        total_duration=raw_duration,
        vad_intervals=vad_intervals,
        min_pause_cut=0.22,
        boundary_pad=sentence_pause_s,
        excised_intervals=excised_intervals,
    )
    kept_dur = sum(float(s["end"]) - float(s["start"]) for s in spans)

    # 若误删过多（< 55%），退回保留全部 utterance 并放宽停顿阈值
    if kept_dur < 0.55 * raw_duration and all_utterances:
        spans = audio.build_frame_quantized_keep_spans(
            all_utterances,
            total_duration=raw_duration,
            vad_intervals=None,
            min_pause_cut=0.45,
            boundary_pad=sentence_pause_s,
            excised_intervals=excised_intervals,
        )
        kept_dur = sum(float(s["end"]) - float(s["start"]) for s in spans)

    # 若剪得太少（> 98%），收紧停顿切割阈值并修剪首尾气口
    if kept_dur > 0.98 * raw_duration and kept_utterances:
        tighter = audio.build_frame_quantized_keep_spans(
            kept_utterances,
            total_duration=raw_duration,
            vad_intervals=vad_intervals,
            min_pause_cut=0.14,
            intra_pad=0.025,
            boundary_pad=min(0.14, sentence_pause_s),
            excised_intervals=excised_intervals,
        )
        t_dur = sum(float(s["end"]) - float(s["start"]) for s in tighter)
        if 0.55 * raw_duration <= t_dur <= 0.98 * raw_duration:
            spans = tighter
    return spans


def run(ep: Path, opts: dict[str, Any] | None = None) -> dict[str, Any]:
    """执行 M05 原子步 5.1–5.5，产出 cut/cut.mp4、cut/audio_master.wav、cut/words.json、cut/face_track.json。"""
    ep = Path(ep).resolve()
    opts = opts or {}
    audio_cfg = contract.locked_audio()
    work = contract.work_dir(ep, "m05")

    raw_mp4 = contract.ep_path(ep, "raw")
    if not raw_mp4.exists():
        raise FileNotFoundError(f"缺少上游原片: {raw_mp4}")

    script_path = contract.ep_path(ep, "script")
    script_text = script_path.read_text(encoding="utf-8") if script_path.exists() else ""
    script_clauses = transcript.parse_script_lines(script_text) if script_text else []

    # 5.1 转码：30fps 恒定帧率（保留原分辨率）+ 48kHz PCM WAV
    tc = audio.transcode_cfr_master(raw_mp4, work, audio_cfg=audio_cfg)
    raw_cfr_mp4: Path | None = tc["raw_cfr_path"]
    raw_audio_48k: Path = tc["raw_audio_48k_path"]
    raw_duration = float(tc["raw_probe"]["duration"])

    # 5.4a 预标准化 + 降噪 + 锁定 EQ + 压缩（alimiter 按 locked_audio 关闭）
    voice_cleaned_wav = work / "voice_cleaned.wav"
    clean_info = audio.clean_voice_s3_chain(raw_audio_48k, voice_cleaned_wav, audio_cfg=audio_cfg)

    # 5.2 逐字时间戳（mlx_whisper 优先，子进程隔离防 Metal SIGABRT）+ 02_script.md 校字
    use_mlx = str(opts.get("use_mlx", "true")).lower() not in ("0", "false", "no")
    mock_words = Path(opts["mock_words"]) if opts.get("mock_words") else None
    raw_words, asr_meta = transcript.transcribe_words(
        voice_cleaned_wav,
        script_clauses=script_clauses,
        use_mlx=use_mlx,
        mock_words_path=mock_words,
    )
    # 5.3a 波形谷底回缩 + 句首孤立「那」安全清理 + 孤立口水词切除 + 幻觉过滤 + 定稿校字 + 口误重说去重
    strip_leading_na = str(opts.get("strip_leading_na", "1")).strip().lower() not in ("0", "false", "no", "off")
    snapped_words, dropped_fillers, vad_info = audio.snap_words_to_waveform_vad(
        raw_words,
        voice_cleaned_wav,
        remove_isolated_fillers=True,
        strip_leading_na=strip_leading_na,
    )
    leading_na_cleanup = vad_info.get("leading_na_cleanup") or {
        "enabled": strip_leading_na,
        "stripped_count": 0,
        "timestamps": [],
        "protected_skipped_count": 0,
        "skipped_reasons": [],
    }
    excised_intervals = [
        (float(d["start"]), float(d["end"]))
        for d in dropped_fillers
        if d.get("reason") == "LEADING_ISOLATED_NA_EXCISED"
    ]
    clean_words, stripped_words = transcript.strip_hallucinations(snapped_words, audio_path=voice_cleaned_wav)
    corrected_words = transcript.correct_words_with_script(clean_words, script_clauses)

    sentence_pause_s = float(audio_cfg["sentence_pause_s"])
    utterances = transcript.segment_words_into_utterances(
        corrected_words, script_clauses=script_clauses, pause_split_s=sentence_pause_s
    )
    kept_utterances, dropped_retakes = transcript.deduplicate_retakes(utterances)
    if not kept_utterances:
        kept_utterances = utterances

    # 5.3b 30fps 整数帧量化保留区间 + 零漂移粗剪组装
    keep_spans = _ensure_duration_ratio(
        kept_utterances=kept_utterances,
        all_utterances=utterances,
        raw_duration=raw_duration,
        vad_intervals=vad_info.get("intervals"),
        sentence_pause_s=sentence_pause_s,
        excised_intervals=excised_intervals,
    )
    aroll = audio.assemble_zero_drift_clean_aroll(
        work_dir=work,
        voice_cleaned_wav=voice_cleaned_wav,
        raw_cfr_mp4=raw_cfr_mp4,
        keep_spans=keep_spans,
        audio_cfg=audio_cfg,
    )

    # 5.4b 两遍线性 loudnorm 到 locked_audio.loudnorm.target_lufs (-15.5 LUFS)，精确帧长对齐
    audio_master_path = contract.ep_path(ep, "audio_master")
    master_info = audio.master_voice_loudnorm(
        clean_voice_wav=aroll["clean_voice_wav"],
        out_wav=audio_master_path,
        exact_frames=int(aroll["video_frames"]),
        audio_cfg=audio_cfg,
    )

    # 封装 cut/cut.mp4（30fps CFR 视频 + 48kHz 成品音轨，等长误差 <= 1 帧）
    cut_video_path = contract.ep_path(ep, "cut_video")
    if aroll["clean_video_only"] is None:
        raise audio.M05AudioError("原片缺少视频流，无法产出 cut/cut.mp4")
    audio.mux_cut_video_and_audio(
        clean_video_only=aroll["clean_video_only"],
        audio_master_wav=audio_master_path,
        out_cut_mp4=cut_video_path,
        exact_frames=int(aroll["video_frames"]),
        audio_cfg=audio_cfg,
    )

    cut_probe = media.probe(cut_video_path)
    cut_dur = round(float(cut_probe["duration"]), 4)

    # 组装 cut/words.json（单调递增、压缩死气口、分句 C01..、重音 >= 3 处）
    cut_words: list[dict[str, Any]] = []
    for w in aroll["mapped_words"]:
        ws = max(0.0, min(cut_dur, float(w["start"])))
        we = max(ws, min(cut_dur, float(w["end"])))
        if cut_words and ws < cut_words[-1]["start"]:
            ws = cut_words[-1]["start"]
            we = max(ws, we)
        cut_words.append(
            {
                "w": w["w"],
                "start": round(ws, 4),
                "end": round(we, 4),
                "conf": round(float(w.get("conf", 0.95)), 4),
                "_script_break_after": bool(w.get("script_break_after", False)),
            }
        )

    sentences = transcript.build_sentences(
        [{"w": x["w"], "start": x["start"], "end": x["end"], "script_break_after": x["_script_break_after"]} for x in cut_words],
        duration_s=cut_dur,
        pause_threshold_s=sentence_pause_s,
    )
    emphasis = transcript.detect_emphasis(audio_master_path, cut_words, sentences, min_count=3)

    words_payload: dict[str, Any] = {
        "schema": "words.v8",
        "duration_s": cut_dur,
        "fps": int(audio_cfg["fps"]),
        "words": [{"w": x["w"], "start": x["start"], "end": x["end"], "conf": x["conf"]} for x in cut_words],
        "sentences": sentences,
        "emphasis": emphasis,
    }
    if asr_meta.get("degraded"):
        words_payload["degraded"] = asr_meta
    contract.write(ep, "words", words_payload)

    # 5.5 人脸轨迹：对 cut.mp4 每秒至少采 2 个点（Apple Vision 优先，不可用时退到 cv2）
    use_vision = str(opts.get("use_vision", "true")).lower() not in ("0", "false", "no")
    face_payload = face.track_faces_on_video(cut_video_path, sample_hz=2.0, use_vision=use_vision)
    contract.write(ep, "face_track", face_payload)

    # 保存诊断元数据到 work/m05/m05_meta.json
    meta = {
        "raw_duration_s": round(raw_duration, 4),
        "cut_duration_s": cut_dur,
        "duration_ratio": round(cut_dur / max(0.01, raw_duration), 4),
        "cuts_count": aroll["cuts_count"],
        "cumulative_av_drift_ms": aroll["cumulative_av_drift_ms"],
        "measured_lufs": master_info["measured_lufs"],
        "clean_chain": {"adaptive_nf_db": clean_info["adaptive_nf_db"], "alimiter": clean_info["alimiter"]},
        "asr": asr_meta,
        "dropped_fillers_count": len(dropped_fillers),
        "leading_na_cleanup": leading_na_cleanup,
        "stripped_hallucinations_count": len(stripped_words),
        "dropped_retakes_count": len(dropped_retakes),
        "words_count": len(cut_words),
        "sentences_count": len(sentences),
        "emphasis_count": len(emphasis),
        "face_detector": face_payload.get("detector"),
        "face_samples_count": len(face_payload["samples"]),
    }
    (work / "m05_meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    return meta
