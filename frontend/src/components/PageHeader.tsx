import { useEffect, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { useAppStore } from "../stores/appStore";

export function PageHeader({
  title,
  description,
  actions,
}: {
  title: string;
  description?: string;
  actions?: ReactNode;
}) {
  const setTopbarSubtitle = useAppStore((state) => state.setTopbarSubtitle);
  const [portalTarget, setPortalTarget] = useState<HTMLElement | null>(() =>
    typeof document !== "undefined" ? document.getElementById("topbar-page-actions") : null,
  );

  useEffect(() => {
    setPortalTarget(document.getElementById("topbar-page-actions"));
  }, []);

  useEffect(() => {
    setTopbarSubtitle(description || "");
    return () => setTopbarSubtitle("");
  }, [description, setTopbarSubtitle]);

  if (portalTarget) {
    return actions ? createPortal(<>{actions}</>, portalTarget) : null;
  }

  return (
    <header className="page-header-inline">
      <div>
        <h2>{title}</h2>
        {description && <p>{description}</p>}
      </div>
      {actions && <div className="toolbar">{actions}</div>}
    </header>
  );
}
