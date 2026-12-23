"""契约工具：所有模块读写期目录文件都走这里。本文件只读，模块不许改。"""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator

ROOT = Path(__file__).resolve().parents[1]
_LAYOUT = json.loads((ROOT / "contracts" / "layout.json").read_text(encoding="utf-8"))["files"]
_SCHEMA_DIR = ROOT / "contracts" / "schemas"
_PATHS_RAW = json.loads((ROOT / "shared" / "paths.json").read_text(encoding="utf-8"))


class ContractError(Exception):
    pass


class HumanCheckpointPending(RuntimeError):
    """需要人工先完成上游动作（选稿、口喷、录原片）后再继续执行。"""
    pass


def _resolve_project_root() -> Path:
    env_root = os.environ.get("HJ_PROJECT_ROOT", "").strip()
    if env_root:
        return Path(env_root).expanduser().resolve()
    raw = str(_PATHS_RAW.get("project_root") or "").strip()
    if not raw or raw == ".":
        return ROOT.parent.resolve()
    return Path(raw).expanduser().resolve()


def _resolve_rel(root: Path, val: str) -> str:
    p = Path(val).expanduser()
    if p.is_absolute():
        return str(p)
    return str((root / p).resolve())


def paths() -> dict[str, Any]:
    """外部路径表。相对路径以 project_root 解析成绝对路径，支持环境变量覆盖。"""
    root = _resolve_project_root()
    out: dict[str, Any] = {}
    for k, v in _PATHS_RAW.items():
        if k == "project_root":
            out[k] = str(root)
        elif k.startswith("_") or k in ("gflow_project", "gflow_model"):
            out[k] = v
        elif k == "llm":
            llm_cfg = json.loads(json.dumps(v))
            env_base = os.environ.get("HJ_LLM_BASE_URL", "").strip()
            env_key = os.environ.get("HJ_LLM_API_KEY", "").strip()
            backends = llm_cfg.get("backends") or []
            if env_base and backends:
                backends[0]["base_url"] = env_base.rstrip("/")
            if env_key:
                llm_cfg["api_key"] = env_key
                if backends:
                    backends[0]["api_key"] = env_key
            out[k] = llm_cfg
        elif k == "gflow_bin":
            out[k] = v
        elif isinstance(v, str) and not Path(v).is_absolute():
            out[k] = _resolve_rel(root, v)
        else:
            out[k] = v

    if env_mr := os.environ.get("PUBLISH_REPO", "").strip():
        out["publish_repo"] = _resolve_rel(root, env_mr)
    if env_mroot := os.environ.get("PUBLISH_ROOT", "").strip():
        out["publish_root"] = _resolve_rel(root, env_mroot)
    if env_gf := os.environ.get("GFLOW_BIN", "").strip():
        out["gflow_bin"] = str(Path(env_gf).expanduser())
    if env_gfp := os.environ.get("GFLOW_PROJECT_ID", "").strip():
        out["gflow_project"] = env_gfp
    return out


def palette() -> dict[str, str]:
    """方案 A 唯一色板。"""
    return json.loads((ROOT / "shared" / "palette.json").read_text(encoding="utf-8"))


def locked_audio() -> dict[str, Any]:
    return json.loads((ROOT / "shared" / "locked_audio.json").read_text(encoding="utf-8"))


def ep_path(ep: str | Path, key: str) -> Path:
    if key not in _LAYOUT:
        raise ContractError(f"layout 里没有 {key}")
    return Path(ep) / _LAYOUT[key]["path"]


def owner(key: str) -> str:
    return _LAYOUT[key]["owner"]


def load_schema(name: str) -> dict[str, Any]:
    return json.loads((_SCHEMA_DIR / f"{name}.schema.json").read_text(encoding="utf-8"))


def validate(obj: Any, name: str) -> list[str]:
    v = Draft202012Validator(load_schema(name))
    return [f"{'/'.join(map(str, e.path)) or '<root>'}: {e.message}" for e in v.iter_errors(obj)]


def read(ep: str | Path, key: str) -> Any:
    p = ep_path(ep, key)
    if not p.exists():
        raise ContractError(f"缺少上游文件 {p}")
    obj = json.loads(p.read_text(encoding="utf-8"))
    schema = _LAYOUT[key].get("schema")
    if schema:
        errs = validate(obj, schema)
        if errs:
            raise ContractError(f"{p} 不符合 {schema}: " + "; ".join(errs[:5]))
    return obj


def write(ep: str | Path, key: str, obj: Any) -> Path:
    """校验后原子写入。不合契约直接抛错，不落盘。"""
    schema = _LAYOUT[key].get("schema")
    if schema:
        errs = validate(obj, schema)
        if errs:
            raise ContractError(f"{key} 不符合 {schema}: " + "; ".join(errs[:8]))
    p = ep_path(ep, key)
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=p.parent, suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
    os.replace(tmp, p)
    return p


def work_dir(ep: str | Path, module: str) -> Path:
    d = Path(ep) / "work" / module
    d.mkdir(parents=True, exist_ok=True)
    return d
