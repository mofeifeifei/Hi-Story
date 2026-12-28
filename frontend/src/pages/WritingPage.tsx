import { useEffect, useLayoutEffect, useMemo, useRef, useState, type CSSProperties } from "react";
import { useEditor, EditorContent } from "@tiptap/react";
import StarterKit from "@tiptap/starter-kit";
import Placeholder from "@tiptap/extension-placeholder";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ArrowDownToLine,
  ChevronDown,
  ChevronRight,
  Copy,
  Eye,
  FileClock,
  Maximize2,
  Minimize2,
  MoreHorizontal,
  PanelLeftClose,
  PanelLeftOpen,
  PanelRightClose,
  PanelRightOpen,
  Play,
  Save,
  Search,
  Sparkles,
  Trash2,
  Type,
  X,
} from "lucide-react";
import { confirmAction } from "../components/ConfirmDialog";
import { EmptyState } from "../components/EmptyState";
import { PageHeader } from "../components/PageHeader";
import { Select } from "../components/Select";
import {
  ContinuityStructuredView,
  MemoryStructuredView,
  TaskStructuredView,
} from "../components/writing/InspectorStructuredViews";
import { SeamPreview } from "../components/writing/SeamPreview";
import { api, cancelTask, createTaskId } from "../services/api";
import { refreshWork } from "../services/cache";
import { useAppStore } from "../stores/appStore";
import type { Chapter, ChapterSummary, OutlineState, WorkState } from "../types";
import { safeJson, statusText, wordCount } from "../utils/format";
import { readNumberList, readScroll, writeNumberList, writeScroll } from "../utils/workspaceState";

type InspectorTab = "task" | "continuity" | "revision" | "memory" | "versions";

interface ChapterState {
  chapter: Chapter;
  review?: Record<string, unknown>;
  review_readable?: string;
  candidate_versions?: Array<Record<string, unknown>>;
  outline_readable?: string;
  memory_readable?: string;
  chapter_word_target?: Record<string, unknown>;
  quality_gate?: { already_saved?: boolean; summary?: string };
}

interface RevisionAdvice {
  target: string;
  evidence: string;
  action: string;
  keep: string;
  avoid: string;
}

type ReviewStatus = "idle" | "pending" | "completed" | "no_issues" | "failed";

export function WritingPage() {
  const store = useAppStore();
  const queryClient = useQueryClient();
  const [search, setSearch] = useState("");
  const [expanded, setExpanded] = useState<number[]>([]);
  const [title, setTitle] = useState("");
  const [dirty, setDirty] = useState(false);
  const [savedAt, setSavedAt] = useState("");
  const [inspectorTab, setInspectorTab] = useState<InspectorTab>("task");
  const [instruction, setInstruction] = useState("");
  const [context, setContext] = useState<Record<string, unknown> | null>(null);
  const [contextReadable, setContextReadable] = useState("");
  const [loadingContext, setLoadingContext] = useState(false);
  const [mode, setMode] = useState("standard");
  const [candidateText, setCandidateText] = useState<string | null>(null);
  const [candidateVersion, setCandidateVersion] = useState<Record<string, unknown> | null>(null);
  const [candidateReview, setCandidateReview] = useState<Record<string, unknown> | null>(null);
  const [candidateBlockers, setCandidateBlockers] = useState<string[]>([]);
  const [reviewStatus, setReviewStatus] = useState<ReviewStatus>("idle");
  const [reviewMessage, setReviewMessage] = useState("");
  const [autoReviewOnSave, setAutoReviewOnSave] = useState<boolean>(() => {
    try {
      return localStorage.getItem("hi-story:auto-review-on-save") === "1";
    } catch {
      return false;
    }
  });
  const [previewCandidate, setPreviewCandidate] = useState<{ text: string; label: string } | null>(null);
  const [menuOpen, setMenuOpen] = useState(false);
  const [typoOpen, setTypoOpen] = useState(false);
  const [generationNotice, setGenerationNotice] = useState("");

  const editorScroll = useRef<HTMLDivElement>(null);
  const menuRef = useRef<HTMLDivElement>(null);
  const typoRef = useRef<HTMLDivElement>(null);
  const loadingChapter = useRef(false);
  const editSequence = useRef(0);
  const dirtyRef = useRef(false);
  dirtyRef.current = dirty;
  const hydratedChapter = useRef<string>("");
  const hydratedUpdatedAt = useRef<string>("");
  const editorBase = useRef<Chapter | null>(null);
  const suppressScrollSave = useRef(false);
  const scrollOwner = useRef<{ workId: number; chapterNumber: number } | null>(null);
  const restoreTimer = useRef<number | null>(null);
  const contextRequest = useRef<AbortController | null>(null);
  const reviewRequests = useRef(new Map<string, { id: string; controller: AbortController }>());

  useEffect(() => setGenerationNotice(""), [store.selectedWorkId, store.selectedChapter]);

  // Close popovers on outside click / Escape
  useEffect(() => {
    if (!menuOpen && !typoOpen) return;
    function closeOnOutside(event: PointerEvent) {
      if (menuRef.current && event.target instanceof Node && !menuRef.current.contains(event.target)) {
        setMenuOpen(false);
      }
      if (typoRef.current && event.target instanceof Node && !typoRef.current.contains(event.target)) {
        setTypoOpen(false);
      }
    }
    function closeOnEscape(event: KeyboardEvent) {
      if (event.key === "Escape") {
        setMenuOpen(false);
        setTypoOpen(false);
      }
    }
    document.addEventListener("pointerdown", closeOnOutside);
    document.addEventListener("keydown", closeOnEscape);
    return () => {
      document.removeEventListener("pointerdown", closeOnOutside);
      document.removeEventListener("keydown", closeOnEscape);
    };
  }, [menuOpen, typoOpen]);

  const workState = useQuery({
    queryKey: ["work", store.selectedWorkId],
    queryFn: () => api<WorkState>(`/api/works/${store.selectedWorkId}/summary`),
    enabled: Boolean(store.selectedWorkId),
  });
  const outline: OutlineState = workState.data?.outline || { full_outline: "", volume_outline: [], chapters: [] };
  const chapters = outline.chapters || [];

  const chapterState = useQuery({
    queryKey: ["chapter", store.selectedWorkId, store.selectedChapter],
    queryFn: ({ signal }) =>
      api<ChapterState>(`/api/works/${store.selectedWorkId}/chapters/${store.selectedChapter}`, { signal }),
    enabled: Boolean(store.selectedWorkId && store.selectedChapter),
  });

  const editor = useEditor({
    extensions: [
      StarterKit.configure({
        heading: false,
        blockquote: false,
        code: false,
        codeBlock: false,
        bulletList: false,
        orderedList: false,
        horizontalRule: false,
      }),
      Placeholder.configure({ placeholder: "在这里开始写作，或点击右上角「生成本章」根据细纲起草。" }),
    ],
    content: "",
    editorProps: {
      attributes: { class: "manuscript-editor", spellcheck: "false" },
      transformPastedHTML: (html) => html.replace(/<[^>]*>/g, ""),
    },
    onUpdate: () => {
      if (!loadingChapter.current) {
        editSequence.current += 1;
        setDirty(true);
        saveLocalDraft();
      }
    },
  });

  useEffect(() => {
    if (!chapters.length || store.selectedChapter) return;
    store.selectChapter(Number(chapters[0].chapter_number));
  }, [chapters.length, store.selectedChapter]);

  useLayoutEffect(() => {
    const workId = Number(store.selectedWorkId);
    const chapterNumber = Number(store.selectedChapter);
    const previous = scrollOwner.current;
    if (previous && editorScroll.current && !loadingChapter.current && !suppressScrollSave.current) {
      writeScroll(scrollKey(previous.chapterNumber, previous.workId), editorScroll.current.scrollTop);
    }
    if (!workId || !chapterNumber) {
      scrollOwner.current = null;
      return;
    }
    if (restoreTimer.current !== null) window.clearTimeout(restoreTimer.current);
    loadingChapter.current = true;
    suppressScrollSave.current = true;
    scrollOwner.current = { workId, chapterNumber };
    if (editorScroll.current) {
      editorScroll.current.scrollTop = readScroll(scrollKey(chapterNumber, workId));
    }
  }, [store.selectedWorkId, store.selectedChapter]);

  useEffect(() => {
    if (!chapterState.data?.chapter || !editor) return;
    const chapter = chapterState.data.chapter;
    const identity = `${store.selectedWorkId}:${chapter.id}`;
    const updatedAt = String(chapter.updated_at || "");
    if (hydratedChapter.current === identity && (dirtyRef.current || hydratedUpdatedAt.current === updatedAt)) return;
    hydratedChapter.current = identity;
    hydratedUpdatedAt.current = updatedAt;
    editorBase.current = chapter;
    const targetWorkId = Number(store.selectedWorkId);
    const targetChapter = Number(chapter.chapter_number);
    if (restoreTimer.current !== null) window.clearTimeout(restoreTimer.current);
    loadingChapter.current = true;
    setTitle(chapter.title || "");
    const text =
      chapter.status === "problem_draft"
        ? chapter.draft || chapter.final_text || ""
        : chapter.final_text || chapter.draft || "";
    editor.commands.setContent(textToHtml(text), { emitUpdate: false });
    setDirty(false);
    setCandidateText(null);
    setCandidateVersion(null);
    setCandidateReview(null);
    setCandidateBlockers([]);

    const savedReview = chapterState.data.review;
    const savedReviewSource = String(savedReview?.review_source || "").toLowerCase();
    if (reviewRequests.current.has(`${targetWorkId}:${targetChapter}`)) {
      setReviewStatus("pending");
      setReviewMessage("正在检查当前正文的衔接、因果与人物表现...");
    } else if (savedReviewSource === "ai" || savedReviewSource === "ai_semantic") {
      setReviewStatus(revisionAdviceFrom(savedReview).length ? "completed" : "no_issues");
      setReviewMessage(
        revisionAdviceFrom(savedReview).length
          ? "AI 审稿已完成。"
          : "AI 已检查当前正文，未发现明确需要修改的问题。",
      );
    } else {
      setReviewStatus("idle");
      setReviewMessage("");
    }
    setInstruction("");
    setContext(null);
    setContextReadable("");

    restoreTimer.current = window.setTimeout(() => {
      const current = useAppStore.getState();
      if (Number(current.selectedWorkId) !== targetWorkId || Number(current.selectedChapter) !== targetChapter) return;
      void restoreLocalDraft(chapter, targetWorkId);
      restoreScroll(targetWorkId, targetChapter);
      loadingChapter.current = false;
      suppressScrollSave.current = false;
      restoreTimer.current = null;
    }, 0);

    return () => {
      if (restoreTimer.current !== null) window.clearTimeout(restoreTimer.current);
      restoreTimer.current = null;
    };
  }, [chapterState.data?.chapter.id, chapterState.data?.chapter.updated_at, editor]);

  useEffect(
    () => () => {
      const owner = scrollOwner.current;
      if (owner && editorScroll.current) {
        writeScroll(scrollKey(owner.chapterNumber, owner.workId), editorScroll.current.scrollTop);
      }
      for (const active of reviewRequests.current.values()) {
        active.controller.abort();
      }
      reviewRequests.current.clear();
    },
    [],
  );

  useEffect(() => {
    store.setNavigationGuard(
      dirty ? () => window.confirm("当前正文有未保存修改。确定离开当前页面吗？") : null,
    );
    return () => store.setNavigationGuard(null);
  }, [dirty]);

  function plainText() {
    return editor?.getText({ blockSeparator: "\n\n" }) || "";
  }
  function draftKey(chapterNumber = store.selectedChapter, workId = store.selectedWorkId) {
    return `hi-story:draft:${workId}:${chapterNumber}`;
  }
  function scrollKey(chapterNumber: number, workId: number) {
    return `hi-story:scroll:v2:${workId}:${chapterNumber}`;
  }
  function expandedKey() {
    return `hi-story:writing-expanded:${store.selectedWorkId}`;
  }
  function saveLocalDraft(nextTitle = title) {
    if (!editor || !store.selectedChapter) return;
    try {
      localStorage.setItem(
        draftKey(),
        JSON.stringify({
          text: plainText(),
          title: nextTitle,
          chapterId: editorBase.current?.id,
          revision: Number(editorBase.current?.revision || 0),
          updatedAt: editorBase.current?.updated_at || "",
          savedAt: Date.now(),
        }),
      );
    } catch {
      /* Browser storage may be disabled. */
    }
  }

  async function restoreLocalDraft(chapter: Chapter, workId: number) {
    try {
      const draft = JSON.parse(localStorage.getItem(draftKey(chapter.chapter_number, workId)) || "null");
      if (
        !draft ||
        typeof draft.text !== "string" ||
        (draft.text === plainText() && String(draft.title || "") === String(chapter.title || ""))
      ) {
        return;
      }
      const conflict =
        (draft.chapterId && draft.chapterId !== chapter.id) ||
        (draft.revision !== undefined && draft.revision !== Number(chapter.revision || 0));
      const confirmed = await confirmAction(
        `第 ${chapter.chapter_number} 章有一份尚未保存的本地草稿${conflict ? "（数据库已有更新，恢复后请核对差异）" : ""}，是否恢复到编辑器？`,
        { title: "恢复本地草稿", confirmLabel: "恢复草稿", cancelLabel: "丢弃草稿" },
      );
      if (confirmed) {
        loadingChapter.current = true;
        editor?.commands.setContent(textToHtml(draft.text), { emitUpdate: false });
        setTitle(draft.title || chapter.title || "");
        setDirty(true);
        loadingChapter.current = false;
      } else {
        localStorage.removeItem(draftKey(chapter.chapter_number, workId));
      }
    } catch {
      /* Ignore malformed local data. */
    }
  }

  function saveScroll() {
    const owner = scrollOwner.current;
    if (!owner || !editorScroll.current || loadingChapter.current || suppressScrollSave.current) return;
    writeScroll(scrollKey(owner.chapterNumber, owner.workId), editorScroll.current.scrollTop);
  }
  function restoreScroll(workId: number, chapterNumber: number) {
    if (!editorScroll.current) return;
    editorScroll.current.scrollTop = readScroll(scrollKey(chapterNumber, workId));
  }

  async function chooseChapter(number: number) {
    if (number === store.selectedChapter) return;
    if (dirty) {
      const ok = await confirmAction("当前章节有未保存修改。切换后仍会保留本地草稿，确定继续切换吗？", {
        title: "切换章节",
        confirmLabel: "继续切换",
      });
      if (!ok) return;
    }
    const owner = scrollOwner.current;
    if (owner && editorScroll.current) {
      writeScroll(scrollKey(owner.chapterNumber, owner.workId), editorScroll.current.scrollTop);
    }
    setMenuOpen(false);
    store.selectChapter(number);
  }

  const saveMutation = useMutation({
    mutationFn: async () => {
      const chapter = editorBase.current || chapterState.data!.chapter;
      const sequence = editSequence.current;
      const target = { workId: Number(store.selectedWorkId), chapterNumber: Number(chapter.chapter_number) };
      const data = await api<ChapterState>(`/api/works/${target.workId}/chapters/${target.chapterNumber}`, {
        method: "PUT",
        body: {
          chapter_id: chapter.id,
          updated_at: chapter.updated_at,
          revision: Number(chapter.revision || 0),
          title: title.trim(),
          final_text: plainText(),
          invalidate_memory: plainText() !== String(chapter.final_text || ""),
        },
      });
      return { data, target, sequence };
    },
    onSuccess: ({ data, target, sequence }) => {
      if (hydratedChapter.current === `${target.workId}:${data.chapter.id}`) {
        editorBase.current = data.chapter;
        hydratedUpdatedAt.current = String(data.chapter.updated_at || "");
      }
      queryClient.setQueryData(["chapter", target.workId, target.chapterNumber], data);
      queryClient.invalidateQueries({ queryKey: ["work", target.workId] });
      if (editSequence.current === sequence) {
        try {
          localStorage.removeItem(draftKey(target.chapterNumber, target.workId));
        } catch {
          /* Ignore storage errors. */
        }
      }
      void refreshWork(queryClient, target.workId);
      const stillActive =
        Number(useAppStore.getState().selectedWorkId) === target.workId &&
        Number(useAppStore.getState().selectedChapter) === target.chapterNumber;
      if (!stillActive) {
        store.addPendingResult({
          workId: target.workId,
          chapterNumber: target.chapterNumber,
          title: "最终稿保存完成",
          detail: `第 ${target.chapterNumber} 章已保存。`,
        });
        if (autoReviewOnSave) void reviewSavedChapter(data, target);
        return;
      }
      if (editSequence.current !== sequence) {
        store.notify("已提交版本保存完成，编辑区仍有新修改。", "success");
        if (autoReviewOnSave) void reviewSavedChapter(data, target);
        return;
      }
      setCandidateText(null);
      setCandidateVersion(null);
      setCandidateReview(null);
      setCandidateBlockers([]);
      setDirty(false);
      setSavedAt(new Date().toLocaleTimeString("zh-CN", { hour12: false, hour: "2-digit", minute: "2-digit" }));
      const alreadySaved = Boolean(data.quality_gate?.already_saved);
      if (autoReviewOnSave) {
        setInspectorTab("revision");
        setReviewStatus("pending");
        setReviewMessage("正在检查当前正文的衔接、因果与人物表现...");
        const current = useAppStore.getState();
        if (!current.inspectorOpen) current.toggleInspector();
        store.notify(alreadySaved ? "当前内容已保存，正在执行 AI 审稿。" : "最终稿已保存，正在执行 AI 审稿。", "success");
        void reviewSavedChapter(data, target);
      } else {
        setReviewStatus("idle");
        setReviewMessage("正文已保存。如需检查衔接与修订建议，可点击下方「AI 审稿」。");
        store.notify(alreadySaved ? "当前内容已经是最新的最终稿。" : `第 ${target.chapterNumber} 章最终稿已保存。`, "success");
      }
    },
    onError: (error) => store.notify((error as Error).message, "danger"),
  });

  async function reviewSavedChapter(data: ChapterState, target: { workId: number; chapterNumber: number }) {
    const chapter = data.chapter;
    const requestKey = `${target.workId}:${target.chapterNumber}`;
    const previous = reviewRequests.current.get(requestKey);
    if (previous) {
      previous.controller.abort();
      void cancelTask(previous.id).catch(() => undefined);
    }
    const taskId = createTaskId("review");
    const controller = new AbortController();
    reviewRequests.current.set(requestKey, { id: taskId, controller });
    const currentSelection = useAppStore.getState();
    if (
      Number(currentSelection.selectedWorkId) === target.workId &&
      Number(currentSelection.selectedChapter) === target.chapterNumber
    ) {
      setReviewStatus("pending");
      setReviewMessage("正在检查当前正文的衔接、因果与人物表现...");
    }
    store.setTask({
      id: taskId,
      kind: "review",
      title: `审稿第 ${target.chapterNumber} 章`,
      detail: "正在读取正文",
      startedAt: Date.now(),
      controller,
      workId: target.workId,
      chapterNumber: target.chapterNumber,
    });
    try {
      const reviewed = await api<ChapterState & { review_status?: string; review_message?: string }>(
        `/api/works/${target.workId}/chapters/${target.chapterNumber}/review`,
        {
          method: "POST",
          signal: controller.signal,
          body: {
            task_id: taskId,
            chapter_id: chapter.id,
            updated_at: chapter.updated_at,
            revision: Number(chapter.revision || 0),
          },
        },
      );
      queryClient.setQueryData(["chapter", target.workId, target.chapterNumber], reviewed);
      const current = useAppStore.getState();
      const stillActive =
        Number(current.selectedWorkId) === target.workId &&
        Number(current.selectedChapter) === target.chapterNumber;
      const status = String(reviewed.review_status || "") as ReviewStatus | "stale";
      const message = String(reviewed.review_message || "").trim();
      if (stillActive) {
        if (status === "completed" || status === "no_issues" || status === "failed") setReviewStatus(status);
        else setReviewStatus("idle");
        setReviewMessage(message);
        if (status === "completed") {
          setInspectorTab("revision");
          if (!current.inspectorOpen) current.toggleInspector();
        }
      } else if (status === "completed") {
        current.addPendingResult({
          workId: target.workId,
          chapterNumber: target.chapterNumber,
          title: "AI 审稿完成",
          detail: message || `第 ${target.chapterNumber} 章已有新的修订建议。`,
        });
      }
      if (stillActive && status === "failed") store.notify(message || "AI 审稿失败，正文已正常保存。", "warning");
      if (stillActive && status === "stale") store.notify(message || "正文已更新，本次审稿结果未采用。", "warning");
    } catch (error) {
      if ((error as Error).name !== "AbortError") {
        const current = useAppStore.getState();
        if (
          Number(current.selectedWorkId) === target.workId &&
          Number(current.selectedChapter) === target.chapterNumber
        ) {
          setReviewStatus("failed");
          setReviewMessage((error as Error).message || "AI 审稿失败，正文已正常保存。");
          store.notify("正文已保存，但 AI 审稿未完成。", "warning");
        }
      }
    } finally {
      if (reviewRequests.current.get(requestKey)?.id === taskId) reviewRequests.current.delete(requestKey);
      useAppStore.getState().removeTask(taskId);
    }
  }

  async function runTask(kind: "chapter" | "revise" | "memory") {
    const chapter = chapterState.data?.chapter;
    const hasChapterTask = store.tasks.some(
      (task) =>
        task.kind !== "review" &&
        Number(task.workId || 0) === Number(store.selectedWorkId) &&
        Number(task.chapterNumber || 0) === Number(chapter?.chapter_number),
    );
    if (!chapter || hasChapterTask) {
      if (hasChapterTask) store.notify("当前章节已有任务运行，请等待完成或先停止任务。", "warning");
      return;
    }
    const taskWorkId = Number(store.selectedWorkId);
    const sequence = editSequence.current;
    if (kind === "memory" && (dirty || !["final", "memory"].includes(String(chapter.status)))) {
      store.notify("请先确认并保存最终稿，再写入章节记忆。", "warning");
      return;
    }
    if (kind === "chapter" && dirty) {
      const ok = await confirmAction("当前有未保存修改，重新生成后会保留本地草稿。确定继续吗？", {
        title: "生成本章正文",
        confirmLabel: "继续生成",
      });
      if (!ok) return;
    }
    if (kind !== "chapter" && dirty) {
      const ok = await confirmAction("当前修改尚未保存。操作将以编辑区当前内容为准，确定继续吗？", {
        title: "确认继续",
        confirmLabel: "继续执行",
      });
      if (!ok) return;
    }
    if (kind === "revise" && !instruction.trim()) {
      store.notify("请先填写明确的修改要求，或点击审稿建议旁的「填入修改要求」。", "warning");
      return;
    }
    setMenuOpen(false);
    const taskId = createTaskId(kind);
    const controller = new AbortController();
    store.setTask({
      id: taskId,
      kind,
      title:
        kind === "chapter"
          ? `生成第 ${chapter.chapter_number} 章`
          : kind === "revise"
            ? `修订第 ${chapter.chapter_number} 章`
            : `写入第 ${chapter.chapter_number} 章记忆`,
      detail: "",
      startedAt: Date.now(),
      controller,
      workId: taskWorkId,
      chapterNumber: chapter.chapter_number,
    });
    try {
      let data: any;
      if (kind === "chapter") {
        data = await api(`/api/works/${taskWorkId}/chapters/${chapter.chapter_number}/generate`, {
          method: "POST",
          signal: controller.signal,
          body: { task_id: taskId, mode, do_memory: false },
        });
      }
      if (kind === "revise") {
        data = await api(`/api/works/${taskWorkId}/chapters/${chapter.chapter_number}/revise`, {
          method: "POST",
          signal: controller.signal,
          body: {
            task_id: taskId,
            instruction: instruction.trim(),
            current_text: plainText(),
            chapter_id: chapter.id,
            updated_at: chapter.updated_at,
            revision: Number(chapter.revision || 0),
          },
        });
      }
      if (kind === "memory") {
        data = await api(`/api/works/${taskWorkId}/chapters/${chapter.chapter_number}/memory`, {
          method: "POST",
          signal: controller.signal,
          body: {
            task_id: taskId,
            chapter_id: chapter.id,
            updated_at: chapter.updated_at,
            revision: Number(chapter.revision || 0),
            source_text_hash: await textHash(String(chapter.final_text || "").trim()),
          },
        });
      }
      const current = useAppStore.getState();
      const targetStillActive =
        current.page === "writing" &&
        Number(current.selectedWorkId) === taskWorkId &&
        Number(current.selectedChapter) === Number(chapter.chapter_number);
      if (targetStillActive && kind === "chapter") {
        setGenerationNotice(
          data.problem_draft || data.partial_stage
            ? data.quality_gate?.summary || "已保留问题稿，请检查后保存为最终稿。"
            : "",
        );
      }
      if (kind === "revise" && targetStillActive) {
        setInstruction("");
      }
      if (kind === "revise" && data.candidate_only && data.revised_text && targetStillActive) {
        setCandidateText(data.revised_text);
        const savedCandidate = Array.isArray(data.candidate_versions)
          ? data.candidate_versions.find(
              (item: Record<string, unknown>) => Number(item.id || 0) === Number(data.candidate_version_id || 0),
            )
          : null;
        setCandidateVersion(savedCandidate || null);
        setCandidateReview(data.review || null);
        setCandidateBlockers((data.quality_blockers || []).map((item: unknown) => String(item)));
        setInspectorTab("revision");
        queryClient.invalidateQueries({ queryKey: ["chapter", taskWorkId, chapter.chapter_number] });
        store.notify(data.message || "修订稿已保存到候选版本，当前编辑器正文未被替换。", "warning");
      } else {
        if (kind === "revise" && targetStillActive) {
          setCandidateText(null);
          setCandidateVersion(null);
          setCandidateReview(null);
          setCandidateBlockers([]);
        }
        queryClient.setQueryData(["chapter", taskWorkId, chapter.chapter_number], data);
        queryClient.invalidateQueries({ queryKey: ["chapter", taskWorkId, chapter.chapter_number] });
        queryClient.invalidateQueries({ queryKey: ["work", taskWorkId] });
        if (targetStillActive && editSequence.current === sequence) {
          setDirty(false);
          if (kind === "memory") {
            localStorage.removeItem(draftKey(chapter.chapter_number, taskWorkId));
            setCandidateText(null);
            setCandidateVersion(null);
          }
        }
        if (targetStillActive) {
          const warning = Boolean(data.problem_draft || data.partial_stage || data.candidate_only);
          store.notify(
            warning
              ? data.quality_gate?.summary || data.message || "候选稿已保留，请检查后确认。"
              : kind === "memory"
                ? "章节记忆已写入；如前文有改动，后文受影响章节需要重新同步记忆。"
                : kind === "revise"
                  ? "正文已按要求修订。"
                  : "本章正文生成完成。",
            warning ? "warning" : "success",
          );
        }
      }
      if (!targetStillActive) {
        current.addPendingResult({
          workId: taskWorkId,
          chapterNumber: chapter.chapter_number,
          title: kind === "memory" ? "记忆写入完成" : kind === "revise" ? "修订完成" : "正文生成完成",
          detail: `第 ${chapter.chapter_number} 章已有新结果。`,
        });
      }
    } catch (error) {
      if ((error as Error).name !== "AbortError") store.notify((error as Error).message, "danger");
    } finally {
      useAppStore.getState().removeTask(taskId);
      void refreshWork(queryClient, taskWorkId);
    }
  }

  async function loadContext(targetWorkId: number, targetChapter: number) {
    contextRequest.current?.abort();
    const controller = new AbortController();
    contextRequest.current = controller;
    setLoadingContext(true);
    try {
      const data = await api<any>(`/api/works/${targetWorkId}/chapters/${targetChapter}/context`, {
        signal: controller.signal,
      });
      const current = useAppStore.getState();
      if (Number(current.selectedWorkId) !== targetWorkId || Number(current.selectedChapter) !== targetChapter) return;
      setContext(data.context || {});
      setContextReadable(data.context_error ? `上下文构建失败：${data.context_error}` : data.context_readable || "");
    } catch (error) {
      if ((error as Error).name !== "AbortError") store.notify((error as Error).message, "danger");
    } finally {
      if (contextRequest.current === controller) {
        contextRequest.current = null;
        setLoadingContext(false);
      }
    }
  }

  useEffect(() => {
    contextRequest.current?.abort();
    setContext(null);
    setContextReadable("");
    setLoadingContext(false);
    if (inspectorTab === "continuity" && store.selectedWorkId && store.selectedChapter) {
      void loadContext(Number(store.selectedWorkId), Number(store.selectedChapter));
    }
    return () => contextRequest.current?.abort();
  }, [inspectorTab, store.selectedWorkId, store.selectedChapter]);

  const grouped = useMemo(
    () => groupChapters(chapters, outline.volume_outline, search),
    [chapters, outline.volume_outline, search],
  );

  useEffect(() => {
    if (!store.selectedWorkId || !grouped.length) return;
    const saved = readNumberList(expandedKey());
    setExpanded(saved === null ? grouped.map((group) => group.number) : saved);
  }, [store.selectedWorkId, Boolean(grouped.length)]);

  function toggleWritingVolume(number: number) {
    const next = expanded.includes(number) ? expanded.filter((item) => item !== number) : [...expanded, number];
    setExpanded(next);
    writeNumberList(expandedKey(), next);
  }

  const chapter = chapterState.data?.chapter;
  const workTask = store.tasks.some(
    (task) => task.kind !== "review" && Number(task.workId || 0) === Number(store.selectedWorkId),
  );
  const chapterTask = store.tasks.some(
    (task) =>
      task.kind !== "review" &&
      Number(task.workId || 0) === Number(store.selectedWorkId) &&
      Number(task.chapterNumber || 0) === Number(chapter?.chapter_number),
  );
  const workWideTask = store.tasks.some(
    (task) =>
      task.kind !== "review" &&
      Number(task.workId || 0) === Number(store.selectedWorkId) &&
      !task.chapterNumber,
  );
  const currentText = plainText();
  const hasText = Boolean(currentText.trim());
  const memorySynced = Boolean(
    chapter &&
      String(chapter.memory_json || "").trim() &&
      Number(chapter.memory_revision) === Number(chapter.revision),
  );
  const canSaveFinal = Boolean(chapter && hasText && !saveMutation.isPending && !chapterTask && !workWideTask);
  const canGenerateMemory = Boolean(
    chapter &&
      ["final", "memory"].includes(String(chapter.status)) &&
      String(chapter.final_text || "").trim() &&
      !dirty &&
      !chapterTask,
  );

  // Determine the ONE primary CTA for the current chapter state
  const primaryAction: "generate" | "save" | "memory" = !hasText
    ? "generate"
    : dirty || !["final", "memory"].includes(String(chapter?.status || ""))
      ? "save"
      : !memorySynced
        ? "memory"
        : "save";

  // Keyboard shortcuts: Ctrl/Cmd+S save, Ctrl/Cmd+\ zen mode, Esc exit zen, Alt+Up/Down chapter nav
  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "s") {
        event.preventDefault();
        if (canSaveFinal) saveMutation.mutate();
        return;
      }
      if ((event.ctrlKey || event.metaKey) && event.key === "\\") {
        event.preventDefault();
        store.toggleZenMode();
        return;
      }
      if (event.key === "Escape" && store.zenMode && !previewCandidate && !store.confirmRequest) {
        event.preventDefault();
        store.setZenMode(false);
        return;
      }
      if (event.altKey && (event.key === "ArrowUp" || event.key === "ArrowDown") && chapters.length > 1) {
        const sorted = [...chapters]
          .map((item) => Number(item.chapter_number))
          .sort((a, b) => a - b);
        const index = sorted.indexOf(Number(store.selectedChapter));
        if (index === -1) return;
        const target = event.key === "ArrowUp" ? sorted[index - 1] : sorted[index + 1];
        if (target !== undefined) {
          event.preventDefault();
          void chooseChapter(target);
        }
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [canSaveFinal, store.zenMode, previewCandidate, store.confirmRequest, chapters, store.selectedChapter]);

  const activeReview = dirty ? undefined : candidateReview || chapterState.data?.review;
  const visibleRevisionAdvice = useMemo(() => revisionAdviceFrom(activeReview), [activeReview]);
  const revisionCopyText = useMemo(() => formatRevisionCopy(visibleRevisionAdvice), [visibleRevisionAdvice]);
  const reviewSource = String(activeReview?.review_source_label || "").trim();
  const versions = chapterState.data?.candidate_versions || [];
  const titleStatus = titleStatusInfo(chapter?.title_status, Boolean(chapter?.title_locked));
  const titleReason = String(chapter?.title_reason || titleQualityReason(chapter?.title_quality_json) || "").trim();
  const visibleVersions = versions.filter(
    (version) => !candidateText || Number(version.id || 0) !== Number(candidateVersion?.id || 0),
  );

  function fillAdviceIntoInstruction(item: RevisionAdvice) {
    const line = [
      `修改位置：${item.target || item.evidence || "本章相关段落"}`,
      `修改要求：${item.action}`,
      item.keep ? `保持不变：${item.keep}` : "",
      item.avoid ? `避免：${item.avoid}` : "",
    ]
      .filter(Boolean)
      .join("；");
    setInstruction((prev) => (prev.trim() ? `${prev.trim()}\n${line}` : line));
    store.notify("已填入修改要求，可以直接点击「按要求修订」。", "info");
  }

  async function copyRevisionText() {
    if (!revisionCopyText.trim()) {
      store.notify("当前正文没有可复制的修订建议。", "warning");
      return;
    }
    try {
      if (navigator.clipboard?.writeText) {
        await navigator.clipboard.writeText(revisionCopyText);
      } else {
        const textarea = document.createElement("textarea");
        textarea.value = revisionCopyText;
        textarea.style.position = "fixed";
        textarea.style.opacity = "0";
        document.body.appendChild(textarea);
        textarea.select();
        const copied = document.execCommand("copy");
        textarea.remove();
        if (!copied) throw new Error("浏览器拒绝了复制操作");
      }
      store.notify(`已复制 ${visibleRevisionAdvice.length} 条修改建议。`, "success");
    } catch {
      store.notify("复制失败，请选中修订建议后手动复制。", "danger");
    }
  }

  function loadCandidate(text: string, notify = true) {
    if (workTask) {
      store.notify("当前作品仍有任务运行，暂时不能载入候选稿。", "warning");
      return;
    }
    loadingChapter.current = true;
    editor?.commands.setContent(textToHtml(text), { emitUpdate: false });
    editSequence.current += 1;
    setDirty(true);
    loadingChapter.current = false;
    saveLocalDraft();
    setPreviewCandidate(null);
    if (notify) store.notify("候选稿已载入编辑器，确认后可保存为最终稿。", "info");
  }

  async function promoteCandidate(text: string) {
    if (workTask || saveMutation.isPending) return;
    if (candidateText === text && candidateBlockers.length) {
      const summary = candidateBlockers
        .slice(0, 3)
        .map((item) => `· ${item}`)
        .join("\n");
      const ok = await confirmAction(`这份候选稿仍有 ${candidateBlockers.length} 项待检查问题：\n${summary}\n\n仍要直接保存为最终稿吗？`, {
        title: "保存候选稿为最终稿",
        confirmLabel: "仍要保存",
      });
      if (!ok) return;
    }
    loadingChapter.current = true;
    editor?.commands.setContent(textToHtml(text), { emitUpdate: false });
    editSequence.current += 1;
    setDirty(true);
    loadingChapter.current = false;
    saveLocalDraft();
    setPreviewCandidate(null);
    window.setTimeout(() => saveMutation.mutate(), 0);
  }

  async function deleteCandidate(versionId: unknown) {
    if (!chapter || !versionId || workTask) return;
    const ok = await confirmAction("删除后这份候选稿将无法恢复，确定删除吗？", {
      title: "删除候选稿",
      confirmLabel: "删除候选稿",
      tone: "danger",
    });
    if (!ok) return;
    try {
      await api(`/api/works/${store.selectedWorkId}/chapters/${chapter.chapter_number}/versions/${versionId}`, {
        method: "DELETE",
      });
      await queryClient.invalidateQueries({
        queryKey: ["chapter", store.selectedWorkId, chapter.chapter_number],
      });
      store.notify("候选稿已删除。", "success");
    } catch (error) {
      store.notify((error as Error).message, "danger");
    }
  }

  async function deleteChapterRange(fromCurrent: boolean) {
    if (!chapter || !store.selectedWorkId || workTask) return;
    const message = fromCurrent
      ? `删除第 ${chapter.chapter_number} 章及之后的全部章节？对应的正文、细纲与记忆将一并移除，且无法恢复。`
      : `删除第 ${chapter.chapter_number} 章？对应的正文、细纲与记忆将一并移除，且无法恢复。`;
    const ok = await confirmAction(message, {
      title: fromCurrent ? "批量删除后续章节" : `删除第 ${chapter.chapter_number} 章`,
      confirmLabel: fromCurrent ? "确认批量删除" : "删除章节",
      tone: "danger",
    });
    if (!ok) return;
    try {
      const suffix = fromCurrent ? "/delete-from" : "";
      const data = await api<WorkState & { deleted_count?: number }>(
        `/api/works/${store.selectedWorkId}/chapters/${chapter.chapter_number}${suffix}`,
        {
          method: "DELETE",
          body: { chapter_id: chapter.id, updated_at: chapter.updated_at, revision: Number(chapter.revision || 0) },
        },
      );
      queryClient.setQueryData(["work", store.selectedWorkId], data);
      queryClient.removeQueries({ queryKey: ["chapter", store.selectedWorkId] });
      const remaining = data.outline?.chapters || data.chapters || [];
      const next =
        [...remaining]
          .sort((a, b) => Number(a.chapter_number) - Number(b.chapter_number))
          .find((item) => Number(item.chapter_number) >= chapter.chapter_number) ||
        [...remaining].sort((a, b) => Number(b.chapter_number) - Number(a.chapter_number))[0];
      store.selectChapter(next ? Number(next.chapter_number) : null);
      setDirty(false);
      localStorage.removeItem(draftKey(chapter.chapter_number, Number(store.selectedWorkId)));
      store.notify(
        fromCurrent ? `已删除 ${Number(data.deleted_count || 0)} 章。` : `第 ${chapter.chapter_number} 章已删除。`,
        "success",
      );
    } catch (error) {
      store.notify((error as Error).message, "danger");
    }
  }

  async function handleClearChapter() {
    if (!chapter || !store.selectedWorkId || workTask) return;
    const ok = await confirmAction(`清空第 ${chapter.chapter_number} 章正文？章节细纲会保留，正文清空后不可撤销。`, {
      title: "清空本章正文",
      confirmLabel: "清空正文",
      tone: "danger",
    });
    if (!ok) return;
    try {
      await api(`/api/works/${store.selectedWorkId}/chapters/${chapter.chapter_number}/clear-text`, {
        method: "POST",
        body: { chapter_id: chapter.id, updated_at: chapter.updated_at, revision: Number(chapter.revision || 0) },
      });
      localStorage.removeItem(draftKey(chapter.chapter_number));
      setDirty(false);
      await queryClient.invalidateQueries({ queryKey: ["work", store.selectedWorkId] });
      await queryClient.invalidateQueries({
        queryKey: ["chapter", store.selectedWorkId, chapter.chapter_number],
      });
      store.notify("本章正文已清空。", "success");
    } catch (error) {
      store.notify((error as Error).message, "danger");
    }
  }

  const editorStyle = {
    "--editor-font":
      store.editorFont === "serif"
        ? "var(--font-serif)"
        : store.editorFont === "kaiti"
          ? "var(--font-kaiti)"
          : "var(--font-ui)",
    "--editor-size": `${store.editorFontSize}px`,
    "--editor-lh": String(store.editorLineHeight),
  } as CSSProperties;

  if (!store.selectedWorkId) {
    return (
      <div className="page">
        <PageHeader title="正文写作" />
        <EmptyState
          title="还没有选中作品"
          description="点击左侧「新建作品」或切换已有作品，章节目录与正文编辑器会显示在这里。"
        />
      </div>
    );
  }

  return (
    <div className="page">
      <PageHeader
        title="正文写作"
        description={chapter ? "Ctrl+S 保存 · Ctrl+\\ 专注模式" : "章节独立加载"}
        actions={
          <>
            <button
              className={`icon-button ${store.chapterRailOpen ? "active" : ""}`}
              type="button"
              onClick={store.toggleChapterRail}
              title={store.chapterRailOpen ? "收起章节目录" : "展开章节目录"}
            >
              {store.chapterRailOpen ? <PanelLeftClose size={17} /> : <PanelLeftOpen size={17} />}
            </button>

            <Select
              className="writing-mode-select"
              size="sm"
              value={mode}
              ariaLabel="生成方式"
              align="right"
              options={[
                { value: "standard", label: "正式生成", description: "完整上下文与衔接约束" },
                { value: "fast", label: "快速试稿", description: "更轻量快速出初稿" },
              ]}
              onChange={setMode}
            />

            <button
              className={`btn ${primaryAction === "generate" ? "primary" : ""}`}
              type="button"
              disabled={!chapter || chapterTask}
              onClick={() => runTask("chapter")}
            >
              <Sparkles size={15} />
              {hasText ? "重新生成" : "生成本章"}
            </button>

            <button
              className={`btn ${primaryAction === "save" ? "primary" : ""}`}
              type="button"
              disabled={!canSaveFinal}
              onClick={() => saveMutation.mutate()}
              title="快捷键 Ctrl+S"
            >
              <Save size={15} />
              {saveMutation.isPending ? "保存中..." : "保存最终稿"}
            </button>

            <button
              className={`btn ${primaryAction === "memory" ? "primary" : ""}`}
              type="button"
              disabled={!canGenerateMemory}
              title={canGenerateMemory ? "根据已保存最终稿提取记忆" : "请先确认并保存最终稿"}
              onClick={() => runTask("memory")}
            >
              <FileClock size={15} />
              写入记忆
            </button>

            {/* Typography Settings Popover */}
            <div className="button-menu" ref={typoRef}>
              <button
                className={`icon-button ${typoOpen ? "active" : ""}`}
                type="button"
                aria-expanded={typoOpen}
                onClick={() => setTypoOpen((open) => !open)}
                title="正文排版设置"
              >
                <Type size={17} />
              </button>
              {typoOpen && (
                <div className="menu-popover typography-popover" role="dialog" aria-label="正文排版设置">
                  <div className="typo-row">
                    <label>正文字体</label>
                    <div className="segmented-group">
                      <button
                        type="button"
                        className={store.editorFont === "sans" ? "active" : ""}
                        onClick={() => store.setEditorTypography({ font: "sans" })}
                      >
                        黑体
                      </button>
                      <button
                        type="button"
                        className={store.editorFont === "serif" ? "active" : ""}
                        onClick={() => store.setEditorTypography({ font: "serif" })}
                      >
                        宋体
                      </button>
                      <button
                        type="button"
                        className={store.editorFont === "kaiti" ? "active" : ""}
                        onClick={() => store.setEditorTypography({ font: "kaiti" })}
                      >
                        楷体
                      </button>
                    </div>
                  </div>
                  <div className="typo-row">
                    <label>正文字号</label>
                    <div className="segmented-group">
                      {[16, 17, 18, 20].map((size) => (
                        <button
                          key={size}
                          type="button"
                          className={store.editorFontSize === size ? "active" : ""}
                          onClick={() => store.setEditorTypography({ fontSize: size })}
                        >
                          {size}px
                        </button>
                      ))}
                    </div>
                  </div>
                  <div className="typo-row">
                    <label>行间距</label>
                    <div className="segmented-group">
                      {[
                        [1.75, "紧凑"],
                        [1.9, "舒适"],
                        [2.1, "宽松"],
                      ].map(([lh, label]) => (
                        <button
                          key={String(lh)}
                          type="button"
                          className={store.editorLineHeight === Number(lh) ? "active" : ""}
                          onClick={() => store.setEditorTypography({ lineHeight: Number(lh) })}
                        >
                          {label}
                        </button>
                      ))}
                    </div>
                  </div>
                </div>
              )}
            </div>

            <button
              className={`icon-button ${store.zenMode ? "active" : ""}`}
              type="button"
              onClick={store.toggleZenMode}
              title="专注写作模式（Ctrl+\）"
            >
              {store.zenMode ? <Minimize2 size={17} /> : <Maximize2 size={17} />}
            </button>

            <button
              className={`icon-button ${store.inspectorOpen ? "active" : ""}`}
              type="button"
              onClick={store.toggleInspector}
              title={store.inspectorOpen ? "收起辅助面板" : "展开辅助面板"}
            >
              {store.inspectorOpen ? <PanelRightClose size={17} /> : <PanelRightOpen size={17} />}
            </button>

            <div className="button-menu" ref={menuRef}>
              <button
                className="icon-button"
                type="button"
                aria-expanded={menuOpen}
                aria-haspopup="menu"
                onClick={() => setMenuOpen((open) => !open)}
                title="更多章节操作"
              >
                <MoreHorizontal size={17} />
              </button>
              {menuOpen && (
                <div className="menu-popover" role="menu">
                  <button
                    className="btn danger"
                    type="button"
                    role="menuitem"
                    onClick={() => {
                      setMenuOpen(false);
                      void handleClearChapter();
                    }}
                    disabled={!chapter || workTask}
                  >
                    <Trash2 size={15} />
                    清空本章正文
                  </button>
                  <button
                    className="btn danger"
                    type="button"
                    role="menuitem"
                    onClick={() => {
                      setMenuOpen(false);
                      void deleteChapterRange(false);
                    }}
                    disabled={!chapter || workTask}
                  >
                    <Trash2 size={15} />
                    删除当前章节
                  </button>
                  <button
                    className="btn danger"
                    type="button"
                    role="menuitem"
                    onClick={() => {
                      setMenuOpen(false);
                      void deleteChapterRange(true);
                    }}
                    disabled={!chapter || workTask}
                  >
                    <Trash2 size={15} />
                    删除本章及之后
                  </button>
                </div>
              )}
            </div>
          </>
        }
      />

      <div
        className={`writing-shell ${store.chapterRailOpen ? "" : "rail-closed"} ${
          store.inspectorOpen ? "" : "inspector-closed"
        } ${store.zenMode ? "zen" : ""}`}
      >
        {/* Left Chapter Directory */}
        <aside className="chapter-rail" aria-label="章节目录">
          <div className="rail-search">
            <div className="search-box">
              <Search size={15} />
              <input
                className="input"
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                placeholder="搜索章节标题或细纲"
              />
            </div>
          </div>
          <div className="chapter-list">
            {grouped.map((group) => (
              <div className="volume-group" key={group.number}>
                <button
                  type="button"
                  className="volume-heading"
                  onClick={() => toggleWritingVolume(group.number)}
                >
                  {expanded.includes(group.number) ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
                  <span>
                    第 {group.number} 卷 · {group.title}
                  </span>
                </button>
                {expanded.includes(group.number) && (
                  <div className="volume-chapters">
                    {group.chapters.map((item) => (
                      <button
                        type="button"
                        className={`chapter-row ${
                          Number(item.chapter_number) === Number(store.selectedChapter) ? "active" : ""
                        }`}
                        key={item.chapter_number}
                        onClick={() => void chooseChapter(Number(item.chapter_number))}
                      >
                        <span>
                          <strong>
                            第 {item.chapter_number} 章 · {item.title || "未命名"}
                          </strong>
                          <small>{statusText(item.status)}</small>
                        </span>
                        <i className={`chapter-status-dot ${item.status || ""}`} />
                      </button>
                    ))}
                  </div>
                )}
              </div>
            ))}
            {!grouped.length && <p className="list-empty">暂无匹配章节</p>}
          </div>
        </aside>

        {/* Center Paper Manuscript Canvas */}
        <section className="editor-column">
          {store.zenMode && (
            <div className="zen-floating-bar">
              <button
                className="btn small primary"
                type="button"
                disabled={!canSaveFinal}
                onClick={() => saveMutation.mutate()}
              >
                <Save size={14} />
                {saveMutation.isPending ? "保存中" : "保存最终稿"}
              </button>
              <button
                className="btn small quiet"
                type="button"
                onClick={() => store.setZenMode(false)}
                title="退出专注模式（Esc / Ctrl+\）"
              >
                <Minimize2 size={14} />
                退出专注
              </button>
            </div>
          )}

          {chapterState.isLoading ? (
            <div className="loading-block">正在载入章节...</div>
          ) : chapter ? (
            <>
              <div className="editor-scroll" ref={editorScroll} onScroll={saveScroll}>
                <div className="manuscript-wrap" key={chapter.id} style={editorStyle}>
                  <SeamPreview
                    workId={Number(store.selectedWorkId)}
                    chapterNumber={Number(chapter.chapter_number)}
                  />

                  {generationNotice && (
                    <p className="advanced-rule" role="status">
                      {generationNotice}
                    </p>
                  )}

                  <header className="manuscript-header">
                    <div className="manuscript-meta-row">
                      <span className="chapter-number-pill">第 {chapter.chapter_number} 章</span>
                      <span className={`status-badge ${chapter.status || ""}`}>{statusText(chapter.status)}</span>
                      <span className={`title-status ${titleStatus.key}`} title={titleReason || titleStatus.hint}>
                        {titleStatus.label}
                      </span>
                    </div>
                    <input
                      className="title-input"
                      value={title}
                      onChange={(event) => {
                        const nextTitle = event.target.value;
                        setTitle(nextTitle);
                        editSequence.current += 1;
                        setDirty(true);
                        saveLocalDraft(nextTitle);
                      }}
                      placeholder="输入章节标题..."
                    />
                  </header>

                  <EditorContent editor={editor} />
                </div>
              </div>

              <footer className="editor-status">
                <div className="editor-status-metrics">
                  <span className={dirty ? "dirty" : "saved"}>
                    {dirty ? "有未保存修改" : savedAt ? `${savedAt} 已保存` : "已同步"}
                  </span>
                  <span>{wordCount(currentText).toLocaleString()} 字</span>
                  <span>第 {Number(chapter.revision || 0)} 版</span>
                  <span>记忆：{memorySynced ? "已入库" : "待写入"}</span>
                </div>
                <div className="editor-status-actions">
                  <span title={titleReason || titleStatus.hint}>标题：{titleReason || titleStatus.label}</span>
                </div>
              </footer>
            </>
          ) : (
            <EmptyState
              title="选择一章开始写作"
              description="如果还没有章节细纲，可以先前往「大纲与细纲」生成章节细纲。"
              action={
                <button className="btn primary" type="button" onClick={() => store.setPage("outline")}>
                  前往大纲与细纲
                </button>
              }
            />
          )}
        </section>

        {/* Right Structured Inspector */}
        <aside className="inspector" aria-label="创作辅助面板">
          <div className="inspector-tabs" role="tablist">
            {(
              [
                ["task", "任务"],
                ["continuity", "衔接"],
                ["revision", "审稿修订"],
                ["memory", "记忆"],
                ["versions", `候选${visibleVersions.length + (candidateText ? 1 : 0) > 0 ? `(${visibleVersions.length + (candidateText ? 1 : 0)})` : ""}`],
              ] as Array<[InspectorTab, string]>
            ).map(([key, label]) => (
              <button
                key={key}
                type="button"
                role="tab"
                aria-selected={inspectorTab === key}
                className={inspectorTab === key ? "active" : ""}
                onClick={() => setInspectorTab(key)}
              >
                {label}
              </button>
            ))}
            <button
              className="inspector-close"
              type="button"
              onClick={store.toggleInspector}
              title="收起辅助面板"
              aria-label="收起辅助面板"
            >
              <X size={15} />
            </button>
          </div>

          <div className="inspector-content">
            {inspectorTab === "task" && (
              <div className="inspector-panel" key="tab-task">
                <h3>本章任务</h3>
                <TaskStructuredView chapter={chapter} fallback={chapterState.data?.outline_readable} />
              </div>
            )}

            {inspectorTab === "continuity" && (
              <div className="inspector-panel" key="tab-continuity">
                <h3>上下章衔接</h3>
                <ContinuityStructuredView
                  loading={loadingContext}
                  context={context}
                  fallback={contextReadable}
                />
              </div>
            )}

            {inspectorTab === "revision" && (
              <div className="inspector-panel revision-box" key="tab-revision">
                <h3>审稿与修订</h3>
                <label className="check-field">
                  <input
                    type="checkbox"
                    checked={autoReviewOnSave}
                    onChange={(e) => {
                      const next = e.target.checked;
                      setAutoReviewOnSave(next);
                      try {
                        localStorage.setItem("hi-story:auto-review-on-save", next ? "1" : "0");
                      } catch {
                        /* ignore */
                      }
                    }}
                  />
                  保存最终稿后自动触发 AI 审稿
                </label>

                {reviewSource && <p className="review-source">审稿来源：{reviewSource}</p>}
                {candidateText && (
                  <p className="candidate-warning">当前显示的是候选稿复审结果，不会覆盖编辑器里的正文。</p>
                )}
                {!candidateText && reviewStatus === "pending" && (
                  <p className="revision-empty">正在检查当前正文的衔接、因果与人物表现...</p>
                )}

                {visibleRevisionAdvice.length > 0 ? (
                  <div className="revision-advice-list">
                    {visibleRevisionAdvice.map((item, index) => (
                      <section className="revision-advice-item" key={`${index}-${item.target}-${item.action}`}>
                        <div className="revision-advice-head">
                          <span className="revision-advice-num">{index + 1}</span>
                          <strong>{item.target || item.evidence || "本章相关段落"}</strong>
                        </div>
                        {item.evidence && item.evidence !== item.target && (
                          <p>
                            <b>依据：</b>
                            {item.evidence}
                          </p>
                        )}
                        <p>
                          <b>建议：</b>
                          {item.action}
                        </p>
                        <div className="revision-advice-actions">
                          <button
                            className="btn small quiet"
                            type="button"
                            onClick={() => fillAdviceIntoInstruction(item)}
                          >
                            <ArrowDownToLine size={14} />
                            填入修改要求
                          </button>
                        </div>
                      </section>
                    ))}
                  </div>
                ) : (
                  reviewStatus !== "pending" && (
                    <p className="revision-empty">
                      {candidateText
                        ? "当前候选稿暂无可用修订建议。"
                        : reviewMessage || "点击下方「AI 审稿」可检查跨章衔接、因果逻辑与人物表现。"}
                    </p>
                  )
                )}

                <div className="revision-toolbar">
                  {!candidateText && chapterState.data && (
                    <button
                      className="btn"
                      type="button"
                      disabled={dirty || reviewStatus === "pending" || chapterTask || !hasText}
                      title={dirty ? "请先保存当前修改后再审稿" : "调用 AI 检查当前正文"}
                      onClick={() =>
                        void reviewSavedChapter(chapterState.data!, {
                          workId: Number(store.selectedWorkId),
                          chapterNumber: Number(chapter?.chapter_number),
                        })
                      }
                    >
                      <Sparkles size={15} />
                      {reviewStatus === "pending" ? "正在审稿..." : reviewStatus === "failed" ? "重新审稿" : "AI 审稿"}
                    </button>
                  )}
                  <button
                    className="btn"
                    type="button"
                    disabled={!revisionCopyText.trim()}
                    onClick={() => void copyRevisionText()}
                  >
                    <Copy size={15} />
                    复制全部建议
                  </button>
                </div>

                <label className="field">
                  修改要求
                  <textarea
                    rows={4}
                    value={instruction}
                    onChange={(e) => setInstruction(e.target.value)}
                    placeholder="点击上方「填入修改要求」，或直接写清楚要修改的段落与方向。"
                  />
                </label>

                <button
                  className="btn primary"
                  type="button"
                  disabled={!instruction.trim() || chapterTask}
                  onClick={() => void runTask("revise")}
                >
                  <Play size={15} />
                  按要求修订
                </button>
              </div>
            )}

            {inspectorTab === "memory" && (
              <div className="inspector-panel" key="tab-memory">
                <h3>章节记忆</h3>
                <MemoryStructuredView chapter={chapter} fallback={chapterState.data?.memory_readable} />
              </div>
            )}

            {inspectorTab === "versions" && (
              <div className="inspector-panel" key="tab-versions">
                <h3>候选版本</h3>
                {candidateText && (
                  <Candidate
                    text={candidateText}
                    label="本次修订候选稿"
                    candidateNumber={Number(candidateVersion?.candidate_number || 0) || undefined}
                    createdAt={String(candidateVersion?.created_at || "")}
                    source={String(candidateVersion?.candidate_source || "刚刚生成")}
                    latest={Boolean(candidateVersion?.is_latest)}
                    disabled={Boolean(workTask) || saveMutation.isPending}
                    onPreview={() => setPreviewCandidate({ text: candidateText, label: "本次修订候选稿" })}
                    onLoad={() => loadCandidate(candidateText)}
                    onPromote={() => void promoteCandidate(candidateText)}
                  />
                )}
                {visibleVersions.map((version) => {
                  const text = String(version.content || "");
                  const label = candidateLabel(version);
                  return (
                    <Candidate
                      key={String(version.id)}
                      text={text}
                      label={label}
                      candidateNumber={Number(version.candidate_number || 0) || undefined}
                      createdAt={String(version.created_at || "")}
                      source={String(version.candidate_source || "候选稿")}
                      latest={Boolean(version.is_latest)}
                      disabled={Boolean(workTask) || saveMutation.isPending}
                      onPreview={() => setPreviewCandidate({ text, label })}
                      onLoad={() => loadCandidate(text)}
                      onPromote={() => void promoteCandidate(text)}
                      onDelete={() => void deleteCandidate(version.id)}
                    />
                  );
                })}
                {!candidateText && !visibleVersions.length && (
                  <p className="revision-empty">
                    暂无候选版本。未通过自动验收或保留对比的修订稿会存放在这里，不会覆盖你的最终稿。
                  </p>
                )}
              </div>
            )}
          </div>
        </aside>
      </div>

      {previewCandidate && (
        <div
          className="modal-backdrop"
          role="presentation"
          onMouseDown={() => setPreviewCandidate(null)}
        >
          <section
            className="candidate-preview"
            role="dialog"
            aria-modal="true"
            aria-label="候选稿预览"
            onMouseDown={(event) => event.stopPropagation()}
          >
            <header>
              <div>
                <strong>{previewCandidate.label}</strong>
                <span>候选稿预览，尚未覆盖最终稿</span>
              </div>
              <button
                className="icon-button"
                type="button"
                title="关闭预览"
                onClick={() => setPreviewCandidate(null)}
              >
                <X size={17} />
              </button>
            </header>
            <div className="candidate-preview-body">{previewCandidate.text}</div>
            <footer>
              <button className="btn" type="button" onClick={() => setPreviewCandidate(null)}>
                关闭
              </button>
              <button
                className="btn"
                type="button"
                disabled={Boolean(workTask) || saveMutation.isPending}
                onClick={() => loadCandidate(previewCandidate.text)}
              >
                <Eye size={15} />
                载入编辑器
              </button>
              <button
                className="btn primary"
                type="button"
                disabled={Boolean(workTask) || saveMutation.isPending}
                onClick={() => void promoteCandidate(previewCandidate.text)}
              >
                <Save size={15} />
                保存为最终稿
              </button>
            </footer>
          </section>
        </div>
      )}
    </div>
  );
}

function Candidate({
  text,
  label,
  candidateNumber,
  createdAt,
  source = "候选稿",
  meta = "未覆盖最终稿",
  latest = false,
  disabled = false,
  onPreview,
  onLoad,
  onPromote,
  onDelete,
}: {
  text: string;
  label: string;
  candidateNumber?: number;
  createdAt?: string;
  source?: string;
  meta?: string;
  latest?: boolean;
  disabled?: boolean;
  onPreview: () => void;
  onLoad: () => void;
  onPromote: () => void;
  onDelete?: () => void;
}) {
  const displayLabel = candidateNumber ? `第 ${candidateNumber} 次候选稿` : label;
  return (
    <div className="candidate">
      <div className="candidate-head">
        <div className="candidate-title">
          <strong>{displayLabel}</strong>
          {latest && <span className="latest-mark">最新</span>}
        </div>
        <span className="status-badge problem_draft">{meta}</span>
      </div>
      <div className="candidate-meta">
        {formatCandidateTime(createdAt)} · {candidateNumber ? source : "本次修订"}
      </div>
      <p>{text}</p>
      <div className="candidate-actions">
        <button className="btn small" type="button" onClick={onPreview}>
          <Eye size={14} />
          预览
        </button>
        <button className="btn small" type="button" disabled={disabled} onClick={onLoad}>
          <Play size={14} />
          载入
        </button>
        <button className="btn small" type="button" disabled={disabled} onClick={onPromote}>
          <Save size={14} />
          转为最终稿
        </button>
        {onDelete && (
          <button
            className="icon-button danger-icon"
            type="button"
            disabled={disabled}
            title="删除候选稿"
            onClick={onDelete}
          >
            <Trash2 size={14} />
          </button>
        )}
      </div>
    </div>
  );
}

function candidateLabel(version: Record<string, unknown>): string {
  const name = String(version.version_name || "");
  if (name === "web_user_instruction_first_pass") return "第一轮修订稿";
  if (name.startsWith("reviser_rejected_repeat_")) return "重复风险未采用稿";
  if (name.startsWith("reviser_rejected_style_")) return "风格校验未采用稿";
  return "历史候选稿";
}

function formatCandidateTime(value?: string) {
  if (!value) return "刚刚生成";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value.replace("T", " ").slice(0, 19);
  return date.toLocaleString("zh-CN", { hour12: false });
}

function titleStatusInfo(value: unknown, locked: boolean) {
  const key = locked ? "manual" : String(value || "provisional").toLowerCase();
  const states: Record<string, { label: string; hint: string }> = {
    final: { label: "标题已研判", hint: "标题已通过正文事实、核心变化与细纲一致性研判。" },
    provisional: { label: "暂定标题", hint: "该标题来自细纲，正文完成后会自动研判。" },
    pending: { label: "标题待确认", hint: "正文已保存，但当前标题未通过自动研判，暂保留现有标题。" },
    manual: { label: "手动标题", hint: "此标题由你手动确认，自动研判不会覆盖。" },
  };
  return { key: states[key] ? key : "pending", ...(states[key] || states.pending) };
}

function titleQualityReason(value: unknown) {
  const quality = safeJson(value, {}) as Record<string, unknown>;
  return String(quality.reason || "");
}

async function textHash(text: string) {
  const bytes = new TextEncoder().encode(text);
  if (globalThis.crypto?.subtle?.digest) {
    return Array.from(new Uint8Array(await globalThis.crypto.subtle.digest("SHA-256", bytes)))
      .map((value) => value.toString(16).padStart(2, "0"))
      .join("");
  }
  return sha256Fallback(bytes);
}

function sha256Fallback(data: Uint8Array): string {
  const K = [
    0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5,
    0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174,
    0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da,
    0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967,
    0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85,
    0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
    0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3,
    0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208, 0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2,
  ];
  const H = [0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a, 0x510e527f, 0x9b05688c, 0x1f83d9ab, 0x5be0cd19];
  const len = data.length;
  const bitLen = len * 8;
  const paddedLen = ((len + 9 + 63) >> 6) << 6;
  const buf = new Uint8Array(paddedLen);
  buf.set(data);
  buf[len] = 0x80;
  const view = new DataView(buf.buffer);
  view.setUint32(paddedLen - 8, Math.floor(bitLen / 0x100000000), false);
  view.setUint32(paddedLen - 4, bitLen >>> 0, false);
  const w = new Uint32Array(64);
  const rotr = (x: number, n: number) => (x >>> n) | (x << (32 - n));
  for (let offset = 0; offset < paddedLen; offset += 64) {
    for (let i = 0; i < 16; i += 1) w[i] = view.getUint32(offset + i * 4, false);
    for (let i = 16; i < 64; i += 1) {
      const s0 = rotr(w[i - 15], 7) ^ rotr(w[i - 15], 18) ^ (w[i - 15] >>> 3);
      const s1 = rotr(w[i - 2], 17) ^ rotr(w[i - 2], 19) ^ (w[i - 2] >>> 10);
      w[i] = (w[i - 16] + s0 + w[i - 7] + s1) >>> 0;
    }
    let [a, b, c, d, e, f, g, h] = H;
    for (let i = 0; i < 64; i += 1) {
      const S1 = rotr(e, 6) ^ rotr(e, 11) ^ rotr(e, 25);
      const ch = (e & f) ^ (~e & g);
      const temp1 = (h + S1 + ch + K[i] + w[i]) >>> 0;
      const S0 = rotr(a, 2) ^ rotr(a, 13) ^ rotr(a, 22);
      const maj = (a & b) ^ (a & c) ^ (b & c);
      const temp2 = (S0 + maj) >>> 0;
      h = g;
      g = f;
      f = e;
      e = (d + temp1) >>> 0;
      d = c;
      c = b;
      b = a;
      a = (temp1 + temp2) >>> 0;
    }
    H[0] = (H[0] + a) >>> 0;
    H[1] = (H[1] + b) >>> 0;
    H[2] = (H[2] + c) >>> 0;
    H[3] = (H[3] + d) >>> 0;
    H[4] = (H[4] + e) >>> 0;
    H[5] = (H[5] + f) >>> 0;
    H[6] = (H[6] + g) >>> 0;
    H[7] = (H[7] + h) >>> 0;
  }
  return H.map((v) => v.toString(16).padStart(8, "0")).join("");
}

function textToHtml(text: string) {
  return String(text || "")
    .split(/\n{2,}|\r?\n/)
    .filter(Boolean)
    .map((line) => `<p>${escapeHtml(line)}</p>`)
    .join("");
}

function escapeHtml(text: string) {
  return text.replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll(">", "&gt;");
}

function revisionAdviceFrom(review?: Record<string, unknown>): RevisionAdvice[] {
  const reviewSource = String(review?.review_source || "unknown").trim().toLowerCase();
  if (reviewSource !== "ai" && reviewSource !== "ai_semantic") return [];
  const plan = Array.isArray(review?.revision_plan) ? review.revision_plan : [];
  const suggestions = Array.isArray(review?.suggestions) ? review.suggestions : [];
  const source = plan.length ? plan : suggestions;
  return source
    .map((item) => {
      if (typeof item === "string") {
        return { target: "", evidence: "", action: item.trim(), keep: "", avoid: "" };
      }
      if (!item || typeof item !== "object") return null;
      const value = item as Record<string, unknown>;
      return {
        target: String(value.target || "").trim(),
        evidence: String(value.evidence || "").trim(),
        action: String(value.action || "").trim(),
        keep: String(value.keep || "").trim(),
        avoid: String(value.avoid || "").trim(),
      };
    })
    .filter((item): item is RevisionAdvice => Boolean(item?.action))
    .slice(0, 5);
}

function formatRevisionCopy(items: RevisionAdvice[]) {
  return items
    .map((item, index) =>
      [
        `${index + 1}. 修改目标：${item.target || item.evidence || "本章相关段落"}`,
        `   修改：${item.action}`,
        item.keep ? `   保留：${item.keep}` : "",
        item.avoid ? `   避免：${item.avoid}` : "",
      ]
        .filter(Boolean)
        .join("\n"),
    )
    .join("\n\n");
}

function groupChapters(
  chapters: ChapterSummary[],
  volumes: Array<Record<string, unknown>>,
  search: string,
) {
  const map = new Map<number, { number: number; title: string; chapters: ChapterSummary[] }>();
  volumes.forEach((volume, index) => {
    const number = Number(volume.volume_number || index + 1);
    map.set(number, { number, title: String(volume.title || "未命名"), chapters: [] });
  });
  chapters.forEach((chapter) => {
    const detail = safeJson(chapter.outline_json, {});
    const number = Number(chapter.volume_number || detail.volume_number || 1);
    if (!map.has(number)) map.set(number, { number, title: `第${number}卷`, chapters: [] });
    if (
      !search ||
      `${chapter.title || ""}${chapter.outline || ""}${chapter.summary || ""}`
        .toLowerCase()
        .includes(search.toLowerCase())
    ) {
      map.get(number)!.chapters.push(chapter);
    }
  });
  return [...map.values()].filter((group) => group.chapters.length).sort((a, b) => a.number - b.number);
}
