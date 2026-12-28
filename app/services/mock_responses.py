from __future__ import annotations

import hashlib
import json
import re
from typing import Any

from app.utils.history import default_historical_profile, is_historical_inputs


def build_mock_response(
    agent_name: str,
    user_prompt: str,
    *,
    json_mode: bool,
    hint: dict[str, Any],
) -> str:
    seed = _seed(user_prompt)
    if agent_name == "planner":
        task = hint.get("task", "")
        if task == "work_plan":
            return json.dumps(_mock_work_plan(user_prompt), ensure_ascii=False, indent=2)
        if task == "outline":
            return json.dumps(_mock_outline(user_prompt), ensure_ascii=False, indent=2)
        if task == "chapter_outlines":
            count = int(hint.get("count", 1))
            start = int(hint.get("start_chapter", 1))
            volume_number = int(hint.get("volume_number") or 0)
            return json.dumps(
                _mock_chapter_outlines(user_prompt, start, count, volume_number),
                ensure_ascii=False,
                indent=2,
            )

    if agent_name == "writer":
        chapter_number = int(hint.get("chapter_number", 1))
        title = hint.get("title") or f"第{chapter_number}章"
        return _mock_chapter_text(user_prompt, chapter_number, title, seed)

    if agent_name == "reviewer":
        return json.dumps(_mock_review(hint), ensure_ascii=False, indent=2)

    if agent_name == "reviser":
        return _mock_revision(hint)

    if agent_name == "memory":
        chapter_number = int(hint.get("chapter_number", 1))
        return json.dumps(_mock_memory(user_prompt, chapter_number), ensure_ascii=False, indent=2)

    return "{}" if json_mode else "Mock response"


def _seed(text: str) -> int:
    return int(hashlib.md5(text.encode("utf-8")).hexdigest()[:8], 16)


def _extract_label(user_prompt: str, label: str, fallback: str = "") -> str:
    pattern = rf"{re.escape(label)}[:：]\s*(.+)"
    match = re.search(pattern, user_prompt)
    if not match:
        return fallback
    return match.group(1).splitlines()[0].strip().strip('"')


def _extract_first_json(user_prompt: str) -> dict[str, Any]:
    starts = [idx for idx in (user_prompt.find("{"), user_prompt.find("[")) if idx != -1]
    if not starts:
        return {}
    decoder = json.JSONDecoder()
    for start in sorted(starts):
        try:
            value, _ = decoder.raw_decode(user_prompt[start:])
        except json.JSONDecodeError:
            continue
        return value if isinstance(value, dict) else {}
    return {}


def _first_text(*values: Any, fallback: str = "") -> str:
    for value in values:
        if isinstance(value, str) and value.strip():
            return value.strip()
    return fallback


def _short_text(value: str, fallback: str, *, limit: int = 18) -> str:
    cleaned = re.sub(r"\s+", "", value or "")
    cleaned = re.sub(r"[^\w\u4e00-\u9fff]+", "", cleaned)
    return cleaned[:limit] or fallback


def _mock_profile(user_prompt: str) -> dict[str, str]:
    data = _extract_first_json(user_prompt)
    work = data.get("work") if isinstance(data.get("work"), dict) else {}
    chapter = data.get("chapter") if isinstance(data.get("chapter"), dict) else {}
    characters = data.get("characters") if isinstance(data.get("characters"), list) else []
    first_character = characters[0] if characters and isinstance(characters[0], dict) else {}
    second_character = characters[1] if len(characters) > 1 and isinstance(characters[1], dict) else {}

    title = _first_text(work.get("title"), _extract_label(user_prompt, "作品名称"), fallback="未命名作品")
    idea = _first_text(
        work.get("idea"),
        _extract_label(user_prompt, "一句话创意"),
        fallback="主角被卷入一条长期主线，并必须在选择与代价之间推进目标。",
    )
    genre = _first_text(work.get("genre"), _extract_label(user_prompt, "题材"), fallback="长篇小说")
    platform = _first_text(work.get("platform"), _extract_label(user_prompt, "目标平台"), fallback="目标平台")
    protagonist = _first_text(first_character.get("name"), fallback="主角")
    partner = _first_text(second_character.get("name"), fallback="重要同伴")
    rule = "核心规则"
    if isinstance(data.get("world_rules"), list) and data["world_rules"]:
        first_rule = data["world_rules"][0]
        if isinstance(first_rule, dict):
            rule = _first_text(first_rule.get("rule_name"), fallback=rule)
    return {
        "title": title,
        "idea": idea,
        "genre": genre,
        "platform": platform,
        "protagonist": protagonist,
        "partner": partner,
        "obstacle": "阶段阻力",
        "rule": rule,
        "chapter_title": _first_text(chapter.get("title"), fallback=""),
    }


def _mock_title_candidates(title: str, idea: str, genre: str) -> list[str]:
    base = _short_text(title, "未命名作品") if title != "未命名作品" else _short_text(idea, "未命名长篇", limit=10)
    genre_key = _short_text(genre, "长篇", limit=6)
    return list(dict.fromkeys(item for item in (base, f"{base}纪事", f"{genre_key}主线") if item))


def _mock_work_plan(user_prompt: str) -> dict[str, Any]:
    profile = _mock_profile(user_prompt)
    idea, genre_text, platform_text, title = profile["idea"], profile["genre"], profile["platform"], profile["title"]
    historical_profile = (
        default_historical_profile({"idea": idea, "genre": genre_text, "prompt": user_prompt})
        if is_historical_inputs({"idea": idea, "genre": genre_text, "prompt": user_prompt})
        else {}
    )
    return {
        "book_bible": {
            "core_reading_promise": f"围绕“{idea}”持续兑现读者期待，每一阶段都给出明确目标、阻力、代价和新信息。",
            "primary_genre": genre_text,
            "secondary_genres": ["人物成长", "关系推进", "长篇连载"],
            "emotional_tone": "节奏清晰、情绪递进、冲突有代价",
            "narrative_driver": "阶段目标、人物选择、关系变化、伏笔回收和更大的主线问题共同驱动追读。",
            "protagonist_end_goal": "完成核心目标，同时付清前期选择带来的代价，并改变自己与关键关系的状态。",
            "long_form_engine": "每卷提出新的阶段问题，每章提供可见进展和结尾接力棒，避免原地打转。",
            "must_keep_rules": ["重要设定必须前后一致", "关键胜利必须付出代价", "伏笔必须有计划地回收"],
            "forbidden_drift": ["禁止把主角写成无代价万能解法", "禁止跳过关键冲突直接给结果"],
            "ending_direction": "结局回收主线问题、人物成长和关键伏笔，保留与题材相符的余味。",
        },
        "book_contract": {
            "genre_core": genre_text,
            "reader_promise": f"读者期待主角围绕“{idea}”持续破局，并看到每章都有可见推进。",
            "conflict_engine": "阶段目标、外部阻力、信息差、关系试探和选择代价。",
            "chapter_payoff": "每章至少给出一个事件推进、信息增量、关系变化、胜负变化或新问题。",
            "opening_preference": "优先从上一章未完动作、对白、证据、威胁或现场异常直接切入。",
            "avoid": "避免泛氛围开头、空泛章末和无代价万能解法。",
        },
        "title_candidates": _mock_title_candidates(title, idea, genre_text),
        "summary": f"{idea}。在{genre_text}框架下，主角从一个具体问题切入，逐步卷入更大的长期主线，并在选择、关系和代价中完成成长。",
        "core_selling_points": [
            "每章都有明确目标、阻力和信息增量，方便测试连载流程",
            f"节奏适配{platform_text}读者：开篇进入事件，章末自然衔接",
            "人物关系和主线伏笔同步推进，避免只有事件没有变化",
        ],
        "target_readers": [f"喜欢{genre_text}的读者", "喜欢长篇主线和人物成长的读者"],
        "protagonist": {
            "name": "主角",
            "role": "主角",
            "personality": "目标感强，面对压力时会先寻找可执行路径",
            "goal": "解决当前主线问题，并弄清背后更大的原因",
            "secret": "曾经做过一次影响后续选择的错误判断",
            "speaking_style": "表达直接，遇到关键问题会追问到底",
            "relationship": "与重要同伴从试探合作逐步走向互相信任",
            "locked_rules": "不能无代价解决所有问题，必须受世界观和人物能力边界限制",
        },
        "supporting_characters": [
            {
                "name": "重要同伴",
                "role": "主角的阶段盟友",
                "personality": "理性谨慎，重视事实和结果",
                "goal": "确认主角的判断是否值得继续投入",
                "secret": "与主线问题存在尚未公开的旧关联",
                "speaking_style": "先指出风险，再给出可执行建议",
                "relationship": "从互相试探走向有限信任",
                "locked_rules": "不会无条件配合主角，必须看到行动价值",
            }
        ],
        "villains": [
            {
                "name": "阶段阻力",
                "role": "阶段反派或外部压力",
                "personality": "善于利用信息差和规则漏洞",
                "goal": "阻止主角接近阶段目标",
                "secret": "背后还有更深层的主线动机",
                "speaking_style": "回避正面答案，用条件和代价施压",
                "relationship": "与第一卷核心冲突相关",
                "locked_rules": "不能过早暴露最终动机",
            }
        ],
        "world_rules": [
            {
                "rule_name": "核心规则",
                "rule_content": "主角推进目标时必须遵守当前题材和世界观建立的限制。",
                "limitations": "线索、资源或能力只能提供阶段性帮助，不能替代选择、行动和代价。",
                "forbidden_changes": "不能临时新增万能设定解决冲突，不能推翻已锁定设定。",
            }
        ],
        "main_goal": "让主角从当前创意中的核心问题出发，逐步逼近主线真相或最终目标。",
        "first_volume_direction": "第一卷建立世界观规则、核心关系和阶段目标，在卷末确认更大的主线问题仍未解决。",
        "historical_profile": historical_profile,
    }


def _mock_outline(user_prompt: str) -> dict[str, Any]:
    profile = _mock_profile(user_prompt)
    protagonist, partner, obstacle, idea = (
        profile["protagonist"],
        profile["partner"],
        profile["obstacle"],
        profile["idea"],
    )
    return {
        "full_outline": (
            f"第一阶段从“{idea}”切入，{protagonist}先面对一个可以立刻行动的问题。这个阶段重点建立世界观规则、主角的能力边界，以及读者最需要追下去的主线疑问。\n\n"
            f"第二阶段扩大冲突范围，{partner}与{protagonist}形成有限合作，但双方目标并不完全一致。新证据证明早期判断不完整，迫使主角付出更具体的代价。\n\n"
            f"第三阶段让{obstacle}主动反击，前期伏笔开始回收，同时暴露主角过去选择的后果。主角必须在短期胜利和长期目标之间做选择。\n\n"
            "第四阶段收束主线问题，关键伏笔被重新解释，人物成长完成最终转折，依靠已经建立的规则、关系和代价完成最终解决。"
        ),
        "volume_outline": [
            {
                "volume_number": 1,
                "title": "主线启动",
                "target_chapters": 10,
                "min_chapters": 6,
                "soft_max_chapters": 12,
                "hard_max_chapters": 15,
                "entry_condition": "主角被迫进入核心事件，明确第一阶段行动目标。",
                "exit_condition": "第一阶段追读问题获得阶段进展，并确认更大的主线问题存在。",
                "required_milestones": ["主角被迫进入事件", "重要同伴提出条件", "第一条线索被证伪"],
                "goal": "建立核心设定、人物目标和第一阶段追读问题。",
                "main_conflict": f"{protagonist}必须在信息不足和资源有限的情况下完成第一次关键推进。",
                "turning_points": ["主角被迫进入事件", "重要同伴提出条件", "第一条线索被证伪", "阶段阻力主动施压"],
                "ending": "阶段目标取得进展，但更大的主线问题被确认存在。",
            },
            {
                "volume_number": 2,
                "title": "冲突扩张",
                "target_chapters": 12,
                "min_chapters": 8,
                "soft_max_chapters": 15,
                "hard_max_chapters": 18,
                "entry_condition": "主角确认第一阶段问题背后存在更大的结构性阻力。",
                "exit_condition": "隐藏规则第一次显形，主角以代价换到进入下一阶段的关键机会。",
                "required_milestones": ["早期判断出现偏差", "同伴关系短暂破裂", "隐藏规则第一次显形"],
                "goal": "扩大舞台，揭示早期线索背后的真实结构。",
                "main_conflict": f"{protagonist}想继续推进，{obstacle}则利用规则漏洞制造误导。",
                "turning_points": ["早期判断出现偏差", "同伴关系短暂破裂", "隐藏规则第一次显形", "主角以代价换到关键机会"],
                "ending": "主角确认单点事件背后还有持续运转的主线。",
            },
        ],
    }


def _mock_chapter_outlines(user_prompt: str, start: int, count: int, volume_number: int = 0) -> dict[str, Any]:
    profile = _mock_profile(user_prompt)
    protagonist, partner, obstacle = profile["protagonist"], profile["partner"], profile["obstacle"]
    base_titles = ["新的缺口", "被打断的计划", "不一致的证词", "临时同盟", "必须支付的代价"]
    goals = [
        f"让{protagonist}确认当前阶段的第一个可执行目标，并建立限制条件。",
        "让原定计划被外部压力打断，迫使主角调整行动路径。",
        "用互相冲突的信息制造判断压力，推动主角重新审视早期结论。",
        f"让{partner}以条件交换方式参与行动，关系从试探进入有限合作。",
        "让主角用一个具体代价换取关键进展，并把下一章问题抬高。",
    ]
    conflicts = [
        f"{protagonist}掌握的信息不足以直接证明判断，只能先找到可落地的行动切口。",
        f"{obstacle}提前封住一条路线，主角必须在时间压力下寻找替代证据或资源。",
        "新的信息指向错误目标，主角需要分辨误导和真正的信息增量。",
        f"{partner}愿意帮忙，但要求主角公开一部分动机或承担一个风险。",
        "关键机会即将消失，主角必须在保全自己和推进主线之间做选择。",
    ]
    scenes = ["主线事件现场", "临时会面地点", "关键资料所在处", "冲突公开爆发点", "下一阶段入口"]
    chapters = []
    for number in range(start, start + count):
        index = (number - 1) % len(base_titles)
        title = base_titles[index]
        seq_idx = (number - 1) // 3 + 1
        chapters.append(
            {
                "planning_core": {
                    "schema_version": 2,
                    "chapter": {
                        "chapter_number": number,
                        "volume_number": volume_number or max(1, (number - 1) // 10 + 1),
                        "title": title,
                        "chapter_core_change": f"{protagonist}确认“{title}”相关证据的真实指向，并决定立即采取行动。",
                        "title_anchor": f"标题“{title}”对应的事实是：{protagonist}确认相关证据的真实指向。",
                        "title_focus": "发现",
                        "sequence_id": f"seq-{seq_idx:02d}",
                        "sequence_goal": f"围绕第 {seq_idx} 阶段核心证据推进并破局",
                        "sequence_position": f"第 {(number - 1) % 3 + 1}/3 章",
                        "continuity_mode": "direct",
                        "allowed_shift": False,
                        "shift_reason": "",
                        "story_time": f"第{number}章对应时间段，紧接上一章后推进",
                    },
                    "bridge": {
                        "previous_anchor": f"上一章末尾留下的“{title}”相关证据尚未处理完。",
                        "continuity_debt": f"承接上一章留下的“{title}”相关证据压力。",
                        "debt_type": "证据",
                        "opening_mode": "物件",
                        "opening_subject": "证据",
                        "opening_action": f"紧接上一章末句，{protagonist}当场核对“{title}”相关线索的异常。",
                        "opening_conflict": f"{protagonist}发现“{title}”相关证据被人动过，必须立刻判断是否暴露。",
                        "forbidden_opening": "禁止先写天气、时辰、醒来或复述上一章末尾。",
                    },
                    "questions": {
                        "in": f"读者会想知道{protagonist}能否处理“{title}”证据带来的新压力。",
                        "answer": f"{protagonist}找到一个可执行切口，但必须付出新的关系或风险代价。",
                        "out": f"门外索要证据的人代表谁，{protagonist}该交出还是藏起证据？",
                    },
                    "scenes": [
                        {
                            "location": scenes[index],
                            "characters": [protagonist, partner],
                            "goal": f"在{scenes[index]}核实上一章留下的新线索",
                            "obstacle": conflicts[index],
                            "turn": f"发现“{title}”已经直接关联到当前阶段目标",
                            "emotional_shift": "从迟疑转向必须主动试探",
                            "exit": f"{protagonist}找到可推进切口，{partner}随即提出条件",
                        },
                        {
                            "location": scenes[index],
                            "characters": [protagonist, partner],
                            "goal": "在有限时间内做出是否交出证据的选择",
                            "obstacle": "证据即将被清理或转移，门外逼近新的压力",
                            "turn": f"“{title}”指向尚未登场的关键限制条件",
                            "emotional_shift": "紧迫感压过犹豫",
                            "exit": "门外响起敲门声，下一章直接从回应门外开始",
                        },
                    ],
                    "result": {
                        "reader_expectation": f"期待{protagonist}把零散信息转化成可执行行动。",
                        "new_information": f"{title}指向阶段主线中的关键拼图。",
                        "clues": ["异常记录", "矛盾信息", title],
                        "chapter_payoff": "给出一次可见进展，同时证明主角无法绕过规则和代价。",
                        "character_change": f"{protagonist}更清楚方法限制，{partner}产生有限信任。",
                    },
                    "handoff": {
                        "ending_event": f"{protagonist}刚把“{title}”证据按到灯下，门外有人敲门索要。",
                        "next_opening_action": f"下一章第一句直接写{protagonist}应对门外敲门声与桌上证据。",
                        "next_continuity_debt": f"处理门外索要“{title}”证据的人并决定去留。",
                        "cut_reason": "外部威胁抵达现场，形成自然切点。",
                        "unresolved_question": f"门外是谁，{protagonist}是否交出证据？",
                        "forbidden": "禁止临时新增万能设定解决冲突。",
                    },
                }
            }
        )
    target_volume = volume_number or (chapters[0]["planning_core"]["chapter"]["volume_number"] if chapters else 1)
    return {
        "volume_decision": {
            "should_transition": False,
            "from_volume": target_volume,
            "to_volume": target_volume,
            "reason": "模拟模式默认继续当前卷。",
            "completed_milestones": [],
            "unfinished_milestones": [],
            "carry_over": [],
            "next_volume_opening_focus": "",
        },
        "chapters": chapters,
    }


def _mock_chapter_text(user_prompt: str, chapter_number: int, title: str, seed: int) -> str:
    profile = _mock_profile(user_prompt)
    protagonist, partner, rule = profile["protagonist"], profile["partner"], profile["rule"]
    scenes = [
        ("主线事件现场", "第一条线索并不完整", "记录末尾多出一个从未出现过的名字"),
        ("临时会面地点", "原定计划被提前打断", "门外传来一段不该被公开的录音"),
        ("关键资料所在处", "证据和证词互相矛盾", "资料背面留下了下一阶段入口"),
        ("冲突公开爆发点", "同伴提出了合作条件", "人群里有人说出了主角没有公开过的信息"),
        ("下一阶段入口", "胜利需要支付代价", "通往下一步的门只打开了一半"),
    ]
    scene, clue, hook = scenes[(chapter_number + seed) % len(scenes)]
    return (
        f"{scene}比{protagonist}预想得更安静。桌面上只有编号 A-{chapter_number:03d} 的记录，"
        f"旁边压着一张被折过两次的纸，纸上写着：{clue}。\n\n"
        f"这句话不足以解释全部问题，却足够推翻上一章留下的判断。{rule}在这里第一次显出边界："
        "它能提供方向，却不能替主角完成选择。\n\n"
        f"{partner}没有立刻表态，只把记录推回主角面前：“如果你要继续，就拿出一个能让别人相信的理由。”\n\n"
        f"{protagonist}看着那行字，意识到真正的阻力落在每一条线索背后的代价上。"
        "他可以暂时隐瞒动机，也可以立刻把风险摊开，但两种选择都会改变接下来的关系。\n\n"
        "短暂的沉默后，他把最关键的一页抽出来，按在灯下。纸面背后透出另一层字迹，"
        "像是有人故意把答案留在看得见却不能直接拿走的位置。\n\n"
        f"下一秒，{hook}。\n"
    )


def _mock_review(hint: dict[str, Any]) -> dict[str, Any]:
    template_hits = hint.get("template_hits", [])
    historical_hits = [
        item for item in template_hits if "历史穿帮" in str(item.get("phrase", "") if isinstance(item, dict) else item)
    ]
    historical_enabled = bool(hint.get("historical_enabled"))
    problems = [
        {
            "type": "narrative",
            "severity": "medium",
            "evidence": "核心规则需要在后续章节继续保持限制。",
            "why_it_matters": "主角无代价解决问题会削弱长期冲突。",
        },
    ]
    if historical_hits:
        problems.append(
            {
                "type": "history",
                "severity": "medium",
                "evidence": "本章存在疑似现代词或后世概念误入。",
                "why_it_matters": "时代违和会破坏历史题材可信度。",
            }
        )
    return {
        "continuity_score": 86,
        "character_score": 88,
        "emotion_score": 80,
        "rhythm_score": 84,
        "foreshadow_score": 82,
        "payoff_score": 84,
        "hook_score": 83,
        "historical_score": 62 if historical_hits else (90 if historical_enabled else 0),
        "readability_score": 82,
        "length_score": 85,
        "repeat_risk": hint.get("repeat_risk", []),
        "scene_coverage": [
            {
                "scene_index": index,
                "status": "complete",
                "evidence": str(card.get("scene_goal") or "场景已完成"),
                "missing": "",
            }
            for index, card in enumerate(hint.get("scene_cards") or [], 1)
            if isinstance(card, dict)
        ],
        "problems": problems,
        "suggestions": [
            {
                "target": "本章结尾的新条件",
                "action": "把新条件作为下一章承接点继续产生后果。",
                "keep": "已经成立的事件与人物选择。",
                "avoid": "不要重新介绍背景或重复本章结论。",
            }
        ],
        "template_hits": template_hits,
        "risk_flags": [],
        "title_decision": {
            "fulfilled": True,
            "evidence": "正文展示了主角核实关键线索并作出明确行动选择的过程。",
            "problem": "",
        },
    }


def _mock_revision(hint: dict[str, Any]) -> str:
    draft = hint.get("draft") or ""
    if not draft:
        return "修订稿为空：没有收到初稿。"
    return draft.replace("那不是完整的句子，更像", "那声音不成句，更像")


def _mock_memory(user_prompt: str, chapter_number: int) -> dict[str, Any]:
    profile = _mock_profile(user_prompt)
    protagonist, partner = profile["protagonist"], profile["partner"]
    final_text = ""
    marker = "最终稿："
    if marker in user_prompt:
        final_text = user_prompt.split(marker, 1)[1].strip()
    excerpt = _first_text(final_text.splitlines()[0] if final_text else "", fallback=f"第{chapter_number}章")
    historical_updates = []
    if is_historical_inputs({"prompt": user_prompt}):
        historical_updates = [
            {
                "category": "虚构边界",
                "name": "历史设定卡约束",
                "content": "本章新增或沿用的历史细节必须继续服从当前历史设定卡。",
                "source_type": "mock_memory",
                "certainty": "半架空",
                "fictionalized": True,
                "chapter_impact": "后续章节写同一场景、称谓、官制或生活细节时需要保持一致。",
                "future_constraint": "下一章承接时优先检查称谓、交通、通信、器物和制度是否符合时代背景。",
            }
        ]
    return {
        "summary": f"{protagonist}在《{excerpt[:24]}》中确认了一条新的阶段线索，但线索不足以直接解决问题。{partner}要求看到更可靠的行动理由，双方关系从观望进入有限合作，同时下一章留下新的验证任务。",
        "character_changes": [
            f"{protagonist}意识到单靠直觉不足以推进主线，必须把判断转化为可执行行动。",
        ],
        "character_state_updates": [
            {
                "name": protagonist,
                "current_goal": "验证本章留下的新条件，并找到下一步可执行切口",
                "current_fear": "再次因为信息不完整做出错误判断",
                "current_state": "掌握部分线索，但仍受规则和外部压力限制",
                "relationship_stage": f"与{partner}建立有限合作",
                "secret_exposure": "部分动机被同伴察觉，尚未完全公开",
                "arc_stage": "主线启动后的推进阶段",
                "arc_notes": f"第{chapter_number}章后意识到推进目标必须付出具体代价",
            }
        ],
        "new_foreshadows": [
            {
                "content": "本章出现的异常记录可能与更大的阶段阻力有关。",
                "planned_resolve_chapter": chapter_number + 4,
            }
        ],
        "resolved_foreshadows": [],
        "timeline_events": [
            {
                "story_time": f"第{chapter_number}章当前时间段",
                "event": f"{protagonist}确认新的阶段线索，并与{partner}形成有限合作。",
                "characters_involved": f"{protagonist}, {partner}",
            }
        ],
        "ability_changes": [],
        "relationship_changes": [f"{protagonist}与{partner}从试探转向有限合作。"],
        "historical_updates": historical_updates,
        "ending_hook": "本章结尾出现新的验证条件，下一章必须从现场继续处理。",
        "chapter_result_card": {
            "core_change": f"{protagonist}确认新的阶段线索，并与{partner}形成有限合作。",
            "reader_payoff": "线索从猜测变成可以继续验证的具体条件。",
            "key_action": f"{protagonist}把关键线索按在灯下并决定继续验证。",
            "key_cost": "主角的部分判断方式已经被同伴察觉。",
        },
        "handoff": {
            "current_scene": "本章结尾的新线索现场",
            "current_time": f"第{chapter_number}章结尾后",
            "current_characters": [protagonist, partner],
            "last_external_action": f"{protagonist}把关键线索按在灯下，准备验证背后的第二层信息。",
            "last_spoken_line": "",
            "active_object": "灯下的关键线索",
            "open_conflict": "线索已经暴露，但还没有完成验证，外部压力可能随时打断。",
            "unresolved_questions": ["新条件是谁留下的", "主角需要付出什么代价"],
            "next_opening_action": f"{protagonist}继续查看灯下线索，{partner}立刻追问或阻止。",
            "forbidden_opening": "禁止以天气、次日、回忆、背景介绍或新地点开头。",
        },
    }
