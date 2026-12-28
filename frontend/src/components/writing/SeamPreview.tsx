import { useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { ChevronDown, ChevronRight, Link2 } from "lucide-react";
import { api } from "../../services/api";
import type { Chapter } from "../../types";

interface PreviousChapterPayload {
  chapter?: Chapter;
}

export function SeamPreview({
  workId,
  chapterNumber,
}: {
  workId: number;
  chapterNumber: number;
}) {
  const [open, setOpen] = useState(false);
  const previousNumber = chapterNumber - 1;

  const prevQuery = useQuery({
    queryKey: ["chapter", workId, previousNumber],
    queryFn: ({ signal }) =>
      api<PreviousChapterPayload>(`/api/works/${workId}/chapters/${previousNumber}`, { signal }),
    enabled: Boolean(workId && previousNumber >= 1),
    staleTime: 60_000,
  });

  const tailParagraphs = useMemo(() => {
    const ch = prevQuery.data?.chapter;
    if (!ch) return [];
    const text = String(ch.final_text || ch.draft || "").trim();
    if (!text) return [];
    const paragraphs = text
      .split(/\r?\n+/)
      .map((line) => line.trim())
      .filter(Boolean);
    return paragraphs.slice(-3);
  }, [prevQuery.data?.chapter]);

  if (previousNumber < 1) return null;

  const prevTitle = prevQuery.data?.chapter?.title;
  const hasContent = tailParagraphs.length > 0;

  return (
    <section className="seam-preview" aria-label="上一章收尾衔接预览">
      <button
        type="button"
        className="seam-preview-toggle"
        aria-expanded={open}
        onClick={() => setOpen((value) => !value)}
      >
        <span className="seam-preview-toggle-left">
          <Link2 size={15} />
          <span>
            上一章收尾衔接 · 第 {previousNumber} 章{prevTitle ? `《${prevTitle}》` : ""}
          </span>
        </span>
        {open ? <ChevronDown size={15} /> : <ChevronRight size={15} />}
      </button>

      {open && (
        <div className="seam-preview-body">
          {prevQuery.isLoading ? (
            <p>正在读取上一章末尾段落...</p>
          ) : hasContent ? (
            tailParagraphs.map((paragraph, index) => <p key={index}>{paragraph}</p>)
          ) : (
            <p>第 {previousNumber} 章尚无正文内容。</p>
          )}
        </div>
      )}
    </section>
  );
}
