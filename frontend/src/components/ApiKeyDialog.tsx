import { useEffect, useState } from "react";
import { AnimatePresence, motion } from "motion/react";
import { KeyRound, X } from "lucide-react";

const STORAGE_KEY = "pumice.apiKey";

/**
 * API Key 设置。
 *
 * Key 存 localStorage，由前端自己带到每个请求的 X-Pumice-Api-Key 头里
 * （放 query 会进 access log，不做）。
 *
 * 为什么需要它：界面本身不鉴权（它只是个渲染壳），真正的数据走受保护
 * 的 API 端点。客户拿到界面后要能自己填 Key，否则没法用。
 */
export function ApiKeyDialog({
  open,
  onOpenChange,
  onSaved,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onSaved: () => void;
}) {
  const [value, setValue] = useState("");

  useEffect(() => {
    if (open) setValue(localStorage.getItem(STORAGE_KEY) || "");
  }, [open]);

  const save = () => {
    const trimmed = value.trim();
    if (trimmed) localStorage.setItem(STORAGE_KEY, trimmed);
    else localStorage.removeItem(STORAGE_KEY);
    onOpenChange(false);
    onSaved();
  };

  return (
    <AnimatePresence>
      {open && (
        <motion.div
          className="fixed inset-0 z-50 grid place-items-center bg-black/55 p-6 backdrop-blur-sm"
          initial={{ opacity: 0 }}
          animate={{ opacity: 1 }}
          exit={{ opacity: 0 }}
          transition={{ duration: 0.18, ease: [0.23, 1, 0.32, 1] }}
          onClick={() => onOpenChange(false)}
        >
          <motion.div
            className="glass-raised w-full max-w-sm rounded-xl p-4 shadow-2xl"
            initial={{ opacity: 0, y: 10, scale: 0.97 }}
            animate={{ opacity: 1, y: 0, scale: 1 }}
            exit={{ opacity: 0, y: 6, scale: 0.98 }}
            transition={{ duration: 0.2, ease: [0.23, 1, 0.32, 1] }}
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-center justify-between">
              <h2 className="flex items-center gap-2 text-[13px] font-medium">
                <KeyRound className="h-3.5 w-3.5 text-[var(--color-primary)]" />
                API Key
              </h2>
              <button
                onClick={() => onOpenChange(false)}
                aria-label="关闭"
                className="rounded p-1 text-[var(--color-fg-subtle)] transition-colors hover:text-[var(--color-fg)]"
              >
                <X className="h-3.5 w-3.5" />
              </button>
            </div>

            <p className="mt-2 text-[11px] leading-relaxed text-[var(--color-fg-muted)]">
              解析接口需要凭证。Key 存在本机浏览器里，由页面带到每个请求的头部。
            </p>

            <input
              value={value}
              onChange={(e) => setValue(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter") save();
              }}
              placeholder="X-Pumice-Api-Key"
              spellCheck={false}
              autoFocus
              className="mt-3 w-full rounded-lg border border-[var(--color-border)] bg-[var(--color-bg-deep)]/60 px-3 py-2 font-mono text-[12px] text-[var(--color-fg)] outline-none placeholder:text-[var(--color-fg-subtle)] focus:border-[var(--color-primary)]"
            />

            <div className="mt-3 flex justify-end gap-2">
              <button
                onClick={() => onOpenChange(false)}
                className="rounded-lg border border-[var(--color-border)] px-3 py-1.5 text-[12px] text-[var(--color-fg-muted)] transition-colors hover:text-[var(--color-fg)]"
              >
                取消
              </button>
              <button
                onClick={save}
                className="rounded-lg bg-[var(--color-primary)] px-3 py-1.5 text-[12px] font-medium text-white transition-opacity hover:opacity-90"
              >
                保存
              </button>
            </div>
          </motion.div>
        </motion.div>
      )}
    </AnimatePresence>
  );
}

export function hasApiKey(): boolean {
  return Boolean(localStorage.getItem(STORAGE_KEY));
}
