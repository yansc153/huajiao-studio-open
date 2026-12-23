"""红线扫描。词表唯一来源：02_资料库/rules/persona_and_redlines.yaml。

scope:
  spoken          口播稿（M03/M04）：自我履历、敏感话题、导流词、AI 套话、竞品平台、对比否定句式、$
  publish         四端文案（M11）：同 spoken，另含 platform_lexicon 禁用标签（如 #科技猎手、#花椒Pepper）
  publish_backend 麦田后台元数据：同 publish，但豁免竞品平台词
  cover           封面文字（M10）：自我履历、敏感话题、导流词、AI 套话、竞品平台、对比否定句式、$
  sourcing        选题采集（M01）：仅读取 YAML hard_redlines.step1_sourcing_redline_scope
"""
from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

from shared.contract import paths

VALID_SCOPES = ("spoken", "publish", "publish_backend", "cover", "sourcing")
_BASE_CATEGORIES = (
    "banned_self_claims",
    "banned_sensitive_topics",
    "banned_spoken_cta_words",
    "banned_ai_cliches",
    "banned_competitor_platforms",
)


@lru_cache(maxsize=4)
def _load_yaml(yaml_path: str, mtime_ns: int) -> dict[str, Any]:
    del mtime_ns  # cache invalidation key
    return yaml.safe_load(Path(yaml_path).read_text(encoding="utf-8")) or {}


def _doc() -> dict[str, Any]:
    p = Path(paths()["redlines_yaml"])
    return _load_yaml(str(p), p.stat().st_mtime_ns)


def _rules_for_scope(scope: str) -> dict[str, Any]:
    if scope not in VALID_SCOPES:
        raise ValueError(f"未知 redlines scope={scope!r}，允许: {VALID_SCOPES}")
    d = _doc()
    hr = d.get("hard_redlines") or {}
    entries: list[tuple[str, str]] = []

    if scope == "sourcing":
        cats = tuple(hr.get("step1_sourcing_redline_scope") or ("banned_sensitive_topics",))
        for cat in cats:
            for w in hr.get(cat, []) or []:
                if isinstance(w, str) and w.strip():
                    entries.append((cat, w))
        return {"entries": _dedup_sort(entries), "regexes": [], "check_dollar": False}

    cats_list = list(_BASE_CATEGORIES)
    if scope == "publish_backend":
        cats_list = [c for c in cats_list if c != "banned_competitor_platforms"]

    for cat in cats_list:
        for w in hr.get(cat, []) or []:
            if isinstance(w, str) and w.strip():
                entries.append((cat, w))

    if scope in ("publish", "publish_backend"):
        lex = d.get("platform_lexicon") or {}
        for plat_cfg in lex.values():
            if not isinstance(plat_cfg, dict):
                continue
            for tag in plat_cfg.get("forbidden_tags") or []:
                if isinstance(tag, str) and tag.strip():
                    entries.append(("forbidden_tag", tag))

    return {
        "entries": _dedup_sort(entries),
        "regexes": list(hr.get("contrast_negation_regexes") or []),
        "check_dollar": True,
    }


def _dedup_sort(entries: list[tuple[str, str]]) -> list[tuple[str, str]]:
    seen: set[str] = set()
    out: list[tuple[str, str]] = []
    for cat, w in sorted(entries, key=lambda x: len(x[1]), reverse=True):
        key = w.lower()
        if key not in seen:
            seen.add(key)
            out.append((cat, w))
    return out


def scan(text: str, scope: str = "spoken") -> list[dict[str, str]]:
    r = _rules_for_scope(scope)
    hits: list[dict[str, str]] = []
    low = text.lower()
    for cat, w in r["entries"]:
        if w.lower() in low:
            hits.append({"type": "banned_word", "match": w, "category": cat, "scope": scope})
    for rx in r["regexes"]:
        for m in re.finditer(rx, text):
            hits.append({"type": "contrast_negation", "match": m.group(0), "category": "contrast_negation", "scope": scope})
    if r["check_dollar"] and "$" in text:
        hits.append({"type": "dollar_sign", "match": "$", "category": "dollar_sign", "scope": scope})
    return hits
