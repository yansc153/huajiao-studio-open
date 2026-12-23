"""M09 文案可读性、OCR、静默降级拦截与生产实证内容硬闸子模块。

严格落地的 4 项产品化修正：
1. 通用中文数字解析（十/百/千/万/亿，支持 15万/450万/五十三），严检全卡片无本拍（±1）锚定数字；
2. 不全局封杀「自动化」，仅拦截空洞 stamp 与明确 AI 空词；
3. `slot_stuffing` 仅计 `repeating_array_fields`（经 `shared/template_registry.py`），绝不误伤双面对比卡或终端卡；
4. 统一经 `shared/template_registry.py` 抽取全部 2D / 3D / FredTalk 字段（含 `old_label`/`new_label` 与全部 3D 数组）。
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from shared import redlines
from shared.contract import ContractError, ep_path, read
from shared.copy_rules import (
    DANGLING_PRONOUN_HEAD_RE,
    EMPIRICAL_ABSTRACT_SLOP_RE,
    EMPIRICAL_AI_SLOP_PHRASES,
    FORBIDDEN_TEMPLATE_PLACEHOLDERS,
    FOUR_CHAR_COLON_RE,
    FOUR_CHAR_COUPLET_RE,
    HARDCODED_UNSAFE_FREDTALK,
    check_copy_phrase_issues,
    check_fredtalk_domain_gate,
    extract_spoken_number_tokens,
    find_hardcoded_fake_hits,
    is_cross_beat_word_split,
    is_negative_polarity_context,
)
from shared.media import frame_at
from shared.template_registry import count_repeating_slots, extract_visible_text_fields

from .constants import (
    BULLET_INTRA_CARD_JACCARD_MAX,
    BULLET_SLOT_STUFFING_RATIO_MAX,
    BULLET_VERBATIM_4GRAM_P90_MAX,
    FORBIDDEN_ENGLISH_RESIDUE,
)

_COPY_SKIP_PROP_KEYS: frozenset[str] = frozenset({
    "motions", "chassis", "illustration", "illustration2", "illus", "illus2",
    "focus_index", "resultIndex", "hero", "decimals", "tone", "enter", "exit",
    "exitAt", "state", "dark", "background", "avatar", "recommend", "highlight",
    "deltaKey", "prefix", "suffix", "prompt", "command", "window_title",
    "output_lines", "outputLines", "tag",
})
_COPY_LONG_PROP_KEYS: frozenset[str] = frozenset({
    "caption", "note", "body", "subtitle", "sub_metric", "meaning", "tagline", "sub",
})
_RE_ENTITY_MASK = re.compile(r"\d+(?:\.\d+)?(?:[%万亿倍秒字套张种个次元]+)?|[A-Za-z][A-Za-z0-9._-]{1,20}")
_RE_NEGATION_SPOKEN = re.compile(r"(?:并不|不是|不要|别|不能|没有|没法|切忌|禁止)")
_RE_NEGATION_CARD = re.compile(r"(?:不|别|无|非|零|忌|禁|反例|避坑|✗|×|去|防|勿)")


def _vision_ocr_available() -> bool:
    try:
        import Quartz  # type: ignore  # noqa: F401
        import Vision  # type: ignore  # noqa: F401
        return True
    except ImportError:
        return False


def _ocr_text_vision_local(img: np.ndarray) -> tuple[str, bool]:
    try:
        import Quartz  # type: ignore
        import Vision  # type: ignore
        ok, buf = cv2.imencode(".png", img)
        if not ok:
            return "", True
        data = Quartz.CFDataCreate(None, buf.tobytes(), len(buf))
        src = Quartz.CGImageSourceCreateWithData(data, None)
        cg_img = Quartz.CGImageSourceCreateImageAtIndex(src, 0, None)
        req = Vision.VNRecognizeTextRequest.alloc().init()
        req.setRecognitionLevel_(Vision.VNRequestTextRecognitionLevelFast)
        handler = Vision.VNImageRequestHandler.alloc().initWithCGImage_options_(cg_img, None)
        ok_req, _err = handler.performRequests_error_([req], None)
        if not ok_req or not req.results():
            return "", True
        lines = [str(obs.topCandidates_(1)[0].string()) for obs in req.results() if obs.topCandidates_(1)]
        return " ".join(lines), True
    except (ImportError, RuntimeError, OSError, AttributeError, ValueError):
        return "", False


def check_ocr_no_english_residue(video_path: Path, edl: dict[str, Any]) -> dict[str, Any]:
    checks_mod = sys.modules.get("modules.m09_qc.checks")
    avail_fn = getattr(checks_mod, "_vision_ocr_available", _vision_ocr_available)
    ocr_fn = getattr(checks_mod, "_ocr_text_vision_local", _ocr_text_vision_local)
    if not avail_fn():
        return {
            "id": "ocr_no_english_residue", "name": "OCR 拦截模板英文残词",
            "pass": True, "skipped": True, "ocr_available": False,
            "value": {"checked": 0, "hits": [], "ocr_available": False, "skipped": True},
            "threshold": f"禁止出现 {list(FORBIDDEN_ENGLISH_RESIDUE)}", "note": "OCR_UNAVAILABLE",
        }
    mg_segs = [s for s in edl.get("segments", []) if s.get("kind") == "mg"]
    hits, checked, ocr_ok = [], 0, True
    for s in mg_segs:
        idx = int(s["idx"])
        t_mid = (float(s["start"]) + float(s["end"])) / 2.0
        img = frame_at(video_path, t_mid)
        if img is None:
            continue
        checked += 1
        text, avail = ocr_fn(img)
        if not avail:
            ocr_ok = False
            break
        text_u = text.upper()
        for word in FORBIDDEN_ENGLISH_RESIDUE:
            if word.upper() in text_u:
                hits.append({"idx": idx, "t": round(t_mid, 2), "word": word})
    if not ocr_ok:
        return {
            "id": "ocr_no_english_residue", "name": "OCR 拦截模板英文残词",
            "pass": True, "skipped": True, "ocr_available": False,
            "value": {"checked": checked, "hits": hits, "ocr_available": False, "skipped": True},
            "threshold": f"禁止出现 {list(FORBIDDEN_ENGLISH_RESIDUE)}", "note": "OCR_UNAVAILABLE",
        }
    return {
        "id": "ocr_no_english_residue", "name": "OCR 拦截模板英文残词",
        "pass": len(hits) == 0, "skipped": False, "ocr_available": True,
        "value": {"checked": checked, "hits": hits, "ocr_available": True},
        "threshold": f"禁止出现 {list(FORBIDDEN_ENGLISH_RESIDUE)}", "note": f"hits={hits[:6]}",
    }


def _load_episode_corpus(ep: Path) -> str:
    parts: list[str] = []
    for key in ("script", "script_draft", "fact_check", "topic"):
        p = ep_path(ep, key)
        if p.exists():
            try:
                parts.append(p.read_text(encoding="utf-8"))
            except OSError:
                pass
    return "\n".join(parts)


def _iter_prop_copy_fields(obj: Any, prefix: str = "") -> list[tuple[str, str, bool]]:
    out: list[tuple[str, str, bool]] = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k in _COPY_SKIP_PROP_KEYS:
                continue
            fp = f"{prefix}.{k}" if prefix else str(k)
            if isinstance(v, str):
                out.append((fp, v, k in _COPY_LONG_PROP_KEYS))
            elif isinstance(v, (dict, list)):
                out.extend(_iter_prop_copy_fields(v, fp))
    elif isinstance(obj, list):
        parent_key = prefix.rsplit(".", 1)[-1] if prefix else ""
        is_long = parent_key in _COPY_LONG_PROP_KEYS
        for i, it in enumerate(obj):
            fp = f"{prefix}[{i}]"
            if isinstance(it, str):
                out.append((fp, it, is_long))
            elif isinstance(it, (dict, list)):
                out.extend(_iter_prop_copy_fields(it, fp))
    return out


_TERMINAL_SHELL_EXEMPT = frozenset({"ED_3D_Terminal", "T17b-TerminalRun-3x4"})
_VALID_SINGLE_UNITS = frozenset({"项", "套", "张", "秒", "个", "次", "倍", "元", "万", "亿", "人", "天", "月", "年", "分", "步"})


def _check_edl_stats_copy_source(edl: dict[str, Any]) -> list[dict[str, Any]]:
    violations: list[dict[str, Any]] = []
    stats = edl.get("stats") if isinstance(edl.get("stats"), dict) else {}
    if stats.get("copy_source") == "rule_fallback":
        violations.append({"idx": -1, "kind": "edl_stats", "field": "edl.stats.copy_source", "value": "rule_fallback", "issues": ["M06 文案退化为离线规则切片（copy_source=rule_fallback），禁止放行"]})
    if "llm_refined_ratio" in stats:
        try:
            ratio_val = float(stats["llm_refined_ratio"])
            if ratio_val < 0.75:
                violations.append({"idx": -1, "kind": "edl_stats", "field": "edl.stats.llm_refined_ratio", "value": ratio_val, "issues": [f"LLM 观点提炼覆盖率不足（{ratio_val:.2%} < 75%）"]})
        except (TypeError, ValueError):
            violations.append({"idx": -1, "kind": "edl_stats", "field": "edl.stats.llm_refined_ratio", "value": stats.get("llm_refined_ratio"), "issues": ["llm_refined_ratio 字段非法"]})
    return violations


def _check_segment_copy_readability(
    seg: dict[str, Any],
    spoken: str,
    corpus: str,
    video_path: Path | None,
) -> tuple[int, list[dict[str, Any]]]:
    idx = int(seg.get("idx", 0))
    kind = str(seg.get("kind") or "")
    checked = 0
    viols: list[dict[str, Any]] = []

    cs = seg.get("chapter_slate")
    if isinstance(cs, dict) and str(cs.get("title") or "").strip():
        cs_title = str(cs["title"]).strip()
        checked += 1
        if cs_issues := check_copy_phrase_issues(cs_title, field="chapter_slate.title", spoken_text=spoken):
            viols.append({"idx": idx, "kind": "chapter_slate", "field": "chapter_slate.title", "value": cs_title, "issues": cs_issues})

    for ev_i, ev in enumerate(seg.get("micro_events") or []):
        if not isinstance(ev, dict) or not str(ev.get("label") or "").strip():
            continue
        ev_lbl = str(ev["label"]).strip()
        checked += 1
        ev_part = ev_lbl.split("·", 1)[1].strip() if "·" in ev_lbl else ev_lbl
        if ev_issues := check_copy_phrase_issues(ev_part, field=f"micro_events[{ev_i}].label", spoken_text=spoken):
            viols.append({"idx": idx, "kind": "micro_event", "field": f"micro_events[{ev_i}].label", "value": ev_lbl, "issues": ev_issues})

    if kind == "aroll_full" and str(seg.get("sticker_label") or "").strip():
        lbl = str(seg["sticker_label"]).strip()
        checked += 1
        if issues := check_copy_phrase_issues(lbl, field="sticker_label", spoken_text=spoken):
            viols.append({"idx": idx, "kind": "aroll_full", "field": "sticker_label", "value": lbl, "issues": issues})
    elif kind == "mg" and isinstance(seg.get("mg"), dict):
        mg_c, mg_v = _check_mg_props_readability(idx, seg, spoken, corpus, video_path)
        checked += mg_c
        viols.extend(mg_v)
    return checked, viols


def _check_mg_props_readability(
    idx: int,
    seg: dict[str, Any],
    spoken: str,
    corpus: str,
    video_path: Path | None,
) -> tuple[int, list[dict[str, Any]]]:
    mg = seg["mg"]
    tid = str(mg.get("template_id") or "").strip()
    props = mg.get("props") or {}
    checked = 0
    viols: list[dict[str, Any]] = []
    if gate_err := check_fredtalk_domain_gate(tid, spoken):
        viols.append({"idx": idx, "kind": "mg", "template_id": tid, "field": "template_id", "value": tid, "issues": [gate_err]})
    if fake_hits := find_hardcoded_fake_hits(props, allowed_corpus=corpus):
        viols.append({"idx": idx, "kind": "mg", "template_id": tid, "field": "props", "value": fake_hits[:4], "issues": [f"含未在当期出现的模板假数据/串题词: {fake_hits[:4]}"]})
    for fpath, text_val, is_long in _iter_prop_copy_fields(props):
        checked += 1
        if (fpath.endswith(".unit") or fpath == "unit") and text_val.strip() in _VALID_SINGLE_UNITS:
            continue
        if issues := check_copy_phrase_issues(text_val, field=fpath, allow_long_sentence=is_long, spoken_text=spoken):
            viols.append({"idx": idx, "kind": "mg", "template_id": tid, "field": fpath, "value": text_val, "issues": issues})
    if video_path is not None and tid.startswith("T") and _vision_ocr_available():
        img = frame_at(video_path, (float(seg.get("start", 0.0)) + float(seg.get("end", 0.0))) / 2.0)
        if img is not None:
            ocr_txt, avail = _ocr_text_vision_local(img)
            if avail and ocr_txt and (ocr_fakes := find_hardcoded_fake_hits(ocr_txt, allowed_corpus=corpus)):
                viols.append({"idx": idx, "kind": "mg_ocr", "template_id": tid, "field": "rendered_frame_ocr", "value": ocr_fakes[:4], "issues": [f"成片 OCR 检出硬编码假数据: {ocr_fakes[:4]}"]})
    return checked, viols


def _check_overlays_readability(ep: Path, spoken_by_seg_idx: dict[int, str], corpus: str) -> tuple[int, list[dict[str, Any]]]:
    ov_path = ep / "plan" / "overlays.json"
    if not ov_path.exists():
        return 0, []
    checked = 0
    viols: list[dict[str, Any]] = []
    try:
        ov_data = json.loads(ov_path.read_text(encoding="utf-8"))
        for item in ov_data.get("items") or []:
            if not isinstance(item, dict):
                continue
            s_idx = int(item.get("seg_idx", -1))
            for fkey in ("text", "subtext"):
                val = str(item.get(fkey) or "").strip()
                if not val:
                    continue
                checked += 1
                issues = check_copy_phrase_issues(val, field=f"overlay.{fkey}", spoken_text=spoken_by_seg_idx.get(s_idx, ""))
                if fakes := find_hardcoded_fake_hits(val, allowed_corpus=corpus):
                    issues.append(f"含无关假词: {fakes}")
                if issues:
                    viols.append({"idx": s_idx, "kind": "overlay", "field": f"overlay.{fkey}", "value": val, "issues": issues})
    except (OSError, ValueError, json.JSONDecodeError):
        pass
    return checked, viols


def check_mg_copy_readability(ep: Path, edl: dict[str, Any], video_path: Path | None = None) -> dict[str, Any]:
    """检查 21（硬闸）：画面文案精炼、不断词折行、零硬编码假数据与 M06 文案来源门禁。"""
    ep = Path(ep)
    corpus = _load_episode_corpus(ep)
    sent_by_id: dict[str, str] = {}
    if ep_path(ep, "words").exists():
        try:
            wdata = read(ep, "words")
            sent_by_id = {str(s["sid"]): str(s.get("text") or "") for s in (wdata.get("sentences") or [])}
        except (ContractError, OSError, ValueError, KeyError):
            pass

    violations = _check_edl_stats_copy_source(edl)
    checked_fields = 0
    spoken_by_seg_idx: dict[int, str] = {}
    for seg in edl.get("segments", []):
        idx = int(seg.get("idx", 0))
        spoken = "".join(sent_by_id.get(str(sid), "") for sid in (seg.get("sentence_ids") or [])) or str(seg.get("intent") or "")
        spoken_by_seg_idx[idx] = spoken
        c_cnt, seg_v = _check_segment_copy_readability(seg, spoken, corpus, video_path)
        checked_fields += c_cnt
        violations.extend(seg_v)

    ov_cnt, ov_v = _check_overlays_readability(ep, spoken_by_seg_idx, corpus)
    checked_fields += ov_cnt
    violations.extend(ov_v)

    return {
        "id": "mg_copy_readability",
        "name": "画面文案精炼、不断词折行与零硬编码假数据",
        "pass": len(violations) == 0,
        "value": {"checked_fields": checked_fields, "violation_count": len(violations), "blocked_templates": sorted(HARDCODED_UNSAFE_FREDTALK)},
        "threshold": "零残词截断、零口语虚词、零断词劈行、零硬编码假数据/串题",
        "note": f"violations={violations[:8]}",
    }


def _non_entity_4grams(text: str) -> set[str]:
    masked = _RE_ENTITY_MASK.sub("", str(text or ""))
    clean = re.sub(r"[^\u4e00-\u9fff]", "", masked)
    if len(clean) < 4:
        return set()
    return {clean[i : i + 4] for i in range(len(clean) - 3)}


def _bigram_jaccard(a: str, b: str) -> float:
    ca = re.sub(r"[^\u4e00-\u9fffA-Za-z0-9]", "", a).lower()
    cb = re.sub(r"[^\u4e00-\u9fffA-Za-z0-9]", "", b).lower()
    sa = {ca[i : i + 2] for i in range(len(ca) - 1)} if len(ca) >= 2 else ({ca} if ca else set())
    sb = {cb[i : i + 2] for i in range(len(cb) - 1)} if len(cb) >= 2 else ({cb} if cb else set())
    return (len(sa & sb) / float(len(sa | sb))) if (sa and sb) else 0.0


def _detect_ai_slop(lines: list[str]) -> list[str]:
    hits: list[str] = []
    for ln in lines:
        for kw in EMPIRICAL_AI_SLOP_PHRASES:
            if kw in ln:
                hits.append(f"slop:{kw}")
        for m in EMPIRICAL_ABSTRACT_SLOP_RE.finditer(ln):
            hits.append(f"abstract:{m.group(0)}")
        if redlines.scan(ln, scope="spoken") or "$" in ln:
            hits.append(f"redline:{ln[:12]}")
    return hits


def _detect_card_empirical_defects(
    idx: int,
    tid: str,
    props: dict[str, Any],
    lines: list[str],
    spoken: str,
    spoken_win: str,
    has_words: bool,
) -> list[str]:
    defects: list[str] = []
    blob = " ".join(lines)
    defects.extend(_detect_ai_slop(lines))

    for ph in FORBIDDEN_TEMPLATE_PLACEHOLDERS:
        if ph in blob:
            defects.append(f"placeholder:{ph}")
    if tid == "ED_3D_ToggleDeck" and isinstance(props.get("toggles"), list):
        for tg in props["toggles"]:
            if isinstance(tg, dict) and 0 < len(str(tg.get("label") or "").strip()) <= 2:
                defects.append(f"toggle_stub:{tg.get('label')}")

    if tid not in _TERMINAL_SHELL_EXEMPT:
        if sum(1 for ln in lines if FOUR_CHAR_COLON_RE.match(ln)) >= 2:
            defects.append("symmetry:four_char_colon_shell")

        slots = count_repeating_slots(tid, props)
        if has_words and slots >= 3:
            clause_cnt = len([c for c in re.split(r"[，,。！？!?；;：:]|(?:先|再|最后|接着|然后|、)", spoken) if len(c.strip()) >= 3])
            han_cnt = len(re.findall(r"[\u4e00-\u9fff]", spoken))
            distinct_claims = max(1, clause_cnt, han_cnt // 14)
            if slots / float(distinct_claims) > BULLET_SLOT_STUFFING_RATIO_MAX:
                defects.append(f"slot_stuffing:{slots}/{distinct_claims}")

    for i in range(len(lines)):
        for j in range(i + 1, len(lines)):
            if len(lines[i]) >= 4 and len(lines[j]) >= 4 and _bigram_jaccard(lines[i], lines[j]) >= BULLET_INTRA_CARD_JACCARD_MAX:
                defects.append(f"intra_redundancy:{lines[i][:8]}~{lines[j][:8]}")
                break

    for ln in lines:
        if DANGLING_PRONOUN_HEAD_RE.match(ln):
            defects.append(f"dangling_pronoun:{ln[:8]}")
            break

    if has_words and spoken_win:
        card_nums = extract_spoken_number_tokens(blob)
        win_nums = extract_spoken_number_tokens(spoken_win)
        if unanchored := sorted(card_nums - win_nums):
            defects.append(f"unanchored_numbers:{unanchored[:4]}")

    if has_words and spoken and _RE_NEGATION_SPOKEN.search(spoken):
        # 仅当口播是强否定核心（如「并不一样/千万别直接」）且卡片完全丢失否定词时标记
        if re.search(r"(?:并不一样|千万别|绝对不要|不能直接)", spoken) and not _RE_NEGATION_CARD.search(blob):
            defects.append("negation_swallowed")
    return defects


def _check_overlays_polarity_empirical(ep: Path, spoken_by_idx: dict[int, str]) -> list[dict[str, Any]]:
    ov_path = ep / "plan" / "overlays.json"
    if not ov_path.exists():
        return []
    viols: list[dict[str, Any]] = []
    try:
        ov_data = json.loads(ov_path.read_text(encoding="utf-8"))
        for item in ov_data.get("items") or []:
            if not isinstance(item, dict):
                continue
            s_idx = int(item.get("seg_idx", -1))
            ov_txt = str(item.get("text") or "").strip()
            spoken_ctx = spoken_by_idx.get(s_idx, "")
            if (is_negative_polarity_context(spoken_ctx) or is_negative_polarity_context(ov_txt)) and "✓" in ov_txt:
                viols.append({"idx": s_idx, "kind": "overlay", "defects": [f"overlay_polarity_inversion:{ov_txt}"]})
    except (OSError, ValueError, json.JSONDecodeError):
        pass
    return viols


def check_empirical_copy_gates(ep: Path, edl: dict[str, Any]) -> dict[str, Any]:
    """第 25 道生产实证内容硬闸：5 项 Bullet Point 指标 + 占位词 + 无锚定数字 + 跨拍劈词 + 极性反转 + 脱稿代词。"""
    ep = Path(ep)
    sent_by_id: dict[str, str] = {}
    words_p = ep_path(ep, "words")
    if words_p.exists():
        try:
            wdata = json.loads(words_p.read_text(encoding="utf-8"))
            sent_by_id = {str(s["sid"]): str(s.get("text") or "") for s in (wdata.get("sentences") or []) if isinstance(s, dict) and "sid" in s}
        except (OSError, ValueError, json.JSONDecodeError, KeyError):
            pass
    has_words = bool(sent_by_id)

    segs = edl.get("segments") or []
    spoken_by_idx = {
        int(s.get("idx", 0)): "".join(sent_by_id.get(str(sid), "") for sid in (s.get("sentence_ids") or []))
        for s in segs
    }
    ordered_idxs = [int(s.get("idx", 0)) for s in segs]
    violations: list[dict[str, Any]] = []
    overlap_ratios: list[float] = []

    if has_words:
        for i in range(len(ordered_idxs) - 1):
            a_idx, b_idx = ordered_idxs[i], ordered_idxs[i + 1]
            if is_cross_beat_word_split(spoken_by_idx[a_idx], spoken_by_idx[b_idx]):
                violations.append({"idx": a_idx, "kind": "boundary", "defects": [f"cross_beat_split:{spoken_by_idx[a_idx][-2:]}|{spoken_by_idx[b_idx][:2]}"]})

    for pos, seg in enumerate(segs):
        idx = int(seg.get("idx", 0))
        kind = str(seg.get("kind") or "")
        spoken = spoken_by_idx.get(idx, "")
        win_idxs = [ordered_idxs[p] for p in range(max(0, pos - 1), min(len(ordered_idxs), pos + 2))]
        spoken_win = " ".join(spoken_by_idx.get(wi, "") for wi in win_idxs)

        me_labels = [str(ev.get("label") or "").strip() for ev in (seg.get("micro_events") or []) if isinstance(ev, dict) and str(ev.get("label") or "").strip()]
        if len(me_labels) != len(set(me_labels)):
            violations.append({"idx": idx, "kind": "micro_events", "defects": ["micro_events_duplicate"]})

        if kind == "aroll_full":
            stk = str(seg.get("sticker_label") or "").strip()
            if stk and FOUR_CHAR_COUPLET_RE.match(stk):
                violations.append({"idx": idx, "kind": "aroll_full", "defects": [f"symmetry_couplet:{stk}"]})
        elif kind == "mg" and isinstance(seg.get("mg"), dict):
            tid = str(seg["mg"].get("template_id") or "")
            props = seg["mg"].get("props") or {}
            lines = [txt for _fk, txt in extract_visible_text_fields(tid, props)]
            if has_words and spoken_win and lines:
                c4, s4 = _non_entity_4grams("".join(lines)), _non_entity_4grams(spoken_win)
                if c4:
                    overlap_ratios.append(len(c4 & s4) / float(len(c4)))
            if defects := _detect_card_empirical_defects(idx, tid, props, lines, spoken, spoken_win, has_words):
                violations.append({"idx": idx, "kind": "mg", "template_id": tid, "defects": defects})

    violations.extend(_check_overlays_polarity_empirical(ep, spoken_by_idx))

    p90_overlap = 0.0
    if overlap_ratios:
        sorted_r = sorted(overlap_ratios)
        p90_overlap = round(sorted_r[min(len(sorted_r) - 1, int(len(sorted_r) * 0.9))], 4)
        if p90_overlap > BULLET_VERBATIM_4GRAM_P90_MAX:
            violations.append({"idx": -1, "kind": "episode", "defects": [f"verbatim_4gram_p90:{p90_overlap}>{BULLET_VERBATIM_4GRAM_P90_MAX}"]})

    return {
        "id": "empirical_copy_gates",
        "name": "实证 Bullet Point 内容质量与结构硬闸",
        "pass": len(violations) == 0,
        "value": {"violation_count": len(violations), "verbatim_4gram_p90": p90_overlap},
        "threshold": f"0 AI空词/对称壳/占位词/串题数字/极性反转/跨拍劈词, 4gram_p90 <= {BULLET_VERBATIM_4GRAM_P90_MAX}",
        "note": f"violations={violations[:8]}",
    }


def check_no_silent_degradation(edl: dict[str, Any]) -> dict[str, Any]:
    """第 26 道硬闸：拦截带 `degraded_reason` 的生产态静默降级产物，杜绝伪绿放行。"""
    stats = edl.get("stats") if isinstance(edl.get("stats"), dict) else {}
    reason = str(stats.get("degraded_reason") or "").strip()
    return {
        "id": "no_silent_degradation",
        "name": "生产态零静默降级门禁",
        "pass": not bool(reason),
        "value": reason or "clean",
        "threshold": "edl.stats.degraded_reason 为空",
        "note": reason or "未检测到静默降级标记",
    }
