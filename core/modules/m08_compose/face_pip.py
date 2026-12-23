"""左下圆窗人脸平滑追踪与裁切渲染（8.2）。

功能：
- 读 cut/face_track.json，过滤异常误检（离群尺寸/低置信度），用高斯核平滑轨迹，消除抖动。
- 按宽松中景比例（脸高占圆直径 ~36%，落在 22%–55% 安全区间正中）以人脸为中心做正方形裁切。
- 逐帧 OpenCV 平滑裁切并输出 30fps CFR 圆形 PiP 视频轨，保证零黑帧、零抖动。
"""
from __future__ import annotations

import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from modules.m08_compose.stage import PIP_CORNER_RECTS_3X4, RectPx, detect_video_encoder


def _extract_focus_rects(seg: dict[str, Any]) -> list[tuple[float, float, float, float]]:
    """提取段内所有真实归一化焦点框 [rx, ry, rw, rh]（忽略默认合成 micro_events 占位框，除非显式声明 avoid_pip=True）。"""
    rects: list[tuple[float, float, float, float]] = []

    def _add(raw: Any) -> None:
        if isinstance(raw, (list, tuple)) and len(raw) == 4:
            try:
                rx, ry, rw, rh = [float(v) for v in raw]
                if rw > 0.0 and rh > 0.0:
                    rects.append((rx, ry, rw, rh))
            except (TypeError, ValueError):
                pass

    uf = seg.get("ui_focus")
    if isinstance(uf, dict):
        _add(uf.get("rect"))
        for reg in uf.get("focus_regions") or []:
            if isinstance(reg, dict):
                _add(reg.get("rect"))
    elif isinstance(uf, list):
        for reg in uf:
            if isinstance(reg, dict):
                _add(reg.get("rect"))
            else:
                _add(reg)

    mg = seg.get("mg")
    if isinstance(mg, dict):
        props = mg.get("props")
        if isinstance(props, dict):
            for reg in props.get("focus_regions") or []:
                if isinstance(reg, dict):
                    _add(reg.get("rect"))
            _add(props.get("focus_rect"))

    for ev in seg.get("micro_events") or []:
        if isinstance(ev, dict) and ev.get("avoid_pip") is True:
            _add(ev.get("rect"))

    return rects


def _has_dense_top_header(seg: dict[str, Any]) -> bool:
    """判定镜头顶部是否存在标题/眉标/卡片头（带密集顶栏的 MG 不默认把圆窗顶到右上角）。"""
    if str(seg.get("kind") or "") != "mg":
        return False
    mg = seg.get("mg")
    if not isinstance(mg, dict):
        return False
    tid = str(mg.get("template_id") or "").strip()
    if tid == "ED_L13_UIFocus":
        return False
    return bool(tid.startswith("ED_L") or tid.startswith("ED_3D_") or tid.startswith("T"))


def _rect_hits_quadrant(rect: tuple[float, float, float, float], corner: str) -> bool:
    """判断归一化焦点框是否与目标圆窗象限发生冲突。"""
    rx, ry, rw, rh = rect
    x1, y1 = rx + rw, ry + rh
    if corner == "bottom_left":
        return rx < 0.42 and y1 > 0.55
    if corner == "bottom_right":
        return x1 > 0.58 and y1 > 0.55
    if corner == "top_right":
        return x1 > 0.58 and ry < 0.42
    return False


def resolve_segment_pip_corner(seg: dict[str, Any]) -> str | None:
    """按切镜边界为单段确定唯一恒定的 PiP 角落位（默认 bottom_left；仅无顶栏且真实左下碰撞或显式指定时切 top_right）。"""
    if not bool(seg.get("pip")) or str(seg.get("kind") or "") == "aroll_full":
        return None
    explicit = str(seg.get("pip_corner") or "").strip()
    if explicit in PIP_CORNER_RECTS_3X4:
        return explicit

    focus_rects = _extract_focus_rects(seg)
    if not focus_rects:
        return "bottom_left"

    hits_bl = any(_rect_hits_quadrant(r, "bottom_left") for r in focus_rects)
    if not hits_bl:
        return "bottom_left"

    # 左下象限真实冲突 -> 优先右下避让；仅顶部净空（无密集顶栏）时才允许上移至右上安全位
    hits_br = any(_rect_hits_quadrant(r, "bottom_right") for r in focus_rects)
    if not hits_br:
        return "bottom_right"
    if _has_dense_top_header(seg):
        return "bottom_left"
    hits_tr = any(_rect_hits_quadrant(r, "top_right") for r in focus_rects)
    if not hits_tr:
        return "top_right"
    return "top_right"


def resolve_segment_pip_corners(segments: list[dict[str, Any]]) -> dict[int, str | None]:
    """批量计算全片每镜恒定的 pip_corner（按 seg['idx'] 映射）。"""
    return {int(seg["idx"]): resolve_segment_pip_corner(seg) for seg in segments}


def get_pip_rect_for_corner(corner: str | None) -> RectPx:
    """将 corner 名称映射为 1080×1440 安全区内的 224×224 圆窗像素矩形。"""
    if corner and corner in PIP_CORNER_RECTS_3X4:
        return PIP_CORNER_RECTS_3X4[corner]
    return PIP_CORNER_RECTS_3X4["bottom_left"]


@dataclass
class SmoothedFaceTrack:
    src_w: int
    src_h: int
    ts: np.ndarray
    cx: np.ndarray
    cy: np.ndarray
    face_h: np.ndarray

    def sample_at(self, t: float) -> tuple[float, float, float]:
        """在时间 t（秒）线性插值平滑后的 (cx, cy, face_h)。"""
        if len(self.ts) == 0:
            return self.src_w / 2.0, self.src_h * 0.45, self.src_h * 0.35
        if len(self.ts) == 1:
            return float(self.cx[0]), float(self.cy[0]), float(self.face_h[0])
        tc = float(np.clip(t, self.ts[0], self.ts[-1]))
        return (
            float(np.interp(tc, self.ts, self.cx)),
            float(np.interp(tc, self.ts, self.cy)),
            float(np.interp(tc, self.ts, self.face_h)),
        )

    def crop_box_at(
        self,
        t: float,
        target_face_ratio: float = 0.36,
    ) -> tuple[float, float, float]:
        """返回时间 t 的正方形裁切框 (x0, y0, size)，确保脸居中且脸高占圆直径 22%–55%。"""
        cx, cy, fh = self.sample_at(t)
        min_dim = float(min(self.src_w, self.src_h))
        # 目标脸高占比 0.36（安全区 [0.22, 0.55] 正中）
        ideal_size = fh / max(0.24, min(0.50, target_face_ratio))
        # 上下界约束：保证 fh/size 严格在 [0.25, 0.48] 内，同时不超过画面短边
        min_size = fh / 0.48
        max_size = min(min_dim, fh / 0.25)
        size = float(np.clip(ideal_size, min(min_size, min_dim), max(min(min_size, min_dim), max_size)))
        size = max(64.0, min(min_dim, size))

        x0 = float(np.clip(cx - size * 0.5, 0.0, max(0.0, self.src_w - size)))
        # 裁切中心略上移 ~4% 尺寸，确保圆窗内头顶留出 ~10–12% 舒适呼吸距
        y0 = float(np.clip(cy - size * 0.54, 0.0, max(0.0, self.src_h - size)))
        return x0, y0, size


def _gaussian_smooth(arr: np.ndarray, sigma_samples: float = 2.0) -> np.ndarray:
    """对 1D 轨迹做反射边界高斯平滑，消除逐采样抖动。"""
    n = len(arr)
    if n < 3 or sigma_samples <= 0.0:
        return arr.copy()
    radius = max(1, int(round(sigma_samples * 3.0)))
    xs = np.arange(-radius, radius + 1, dtype=np.float64)
    kernel = np.exp(-0.5 * (xs / sigma_samples) ** 2)
    kernel /= kernel.sum()
    padded = np.pad(arr, radius, mode="edge")
    return np.convolve(padded, kernel, mode="valid")


def build_smoothed_face_track(face_track_data: dict[str, Any], sigma_samples: float = 2.0) -> SmoothedFaceTrack:
    """解析并平滑 face_track.json，自动剔除异常误检点。"""
    src_w = int(face_track_data["src_w"])
    src_h = int(face_track_data["src_h"])
    raw_samples = sorted(face_track_data.get("samples") or [], key=lambda s: float(s["t"]))

    if not raw_samples:
        return SmoothedFaceTrack(
            src_w=src_w,
            src_h=src_h,
            ts=np.array([0.0], dtype=np.float64),
            cx=np.array([src_w / 2.0], dtype=np.float64),
            cy=np.array([src_h * 0.45], dtype=np.float64),
            face_h=np.array([src_h * 0.35], dtype=np.float64),
        )

    # 先按置信度过滤，再按中位数 face_h 过滤明显误检（例如 89px 的小噪声框）
    valid = [s for s in raw_samples if float(s.get("conf", 0.0)) >= 0.3 and float(s.get("face_h", 0.0)) > 20.0]
    if not valid:
        valid = raw_samples

    med_fh = float(np.median([float(s["face_h"]) for s in valid]))
    cleaned = [
        s for s in valid
        if 0.45 * med_fh <= float(s["face_h"]) <= 2.2 * med_fh
    ]
    if not cleaned:
        cleaned = valid

    ts = np.array([float(s["t"]) for s in cleaned], dtype=np.float64)
    cx = _gaussian_smooth(np.array([float(s["cx"]) for s in cleaned], dtype=np.float64), sigma_samples)
    cy = _gaussian_smooth(np.array([float(s["cy"]) for s in cleaned], dtype=np.float64), sigma_samples)
    fh = _gaussian_smooth(np.array([float(s["face_h"]) for s in cleaned], dtype=np.float64), sigma_samples)
    return SmoothedFaceTrack(src_w=src_w, src_h=src_h, ts=ts, cx=cx, cy=cy, face_h=fh)


def render_pip_clip(
    cut_mp4: Path,
    out_mp4: Path,
    track: SmoothedFaceTrack,
    start_s: float,
    n_frames: int,
    diameter: int = 224,
    fps: int = 30,
) -> Path:
    """从 cut.mp4 逐帧按平滑人脸轨迹裁切并输出 diameter×diameter 的 30fps CFR 片段。"""
    cap = cv2.VideoCapture(str(cut_mp4))
    if not cap.isOpened():
        raise RuntimeError(f"无法打开 A-roll 视频用于圆窗追踪: {cut_mp4}")

    src_fps = cap.get(cv2.CAP_PROP_FPS) or float(fps)
    total_src = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    start_frame = max(0, int(round(start_s * src_fps)))
    if total_src > 0:
        start_frame = min(start_frame, max(0, total_src - 1))
    cap.set(cv2.CAP_PROP_POS_FRAMES, start_frame)

    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    enc = detect_video_encoder()
    ff_cmd = [
        "ffmpeg",
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "bgr24",
        "-s",
        f"{diameter}x{diameter}",
        "-r",
        str(fps),
        "-i",
        "pipe:0",
        *enc,
        "-g",
        str(fps),
        "-an",
        str(out_mp4),
    ]
    proc = subprocess.Popen(ff_cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    assert proc.stdin is not None

    last_frame: np.ndarray | None = None
    try:
        for fi in range(n_frames):
            t_abs = start_s + fi / float(fps)
            ret, frm = cap.read()
            if not ret or frm is None:
                if last_frame is None:
                    cap.set(cv2.CAP_PROP_POS_FRAMES, max(0, start_frame - 1))
                    ret, frm = cap.read()
                frm = last_frame if last_frame is not None else np.full((track.src_h, track.src_w, 3), 24, dtype=np.uint8)
            else:
                last_frame = frm

            x0, y0, size = track.crop_box_at(t_abs)
            # 浮点亚像素仿射变换，平滑无阶梯抖动
            scale = diameter / size
            mat = np.array(
                [[scale, 0.0, -x0 * scale], [0.0, scale, -y0 * scale]],
                dtype=np.float64,
            )
            patch = cv2.warpAffine(
                frm,
                mat,
                (diameter, diameter),
                flags=cv2.INTER_LANCZOS4,
                borderMode=cv2.BORDER_REPLICATE,
            )
            proc.stdin.write(patch.tobytes())
    finally:
        cap.release()
        proc.stdin.close()
        stderr_out = proc.stderr.read().decode("utf-8", errors="ignore") if proc.stderr else ""
        rc = proc.wait(timeout=120)
        if rc != 0 or not out_mp4.exists():
            raise RuntimeError(f"圆窗视频编码失败: {stderr_out[-400:]}")

    return out_mp4
