import { useEffect, useState, type ReactNode } from "react";
import {
  Archive,
  BookOpenText,
  CircleStop,
  FileOutput,
  FolderPen,
  Library,
  LoaderCircle,
  Menu,
  Moon,
  Plus,
  RefreshCw,
  ScrollText,
  Settings,
  Sun,
  Trash2,
  X,
} from "lucide-react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { api, cancelTask } from "../services/api";
import { refreshWork } from "../services/cache";
import { useAppStore } from "../stores/appStore";
import type { PageKey, TaskState, Work } from "../types";
import { confirmAction, ConfirmDialogHost } from "./ConfirmDialog";
import { Select } from "./Select";

const pages: Array<{ key: PageKey; label: string; icon: typeof FolderPen }> = [
  { key: "project", label: "作品设定", icon: FolderPen },
  { key: "outline", label: "大纲与细纲", icon: ScrollText },
  { key: "writing", label: "正文写作", icon: BookOpenText },
  { key: "library", label: "资料库", icon: Library },
  { key: "export", label: "导出", icon: FileOutput },
  { key: "records", label: "运行记录", icon: Archive },
  { key: "settings", label: "设置", icon: Settings },
];

export function AppShell({ children }: { children: ReactNode }) {
  const store = useAppStore();
  const queryClient = useQueryClient();
  const [creatingWork, setCreatingWork] = useState(false);
  const [deletingWork, setDeletingWork] = useState(false);
  const [refreshing, setRefreshing] = useState(false);

  const health = useQuery({
    queryKey: ["health"],
    queryFn: () => api<Record<string, unknown>>("/api/health"),
    refetchInterval: 30_000,
  });
  const worksQuery = useQuery({
    queryKey: ["works"],
    queryFn: () => api<{ works: Work[] }>("/api/works"),
  });
  const activeTaskQuery = useQuery({
    queryKey: ["active-task"],
    queryFn: () => api<{ tasks?: Array<Record<string, unknown>> }>("/api/tasks/active"),
    refetchInterval: store.tasks.length > 0 ? 1500 : 10_000,
  });

  const currentWork = store.works.find((work) => Number(work.id) === Number(store.selectedWorkId));
  const activeNavIndex = Math.max(0, pages.findIndex((item) => item.key === store.page));

  useEffect(() => {
    if (!worksQuery.data) return;
    const works = worksQuery.data.works || [];
    store.setWorks(works);
    if (
      (!store.selectedWorkId || !works.some((work) => Number(work.id) === Number(store.selectedWorkId))) &&
      works.length
    ) {
      store.selectWork(works[0].id);
    }
  }, [worksQuery.data]);

  useEffect(() => {
    const remoteTasks = (activeTaskQuery.data?.tasks || []).map((task): TaskState => {
      const startedAt = Date.parse(String(task.started_at || ""));
      return {
        id: String(task.id),
        kind: String(task.kind || "task"),
        title: String(task.title || "AI 任务"),
        detail: String(task.detail || task.stage || ""),
        startedAt: Number.isFinite(startedAt) ? startedAt : Date.now(),
        remoteSeen: true,
        controller: new AbortController(),
        workId: Number(task.work_id || 0) || undefined,
        chapterNumber: Number(task.chapter_number || 0) || undefined,
      };
    });
    const remoteIds = new Set(remoteTasks.map((task) => task.id));
    for (const previous of store.tasks) {
      if (remoteIds.has(previous.id)) continue;
      if (!previous.remoteSeen && Date.now() - previous.startedAt < 5000) continue;
      void refreshWork(queryClient, previous.workId || null);
    }
    store.syncTasks(remoteTasks);
  }, [activeTaskQuery.data]);

  useEffect(() => {
    const warnBeforeUnload = (event: BeforeUnloadEvent) => {
      if (!store.navigationGuard) return;
      event.preventDefault();
      event.returnValue = "";
    };
    window.addEventListener("beforeunload", warnBeforeUnload);
    return () => window.removeEventListener("beforeunload", warnBeforeUnload);
  }, [store.navigationGuard]);

  async function createWork() {
    if (creatingWork || store.tasks.length) {
      if (store.tasks.length) store.notify("当前仍有任务运行，请等待完成后再新建作品。", "warning");
      return;
    }
    const guard = store.navigationGuard;
    if (guard && !guard()) return;
    setCreatingWork(true);
    try {
      const data = await api<{ work: Work; works: Work[] }>("/api/works", {
        method: "POST",
        body: { title: "未命名作品", idea: "", genre: "", platform: "", target_words: 0, style: "" },
      });
      store.setWorks(data.works || [...store.works, data.work]);
      store.setNavigationGuard(null);
      store.selectWork(data.work.id);
      store.setPage("project");
      queryClient.setQueryData(["works"], { works: data.works });
      store.notify("新作品已创建，可以先完善书名与简介。", "success");
    } catch (error) {
      store.notify((error as Error).message, "danger");
    } finally {
      setCreatingWork(false);
    }
  }

  async function deleteCurrentWork() {
    if (!currentWork || deletingWork || creatingWork) return;
    const hasWorkTask = store.tasks.some((task) => Number(task.workId || 0) === Number(currentWork.id));
    if (hasWorkTask) {
      store.notify("当前作品仍有任务运行，请先停止或等待任务完成后再删除。", "warning");
      return;
    }
    const ok = await confirmAction(
      `确定永久删除《${currentWork.title || "未命名作品"}》？该作品的设定、大纲、章节与记忆会一并删除，且无法恢复。`,
      { title: "删除作品", confirmLabel: "删除作品", tone: "danger" },
    );
    if (!ok) return;
    setDeletingWork(true);
    try {
      const data = await api<{ works: Work[] }>(`/api/works/${currentWork.id}`, { method: "DELETE" });
      store.setNavigationGuard(null);
      const remaining = data.works || [];
      store.setWorks(remaining);
      store.selectWork(remaining[0]?.id || null);
      queryClient.clear();
      queryClient.setQueryData(["works"], { works: remaining });
      store.notify(`已删除《${currentWork.title || "未命名作品"}》。`, "success");
    } catch (error) {
      store.notify((error as Error).message, "danger");
    } finally {
      setDeletingWork(false);
    }
  }

  async function stopTask(task: TaskState) {
    try {
      await cancelTask(task.id);
      store.setTask({ ...task, detail: "正在终止模型请求" });
      store.notify("正在停止任务；已完整返回的修订稿会保留为候选稿。", "warning");
    } catch (error) {
      store.notify(`停止任务失败：${(error as Error).message}`, "danger");
    }
  }

  function openPendingResult() {
    const item = store.pendingResults[0];
    if (!item) return;
    const guard = store.navigationGuard;
    if (guard && !guard()) return;
    store.setNavigationGuard(null);
    store.selectWork(item.workId);
    store.selectChapter(item.chapterNumber);
    store.setPage("writing");
    store.dismissPendingResult(item.id);
  }

  async function handleRefresh() {
    if (store.navigationGuard || refreshing) return;
    setRefreshing(true);
    try {
      await queryClient.invalidateQueries();
    } finally {
      window.setTimeout(() => setRefreshing(false), 360);
    }
  }

  const pageLabel = pages.find((item) => item.key === store.page)?.label || "小说工作台";

  return (
    <div className={`app ${store.sidebarCollapsed ? "sidebar-collapsed" : ""} ${store.zenMode ? "zen-mode" : ""}`}>
      <aside className="app-sidebar">
        <div className="brand-row">
          <img className="brand-mark" src="./brand-logo.png" alt="Hi Story" />
          <div className="brand-copy">
            <strong>Hi Story</strong>
            <span>长篇小说工作台</span>
          </div>
          <button
            className="icon-button"
            type="button"
            onClick={store.toggleSidebar}
            title={store.sidebarCollapsed ? "展开侧栏" : "折叠侧栏"}
            aria-label={store.sidebarCollapsed ? "展开侧栏" : "折叠侧栏"}
          >
            <Menu size={18} />
          </button>
        </div>

        <div className="sidebar-body">
          <div className="work-switcher-row">
            <div className="work-switcher">
              <Select
                value={store.selectedWorkId ? String(store.selectedWorkId) : ""}
                placeholder="暂无作品"
                ariaLabel="切换作品"
                title="切换作品；正在运行的任务会继续执行"
                options={store.works.map((work) => ({
                  value: String(work.id),
                  label: work.title || "未命名作品",
                  description: work.genre ? String(work.genre) : undefined,
                }))}
                onChange={(val) => {
                  const nextId = Number(val);
                  if (nextId) store.selectWork(nextId);
                }}
              />
            </div>
            {currentWork && (
              <button
                className="icon-button danger-icon"
                type="button"
                disabled={deletingWork || Boolean(store.tasks.length)}
                onClick={() => void deleteCurrentWork()}
                title={`删除当前作品《${currentWork.title || "未命名作品"}》`}
                aria-label="删除当前作品"
              >
                <Trash2 size={15} />
              </button>
            )}
          </div>

          <button
            className="btn new-work"
            type="button"
            disabled={Boolean(store.tasks.length) || creatingWork}
            onClick={createWork}
            title={store.tasks.length ? "请等待当前任务结束" : "新建作品"}
          >
            <Plus size={16} />
            <span>{creatingWork ? "正在创建..." : "新建作品"}</span>
          </button>

          <div className="nav-label">创作流程</div>
          <nav className="main-nav" aria-label="主导航">
            <div
              className="nav-glide-indicator"
              aria-hidden="true"
              style={{ transform: `translateY(${activeNavIndex * 42}px)` }}
            />
            {pages.map(({ key, label, icon: Icon }) => (
              <button
                key={key}
                type="button"
                className={`nav-button ${store.page === key ? "active" : ""}`}
                onClick={() => store.setPage(key)}
                title={label}
                aria-current={store.page === key ? "page" : undefined}
              >
                <Icon size={17} />
                <span>{label}</span>
              </button>
            ))}
          </nav>

          <div className="sidebar-footer">
            <div className="service-line">
              <i className={`service-dot ${health.isSuccess ? "" : "offline"}`} />
              <span>{health.isSuccess ? "本地服务已连接" : "正在连接本地服务"}</span>
            </div>
          </div>
        </div>
      </aside>

      <section className="app-main">
        <header className="topbar">
          <div className="topbar-left">
            <div className="topbar-breadcrumb">
              <h1>{store.page === "settings" ? "模型与服务设置" : currentWork?.title || "未选择作品"}</h1>
              {store.page !== "settings" && (
                <>
                  <span className="topbar-divider">/</span>
                  <span className="topbar-page-label">{pageLabel}</span>
                </>
              )}
            </div>
            {store.topbarSubtitle && <p className="topbar-subtitle" title={store.topbarSubtitle}>{store.topbarSubtitle}</p>}
          </div>

          <div className="topbar-right">
            <Select
              className="compact-work-select"
              size="sm"
              value={store.selectedWorkId ? String(store.selectedWorkId) : ""}
              placeholder="暂无作品"
              ariaLabel="切换作品"
              options={store.works.map((work) => ({
                value: String(work.id),
                label: work.title || "未命名作品",
              }))}
              onChange={(val) => {
                const nextId = Number(val);
                if (nextId) store.selectWork(nextId);
              }}
            />

            {store.tasks.map((task) => (
              <div className="task-chip" key={task.id}>
                <LoaderCircle className="spinner" size={14} />
                <span>
                  {task.title} · {task.detail || stageLabel("", "执行中")} ·{" "}
                  {formatElapsed(Math.floor((Date.now() - task.startedAt) / 1000))}
                </span>
                <button
                  className="icon-button"
                  type="button"
                  onClick={() => stopTask(task)}
                  title="停止任务"
                  aria-label="停止任务"
                >
                  <CircleStop size={16} />
                </button>
              </div>
            ))}

            {store.pendingResults.length > 0 && (
              <button
                className="pending-result-button"
                type="button"
                onClick={openPendingResult}
                title="打开最早一条待处理结果"
              >
                <BookOpenText size={15} />
                待处理 {store.pendingResults.length}
              </button>
            )}

            <div id="topbar-page-actions" className="topbar-page-actions" />

            <div className="topbar-system-tools">
              <button
                className="icon-button theme-toggle"
                type="button"
                onClick={store.toggleTheme}
                title={store.theme === "dark" ? "切换日间暖宣纸主题" : "切换夜间暖墨主题"}
                aria-label={store.theme === "dark" ? "切换日间主题" : "切换夜间主题"}
              >
                {store.theme === "dark" ? <Sun size={17} /> : <Moon size={17} />}
              </button>
              <button
                className="icon-button"
                type="button"
                disabled={Boolean(store.navigationGuard)}
                onClick={handleRefresh}
                title={store.navigationGuard ? "请先保存当前修改" : "刷新当前数据"}
                aria-label="刷新当前数据"
              >
                <RefreshCw size={16} className={refreshing ? "spinner" : ""} />
              </button>
            </div>
          </div>
        </header>

        <main className="page-host">{children}</main>
      </section>

      <div className="toast-stack" aria-live="polite">
        {store.notices.map((notice) => (
          <div className={`toast ${notice.tone}`} key={notice.id}>
            <p>{notice.message}</p>
            <button
              className="icon-button"
              type="button"
              onClick={() => store.dismissNotice(notice.id)}
              title="关闭提示"
              aria-label="关闭提示"
            >
              <X size={15} />
            </button>
          </div>
        ))}
      </div>

      <ConfirmDialogHost />
    </div>
  );
}

function formatElapsed(seconds: number) {
  const safe = Math.max(0, seconds);
  const minutes = Math.floor(safe / 60);
  const rest = safe % 60;
  return minutes ? `${minutes}分${String(rest).padStart(2, "0")}秒` : `${rest}秒`;
}

function stageLabel(stage?: string, detail?: string) {
  if (detail) return detail;
  const labels: Record<string, string> = {
    writing: "正在生成初稿",
    reviewing: "正在审稿",
    revising: "正在修订",
    validating: "正在验收",
    memory: "正在整理记忆",
  };
  return labels[String(stage || "")] || "正在处理";
}
