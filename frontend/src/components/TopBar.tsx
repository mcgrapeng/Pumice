import { motion } from "motion/react";
import {
  Command,
  Eye,
  EyeOff,
  LayoutList,
  Loader2,
  Monitor,
  Moon,
  Plus,
  Sun,
} from "lucide-react";
import { EASE_OUT } from "@/lib/utils";
import { cn } from "@/lib/utils";
import { useTheme, type Theme } from "@/theme";
import type { JobStatus } from "@/App";

const STATUS_TEXT: Record<JobStatus, string> = {
  idle: "拖入文件开始解析",
  loading: "载入中",
  running: "解析中",
  succeeded: "已完成",
  failed: "失败",
  canceled: "已取消",
};

export function TopBar({
  status,
  error,
  sourceVisible,
  consoleOpen,
  onToggleSource,
  onToggleConsole,
  onOpenPalette,
  onNewUpload,
}: {
  status: JobStatus;
  error: string | null;
  sourceVisible: boolean;
  consoleOpen: boolean;
  onToggleSource: () => void;
  onToggleConsole: () => void;
  onOpenPalette: () => void;
  onNewUpload: () => void;
}) {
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

      {/* 新建：回到上传态。操作员解析完一个文件想换下一个，不用刷新页面。 */}
      <button
        onClick={onNewUpload}
        className="flex items-center gap-1.5 rounded-lg bg-[var(--color-primary)] px-2.5 py-1.5 text-[13px] font-medium text-white transition-opacity hover:opacity-90"
      >
        <Plus className="h-3.5 w-3.5" />
        新建
      </button>

      <button
        onClick={onToggleConsole}
        aria-pressed={consoleOpen}
        title={consoleOpen ? "收起任务台" : "展开任务台"}
        className={cn(
          "flex items-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-[13px] transition-colors",
          consoleOpen
            ? "border-[var(--color-primary)] text-[var(--color-primary)]"
            : "border-[var(--color-border)] text-[var(--color-fg-muted)] hover:border-[var(--color-primary)] hover:text-[var(--color-primary)]",
        )}
      >
        <LayoutList className="h-3.5 w-3.5" />
        任务台
      </button>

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
