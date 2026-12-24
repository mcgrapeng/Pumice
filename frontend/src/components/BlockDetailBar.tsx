import { motion } from "motion/react";
import type { ContentBlock } from "@/api";
import { BLOCK_COLORS, stripHtml } from "@/lib/utils";
import { BlockTable } from "./BlockTable";

/**
 * 底栏：选中块的详情。
 *
 * 悬停展开。用 height:auto 的方式靠 clip-path 裁切，不动 height（触发重排）。
 *
 * 表格块直接渲染真表格（而不是 stripHtml 成一行字）：行列合并丢了就没有
 * 「表」了，客户没法判断解析出来的结构对不对。
 */
export function BlockDetailBar({
  block,
  index,
}: {
  block: ContentBlock | undefined;
  index: number | null;
}) {
  const open = block !== undefined && index !== null;
  const isTable = block?.type === "table" && !!block.html;
  const text = block
    ? block.type === "table"
      ? stripHtml(block.html || "")
      : (block.text || "")
    : "";

  return (
    <motion.footer
      className="glass-raised z-10 shrink-0 overflow-hidden border-t"
      initial={false}
      animate={{ height: open ? (isTable ? 200 : 108) : 0, opacity: open ? 1 : 0 }}
      transition={{ duration: 0.22, ease: [0.23, 1, 0.32, 1] }}
    >
      {block && (
        <div className="flex h-full items-start gap-3 px-4 py-2.5">
          <span
            className="mt-1 h-2 w-2 shrink-0 rounded-full"
            style={{ background: BLOCK_COLORS[block.type] ?? BLOCK_COLORS.text }}
          />
          <div className="min-w-0 flex-1">
            <div className="flex items-center gap-2 text-[11px] text-[var(--color-fg-subtle)]">
              <span className="font-mono">#{index! + 1}</span>
              <span>{block.type}</span>
              <span>第 {block.page_number + 1} 页</span>
              {block.content_origin && <span>· {block.content_origin}</span>}
              {block.heading_level != null && <span>· H{block.heading_level}</span>}
              {block.bbox && (
                <span className="font-mono">
                  · x {block.bbox.x0.toFixed(3)}–{block.bbox.x1.toFixed(3)} · y{" "}
                  {block.bbox.y0.toFixed(3)}–{block.bbox.y1.toFixed(3)}
                </span>
              )}
            </div>
            {isTable ? (
              <BlockTable
                html={block.html || ""}
                className="mt-1 max-h-[130px] text-[12px]"
              />
            ) : (
              <p className="mt-1 line-clamp-3 text-[12px] leading-relaxed text-[var(--color-fg-muted)]">
                {text}
              </p>
            )}
          </div>
          <span className="shrink-0 rounded border border-[var(--color-border)] px-1.5 py-0.5 font-mono text-[10px] text-[var(--color-fg-subtle)]">
            j / k 切换 · Esc 取消
          </span>
        </div>
      )}
    </motion.footer>
  );
}
