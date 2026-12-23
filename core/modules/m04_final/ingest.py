"""M04 Step 4.1：读取口喷文本（riff.txt）或调用 mlx_whisper 转写口喷音频（riff.m4a / riff.wav / riff.mp3）。"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from shared import contract

AUDIO_CANDIDATES = ("riff.m4a", "riff.wav", "riff.mp3")
DEFAULT_WHISPER_MODEL = "mlx-community/whisper-large-v3-turbo"


def discover_riff_input(ep: Path, override: str | None = None) -> tuple[Path, str]:
    """按优先级查找口喷输入：显式指定 > riff.txt > riff.m4a/wav/mp3。"""
    if override:
        p = Path(override).expanduser().resolve()
        if not p.exists():
            raise FileNotFoundError(f"指定的口喷文件不存在：{p}")
        kind = "text" if p.suffix.lower() in (".txt", ".md") else "audio"
        return p, kind

    txt_path = ep / "riff.txt"
    if txt_path.exists() and txt_path.is_file() and txt_path.read_text(encoding="utf-8").strip():
        return txt_path, "text"

    for name in AUDIO_CANDIDATES:
        cand = ep / name
        if cand.exists() and cand.is_file():
            return cand, "audio"

    raise contract.HumanCheckpointPending(
        f"缺少口喷输入（需要 riff.txt 或 {', '.join(AUDIO_CANDIDATES)}）；放入 {ep} 后执行：python3 run.py --ep {ep} --step M04"
    )


def transcribe_audio_mlx(audio_path: Path, model: str = DEFAULT_WHISPER_MODEL) -> str:
    """使用本机 mlx_whisper 转写中文口喷音频。"""
    try:
        import mlx_whisper  # type: ignore[import-not-found]
    except ImportError as exc:
        raise RuntimeError(
            "未安装 mlx_whisper，无法转写音频口喷；请安装 mlx-whisper 或提供 riff.txt"
        ) from exc

    result = mlx_whisper.transcribe(
        str(audio_path),
        path_or_hf_repo=model,
        language="zh",
    )
    text = str((result or {}).get("text") or "").strip()
    if not text:
        raise RuntimeError(f"mlx_whisper 转写结果为空：{audio_path}")
    return text


def load_riff_text(ep: Path, opts: dict[str, Any] | None = None) -> tuple[str, dict[str, Any]]:
    """读取或转写花椒口喷，并在音频转写时缓存逐字稿到 work/m04/riff_transcript.txt。"""
    opts = opts or {}
    path, kind = discover_riff_input(ep, override=opts.get("riff"))
    if kind == "text":
        text = path.read_text(encoding="utf-8").strip()
        if not text:
            raise ValueError(f"口喷文本为空：{path}")
        return text, {"input_path": str(path), "input_kind": "text"}

    model = str(opts.get("whisper_model") or DEFAULT_WHISPER_MODEL)
    text = transcribe_audio_mlx(path, model=model)
    work = contract.work_dir(ep, "m04")
    transcript_path = work / "riff_transcript.txt"
    transcript_path.write_text(text + "\n", encoding="utf-8")
    return text, {
        "input_path": str(path),
        "input_kind": "audio",
        "whisper_model": model,
        "transcript_path": str(transcript_path),
    }
