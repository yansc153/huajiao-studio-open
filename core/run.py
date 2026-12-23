#!/usr/bin/env python3
"""Huajiao Studio Open Edition CLI entry point (M01-M10)."""
from __future__ import annotations

import argparse
import importlib
import json
import sys
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from shared import contract  # noqa: E402

MODULES = {
    "M01": "m01_topic", "M02": "m02_broll", "M03": "m03_draft", "M04": "m04_final",
    "M05": "m05_cut", "M06": "m06_plan", "M07": "m07_mg", "M08": "m08_compose",
    "M09": "m09_qc", "M10": "m10_cover",
}
ORDER = list(MODULES)


def _norm(s: str) -> str:
    return f"M{int(s.upper().replace('M', '')):02d}"


def run_step(ep: Path, step: str, opts: dict) -> dict:
    mod = importlib.import_module(f"modules.{MODULES[step]}")
    t0 = time.time()
    state_p = ep / "state.json"
    state = json.loads(state_p.read_text(encoding="utf-8")) if state_p.exists() else {"steps": {}}
    try:
        summary = mod.run(ep, opts) or {}
        state["steps"][step] = {"status": "done", "at": time.strftime("%Y-%m-%dT%H:%M:%S"), "secs": round(time.time() - t0, 1), "summary": summary}
        return summary
    except contract.HumanCheckpointPending as e:
        state["steps"][step] = {"status": "pending_human", "at": time.strftime("%Y-%m-%dT%H:%M:%S"), "reason": str(e)}
        raise
    except Exception as e:
        state["steps"][step] = {"status": "failed", "at": time.strftime("%Y-%m-%dT%H:%M:%S"), "error": f"{type(e).__name__}: {e}"}
        raise
    finally:
        state_p.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


def main() -> int:
    ap = argparse.ArgumentParser(description="Huajiao Studio Open Edition pipeline (M01-M10)")
    ap.add_argument("--ep", required=True, help="Episode directory path")
    ap.add_argument("--step", help="Single step, e.g. M06 or M10")
    ap.add_argument("--from", dest="frm", help="Start step (default M01)")
    ap.add_argument("--to", help="End step (default M10)")
    ap.add_argument("--opt", action="append", default=[], help="k=v option, repeatable")
    a = ap.parse_args()
    ep = Path(a.ep).resolve()
    ep.mkdir(parents=True, exist_ok=True)
    opts = dict(o.split("=", 1) for o in a.opt)
    if a.step:
        steps = [_norm(a.step)]
    else:
        i, j = ORDER.index(_norm(a.frm or "M01")), ORDER.index(_norm(a.to or "M10"))
        steps = ORDER[i : j + 1]
    for s in steps:
        print(f"[run] {s} {MODULES[s]} …", flush=True)
        try:
            print(json.dumps(run_step(ep, s, dict(opts)), ensure_ascii=False)[:2000])
        except contract.HumanCheckpointPending as e:
            print(f"[checkpoint] {e}", flush=True)
            return 2
        except Exception:
            traceback.print_exc()
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
