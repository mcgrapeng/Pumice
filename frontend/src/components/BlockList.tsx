import { useEffect, useMemo, useRef, useState } from "react";
import { useVirtualizer } from "@tanstack/react-virtual";
import { motion } from "motion/react";
import type { ContentBlock, ParseResult } from "@/api";
import { BlockTable } from "./BlockTable";
import {
  BLOCK_COLORS,
  blockLabel,
  blockSummary,
  cn,
  headingLabel,
  looksLikeNoise,
  markRunningHeads,
  originLabel,
} from "@/lib/utils";
import { useMotionTier } from "@/motion";
import { useBlockEntrance } from "@/hooks/useBlockEntrance";

/**
 * 块列表 —— 解析结果的「第二道清样」。
 *
 * **排版纪律**：
 *
 * 1. **不显示 schema 枚举值**。`text`/`body` 是数据契约里的字段名，不是
 *    界面语言。显示「正文」「表格」「一级标题」。
 * 2. **正文是主角**。元数据压到一行小字，正文给足行高。
 * 3. **解析噪音不当正文卖**。`file:///Users/...` 是导出链路漏进来的，压灰。
 * 4. **缺失信息只在该块出现**。7 个无坐标的表格块各挂一个橙色标签会满屏
 *    都是噪音——只有真的缺坐标时才提一句。
 * 5. **不做逐项 stagger**：200 个块的文档逐个延迟要等十几秒。整组一次淡入。
 *
 * **虚拟化**：2000 页文档可能有上万块，全量挂 DOM 会卡死。行高不定（表格
 * 块选中时展开），所以用 `measureElement` 动态量。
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
  const scrollerRef = useRef<HTMLDivElement | null>(null);
  /** 页眉页脚默认折叠——24 块里 14 块是它们，真正的正文只有 10 块。 */
  const runningHeads = useMemo(() => markRunningHeads(blocks), [blocks]);
  const [showRunning, setShowRunning] = useState(false);
  const { tier } = useMotionTier();

  const visible = useMemo(() => {
    const all = blocks.map((block, index) => ({ block, index }));
    return showRunning ? all : all.filter(({ index }) => !runningHeads.has(index));
  }, [blocks, runningHeads, showRunning]);

  const virtualizer = useVirtualizer({
    count: visible.length,
    getScrollElement: () => scrollerRef.current,
    estimateSize: () => 76,
    overscan: 6,
  });

  // 结果首次到达时整批淡入一次；之后滚动带进来的行不播。
  const innerRef = useRef<HTMLDivElement | null>(null);
  useBlockEntrance(innerRef, result);

  // 选中项滚进视野——点原文高亮块时，列表要跟着走。
  useEffect(() => {
    if (selectedIndex == null) return;
    const pos = visible.findIndex((v) => v.index === selectedIndex);
    if (pos < 0) return;
    virtualizer.scrollToIndex(pos, { align: "center" });
  }, [selectedIndex, visible, virtualizer]);

  if (!blocks.length) {
    return (
      <p className="px-1 py-10 text-center text-[13px] text-[var(--color-ink-subtle)]">
        这份文档没有解析出内容块
      </p>
    );
  }

  return (
    <div className="flex h-full flex-col">
      {runningHeads.size > 0 && (
        <div className="mb-1.5 flex shrink-0 items-center justify-between px-3 py-1">
          <span className="text-[var(--text-meta)] text-[var(--color-ink-subtle)]">
            已隐藏 {runningHeads.size} 个页眉页脚
          </span>
          <button
            onClick={() => setShowRunning((v) => !v)}
            className="flex min-h-6 items-center rounded-[var(--radius-sm)] px-1.5 py-1 text-[var(--text-meta)] text-[var(--color-ink-muted)] transition-colors duration-[var(--dur-fast)] hover:bg-[var(--color-surface-hover)] hover:text-[var(--color-ink)]"
          >
            {showRunning ? "收起" : "显示"}
          </button>
        </div>
      )}

      <div ref={scrollerRef} className="min-h-0 flex-1 overflow-auto">
        <div
          ref={innerRef}
          style={{ height: virtualizer.getTotalSize(), position: "relative" }}
        >
          {virtualizer.getVirtualItems().map((item) => {
            const entry = visible[item.index];
            if (!entry) return null;
            return (
              <div
                key={entry.index}
                data-index={item.index}
                ref={virtualizer.measureElement}
                style={{ position: "absolute", top: 0, left: 0, width: "100%", transform: `translateY(${item.start}px)` }}
              >
                <BlockRow
                  block={entry.block}
                  index={entry.index}
                  selected={entry.index === selectedIndex}
                  hovered={entry.index === hoveredIndex}
                  onSelect={onSelect}
                  onHover={onHover}
                  reduceMotion={tier === "static"}
                />
              </div>
            );
          })}
        </div>
      </div>
    </div>
  );
}

function BlockRow({
  block,
  index,
  selected,
  hovered,
  onSelect,
  onHover,
  reduceMotion,
}: {
  block: ContentBlock;
  index: number;
  selected: boolean;
  hovered: boolean;
  onSelect: (index: number | null) => void;
  onHover: (index: number | null) => void;
  reduceMotion: boolean;
}) {
  const summary = blockSummary(block);
  const heading = headingLabel(block.heading_level);
  const origin = originLabel(block.content_origin);
  const color = BLOCK_COLORS[block.type] ?? "var(--color-block-other)";
  /*
   * 解析噪音（`file:///Users/...` 这类导出链路漏进来的绝对路径）不当正文卖。
   *
   * 实测这份文档里就有两条：一条占满整张卡片，操作员看到的是一串本地路径，
   * 既不知道它是什么也不知道该不该担心。压成灰色单行小字——信息还在（要查
   * 的人查得到），但不再抢正文的位置。
   */
  const noisy = looksLikeNoise(summary);

  return (
    <div
      data-block-row
      onPointerEnter={() => onHover(index)}
      onPointerLeave={() => onHover(null)}
      className={cn(
        "group relative rounded-[var(--radius-md)] transition-colors duration-[var(--dur-fast)]",
        selected
          ? "bg-[var(--color-surface-raised)]"
          : hovered
            ? "bg-[var(--color-surface-hover)]"
            : "hover:bg-[var(--color-surface-hover)]/60",
      )}
      style={{
        // 选中是实心左描边，悬停是同色浅描边——两者要能同时分辨。
        boxShadow: selected
          ? `inset 3px 0 0 ${color}`
          : hovered
            ? `inset 2px 0 0 color-mix(in oklch, ${color} 55%, transparent)`
            : undefined,
      }}
    >
      {/*
        可点区域只包元数据与摘要。

        表格块选中时要展开一张可横向滚动的真表格——把滚动容器放进 <button>
        里，滚动会被当成点击，表格也读不了。所以行的容器是 div，只有这一块
        是 button，表格是它的兄弟节点。
      */}
      <button
        onClick={() => onSelect(selected ? null : index)}
        aria-pressed={selected}
        className="block w-full px-3 py-2 text-left"
      >
        <span className="flex items-center gap-2 text-[var(--text-meta)] text-[var(--color-ink-subtle)]">
          <i className="h-2 w-2 shrink-0 rounded-[2px]" style={{ background: color }} />
          <span className="font-medium text-[var(--color-ink-muted)]">{blockLabel(block.type)}</span>
          {heading && <span>{heading}</span>}
          {origin && !heading && origin !== blockLabel(block.type) && <span>{origin}</span>}
          <span>第 {block.page_number + 1} 页</span>
          {!block.bbox && <span>· 未定位到原文</span>}
        </span>

        <span
          className={cn(
            "mt-1 block text-[14px] leading-[1.6]",
            noisy
              ? "line-clamp-1 font-mono text-[11.5px] text-[var(--color-ink-subtle)]"
              : heading
                ? "font-semibold text-[var(--color-ink)]"
                : selected && block.type === "table"
                  ? "line-clamp-1 text-[var(--color-ink-subtle)]"
                  : "line-clamp-3 text-[var(--color-ink-muted)]",
          )}
        >
          {summary || "（空）"}
        </span>
      </button>

      {/*
        表格块选中时**就地展开真表格**。

        表格要列形才读得出来，而侧栏只有 18–26% 宽——塞进去每个单元格被逐字
        换行，变成一列竖排。这里有横向空间，且对照的原文就在左边。
      */}
      {selected && block.type === "table" && block.html && (
        <motion.div
          initial={reduceMotion ? false : { opacity: 0 }}
          animate={{ opacity: 1 }}
          transition={{ duration: 0.15 }}
          className="px-3 pb-2.5"
        >
          <BlockTable html={block.html} className="text-[12.5px]" />
        </motion.div>
      )}
    </div>
  );
}
