"""Step 6.2: Build and cache semantic index for the 140-template MG catalog.

Reads `shared.contract.paths()["mg_catalog"]` and generates a cached index at
`work/m06/mg_index.json` (also reusing a module-level cache keyed by catalog
SHA256 so the 140-template LLM indexing only needs to run once per catalog
version). Each template maps to:
  - summary: one-sentence description of what the template expresses
  - beat_types: list of applicable contract beat_type enum values
  - required_data: data kind (number/compare/steps/list/concept/code/ui/none)
  - has_unsafe_numbers: whether required props force pixel coords or floats
"""
from __future__ import annotations

import hashlib
import json
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

from shared import contract
from shared.llm import chat_json

BEAT_TYPES: tuple[str, ...] = (
    "claim",
    "number",
    "compare",
    "process",
    "example",
    "emotion",
    "punchline",
    "hook",
    "cta",
)

_MODULE_CACHE_PATH = Path(__file__).resolve().parent / "mg_index_cache.json"

_SCENE_TO_BEAT_TYPES: dict[str, list[str]] = {
    "硬核数据冲击": ["number", "hook", "claim"],
    "榜单表格横测": ["number", "compare", "claim"],
    "前后对比": ["compare", "claim", "punchline"],
    "误区反转": ["punchline", "compare", "claim"],
    "流程演进": ["process", "example"],
    "机制透视": ["process", "claim", "example"],
    "时间线演进": ["process", "number", "example"],
    "结构清单": ["claim", "process", "cta"],
    "清单问答收口": ["cta", "claim", "punchline"],
    "概念拆解": ["claim", "example"],
    "比喻映射": ["example", "claim"],
    "文档代码聚焦": ["example", "process"],
    "终端配置": ["process", "example"],
    "UI交互实操": ["process", "example"],
    "对话提示词": ["example", "process"],
    "工具开源卡": ["example", "number", "claim"],
    "多画面编排": ["example", "compare"],
    "开场结果钩子": ["hook", "number", "claim"],
    "章节转场": ["hook", "claim", "process"],
    "新闻热点速览": ["hook", "example", "number"],
}

_COORD_KEYS = {
    "box", "cx", "cy", "x", "y", "w", "h", "rest", "dim", "zoom",
    "radius", "sourceDuration", "rampIn", "rampOut",
}


def load_mg_catalog() -> dict[str, dict[str, Any]]:
    """Load the 140-template MG catalog keyed by template id."""
    cat_path = Path(contract.paths()["mg_catalog"])
    raw = json.loads(cat_path.read_text(encoding="utf-8"))
    out: dict[str, dict[str, Any]] = {}
    for v in raw.values():
        if isinstance(v, list):
            for item in v:
                if isinstance(item, dict) and "id" in item:
                    out[item["id"]] = item
    return out


def _catalog_hash() -> str:
    cat_path = Path(contract.paths()["mg_catalog"])
    return hashlib.sha256(cat_path.read_bytes()).hexdigest()[:16]


def _has_unsafe_required_numbers(comp: dict[str, Any]) -> bool:
    """Detect templates whose required fields force arbitrary coords/floats not in fact-check."""
    ps = comp.get("props_schema", {})
    for k, spec in ps.items():
        if not isinstance(spec, dict) or not spec.get("required"):
            continue
        if k in _COORD_KEYS:
            return True
        if spec.get("type") == "array" and isinstance(spec.get("item_schema"), dict):
            for ik, ispec in spec["item_schema"].items():
                if isinstance(ispec, dict) and ispec.get("required"):
                    if ik in _COORD_KEYS:
                        return True
                    if ik in ("score", "src", "duration", "sectionIndex") and ispec.get("type") == "number":
                        return True
    return False


def _infer_required_data(comp: dict[str, Any]) -> str:
    scene = str(comp.get("scene", ""))
    ps = comp.get("props_schema", {})
    req_keys = [k for k, v in ps.items() if isinstance(v, dict) and v.get("required")]
    req_str = " ".join(req_keys).lower()
    if any(k in scene for k in ("数据", "榜单")) or any(w in req_str for w in ("stat", "value", "price", "metric", "count", "num", "pct", "rate")):
        return "number"
    if any(k in scene for k in ("对比", "反转")) or any(w in req_str for w in ("before", "after", "left", "right", "myth", "truth", "old", "new")):
        return "compare"
    if any(k in scene for k in ("流程", "机制", "时间线")) or any(w in req_str for w in ("steps", "lanes", "nodes", "stages", "timeline")):
        return "steps"
    if any(k in scene for k in ("清单", "收口")) or any(w in req_str for w in ("items", "lines", "points", "checklist")):
        return "list"
    if any(k in scene for k in ("代码", "终端", "文档")):
        return "code"
    if any(k in scene for k in ("UI", "交互", "对话")):
        return "ui"
    return "concept"


def _fallback_entry(comp: dict[str, Any]) -> dict[str, Any]:
    scene = str(comp.get("scene", ""))
    bts = list(_SCENE_TO_BEAT_TYPES.get(scene, ["claim", "example"]))
    title = str(comp.get("title", comp["id"]))
    change = str(comp.get("change", ""))
    summary = f"{title}：{change[:42]}" if change else title
    return {
        "id": comp["id"],
        "title": title,
        "scene": scene,
        "summary": summary,
        "beat_types": bts,
        "required_data": _infer_required_data(comp),
        "min_duration_s": float(comp.get("min_duration_s", 2.5)),
        "max_duration_s": float(comp.get("max_duration_s", 7.0)),
        "settle_time_s": float(comp.get("settle_time_s", 2.5)),
        "canvas_polarity": str(comp.get("canvas_polarity", "light_paper")),
        "uses_static_file": bool(comp.get("uses_static_file", False)),
        "has_unsafe_numbers": _has_unsafe_required_numbers(comp),
        "required_fields": [k for k, v in comp.get("props_schema", {}).items() if isinstance(v, dict) and v.get("required")],
        "match_keywords": list(comp.get("match_keywords", [])),
        "slot_count": _slot_count(comp),
        "layout": _layout_of(comp),
    }


def _slot_count(comp: dict[str, Any]) -> int:
    ps = comp.get("props_schema") or {}
    arrays: list[int] = []
    required = 0
    for spec in ps.values():
        if not isinstance(spec, dict):
            continue
        if spec.get("type") == "array":
            arrays.append(int(spec.get("max_items") or spec.get("min_items") or 3))
        elif spec.get("required"):
            required += 1
    if arrays:
        return max(1, min(6, max(arrays)))
    return max(1, min(6, required or 1))


def _layout_of(comp: dict[str, Any]) -> str:
    scene = str(comp.get("scene", ""))
    if any(k in scene for k in ("数据", "榜单")):
        return "stat"
    if any(k in scene for k in ("对比", "反转")):
        return "compare"
    if any(k in scene for k in ("流程", "时间线", "机制")):
        return "process"
    if any(k in scene for k in ("清单", "收口")):
        return "list"
    return "concept"


def _attach_layout(entries: dict[str, dict[str, Any]], cat: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    for cid, ent in entries.items():
        comp = cat.get(cid, {})
        ent["slot_count"] = int(ent.get("slot_count") or _slot_count(comp))
        ent["layout"] = str(ent.get("layout") or _layout_of(comp))
    return entries


def _index_batch_llm(batch: list[dict[str, Any]]) -> list[dict[str, Any]]:
    compact = [
        {"id": c["id"], "t": c.get("title", ""), "s": c.get("scene", ""), "c": str(c.get("change", ""))[:50]}
        for c in batch
    ]
    prompt = (
        "为每个 MG 模板输出简短 summary(<=20字)、beat_types(1-2个，来自"
        f"{list(BEAT_TYPES)})、required_data(number/compare/steps/list/concept/code/ui/none)。\n"
        f"{json.dumps(compact, ensure_ascii=False)}\n"
        '只输出紧凑 JSON：{"items":[{"id":"...","summary":"...","beat_types":["..."],"required_data":"..."}]}'
    )
    resp = chat_json(prompt, tier="fast", timeout=40, retries=0)
    return resp.get("items", []) if isinstance(resp, dict) else (resp if isinstance(resp, list) else [])


def _try_load_cache(path: Path, cat_hash: str, expected_len: int) -> dict[str, dict[str, Any]] | None:
    if not path.exists():
        return None
    try:
        cached = json.loads(path.read_text(encoding="utf-8"))
        if cached.get("catalog_hash") == cat_hash and isinstance(cached.get("templates"), dict):
            if len(cached["templates"]) == expected_len:
                return cached["templates"]
    except Exception:
        return None
    return None


def build_or_load_mg_index(ep: Path, *, use_llm: bool = True) -> dict[str, dict[str, Any]]:
    """Build or load cached `work/m06/mg_index.json`."""
    wdir = contract.work_dir(ep, "m06")
    ep_cache = wdir / "mg_index.json"
    cat = load_mg_catalog()
    cat_hash = _catalog_hash()

    # 1. Check episode cache
    loaded = _try_load_cache(ep_cache, cat_hash, len(cat))
    if loaded is not None:
        return _attach_layout(loaded, cat)

    # 2. Check module-level cache (generated once per catalog version)
    loaded = _try_load_cache(_MODULE_CACHE_PATH, cat_hash, len(cat))
    if loaded is not None:
        loaded = _attach_layout(loaded, cat)
        ep_cache.write_text(
            json.dumps({"catalog_hash": cat_hash, "count": len(loaded), "templates": loaded}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        return loaded

    # 3. Build from catalog + parallel compact LLM enrichment
    entries: dict[str, dict[str, Any]] = {cid: _fallback_entry(comp) for cid, comp in cat.items()}

    degraded_batches: list[str] = []
    if use_llm:
        comp_list = list(cat.values())
        batches = [comp_list[i:i + 20] for i in range(0, len(comp_list), 20)]
        with ThreadPoolExecutor(max_workers=2) as ex:
            futs = [ex.submit(_index_batch_llm, b) for b in batches]
            for fut in as_completed(futs):
                try:
                    items = fut.result()
                except Exception as exc:  # noqa: BLE001
                    degraded_batches.append(f"{type(exc).__name__}: {exc}")
                    continue
                for it in items:
                    if not isinstance(it, dict):
                        continue
                    cid = str(it.get("id", ""))
                    if cid not in entries:
                        continue
                    summary = str(it.get("summary", "")).strip()
                    if summary:
                        entries[cid]["summary"] = summary
                    bts = [b for b in (it.get("beat_types") or []) if b in BEAT_TYPES]
                    if bts:
                        entries[cid]["beat_types"] = bts
                    rd = str(it.get("required_data", "")).strip()
                    if rd in ("number", "compare", "steps", "list", "concept", "code", "ui", "none"):
                        entries[cid]["required_data"] = rd

    payload: dict[str, Any] = {"catalog_hash": cat_hash, "count": len(entries), "templates": entries}
    if degraded_batches:
        payload["degraded_reason"] = f"mg_index LLM 批次失败 {len(degraded_batches)}/{len(batches)}: {degraded_batches[0]}"
    blob = json.dumps(payload, ensure_ascii=False, indent=2)
    ep_cache.write_text(blob, encoding="utf-8")
    try:
        _MODULE_CACHE_PATH.write_text(blob, encoding="utf-8")
    except Exception:
        pass
    return entries
