from __future__ import annotations

import re
from typing import Any

from app.utils.json_parser import as_list, parse_json_object


_STOP_NGRAMS = {
    "主角", "人物", "章尾", "本章", "上一", "一章", "下一", "进行", "开始", "继续",
    "发现", "决定", "需要", "必须", "可能", "已经", "没有", "一个", "这个", "那个",
    "自己", "他们", "我们", "因为", "所以", "但是", "如果", "之后", "之前", "时候",
}


def filter_chapter_bundle(bundle: dict[str, Any], outline_detail: dict[str, Any]) -> dict[str, Any]:
    filtered = dict(bundle)
    filtered["genre_contract"] = compact_genre_contract(bundle.get("book_contract", {}))
    filtered.pop("book_contract", None)
    chapter_number = _safe_int(outline_detail.get("chapter_number"))
    filtered["characters"] = _relevant_characters(bundle.get("characters", []), outline_detail)
    character_names = _collect_character_names(filtered["characters"])
    filtered["open_plot_threads"] = _relevant_plot_threads(
        bundle.get("open_plot_threads", []),
        outline_detail,
        chapter_number=chapter_number,
        character_names=character_names,
    )
    filtered["world_rules"] = _relevant_world_rules(
        bundle.get("world_rules", []),
        outline_detail,
        character_names=character_names,
    )
    filtered["latest_timeline"] = _latest_items(bundle.get("latest_timeline", []), 8)
    filtered["historical_facts"] = _relevant_historical_facts(
        bundle.get("historical_facts", []),
        outline_detail,
        character_names=character_names,
        limit=6,
    )
    filtered["minimal_memory_pack"] = _minimal_memory_pack(filtered, outline_detail)
    return filtered


def context_for_reviewer(context: dict[str, Any]) -> dict[str, Any]:
    return _agent_context(context, task="reviewer")


def context_for_writer(context: dict[str, Any]) -> dict[str, Any]:
    return _agent_context(context, task="writer")


def context_for_reviser(context: dict[str, Any]) -> dict[str, Any]:
    return _agent_context(context, task="reviser")


def context_for_memory(context: dict[str, Any]) -> dict[str, Any]:
    return _agent_context(context, task="memory")


def compact_genre_contract(contract: Any) -> dict[str, str]:
    if not isinstance(contract, dict):
        return {}
    fields = [
        "genre_core",
        "reader_promise",
        "conflict_engine",
        "chapter_payoff",
        "opening_preference",
        "avoid",
        "language_texture",
        "platform_rhythm",
        "scene_variety",
        "title_direction",
    ]
    result = {
        field: str(contract.get(field) or "").strip()
        for field in fields
        if str(contract.get(field) or "").strip()
    }
    if not result:
        return {}
    return {
        "genre_core": result.get("genre_core", ""),
        "reader_promise": result.get("reader_promise", ""),
        "conflict_engine": result.get("conflict_engine", ""),
        "chapter_payoff": result.get("chapter_payoff", ""),
        "opening_preference": result.get("opening_preference", ""),
        "avoid": result.get("avoid", ""),
        "language_texture": result.get("language_texture", ""),
        "platform_rhythm": result.get("platform_rhythm", ""),
        "scene_variety": result.get("scene_variety", ""),
        "title_direction": result.get("title_direction", ""),
        "usage_rule": "每章只按这些短字段保持题材味道，不展开成长篇专项提示词。",
    }


def _outline_text(outline_detail: dict[str, Any]) -> str:
    parts: list[str] = []
    for value in outline_detail.values():
        if isinstance(value, str):
            parts.append(value)
        elif isinstance(value, list):
            parts.extend(str(item) for item in value)
        elif isinstance(value, dict):
            parts.extend(str(item) for item in value.values())
    return "\n".join(parts)


def _relevant_characters(characters: list[dict[str, Any]], outline_detail: dict[str, Any]) -> list[dict[str, Any]]:
    if len(characters) <= 6:
        return characters
    text = _outline_text(outline_detail)
    relevant = [character for character in characters if _character_matches_text(character, text)]
    protagonist = [
        character
        for character in characters
        if _is_protagonist(character) and character not in relevant
    ]
    result = [*protagonist[:1], *relevant]
    if not result:
        result = [*protagonist[:1], *characters[:6]]
    return result[:8]


def _character_matches_text(character: dict[str, Any], text: str) -> bool:
    for value in _character_names(character):
        if value and value in text:
            return True
    return False


def _character_names(character: dict[str, Any]) -> list[str]:
    values = [str(character.get("name") or "").strip()]
    aliases = character.get("aliases")
    parsed_aliases = parse_json_object(str(aliases or ""), default=aliases)
    for alias in as_list(parsed_aliases):
        text = str(alias or "").strip()
        if text:
            values.append(text)
    return list(dict.fromkeys(value for value in values if value))


def _is_protagonist(character: dict[str, Any]) -> bool:
    role = str(character.get("role") or "").lower()
    name = str(character.get("name") or "").lower()
    return any(token in role or token in name for token in ["主角", "男主", "女主", "protagonist"])


def _safe_int(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _collect_character_names(characters: list[dict[str, Any]]) -> list[str]:
    names: list[str] = []
    for char in characters:
        if not isinstance(char, dict):
            continue
        for name in _character_names(char):
            if len(name) >= 2 and name not in names:
                names.append(name)
    return names


def _extract_ngrams(text: str) -> set[str]:
    """Extract Chinese 2-grams and ASCII words for reliable Chinese overlap without external tokenizers."""
    chunks = re.findall(r"[\u4e00-\u9fff]{2,}|[A-Za-z0-9_]{2,}", str(text or ""))
    grams: set[str] = set()
    for chunk in chunks:
        if chunk.isascii():
            grams.add(chunk.lower())
        else:
            for idx in range(len(chunk) - 1):
                gram = chunk[idx : idx + 2]
                if gram not in _STOP_NGRAMS:
                    grams.add(gram)
    return grams


def _relevance_score(
    item_text: str,
    target_text: str,
    target_ngrams: set[str],
    character_names: list[str],
) -> float:
    if not item_text:
        return 0.0
    score = 0.0
    for name in character_names:
        if name in item_text:
            score += 3.0
    item_ngrams = _extract_ngrams(item_text)
    if item_ngrams and target_ngrams:
        overlap = len(item_ngrams & target_ngrams)
        score += min(overlap * 1.2, 12.0)
    return score


def _relevant_plot_threads(
    threads: list[dict[str, Any]],
    outline_detail: dict[str, Any],
    *,
    chapter_number: int = 0,
    character_names: list[str] | None = None,
) -> list[dict[str, Any]]:
    if len(threads) <= 8:
        return threads
    text = _outline_text(outline_detail)
    target_ngrams = _extract_ngrams(text)
    names = character_names or []
    selected: list[dict[str, Any]] = []
    seen_ids: set[int] = set()

    def add_thread(item: dict[str, Any]) -> None:
        key = _safe_int(item.get("id")) or id(item)
        if key not in seen_ids:
            seen_ids.add(key)
            selected.append(item)

    # 1. Due / near-due threads (planned_resolve_chapter close to current chapter)
    if chapter_number > 0:
        due = [
            t
            for t in threads
            if (planned := _safe_int(t.get("planned_resolve_chapter"))) > 0
            and chapter_number - 2 <= planned <= chapter_number + 3
        ]
        due.sort(key=lambda t: _safe_int(t.get("planned_resolve_chapter")))
        for item in due[:4]:
            add_thread(item)

        # 2. Recently planted threads (last 5 chapters) keep short-range continuity intact
        recent = [
            t
            for t in threads
            if (first := _safe_int(t.get("first_chapter"))) > 0
            and chapter_number - 5 <= first < chapter_number
        ]
        recent.sort(key=lambda t: (-_safe_int(t.get("first_chapter")), -_safe_int(t.get("id"))))
        for item in recent[:3]:
            add_thread(item)

    # 3. Highest Chinese 2-gram + character relevance score
    scored = sorted(
        threads,
        key=lambda t: (
            -_relevance_score(str(t.get("content") or ""), text, target_ngrams, names),
            -_safe_int(t.get("first_chapter")),
        ),
    )
    for item in scored:
        if len(selected) >= 8:
            break
        add_thread(item)
    return selected[:8]


def _relevant_world_rules(
    rules: list[dict[str, Any]],
    outline_detail: dict[str, Any],
    *,
    character_names: list[str] | None = None,
) -> list[dict[str, Any]]:
    if len(rules) <= 8:
        return rules
    text = _outline_text(outline_detail)
    target_ngrams = _extract_ngrams(text)
    names = character_names or []
    scored = sorted(
        rules,
        key=lambda r: -_relevance_score(
            " ".join(str(r.get(k) or "") for k in ("rule_name", "rule_content", "limitations", "forbidden_changes")),
            text,
            target_ngrams,
            names,
        ),
    )
    return scored[:8]


def _relevant_historical_facts(
    facts: list[dict[str, Any]],
    outline_detail: dict[str, Any],
    *,
    character_names: list[str] | None = None,
    limit: int = 6,
) -> list[dict[str, Any]]:
    if len(facts) <= limit:
        return facts
    text = _outline_text(outline_detail)
    target_ngrams = _extract_ngrams(text)
    names = character_names or []
    # Always keep the 2 most recent facts plus the most relevant facts for this chapter.
    selected: list[dict[str, Any]] = []
    seen: set[int] = set()
    for item in reversed(facts[-2:]):
        key = _safe_int(item.get("id")) or id(item)
        if key not in seen:
            seen.add(key)
            selected.append(item)
    scored = sorted(
        facts,
        key=lambda f: (
            -_relevance_score(
                " ".join(str(f.get(k) or "") for k in ("name", "category", "content", "future_constraint")),
                text,
                target_ngrams,
                names,
            ),
            -_safe_int(f.get("chapter_number")),
        ),
    )
    for item in scored:
        if len(selected) >= limit:
            break
        key = _safe_int(item.get("id")) or id(item)
        if key not in seen:
            seen.add(key)
            selected.append(item)
    return selected[:limit]


def _minimal_memory_pack(bundle: dict[str, Any], outline_detail: dict[str, Any]) -> dict[str, Any]:
    return {
        "selection_rule": "只保留如果不知道这个，本章就会写错的信息。",
        "character_states": [_character_memory_item(item) for item in bundle.get("characters", [])],
        "related_foreshadows": [_thread_memory_item(item) for item in bundle.get("open_plot_threads", [])],
        "world_constraints": [_rule_memory_item(item) for item in bundle.get("world_rules", [])],
        "historical_constraints": [_historical_fact_memory_item(item) for item in bundle.get("historical_facts", [])],
    }


def _character_memory_item(character: dict[str, Any]) -> dict[str, Any]:
    return {
        "name": character.get("name", ""),
        "role": character.get("role", ""),
        "current_goal": character.get("current_goal", ""),
        "current_fear": character.get("current_fear", ""),
        "current_state": character.get("current_state", ""),
        "relationship_stage": character.get("relationship_stage", ""),
        "speaking_style": character.get("speaking_style", ""),
        "locked_rules": character.get("locked_rules", ""),
    }


def _thread_memory_item(thread: dict[str, Any]) -> dict[str, Any]:
    return {
        "first_chapter": thread.get("first_chapter"),
        "content": thread.get("content", ""),
        "status": thread.get("status", ""),
        "planned_resolve_chapter": thread.get("planned_resolve_chapter"),
    }


def _rule_memory_item(rule: dict[str, Any]) -> dict[str, Any]:
    return {
        "rule_name": rule.get("rule_name", ""),
        "rule_content": rule.get("rule_content", ""),
        "limitations": rule.get("limitations", ""),
        "forbidden_changes": rule.get("forbidden_changes", ""),
    }


def _historical_fact_memory_item(fact: dict[str, Any]) -> dict[str, Any]:
    return {
        "chapter_number": fact.get("chapter_number"),
        "category": fact.get("category", ""),
        "content": fact.get("content", ""),
        "future_constraint": fact.get("future_constraint", ""),
    }


def _has_keyword_overlap(left: str, right: str) -> bool:
    left_ngrams = _extract_ngrams(left)
    if not left_ngrams:
        return False
    return bool(left_ngrams & _extract_ngrams(right))


def _latest_items(items: list[dict[str, Any]], limit: int) -> list[dict[str, Any]]:
    if len(items) <= limit:
        return items
    return items[-limit:]


def _compact_timeline_lines(items: Any, limit: int = 6) -> list[str]:
    if not isinstance(items, list):
        return []
    lines: list[str] = []
    # latest_timeline is usually DESC by id; show chronologically for the writer.
    ordered = sorted(
        (item for item in items if isinstance(item, dict) and str(item.get("event") or "").strip()),
        key=lambda row: (_safe_int(row.get("chapter_number")), _safe_int(row.get("id"))),
    )[-limit:]
    for item in ordered:
        ch = _safe_int(item.get("chapter_number"))
        st = str(item.get("story_time") or "").strip()
        ev = str(item.get("event") or "").strip()[:120]
        prefix = f"第{ch}章" if ch else "前文"
        lines.append(f"{prefix}({st})：{ev}" if st else f"{prefix}：{ev}")
    return lines


def _compact_story_flow(summaries: Any, limit: int = 3) -> list[dict[str, Any]]:
    if not isinstance(summaries, list):
        return []
    result: list[dict[str, Any]] = []
    for item in summaries[-limit:]:
        if not isinstance(item, dict):
            continue
        summary = str(item.get("summary") or "").strip()
        if not summary:
            continue
        result.append(
            _drop_empty(
                {
                    "chapter_number": item.get("chapter_number"),
                    "title": item.get("title"),
                    "summary": summary[:360],
                    "ending_hook": str(item.get("ending_hook") or "").strip()[:160],
                }
            )
        )
    return result


def _agent_context(context: dict[str, Any], *, task: str) -> dict[str, Any]:
    chapter = context.get("chapter") if isinstance(context.get("chapter"), dict) else {}
    memory_pack = context.get("minimal_memory_pack")
    if not isinstance(memory_pack, dict):
        memory_pack = {}
    task_sheet = _compact_task_sheet(chapter.get("outline_detail"))
    scene_handoff = _compact_scene_handoff(context)
    if scene_handoff:
        if scene_handoff.get("last_event"):
            task_sheet["previous_anchor"] = scene_handoff["last_event"]
        runtime_debt = scene_handoff.get("unfinished_action") or scene_handoff.get("first_event")
        if runtime_debt:
            task_sheet["continuity_debt"] = runtime_debt
        task_sheet["continuity_source"] = "上一章已保存正文与接力棒"
    is_direct = str(scene_handoff.get("mode") or "direct").strip().lower() == "direct"
    result: dict[str, Any] = {
        "work": _pick(context.get("work"), _work_keys(task)),
        "chapter": _pick(
            chapter,
            [
                "id",
                "chapter_number",
                "title",
            ],
        ),
        "story_plan": task_sheet,
        "book_bible": _compact_book_bible(context.get("book_bible")),
        "genre_contract": compact_genre_contract(
            context.get("genre_contract") or context.get("book_contract", {})
        ),
        "chapter_word_target": context.get("chapter_word_target", {}),
        "minimal_memory_pack": memory_pack,
        "recent_story_flow": _compact_story_flow(context.get("recent_three_chapter_summaries"), limit=3),
        "recent_timeline": _compact_timeline_lines(context.get("latest_timeline"), limit=6),
        "scene_handoff": scene_handoff,
        "chapter_notes": _compact_notes(context.get("chapter_notes")),
        "history_specialist": _history_specialist_for_task(context.get("history_specialist"), task),
        "style_guard": _compact_style_guard(context, direct_continuity=is_direct),
    }
    if task == "reviewer":
        for key in ["book_bible", "chapter_word_target", "style_guard", "recent_story_flow", "recent_timeline"]:
            result.pop(key, None)
        result["minimal_memory_pack"] = {
            "selection_rule": "只保留如果不知道这个，本章就会写错的信息。",
            "historical_constraints": _compact_reviewer_history(
                memory_pack.get("historical_constraints")
            ),
        }
        result["recent_title_ledger"] = _compact_title_ledger(
            context.get("recent_title_ledger")
        )
        result.update(
            {
                "previous_chapter": _previous_chapter(context.get("previous_chapter")),
                "characters": _compact_items(context.get("characters"), _character_keys(), 8),
                "world_rules": _compact_items(context.get("world_rules"), _world_rule_keys(), 8),
                "open_plot_threads": _compact_items(context.get("open_plot_threads"), _thread_keys(), 8),
                "recent_three_chapter_summaries": _compact_recent_summaries(
                    context.get("recent_three_chapter_summaries")
                ),
                "repeat_risk_warnings": context.get("repeat_risk_warnings", []),
                "local_quality_report": context.get("local_quality_report", {}),
            }
        )
    elif task == "reviser":
        result.pop("recent_timeline", None)
    elif task == "memory":
        result["minimal_memory_pack"] = _memory_agent_pack(memory_pack)
        for key in ["book_bible", "genre_contract", "chapter_word_target", "style_guard", "recent_story_flow"]:
            result.pop(key, None)
    return _drop_empty(result)


def _memory_agent_pack(memory_pack: dict[str, Any]) -> dict[str, Any]:
    return _drop_empty(
        {
            "character_states": [
                _pick(item, ["name", "current_goal", "current_state", "relationship_stage"])
                for item in memory_pack.get("character_states", [])
                if isinstance(item, dict)
            ],
            "related_foreshadows": [
                _pick(item, ["content", "status", "planned_resolve_chapter"])
                for item in memory_pack.get("related_foreshadows", [])
                if isinstance(item, dict)
            ],
            "world_constraints": [
                _pick(item, ["rule_name", "limitations", "forbidden_changes"])
                for item in memory_pack.get("world_constraints", [])
                if isinstance(item, dict)
            ],
            "historical_constraints": [
                _pick(item, ["content", "future_constraint"])
                for item in memory_pack.get("historical_constraints", [])
                if isinstance(item, dict)
            ],
        }
    )


def _work_keys(task: str) -> list[str]:
    keys = [
        "title",
        "genre",
        "platform",
        "target_words",
        "style",
        "reader_profile",
        "locked_facts",
    ]
    if task == "memory":
        return ["title", "genre", "summary"]
    if task == "reviser":
        return ["title", "genre", "platform", "style"]
    return keys


def _compact_book_bible(value: Any) -> dict[str, Any]:
    return _pick(
        value,
        [
            "core_reading_promise",
            "primary_genre",
            "secondary_genres",
            "emotional_tone",
            "narrative_driver",
            "protagonist_end_goal",
            "long_form_engine",
            "must_keep_rules",
            "forbidden_drift",
            "voice_profile",
            "paragraph_rhythm",
            "dialogue_principles",
        ],
    )


def _compact_task_sheet(value: Any) -> dict[str, Any]:
    detail = value if isinstance(value, dict) else {}
    # Streamlined non-overlapping fields (removes duplicate legacy aliases).
    task = _pick(
        detail,
        [
            "sequence_id",
            "sequence_goal",
            "sequence_position",
            "continuity_mode",
            "allowed_shift",
            "shift_reason",
            "continuity_debt",
            "previous_anchor",
            "forbidden_opening",
            "chapter_goal",
            "chapter_core_change",
            "title_anchor",
            "conflict",
            "main_scene",
            "chapter_payoff",
            "emotional_turn",
            "cut_reason",
            "ending_external_anchor",
            "next_opening_action",
            "forbidden",
        ],
    )
    task["scene_cards"] = _compact_scene_cards(detail.get("scene_cards"))
    if not task["scene_cards"]:
        outline = str(detail.get("outline") or "").strip()
        if outline:
            task["outline"] = outline
    return _drop_empty(task)


def _compact_scene_cards(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []
    keys = ["scene_goal", "obstacle", "information_gain", "emotional_shift", "scene_exit"]
    return [_pick(item, keys) for item in value if isinstance(item, dict) and _pick(item, keys)][:6]


def _compact_scene_handoff(context: dict[str, Any]) -> dict[str, Any]:
    bridge = context.get("chapter_bridge_pack")
    if not isinstance(bridge, dict):
        bridge = {}
    execution = context.get("chapter_execution_card")
    if not isinstance(execution, dict):
        execution = {}
    detail = context.get("chapter")
    detail = detail.get("outline_detail") if isinstance(detail, dict) else {}
    if not isinstance(detail, dict):
        detail = {}
    allowed_shift = bool(bridge.get("allowed_shift") or detail.get("allowed_shift"))
    mode = str(detail.get("continuity_mode") or ("shift" if allowed_shift else "direct")).strip()
    return _drop_empty(
        {
            "source_chapter": bridge.get("source_chapter"),
            "scene_id": detail.get("scene_id") or detail.get("sequence_id"),
            "mode": mode,
            "previous_text": bridge.get("previous_tail_excerpt"),
            "last_event": bridge.get("last_visible_beat") or execution.get("last_visible_beat"),
            "unfinished_action": bridge.get("unresolved_pressure"),
            "first_event": bridge.get("required_next_beat") or execution.get("first_screen_task"),
            "active_people": detail.get("characters_present"),
            "location": detail.get("main_scene"),
            "shift_reason": bridge.get("shift_reason") or detail.get("shift_reason"),
            "outline_drift_note": bridge.get("outline_drift_note"),
        }
    )


def _compact_notes(value: Any) -> list[dict[str, Any]]:
    return _compact_items(value, ["note_type", "content", "created_at"], 6)


def _compact_style_guard(context: dict[str, Any], *, direct_continuity: bool = True) -> dict[str, Any]:
    opening = context.get("opening_variation_policy")
    ending = context.get("ending_variation_policy")
    # In direct continuation mode, never let surface-anchor variation bans force
    # the writer to artificially break away from the ongoing previous scene.
    opening_keys = (
        ["repeated_syntax_shapes"]
        if direct_continuity
        else [
            "instruction",
            "repeated_opening_mode",
            "repeated_surface_anchors",
            "repeated_opening_engine",
            "repeated_syntax_shapes",
        ]
    )
    opening_guard = _pick(opening, opening_keys)
    if direct_continuity and opening_guard:
        opening_guard["instruction"] = "承接优先：直接从上一章最后一刻延续，仅避开重复句式形状。"
    return _drop_empty(
        {
            "opening": opening_guard,
            "ending": _pick(
                ending,
                [
                    "instruction",
                    "repeated_anchor_type",
                    "repeated_concrete_anchors",
                    "repeated_dash_ending",
                    "repeated_contrast_ending",
                ],
            ),
        }
    )


def _character_keys() -> list[str]:
    return [
        "name",
        "role",
        "personality",
        "goal",
        "current_goal",
        "current_fear",
        "current_state",
        "relationship",
        "relationship_stage",
        "speaking_style",
        "locked_rules",
    ]


def _world_rule_keys() -> list[str]:
    return ["rule_name", "rule_content", "limitations", "forbidden_changes"]


def _thread_keys() -> list[str]:
    return ["first_chapter", "content", "status", "planned_resolve_chapter", "actual_resolve_chapter"]


def _previous_chapter(value: Any) -> dict[str, Any]:
    data = _pick(
        value,
        [
            "chapter_number",
            "title",
            "summary",
            "ending_hook",
        ],
    )
    tail = str((value or {}).get("tail") or "").strip() if isinstance(value, dict) else ""
    if tail:
        data["tail_for_seam"] = tail[-400:]
    return data


def _compact_recent_summaries(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []
    result: list[dict[str, Any]] = []
    for item in value[-2:]:
        if not isinstance(item, dict):
            continue
        result.append(
            _drop_empty(
                {
                    "chapter_number": item.get("chapter_number"),
                    "title": item.get("title"),
                    "summary": str(item.get("summary") or "")[:600],
                    "ending_hook": str(item.get("ending_hook") or "")[:240],
                    "handoff": str(item.get("handoff") or "")[:240],
                }
            )
        )
    return result


def _compact_reviewer_history(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []
    return [
        _pick(item, ["content", "future_constraint"])
        for item in value[-8:]
        if isinstance(item, dict) and _pick(item, ["content", "future_constraint"])
    ]


def _compact_title_ledger(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []
    return [
        _pick(item, ["chapter_number", "title"])
        for item in value[-8:]
        if isinstance(item, dict) and _pick(item, ["chapter_number", "title"])
    ]


def _history_specialist_for_task(value: Any, task: str) -> dict[str, Any]:
    if not isinstance(value, dict) or not value.get("enabled"):
        return {"enabled": False}
    fact_limit = {"reviewer": 12, "reviser": 8, "memory": 5}.get(task, 12)
    return _drop_empty(
        {
            "enabled": True,
            "trigger_rule": value.get("trigger_rule", ""),
            "profile": _selected_history_profile(value.get("profile")),
            "facts": [] if task in {"writer", "reviewer", "reviser", "memory"} else _latest_items(value.get("facts") or [], fact_limit),
        }
    )


def _selected_history_profile(value: Any) -> dict[str, Any]:
    return _pick(
        value,
        [
            "dynasty",
            "period",
            "year_range",
            "current_ruler",
            "official_system",
            "central_official_system",
            "local_administration",
            "noble_titles",
            "exam_system",
            "military_system",
            "military_ranks",
            "weapons",
            "social_order",
            "daily_life",
            "currency",
            "measurements",
            "geo_notes",
            "travel_speed",
            "communication_speed",
            "language_style",
            "address_terms",
            "taboo_words",
            "allowed_fiction",
            "fiction_boundary",
            "locked_facts",
        ],
    )


def _compact_items(value: Any, keys: list[str], limit: int) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []
    result = [_pick(item, keys) for item in value if isinstance(item, dict)]
    return [item for item in result if item][:limit]


def _pick(value: Any, keys: list[str]) -> dict[str, Any]:
    if not isinstance(value, dict):
        return {}
    return _drop_empty({key: value.get(key) for key in keys if key in value})


def _drop_empty(value: dict[str, Any]) -> dict[str, Any]:
    return {
        key: item
        for key, item in value.items()
        if item not in (None, "", [], {})
    }
