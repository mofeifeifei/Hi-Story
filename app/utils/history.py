from __future__ import annotations

from typing import Any

from app.utils.config import load_prompt


HISTORICAL_KEYWORDS = [
    "历史",
    "朝堂",
    "权谋",
    "古代",
    "古言",
    "宫廷",
    "科举",
    "王朝",
    "唐朝",
    "宋朝",
    "元朝",
    "明朝",
    "清朝",
    "秦朝",
    "汉朝",
    "三国",
    "魏晋",
    "南北朝",
    "隋唐",
]

HISTORICAL_PROFILE_FIELDS = [
    "dynasty",
    "period",
    "year_range",
    "current_ruler",
    "historical_stage",
    "political_context",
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
    "source_notes",
]


def is_historical_inputs(inputs: dict[str, Any]) -> bool:
    if not isinstance(inputs, dict):
        return False
    profile = inputs.get("historical_profile")
    if isinstance(profile, dict) and any(str(value or "").strip() for value in profile.values()):
        return True
    if inputs.get("history_specialist_enabled") is True:
        return True
    genre = str(inputs.get("genre") or "").strip()
    if any(f"不要{keyword}" in genre or f"非{keyword}" in genre for keyword in HISTORICAL_KEYWORDS):
        return False
    if _contains_historical_keyword(genre):
        return True
    setting = " ".join(str(inputs.get(key) or "") for key in ("idea", "world_setting", "locked_facts"))
    dynasties = ["唐朝", "宋朝", "元朝", "明朝", "清朝", "秦朝", "汉朝", "三国", "魏晋", "南北朝", "隋唐"]
    return any(dynasty in setting for dynasty in dynasties)


def is_historical_bundle(bundle: dict[str, Any]) -> bool:
    profile = bundle.get("historical_profile")
    if isinstance(profile, dict) and any(str(profile.get(key) or "").strip() for key in HISTORICAL_PROFILE_FIELDS):
        return True
    facts = bundle.get("historical_facts")
    if isinstance(facts, list) and any(isinstance(item, dict) and str(item.get("content") or "").strip() for item in facts):
        return True
    work = bundle.get("work") if isinstance(bundle.get("work"), dict) else {}
    if is_historical_inputs(work):
        return True
    contract = bundle.get("book_contract") if isinstance(bundle.get("book_contract"), dict) else {}
    return is_historical_inputs({"genre": contract.get("genre_core", "")})


def historical_context_for_bundle(bundle: dict[str, Any]) -> dict[str, Any]:
    if not is_historical_bundle(bundle):
        return {"enabled": False}
    profile = compact_historical_profile(bundle.get("historical_profile") or {})
    facts = _compact_historical_facts(bundle.get("historical_facts") or [])
    return {
        "enabled": True,
        "trigger_rule": "作品题材或设定明确启用了历史写作约束。",
        "profile": profile,
        "facts": facts,
        "compact_context": _join_history_context(profile, facts),
    }


def compact_historical_profile(profile: Any) -> dict[str, str]:
    if not isinstance(profile, dict):
        return {key: "" for key in HISTORICAL_PROFILE_FIELDS}
    return {
        key: str(profile.get(key) or "").strip()
        for key in HISTORICAL_PROFILE_FIELDS
    }


def default_historical_profile(inputs: dict[str, Any], plan: dict[str, Any] | None = None) -> dict[str, str]:
    plan = plan or {}
    text = _collect_text({"inputs": inputs, "plan": plan})
    dynasty = _first_matching_keyword(text, ["唐朝", "宋朝", "元朝", "明朝", "清朝", "秦朝", "汉朝", "三国", "魏晋", "南北朝", "隋唐"])
    return {
        "dynasty": dynasty,
        "period": "",
        "year_range": "",
        "current_ruler": "",
        "historical_stage": "",
        "political_context": "",
        "official_system": "",
        "central_official_system": "",
        "local_administration": "",
        "noble_titles": "",
        "exam_system": "",
        "military_system": "",
        "military_ranks": "",
        "weapons": "",
        "social_order": "",
        "daily_life": "",
        "currency": "",
        "measurements": "",
        "geo_notes": "",
        "travel_speed": "",
        "communication_speed": "",
        "language_style": "",
        "address_terms": "",
        "taboo_words": "",
        "allowed_fiction": "未明确锁定的角色和支线可以虚构；真实历史人物、制度和重大事件如需改动，必须在锁定设定或用户批注中说明。",
        "fiction_boundary": "",
        "locked_facts": "",
        "source_notes": "由明确题材或时代设定创建，请后续补充具体朝代、年号、制度和资料依据。",
    }


def format_historical_profile(profile: dict[str, Any]) -> str:
    labels = [
        ("朝代", "dynasty"),
        ("具体时期", "period"),
        ("年份范围", "year_range"),
        ("当前君主/政权", "current_ruler"),
        ("历史阶段", "historical_stage"),
        ("政局背景", "political_context"),
        ("官制/爵位/行政", "official_system"),
        ("中央官制", "central_official_system"),
        ("地方行政", "local_administration"),
        ("爵位体系", "noble_titles"),
        ("科举/选官", "exam_system"),
        ("军制/兵制", "military_system"),
        ("军阶/军令", "military_ranks"),
        ("武器装备", "weapons"),
        ("阶层/宗族/礼法", "social_order"),
        ("衣食住行", "daily_life"),
        ("货币", "currency"),
        ("度量衡", "measurements"),
        ("地理与古今地名", "geo_notes"),
        ("交通速度", "travel_speed"),
        ("通信速度", "communication_speed"),
        ("称谓和语言风格", "language_style"),
        ("称谓规则", "address_terms"),
        ("作者明确禁用词", "taboo_words"),
        ("允许虚构范围", "allowed_fiction"),
        ("虚构边界", "fiction_boundary"),
        ("不可改历史事实", "locked_facts"),
        ("资料备注", "source_notes"),
    ]
    lines = []
    for label, key in labels:
        value = str(profile.get(key) or "").strip()
        if value:
            lines.append(f"{label}：{value}")
    return "\n".join(lines) if lines else "历史设定卡尚未补充，请仅按用户已给出的时代背景约束写作。"


def _compact_historical_facts(facts: Any) -> list[dict[str, str]]:
    if not isinstance(facts, list):
        return []
    compacted: list[dict[str, str]] = []
    for item in facts[-30:]:
        if not isinstance(item, dict):
            continue
        content = str(item.get("content") or "").strip()
        if not content:
            continue
        compacted.append(
            {
                "chapter_number": str(item.get("chapter_number") or "").strip(),
                "category": str(item.get("category") or "").strip(),
                "name": str(item.get("name") or "").strip(),
                "content": content,
                "certainty": str(item.get("certainty") or "").strip(),
                "fictionalized": str(item.get("fictionalized") or "").strip(),
                "future_constraint": str(item.get("future_constraint") or "").strip(),
            }
        )
    return compacted


def _join_history_context(profile: dict[str, Any], facts: list[dict[str, str]]) -> str:
    parts = [format_historical_profile(profile)]
    if facts:
        lines = ["【已落地历史事实】"]
        for item in facts:
            prefix = f"第{item['chapter_number']}章" if item.get("chapter_number") else "前文"
            category = f" / {item['category']}" if item.get("category") else ""
            name = f" / {item['name']}" if item.get("name") else ""
            certainty = f" / {item['certainty']}" if item.get("certainty") else ""
            constraint = f"；后续约束：{item['future_constraint']}" if item.get("future_constraint") else ""
            lines.append(f"- {prefix}{category}{name}{certainty}：{item['content']}{constraint}")
        parts.append("\n".join(lines))
    return "\n\n".join(part for part in parts if part)


def history_prompt_section(context: dict[str, Any], *, task: str = "writer") -> str:
    specialist = context.get("history_specialist")
    if not isinstance(specialist, dict) or not specialist.get("enabled"):
        return ""
    task = str(task or "writer").strip().lower()
    profile_text = _history_text_for_task(specialist, task)
    if task in {"planner", "outline", "chapter_outlines"}:
        # Inject only concise planning constraints + profile (avoid pasting full writer/reviewer/memory sections).
        return (
            "【历史策划边界】\n"
            "- 真实历史、锁定设定与指定年代优先于戏剧反转；架空仅限未锁定边界。\n"
            "- 人物行动须受身份、官制、军制、礼法与交通通信速度限制。\n\n"
            "【当前作品历史设定卡】\n"
            f"{profile_text}\n"
        )
    if task == "reviewer":
        return (
            "【历史审稿要点】\n"
            "- 只按历史设定卡和已锁定事实检查时代、制度、称谓与交通通信。\n"
            "- 检查真实历史人物、重大事件和锁定历史事实是否被擅自改动。\n"
            "- 只指出会影响可信度的问题，不要要求牺牲剧情张力。当前章节相关事实在 historical_constraints 中。\n"
        )
    if task == "reviser":
        return (
            "【历史修订边界】\n"
            "- 修订语言和细节时，不得改动锁定历史事实、官职称谓、制度规则和时代背景。\n"
            "- 如需修正历史违和词，只替换表达，不重启剧情。当前章节相关事实在 historical_constraints 中。\n"
        )
    if task == "memory":
        return (
            "【历史记忆要求】\n"
            "- 只记录本章新增或改变后续写作的历史事实、官职、地名、制度约束。\n"
            "- 不要复述完整历史设定卡。\n"
        )
    if task == "writer":
        return (
            "【历史写作边界】\n"
            "- 当前章节需要的历史事实已在上下文的 historical_constraints 中，只使用其中相关内容。\n"
            "- 只遵守明确写入设定卡的时代限制；未锁定的支线可为剧情服务。\n"
        )
    return (
        "【历史写作约束】\n"
        "- 保持朝代、年号、官制、军制、礼法、衣食住行和称谓可信。\n"
        "- 只将设定卡明确锁定的时代事实和禁用词作为硬边界；其余内容结合具体年代与场景判断。\n"
        "- 可以戏剧化处理未锁定支线，但不能擅自改动锁定历史事实。\n\n"
        "【当前作品历史设定卡】\n"
        f"{profile_text}\n"
    )


def _contains_historical_keyword(text: str) -> bool:
    return any(keyword in text for keyword in HISTORICAL_KEYWORDS)


def _first_matching_keyword(text: str, keywords: list[str]) -> str:
    for keyword in keywords:
        if keyword in text:
            return keyword
    return ""


def _collect_text(value: Any) -> str:
    parts: list[str] = []
    if isinstance(value, dict):
        for item in value.values():
            parts.append(_collect_text(item))
    elif isinstance(value, list):
        for item in value:
            parts.append(_collect_text(item))
    elif value not in (None, ""):
        parts.append(str(value))
    return "\n".join(part for part in parts if part)


def _history_text_for_task(specialist: dict[str, Any], task: str) -> str:
    if task in {"writer", "planner", "outline", "chapter_outlines"}:
        return specialist.get("compact_context") or format_historical_profile(specialist.get("profile") or {})
    profile = specialist.get("profile") or {}
    facts = specialist.get("facts") or []
    if task == "reviewer":
        return _join_history_context(profile, facts[-12:])
    if task == "reviser":
        return _join_history_context(_selected_profile_fields(profile), facts[-8:])
    return format_historical_profile(_selected_profile_fields(profile))


def _selected_profile_fields(profile: dict[str, Any]) -> dict[str, str]:
    keys = [
        "dynasty",
        "period",
        "year_range",
        "current_ruler",
        "official_system",
        "military_system",
        "social_order",
        "geo_notes",
        "travel_speed",
        "communication_speed",
        "language_style",
        "address_terms",
        "taboo_words",
        "allowed_fiction",
        "fiction_boundary",
        "locked_facts",
    ]
    return {key: str(profile.get(key) or "").strip() for key in keys}
