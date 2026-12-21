import { Command } from "cmdk";
import { useEffect, useState } from "react";
import type { ContentBlock } from "@/api";
import { BLOCK_COLORS, stripHtml } from "@/lib/utils";

/**
 * 命令面板（⌘K）。
 *
 * 刻意不做开合动画——命令面板是 100+/天的键盘动作，带动画会让人觉得系统慢。
 * 面板本身瞬时出现即可。
 */
export function CommandPalette({
  open,
  onOpenChange,
  blocks,
  onSelect,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  blocks: ContentBlock[];
  onSelect: (index: number) => void;
}) {
  const [query, setQuery] = useState("");

  useEffect(() => {
    if (!open) setQuery("");
  }, [open]);

  return (
    <Command.Dialog
      open={open}
      onOpenChange={onOpenChange}
      label="搜索块"
      overlayClassName="fixed inset-0 z-50 bg-black/55 backdrop-blur-sm"
      contentClassName="glass-raised fixed top-[18%] left-1/2 z-50 w-full max-w-lg -translate-x-1/2 overflow-hidden rounded-xl border border-[var(--color-border-strong)] shadow-2xl"
    >
      <div className="flex items-center border-b border-[var(--color-border)] px-3">
        <Command.Input
          value={query}
          onValueChange={setQuery}
          placeholder="搜索块内容、页码…"
          className="h-11 flex-1 bg-transparent text-[13px] text-[var(--color-fg)] outline-none placeholder:text-[var(--color-fg-subtle)]"
        />
      </div>

      <Command.List className="max-h-80 overflow-auto p-1.5">
        <Command.Empty className="px-3 py-6 text-center text-[12px] text-[var(--color-fg-subtle)]">
          没有匹配的块
        </Command.Empty>
        {blocks.map((block, index) => {
          const text = block.type === "table" ? stripHtml(block.html || "") : (block.text || "");
          return (
            <Command.Item
              key={index}
              value={`${index} ${text}`}
              onSelect={() => onSelect(index)}
              className="flex cursor-pointer items-start gap-2 rounded-lg px-2.5 py-2 text-[12px] data-[selected=true]:bg-[var(--color-primary)]/18 data-[selected=true]:text-[var(--color-fg)]"
            >
              <i
                className="mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full"
                style={{ background: BLOCK_COLORS[block.type] ?? BLOCK_COLORS.text }}
              />
              <span className="min-w-0 flex-1">
                <span className="block font-mono text-[10px] text-[var(--color-fg-subtle)]">
                  #{index + 1} · 第 {block.page_number + 1} 页 · {block.type}
                </span>
                <span className="line-clamp-2 text-[var(--color-fg-muted)]">{text}</span>
              </span>
            </Command.Item>
          );
        })}
      </Command.List>
    </Command.Dialog>
  );
}
