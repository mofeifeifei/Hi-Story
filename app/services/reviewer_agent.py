from __future__ import annotations

from typing import Any

from app.core.contracts import REVIEW_VALIDATOR, normalize_review
from app.services.base_agent import BaseAgent
from app.utils.history import history_prompt_section
from app.utils.json_parser import json_dumps_compact


class ReviewerAgent(BaseAgent):
    agent_name = "reviewer"
    prompt_file = "reviewer_prompt.md"

    def review_chapter(self, context: dict[str, Any], draft: str) -> dict[str, Any]:
        story_plan = context.get("story_plan") if isinstance(context.get("story_plan"), dict) else {}
        scene_cards = story_plan.get("scene_cards") if isinstance(story_plan.get("scene_cards"), list) else []
        expected_scene_count = len(scene_cards)
        history_section = history_prompt_section(context, task="reviewer")
        local_report = context.get("local_quality_report") if isinstance(context.get("local_quality_report"), dict) else {}
        observations = local_report.get("observations") if isinstance(local_report.get("observations"), list) else []
        prev_tail = str((context.get("previous_chapter") or {}).get("tail_for_seam") or "").strip()
        seam_block = (
            f"【跨章接缝连读核对（将上一章末尾与本章开头直接拼读，检查是否割裂、重复或重开机）】\n"
            f"上一章末尾：\n{prev_tail}\n\n"
            if prev_tail
            else ""
        )
        user_prompt = (
            "请审查以下章节，输出合法 JSON。\n"
            "首要任务：做跨章接缝连读核对（把上一章末尾与本章首屏连在一起读，识别断层、重新交代背景、重复动作或人物瞬移），"
            "再逐项核对 scene_coverage、因果、人物与标题兑现（不新拟标题）。程序观察仅供参考，不机械凑建议。\n\n"
            f"{history_section}\n"
            f"上下文：\n{json_dumps_compact(context)}\n\n"
            f"程序观察：\n{json_dumps_compact(observations)}\n\n"
            f"{seam_block}"
            f"章节正文：\n{draft}"
        )
        def validate_review(value: Any) -> list[str]:
            issues = REVIEW_VALIDATOR(value)
            coverage = value.get("scene_coverage") if isinstance(value, dict) else []
            if expected_scene_count and len(coverage or []) != expected_scene_count:
                issues.append(
                    f"scene_coverage 必须逐项核对 {expected_scene_count} 张场景卡，当前返回 {len(coverage or [])} 项"
                )
            if expected_scene_count and isinstance(coverage, list):
                indexes = {
                    int(item.get("scene_index") or 0)
                    for item in coverage
                    if isinstance(item, dict) and str(item.get("scene_index") or "").isdigit()
                }
                expected_indexes = set(range(1, expected_scene_count + 1))
                if indexes != expected_indexes:
                    issues.append("scene_coverage 的 scene_index 必须按场景卡顺序从 1 连续编号")
            return issues

        parsed = self.complete_json(
            user_prompt,
            validator=validate_review,
            default={},
            normalizer=normalize_review,
            mock_hint={
                "template_hits": [],
                "historical_enabled": bool(context.get("history_specialist", {}).get("enabled")),
                "repeat_risk": context.get("repeat_risk_warnings", []),
                "scene_cards": scene_cards,
                "chapter_title": str((context.get("chapter") or {}).get("title") or ""),
            },
            repair_attempts=1,
        )
        return parsed
