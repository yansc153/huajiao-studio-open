"""M04 Step 4.4：生成同轴大字深色底可自动滚动提词页（teleprompter.html）。

旧代码搬运说明：
- `generate_teleprompter_html` 搬运并简化自 `_skills/huajiao-studio/scripts/step5_record_ingest.py` :: `generate_teleprompter_html`，
  输出路径按 v8 契约（contracts/layout.json）落盘为期目录下的 `teleprompter.html`。
"""
from __future__ import annotations

import html
import os
import tempfile
from pathlib import Path
from typing import Any


def generate_teleprompter_html(
    script_lines: list[str],
    out_path: Path,
    *,
    title: str = "花椒提词器",
    column_width_px: int = 320,
    lint_report: dict[str, Any] | None = None,
) -> Path:
    """渲染大字、深色底、可自动滚动的同轴提词页 HTML 并原子写入 out_path。

    改编自 `_skills/huajiao-studio/scripts/step5_record_ingest.py` :: `generate_teleprompter_html`。
    """
    width = min(max(int(column_width_px), 240), 420)
    clean_lines = [ln.strip() for ln in script_lines if ln.strip() and not ln.strip().startswith("#")]
    if not clean_lines:
        clean_lines = ["（定稿正文为空）"]

    paragraphs_html = "\n".join(
        f'      <p class="clause" data-idx="{i}">{html.escape(line)}</p>'
        for i, line in enumerate(clean_lines)
    )
    lint_banner_html = ""
    if isinstance(lint_report, dict):
        f_pct = float(lint_report.get("filler_density_pct") or 0.0)
        f_cnt = int(lint_report.get("filler_count") or 0)
        avg_c = float(lint_report.get("avg_sentence_chars") or 0.0)
        og = lint_report.get("opening_gate") or {}
        og_status = "PASS" if og.get("passed", True) else "WARN"
        pill_cls = "lint-bar warn" if lint_report.get("warnings") else "lint-bar ok"
        lint_banner_html = (
            f'  <div class="{pill_cls}" id="lintBar">'
            f'口水词 {f_cnt} 处 ({f_pct:.2f}% / 阈值≤1.0%) · '
            f'句均 {avg_c:.1f} 字 (目标10–15) · 开场闸 {og_status}'
            "</div>\n"
        )
    safe_title = html.escape(title)
    doc = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>同轴提词器 · {safe_title}</title>
  <style>
    :root {{
      --bg: #0B0D10;
      --fg: #F8FAFC;
      --accent: #F7EA30;
      --muted: #7A8291;
      --col-w: {width}px;
    }}
    * {{ box-sizing: border-box; margin: 0; padding: 0; }}
    html, body {{
      background: var(--bg);
      color: var(--fg);
      font-family: "Alibaba PuHuiTi 2.0", "PingFang SC", "Noto Sans SC", sans-serif;
      height: 100%;
      overflow: hidden;
    }}
    .lens-bar {{
      width: var(--col-w);
      margin: 4px auto 0;
      padding: 6px 10px;
      display: flex;
      align-items: center;
      justify-content: space-between;
      border-bottom: 2px solid var(--accent);
      font-size: 12px;
      color: var(--accent);
      letter-spacing: 0.08em;
    }}
    .controls {{
      display: flex;
      gap: 6px;
      align-items: center;
    }}
    .controls button {{
      background: #181C24;
      color: var(--fg);
      border: 1px solid #334155;
      border-radius: 6px;
      padding: 3px 8px;
      font-size: 12px;
      cursor: pointer;
    }}
    .controls button.active {{
      background: var(--accent);
      color: #0B0D10;
      font-weight: 700;
    }}
    .eyeline-guide {{
      position: fixed;
      top: 52px;
      left: 50%;
      transform: translateX(-50%);
      width: var(--col-w);
      height: 46px;
      border-left: 4px solid var(--accent);
      background: rgba(247, 234, 48, 0.08);
      pointer-events: none;
      z-index: 10;
    }}
    .stage {{
      width: var(--col-w);
      max-width: 420px;
      height: calc(100vh - 42px);
      margin: 0 auto;
      overflow-y: auto;
      padding: 18px 10px 60vh;
      scrollbar-width: none;
    }}
    .stage::-webkit-scrollbar {{ display: none; }}
    .stage.mirrored {{ transform: scaleX(-1); }}
    .clause {{
      font-size: 28px;
      font-weight: 800;
      line-height: 1.55;
      margin-bottom: 20px;
      color: var(--fg);
      letter-spacing: 0.02em;
      word-break: break-word;
    }}
    .hint {{
      color: var(--muted);
      font-size: 11px;
      text-align: center;
      margin-top: 24px;
    }}
    .lint-bar {{
      width: var(--col-w);
      margin: 4px auto 0;
      padding: 4px 8px;
      font-size: 11px;
      border-radius: 4px;
      background: #141923;
      color: #A7F3D0;
      border: 1px solid #1E293B;
    }}
    .lint-bar.warn {{
      color: #FDE68A;
      border-color: #E5B633;
    }}
  </style>
</head>
<body>
  <header class="lens-bar">
    <span>▲ 贴镜头正下方</span>
    <div class="controls">
      <button id="toggleBtn" type="button">Space 滚屏</button>
      <button id="slowerBtn" type="button">-</button>
      <span id="speedLabel">52px/s</span>
      <button id="fasterBtn" type="button">+</button>
      <button id="mirrorBtn" type="button">镜像</button>
      <button id="resetBtn" type="button">重置</button>
    </div>
  </header>
{lint_banner_html}  <div class="eyeline-guide" aria-hidden="true"></div>
  <main id="stage" class="stage">
{paragraphs_html}
    <p class="hint">嘴瓢不停机 · 停顿 1 秒重念该句即可</p>
  </main>
  <script>
    (function () {{
      const stage = document.getElementById("stage");
      const toggleBtn = document.getElementById("toggleBtn");
      const speedLabel = document.getElementById("speedLabel");
      const mirrorBtn = document.getElementById("mirrorBtn");
      let running = false;
      let speed = 52;
      let lastTs = null;

      function updateSpeed(delta) {{
        speed = Math.min(180, Math.max(18, speed + delta));
        speedLabel.textContent = speed + "px/s";
      }}
      function toggle() {{
        running = !running;
        toggleBtn.classList.toggle("active", running);
        toggleBtn.textContent = running ? "Space 暂停" : "Space 滚屏";
        if (running) {{
          lastTs = null;
          requestAnimationFrame(tick);
        }}
      }}
      function tick(ts) {{
        if (!running) return;
        if (lastTs !== null) {{
          stage.scrollTop += (speed * (ts - lastTs)) / 1000;
        }}
        lastTs = ts;
        requestAnimationFrame(tick);
      }}
      toggleBtn.addEventListener("click", toggle);
      document.getElementById("slowerBtn").addEventListener("click", () => updateSpeed(-8));
      document.getElementById("fasterBtn").addEventListener("click", () => updateSpeed(8));
      document.getElementById("resetBtn").addEventListener("click", () => {{ stage.scrollTop = 0; }});
      mirrorBtn.addEventListener("click", () => {{
        stage.classList.toggle("mirrored");
        mirrorBtn.classList.toggle("active");
      }});
      document.addEventListener("keydown", (e) => {{
        if (e.code === "Space") {{ e.preventDefault(); toggle(); }}
        else if (e.code === "ArrowUp") {{ e.preventDefault(); updateSpeed(8); }}
        else if (e.code === "ArrowDown") {{ e.preventDefault(); updateSpeed(-8); }}
        else if (e.key === "r" || e.key === "R") {{ stage.scrollTop = 0; }}
      }});
    }})();
  </script>
</body>
</html>
"""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=out_path.parent, suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(doc)
    os.replace(tmp, out_path)
    return out_path
