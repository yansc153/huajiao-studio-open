"""M03 初稿模块：根据 topic.json 和 broll/inventory.json 生成 02_fact_check.md 与 02_script_draft.md。"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from shared import contract

from .draft_engine import generate_draft_and_ammo
from .fact_check import build_fact_check


def run(ep: Path, opts: dict[str, Any] | None = None) -> dict[str, Any]:
    """执行 M03 全部原子步（3.1 核查台账 -> 3.2 口播初稿 -> 3.3 红线与数字审查 -> 3.4 弹药卡落盘）。"""
    ep = Path(ep).resolve()
    opts = opts or {}

    topic = contract.read(ep, "topic")
    inventory = contract.read(ep, "inventory")

    # 3.1 生成并写入事实核查台账
    fact_check_md, facts = build_fact_check(topic, inventory, use_llm=True)
    fc_path = contract.ep_path(ep, "fact_check")
    fc_path.parent.mkdir(parents=True, exist_ok=True)
    fc_path.write_text(fact_check_md, encoding="utf-8")

    # 3.2 - 3.4 生成弹药卡与口播初稿（内置红线零命中 + 数字对台账审查）
    draft_md, meta = generate_draft_and_ammo(topic, inventory, fact_check_md)
    draft_path = contract.ep_path(ep, "script_draft")
    draft_path.parent.mkdir(parents=True, exist_ok=True)
    draft_path.write_text(draft_md, encoding="utf-8")

    summary = {
        "ep_id": topic.get("ep_id", ep.name),
        "fact_check_path": str(fc_path),
        "script_draft_path": str(draft_path),
        "facts_count": len(facts),
        **meta,
    }
    work = contract.work_dir(ep, "m03")
    (work / "m03_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return summary
