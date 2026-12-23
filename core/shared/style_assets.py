"""Plan-A Style-Anchored editorial woodcut illustration manager & generator.

Responsibilities:
1. Maintain `02_资料库/illustrations/manifest.json` anchored to
   `02_资料库/visual_style/style_anchor_planA_v1.jpg`.
2. Match spoken beats/intents against existing transparent PNG illustrations.
3. Auto-generate missing single-subject woodcut illustrations via the configured
   image MCP endpoint (`contract.paths()["llm"]` with `HJ_LLM_BASE_URL`/`HJ_LLM_API_KEY`
   override), using border-connected flood-fill white background removal so interior
   `#DDD4C0` highlights are never punched through.
"""
from __future__ import annotations

import base64
import fcntl
import hashlib
import io
import json
import logging
import os
import re
import threading
import time
from contextlib import contextmanager
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Callable, Iterator

import cv2
import numpy as np
import requests
from PIL import Image, ImageOps

from shared.contract import paths


def _illustrations_dir() -> Path:
    p = paths()
    return Path(p.get("illustrations_dir") or (Path(p["project_root"]) / "02_资料库" / "illustrations"))


def _visual_style_dir() -> Path:
    p = paths()
    return Path(p.get("visual_style_dir") or (Path(p["project_root"]) / "02_资料库" / "visual_style"))


STYLE_ANCHOR_PATH = _visual_style_dir() / "style_anchor_planA_v1.jpg"
ILLUSTRATIONS_DIR = _illustrations_dir()
MANIFEST_PATH = ILLUSTRATIONS_DIR / "manifest.json"
_STYLE_ANCHOR_REL = "02_资料库/visual_style/style_anchor_planA_v1.jpg"

STYLE_PREFIX_PROMPT = (
    "Generate and output the image directly now. "
    "Match the exact vintage editorial woodcut and mid-century print illustration style of the reference image: "
    "single isolated central object only, pure flat solid #FFFFFF white background with zero shadows, "
    "zero ground plane, and zero cast shadow, bold charcoal black ink outlines (#1B1A18), "
    "crisp woodcut diagonal cross-hatching shading, strictly limited four-color print ink palette "
    "(Prussian cobalt blue #2B4D8A, aged newsprint beige #DDD4C0, vermilion coral #CF623B, warm charcoal #222220). "
    "STRICT PROHIBITIONS: NO text, NO words, NO sentences, NO letters, NO numbers, NO watermarks, "
    "NO background scenery, NO outer frame or box border, NO drop shadow. "
    "Keep the single object centered with generous clean #FFFFFF white margin around all four sides. "
    "Subject to draw: "
)

SEED_ILLUSTRATIONS: list[dict[str, Any]] = [
    {
        "id": "ai_receipt_terminal",
        "file": "ai_receipt_terminal.png",
        "tags": ["热敏小票", "收银终端", "账单", "流水", "Stripe", "MRR", "营收", "订阅", "小票", "receipt", "revenue"],
        "desc": "复古热敏小票收银终端，吐出账单纸条",
        "style_anchor": _STYLE_ANCHOR_REL,
    },
    {
        "id": "opensource_toolbox",
        "file": "opensource_toolbox.png",
        "tags": ["开源工具箱", "工具箱", "扳手", "齿轮", "开源零件", "开源仓库", "toolbox", "opensource"],
        "desc": "复古蓝色工匠工具箱，装满扳手齿轮与开源零件",
        "style_anchor": _STYLE_ANCHOR_REL,
    },
    {
        "id": "speed_gauge_badge",
        "file": "speed_gauge_badge.png",
        "tags": ["仪表盘", "指针", "满格", "毛利率", "倍速", "仪表", "speedometer", "gauge"],
        "desc": "复古高速仪表盘徽章，指针冲向满格高值",
        "style_anchor": _STYLE_ANCHOR_REL,
    },
]

# 过于宽泛的抽象/跨题材通用词（即使旧 manifest.json 中存在也不得单独触发高分误配）
_OVERBROAD_TAGS: frozenset[str] = frozenset({
    "效率", "流程", "自动", "速度", "问题", "核心", "模块", "组件", "一样", "重复",
    "免费", "需求", "画面", "两条", "短片", "冲到", "省掉", "换掉", "按钮", "点下",
    "一键", "劳动", "工具", "中文", "历史", "人群", "资产", "钥匙", "开源", "项目",
    "数据", "对比", "脚本", "模型", "收入", "api", "ai", "b-roll", "idea", "mac", "windows",
    "ai时代", "几分钟", "十几个字", "几天", "小时", "耗时", "暴涨", "垂直", "挂牌", "售价",
    "一个人", "单人", "法国", "clone", "深度模型", "生图模型", "视频讲解", "其他用户",
    "不值钱", "值钱", "执行力", "评论区", "部署笔记", "开源项目", "大模型",
    "诊断", "系统", "设备", "识别", "工业", "机器", "机器人", "医疗", "影像", "问诊",
})
_OVERBROAD_DESC_TOKS: frozenset[str] = frozenset({
    "复古", "象征", "普鲁", "鲁士", "士蓝", "朱红", "暖灰", "木刻", "版画", "机械",
    "组合", "传统", "手动", "制作", "流程", "系统", "控制", "设备", "自动", "装满",
    "吐出", "压低", "翘起", "高值", "满格", "极简", "实心", "带朱", "与极", "和圆",
    "且画", "完全", "千篇", "一律", "全自", "耗时", "效率", "核心", "智能", "诊断",
    "辅助", "工业", "机器", "巡检", "医疗", "影像", "数据", "平台", "分析", "识别",
})


def _measure_opaque_ratio(rgba: np.ndarray) -> float:
    return float((rgba[:, :, 3] > 20).mean())


def remove_white_bg_floodfill(
    img_pil: Image.Image,
    *,
    dist_thresh: float = 34.0,
    lum_thresh: float = 225.0,
    max_side: int = 720,
) -> tuple[Image.Image, float]:
    """Border-connected flood-fill white background removal preserving interior #DDD4C0 highlights.

    Only pixels connected to the 4 outer image borders that are near-white are removed.
    Applies 1px alpha feathering + white halo decontamination, tight-crops, and resizes to <= max_side.
    """
    rgb = np.array(ImageOps.exif_transpose(img_pil).convert("RGB"))
    h, w = rgb.shape[:2]

    # Sample border pixels to estimate the exact white background color
    border_px = np.concatenate([
        rgb[0, :, :], rgb[h - 1, :, :], rgb[:, 0, :], rgb[:, w - 1, :]
    ], axis=0).astype(np.float32)
    b_lum = 0.299 * border_px[:, 0] + 0.587 * border_px[:, 1] + 0.114 * border_px[:, 2]
    bright_border = border_px[b_lum >= 215.0]
    ref_white = np.median(bright_border, axis=0) if len(bright_border) >= 16 else np.array([255.0, 255.0, 255.0], dtype=np.float32)

    rgb_f = rgb.astype(np.float32)
    lum = 0.299 * rgb_f[:, :, 0] + 0.587 * rgb_f[:, :, 1] + 0.114 * rgb_f[:, :, 2]
    dist = np.linalg.norm(rgb_f - ref_white[None, None, :], axis=2)

    # Primary near-white candidate mask
    cand = ((dist <= dist_thresh) & (lum >= lum_thresh)).astype(np.uint8)
    num_labels, labels = cv2.connectedComponents(cand, connectivity=4)

    border_labels: set[int] = set()
    border_labels.update(int(v) for v in np.unique(labels[0, :]) if v > 0)
    border_labels.update(int(v) for v in np.unique(labels[h - 1, :]) if v > 0)
    border_labels.update(int(v) for v in np.unique(labels[:, 0]) if v > 0)
    border_labels.update(int(v) for v in np.unique(labels[:, w - 1]) if v > 0)

    bg_mask = np.isin(labels, list(border_labels)) if border_labels else np.zeros((h, w), dtype=bool)

    # Soft 1px fringe cleanup: absorb immediate 1px halo pixels adjacent to bg_mask that are very bright
    kernel3 = np.ones((3, 3), dtype=np.uint8)
    bg_dil = cv2.dilate(bg_mask.astype(np.uint8), kernel3, iterations=1).astype(bool)
    fringe = bg_dil & (~bg_mask) & (dist <= dist_thresh + 18.0) & (lum >= lum_thresh - 15.0)
    bg_mask = bg_mask | fringe

    # Build alpha channel with 1px feathering on foreground edge
    fg_u8 = ((~bg_mask).astype(np.uint8)) * 255
    # Slight Gaussian feather strictly on the 1px boundary band
    fg_eroded = cv2.erode(fg_u8, kernel3, iterations=1)
    edge_band = (fg_u8 > 0) & (fg_eroded == 0)
    blurred_alpha = cv2.GaussianBlur(fg_u8, (3, 3), 0.7)
    alpha = fg_u8.copy()
    alpha[edge_band] = np.minimum(alpha[edge_band], blurred_alpha[edge_band])

    # Color-decontaminate semi-transparent edge pixels away from white halo
    out_rgb = rgb.copy()
    semi = (alpha > 0) & (alpha < 250)
    if np.any(semi):
        a_f = np.clip(alpha[semi].astype(np.float32) / 255.0, 0.25, 1.0)[:, None]
        # Pull edge slightly toward dark ink to avoid bright white fringe on blue/dark stages
        decon = (rgb_f[semi] - (1.0 - a_f) * ref_white[None, :]) / a_f
        out_rgb[semi] = np.clip(np.round(decon), 0, 255).astype(np.uint8)

    rgba = np.dstack([out_rgb, alpha])

    # Tight crop around opaque foreground with 4px transparent margin
    ys, xs = np.where(alpha > 20)
    if len(xs) == 0 or len(ys) == 0:
        return Image.fromarray(rgba, "RGBA"), 0.0

    y0 = max(0, int(ys.min()) - 4)
    y1 = min(h, int(ys.max()) + 5)
    x0 = max(0, int(xs.min()) - 4)
    x1 = min(w, int(xs.max()) + 5)
    cropped = rgba[y0:y1, x0:x1]
    out_im = Image.fromarray(cropped, "RGBA")

    cw, ch = out_im.size
    if max(cw, ch) > max_side:
        scale = max_side / float(max(cw, ch))
        nw = max(1, int(round(cw * scale)))
        nh = max(1, int(round(ch * scale)))
        out_im = out_im.resize((nw, nh), Image.Resampling.LANCZOS)

    opaque_ratio = _measure_opaque_ratio(np.array(out_im))
    return out_im, round(opaque_ratio, 4)


def _encode_anchor_data_url(anchor_path: Path = STYLE_ANCHOR_PATH) -> str:
    with Image.open(anchor_path) as im:
        im = ImageOps.exif_transpose(im).convert("RGB")
        im.thumbnail((768, 768), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=84)
        return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


def _get_image_mcp_config() -> tuple[str, dict[str, str]]:
    """读取生图 MCP 端点与 Key：优先走 contract.paths()['llm']，并支持 HJ_LLM_BASE_URL / HJ_LLM_API_KEY 覆盖。"""
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
    }
    mcp_url = ""
    api_key = ""
    try:
        cfg = paths()["llm"]
        backends = cfg.get("backends") or []
        gw = next((b for b in backends if b.get("name") == "gemini_web"), backends[0] if backends else None)
        if isinstance(gw, dict):
            base = str(gw.get("base_url") or "").rstrip("/")
            if base:
                mcp_url = (base[:-3] + "/mcp") if base.endswith("/v1") else (base + "/mcp")
            kf = gw.get("key_file")
            if kf and Path(os.path.expanduser(str(kf))).exists():
                api_key = Path(os.path.expanduser(str(kf))).read_text(encoding="utf-8").strip()
    except Exception as exc:  # noqa: BLE001
        logging.warning("[style_assets] 读取 contract.paths()['llm'] 失败: %s", exc)

    env_base = os.environ.get("HJ_LLM_BASE_URL", "").strip().rstrip("/")
    if env_base:
        mcp_url = (env_base[:-3] + "/mcp") if env_base.endswith("/v1") else (env_base + "/mcp")
    env_key = os.environ.get("HJ_LLM_API_KEY", "").strip()
    if env_key:
        api_key = env_key

    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    if not mcp_url:
        raise RuntimeError("未配置生图 MCP 端点（请检查 shared/paths.json llm.backends 或设置 HJ_LLM_BASE_URL）")
    return mcp_url, headers


_get_image_mcp_config_legacy = _get_image_mcp_config


def generate_style_anchored_illustration(
    subject_en: str,
    out_png: Path,
    *,
    anchor_path: Path = STYLE_ANCHOR_PATH,
    timeout_s: int = 180,
    max_attempts: int = 3,
) -> dict[str, Any]:
    """Generate a Plan-A style-anchored transparent PNG via configured MCP `generate_image`."""
    if not anchor_path.exists():
        raise FileNotFoundError(f"Style anchor image missing: {anchor_path}")
    try:
        mcp_url, headers = _get_image_mcp_config()
    except Exception as exc:  # noqa: BLE001
        logging.warning("[style_assets] 生图配置不可用: %s", exc)
        return {"ok": False, "error": str(exc), "path": str(out_png)}
    anchor_url = _encode_anchor_data_url(anchor_path)
    full_prompt = f"{STYLE_PREFIX_PROMPT}{subject_en}."

    last_err = "unknown"
    for attempt in range(1, max_attempts + 1):
        try:
            r = requests.post(
                mcp_url,
                headers=headers,
                timeout=timeout_s,
                json={
                    "jsonrpc": "2.0",
                    "id": attempt,
                    "method": "tools/call",
                    "params": {
                        "name": "generate_image",
                        "arguments": {
                            "prompt": full_prompt,
                            "image_urls": [anchor_url],
                        },
                    },
                },
            )
            if not r.ok:
                last_err = f"HTTP {r.status_code}: {r.text[:240]}"
                time.sleep(3 * attempt)
                continue

            payload_obj = None
            try:
                cand = r.json()
                if isinstance(cand, dict) and "result" in cand:
                    payload_obj = cand
            except Exception:
                payload_obj = None
            if payload_obj is None:
                for line in r.text.strip().splitlines():
                    line = line.strip()
                    if line.startswith("data:"):
                        line = line[5:].strip()
                    if line.startswith("{"):
                        try:
                            cand = json.loads(line)
                            if isinstance(cand, dict) and "result" in cand:
                                payload_obj = cand
                                break
                        except json.JSONDecodeError:
                            continue

            raw_b64 = None
            if isinstance(payload_obj, dict):
                for ci in (payload_obj.get("result") or {}).get("content") or []:
                    if isinstance(ci, dict) and ci.get("type") == "image" and ci.get("data"):
                        raw_b64 = ci["data"]
                        break
            if not raw_b64:
                last_err = f"MCP returned no image: {r.text[:240]}"
                time.sleep(3 * attempt)
                continue

            raw_im = Image.open(io.BytesIO(base64.b64decode(raw_b64)))
            rgba_im, opaque_ratio = remove_white_bg_floodfill(raw_im)
            if not (0.15 < opaque_ratio < 0.88):
                # Retry with slightly relaxed threshold if background was slightly off-white
                rgba_im2, opaque_ratio2 = remove_white_bg_floodfill(raw_im, dist_thresh=44.0, lum_thresh=215.0)
                if 0.15 < opaque_ratio2 < 0.88:
                    rgba_im, opaque_ratio = rgba_im2, opaque_ratio2
                else:
                    last_err = f"opaque_ratio out of bounds: {opaque_ratio:.3f} (retry={opaque_ratio2:.3f})"
                    time.sleep(2 * attempt)
                    continue

            out_png.parent.mkdir(parents=True, exist_ok=True)
            rgba_im.save(out_png, "PNG")
            return {
                "ok": True,
                "path": str(out_png),
                "size": list(rgba_im.size),
                "opaque_ratio": opaque_ratio,
                "attempts": attempt,
            }
        except Exception as exc:  # noqa: BLE001
            last_err = f"{type(exc).__name__}: {exc}"
            time.sleep(3 * attempt)

    return {"ok": False, "error": last_err, "path": str(out_png)}


def _manifest_lock_path(manifest_path: Path) -> Path:
    return manifest_path.parent / f".{manifest_path.name}.lock"


@contextmanager
def _manifest_lock(manifest_path: Path, *, exclusive: bool = True) -> Iterator[None]:
    """跨进程/跨线程排他（或共享）文件锁，防止多 Session 并发读写 manifest.json 丢失索引。"""
    lock_path = _manifest_lock_path(manifest_path)
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    mode = fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH
    with open(lock_path, "a+", encoding="utf-8") as lf:
        fcntl.flock(lf.fileno(), mode)
        try:
            yield
        finally:
            fcntl.flock(lf.fileno(), fcntl.LOCK_UN)


def _write_manifest_unlocked(manifest: dict[str, Any], manifest_path: Path) -> Path:
    """原子写盘（同目录临时文件 + os.replace），调用方须已持有排他锁。"""
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_name = f".{manifest_path.name}.tmp.{os.getpid()}.{threading.get_ident()}"
    tmp_path = manifest_path.parent / tmp_name
    payload = json.dumps(manifest, ensure_ascii=False, indent=2) + "\n"
    try:
        tmp_path.write_text(payload, encoding="utf-8")
        os.replace(tmp_path, manifest_path)
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
    return manifest_path


def _default_manifest_unlocked(illustrations_dir: Path) -> dict[str, Any]:
    items: list[dict[str, Any]] = []
    for seed in SEED_ILLUSTRATIONS:
        fp = illustrations_dir / seed["file"]
        op = 0.65
        if fp.exists():
            with Image.open(fp) as im:
                op = round(_measure_opaque_ratio(np.array(im.convert("RGBA"))), 4)
        items.append({**seed, "opaque_ratio": op})
    return {
        "schema": "illustrations.planA.v1",
        "style_anchor": _STYLE_ANCHOR_REL,
        "palette": {
            "blue": "#2B4D8A",
            "paper": "#DDD4C0",
            "dark": "#222220",
            "coral": "#CF623B",
            "amber": "#E5B633",
            "ink": "#1B1A18",
        },
        "items": items,
    }


def _read_manifest_unlocked(manifest_path: Path) -> dict[str, Any] | None:
    if not manifest_path.exists():
        return None
    try:
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("items"), list):
            return data
    except Exception as exc:  # noqa: BLE001
        logging.warning("[style_assets] 读取 manifest 失败，重建默认种子索引: %s", exc)
    return None


def load_manifest(manifest_path: Path | None = None) -> dict[str, Any]:
    """Load or bootstrap `02_资料库/illustrations/manifest.json` with fcntl locking."""
    target = Path(manifest_path) if manifest_path is not None else MANIFEST_PATH
    illus_dir = target.parent if manifest_path is not None else ILLUSTRATIONS_DIR
    illus_dir.mkdir(parents=True, exist_ok=True)
    with _manifest_lock(target, exclusive=False):
        data = _read_manifest_unlocked(target)
        if data is not None:
            return data

    # Missing or corrupt: upgrade to exclusive lock, double-check, then bootstrap atomically
    with _manifest_lock(target, exclusive=True):
        data = _read_manifest_unlocked(target)
        if data is not None:
            return data
        manifest = _default_manifest_unlocked(illus_dir)
        _write_manifest_unlocked(manifest, target)
        return manifest


def save_manifest(manifest: dict[str, Any], manifest_path: Path | None = None) -> Path:
    target = Path(manifest_path) if manifest_path is not None else MANIFEST_PATH
    with _manifest_lock(target, exclusive=True):
        return _write_manifest_unlocked(manifest, target)


def update_manifest_atomic(
    updater: Callable[[dict[str, Any]], dict[str, Any] | None],
    manifest_path: Path | None = None,
) -> dict[str, Any]:
    """在 fcntl 排他锁保护下执行 读 -> 修改 -> 原子落盘，彻底杜绝并发写覆盖丢索引。"""
    target = Path(manifest_path) if manifest_path is not None else MANIFEST_PATH
    illus_dir = target.parent if manifest_path is not None else ILLUSTRATIONS_DIR
    illus_dir.mkdir(parents=True, exist_ok=True)
    with _manifest_lock(target, exclusive=True):
        manifest = _read_manifest_unlocked(target)
        if manifest is None:
            manifest = _default_manifest_unlocked(illus_dir)
        updated = updater(manifest)
        if isinstance(updated, dict):
            manifest = updated
        _write_manifest_unlocked(manifest, target)
        return manifest


def ensure_bespoke_illustrations(
    specs: list[dict[str, Any]],
    *,
    max_workers: int = 2,
    force: bool = False,
    manifest_path: Path | None = None,
) -> dict[str, Any]:
    """Ensure all requested illustration specs exist in `02_资料库/illustrations/` and manifest."""
    target_manifest = Path(manifest_path) if manifest_path is not None else MANIFEST_PATH
    illus_dir = target_manifest.parent if manifest_path is not None else ILLUSTRATIONS_DIR
    illus_dir.mkdir(parents=True, exist_ok=True)

    # 先在锁外检查已存在文件与待生成任务，避免长耗时网络生图阻塞其他 Session 读写 manifest
    existing_entries: dict[str, dict[str, Any]] = {}
    to_gen: list[dict[str, Any]] = []
    for sp in specs:
        out_png = illus_dir / sp["file"]
        if out_png.exists() and not force:
            with Image.open(out_png) as im:
                op = round(_measure_opaque_ratio(np.array(im.convert("RGBA"))), 4)
            existing_entries[sp["id"]] = {
                "id": sp["id"],
                "file": sp["file"],
                "tags": list(sp["tags"]),
                "desc": sp["desc"],
                "style_anchor": _STYLE_ANCHOR_REL,
                "opaque_ratio": op,
            }
        else:
            to_gen.append(sp)

    generated: list[str] = []
    failed: list[dict[str, Any]] = []
    new_entries: dict[str, dict[str, Any]] = dict(existing_entries)

    if to_gen:
        def _worker(sp: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
            out_png = illus_dir / sp["file"]
            res = generate_style_anchored_illustration(sp["subject_en"], out_png)
            return sp, res

        # 遵守 生图 MCP 网关 3 槽限流，默认上限 2 并发防止撞 429
        workers = max(1, min(int(max_workers or 2), len(to_gen)))
        with ThreadPoolExecutor(max_workers=workers) as ex:
            futs = [ex.submit(_worker, sp) for sp in to_gen]
            for fut in as_completed(futs):
                sp, res = fut.result()
                if res.get("ok"):
                    generated.append(sp["id"])
                    new_entries[sp["id"]] = {
                        "id": sp["id"],
                        "file": sp["file"],
                        "tags": list(sp["tags"]),
                        "desc": sp["desc"],
                        "style_anchor": _STYLE_ANCHOR_REL,
                        "opaque_ratio": float(res["opaque_ratio"]),
                    }
                    print(f"[style_assets] OK {sp['id']} -> {sp['file']} (opaque={res['opaque_ratio']})", flush=True)
                else:
                    failed.append({"id": sp["id"], "error": res.get("error")})
                    logging.warning("[style_assets] 生成插画失败 %s: %s", sp["id"], res.get("error"))

    def _merge(manifest: dict[str, Any]) -> dict[str, Any]:
        by_id = {str(it["id"]): it for it in manifest.get("items", []) if isinstance(it, dict) and it.get("id")}
        by_id.update(new_entries)

        # Preserve deterministic ordering: seeds first, then existing manifest items, then new specs
        ordered_ids: list[str] = []
        for s in SEED_ILLUSTRATIONS:
            if s["id"] in by_id and s["id"] not in ordered_ids:
                ordered_ids.append(s["id"])
        for it in manifest.get("items", []):
            cid = str(it.get("id") or "")
            if cid and cid in by_id and cid not in ordered_ids:
                ordered_ids.append(cid)
        for s in specs:
            if s["id"] in by_id and s["id"] not in ordered_ids:
                ordered_ids.append(s["id"])
        for k in by_id:
            if k not in ordered_ids:
                ordered_ids.append(k)

        manifest["items"] = [by_id[k] for k in ordered_ids if (illus_dir / by_id[k]["file"]).exists()]
        return manifest

    merged = update_manifest_atomic(_merge, manifest_path=target_manifest)
    return {
        "total": len(merged["items"]),
        "generated": generated,
        "failed": failed,
        "manifest": str(target_manifest),
    }


def normalize_illustration_key(name_or_id: str) -> str:
    """将插画名/路径归一化为去重键：若磁盘文件存在则附带内容 SHA-256 前 12 位以拦截异名同图。"""
    raw = str(name_or_id or "").strip()
    if not raw:
        return ""
    stem = Path(raw).stem.strip().lower()
    p = resolve_illustration_path(raw)
    if p is not None and p.is_file():
        try:
            digest = hashlib.sha256(p.read_bytes()).hexdigest()[:12]
            return f"sha256:{digest}"
        except OSError:
            pass
    return f"name:{stem}" if stem else ""


def match_illustration_for_beat(
    text: str,
    intent: str = "",
    *,
    exclude_ids: set[str] | None = None,
    exclude_keys: set[str] | None = None,
    strict_exclude: bool = False,
    manifest: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Pick the best matching transparent PNG illustration from manifest for a beat.

    When `strict_exclude=True`, any illustration whose ID or normalized asset key/hash
    is already in `exclude_ids` / `exclude_keys` is hard-skipped (never reused).
    """
    man = manifest or load_manifest()
    items = [it for it in (man.get("items") or []) if (ILLUSTRATIONS_DIR / it["file"]).exists()]
    if not items:
        return None
    excl = exclude_ids or set()
    excl_keys = exclude_keys or set()
    hay = f"{text} {intent}".lower()
    best_item = None
    best_score = -1.0

    for it in items:
        cid = str(it.get("id") or "")
        ckey = normalize_illustration_key(str(it.get("file") or cid))
        is_excluded = (cid in excl) or (bool(ckey) and ckey in excl_keys)
        if strict_exclude and is_excluded:
            continue
        sc = 0.0
        for tag in it.get("tags") or []:
            t_low = str(tag).strip().lower()
            if len(t_low) < 2 or t_low in _OVERBROAD_TAGS:
                continue
            if t_low in hay:
                sc += 3.0 if len(t_low) >= 3 else 2.0
        desc_tokens = re.findall(r"[\u4e00-\u9fff]{2}|[a-z0-9]{3,}", str(it.get("desc", "")).lower())
        desc_sc = 0.0
        for tok in desc_tokens:
            if tok in _OVERBROAD_DESC_TOKS:
                continue
            if tok in hay:
                desc_sc += 0.3
        sc += min(1.2, desc_sc)
        if is_excluded:
            sc -= 2.5
        if sc > best_score:
            best_score = sc
            best_item = it

    if best_item is None:
        return None
    out = dict(best_item)
    out["score"] = round(float(best_score), 3)
    out["abs_path"] = str((ILLUSTRATIONS_DIR / best_item["file"]).resolve())
    out["asset_key"] = normalize_illustration_key(str(best_item.get("file") or best_item.get("id") or ""))
    return out


def resolve_illustration_path(name_or_id: str) -> Path | None:
    """Resolve an illustration id, filename, or relative/absolute path to an existing PNG."""
    if not name_or_id:
        return None
    p = Path(name_or_id)
    if p.is_file():
        return p.resolve()
    cand = ILLUSTRATIONS_DIR / name_or_id
    if cand.is_file():
        return cand.resolve()
    cand_png = ILLUSTRATIONS_DIR / f"{name_or_id}.png"
    if cand_png.is_file():
        return cand_png.resolve()
    man = load_manifest()
    for it in man.get("items") or []:
        if it.get("id") == name_or_id or it.get("file") == name_or_id:
            fp = ILLUSTRATIONS_DIR / it["file"]
            if fp.is_file():
                return fp.resolve()
    return None
