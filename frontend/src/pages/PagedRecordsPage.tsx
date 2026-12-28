import { useEffect, useState } from "react";
import { ChevronDown, ChevronRight, RefreshCw } from "lucide-react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { EmptyState } from "../components/EmptyState";
import { PageHeader } from "../components/PageHeader";
import { Select } from "../components/Select";
import { api } from "../services/api";
import { useAppStore } from "../stores/appStore";
import { formatTime, readable, recordTitle, statusText } from "../utils/format";

type RecordItem = Record<string, unknown> & { record_type?: string };
type RecordPage = { items: RecordItem[]; page: number; page_size: number; total: number };

export function RecordsPage() {
  const store = useAppStore();
  const queryClient = useQueryClient();
  const workId = store.selectedWorkId;
  const [filter, setFilter] = useState("all");
  const [open, setOpen] = useState<string | null>(null);
  const [page, setPage] = useState(1);
  const pageSize = 40;
  const kind = filter === "chapter" ? "all" : filter;
  const chapter = filter === "chapter" ? store.selectedChapter : null;

  const query = useQuery({
    queryKey: ["records-page", workId, page, kind, chapter],
    queryFn: () =>
      api<RecordPage>(
        `/api/works/${workId}/records-page?page=${page}&page_size=${pageSize}&kind=${encodeURIComponent(kind)}${chapter ? `&chapter_number=${chapter}` : ""}`,
      ),
    enabled: Boolean(workId),
  });

  useEffect(() => {
    setPage(1);
    setOpen(null);
  }, [workId, chapter]);

  if (!workId) {
    return (
      <div className="page">
        <PageHeader title="运行记录" />
        <EmptyState title="还没有选中作品" description="选择作品后，每次大纲、正文、审稿与记忆任务都会记录在这里。" />
      </div>
    );
  }

  const records = query.data?.items || [];
  const total = query.data?.total || 0;
  const totalPages = Math.max(1, Math.ceil(total / pageSize));

  return (
    <div className="page">
      <PageHeader
        title="运行记录"
        description="按时间倒序展示任务与模型调用，点击任意条目展开详情"
        actions={
          <>
            <Select
              className="record-filter"
              size="sm"
              align="right"
              value={filter}
              ariaLabel="记录筛选"
              options={[
                { value: "all", label: "全部记录" },
                { value: "chapter", label: "当前章节" },
                { value: "chapterOutlines", label: "细纲生成" },
                { value: "revise", label: "修订记录" },
                { value: "memory", label: "记忆记录" },
                { value: "failed", label: "失败记录" },
              ]}
              onChange={(next) => {
                setFilter(next);
                setPage(1);
                setOpen(null);
              }}
            />
            <button
              className="icon-button"
              type="button"
              title="刷新记录"
              onClick={() => void queryClient.invalidateQueries({ queryKey: ["records-page", workId] })}
            >
              <RefreshCw size={16} />
            </button>
          </>
        }
      />

      <main className="records-page">
        <div className="record-timeline">
          {query.isLoading ? (
            <div className="loading-block">正在读取运行记录...</div>
          ) : (
            records.map((record, index) => {
              const id = `${record.record_type || "record"}-${String(record.id || index)}`;
              const expanded = open === id;
              const isFailed = ["failed", "error", "interrupted"].includes(String(record.status));
              return (
                <article className={`record-entry ${isFailed ? "failed" : ""}`} key={id}>
                  <div className="record-marker" />
                  <div className="record-main">
                    <button
                      type="button"
                      className="record-toggle"
                      aria-expanded={expanded}
                      onClick={() => setOpen(expanded ? null : id)}
                    >
                      {expanded ? <ChevronDown size={16} /> : <ChevronRight size={16} />}
                      <span>
                        <strong>{recordTitle(record.title || record.kind)}</strong>
                        <small>
                          {formatTime(record.created_at)}
                          {record.chapter_number ? ` · 第 ${String(record.chapter_number)} 章` : ""}
                        </small>
                      </span>
                      <em>{statusText(record.status)}</em>
                    </button>
                    {expanded && <RecordDetails workId={workId} record={record} />}
                  </div>
                </article>
              );
            })
          )}

          {!query.isLoading && !records.length && (
            <EmptyState
              title="暂无运行记录"
              description="生成正文、细纲或执行审稿后，运行轨迹与耗时信息会出现在这里。"
            />
          )}

          {totalPages > 1 && (
            <div className="pager record-pager">
              <button
                className="btn small"
                type="button"
                disabled={page === 1}
                onClick={() => {
                  setPage(page - 1);
                  setOpen(null);
                }}
              >
                上一页
              </button>
              <span>
                {page} / {totalPages} · 共 {total} 条
              </span>
              <button
                className="btn small"
                type="button"
                disabled={page >= totalPages}
                onClick={() => {
                  setPage(page + 1);
                  setOpen(null);
                }}
              >
                下一页
              </button>
            </div>
          )}
        </div>
      </main>
    </div>
  );
}

function recordDetail(record: RecordItem) {
  if (record.record_type !== "task") return record;
  const detail = { ...record };
  for (const key of [
    "agent_name",
    "model",
    "prompt_name",
    "estimated_input_tokens",
    "estimated_output_tokens",
    "estimated_total_tokens",
    "finish_reason",
    "input_chars",
    "output_chars",
  ]) {
    delete detail[key];
  }
  return detail;
}

function RecordDetails({ workId, record }: { workId: number; record: RecordItem }) {
  const kind = String(record.record_type || "agent");
  const id = String(record.id);
  const detail = useQuery({
    queryKey: ["record-detail", workId, kind, id],
    queryFn: () =>
      api<RecordItem>(`/api/works/${workId}/records/${encodeURIComponent(kind)}/${encodeURIComponent(id)}`),
  });
  return (
    <pre className="record-detail">
      {detail.isLoading
        ? "正在读取调用详情..."
        : detail.isError
          ? `读取失败：${(detail.error as Error).message}`
          : readable(recordDetail(detail.data || record))}
    </pre>
  );
}
