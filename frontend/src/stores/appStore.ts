import { create } from "zustand";
import type { Notice, PageKey, PendingResult, TaskState, Work } from "../types";

export type ThemeMode = "light" | "dark";
export type EditorFontKind = "sans" | "serif" | "kaiti";

export interface ConfirmRequest {
  title: string;
  message: string;
  confirmLabel: string;
  cancelLabel: string;
  tone: "default" | "danger";
  resolve: (confirmed: boolean) => void;
}

interface AppStore {
  page: PageKey;
  works: Work[];
  selectedWorkId: number | null;
  selectedChapter: number | null;
  sidebarCollapsed: boolean;
  chapterRailOpen: boolean;
  inspectorOpen: boolean;
  zenMode: boolean;
  theme: ThemeMode;
  editorFont: EditorFontKind;
  editorFontSize: number;
  editorLineHeight: number;
  topbarSubtitle: string;
  task: TaskState | null;
  tasks: TaskState[];
  notices: Notice[];
  pendingResults: PendingResult[];
  confirmRequest: ConfirmRequest | null;
  navigationGuard: (() => boolean) | null;
  setPage: (page: PageKey) => void;
  setWorks: (works: Work[]) => void;
  selectWork: (id: number | null) => void;
  selectChapter: (chapter: number | null) => void;
  toggleSidebar: () => void;
  toggleChapterRail: () => void;
  toggleInspector: () => void;
  setZenMode: (value: boolean) => void;
  toggleZenMode: () => void;
  toggleTheme: () => void;
  setEditorTypography: (patch: { font?: EditorFontKind; fontSize?: number; lineHeight?: number }) => void;
  setTopbarSubtitle: (subtitle: string) => void;
  setTask: (task: TaskState | null) => void;
  removeTask: (taskId: string) => void;
  syncTasks: (tasks: TaskState[]) => void;
  setNavigationGuard: (guard: (() => boolean) | null) => void;
  notify: (message: string, tone?: Notice["tone"]) => void;
  dismissNotice: (id: number) => void;
  addPendingResult: (result: Omit<PendingResult, "id">) => void;
  dismissPendingResult: (id: number) => void;
  openConfirm: (options: {
    title?: string;
    message: string;
    confirmLabel?: string;
    cancelLabel?: string;
    tone?: "default" | "danger";
  }) => Promise<boolean>;
  resolveConfirm: (confirmed: boolean) => void;
}

let noticeId = 0;

function readInitialTheme(): ThemeMode {
  try {
    const saved = localStorage.getItem("hi-story:theme");
    if (saved === "light" || saved === "dark") return saved;
    if (window.matchMedia?.("(prefers-color-scheme: dark)").matches) return "dark";
  } catch {
    /* Ignore storage access failures. */
  }
  return "light";
}

function readTypography(): { font: EditorFontKind; fontSize: number; lineHeight: number } {
  try {
    const raw = JSON.parse(localStorage.getItem("hi-story:typography:v2") || "null");
    if (raw && typeof raw === "object") {
      const font: EditorFontKind =
        raw.font === "serif" ? "serif" : raw.font === "kaiti" ? "kaiti" : "sans";
      const fontSize = [16, 17, 18, 20].includes(Number(raw.fontSize)) ? Number(raw.fontSize) : 17;
      const lineHeight = [1.75, 1.9, 2.1].includes(Number(raw.lineHeight)) ? Number(raw.lineHeight) : 1.9;
      return { font, fontSize, lineHeight };
    }
  } catch {
    /* Ignore malformed storage. */
  }
  return { font: "sans", fontSize: 17, lineHeight: 1.9 };
}

function applyThemeToDom(theme: ThemeMode) {
  try {
    document.documentElement.setAttribute("data-theme", theme);
    localStorage.setItem("hi-story:theme", theme);
  } catch {
    /* Ignore storage failures. */
  }
}

const initialTypography = readTypography();
const initialTheme = readInitialTheme();
applyThemeToDom(initialTheme);

export const useAppStore = create<AppStore>((set, get) => ({
  page: "writing",
  works: [],
  selectedWorkId: null,
  selectedChapter: null,
  sidebarCollapsed: false,
  chapterRailOpen: window.matchMedia("(min-width: 960px)").matches,
  inspectorOpen: window.matchMedia("(min-width: 1180px)").matches,
  zenMode: false,
  theme: initialTheme,
  editorFont: initialTypography.font,
  editorFontSize: initialTypography.fontSize,
  editorLineHeight: initialTypography.lineHeight,
  topbarSubtitle: "",
  task: null,
  tasks: [],
  notices: [],
  pendingResults: [],
  confirmRequest: null,
  navigationGuard: null,
  setPage: (page) => {
    if (page === get().page) return;
    const guard = get().navigationGuard;
    if (guard && !guard()) return;
    set({ page, navigationGuard: null, zenMode: page === "writing" ? get().zenMode : false });
  },
  setWorks: (works) => set({ works }),
  selectWork: (selectedWorkId) => {
    if (selectedWorkId === get().selectedWorkId) return;
    const guard = get().navigationGuard;
    if (guard && !guard()) return;
    set({ selectedWorkId, selectedChapter: null, navigationGuard: null });
  },
  selectChapter: (selectedChapter) => set({ selectedChapter }),
  toggleSidebar: () => set((state) => ({ sidebarCollapsed: !state.sidebarCollapsed })),
  toggleChapterRail: () => set((state) => ({ chapterRailOpen: !state.chapterRailOpen })),
  toggleInspector: () => set((state) => ({ inspectorOpen: !state.inspectorOpen })),
  setZenMode: (zenMode) => set({ zenMode }),
  toggleZenMode: () => set((state) => ({ zenMode: !state.zenMode })),
  toggleTheme: () =>
    set((state) => {
      const next: ThemeMode = state.theme === "dark" ? "light" : "dark";
      applyThemeToDom(next);
      return { theme: next };
    }),
  setEditorTypography: (patch) =>
    set((state) => {
      const next = {
        editorFont: patch.font ?? state.editorFont,
        editorFontSize: patch.fontSize ?? state.editorFontSize,
        editorLineHeight: patch.lineHeight ?? state.editorLineHeight,
      };
      try {
        localStorage.setItem(
          "hi-story:typography:v2",
          JSON.stringify({
            font: next.editorFont,
            fontSize: next.editorFontSize,
            lineHeight: next.editorLineHeight,
          }),
        );
      } catch {
        /* Ignore storage failures. */
      }
      return next;
    }),
  setTopbarSubtitle: (topbarSubtitle) => set({ topbarSubtitle }),
  setTask: (task) =>
    set((state) => {
      if (task === null) {
        const currentId = state.task?.id;
        const tasks = currentId ? state.tasks.filter((item) => item.id !== currentId) : state.tasks;
        return { tasks, task: tasks[0] || null };
      }
      const tasks = [...state.tasks.filter((item) => item.id !== task.id), task];
      return { tasks, task };
    }),
  removeTask: (taskId) =>
    set((state) => {
      const tasks = state.tasks.filter((item) => item.id !== taskId);
      const current = state.task?.id === taskId ? tasks[0] || null : state.task;
      return { tasks, task: current };
    }),
  syncTasks: (remoteTasks) =>
    set((state) => {
      const byId = new Map(state.tasks.map((item) => [item.id, item]));
      const remoteIds = new Set(remoteTasks.map((item) => item.id));
      const registering = state.tasks.filter(
        (item) => !remoteIds.has(item.id) && !item.remoteSeen && Date.now() - item.startedAt < 5000,
      );
      const tasks = [
        ...remoteTasks.map((remote) => ({
          ...byId.get(remote.id),
          ...remote,
          remoteSeen: true,
          controller: byId.get(remote.id)?.controller || new AbortController(),
        })),
        ...registering,
      ];
      const current = (state.task && tasks.find((item) => item.id === state.task?.id)) || tasks[0] || null;
      const sameList =
        tasks.length === state.tasks.length &&
        tasks.every((item, index) => {
          const prev = state.tasks[index];
          return (
            prev &&
            prev.id === item.id &&
            prev.title === item.title &&
            prev.detail === item.detail &&
            prev.remoteSeen === item.remoteSeen &&
            prev.workId === item.workId &&
            prev.chapterNumber === item.chapterNumber
          );
        });
      if (sameList && (current?.id || null) === (state.task?.id || null)) {
        return state;
      }
      return { tasks, task: current };
    }),
  setNavigationGuard: (navigationGuard) => set({ navigationGuard }),
  notify: (message, tone = "info") => {
    const id = ++noticeId;
    set((state) => ({ notices: [...state.notices.slice(-3), { id, message, tone }] }));
    window.setTimeout(
      () => set((state) => ({ notices: state.notices.filter((item) => item.id !== id) })),
      4800,
    );
  },
  dismissNotice: (id) => set((state) => ({ notices: state.notices.filter((item) => item.id !== id) })),
  addPendingResult: (result) =>
    set((state) => ({
      pendingResults: [
        ...state.pendingResults.filter(
          (item) => !(item.workId === result.workId && item.chapterNumber === result.chapterNumber),
        ),
        { ...result, id: ++noticeId },
      ],
    })),
  dismissPendingResult: (id) =>
    set((state) => ({ pendingResults: state.pendingResults.filter((item) => item.id !== id) })),
  openConfirm: ({ title = "请确认操作", message, confirmLabel = "确认", cancelLabel = "取消", tone = "default" }) =>
    new Promise<boolean>((resolve) => {
      const existing = get().confirmRequest;
      if (existing) existing.resolve(false);
      set({
        confirmRequest: { title, message, confirmLabel, cancelLabel, tone, resolve },
      });
    }),
  resolveConfirm: (confirmed) => {
    const current = get().confirmRequest;
    set({ confirmRequest: null });
    if (current) current.resolve(confirmed);
  },
}));
