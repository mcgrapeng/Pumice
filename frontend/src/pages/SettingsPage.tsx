import { useQuery } from "@tanstack/react-query";
import { Cpu, Server, ShieldCheck } from "lucide-react";
import { EngineCatalogView } from "@/components/EnginePicker";

/**
 * 设置 —— 引擎与部署自检。
 *
 * 回答三个运维问题：
 *   1. 这台机器上装了哪些引擎？哪个会被默认用？
 *   2. 为什么某个引擎没被用？（禁用不隐藏 + 显示原因）
 *   3. 服务自检过了吗？（`/v1/ready` 的逐格式探针结果）
 */
export function SettingsPage() {
  return (
    <div className="h-full overflow-auto">
      <div className="mx-auto max-w-4xl space-y-6 px-5 py-5">
        <div>
          <h1 className="text-[16px] font-semibold">设置</h1>
          <p className="mt-0.5 text-[12.5px] text-[var(--color-ink-subtle)]">
            引擎可用性与部署自检。操作员平时不需要看这里——解析会自动走降级链。
          </p>
        </div>

        <section>
          <SectionTitle icon={ShieldCheck} title="部署自检" />
          <ReadyPanel />
        </section>

        <section>
          <SectionTitle icon={Cpu} title="引擎清单" />
          <EngineCatalogView />
        </section>

        <section>
          <SectionTitle icon={Server} title="环境提示" />
          <EnvHints />
        </section>
      </div>
    </div>
  );
}

function SectionTitle({ icon: Icon, title }: { icon: typeof Cpu; title: string }) {
  return (
    <h2 className="mb-2.5 flex items-center gap-2 text-[13px] font-medium">
      <Icon className="h-3.5 w-3.5 text-[var(--color-ink-subtle)]" aria-hidden />
      {title}
    </h2>
  );
}

function ReadyPanel() {
  const { data, isLoading } = useQuery({
    queryKey: ["ready"],
    queryFn: async () => {
      const res = await fetch("/v1/ready", { credentials: "include" });
      if (!res.ok) return null;
      return (await res.json()) as { formats?: Record<string, { ready: boolean }> };
    },
  });

  if (isLoading) {
    return <div className="shimmer h-24 w-full rounded-[var(--radius-lg)]" />;
  }
  if (!data) {
    return (
      <p className="rounded-[var(--radius-lg)] border border-[var(--color-line)] bg-[var(--color-surface)] p-3 text-[12.5px] text-[var(--color-ink-subtle)]">
        自检端点不可用。
      </p>
    );
  }

  const formats = Object.entries(data.formats ?? {});
  const ready = formats.filter(([, spec]) => spec.ready).length;

  return (
    <div className="rounded-[var(--radius-lg)] border border-[var(--color-line)] bg-[var(--color-surface)] p-3">
      <p className="mb-2 text-[12.5px] text-[var(--color-ink-muted)]">
        {ready} / {formats.length} 个格式有可用引擎
      </p>
      <div className="flex flex-wrap gap-1.5">
        {formats.map(([id, spec]) => (
          <span
            key={id}
            className={
              spec.ready
                ? "rounded-[var(--radius-sm)] bg-[var(--color-ok)]/12 px-2 py-0.5 font-mono text-[11px] text-[var(--color-ok)]"
                : "rounded-[var(--radius-sm)] bg-[var(--color-danger)]/10 px-2 py-0.5 font-mono text-[11px] text-[var(--color-danger)]"
            }
          >
            {id}
          </span>
        ))}
      </div>
    </div>
  );
}

function EnvHints() {
  return (
    <ul className="space-y-1.5 rounded-[var(--radius-lg)] border border-[var(--color-line)] bg-[var(--color-surface)] p-3 text-[12.5px] text-[var(--color-ink-muted)]">
      <li>
        引擎清单随环境变化：装了依赖、设了 <code className="font-mono">PUMICE_MINERU_URL</code>、
        或点了名的例外插件（<code className="font-mono">PUMICE_ALLOW_EXCEPTION_PLUGINS</code>）都会改变可用性。
      </li>
      <li>这里改不了配置——配置在服务端的配置文件与环境变量里。</li>
    </ul>
  );
}
