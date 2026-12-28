from __future__ import annotations

from typing import Any

from app.services.base_agent import BaseAgent
from app.utils.history import history_prompt_section
from app.utils.json_parser import json_dumps_compact


def _extract_seam_section(context: dict[str, Any]) -> tuple[dict[str, Any], str]:
    """Pull previous chapter tail & recent story flow to the end of the prompt for maximum recency attention."""
    slim = dict(context)
    handoff = dict(slim.get("scene_handoff") or {}) if isinstance(slim.get("scene_handoff"), dict) else {}
    previous_text = str(handoff.pop("previous_text", "") or "").strip()
    if handoff:
        slim["scene_handoff"] = handoff
    mode = str(handoff.get("mode") or "direct").strip().lower()
    drift_note = str(handoff.get("outline_drift_note") or "").strip()
    parts: list[str] = []
    if previous_text:
        if mode == "direct":
            seam_rule = (
                "【无缝续写指令（最高优先级）】当前模式为 direct（同场无缝续写）。"
                "你的第一句话必须直接接在下面末段文字的下一秒，如同同一章里的下一个自然段——"
                "不要重新交代时间、地点、天气或人物外貌，不要复述下面已经写完的动作或对话。"
            )
        else:
            shift_reason = str(handoff.get("shift_reason") or "").strip()
            seam_rule = (
                f"【转场承接指令】当前模式为 {mode}"
                + (f"（转场原因：{shift_reason}）" if shift_reason else "")
                + "。新场景首屏必须立刻体现上一章留下的具体后果如何抵达当前人物或现场，切勿毫无交代地硬切。"
            )
        if drift_note:
            seam_rule += f"\n{drift_note}"
        parts.append(f"{seam_rule}\n\n【上一章末段原文（请直接承接其语感、站位与未完动作）】\n{previous_text}")
    return slim, "\n\n".join(parts)


class WriterAgent(BaseAgent):
    agent_name = "writer"
    prompt_file = "writer_prompt.md"
    output_attempts = 2
    allow_truncated_output = True

    def write_chapter(self, context: dict[str, Any]) -> str:
        chapter = context.get("chapter", {})
        history_section = history_prompt_section(context, task="writer")
        slim_context, seam_section = _extract_seam_section(context)
        user_prompt = (
            "请写出本章正文，只输出小说内容，不要标题、说明或字段名。\n"
            "优先保证与上一章的自然无缝衔接，再按 story_plan 推进人物行动与场景变化，遵守 chapter_word_target。\n\n"
            f"{history_section}\n"
            f"上下文：\n{json_dumps_compact(slim_context)}\n\n"
            f"{seam_section}"
        ).strip()
        return self.complete(
            user_prompt,
            mock_hint={
                "chapter_number": chapter.get("chapter_number", 1),
                "title": chapter.get("title", ""),
            },
        ).strip()

    def continue_chapter(self, context: dict[str, Any], partial_text: str) -> str:
        history_section = history_prompt_section(context, task="writer")
        user_prompt = (
            "下面的章节正文被中途截断。请只续写截断位置之后的正文，不要重复已有段落，不要输出标题或说明。\n"
            "先接完当前句子，再完成 story_plan 中尚未落地的场景与变化，停在自然切点。\n\n"
            f"{history_section}\n"
            f"上下文：\n{json_dumps_compact(context)}\n\n"
            f"已有正文：\n{partial_text}"
        )
        return self.complete(user_prompt, mock_hint={"draft": partial_text}).strip()

    def complete_short_chapter(self, context: dict[str, Any], partial_text: str) -> str:
        history_section = history_prompt_section(context, task="writer")
        target = context.get("chapter_word_target") if isinstance(context.get("chapter_word_target"), dict) else {}
        user_prompt = (
            "下面正文篇幅不足。只输出接在现有末尾之后的新正文，不要重复或改写已有内容。\n"
            "核对 story_plan.scene_cards 中尚未落地的行动、阻碍、信息变化与后果，自然续写至接近最低字数目标，不靠空泛描写凑字数。\n"
            f"篇幅目标：{json_dumps_compact(target)}\n\n"
            f"{history_section}\n"
            f"上下文：\n{json_dumps_compact(context)}\n\n"
            f"已有正文：\n{partial_text}"
        )
        return self.complete(user_prompt, mock_hint={"draft": partial_text, "completion": True}).strip()
