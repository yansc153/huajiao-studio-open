"""M05 人脸轨迹检测 — Apple Vision 优先，不可用时退到 OpenCV Haar。

旧代码出处说明：
  - _detect_face_with_apple_vision: 搬自 _skills/huajiao-studio/scripts/step5_record_ingest.py::_detect_face_with_apple_vision
"""
from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from shared import media


def _detect_face_with_apple_vision(image_path: Path, frame_w: int, frame_h: int) -> tuple[dict[str, float] | None, bool]:
    """Use macOS Vision VNDetectFaceLandmarksRequest when pyobjc Vision/Quartz is available.

    Returns (detection_dict_or_none, vision_runtime_ok). If vision_runtime_ok is False,
    Vision is unavailable in the current environment (e.g. headless/sandboxed Metal block).

    出处: _skills/huajiao-studio/scripts/step5_record_ingest.py::_detect_face_with_apple_vision
    """
    try:
        import Quartz  # type: ignore
        import Vision  # type: ignore
        from Foundation import NSURL  # type: ignore
    except Exception:
        return None, False

    try:
        url = NSURL.fileURLWithPath_(str(image_path))
        src = Quartz.CGImageSourceCreateWithURL(url, None)
        if src is None:
            return None, False
        cg_img = Quartz.CGImageSourceCreateImageAtIndex(src, 0, None)
        if cg_img is None:
            return None, False
        request = Vision.VNDetectFaceLandmarksRequest.alloc().init()
        handler = Vision.VNImageRequestHandler.alloc().initWithCGImage_options_(cg_img, None)
        ok, _err = handler.performRequests_error_([request], None)
        if not ok:
            return None, False
        results = request.results() or []
        if not results:
            return None, True
        best = max(results, key=lambda obs: obs.boundingBox().size.width * obs.boundingBox().size.height)
        bbox = best.boundingBox()
        bx = float(bbox.origin.x) * frame_w
        bw = float(bbox.size.width) * frame_w
        bh = float(bbox.size.height) * frame_h
        by_top = (1.0 - float(bbox.origin.y) - float(bbox.size.height)) * frame_h
        cx = bx + bw * 0.5
        cy = by_top + bh * 0.48
        conf = float(getattr(best, "confidence", lambda: 0.95)())
        return {
            "cx": max(0.0, min(float(frame_w), cx)),
            "cy": max(0.0, min(float(frame_h), cy)),
            "face_w": max(1.0, min(float(frame_w), bw)),
            "face_h": max(1.0, min(float(frame_h), bh)),
            "conf": max(0.0, min(1.0, conf if conf > 0 else 0.95)),
        }, True
    except Exception:
        return None, False


def _load_cv2_cascade() -> cv2.CascadeClassifier:
    cascade_path = Path(cv2.data.haarcascades) / "haarcascade_frontalface_default.xml"
    cascade = cv2.CascadeClassifier(str(cascade_path))
    if cascade.empty():
        raise RuntimeError(f"无法加载 OpenCV Haar 人脸分类器: {cascade_path}")
    return cascade


def _detect_face_with_cv2(
    frame_bgr: np.ndarray,
    cascade: cv2.CascadeClassifier,
    frame_w: int,
    frame_h: int,
) -> dict[str, float] | None:
    gray = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2GRAY)
    min_side = max(40, int(min(frame_w, frame_h) * 0.08))
    faces = cascade.detectMultiScale(
        gray,
        scaleFactor=1.1,
        minNeighbors=4,
        minSize=(min_side, min_side),
    )
    if len(faces) == 0:
        return None
    x, y, w, h = max(faces, key=lambda b: int(b[2]) * int(b[3]))
    cx = max(0.0, min(float(frame_w), float(x) + float(w) * 0.5))
    cy = max(0.0, min(float(frame_h), float(y) + float(h) * 0.5))
    return {
        "cx": cx,
        "cy": cy,
        "face_w": max(1.0, min(float(frame_w), float(w))),
        "face_h": max(1.0, min(float(frame_h), float(h))),
        "conf": 0.8,
    }


def track_faces_on_video(
    video_path: Path,
    sample_hz: float = 2.0,
    use_vision: bool = True,
) -> dict[str, Any]:
    """Sample cut.mp4 at >= 2 Hz, using Apple Vision first and falling back to OpenCV Haar."""
    info = media.probe(video_path)
    src_w = int(info["width"])
    src_h = int(info["height"])
    duration = float(info["duration"])
    step_s = 1.0 / max(2.0, float(sample_hz))

    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        raise RuntimeError(f"OpenCV 无法打开视频进行人脸轨迹采样: {video_path}")

    fps = float(cap.get(cv2.CAP_PROP_FPS) or 30.0)
    cascade = _load_cv2_cascade()

    vision_enabled = bool(use_vision)
    vision_hits = 0
    cv2_hits = 0
    raw_samples: list[dict[str, Any] | None] = []
    timestamps: list[float] = []

    t = 0.0
    while t < duration - 1e-4:
        timestamps.append(round(t, 3))
        t += step_s

    try:
        with tempfile.TemporaryDirectory(prefix="m05_face_") as tmp_dir:
            tmp_img = Path(tmp_dir) / "frame.jpg"
            for ts in timestamps:
                frame_idx = max(0, int(round(ts * fps)))
                cap.set(cv2.CAP_PROP_POS_FRAMES, frame_idx)
                ok, frame = cap.read()
                if not ok or frame is None:
                    raw_samples.append(None)
                    continue

                det: dict[str, float] | None = None
                if vision_enabled:
                    cv2.imwrite(str(tmp_img), frame, [int(cv2.IMWRITE_JPEG_QUALITY), 85])
                    det, v_ok = _detect_face_with_apple_vision(tmp_img, src_w, src_h)
                    if not v_ok:
                        vision_enabled = False
                    elif det is not None:
                        vision_hits += 1

                if det is None:
                    det = _detect_face_with_cv2(frame, cascade, src_w, src_h)
                    if det is not None:
                        cv2_hits += 1

                raw_samples.append(det)
    finally:
        cap.release()

    # Fill missed frames by nearest detected neighbor (or upper-center fallback if zero detections)
    valid_indices = [i for i, d in enumerate(raw_samples) if d is not None]
    default_det = {
        "cx": round(src_w * 0.5, 1),
        "cy": round(src_h * 0.42, 1),
        "face_w": round(min(src_w, src_h) * 0.28, 1),
        "face_h": round(min(src_w, src_h) * 0.28, 1),
        "conf": 0.2,
    }

    samples: list[dict[str, Any]] = []
    for i, ts in enumerate(timestamps):
        det = raw_samples[i]
        if det is None:
            if valid_indices:
                nearest = min(valid_indices, key=lambda idx: abs(idx - i))
                ref = raw_samples[nearest]
                assert ref is not None
                det = {
                    "cx": ref["cx"],
                    "cy": ref["cy"],
                    "face_w": ref["face_w"],
                    "face_h": ref["face_h"],
                    "conf": round(min(0.5, ref["conf"] * 0.6), 3),
                }
            else:
                det = dict(default_det)
        samples.append(
            {
                "t": ts,
                "cx": round(max(0.0, min(float(src_w), float(det["cx"]))), 1),
                "cy": round(max(0.0, min(float(src_h), float(det["cy"]))), 1),
                "face_w": round(max(1.0, min(float(src_w), float(det["face_w"]))), 1),
                "face_h": round(max(1.0, min(float(src_h), float(det["face_h"]))), 1),
                "conf": round(max(0.0, min(1.0, float(det["conf"]))), 3),
            }
        )

    detector = "apple_vision" if vision_hits > 0 else ("cv2_haar" if cv2_hits > 0 else "upper_center_fallback")
    return {
        "schema": "face_track.v8",
        "src_w": src_w,
        "src_h": src_h,
        "detector": detector,
        "samples": samples,
    }
