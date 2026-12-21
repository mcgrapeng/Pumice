import { useCallback, useMemo } from "react";
import { motion } from "motion/react";
import type { ParseResult } from "@/api";
import { BLOCK_COLORS, cn, formatGrade, GRADE_COLORS } from "@/lib/utils";
import { Chart } from "./Chart";

/**
 * 结构总览：每行一页，条内分段是各内容块（宽度按内容量）。
 *
 * 一眼看完整个文档的解析质量：哪页是空的、哪页降级了、哪页内容特别多。
 */
export function StructureOverview({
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
  const rows = useMemo(() => {
    if (!result) return [];
    const quality = result.extra?.pumice__page_quality?.pages ?? [];
    const qByPage = new Map(quality.map((q) => [q.page, q]));
    const engines = result.extra?.engine__pages ?? {};

    const byPage = new Map<number, { size: number; type: string; index: number }[]>();
    result.content.forEach((block, index) => {
      if (!byPage.has(block.page_number)) byPage.set(block.page_number, []);
      const raw = block.type === "table" ? (block.html || "").length : (block.text || "").length;
      byPage.get(block.page_number)!.push({
        size: Math.max(1, raw),
        type: block.type,
        index,
      });
    });

    const pageNums = [...new Set([...byPage.keys(), ...qByPage.keys()])].sort((a, b) => a - b);
    return pageNums.map((pageNo) => {
      const blocks = byPage.get(pageNo) ?? [];
      const q = qByPage.get(pageNo);
      const total = blocks.reduce((a, b) => a + b.size, 0) || 1;
      return {
        pageNo,
        blocks: blocks.map((b) => ({ ...b, pct: (b.size / total) * 100 })),
        grade: formatGrade(q?.grade ?? "unspecified"),
        garble: q?.garbleRatio ?? 0,
        engine: engines[String(pageNo)],
        empty: blocks.length === 0,
      };
    });
  }, [result]);

  /** 每页块数——看哪几页内容特别多。 */
  const perPageOption = useCallback(
    (colors: {
      text: string;
      muted: string;
      grid: string;
      primary: string;
      accent: string;
      warm: string;
    }) => ({
      grid: { left: 26, right: 8, top: 10, bottom: 20 },
      tooltip: { trigger: "axis" as const },
      xAxis: {
        type: "category" as const,
        data: rows.map((r) => String(r.pageNo + 1)),
        axisLine: { lineStyle: { color: colors.grid } },
        axisTick: { show: false },
        axisLabel: { color: colors.muted, fontSize: 10 },
      },
      yAxis: {
        type: "value" as const,
        minInterval: 1,
        axisLabel: { color: colors.muted, fontSize: 10 },
        splitLine: { lineStyle: { color: colors.grid, type: "dashed" as const } },
      },
      series: [
        {
          type: "bar" as const,
          data: rows.map((r) => r.blocks.length),
          barMaxWidth: 18,
          itemStyle: {
            color: {
              type: "linear" as const,
              x: 0,
              y: 0,
              x2: 0,
              y2: 1,
              colorStops: [
                { offset: 0, color: colors.accent },
                { offset: 1, color: colors.primary },
              ],
            },
            borderRadius: [4, 4, 0, 0],
          },        },
      ],
    }),
    [rows],
  );

  if (!result || !rows.length) {
    return (
      <p className="px-1 py-6 text-center text-[12px] text-[var(--color-fg-subtle)]">
        该任务没有可展示的结构
      </p>
    );
  }

  return (
    <div className="space-y-2">
      <div className="flex items-baseline justify-between">
        <h3 className="text-[12px] font-medium">文档结构总览</h3>
        <span className="font-mono text-[11px] text-[var(--color-fg-subtle)]">
          {rows.length} 页
        </span>
      </div>

      <div className="space-y-1">
        {rows.map((row) => {
          const isSelected =
            selectedIndex != null &&
            result?.content[selectedIndex]?.page_number === row.pageNo;
          const isHovered =
            hoveredIndex != null &&
            result?.content[hoveredIndex]?.page_number === row.pageNo;
          return (
          <button
            key={row.pageNo}
            onClick={() => row.blocks[0] && onSelect(row.blocks[0].index)}
            onMouseEnter={() => row.blocks[0] && onHover(row.blocks[0].index)}
            onMouseLeave={() => onHover(null)}
            className={cn(
              "grid w-full grid-cols-[22px_1fr_auto] items-center gap-2 rounded-md px-1 py-0.5 text-left transition-colors hover:bg-[var(--color-surface-raised)]/60",
              (isSelected || isHovered) && "bg-[var(--color-surface-raised)]/80",
            )}
          >
            <span className="text-right font-mono text-[10px] text-[var(--color-fg-subtle)]">
              {row.pageNo + 1}
            </span>
            <span className="flex h-4 w-full overflow-hidden rounded border border-[var(--color-border)] bg-[var(--color-bg-deep)]/50">
              {row.blocks.length ? (
                row.blocks.map((b, i) => (
                  <motion.span
                    key={i}
                    className="h-full"
                    style={{
                      width: `${b.pct}%`,
                      background: BLOCK_COLORS[b.type as keyof typeof BLOCK_COLORS],
                    }}
                    initial={{ scaleX: 0, opacity: 0 }}
                    animate={{ scaleX: 1, opacity: 1 }}
                    transition={{ duration: 0.25, ease: [0.23, 1, 0.32, 1] }}
                  />
                ))
              ) : (
                <span
                  className="h-full w-full"
                  style={{
                    background:
                      "repeating-linear-gradient(45deg, transparent, transparent 4px, oklch(0.68 0.19 22) 4px, oklch(0.68 0.19 22) 6px)",
                    opacity: 0.45,
                  }}
                />
              )}
            </span>
            <span className="flex items-center justify-end gap-1 whitespace-nowrap">
              {row.engine && (
                <span
                  title={`本页引擎：${row.engine}`}
                  className="h-1.5 w-1.5 shrink-0 rounded-full bg-[var(--color-fair)]"
                />
              )}
              <span
                className="shrink-0 rounded px-1.5 text-[10px] font-semibold"
                style={{
                  color: `oklch(0.78 0.15 ${GRADE_COLORS[row.grade].hue})`,
                  background: `oklch(0.62 0.17 ${GRADE_COLORS[row.grade].hue} / 0.16)`,
                }}
              >
                {GRADE_COLORS[row.grade].label}
              </span>
            </span>
          </button>
          );
        })}
      </div>

      <div className="flex flex-wrap gap-x-3 gap-y-1 pt-1">
        <Legend color="var(--color-text-block)" label="文本" />
        <Legend color="var(--color-table-block)" label="表格" />
        <Legend color="var(--color-image-block)" label="图片" />
        <Legend color="var(--color-poor)" label="空页" striped />
      </div>

      <div className="pt-1">
        <h4 className="mb-1 text-[11px] font-medium text-[var(--color-fg-muted)]">
          每页块数
        </h4>
        <Chart
          option={perPageOption}
          height={130}
          dataKey={rows.map((r) => r.blocks.length).join(",")}
        />
      </div>
    </div>
  );
}

function Legend({ color, label, striped }: { color: string; label: string; striped?: boolean }) {
  return (
    <span className="flex items-center gap-1.5 text-[11px] text-[var(--color-fg-muted)]">
      <i
        className="h-2 w-2 rounded-sm"
        style={{
          background: striped
            ? `repeating-linear-gradient(45deg, transparent, transparent 2px, ${color} 2px, ${color} 3px)`
            : color,
        }}
      />
      {label}
    </span>
  );
}
