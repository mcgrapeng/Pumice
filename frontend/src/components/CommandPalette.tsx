import { Command } from "cmdk";
import { useEffect, useMemo, useState } from "react";
import { useNavigate } from "react-router";
import { useQuery } from "@tanstack/react-query";
import { CornerDownLeft, FileText, Search } from "lucide-react";
import { fetchFiles } from "@/api";
import { useTheme } from "@/theme";

/**
 * 命令面板（⌘K）—— 全局搜索与跳转。
 *
 * 刻意不做开合动画：命令面板是 100+/天的键盘动作，带动画会让人觉得系统慢。
 *
 * 两组结果：
 *   - 跳转：文件库 / 任务台 / 设置 / 主题切换
 *   - 文件：按文件名搜（打后端 `/ui/api/files?q=`）
 */
export function CommandPalette({
  open,
  onOpenChange,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
}) {
  const [query, setQuery] = useState("");
  const navigate = useNavigate();
  const { theme, setTheme } = useTheme();

  useEffect(() => {
    if (!open) setQuery("");
  }, [open]);

  const filesQuery = useQuery({
    queryKey: ["palette-files", query],
    queryFn: () => fetchFiles({ q: query || undefined, limit: 12 }),
    enabled: open,
    staleTime: 10_000,
  });

  const actions = useMemo(
    () => [
      { label: "文件库", run: () => navigate("/files") },
      { label: "任务台", run: () => navigate("/tasks") },
      { label: "设置", run: () => navigate("/settings") },
      {
        label: theme === "dark" ? "切到浅色" : "切到深色",
        run: () => setTheme(theme === "dark" ? "light" : "dark"),
      },
    ],
    [navigate, setTheme, theme],
  );

  const filtered = actions.filter((a) => a.label.toLowerCase().includes(query.toLowerCase()));
  const files = filesQuery.data?.items ?? [];

  return (
    <Command.Dialog
      open={open}
      onOpenChange={onOpenChange}
      label="命令面板"
      className="fixed inset-0 z-50 flex items-start justify-center bg-[var(--color-canvas-sunk)]/70 pt-[12vh]"
    >
      <div className="w-full max-w-lg overflow-hidden rounded-[var(--radius-xl)] border border-[var(--color-line-strong)] bg-[var(--color-surface)] shadow-[var(--shadow-lg)]">
        <div className="flex items-center gap-2 border-b border-[var(--color-line)] px-3">
          <Search className="h-3.5 w-3.5 shrink-0 text-[var(--color-ink-subtle)]" aria-hidden />
          <Command.Input
            value={query}
            onValueChange={setQuery}
            placeholder="搜文件名或跳转…"
            className="w-full bg-transparent py-2.5 text-[13px] text-[var(--color-ink)] outline-none placeholder:text-[var(--color-ink-subtle)]"
          />
        </div>

        <Command.List className="max-h-80 overflow-auto p-1.5">
          <Command.Empty className="px-2 py-6 text-center text-[12.5px] text-[var(--color-ink-subtle)]">
            没有匹配项
          </Command.Empty>

          {filtered.length > 0 && (
            <Command.Group heading="跳转" className="[&_[cmdk-group-heading]]:th [&_[cmdk-group-heading]]:px-2 [&_[cmdk-group-heading]]:py-1">
              {filtered.map((action) => (
                <PaletteItem
                  key={action.label}
                  value={action.label}
                  label={action.label}
                  onSelect={() => {
                    action.run();
                    onOpenChange(false);
                  }}
                />
              ))}
            </Command.Group>
          )}

          {files.length > 0 && (
            <Command.Group heading="文件" className="[&_[cmdk-group-heading]]:th [&_[cmdk-group-heading]]:px-2 [&_[cmdk-group-heading]]:py-1">
              {files.map((file) => (
                <PaletteItem
                  key={file.jobId}
                  value={`${file.fileName} ${file.jobId}`}
                  label={file.fileName}
                  icon={<FileText className="h-3.5 w-3.5" aria-hidden />}
                  hint={file.format}
                  onSelect={() => {
                    navigate(`/jobs/${file.jobId}`);
                    onOpenChange(false);
                  }}
                />
              ))}
            </Command.Group>
          )}
        </Command.List>
      </div>
    </Command.Dialog>
  );
}

function PaletteItem({
  value,
  onSelect,
  icon,
  label,
  hint,
}: {
  value: string;
  onSelect: () => void;
  icon?: React.ReactNode;
  label: string;
  hint?: string;
}) {
  return (
    <Command.Item
      value={value}
      onSelect={onSelect}
      className="flex cursor-pointer items-center gap-2 rounded-[var(--radius-md)] px-2 py-1.5 text-[13px] text-[var(--color-ink-muted)] data-[selected=true]:bg-[var(--color-accent-wash)] data-[selected=true]:text-[var(--color-accent)]"
    >
      {/* 兜底图标不压 opacity：50% 下 ink-muted 压面板底只有 2.36、选中态压
          accent-wash 只有 2.06（14×14 需 3:1）。它 aria-hidden 且紧邻文字标签，按
          1.4.11 属装饰性图形可豁免，但「用 opacity 表达次要」这个写法会在下次重写
          时复发——次要靠字号与位置表达，不靠压透明度。 */}
      {icon ?? <CornerDownLeft className="h-3.5 w-3.5" aria-hidden />}
      <span className="min-w-0 flex-1 truncate">{label}</span>
      {hint && (
        <span className="shrink-0 font-mono text-[10.5px] uppercase text-[var(--color-ink-subtle)]">
          {hint}
        </span>
      )}
    </Command.Item>
  );
}
