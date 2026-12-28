from __future__ import annotations

from difflib import SequenceMatcher
import re
from typing import Any, Iterable


EMPTY_ENDING_PHRASES = [
    "一切才刚刚开始",
    "事情才刚刚开始",
    "真正的危险还在后面",
    "夜色更深了",
    "没人知道",
    "改变了一切",
    "他终于明白",
    "她终于明白",
    "命运的齿轮开始转动",
]

ABSTRACT_ENDING_WORDS = [
    "命运",
    "风暴",
    "黑暗",
    "夜色",
    "倒计时",
    "那条线",
    "深渊",
    "暗流",
    "迷雾",
    "真相还在后面",
    "危险还在后面",
    "一切才刚开始",
    "事情才刚开始",
]

CONCRETE_ENDING_WORDS = [
    "门",
    "窗",
    "手",
    "刀",
    "剑",
    "血",
    "伤",
    "信",
    "纸",
    "名单",
    "账册",
    "证据",
    "令",
    "印",
    "钥匙",
    "脚步",
    "敲门",
    "马蹄",
    "火",
    "灯",
    "尸",
    "药",
    "箭",
    "绳",
    "匣",
    "牌",
]

CONCRETE_ENDING_ACTION_RE = re.compile(
    r"(递|推|按|扣|拔|落|砸|撕|扔|握|攥|掀|打开|关上|敲|撞|跪|站|退|冲|追|抓|拖|刺|砍|咬|吐|流|亮出|交出|藏起|封住|拦住|逼近|停住|响起)"
)

ENDING_ANCHOR_GROUPS = {
    "证据/文书": [
        "证据",
        "线索",
        "账册",
        "录簿",
        "抄本",
        "册页",
        "案卷",
        "牍",
        "文书",
        "移文",
        "批文",
        "封筒",
        "便笺",
        "纸条",
        "条记",
        "拓片",
        "原单",
        "残件",
        "保甲册",
        "奏疏",
        "草稿",
    ],
    "物件状态": [
        "鱼符",
        "蜡丸",
        "蜡封",
        "铜镇尺",
        "镇尺",
        "鹅卵石",
        "钥匙",
        "令牌",
        "刀",
        "匕首",
        "箭杆",
        "门闩",
        "窗扇",
        "封条",
        "茶盏",
        "木疤",
        "疤结",
    ],
    "威胁抵达": [
        "脚步",
        "靴底",
        "巡兵",
        "追兵",
        "暗梢",
        "官差",
        "侍卫",
        "书吏",
        "敲门",
        "逼近",
        "搜查",
        "盘查",
        "召见",
        "传讯",
        "警报",
    ],
    "关系压力": ["摊牌", "质问", "审视", "逼问", "翻脸", "拒绝", "妥协", "决定", "冷笑", "沉默"],
    "行动中断": ["停住", "停下", "回头", "转身", "钻进", "推开", "合上", "塞进", "压住", "握着", "站起", "走向", "跨过"],
    "时间/地点转换": ["鼓声", "梆子", "更夫", "午时", "申时", "夜色", "日光", "大门", "官署", "驿站", "码头", "渡口", "走廊", "车站"],
}

INTERNAL_CONTROL_TERMS = [
    "chapter_bridge_pack",
    "chapter_execution_card",
    "chapter_task_sheet",
    "chapter_transition_contract",
    "chapter_word_target",
    "continuity_debt",
    "ending_external_anchor",
    "first_screen_task",
    "minimal_memory_pack",
    "next_continuity_debt",
    "next_opening_action",
    "previous_tail_excerpt",
    "reader_answer_out",
    "reader_question_in",
    "required_next_beat",
    "scene_handoff",
    "story_plan",
    "style_guard",
    "承接债",
    "第一屏任务",
    "章节任务单",
    "章节执行卡",
    "章节交接规则",
    "下一章承接",
    "外部锚点",
    "回报点",
]

CONTEXTUAL_CONTROL_TERM_RE = re.compile(
    r"(?:下一章|承接|第一屏|章首|章尾|编辑|任务).{0,12}锚点"
    r"|锚点.{0,12}(?:下一章|承接|第一屏|章首|章尾|编辑|任务)",
    re.DOTALL,
)

ANCHOR_KEYWORDS = [
    "证据",
    "线索",
    "封蜡",
    "折痕",
    "划痕",
    "便条",
    "纸边",
    "墨迹",
    "草稿",
    "名单",
    "账册",
    "文书",
    "书信",
    "移文",
    "录簿",
    "抄本",
    "保甲册",
    "档房",
    "封条",
    "启封",
    "会验",
    "画押",
    "急报",
    "告假条",
    "名帖",
    "令牌",
    "钥匙",
    "铜镇尺",
    "镇尺",
    "鹅卵石",
    "角门",
    "门闩",
    "脚印",
    "脚步",
    "血",
    "伤口",
    "命令",
    "威胁",
    "敲门",
    "门外",
    "追兵",
    "尸体",
    "兵器",
    "刀",
    "箭",
    "马鞍袋",
    "皮囊",
    "选择",
    "关系",
    "问题",
    "疑问",
    "回答",
    "缺席",
    "异常",
]

OPENING_MODE_VALUES = [
    "物件",
    "对白",
    "异常",
    "后果",
    "反应",
    "命令",
    "缺席",
    "冲突",
    "时间压力",
    "环境异常",
    "人物动作",
    "其他",
]

OPENING_MODE_COMPATIBLE = {
    "物件": {"异常"},
    "异常": {"物件", "环境异常"},
    "冲突": {"命令", "反应"},
    "命令": {"冲突"},
    "反应": {"冲突", "后果"},
    "后果": {"反应", "异常"},
    "时间压力": {"环境异常"},
    "环境异常": {"时间压力", "异常"},
    "人物动作": {"物件", "对白", "异常", "后果", "反应", "命令", "缺席", "冲突", "时间压力", "环境异常"},
}

_HEADING_LINE_RE = re.compile(
    r"^\s*(?:[#＃]+\s*)?(?:第\s*[\d一二三四五六七八九十百千万〇零两]+\s*[章节回集卷幕]|章节名\s*[：:]|标题\s*[：:])"
)

OPENING_TIME_RE = re.compile(
    r"^\s*(?:"
    r"(?:卯|辰|巳|午|未|申|酉|戌|亥|子|丑|寅)时"
    r"|[一二三四五六七八九十半三两]+更"
    r"|[\u4e00-\u9fff]{2,8}(?:元|[一二三四五六七八九十百千万〇零两]+)年(?:春|夏|秋|冬)?"
    r"|距[^，。！？\n]{2,24}(?:仅余|只剩|还剩|不过)"
    r"|翌日|次日|清晨|晨间|天色|天刚亮|黄昏|入夜|深夜|夜里|黎明|拂晓"
    r"|天(?:尚未|还未|还没|未)?全?亮|天色(?:未明|微明|将明)|晨光|晨色"
    r"|日头|月上|鸡鸣|晨钟|暮鼓|街鼓|钟声|鼓声|漏声"
    r")"
)
OPENING_PLACE_RE = re.compile(
    r"^\s*[\u4e00-\u9fff]{1,12}(?:"
    r"门外|门前|门内|城外|城中|城内|街上|巷口|府中|府外|府衙|县衙|官署|"
    r"书房|院中|殿内|殿外|宫中|营中|船上|渡口|码头|堂前|廊下|案前"
    r")"
)
OPENING_PLACE_NEAR_RE = re.compile(
    r"[\u4e00-\u9fff]{1,12}(?:"
    r"门外|门前|门内|城外|城中|城内|街上|巷口|坊巷|巷里|一带|府中|府外|府衙|县衙|官署|"
    r"书房|院中|殿内|殿外|宫中|营中|船上|渡口|码头|堂前|廊下|案前"
    r")"
)
OPENING_ENV_RE = re.compile(
    r"^\s*(?:"
    r"晨雾|薄雾|雾气|雨声|风声|雪|霜|雾|日光|阳光|月色|夜色|灯火|烛火|天光|"
    r"暮色|寒意|热气|尘土|檐雨|雨丝|风从"
    r")"
)
OPENING_ENV_NEAR_RE = re.compile(
    r"(?:晨雾|薄雾|雾气|雨声|风声|雪|霜|日光|阳光|月色|夜色|灯火|烛火|天光|暮色|寒意|檐雨|雨丝)"
)
OPENING_ATMOSPHERE_WORDS = [
    "晨雾",
    "薄雾",
    "雾气",
    "雨声",
    "风声",
    "日光",
    "夜色",
    "天尚未全亮",
    "天色未明",
    "天未亮",
    "晨光",
    "晨色",
    "街鼓",
    "钟声",
    "鼓声",
    "漏声",
    "卯时",
    "辰时",
    "巳时",
    "午时",
    "未时",
    "申时",
    "酉时",
    "戌时",
    "亥时",
]

OPENING_SURFACE_ANCHORS: dict[str, list[str]] = {
    "时间声音": [
        "更鼓",
        "鼓声",
        "鼓楼",
        "梆子",
        "钟声",
        "铃声",
        "警报",
        "广播",
        "号角",
        "汽笛",
        "钟响",
        "铃响",
        "闹钟",
    ],
    "时间标记": [
        "卯时",
        "辰时",
        "巳时",
        "午时",
        "子时",
        "清晨",
        "黄昏",
        "入夜",
        "深夜",
        "黎明",
        "拂晓",
        "翌日",
        "次日",
    ],
    "天气光线": [
        "晨光",
        "日光",
        "阳光",
        "天光",
        "月色",
        "夜色",
        "雨声",
        "风声",
        "雪",
        "雾",
        "灯火",
        "烛火",
    ],
    "门窗出入": [
        "门",
        "窗",
        "轿帘",
        "帘",
        "廊",
        "门槛",
        "门闩",
        "舱门",
        "车门",
        "电梯门",
        "舱口",
    ],
    "文书消息": [
        "便条",
        "纸条",
        "信",
        "文书",
        "账册",
        "录簿",
        "抄本",
        "案卷",
        "奏疏",
        "草稿",
        "短信",
        "消息",
        "屏幕",
        "终端",
    ],
    "物件触感": [
        "硌",
        "压",
        "捏",
        "握",
        "攥",
        "木屑",
        "石",
        "钥匙",
        "令牌",
        "刀",
        "杯",
        "茶盏",
        "镇尺",
        "戒指",
        "项链",
    ],
    "普通人物动作": [
        "抬起头",
        "低头",
        "伸手",
        "站起",
        "坐下",
        "走进",
        "走出",
        "看了看",
        "看着",
        "拿起",
        "放下",
        "推开",
    ],
    "内心判断": [
        "意识到",
        "明白",
        "知道",
        "觉得",
        "想起",
        "心里",
        "念头",
        "判断",
        "他知道",
        "她知道",
    ],
}

FIRST_SCREEN_HOOK_RE = re.compile(
    r"(?:"
    r"不对|不见|消失|失踪|异常|反常|可疑|破绽|矛盾|漏洞|假|伪|错|换|动过|多出|少了|"
    r"证据|反证|线索|账册|名单|告示|文书|密报|封蜡|印泥|朱砂|血|伤|尸|毒|火|刀|弩|兵器|"
    r"威胁|追兵|搜查|戒严|围住|堵住|抓人|押走|通缉|命令|军令|诏令|期限|仅余|只剩|来不及|"
    r"为什么|为何|怎么|谁|哪来|竟然|偏偏|必须|否则|不能|不准|拒绝|选择|代价|背叛|质问"
    r")"
)

LOW_VALUE_OPENING_RE = re.compile(
    r"^\s*[\u4e00-\u9fff]{1,8}"
    r"(?:把[^。！？\n]{0,28})?"
    r"(?:又|再|反复|重新|仔细)?"
    r"(?:看了看|看见|看着|检查|翻看|摸了摸|拿起|放下|走出|走进|翻身上马|上马|下马|沉默|没有说话|点了点头)"
)
DASH_RE = re.compile(r"——|--|—")
BUSHI_CONTRAST_RE = re.compile(
    r"不是[^。！？\n]{1,90}(?:而是|[，,]\s*是|。\s*是|(?:——|—|--)\s*是|却|不是)"
)


def first_paragraph(text: str, *, max_chars: int = 220) -> str:
    for part in re.split(r"\n\s*\n|\r\n\s*\r\n", str(text or "").strip()):
        compact = part.strip()
        if compact:
            return compact[:max_chars]
    return ""


def first_screen(text: str, *, max_chars: int = 520) -> str:
    parts: list[str] = []
    total = 0
    for part in re.split(r"\n\s*\n|\r\n\s*\r\n", str(text or "").strip()):
        compact = re.sub(r"\s+", " ", part.strip())
        if not compact:
            continue
        remaining = max_chars - total
        if remaining <= 0:
            break
        parts.append(compact[:remaining])
        total += len(parts[-1])
        if total >= max_chars:
            break
    return "\n".join(parts)


def last_screen(text: str, *, max_chars: int = 420) -> str:
    parts: list[str] = []
    total = 0
    paragraphs = [
        re.sub(r"\s+", " ", part.strip())
        for part in re.split(r"\n\s*\n|\r\n\s*\r\n", str(text or "").strip())
        if part.strip()
    ]
    for part in reversed(paragraphs):
        remaining = max_chars - total
        if remaining <= 0:
            break
        if len(part) > remaining and parts:
            parts.append(part[-remaining:])
            break
        parts.append(part[-remaining:])
        total += len(parts[-1])
        if total >= max_chars:
            break
    return "\n".join(reversed(parts))


def paragraph_structure_warnings(text: str) -> list[str]:
    paragraphs = [part.strip() for part in re.split(r"\n\s*\n|\r\n\s*\r\n", str(text or "")) if part.strip()]
    visible_chars = _visible_length(str(text or ""))
    if not paragraphs or visible_chars < 1200:
        return []
    lengths = [len(re.sub(r"\s+", "", part)) for part in paragraphs]
    warnings: list[str] = []
    if len(paragraphs) < 8:
        warnings.append("正文段落过少，移动阅读时可能形成大段堆叠；请按动作、信息或情绪转折自然分段。")
    long_count = sum(1 for length in lengths if length > 320)
    if long_count >= 3 and long_count / len(lengths) >= 0.2:
        warnings.append("正文存在较多超长段落；保留必要说明，但应在行动、对白或信息变化处断开。")
    short_count = sum(1 for length in lengths if length <= 12)
    if len(paragraphs) >= 20 and short_count / len(lengths) >= 0.6:
        warnings.append("短段比例过高，可能削弱场景连贯性；请合并没有独立动作、信息或情绪功能的碎段。")
    return warnings


def opening_pattern_flags(opening: str) -> list[str]:
    first = first_paragraph(opening, max_chars=160)
    first_sentence = re.split(r"[。！？!?]\s*", first, maxsplit=1)[0].strip()
    flags: list[str] = []
    if OPENING_TIME_RE.search(first_sentence):
        flags.append("时间/时辰")
    if OPENING_PLACE_RE.search(first_sentence) or OPENING_PLACE_NEAR_RE.search(first_sentence[:90]):
        flags.append("地点陈列")
    if OPENING_ENV_RE.search(first_sentence) or OPENING_ENV_NEAR_RE.search(first_sentence[:90]):
        flags.append("天气/环境")
    if any(word in first_sentence[:80] for word in OPENING_ATMOSPHERE_WORDS):
        flags.append("古装氛围词")
    return _dedupe(flags)


def opening_pattern_label(opening: str) -> str:
    flags = opening_pattern_flags(opening)
    return " + ".join(flags) if flags else "动作/对白/冲突"


def opening_signature(text: str) -> dict[str, Any]:
    first = first_paragraph(text, max_chars=360)
    screen = first_screen(text, max_chars=560)
    mode = detect_opening_mode(first or screen)
    surface_anchors = _opening_surface_anchors(screen or first)
    syntax_shape = _opening_syntax_shape(first)
    return {
        "opening_engine": mode,
        "surface_anchors": surface_anchors,
        "primary_surface_anchor": surface_anchors[0] if surface_anchors else "其他",
        "subject_type": _opening_subject_type(first),
        "syntax_shape": syntax_shape,
    }


def rhetorical_pattern_flags(text: str, *, opening: bool = False) -> list[str]:
    sample = first_screen(text, max_chars=360) if opening else str(text or "")
    flags: list[str] = []
    if _has_bushi_contrast(sample):
        flags.append("对照判断句式")
    dash_count = _dash_count(sample)
    if opening and dash_count:
        first_sentence = re.split(r"[。！？!?]\s*", sample, maxsplit=1)[0].strip()
        sample_without_dialogue = _strip_dialogue_text(sample)
        first_sentence_without_dialogue = _strip_dialogue_text(first_sentence)
        if _dash_count(sample_without_dialogue) >= 2 or _dash_count(first_sentence_without_dialogue) >= 1:
            flags.append("破折号解释式开头")
    elif not opening and _dash_density_warning(sample):
        flags.append("破折号密度偏高")
    return _dedupe(flags)


def ending_signature(text: str) -> dict[str, Any]:
    tail = last_screen(text)
    compact_tail = re.sub(r"\s+", "", tail)
    anchor_type = _ending_anchor_type(compact_tail)
    anchors = _ending_concrete_anchors(compact_tail)
    contrast_count = 1 if _has_bushi_contrast(compact_tail) else 0
    dash_count = _dash_count(_strip_dialogue_text(compact_tail))
    abstract_forecast = bool(
        any(phrase in compact_tail for phrase in EMPTY_ENDING_PHRASES)
        or (
            any(word in compact_tail for word in ABSTRACT_ENDING_WORDS)
            and not _has_concrete_ending_anchor(compact_tail)
        )
    )
    return {
        "tail": tail,
        "anchor_type": anchor_type,
        "concrete_anchors": anchors,
        "rhetorical_flags": rhetorical_pattern_flags(compact_tail, opening=False),
        "dash_count": dash_count,
        "contrast_count": contrast_count,
        "abstract_forecast": abstract_forecast,
    }


def chapter_ending_warning(text: str, context: dict[str, Any]) -> str:
    signature = ending_signature(text)
    anchor_type = str(signature.get("anchor_type") or "")
    anchors = [str(item) for item in signature.get("concrete_anchors") or [] if str(item).strip()]
    if signature.get("abstract_forecast") or (anchor_type == "抽象/氛围" and not anchors):
        return "章尾落在抽象预告或氛围判断上，没有用本章真实动作、决定或结果形成自然切点。"

    recent = context.get("recent_chapter_endings")
    if not isinstance(recent, list):
        recent = []
    recent = [item for item in recent[-3:] if isinstance(item, dict)]
    if not recent:
        return ""

    recent_types = [str(item.get("anchor_type") or "") for item in recent if item.get("anchor_type")]
    if anchor_type and anchor_type != "其他" and recent_types.count(anchor_type) >= 2:
        return f"章尾落点连续重复为“{anchor_type}”，容易形成同款收束；请从本章真实事件中另选自然切点。"

    if int(signature.get("contrast_count") or 0) and any(int(item.get("contrast_count") or 0) for item in recent):
        return "章尾连续使用对照判断句式，容易形成AI味；请改成动作、对白、物件状态或证据变化收束。"

    if int(signature.get("dash_count") or 0) and any(int(item.get("dash_count") or 0) for item in recent):
        return "章尾连续使用破折号解释或转折，容易形成模板化悬念；请用自然断句、动作推进或具体物件状态收束。"

    recent_anchors = [
        str(anchor)
        for item in recent
        for anchor in (item.get("concrete_anchors") or [])
        if str(anchor).strip()
    ]
    repeated_anchors = [anchor for anchor in anchors if recent_anchors.count(anchor) >= 2]
    if repeated_anchors:
        return "章尾连续围绕同一类锚点收束：" + "、".join(repeated_anchors[:4]) + "。请改换章末外部锚点。"
    return ""


def detect_opening_mode(opening: str) -> str:
    first = first_paragraph(opening, max_chars=220)
    first_sentence = re.split(r"[。！？!?]\s*", first, maxsplit=1)[0].strip()
    if not first_sentence:
        return "其他"
    if first_sentence.startswith(("“", "\"")) or re.search(r"(问道|说道|答道|喝道|低声道|沉声道|冷声道|道[：:])", first_sentence[:80]):
        return "对白"
    if any(word in first[:140] for word in ["没有来", "不见", "空无一人", "只留下", "缺席", "少了一个人"]):
        return "缺席"
    if any(word in first[:140] for word in ["命令", "军令", "诏令", "文书", "批条", "令牌", "札子", "急报"]):
        return "命令"
    if any(word in first[:140] for word in ["堵", "拦", "围", "争执", "质问", "逼问", "拔刀", "按刀"]):
        return "冲突"
    if any(word in first[:140] for word in ["脸色", "僵", "怔", "退了一步", "手先", "呼吸", "发抖"]):
        return "反应"
    if any(word in first[:140] for word in ["不对", "异常", "反常", "多出", "少了", "动过", "裂", "血", "封蜡", "划痕", "粉末"]):
        return "异常"
    if any(word in first[:140] for word in ["马鞍袋", "账册", "名单", "信", "纸", "刀", "钥匙", "印", "封蜡", "皮囊", "木匣"]):
        return "物件"
    if OPENING_TIME_RE.search(first_sentence) and _has_first_screen_hook(first):
        return "时间压力"
    if (OPENING_ENV_RE.search(first_sentence) or OPENING_ENV_NEAR_RE.search(first[:100])) and _has_first_screen_hook(first):
        return "环境异常"
    if LOW_VALUE_OPENING_RE.search(first_sentence) or re.match(r"^\s*[\u4e00-\u9fff]{1,6}(?:把|从|向|在|没有|低头|抬头|伸手|翻身|走|站|坐)", first_sentence):
        return "人物动作"
    return "其他"


def _opening_surface_anchors(text: str) -> list[str]:
    sample = first_screen(text, max_chars=360)
    anchors: list[str] = []
    for label, words in OPENING_SURFACE_ANCHORS.items():
        if any(word in sample for word in words):
            anchors.append(label)
    if OPENING_TIME_RE.search(sample[:120]) and "时间标记" not in anchors:
        anchors.append("时间标记")
    if (OPENING_ENV_RE.search(sample[:120]) or OPENING_ENV_NEAR_RE.search(sample[:140])) and "天气光线" not in anchors:
        anchors.append("天气光线")
    if (OPENING_PLACE_RE.search(sample[:120]) or OPENING_PLACE_NEAR_RE.search(sample[:140])) and "地点陈列" not in anchors:
        anchors.append("地点陈列")
    if "“" in sample[:160] or '"' in sample[:160]:
        anchors.append("对白")
    if FIRST_SCREEN_HOOK_RE.search(sample[:260]):
        anchors.append("问题/威胁/证据")
    return _dedupe(anchors)[:5]


def _opening_subject_type(first: str) -> str:
    text = first_paragraph(first, max_chars=180)
    if not text:
        return "其他"
    if text.startswith(("“", "\"")):
        return "对白"
    if any(word in text[:120] for word in ["信", "纸", "便条", "账册", "录簿", "钥匙", "令牌", "门", "窗", "杯", "石", "刀", "屏幕", "终端"]):
        return "物件"
    if any(word in text[:120] for word in ["不见", "没有来", "空无一人", "缺席", "无人"]):
        return "缺席者"
    if any(word in text[:120] for word in ["众人", "人群", "士卒", "巡兵", "同僚", "宾客", "队伍"]):
        return "群体"
    if re.match(r"^\s*[\u4e00-\u9fff]{1,4}(?:把|从|在|向|没有|低头|抬头|伸手|走|站|坐|跨|推|掀)", text):
        return "人物"
    return "场景/其他"


def _opening_syntax_shape(first: str) -> str:
    sentence = re.split(r"[。！？!?]\s*", first_paragraph(first, max_chars=180), maxsplit=1)[0].strip()
    if not sentence:
        return "其他"
    if DASH_RE.search(sentence):
        return "破折号解释"
    if _has_bushi_contrast(sentence):
        return "对照判断"
    if OPENING_TIME_RE.search(sentence):
        return "时间起句"
    if OPENING_PLACE_RE.search(sentence) or OPENING_PLACE_NEAR_RE.search(sentence[:90]):
        return "地点起句"
    if OPENING_ENV_RE.search(sentence) or OPENING_ENV_NEAR_RE.search(sentence[:90]):
        return "环境起句"
    if sentence.startswith(("“", "\"")):
        return "对白起句"
    if any(word in sentence[:80] for word in OPENING_SURFACE_ANCHORS.get("时间声音", [])):
        return "声音起句"
    if any(word in sentence[:100] for word in OPENING_SURFACE_ANCHORS.get("文书消息", [])):
        return "物件/消息起句"
    if re.match(r"^\s*[\u4e00-\u9fff]{1,4}(?:把|从|在|向|没有|低头|抬头|伸手|走|站|坐|跨|推|掀)", sentence):
        return "人物动作起句"
    return "其他"


def _has_first_screen_hook(text: str) -> bool:
    first = first_paragraph(text, max_chars=320)
    if not first:
        return False
    if FIRST_SCREEN_HOOK_RE.search(first):
        return True
    if "？" in first or "?" in first or "！" in first or "!" in first:
        return True
    if "“" in first[:120] or '"' in first[:120]:
        return FIRST_SCREEN_HOOK_RE.search(first) is not None
    return False


def _has_bushi_contrast(text: str) -> bool:
    return bool(BUSHI_CONTRAST_RE.search(str(text or "")))


def _dash_count(text: str) -> int:
    return len(DASH_RE.findall(str(text or "")))


def _dash_density_limit(text: str) -> int:
    visible = _visible_length(str(text or ""))
    if visible <= 1200:
        return 2
    if visible <= 5000:
        return 3
    return 4


def _dash_density_warning(text: str) -> str:
    count = _dash_count(_strip_dialogue_text(text))
    first = first_screen(text, max_chars=320)
    first_without_dialogue = _strip_dialogue_text(first)
    opening_count = _dash_count(first_without_dialogue)
    if count >= _dash_density_limit(text):
        return f"正文非对白部分破折号使用偏多（约 {count} 处）；请结合语境复核解释性用法，不要机械替换对白中的自然停顿。"
    if opening_count:
        return "章首非对白部分出现破折号解释；请确认它是否确实承担说明功能，再决定是否改成动作或对白承接。"
    return ""


def _strip_dialogue_text(text: str) -> str:
    stripped = re.sub(r"“[^”]*”", "", str(text or ""))
    stripped = re.sub(r"“[^”]*$", "", stripped)
    stripped = re.sub(r'"[^"]*"', "", stripped)
    stripped = re.sub(r'"[^"]*$', "", stripped)
    return stripped


def _opening_rhetorical_warning(text: str, context: dict[str, Any]) -> str:
    first = first_paragraph(text, max_chars=360)
    if not first:
        return ""
    flags = rhetorical_pattern_flags(first, opening=True)
    if not flags:
        return ""
    recent = context.get("recent_chapter_openings")
    if not isinstance(recent, list):
        recent = []
    recent_flags: list[str] = []
    for item in recent[-3:]:
        if isinstance(item, dict):
            recent_flags.extend(str(flag) for flag in item.get("rhetorical_flags") or [])
    repeated = sorted(set(flags).intersection(recent_flags))
    if "对照判断句式" in flags:
        prefix = "章首连续使用" if "对照判断句式" in repeated else "章首使用"
        return (
            prefix
            + "对照判断句式，容易形成AI味；请保留上一章事实锚点，改成具体动作、对白、证据、物件变化或场面反应。"
        )
    if "破折号解释式开头" in flags:
        if "破折号解释式开头" in repeated:
            return "章首连续使用破折号解释式开头，AI味明显；请不用破折号补充说明，直接承接上一章的动作、对白、物件、证据、威胁或后果。"
        if _dash_count(first) >= 2:
            return "章首破折号使用偏多，容易把开篇写成解释/反转模板；请减少破折号，用动作、对白或证据自然承接上一章。"
    return ""


def _first_screen_hook_warning(text: str) -> str:
    first = first_paragraph(text, max_chars=220)
    screen = first_screen(text, max_chars=520)
    if not screen:
        return ""
    if _has_first_screen_hook(screen):
        return ""
    first_sentence = re.split(r"[。！？!?]\s*", first, maxsplit=1)[0].strip()
    if LOW_VALUE_OPENING_RE.search(first_sentence):
        return "章首有动作，但第一屏缺少问题、压力、异常、威胁、选择或反证，容易显得平。"
    flags = opening_pattern_flags(first)
    if flags:
        return "章首有时间、地点或环境信息，但第一屏缺少叙事钩子；时间和环境需要带出倒计时、异常、威胁、反证或代价。"
    return ""


def chapter_opening_warning(text: str, context: dict[str, Any]) -> str:
    current_flags = opening_pattern_flags(text)
    copied_outline = _copied_outline_opening_warning(text, context)
    if copied_outline:
        return copied_outline
    signature_warning = _opening_signature_warning(text, context)
    if signature_warning:
        return signature_warning
    rhetorical_warning = _opening_rhetorical_warning(text, context)
    if rhetorical_warning:
        return rhetorical_warning
    hook_warning = _first_screen_hook_warning(text)
    if hook_warning:
        return hook_warning
    if not current_flags:
        return ""
    recent = context.get("recent_chapter_openings")
    if not isinstance(recent, list):
        recent = []
    recent_flag_sets = []
    for item in recent[-3:]:
        if isinstance(item, dict):
            flags = item.get("pattern_flags") or opening_pattern_flags(str(item.get("opening") or ""))
            if flags:
                recent_flag_sets.append(set(str(flag) for flag in flags))
    repeated = sorted(set(current_flags).intersection(*recent_flag_sets)) if len(recent_flag_sets) >= 2 else []
    if repeated:
        return "章首连续使用" + "、".join(repeated) + "开头，AI味明显；请换成不同的第一屏策略，并让开头带出问题、压力、异常、威胁、选择或反证。"
    if len(current_flags) >= 2 and not _has_first_screen_hook(text):
        return "章首使用时间/地点/环境式静态开场，但第一屏没有形成问题、压力、异常、威胁、选择或反证。"
    return ""


def _opening_signature_warning(text: str, context: dict[str, Any]) -> str:
    current = opening_signature(text)
    recent_raw = context.get("recent_chapter_openings")
    if not isinstance(recent_raw, list):
        recent_raw = []
    recent: list[dict[str, Any]] = []
    for item in recent_raw[-5:]:
        if not isinstance(item, dict):
            continue
        sig = item.get("opening_signature")
        if isinstance(sig, dict):
            recent.append(sig)
    if not recent:
        return ""

    current_anchor = str(current.get("primary_surface_anchor") or "")
    if current_anchor and current_anchor not in {"其他", "问题/威胁/证据", "对白"}:
        recent_anchors = [
            str(sig.get("primary_surface_anchor") or "")
            for sig in recent
            if str(sig.get("primary_surface_anchor") or "")
        ]
        if recent_anchors.count(current_anchor) >= 2:
            return (
                f"章首表层锚点连续偏向“{current_anchor}”，容易形成同款开场；"
                "请把它降为背景，改由证据、对白、威胁、关系冲突、选择或现场异常发动第一屏。"
            )

    engine = str(current.get("opening_engine") or "")
    recent_engines = [
        str(sig.get("opening_engine") or "")
        for sig in recent[-3:]
        if str(sig.get("opening_engine") or "")
    ]
    if engine and engine != "其他" and recent_engines.count(engine) >= 2:
        return (
            f"章首剧情发动方式连续接近“{engine}”，需要换一种第一屏发动机；"
            "不要只替换词语，要换成不同的动作、对白、证据、威胁、关系压力或选择。"
        )

    shape = str(current.get("syntax_shape") or "")
    recent_shapes = [
        str(sig.get("syntax_shape") or "")
        for sig in recent[-4:]
        if str(sig.get("syntax_shape") or "")
    ]
    if shape and shape not in {"其他"} and recent_shapes.count(shape) >= 2:
        return f"章首句式形状连续接近“{shape}”，容易模板化；请换成不同句法和不同第一眼落点。"

    subject = str(current.get("subject_type") or "")
    recent_subjects = [
        str(sig.get("subject_type") or "")
        for sig in recent[-4:]
        if str(sig.get("subject_type") or "")
    ]
    if subject and subject == "人物" and recent_subjects.count(subject) >= 3:
        return "最近章首第一眼连续落在人物动作上，本章优先从物件、对白、缺席者、对手动作或现场异常切入。"
    return ""


def manuscript_quality_report(
    text: str,
    context: dict[str, Any] | None = None,
    *,
    chapter_number: int | None = None,
    chapter_title: Any = "",
    stage: str = "正文",
) -> dict[str, Any]:
    context = context or {}
    cleaned = str(text or "").strip()
    visible_chars = _visible_length(cleaned)
    blockers: list[str] = []
    fatal_blockers: list[str] = []
    warnings: list[str] = []
    observations: list[str] = []
    risk_flags: list[str] = []

    if not cleaned:
        fatal_blockers.append(f"{stage}为空，不能保存。")
    first_line = _first_nonempty_line(cleaned)
    if first_line and _looks_like_heading(first_line, chapter_number, chapter_title):
        fatal_blockers.append("正文第一行仍然包含章节号、章节名或标题行。")
    if _looks_like_structured_leak(cleaned):
        fatal_blockers.append("正文疑似混入 JSON、Markdown 代码块或结构化协议内容。")
    control_terms = internal_control_term_hits(cleaned)
    if control_terms:
        fatal_blockers.append("正文混入内部编辑或控制术语：" + "、".join(control_terms[:6]) + "。")
    if _looks_like_summary(cleaned, visible_chars):
        fatal_blockers.append("正文像章节摘要或提纲，不像完整章节。")

    length_problem = _length_problem(visible_chars, context.get("chapter_word_target"))
    if length_problem:
        if length_problem.startswith("严重"):
            fatal_blockers.append(length_problem)
        else:
            warnings.append(length_problem)

    ending_problem = _ending_problem(cleaned)
    if ending_problem:
        observations.append(ending_problem)

    template_hits: list[dict[str, int | str]] = []
    naturalness_report: dict[str, Any] = {}
    dash_warning = _dash_density_warning(cleaned)
    if dash_warning:
        observations.append(dash_warning)

    historical_hits = _explicit_historical_taboo_hits(cleaned, context)
    if historical_hits:
        observations.append("正文出现历史设定卡中明确标注的禁用词，请结合语境复核。")
        risk_flags.extend(_hit_labels(historical_hits))

    transition_warning = _transition_warning(cleaned, context)
    if transition_warning:
        observations.append(transition_warning)

    scene_continuity_problem = _scene_continuity_problem(cleaned, context)
    if scene_continuity_problem:
        observations.append(scene_continuity_problem)

    opening_contract_problem = _opening_contract_problem(cleaned, context)
    if opening_contract_problem:
        observations.append(opening_contract_problem)

    opening_warning = chapter_opening_warning(cleaned, context)
    if opening_warning:
        observations.append(opening_warning)

    ending_warning = chapter_ending_warning(cleaned, context)
    if ending_warning:
        observations.append(ending_warning)
    observations.extend(paragraph_structure_warnings(cleaned))

    return {
        "stage": stage,
        "blockers": _dedupe([*fatal_blockers, *blockers]),
        "fatal_blockers": _dedupe(fatal_blockers),
        "warnings": _dedupe(warnings),
        "observations": _dedupe(observations),
        "template_hits": template_hits,
        "naturalness_report": naturalness_report,
        "historical_hits": historical_hits,
        "risk_flags": _dedupe(risk_flags),
        "control_term_hits": control_terms,
        "length_problem": "" if length_problem and length_problem.startswith("严重") else length_problem,
        "visible_chars": visible_chars,
        "opening_mode": detect_opening_mode(cleaned),
        "opening_signature": opening_signature(cleaned),
        "ending_signature": ending_signature(cleaned),
    }


def internal_control_term_hits(text: str) -> list[str]:
    content = str(text or "")
    hits = [term for term in INTERNAL_CONTROL_TERMS if term in content]
    if CONTEXTUAL_CONTROL_TERM_RE.search(content):
        hits.append("锚点")
    return _dedupe(hits)


def quality_summary(report: dict[str, Any] | None) -> str:
    if not isinstance(report, dict):
        return ""
    parts = [f"{report.get('stage') or '正文'}：{report.get('visible_chars') or 0} 字符"]
    blockers = report.get("blockers") or []
    warnings = report.get("warnings") or []
    parts.append(f"阻断 {len(blockers)} 项")
    parts.append(f"警告 {len(warnings)} 项")
    return "，".join(parts)


def text_similarity(left: str, right: str) -> float:
    left_sig = _signature(left)
    right_sig = _signature(right)
    if not left_sig or not right_sig:
        return 0.0
    return SequenceMatcher(None, left_sig, right_sig).ratio()


def repeated_text_warnings(
    text: str,
    recent_chapters: Iterable[dict],
    *,
    threshold: float = 0.68,
) -> list[str]:
    warnings: list[str] = []
    for chapter in recent_chapters:
        previous_text = str(chapter.get("final_text") or chapter.get("draft") or "")
        ratio = text_similarity(text, previous_text)
        if ratio >= threshold:
            number = chapter.get("chapter_number") or "前文"
            warnings.append(f"与第{number}章正文相似度过高（{ratio:.0%}）")
    return warnings


def _visible_length(text: str) -> int:
    return len(re.sub(r"\s+", "", text or ""))


def _first_nonempty_line(text: str) -> str:
    for line in str(text or "").splitlines():
        stripped = line.strip()
        if stripped:
            return stripped
    return ""


def _looks_like_heading(line: str, chapter_number: int | None, chapter_title: Any) -> bool:
    compact = _signature(line)
    title = _signature(str(chapter_title or ""))
    if title and compact == title:
        return True
    if _HEADING_LINE_RE.match(line) and len(compact) <= 40:
        return True
    if chapter_number is not None and re.match(rf"^\s*第\s*{int(chapter_number)}\s*章", line):
        return True
    return False


def _looks_like_structured_leak(text: str) -> bool:
    head = text.lstrip()[:300]
    if head.startswith(("```", "{", "[")):
        return True
    return any(marker in head for marker in ['"chapter_number"', '"summary"', '"handoff"', "```json"])


def _looks_like_summary(text: str, visible_chars: int) -> bool:
    head = text[:160]
    summary_markers = [
        "本章主要",
        "这一章主要",
        "本章讲述",
        "本章内容",
        "本章摘要",
        "章节摘要",
        "章节细纲",
        "本章细纲",
        "任务单",
        "本章目标",
        "核心冲突",
        "出场人物",
    ]
    if visible_chars < 260:
        return any(phrase in head for phrase in summary_markers)
    return visible_chars < 900 and any(phrase in head for phrase in summary_markers[:6])


def _length_problem(visible_chars: int, target: Any) -> str:
    if not isinstance(target, dict):
        return "正文长度偏短，可能不像完整章节。" if visible_chars < 800 else ""
    minimum = _int_or_none(target.get("min"))
    maximum = _int_or_none(target.get("max"))
    strict = bool(target.get("strict"))
    if strict and minimum and visible_chars < int(minimum * 0.55):
        return f"严重字数不足：当前约 {visible_chars} 字符，建议至少 {minimum}。"
    if minimum and visible_chars < int(minimum * 0.85):
        return f"字数偏低：当前约 {visible_chars} 字符，建议范围下限 {minimum}。"
    if maximum and visible_chars > int(maximum * 1.35):
        return f"字数明显偏高：当前约 {visible_chars} 字符，建议范围上限 {maximum}。"
    if not minimum and visible_chars < 800:
        return "正文长度偏短，可能不像完整章节。"
    return ""


def _ending_problem(text: str) -> str:
    tail = text[-240:]
    for phrase in EMPTY_ENDING_PHRASES:
        if phrase in tail:
            return f"章末使用空泛收束：{phrase}。"
    compact_tail = re.sub(r"\s+", "", tail)
    if any(word in compact_tail for word in ABSTRACT_ENDING_WORDS) and not _has_concrete_ending_anchor(compact_tail):
        return "章末落在抽象氛围或心理判断上，没有形成来自本章事件的自然切点。"
    return ""


def _has_concrete_ending_anchor(tail: str) -> bool:
    if "“" in tail or "”" in tail or '"' in tail:
        return True
    if CONCRETE_ENDING_ACTION_RE.search(tail) and any(word in tail for word in CONCRETE_ENDING_WORDS):
        return True
    return False


def _ending_anchor_type(tail: str) -> str:
    counts = {
        label: sum(1 for word in words if word in tail)
        for label, words in ENDING_ANCHOR_GROUPS.items()
    }
    best_label = ""
    best_count = 0
    for label, count in counts.items():
        if count > best_count:
            best_label = label
            best_count = count
    if best_label:
        return best_label
    if any(word in tail for word in ABSTRACT_ENDING_WORDS):
        return "抽象/氛围"
    return "其他"


def _ending_concrete_anchors(tail: str) -> list[str]:
    anchors: list[str] = []
    for words in ENDING_ANCHOR_GROUPS.values():
        anchors.extend(word for word in words if word in tail)
    anchors.extend(word for word in CONCRETE_ENDING_WORDS if word in tail)
    return _dedupe(anchors)[:8]


def _transition_warning(text: str, context: dict[str, Any]) -> str:
    bridge = context.get("chapter_bridge_pack")
    if isinstance(bridge, dict) and bridge:
        if bool(bridge.get("allowed_shift")):
            return ""
        pressure = str(bridge.get("unresolved_pressure") or "").strip()
        next_beat = str(bridge.get("required_next_beat") or "").strip()
        first = first_screen(text, max_chars=520)
        if first and not _text_mentions_anchor(first, " ".join(item for item in [pressure, next_beat] if item)):
            return "开篇没有处理上一章留下的具体压力或下一拍任务，疑似只借用了表面名词重新开场。"
        return ""
    contract = context.get("chapter_transition_contract")
    if not isinstance(contract, dict) or not contract:
        return ""
    anchor = str(contract.get("must_use_concrete_anchor") or "").strip()
    if not anchor:
        return ""
    first = first_screen(text, max_chars=520)
    if not _text_mentions_anchor(first, anchor):
        return "开篇可能没有接住上一章接力棒中的具体锚点。"
    return ""


def _scene_continuity_problem(text: str, context: dict[str, Any]) -> str:
    bridge = context.get("chapter_bridge_pack")
    if isinstance(bridge, dict) and bridge:
        if bool(bridge.get("allowed_shift")):
            return ""
        screen = first_screen(text, max_chars=560)
        tail = str(bridge.get("previous_tail_excerpt") or "").strip()
        pressure = str(bridge.get("unresolved_pressure") or "").strip()
        if (
            screen
            and tail
            and not _text_mentions_anchor(screen, f"{tail} {pressure}")
            and _looks_like_protagonist_reset(screen, context)
        ):
            return "章首没有延续上一章末段的行动后果或未解决压力，疑似重新开场。"
        return ""
    contract = context.get("chapter_transition_contract")
    if not isinstance(contract, dict) or not contract:
        return ""
    if bool(contract.get("allowed_shift")):
        return ""
    screen = first_screen(text, max_chars=560)
    if not screen:
        return ""
    last_visible = str(contract.get("last_visible_beat") or "").strip()
    required_next = str(contract.get("required_next_beat") or contract.get("required_first_paragraph") or "").strip()
    anchor_text = " ".join(part for part in [last_visible, required_next] if part)
    if anchor_text and not _text_mentions_anchor(screen, anchor_text):
        return "章首没有接住上一章最后可见画面，疑似重新开场；第一屏必须出现上一章留下的人、物、动作、证据、威胁或现场后果。"
    if _looks_like_protagonist_reset(screen, context):
        return "章首疑似使用“主角名+普通动作”重新开场；请改成上一章最后画面的下一拍动作或物件/对白/威胁承接。"
    return ""


def _opening_contract_problem(text: str, context: dict[str, Any]) -> str:
    detail = _outline_detail(context)
    screen = first_screen(text, max_chars=560)
    if not screen or not detail:
        return ""

    debt = str(detail.get("continuity_debt") or detail.get("previous_anchor") or "").strip()
    if debt and not _text_mentions_anchor(screen, debt) and _looks_like_protagonist_reset(screen, context):
        return "前 300 字没有处理章节任务单中的承接债，容易让上下章断裂。"

    trigger = str(detail.get("opening_trigger") or "").strip()
    if trigger and not _text_mentions_anchor(screen, trigger) and not _has_first_screen_hook(screen):
        return "前 300 字没有兑现章节任务单中的开头触发事件。"

    expected_mode = str(detail.get("opening_mode") or "").strip()
    actual_mode = detect_opening_mode(screen)
    if expected_mode and expected_mode in OPENING_MODE_VALUES and actual_mode != expected_mode:
        if expected_mode not in {"其他"}:
            if actual_mode not in OPENING_MODE_COMPATIBLE.get(expected_mode, set()):
                return f"章首开头方式偏离任务单：要求“{expected_mode}”，实际更像“{actual_mode}”。"

    recent_modes = [
        str(item.get("opening_mode") or "").strip()
        for item in context.get("recent_chapter_openings") or []
        if isinstance(item, dict) and str(item.get("opening_mode") or "").strip()
    ]
    if actual_mode != "其他" and len(recent_modes) >= 2 and all(mode == actual_mode for mode in recent_modes[-2:]):
        return f"章首开头方式连续重复为“{actual_mode}”，需要换一种第一屏策略。"

    return ""


def _outline_detail(context: dict[str, Any]) -> dict[str, Any]:
    chapter = context.get("chapter")
    if not isinstance(chapter, dict):
        return {}
    detail = chapter.get("outline_detail")
    return detail if isinstance(detail, dict) else {}


def _text_mentions_anchor(text: str, anchor: str) -> bool:
    tokens = _anchor_tokens(anchor)
    if tokens and any(token in text for token in tokens[:8]):
        return True
    anchor_keywords = [word for word in ANCHOR_KEYWORDS if word in anchor]
    if len(anchor_keywords) == 1 and anchor_keywords[0] in text:
        return True
    if len(anchor_keywords) >= 2 and sum(1 for word in anchor_keywords if word in text) >= 2:
        return True
    if _shared_chinese_terms(text, anchor) >= 2:
        return True
    return False


def _looks_like_protagonist_reset(first: str, context: dict[str, Any]) -> bool:
    first_sentence = re.split(r"[。！？!?]\s*", first_paragraph(first, max_chars=220), maxsplit=1)[0].strip()
    if not first_sentence:
        return False
    names = _protagonist_names(context)
    if not names:
        names = ["秦桧", "主角"]
    if not any(first_sentence.startswith(name) for name in names):
        return False
    if _has_first_screen_hook(first):
        return False
    if any(word in first_sentence[:120] for word in ["没有起身", "没有立刻", "停在", "递来", "接过", "拆开", "展开", "便条", "脚步", "门闩", "封条", "铜镇尺"]):
        return False
    reset_verbs = [
        "走到",
        "站在",
        "坐在",
        "看着",
        "望见",
        "睁眼",
        "抬头",
        "低头",
        "伸手",
        "用指尖",
        "在轿中",
        "从",
        "将",
        "把",
    ]
    return any(verb in first_sentence[:80] for verb in reset_verbs)


def _protagonist_names(context: dict[str, Any]) -> list[str]:
    result: list[str] = []
    for item in context.get("characters") or []:
        if not isinstance(item, dict):
            continue
        role = str(item.get("role") or "")
        name = str(item.get("name") or "").strip()
        if name and ("主角" in role or role.lower() == "protagonist"):
            result.append(name)
    return result[:3]


def _copied_outline_opening_warning(text: str, context: dict[str, Any]) -> str:
    first = first_paragraph(text, max_chars=120)
    if not opening_pattern_flags(first):
        return ""
    chapter = context.get("chapter")
    if not isinstance(chapter, dict):
        return ""
    detail = chapter.get("outline_detail")
    if not isinstance(detail, dict):
        detail = {}
    candidates = [
        detail.get("story_time"),
        detail.get("outline"),
        chapter.get("outline"),
    ]
    first_sig = _opening_signature(first)
    for candidate in candidates:
        candidate_text = str(candidate or "").strip()
        if not candidate_text:
            continue
        candidate_sig = _opening_signature(candidate_text)
        if candidate_sig and (
            first_sig.startswith(candidate_sig[:18])
            or candidate_sig.startswith(first_sig[:18])
            or SequenceMatcher(None, first_sig[:60], candidate_sig[:60]).ratio() >= 0.72
        ):
            return "正文开头疑似照抄细纲或 story_time 的时间地点说明；请改成有叙事钩子的第一屏，让时间、地点、动作或环境带出问题、压力、异常、威胁、选择或反证。"
    return ""


def _opening_signature(text: str) -> str:
    first = first_paragraph(text, max_chars=120)
    first_sentence = re.split(r"[。！？!?]\s*", first, maxsplit=1)[0]
    return _signature(first_sentence)


def _anchor_tokens(anchor: str) -> list[str]:
    chunks = re.split(r"[，,。！？；;：:\s、]+", anchor)
    tokens: list[str] = []
    for chunk in chunks:
        cleaned = chunk.strip("“”\"'（）()")
        if not cleaned:
            continue
        if 2 <= len(cleaned) <= 18:
            tokens.append(cleaned)
            continue
        tokens.extend(re.findall(r"[\u4e00-\u9fff]{2,6}(?:册|稿|条|纸|信|令|文|印|石|门|窗|鼓|声|影|官|吏|人|案|房|角|页|名|帖|录|簿|抄本|封条|便条)", cleaned))
    return _dedupe(tokens)[:10]


def _shared_chinese_terms(text: str, anchor: str) -> int:
    text_terms = set(re.findall(r"[\u4e00-\u9fff]{2,6}", str(text or "")))
    anchor_terms = {
        term
        for term in re.findall(r"[\u4e00-\u9fff]{2,6}", str(anchor or ""))
        if not _is_weak_anchor_term(term)
    }
    return len(text_terms.intersection(anchor_terms))


def _is_weak_anchor_term(term: str) -> bool:
    weak_terms = {
        "下一章",
        "第一句",
        "第一段",
        "必须",
        "接住",
        "承接",
        "画面",
        "立刻",
        "随后",
        "方向",
        "是否",
        "决定",
        "没有",
        "一个",
        "这一",
        "那个",
        "正是",
        "仍在",
        "尚未",
    }
    return term in weak_terms or len(term) <= 1


def _explicit_historical_taboo_hits(text: str, context: dict[str, Any]) -> list[dict[str, int | str]]:
    specialist = context.get("history_specialist")
    if not isinstance(specialist, dict) or not specialist.get("enabled"):
        return []
    profile = specialist.get("profile") if isinstance(specialist.get("profile"), dict) else {}
    raw_terms = str(profile.get("taboo_words") or "").strip()
    if not raw_terms:
        return []
    terms = _dedupe(re.split(r"[\s,，、;；]+", raw_terms))
    return [
        {"phrase": f"设定卡禁用词：{term}", "count": text.count(term)}
        for term in terms
        if term and term in text
    ]


def _hit_labels(hits: list[dict[str, int | str]]) -> list[str]:
    labels = []
    for item in hits:
        phrase = str(item.get("phrase") or "").strip()
        count = item.get("count")
        if phrase:
            labels.append(f"{phrase}×{count}")
    return labels


def _dedupe(items: Iterable[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for item in items:
        text = str(item or "").strip()
        if text and text not in seen:
            seen.add(text)
            result.append(text)
    return result


def _int_or_none(value: Any) -> int | None:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def _signature(text: str) -> str:
    normalized = re.sub(r"\s+", "", text)
    normalized = re.sub(r"第\s*\d+\s*章", "第N章", normalized)
    normalized = re.sub(r"[A-Z]-\d+", "X-N", normalized)
    normalized = re.sub(r"\d+", "N", normalized)
    return normalized
