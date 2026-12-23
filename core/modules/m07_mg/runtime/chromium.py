"""Portable Chromium, font resolution, error-checked Playwright, and safe FFmpeg piping."""
from __future__ import annotations

import os
import shutil
import subprocess
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from shared import contract, media

_CHROMIUM_EXE_LOCK = threading.Lock()
_CHROMIUM_EXE_PROBED = False
_CHROMIUM_EXE_CACHE: str | None = None

_ENCODER_LOCK = threading.Lock()
_VT_AVAILABLE: bool | None = None

_THREAD_BROWSER_LOCAL = threading.local()


def ensure_tool_path() -> dict[str, str]:
    """Ensure common Homebrew/local bin directories exist on PATH."""
    env = dict(os.environ)
    extra = ["/opt/homebrew/bin", "/usr/local/bin"]
    cur = env.get("PATH", "")
    parts = [p for p in extra if p not in cur.split(":")]
    if parts:
        env["PATH"] = ":".join([*parts, cur]) if cur else ":".join(parts)
        os.environ["PATH"] = env["PATH"]
    return env


def find_bin(name: str) -> str:
    """Resolve CLI binary via shared.media.find_bin if available, else shutil.which fallback."""
    shared_finder = getattr(media, "find_bin", None)
    if callable(shared_finder):
        resolved = shared_finder(name)
        if resolved:
            return str(resolved)
    ensure_tool_path()
    found = shutil.which(name)
    if found:
        return found
    for prefix in ("/opt/homebrew/bin", "/usr/local/bin"):
        cand = Path(prefix) / name
        if cand.is_file() and os.access(cand, os.X_OK):
            return str(cand)
    return name


def _is_exec(p: Path | str | None) -> bool:
    if not p:
        return False
    pp = Path(p)
    return pp.is_file() and os.access(pp, os.X_OK)


def find_chromium_executable() -> str | None:
    """Probe Chromium once (cached): Playwright built-in -> Remotion cache -> system Chrome."""
    global _CHROMIUM_EXE_PROBED, _CHROMIUM_EXE_CACHE
    with _CHROMIUM_EXE_LOCK:
        if _CHROMIUM_EXE_PROBED:
            return _CHROMIUM_EXE_CACHE

    found: str | None = None
    # 1. Playwright built-in executable (preferred if installed)
    #    Skip sync_playwright() if current thread already owns an active session.
    if getattr(_THREAD_BROWSER_LOCAL, "session", None) is None:
        try:
            from playwright.sync_api import sync_playwright

            with sync_playwright() as pw:
                pw_exe = pw.chromium.executable_path
                if _is_exec(pw_exe):
                    found = str(pw_exe)
        except Exception:
            pass

    # 2. Remotion cached chrome-headless-shell discovered via contract.paths()
    if found is None:
        try:
            all_paths = contract.paths()
            mg_proj = Path(all_paths.get("mg_project") or (Path(all_paths["project_root"]) / "_skills/fredtalk-3x4"))
            remotion_dir = mg_proj / "node_modules" / ".remotion" / "chrome-headless-shell"
            if remotion_dir.is_dir():
                for cand in sorted(remotion_dir.rglob("chrome-headless-shell*")):
                    if cand.suffix in (".zip", ".tar", ".gz", ".json", ".txt"):
                        continue
                    if _is_exec(cand):
                        found = str(cand)
                        break
        except Exception:
            pass

    # 3. System Chrome / Chromium binaries
    if found is None:
        for bin_name in ("chromium", "chromium-browser", "google-chrome", "chrome"):
            w = shutil.which(bin_name)
            if _is_exec(w):
                found = w
                break

    if found is None:
        for sys_cand in (
            Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
            Path("/Applications/Chromium.app/Contents/MacOS/Chromium"),
            Path("/usr/bin/google-chrome"),
            Path("/usr/bin/chromium"),
            Path("/usr/bin/chromium-browser"),
        ):
            if _is_exec(sys_cand):
                found = str(sys_cand)
                break

    with _CHROMIUM_EXE_LOCK:
        _CHROMIUM_EXE_CACHE = found
        _CHROMIUM_EXE_PROBED = True
    return found


def _probe_videotoolbox_available() -> bool:
    """探测本机 ffmpeg 是否支持 h264_videotoolbox（含 -allow_sw 1）。"""
    ffmpeg_bin = find_bin("ffmpeg")
    try:
        proc = subprocess.run(
            [
                ffmpeg_bin, "-hide_banner", "-loglevel", "error", "-y",
                "-f", "lavfi", "-i", "color=c=#2B4D8A:s=320x240:r=30:d=0.1",
                "-c:v", "h264_videotoolbox", "-b:v", "12M", "-allow_sw", "1",
                "-pix_fmt", "yuv420p", "-f", "null", "-",
            ],
            env=ensure_tool_path(),
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        return proc.returncode == 0
    except Exception:
        return False


def detect_m07_video_encoder(*, bitrate: str = "12M", crf: int = 14) -> list[str]:
    """优先启用 h264_videotoolbox 高码率硬编，不支持时自动回退 libx264 -preset veryfast。"""
    global _VT_AVAILABLE
    with _ENCODER_LOCK:
        avail = _VT_AVAILABLE
    if avail is None:
        avail = _probe_videotoolbox_available()
        with _ENCODER_LOCK:
            _VT_AVAILABLE = avail
    if avail:
        return ["-c:v", "h264_videotoolbox", "-b:v", str(bitrate), "-allow_sw", "1", "-pix_fmt", "yuv420p"]
    return ["-c:v", "libx264", "-preset", "veryfast", "-crf", str(crf), "-pix_fmt", "yuv420p"]


def font_file_uris() -> dict[str, str]:
    """Resolve font file:// URIs strictly via contract.paths() (no parents[N] traversal)."""
    all_paths = contract.paths()
    root = Path(all_paths["project_root"])
    mg_proj = Path(all_paths.get("mg_project") or (root / "_skills/fredtalk-3x4"))
    ft_fonts = mg_proj / "public" / "fonts"
    lib_fonts = Path(all_paths.get("fonts_dir") or (root / "02_资料库/fonts"))

    def _pick(*cands: Path) -> str:
        for p in cands:
            if p.is_file():
                return p.resolve().as_uri()
        return ""

    return {
        "heavy": _pick(ft_fonts / "MiSans-Heavy.otf", lib_fonts / "Alibaba-PuHuiTi-Heavy.ttf"),
        "semibold": _pick(ft_fonts / "MiSans-Semibold.otf", lib_fonts / "Alibaba-PuHuiTi-Bold.ttf"),
        "mono": _pick(ft_fonts / "SourceCodePro-Semibold.otf", lib_fonts / "DIN2014-ExtraBold.otf"),
    }


def chromium_launch_args(template_id: str) -> list[str]:
    base = ["--no-sandbox", "--disable-dev-shm-usage"]
    if str(template_id or "").startswith("ED_3D_"):
        return [
            *base,
            "--use-gl=angle",
            "--use-angle=swiftshader",
            "--enable-unsafe-swiftshader",
            "--enable-webgl",
            "--ignore-gpu-blocklist",
        ]
    return base


class CheckedPageHandle:
    """Wrapper holding Playwright page and captured fatal page/console/WebGL errors."""

    def __init__(self, browser: Any, page: Any) -> None:
        self.browser = browser
        self.page = page
        self.errors: list[str] = []

    def assert_ok(self, stage: str = "") -> None:
        try:
            lost = self.page.evaluate("() => window.__webgl_lost_err || ''")
        except Exception:
            lost = ""
        if lost:
            self.errors.append(f"webglcontextlost: {lost}")
        if self.errors:
            suffix = f" [{stage}]" if stage else ""
            joined = " | ".join(self.errors[:5])
            raise RuntimeError(f"Playwright 渲染页面异常{suffix}: {joined}")


class _ThreadChromiumSession:
    """单工作线程内常驻 Playwright + Chromium 复会话（按 2d/3d profile 复用 browser，仅新建/关闭 page）。"""

    def __init__(self, exec_path: str | None = None) -> None:
        self.exec_path = exec_path
        self._pw: Any = None
        self._browsers: dict[str, Any] = {}

    def get_browser(self, template_id: str, exec_path: str | None = None) -> Any:
        profile = "3d" if str(template_id or "").startswith("ED_3D_") else "2d"
        br = self._browsers.get(profile)
        if br is not None:
            try:
                if br.is_connected():
                    return br
            except Exception:
                pass
            try:
                br.close()
            except Exception:
                pass
            self._browsers.pop(profile, None)

        if self._pw is None:
            from playwright.sync_api import sync_playwright

            self._pw = sync_playwright().start()

        resolved_exec = exec_path if exec_path is not None else self.exec_path
        if resolved_exec is None:
            resolved_exec = find_chromium_executable()
        launch_kw: dict[str, Any] = {"args": chromium_launch_args(template_id)}
        if resolved_exec:
            launch_kw["executable_path"] = resolved_exec
        br = self._pw.chromium.launch(**launch_kw)
        self._browsers[profile] = br
        return br

    def close(self) -> None:
        for br in list(self._browsers.values()):
            try:
                br.close()
            except Exception:
                pass
        self._browsers.clear()
        if self._pw is not None:
            try:
                self._pw.stop()
            except Exception:
                pass
            self._pw = None


@contextmanager
def thread_chromium_session(*, exec_path: str | None = None) -> Iterator[_ThreadChromiumSession]:
    """在当前工作线程内启用常驻 Chromium 浏览器实例复用，退出时在同一线程可靠回收。"""
    existing = getattr(_THREAD_BROWSER_LOCAL, "session", None)
    if existing is not None:
        yield existing
        return
    sess = _ThreadChromiumSession(exec_path=exec_path)
    _THREAD_BROWSER_LOCAL.session = sess
    try:
        yield sess
    finally:
        _THREAD_BROWSER_LOCAL.session = None
        sess.close()


@contextmanager
def _managed_page(
    browser: Any,
    html_path: Path,
    vp: dict[str, int],
) -> Iterator[CheckedPageHandle]:
    page = browser.new_page(viewport=vp)
    handle = CheckedPageHandle(browser, page)

    def _on_pageerror(err: Any) -> None:
        handle.errors.append(f"pageerror: {err}")

    def _on_console(msg: Any) -> None:
        if msg.type != "error":
            return
        txt = str(msg.text or "")
        low = txt.lower()
        if "favicon" in low and ("404" in low or "not found" in low or "err_file_not_found" in low):
            return
        handle.errors.append(f"console.error: {txt}")

    page.on("pageerror", _on_pageerror)
    page.on("console", _on_console)
    page.add_init_script(
        """
        window.__webgl_lost_err = '';
        document.addEventListener('webglcontextlost', (e) => {
          window.__webgl_lost_err = (e && e.statusMessage) ? e.statusMessage : 'context lost';
        }, true);
        """
    )
    try:
        page.goto(html_path.resolve().as_uri(), wait_until="load")
        page.evaluate("() => document.fonts ? document.fonts.ready : Promise.resolve()")
        handle.assert_ok("load")
        yield handle
        handle.assert_ok("finalize")
    finally:
        try:
            page.evaluate("() => { if (typeof window.__dispose === 'function') window.__dispose(); }")
        except Exception:
            pass
        try:
            page.close()
        except Exception:
            pass


@contextmanager
def open_checked_page(
    html_path: Path,
    *,
    template_id: str,
    viewport: dict[str, int] | None = None,
    exec_path: str | None = None,
) -> Iterator[CheckedPageHandle]:
    """Open error-checked Playwright page; reuses thread-local persistent Chromium when active."""
    vp = viewport or {"width": 1080, "height": 1440}
    sess: _ThreadChromiumSession | None = getattr(_THREAD_BROWSER_LOCAL, "session", None)
    if sess is not None:
        browser = sess.get_browser(template_id, exec_path=exec_path)
        with _managed_page(browser, html_path, vp) as handle:
            yield handle
        return

    from playwright.sync_api import sync_playwright

    resolved_exec = exec_path if exec_path is not None else find_chromium_executable()
    launch_kw: dict[str, Any] = {"args": chromium_launch_args(template_id)}
    if resolved_exec:
        launch_kw["executable_path"] = resolved_exec

    with sync_playwright() as pw:
        browser = pw.chromium.launch(**launch_kw)
        try:
            with _managed_page(browser, html_path, vp) as handle:
                yield handle
        finally:
            try:
                browser.close()
            except Exception:
                pass


def _tail_stderr(proc: subprocess.Popen[bytes]) -> str:
    if proc.stderr is None:
        return ""
    try:
        raw = proc.stderr.read()
        if not raw:
            return ""
        return raw.decode("utf-8", errors="replace")[-800:].strip()
    except Exception:
        return ""


@contextmanager
def safe_ffmpeg_pipe(
    cmd: list[str],
    *,
    timeout_s: int = 180,
    label: str = "ffmpeg pipe",
) -> Iterator[subprocess.Popen[bytes]]:
    """Spawn ffmpeg with stdin/stderr PIPE; guarantees kill()+wait() on error/timeout."""
    env = ensure_tool_path()
    full_cmd = [find_bin(cmd[0]), *cmd[1:]] if cmd else cmd
    proc = subprocess.Popen(
        full_cmd,
        stdin=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=env,
    )
    failed = False
    try:
        yield proc
    except BaseException:
        failed = True
        try:
            if proc.stdin and not proc.stdin.closed:
                proc.stdin.close()
        except Exception:
            pass
        if proc.poll() is None:
            try:
                proc.kill()
            except Exception:
                pass
        try:
            proc.wait(timeout=10)
        except Exception:
            pass
        err_tail = _tail_stderr(proc)
        if err_tail:
            raise RuntimeError(f"{label} 异常中止: {err_tail}")
        raise
    finally:
        if not failed:
            try:
                if proc.stdin and not proc.stdin.closed:
                    proc.stdin.close()
            except Exception:
                pass
            try:
                rc = proc.wait(timeout=timeout_s)
            except subprocess.TimeoutExpired as exc:
                try:
                    proc.kill()
                    proc.wait(timeout=10)
                except Exception:
                    pass
                err_tail = _tail_stderr(proc)
                raise RuntimeError(f"{label} 超时 ({timeout_s}s): {err_tail}") from exc
            err_tail = _tail_stderr(proc)
            if rc != 0:
                raise RuntimeError(f"{label} 失败 (rc={rc}): {err_tail}")


def slice_mp4_frames(src_mp4: Path, out_mp4: Path, start_frame: int, n_frames: int, fps: int = 30) -> None:
    """Slice exact frame span [start_frame, start_frame + n_frames) from src_mp4 cleanly."""
    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    ffmpeg_bin = find_bin("ffmpeg")
    enc_args = detect_m07_video_encoder(bitrate="12M", crf=15)
    cmd = [
        ffmpeg_bin, "-y", "-hide_banner", "-loglevel", "error",
        "-i", str(src_mp4),
        "-vf", f"select='between(n,{start_frame},{start_frame + n_frames - 1})',setpts=PTS-STARTPTS,fps={fps}",
        "-frames:v", str(n_frames),
        "-an", *enc_args,
        "-fps_mode", "cfr", "-r", str(fps),
        "-movflags", "+faststart", str(out_mp4),
    ]
    proc = subprocess.run(cmd, env=ensure_tool_path(), capture_output=True, text=True, timeout=180, check=False)
    if proc.returncode != 0 or not out_mp4.exists():
        raise RuntimeError(f"切片失败 {src_mp4} -> {out_mp4}: {proc.stderr[-500:]}")
