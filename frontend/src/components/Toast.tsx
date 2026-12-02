import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { AnimatePresence, motion } from "motion/react";
import { AlertCircle, CheckCircle2, Info, X } from "lucide-react";
import { SPRING_DEFAULT } from "../lib/motion";

export type ToastTone = "info" | "success" | "error";

export interface ToastInput {
  title: string;
  detail?: string;
  tone?: ToastTone;
  durationMs?: number;
}

interface ToastItem extends Required<Pick<ToastInput, "title" | "tone">> {
  id: string;
  detail?: string;
}

interface ToastContextValue {
  showToast: (toast: ToastInput) => void;
  dismissToast: (id: string) => void;
}

const ToastContext = createContext<ToastContextValue | null>(null);

export function ToastProvider({ children }: { children: ReactNode }) {
  const [toasts, setToasts] = useState<ToastItem[]>([]);
  const timersRef = useRef<Map<string, number>>(new Map());
  const counterRef = useRef(0);

  const dismissToast = useCallback((id: string) => {
    const timer = timersRef.current.get(id);
    if (timer !== undefined) {
      window.clearTimeout(timer);
      timersRef.current.delete(id);
    }
    setToasts((prev) => prev.filter((item) => item.id !== id));
  }, []);

  const showToast = useCallback(
    ({ title, detail, tone = "info", durationMs = 4000 }: ToastInput) => {
      const id = `toast_${Date.now()}_${++counterRef.current}`;
      setToasts((prev) => {
        const next = [...prev, { id, title, detail, tone }];
        return next.slice(-3);
      });
      if (durationMs > 0) {
        const timer = window.setTimeout(() => {
          dismissToast(id);
        }, durationMs);
        timersRef.current.set(id, timer);
      }
    },
    [dismissToast],
  );

  useEffect(() => {
    const timers = timersRef.current;
    return () => {
      for (const timer of timers.values()) {
        window.clearTimeout(timer);
      }
      timers.clear();
    };
  }, []);

  const value = useMemo(
    () => ({ showToast, dismissToast }),
    [showToast, dismissToast],
  );

  return (
    <ToastContext.Provider value={value}>
      {children}
      <div
        aria-live="polite"
        aria-atomic="false"
        className="fixed inset-x-4 bottom-[calc(4.75rem+env(safe-area-inset-bottom,0px))] md:inset-x-auto md:bottom-6 md:right-6 z-[70] flex flex-col gap-2 md:w-[360px] pointer-events-none"
      >
        <AnimatePresence initial={false} mode="popLayout">
          {toasts.map((item) => {
            const Icon =
              item.tone === "success"
                ? CheckCircle2
                : item.tone === "error"
                  ? AlertCircle
                  : Info;
            const iconColor =
              item.tone === "success"
                ? "text-[var(--color-ready-dl)]"
                : item.tone === "error"
                  ? "text-[var(--color-danger)]"
                  : "text-[var(--color-accent)]";

            return (
              <motion.div
                key={item.id}
                layout
                role="status"
                initial={{ opacity: 0, y: 12, scale: 0.96 }}
                animate={{ opacity: 1, y: 0, scale: 1 }}
                exit={{ opacity: 0, y: 8, scale: 0.96 }}
                transition={SPRING_DEFAULT}
                className="pointer-events-auto glass-chrome-strong rounded-2xl border border-[var(--glass-highlight)] px-3.5 py-3 shadow-2xl flex items-start gap-2.5"
              >
                <Icon
                  aria-hidden="true"
                  className={`w-[18px] h-[18px] mt-0.5 shrink-0 ${iconColor}`}
                />
                <div className="min-w-0 flex-1">
                  <p className="text-[14px] font-medium text-[var(--color-ink)] leading-snug break-words">
                    {item.title}
                  </p>
                  {item.detail && (
                    <p className="mt-0.5 text-[12px] text-[var(--color-ink-secondary)] leading-snug break-words">
                      {item.detail}
                    </p>
                  )}
                </div>
                <button
                  type="button"
                  onClick={() => dismissToast(item.id)}
                  aria-label="Dismiss notification"
                  className="interactive-press shrink-0 w-7 h-7 rounded-lg flex items-center justify-center text-[var(--color-ink-secondary)] hover-surface hover-text"
                >
                  <X className="w-4 h-4" />
                </button>
              </motion.div>
            );
          })}
        </AnimatePresence>
      </div>
    </ToastContext.Provider>
  );
}

export function useToast(): ToastContextValue {
  const ctx = useContext(ToastContext);
  if (!ctx) {
    throw new Error("useToast must be used within ToastProvider");
  }
  return ctx;
}
