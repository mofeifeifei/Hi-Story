import { useEffect } from "react";
import { AlertTriangle, HelpCircle, X } from "lucide-react";
import { useAppStore } from "../stores/appStore";

export interface ConfirmOptions {
  title?: string;
  confirmLabel?: string;
  cancelLabel?: string;
  tone?: "default" | "danger";
}

export async function confirmAction(message: string, options: ConfirmOptions = {}): Promise<boolean> {
  return useAppStore.getState().openConfirm({
    message,
    title: options.title,
    confirmLabel: options.confirmLabel,
    cancelLabel: options.cancelLabel,
    tone: options.tone,
  });
}

export function ConfirmDialogHost() {
  const request = useAppStore((state) => state.confirmRequest);
  const resolveConfirm = useAppStore((state) => state.resolveConfirm);

  useEffect(() => {
    if (!request) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        resolveConfirm(false);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [request, resolveConfirm]);

  if (!request) return null;

  return (
    <div
      className="modal-backdrop"
      role="presentation"
      onMouseDown={() => resolveConfirm(false)}
    >
      <section
        className={`confirm-dialog ${request.tone}`}
        role="alertdialog"
        aria-modal="true"
        aria-labelledby="confirm-dialog-title"
        aria-describedby="confirm-dialog-desc"
        onMouseDown={(event) => event.stopPropagation()}
      >
        <header className="confirm-dialog-head">
          <div className="confirm-dialog-title">
            <span className={`confirm-icon ${request.tone}`}>
              {request.tone === "danger" ? <AlertTriangle size={18} /> : <HelpCircle size={18} />}
            </span>
            <h3 id="confirm-dialog-title">{request.title}</h3>
          </div>
          <button
            className="icon-button"
            type="button"
            aria-label="关闭确认窗口"
            onClick={() => resolveConfirm(false)}
          >
            <X size={16} />
          </button>
        </header>
        <p id="confirm-dialog-desc" className="confirm-dialog-body">
          {request.message}
        </p>
        <footer className="confirm-dialog-foot">
          <button className="btn" type="button" onClick={() => resolveConfirm(false)}>
            {request.cancelLabel}
          </button>
          <button
            className={`btn ${request.tone === "danger" ? "danger-solid" : "primary"}`}
            type="button"
            autoFocus
            onClick={() => resolveConfirm(true)}
          >
            {request.confirmLabel}
          </button>
        </footer>
      </section>
    </div>
  );
}
