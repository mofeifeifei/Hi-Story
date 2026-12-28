import { useDeferredValue, useEffect, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Plus, Save, Search, Trash2 } from "lucide-react";
import { confirmAction } from "../components/ConfirmDialog";
import { EmptyState } from "../components/EmptyState";
import { PageHeader } from "../components/PageHeader";
import { Select } from "../components/Select";
import { api } from "../services/api";
import { refreshWork } from "../services/cache";
import { useAppStore } from "../stores/appStore";

type Item = Record<string, unknown>;
type PageData = { items: Item[]; page: number; page_size: number; total: number };
type FieldType = "text" | "number" | "area" | "check";
type Category = {
  label: string;
  title: (item: Item) => string;
  single?: boolean;
  fields: Array<[string, string, FieldType]>;
};

const categories: Record<string, Category> = {
  characters: {
    label: "人物",
    title: (x) => String(x.name || "未命名人物"),
    fields: [
      ["name", "姓名", "text"],
      ["role", "定位", "text"],
      ["personality", "性格", "area"],
      ["goal", "目标", "area"],
      ["secret", "秘密", "area"],
      ["speaking_style", "说话风格", "area"],
      ["relationship", "人物关系", "area"],
      ["current_goal", "当前目标", "area"],
      ["current_fear", "当前恐惧", "area"],
      ["current_state", "当前状态", "area"],
      ["arc_stage", "成长阶段", "text"],
      ["arc_notes", "成长备注", "area"],
    ],
  },
  world_rules: {
    label: "世界规则",
    title: (x) => String(x.rule_name || "未命名规则"),
    fields: [
      ["rule_name", "规则名称", "text"],
      ["rule_content", "规则内容", "area"],
      ["limitations", "限制条件", "area"],
      ["forbidden_changes", "禁止改动", "area"],
    ],
  },
  plot_threads: {
    label: "伏笔",
    title: (x) => String(x.content || "未命名伏笔"),
    fields: [
      ["first_chapter", "首次出现章节", "number"],
      ["content", "伏笔内容", "area"],
      ["status", "状态", "text"],
      ["planned_resolve_chapter", "计划回收章节", "number"],
      ["actual_resolve_chapter", "实际回收章节", "number"],
    ],
  },
  timeline: {
    label: "时间线",
    title: (x) => String(x.event || "未命名事件"),
    fields: [
      ["chapter_number", "章节", "number"],
      ["story_time", "故事时间", "text"],
      ["event", "事件", "area"],
      ["characters_involved", "涉及人物", "area"],
    ],
  },
  historical_profile: {
    label: "历史设定卡",
    title: (x) => String(x.dynasty || x.period || "历史设定卡"),
    single: true,
    fields: [
      ["dynasty", "朝代", "text"],
      ["period", "具体时期", "text"],
      ["year_range", "年份范围", "text"],
      ["current_ruler", "当前君主或政权", "text"],
      ["historical_stage", "历史阶段", "area"],
      ["political_context", "政局背景", "area"],
      ["official_system", "官制总览", "area"],
      ["military_system", "军制兵制", "area"],
      ["social_order", "阶层与礼法", "area"],
      ["daily_life", "衣食住行", "area"],
      ["currency", "货币", "area"],
      ["geo_notes", "地理与地名", "area"],
      ["language_style", "语言风格", "area"],
      ["taboo_words", "禁用现代词", "area"],
      ["fiction_boundary", "虚构边界", "area"],
      ["locked_facts", "不可改历史事实", "area"],
      ["source_notes", "资料备注", "area"],
    ],
  },
  historical_facts: {
    label: "历史事实",
    title: (x) => String(x.name || x.content || "未命名历史事实"),
    fields: [
      ["chapter_number", "来源章节", "number"],
      ["category", "分类", "text"],
      ["name", "名称", "text"],
      ["content", "事实内容", "area"],
      ["source_type", "来源类型", "text"],
      ["certainty", "可信度", "text"],
      ["fictionalized", "是否虚构", "check"],
      ["chapter_impact", "本章影响", "area"],
      ["future_constraint", "后续约束", "area"],
    ],
  },
  chapter_notes: {
    label: "章节批注",
    title: (x) => `第 ${x.chapter_number || "?"} 章 · ${x.note_type || "批注"}`,
    fields: [
      ["chapter_number", "章节", "number"],
      ["note_type", "批注类型", "text"],
      ["content", "批注内容", "area"],
    ],
  },
};

export function LibraryPage() {
  const store = useAppStore();
  const queryClient = useQueryClient();
  const workId = store.selectedWorkId;
  const workTask = store.tasks.some((task) => Number(task.workId || 0) === Number(workId));
  const [kind, setKind] = useState("characters");
  const [selectedId, setSelectedId] = useState<number | "new" | null>(null);
  const [draft, setDraft] = useState<Item>({});
  const [search, setSearch] = useState("");
  const deferredSearch = useDeferredValue(search.trim());
  const [page, setPage] = useState(1);
  const [characterScope, setCharacterScope] = useState("valid");
  const [dirty, setDirty] = useState(false);
  const [saving, setSaving] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const pageSize = 50;
  const def = categories[kind];

  const countsQuery = useQuery({
    queryKey: ["library-counts", workId],
    queryFn: () => api<Record<string, number>>(`/api/works/${workId}/library/counts`),
    enabled: Boolean(workId),
  });
  const pageQuery = useQuery({
    queryKey: ["library-page", workId, kind, page, deferredSearch, characterScope],
    queryFn: () =>
      api<PageData>(
        `/api/works/${workId}/library/${kind}/items?page=${page}&page_size=${pageSize}&q=${encodeURIComponent(deferredSearch)}&scope=${kind === "characters" ? characterScope : "valid"}`,
      ),
    enabled: Boolean(workId),
  });
  const detailQuery = useQuery({
    queryKey: ["library-item", workId, kind, selectedId],
    queryFn: () => api<Item>(`/api/works/${workId}/library/${kind}/items/${selectedId}`),
    enabled: Boolean(workId && typeof selectedId === "number" && !def.single),
  });

  useEffect(() => {
    setPage(1);
    setSelectedId(null);
    setDraft({});
    setDirty(false);
  }, [kind, characterScope, workId]);

  useEffect(() => {
    setPage(1);
  }, [deferredSearch]);

  useEffect(() => {
    store.setNavigationGuard(dirty ? () => window.confirm("当前资料有未保存修改。确定离开当前页面吗？") : null);
    return () => store.setNavigationGuard(null);
  }, [dirty]);

  useEffect(() => {
    if (def.single && pageQuery.data && !dirty) setDraft(pageQuery.data.items[0] || {});
  }, [def.single, pageQuery.data, dirty]);

  useEffect(() => {
    if (detailQuery.data && Number(detailQuery.data.id || 0) === Number(selectedId) && !dirty) {
      setDraft(detailQuery.data);
    }
  }, [detailQuery.data, selectedId, dirty]);

  async function confirmDiscard() {
    if (!dirty) return true;
    return confirmAction("当前资料尚未保存，切换后会放弃未保存修改。确定继续吗？", {
      title: "放弃未保存修改",
      confirmLabel: "放弃并切换",
    });
  }

  async function chooseKind(next: string) {
    if (next === kind || !(await confirmDiscard())) return;
    setDirty(false);
    setKind(next);
  }

  async function chooseScope(next: string) {
    if (next === characterScope || !(await confirmDiscard())) return;
    setDirty(false);
    setCharacterScope(next);
  }

  async function chooseItem(id: number, item: Item) {
    if (!(await confirmDiscard())) return;
    setDirty(false);
    if (def.single) setDraft(item);
    else {
      setDraft({});
      setSelectedId(id);
    }
  }

  async function createItem() {
    if (!(await confirmDiscard())) return;
    setDirty(false);
    setSelectedId("new");
    setDraft({});
  }

  async function refreshCategory() {
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: ["library-page", workId, kind] }),
      queryClient.invalidateQueries({ queryKey: ["library-counts", workId] }),
    ]);
  }

  async function save() {
    if (!workId || saving || workTask) {
      if (workTask && !saving) store.notify("当前作品仍有任务运行，暂时不能保存资料。", "warning");
      return;
    }
    setSaving(true);
    try {
      const data = await api<{ id: number; item?: Item }>(`/api/works/${workId}/library/${kind}/item`, {
        method: "POST",
        body: draft,
      });
      const item = data.item || { ...draft, id: data.id };
      if (!def.single) queryClient.setQueryData(["library-item", workId, kind, data.id], item);
      else
        queryClient.setQueryData(["library-page", workId, kind, page, deferredSearch, characterScope], {
          items: [item],
          page: 1,
          page_size: 1,
          total: 1,
        });
      setSelectedId(def.single ? null : data.id);
      setDraft(item);
      setDirty(false);
      await refreshWork(queryClient, workId);
      store.notify("资料已保存。", "success");
    } catch (error) {
      store.notify((error as Error).message, "danger");
    } finally {
      setSaving(false);
    }
  }

  async function remove() {
    if (!workId || !draft.id || def.single || deleting || workTask) return;
    const ok = await confirmAction(`确定删除这条${def.label}记录？删除后无法恢复。`, {
      title: `删除${def.label}`,
      confirmLabel: "删除记录",
      tone: "danger",
    });
    if (!ok) return;
    setDeleting(true);
    try {
      await api(`/api/works/${workId}/library/${kind}/items/${draft.id}`, { method: "DELETE" });
      setSelectedId(null);
      setDraft({});
      setDirty(false);
      await refreshCategory();
      store.notify("资料已删除。", "success");
    } catch (error) {
      store.notify((error as Error).message, "danger");
    } finally {
      setDeleting(false);
    }
  }

  if (!workId) {
    return (
      <div className="page">
        <PageHeader title="资料库" />
        <EmptyState title="还没有选中作品" description="选择作品后，人物、世界规则、伏笔与时间线会集中管理在这里。" />
      </div>
    );
  }

  const items = pageQuery.data?.items || [];
  const total = pageQuery.data?.total || 0;
  const totalPages = Math.max(1, Math.ceil(total / pageSize));
  const showEditor = def.single || selectedId === "new" || Boolean(selectedId);
  const pending = saving || deleting;

  return (
    <div className="page">
      <PageHeader
        title="资料库"
        description="按分类检索人物、伏笔、设定与时间线"
        actions={
          <>
            <button
              className="btn"
              type="button"
              disabled={def.single || workTask || pending}
              onClick={() => void createItem()}
            >
              <Plus size={15} />
              新增{def.label}
            </button>
            <button
              className="btn primary"
              type="button"
              disabled={!showEditor || detailQuery.isLoading || workTask || pending}
              onClick={() => void save()}
            >
              <Save size={15} />
              {saving ? "保存中..." : "保存当前资料"}
            </button>
          </>
        }
      />

      <div className="library-layout">
        <aside className="library-categories">
          {Object.entries(categories).map(([key, item]) => (
            <button
              type="button"
              className={kind === key ? "active" : ""}
              disabled={pending}
              key={key}
              onClick={() => void chooseKind(key)}
            >
              <span>{item.label}</span>
              <strong>{countsQuery.data?.[key] ?? "-"}</strong>
            </button>
          ))}
        </aside>

        <aside className="library-list">
          <div className="rail-search">
            <div className="search-box">
              <Search size={15} />
              <input
                className="input"
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                placeholder={`搜索${def.label}`}
                disabled={def.single || pending}
              />
            </div>
            {kind === "characters" && (
              <Select
                className="library-scope"
                size="sm"
                value={characterScope}
                disabled={pending}
                ariaLabel="人物范围"
                options={[
                  { value: "valid", label: "全部有效人物" },
                  { value: "auto", label: "自动发现人物" },
                  { value: "invalid", label: `异常空记录（${countsQuery.data?.characters_invalid || 0}）` },
                ]}
                onChange={(next) => void chooseScope(next)}
              />
            )}
          </div>

          <div className="library-items">
            {pageQuery.isLoading ? (
              <p className="list-empty">正在加载...</p>
            ) : (
              items.map((item) => {
                const id = Number(item.id || 0);
                return (
                  <button
                    type="button"
                    className={selectedId === id ? "active" : ""}
                    disabled={pending}
                    key={id || kind}
                    onClick={() => void chooseItem(id, item)}
                  >
                    <strong>{def.title(item)}</strong>
                    <small>{item.updated_at ? `更新：${String(item.updated_at).slice(0, 16)}` : def.label}</small>
                  </button>
                );
              })
            )}
            {!pageQuery.isLoading && !items.length && <p className="list-empty">暂无{def.label}记录</p>}
          </div>

          {totalPages > 1 && (
            <div className="pager">
              <button className="btn small" type="button" disabled={pending || page === 1} onClick={() => setPage(page - 1)}>
                上一页
              </button>
              <span>
                {page} / {totalPages} · 共 {total} 条
              </span>
              <button
                className="btn small"
                type="button"
                disabled={pending || page >= totalPages}
                onClick={() => setPage(page + 1)}
              >
                下一页
              </button>
            </div>
          )}
        </aside>

        <main className="library-editor">
          {showEditor ? (
            detailQuery.isLoading ? (
              <div className="loading-block">正在读取详情...</div>
            ) : (
              <div className="inspector-panel" key={`${kind}-${String(selectedId)}`}>
                <div className="library-editor-head">
                  <div>
                    <h3>{def.label}详情</h3>
                    <p>编辑完成后点击顶部「保存当前资料」，变更将立即写入作品数据库。</p>
                  </div>
                  {!def.single && Boolean(draft.id) && (
                    <button
                      className="btn danger-outline"
                      type="button"
                      disabled={workTask || pending}
                      onClick={() => void remove()}
                    >
                      <Trash2 size={15} />
                      {deleting ? "删除中..." : "删除"}
                    </button>
                  )}
                </div>
                <div className="form-grid">
                  {def.fields.map(([key, label, type]) => (
                    <LibraryField
                      key={key}
                      label={label}
                      type={type}
                      value={draft[key]}
                      disabled={pending}
                      onChange={(value) => {
                        setDraft({ ...draft, [key]: value });
                        setDirty(true);
                      }}
                    />
                  ))}
                </div>
              </div>
            )
          ) : (
            <EmptyState
              title={`选择一条${def.label}资料`}
              description="在左侧列表中选择记录查看详情，或点击顶部按钮新建条目。"
            />
          )}
        </main>
      </div>
    </div>
  );
}

function LibraryField({
  label,
  type,
  value,
  disabled = false,
  onChange,
}: {
  label: string;
  type: FieldType;
  value: unknown;
  disabled?: boolean;
  onChange: (value: unknown) => void;
}) {
  if (type === "check") {
    return (
      <label className="check-field">
        <input
          type="checkbox"
          checked={Boolean(value)}
          disabled={disabled}
          onChange={(e) => onChange(e.target.checked)}
        />
        {label}
      </label>
    );
  }
  return (
    <label className={`field ${type === "area" ? "span-all" : ""}`}>
      {label}
      {type === "area" ? (
        <textarea
          rows={4}
          value={String(value || "")}
          disabled={disabled}
          onChange={(e) => onChange(e.target.value)}
        />
      ) : (
        <input
          type={type}
          value={String(value ?? "")}
          disabled={disabled}
          onChange={(e) => onChange(type === "number" ? Number(e.target.value) : e.target.value)}
        />
      )}
    </label>
  );
}
