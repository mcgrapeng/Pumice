import { useCallback, useEffect, useRef, useState } from "react";
import { Link, useNavigate, useParams } from "react-router";
import { useQuery } from "@tanstack/react-query";
import { toast } from "sonner";
import {
  ArrowLeft,
  Download,
  FileText,
  PanelRightClose,
  PanelRightOpen,
  RefreshCw,
  Stethoscope,
  Trash2,
} from "lucide-react";
import { DockviewReact, type DockviewReadyEvent } from "dockview-react";
import {
  cancelJob,
  deleteDocument,
  exportUrl,
  fetchLineage,
  fetchResult,
  fetchTimings,
  reparseDocument,
  type JobProgress,
} from "@/api";
import { useJobEvents } from "@/sse";
import { cn, formatMs, statusMeta } from "@/lib/utils";
import { EnginePicker } from "@/components/EnginePicker";
import { VerdictStamp } from "@/components/VerdictStamp";
import { useHotkeys } from "@/hooks/useHotkeys";
import { useBlocks, useReviewStore, useSelectedBlock, viewportRef } from "./review-store";
import { PANELS } from "./review-panels";

/**
 * 审阅页 —— 溯源台。
 *
 * 三栏：原文（bbox 叠加）| 结果视图 | 块详情。面板用 dockview：可拖拽、
 * 可停靠、布局可持久化。
 *
 * **接 SSE 而不是轮询**：服务端的 `/ui/api/jobs/{id}/events` 早就就绪，
 * 上一版前端有 `subscribeToJob` 却零 import，用 2 s 轮询。现在接上——
 * 运行中就能收到进度快照。
 *
 * **共享状态走 zustand**：三栏共享选中态，Context 会让三栏全量重渲染
 * （点一个块，虚拟化列表 + pdf.js 视口 + 详情栏一起重渲染）；选择器只重渲染
 * 读了变化字段的那一栏。
 */
export function ReviewPage() {
  const { jobId = "" } = useParams();
  const navigate = useNavigate();

  const result = useReviewStore((s) => s.result);
  const detailOpen = useReviewStore((s) => s.detailOpen);
  const selectedIndex = useReviewStore((s) => s.selectedIndex);
  const currentPage = useReviewStore((s) => s.currentPage);
  const setResult = useReviewStore((s) => s.setResult);
  const setProgress = useReviewStore((s) => s.setProgress);
  const setSelectedIndex = useReviewStore((s) => s.setSelectedIndex);
  const setTab = useReviewStore((s) => s.setTab);
  const setDetailOpen = useReviewStore((s) => s.setDetailOpen);
  const reset = useReviewStore((s) => s.reset);

  const blocks = useBlocks();
  const selectedBlock = useSelectedBlock();
  const [showDiagnostics, setShowDiagnostics] = useState(false);

  const dockRef = useRef<DockviewReadyEvent["api"] | null>(null);

  // 换任务时清掉上一个任务的选择态。
  useEffect(() => {
    reset(jobId);
  }, [jobId, reset]);

  const resultQuery = useQuery({
    queryKey: ["result", jobId],
    queryFn: () => fetchResult(jobId),
    enabled: Boolean(jobId),
    // 运行中靠 SSE 推；这里只在终态后取一次完整结果。
    refetchInterval: (query) => {
      const status = query.state.data?.status;
      return status === "running" || status === "notStarted" ? 5000 : false;
    },
  });

  const timingsQuery = useQuery({
    queryKey: ["timings", jobId],
    queryFn: () => fetchTimings(jobId),
    enabled: Boolean(jobId),
  });

  const lineageQuery = useQuery({
    queryKey: ["lineage", jobId],
    queryFn: () => fetchLineage(jobId),
    enabled: Boolean(jobId),
  });

  const job = resultQuery.data;
  const running = job?.status === "running" || job?.status === "notStarted";

  // SSE：运行中订阅进度，终态收一次后停。
  useJobEvents(
    jobId,
    Boolean(jobId) && running,
    (event) => {
      if (event.progress) setProgress(event.progress);
    },
    () => {
      void resultQuery.refetch();
      void timingsQuery.refetch();
    },
    (message) => toast.warning(message),
  );

  useEffect(() => {
    setResult(job?.result ?? null);
  }, [job?.result, setResult]);

  useEffect(() => {
    const next: JobProgress | null = timingsQuery.data?.progress ?? job?.progress ?? null;
    if (next) setProgress(next);
  }, [timingsQuery.data, job?.progress, setProgress]);

  const diagnostics = result?.diagnostics;
  const primaryEngine = result?.extra?.engine__primary;
  const meta = job ? statusMeta(job.status) : null;

  const handleReparse = useCallback(
    async (plugin?: string) => {
      try {
        const next = await reparseDocument(jobId, plugin);
        toast.success("已重新提交解析", {
          description: `新任务 ${next.jobId.slice(0, 8)}`,
          action: { label: "打开", onClick: () => navigate(`/jobs/${next.jobId}`) },
        });
      } catch (err) {
        toast.error("重解析失败", {
          description: err instanceof Error ? err.message : String(err),
        });
      }
    },
    [jobId, navigate],
  );

  const handleDelete = useCallback(async () => {
    try {
      await deleteDocument(jobId);
      toast.success("已删除");
      navigate("/files");
    } catch (err) {
      toast.error("删除失败", {
        description: err instanceof Error ? err.message : String(err),
      });
    }
  }, [jobId, navigate]);

  const handleCancel = useCallback(async () => {
    try {
      await cancelJob(jobId);
      toast.success("已取消");
      await resultQuery.refetch();
    } catch (err) {
      toast.error("取消失败", {
        description: err instanceof Error ? err.message : String(err),
      });
    }
  }, [jobId, resultQuery]);

  // 键盘流：j/k 上下块、n/p 上下页、/ 搜索、Esc 取消选中。
  useHotkeys([
    {
      keys: "j",
      description: "下一个块",
      handler: () =>
        setSelectedIndex(selectedIndex == null ? 0 : Math.min(blocks.length - 1, selectedIndex + 1)),
    },
    {
      keys: "k",
      description: "上一个块",
      handler: () => setSelectedIndex(selectedIndex == null ? 0 : Math.max(0, selectedIndex - 1)),
    },
    {
      keys: "n",
      description: "下一页",
      handler: () => viewportRef.current?.jumpToPage(currentPage + 1),
    },
    {
      keys: "p",
      description: "上一页",
      handler: () => viewportRef.current?.jumpToPage(Math.max(0, currentPage - 1)),
    },
    { keys: "/", description: "搜索", handler: () => setTab("search") },
    { keys: "escape", description: "取消选中", handler: () => setSelectedIndex(null) },
  ]);

  // 第三栏只在选中块时挂载：空着也占宽度会把正文挤成两行。
  const detailVisible = detailOpen && selectedBlock !== undefined;

  useEffect(() => {
    const api = dockRef.current;
    if (!api) return;
    const panel = api.getPanel("detail");
    if (detailVisible && !panel) {
      api.addPanel({
        id: "detail",
        component: "detail",
        title: "详情",
        position: { referencePanel: "result", direction: "right" },
        initialWidth: selectedBlock?.type === "table" ? 300 : 220,
      });
    } else if (!detailVisible && panel) {
      api.removePanel(panel);
    }
  }, [detailVisible, selectedBlock?.type]);

  return (
    <div className="flex h-full flex-col" data-surface="trace">
      <header className="flex h-11 shrink-0 items-center gap-2 border-b border-[var(--color-line)] bg-[var(--color-surface)] px-3">
        <Link
          to="/files"
          className="flex items-center gap-1 rounded-[var(--radius-md)] px-1.5 py-1 text-[12px] text-[var(--color-ink-muted)] transition-colors duration-[var(--dur-fast)] hover:bg-[var(--color-surface-hover)] hover:text-[var(--color-ink)]"
        >
          <ArrowLeft className="h-3.5 w-3.5" aria-hidden />
          文件库
        </Link>
        <FileText className="h-4 w-4 shrink-0 text-[var(--color-ink-subtle)]" aria-hidden />
        <h1 className="min-w-0 truncate text-[13.5px] font-semibold">
          {lineageQuery.data?.root.fileName ?? jobId.slice(0, 8)}
        </h1>
        {meta && (
          // 状态徽章：底色 14% 语义色 + **ink-muted 文字**（不是语义色本身）。
          // 实测 5 种状态 × 2 主题 = 10 组合，语义色文字有 5 个不过（11px 需 4.5）：
          // 浅 idle 4.41 / info 4.40、暗 idle 4.25、浅/暗 canceled 4.41/4.25。
          // 底色降到 8% 能救（最坏 4.79）但余量薄；换 ink-muted 最坏 4.68，且与
          // AppShell 导航徽章同口径。状态语义由底色承担——14% 底与父底 RGB 距离
          // 32–47，肉眼可辨。
          <span
            className="shrink-0 rounded-[var(--radius-pill)] px-2 py-0.5 text-[11px] font-medium text-[var(--color-ink-muted)]"
            style={{
              background: `color-mix(in oklch, ${meta.tone} 14%, transparent)`,
            }}
          >
            {meta.label}
          </span>
        )}

        <div className="ml-auto flex items-center gap-1">
          {running && (
            <button
              onClick={() => void handleCancel()}
              className="rounded-[var(--radius-md)] border border-[var(--color-line-strong)] px-2 py-1 text-[12px] text-[var(--color-ink)] transition-colors hover:border-[var(--color-ink-subtle)]"
            >
              取消
            </button>
          )}
          <button
            onClick={() => setShowDiagnostics((v) => !v)}
            aria-pressed={showDiagnostics}
            className={cn(
              "flex items-center gap-1.5 rounded-[var(--radius-md)] px-2 py-1 text-[12px] transition-colors duration-[var(--dur-fast)]",
              showDiagnostics
                ? "bg-[var(--color-accent-wash)] text-[var(--color-accent)]"
                : "text-[var(--color-ink-muted)] hover:bg-[var(--color-surface-hover)] hover:text-[var(--color-ink)]",
            )}
          >
            <Stethoscope className="h-3.5 w-3.5" aria-hidden />
            诊断
          </button>
          <ExportMenu jobId={jobId} disabled={job?.status !== "succeeded"} />
          <ReparseMenu onReparse={handleReparse} disabled={running} />
          <button
            onClick={() => void handleDelete()}
            aria-label="删除这个任务"
            title="删除这个任务"
            className="rounded-[var(--radius-md)] p-1.5 text-[var(--color-ink-subtle)] transition-colors hover:bg-[var(--color-danger)]/10 hover:text-[var(--color-danger)]"
          >
            <Trash2 className="h-3.5 w-3.5" />
          </button>
          <button
            onClick={() => setDetailOpen(!detailOpen)}
            aria-label={detailOpen ? "收起详情" : "展开详情"}
            title={detailOpen ? "收起详情" : "展开详情"}
            className="rounded-[var(--radius-md)] p-1.5 text-[var(--color-ink-subtle)] transition-colors hover:bg-[var(--color-surface-hover)] hover:text-[var(--color-ink)]"
          >
            {detailOpen ? (
              <PanelRightClose className="h-4 w-4" />
            ) : (
              <PanelRightOpen className="h-4 w-4" />
            )}
          </button>
        </div>
      </header>

      {/*
        结论条 + 诊断（按需）。

        主视觉只放三样：文件名、结论、操作。**引擎名与耗时不在顶栏**——它们
        是工程读数，操作员判断「解析对不对」不需要。收进「诊断」。
      */}
      <div className="flex shrink-0 flex-wrap items-start gap-x-6 gap-y-2 border-b border-[var(--color-line)] bg-[var(--color-canvas-sunk)] px-4 py-2">
        <VerdictStamp diagnostics={diagnostics} blocks={blocks} />
        {showDiagnostics && (
          <dl className="flex flex-wrap items-center gap-x-5 gap-y-1 text-[12px]">
            {primaryEngine && (
              <div className="flex items-center gap-1.5">
                <dt className="text-[var(--color-ink-subtle)]">引擎</dt>
                <dd className="font-mono text-[11.5px] text-[var(--color-ink-muted)]">
                  {primaryEngine}
                </dd>
              </div>
            )}
            {typeof job?.progress?.metrics?.durationMs === "number" && (
              <div className="flex items-center gap-1.5">
                <dt className="text-[var(--color-ink-subtle)]">耗时</dt>
                <dd className="tnum font-mono text-[11.5px] text-[var(--color-ink-muted)]">
                  {formatMs(job.progress.metrics.durationMs as number)}
                </dd>
              </div>
            )}
            <div className="flex items-center gap-1.5">
              <dt className="text-[var(--color-ink-subtle)]">块</dt>
              <dd className="tnum font-mono text-[11.5px] text-[var(--color-ink-muted)]">
                {blocks.length}
              </dd>
            </div>
            <div className="flex items-center gap-1.5">
              <dt className="text-[var(--color-ink-subtle)]">任务</dt>
              <dd className="font-mono text-[11.5px] text-[var(--color-ink-muted)]">
                {jobId.slice(0, 12)}
              </dd>
            </div>
          </dl>
        )}
      </div>

      <div className="min-h-0 flex-1">
        <DockviewReact
          components={PANELS}
          onReady={(event) => {
            dockRef.current = event.api;
            const source = event.api.addPanel({
              id: "source",
              component: "source",
              title: "原文",
            });
            event.api.addPanel({
              id: "result",
              component: "result",
              title: "结果",
              position: { referencePanel: source, direction: "right" },
              initialWidth: 560,
            });
          }}
          disableFloatingGroups
          disableDnd
          className="h-full"
        />
      </div>
    </div>
  );
}

function ExportMenu({ jobId, disabled }: { jobId: string; disabled: boolean }) {
  return (
    <div className="flex items-center">
      <span
        className={cn(
          "flex items-center gap-1.5 px-2 py-1 text-[12px]",
          // 不用 opacity-50：压暗后 ink-subtle 在 surface 上掉到 2.4 左右（12px 需
          // 4.5）。这个 span 不是禁用控件（1.4.3 的豁免只覆盖「未激活的界面组件」），
          // 它是普通文字，导出链接消失后「导出」两个字仍要读得出来。禁用态靠
          // ink-subtle 这个最轻的文字档表达，不靠压透明度。
          disabled ? "text-[var(--color-ink-subtle)]" : "text-[var(--color-ink-muted)]",
        )}
      >
        <Download className="h-3.5 w-3.5" aria-hidden />
        导出
      </span>
      {!disabled &&
        (["md", "json", "html"] as const).map((fmt) => (
          <a
            key={fmt}
            href={exportUrl(jobId, fmt)}
            className="flex min-h-6 items-center rounded px-1.5 py-1 font-mono text-[11px] uppercase text-[var(--color-ink-subtle)] transition-colors hover:bg-[var(--color-surface-hover)] hover:text-[var(--color-ink)]"
          >
            {fmt}
          </a>
        ))}
    </div>
  );
}

function ReparseMenu({
  onReparse,
  disabled,
}: {
  onReparse: (plugin?: string) => void;
  disabled: boolean;
}) {
  const [open, setOpen] = useState(false);
  const [plugin, setPlugin] = useState<string | undefined>(undefined);

  return (
    <div className="relative">
      <button
        onClick={() => setOpen((v) => !v)}
        disabled={disabled}
        aria-expanded={open}
        className={cn(
          "flex items-center gap-1.5 rounded-[var(--radius-md)] px-2 py-1 text-[12px] transition-colors duration-[var(--dur-fast)]",
          // 严格说 disabled 控件的文字受 1.4.3 豁免，但本仓约定是「禁用态也要读得出」
          // （同 EnginePicker 的 unavailable 分支）：操作员要靠这行字判断重解析能不能用。
          // 禁用态靠 cursor-not-allowed + ink-subtle 表达。
          disabled
            ? "cursor-not-allowed text-[var(--color-ink-subtle)]"
            : "text-[var(--color-ink-muted)] hover:bg-[var(--color-surface-hover)] hover:text-[var(--color-ink)]",
        )}
      >
        <RefreshCw className="h-3.5 w-3.5" aria-hidden />
        重解析
      </button>
      {open && !disabled && (
        <div className="absolute right-0 top-full z-50 mt-1 w-72 space-y-2 rounded-[var(--radius-lg)] border border-[var(--color-line-strong)] bg-[var(--color-surface)] p-3 shadow-[var(--shadow-lg)]">
          <p className="text-[12px] text-[var(--color-ink-muted)]">
            用同一份原文再解一遍，产出新任务（原结果保留）。
          </p>
          <EnginePicker value={plugin} onChange={setPlugin} format="pdf" allowAuto />
          <button
            onClick={() => {
              onReparse(plugin);
              setOpen(false);
            }}
            className="w-full rounded-[var(--radius-md)] bg-[var(--color-accent)] px-2 py-1.5 text-[12.5px] font-medium text-[var(--color-accent-fg)] transition-colors hover:bg-[var(--color-accent-hover)]"
          >
            {plugin ? `用 ${plugin} 重解析` : "重解析（走降级链）"}
          </button>
        </div>
      )}
    </div>
  );
}
