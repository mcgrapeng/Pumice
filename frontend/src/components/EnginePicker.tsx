import { useQuery } from "@tanstack/react-query";
import { AlertCircle, Cpu } from "lucide-react";
import { fetchEngines } from "@/api";
import { cn } from "@/lib/utils";

/**
 * 引擎选择器。
 *
 * 数据来自 `GET /ui/api/engines`：哪些格式、有哪些引擎、哪个会被用、被拒的
 * 为什么。三个状态：
 *   - `allowAuto`：多一个「自动（走降级链）」项（默认）
 *   - 选具体引擎：锁定到那一个（绕开降级链）
 *   - 不可用引擎：禁用 + 显示原因（「禁用不隐藏」——消失的按钮看着像 bug）
 */
export function EnginePicker({
  value,
  onChange,
  format = "pdf",
  allowAuto = true,
}: {
  value: string | undefined;
  onChange: (name: string | undefined) => void;
  /** 当前文档格式。引擎清单是按格式给的。 */
  format?: string;
  allowAuto?: boolean;
}) {
  const { data, isLoading } = useQuery({
    queryKey: ["engines"],
    queryFn: fetchEngines,
    staleTime: 60_000,
  });

  if (isLoading) {
    return <div className="shimmer h-7 w-32 rounded-[var(--radius-md)]" />;
  }

  const spec = data?.formats[format];
  if (!spec) {
    return (
      <span className="text-[var(--text-meta)] text-[var(--color-ink-subtle)]">
        该格式没有引擎清单
      </span>
    );
  }

  // 摊平所有档位里的引擎，按档位顺序去重。
  const members = spec.tiers.flatMap((tier) => tier.plugins);
  const seen = new Set<string>();
  const unique = members.filter((m) => {
    if (seen.has(m.name)) return false;
    seen.add(m.name);
    return true;
  });

  return (
    <div className="flex flex-wrap items-center gap-1">
      {allowAuto && (
        <button
          onClick={() => onChange(undefined)}
          aria-pressed={value === undefined}
          className={cn(
            "rounded-[var(--radius-md)] px-2 py-1 text-[12px] transition-colors duration-[var(--dur-fast)]",
            value === undefined
              ? "bg-[var(--color-accent)] text-[var(--color-accent-fg)]"
              : "text-[var(--color-ink-muted)] hover:bg-[var(--color-surface-hover)]",
          )}
        >
          自动
        </button>
      )}
      {unique.map((m) => {
        const active = value === m.name;
        const disabled = !m.available;
        return (
          <button
            key={m.name}
            disabled={disabled}
            onClick={() => onChange(active ? undefined : m.name)}
            aria-pressed={active}
            title={
              disabled
                ? (m.rejectedReason ?? m.installHint ?? "不可用")
                : `${m.name}${m.licenseId ? ` · ${m.licenseId}` : ""}`
            }
            className={cn(
              "flex items-center gap-1 rounded-[var(--radius-md)] px-2 py-1 font-mono text-[11px] transition-colors duration-[var(--dur-fast)]",
              active
                ? "bg-[var(--color-accent)] text-[var(--color-accent-fg)]"
                : disabled
                  ? "cursor-not-allowed text-[var(--color-ink-subtle)]"
                  : "text-[var(--color-ink-muted)] hover:bg-[var(--color-surface-hover)]",
            )}
          >
            {m.requiresGpu && <Cpu className="h-3 w-3" aria-hidden />}
            {m.name}
            {disabled && <AlertCircle className="h-3 w-3" aria-hidden />}
          </button>
        );
      })}
    </div>
  );
}

/** 引擎清单的完整视图（设置页用）：逐档 + 每个引擎的可用性 + 拒绝原因。 */
export function EngineCatalogView() {
  const { data, isLoading } = useQuery({
    queryKey: ["engines"],
    queryFn: fetchEngines,
    staleTime: 60_000,
  });

  if (isLoading) {
    return <div className="shimmer h-40 w-full rounded-[var(--radius-lg)]" />;
  }
  if (!data) return null;

  const formats = Object.entries(data.formats).sort(([a], [b]) => a.localeCompare(b));

  return (
    <div className="space-y-3">
      {formats.map(([formatId, spec]) => (
        <div
          key={formatId}
          className="rounded-[var(--radius-lg)] border border-[var(--color-line)] bg-[var(--color-surface)] p-3"
        >
          <div className="mb-2 flex items-center gap-2">
            <span className="font-mono text-[12.5px] font-semibold uppercase">{formatId}</span>
            <span
              className={cn(
                "rounded-full px-2 text-[10px] font-medium",
                spec.ready
                  ? "bg-[var(--color-ok)]/12 text-[var(--color-ok)]"
                  : "bg-[var(--color-danger)]/10 text-[var(--color-danger)]",
              )}
            >
              {spec.ready ? "就绪" : "不可用"}
            </span>
            {spec.defaultEngine && (
              <span className="text-[var(--text-meta)] text-[var(--color-ink-subtle)]">
                默认 · {spec.defaultEngine}
              </span>
            )}
          </div>
          <div className="space-y-1.5">
            {spec.tiers.map((tier) => (
              <div key={tier.index} className="flex flex-wrap items-center gap-1.5">
                <span className="w-8 shrink-0 text-[var(--text-meta)] text-[var(--color-ink-subtle)]">
                  档 {tier.index}
                </span>
                {tier.converter && (
                  <span
                    title={tier.converter.available ? "转换器可用" : "转换器不可用"}
                    className={cn(
                      "rounded-[var(--radius-sm)] px-1.5 py-0.5 font-mono text-[11px]",
                      tier.converter.available
                        ? "bg-[var(--color-info)]/12 text-[var(--color-info)]"
                        : "bg-[var(--color-danger)]/10 text-[var(--color-danger)]",
                    )}
                  >
                    {tier.converter.name}
                  </span>
                )}
                {tier.plugins.map((m) => (
                  <span
                    key={m.name}
                    title={
                      m.available
                        ? `${m.name} 可用${m.licenseId ? ` · ${m.licenseId}` : ""}`
                        : !m.supported
                          ? // 不适用 ≠ 坏了：pdf 引擎挂在这个格式的降级链里只是格式
                            // 不匹配，标红会让人以为整机都不可用。
                            `${m.name} 不适用于 ${formatId}`
                          : (m.rejectedReason ?? m.installHint ?? "不可用")
                    }
                    className={cn(
                      "rounded-[var(--radius-sm)] px-1.5 py-0.5 font-mono text-[11px]",
                      m.available
                        ? "bg-[var(--color-surface-raised)] text-[var(--color-ink-muted)]"
                        : !m.supported
                          ? "text-[var(--color-ink-subtle)]"
                          : "bg-[var(--color-danger)]/10 text-[var(--color-danger)]",
                    )}
                  >
                    {m.name}
                    {m.requiresGpu && " · GPU"}
                  </span>
                ))}
              </div>
            ))}
          </div>
        </div>
      ))}
      {Object.keys(data.rejectedPlugins).length > 0 && (
        <div className="rounded-[var(--radius-lg)] border border-[var(--color-warn)]/30 bg-[var(--color-warn)]/5 p-3">
          <h4 className="mb-1.5 text-[12.5px] font-medium text-[var(--color-warn)]">
            被准入门禁拒绝的插件
          </h4>
          <ul className="space-y-1">
            {Object.entries(data.rejectedPlugins).map(([name, reason]) => (
              <li key={name} className="text-[var(--text-meta)] text-[var(--color-ink-muted)]">
                <span className="font-mono text-[11px]">{name}</span>：{reason}
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}
