import type { JobProgress } from "@/api";
import { cn } from "@/lib/utils";

/**
 * 解析过程面板：分阶段耗时 + 降级链。
 *
 * 数据来自 `tasks.progress`（SSE 事件里的 `progress` 字段，或
 * `/v1/jobs/{id}/timings`）——它是遥测，不进 `ParsedFile` 结果体
 * （NFR-OFF-3 要可复现，不能让耗时混进结果）。
 *
 * 三件要讲清楚的事：
 * - **哪一段慢**：read / parse / persist 分开计时，柱长按占比；
 * - **降级链走了几档**：每档的插件与结果，`fallback` 时标出来；
 * - **有没有缺数据**：`fallback=true` 说明是近似值，不装成精确耗时。
 */
export function ProcessPanel({ progress }: { progress: JobProgress | null }) {
  if (!progress || (!progress.stages?.length && !progress.tiers?.length)) {
    return (
      <p className="px-1 py-2 text-[12px] text-[var(--color-fg-subtle)]">
        该任务没有耗时遥测（老任务或尚未落盘）。
      </p>
    );
  }

  const stages = progress.stages ?? [];
  const tiers = progress.tiers ?? [];
  const total = stages.reduce((sum, s) => sum + (s.durationMs ?? 0), 0);

  const STAGE_LABEL: Record<string, string> = {
    read: "读取",
    parse: "解析",
    persist: "落盘",
  };

  return (
    <div className="space-y-3 px-1 py-2">
      {progress.fallback && (
        <p className="rounded border border-[var(--color-warm)]/40 px-2 py-1 text-[11px] text-[var(--color-warm)]">
          该快照含近似值（旧任务或中断后补齐），耗时不作精确口径。
        </p>
      )}

      {stages.length > 0 && (
        <div className="space-y-1.5">
          <h4 className="text-[11px] text-[var(--color-fg-subtle)]">阶段耗时</h4>
          {stages.map((stage) => {
            const ms = stage.durationMs ?? 0;
            const pct = total > 0 ? Math.min(100, (ms / total) * 100) : 0;
            return (
              <div key={stage.name} className="space-y-0.5">
                <div className="flex items-baseline justify-between text-[11px]">
                  <span className="text-[var(--color-fg-muted)]">
                    {STAGE_LABEL[stage.name] ?? stage.name}
                  </span>
                  <span className="font-mono text-[var(--color-fg-subtle)]">
                    {formatMs(ms)}
                  </span>
                </div>
                <div className="h-1.5 overflow-hidden rounded-full bg-[var(--color-surface-raised)]">
                  <div
                    className={cn("h-full rounded-full bg-[var(--color-primary)]")}
                    style={{ width: `${pct}%` }}
                  />
                </div>
              </div>
            );
          })}
        </div>
      )}

      {tiers.length > 0 && (
        <div className="space-y-1">
          <h4 className="text-[11px] text-[var(--color-fg-subtle)]">降级链</h4>
          <ol className="space-y-0.5">
            {tiers.map((tier, index) => (
              <li
                key={index}
                className="flex items-center justify-between gap-2 text-[11px]"
              >
                <span className="truncate font-mono text-[var(--color-fg-muted)]">
                  {tier.plugin ?? `档 ${index + 1}`}
                </span>
                <span
                  className={cn(
                    "shrink-0 font-mono",
                    tier.outcome === "ok"
                      ? "text-[var(--color-accent)]"
                      : "text-[var(--color-fg-subtle)]",
                  )}
                >
                  {tier.outcome ?? "—"}
                </span>
              </li>
            ))}
          </ol>
        </div>
      )}
    </div>
  );
}

function formatMs(ms: number): string {
  if (ms >= 1000) return `${(ms / 1000).toFixed(2)}s`;
  return `${ms.toFixed(0)}ms`;
}
