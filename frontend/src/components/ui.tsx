import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from "react";
import { AlertTriangle, Check, Copy, Loader2, X } from "lucide-react";
import { SEVERITY_COLOR, statusLabel } from "../lib/format";

export function Panel({
  children,
  className = "",
  flush = false,
}: {
  children: ReactNode;
  className?: string;
  flush?: boolean;
}) {
  return <section className={`panel ${flush ? "" : "p-5"} ${className}`}>{children}</section>;
}

export function PanelHeader({
  title,
  eyebrow,
  action,
  className = "",
}: {
  title: ReactNode;
  eyebrow?: string;
  action?: ReactNode;
  className?: string;
}) {
  return (
    <div className={`flex items-start justify-between gap-4 ${className}`}>
      <div className="min-w-0">
        {eyebrow && <div className="eyebrow mb-1.5">{eyebrow}</div>}
        <h2 className="text-[13.5px] font-semibold tracking-[-0.01em] text-mist-100">{title}</h2>
      </div>
      {action}
    </div>
  );
}

export function SeverityDot({ severity, size = 6 }: { severity: string; size?: number }) {
  return (
    <span
      className="inline-block shrink-0 rounded-full"
      style={{
        width: size,
        height: size,
        background: SEVERITY_COLOR[severity] ?? "#62757b",
        boxShadow: `0 0 8px ${SEVERITY_COLOR[severity] ?? "#62757b"}55`,
      }}
    />
  );
}

export function TypeChip({ type, name }: { type: string; name?: string }) {
  const tone = ["E5", "E8"].includes(type) ? "chip-crimson" : type === "E7" || type === "E1" ? "chip-amber" : "";
  return (
    <span className={`chip ${tone}`} title={name}>
      {type}
      {name ? <span className="font-sans text-[10.5px] text-mist-400">{name}</span> : null}
    </span>
  );
}

export function StatusPill({ status }: { status: string }) {
  const tone =
    status === "awaiting_approval"
      ? "chip-signal"
      : status === "needs_human"
        ? "chip-amber"
        : status === "resolved" || status === "approved"
          ? "chip-mint"
          : status === "rejected" || status === "closed"
            ? "chip"
            : status === "blocked"
              ? "chip-crimson"
              : "";
  return (
    <span className={`chip ${tone}`}>
      <span
        className="h-1 w-1 rounded-full"
        style={{
          background:
            status === "awaiting_approval"
              ? "#d7f26a"
              : status === "needs_human" || status === "blocked"
                ? "#ff6b6b"
                : status === "resolved" || status === "approved"
                  ? "#6fe3b4"
                  : "#62757b",
        }}
      />
      {statusLabel(status)}
    </span>
  );
}

export function Skeleton({ className = "" }: { className?: string }) {
  return <div className={`skeleton ${className}`} />;
}

export function EmptyState({
  title,
  body,
  icon,
  action,
}: {
  title: string;
  body?: string;
  icon?: ReactNode;
  action?: ReactNode;
}) {
  return (
    <div className="flex flex-col items-center justify-center gap-3 py-14 text-center">
      {icon ? <div className="text-mist-600">{icon}</div> : null}
      <div className="text-[13px] font-medium text-mist-200">{title}</div>
      {body ? <div className="max-w-sm text-[12px] leading-relaxed text-mist-500">{body}</div> : null}
      {action}
    </div>
  );
}

export function ErrorState({ message, onRetry }: { message: string; onRetry?: () => void }) {
  return (
    <div className="flex items-start gap-3 rounded-lg border border-crimson/25 bg-crimson/[0.05] p-4">
      <AlertTriangle size={15} className="mt-0.5 shrink-0 text-crimson" />
      <div className="min-w-0 flex-1">
        <div className="text-[12.5px] font-medium text-mist-100">Request failed</div>
        <div className="mt-0.5 break-words text-[11.5px] leading-relaxed text-mist-400">{message}</div>
      </div>
      {onRetry && (
        <button className="btn btn-secondary btn-sm" onClick={onRetry}>
          Retry
        </button>
      )}
    </div>
  );
}

export function Spinner({ size = 14 }: { size?: number }) {
  return <Loader2 size={size} className="animate-spin" />;
}

export function CopyButton({ value, label = "Copy" }: { value: string; label?: string }) {
  const [copied, setCopied] = useState(false);
  return (
    <button
      className="btn btn-ghost btn-sm"
      onClick={async () => {
        try {
          await navigator.clipboard.writeText(value);
          setCopied(true);
          setTimeout(() => setCopied(false), 1400);
        } catch {
          /* clipboard blocked */
        }
      }}
    >
      {copied ? <Check size={12} /> : <Copy size={12} />}
      {copied ? "Copied" : label}
    </button>
  );
}

/* ------------------------------------------------------------------ modal */

export function Modal({
  open,
  onClose,
  title,
  eyebrow,
  children,
  footer,
  width = 520,
}: {
  open: boolean;
  onClose: () => void;
  title: string;
  eyebrow?: string;
  children: ReactNode;
  footer?: ReactNode;
  width?: number;
}) {
  useEffect(() => {
    if (!open) return;
    const handler = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
    };
    document.addEventListener("keydown", handler);
    document.body.style.overflow = "hidden";
    return () => {
      document.removeEventListener("keydown", handler);
      document.body.style.overflow = "";
    };
  }, [open, onClose]);

  if (!open) return null;
  return (
    <div className="fixed inset-0 z-50 flex items-start justify-center overflow-y-auto px-4 py-[8vh]">
      <div className="fixed inset-0 bg-ink-1000/80 backdrop-blur-[2px]" onClick={onClose} />
      <div
        className="rise-in relative w-full rounded-xl border border-white/10 bg-[#0d1214] shadow-[0_40px_120px_-20px_rgba(0,0,0,0.9)]"
        style={{ maxWidth: width }}
      >
        <div className="flex items-start justify-between gap-4 border-b border-white/[0.07] px-5 py-4">
          <div>
            {eyebrow && <div className="eyebrow mb-1">{eyebrow}</div>}
            <h3 className="text-[14px] font-semibold tracking-[-0.01em] text-mist-50">{title}</h3>
          </div>
          <button className="btn btn-ghost btn-sm -mr-2" onClick={onClose} aria-label="Close">
            <X size={14} />
          </button>
        </div>
        <div className="px-5 py-4">{children}</div>
        {footer && <div className="flex items-center justify-end gap-2 border-t border-white/[0.07] px-5 py-3.5">{footer}</div>}
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------ toasts */

interface Toast {
  id: number;
  title: string;
  body?: string;
  tone: "default" | "success" | "error";
}

const ToastContext = createContext<{
  push: (toast: Omit<Toast, "id">) => void;
}>({ push: () => undefined });

export function ToastProvider({ children }: { children: ReactNode }) {
  const [toasts, setToasts] = useState<Toast[]>([]);
  const push = useCallback((toast: Omit<Toast, "id">) => {
    const id = Date.now() + Math.random();
    setToasts((current) => [...current, { ...toast, id }]);
    setTimeout(() => setToasts((current) => current.filter((item) => item.id !== id)), 4200);
  }, []);
  const value = useMemo(() => ({ push }), [push]);
  return (
    <ToastContext.Provider value={value}>
      {children}
      <div className="pointer-events-none fixed bottom-5 right-5 z-[60] flex w-[340px] flex-col gap-2">
        {toasts.map((toast) => (
          <div
            key={toast.id}
            className="rise-in pointer-events-auto rounded-lg border bg-[#101619] px-4 py-3 shadow-2xl"
            style={{
              borderColor:
                toast.tone === "error"
                  ? "rgba(255,107,107,0.35)"
                  : toast.tone === "success"
                    ? "rgba(111,227,180,0.3)"
                    : "rgba(255,255,255,0.1)",
            }}
          >
            <div className="flex items-start gap-2.5">
              <span
                className="mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full"
                style={{
                  background:
                    toast.tone === "error" ? "#ff6b6b" : toast.tone === "success" ? "#6fe3b4" : "#d7f26a",
                }}
              />
              <div className="min-w-0">
                <div className="text-[12.5px] font-medium text-mist-100">{toast.title}</div>
                {toast.body && <div className="mt-0.5 text-[11.5px] leading-relaxed text-mist-400">{toast.body}</div>}
              </div>
            </div>
          </div>
        ))}
      </div>
    </ToastContext.Provider>
  );
}

export function useToast() {
  return useContext(ToastContext);
}

export function Kbd({ children }: { children: ReactNode }) {
  return (
    <kbd className="inline-flex h-[18px] min-w-[18px] items-center justify-center rounded border border-white/10 bg-white/[0.04] px-1 font-mono text-[10px] text-mist-400">
      {children}
    </kbd>
  );
}
