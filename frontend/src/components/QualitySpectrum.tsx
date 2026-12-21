import { useCallback, useMemo, useState } from "react";
import { motion } from "motion/react";
import { formatGrade, GRADE_COLORS } from "@/lib/utils";
import type { ParseResult } from "@/api";
import { Chart } from "./Chart";
import { Ticker } from "./Ticker";

/**
 * 质量光谱。
 *
 * 逐页健康度用一条连续色带呈现，不是一列色块徽章——颜色连续变化能让人
 * 一眼看出「哪几页连着差」，这比逐页读等级更快。
 *
 * 用词纪律：显示结构健康度（proxy），不显示解析准确率（需要人工标注的
 * gold，线上拿不到——报出来就是骗客户）。
 */
export function QualitySpectrum({
  result,
  stats,
  selectedIndex,
  hoveredIndex,
  onSelect,
  onHover,
}: {
  result: ParseResult | null;
  stats: {
    pageCount: number;
    worst: keyof typeof GRADE_COLORS;
    degraded: boolean;
    truncated: boolean;
    gradeCounts: Record<string, number>;
  } | null;
  selectedIndex: number | null;
  hoveredIndex: number | null;
  onSelect: (index: number | null) => void;
  onHover: (index: number | null) => void;
}) {
  const [hoverPage, setHoverPage] = useState<number | null>(null);
  const pages = result?.extra?.pumice__page_quality?.pages ?? [];

  const firstBlockByPage = useMemo(() => {
    const map = new Map<number, number>();
    result?.content.forEach((b, i) => {
      if (!map.has(b.page_number)) map.set(b.page_number, i);
    });
    return map;
  }, [result]);

  /** 每页乱码率折线——异常页会明显翘起来。 */
  const garbleOption = useCallback(
    (colors: {
      text: string;
      muted: string;
      grid: string;
      primary: string;
      accent: string;
      warm: string;
    }) => ({
      grid: { left: 34, right: 8, top: 12, bottom: 20 },
      tooltip: {
        trigger: "axis" as const,
        formatter: (params: unknown) => {
          const arr = params as { dataIndex: number; value: number }[];
          const p = arr[0];
          return `第 ${p.dataIndex + 1} 页 · 乱码率 ${(p.value * 100).toFixed(2)}%`;
        },
      },
      xAxis: {
        type: "category" as const,
        data: pages.map((p) => String(p.page + 1)),
        axisLine: { lineStyle: { color: colors.grid } },
        axisTick: { show: false },
        axisLabel: { color: colors.muted, fontSize: 10 },
      },
      yAxis: {
        type: "value" as const,
        axisLabel: {
          color: colors.muted,
          fontSize: 10,
          formatter: (v: number) => `${(v * 100).toFixed(0)}%`,
        },
        splitLine: { lineStyle: { color: colors.grid, type: "dashed" as const } },
      },
      series: [
        {
          type: "line" as const,
          data: pages.map((p) => p.garbleRatio),
          smooth: true,
          symbol: "circle" as const,
          symbolSize: 5,
          lineStyle: { width: 2, color: colors.primary },
          itemStyle: { color: colors.primary },
          areaStyle: {
            opacity: 0.28,
            color: colors.primary,
          },
        },
      ],
    }),
    [pages],
  );

  const active = hoverPage !== null ? pages[hoverPage] : null;

  /**
   * 跨面板共享元素高亮：光谱色带上的某页对应原文里的块。
   * 悬停光谱 → 原文对应块高亮；反之亦然。
   */
  const pageOfHovered = useMemo(() => {
    if (hoveredIndex == null || !result) return null;
    return result.content[hoveredIndex]?.page_number ?? null;
  }, [hoveredIndex, result]);

  /** 当前选中的块在哪一页——该页在色带上要标记出来。 */
  const pageOfSelected = useMemo(() => {
    if (selectedIndex == null || !result) return null;
    return result.content[selectedIndex]?.page_number ?? null;
  }, [selectedIndex, result]);

  // 提前 return 必须在所有 Hook 之后——否则 Hook 数量在渲染间变化，
  // React 会报「渲染了过多组件」（#310）。
  if (!result || !pages.length) {
    return (
      <p className="px-1 py-6 text-center text-[12px] text-[var(--color-fg-subtle)]">
        该任务没有逐页质量报告
      </p>
    );
  }

  return (
    <div className="space-y-3">
      <div className="flex items-baseline justify-between">
        <h3 className="text-[12px] font-medium text-[var(--color-fg)]">逐页结构健康度</h3>
        <span className="font-mono text-[11px] text-[var(--color-fg-subtle)]">
          <Ticker value={pages.length} /> 页
        </span>
      </div>

      {/* 光谱色带：每页一段，颜色按等级映射 */}
      <div
        className="flex h-9 w-full gap-px overflow-hidden rounded-lg"
        onMouseLeave={() => setHoverPage(null)}
      >
        {pages.map((p, i) => {
          const grade = formatGrade(p.grade);
          const hue = GRADE_COLORS[grade].hue;
          const isActive = hoverPage === i;
          const isLinked = pageOfHovered === p.page;
          const isSelectedPage = pageOfSelected === p.page;
          return (
            <motion.button
              key={p.page}
              className="relative min-w-0 flex-1 cursor-pointer transition-[filter] duration-150 hover:brightness-125"
              style={{
                background: `oklch(0.62 0.17 ${hue})`,
                filter: isActive
                  ? "brightness(1.25)"
                  : isLinked
                    ? "brightness(1.35)"
                    : undefined,
                outline:
                  isSelectedPage || isLinked ? "2px solid var(--color-fg)" : undefined,
                outlineOffset: "-2px",
              }}
              onMouseEnter={() => {
                setHoverPage(i);
                const idx = firstBlockByPage.get(p.page);
                if (idx !== undefined) onHover(idx);
              }}
              onMouseLeave={() => {
                setHoverPage(null);
                onHover(null);
              }}
              onClick={() => {
                const idx = firstBlockByPage.get(p.page);
                if (idx !== undefined) onSelect(idx);
              }}
              aria-label={`第 ${p.page + 1} 页，${GRADE_COLORS[grade].label}`}
            >
              {pages.length <= 40 && (
                <span className="absolute inset-0 grid place-items-center font-mono text-[9px] text-white/85 mix-blend-luminosity">
                  {p.page + 1}
                </span>
              )}
            </motion.button>
          );
        })}
      </div>

      {/* 悬停展开该页明细 */}
      <div className="min-h-[76px] rounded-xl border border-[var(--color-border)] bg-[var(--color-bg-deep)]/40 p-2.5">
        {active ? (
          <motion.div
            key={active.page}
            initial={{ opacity: 0, y: 6 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ duration: 0.18, ease: [0.23, 1, 0.32, 1] }}
          >
            <div className="flex items-center justify-between">
              <span className="text-[12px] font-medium">第 {active.page + 1} 页</span>
              <span
                className="rounded-full px-2 py-0.5 text-[11px] font-semibold text-white"
                style={{
                  background: `oklch(0.62 0.17 ${GRADE_COLORS[formatGrade(active.grade)].hue})`,
                }}
              >
                {GRADE_COLORS[formatGrade(active.grade)].label}
              </span>
            </div>
            <dl className="mt-1.5 grid grid-cols-2 gap-x-3 gap-y-1 text-[11px]">
              <div className="flex justify-between">
                <dt className="text-[var(--color-fg-subtle)]">乱码率</dt>
                <dd className="font-mono">{(active.garbleRatio * 100).toFixed(2)}%</dd>
              </div>
              <div className="flex justify-between">
                <dt className="text-[var(--color-fg-subtle)]">边界断裂</dt>
                <dd className="truncate font-mono">
                  {active.breaks?.length ? active.breaks.join(", ") : "—"}
                </dd>
              </div>
            </dl>
          </motion.div>
        ) : (
          <p className="text-[11px] leading-relaxed text-[var(--color-fg-subtle)]">
            悬停色带查看逐页明细。
            <br />
            这是结构健康度，不是解析准确率——准确率需要人工标注的基准答案，线上拿不到。
          </p>
        )}
      </div>

      {/* 乱码率趋势 */}
      <div>
        <h4 className="mb-1 text-[11px] font-medium text-[var(--color-fg-muted)]">
          逐页乱码率
        </h4>
        <Chart option={garbleOption} height={140} dataKey={pages.map((p) => p.garbleRatio).join(",")} />
      </div>

      {/* 图例 */}
      <div className="flex flex-wrap gap-x-3 gap-y-1">
        {(Object.keys(GRADE_COLORS) as (keyof typeof GRADE_COLORS)[])
          .filter((g) => g !== "unspecified")
          .map((g) => (
            <span
              key={g}
              className="flex items-center gap-1.5 text-[11px] text-[var(--color-fg-muted)]"
            >
              <i
                className="h-2 w-2 rounded-sm"
                style={{ background: `oklch(0.62 0.17 ${GRADE_COLORS[g].hue})` }}
              />
              {GRADE_COLORS[g].label}
              {stats?.gradeCounts[g] ? ` ${stats.gradeCounts[g]}` : ""}
            </span>
          ))}
      </div>

      {(stats?.degraded || stats?.truncated) && (
        <div className="rounded-lg border border-[var(--color-fair)]/40 bg-[var(--color-fair)]/10 p-2 text-[11px] text-[var(--color-fair)]">
          {stats.degraded && "本次解析发生降级"}
          {stats.degraded && stats.truncated && " · "}
          {stats.truncated && "内容被截断"}
        </div>
      )}
    </div>
  );
}
