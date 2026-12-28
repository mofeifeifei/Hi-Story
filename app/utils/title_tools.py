from __future__ import annotations

import re
from typing import Any


_PLOT_SUMMARY_PATTERNS = (
    re.compile(r"^.{0,8}(?:改成|改为|写成|记成|变成|定为).{1,10}$"),
    re.compile(r"(?:被|已|终于|随即|正式)(?:确认|查明|证实|解决|揭开|否决|驳回|撤销|封存)$"),
    re.compile(r"(?:问题|误会|身份|去向|真相|案子|记录|名单|账目)(?:得到|获得|已经|终于)?(?:解决|确认|查明|揭开|证实)$"),
)


def title_ledger(chapters: list[dict[str, Any]], *, limit: int = 20) -> list[dict[str, str | int]]:
    entries: list[dict[str, str | int]] = []
    for chapter in chapters[-limit:]:
        title = _clean_title(chapter.get("title"))
        if not title:
            continue
        entries.append(
            {
                "chapter_number": int(chapter.get("chapter_number") or 0),
                "title": title,
                "structure": title_structure(title),
                "keywords": "、".join(title_keywords(title)),
            }
        )
    return entries


def title_is_plot_summary(title: Any) -> bool:
    cleaned = _clean_title(title)
    return bool(cleaned) and any(pattern.search(cleaned) for pattern in _PLOT_SUMMARY_PATTERNS)


def title_structure(title: Any) -> str:
    cleaned = _clean_title(title)
    if not cleaned:
        return ""
    if cleaned.count("之") == 1 and 3 <= len(cleaned) <= 10:
        return "X之Y"
    if cleaned.endswith(("令", "信", "案", "局", "夜", "日")):
        return "名词收束"
    if any(token in cleaned for token in ("谁", "何", "为何", "怎会")):
        return "疑问"
    if any(token in cleaned for token in ("入", "出", "夺", "换", "破", "守", "追", "见", "失", "封")):
        return "动作/变化"
    return "其他"


def title_keywords(title: Any) -> list[str]:
    cleaned = _clean_title(title)
    if len(cleaned) < 2:
        return []
    ignored = {"之", "的", "与", "和", "在", "了", "一", "这", "那"}
    return list(dict.fromkeys(char for char in cleaned if char not in ignored))[:8]


def _clean_title(value: Any) -> str:
    title = str(value or "").strip().strip('"“”‘’')
    title = re.sub(
        r"^(?:第\s*[0-9一二三四五六七八九十百千]+\s*[章节回集]\s*[:：\-—]?|章节名\s*[:：]|标题\s*[:：])",
        "",
        title,
    )
    return title.strip()
