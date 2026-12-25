import { ArrowDownRight, AlertTriangle, CheckCircle2 } from "lucide-react";
import { cn, verdictOf, type Verdict } from "@/lib/utils";

/**
 * 结论条 —— 质检台要回答的第一个问题：「这份能不能交」。
 *
 * 三档各有自己的色相与图标——**色觉障碍用户靠图标也能分**，不能只靠颜色。
 * 判定只读已有的 `diagnostics`，不引入新的服务端事实。
 */
export function VerdictStamp({
  diagnostics,
  blocks,
  className,
}: {
  diagnostics?: {
    degraded?: boolean;
    degraded_from?: string;
    degraded_to?: string;
    degraded_reason?: string;
    truncated?: boolean;
    truncate_reasons?: string[];
  };
  blocks?: ReadonlyArray<{ type: string; bbox?: unknown }>;
  className?: string;
}) {
  const verdict: Verdict = verdictOf({ ...diagnostics, blocks });

  const tone =
    verdict.kind === "pass"
      ? "var(--color-verdict-pass)"
      : verdict.kind === "review"
        ? "var(--color-verdict-review)"
        : "var(--color-verdict-degraded)";

  const Icon =
    verdict.kind === "pass"
      ? CheckCircle2
      : verdict.kind === "review"
        ? AlertTriangle
        : ArrowDownRight;

  return (
    <div className={cn("flex items-start gap-3", className)}>
      <span className="verdict shrink-0 text-[13px]" style={{ color: tone }}>
        <Icon className="h-3.5 w-3.5" aria-hidden />
        {verdict.label}
      </span>
      {verdict.reasons.length > 0 && (
        <ul className="min-w-0 space-y-0.5 pt-0.5">
          {verdict.reasons.map((reason) => (
            <li
              key={reason}
              className="text-[12px] leading-snug text-[var(--color-ink-muted)]"
            >
              {reason}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
