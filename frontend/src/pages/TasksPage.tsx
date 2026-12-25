import { useMemo } from "react";
import { useNavigate } from "react-router";
import { useQuery } from "@tanstack/react-query";
import { motion } from "motion/react";
import {
  AlertTriangle,
  Ban,
  CheckCircle2,
  Circle,
  Loader2,
  RefreshCw,
  XCircle,
} from "lucide-react";
import { fetchFiles, type UiJobSummary } from "@/api";
import { cn, formatBytes, formatTime, statusMeta } from "@/lib/utils";
import { useMotionTier } from "@/motion";

/**
 * 任务台 —— 活的队列 + 失败诊断。
 *
 * 与文件库的分工：
 *   - 文件库：**所有**文件（含已完成的），重在筛选 / 批量 / 管理
 *   - 任务台：**正在跑的 + 失败的**，重在「现在系统在干什么 / 哪几个卡住了」
 *
 * 流水线台的主视觉在这里：活的任务按状态分组，每行有状态形状（图标）+ 颜色
 * + 文案三重编码。
 */
export function TasksPage() {
  const navigate = useNavigate();

  const filesQuery = useQuery({
    queryKey: ["tasks"],
    queryFn: () => fetchFiles({ limit: 200, order: "desc" }),
    refetchInterval: 3_000,
  });

  const items = filesQuery.data?.items ?? [];

  const groups = useMemo(() => {
    const active: UiJobSummary[] = [];
    const failed: UiJobSummary[] = [];
    const done: UiJobSummary[] = [];
    for (const item of items) {
      if (item.status === "running" || item.status === "notStarted") active.push(item);
      else if (item.status === "failed") failed.push(item);
      else if (item.status === "succeeded") done.push(item);
    }
    return { active, failed, done };
  }, [items]);

  return (
    <div className="h-full overflow-auto">
      <div className="mx-auto max-w-5xl space-y-6 px-5 py-5">
        <div className="flex items-baseline gap-3">
          <h1 className="text-[16px] font-semibold">任务台</h1>
          <span className="text-[12.5px] text-[var(--color-ink-subtle)]">
            正在跑的与失败的；完整的文件管理在文件库
          </span>
          <button
            onClick={() => void filesQuery.refetch()}
            aria-label="刷新"
            className="ml-auto rounded-[var(--radius-md)] p-1.5 text-[var(--color-ink-subtle)] transition-colors hover:bg-[var(--color-surface-hover)] hover:text-[var(--color-ink)]"
          >
            <RefreshCw
              className={cn("h-3.5 w-3.5", filesQuery.isFetching && "animate-spin")}
              aria-hidden
            />
          </button>
        </div>

        <Section
          title="进行中"
          count={groups.active.length}
          tone="var(--color-info)"
          icon={<Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden />}
        >
          {groups.active.length === 0 ? (
            <p className="px-1 py-4 text-[12.5px] text-[var(--color-ink-subtle)]">
              队列是空的。
            </p>
          ) : (
            groups.active.map((item) => (
              <TaskRow key={item.jobId} item={item} onOpen={() => navigate(`/jobs/${item.jobId}`)} />
            ))
          )}
        </Section>

        <Section
          title="失败"
          count={groups.failed.length}
          tone="var(--color-danger)"
          icon={<AlertTriangle className="h-3.5 w-3.5" aria-hidden />}
        >
          {groups.failed.length === 0 ? (
            <p className="px-1 py-4 text-[12.5px] text-[var(--color-ink-subtle)]">
              没有失败的任务。
            </p>
          ) : (
            groups.failed.map((item) => (
              <TaskRow key={item.jobId} item={item} onOpen={() => navigate(`/jobs/${item.jobId}`)} />
            ))
          )}
        </Section>

        <Section
          title="最近完成"
          count={groups.done.length}
          tone="var(--color-ok)"
          icon={<CheckCircle2 className="h-3.5 w-3.5" aria-hidden />}
        >
          {groups.done.slice(0, 20).map((item) => (
            <TaskRow key={item.jobId} item={item} onOpen={() => navigate(`/jobs/${item.jobId}`)} />
          ))}
        </Section>
      </div>
    </div>
  );
}

function Section({
  title,
  count,
  tone,
  icon,
  children,
}: {
  title: string;
  count: number;
  tone: string;
  icon: React.ReactNode;
  children: React.ReactNode;
}) {
  return (
    <section>
      <h2 className="mb-2 flex items-center gap-2 text-[13px] font-medium" style={{ color: tone }}>
        {icon}
        {title}
        <span className="tnum rounded-full bg-[var(--color-surface-raised)] px-1.5 text-[11px] text-[var(--color-ink-muted)]">
          {count}
        </span>
      </h2>
      <div className="overflow-hidden rounded-[var(--radius-lg)] border border-[var(--color-line)] bg-[var(--color-surface)]">
        {children}
      </div>
    </section>
  );
}

function TaskRow({ item, onOpen }: { item: UiJobSummary; onOpen: () => void }) {
  const meta = statusMeta(item.status);
  const { tier } = useMotionTier();

  return (
    <motion.button
      onClick={onOpen}
      initial={tier === "static" ? false : { opacity: 0 }}
      animate={{ opacity: 1 }}
      transition={{ duration: 0.14 }}
      className="flex w-full items-center gap-3 border-b border-[var(--color-line)] px-3 py-2.5 text-left transition-colors last:border-b-0 hover:bg-[var(--color-surface-hover)]"
    >
      <StatusIcon status={item.status} />
      <span className="min-w-0 flex-1">
        <span className="block truncate text-[13px] text-[var(--color-ink)]">{item.fileName}</span>
        <span className="flex items-center gap-2 text-[var(--text-meta)] text-[var(--color-ink-subtle)]">
          <span className="font-mono uppercase">{item.format}</span>
          <span className="tnum">{formatBytes(item.inputBytes)}</span>
          <span className="tnum">{formatTime(item.createdAt)}</span>
        </span>
      </span>
      <span className="shrink-0 text-[12px]" style={{ color: meta.tone }}>
        {meta.label}
      </span>
    </motion.button>
  );
}

/** 状态形状：色觉障碍用户靠图标也能分，不只靠颜色。 */
function StatusIcon({ status }: { status: string }) {
  const cls = "h-4 w-4 shrink-0";
  switch (status) {
    case "running":
      return <Loader2 className={cn(cls, "animate-spin text-[var(--color-info)]")} aria-hidden />;
    case "notStarted":
      return <Circle className={cn(cls, "text-[var(--color-idle)]")} aria-hidden />;
    case "succeeded":
      return <CheckCircle2 className={cn(cls, "text-[var(--color-ok)]")} aria-hidden />;
    case "failed":
      return <XCircle className={cn(cls, "text-[var(--color-danger)]")} aria-hidden />;
    default:
      return <Ban className={cn(cls, "text-[var(--color-idle)]")} aria-hidden />;
  }
}
