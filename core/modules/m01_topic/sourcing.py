"""M01 选题 — Step 1.1 (拉取候选) 与 Step 1.2 (去重 / 红线过滤 / media_richness_gate)。

旧代码出处声明（已复制到本模块并按 v8 契约重构，禁止 import 旧目录）：
- _skills/huajiao-studio/scripts/step1_sourcing.py:
  - parse_iso_dt, decode_http_body, http_fetch_text
  - _extract_highest_bitrate_mp4, load_x_bookmarks
  - parse_aihot_payload, parse_aihot_markdown, fetch_aihot_sources
  - pick_preferred_douyin_video_url, compute_dark_horse_score,
    filter_douyin_dark_horses, fetch_douyin_dark_horses
  - parse_youtube_atom_xml, fetch_youtube_rss_sources
  - filter_github_visual_repos
  - normalize_entity_slug, collect_recent_shot_entities
"""
from __future__ import annotations

import gzip
import http.client
import json
import os
import re
import sqlite3
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any

import yaml

from shared import contract, redlines

MAX_DAILY_TIKHUB_CALLS = 25
DEFAULT_DOUYIN_KEYWORDS = ("AI工具", "AI工作流", "开源AI", "Claude Code")

GITHUB_VISUAL_RE = re.compile(
    r"(\.(?:mp4|gif|webm|mov)\b|<video\b|user-attachments/assets/|live\s+demo|demo\s*[:：]\s*https?://|huggingface\.co/spaces/)",
    re.IGNORECASE,
)
URL_RE = re.compile(r"https?://[^\s<>'\"）)\]]+")
GITHUB_REPO_RE = re.compile(r"github\.com/([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)", re.IGNORECASE)

ENTITY_STOPWORDS = {
    "the", "new", "how", "why", "with", "for", "http", "https",
    "meet", "introducing", "behind", "steve", "watch", "save",
    "topic", "this", "that", "from", "what", "when", "here",
    "just", "more", "your", "into", "using", "about", "first",
    "best", "top", "our", "you", "and", "are", "can", "all",
    "woc", "asr", "lora",
}

VIDEO_TOKENS = ("video", "mp4", "mov", "webm", "m3u8", "mkv", "视频", "demo", "演示")
IMAGE_TOKENS = ("image", "photo", "img", "png", "jpg", "jpeg", "webp", "gif", "图", "截图")
DEMO_HOST_TOKENS = ("github.com", "huggingface.co/spaces", "vercel.app", "netlify.app", "streamlit.app")


# ---------------------------------------------------------------------------
# Rules & Configuration Loader
# ---------------------------------------------------------------------------

def load_persona_rules() -> dict[str, Any]:
    """Read persona_and_redlines.yaml via shared.contract.paths()."""
    yaml_path = Path(contract.paths()["redlines_yaml"])
    return yaml.safe_load(yaml_path.read_text(encoding="utf-8"))


def get_media_gate_config() -> dict[str, Any]:
    rules = load_persona_rules()
    gate = rules.get("media_richness_gate") or {}
    return {
        "min_native_videos": int(gate.get("min_native_videos", 1)),
        "min_hd_images": int(gate.get("min_hd_images", 2)),
        "allow_live_demo_or_repo": bool(gate.get("allow_live_demo_or_repo", True)),
    }


def get_sensitive_topic_words() -> set[str]:
    """Return lowercase set of substantive sensitive topic words for Step 1.2 filtering."""
    rules = load_persona_rules()
    hr = rules.get("hard_redlines") or {}
    words = [w for w in hr.get("banned_sensitive_topics", []) if isinstance(w, str)]
    words += [
        "比特币", "币圈", "Web3", "Crypto", "代币", "荐股", "收益率",
        "虚拟货币", "合约交易", "炒股", "卖课", "稳赚不赔", "躺赚",
    ]
    return {w.lower() for w in words}


# ---------------------------------------------------------------------------
# Helpers (ported from step1_sourcing.py)
# ---------------------------------------------------------------------------

def parse_iso_dt(value: Any, fallback: datetime | None = None) -> datetime:
    """Ported from step1_sourcing.py:parse_iso_dt."""
    now = fallback or datetime.now(timezone.utc)
    if value is None:
        return now
    if isinstance(value, (int, float)):
        ts = float(value)
        if ts > 1e12:
            ts /= 1000.0
        try:
            return datetime.fromtimestamp(ts, tz=timezone.utc)
        except (OSError, OverflowError, ValueError):
            return now
    s = str(value).strip()
    if not s:
        return now
    if s.isdigit():
        return parse_iso_dt(int(s), fallback=now)
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        pass
    try:
        dt = parsedate_to_datetime(s)
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return now


def decode_http_body(raw_bytes: bytes, content_encoding: str = "") -> str:
    """Ported from step1_sourcing.py:decode_http_body."""
    if not raw_bytes:
        return ""
    is_gzip = "gzip" in (content_encoding or "").lower() or raw_bytes[:2] == b"\x1f\x8b"
    if is_gzip:
        raw_bytes = gzip.decompress(raw_bytes)
    return raw_bytes.decode("utf-8", errors="replace")


def http_fetch_text(
    url: str,
    *,
    method: str = "GET",
    headers: dict[str, str] | None = None,
    json_body: dict[str, Any] | None = None,
    timeout: float = 8.0,
    retries: int = 2,
) -> tuple[bool, str, str]:
    """Ported from step1_sourcing.py:http_fetch_text."""
    req_headers = {
        "User-Agent": "huajiao-edit/8.0",
        "Accept-Encoding": "gzip",
        "Connection": "close",
    }
    if headers:
        req_headers.update(headers)
    data = None
    if json_body is not None:
        data = json.dumps(json_body).encode("utf-8")
        req_headers.setdefault("Content-Type", "application/json")

    last_err = ""
    for attempt in range(max(1, retries + 1)):
        req = urllib.request.Request(url, data=data, headers=req_headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                chunks: list[bytes] = []
                try:
                    while True:
                        buf = resp.read(65536)
                        if not buf:
                            break
                        chunks.append(buf)
                except http.client.IncompleteRead as exc:
                    if exc.partial:
                        chunks.append(exc.partial)
                        decoded = decode_http_body(b"".join(chunks), resp.headers.get("Content-Encoding", ""))
                        if decoded.lstrip().startswith(("{", "[")):
                            try:
                                json.loads(decoded)
                                return True, decoded, ""
                            except json.JSONDecodeError:
                                pass
                    last_err = f"IncompleteRead: {exc}"
                    if attempt < retries:
                        req_headers["Accept-Encoding"] = "identity"
                        continue
                    return False, "", last_err
                return True, decode_http_body(b"".join(chunks), resp.headers.get("Content-Encoding", "")), ""
        except (OSError, ValueError, urllib.error.URLError) as exc:
            last_err = f"{type(exc).__name__}: {exc}"
            if attempt < retries:
                continue
            return False, "", last_err
    return False, "", last_err


def infer_platform(url: str) -> str:
    """Infer normalized platform tag from URL host."""
    host = urllib.parse.urlparse(url).netloc.lower()
    if "x.com" in host or "twitter.com" in host:
        return "x"
    if "github.com" in host:
        return "github"
    if "youtube.com" in host or "youtu.be" in host:
        return "youtube"
    if "douyin.com" in host:
        return "douyin"
    if "aihot.news" in host:
        return "aihot"
    return "web"


def canonicalize_url(url: str) -> str:
    """Normalize URL for exact deduplication while keeping original URL intact for output."""
    parsed = urllib.parse.urlsplit(url.strip())
    scheme = (parsed.scheme or "https").lower()
    netloc = parsed.netloc.lower()
    path = parsed.path.rstrip("/")
    return f"{scheme}://{netloc}{path}"


# ---------------------------------------------------------------------------
# TikHub Daily Quota Circuit Breaker (<= 25 calls/day, stored in work/m01/)
# ---------------------------------------------------------------------------

def _connect_quota_db(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS tikhub_daily_quota (
            day TEXT PRIMARY KEY,
            calls INTEGER NOT NULL DEFAULT 0,
            updated_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS keyword_cursor_state (
            keyword TEXT PRIMARY KEY,
            search_id TEXT NOT NULL DEFAULT '',
            backtrace TEXT NOT NULL DEFAULT '',
            cursor INTEGER NOT NULL DEFAULT 0,
            updated_at TEXT NOT NULL
        )
        """
    )
    return conn


def consume_tikhub_call(db_path: Path, count: int = 1, day: str | None = None) -> tuple[bool, int]:
    """Atomically check & consume TikHub daily quota (hard cap = 25/day)."""
    day_key = day or datetime.now(timezone.utc).strftime("%Y-%m-%d")
    now_iso = datetime.now(timezone.utc).isoformat()
    with _connect_quota_db(db_path) as conn:
        row = conn.execute("SELECT calls FROM tikhub_daily_quota WHERE day=?", (day_key,)).fetchone()
        used = int(row[0]) if row else 0
        if used + count > MAX_DAILY_TIKHUB_CALLS:
            return False, max(0, MAX_DAILY_TIKHUB_CALLS - used)
        new_used = used + count
        conn.execute(
            """
            INSERT INTO tikhub_daily_quota (day, calls, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(day) DO UPDATE SET calls=excluded.calls, updated_at=excluded.updated_at
            """,
            (day_key, new_used, now_iso),
        )
        conn.commit()
        return True, MAX_DAILY_TIKHUB_CALLS - new_used


def load_keyword_cursor(keyword: str, db_path: Path) -> dict[str, Any]:
    """Ported from step1_sourcing.py:load_keyword_cursor."""
    with _connect_quota_db(db_path) as conn:
        row = conn.execute(
            "SELECT search_id, backtrace, cursor, updated_at FROM keyword_cursor_state WHERE keyword=?",
            (keyword,),
        ).fetchone()
    if not row:
        return {"keyword": keyword, "search_id": "", "backtrace": "", "cursor": 0, "updated_at": ""}
    return {
        "keyword": keyword,
        "search_id": row[0] or "",
        "backtrace": row[1] or "",
        "cursor": int(row[2] or 0),
        "updated_at": row[3] or "",
    }


def save_keyword_cursor(keyword: str, search_id: str, backtrace: str, cursor: int, db_path: Path) -> None:
    """Ported from step1_sourcing.py:save_keyword_cursor."""
    now_iso = datetime.now(timezone.utc).isoformat()
    with _connect_quota_db(db_path) as conn:
        conn.execute(
            """
            INSERT INTO keyword_cursor_state (keyword, search_id, backtrace, cursor, updated_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(keyword) DO UPDATE SET
                search_id=excluded.search_id,
                backtrace=excluded.backtrace,
                cursor=excluded.cursor,
                updated_at=excluded.updated_at
            """,
            (keyword, search_id, backtrace, int(cursor), now_iso),
        )
        conn.commit()


# ---------------------------------------------------------------------------
# Step 1.1A: Offline JSON List Input (opts.source_file)
# ---------------------------------------------------------------------------

def load_from_source_file(source_file: str | Path) -> list[dict[str, Any]]:
    """Load candidates from opts.source_file (JSON list of {url, text, media, likes})."""
    p = Path(source_file)
    if not p.exists():
        raise FileNotFoundError(f"source_file 不存在: {p}")
    raw = json.loads(p.read_text(encoding="utf-8"))
    if not isinstance(raw, list):
        raise ValueError(f"source_file 必须是 JSON 数组: {p}")

    items: list[dict[str, Any]] = []
    for idx, entry in enumerate(raw):
        if not isinstance(entry, dict):
            continue
        url = str(entry.get("url") or "").strip()
        text = str(entry.get("text") or entry.get("summary") or "").strip()
        if not url:
            continue
        media_raw = entry.get("media") or []
        if isinstance(media_raw, str):
            media_list = [media_raw] if media_raw.strip() else []
        else:
            media_list = [str(m).strip() for m in media_raw if str(m).strip()]

        video_urls = [str(u).strip() for u in (entry.get("video_urls") or []) if str(u).strip()]
        image_urls = [str(u).strip() for u in (entry.get("image_urls") or []) if str(u).strip()]
        likes = int(entry.get("likes") or 0)
        title = str(entry.get("title") or "").strip()
        if not title:
            first_line = next((ln.strip() for ln in text.splitlines() if ln.strip()), "")
            title = first_line[:90] if first_line else f"Candidate {idx + 1}"

        items.append(
            {
                "source": str(entry.get("source") or "source_file"),
                "source_id": str(entry.get("id") or f"src_{idx + 1}"),
                "url": url,
                "urls": list(dict.fromkeys([url] + URL_RE.findall(text))),
                "platform": str(entry.get("platform") or infer_platform(url)),
                "title": title,
                "text": text,
                "media": media_list,
                "video_urls": video_urls,
                "image_urls": image_urls,
                "likes": likes,
                "is_x_bookmark": infer_platform(url) == "x",
                "published_at": parse_iso_dt(entry.get("published_at")).isoformat(),
                "entity_hint": str(entry.get("entity") or ""),
                "note": str(entry.get("note") or ""),
            }
        )
    return items


# ---------------------------------------------------------------------------
# Step 1.1B: Online Sourcing (X Bookmarks + configurable AIHOT / YouTube / TikHub)
# ---------------------------------------------------------------------------

def _extract_highest_bitrate_mp4(item: dict[str, Any]) -> list[str]:
    """Ported from step1_sourcing.py:_extract_highest_bitrate_mp4."""
    videos: list[str] = []
    for v in item.get("videos") or []:
        if isinstance(v, str) and v.strip():
            videos.append(v.strip())
        elif isinstance(v, dict) and v.get("url"):
            videos.append(str(v["url"]).strip())
    ext = item.get("extended_entities") or {}
    for media in ext.get("media") or []:
        vinfo = media.get("video_info") or {}
        variants = [
            v for v in (vinfo.get("variants") or [])
            if isinstance(v, dict)
            and (v.get("content_type") == "video/mp4" or str(v.get("url", "")).endswith(".mp4"))
        ]
        if variants:
            best = max(variants, key=lambda x: int(x.get("bitrate") or 0))
            if best.get("url"):
                videos.append(str(best["url"]).strip())
    return list(dict.fromkeys(videos))


def load_x_bookmarks(
    *,
    bookmarks_file: Path | None = None,
    inbox_dir: Path | None = None,
    warnings: list[str] | None = None,
) -> list[dict[str, Any]]:
    """Ported from step1_sourcing.py:load_x_bookmarks."""
    warn_list = warnings if warnings is not None else []
    files: list[Path] = []
    if bookmarks_file is not None:
        if bookmarks_file.exists():
            files = [bookmarks_file]
        else:
            warn_list.append(f"WARN: bookmarks_file 不存在，已跳过: {bookmarks_file}")
            return []
    else:
        project_root = Path(contract.paths()["project_root"])
        target_dir = inbox_dir or (project_root / "02_资料库" / "inbox")
        if not target_dir.exists():
            warn_list.append(f"WARN: X 收藏目录不存在，已跳过: {target_dir}")
            return []
        files = sorted(target_dir.glob("*.json"))

    records: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for fp in files:
        try:
            payload = json.loads(fp.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError, ValueError) as exc:
            warn_list.append(f"WARN: 读取 {fp.name} 失败: {exc}")
            continue
        items = (
            payload
            if isinstance(payload, list)
            else (payload.get("bookmarks") or payload.get("items") or payload.get("data") or [])
        )
        for item in items:
            if not isinstance(item, dict):
                continue
            tid = str(item.get("id") or item.get("tweet_id") or "").strip()
            if tid and tid in seen_ids:
                continue
            if tid:
                seen_ids.add(tid)
            text = str(item.get("text") or item.get("full_text") or "").strip()
            primary_url = str(item.get("url") or "").strip()
            urls = [u for u in ([primary_url] + URL_RE.findall(text) + [str(u) for u in (item.get("urls") or []) if u]) if u]
            urls = list(dict.fromkeys(urls))
            if not urls:
                continue
            photos = [str(p) for p in (item.get("photos") or item.get("images") or []) if p]
            videos = _extract_highest_bitrate_mp4(item)
            media_tags = (["video"] * len(videos)) + (["image"] * len(photos))
            title = str(item.get("title") or "").strip()
            if not title:
                first_line = next((ln.strip() for ln in text.splitlines() if ln.strip()), "")
                title = first_line[:90] if first_line else f"X Bookmark {tid}"
            records.append(
                {
                    "source": "x_bookmarks",
                    "source_id": tid or title[:32],
                    "url": urls[0],
                    "urls": urls,
                    "platform": infer_platform(urls[0]),
                    "title": title,
                    "text": text,
                    "media": media_tags,
                    "video_urls": videos,
                    "image_urls": photos,
                    "likes": int(item.get("likes") or item.get("favorite_count") or 0),
                    "is_x_bookmark": True,
                    "published_at": parse_iso_dt(item.get("created_at")).isoformat(),
                    "entity_hint": str(item.get("entity") or ""),
                    "note": "X 收藏",
                }
            )
    return records


def parse_aihot_payload(payload: Any, feed_name: str = "hot") -> list[dict[str, Any]]:
    """Ported from step1_sourcing.py:parse_aihot_payload."""
    if isinstance(payload, list):
        items = payload
    elif isinstance(payload, dict):
        items = payload.get("items") or payload.get("data") or payload.get("articles") or payload.get("list") or []
    else:
        items = []
    out: list[dict[str, Any]] = []
    for it in items:
        if not isinstance(it, dict):
            continue
        title = str(it.get("title") or it.get("name") or "").strip()
        url = str(it.get("url") or it.get("link") or it.get("source_url") or "").strip()
        if not title or not url:
            continue
        summary = str(it.get("summary") or it.get("description") or it.get("content") or "").strip()
        video_urls = [str(u) for u in (it.get("video_urls") or []) if u]
        if it.get("video_url"):
            video_urls.append(str(it["video_url"]))
        image_urls = [str(u) for u in (it.get("image_urls") or []) if u]
        if it.get("image"):
            image_urls.append(str(it["image"]))
        out.append(
            {
                "source": f"aihot_{feed_name}",
                "source_id": str(it.get("id") or url),
                "url": url,
                "urls": list(dict.fromkeys([url] + URL_RE.findall(summary))),
                "platform": infer_platform(url),
                "title": title,
                "text": f"{title}\n{summary}".strip(),
                "media": (["video"] * len(video_urls)) + (["image"] * len(image_urls)),
                "video_urls": list(dict.fromkeys(video_urls)),
                "image_urls": list(dict.fromkeys(image_urls)),
                "likes": int(float(it.get("score") or it.get("heat") or 0)),
                "is_x_bookmark": False,
                "published_at": parse_iso_dt(it.get("published_at") or it.get("created_at")).isoformat(),
                "entity_hint": str(it.get("entity") or ""),
                "note": f"AIHOT {feed_name}",
            }
        )
    return out


def parse_aihot_markdown(
    md_text: str,
    feed_name: str = "hot",
    *,
    fetch_stories: bool = False,
    timeout: float = 6.0,
) -> list[dict[str, Any]]:
    """Ported from step1_sourcing.py:parse_aihot_markdown."""
    out: list[dict[str, Any]] = []
    hot_pat = re.compile(r"第\s*(\d+)\s*名[：:]\s*\[([^\]]+)\]\((https?://[^)]+)\)")
    bullet_pat = re.compile(r"^[-*]\s*\[([^\]]+)\]\((https?://[^)]+)\)")
    lines = md_text.splitlines()
    now_iso = datetime.now(timezone.utc).isoformat()
    i = 0
    while i < len(lines):
        line = lines[i].strip()
        m_hot = hot_pat.search(line)
        m_bul = bullet_pat.search(line) if not m_hot else None
        if not m_hot and not m_bul:
            i += 1
            continue
        if m_hot:
            rank = int(m_hot.group(1))
            title = m_hot.group(2).strip()
            item_url = m_hot.group(3).strip()
        else:
            rank = len(out) + 1
            title = m_bul.group(1).strip()
            item_url = m_bul.group(2).strip()
        summary = ""
        story_api_url = ""
        extra_urls = [item_url]
        j = i + 1
        while j < len(lines) and j <= i + 4:
            sub = lines[j].strip()
            if not sub or hot_pat.search(sub) or bullet_pat.search(sub):
                break
            if sub.startswith("信源"):
                summary = sub
            elif "来龙去脉" in sub:
                u_m = URL_RE.search(sub)
                if u_m:
                    story_api_url = u_m.group(0).rstrip(".,;）)]")
            j += 1
        if fetch_stories and feed_name == "hot" and story_api_url and rank <= 6:
            ok_s, story_md, _ = http_fetch_text(story_api_url, timeout=timeout)
            if ok_s and story_md:
                ov = re.search(r"事件综述[：:](.+?)(?:\n\n|\n###|\n##|$)", story_md, re.DOTALL)
                summary = re.sub(r"\s+", " ", ov.group(1)).strip() if ov else re.sub(r"\s+", " ", story_md)[:450]
                for u in URL_RE.findall(story_md):
                    cu = u.rstrip(".,;）)]")
                    if cu not in extra_urls:
                        extra_urls.append(cu)
        out.append(
            {
                "source": f"aihot_{feed_name}",
                "source_id": item_url.rsplit("/", 1)[-1] or title[:40],
                "url": item_url,
                "urls": list(dict.fromkeys(extra_urls)),
                "platform": infer_platform(item_url),
                "title": title,
                "text": f"{title}\n{summary}".strip(),
                "media": [],
                "video_urls": [],
                "image_urls": [],
                "likes": int(max(1.0, 11.0 - rank) * 100),
                "is_x_bookmark": False,
                "published_at": now_iso,
                "entity_hint": "",
                "note": f"AIHOT {feed_name} #{rank}",
            }
        )
        i = max(i + 1, j)
    return out


def fetch_aihot_sources(
    *,
    endpoints: list[tuple[str, str]] | None = None,
    timeout: float = 8.0,
    warnings: list[str] | None = None,
) -> list[dict[str, Any]]:
    """Ported from step1_sourcing.py:fetch_aihot_sources."""
    warn_list = warnings if warnings is not None else []
    ep_list = endpoints or []
    if not ep_list:
        for env_key, name in (("M01_AIHOT_HOT_URL", "hot"), ("M01_AIHOT_LATEST_URL", "latest")):
            val = os.environ.get(env_key, "").strip()
            if val:
                ep_list.append((name, val))
    results: list[dict[str, Any]] = []
    for feed_name, url in ep_list:
        ok, body, err = http_fetch_text(url, timeout=timeout)
        if not ok:
            warn_list.append(f"WARN: AIHOT {feed_name} 软降级: {err}")
            continue
        stripped = body.lstrip()
        if stripped.startswith(("{", "[")):
            try:
                results.extend(parse_aihot_payload(json.loads(stripped), feed_name=feed_name))
                continue
            except json.JSONDecodeError:
                pass
        results.extend(parse_aihot_markdown(body, feed_name=feed_name, fetch_stories=(feed_name == "hot"), timeout=timeout))
    return results


def parse_youtube_atom_xml(
    xml_text: str,
    *,
    channel_name: str = "",
    hours: int = 48,
    now: datetime | None = None,
) -> list[dict[str, Any]]:
    """Ported from step1_sourcing.py:parse_youtube_atom_xml (namespace-agnostic tag matching)."""
    ref_now = now or datetime.now(timezone.utc)
    cutoff = ref_now - timedelta(hours=hours)
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return []

    def _local(tag: str) -> str:
        return tag.rsplit("}", 1)[-1]

    def _child_text(node: ET.Element, name: str) -> str:
        for ch in node:
            if _local(ch.tag) == name and ch.text:
                return ch.text.strip()
        return ""

    feed_author = channel_name or _child_text(root, "title")
    out: list[dict[str, Any]] = []
    for entry in root:
        if _local(entry.tag) != "entry":
            continue
        title = _child_text(entry, "title")
        pub_raw = _child_text(entry, "published")
        pub_dt = parse_iso_dt(pub_raw, fallback=ref_now - timedelta(days=30))
        if pub_dt < cutoff:
            continue
        vid = _child_text(entry, "videoId")
        link = ""
        desc = ""
        thumb = ""
        for ch in entry:
            lname = _local(ch.tag)
            if lname == "link" and ch.attrib.get("href"):
                link = ch.attrib["href"]
            elif lname == "group":
                for sub in ch:
                    sname = _local(sub.tag)
                    if sname == "description" and sub.text:
                        desc = sub.text.strip()
                    elif sname == "thumbnail" and sub.attrib.get("url"):
                        thumb = sub.attrib["url"]
        if not link:
            continue
        out.append(
            {
                "source": "youtube_rss",
                "source_id": vid or link,
                "url": link,
                "urls": list(dict.fromkeys([link] + URL_RE.findall(desc))),
                "platform": "youtube",
                "title": title,
                "text": f"{title}\n{desc[:400]}".strip(),
                "media": ["video"] + (["image"] if thumb else []),
                "video_urls": [link],
                "image_urls": [thumb] if thumb else [],
                "likes": 1000,
                "is_x_bookmark": False,
                "published_at": pub_dt.isoformat(),
                "entity_hint": "",
                "note": f"YouTube 官方频道 {feed_author}",
            }
        )
    return out


def fetch_youtube_rss_sources(
    *,
    feeds: list[tuple[str, str]] | None = None,
    hours: int = 48,
    now: datetime | None = None,
    warnings: list[str] | None = None,
) -> list[dict[str, Any]]:
    """Ported from step1_sourcing.py:fetch_youtube_rss_sources."""
    warn_list = warnings if warnings is not None else []
    feed_list = feeds or []
    if not feed_list:
        raw_env = os.environ.get("M01_YOUTUBE_FEEDS", "").strip()
        if raw_env:
            for idx, u in enumerate(raw_env.split(","), 1):
                if u.strip():
                    feed_list.append((f"feed_{idx}", u.strip()))
    out: list[dict[str, Any]] = []
    for name, url in feed_list:
        ok, body, err = http_fetch_text(url, timeout=8.0)
        if not ok:
            warn_list.append(f"WARN: YouTube RSS '{name}' 跳过: {err}")
            continue
        out.extend(parse_youtube_atom_xml(body, channel_name=name, hours=hours, now=now))
    return out


def filter_github_visual_repos(repos: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Ported from step1_sourcing.py:filter_github_visual_repos."""
    accepted: list[dict[str, Any]] = []
    for repo in repos:
        if not isinstance(repo, dict):
            continue
        readme = str(repo.get("readme") or repo.get("readme_snippet") or "")
        demo_url = str(repo.get("live_demo") or repo.get("homepage") or "").strip()
        combined = f"{readme}\n{demo_url}"
        has_visual = bool(GITHUB_VISUAL_RE.search(combined)) or bool(
            demo_url and any(tok in demo_url.lower() for tok in ("demo", "app", "spaces", "vercel", "play"))
        )
        if not has_visual:
            continue
        repo_url = str(repo.get("url") or repo.get("html_url") or "").strip()
        if not repo_url:
            continue
        name = str(repo.get("name") or repo.get("full_name") or "").strip()
        desc = str(repo.get("description") or "").strip()
        video_urls = [
            u for u in URL_RE.findall(readme)
            if any(ext in u.lower() for ext in (".mp4", ".webm", "user-attachments/assets"))
        ]
        image_urls = [
            u for u in URL_RE.findall(readme)
            if any(ext in u.lower() for ext in (".gif", ".png", ".jpg", ".webp"))
        ]
        media_tags = (["video"] * len(video_urls)) + (["image"] * len(image_urls))
        if not media_tags:
            media_tags = ["demo"]
        accepted.append(
            {
                "source": "github_visual",
                "source_id": repo_url,
                "url": repo_url,
                "urls": list(dict.fromkeys([u for u in (repo_url, demo_url) if u])),
                "platform": "github",
                "title": f"{name}: {desc}" if desc else name,
                "text": f"{name}\n{desc}\n{readme[:500]}".strip(),
                "media": media_tags,
                "video_urls": list(dict.fromkeys(video_urls)),
                "image_urls": list(dict.fromkeys(image_urls)),
                "likes": int(repo.get("stars") or repo.get("stargazers_count") or 0),
                "is_x_bookmark": False,
                "published_at": parse_iso_dt(repo.get("published_at") or repo.get("updated_at")).isoformat(),
                "entity_hint": name.split("/")[-1] if name else "",
                "note": "GitHub 开源演示",
            }
        )
    return accepted


def pick_preferred_douyin_video_url(video_obj: dict[str, Any]) -> tuple[str, str]:
    """Ported from step1_sourcing.py:pick_preferred_douyin_video_url."""
    candidates: list[tuple[str, Any]] = [
        ("play_addr_h264", video_obj.get("play_addr_h264")),
        ("play_addr_264", video_obj.get("play_addr_264")),
        ("h264_url", video_obj.get("h264_url")),
        ("play_addr", video_obj.get("play_addr")),
        ("video_url", video_obj.get("video_url")),
    ]
    for label, block in candidates:
        urls: list[str] = []
        if isinstance(block, str) and block.strip():
            urls = [block.strip()]
        elif isinstance(block, dict):
            urls = [str(u).strip() for u in (block.get("url_list") or []) if u]
            if block.get("url"):
                urls.insert(0, str(block["url"]).strip())
        for u in urls:
            if "bvc2" not in u.lower() and "bytevc2" not in u.lower():
                return u, ("h264" if "264" in label else "standard")
    return "", "none"


def compute_dark_horse_score(digg: int, collect: int, comment: int, followers: int) -> float:
    """Ported from step1_sourcing.py:compute_dark_horse_score."""
    return round((digg + 2 * collect + 4 * comment) / max(int(followers), 500), 4)


def filter_douyin_dark_horses(raw_videos: list[dict[str, Any]], *, now: datetime | None = None) -> list[dict[str, Any]]:
    """Ported from step1_sourcing.py:filter_douyin_dark_horses."""
    ref_now = now or datetime.now(timezone.utc)
    cutoff = ref_now - timedelta(days=7)
    accepted: list[dict[str, Any]] = []
    for raw in raw_videos:
        if not isinstance(raw, dict):
            continue
        aweme = raw.get("aweme_info") if isinstance(raw.get("aweme_info"), dict) else raw
        stats = aweme.get("statistics") or {}
        author = aweme.get("author") or {}
        video = aweme.get("video") or {}
        followers = int(aweme.get("followers") or author.get("follower_count") or 0)
        digg = int(aweme.get("digg_count") or stats.get("digg_count") or 0)
        collect = int(aweme.get("collect_count") or stats.get("collect_count") or 0)
        comment = int(aweme.get("comment_count") or stats.get("comment_count") or 0)
        raw_dur = aweme.get("duration_sec")
        if raw_dur is None:
            ms = video.get("duration") or aweme.get("duration") or 0
            raw_dur = float(ms) / 1000.0 if float(ms) > 1000 else float(ms)
        duration_sec = float(raw_dur)
        pub_dt = parse_iso_dt(aweme.get("published_at") or aweme.get("create_time"), fallback=ref_now)
        if not (500 <= followers <= 50000) or digg < 800 or comment < 40 or pub_dt < cutoff:
            continue
        if not (25.0 <= duration_sec <= 240.0):
            continue
        score = compute_dark_horse_score(digg, collect, comment, followers)
        if score < 0.6:
            continue
        video_url, _ = pick_preferred_douyin_video_url(video if video else aweme)
        desc = str(aweme.get("desc") or aweme.get("title") or "").strip()
        aweme_id = str(aweme.get("aweme_id") or aweme.get("id") or "")
        share_url = str(aweme.get("share_url") or "").strip()
        if not share_url:
            continue
        accepted.append(
            {
                "source": "douyin_dark_horse",
                "source_id": aweme_id or desc[:32],
                "url": share_url,
                "urls": list(dict.fromkeys([share_url] + URL_RE.findall(desc))),
                "platform": "douyin",
                "title": desc[:90] or f"Douyin {aweme_id}",
                "text": desc,
                "media": ["video"] if video_url else [],
                "video_urls": [video_url] if video_url else [],
                "image_urls": [str(aweme.get("cover"))] if aweme.get("cover") else [],
                "likes": digg,
                "is_x_bookmark": False,
                "published_at": pub_dt.isoformat(),
                "entity_hint": str(aweme.get("entity") or ""),
                "note": f"抖音黑马 score={score}",
            }
        )
    return accepted


def fetch_douyin_dark_horses(
    *,
    db_path: Path,
    search_url: str | None = None,
    keywords: tuple[str, ...] = DEFAULT_DOUYIN_KEYWORDS,
    now: datetime | None = None,
    warnings: list[str] | None = None,
) -> list[dict[str, Any]]:
    """Ported from step1_sourcing.py:fetch_douyin_dark_horses (capped at 25 TikHub calls/day)."""
    warn_list = warnings if warnings is not None else []
    api_key = os.environ.get("TIKHUB_API_KEY", "").strip()
    endpoint = (search_url or os.environ.get("M01_TIKHUB_SEARCH_URL", "")).strip()
    if not api_key or not endpoint:
        warn_list.append("WARN: TIKHUB_API_KEY 或 M01_TIKHUB_SEARCH_URL 未配置，跳过 TikHub 抖音黑马采集")
        return []
    collected_raw: list[dict[str, Any]] = []
    for kw in keywords:
        allowed, _ = consume_tikhub_call(db_path=db_path, count=1)
        if not allowed:
            warn_list.append(f"WARN: TikHub 今日配额已达上限 ({MAX_DAILY_TIKHUB_CALLS})，停止采集")
            break
        cur = load_keyword_cursor(kw, db_path=db_path)
        ok, body, err = http_fetch_text(
            endpoint,
            method="POST",
            headers={"Authorization": f"Bearer {api_key}"},
            json_body={
                "keyword": kw,
                "cursor": cur["cursor"],
                "count": 20,
                "sort_type": "0",
                "publish_time": "7",
                "search_id": cur["search_id"],
                "backtrace": cur["backtrace"],
            },
            timeout=12.0,
        )
        if not ok:
            warn_list.append(f"WARN: TikHub 搜索 '{kw}' 失败: {err}")
            continue
        try:
            resp_json = json.loads(body)
        except json.JSONDecodeError:
            continue
        data = resp_json.get("data") if isinstance(resp_json.get("data"), dict) else resp_json
        items = data.get("data") or data.get("aweme_list") or []
        next_cursor = int(data.get("cursor") or (cur["cursor"] + len(items)))
        search_id = str(data.get("search_id") or (data.get("log_pb") or {}).get("impr_id") or cur["search_id"])
        backtrace = str(data.get("backtrace") or cur["backtrace"])
        save_keyword_cursor(kw, search_id, backtrace, next_cursor, db_path=db_path)
        collected_raw.extend(items)
    return filter_douyin_dark_horses(collected_raw, now=now)


def fetch_online_sources(
    *,
    work_dir: Path,
    bookmarks_file: Path | None = None,
    warnings: list[str] | None = None,
) -> list[dict[str, Any]]:
    """Step 1.1 online sourcing orchestrator: X Bookmarks + AIHOT + YouTube RSS + TikHub."""
    warn_list = warnings if warnings is not None else []
    raw_items: list[dict[str, Any]] = []
    raw_items.extend(load_x_bookmarks(bookmarks_file=bookmarks_file, warnings=warn_list))
    raw_items.extend(fetch_aihot_sources(warnings=warn_list))
    raw_items.extend(fetch_youtube_rss_sources(warnings=warn_list))
    raw_items.extend(fetch_douyin_dark_horses(db_path=work_dir / "tikhub_quota.sqlite", warnings=warn_list))
    return raw_items


# ---------------------------------------------------------------------------
# Step 1.2: Dedup + Redline Filter + Media Richness Gate
# ---------------------------------------------------------------------------

def normalize_entity_slug(item: dict[str, Any]) -> tuple[str, str]:
    """Ported from step1_sourcing.py:normalize_entity_slug."""
    hint = str(item.get("entity_hint") or "").strip()
    if hint:
        slug = re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "_", hint.lower()).strip("_")[:36]
        if slug:
            return hint, slug
    for u in item.get("urls") or []:
        m = GITHUB_REPO_RE.search(str(u))
        if m:
            repo_name = m.group(1).split("/")[-1]
            slug = re.sub(r"[^a-z0-9]+", "_", repo_name.lower()).strip("_")[:36]
            if slug:
                return repo_name, slug
    title = str(item.get("title") or item.get("text") or "")
    cleaned_en = re.sub(
        r"^(?:meet|introducing|behind\s+the\s+scenes\s+of|how\s+\w+\s+uses|watch)\s+",
        "",
        title.strip(),
        flags=re.IGNORECASE,
    )
    pattern = re.compile(
        r"\b([A-Za-z][A-Za-z0-9.+-]*(?:[\s._-](?:Code|Pro|Ultra|Flash|Neon|Max|Mini|Studio|Agent|Lab|Cyber|Astra|AI|\d+(?:\.\d+)?[A-Za-z]?)){0,2})\b"
    )
    for m in pattern.finditer(cleaned_en):
        ent = m.group(1).strip(" .-_")
        first_tok = re.split(r"[\s._-]+", ent.lower())[0]
        if len(ent) >= 3 and ent.lower() not in ENTITY_STOPWORDS and first_tok not in ENTITY_STOPWORDS:
            slug = re.sub(r"[^a-z0-9]+", "_", ent.lower()).strip("_")[:36]
            if slug and slug not in ENTITY_STOPWORDS:
                return ent, slug
    clean = re.sub(r"https?://\S+", "", title)
    clean = re.sub(r"[^\w\u4e00-\u9fff]+", "_", clean).strip("_")[:28] or "topic"
    return clean, clean.lower()


def collect_recent_shot_entities(days: int = 14, now: datetime | None = None) -> set[str]:
    """Ported from step1_sourcing.py:collect_recent_shot_entities (read-only scan of episodes_dir)."""
    ref_now = now or datetime.now(timezone.utc)
    cutoff_ts = (ref_now - timedelta(days=days)).timestamp()
    seen: set[str] = set()
    ep_root = Path(contract.paths()["episodes_dir"])
    if not ep_root.exists():
        return seen
    for ep_dir in ep_root.iterdir():
        if not ep_dir.is_dir():
            continue
        try:
            if ep_dir.stat().st_mtime < cutoff_ts:
                continue
        except OSError:
            continue
        m = re.match(r"EP\d+_(.+)", ep_dir.name, re.IGNORECASE)
        if m:
            slug = re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "_", m.group(1).lower()).strip("_")
            if slug:
                seen.add(slug)
    return seen


def inspect_media_richness(item: dict[str, Any], gate_cfg: dict[str, Any]) -> dict[str, Any]:
    """Classify media count and evaluate persona_and_redlines.yaml media_richness_gate."""
    video_count = len(item.get("video_urls") or [])
    image_count = len(item.get("image_urls") or [])
    media_entries = [str(m).strip() for m in (item.get("media") or []) if str(m).strip()]

    if video_count == 0 and image_count == 0:
        for m in media_entries:
            low = m.lower()
            if any(tok in low for tok in VIDEO_TOKENS):
                video_count += 1
            elif any(tok in low for tok in IMAGE_TOKENS):
                image_count += 1
            else:
                image_count += 1

    urls = [str(u).lower() for u in (item.get("urls") or [])]
    has_demo_or_repo = any(any(tok in u for tok in DEMO_HOST_TOKENS) for u in urls)

    min_v = gate_cfg["min_native_videos"]
    min_i = gate_cfg["min_hd_images"]
    allow_demo = gate_cfg["allow_live_demo_or_repo"]

    has_any_visual = (video_count > 0) or (image_count > 0) or (allow_demo and has_demo_or_repo)
    strict_pass = (
        video_count >= min_v
        or image_count >= min_i
        or (allow_demo and has_demo_or_repo)
    )
    return {
        "video_count": video_count,
        "image_count": image_count,
        "has_demo_or_repo": has_demo_or_repo,
        "has_any_visual": has_any_visual,
        "strict_pass": strict_pass,
        "media_entries": media_entries,
    }


def filter_and_dedup(
    raw_items: list[dict[str, Any]],
    *,
    apply_recent_14d_dedup: bool = False,
    min_required: int = 3,
) -> dict[str, Any]:
    """Step 1.2: URL/entity dedup -> shared.redlines.scan filter -> media_richness_gate."""
    sensitive_words = get_sensitive_topic_words()
    gate_cfg = get_media_gate_config()
    recent_entities = collect_recent_shot_entities() if apply_recent_14d_dedup else set()

    seen_urls: set[str] = set()
    seen_slugs: set[str] = set()
    strict_pool: list[dict[str, Any]] = []
    fallback_pool: list[dict[str, Any]] = []
    dropped: list[dict[str, Any]] = []

    for item in raw_items:
        url = str(item.get("url") or "").strip()
        if not url:
            continue
        canon_url = canonicalize_url(url)
        if canon_url in seen_urls:
            dropped.append({"url": url, "reason": "duplicate_url"})
            continue

        entity_name, entity_slug = normalize_entity_slug(item)
        if apply_recent_14d_dedup and (
            entity_slug in recent_entities
            or any(entity_slug in r or r in entity_slug for r in recent_entities if len(r) >= 4)
        ):
            dropped.append({"url": url, "entity": entity_name, "reason": "recent_14d_dedup"})
            continue
        if entity_slug in seen_slugs and item.get("source") != "source_file":
            dropped.append({"url": url, "entity": entity_name, "reason": "duplicate_entity"})
            continue

        # Redline scan via shared.redlines.scan
        text_blob = f"{item.get('title', '')}\n{item.get('text', '')}"
        rl_hits = redlines.scan(text_blob)
        blocking_hits = [
            h for h in rl_hits
            if h.get("type") == "banned_word" and h.get("match", "").lower() in sensitive_words
        ]
        if blocking_hits:
            dropped.append({"url": url, "reason": "redline_sensitive_topic", "hits": blocking_hits})
            continue

        # Media richness gate (persona_and_redlines.yaml)
        media_info = inspect_media_richness(item, gate_cfg)
        if not media_info["has_any_visual"]:
            dropped.append({"url": url, "reason": "media_richness_gate_empty_media"})
            continue

        seen_urls.add(canon_url)
        seen_slugs.add(entity_slug)
        enriched = {
            **item,
            "entity": entity_name,
            "entity_slug": entity_slug,
            "media_info": media_info,
            "degraded_media_gate": not media_info["strict_pass"],
            "media_gate_note": (
                ""
                if media_info["strict_pass"]
                else f"降级补位：原帖仅含 {media_info['image_count']} 张图（未达 media_richness_gate 的 {gate_cfg['min_hd_images']} 张高清图或 {gate_cfg['min_native_videos']} 条原生视频标准）"
            ),
        }
        if media_info["strict_pass"]:
            strict_pool.append(enriched)
        else:
            fallback_pool.append(enriched)

    accepted = list(strict_pool)
    degraded_used = False
    if len(accepted) < min_required and fallback_pool:
        fallback_pool.sort(key=lambda x: int(x.get("likes") or 0), reverse=True)
        need = min_required - len(accepted)
        accepted.extend(fallback_pool[:need])
        degraded_used = True
        for extra in fallback_pool[need:]:
            dropped.append({"url": extra["url"], "reason": "media_richness_gate_below_threshold"})
    else:
        for extra in fallback_pool:
            dropped.append({"url": extra["url"], "reason": "media_richness_gate_below_threshold"})

    return {
        "accepted": accepted,
        "dropped": dropped,
        "strict_count": len(strict_pool),
        "degraded_used": degraded_used,
    }
