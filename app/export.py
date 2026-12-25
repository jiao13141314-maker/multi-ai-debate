# -*- coding: utf-8 -*-
"""会话导出为 Markdown（不含任何密钥）。"""

import re

from . import usage
from .debate import PHASE_NAME


def build_markdown(session, unit=None):
    msgs = session.get("messages") or []
    # 标题优先用会话名（重命名后导出应与列表一致），没有再退回辩题
    topic = session.get("title") or session.get("topic") or "未命名辩论"
    lines = ["# %s" % topic, ""]
    lines.append("- 会话时间：%s" % (session.get("created_at") or ""))
    lines.append("- 轮数：%s 轮 · 单条上限 %s 字 · 主持方式：%s" % (
        session.get("rounds", 1), session.get("max_chars", 150),
        "AI 主持" if session.get("ai_host") else "程序规则",
    ))
    totals = usage.summarize_messages(msgs, unit or usage.DEFAULT_UNIT)
    if totals["calls"]:
        cost_txt = ""
        if totals["cost"] is not None:
            cost_txt = " · 估算费用 %s %s" % (("%.4f" % totals["cost"]).rstrip("0").rstrip("."), totals["unit"])
        lines.append("- 模型消耗：合计 %d tokens（输入 %d / 输出 %d）· %d 次调用%s%s" % (
            totals["total_tokens"], totals["prompt_tokens"], totals["completion_tokens"],
            totals["calls"], cost_txt, "（含按字数估算）" if totals["estimated"] else "",
        ))
    lines.append("")

    for m in msgs:
        t = m.get("type")
        if t == "user":
            lines.append("**我**（%s）：%s" % (m.get("ts", ""), m.get("text", "")))
            lines.append("")
        elif t == "system":
            lines.append("> *系统消息：%s*" % m.get("text", ""))
            lines.append("")
        elif t == "ai":
            phase = PHASE_NAME.get(m.get("phase"), "")
            head = "### [#%s] %s%s" % (m.get("id"), m.get("name", ""), (" · " + phase) if phase else "")
            lines.append(head)
            lines.append("")
            quote = m.get("quote")
            if quote:
                lines.append("> 引用 #%s · %s：%s" % (quote.get("ref"), quote.get("author", ""), quote.get("text", "")))
                lines.append("")
            lines.append(m.get("text", ""))
            lines.append("")
        elif t == "verdict":
            lines.append("## 结论卡片（%s）" % m.get("by", "主持人"))
            lines.append("")
            for sec in m.get("sections") or []:
                if sec.get("items"):
                    lines.append("- **%s**" % sec.get("label", ""))
                    for it in sec["items"]:
                        lines.append("  - %s" % it)
                else:
                    lines.append("- **%s**：%s" % (sec.get("label", ""), sec.get("text", "")))
            lines.append("")

    md = "\n".join(lines).strip() + "\n"
    # 双保险：去掉形似密钥的片段（正常不会出现）
    md = re.sub(r"\b(?:sk|pk|rk|ak|key)[-_][A-Za-z0-9_\-]{8,}", "***", md)
    md = re.sub(r"(?i)Bearer\s+[A-Za-z0-9._\-]{8,}", "Bearer ***", md)
    return md


def safe_filename(title, limit=40):
    name = re.sub(r'[\\/:*?"<>|\r\n]+', "_", (title or "辩论").strip()) or "辩论"
    return name[:limit]
