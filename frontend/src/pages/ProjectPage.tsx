import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Check, FileCheck2, Lock, Sparkles, Trash2, Unlock } from "lucide-react";
import { confirmAction } from "../components/ConfirmDialog";
import { EmptyState } from "../components/EmptyState";
import { PageHeader } from "../components/PageHeader";
import { api, createTaskId } from "../services/api";
import { refreshWork } from "../services/cache";
import { useAppStore } from "../stores/appStore";
import type { PageKey, Work, WorkState } from "../types";
import { formatTime, readable } from "../utils/format";

const styleFields = [
  ["叙事节奏", "pace"],
  ["语言风格", "language"],
  ["情绪底色", "mood"],
  ["叙事视角", "pov"],
  ["单章字数", "chapter_words"],
  ["爽点密度", "payoff"],
] as const;

const contractFields = [
  ["题材核心", "genre_core"],
  ["读者承诺", "reader_promise"],
  ["冲突发动机", "conflict_engine"],
  ["章节回报", "chapter_payoff"],
  ["开头偏好", "opening_preference"],
  ["避免事项", "avoid"],
  ["语言质感", "language_texture"],
  ["平台节奏", "platform_rhythm"],
  ["场景变化", "scene_variety"],
  ["标题方向", "title_direction"],
] as const;

export function ProjectPage() {
  const store = useAppStore();
  const queryClient = useQueryClient();
  const workId = store.selectedWorkId;
  const workTask = store.tasks.some((task) => Number(task.workId || 0) === Number(workId));

  const query = useQuery({
    queryKey: ["work", workId],
    queryFn: () => api<WorkState>(`/api/works/${workId}/summary`),
    enabled: Boolean(workId),
  });

  const [form, setForm] = useState<Record<string, string | number>>({});
  const [contract, setContract] = useState<Record<string, string>>({});
  const [plan, setPlan] = useState<Record<string, unknown> | null>(null);
  const [planWorkId, setPlanWorkId] = useState<number | null>(null);
  const [planText, setPlanText] = useState("");
  const [dirty, setDirty] = useState(false);
  const [pendingAction, setPendingAction] = useState<"apply" | "lock" | "delete" | null>(null);
  const hydratedWork = useRef<number | null>(null);
  const settingsBase = useRef("");

  useEffect(() => {
    const work = query.data?.work;
    if (!work) return;
    const changedWork = hydratedWork.current !== Number(work.id);
    if (dirty && !changedWork) return;
    hydratedWork.current = Number(work.id);
    settingsBase.current = String(work.updated_at || "");
    setForm({
      title: work.title || "",
      idea: String(work.idea || ""),
      genre: String(work.genre || ""),
      platform: String(work.platform || ""),
      target_words: Number(work.target_words || 0),
      ...parseStyle(String(work.style || "")),
    });
    setContract(
      Object.fromEntries(contractFields.map(([, key]) => [key, String(query.data?.book_contract?.[key] || "")])),
    );
    setDirty(false);
  }, [query.data?.work, query.data?.book_contract, dirty]);

  useEffect(() => {
    store.setNavigationGuard(dirty ? () => window.confirm("作品设定有未保存修改。确定离开当前页面吗？") : null);
    return () => store.setNavigationGuard(null);
  }, [dirty]);

  const currentForm = useRef({ form, contract });
  currentForm.current = { form, contract };
  const locked = Boolean(Number(query.data?.work.settings_locked || 0));

  const inputs = useMemo(
    () => ({
      title: String(form.title || "").trim(),
      idea: String(form.idea || "").trim(),
      genre: String(form.genre || "").trim(),
      platform: String(form.platform || "").trim(),
      target_words: Number(form.target_words || 0),
      style: mergeStyle(String(query.data?.work.style || ""), form),
      forbidden_tropes: String(query.data?.work.forbidden_tropes || ""),
      protagonist_preference: String(query.data?.work.protagonist_preference || ""),
      reader_profile: String(query.data?.work.reader_profile || ""),
      locked_facts: String(query.data?.work.locked_facts || ""),
      writing_controls: "",
    }),
    [form, query.data?.work],
  );

  const save = useMutation({
    mutationFn: async () => {
      if (!workId) throw new Error("请先选择作品。");
      const sequence = JSON.stringify({ form, contract });
      const data = await api<WorkState>(`/api/works/${workId}/settings`, {
        method: "PUT",
        body: { settings: inputs, book_contract: contract, expected_updated_at: settingsBase.current },
      });
      return { data, sequence };
    },
    onSuccess: ({ data, sequence }) => {
      settingsBase.current = String(data.work.updated_at || "");
      if (sequence === JSON.stringify(currentForm.current)) setDirty(false);
      applyState(data, queryClient, store);
      void refreshWork(queryClient, data.work.id);
      store.notify("作品设定与题材契约已保存。", "success");
    },
    onError: (error) => store.notify((error as Error).message, "danger"),
  });

  async function generatePlan() {
    if (!workId || workTask) {
      if (workTask) store.notify("当前作品仍有任务运行，请等待完成或停止后再生成设定草稿。", "warning");
      return;
    }
    const sourceWorkId = Number(workId);
    const taskId = createTaskId("plan");
    const controller = new AbortController();
    store.setTask({
      id: taskId,
      kind: "plan",
      title: "生成设定草稿",
      detail: "",
      startedAt: Date.now(),
      controller,
      workId: sourceWorkId,
    });
    try {
      const data = await api<{ plan: Record<string, unknown>; readable: string }>(
        `/api/works/${sourceWorkId}/plan-draft`,
        {
          method: "POST",
          signal: controller.signal,
          body: { ...inputs, task_id: taskId },
        },
      );
      setPlan(data.plan);
      setPlanWorkId(sourceWorkId);
      setPlanText(data.readable || readable(data.plan));
      store.notify("设定草稿已生成，可在右侧预览并采用。", "success");
    } catch (error) {
      if ((error as Error).name !== "AbortError") store.notify((error as Error).message, "danger");
    } finally {
      useAppStore.getState().removeTask(taskId);
    }
  }

  async function applyPlan() {
    if (!workId || !plan || workTask || pendingAction) return;
    if (Number(workId) !== Number(planWorkId)) {
      store.notify("这份设定草稿属于另一部作品，不能应用到当前作品。", "danger");
      return;
    }
    setPendingAction("apply");
    try {
      const data = await api<WorkState>(`/api/works/${workId}/apply-plan`, {
        method: "POST",
        body: { plan, inputs },
      });
      setDirty(false);
      applyState(data, queryClient, store);
      void refreshWork(queryClient, data.work.id);
      setPlan(null);
      setPlanWorkId(null);
      setPlanText("");
      store.notify("设定草稿已采用。", "success");
    } catch (error) {
      store.notify((error as Error).message, "danger");
    } finally {
      setPendingAction(null);
    }
  }

  async function toggleLock() {
    if (!workId || workTask || pendingAction) return;
    setPendingAction("lock");
    try {
      const data = await api<WorkState>(`/api/works/${workId}/settings-lock`, {
        method: "PUT",
        body: { locked: !locked },
      });
      applyState(data, queryClient, store);
      store.notify(locked ? "作品设定已解锁。" : "作品设定已锁定。", "success");
    } catch (error) {
      store.notify((error as Error).message, "danger");
    } finally {
      setPendingAction(null);
    }
  }

  async function deleteWork() {
    if (!workId || workTask || pendingAction) return;
    const ok = await confirmAction(
      `确定永久删除《${query.data?.work.title || "当前作品"}》？作品数据库、所有章节与记忆都会一并删除，无法恢复。`,
      { title: "删除作品", confirmLabel: "删除作品", tone: "danger" },
    );
    if (!ok) return;
    setPendingAction("delete");
    try {
      const data = await api<{ works: Work[] }>(`/api/works/${workId}`, { method: "DELETE" });
      setDirty(false);
      store.setNavigationGuard(null);
      store.setWorks(data.works || []);
      store.selectWork(data.works?.[0]?.id || null);
      queryClient.clear();
      store.notify("作品已删除。", "success");
    } catch (error) {
      store.notify((error as Error).message, "danger");
    } finally {
      setPendingAction(null);
    }
  }

  if (!workId) {
    return (
      <div className="page">
        <PageHeader title="作品设定" />
        <EmptyState
          title="还没有作品"
          description="点击左侧「新建作品」，填写书名、题材与简介即可开始规划故事。"
        />
      </div>
    );
  }

  const chapterCount = query.data?.chapters?.length || 0;
  const finalCount = (query.data?.chapters || []).filter((c) =>
    ["final", "memory"].includes(String(c.status || "")),
  ).length;
  const hasOutline = Boolean(query.data?.outline?.full_outline?.trim() || chapterCount > 0);
  const hasSettings = Boolean(String(form.title || "").trim() && String(form.idea || "").trim());

  const steps: Array<{ page: PageKey; title: string; subtitle: string; done: boolean; active: boolean }> = [
    { page: "project", title: "作品立项", subtitle: hasSettings ? "已填核心设定" : "完善书名与创意", done: hasSettings, active: true },
    { page: "outline", title: "大纲与细纲", subtitle: hasOutline ? `已建 ${chapterCount} 章` : "规划卷纲与细纲", done: hasOutline, active: false },
    { page: "writing", title: "正文写作", subtitle: finalCount ? `已定稿 ${finalCount} 章` : "逐章起草与审稿", done: finalCount > 0, active: false },
    { page: "export", title: "导出成稿", subtitle: "生成 TXT / DOCX", done: false, active: false },
  ];

  return (
    <div className="page">
      <PageHeader
        title="作品设定"
        description="锁定后可防止误改全书基础约束"
        actions={
          <>
            <button
              className="btn"
              type="button"
              disabled={workTask || Boolean(pendingAction) || save.isPending}
              onClick={() => void toggleLock()}
            >
              {locked ? <Unlock size={15} /> : <Lock size={15} />}
              {pendingAction === "lock" ? "处理中..." : locked ? "解锁设定" : "锁定设定"}
            </button>
            <button
              className="btn"
              type="button"
              disabled={locked || workTask || Boolean(pendingAction) || save.isPending}
              onClick={() => void generatePlan()}
            >
              <Sparkles size={15} />
              生成设定草稿
            </button>
            <button
              className="btn primary"
              type="button"
              disabled={locked || workTask || Boolean(pendingAction) || save.isPending}
              onClick={() => save.mutate()}
            >
              <FileCheck2 size={15} />
              {save.isPending ? "保存中..." : "保存设定"}
            </button>
          </>
        }
      />

      <div className="project-layout">
        <main className="project-page">
          <div className="content-width">
            <nav className="workflow-stepper" aria-label="创作流程进度">
              {steps.map((step, index) => (
                <button
                  key={step.page}
                  type="button"
                  className={`workflow-step ${step.done ? "done" : ""} ${step.active ? "active" : ""}`}
                  onClick={() => store.setPage(step.page)}
                >
                  <span className="workflow-step-num">
                    {step.done ? <Check size={14} strokeWidth={2.4} /> : index + 1}
                  </span>
                  <span className="workflow-step-copy">
                    <strong>{step.title}</strong>
                    <small className="workflow-step-sub">{step.subtitle}</small>
                  </span>
                </button>
              ))}
            </nav>

            <FormSection title="核心设定">
              <div className="form-grid">
                <Field
                  label="小说名称"
                  value={form.title}
                  disabled={locked || save.isPending || Boolean(pendingAction)}
                  onChange={(v) => {
                    setForm({ ...form, title: v });
                    setDirty(true);
                  }}
                />
                <Field
                  label="题材"
                  value={form.genre}
                  disabled={locked || save.isPending || Boolean(pendingAction)}
                  onChange={(v) => {
                    setForm({ ...form, genre: v });
                    setDirty(true);
                  }}
                />
                <Field
                  label="一句话创意"
                  value={form.idea}
                  disabled={locked || save.isPending || Boolean(pendingAction)}
                  area
                  onChange={(v) => {
                    setForm({ ...form, idea: v });
                    setDirty(true);
                  }}
                />
                <Field
                  label="目标平台"
                  value={form.platform}
                  disabled={locked || save.isPending || Boolean(pendingAction)}
                  onChange={(v) => {
                    setForm({ ...form, platform: v });
                    setDirty(true);
                  }}
                />
                <Field
                  label="目标字数"
                  value={form.target_words}
                  disabled={locked || save.isPending || Boolean(pendingAction)}
                  type="number"
                  onChange={(v) => {
                    setForm({ ...form, target_words: Number(v) });
                    setDirty(true);
                  }}
                />
              </div>
            </FormSection>

            <FormSection title="写作方向">
              <div className="form-grid three">
                {styleFields.map(([label, key]) => (
                  <Field
                    key={key}
                    label={label}
                    value={form[key]}
                    disabled={locked || save.isPending || Boolean(pendingAction)}
                    onChange={(v) => {
                      setForm({ ...form, [key]: v });
                      setDirty(true);
                    }}
                  />
                ))}
              </div>
            </FormSection>

            <FormSection title="题材契约卡">
              <div className="form-grid">
                {contractFields.map(([label, key]) => (
                  <Field
                    key={key}
                    label={label}
                    value={contract[key]}
                    disabled={locked || save.isPending || Boolean(pendingAction)}
                    area
                    onChange={(v) => {
                      setContract({ ...contract, [key]: v });
                      setDirty(true);
                    }}
                  />
                ))}
              </div>
            </FormSection>

            <div className="danger-zone">
              <div>
                <strong>删除当前作品</strong>
                <p>删除后无法恢复，请先确认已导出或备份所需章节。</p>
              </div>
              <button
                className="btn danger-outline"
                type="button"
                disabled={workTask || Boolean(pendingAction) || save.isPending}
                onClick={() => void deleteWork()}
              >
                <Trash2 size={15} />
                {pendingAction === "delete" ? "正在删除..." : "删除作品"}
              </button>
            </div>
          </div>
        </main>

        <aside className="project-aside">
          <h3>作品概况</h3>
          <Metric label="章节总数" value={chapterCount} />
          <Metric label="已定稿章数" value={finalCount} />
          <Metric label="设定状态" value={locked ? "已锁定" : "可编辑"} />
          <Metric label="最近修改" value={formatTime(query.data?.work.updated_at) || "暂无"} />

          <div className="summary-block">
            <h4>下一步建议</h4>
            <p>{String(query.data?.workflow_state?.next_action || "完善核心设定后，前往「大纲与细纲」生成全书大纲。")}</p>
          </div>

          <button
            className="btn danger-outline full-button"
            type="button"
            disabled={workTask || Boolean(pendingAction) || save.isPending}
            onClick={() => void deleteWork()}
          >
            <Trash2 size={15} />
            {pendingAction === "delete" ? "正在删除..." : "删除当前作品"}
          </button>

          {plan && (
            <div className="plan-preview">
              <h3>待采用的设定草稿</h3>
              <pre className="readable">{planText}</pre>
              <button
                className="btn primary"
                type="button"
                disabled={workTask || Boolean(pendingAction) || save.isPending}
                onClick={() => void applyPlan()}
              >
                {pendingAction === "apply" ? "正在采用..." : "采用这份设定"}
              </button>
              <button
                className="btn quiet"
                type="button"
                disabled={pendingAction === "apply"}
                onClick={() => {
                  setPlan(null);
                  setPlanWorkId(null);
                  setPlanText("");
                }}
              >
                放弃草稿
              </button>
            </div>
          )}
        </aside>
      </div>
    </div>
  );
}

function FormSection({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="form-section">
      <h3 className="section-title">{title}</h3>
      {children}
    </section>
  );
}

function Field({
  label,
  value,
  onChange,
  area = false,
  type = "text",
  disabled = false,
}: {
  label: string;
  value: unknown;
  onChange: (value: string) => void;
  area?: boolean;
  type?: string;
  disabled?: boolean;
}) {
  return (
    <label className={`field ${area ? "span-all" : ""}`}>
      {label}
      {area ? (
        <textarea rows={3} value={String(value || "")} disabled={disabled} onChange={(e) => onChange(e.target.value)} />
      ) : (
        <input type={type} value={String(value ?? "")} disabled={disabled} onChange={(e) => onChange(e.target.value)} />
      )}
    </label>
  );
}

function Metric({ label, value }: { label: string; value: ReactNode }) {
  return (
    <div className="metric-row">
      <span>{label}</span>
      <strong>{value}</strong>
    </div>
  );
}

function parseStyle(style: string) {
  const labels = Object.fromEntries(styleFields.map(([label, key]) => [label, key]));
  const result: Record<string, string> = {};
  style.split(/\r?\n/).forEach((line) => {
    const match = line.match(/^([^：:]+)[：:]\s*(.*)$/);
    if (match && labels[match[1]]) result[labels[match[1]]] = match[2];
  });
  return result;
}

function mergeStyle(existing: string, form: Record<string, string | number>) {
  const labels = new Set<string>(styleFields.map(([label]) => label));
  const preserved = existing.split(/\r?\n/).filter((line) => {
    const match = line.match(/^([^：:]+)[：:]/);
    return line.trim() && (!match || !labels.has(match[1]));
  });
  const edited = styleFields
    .map(([label, key]) => (form[key] ? `${label}：${String(form[key]).trim()}` : ""))
    .filter(Boolean);
  return [...edited, ...preserved].join("\n");
}

function applyState(
  data: WorkState,
  queryClient: ReturnType<typeof useQueryClient>,
  store: ReturnType<typeof useAppStore.getState>,
) {
  queryClient.setQueryData(["work", data.work.id], data);
  queryClient.setQueryData(["works"], { works: data.works || [] });
  store.setWorks(data.works || store.works);
}
