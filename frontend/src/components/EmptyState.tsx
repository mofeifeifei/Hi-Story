import type { ReactNode } from "react";
import { BookOpen } from "lucide-react";

export function EmptyState({
  title = "尚未选择内容",
  description = "从左侧选择一项后，这里会显示详细内容。",
  action,
}: {
  title?: string;
  description?: string;
  action?: ReactNode;
}) {
  return (
    <div className="empty-state">
      <BookOpen size={30} />
      <h3>{title}</h3>
      {description && <p>{description}</p>}
      {action && <div style={{ marginTop: 6 }}>{action}</div>}
    </div>
  );
}
