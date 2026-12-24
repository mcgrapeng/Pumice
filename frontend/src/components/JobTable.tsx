import { useMemo } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  Clock,
  FileText,
  Loader2,
  RotateCw,
  Trash2,
} from "lucide-react";
import type { UiJobSummary } from "@/api";
import { cn } from "@/lib/utils";

/**
 * 任务台：一张表，列出本租户的全部任务。
 *
 * **为什么要有这张表**：原先「最近的解析」只是一排 32 位十六进制 ID 的
 * 小圆角——操作员认不出哪个是自己的文件，也没法重解析、没法删除。管理
 * 一个解析服务的日常动作是「看有哪些活、挑一个重做、扔掉不要的」，这张
 * 表就是这三件事的落点。
 *
 * 每一行能干什么：
 * - 点行 → 打开这个任务的解析结果（切到对照视图）
 * - 重解析 → 用同一个原文再解一遍（服务端产出新任务，原结果不动）
 * - 删除 → 任务行与原文/结果/渲染视图一起消失
 */
export function JobTable({
  jobs,
  activeJobId,
  busyJobIds,
  onOpen,
  onReparse,
  onDelete,
}: {
  jobs: UiJobSummary[];
  /** 当前打开的任务——高亮它。 */
  activeJobId: string | null;
  /** 正在重解析/删除中的任务 id——这几个按钮转圈并禁用。 */
  busyJobIds: Set<string>;
  onOpen: (jobId: string) => void;
  onReparse: (jobId: string) => void;
  onDelete: (jobId: string) => void;
}) {
  if (!jobs.length) {
    return (
      <p className="px-3 py-6 text-center text-[12px] text-[var(--color-fg-subtle)]">
        还没有解析任务。上传文件后会出现在这里。
      </p>
    );
  }

  return (
    <ul className="divide-y divide-[var(--color-border)]">
      {jobs.map((job) => (
        <JobRow
          key={job.jobId}
          job={job}
          active={job.jobId === activeJobId}
          busy={busyJobIds.has(job.jobId)}
          onOpen={onOpen}
          onReparse={onReparse}
          onDelete={onDelete}
        />
      ))}
    </ul>
  );
}

function JobRow({
  job,
  active,
  busy,
  onOpen,
  onReparse,
  onDelete,
}: {
  job: UiJobSummary;
  active: boolean;
  busy: boolean;
  onOpen: (jobId: string) => void;
  onReparse: (jobId: string) => void;
  onDelete: (jobId: string) => void;
}) {
  const meta = useMemo(() => statusMeta(job.status), [job.status]);
  const Icon = meta.icon;

  return (
    <li
      className={cn(
        "group flex items-center gap-2.5 px-3 py-2 transition-colors",
        active ? "bg-[var(--color-surface-raised)]" : "hover:bg-[var(--color-surface-raised)]/60",
      )}
    >
      <Icon
        className={cn("h-3.5 w-3.5 shrink-0", meta.className)}
        aria-hidden
      />

      {/* 点标题打开结果。整行可点但按钮要能单独操作，所以按钮阻止冒泡。 */}
      <button
        onClick={() => onOpen(job.jobId)}
        className="min-w-0 flex-1 text-left"
        title={job.jobId}
      >
        <span
          className={cn(
            "block truncate text-[13px]",
            active
              ? "text-[var(--color-fg)]"
              : "text-[var(--color-fg-muted)] group-hover:text-[var(--color-fg)]",
          )}
        >
          {job.fileName}
        </span>
        <span className="mt-0.5 flex items-center gap-1.5 font-mono text-[10px] text-[var(--color-fg-subtle)]">
          <span className="uppercase">{job.format}</span>
          <span>·</span>
          <span>{formatBytes(job.inputBytes)}</span>
          {job.parentJobId && (
            <>
              <span>·</span>
              <span title={`从 ${job.parentJobId} 重解析`}>重解析</span>
            </>
          )}
        </span>
      </button>

      <span
        className={cn("shrink-0 text-[11px]", meta.className)}
        aria-label={meta.label}
      >
        {meta.label}
      </span>

      <div className="flex shrink-0 items-center gap-0.5 opacity-0 transition-opacity focus-within:opacity-100 group-hover:opacity-100">
        <IconButton
          label="重解析"
          disabled={busy}
          onClick={() => onReparse(job.jobId)}
        >
          {busy ? (
            <Loader2 className="h-3.5 w-3.5 animate-spin" />
          ) : (
            <RotateCw className="h-3.5 w-3.5" />
          )}
        </IconButton>
        <IconButton
          label="删除"
          disabled={busy}
          danger
          onClick={() => onDelete(job.jobId)}
        >
          <Trash2 className="h-3.5 w-3.5" />
        </IconButton>
      </div>
    </li>
  );
}

function IconButton({
  label,
  children,
  disabled,
  danger,
  onClick,
}: {
  label: string;
  children: React.ReactNode;
  disabled?: boolean;
  danger?: boolean;
  onClick: () => void;
}) {
  return (
    <button
      onClick={(e) => {
        e.stopPropagation();
        onClick();
      }}
      disabled={disabled}
      title={label}
      aria-label={label}
      className={cn(
        "rounded p-1 transition-colors disabled:opacity-40",
        danger
          ? "text-[var(--color-fg-subtle)] hover:bg-[var(--color-poor)]/15 hover:text-[var(--color-poor)]"
          : "text-[var(--color-fg-subtle)] hover:bg-[var(--color-surface)] hover:text-[var(--color-primary)]",
      )}
    >
      {children}
    </button>
  );
}

function statusMeta(status: UiJobSummary["status"]) {
  switch (status) {
    case "succeeded":
      return {
        icon: CheckCircle2,
        label: "完成",
        className: "text-[var(--color-accent)]",
      };
    case "failed":
      return {
        icon: AlertTriangle,
        label: "失败",
        className: "text-[var(--color-poor)]",
      };
    case "canceled":
      return {
        icon: FileText,
        label: "已取消",
        className: "text-[var(--color-fg-subtle)]",
      };
    case "running":
      return {
        icon: Loader2,
        label: "解析中",
        className: "text-[var(--color-primary)]",
      };
    default:
      return {
        icon: Clock,
        label: "排队中",
        className: "text-[var(--color-warm)]",
      };
  }
}

export function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(0)} KB`;
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
}
