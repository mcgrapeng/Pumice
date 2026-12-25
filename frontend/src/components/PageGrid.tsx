import { useMemo, useState } from "react";
import type { JobPage, JobProgress } from "@/api";
import { cn, formatMs, tierColor } from "@/lib/utils";

/**
 * 逐页进度网格 —— 流水线台的主视觉。
 *
 * 一片按页号排的格子，每格两件正交的事：
 *
 *   **档位**（颜色）：这一页是第几档引擎算的。
 *   **结果**（形状）：已填 / 已升档 / 兜底 / 未填 / 失败。
 *
 * 状态与形态解耦（Trigger.dev 的 RunTimeline 是同一套）：把两者挤进一个
 * 色块，就只能表达 4 种组合，而实际有 档位 × 结果 = 至少 12 种。
 *
 * 三个设计决定：
 *
 * 1. **连续同状态合并成批**（Dagster `batchRunsForTimeline`）：2000 页里
 *    连着 300 页同档同结果，画 300 个格子不如画一段。只在批边界留标记。
 * 2. **页数未知时先铺骨架**（Langfuse 的树形骨架）：加载态就有网格的形状，
 *    不是一根进度条。
 * 3. **批合并后仍可点**：一段代表 N 页，点它跳到该段第一页。
 */

type Outcome = "filled" | "escalated" | "fallback" | "unfilled" | "unknown";

const OUTCOME_LABEL: Record<Outcome, string> = {
  filled: "已解析",
  escalated: "已升档",
  fallback: "兜底",
  unfilled: "未产出",
  unknown: "未知",
};

/** 归一化服务端 outcome 字符串。`router.py` 产出 filled/escalated/unfilled/fallback。 */
function outcomeOf(page: JobPage): Outcome {
  const raw = page.outcome ?? "";
  if (raw === "filled" || raw === "ok") return "filled";
  if (raw === "escalated") return "escalated";
  if (raw === "fallback") return "fallback";
  if (raw === "unfilled") return "unfilled";
  return "unknown";
}

/** 一段连续同状态页。 */
interface Batch {
  from: number;
  to: number;
  tier: number | undefined;
  outcome: Outcome;
  engine: string | undefined;
}

function batchesOf(pages: JobPage[]): Batch[] {
  const out: Batch[] = [];
  for (const page of pages) {
    const n = page.page ?? 0;
    const tier = page.tier;
    const outcome = outcomeOf(page);
    const last = out[out.length - 1];
    if (last && last.tier === tier && last.outcome === outcome && last.to === n - 1) {
      last.to = n;
      continue;
    }
    out.push({ from: n, to: n, tier, outcome, engine: page.engine });
  }
  return out;
}

export function PageGrid({
  progress,
  pageCount,
  activePage,
  onJump,
}: {
  progress: JobProgress | null;
  /** 文档总页数。未知时传 null，网格铺骨架占位。 */
  pageCount: number | null;
  /** 当前高亮的页（0 基）。 */
  activePage?: number | null;
  /** 点格子跳到那一页。 */
  onJump?: (page: number) => void;
}) {
  const pages = progress?.pages ?? [];
  const [hover, setHover] = useState<Batch | null>(null);

  const batches = useMemo(() => batchesOf(pages), [pages]);
  const filled = useMemo(
    () => pages.filter((p) => outcomeOf(p) === "filled" || outcomeOf(p) === "fallback").length,
    [pages],
  );

  // 页数未知且还没有遥测：铺骨架。
  if (!pages.length) {
    const slots = Math.min(pageCount ?? 24, 96);
    return (
      <div className="space-y-2">
        <div
          className="grid gap-[var(--density-grid-gap)]"
          style={{ gridTemplateColumns: `repeat(auto-fill, minmax(var(--density-grid-cell), 1fr))` }}
          aria-label="逐页进度（加载中）"
        >
          {Array.from({ length: slots }, (_, i) => (
            <span key={i} className="shimmer aspect-square rounded-[2px]" />
          ))}
        </div>
        <p className="text-[var(--text-meta)] text-[var(--color-ink-subtle)]">
          逐页遥测要等解析完成才有；解析中这里只显示已完成的页。
        </p>
      </div>
    );
  }

  const total = pageCount ?? pages.length;

  return (
    <div className="space-y-2">
      <div className="flex items-baseline gap-3">
        <span className="tnum text-[var(--text-lead)] font-medium">
          {filled}
          <span className="text-[var(--color-ink-subtle)]"> / {total}</span>
        </span>
        <span className="text-[var(--text-meta)] text-[var(--color-ink-subtle)]">
          页已产出内容
        </span>
        {progress?.fallback && (
          <span className="text-[var(--text-meta)] text-[var(--color-warn)]">
            含近似值
          </span>
        )}
      </div>

      {/*
        批合并后的色带：每段宽度按页数占比。

        `flex-grow` 按页数分配，段与段之间留 1px 缝——比每页一个格子省
        90% 的 DOM（2000 页 → 约 20 段），同时「哪几页连着差」一眼可见。
      */}
      <div
        className="flex h-6 gap-px overflow-hidden rounded-[var(--radius-sm)]"
        role="list"
        aria-label="逐页解析结果"
      >
        {batches.map((batch) => {
          const span = batch.to - batch.from + 1;
          const active = activePage != null && activePage >= batch.from && activePage <= batch.to;
          return (
            <button
              key={`${batch.from}-${batch.to}`}
              role="listitem"
              style={{ flexGrow: span, background: tierColor(batch.tier) }}
              onMouseEnter={() => setHover(batch)}
              onMouseLeave={() => setHover(null)}
              onFocus={() => setHover(batch)}
              onBlur={() => setHover(null)}
              onClick={() => onJump?.(batch.from)}
              aria-label={`第 ${batch.from + 1}${span > 1 ? `–${batch.to + 1}` : ""} 页：${OUTCOME_LABEL[batch.outcome]}，第 ${batch.tier ?? "?"} 档`}
              className={cn(
                "relative min-w-[2px] transition-opacity duration-[var(--dur-fast)]",
                batch.outcome === "unfilled" && "opacity-30",
                hover && hover.from !== batch.from && "opacity-45",
                active && "ring-1 ring-[var(--color-ink)]",
              )}
            >
              {/* 未产出：整段斜纹，与实心段靠形状区分（色觉障碍可读）。 */}
              {batch.outcome === "unfilled" && (
                <span
                  aria-hidden
                  className="absolute inset-0"
                  style={{
                    backgroundImage:
                      "repeating-linear-gradient(45deg, transparent 0 2px, oklch(1 0 0 / 55%) 2px 4px)",
                  }}
                />
              )}
              {/* 兜底：顶边一条亮线。 */}
              {batch.outcome === "fallback" && (
                <span
                  aria-hidden
                  className="absolute inset-x-0 top-0 h-[3px] bg-[var(--color-surface)]"
                />
              )}
            </button>
          );
        })}
      </div>

      {/* 图例：形状与颜色的对照。只在有多种状态时出现。 */}
      <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-[var(--text-meta)] text-[var(--color-ink-subtle)]">
        <LegendSwatch tone="var(--color-tier-0)" label="第 1 档" />
        <LegendSwatch tone="var(--color-tier-1)" label="第 2 档" />
        <LegendSwatch tone="var(--color-tier-2)" label="第 3 档" />
        <LegendSwatch tone="var(--color-tier-3)" label="第 4 档" />
        <span className="flex items-center gap-1.5">
          <span
            aria-hidden
            className="h-3 w-4 rounded-[2px]"
            style={{
              backgroundImage:
                "repeating-linear-gradient(45deg, var(--color-idle) 0 2px, transparent 2px 4px)",
            }}
          />
          未产出
        </span>
        <span className="flex items-center gap-1.5">
          <span
            aria-hidden
            className="h-3 w-4 rounded-[2px] border-t-[3px] border-[var(--color-surface)] bg-[var(--color-tier-0)]"
          />
          兜底
        </span>
      </div>

      {/* 悬停明细：批的两端页号 + 档位 + 引擎 + 结果。 */}
      {hover && (
        <p className="text-[var(--text-meta)] text-[var(--color-ink-muted)]">
          第 {hover.from + 1}
          {hover.to > hover.from ? `–${hover.to + 1}` : ""} 页 ·{" "}
          {OUTCOME_LABEL[hover.outcome]} · 第 {hover.tier ?? "?"} 档
          {hover.engine ? ` · ${hover.engine}` : ""}
        </p>
      )}
    </div>
  );
}

function LegendSwatch({ tone, label }: { tone: string; label: string }) {
  return (
    <span className="flex items-center gap-1.5">
      <span aria-hidden className="h-3 w-3 rounded-[2px]" style={{ background: tone }} />
      {label}
    </span>
  );
}

/**
 * 降级链时间线 —— 每档一节，状态×形态正交。
 *
 * `tiers[].engine` 是真实字段名（上一版前端读 `plugin`，结果每档都显示
 * 「档 N」，引擎名永不出现）。
 */
export function TierTimeline({ progress }: { progress: JobProgress | null }) {
  const tiers = progress?.tiers ?? [];
  if (!tiers.length) {
    return (
      <p className="text-[var(--text-meta)] text-[var(--color-ink-subtle)]">
        该任务没有降级链遥测（老任务或尚未落盘）。
      </p>
    );
  }

  const stages = progress?.stages ?? [];
  const stageTotal = stages.reduce((sum, s) => sum + (s.durationMs ?? 0), 0);

  return (
    <div className="space-y-4">
      {stages.length > 0 && (
        <section className="space-y-1.5">
          <h4 className="th">分阶段耗时</h4>
          {stages.map((stage) => {
            const ms = stage.durationMs ?? 0;
            const pct = stageTotal > 0 ? Math.round((ms / stageTotal) * 100) : 0;
            return (
              <div key={stage.name} className="flex items-center gap-2">
                <span className="w-10 shrink-0 text-[var(--text-meta)] text-[var(--color-ink-muted)]">
                  {STAGE_LABEL[stage.name] ?? stage.name}
                </span>
                <div className="h-2 min-w-0 flex-1 overflow-hidden rounded-full bg-[var(--color-surface-raised)]">
                  <div
                    className="h-full rounded-full bg-[var(--color-accent)] transition-[width] duration-[var(--dur-slow)]"
                    style={{ width: `${pct}%` }}
                  />
                </div>
                <span className="tnum w-16 shrink-0 text-right font-mono text-[var(--text-meta)] text-[var(--color-ink-muted)]">
                  {formatMs(stage.durationMs)}
                </span>
              </div>
            );
          })}
        </section>
      )}

      <section className="space-y-1.5">
        <h4 className="th">降级链</h4>
        <ol className="space-y-1">
          {tiers.map((tier, i) => {
            const ok = tier.outcome === "ok";
            return (
              <li
                key={`${tier.tier}-${tier.engine}-${i}`}
                className="flex items-center gap-2 rounded-[var(--radius-md)] border border-[var(--color-line)] px-2.5 py-1.5"
              >
                <span
                  aria-hidden
                  className="h-2 w-2 shrink-0 rounded-full"
                  style={{ background: ok ? "var(--color-ok)" : "var(--color-warn)" }}
                />
                <span className="text-[var(--text-meta)] text-[var(--color-ink-subtle)]">
                  档 {tier.tier ?? i}
                </span>
                <span className="min-w-0 flex-1 truncate font-mono text-[11.5px] text-[var(--color-ink)]">
                  {tier.engine ?? "（引擎名缺失）"}
                </span>
                <span className="text-[var(--text-meta)] text-[var(--color-ink-muted)]">
                  {tier.outcome ?? "—"}
                </span>
                {typeof tier.pagesFilled === "number" && (
                  <span className="tnum text-[var(--text-meta)] text-[var(--color-ink-subtle)]">
                    {tier.pagesFilled}/{tier.pagesRequested ?? "?"} 页
                  </span>
                )}
                <span className="tnum w-16 shrink-0 text-right font-mono text-[var(--text-meta)] text-[var(--color-ink-subtle)]">
                  {formatMs(tier.durationMs)}
                </span>
              </li>
            );
          })}
        </ol>
      </section>

      {progress?.fallback && (
        <p className="rounded-[var(--radius-md)] border border-[var(--color-warn)]/40 px-2.5 py-1.5 text-[var(--text-meta)] text-[var(--color-warn)]">
          该快照含近似值（旧任务或中断后补齐），耗时不作精确口径。
        </p>
      )}
    </div>
  );
}

const STAGE_LABEL: Record<string, string> = {
  read: "读取",
  parse: "解析",
  persist: "落盘",
};
