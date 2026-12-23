"""2.1 拆视觉事件：读 topic.json 的 core_line 和 visual_events_hint，产出 work/m02/visual_events.json。

旧代码参考：_skills/huajiao-studio/scripts/highlight_miner.py::decompose_visual_events
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from shared import contract, llm

# 以下正则与规则拆解逻辑搬运并精简自：
# _skills/huajiao-studio/scripts/highlight_miner.py::decompose_visual_events
_COMPARE_PAT = re.compile(
    r"(对比|相比|以前|原来|旧版|快\s*\d+|倍|秒杀|平替|同样|before|after|vs\.?|versus|compare)",
    re.IGNORECASE,
)
_FAILURE_PAT = re.compile(
    r"(翻车|失败|报错|限制|缺席|阉割|延迟|弹窗|卡住|不支持|做不到|但是|不过|其实|limit|fail|delay|blocked|missing)",
    re.IGNORECASE,
)
_UI_PAT = re.compile(
    r"(界面|网页|网站|官网|设置|弹窗|点一下|点击|录屏|终端|代码|命令|仓库|文档|账单|GitHub|API|UI|demo)",
    re.IGNORECASE,
)


def _rule_decompose_visual_events(topic: dict[str, Any]) -> list[dict[str, Any]]:
    """来源：_skills/huajiao-studio/scripts/highlight_miner.py::decompose_visual_events（适配 v8 topic.json）。"""
    core_line = str(topic.get("core_line") or "").strip()
    title = str(topic.get("title_working") or "").strip()
    hints = [str(h).strip() for h in (topic.get("visual_events_hint") or []) if str(h).strip()]
    posts = topic.get("source_posts") or []

    seeds: list[str] = list(hints)
    if not seeds and core_line:
        seeds = [s.strip() for s in re.split(r"[，,；;。！？!?]", core_line) if len(s.strip()) >= 4]
    if not seeds and title:
        seeds = [title]

    events: list[dict[str, Any]] = []
    for idx, text in enumerate(seeds[:10], start=1):
        has_before_after = bool(_COMPARE_PAT.search(text))
        has_failure = bool(_FAILURE_PAT.search(text))
        is_ui = bool(_UI_PAT.search(text))
        if has_failure:
            proving_action = "真实操作触发限制、反差或边界条件"
            best_result = "清晰定格在限制提示、报错或反差结果画面"
        elif has_before_after:
            proving_action = "展示前后状态或两套方案的直接对比过程"
            best_result = "前后结果差距一眼可辨并留足稳定定格"
        elif is_ui:
            proving_action = "展示真实网页、工具界面或关键数字的动态操作"
            best_result = "核心界面元素、结果输出或数字清晰可读"
        else:
            proving_action = "展示与主线直接相关的真实产品动作与过程"
            best_result = "动作完成后呈现清晰可验证的结果画面"

        keywords = re.findall(r"[A-Za-z0-9.+-]{2,}|[\u4e00-\u9fff]{2,8}", text)[:4]
        events.append(
            {
                "event_id": f"VE{idx:02d}",
                "what_viewer_must_see": text,
                "proving_action": proving_action,
                "best_result": best_result,
                "has_before_after": has_before_after,
                "has_failure_or_reversal": has_failure,
                "keywords": keywords or [text[:8]],
            }
        )

    # 补充 source_posts 里的媒体线索（如果未被覆盖）
    existing_text = " ".join(e["what_viewer_must_see"] for e in events).lower()
    for post in posts:
        note = str(post.get("note") or "").strip()
        media_list = [str(m).strip() for m in (post.get("media") or []) if str(m).strip()]
        for m in media_list:
            if m.lower() not in existing_text and len(events) < 10:
                idx = len(events) + 1
                events.append(
                    {
                        "event_id": f"VE{idx:02d}",
                        "what_viewer_must_see": f"{note}：{m}" if note else m,
                        "proving_action": "展示来源页面中的核心演示或证据画面",
                        "best_result": "关键内容与文字信息清晰可见",
                        "has_before_after": False,
                        "has_failure_or_reversal": False,
                        "keywords": re.findall(r"[A-Za-z0-9.+-]{2,}|[\u4e00-\u9fff]{2,8}", m)[:4] or [m[:8]],
                    }
                )
    return events


def decompose_and_save(ep: Path, topic: dict[str, Any], *, use_llm: bool = True) -> dict[str, Any]:
    """拆解本期观众必须看到的视觉事件，并落盘到 work/m02/visual_events.json。"""
    core_line = str(topic.get("core_line") or "").strip()
    hints = topic.get("visual_events_hint") or []
    source_posts = topic.get("source_posts") or []

    events: list[dict[str, Any]] = []
    degraded_reason: str | None = None

    if use_llm:
        prompt = (
            "你是短视频 B-roll 视觉策划。根据下面这期选题的因果主线和提示，拆出 3–6 个"
            "「观众必须亲眼看见的真实画面事件」。\n"
            f"选题标题：{topic.get('title_working', '')}\n"
            f"核心主线（core_line）：{core_line}\n"
            f"视觉事件提示（visual_events_hint）：{json.dumps(hints, ensure_ascii=False)}\n"
            f"参考来源：{json.dumps([{'url': p.get('url'), 'note': p.get('note'), 'media': p.get('media')} for p in source_posts], ensure_ascii=False)}\n\n"
            "只输出 JSON 对象，格式如下：\n"
            "{\n"
            '  "events": [\n'
            "    {\n"
            '      "event_id": "VE01",\n'
            '      "what_viewer_must_see": "具体画面内容（中文一句话）",\n'
            '      "proving_action": "证明该观点的具体动作",\n'
            '      "best_result": "动作完成后的最佳定格结果",\n'
            '      "has_before_after": false,\n'
            '      "has_failure_or_reversal": false,\n'
            '      "keywords": ["关键词1", "关键词2"]\n'
            "    }\n"
            "  ]\n"
            "}"
        )
        try:
            resp = llm.chat_json(prompt, tier="fast", timeout=45)
            raw_events = resp.get("events") if isinstance(resp, dict) else (resp if isinstance(resp, list) else [])
            for idx, item in enumerate(raw_events, start=1):
                if not isinstance(item, dict):
                    continue
                what = str(item.get("what_viewer_must_see") or "").strip()
                if not what:
                    continue
                kws = item.get("keywords") or []
                if not isinstance(kws, list):
                    kws = [str(kws)]
                events.append(
                    {
                        "event_id": f"VE{idx:02d}",
                        "what_viewer_must_see": what,
                        "proving_action": str(item.get("proving_action") or "展示真实操作过程").strip(),
                        "best_result": str(item.get("best_result") or "展示清晰可验证的结果画面").strip(),
                        "has_before_after": bool(item.get("has_before_after", False)),
                        "has_failure_or_reversal": bool(item.get("has_failure_or_reversal", False)),
                        "keywords": [str(k).strip() for k in kws if str(k).strip()][:6] or [what[:6]],
                    }
                )
        except Exception as exc:  # noqa: BLE001
            # 严格遵守契约：如果 LLM 全部失败直接向上抛；仅当 LLM 返回空列表时才记录降级
            if isinstance(exc, llm.LLMError) and "所有 LLM 后端都失败" in str(exc):
                raise
            degraded_reason = f"LLM 拆解返回异常({type(exc).__name__}: {exc})，已降级为规则拆解"

    if not events:
        events = _rule_decompose_visual_events(topic)
        if use_llm and degraded_reason is None:
            degraded_reason = "LLM 未返回有效事件列表，已降级为规则拆解"

    payload: dict[str, Any] = {
        "ep_id": topic.get("ep_id", ""),
        "core_line": core_line,
        "visual_events_hint": hints,
        "events": events,
    }
    if degraded_reason:
        payload["degraded"] = degraded_reason

    out_path = contract.work_dir(ep, "m02") / "visual_events.json"
    out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return payload
