import type { Chapter } from "../../types";
import { fieldLabel, readable, safeJson } from "../../utils/format";

function toStringList(value: unknown): string[] {
  if (Array.isArray(value)) {
    return value.map((item) => String(item || "").trim()).filter(Boolean);
  }
  if (typeof value === "string" && value.trim()) {
    return value
      .split(/[、,，\n]+/)
      .map((item) => item.trim())
      .filter(Boolean);
  }
  return [];
}

function renderCardValue(value: unknown): string {
  if (typeof value === "string") return value.trim();
  if (typeof value === "number" || typeof value === "boolean") return String(value);
  return readable(value);
}

export function TaskStructuredView({
  chapter,
  fallback,
}: {
  chapter?: Chapter;
  fallback?: string;
}) {
  if (!chapter) return <p className="revision-empty">未载入章节。</p>;

  const detail = safeJson(chapter.outline_json, {}) as Record<string, unknown>;
  const source: Record<string, unknown> = {
    outline: chapter.outline,
    ending_hook: chapter.ending_hook,
    handoff: chapter.handoff,
    ...detail,
  };

  const goal = String(source.chapter_goal || "").trim();
  const outline = String(source.outline || "").trim();
  const conflict = String(source.conflict || "").trim();
  const payoff = String(source.chapter_payoff || "").trim();
  const hook = String(source.ending_hook || "").trim();
  const handoff = String(source.handoff || source.next_opening_action || "").trim();
  const characters = toStringList(source.characters_present);
  const scenes = Array.isArray(source.scene_cards)
    ? (source.scene_cards as Array<Record<string, unknown>>)
    : (safeJson(chapter.scene_cards_json, []) as Array<Record<string, unknown>>);

  const hasStructured = Boolean(goal || outline || conflict || hook || characters.length || scenes.length);

  if (!hasStructured) {
    return <pre className="readable">{fallback || "暂无本章任务单。"}</pre>;
  }

  return (
    <>
      {goal && (
        <div className="info-card">
          <span className="info-card-label">本章目标</span>
          <p className="info-card-body">{goal}</p>
        </div>
      )}
      {outline && (
        <div className="info-card">
          <span className="info-card-label">剧情概要</span>
          <p className="info-card-body">{outline}</p>
        </div>
      )}
      {conflict && (
        <div className="info-card">
          <span className="info-card-label">核心冲突</span>
          <p className="info-card-body">{conflict}</p>
        </div>
      )}
      {characters.length > 0 && (
        <div className="info-card">
          <span className="info-card-label">出场人物</span>
          <div className="tag-list">
            {characters.map((name) => (
              <span className="soft-tag accent" key={name}>
                {name}
              </span>
            ))}
          </div>
        </div>
      )}
      {scenes.length > 0 && (
        <div className="info-card">
          <span className="info-card-label">场景推进（{scenes.length} 幕）</span>
          {scenes.map((scene, index) => (
            <p className="info-card-body" key={index}>
              <strong>场景 {index + 1}：</strong>
              {String(scene.scene_goal || scene.goal || readable(scene))}
            </p>
          ))}
        </div>
      )}
      {(payoff || hook) && (
        <div className="info-card">
          <span className="info-card-label">{hook ? "章尾收束与钩子" : "本章回报"}</span>
          <p className="info-card-body">{[payoff, hook].filter(Boolean).join("\n")}</p>
        </div>
      )}
      {handoff && (
        <div className="info-card">
          <span className="info-card-label">下一章承接</span>
          <p className="info-card-body">{handoff}</p>
        </div>
      )}
    </>
  );
}

export function ContinuityStructuredView({
  loading,
  context,
  fallback,
}: {
  loading: boolean;
  context: Record<string, unknown> | null;
  fallback: string;
}) {
  if (loading) return <p className="revision-empty">正在构建本章衔接上下文...</p>;
  if (!context || !Object.keys(context).length) {
    return <pre className="readable">{fallback || "暂无上下章衔接信息。"}</pre>;
  }

  const prioritizedKeys = [
    "previous_chapter_ending",
    "previous_ending",
    "continuity_debt",
    "previous_handoff",
    "previous_summary",
    "active_plot_threads",
    "recent_timeline",
    "next_chapter_preview",
  ];

  const entries = prioritizedKeys
    .filter((key) => context[key] != null && String(context[key]).trim() !== "")
    .map((key) => [key, context[key]] as const);

  if (!entries.length) {
    return <pre className="readable">{fallback || readable(context)}</pre>;
  }

  const customLabels: Record<string, string> = {
    previous_chapter_ending: "上一章末尾原文",
    previous_ending: "上一章收尾",
    previous_handoff: "上一章交接任务",
    previous_summary: "前文摘要",
    active_plot_threads: "未回收伏笔",
    recent_timeline: "近期时间线",
    next_chapter_preview: "下一章铺垫方向",
  };

  return (
    <>
      {entries.map(([key, value]) => (
        <div className="info-card" key={key}>
          <span className="info-card-label">{customLabels[key] || fieldLabel(key)}</span>
          <p className="info-card-body">{renderCardValue(value)}</p>
        </div>
      ))}
    </>
  );
}

export function MemoryStructuredView({
  chapter,
  fallback,
}: {
  chapter?: Chapter;
  fallback?: string;
}) {
  const memory = safeJson(chapter?.memory_json, null) as Record<string, unknown> | null;
  if (!memory || typeof memory !== "object" || !Object.keys(memory).length) {
    return (
      <p className="revision-empty">
        {fallback && fallback !== "暂无内容。"
          ? fallback
          : "本章尚未写入记忆。确认保存最终稿后，点击顶部「写入记忆」即可提取人物变化与伏笔状态。"}
      </p>
    );
  }

  const summary = String(memory.summary || "").trim();
  const endingHook = String(memory.ending_hook || "").trim();
  const handoff = String(memory.handoff || memory.next_continuity_debt || "").trim();
  const keyEvents = toStringList(memory.key_events || memory.events);
  const newForeshadowing = toStringList(memory.new_foreshadowing || memory.foreshadowing);
  const resolvedForeshadowing = toStringList(memory.resolved_foreshadowing);
  const remainingEntries = Object.entries(memory).filter(
    ([key, value]) =>
      ![
        "summary",
        "ending_hook",
        "handoff",
        "next_continuity_debt",
        "key_events",
        "events",
        "new_foreshadowing",
        "foreshadowing",
        "resolved_foreshadowing",
      ].includes(key) &&
      value != null &&
      String(value).trim() !== "" &&
      !(Array.isArray(value) && value.length === 0),
  );

  return (
    <>
      {summary && (
        <div className="info-card">
          <span className="info-card-label">章节摘要</span>
          <p className="info-card-body">{summary}</p>
        </div>
      )}
      {keyEvents.length > 0 && (
        <div className="info-card">
          <span className="info-card-label">关键事件</span>
          {keyEvents.map((event, index) => (
            <p className="info-card-body" key={index}>
              {index + 1}. {event}
            </p>
          ))}
        </div>
      )}
      {newForeshadowing.length > 0 && (
        <div className="info-card">
          <span className="info-card-label">新埋伏笔</span>
          <div className="tag-list">
            {newForeshadowing.map((item, idx) => (
              <span className="soft-tag accent" key={idx}>
                {item}
              </span>
            ))}
          </div>
        </div>
      )}
      {resolvedForeshadowing.length > 0 && (
        <div className="info-card">
          <span className="info-card-label">已回收伏笔</span>
          <div className="tag-list">
            {resolvedForeshadowing.map((item, idx) => (
              <span className="soft-tag" key={idx}>
                {item}
              </span>
            ))}
          </div>
        </div>
      )}
      {(endingHook || handoff) && (
        <div className="info-card">
          <span className="info-card-label">承接下章</span>
          <p className="info-card-body">{[endingHook, handoff].filter(Boolean).join("\n")}</p>
        </div>
      )}
      {remainingEntries.slice(0, 4).map(([key, value]) => (
        <div className="info-card" key={key}>
          <span className="info-card-label">{fieldLabel(key)}</span>
          <p className="info-card-body">{renderCardValue(value)}</p>
        </div>
      ))}
    </>
  );
}
