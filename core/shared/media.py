"""媒体工具：ffprobe、抽帧、dHash。本文件只读。"""
from __future__ import annotations

import json
import shutil
import subprocess
from fractions import Fraction
from pathlib import Path
from typing import Any

import cv2
import numpy as np

_EXTRA_BIN_DIRS = ("/opt/homebrew/bin", "/usr/local/bin")


def find_bin(name: str, *, required: bool = False) -> str | None:
    """统一命令行工具发现：shutil.which -> /opt/homebrew/bin -> /usr/local/bin。"""
    found = shutil.which(name)
    if found:
        return found
    for prefix in _EXTRA_BIN_DIRS:
        cand = Path(prefix) / name
        if cand.is_file():
            return str(cand)
    if required:
        raise FileNotFoundError(f"找不到必需命令行工具: {name}")
    return None


def probe(path: str | Path) -> dict[str, Any]:
    ffprobe = find_bin("ffprobe") or "ffprobe"
    out = subprocess.run(
        [ffprobe, "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)],
        capture_output=True, text=True, check=True).stdout
    d = json.loads(out)
    v = next((s for s in d["streams"] if s["codec_type"] == "video"), None)
    a = next((s for s in d["streams"] if s["codec_type"] == "audio"), None)
    res: dict[str, Any] = {"duration": float(d["format"].get("duration", 0)), "has_audio": a is not None,
                           "has_video": v is not None}
    if v:
        res.update(width=int(v["width"]), height=int(v["height"]),
                   r_fps=float(Fraction(v["r_frame_rate"])), avg_fps=float(Fraction(v["avg_frame_rate"] or "0/1")),
                   nb_frames=int(v.get("nb_frames", 0) or 0))
    if a:
        res.update(sample_rate=int(a.get("sample_rate", 0)), channels=int(a.get("channels", 0)))
    return res


def frame_at(path: str | Path, t: float) -> np.ndarray | None:
    cap = cv2.VideoCapture(str(path))
    cap.set(cv2.CAP_PROP_POS_MSEC, max(0.0, t) * 1000)
    ok, img = cap.read()
    cap.release()
    return img if ok else None


def save_frame(path: str | Path, t: float, out: str | Path) -> Path | None:
    img = frame_at(path, t)
    if img is None:
        return None
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(out), img)
    return Path(out)


def dhash(img: np.ndarray) -> str:
    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) if img.ndim == 3 else img
    s = cv2.resize(g, (9, 8), interpolation=cv2.INTER_AREA)
    bits = (s[:, 1:] > s[:, :-1]).flatten()
    return "%016x" % int("".join("1" if b else "0" for b in bits), 2)


def hamming(a: str, b: str) -> int:
    return bin(int(a, 16) ^ int(b, 16)).count("1")


def similarity(a: np.ndarray, b: np.ndarray, size: tuple[int, int] = (160, 120)) -> float:
    """两帧的灰度相关系数（-1..1），用于成片对 EDL 的抽查。"""
    ga = cv2.resize(cv2.cvtColor(a, cv2.COLOR_BGR2GRAY), size).astype(np.float32)
    gb = cv2.resize(cv2.cvtColor(b, cv2.COLOR_BGR2GRAY), size).astype(np.float32)
    ga -= ga.mean(); gb -= gb.mean()
    den = float(np.sqrt((ga * ga).sum() * (gb * gb).sum())) or 1.0
    return float((ga * gb).sum() / den)
