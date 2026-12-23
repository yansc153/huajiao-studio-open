"""LLM / VLM 统一入口（OpenAI 兼容）。

特性：
1. 显式 `ModelTier` 语义（兼容 `"fast"|"text"|"think"|"vision"` 字符串），按 `(backend, tier)` 独立探活与独立熔断，
   修复 `fast` 探活掩盖 `text` 429 限流的盲区。
2. 对 `OpenAI 兼容推理代理` 推理模型（`zai/glm-5*`、`minimax-cn/MiniMax-M*`）默认注入 `reasoning_effort="low"`，
   规避长推理挂起超时。
3. 结构化错误分类（`rate_limit_429` / `timeout` / `empty_content` / `schema_error` / `http_error` / `network_error`）。
4. `chat_json_typed` 实现 `Parse, Don't Validate`（生产态默认 `allow_fallback=False`，禁止静默降级）。
"""
from __future__ import annotations

import base64
from enum import Enum
import io
import json
import os
import re
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable

import requests

from shared.contract import paths

_CFG = paths()["llm"]

_BREAKER_THRESHOLD = 2
_BREAKER_COOLDOWN_S = float(os.environ.get("HJ_LLM_BREAKER_COOLDOWN_S", "300"))
_BREAKER: dict[str, dict[str, float]] = {}
_BREAKER_LOCK = threading.Lock()

_REASONING_MODEL_MARKERS: tuple[str, ...] = ("glm-5", "minimax-m")


class ModelTier(str, Enum):
    FAST = "fast"
    TEXT = "text"
    THINK = "think"
    VISION = "vision"


class LLMError(Exception):
    def __init__(self, message: str, *, kind: str = "all_failed") -> None:
        super().__init__(message)
        self.kind = kind



def _expand_env(val: str) -> str:
    s = str(val or "")
    m = re.match(r"^\$\{([A-Za-z_][A-Za-z0-9_]*):-([^}]*)\}$", s.strip())
    if m:
        return os.environ.get(m.group(1), m.group(2))
    return os.path.expandvars(s)

def _cfg() -> dict[str, Any]:
    raw = dict(paths()["llm"])
    bks = []
    for b in raw.get("backends") or []:
        nb = dict(b)
        nb["base_url"] = _expand_env(nb.get("base_url", ""))
        if isinstance(nb.get("models"), dict):
            nb["models"] = {k: _expand_env(v) for k, v in nb["models"].items()}
        bks.append(nb)
    raw["backends"] = bks
    return raw


def _normalize_tier(tier: str | ModelTier) -> str:
    return tier.value if isinstance(tier, ModelTier) else str(tier or "text").strip().lower()


def _breaker_key(name: str, tier: str) -> str:
    return f"{name}:{tier}"


def reset_breakers() -> None:
    """测试或手工运维重置全部熔断器状态。"""
    with _BREAKER_LOCK:
        _BREAKER.clear()


def _breaker_allow(key: str) -> bool:
    with _BREAKER_LOCK:
        st = _BREAKER.get(key)
        if st is None and ":" not in key:
            st = _BREAKER.get(f"{key}:text")
        if not st or st["failures"] < _BREAKER_THRESHOLD:
            return True
        return time.time() >= st["open_until"]


def _breaker_record(key: str, ok: bool) -> bool:
    """记录一次 `(backend, tier)` 调用结果，返回是否刚被熔断。"""
    with _BREAKER_LOCK:
        st = _BREAKER.setdefault(key, {"failures": 0.0, "open_until": 0.0})
        if ok:
            st["failures"] = 0.0
            st["open_until"] = 0.0
            return False
        st["failures"] += 1.0
        if st["failures"] >= _BREAKER_THRESHOLD:
            st["open_until"] = time.time() + _BREAKER_COOLDOWN_S
            print(
                f"[llm] breaker-open {key} failures={int(st['failures'])} cooldown={int(_BREAKER_COOLDOWN_S)}s",
                file=sys.stderr,
                flush=True,
            )
            return True
        return False


def _breaker_trip(key: str, reason: str = "") -> None:
    """立即打开 `(backend, tier)` 熔断器（例如探活失败或 429 限流）。"""
    with _BREAKER_LOCK:
        st = _BREAKER.setdefault(key, {"failures": 0.0, "open_until": 0.0})
        st["failures"] = max(st["failures"] + 1.0, float(_BREAKER_THRESHOLD))
        st["open_until"] = time.time() + _BREAKER_COOLDOWN_S
        failures = int(st["failures"])
    suffix = f" ({reason})" if reason else ""
    print(
        f"[llm] breaker-open {key} failures={failures} cooldown={int(_BREAKER_COOLDOWN_S)}s{suffix}",
        file=sys.stderr,
        flush=True,
    )


def _breaker_skip_note(key: str) -> str:
    with _BREAKER_LOCK:
        st = _BREAKER[key]
        remain = max(0.0, st["open_until"] - time.time())
        failures = int(st["failures"])
    return f"{key}: breaker-skip failures={failures} remain={remain:.0f}s"


def _classify_exception(exc: Exception) -> str:
    if isinstance(exc, LLMError):
        return exc.kind
    if isinstance(exc, requests.Timeout):
        return "timeout"
    if isinstance(exc, requests.HTTPError):
        resp = getattr(exc, "response", None)
        status = getattr(resp, "status_code", None)
        if status == 429:
            return "rate_limit_429"
        return "http_error"
    if isinstance(exc, requests.RequestException):
        return "network_error"
    return "unknown_error"


def _should_inject_reasoning_effort(backend: dict[str, Any], model: str, explicit_effort: str | None) -> str | None:
    if explicit_effort is not None:
        return explicit_effort
    cfg_eff = backend.get("default_reasoning_effort")
    if isinstance(cfg_eff, str) and cfg_eff.strip():
        return cfg_eff.strip()
    low = str(model or "").lower()
    if any(m in low for m in _REASONING_MODEL_MARKERS):
        return "low"
    return None


def _build_payload(
    backend: dict[str, Any],
    model: str,
    messages: list[dict[str, Any]],
    *,
    reasoning_effort: str | None = None,
    max_tokens: int | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {"model": model, "messages": messages}
    eff = _should_inject_reasoning_effort(backend, model, reasoning_effort)
    if eff:
        payload["reasoning_effort"] = eff
    if max_tokens is not None:
        payload["max_tokens"] = int(max_tokens)
    return payload


def _probe_backend(backend: dict[str, Any], headers: dict[str, str], *, tier: str = "text") -> tuple[bool, str]:
    """按具体 tier 独立探活：max_tokens=16 极小补全，20 秒内识别 429/挂起/空响应。"""
    model = backend["models"].get(tier) or backend["models"]["text"]
    payload = _build_payload(
        backend,
        model,
        [{"role": "user", "content": "ping"}],
        reasoning_effort=_should_inject_reasoning_effort(backend, model, None),
        max_tokens=16,
    )
    try:
        r = requests.post(
            f"{backend['base_url']}/chat/completions",
            headers=headers,
            timeout=(3.0, 20.0),
            json=payload,
        )
        if r.status_code == 429:
            return False, "rate_limit_429"
        if not r.ok:
            return False, f"http_{r.status_code}"
        data = r.json()
        choices = data.get("choices") or []
        if not choices or not isinstance(choices[0], dict):
            return False, "empty_content"
        msg = choices[0].get("message") or {}
        content = msg.get("content")
        reasoning = msg.get("reasoning_content")
        if isinstance(content, str) and content.strip():
            return True, "ok"
        if content is None and reasoning:
            return False, "empty_content"
        return False, "empty_content"
    except requests.Timeout:
        return False, "timeout"
    except Exception:
        return False, "network_error"


def _key(backend: dict[str, Any]) -> str | None:
    direct = str(backend.get("api_key") or "").strip()
    if direct:
        return direct
    kf = backend.get("key_file")
    if not kf:
        return None
    p = Path(os.path.expanduser(kf))
    return p.read_text().strip() if p.exists() else None


def _img_part(p: Path, max_side: int = 1280) -> dict[str, Any]:
    from PIL import Image

    im = Image.open(p).convert("RGB")
    im.thumbnail((max_side, max_side))
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=85)
    b64 = base64.b64encode(buf.getvalue()).decode()
    return {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}}


def chat(
    prompt: str,
    *,
    images: list[Path] | None = None,
    tier: str | ModelTier = ModelTier.TEXT,
    system: str | None = None,
    timeout: int | None = None,
    retries: int | None = None,
    reasoning_effort: str | None = None,
) -> str:
    tier_str = _normalize_tier(tier)
    content: Any = prompt
    if images:
        content = [{"type": "text", "text": prompt}] + [_img_part(Path(i)) for i in images]
    messages = ([{"role": "system", "content": system}] if system else []) + [{"role": "user", "content": content}]
    cfg = _cfg()
    timeout_s = int(timeout or cfg["timeout_s"])
    retries_n = cfg["retries"] if retries is None else int(retries)
    errors: list[str] = []
    last_kind = "all_failed"

    for backend in cfg["backends"]:
        name = backend.get("name", backend["base_url"])
        bkey = _breaker_key(name, tier_str)
        if not _breaker_allow(bkey):
            errors.append(_breaker_skip_note(bkey))
            continue
        model = backend["models"].get(tier_str) or backend["models"]["text"]
        headers = {"Content-Type": "application/json"}
        k = _key(backend)
        if k:
            headers["Authorization"] = f"Bearer {k}"
        with _BREAKER_LOCK:
            need_probe = (bkey not in _BREAKER) or (_BREAKER[bkey]["failures"] >= _BREAKER_THRESHOLD)
        if need_probe:
            try:
                probe_res = _probe_backend(backend, headers, tier=tier_str)
            except TypeError:
                probe_res = _probe_backend(backend, headers)
            if isinstance(probe_res, tuple):
                ok_probe, probe_reason = bool(probe_res[0]), str(probe_res[1])
            else:
                ok_probe, probe_reason = bool(probe_res), ("ok" if probe_res else "probe_failed")
            if not ok_probe:
                last_kind = probe_reason
                errors.append(f"{bkey}: 探活失败({probe_reason})，已按 tier 熔断冷却")
                _breaker_trip(bkey, f"probe-{probe_reason}")
                continue
        payload = _build_payload(backend, model, messages, reasoning_effort=reasoning_effort)
        for attempt in range(retries_n + 1):
            try:
                r = requests.post(
                    f"{backend['base_url']}/chat/completions",
                    headers=headers,
                    timeout=timeout_s,
                    json=payload,
                )
                if getattr(r, "status_code", None) == 429:
                    raise requests.HTTPError(f"429 Too Many Requests ({model})", response=r)
                r.raise_for_status()
                body = r.json()
                choices = body.get("choices") or []
                if not choices or not isinstance(choices[0], dict):
                    raise LLMError(f"{bkey}: 返回空 choices", kind="empty_content")
                content_out = (choices[0].get("message") or {}).get("content")
                if not isinstance(content_out, str) or not content_out.strip():
                    raise LLMError(f"{bkey}: 返回空 content", kind="empty_content")
                _breaker_record(bkey, True)
                return content_out
            except Exception as e:  # noqa: BLE001
                err_kind = _classify_exception(e)
                last_kind = err_kind
                errors.append(f"{bkey}#{attempt}[{err_kind}]: {e}")
                if err_kind == "rate_limit_429":
                    _breaker_trip(bkey, "rate_limit_429")
                    break
                if _breaker_record(bkey, False):
                    break
                if attempt < retries_n:
                    time.sleep(min(4, 2 * (attempt + 1)))
    raise LLMError("所有 LLM 后端都失败: " + " | ".join(errors[-4:]), kind=last_kind)


def extract_json(text: str) -> Any:
    decoder = json.JSONDecoder()
    candidates: list[str] = []
    m = re.search(r"```(?:json)?\s*([\s\S]*?)```", text)
    if m:
        candidates.append(m.group(1))
    candidates.append(text)
    for s in candidates:
        for i, ch in enumerate(s):
            if ch in "{[":
                try:
                    obj, _end = decoder.raw_decode(s, i)
                    return obj
                except json.JSONDecodeError:
                    continue
    raise LLMError("回复里没有 JSON: " + text[:200], kind="schema_error")


def chat_json(prompt: str, **kw: Any) -> Any:
    last: Exception | None = None
    cur_prompt = prompt
    for _ in range(2):
        txt = chat(cur_prompt, **kw)
        try:
            return extract_json(txt)
        except Exception as e:  # noqa: BLE001
            last = e
            cur_prompt = prompt + "\n\n上一次回复不是合法 JSON。只输出 JSON，不要任何解释。"
    raise LLMError(f"JSON 解析失败: {last}", kind="schema_error")


def chat_json_typed(
    prompt: str,
    *,
    required_keys: tuple[str, ...] | list[str] | None = None,
    validator: Callable[[Any], list[str] | None] | None = None,
    timeout: int | None = None,
    allow_fallback: bool = False,
    fallback_value: Any = None,
    **kw: Any,
) -> Any:
    """Parse, Don't Validate：强校验结构化 JSON 调用，生产态默认禁止静默降级。"""
    call_kw = dict(kw)
    if timeout is not None:
        call_kw["timeout"] = timeout
    cur_prompt = prompt
    last_err = ""
    for attempt in range(2):
        try:
            data = chat_json(cur_prompt, **call_kw)
            errs: list[str] = []
            if required_keys:
                if not isinstance(data, dict):
                    errs.append(f"期望 JSON 对象，实得 {type(data).__name__}")
                else:
                    missing = [k for k in required_keys if k not in data]
                    if missing:
                        errs.append(f"缺少必填字段: {missing}")
            if not errs and validator is not None:
                v_errs = validator(data) or []
                errs.extend(str(e) for e in v_errs if str(e).strip())
            if not errs:
                return data
            last_err = "; ".join(errs)
            cur_prompt = prompt + f"\n\n上一次 JSON 未通过字段校验（{last_err}）。请修正后只输出合法 JSON。"
        except Exception as exc:  # noqa: BLE001
            last_err = str(exc)
            if attempt == 0 and isinstance(exc, LLMError) and exc.kind == "schema_error":
                cur_prompt = prompt + f"\n\n上一次输出解析失败（{last_err}）。请只输出严格合法 JSON。"
                continue
            if allow_fallback:
                return fallback_value
            raise
    if allow_fallback:
        return fallback_value
    raise LLMError(f"结构化 JSON 校验失败: {last_err}", kind="schema_error")
