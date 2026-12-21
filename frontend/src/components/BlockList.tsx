import { useEffect, useMemo, useRef } from "react";
import { motion } from "motion/react";
import type { ParseResult } from "@/api";
import { BLOCK_COLORS, cn, stripHtml } from "@/lib/utils";

/**
 * 块列表。
 *
 * 入场刻意不做逐项 stagger —— 200 个块的文档逐个延迟要等十几秒。
 * 整组一次淡入；有层次感靠 hover 的 spotlight 与选中态的共享元素高亮。
 */
export function BlockList({
  result,
  selectedIndex,
  hoveredIndex,
  onSelect,
  onHover,
}: {
  result: ParseResult | null;
  selectedIndex: number | null;
  hoveredIndex: number | null;
  onSelect: (index: number | null) => void;
  onHover: (index: number | null) => void;
}) {
  const blocks = useMemo(() => result?.content ?? [], [result]);
  const listRef = useRef<HTMLDivElement>(null);
  /** spotlight 的 span 索引 → 元素。事件挂在 button 上，坐标写进这里。 */
  const spotlightRefs = useRef<Map<number, HTMLSpanElement>>(new Map());

  // 选中项滚进视野——点原文高亮块时，列表要跟着走。
  useEffect(() => {
    if (selectedIndex == null) return;
    const el = listRef.current?.querySelector(`[data-block-index="${selectedIndex}"]`);
    el?.scrollIntoView({ behavior: "smooth", block: "nearest" });
  }, [selectedIndex]);

  if (!blocks.length) {
    return (
      <p className="px-1 py-6 text-center text-[12px] text-[var(--color-fg-subtle)]">
        该任务没有解析出内容块
      </p>
    );
  }

  return (
    <div className="space-y-1.5">
      <div className="flex items-baseline justify-between">
        <h3 className="text-[12px] font-medium">解析结果</h3>
        <span className="font-mono text-[11px] text-[var(--color-fg-subtle)]">
          {blocks.length} 块
        </span>
      </div>

      <div ref={listRef} className="space-y-1">
        {blocks.map((block, index) => {
          const selected = index === selectedIndex;
          const hovered = index === hoveredIndex;
          const text = block.type === "table" ? stripHtml(block.html || "") : (block.text || "");
          const color = BLOCK_COLORS[block.type] ?? BLOCK_COLORS.text;
          return (
            <motion.button
              key={index}
              data-block-index={index}
              layoutId={selected ? `block-${index}` : undefined}
              onClick={() => onSelect(selected ? null : index)}
              onMouseEnter={() => onHover(index)}
              onMouseLeave={() => onHover(null)}
              onMouseMove={(e) => {
                // spotlight 的 span 是 pointer-events-none，收不到事件——
                // 事件必须挂在 button 上，再把坐标写进 span。
                const el = spotlightRefs.current.get(index);
                if (!el) return;
                const r = e.currentTarget.getBoundingClientRect();
                const x = e.clientX - r.left;
                const y = e.clientY - r.top;
                el.style.backgroundImage = `radial-gradient(180px circle at ${x}px ${y}px, color-mix(in oklch, var(--color-primary) 18%, transparent), transparent 70%)`;
              }}
              className={cn(
                "group relative w-full overflow-hidden rounded-lg border px-2 py-1.5 text-left transition-colors",
                selected && "glow-border",
              )}
              style={{
                borderColor: selected
                  ? "var(--color-primary)"
                  : hovered
                    ? "var(--color-border-strong)"
                    : "var(--color-border)",
                background: selected
                  ? "color-mix(in oklch, var(--color-primary) 14%, transparent)"
                  : "transparent",
              }}
            >
              {/* hover spotlight：跟随鼠标的径向高光。
                  事件挂在 button 上而不是这个 span——span 是 pointer-events-none，
                  永远收不到 mouse 事件。写 span 自身的 backgroundImage，
                  不靠 CSS 变量传给子元素（那会触发整棵子树的样式重算）。 */}
              <span
                ref={(el) => {
                  if (el) spotlightRefs.current.set(index, el);
                  else spotlightRefs.current.delete(index);
                }}
                className="pointer-events-none absolute inset-0 opacity-0 transition-opacity duration-200 group-hover:opacity-100"
              />

              <span className="relative flex items-center gap-1.5 text-[10px] text-[var(--color-fg-subtle)]">
                <i className="h-1.5 w-1.5 rounded-full" style={{ background: color }} />
                <span className="font-mono">#{index + 1}</span>
                <span>{block.type}</span>
                <span>第 {block.page_number + 1} 页</span>
                {block.content_origin && <span>· {block.content_origin}</span>}
                {block.heading_level != null && <span>· H{block.heading_level}</span>}
                {!block.bbox && <span className="text-[var(--color-warm)]">· 无坐标</span>}
              </span>
              <span className="relative mt-0.5 block line-clamp-2 text-[12px] leading-relaxed text-[var(--color-fg-muted)]">
                {text.slice(0, 220)}
              </span>
            </motion.button>
          );
        })}
      </div>
    </div>
  );
}
