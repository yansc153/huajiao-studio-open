"""M05 逐字转写、定稿校字、口误去重、分句与语气重音检测。

旧代码出处说明：
  - transcribe_words_mlx / _offline_energy_align_words / strip_hallucinations_and_normalize:
    搬自 _skills/huajiao-studio/scripts/step6_postedit.py 同名函数
    （改良：mlx_whisper 在子进程中调用，防止无 Metal 沙箱环境 SIGABRT 杀掉主进程，并记录降级说明）
  - segment_words_into_utterances / deduplicate_retakes / text_similarity / _clause_match_score:
    搬自 _skills/huajiao-studio/scripts/step6_postedit.py 同名函数
"""
from __future__ import annotations

import json
import math
import re
import subprocess
import sys
import tempfile
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

import numpy as np

from .audio import detect_waveform_vad_segments, read_wav_float

HALLUCINATION_EXACT = {
    "ps", "p.s.", "字幕", "字幕组", "谢谢观看", "感谢观看",
    "请不吝点赞", "订阅频道", "amara", "mbc", "subtitles", "benefic",
}
HALLUCINATION_SUBSTRINGS = (
    "不吝点赞", "支持明镜", "点点栏", "转发打赏", "订阅转发", "订阅频道", "请不吝",
)
LEADING_FILLERS = {"呃", "嗯", "啊", "唔", "哎", "那个"}
SENTENCE_END_CHARS = set("。！？!?")


def _tokenize_zh_en(text: str) -> list[str]:
    return re.findall(r"[A-Za-z0-9_.\-%]+|[\u4e00-\u9fff]", text)


def _norm_for_sim(text: str) -> str:
    return re.sub(r"[\s，。！？、,.!?:：;；\"'（）()\[\]\-—]+", "", text).lower()


def text_similarity(a: str, b: str) -> float:
    na, nb = _norm_for_sim(a), _norm_for_sim(b)
    if not na or not nb:
        return 0.0
    if na == nb:
        return 1.0
    return SequenceMatcher(None, na, nb).ratio()


def _join_word_tokens(words: list[dict[str, Any]], key: str = "word") -> str:
    raw_text = ""
    for w in words:
        tok = str(w.get(key) or "")
        if not tok:
            continue
        if raw_text and re.match(r"[A-Za-z0-9]", raw_text[-1]) and re.match(r"[A-Za-z0-9]", tok[0]):
            raw_text += " " + tok
        else:
            raw_text += tok
    return raw_text


def parse_script_lines(script_text: str) -> list[dict[str, Any]]:
    """Parse 02_script.md into clean clause dicts (skipping markdown headers)."""
    clauses: list[dict[str, Any]] = []
    for raw_ln in script_text.splitlines():
        ln = raw_ln.strip()
        if not ln or ln.startswith("#") or ln.startswith(">"):
            continue
        parts = [p.strip() for p in re.split(r"(?<=[。！？!?])", ln) if p.strip()]
        for p in parts:
            if not _tokenize_zh_en(p):
                continue
            clauses.append({"clause_id": f"C{len(clauses) + 1:02d}", "text": p})
    return clauses


def _run_mlx_whisper_subprocess(
    audio_path: Path,
    mlx_model: str = "mlx-community/whisper-large-v3-turbo",
    timeout: int = 900,
) -> tuple[list[dict[str, Any]] | None, str]:
    """Run mlx_whisper in an isolated subprocess so Metal SIGABRT in headless sandboxes cannot crash caller."""
    with tempfile.NamedTemporaryFile(prefix="m05_mlx_", suffix=".json", delete=False) as tf:
        out_json = Path(tf.name)
    helper = (
        "import json, re, sys\n"
        "import mlx_whisper\n"
        "audio_path, model_name, out_path = sys.argv[1], sys.argv[2], sys.argv[3]\n"
        "res = mlx_whisper.transcribe(audio_path, path_or_hf_repo=model_name, word_timestamps=True, language='zh')\n"
        "words = []\n"
        "for seg in res.get('segments') or []:\n"
        "    for w in seg.get('words') or []:\n"
        "        raw_w = str(w.get('word') or '')\n"
        "        tok = raw_w.strip()\n"
        "        if not tok:\n"
        "            continue\n"
        "        w_s = float(w.get('start', seg.get('start', 0.0)))\n"
        "        w_e = float(w.get('end', seg.get('end', 0.0)))\n"
        "        w_p = float(w.get('probability', 0.9))\n"
        "        has_lead_space = raw_w[:1].isspace()\n"
        "        if (words and not has_lead_space\n"
        "                and re.fullmatch(r'[A-Za-z0-9.\\-]+', words[-1]['word'])\n"
        "                and re.fullmatch(r'[A-Za-z0-9.\\-]+', tok)\n"
        "                and (w_s - float(words[-1]['end'])) <= 0.15):\n"
        "            words[-1]['word'] += tok\n"
        "            words[-1]['end'] = max(float(words[-1]['end']), w_e)\n"
        "            words[-1]['prob'] = max(float(words[-1]['prob']), w_p)\n"
        "            continue\n"
        "        words.append({'word': tok, 'start': w_s, 'end': w_e, 'prob': w_p})\n"
        "with open(out_path, 'w', encoding='utf-8') as f:\n"
        "    json.dump(words, f, ensure_ascii=False)\n"
    )
    try:
        proc = subprocess.run(
            [sys.executable, "-c", helper, str(audio_path), mlx_model, str(out_json)],
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        if proc.returncode == 0 and out_json.exists() and out_json.stat().st_size > 2:
            words = json.loads(out_json.read_text(encoding="utf-8"))
            if isinstance(words, list) and words:
                return words, "mlx_whisper"
        err = (proc.stderr or proc.stdout or f"exit={proc.returncode}").strip()[-240:]
        return None, f"mlx_whisper_failed(rc={proc.returncode}): {err}"
    except Exception as exc:  # noqa: BLE001
        return None, f"mlx_whisper_exception: {exc}"
    finally:
        out_json.unlink(missing_ok=True)


def _offline_energy_align_words(
    audio_path: Path,
    script_clauses: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Fallback waveform-VAD energy alignment when mlx_whisper is unavailable.

    出处: _skills/huajiao-studio/scripts/step6_postedit.py::_offline_energy_align_words
    """
    vad = detect_waveform_vad_segments(audio_path)
    intervals = vad["intervals"]
    clause_texts = [c["text"] for c in script_clauses if c.get("text")]
    if not clause_texts:
        return []
    words: list[dict[str, Any]] = []

    total_active = sum(max(0.01, e - s) for s, e in intervals)
    clause_tokens = [_tokenize_zh_en(t) or [t] for t in clause_texts]
    total_toks = sum(len(t) for t in clause_tokens)
    active_cursor = 0.0

    def _active_to_real(pos: float) -> float:
        rem = pos
        for s, e in intervals:
            span = max(0.001, e - s)
            if rem <= span + 1e-6:
                return s + min(rem, span)
            rem -= span
        return intervals[-1][1]

    for c_idx, toks in enumerate(clause_tokens):
        clause_span = total_active * (len(toks) / max(1, total_toks))
        tok_span = clause_span / max(1, len(toks))
        for t_idx, tok in enumerate(toks):
            w_s = round(_active_to_real(active_cursor), 4)
            active_cursor += tok_span
            w_e = round(max(w_s + 0.02, _active_to_real(active_cursor)), 4)
            words.append(
                {
                    "word": tok,
                    "start": w_s,
                    "end": w_e,
                    "prob": 0.90,
                    "clause_hint": script_clauses[c_idx]["clause_id"],
                    "script_break_after": (t_idx == len(toks) - 1),
                }
            )
    return words


def transcribe_words(
    audio_path: Path,
    script_clauses: list[dict[str, Any]],
    *,
    use_mlx: bool = True,
    mlx_model: str = "mlx-community/whisper-large-v3-turbo",
    mock_words_path: Path | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Transcribe word-level timestamps with mlx_whisper (subprocess-isolated) and explicit fallback metadata."""
    if mock_words_path is not None and mock_words_path.exists():
        raw = json.loads(mock_words_path.read_text(encoding="utf-8"))
        items = raw.get("words", raw) if isinstance(raw, dict) else raw
        words = [
            {
                "word": str(w.get("word") or w.get("w") or w.get("text") or "").strip(),
                "start": float(w["start"]),
                "end": float(w["end"]),
                "prob": float(w.get("prob", w.get("conf", 0.95))),
            }
            for w in items
            if str(w.get("word") or w.get("w") or w.get("text") or "").strip()
        ]
        return words, {"backend": "mock_words", "degraded": False}

    mlx_note = ""
    if use_mlx:
        words, info = _run_mlx_whisper_subprocess(audio_path, mlx_model=mlx_model)
        if words:
            return words, {"backend": "mlx_whisper", "model": mlx_model, "degraded": False}
        mlx_note = info

    if not script_clauses:
        raise RuntimeError(f"mlx_whisper 不可用且缺少 02_script.md，无法回退对齐: {mlx_note}")

    aligned = _offline_energy_align_words(audio_path, script_clauses)
    return aligned, {
        "backend": "waveform_vad_script_align_fallback",
        "degraded": True,
        "degraded_reason": mlx_note or "mlx_disabled",
    }


def _wav_segment_rms_db(sr: int, samples: np.ndarray, start_s: float, end_s: float) -> float:
    i0 = max(0, min(len(samples) - 1, int(start_s * sr)))
    i1 = max(i0 + 1, min(len(samples), int(end_s * sr)))
    seg = samples[i0:i1]
    if len(seg) == 0:
        return -96.0
    return float(20.0 * math.log10(max(float(np.sqrt(np.mean(seg * seg))), 1e-6)))


def strip_hallucinations(
    words: list[dict[str, Any]],
    audio_path: Path | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Remove Whisper silence hallucinations, repetition loops, and low-RMS ghosts.

    出处: _skills/huajiao-studio/scripts/step6_postedit.py::strip_hallucinations_and_normalize
    """
    sr, samples = read_wav_float(audio_path) if (audio_path and audio_path.exists()) else (0, np.array([]))
    cleaned: list[dict[str, Any]] = []
    removed: list[dict[str, Any]] = []

    for item in words:
        tok = str(item.get("word", "")).strip()
        start = float(item["start"])
        end = max(start + 0.01, float(item["end"]))
        prob = float(item.get("prob", 0.95))
        rms_db = item.get("rms_db")
        if rms_db is None and sr > 0 and len(samples) > 0:
            rms_db = round(_wav_segment_rms_db(sr, samples, start, end), 2)

        low = tok.lower().strip(".,!?。！？、 ")
        if not low:
            removed.append({**item, "reason": "EMPTY_PUNCT"})
            continue
        if low in HALLUCINATION_EXACT:
            removed.append({**item, "reason": "SILENCE_HALLUCINATION"})
            continue
        if re.search(r"([a-z\u4e00-\u9fff]{1,12})\1{3,}", low) or (len(low) >= 24 and re.fullmatch(r"[a-z]+", low)):
            removed.append({**item, "reason": "INTRATOKEN_REPETITION_LOOP"})
            continue
        if prob < 0.15 and (rms_db is None or float(rms_db) < -36.0):
            removed.append({**item, "reason": "LOW_CONFIDENCE"})
            continue
        if rms_db is not None and float(rms_db) < -48.0:
            removed.append({**item, "rms_db": rms_db, "reason": "LOW_RMS_GHOST"})
            continue

        prev_gap = start - float(cleaned[-1]["end"]) if cleaned else 1.0
        if tok in LEADING_FILLERS and prev_gap > 0.25 and (end - start) < 0.28:
            removed.append({**item, "reason": "LEADING_FILLER"})
            continue

        cleaned.append(
            {
                "word": tok,
                "start": round(start, 4),
                "end": round(end, 4),
                "prob": round(prob, 4),
                "rms_db": rms_db,
                **({"clause_hint": item["clause_hint"]} if item.get("clause_hint") else {}),
                **({"script_break_after": bool(item["script_break_after"])} if item.get("script_break_after") else {}),
            }
        )

    dedup_cleaned: list[dict[str, Any]] = []
    i = 0
    while i < len(cleaned):
        tok_norm = re.sub(r"[\s，。！？,.!?]+", "", str(cleaned[i]["word"])).lower()
        j = i + 1
        while j < len(cleaned) and re.sub(r"[\s，。！？,.!?]+", "", str(cleaned[j]["word"])).lower() == tok_norm:
            j += 1
        if tok_norm and (j - i) >= 3:
            for k in range(i, j):
                removed.append({**cleaned[k], "reason": "WHISPER_REPETITION_LOOP"})
            i = j
            continue
        dedup_cleaned.append(cleaned[i])
        i += 1

    joined_norm = "".join(str(x["word"]) for x in dedup_cleaned)
    for sub in HALLUCINATION_SUBSTRINGS:
        pos = joined_norm.find(sub)
        if pos >= 0:
            acc = 0
            cut_idx = len(dedup_cleaned)
            for idx_w, w in enumerate(dedup_cleaned):
                if acc >= pos:
                    cut_idx = max(0, idx_w)
                    break
                acc += len(str(w["word"]))
            for w in dedup_cleaned[cut_idx:]:
                removed.append({**w, "reason": "OUTRO_HALLUCINATION"})
            dedup_cleaned = dedup_cleaned[:cut_idx]
            break

    return dedup_cleaned, removed


def _explode_words_to_atomic_tokens(words: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Split multi-character CJK word tokens into single CJK chars (interpolating time), keeping ASCII words whole."""
    out: list[dict[str, Any]] = []
    for w in words:
        tok = str(w.get("word") or "").strip()
        if not tok:
            continue
        subtoks = _tokenize_zh_en(tok)
        if len(subtoks) <= 1:
            out.append(dict(w))
            continue
        ws = float(w["start"])
        we = max(ws + 0.01, float(w["end"]))
        step = (we - ws) / len(subtoks)
        for idx, st in enumerate(subtoks):
            s_i = round(ws + idx * step, 4)
            e_i = round(ws + (idx + 1) * step, 4)
            out.append(
                {
                    **w,
                    "word": st,
                    "start": s_i,
                    "end": max(s_i + 0.01, e_i),
                    "script_break_after": bool(w.get("script_break_after")) and (idx == len(subtoks) - 1),
                }
            )
    return out


def correct_words_with_script(
    words: list[dict[str, Any]],
    script_clauses: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Align Whisper words to finalized 02_script.md and replace mismatched characters with script ground truth."""
    if not words or not script_clauses:
        return words

    # Build script atomic token list + break flags
    script_tokens: list[tuple[str, bool]] = []
    for cl in script_clauses:
        toks = _tokenize_zh_en(cl["text"])
        for i, t in enumerate(toks):
            script_tokens.append((t, i == len(toks) - 1))
    if not script_tokens:
        return words

    asr_words = _explode_words_to_atomic_tokens(words)
    asr_norms = [_norm_for_sim(w["word"]) for w in asr_words]
    scr_norms = [_norm_for_sim(t) for t, _ in script_tokens]

    sm = SequenceMatcher(None, asr_norms, scr_norms, autojunk=False)
    corrected: list[dict[str, Any]] = []
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            for k in range(i2 - i1):
                item = dict(asr_words[i1 + k])
                item["word"] = script_tokens[j1 + k][0]
                item["script_break_after"] = script_tokens[j1 + k][1]
                corrected.append(item)
        elif tag == "replace":
            # Replace Whisper typos/homophones with finalized script tokens across [span_s, span_e]
            span_s = float(asr_words[i1]["start"])
            span_e = max(span_s + 0.02, float(asr_words[i2 - 1]["end"]))
            avg_prob = sum(float(asr_words[k].get("prob", 0.9)) for k in range(i1, i2)) / max(1, i2 - i1)
            n_new = j2 - j1
            # Only replace if replacement ratio is reasonable (avoid smashing huge unaligned retake blocks)
            if n_new <= max(6, (i2 - i1) * 3):
                step = (span_e - span_s) / max(1, n_new)
                for k in range(n_new):
                    s_k = round(span_s + k * step, 4)
                    e_k = round(span_s + (k + 1) * step, 4)
                    corrected.append(
                        {
                            "word": script_tokens[j1 + k][0],
                            "start": s_k,
                            "end": max(s_k + 0.01, e_k),
                            "prob": round(avg_prob, 4),
                            "script_break_after": script_tokens[j1 + k][1],
                        }
                    )
            else:
                for k in range(i1, i2):
                    corrected.append(dict(asr_words[k]))
        elif tag == "delete":
            # Keep extra spoken words (retake deduplication in Step 5.3 will prune real retakes)
            for k in range(i1, i2):
                corrected.append(dict(asr_words[k]))
        elif tag == "insert":
            # Small missed script tokens (<= 4): interpolate inside gap between neighbors
            n_ins = j2 - j1
            if n_ins <= 4 and corrected and i1 < len(asr_words):
                g_s = float(corrected[-1]["end"])
                g_e = max(g_s + 0.02, float(asr_words[i1]["start"]))
                if g_e - g_s <= 1.5:
                    step = (g_e - g_s) / n_ins
                    for k in range(n_ins):
                        s_k = round(g_s + k * step, 4)
                        e_k = round(g_s + (k + 1) * step, 4)
                        corrected.append(
                            {
                                "word": script_tokens[j1 + k][0],
                                "start": s_k,
                                "end": max(s_k + 0.01, e_k),
                                "prob": 0.85,
                                "script_break_after": script_tokens[j1 + k][1],
                            }
                        )
    return corrected if corrected else words


def _char_bigrams(text: str) -> set[str]:
    norm = _norm_for_sim(text)
    if len(norm) < 2:
        return {norm} if norm else set()
    return {norm[i : i + 2] for i in range(len(norm) - 1)}


def _clause_match_score(spoken_text: str, clause_text: str) -> float:
    na, nb = _norm_for_sim(spoken_text), _norm_for_sim(clause_text)
    if not na or not nb:
        return 0.0
    if na == nb:
        return 1.0
    seq_sim = SequenceMatcher(None, na, nb).ratio()
    bg_a, bg_b = _char_bigrams(spoken_text), _char_bigrams(clause_text)
    containment = len(bg_a & bg_b) / max(1, min(len(bg_a), len(bg_b)))
    prefix_bonus = 0.78 if (len(na) >= 4 and (nb.startswith(na) or na.startswith(nb))) else 0.0
    return max(prefix_bonus, 0.45 * seq_sim + 0.55 * containment)


def segment_words_into_utterances(
    words: list[dict[str, Any]],
    script_clauses: list[dict[str, Any]],
    pause_split_s: float = 0.20,
) -> list[dict[str, Any]]:
    """Group words into utterances by pauses, punctuation, and script boundaries.

    出处: _skills/huajiao-studio/scripts/step6_postedit.py::segment_words_into_utterances
    """
    if not words:
        return []
    groups: list[list[dict[str, Any]]] = []
    cur: list[dict[str, Any]] = [words[0]]
    for w in words[1:]:
        prev = cur[-1]
        gap = float(w["start"]) - float(prev["end"])
        prev_hint, cur_hint = prev.get("clause_hint"), w.get("clause_hint")
        hint_changed = bool(prev_hint and cur_hint and prev_hint != cur_hint)
        ends_sent = str(prev.get("word") or "")[-1:] in SENTENCE_END_CHARS
        script_brk = bool(prev.get("script_break_after")) and len(cur) >= 4
        if gap >= pause_split_s or ends_sent or hint_changed or script_brk:
            groups.append(cur)
            cur = [w]
        else:
            cur.append(w)
    if cur:
        groups.append(cur)

    utterances: list[dict[str, Any]] = []
    for idx, grp in enumerate(groups):
        text = _join_word_tokens(grp, key="word")
        matched_cid: str | None = grp[0].get("clause_hint")
        best_sim = 0.0
        if matched_cid is None and script_clauses:
            for cand in script_clauses:
                sim = _clause_match_score(text, cand["text"])
                if sim > best_sim:
                    best_sim = sim
                    matched_cid = cand["clause_id"]
            if best_sim < 0.40:
                matched_cid = None
        utterances.append(
            {
                "utt_idx": idx,
                "clause_id": matched_cid,
                "text": text,
                "start": round(float(grp[0]["start"]), 4),
                "end": round(float(grp[-1]["end"]), 4),
                "words": grp,
                "is_reversal": ("先别急" in text or "先别着急" in text),
            }
        )
    return utterances


def deduplicate_retakes(
    utterances: list[dict[str, Any]],
    similarity_threshold: float = 0.72,
    window_size: int = 3,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Drop earlier stumbles/retakes superseded by a clean retake within a sliding window.

    出处: _skills/huajiao-studio/scripts/step6_postedit.py::deduplicate_retakes
    """
    n = len(utterances)
    kept: list[dict[str, Any]] = []
    dropped: list[dict[str, Any]] = []
    for i, u in enumerate(utterances):
        drop_reason: str | None = None
        superseded_by: int | None = None
        na = _norm_for_sim(u.get("text", ""))
        for j in range(i + 1, min(n, i + window_size + 1)):
            nxt = utterances[j]
            nb = _norm_for_sim(nxt.get("text", ""))
            sim = text_similarity(u.get("text", ""), nxt.get("text", ""))
            if sim >= similarity_threshold:
                drop_reason = f"SIMILARITY_{sim:.2f}"
                superseded_by = j
                break
            if len(na) >= 4 and len(nb) > len(na):
                prefix_sim = SequenceMatcher(None, na, nb[: len(na) + 2]).ratio()
                if prefix_sim >= 0.80:
                    drop_reason = f"PREFIX_FALSE_START_{prefix_sim:.2f}"
                    superseded_by = j
                    break
        if drop_reason is not None:
            dropped.append(
                {
                    "utt_idx": u.get("utt_idx", i),
                    "text": u.get("text", ""),
                    "start": u.get("start"),
                    "end": u.get("end"),
                    "reason": drop_reason,
                    "superseded_by": superseded_by,
                }
            )
        else:
            kept.append(u)
    return kept, dropped


def build_sentences(
    words: list[dict[str, Any]],
    duration_s: float,
    pause_threshold_s: float = 0.20,
    max_chars_per_sentence: int = 22,
    max_dur_per_sentence: float = 3.5,
) -> list[dict[str, Any]]:
    """Split cut-timeline words into contiguous sentences C01, C02, ... with word_range."""
    if not words:
        return []

    ranges: list[tuple[int, int]] = []
    start_i = 0
    for i, w in enumerate(words):
        is_last = i == len(words) - 1
        if is_last:
            ranges.append((start_i, i))
            break

        tok = str(w.get("w") or "")
        nxt = words[i + 1]
        gap = float(nxt["start"]) - float(w["end"])
        cur_chars = sum(len(str(words[k]["w"])) for k in range(start_i, i + 1))
        cur_dur = float(w["end"]) - float(words[start_i]["start"])

        ends_punct = tok[-1:] in SENTENCE_END_CHARS
        script_brk = bool(w.get("script_break_after"))
        pause_brk = gap >= pause_threshold_s or (gap >= 0.14 and cur_chars >= 10)
        len_brk = (cur_chars >= max_chars_per_sentence or cur_dur >= max_dur_per_sentence) and (
            gap >= 0.04 or cur_chars >= max_chars_per_sentence + 4
        )

        if cur_chars >= 4 and (ends_punct or script_brk or pause_brk or len_brk):
            ranges.append((start_i, i))
            start_i = i + 1

    # Merge tiny trailing fragment (< 3 chars) if we already have plenty of sentences
    if len(ranges) >= 2:
        ls, le = ranges[-1]
        tail_chars = sum(len(str(words[k]["w"])) for k in range(ls, le + 1))
        if tail_chars < 3:
            ps, _pe = ranges[-2]
            ranges[-2] = (ps, le)
            ranges.pop()

    sentences: list[dict[str, Any]] = []
    for idx, (wi0, wi1) in enumerate(ranges):
        seg_words = words[wi0 : wi1 + 1]
        text = _join_word_tokens(seg_words, key="w")
        s_t = float(seg_words[0]["start"])
        e_t = float(seg_words[-1]["end"])
        sentences.append(
            {
                "sid": f"C{idx + 1:02d}",
                "text": text,
                "start": round(s_t, 4),
                "end": round(max(s_t, e_t), 4),
                "word_range": [wi0, wi1],
            }
        )

    # Make sentences strictly contiguous (首尾相接) covering [0.0, duration_s]
    if sentences:
        sentences[0]["start"] = 0.0
        for i in range(len(sentences) - 1):
            mid = round((sentences[i]["end"] + sentences[i + 1]["start"]) / 2.0, 4)
            mid = max(sentences[i]["start"], min(duration_s, mid))
            sentences[i]["end"] = mid
            sentences[i + 1]["start"] = mid
        sentences[-1]["end"] = round(duration_s, 4)

    return sentences


def detect_emphasis(
    audio_master_wav: Path,
    words: list[dict[str, Any]],
    sentences: list[dict[str, Any]],
    min_count: int = 3,
    max_count: int = 10,
    min_separation_s: float = 4.0,
) -> list[dict[str, Any]]:
    """Detect vocal emphasis / emotional peaks from volume (RMS dB) + speech-rate sudden changes (语速突变)."""
    if not sentences or not audio_master_wav.exists():
        return []

    sr, x = read_wav_float(audio_master_wav)
    if len(x) == 0:
        return []

    vols: list[float] = []
    rates: list[float] = []
    centers: list[float] = []

    for s in sentences:
        st, et = float(s["start"]), float(s["end"])
        dur = max(0.15, et - st)
        i0 = max(0, min(len(x) - 1, int(st * sr)))
        i1 = max(i0 + 1, min(len(x), int(et * sr)))
        seg = x[i0:i1]
        rms_db = float(20.0 * math.log10(max(float(np.sqrt(np.mean(seg * seg))), 1e-6)))
        n_units = max(1, len(_tokenize_zh_en(s["text"])))
        cps = n_units / dur
        vols.append(rms_db)
        rates.append(cps)
        centers.append(round((st + et) / 2.0, 3))

    v_arr = np.array(vols, dtype=np.float64)
    r_arr = np.array(rates, dtype=np.float64)
    v_med = float(np.median(v_arr))
    v_std = max(0.8, float(np.std(v_arr)))
    r_med = float(np.median(r_arr))
    r_std = max(0.5, float(np.std(r_arr)))

    # Rate jump relative to immediate neighbors captures 语速突变
    r_jumps = np.zeros(len(r_arr), dtype=np.float64)
    for i in range(len(r_arr)):
        prev_r = r_arr[i - 1] if i > 0 else r_med
        r_jumps[i] = abs(r_arr[i] - prev_r)
    rj_std = max(0.4, float(np.std(r_jumps)))

    candidates: list[dict[str, Any]] = []
    for i, s in enumerate(sentences):
        v_z = (v_arr[i] - v_med) / v_std
        r_z = max(abs(r_arr[i] - r_med) / r_std, r_jumps[i] / rj_std)
        # Sigmoid-like mapping to (0, 1)
        v_sig = 1.0 / (1.0 + math.exp(-(v_z - 0.3)))
        r_sig = 1.0 / (1.0 + math.exp(-(r_z - 0.8)))
        score = round(min(0.99, max(0.05, 0.55 * v_sig + 0.45 * r_sig)), 3)

        dv = v_arr[i] - v_med
        dr = r_arr[i] - r_med
        parts: list[str] = []
        if dv >= 0.8:
            parts.append(f"音量升高({dv:+.1f}dB)")
        if abs(dr) >= 0.7 or r_jumps[i] >= 1.2:
            direction = "加快" if dr >= 0 else "放慢强调"
            parts.append(f"语速{direction}({r_arr[i]:.1f}字/s)")
        reason = "+".join(parts) if parts else f"综合重音(音量{dv:+.1f}dB, 语速{r_arr[i]:.1f}字/s)"

        candidates.append({"t": centers[i], "score": score, "reason": reason})

    # Non-maximum suppression by score descending
    candidates.sort(key=lambda item: item["score"], reverse=True)
    selected: list[dict[str, Any]] = []
    for cand in candidates:
        if len(selected) >= max_count:
            break
        if all(abs(cand["t"] - prev["t"]) >= min_separation_s for prev in selected):
            selected.append(cand)

    # Guarantee at least min_count points if there are enough sentences
    if len(selected) < min_count:
        for cand in candidates:
            if len(selected) >= min_count:
                break
            if cand not in selected:
                selected.append(cand)

    selected.sort(key=lambda item: item["t"])
    return selected
