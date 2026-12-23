"""M04 定稿模块：读取/转写口喷，去废词保原话 + Fact-Lock 核对台账，输出 02_script.md、work/m04/fact_lock.json 和 teleprompter.html。"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from shared import contract

from .fact_lock import polish_and_fact_lock, render_script_md
from .ingest import load_riff_text
from .linter import lint_spoken_script
from .teleprompter import generate_teleprompter_html


def _resolve_track(ep: Path, opts: dict[str, Any]) -> str:
    if opts.get("track"):
        return str(opts["track"]).strip()
    topic_p = contract.ep_path(ep, "topic")
    if topic_p.exists():
        try:
            obj = json.loads(topic_p.read_text(encoding="utf-8"))
            if isinstance(obj, dict) and obj.get("track"):
                return str(obj["track"]).strip()
        except Exception:
            pass
    return "auto"


def run(ep: Path, opts: dict[str, Any] | None = None) -> dict[str, Any]:
    """执行 M04 全部原子步（4.1 口喷读取/转写 -> 4.2 去废词保原话 -> 4.3 Fact-Lock -> 4.4 定稿与提词页）。"""
    ep = Path(ep).resolve()
    opts = opts or {}

    fc_path = contract.ep_path(ep, "fact_check")
    if not fc_path.exists():
        raise contract.ContractError(f"缺少上游事实核查台账：{fc_path}")
    fact_check_md = fc_path.read_text(encoding="utf-8")

    # 4.1 读取或转写口喷
    riff_text, ingest_meta = load_riff_text(ep, opts)
    track = _resolve_track(ep, opts)

    # 4.2 + 4.3 去废词保原话 + Fact-Lock 对台账 + 口播清垢报告
    lines, changes, audit = polish_and_fact_lock(riff_text, fact_check_md, track=track)

    # 写入 work/m04/fact_lock.json
    fact_lock_payload = {"changes": changes}
    fl_path = contract.write(ep, "fact_lock", fact_lock_payload)

    # 4.4 写入 02_script.md（一行一句）和 teleprompter.html
    script_md = render_script_md(lines)
    script_path = contract.ep_path(ep, "script")
    script_path.parent.mkdir(parents=True, exist_ok=True)
    script_path.write_text(script_md, encoding="utf-8")

    tp_path = contract.ep_path(ep, "teleprompter")
    generate_teleprompter_html(
        lines,
        tp_path,
        title=ep.name,
        lint_report=audit.get("spoken_lint"),
    )

    return {
        **ingest_meta,
        "track": track,
        "script_path": str(script_path),
        "fact_lock_path": str(fl_path),
        "teleprompter_path": str(tp_path),
        "changes_count": len(changes),
        **audit,
    }
