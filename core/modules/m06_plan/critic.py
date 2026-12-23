"""Step 6.6: Storyboard rendering + Vision LLM self-critique loop (max 3 rounds).

- Renders `plan/storyboard.jpg` with one cell per segment:
  - B-roll: midpoint frame `(src_in + src_out) / 2` from source video
  - MG: clean text card showing template_id, title, and filled props
  - A-roll full: midpoint frame `(start + end) / 2` from `cut/cut.mp4`
  - Subtitle bar below each cell with idx, time range, kind, and spoken text
- Calls `shared.llm.chat_json(tier="vision")` to score each segment 0–10 on
  whether the visual matches the spoken line.
- Caches scores by `(beat_idx, cand_id)` across re-plan rounds so unchanged
  segments are not redundantly re-scored.
"""
from __future__ import annotations

import json
import math
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from shared import contract, media
from shared.llm import chat_json

_FONT_CANDIDATES = [
    "/System/Library/Fonts/PingFang.ttc",
    "/System/Library/Fonts/STHeiti Light.ttc",
    "/System/Library/Fonts/Hiragino Sans GB.ttc",
    "/Library/Fonts/Arial Unicode.ttf",
]


def _load_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for fp in _FONT_CANDIDATES:
        if Path(fp).exists():
            try:
                return ImageFont.truetype(fp, size=size)
            except Exception:
                continue
    return ImageFont.load_default()


def _wrap_text(text: str, max_chars_per_line: int, max_lines: int = 3) -> list[str]:
    text = (text or "").replace("\n", " ").strip()
    if not text:
        return [""]
    lines: list[str] = []
    for i in range(0, len(text), max_chars_per_line):
        lines.append(text[i:i + max_chars_per_line])
        if len(lines) >= max_lines:
            if i + max_chars_per_line < len(text):
                lines[-1] = lines[-1][:-1] + "…"
            break
    return lines


def _missing_frame(size: tuple[int, int], message: str) -> Image.Image:
    """实帧没渲出来时的灰底说明，不当成画面。"""
    img = Image.new("RGB", size, (42, 42, 46))
    draw = ImageDraw.Draw(img)
    draw.text((12, 16), "实帧缺失", fill=(255, 90, 80), font=_load_font(28))
    y = 58
    for line in _wrap_text(message, 16, max_lines=8):
        draw.text((12, y), line, fill=(230, 230, 230), font=_load_font(18))
        y += 26
    return img


def _render_mg_still(ep: Path, seg: dict[str, Any], size: tuple[int, int]) -> Image.Image:
    """用 M07 同一条 FredTalk 渲染器渲出入选 MG，再抽落定后的静帧。"""
    import hashlib

    from modules.m07_mg.renderer import _load_fredtalk_script

    mg = seg.get("mg") or {}
    tid = str(mg.get("template_id") or "")
    props = mg.get("props") or {}
    if not tid or not isinstance(props, dict) or not props:
        return _missing_frame(size, f"MG {tid or '未知'} 没有可渲染的填参")
    dur = max(2.4, min(4.2, float(seg["end"]) - float(seg["start"])))
    rel_cues = []
    for cue in mg.get("cues") or []:
        if isinstance(cue, dict) and "t" in cue:
            rel = max(0.0, float(cue["t"]) - float(seg["start"]))
            if rel < dur:
                rel_cues.append(round(rel, 3))
    key = hashlib.sha256(
        json.dumps({"id": tid, "props": props, "dur": round(dur, 2), "cues": rel_cues}, ensure_ascii=False, sort_keys=True).encode("utf-8")
    ).hexdigest()[:16]
    cache = contract.work_dir(ep, "m06") / "mg_stills"
    cache.mkdir(parents=True, exist_ok=True)
    jpg = cache / f"{tid}_{key}.jpg"
    if jpg.exists():
        with Image.open(jpg) as im:
            return im.convert("RGB").resize(size, Image.Resampling.LANCZOS)
    mp4 = cache / f"{tid}_{key}.mp4"
    try:
        if tid.startswith("ED_"):
            from modules.m07_mg.editorial_renderer import render_editorial_still

            render_editorial_still(tid, props, rel_cues, dur, jpg, edl_idx=int(seg.get("idx", 0)))
            with Image.open(jpg) as im:
                return im.convert("RGB").resize(size, Image.Resampling.LANCZOS)
        rt = _load_fredtalk_script("render_3x4")
        rt.render_component_3x4(
            tid,
            mp4,
            props=props,
            duration_s=dur,
            cues=rel_cues or None,
            auto_sanitize=False,
            clamp_chars=False,
            use_cache=True,
            use_prebundle=True,
            verify=False,
        )
        settle = min(dur - 0.08, max(dur * 0.72, rel_cues[-1] + 0.25 if rel_cues else dur * 0.72))
        frame = media.frame_at(mp4, max(0.0, settle))
        if frame is None:
            return _missing_frame(size, f"{tid} 渲出后抽不到落定帧")
        rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        im = Image.fromarray(rgb)
        im.thumbnail((1080, 1440), Image.Resampling.LANCZOS)
        im.save(jpg, quality=90)
        return im.resize(size, Image.Resampling.LANCZOS)
    except Exception as exc:  # noqa: BLE001
        return _missing_frame(size, f"{tid} 渲染失败: {type(exc).__name__}: {exc}")


_BM_CACHE: dict[str, dict[str, float]] = {}


def _best_moment_lookup(ep: Path) -> dict[str, float]:
    """按期缓存 seg_id -> best_moment_s（M02 标记的最具代表性瞬间）。"""
    key = str(ep.resolve())
    if key not in _BM_CACHE:
        out: dict[str, float] = {}
        try:
            inv = contract.read(ep, "inventory")
            for src in inv.get("sources", []):
                for g in src.get("segments", []):
                    out[str(g["seg_id"])] = float(
                        g.get("best_moment_s", (float(g["start_s"]) + float(g["end_s"])) / 2.0)
                    )
        except Exception as e:
            print(f"[m06] 6.6 读取 inventory 失败，回退镜头中点抽帧: {e}", file=__import__("sys").stderr, flush=True)
        _BM_CACHE[key] = out
    return _BM_CACHE[key]


def _broll_window_frame(ep: Path, seg: dict[str, Any], src_path_by_id: dict[str, str]) -> Image.Image | None:
    """按 B 区几何裁切一帧，顶对齐，和成片窗口看到的是同一块画面。"""
    from modules.m08_compose.composer import _lookup_burned_sub_crop
    from modules.m08_compose.stage import compute_broll_geometry

    br = seg.get("broll") or {}
    rel = src_path_by_id.get(br.get("source_id", ""))
    if not rel:
        return None
    mid = (float(br["src_in"]) + float(br["src_out"])) / 2.0
    bm = _best_moment_lookup(ep).get(str(br.get("seg_id")))
    if bm is not None:
        mid = min(max(float(bm), float(br["src_in"]) + 0.05), float(br["src_out"]) - 0.05)
    frame_bgr = media.frame_at(ep / rel, mid)
    if frame_bgr is None:
        return None
    rgb = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2RGB)
    pil = Image.fromarray(rgb)
    try:
        inv = contract.read(ep, "inventory")
        src = next(s for s in inv.get("sources", []) if s.get("source_id") == br.get("source_id"))
    except Exception:
        return pil
    crop_bot = _lookup_burned_sub_crop(src, br.get("seg_id"))
    src_w = int(src.get("width") or pil.width)
    src_h = int(src.get("height") or pil.height)
    src_crop, _main, _is_land = compute_broll_geometry(src_w, src_h, crop_bot)
    cx, cy, cw, ch = src_crop
    fw, fh = pil.size
    sw = fw / float(src.get("width") or fw)
    sh = fh / float(src.get("height") or fh)
    box = (
        max(0, int(cx * sw)),
        max(0, int(cy * sh)),
        min(fw, int((cx + cw) * sw)),
        min(fh, int((cy + ch) * sh)),
    )
    if box[2] - box[0] < 8 or box[3] - box[1] < 8:
        return pil
    return pil.crop(box)


def _extract_segment_frame(
    ep: Path,
    seg: dict[str, Any],
    src_path_by_id: dict[str, str],
    size: tuple[int, int] = (420, 520),
) -> Image.Image:
    kind = seg["kind"]
    if kind == "mg":
        return _render_mg_still(ep, seg, size=size)

    pil: Image.Image | None = None
    if kind == "broll" and seg.get("broll"):
        pil = _broll_window_frame(ep, seg, src_path_by_id)
    elif kind == "aroll_full":
        cut_mp4 = contract.ep_path(ep, "cut_video")
        if cut_mp4.exists():
            mid = (float(seg["start"]) + float(seg["end"])) / 2.0
            frame_bgr = media.frame_at(cut_mp4, mid)
            if frame_bgr is not None:
                pil = Image.fromarray(cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2RGB))

    if pil is None:
        return _missing_frame(size, f"{kind} 抽不到帧")

    canvas = Image.new("RGB", size, (250, 249, 245))
    fitted = pil.copy()
    fitted.thumbnail(size, Image.Resampling.LANCZOS)
    ox = (size[0] - fitted.width) // 2
    canvas.paste(fitted, (ox, 0))
    return canvas


def render_storyboard(
    ep: Path,
    segments: list[dict[str, Any]],
    beat_texts: dict[int, str],
    src_path_by_id: dict[str, str],
    *,
    frame_dir: Path | None = None,
) -> tuple[Path, dict[int, Path]]:
    """Render `plan/storyboard.jpg` and save per-segment frames for VLM scoring."""
    cell_w, img_h, cap_h = 420, 520, 92
    cell_h = img_h + cap_h
    cols = 4
    rows = max(1, math.ceil(len(segments) / cols))
    board = Image.new("RGB", (cols * cell_w, rows * cell_h), (24, 24, 28))
    draw = ImageDraw.Draw(board)
    f_meta = _load_font(14)
    f_sub = _load_font(15)

    wdir = frame_dir or (contract.work_dir(ep, "m06") / "frames")
    wdir.mkdir(parents=True, exist_ok=True)
    frame_paths: dict[int, Path] = {}

    for i, seg in enumerate(segments):
        idx = int(seg["idx"])
        thumb = _extract_segment_frame(ep, seg, src_path_by_id, size=(cell_w, img_h))
        fp = wdir / f"seg_{idx:03d}.jpg"
        thumb.save(fp, quality=85)
        frame_paths[idx] = fp

        r, c = divmod(i, cols)
        x0, y0 = c * cell_w, r * cell_h
        board.paste(thumb, (x0, y0))

        # Caption box
        draw.rectangle([(x0, y0 + img_h), (x0 + cell_w, y0 + cell_h)], fill=(32, 34, 42))
        draw.rectangle([(x0, y0), (x0 + cell_w - 1, y0 + cell_h - 1)], outline=(70, 74, 86), width=1)

        tag = seg["kind"]
        if tag == "broll" and seg.get("broll"):
            tag = f"B:{seg['broll']['seg_id']}"
        elif tag == "mg" and seg.get("mg"):
            tag = f"MG:{seg['mg']['template_id']}"
        elif tag == "aroll_full":
            tag = "A-roll全屏"

        sc_str = f" | {seg['score']:.1f}分" if "score" in seg and seg["score"] is not None else ""
        meta = f"#{idx:02d} [{seg['start']:.1f}-{seg['end']:.1f}s] {tag}{sc_str}"
        draw.text((x0 + 8, y0 + img_h + 6), meta, fill=(147, 197, 253), font=f_meta)

        sub_lines = _wrap_text(beat_texts.get(idx, ""), 28, max_lines=2)
        for li, ln in enumerate(sub_lines):
            draw.text((x0 + 8, y0 + img_h + 28 + li * 22), ln, fill=(242, 242, 245), font=f_sub)

    out_path = contract.ep_path(ep, "storyboard")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    board.save(out_path, quality=88)
    return out_path, frame_paths


def _score_batch_vision(
    batch: list[tuple[dict[str, Any], str, str, Path]],
    batch_img_path: Path,
) -> dict[int, tuple[float, str]]:
    """Score 4-6 segments in a single VLM call using a labeled 2x3 visual grid."""
    cell_w, img_h, cap_h = 420, 236, 56
    cell_h = img_h + cap_h
    cols = 3 if len(batch) >= 3 else max(1, len(batch))
    rows = math.ceil(len(batch) / cols)
    grid = Image.new("RGB", (cols * cell_w, rows * cell_h), (24, 24, 28))
    draw = ImageDraw.Draw(grid)
    f_tag = _load_font(16)
    f_txt = _load_font(13)

    lines_desc: list[str] = []
    for i, (seg, _ckey, spoken_text, fp) in enumerate(batch):
        idx = int(seg["idx"])
        r, c = divmod(i, cols)
        x0, y0 = c * cell_w, r * cell_h
        im = Image.open(fp).convert("RGB").resize((cell_w, img_h), Image.Resampling.LANCZOS)
        grid.paste(im, (x0, y0))
        draw.rectangle([(x0, y0 + img_h), (x0 + cell_w, y0 + cell_h)], fill=(30, 32, 40))
        draw.rectangle([(x0, y0), (x0 + cell_w - 1, y0 + cell_h - 1)], outline=(90, 96, 110), width=2)
        draw.text((x0 + 8, y0 + img_h + 4), f"#{idx} ({seg['kind']})", fill=(250, 204, 21), font=f_tag)
        draw.text((x0 + 8, y0 + img_h + 28), _wrap_text(spoken_text, 26, max_lines=1)[0], fill=(240, 240, 245), font=f_txt)
        if seg["kind"] == "mg":
            mg_info = seg.get("mg") or {}
            lines_desc.append(
                f"- #{idx}（mg 落定静帧）：口播『{spoken_text}』；模板={mg_info.get('template_id', '')}"
            )
        elif seg["kind"] == "aroll_full":
            lines_desc.append(f"- #{idx}（aroll_full 真人全屏出镜强调观点/收尾）：口播『{spoken_text}』")
        else:
            lines_desc.append(f"- #{idx}（broll 真实录屏/演示画面）：口播『{spoken_text}』")

    grid.save(batch_img_path, quality=85)

    prompt = (
        "你是短视频剪辑视觉评审官。附图中每一格标有 #idx，对应下面一段口播原文。\n"
        "评审规则：\n"
        "1. broll 格：看图中真实视频/网页/软件画面与口播内容是否相关贴题（0 分完全无关/说 A 演 B，10 分精准对应）。\n"
        "2. mg 格：图是 M07 渲出的落定静帧。按画面和口播是否贴合打分。格子上写着「实帧缺失」就打 0 分。\n"
        "3. aroll_full 格：真人出镜强调观点或收尾互动，构图自然清晰且口播确属观点/互动即可高分。\n\n"
        + "\n".join(lines_desc)
        + '\n\n只输出 JSON：{"scores": [{"idx": 0, "score": 8.0, "reason": "..."}]}'
    )

    out: dict[int, tuple[float, str]] = {}
    resp = chat_json(prompt, images=[batch_img_path], tier="vision", timeout=90)
    items = resp.get("scores", []) if isinstance(resp, dict) else (resp if isinstance(resp, list) else [])
    for it in items:
        if not isinstance(it, dict) or "idx" not in it or "score" not in it:
            continue
        idx = int(it["idx"])
        sc = round(max(0.0, min(10.0, float(it["score"]))), 2)
        rsn = str(it.get("reason", "")).strip()
        out[idx] = (sc, rsn)
    return out


def evaluate_segments_vision(
    ep: Path,
    segments: list[dict[str, Any]],
    beat_texts: dict[int, str],
    src_path_by_id: dict[str, str],
    score_cache: dict[tuple[int, str], tuple[float, str]],
    *,
    use_vision: bool = True,
    max_workers: int = 3,
) -> tuple[Path, dict[int, float], dict[int, str]]:
    """Render storyboard and score segments via vision tier in 6-panel batches (cached)."""
    board_path, frame_paths = render_storyboard(ep, segments, beat_texts, src_path_by_id)

    scores: dict[int, float] = {}
    reasons: dict[int, str] = {}
    to_eval: list[tuple[dict[str, Any], str, str, Path]] = []

    for seg in segments:
        idx = int(seg["idx"])
        ckey = _cand_key(seg)
        if (idx, ckey) in score_cache:
            sc, rsn = score_cache[(idx, ckey)]
            scores[idx] = sc
            reasons[idx] = rsn
        elif use_vision:
            to_eval.append((seg, ckey, beat_texts.get(idx, ""), frame_paths[idx]))

    vision_note = ""
    if not use_vision:
        vision_note = "use_vision=false，未调用视觉模型，不伪造分数"

    if to_eval and use_vision:
        batch_dir = contract.work_dir(ep, "m06") / "vision_batches"
        batch_dir.mkdir(parents=True, exist_ok=True)
        batches = [to_eval[i:i + 6] for i in range(0, len(to_eval), 6)]
        ckey_by_idx = {int(seg["idx"]): ckey for seg, ckey, _txt, _fp in to_eval}

        def _run_vbatch(args: tuple[int, list[tuple[dict[str, Any], str, str, Path]]]) -> dict[int, tuple[float, str]]:
            bi, batch = args
            return _score_batch_vision(batch, batch_dir / f"batch_{bi:02d}.jpg")

        try:
            if len(batches) <= 1 or max_workers <= 1:
                batch_maps = [_run_vbatch((bi, b)) for bi, b in enumerate(batches)]
            else:
                with ThreadPoolExecutor(max_workers=min(max_workers, len(batches))) as ex:
                    batch_maps = list(ex.map(_run_vbatch, enumerate(batches)))
        except Exception as exc:  # noqa: BLE001
            vision_note = f"VLM 不可用: {type(exc).__name__}: {exc}"
            batch_maps = []
            print(f"[m06] 6.6 {vision_note}", flush=True)

        for res_map in batch_maps:
            for idx, (sc, rsn) in res_map.items():
                scores[idx] = sc
                reasons[idx] = rsn
                if idx in ckey_by_idx:
                    score_cache[(idx, ckey_by_idx[idx])] = (sc, rsn)

        missing = [int(seg["idx"]) for seg, _ckey, _txt, _fp in to_eval if int(seg["idx"]) not in scores]
        if missing and not vision_note:
            vision_note = f"VLM 未返回 {len(missing)} 个段落的评分 idx={missing[:8]}，不补默认分"
            print(f"[m06] 6.6 {vision_note}", flush=True)

    if vision_note:
        scores["_note"] = vision_note  # type: ignore[index]

    for seg in segments:
        idx = int(seg["idx"])
        if idx in scores and isinstance(scores[idx], (int, float)):
            seg["score"] = scores[idx]
    board_path, _ = render_storyboard(ep, segments, beat_texts, src_path_by_id)
    return board_path, scores, reasons


def _cand_key(seg: dict[str, Any]) -> str:
    if seg["kind"] == "broll" and seg.get("broll"):
        return f"broll:{seg['broll']['seg_id']}"
    if seg["kind"] == "mg" and seg.get("mg"):
        return f"mg:{seg['mg']['template_id']}"
    return "aroll_full"
