#!/usr/bin/env python3
"""M10 封面动态模板库加载器（Open Edition）.

- 默认加载 `templates/free/cover_forms_5.json`（开源免费 5 套跨槽位形态）
- 检测到 `templates/pro/cover_vault_53.json`（¥39.99 Pro 扩展包）时自动热加载全量 53 套
- 标准化兼容用户至少提供 **1 张** `creator_profile/anchor_front.jpg`（可选 `expressions/*.jpg`）
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from shared import contract

BIGHEAD_FORMS: frozenset[str] = frozenset({"#01", "#02", "#05", "#28", "#37", "#52"})
SLOTS: tuple[str, str, str] = ("proportion_bighead", "angle_tactile", "surreal_clash")
IMAGE_EXTS: frozenset[str] = frozenset({".jpg", ".jpeg", ".png", ".webp"})


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[3]


def _load_cover_forms_pack() -> tuple[dict[str, str], ...]:
    """优先挂载 Pro 商业包（53 套），否则加载 Free 开源包（5 套）。"""
    root = _repo_root()
    pro_path = root / "templates" / "pro" / "cover_vault_53.json"
    free_path = root / "templates" / "free" / "cover_forms_5.json"
    src = pro_path if pro_path.is_file() else free_path
    if not src.is_file():
        return ()
    data = json.loads(src.read_text(encoding="utf-8"))
    rows = data.get("forms") if isinstance(data, dict) else data
    out: list[dict[str, str]] = []
    for it in rows or []:
        if not isinstance(it, dict):
            continue
        out.append({
            "form": str(it.get("form_id") or it.get("form") or ""),
            "id": str(it.get("slug") or it.get("id") or ""),
            "group": str(it.get("group") or "I"),
            "lane": str(it.get("lane") or "angle_tactile"),
            "trigger": str(it.get("trigger") or "TR-01"),
            "proportion": str(it.get("proportion") or "normal"),
            "flavor": str(it.get("flavor") or "bold_editorial_set"),
            "scene": str(it.get("scene") or ""),
            "pose": str(it.get("pose") or ""),
        })
    return tuple(out)


COVER_FORMS_53: tuple[dict[str, str], ...] = _load_cover_forms_pack()
COVER_FORMS: tuple[dict[str, str], ...] = COVER_FORMS_53

FORMS_BY_LANE: dict[str, tuple[dict[str, str], ...]] = {
    lane: tuple(x for x in COVER_FORMS_53 if x["lane"] == lane) or COVER_FORMS_53
    for lane in SLOTS
}

TRIGGERS: dict[str, str] = {
    "TR-01": "认知冲突",
    "TR-02": "好奇缺口",
    "TR-03": "成本/损失冲击",
    "TR-04": "身份代入",
    "TR-05": "数字锚定",
    "TR-06": "结果承诺",
    "TR-07": "社会证明",
    "TR-08": "争议反差",
    "TR-09": "场景痛点",
    "TR-10": "避坑预警",
    "TR-11": "权威借力",
    "TR-12": "实测对照",
    "TR-13": "反常识拆解",
    "TR-14": "红黑榜",
    "TR-15": "极简 SOP",
}

TYPOGRAPHY_STYLES: dict[str, dict[str, str]] = {
    "A_yellow_outline": {
        "name_zh": "暖琥珀金大字+炭黑粗描边+硬投影",
        "prompt_zh": "特粗无衬线杂志大字，暖琥珀金(#E5B633)填充、超粗暖炭黑(#181816)外描边与锐利复古版画硬投影",
    },
    "B_3d_metal": {
        "name_zh": "复古立体活字+暖琥珀金切面",
        "prompt_zh": "厚重复古印刷立体大字，正面暖琥珀金(#E5B633)配纸感纹理、深炭黑(#181816)挤出厚度与朱红珊瑚(#CF623B)高光",
    },
    "C_neon": {
        "name_zh": "旧报米白+朱红封签高反差大字",
        "prompt_zh": "高反差复古杂志双色大字，主字旧报米白(#EAE2D1)配暖琥珀金(#E5B633)重点字、深炭黑硬投影与朱红珊瑚压边",
    },
    "D_two_tone": {
        "name_zh": "双色强调（关键词暖琥珀金+其余旧报米）",
        "prompt_zh": "特粗几何无衬线双色杂志大字，核心关键词暖琥珀金(#E5B633)、其余旧报米白(#EAE2D1)，加暖炭黑粗描边与硬投影",
    },
    "E_perspective_3d": {
        "name_zh": "透视倾斜复古海报立体字",
        "prompt_zh": "6度以内动态透视倾斜的复古印刷立体大字，暖琥珀金与旧报米白高反差字面配暖炭黑立体投影",
    },
    "F_physical_object": {
        "name_zh": "实物形态字（朱红封签/旧报拼贴/复古胶带）",
        "prompt_zh": "融入画面物理材质的复古实物大字（朱红封签、旧报撕纸或暖琥珀金胶带标牌），带真实印刷纸纹与阴影",
    },
}

_FLAVOR_TYPO_PREFS: dict[str, tuple[str, ...]] = {
    "torn_paper_punk": ("F_physical_object", "A_yellow_outline", "D_two_tone", "E_perspective_3d", "B_3d_metal", "C_neon"),
    "physical_rip": ("F_physical_object", "E_perspective_3d", "A_yellow_outline", "D_two_tone", "B_3d_metal", "C_neon"),
    "absurd_contraption": ("B_3d_metal", "E_perspective_3d", "A_yellow_outline", "F_physical_object", "C_neon", "D_two_tone"),
    "gulliver_workshop": ("B_3d_metal", "E_perspective_3d", "D_two_tone", "A_yellow_outline", "F_physical_object", "C_neon"),
    "bold_editorial_set": ("C_neon", "D_two_tone", "E_perspective_3d", "A_yellow_outline", "B_3d_metal", "F_physical_object"),
    "dual_clone_clash": ("D_two_tone", "A_yellow_outline", "E_perspective_3d", "B_3d_metal", "C_neon", "F_physical_object"),
}


def _extract_selected_form_from_meta(data: dict[str, Any]) -> str | None:
    form = data.get("form")
    if isinstance(form, str) and form.startswith("#"):
        return form.strip()
    sel, draws = data.get("selected"), data.get("draws")
    if isinstance(sel, dict) and isinstance(draws, list):
        idx = sel.get("draw_idx")
        if isinstance(idx, int) and 0 <= idx < len(draws):
            fid = draws[idx].get("form_id")
            if isinstance(fid, str) and fid.startswith("#"):
                return fid.strip()
    return None


def load_recent_forms(ep: Path, opts: dict[str, Any] | None = None) -> list[str]:
    opts = opts or {}
    recent: list[str] = []
    seen: set[str] = set()

    def _add(fid: str) -> None:
        fid = str(fid).strip()
        if fid.startswith("#") and fid not in seen:
            seen.add(fid)
            recent.append(fid)

    hist_file = opts.get("history_file")
    if hist_file:
        hp = Path(str(hist_file)).expanduser()
        if hp.is_file():
            try:
                for fid in json.loads(hp.read_text(encoding="utf-8")).get("recent_forms") or []:
                    _add(fid)
            except Exception:
                pass

    episodes_dir = Path(contract.paths()["episodes_dir"])
    ep_resolved = ep.resolve()
    if episodes_dir.is_dir():
        for mp in sorted(episodes_dir.glob("*/cover/cover_meta.json"), key=lambda p: p.stat().st_mtime, reverse=True):
            try:
                if mp.parent.parent.resolve() != ep_resolved:
                    if (fid := _extract_selected_form_from_meta(json.loads(mp.read_text(encoding="utf-8")))):
                        _add(fid)
            except Exception:
                continue
    return recent


def stable_seed_from_text(text: str) -> int:
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    return int(digest[:8], 16) % max(1, len(COVER_FORMS_53))


def pick_orthogonal_cover_specs(
    seed_idx: int = 0,
    cand_offset: int = 0,
    *,
    exclude_forms: set[str] | None = None,
    priority_exclude_forms: set[str] | None = None,
    hard_exclude_forms: set[str] | None = None,
) -> list[dict[str, str]]:
    """从当前可用形态库（Free 5 套 / Pro 53 套）三槽位各抽 1 张不重复形态。"""
    if not COVER_FORMS_53:
        raise FileNotFoundError("未找到封面形态库，请检查 templates/free/cover_forms_5.json")
    banned_all = set(exclude_forms or ())
    banned_prio = set(priority_exclude_forms or ()) | set(hard_exclude_forms or ())
    base_i = max(0, int(seed_idx)) + max(0, int(cand_offset))
    picked: list[dict[str, str]] = []
    used_forms: set[str] = set()
    used_triggers: set[str] = set()

    for lane_idx, lane_name in enumerate(SLOTS):
        pool = FORMS_BY_LANE[lane_name]
        n = len(pool)
        start = (base_i + cand_offset * lane_idx) % n
        chosen = next((dict(pool[(start + s) % n]) for s in range(n) if pool[(start + s) % n]["form"] not in banned_all and pool[(start + s) % n]["form"] not in used_forms), None)
        if chosen is None:
            chosen = next((dict(pool[(start + s) % n]) for s in range(n) if pool[(start + s) % n]["form"] not in banned_prio and pool[(start + s) % n]["form"] not in used_forms), None)
        if chosen is None:
            chosen = dict(pool[start])
        if chosen["trigger"] in used_triggers:
            for tr_n in range(1, 16):
                if (tr_code := f"TR-{tr_n:02d}") not in used_triggers:
                    chosen["trigger"] = tr_code
                    break
        used_forms.add(chosen["form"])
        used_triggers.add(chosen["trigger"])
        picked.append(chosen)
    return picked


def pick_typographies_for_forms(forms: list[dict[str, str]]) -> list[str]:
    used: set[str] = set()
    out: list[str] = []
    all_keys = list(TYPOGRAPHY_STYLES.keys())
    for spec in forms:
        prefs = _FLAVOR_TYPO_PREFS.get(spec.get("flavor", ""), tuple(all_keys))
        chosen = next((k for k in prefs if k not in used), next((k for k in all_keys if k not in used), all_keys[0]))
        used.add(chosen)
        out.append(chosen)
    return out


def list_valid_real_photos() -> list[Path]:
    """读取用户 creator_profile/ 下的正脸锚点照（最少只需 1 张 anchor_front.jpg）。"""
    rp_dir = Path(contract.paths()["real_photos"]).resolve()
    if not rp_dir.is_dir():
        raise FileNotFoundError(f"请创建创作者照片目录并放入 anchor_front.jpg: {rp_dir}")
    photos = sorted(p.resolve() for p in rp_dir.iterdir() if p.is_file() and p.suffix.lower() in IMAGE_EXTS)
    if not photos:
        raise FileNotFoundError(f"至少需要放入 1 张正脸锚点照（例如 anchor_front.jpg）到: {rp_dir}")
    return photos


def list_expression_masters() -> list[Path]:
    """读取用户可选的表情母版（creator_profile/expressions/*.jpg）；若为空则返回空列表自动降级。"""
    em_dir = Path(contract.paths()["expression_masters"]).resolve()
    if not em_dir.is_dir():
        return []
    return sorted(p.resolve() for p in em_dir.iterdir() if p.is_file() and p.suffix.lower() in IMAGE_EXTS)


def select_refs_for_draw(
    form_spec: dict[str, str],
    draw_idx: int,
    preferred_master_name: str | None = None,
) -> list[str]:
    """选出参考图：必填 1 张正脸照 + 可选 1 张表情母版（没传表情母版时仅用正脸照，开箱可用）。"""
    del form_spec
    real_photos = list_valid_real_photos()
    primary = next((p for p in real_photos if "anchor_front" in p.name), real_photos[0])
    masters = list_expression_masters()
    if not masters:
        return [str(primary)]
    chosen_master: Path | None = None
    if preferred_master_name:
        clean_name = Path(preferred_master_name).name.lower()
        chosen_master = next((m for m in masters if m.name.lower() == clean_name or m.stem.lower() == clean_name), None)
    if chosen_master is None:
        chosen_master = masters[draw_idx % len(masters)]
    return [str(primary), str(chosen_master)]


TYPOGRAPHY_SPECS: dict[str, dict[str, str]] = {
    k: {"name": v["name_zh"], "prompt_desc": v["prompt_zh"]}
    for k, v in TYPOGRAPHY_STYLES.items()
}


def load_history_forms(ep: Path, history_file: str | Path | None = None) -> list[str]:
    return load_recent_forms(ep, {"history_file": history_file} if history_file else {})


def seed_from_text(text: str) -> int:
    return stable_seed_from_text(text)


def pick_typographies_for_draws(forms: list[dict[str, str]]) -> list[str]:
    return pick_typographies_for_forms(forms)


def select_refs_for_card(form_spec: dict[str, str], *, card_idx: int = 0) -> list[str]:
    return select_refs_for_draw(form_spec, draw_idx=card_idx)
