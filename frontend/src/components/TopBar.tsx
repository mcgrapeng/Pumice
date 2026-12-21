import { useState } from "react";
import { motion } from "motion/react";
import { Command, Eye, EyeOff, KeyRound, Loader2, Monitor, Moon, Search, Sun } from "lucide-react";
import { EASE_OUT } from "@/lib/utils";
import { useTheme, type Theme } from "@/theme";
import type { JobStatus } from "@/App";

const STATUS_TEXT: Record<JobStatus, string> = {
  idle: "输入任务 ID，或从 API 提交任务后载入",
  loading: "载入中",
  running: "解析中",
  succeeded: "已完成",
  failed: "失败",
  canceled: "已取消",
};

export function TopBar({
  jobId,
  status,
  error,
  sourceVisible,
  onLoad,
  onToggleSource,
  onOpenPalette,
  onOpenApiKey,
  hasKey,
}: {
  jobId: string;
  status: JobStatus;
  error: string | null;
  sourceVisible: boolean;
  onLoad: (jobId: string) => void;
  onToggleSource: () => void;
  onOpenPalette: () => void;
  onOpenApiKey: () => void;
  hasKey: boolean;
}) {
  const [input, setInput] = useState(jobId);
  const busy = status === "loading" || status === "running";
  const { theme, setTheme } = useTheme();

  const nextTheme: Record<Theme, Theme> = {
    system: "light",
    light: "dark",
    dark: "system",
  };
  const ThemeIcon = theme === "system" ? Monitor : theme === "light" ? Sun : Moon;
  const themeLabel = theme === "system" ? "跟随系统" : theme === "light" ? "浅色" : "深色";

  return (
    <header className="glass-raised z-20 flex shrink-0 items-center gap-3 border-b px-4 py-2.5">
      <h1 className="text-gradient shrink-0 text-[15px] font-semibold tracking-tight">
        Pumice 解析可视化
      </h1>

      <form
        className="flex items-center gap-2"
        onSubmit={(e) => {
          e.preventDefault();
          onLoad(input);
        }}
      >
        <div className="relative">
          <Search
            className="pointer-events-none absolute top-1/2 left-2.5 h-3.5 w-3.5 -translate-y-1/2 text-[var(--color-fg-subtle)]"
            aria-hidden
          />
          <input
            value={input}
            onChange={(e) => setInput(e.target.value)}
            placeholder="任务 ID"
            spellCheck={false}
            aria-label="任务 ID"
            className="w-64 rounded-lg border border-[var(--color-border)] bg-[var(--color-bg-deep)]/60 py-1.5 pr-3 pl-8 font-mono text-[13px] text-[var(--color-fg)] transition-colors outline-none placeholder:text-[var(--color-fg-subtle)] focus:border-[var(--color-primary)]"
          />
        </div>
        <button
          type="submit"
          disabled={busy || !input.trim()}
          className="rounded-lg bg-[var(--color-primary)] px-3 py-1.5 text-[13px] font-medium text-white transition-opacity disabled:opacity-40 hover:opacity-90"
        >
          载入
        </button>
      </form>

      <button
        onClick={onToggleSource}
        className="flex items-center gap-1.5 rounded-lg border border-[var(--color-border)] px-2.5 py-1.5 text-[13px] text-[var(--color-fg-muted)] transition-colors hover:border-[var(--color-primary)] hover:text-[var(--color-primary)]"
      >
        {sourceVisible ? <Eye className="h-3.5 w-3.5" /> : <EyeOff className="h-3.5 w-3.5" />}
        {sourceVisible ? "隐藏原文" : "显示原文"}
      </button>

      <button
        onClick={onOpenPalette}
        className="flex items-center gap-1.5 rounded-lg border border-[var(--color-border)] px-2.5 py-1.5 text-[13px] text-[var(--color-fg-muted)] transition-colors hover:border-[var(--color-primary)] hover:text-[var(--color-primary)]"
      >
        <Command className="h-3.5 w-3.5" />
        搜索
        <kbd className="ml-1 rounded border border-[var(--color-border)] px-1 font-mono text-[10px]">
          ⌘K
        </kbd>
      </button>

      {/* 主题：客户内网系统主题不可控，给显式切换。 */}
      <button
        onClick={() => setTheme(nextTheme[theme])}
        title={`主题：${themeLabel}（点击切换）`}
        aria-label={`主题：${themeLabel}`}
        className="flex items-center gap-1.5 rounded-lg border border-[var(--color-border)] px-2.5 py-1.5 text-[13px] text-[var(--color-fg-muted)] transition-colors hover:border-[var(--color-primary)] hover:text-[var(--color-primary)]"
      >
        <ThemeIcon className="h-3.5 w-3.5" />
        {themeLabel}
      </button>

      {/* API Key：界面本身不鉴权，数据走受保护端点，需要 Key 才能用。 */}
      <button
        onClick={onOpenApiKey}
        title="设置 API Key"
        aria-label="设置 API Key"
        className={
          hasKey
            ? "flex items-center gap-1.5 rounded-lg border border-[var(--color-border)] px-2.5 py-1.5 text-[13px] text-[var(--color-fg-muted)] transition-colors hover:border-[var(--color-primary)] hover:text-[var(--color-primary)]"
            : "flex items-center gap-1.5 rounded-lg border border-[var(--color-warm)]/50 bg-[var(--color-warm)]/10 px-2.5 py-1.5 text-[13px] text-[var(--color-warm)] transition-colors hover:bg-[var(--color-warm)]/20"
        }
      >
        <KeyRound className="h-3.5 w-3.5" />
        {hasKey ? "已设置 Key" : "设置 Key"}
      </button>

      <span className="flex-1" />

      {/* SSE 进度：流光条。解析中才有。 */}
      {status === "running" && (
        <motion.div
          className="relative h-1 w-40 overflow-hidden rounded-full bg-[var(--color-surface-raised)]"
          initial={{ opacity: 0, width: 0 }}
          animate={{ opacity: 1, width: 160 }}
          transition={{ duration: 0.3, ease: EASE_OUT }}
        >
          <div className="flow-light absolute inset-0" />
        </motion.div>
      )}

      <span
        className={
          error
            ? "text-[12px] text-[var(--color-poor)]"
            : "text-[12px] text-[var(--color-fg-muted)]"
        }
      >
        {error ?? STATUS_TEXT[status]}
      </span>

      {busy && <Loader2 className="h-3.5 w-3.5 animate-spin text-[var(--color-primary)]" />}
    </header>
  );
}
