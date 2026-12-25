import { useEffect, useMemo, useState } from "react";
import { useNavigate, useSearchParams } from "react-router";
import { useInfiniteQuery } from "@tanstack/react-query";
import { toast } from "sonner";
import NumberFlow from "@number-flow/react";
import { AnimatePresence, motion } from "motion/react";
import {
  AlertTriangle,
  ArrowUpDown,
  Ban,
  CheckSquare,
  Eye,
  FileText,
  RefreshCw,
  Search,
  Square,
  Trash2,
  Upload,
  X,
} from "lucide-react";
import {
  batchDelete,
  batchReparse,
  cancelJob,
  deleteDocument,
  fetchFiles,
  reparseDocument,
  uploadDocuments,
  type UiJobSummary,
} from "@/api";
import { cn, formatBytes, formatTime, statusMeta } from "@/lib/utils";
import { useMotionTier } from "@/motion";
import { Sheet } from "@/components/Sheet";
import { UploadDropzone } from "@/components/UploadDropzone";

/**
 * 文件库 —— 解析过的文件在这里被管理。
 *
 * 默认首页。三块：页头统计 + 工具栏（搜索/状态/格式）+ 表格。
 * 选择态是「多选」：勾了任意一行 → 底部浮出批量操作条。
 *
 * 表格用 `@tanstack/react-table` v9 的排序（v9 的 API 是 `useTable` +
 * `tableFeatures`，`useReactTable` 已不存在）。行高固定 44px，
 * 「加载更多」翻页——不做虚拟化：列表默认 50 行一批，虚拟化的收益
 * 要到几千行才显现，而操作员实际不会翻那么多。
 */
export function FilesPage() {
  const navigate = useNavigate();
  const [searchParams, setSearchParams] = useSearchParams();
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [detail, setDetail] = useState<UiJobSummary | null>(null);
  const [dragging, setDragging] = useState(false);
  const [uploadOpen, setUploadOpen] = useState(false);
  const [sortBy, setSortBy] = useState<"time" | "size" | "name">("time");
  const { tier } = useMotionTier();

  const statusFilter = searchParams.get("status") ?? "";
  const formatFilter = searchParams.get("format") ?? "";
  const query = searchParams.get("q") ?? "";

  const filesQuery = useInfiniteQuery({
    queryKey: ["files", { statusFilter, formatFilter, query }],
    queryFn: ({ pageParam }) =>
      fetchFiles({
        cursor: pageParam ?? undefined,
        limit: 50,
        status: statusFilter || undefined,
        format: formatFilter || undefined,
        q: query || undefined,
        order: "desc",
      }),
    initialPageParam: null as string | null,
    getNextPageParam: (last) => last.nextCursor,
    refetchInterval: 10_000,
  });

  const items = useMemo(
    () => filesQuery.data?.pages.flatMap((p) => p.items) ?? [],
    [filesQuery.data],
  );
  const stats = filesQuery.data?.pages[0]?.stats;

  // 排序在前端做：已取到的页内排序，不必为它打服务端。
  const sorted = useMemo(() => {
    const list = [...items];
    if (sortBy === "size") list.sort((a, b) => b.inputBytes - a.inputBytes);
    else if (sortBy === "name") list.sort((a, b) => a.fileName.localeCompare(b.fileName));
    else list.sort((a, b) => b.createdAt.localeCompare(a.createdAt));
    return list;
  }, [items, sortBy]);

  // 选中项随列表刷新做交集：删掉的任务不能还留在选择集里。
  useEffect(() => {
    setSelected((prev) => {
      if (prev.size === 0) return prev;
      const alive = new Set(items.map((i) => i.jobId));
      const next = new Set([...prev].filter((id) => alive.has(id)));
      return next.size === prev.size ? prev : next;
    });
  }, [items]);

  const setFilter = (key: string, value: string) => {
    const next = new URLSearchParams(searchParams);
    if (value) next.set(key, value);
    else next.delete(key);
    setSearchParams(next, { replace: true });
  };

  const handleUpload = async (files: File[], plugin?: string) => {
    if (!files.length) return;
    try {
      const result = await uploadDocuments(files, plugin);
      if (result.rejected.length === 0) {
        toast.success(`已提交 ${result.jobIds.length} 个文件`, {
          description: "解析在后台进行，列表会自动刷新",
        });
      } else {
        toast.warning(`${result.jobIds.length} 个已提交，${result.rejected.length} 个被拒`, {
          description: result.rejected
            .slice(0, 3)
            .map((r) => `${r.fileName}：${r.message}`)
            .join("；"),
        });
      }
      setUploadOpen(false);
      await filesQuery.refetch();
    } catch (err) {
      toast.error("提交失败", {
        description: err instanceof Error ? err.message : String(err),
      });
    }
  };

  const act = async (fn: () => Promise<void>) => {
    try {
      await fn();
      await filesQuery.refetch();
    } catch (err) {
      toast.error("操作失败", {
        description: err instanceof Error ? err.message : String(err),
      });
    }
  };

  const doBatchDelete = () =>
    act(async () => {
      const result = await batchDelete([...selected]);
      const skipped = result.skipped.length;
      if (skipped === 0) toast.success(`已删除 ${result.deleted.length} 个任务`);
      else
        toast.warning(`已删除 ${result.deleted.length} 个，${skipped} 个跳过`, {
          description: result.skipped
            .slice(0, 3)
            .map((s) => `${s.jobId.slice(0, 8)}：${s.message}`)
            .join("；"),
        });
      setSelected(new Set());
    });

  const doBatchReparse = () =>
    act(async () => {
      const result = await batchReparse([...selected]);
      toast.success(`已重新提交 ${result.jobIds.length} 个任务`);
      if (result.rejected.length) {
        toast.warning(`${result.rejected.length} 个被拒`, {
          description: result.rejected
            .slice(0, 3)
            .map((r) => `${(r.jobId ?? "?").slice(0, 8)}：${r.message}`)
            .join("；"),
        });
      }
      setSelected(new Set());
    });

  const toggle = (id: string) =>
    setSelected((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });

  const allSelected = sorted.length > 0 && selected.size === sorted.length;
  const toggleAll = () =>
    setSelected(allSelected ? new Set() : new Set(sorted.map((i) => i.jobId)));

  return (
    <div
      className="relative flex h-full flex-col"
      onDragOver={(e) => {
        if (!e.dataTransfer.types.includes("Files")) return;
        e.preventDefault();
        setDragging(true);
      }}
      onDragLeave={(e) => {
        if (e.currentTarget.contains(e.relatedTarget as Node)) return;
        setDragging(false);
      }}
      onDrop={(e) => {
        if (!e.dataTransfer.files?.length) return;
        e.preventDefault();
        setDragging(false);
        void handleUpload(Array.from(e.dataTransfer.files));
      }}
    >
      {/* 页头：统计 + 上传 */}
      <div className="flex shrink-0 flex-wrap items-center gap-6 border-b border-[var(--color-line)] bg-[var(--color-surface)] px-5 py-3.5">
        <Metric label="全部" value={stats?.total ?? 0} />
        <Metric label="进行中" value={stats?.active ?? 0} tone="var(--color-info)" />
        <Metric
          label="失败"
          value={stats?.byStatus?.failed ?? 0}
          tone={stats?.byStatus?.failed ? "var(--color-danger)" : undefined}
        />
        <Metric label="总体积" text={formatBytes(stats?.totalBytes ?? 0)} />

        <button
          onClick={() => setUploadOpen(true)}
          className="ml-auto flex items-center gap-1.5 rounded-[var(--radius-md)] bg-[var(--color-accent)] px-3 py-1.5 text-[13px] font-medium text-[var(--color-accent-fg)] transition-colors duration-[var(--dur-fast)] hover:bg-[var(--color-accent-hover)]"
        >
          <Upload className="h-3.5 w-3.5" aria-hidden />
          上传
        </button>
      </div>

      {/* 工具栏：搜索 + 状态 + 格式 + 排序 */}
      <div className="flex shrink-0 flex-wrap items-center gap-2 border-b border-[var(--color-line)] px-5 py-2.5">
        <div className="relative">
          <Search
            className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-[var(--color-ink-subtle)]"
            aria-hidden
          />
          <input
            type="search"
            placeholder="搜索文件名…"
            value={query}
            onChange={(e) => setFilter("q", e.target.value)}
            className="w-56 rounded-[var(--radius-md)] border border-[var(--color-line-control)] bg-[var(--color-surface)] py-1.5 pl-8 pr-2 text-[12.5px] text-[var(--color-ink)] placeholder:text-[var(--color-ink-subtle)] focus:border-[var(--color-accent)] focus:outline-none"
          />
        </div>

        <StatusChips
          value={statusFilter}
          counts={stats?.byStatus}
          onChange={(v) => setFilter("status", v)}
        />
        <FormatPicker
          value={formatFilter}
          formats={stats?.byFormat ?? {}}
          onChange={(v) => setFilter("format", v)}
        />

        <span className="ml-auto flex items-center gap-1">
          <ArrowUpDown className="h-3 w-3 text-[var(--color-ink-subtle)]" aria-hidden />
          {(["time", "size", "name"] as const).map((key) => (
            <button
              key={key}
              onClick={() => setSortBy(key)}
              aria-pressed={sortBy === key}
              className={cn(
                "rounded-[var(--radius-sm)] px-2 py-1 text-[12px] transition-colors",
                sortBy === key
                  ? "bg-[var(--color-accent-wash)] text-[var(--color-accent)]"
                  : "text-[var(--color-ink-muted)] hover:bg-[var(--color-surface-hover)]",
              )}
            >
              {key === "time" ? "时间" : key === "size" ? "体积" : "名称"}
            </button>
          ))}
          <button
            onClick={() => void filesQuery.refetch()}
            aria-label="刷新"
            title="刷新"
            className="rounded-[var(--radius-md)] p-1.5 text-[var(--color-ink-subtle)] transition-colors hover:bg-[var(--color-surface-hover)] hover:text-[var(--color-ink)]"
          >
            <RefreshCw
              className={cn("h-3.5 w-3.5", filesQuery.isFetching && "animate-spin")}
              aria-hidden
            />
          </button>
        </span>
      </div>

      {/* 表格 */}
      <div className="min-h-0 flex-1 overflow-auto">
        {sorted.length === 0 && !filesQuery.isLoading ? (
          <EmptyState
            hasFilter={Boolean(statusFilter || formatFilter || query)}
            onClear={() => setSearchParams(new URLSearchParams())}
            onUpload={() => setUploadOpen(true)}
          />
        ) : (
          <table className="w-full border-collapse text-left">
            <thead className="sticky top-0 z-10 bg-[var(--color-surface)]">
              <tr className="border-b border-[var(--color-line-strong)]">
                <th className="w-9 px-3 py-2">
                  <button
                    onClick={toggleAll}
                    aria-label={allSelected ? "取消全选" : "全选"}
                    className="flex h-6 w-6 items-center justify-center text-[var(--color-ink-subtle)] hover:text-[var(--color-ink)]"
                  >
                    {allSelected ? (
                      <CheckSquare className="h-3.5 w-3.5" aria-hidden />
                    ) : (
                      <Square className="h-3.5 w-3.5" aria-hidden />
                    )}
                  </button>
                </th>
                <th className="th px-3 py-2">文件名</th>
                <th className="th px-3 py-2">状态</th>
                <th className="th px-3 py-2">格式</th>
                <th className="th px-3 py-2 text-right">体积</th>
                <th className="th px-3 py-2">时间</th>
                <th className="w-28 px-3 py-2" />
              </tr>
            </thead>
            <tbody>
              {sorted.map((item) => (
                <FileRow
                  key={item.jobId}
                  item={item}
                  selected={selected.has(item.jobId)}
                  onToggle={() => toggle(item.jobId)}
                  onOpen={() => navigate(`/jobs/${item.jobId}`)}
                  onDetail={() => setDetail(item)}
                  onReparse={() =>
                    void act(async () => {
                      const job = await reparseDocument(item.jobId);
                      toast.success("已重新提交解析", {
                        description: `新任务 ${job.jobId.slice(0, 8)}，原任务结果保留`,
                      });
                    })
                  }
                  onCancel={() =>
                    void act(async () => {
                      await cancelJob(item.jobId);
                      toast.success("已取消");
                    })
                  }
                  onDelete={() =>
                    void act(async () => {
                      await deleteDocument(item.jobId);
                      toast.success("已删除", { description: "任务行、原文与结果一并移除" });
                    })
                  }
                />
              ))}
            </tbody>
          </table>
        )}
        {filesQuery.hasNextPage && (
          <div className="flex justify-center py-4">
            <button
              onClick={() => void filesQuery.fetchNextPage()}
              className="rounded-[var(--radius-md)] border border-[var(--color-line-control)] px-3 py-1.5 text-[12.5px] text-[var(--color-ink-muted)] hover:border-[var(--color-ink-subtle)] hover:text-[var(--color-ink)]"
            >
              加载更多
            </button>
          </div>
        )}
      </div>

      {/* 批量操作条：只在有选中时出现。 */}
      <AnimatePresence>
        {selected.size > 0 && (
          <motion.div
            initial={tier === "static" ? false : { opacity: 0, y: 12 }}
            animate={{ opacity: 1, y: 0 }}
            exit={tier === "static" ? { opacity: 0 } : { opacity: 0, y: 12 }}
            transition={{ duration: 0.16 }}
            className="absolute bottom-5 left-1/2 z-20 flex -translate-x-1/2 items-center gap-2 rounded-[var(--radius-pill)] border border-[var(--color-line-strong)] bg-[var(--color-surface)] px-4 py-2.5 shadow-[var(--shadow-lg)]"
          >
            <span className="text-[12.5px] text-[var(--color-ink-muted)]">
              已选 <b className="tnum text-[var(--color-ink)]">{selected.size}</b> 个
            </span>
            <span className="h-4 w-px bg-[var(--color-line)]" />
            <button
              onClick={() => void doBatchReparse()}
              className="flex items-center gap-1.5 rounded-[var(--radius-md)] px-2 py-1 text-[12.5px] text-[var(--color-ink-muted)] transition-colors hover:bg-[var(--color-surface-hover)] hover:text-[var(--color-ink)]"
            >
              <RefreshCw className="h-3.5 w-3.5" aria-hidden />
              重解析
            </button>
            <button
              onClick={() => void doBatchDelete()}
              className="flex items-center gap-1.5 rounded-[var(--radius-md)] px-2 py-1 text-[12.5px] text-[var(--color-danger)] transition-colors hover:bg-[var(--color-danger)]/10"
            >
              <Trash2 className="h-3.5 w-3.5" aria-hidden />
              删除
            </button>
            <button
              onClick={() => setSelected(new Set())}
              aria-label="清空选择"
              className="ml-1 text-[var(--color-ink-subtle)] hover:text-[var(--color-ink)]"
            >
              <X className="h-3.5 w-3.5" />
            </button>
          </motion.div>
        )}
      </AnimatePresence>

      {/* 拖拽热区蒙层。不用 backdrop-filter（整屏模糊在软件合成下很贵）。 */}
      {dragging && (
        <div className="pointer-events-none absolute inset-0 z-30 flex items-center justify-center bg-[var(--color-canvas)]/85">
          <div className="rounded-[var(--radius-xl)] border border-[var(--color-line-strong)] bg-[var(--color-surface)] px-8 py-6 text-center shadow-[var(--shadow-lg)]">
            <Upload className="mx-auto mb-2 h-6 w-6 text-[var(--color-accent)]" aria-hidden />
            <p className="text-[14px] font-medium">松手即上传</p>
            <p className="mt-1 text-[12px] text-[var(--color-ink-subtle)]">
              支持 PDF、Word、Excel、PPT、Markdown、TXT……
            </p>
          </div>
        </div>
      )}

      <Sheet open={uploadOpen} onClose={() => setUploadOpen(false)} title="上传解析">
        <UploadDropzone
          onFiles={(files, plugin) => void handleUpload(files, plugin)}
          busy={false}
          variant="panel"
        />
      </Sheet>

      <Sheet
        open={detail !== null}
        onClose={() => setDetail(null)}
        title={detail?.fileName ?? "详情"}
      >
        {detail && <FileDetail item={detail} onOpen={() => navigate(`/jobs/${detail.jobId}`)} />}
      </Sheet>
    </div>
  );
}

/** 页头指标。数值滚动交给 number-flow（默认尊重动效偏好、页面不可见时暂停）。 */
function Metric({
  label,
  value,
  text,
  tone,
}: {
  label: string;
  value?: number;
  text?: string;
  tone?: string;
}) {
  return (
    <div className="flex flex-col">
      <span className="text-[var(--text-meta)] text-[var(--color-ink-subtle)]">{label}</span>
      <span
        className="text-[var(--text-figure)] tnum"
        style={{ color: tone ?? "var(--color-ink)" }}
      >
        {text ?? <NumberFlow value={value ?? 0} />}
      </span>
    </div>
  );
}

function StatusChips({
  value,
  counts,
  onChange,
}: {
  value: string;
  counts?: Record<string, number>;
  onChange: (v: string) => void;
}) {
  const options = [
    { key: "", label: "全部", count: undefined },
    { key: "running", label: "进行中", count: counts?.running },
    { key: "failed", label: "失败", count: counts?.failed },
    { key: "succeeded", label: "已完成", count: counts?.succeeded },
  ] as const;
  return (
    <div className="flex items-center gap-1">
      {options.map((option) => {
        const active = value === option.key;
        return (
          <button
            key={option.key || "all"}
            onClick={() => onChange(option.key)}
            aria-pressed={active}
            className={cn(
              "flex items-center gap-1 rounded-[var(--radius-pill)] px-2.5 py-1 text-[12px] transition-colors duration-[var(--dur-fast)]",
              active
                ? "bg-[var(--color-accent)] text-[var(--color-accent-fg)]"
                : "text-[var(--color-ink-muted)] hover:bg-[var(--color-surface-hover)] hover:text-[var(--color-ink)]",
            )}
          >
            {option.label}
            {typeof option.count === "number" && option.count > 0 && (
              <span
                className={cn(
                  "tnum rounded-full px-1 text-[10px]",
                  active ? "bg-white/20" : "bg-[var(--color-surface-raised)]",
                )}
              >
                {option.count}
              </span>
            )}
          </button>
        );
      })}
    </div>
  );
}

function FormatPicker({
  value,
  formats,
  onChange,
}: {
  value: string;
  formats: Record<string, number>;
  onChange: (v: string) => void;
}) {
  const keys = Object.keys(formats).sort();
  if (keys.length === 0) return null;
  return (
    <div className="flex items-center gap-1">
      {keys.map((key) => {
        const active = value === key;
        return (
          <button
            key={key}
            onClick={() => onChange(active ? "" : key)}
            aria-pressed={active}
            className={cn(
              "rounded-[var(--radius-sm)] px-2 py-1 font-mono text-[11px] uppercase transition-colors duration-[var(--dur-fast)]",
              active
                ? "bg-[var(--color-accent)] text-[var(--color-accent-fg)]"
                : "text-[var(--color-ink-muted)] hover:bg-[var(--color-surface-hover)]",
            )}
          >
            {key}
          </button>
        );
      })}
    </div>
  );
}

function FileRow({
  item,
  selected,
  onToggle,
  onOpen,
  onDetail,
  onReparse,
  onCancel,
  onDelete,
}: {
  item: UiJobSummary;
  selected: boolean;
  onToggle: () => void;
  onOpen: () => void;
  onDetail: () => void;
  onReparse: () => void;
  onCancel: () => void;
  onDelete: () => void;
}) {
  const meta = statusMeta(item.status);
  const active = item.status === "running" || item.status === "notStarted";
  const failed = item.status === "failed";

  return (
    <tr
      className={cn(
        "group h-[var(--density-row)] border-b border-[var(--color-line)] transition-colors duration-[var(--dur-fast)]",
        selected ? "bg-[var(--color-surface-raised)]" : "hover:bg-[var(--color-surface-hover)]",
      )}
    >
      <td className="px-3">
        <button
          onClick={onToggle}
          aria-label={selected ? "取消选择" : "选择"}
          className={cn(
            "flex h-6 w-6 items-center justify-center transition-colors",
            selected
              ? "text-[var(--color-accent)]"
              : "text-[var(--color-ink-subtle)]",
          )}
        >
          {selected ? (
            <CheckSquare className="h-3.5 w-3.5" aria-hidden />
          ) : (
            <Square className="h-3.5 w-3.5" aria-hidden />
          )}
        </button>
      </td>
      <td className="px-3">
        <button onClick={onOpen} className="flex min-h-6 min-w-0 items-center gap-1.5 text-left text-[13px]">
          <FileText className="h-3.5 w-3.5 shrink-0 text-[var(--color-ink-subtle)]" aria-hidden />
          <span className="truncate text-[var(--color-ink)]">{item.fileName}</span>
          {item.parentJobId && (
            <span
              title={`重解析自 ${item.parentJobId.slice(0, 8)}`}
              className="shrink-0 rounded bg-[var(--color-accent-wash)] px-1 font-mono text-[10px] text-[var(--color-accent)]"
            >
              v2
            </span>
          )}
        </button>
      </td>
      <td className="px-3">
        <StatusBadge meta={meta} active={active} failed={failed} />
      </td>
      <td className="px-3 font-mono text-[11px] uppercase text-[var(--color-ink-subtle)]">
        {item.format}
      </td>
      <td className="tnum px-3 text-right text-[13px] text-[var(--color-ink-muted)]">
        {formatBytes(item.inputBytes)}
      </td>
      <td className="tnum px-3 text-[var(--text-meta)] text-[var(--color-ink-subtle)]">
        {formatTime(item.createdAt)}
      </td>
      <td className="px-3">
        <div className="flex items-center justify-end gap-1">
          {active ? (
            <button
              onClick={onCancel}
              aria-label="取消"
              title="取消"
              className="flex min-h-6 min-w-6 items-center justify-center rounded p-1 text-[var(--color-ink-subtle)] transition-colors duration-[var(--dur-fast)] hover:bg-[var(--color-surface-hover)] hover:text-[var(--color-warn)]"
            >
              <Ban className="h-3.5 w-3.5" />
            </button>
          ) : (
            <button
              onClick={onReparse}
              aria-label="重解析"
              title="重解析"
              className="flex min-h-6 min-w-6 items-center justify-center rounded p-1 text-[var(--color-ink-subtle)] transition-colors duration-[var(--dur-fast)] hover:bg-[var(--color-surface-hover)] hover:text-[var(--color-accent)]"
            >
              <RefreshCw className="h-3.5 w-3.5" />
            </button>
          )}
          <button
            onClick={onDetail}
            aria-label="详情"
            title="详情"
            className="flex min-h-6 min-w-6 items-center justify-center rounded p-1 text-[var(--color-ink-subtle)] transition-colors duration-[var(--dur-fast)] hover:bg-[var(--color-surface-hover)] hover:text-[var(--color-ink)]"
          >
            <Eye className="h-3.5 w-3.5" />
          </button>
          <button
            onClick={onDelete}
            aria-label="删除"
            title="删除"
            className="flex min-h-6 min-w-6 items-center justify-center rounded p-1 text-[var(--color-ink-subtle)] transition-colors duration-[var(--dur-fast)] hover:bg-[var(--color-danger)]/15 hover:text-[var(--color-danger)]"
          >
            <Trash2 className="h-3.5 w-3.5" />
          </button>
        </div>
      </td>
    </tr>
  );
}

/**
 * 状态徽标。
 *
 * 状态色与质量色共享绿/黄/红——同屏时必须靠**形状**区分：进行中带脉动点，
 * 失败带三角图标，完成只有色点。
 */
function StatusBadge({
  meta,
  active,
  failed,
}: {
  meta: { label: string; tone: string };
  active: boolean;
  failed: boolean;
}) {
  return (
    <span className="flex items-center gap-1.5 text-[12px]">
      <span
        className={cn("inline-flex h-2 w-2 rounded-full", active && "animate-pulse")}
        style={{ background: meta.tone }}
      />
      <span style={{ color: meta.tone }}>{meta.label}</span>
      {failed && <AlertTriangle className="h-3 w-3 text-[var(--color-danger)]" aria-hidden />}
    </span>
  );
}

function EmptyState({
  hasFilter,
  onClear,
  onUpload,
}: {
  hasFilter: boolean;
  onClear: () => void;
  onUpload: () => void;
}) {
  if (hasFilter) {
    return (
      <div className="flex h-full flex-col items-center justify-center gap-3 px-6 text-center">
        <Search className="h-8 w-8 text-[var(--color-ink-subtle)]" aria-hidden />
        <p className="text-[14px] font-medium">没有匹配的文件</p>
        <button
          onClick={onClear}
          className="rounded-[var(--radius-md)] border border-[var(--color-line-control)] px-3 py-1.5 text-[12.5px] text-[var(--color-ink-muted)] hover:border-[var(--color-ink-subtle)] hover:text-[var(--color-ink)]"
        >
          清除筛选
        </button>
      </div>
    );
  }
  return (
    <div className="flex h-full flex-col items-center justify-center gap-4 px-6 text-center">
      <Upload className="h-10 w-10 text-[var(--color-ink-subtle)]" aria-hidden />
      <div>
        <p className="text-[15px] font-medium">还没有解析过任何文件</p>
        <p className="mt-1 text-[12.5px] text-[var(--color-ink-subtle)]">
          拖一个文件到窗口里，或点下面的按钮
        </p>
      </div>
      <button
        onClick={onUpload}
        className="flex items-center gap-1.5 rounded-[var(--radius-md)] bg-[var(--color-accent)] px-3.5 py-2 text-[13px] font-medium text-[var(--color-accent-fg)] hover:bg-[var(--color-accent-hover)]"
      >
        <Upload className="h-3.5 w-3.5" aria-hidden />
        选择文件
      </button>
    </div>
  );
}

function FileDetail({ item, onOpen }: { item: UiJobSummary; onOpen: () => void }) {
  const meta = statusMeta(item.status);
  return (
    <div className="space-y-4">
      <div className="flex items-center gap-2">
        <StatusBadge
          meta={meta}
          active={item.status === "running" || item.status === "notStarted"}
          failed={item.status === "failed"}
        />
        <span className="font-mono text-[11px] uppercase text-[var(--color-ink-subtle)]">
          {item.format}
        </span>
      </div>
      <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-2 text-[12.5px]">
        <dt className="text-[var(--color-ink-subtle)]">任务 ID</dt>
        <dd className="font-mono text-[11px] text-[var(--color-ink-muted)]">{item.jobId}</dd>
        <dt className="text-[var(--color-ink-subtle)]">体积</dt>
        <dd className="tnum">{formatBytes(item.inputBytes)}</dd>
        <dt className="text-[var(--color-ink-subtle)]">创建</dt>
        <dd className="tnum">{formatTime(item.createdAt)}</dd>
        {item.parentJobId && (
          <>
            <dt className="text-[var(--color-ink-subtle)]">重解析自</dt>
            <dd className="font-mono text-[11px]">{item.parentJobId.slice(0, 12)}</dd>
          </>
        )}
        <dt className="text-[var(--color-ink-subtle)]">原文留存</dt>
        <dd>{item.retainSource ? "已保留（可对照 / 可重解析）" : "未保留"}</dd>
      </dl>
      <button
        onClick={onOpen}
        className="flex w-full items-center justify-center gap-1.5 rounded-[var(--radius-md)] bg-[var(--color-accent)] px-3 py-2 text-[13px] font-medium text-[var(--color-accent-fg)] hover:bg-[var(--color-accent-hover)]"
      >
        <Eye className="h-3.5 w-3.5" aria-hidden />
        打开审阅
      </button>
    </div>
  );
}
