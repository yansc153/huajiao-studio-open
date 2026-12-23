"""2.2 拿素材与标准化转码：支持 local_sources / urls / topic.source_posts 三种输入，统一转为 30fps、无音轨、H.264。"""
from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from shared import contract, media

VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".webm", ".m4v", ".avi", ".ts", ".flv"}


@dataclass
class SourceRecord:
    source_id: str
    rel_path: str
    abs_path: Path
    origin_url: str
    credit: str
    duration_s: float
    width: int
    height: int
    fps: float


def _resolve_bin(name: str) -> str:
    found = media.find_bin(name, required=True)
    assert found is not None
    return found


def transcode_to_standard(src: Path, dst: Path, *, fps: int = 30) -> dict[str, Any]:
    """将任意输入视频转成 30fps、无音轨、H.264、yuv420p 的 MP4，并用 ffprobe 实测返回参数。"""
    ffmpeg_bin = _resolve_bin("ffmpeg")
    dst.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        ffmpeg_bin,
        "-y",
        "-i",
        str(src),
        "-an",
        "-vf",
        "scale=trunc(iw/2)*2:trunc(ih/2)*2",
        "-r",
        str(fps),
        "-c:v",
        "libx264",
        "-preset",
        "fast",
        "-crf",
        "20",
        "-pix_fmt",
        "yuv420p",
        "-movflags",
        "+faststart",
        str(dst),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg 转码失败 ({src.name}): {proc.stderr[-500:]}")
    info = media.probe(dst)
    if not info.get("has_video") or info.get("duration", 0) <= 0:
        raise RuntimeError(f"转码后文件无效: {dst}")
    return info


def download_url(url: str, out_dir: Path, idx: int) -> tuple[Path, str]:
    """用 yt-dlp 下载单条链接，返回 (本地视频路径, credit 字符串)。"""
    yt_dlp_bin = _resolve_bin("yt-dlp")
    out_dir.mkdir(parents=True, exist_ok=True)
    prefix = f"dl_{idx:02d}"
    template = str(out_dir / f"{prefix}_%(id)s.%(ext)s")
    cmd = [
        yt_dlp_bin,
        "--no-playlist",
        "--write-info-json",
        "-f",
        "bv*[ext=mp4]+ba[ext=m4a]/b[ext=mp4]/bv*+ba/b",
        "--merge-output-format",
        "mp4",
        "-o",
        template,
        url,
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
    if proc.returncode != 0:
        raise RuntimeError(f"yt-dlp 下载失败 ({url}): {proc.stderr[-400:]}")

    candidates = sorted(
        p for p in out_dir.glob(f"{prefix}_*") if p.is_file() and p.suffix.lower() in VIDEO_EXTS
    )
    if not candidates:
        raise RuntimeError(f"yt-dlp 未产出视频文件 ({url})")
    video_path = candidates[0]

    credit = _credit_from_info_json(video_path, url)
    return video_path, credit


def _credit_from_info_json(video_path: Path, url: str) -> str:
    info_json = video_path.with_suffix(".info.json")
    if info_json.exists():
        try:
            meta = json.loads(info_json.read_text(encoding="utf-8"))
            uploader = str(meta.get("uploader") or meta.get("channel") or meta.get("extractor_key") or "").strip()
            title = str(meta.get("title") or "").strip()
            if uploader and title:
                return f"{uploader}: {title[:60]}"
            if title:
                return title[:80]
            if uploader:
                return uploader
        except Exception:  # noqa: BLE001
            pass
    host = urlparse(url).netloc or "web"
    return f"来源: {host}"


def _collect_local_videos(local_dir: Path) -> list[tuple[Path, str, str]]:
    if not local_dir.exists() or not local_dir.is_dir():
        raise FileNotFoundError(f"local_sources 目录不存在: {local_dir}")
    files = sorted(
        p for p in local_dir.iterdir()
        if (p.is_file() or p.is_symlink()) and p.suffix.lower() in VIDEO_EXTS and not p.name.startswith(".")
    )
    if not files:
        raise RuntimeError(f"local_sources 目录里没有可用视频: {local_dir}")
    return [(p, "", f"本地素材: {p.stem}") for p in files]


def _collect_url_videos(urls: list[tuple[str, str]], download_dir: Path) -> list[tuple[Path, str, str]]:
    results: list[tuple[Path, str, str]] = []
    errors: list[str] = []
    for idx, (url, fallback_credit) in enumerate(urls, start=1):
        try:
            vpath, credit = download_url(url, download_dir, idx)
            results.append((vpath, url, credit or fallback_credit))
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{url}: {exc}")
    if not results:
        raise RuntimeError("所有在线链接均下载失败: " + " | ".join(errors[:5]))
    return results


def ingest_sources(ep: Path, opts: dict[str, Any], topic: dict[str, Any]) -> list[SourceRecord]:
    """按优先级 local_sources > urls > topic.source_posts 获取并标准化转码原片。"""
    work = contract.work_dir(ep, "m02")
    sources_dir = contract.ep_path(ep, "broll_sources_dir")
    sources_dir.mkdir(parents=True, exist_ok=True)

    raw_items: list[tuple[Path, str, str]]
    if opts.get("local_sources"):
        raw_items = _collect_local_videos(Path(str(opts["local_sources"])).expanduser().resolve())
    elif opts.get("urls"):
        url_list = [u.strip() for u in str(opts["urls"]).split(",") if u.strip()]
        if not url_list:
            raise ValueError("opts.urls 为空")
        raw_items = _collect_url_videos([(u, "") for u in url_list], work / "downloads")
    else:
        posts = topic.get("source_posts") or []
        url_pairs = [
            (str(p["url"]).strip(), str(p.get("note") or p.get("platform") or "").strip())
            for p in posts
            if isinstance(p, dict) and str(p.get("url") or "").strip()
        ]
        if not url_pairs:
            raise RuntimeError("未提供 local_sources / urls，且 topic.json 里没有 source_posts 链接")
        raw_items = _collect_url_videos(url_pairs, work / "downloads")

    records: list[SourceRecord] = []
    for idx, (src_path, origin_url, credit) in enumerate(raw_items, start=1):
        source_id = f"S{idx:02d}"
        rel_path = f"broll/sources/{source_id}.mp4"
        dst_path = ep / rel_path
        info = transcode_to_standard(src_path, dst_path, fps=30)
        fps_val = float(info.get("avg_fps") or info.get("r_fps") or 30.0)
        records.append(
            SourceRecord(
                source_id=source_id,
                rel_path=rel_path,
                abs_path=dst_path,
                origin_url=origin_url,
                credit=credit or f"素材 {source_id}",
                duration_s=round(float(info["duration"]), 3),
                width=int(info["width"]),
                height=int(info["height"]),
                fps=round(fps_val, 3),
            )
        )
    return records
