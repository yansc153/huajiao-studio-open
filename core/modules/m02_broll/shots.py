"""2.3 切镜头：场景切换检测（cv2 HSV 直方图差 + 帧差），合并过短、拆开过长（1–12 秒），不从动作中途硬切。"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np


@dataclass
class ShotWindow:
    start_s: float
    end_s: float
    action_complete: bool = True


def _sample_video_curves(video_path: Path, sample_fps: float = 5.0) -> tuple[list[float], list[float], list[float], float]:
    """采样视频时间轴，返回 (timestamps, hist_deltas, motion_energies, duration_s)。"""
    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        raise RuntimeError(f"OpenCV 无法打开视频: {video_path}")

    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    frame_count = cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0
    step = max(1, int(round(fps / max(1.0, sample_fps))))

    timestamps: list[float] = []
    hist_deltas: list[float] = []
    motion_energies: list[float] = []

    prev_gray: np.ndarray | None = None
    prev_hist: np.ndarray | None = None
    idx = 0

    while True:
        ok, frame = cap.read()
        if not ok:
            break
        if idx % step == 0:
            t = idx / fps
            small = cv2.resize(frame, (160, 90), interpolation=cv2.INTER_AREA)
            gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
            hsv = cv2.cvtColor(small, cv2.COLOR_BGR2HSV)
            hist = cv2.calcHist([hsv], [0, 1], None, [16, 8], [0, 180, 0, 256])
            cv2.normalize(hist, hist)

            if prev_gray is not None and prev_hist is not None:
                # Bhattacharyya 距离：0 表示完全相同，1 表示完全不同
                h_delta = float(cv2.compareHist(prev_hist, hist, cv2.HISTCMP_BHATTACHARYYA))
                m_energy = float(np.abs(gray.astype(np.float32) - prev_gray.astype(np.float32)).mean())
            else:
                h_delta = 0.0
                m_energy = 0.0

            timestamps.append(t)
            hist_deltas.append(h_delta)
            motion_energies.append(m_energy)
            prev_gray = gray
            prev_hist = hist
        idx += 1

    cap.release()
    est_dur = (idx / fps) if idx > 0 else (frame_count / fps if frame_count > 0 else 0.0)
    return timestamps, hist_deltas, motion_energies, est_dur


def _detect_scene_cuts(
    timestamps: list[float],
    hist_deltas: list[float],
    motion_energies: list[float],
    duration_s: float,
    *,
    hist_thresh: float = 0.28,
    min_gap_s: float = 1.0,
) -> list[float]:
    """基于直方图突变 + 帧差峰值检测镜头切点（返回严格递增的时间戳列表）。"""
    if len(timestamps) < 3:
        return []

    # 结合绝对阈值与自适应中位数阈值，避免静态/低对比视频漏切或高动态视频乱切
    med_h = float(np.median(hist_deltas[1:])) if len(hist_deltas) > 1 else 0.0
    std_h = float(np.std(hist_deltas[1:])) if len(hist_deltas) > 1 else 0.0
    adaptive_h = max(hist_thresh, med_h + 2.5 * std_h)

    med_m = float(np.median(motion_energies[1:])) if len(motion_energies) > 1 else 0.0
    std_m = float(np.std(motion_energies[1:])) if len(motion_energies) > 1 else 0.0
    adaptive_m = max(18.0, med_m + 3.0 * std_m)

    raw_cuts: list[tuple[float, float]] = []
    for i in range(1, len(timestamps)):
        t = timestamps[i]
        if t < min_gap_s or (duration_s - t) < min_gap_s:
            continue
        hd = hist_deltas[i]
        me = motion_energies[i]
        if hd >= adaptive_h or (hd >= hist_thresh * 0.85 and me >= adaptive_m):
            # 局部极大值过滤，防止一次转场触发连续两帧
            prev_hd = hist_deltas[i - 1]
            next_hd = hist_deltas[i + 1] if i + 1 < len(hist_deltas) else 0.0
            if hd >= prev_hd and hd >= next_hd:
                raw_cuts.append((t, hd))

    # 合并距离过近的切点，保留变化更强的一个
    cuts: list[float] = []
    for t, score in raw_cuts:
        if not cuts:
            cuts.append(t)
        elif t - cuts[-1] >= min_gap_s:
            cuts.append(t)
    return cuts


def _motion_at(timestamps: list[float], motion_energies: list[float], t: float, window_s: float = 0.4) -> float:
    vals = [m for ts, m in zip(timestamps, motion_energies) if abs(ts - t) <= window_s]
    return float(np.mean(vals)) if vals else 0.0


def _best_quiet_split(
    start_s: float,
    end_s: float,
    timestamps: list[float],
    motion_energies: list[float],
    *,
    min_len: float = 1.5,
    max_len: float = 12.0,
) -> tuple[float, bool]:
    """在 [start_s, end_s] 中找一个尽量不打断动作的切分点，返回 (split_t, is_clean_split)。"""
    lo = max(start_s + min_len, end_s - max_len)
    hi = min(end_s - min_len, start_s + max_len)
    if lo > hi:
        lo = start_s + min_len
        hi = end_s - min_len
    mid = (lo + hi) / 2.0

    cands = [
        (ts, m)
        for ts, m in zip(timestamps, motion_energies)
        if lo <= ts <= hi
    ]
    if not cands:
        return round(mid, 3), False

    # 优先选运动能量低且靠近中点的位置
    span = max(0.5, hi - lo)
    seg_motions = [m for ts, m in zip(timestamps, motion_energies) if start_s <= ts <= end_s]
    p65 = float(np.percentile(seg_motions, 65)) if seg_motions else 12.0

    best_t = mid
    best_cost = float("inf")
    best_m = 0.0
    for ts, m in cands:
        dist_penalty = abs(ts - mid) / span * 4.0
        cost = m + dist_penalty
        if cost < best_cost:
            best_cost = cost
            best_t = ts
            best_m = m

    # 如果最安静的切点仍然处于高运动中，说明动作没做完就被强行切开了
    is_clean = best_m <= max(10.0, p65)
    return round(best_t, 3), is_clean


def segment_video(
    video_path: Path,
    duration_s: float,
    *,
    min_s: float = 1.0,
    max_s: float = 12.0,
    hist_thresh: float = 0.28,
) -> list[ShotWindow]:
    """将单条视频切成若干 1–12 秒的镜头窗口。"""
    if duration_s <= 0:
        raise ValueError(f"无效视频时长: {duration_s}")
    if duration_s <= min_s:
        return [ShotWindow(start_s=0.0, end_s=round(duration_s, 3), action_complete=True)]

    timestamps, hist_deltas, motion_energies, _ = _sample_video_curves(video_path, sample_fps=5.0)
    cuts = _detect_scene_cuts(
        timestamps,
        hist_deltas,
        motion_energies,
        duration_s,
        hist_thresh=hist_thresh,
        min_gap_s=min_s,
    )

    # 1. 由切点构建初始镜头列表
    boundaries = [0.0] + [round(c, 3) for c in cuts if 0.0 < c < duration_s] + [round(duration_s, 3)]
    raw_shots: list[ShotWindow] = []
    for a, b in zip(boundaries[:-1], boundaries[1:]):
        if b > a:
            raw_shots.append(ShotWindow(start_s=a, end_s=b, action_complete=True))

    if not raw_shots:
        raw_shots = [ShotWindow(start_s=0.0, end_s=round(duration_s, 3), action_complete=True)]

    # 2. 合并过短镜头（< min_s）
    merged: list[ShotWindow] = []
    for shot in raw_shots:
        if not merged:
            merged.append(shot)
            continue
        if (shot.end_s - shot.start_s) < min_s:
            merged[-1] = ShotWindow(
                start_s=merged[-1].start_s,
                end_s=shot.end_s,
                action_complete=merged[-1].action_complete and shot.action_complete,
            )
        elif (merged[-1].end_s - merged[-1].start_s) < min_s:
            merged[-1] = ShotWindow(
                start_s=merged[-1].start_s,
                end_s=shot.end_s,
                action_complete=merged[-1].action_complete and shot.action_complete,
            )
        else:
            merged.append(shot)

    # 3. 拆开过长镜头（> max_s），尽量在低运动处切分；若动作未完被迫切断则标 action_complete=False
    final_shots: list[ShotWindow] = []
    queue = list(merged)
    while queue:
        cur = queue.pop(0)
        length = cur.end_s - cur.start_s
        if length <= max_s:
            final_shots.append(cur)
            continue
        split_t, is_clean = _best_quiet_split(
            cur.start_s,
            cur.end_s,
            timestamps,
            motion_energies,
            min_len=max(min_s, 1.5),
            max_len=max_s,
        )
        left = ShotWindow(
            start_s=cur.start_s,
            end_s=split_t,
            action_complete=cur.action_complete and is_clean,
        )
        right = ShotWindow(
            start_s=split_t,
            end_s=cur.end_s,
            action_complete=cur.action_complete and is_clean,
        )
        queue.insert(0, right)
        queue.insert(0, left)

    # 4. 最终边界安全夹紧，确保每个镜头都在 [0, duration_s] 且 1.0 <= len <= 12.0
    cleaned: list[ShotWindow] = []
    for s in final_shots:
        a = max(0.0, round(s.start_s, 3))
        b = min(round(duration_s, 3), round(s.end_s, 3))
        if b - a < min_s and cleaned:
            prev = cleaned[-1]
            if b - prev.start_s <= max_s:
                cleaned[-1] = ShotWindow(
                    start_s=prev.start_s,
                    end_s=b,
                    action_complete=prev.action_complete and s.action_complete,
                )
                continue
        if b > a:
            cleaned.append(ShotWindow(start_s=a, end_s=b, action_complete=s.action_complete))

    return _drop_overlapping_windows(cleaned) or [
        ShotWindow(start_s=0.0, end_s=min(round(duration_s, 3), max_s), action_complete=True)
    ]


def _drop_overlapping_windows(shots: list[ShotWindow]) -> list[ShotWindow]:
    """一条原片禁止重叠滑窗。后来的窗若与上一窗重叠，只从上一窗结束处接上；完全包在里面的丢掉。"""
    ordered = sorted(shots, key=lambda s: (s.start_s, s.end_s))
    out: list[ShotWindow] = []
    for shot in ordered:
        if shot.end_s - shot.start_s <= 0:
            continue
        if not out:
            out.append(shot)
            continue
        prev = out[-1]
        if shot.start_s >= prev.end_s - 0.02:
            out.append(shot)
            continue
        if shot.end_s <= prev.end_s + 0.02:
            continue
        out.append(
            ShotWindow(
                start_s=round(prev.end_s, 3),
                end_s=round(shot.end_s, 3),
                action_complete=shot.action_complete,
            )
        )
    return out
