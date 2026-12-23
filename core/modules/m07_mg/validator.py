"""M07 MG props 严格校验器。

规则（contracts/INTERFACE.md & M07 模块说明）：
- M07 不做任何选择，也不自动截断或静默补全缺省字段（截断是 M06 的责任）。
- props 缺必填字段、类型错误、超 max_chars / max_items 时直接抛出 MGValidationError，
  并在错误信息中标明具体的 template_id 和错误原因。
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from shared.contract import paths
from shared.copy_rules import HARDCODED_UNSAFE_FREDTALK, find_hardcoded_fake_hits


class MGValidationError(ValueError):
    """MG 模板或 props 校验失败时抛出，始终包含 template_id。"""


def load_catalog(catalog_path: Path | str | None = None) -> dict[str, Any]:
    cp = Path(catalog_path) if catalog_path else Path(paths()["mg_catalog"])
    if not cp.exists():
        raise FileNotFoundError(f"找不到 MG catalog 文件: {cp}")
    return json.loads(cp.read_text(encoding="utf-8"))


def get_template_spec(template_id: str, catalog: dict[str, Any] | None = None) -> dict[str, Any]:
    if str(template_id or "").startswith("ED_"):
        from modules.m07_mg.runtime.registry import (
            EDITORIAL_2D_LAYOUTS,
            available_3d_molds,
            load_3d_specs,
        )

        if template_id in EDITORIAL_2D_LAYOUTS:
            return EDITORIAL_2D_LAYOUTS[template_id]
        specs_3d = load_3d_specs()
        ready = available_3d_molds()
        if template_id in specs_3d and template_id in ready:
            return specs_3d[template_id]
        if template_id in specs_3d:
            raise MGValidationError(
                f"template_id={template_id!r} 已登记但缺少 JS 模具文件 (可用: {ready})"
            )
        raise MGValidationError(f"template_id={template_id!r} 不存在于方案 A 版式或 3D 模具中")

    cat = catalog or load_catalog()
    for comp in cat.get("components") or []:
        if comp.get("id") == template_id or comp.get("base_code") == template_id:
            return comp
    raise MGValidationError(f"template_id={template_id!r} 不存在于 catalog_3x4.json 中")


def _is_number(val: Any) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool)


def _is_field_map(schema_obj: Any) -> bool:
    """区分嵌套对象字段表（如 {title: {type: ...}, tag: {type: ...}}）和单一原始类型定义（如 {type: 'string'}）。"""
    if not isinstance(schema_obj, dict) or not schema_obj:
        return False
    if "type" in schema_obj and isinstance(schema_obj["type"], str):
        return False
    return all(isinstance(v, dict) for v in schema_obj.values())


def _validate_field_value(
    template_id: str,
    field_path: str,
    val: Any,
    f_spec: dict[str, Any],
    errors: list[str],
) -> None:
    expected_t = str(f_spec.get("type") or "")

    if expected_t == "string":
        if not isinstance(val, str):
            errors.append(f"{field_path}: 期望 string，实际为 {type(val).__name__}")
            return
        max_c = int(f_spec.get("max_chars") or 0)
        if max_c > 0 and len(val) > max_c:
            errors.append(
                f"{field_path}: 长度 {len(val)} 超过上限 max_chars={max_c}（禁止自动截断，值={val!r}）"
            )
    elif expected_t == "number":
        if not _is_number(val):
            errors.append(f"{field_path}: 期望 number，实际为 {type(val).__name__}")
    elif expected_t == "boolean":
        if not isinstance(val, bool):
            errors.append(f"{field_path}: 期望 boolean，实际为 {type(val).__name__}")
    elif expected_t == "object":
        if not isinstance(val, dict):
            errors.append(f"{field_path}: 期望 object，实际为 {type(val).__name__}")
            return
        sub_schema = f_spec.get("item_schema")
        if _is_field_map(sub_schema):
            _validate_object_fields(template_id, field_path, val, sub_schema, errors)
    elif expected_t == "array":
        if not isinstance(val, list):
            errors.append(f"{field_path}: 期望 array，实际为 {type(val).__name__}")
            return
        max_items = int(f_spec.get("max_items") or 0)
        if max_items > 0 and len(val) > max_items:
            errors.append(
                f"{field_path}: 数组长度 {len(val)} 超过上限 max_items={max_items}（禁止自动截断）"
            )
        item_schema = f_spec.get("item_schema")
        if _is_field_map(item_schema):
            for idx, elem in enumerate(val):
                elem_path = f"{field_path}[{idx}]"
                if not isinstance(elem, dict):
                    errors.append(f"{elem_path}: 期望 object，实际为 {type(elem).__name__}")
                    continue
                _validate_object_fields(template_id, elem_path, elem, item_schema, errors)
        else:
            item_t = str(item_schema.get("type") or "") if isinstance(item_schema, dict) else ""
            item_max_c = int(
                (item_schema.get("max_chars") if isinstance(item_schema, dict) else 0)
                or f_spec.get("max_chars")
                or 0
            )
            for idx, elem in enumerate(val):
                elem_path = f"{field_path}[{idx}]"
                if item_t == "string" and not isinstance(elem, str):
                    errors.append(f"{elem_path}: 期望 string，实际为 {type(elem).__name__}")
                elif item_t == "number" and not _is_number(elem):
                    errors.append(f"{elem_path}: 期望 number，实际为 {type(elem).__name__}")
                elif item_t == "boolean" and not isinstance(elem, bool):
                    errors.append(f"{elem_path}: 期望 boolean，实际为 {type(elem).__name__}")
                if isinstance(elem, str) and item_max_c > 0 and len(elem) > item_max_c:
                    errors.append(
                        f"{elem_path}: 长度 {len(elem)} 超过上限 max_chars={item_max_c}（禁止自动截断，值={elem!r}）"
                    )


def _validate_object_fields(
    template_id: str,
    prefix: str,
    obj: dict[str, Any],
    schema_map: dict[str, Any],
    errors: list[str],
) -> None:
    for key, f_spec in schema_map.items():
        if not isinstance(f_spec, dict):
            continue
        field_path = f"{prefix}.{key}" if prefix else key
        is_req = bool(f_spec.get("required"))
        if key not in obj or obj[key] is None:
            if is_req:
                errors.append(f"{field_path}: 缺少必填字段")
            continue
        _validate_field_value(template_id, field_path, obj[key], f_spec, errors)


def validate_props(
    template_id: str,
    props: Any,
    spec: dict[str, Any],
) -> None:
    """按 catalog props_schema 或方案 A 规则严格校验 props。缺字段、超长、或硬编码假数据模板直接抛 MGValidationError。"""
    if str(template_id or "").strip() in HARDCODED_UNSAFE_FREDTALK:
        raise MGValidationError(
            f"template_id={template_id!r} 含不可替换的硬编码假页面/假定价数据（clipflow.app），严禁渲染"
        )

    if str(template_id or "").startswith("ED_"):
        from modules.m07_mg.runtime.registry import validate_editorial_props

        validate_editorial_props(template_id, props)
        return

    if not isinstance(props, dict):
        raise MGValidationError(
            f"template_id={template_id!r} props 必须是 object，实际为 {type(props).__name__}"
        )

    schema = spec.get("props_schema") or {}
    errors: list[str] = []
    _validate_object_fields(template_id, "", props, schema, errors)

    fake_hits = find_hardcoded_fake_hits(props)
    if fake_hits:
        errors.append(f"包含禁止的模板默认假数据/串题占位词: {fake_hits[:4]}")

    if errors:
        raise MGValidationError(
            f"template_id={template_id!r} props 校验失败: " + "; ".join(errors)
        )
