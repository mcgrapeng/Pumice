import { useMemo, useState } from "react";
import type { ParseResult } from "@/api";
import { cn, formatGrade, GRADE_COLORS } from "@/lib/utils";

/**
 * 质量光谱。
 *
 * 逐页健康度用一条连续色带呈现，不是一列色块徽章——颜色连续变化能让人
 * 一眼看出「哪几页连着差」，这比逐页读等级更快。
 *
 * **用词纪律**：显示结构健康度（proxy），不显示解析准确率（需要人工标注的
 * gold，线上拿不到——报出来就是骗客户）。
 *
 * **性能**：上一版每页一个 `filter: brightness()` + `mix-blend-luminosity`，
 * 2000 页 = 2000 个离屏表面，无 GPU 机器上直接卡死。现在直接换 `background`，
 * 不开 filter 层。
 */
export function QualitySpectrum({
  result,
  selectedIndex,
  onSelect,
  onPageJump,
}: {
  result: ParseResult | null;
  selectedIndex: number | null;
  onSelect: (index: number | null) => void;
  /** 点色带跳到那一页。 */
  onPageJump?: (page: number) => void;
}) {
  const [hoverPage, setHoverPage] = useState<number | null>(null);
  const pages = result?.extra?.pumice__page_quality?.pages ?? [];

  /** 每页第一个块的全局索引——点色带要能选中那一页的块。 */
  const firstBlockByPage = useMemo(() => {
    const map = new Map<number, number>();
    result?.content.forEach((block, index) => {
      if (!map.has(block.page_number)) map.set(block.page_number, index);
    });
    return map;
  }, [result]);

  const pageOfSelected = useMemo(() => {
    if (selectedIndex == null) return null;
    return result?.content[selectedIndex]?.page_number ?? null;
  }, [selectedIndex, result]);

  if (!result || !pages.length) {
    return (
      <p className="px-1 py-6 text-center text-[12.5px] text-[var(--color-ink-subtle)]">
        这份文档没有逐页质量数据。
      </p>
    );
  }

  const worst = pages.reduce((acc, p) => {
    const order = ["excellent", "good", "fair", "poor"];
    return order.indexOf(p.grade) > order.indexOf(acc) ? p.grade : acc;
  }, pages[0].grade);

  return (
    <div className="space-y-3">
      <div className="flex items-baseline gap-3">
        <span className="text-[var(--text-meta)] text-[var(--color-ink-subtle)]">
          共 {pages.length} 页
        </span>
        <span
          className="text-[var(--text-meta)]"
          style={{ color: GRADE_COLORS[formatGrade(worst)].color }}
        >
          最差：{GRADE_COLORS[formatGrade(worst)].label}
        </span>
      </div>

      {/*
        连续色带：每页一格，宽度均分。

        不开 filter 层（软件合成下每帧重算），颜色直接写 background。
        页数超过 500 时格子宽度小于 1px，视觉上自然退化成一条渐变带——
        这时仍然能看出「哪一段差」，只是不能逐页点。
      */}
      <div
        className="flex h-7 gap-px overflow-hidden rounded-[var(--radius-sm)]"
        role="list"
        aria-label="逐页结构健康度"
      >
        {pages.map((p) => {
          const grade = formatGrade(p.grade);
          const active = pageOfSelected === p.page || hoverPage === p.page;
          return (
            <button
              key={p.page}
              role="listitem"
              onMouseEnter={() => setHoverPage(p.page)}
              onMouseLeave={() => setHoverPage(null)}
              onFocus={() => setHoverPage(p.page)}
              onBlur={() => setHoverPage(null)}
              onClick={() => {
                onPageJump?.(p.page);
                const first = firstBlockByPage.get(p.page);
                if (first !== undefined) onSelect(first);
              }}
              aria-label={`第 ${p.page + 1} 页：${GRADE_COLORS[grade].label}`}
              className={cn(
                "min-w-px flex-1 transition-opacity duration-[var(--dur-fast)]",
                hoverPage !== null && !active && "opacity-40",
              )}
              style={{ background: GRADE_COLORS[grade].color }}
            />
          );
        })}
      </div>

      {/* 图例：五档颜色 + 文案。 */}
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-[var(--text-meta)] text-[var(--color-ink-subtle)]">
        {(["excellent", "good", "fair", "poor", "unspecified"] as const).map((g) => (
          <span key={g} className="flex items-center gap-1.5">
            <span
              aria-hidden
              className="h-3 w-3 rounded-[2px]"
              style={{ background: GRADE_COLORS[g].color }}
            />
            {GRADE_COLORS[g].label}
          </span>
        ))}
      </div>

      {hoverPage !== null && pages[hoverPage] && (
        <p className="text-[var(--text-meta)] text-[var(--color-ink-muted)]">
          第 {hoverPage + 1} 页 · {GRADE_COLORS[formatGrade(pages[hoverPage].grade)].label}
          {pages[hoverPage].garbleRatio > 0 && (
            <> · 乱码率 {Math.round(pages[hoverPage].garbleRatio * 100)}%</>
          )}
          {pages[hoverPage].breaks?.length ? (
            <> · {pages[hoverPage].breaks!.length} 处页边界断裂</>
          ) : null}
        </p>
      )}

      <p className="text-[var(--text-meta)] text-[var(--color-ink-subtle)]">
        这是结构健康度（乱码率与页边界断裂），不是识别准确率——准确率需要人工标注的样本。
      </p>
    </div>
  );
}
