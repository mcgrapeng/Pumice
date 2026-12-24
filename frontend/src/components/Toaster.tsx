import { AnimatePresence, motion } from "motion/react";
import { AlertTriangle, CheckCircle2, X } from "lucide-react";
import { EASE_OUT } from "@/lib/utils";

export interface Toast {
  id: number;
  message: string;
  tone: "info" | "error";
}

/**
 * 全局提示条。
 *
 * **为什么需要它**：批量提交会带回一份逐文件的账（几个成功、几个被拒、
 * 被拒的是哪些）。这些信息没有别的地方能放——弹一个 alert 会阻塞后续
 * 操作，写进状态栏又会被下一次操作冲掉。右下角浮一条最合适。
 *
 * 自动消失（4 秒）：提示是给人看的，不是给人存档的。
 */
export function Toaster({
  toasts,
  onDismiss,
}: {
  toasts: Toast[];
  onDismiss: (id: number) => void;
}) {
  return (
    <div className="pointer-events-none fixed right-4 bottom-4 z-50 flex w-80 flex-col gap-2">
      <AnimatePresence initial={false}>
        {toasts.map((toast) => (
          <motion.div
            key={toast.id}
            layout
            initial={{ opacity: 0, y: 12 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0, y: 8 }}
            transition={{ duration: 0.2, ease: EASE_OUT }}
            className="glass-raised pointer-events-auto flex items-start gap-2 rounded-lg border px-3 py-2 text-[12px] shadow-lg"
            role="status"
          >
            {toast.tone === "error" ? (
              <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-[var(--color-poor)]" />
            ) : (
              <CheckCircle2 className="mt-0.5 h-3.5 w-3.5 shrink-0 text-[var(--color-accent)]" />
            )}
            <span className="min-w-0 flex-1 leading-relaxed">
              {toast.message}
            </span>
            <button
              onClick={() => onDismiss(toast.id)}
              aria-label="关闭提示"
              className="shrink-0 text-[var(--color-fg-subtle)] transition-colors hover:text-[var(--color-fg)]"
            >
              <X className="h-3 w-3" />
            </button>
          </motion.div>
        ))}
      </AnimatePresence>
    </div>
  );
}
