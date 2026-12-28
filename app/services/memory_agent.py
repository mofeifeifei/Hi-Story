from __future__ import annotations

from typing import Any

from app.core.contracts import MEMORY_CARD_VALIDATOR, normalize_memory_card
from app.services.base_agent import BaseAgent
from app.utils.history import history_prompt_section
from app.utils.json_parser import json_dumps_compact


class MemoryAgent(BaseAgent):
    agent_name = "memory"
    prompt_file = "memory_prompt.md"

    def make_memory_card(self, context: dict[str, Any], final_text: str) -> dict[str, Any]:
        chapter = context.get("chapter", {})
        history_section = history_prompt_section(context, task="memory")
        user_prompt = (
            "请根据最终稿生成章节记忆卡，输出合法 JSON。\n"
            "只记录正文实际发生且影响后续写作的事实，handoff 严格按精简字段如实记录章末现场，不拟标题。\n\n"
            f"{history_section}\n"
            f"上下文：\n{json_dumps_compact(context)}\n\n"
            f"最终稿：\n{final_text}"
        )
        parsed = self.complete_json(
            user_prompt,
            validator=MEMORY_CARD_VALIDATOR,
            default={},
            normalizer=normalize_memory_card,
            mock_hint={"chapter_number": chapter.get("chapter_number", 1)},
        )
        return parsed
