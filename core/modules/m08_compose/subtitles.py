"""词级字幕 jieba 分词与 Pillow RGBA 渲染（8.3）。

旧代码出处：
- `_skills/huajiao-studio/scripts/visual_stage.py`:
  _ensure_jieba_vocab, split_subtitle_chunks_semantic, map_chunks_to_word_times,
  render_minimal_subtitle_png
"""
from __future__ import annotations

import json
import re
import warnings
from pathlib import Path
from typing import Any

import yaml
from PIL import Image, ImageDraw

with warnings.catch_warnings():
    warnings.simplefilter("ignore")
    import jieba

from modules.m08_compose.stage import (
    CANVAS_3X4,
    SUBTITLE_BAND_3X4,
    V7_CORAL_LIGHT_HEX,
    V7_PAPER_BG_HEX,
    RectPx,
    hex_to_rgba,
    load_font,
)
from shared.contract import paths, read as contract_read

jieba.setLogLevel(20)


def load_words_for_subtitles(ep: Path) -> dict[str, Any]:
    """优先读取 M06 纠错后的 `work/m06/words_corrected.json`，缺失时回退 `cut/words.json`。"""
    corrected_p = Path(ep) / "work" / "m06" / "words_corrected.json"
    if corrected_p.exists():
        data = json.loads(corrected_p.read_text(encoding="utf-8"))
        if isinstance(data, dict) and ("words" in data or "sentences" in data):
            return data
    return contract_read(Path(ep), "words")

_JIEBA_READY = False

# 原子保护词正则：不许拆开数字+单位、英文/数字组合、产品名和人名
# 出处：visual_stage.py:_RE_ATOMIC_SUB_TOKEN
_RE_ATOMIC_SUB_TOKEN = re.compile(
    r"((?:Computer Use|Claude Code|Steve Way|Samuel Rondot|OpenAI Skydive|Live Video|Google Gemini|"
    r"AI Agent|Edge TTS|MiniMax M4|Gemini 4 Neon|StoryShort|MoneyPrinterTurbo|Storage Short|"
    r"Money Printer Turbo|TrustMRR|B-roll)|"
    r"[A-Za-z0-9]*[A-Za-z][A-Za-z0-9]*(?:[._+-][A-Za-z0-9]+)*|"
    r"\d+(?:[.,]\d+)?(?:\s*[万亿千百十]+)?(?:\s*(?:人民币|美金|美元|小时|分钟|个月|Stars|stars|[万亿千百十倍帧秒个套次元星人天%°]+))?)"
)


def _ensure_jieba_vocab() -> None:
    """加载专名词表到 jieba，防止人名、产品名、术语被拆开。出处：visual_stage.py:_ensure_jieba_vocab。"""
    global _JIEBA_READY
    if _JIEBA_READY:
        return
    wl: list[str] = []
    try:
        ry = Path(paths()["redlines_yaml"])
        if ry.exists():
            d = yaml.safe_load(ry.read_text(encoding="utf-8")) or {}
            wl = list(d.get("proper_noun_whitelist") or [])
    except Exception:
        wl = []
    extra = [
        "OpenAI", "Skydive", "MacBook", "Computer Use", "Claude Code", "DeepSeek",
        "VibeCoding", "Blender", "GitHub", "MiniMax", "Gemini", "onetake", "Cursor",
        "StoryShort", "MoneyPrinterTurbo", "Kimi", "通义千问", "Samuel Rondot", "TrustMRR",
        "Pexels", "Edge TTS", "Ollama", "Stripe", "YouTube", "Windows", "Mac",
        "大模型", "生图模型", "开源仓库", "商业简史", "中长视频", "部署笔记",
        "老地方", "工作流", "提示词", "智能体", "剪辑软件", "实操笔记", "毛利率", "人民币",
    ]
    for term in set(wl + extra):
        if term and len(term) >= 2:
            jieba.add_word(term, freq=100000)
    _JIEBA_READY = True


def split_subtitle_chunks_semantic(
    text: str,
    min_chars: int = 5,
    max_chars: int = 11,
) -> list[str]:
    """按 jieba 语义词界切分为 5–11 字单行字幕条，不拆数字、人名、产品名。

    出处：visual_stage.py:split_subtitle_chunks_semantic。
    """
    _ensure_jieba_vocab()
    clean = re.sub(r"\s+", " ", (text or "").strip())
    if not clean:
        return []

    trailing_punct = clean[-1] if clean[-1] in "？！?!" else ""
    if trailing_punct == "?":
        trailing_punct = "？"
    elif trailing_punct == "!":
        trailing_punct = "！"

    raw_parts = re.split(r"([，,、；;。！？!?]+)", clean)
    clauses_with_delim: list[tuple[str, str]] = []
    idx_p = 0
    while idx_p < len(raw_parts):
        seg_txt = (raw_parts[idx_p] or "").strip()
        delim_txt = raw_parts[idx_p + 1] if (idx_p + 1) < len(raw_parts) else ""
        idx_p += 2
        if seg_txt:
            clauses_with_delim.append((seg_txt, delim_txt))

    chunks: list[str] = []
    chunk_delims: list[str] = []

    for clause, delim in clauses_with_delim:
        if len(clause) <= max_chars:
            chunks.append(clause)
            chunk_delims.append(delim)
            continue

        tokens: list[str] = []
        for piece in _RE_ATOMIC_SUB_TOKEN.split(clause):
            if not piece or piece.isspace():
                continue
            if _RE_ATOMIC_SUB_TOKEN.fullmatch(piece):
                tokens.append(piece)
            else:
                for tok in jieba.lcut(piece, cut_all=False):
                    t = tok.strip()
                    if t:
                        tokens.append(t)

        clause_chunks: list[str] = []
        cur = ""
        for tok in tokens:
            sep = " " if (cur and re.match(r"[A-Za-z0-9]$", cur[-1]) and re.match(r"^[A-Za-z0-9]", tok)) else ""
            cand = cur + sep + tok
            if cur and len(cand) > max_chars:
                clause_chunks.append(cur)
                cur = tok
            else:
                cur = cand
        if cur:
            clause_chunks.append(cur)
        for ci, c_txt in enumerate(clause_chunks):
            chunks.append(c_txt)
            chunk_delims.append(delim if ci == len(clause_chunks) - 1 else "")

    merged: list[str] = []
    merged_delims: list[str] = []
    for ch, dlm in zip(chunks, chunk_delims):
        if merged and (len(ch) < 4 or len(ch) < min_chars or len(merged[-1]) < 4):
            prev_dlm = merged_delims[-1]
            both_ascii_edge = bool(re.match(r"[A-Za-z0-9]$", merged[-1][-1]) and re.match(r"^[A-Za-z0-9]", ch))
            sep = "、" if (both_ascii_edge and "、" in prev_dlm) else (" " if both_ascii_edge else "")
            cap = max_chars + (4 if len(ch) < 4 else 2)
            if len(merged[-1]) + len(sep) + len(ch) <= cap:
                merged[-1] = merged[-1] + sep + ch
                merged_delims[-1] = dlm
                continue
        merged.append(ch)
        merged_delims.append(dlm)

    if merged and trailing_punct and not merged[-1].endswith(("？", "！")):
        merged[-1] = merged[-1] + trailing_punct
    return merged


def _find_subtitle_accents(ev: dict[str, Any], sent_words: list[dict[str, Any]], emphasis_ts: list[float]) -> list[str]:
    accents: list[str] = []
    for m in re.finditer(r"\d+(?:\.\d+)?(?:\s*(?:万|亿|%|倍|美金|人民币|分钟|小时|元|星))?", ev["text"]):
        if len(m.group(0)) >= 2:
            accents.append(m.group(0))
            break
    if not accents and emphasis_ts:
        for et in emphasis_ts:
            if ev["start"] <= et <= ev["end"]:
                for w in sent_words:
                    if float(w["start"]) <= et <= float(w["end"]):
                        w_txt = str(w.get("w") or "").strip()
                        if w_txt and w_txt in ev["text"]:
                            accents.append(w_txt)
                            break
                break
    return accents


def build_subtitle_timeline(words_data: dict[str, Any]) -> list[dict[str, Any]]:
    """根据 words.json (words + sentences + emphasis) 生成全片无重叠词级字幕时间轴。

    返回列表元素：{"text": str, "start": float, "end": float, "accent_words": list[str]}。
    出处：改编自 visual_stage.py:map_chunks_to_word_times。
    """
    all_words = words_data.get("words") or []
    sentences = words_data.get("sentences") or []
    emphasis_ts = [float(e["t"]) for e in (words_data.get("emphasis") or []) if float(e.get("score", 0.0)) >= 0.5]
    total_dur = float(words_data.get("duration_s") or 0.0)

    events: list[dict[str, Any]] = []
    for s_idx, sent in enumerate(sentences):
        s_start = float(sent["start"])
        s_end = float(sent["end"])
        s_text = str(sent.get("text") or "").strip()
        if not s_text or s_end <= s_start + 0.02:
            continue

        wr = sent.get("word_range")
        if isinstance(wr, list) and len(wr) == 2:
            i0, i1 = max(0, int(wr[0])), min(len(all_words) - 1, int(wr[1]))
            sent_words = all_words[i0 : i1 + 1] if i0 <= i1 else []
        else:
            sent_words = [w for w in all_words if float(w["end"]) > s_start and float(w["start"]) < s_end]

        chunks = split_subtitle_chunks_semantic(s_text, min_chars=5, max_chars=11)
        if not chunks:
            continue

        # 构建字符级时间游标
        char_times: list[tuple[float, float]] = []
        for w in sent_words:
            tok = re.sub(r"[\s，,。！？!?、；;]+", "", str(w.get("w") or ""))
            if not tok:
                continue
            ws = max(s_start, float(w["start"]))
            we = min(s_end, max(ws + 0.02, float(w["end"])))
            step = (we - ws) / max(1, len(tok))
            for ci in range(len(tok)):
                char_times.append((ws + ci * step, ws + (ci + 1) * step))

        sent_events: list[dict[str, Any]] = []
        if char_times:
            cursor = 0
            total_ct = len(char_times)
            for idx, ch in enumerate(chunks):
                norm_len = max(1, len(re.sub(r"[\s，,。！？!?、；;]+", "", ch)))
                c0 = min(total_ct - 1, cursor)
                c1 = min(total_ct - 1, cursor + norm_len - 1)
                cursor += norm_len
                ts = max(s_start, char_times[c0][0] - 0.04)
                te = min(s_end, char_times[c1][1] + 0.03)
                if s_idx == 0 and idx == 0:
                    ts = 0.0
                if sent_events and ts < sent_events[-1]["end"]:
                    ts = sent_events[-1]["end"]
                sent_events.append({"text": ch, "start": round(ts, 4), "end": round(max(ts + 0.06, te), 4)})
            for idx in range(len(sent_events) - 1):
                sent_events[idx]["end"] = sent_events[idx + 1]["start"]
            sent_events[-1]["end"] = round(s_end, 4)
        else:
            total_c = sum(max(1, len(c)) for c in chunks)
            cur_t = s_start
            for idx, ch in enumerate(chunks):
                cd = (s_end - s_start) * (max(1, len(ch)) / total_c)
                ts = 0.0 if (s_idx == 0 and idx == 0) else cur_t
                te = s_end if idx == len(chunks) - 1 else min(s_end, cur_t + cd)
                cur_t = te
                sent_events.append({"text": ch, "start": round(ts, 4), "end": round(max(ts + 0.06, te), 4)})

        for ev in sent_events:
            ev["accent_words"] = _find_subtitle_accents(ev, sent_words, emphasis_ts)
            if events and ev["start"] < events[-1]["end"]:
                ev["start"] = events[-1]["end"]
            if total_dur > 0:
                ev["end"] = min(total_dur, ev["end"])
            if ev["end"] > ev["start"] + 0.03:
                events.append(ev)

    return events


def slice_subtitles_for_window(
    events: list[dict[str, Any]],
    win_start: float,
    win_end: float,
) -> list[dict[str, Any]]:
    """截取落在 [win_start, win_end] 内的字幕事件并转为相对时间 [0, dur]。"""
    out: list[dict[str, Any]] = []
    dur = max(0.0, win_end - win_start)
    for ev in events:
        s = max(win_start, float(ev["start"]))
        e = min(win_end, float(ev["end"]))
        if e - s < 0.04:
            continue
        out.append(
            {
                "text": ev["text"],
                "start": round(max(0.0, s - win_start), 4),
                "end": round(min(dur, e - win_start), 4),
                "accent_words": list(ev.get("accent_words") or []),
            }
        )
    return out


def render_subtitle_png(
    out_path: Path,
    text: str,
    accent_words: list[str] | None = None,
    band: RectPx = SUBTITLE_BAND_3X4,
) -> tuple[Path, RectPx]:
    """按方案 A 暖人文色板（shared/palette.json）将单条字幕渲染为 1080x1440 RGBA 透明叠加层。

    严格落在 subtitle_band 内，绝不压左下圆窗。
    """
    w, h = CANVAS_3X4
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    line = (text or "").strip()
    if not line:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        img.save(out_path)
        return out_path, RectPx(band.x, band.y, 2, 2)

    font_sz = 42
    pad_x, pad_y = 24, 10
    font = load_font(size=font_sz, kind="headline")
    bb = draw.textbbox((0, 0), line, font=font)
    tw, th = bb[2] - bb[0], bb[3] - bb[1]
    while (tw + pad_x * 2 > band.w or th + pad_y * 2 > band.h) and font_sz > 26:
        font_sz -= 2
        font = load_font(size=font_sz, kind="headline")
        bb = draw.textbbox((0, 0), line, font=font)
        tw, th = bb[2] - bb[0], bb[3] - bb[1]

    pill_w = min(band.w, tw + pad_x * 2)
    pill_h = min(band.h, th + pad_y * 2)
    cx = band.x + band.w // 2
    cy = band.y + band.h // 2
    x0 = max(band.x, cx - pill_w // 2)
    y0 = max(band.y, cy - pill_h // 2)
    x1 = min(band.right, x0 + pill_w)
    y1 = min(band.bottom, y0 + pill_h)

    # 方案 A 深炭墨半透胶囊 (#181816) + 旧报米字 (#F5EFE2) + 暖琥珀金高亮 (#E5B633)
    draw.rounded_rectangle(
        (x0, y0, x1, y1),
        radius=12,
        fill=(24, 24, 22, 232),
        outline=(221, 212, 192, 82),
        width=2,
    )
    base_fill = hex_to_rgba("#F5EFE2", 255)
    accent_fill = hex_to_rgba("#E5B633", 255)

    hl_mask = [False] * len(line)
    for aw in accent_words or []:
        aw_s = str(aw or "").strip()
        if not aw_s:
            continue
        pos = line.lower().find(aw_s.lower())
        if pos >= 0:
            for k in range(pos, min(len(line), pos + len(aw_s))):
                hl_mask[k] = True

    tx = x0 + (x1 - x0 - tw) // 2 - bb[0]
    ty = y0 + (y1 - y0 - th) // 2 - bb[1]
    if not any(hl_mask):
        draw.text((tx, ty), line, font=font, fill=base_fill)
    else:
        cur_x = tx
        i = 0
        while i < len(line):
            j = i + 1
            while j < len(line) and hl_mask[j] == hl_mask[i]:
                j += 1
            seg_txt = line[i:j]
            draw.text((cur_x, ty), seg_txt, font=font, fill=(accent_fill if hl_mask[i] else base_fill))
            cur_x += int(round(draw.textlength(seg_txt, font=font)))
            i = j

    out_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(out_path)
    return out_path, RectPx(x0, y0, x1 - x0, y1 - y0)
