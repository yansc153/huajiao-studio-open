"""M10 封面 AI 生图（gflow + gemini-web-media 兜底）、查脸、OCR 与三比例一致性校验（原子步 10.9 / 10.10 / 10.12 / 10.13 / 10.15）。

旧代码出处说明：
- find_gflow_bin / _gflow_env / _extract_json_payload / normalize_cover_image / generate_single_cover_gflow
  搬自 `_skills/xhs-viral-cover-generator/scripts/generate_cover_gflow.py` 并按 v8 契约适配。
"""
from __future__ import annotations

import base64
import io
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

import requests
from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps

from shared import llm
from shared.contract import palette, paths

ASPECT_DIMENSIONS: dict[str, tuple[int, int]] = {
    "3:4": (1080, 1440),
    "4:3": (1440, 1080),
    "16:9": (1920, 1080),
}

DEFAULT_TIMEOUT_S = 300
_GFLOW_UI_DRIFT_ERROR: str | None = None
_GFLOW_LOCK = threading.Lock()


# 出处：_skills/xhs-viral-cover-generator/scripts/generate_cover_gflow.py -> find_gflow_bin
def find_gflow_bin(explicit_bin: str | None = None) -> Path | None:
    cfg_bin = explicit_bin or str(paths().get("gflow_bin") or "")
    candidates = [cfg_bin, os.environ.get("GFLOW_BIN", ""), shutil.which("gflow") or ""]
    for c in candidates:
        if not c:
            continue
        p = Path(c).expanduser()
        if p.is_file() and os.access(p, os.X_OK):
            return p
    return None


# 出处：_skills/xhs-viral-cover-generator/scripts/generate_cover_gflow.py -> _gflow_env
def _gflow_env() -> dict[str, str]:
    env = dict(os.environ)
    env["GFLOW_CLI_UPDATE_CHECK"] = "0"
    return env


# 出处：_skills/xhs-viral-cover-generator/scripts/generate_cover_gflow.py -> _extract_json_payload
def _extract_json_payload(stdout_text: str) -> dict[str, Any] | None:
    s = (stdout_text or "").strip()
    if not s:
        return None
    try:
        obj = json.loads(s)
        if isinstance(obj, dict):
            return obj
    except json.JSONDecodeError:
        pass
    for i, ch in enumerate(s):
        if ch == "{":
            try:
                obj = json.loads(s[i:])
                if isinstance(obj, dict):
                    return obj
            except json.JSONDecodeError:
                continue
    return None


# 出处：_skills/xhs-viral-cover-generator/scripts/generate_cover_gflow.py -> normalize_cover_image
def normalize_cover_image(src_path: Path, dst_path: Path, aspect: str = "3:4") -> tuple[int, int]:
    target_size = ASPECT_DIMENSIONS.get(aspect, (1080, 1440))
    dst_path.parent.mkdir(parents=True, exist_ok=True)
    with Image.open(src_path) as raw:
        im = ImageOps.exif_transpose(raw).convert("RGB")
        if im.size != target_size:
            im = ImageOps.fit(im, target_size, method=Image.Resampling.LANCZOS)
        if dst_path.suffix.lower() == ".png":
            im.save(dst_path, "PNG")
        else:
            im.save(dst_path, "JPEG", quality=95)
    return target_size


def _ensure_has_real_photo(refs: list[Path]) -> None:
    rp_dir = Path(paths()["real_photos"]).resolve()
    has_real = any(r.resolve().parent == rp_dir and r.exists() for r in refs)
    if not has_real:
        raise ValueError("硬规则拦截：每一次 AI 生图调用都必须传入至少 1 张 real_photos 里的真人照")


# 出处：_skills/xhs-viral-cover-generator/scripts/generate_cover_gflow.py -> generate_single_cover_gflow
def generate_single_cover_gflow(
    prompt: str,
    refs: list[Path],
    out_path: Path,
    *,
    aspect: str = "3:4",
    timeout_s: int = DEFAULT_TIMEOUT_S,
) -> dict[str, Any]:
    """调用本机 gflow image i2i 生成封面并规范化尺寸（加锁避免并发 ProfileLockedError）。"""
    global _GFLOW_UI_DRIFT_ERROR
    _ensure_has_real_photo(refs)
    with _GFLOW_LOCK:
        if _GFLOW_UI_DRIFT_ERROR and not os.environ.get("PYTEST_CURRENT_TEST"):
            return {"ok": False, "exit_code": 23, "ui_drift": True, "error": _GFLOW_UI_DRIFT_ERROR}
        return _generate_single_cover_gflow_locked(prompt, refs, out_path, aspect=aspect, timeout_s=timeout_s)


def _generate_single_cover_gflow_locked(
    prompt: str,
    refs: list[Path],
    out_path: Path,
    *,
    aspect: str = "3:4",
    timeout_s: int = DEFAULT_TIMEOUT_S,
) -> dict[str, Any]:
    global _GFLOW_UI_DRIFT_ERROR
    p = paths()
    bin_path = find_gflow_bin()
    if bin_path is None:
        return {"ok": False, "exit_code": -1, "ui_drift": True, "error": f"gflow binary not found ({p.get('gflow_bin')})"}

    pid = str(p["gflow_project"])
    model = str(p["gflow_model"])

    with tempfile.TemporaryDirectory(prefix="gflow_m10_") as td:
        tmp_target = Path(td) / f"{out_path.stem}.png"
        cmd = [
            str(bin_path), "image", "i2i", prompt,
            "--project", pid,
            "--model", model,
            "--aspect", aspect,
            "--out-file", str(tmp_target),
            "--json",
        ]
        for r in refs:
            cmd.extend(["--ref", str(r.resolve())])

        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout_s, env=_gflow_env())
        except subprocess.TimeoutExpired:
            return {"ok": False, "exit_code": 124, "ui_drift": False, "error": f"gflow timed out after {timeout_s}s"}
        except OSError as exc:
            return {"ok": False, "exit_code": -1, "ui_drift": True, "error": f"gflow OSError: {exc}"}

        combined = (proc.stderr or "") + "\n" + (proc.stdout or "")
        ui_drift = (proc.returncode == 23) or ("UiSelectorDrift" in combined) or ("selector" in combined.lower() and proc.returncode != 0)
        payload = _extract_json_payload(proc.stdout)
        if proc.returncode != 0 or not payload or payload.get("status") != "ok":
            err_msg = f"gflow exit={proc.returncode}: {combined.strip()[-500:]}"
            if ui_drift and not os.environ.get("PYTEST_CURRENT_TEST"):
                _GFLOW_UI_DRIFT_ERROR = err_msg
            return {
                "ok": False,
                "exit_code": proc.returncode,
                "ui_drift": ui_drift,
                "error": err_msg,
            }

        images = payload.get("images") or []
        raw_local = Path(str(images[0].get("local_path") or "")) if images else Path()
        if not raw_local.is_file():
            found = sorted(Path(td).glob(f"{out_path.stem}.*"))
            raw_local = found[0] if found else Path()
        if not raw_local.is_file():
            return {"ok": False, "exit_code": proc.returncode, "ui_drift": False, "error": f"gflow image missing: {payload}"}

        final_size = normalize_cover_image(raw_local, out_path, aspect=aspect)
        return {
            "ok": True,
            "engine": "gflow",
            "size": list(final_size),
            "path": str(out_path.resolve()),
        }


def _generate_via_gemini_web_media(
    prompt: str,
    refs: list[Path],
    out_path: Path,
    *,
    aspect: str = "3:4",
    timeout_s: int = DEFAULT_TIMEOUT_S,
) -> dict[str, Any]:
    """gflow 报 exit 23 或界面漂移时的 gemini-web-media 兜底生图（通过本机 gemini-web2api 网关）。"""
    _ensure_has_real_photo(refs)
    cfg = paths()["llm"]
    gw = next((b for b in cfg["backends"] if b["name"] == "gemini_web"), cfg["backends"][0])
    headers = {"Content-Type": "application/json"}
    kf = gw.get("key_file")
    if kf:
        kp = Path(os.path.expanduser(kf))
        if kp.exists():
            headers["Authorization"] = f"Bearer {kp.read_text().strip()}"

    # 优先尝试本机 gemini-web-media CLI（若已安装）
    cli = shutil.which("gemini-web-media")
    if cli:
        with tempfile.TemporaryDirectory(prefix="gwm_m10_") as td:
            tmp_out = Path(td) / f"{out_path.stem}.png"
            cmd = [cli, "generate-image", "--aspect", aspect, "--out", str(tmp_out), "--prompt", prompt]
            for r in refs:
                cmd.extend(["--ref", str(r.resolve())])
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout_s)
            if proc.returncode == 0 and tmp_out.is_file():
                final_size = normalize_cover_image(tmp_out, out_path, aspect=aspect)
                return {"ok": True, "engine": "gemini-web-media", "size": list(final_size), "path": str(out_path.resolve())}

    # 尝试本机 gemini-web-media MCP 端点（127.0.0.1:8000/mcp，携带真实参考照 data URL）
    mcp_base = gw["base_url"].rstrip("/")
    mcp_url = (mcp_base[:-3] + "/mcp") if mcp_base.endswith("/v1") else (mcp_base + "/mcp")
    mcp_err = "gemini-web-media MCP returned no image"
    ref_data_urls: list[str] = []
    for rpath in refs[:3]:
        with Image.open(rpath) as rim:
            rim = ImageOps.exif_transpose(rim).convert("RGB")
            rim.thumbnail((768, 768))
            buf = io.BytesIO()
            rim.save(buf, "JPEG", quality=82)
            ref_data_urls.append("data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode("ascii"))
    mcp_headers = {**headers, "Accept": "application/json, text/event-stream"}
    for attempt in range(3):
        try:
            gen_prompt = (
                f"Generate and output the image directly now (do not reply with text instructions or rewrite the prompt). "
                f"Target aspect ratio: {aspect}.\n\n{prompt}"
            )
            r_mcp = requests.post(
                mcp_url,
                headers=mcp_headers,
                timeout=timeout_s,
                json={
                    "jsonrpc": "2.0",
                    "id": attempt + 1,
                    "method": "tools/call",
                    "params": {
                        "name": "generate_image",
                        "arguments": {
                            "prompt": gen_prompt,
                            "image_urls": ref_data_urls,
                        },
                    },
                },
            )
            if r_mcp.ok:
                payload_obj = None
                try:
                    cand_obj = r_mcp.json()
                    if isinstance(cand_obj, dict) and "result" in cand_obj:
                        payload_obj = cand_obj
                except Exception:
                    payload_obj = None
                if payload_obj is None:
                    for line in r_mcp.text.strip().splitlines():
                        line = line.strip()
                        if line.startswith("data:"):
                            line = line[5:].strip()
                        if line.startswith("{"):
                            try:
                                cand_obj = json.loads(line)
                                if "result" in cand_obj:
                                    payload_obj = cand_obj
                                    break
                            except json.JSONDecodeError:
                                continue
                if isinstance(payload_obj, dict):
                    res_obj = payload_obj.get("result") or {}
                    for ci in (res_obj.get("content") or []):
                        if isinstance(ci, dict) and ci.get("type") == "image" and ci.get("data"):
                            with tempfile.TemporaryDirectory(prefix="gwm_mcp_") as td:
                                tmp_out = Path(td) / "gen.png"
                                tmp_out.write_bytes(base64.b64decode(ci["data"]))
                                final_size = normalize_cover_image(tmp_out, out_path, aspect=aspect)
                                return {"ok": True, "engine": "gemini-web-media", "size": list(final_size), "path": str(out_path.resolve())}
                    texts = [str(ci.get("text") or "") for ci in (res_obj.get("content") or []) if isinstance(ci, dict) and ci.get("type") == "text"]
                    mcp_err = f"gemini-web-media MCP no image: {' '.join(texts)[:300]}"
            else:
                mcp_err = f"gemini-web-media MCP HTTP {r_mcp.status_code}: {r_mcp.text[:200]}"
        except Exception as exc:
            mcp_err = f"gemini-web-media MCP failed: {exc}"
        if attempt < 2:
            time.sleep(3)

    # 尝试本机 Gemini 网页网关 /images/generations（兼容扩展）
    try:
        r = requests.post(
            f"{gw['base_url']}/images/generations",
            headers=headers,
            timeout=timeout_s,
            json={
                "model": gw["models"].get("vision") or gw["models"]["text"],
                "prompt": f"[aspect {aspect}] {prompt}",
                "n": 1,
                "response_format": "b64_json",
            },
        )
        if r.ok:
            data = r.json()
            items = data.get("data") or []
            if items and items[0].get("b64_json"):
                with tempfile.TemporaryDirectory(prefix="gwm_b64_") as td:
                    tmp_out = Path(td) / "gen.png"
                    tmp_out.write_bytes(base64.b64decode(items[0]["b64_json"]))
                    final_size = normalize_cover_image(tmp_out, out_path, aspect=aspect)
                    return {"ok": True, "engine": "gemini-web-media", "size": list(final_size), "path": str(out_path.resolve())}
    except Exception as exc:
        return {"ok": False, "error": f"{mcp_err} | images/generations failed: {exc}"}

    return {"ok": False, "error": f"{mcp_err} | gateway returned no image"}


def generate_image_with_fallback(
    prompt: str,
    refs: list[Path],
    out_path: Path,
    *,
    aspect: str = "3:4",
    timeout_s: int = DEFAULT_TIMEOUT_S,
) -> dict[str, Any]:
    """10.9 默认优先走已实测可用的兼容生图 MCP 网关 gemini-web-media（generate_image）；gflow 降为可选回退（遇 exit 23 不死等）。严禁退回 Pillow 拼贴。"""
    fb = _generate_via_gemini_web_media(prompt, refs, out_path, aspect=aspect, timeout_s=timeout_s)
    if fb.get("ok"):
        return fb
    res = generate_single_cover_gflow(prompt, refs, out_path, aspect=aspect, timeout_s=min(timeout_s, 120))
    if res.get("ok"):
        return res
    raise RuntimeError(f"gemini-web-media 失败且 gflow 回退也失败（严禁退回 Pillow）：gwm={fb.get('error')} | gflow={res.get('error')}")


def check_face_vision(image_path: Path, ref_photo: Path) -> dict[str, Any]:
    """10.10 查脸：用 shared.llm vision 判断脸是否明亮、像本人、且具备 iPhone 后置直拍真实肤质（无 AI 磨皮感）。"""
    prompt = (
        "图 1 是刚生成的封面图，图 2 是创作者的真人参考照。\n"
        "请严格评估图 1 中的人物面部（宁严勿松）：\n"
        "1. bright_enough: 脸部光线是否明亮自然不发暗、没有大面积暗影压脸（true/false）\n"
        "2. resembles_ref: 骨相、五官、黑框眼镜、脸型像不像图 2 的同一个人，没有混入陌生人长相（true/false）\n"
        "3. not_ai_plastic: 肤质与光线是否像 iPhone 后置直拍的真实人物（有自然皮肤纹理/颗粒感，没有明显 AI 磨皮/塑胶蜡像感）（true/false）\n"
        "4. reason: 一句话说明原因\n"
        '只输出 JSON: {"bright_enough": true, "resembles_ref": true, "not_ai_plastic": true, "reason": "..."}'
    )
    res = llm.chat_json(prompt, images=[image_path, ref_photo], tier="vision", timeout=75)
    bright = bool(res.get("bright_enough", False))
    resembles = bool(res.get("resembles_ref", False))
    not_ai_plastic = bool(res.get("not_ai_plastic", True))
    return {
        "bright_enough": bright,
        "resembles_ref": resembles,
        "not_ai_plastic": not_ai_plastic,
        "passed": bright and resembles and not_ai_plastic,
        "reason": str(res.get("reason") or ""),
    }


def _norm_ocr(s: str) -> str:
    return re.sub(r"[\s\W_]+", "", s or "").lower()


def check_ocr_vision(image_path: Path, expected_headline: str) -> dict[str, Any]:
    """10.15 OCR：用 vision 模型逐字读出封面上的主标题大字，并与 expected_headline 对比。"""
    prompt = (
        "请逐字读出这张封面图上最醒目的主标题大字（不要自己脑补或改错别字，图上画了什么字就写什么字）。\n"
        '只输出 JSON: {"ocr_text": "图上读出的主标题原文", "other_texts": ["其他小字或标签"]}'
    )
    res = llm.chat_json(prompt, images=[image_path], tier="vision", timeout=75)
    ocr_text = str(res.get("ocr_text") or "").strip()
    norm_exp = _norm_ocr(expected_headline)
    norm_got = _norm_ocr(ocr_text)
    matched = bool(norm_exp) and norm_exp == norm_got
    return {
        "ocr_text": ocr_text,
        "ocr_match": matched,
        "other_texts": res.get("other_texts") or [],
    }


def check_consistency_vision(
    path_3x4: Path,
    path_4x3: Path,
    path_16x9: Path,
    expected_headline: str,
) -> dict[str, Any]:
    """10.13 一致性：用 VLM 确认 3:4、4:3、16:9 三个比例是同一个创意与同一个人。"""
    prompt = (
        f"这三张图分别是同一期视频的 3:4、4:3、16:9 封面，主标题应为「{expected_headline}」。\n"
        "请判断三张图是否保持同一个视觉创意、同一人物、同一主标题（允许按横竖版重新排版）。\n"
        '只输出 JSON: {"consistent": true, "reason": "..."}'
    )
    res = llm.chat_json(prompt, images=[path_3x4, path_4x3, path_16x9], tier="vision", timeout=75)
    return {
        "consistent": bool(res.get("consistent", False)),
        "reason": str(res.get("reason") or ""),
    }


def _resolve_heavy_font() -> Path:
    fonts_dir = Path(paths()["fonts_dir"])
    for name in ("Alibaba-PuHuiTi-Heavy.ttf", "Alibaba-PuHuiTi-Bold.ttf"):
        p = fonts_dir / name
        if p.exists():
            return p
    for sys_font in ("/System/Library/Fonts/STHeiti Medium.ttc", "/System/Library/Fonts/Hiragino Sans GB.ttc"):
        p = Path(sys_font)
        if p.exists():
            return p
    raise FileNotFoundError("未找到可用的中文粗体字库用于 OCR 3 次失败后的本地补字兜底")


def _hex_rgba(hex_color: str, alpha: int = 255) -> tuple[int, int, int, int]:
    h = str(hex_color).lstrip("#")
    return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16), alpha)


def apply_fallback_local_text(image_path: Path, headline: str) -> Path:
    """仅在 3 次 AI 重抽 OCR 均失败时启用的本地补字兜底（绝非 Pillow 拼贴封面，仅在顶部补清晰主标题）。"""
    pal = palette()
    fill_amber = _hex_rgba(pal.get("amber", "#E5B633"))
    stroke_ink = _hex_rgba(pal.get("ink", "#1B1A18"))
    scrim_dark = _hex_rgba(pal.get("dark", "#222220"))[:3]
    font_path = _resolve_heavy_font()
    with Image.open(image_path) as raw:
        im = ImageOps.exif_transpose(raw).convert("RGBA")
    w, h = im.size
    band_h = int(h * 0.28)
    scrim = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    sd = ImageDraw.Draw(scrim)
    for y in range(band_h):
        a = int(210 * (1.0 - y / max(1, band_h)) ** 0.7)
        sd.line([(0, y), (w, y)], fill=(*scrim_dark, a))
    im.alpha_composite(scrim)

    target_w = int(w * 0.88)
    lo, hi, best = 48, 240, 72
    dummy = ImageDraw.Draw(Image.new("RGBA", (10, 10)))
    while lo <= hi:
        mid = (lo + hi) // 2
        f = ImageFont.truetype(str(font_path), mid)
        bb = dummy.textbbox((0, 0), headline, font=f)
        if (bb[2] - bb[0]) <= target_w:
            best = mid
            lo = mid + 1
        else:
            hi = mid - 1
    font = ImageFont.truetype(str(font_path), best)
    bb = dummy.textbbox((0, 0), headline, font=font)
    tw, th = bb[2] - bb[0], bb[3] - bb[1]
    x = (w - tw) // 2 - bb[0]
    y = int(h * 0.09) - bb[1]

    sh = Image.new("RGBA", im.size, (0, 0, 0, 0))
    ImageDraw.Draw(sh).text((x + 6, y + 8), headline, font=font, fill=(0, 0, 0, 230))
    im.alpha_composite(sh.filter(ImageFilter.GaussianBlur(4)))
    ImageDraw.Draw(im).text(
        (x, y), headline, font=font, fill=fill_amber, stroke_width=8, stroke_fill=stroke_ink
    )
    rgb = im.convert("RGB")
    if image_path.suffix.lower() == ".png":
        rgb.save(image_path, "PNG")
    else:
        rgb.save(image_path, "JPEG", quality=95)
    return image_path
