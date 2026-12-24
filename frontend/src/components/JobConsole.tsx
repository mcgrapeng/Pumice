import { useCallback, useEffect, useRef, useState } from "react";
import {
  FolderOpen,
  Loader2,
  Upload,
  X,
} from "lucide-react";
import {
  deleteDocument,
  fetchJobs,
  reparseDocument,
  uploadDocuments,
  type UiJobSummary,
} from "@/api";
import { JobTable } from "./JobTable";
import { cn } from "@/lib/utils";

/**
 * 任务台 —— 操作台的管理入口。
 *
 * **它解决的窟窿**：原先上传完就没有「任务」这个概念了。只有一排
 * 十六进制 ID 的小圆角按钮，操作员能做的只有「看一眼刚才那一个」。而
 * 管理一个解析服务的日常动作是：
 *
 * 1. **批量解析** —— 一次给一批文件（一份合同、一堆发票），逐个看着
 *    哪些成功哪些失败；
 * 2. **重解析** —— 解析结果不对，换个引擎再解一遍，但要能看到「当时
 *    解析成什么样」；
 * 3. **删除** —— 扔掉不要的活，连同原文一起扔（原文是最敏感的数据）。
 *
 * 这三件事服务端都有对应端点（`/ui/api/jobs/batch`、`/reparse`、
 * `DELETE /jobs/{id}`），这里是它们的落点。
 */
export function JobConsole({
  activeJobId,
  onOpenJob,
  onRefresh,
  notify,
}: {
  /** 当前打开的任务 id。 */
  activeJobId: string | null;
  /** 打开某个任务的结果。 */
  onOpenJob: (jobId: string) => void;
  /** 批量提交后刷新任务列表。 */
  onRefresh: () => void;
  /** 把一批成功/失败的消息告诉用户（走全局提示）。 */
  notify: (message: string, tone?: "info" | "error") => void;
}) {
  const [jobs, setJobs] = useState<UiJobSummary[]>([]);
  const [loading, setLoading] = useState(true);
  const [busyJobIds, setBusyJobIds] = useState<Set<string>>(new Set());
  const [pending, setPending] = useState<File[]>([]);
  const [submitting, setSubmitting] = useState(false);
  const inputRef = useRef<HTMLInputElement>(null);

  const reload = useCallback(async () => {
    try {
      const list = await fetchJobs(50);
      setJobs(list.items);
    } catch {
      // 列表拉不到不阻断——主视图还在用，用户可以继续操作。
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void reload();
  }, [reload]);

  const pickFiles = useCallback((list: FileList | null) => {
    if (!list || !list.length) return;
    setPending((prev) => [...prev, ...Array.from(list)]);
  }, []);

  const submit = useCallback(async () => {
    if (!pending.length || submitting) return;
    setSubmitting(true);
    try {
      const result = await uploadDocuments(pending);
      setPending([]);
      const okCount = result.jobIds.length;
      const failCount = result.rejected.length;
      if (failCount === 0) {
        notify(`已提交 ${okCount} 个文件，正在解析`, "info");
      } else {
        const names = result.rejected.map((r) => r.fileName).join("、");
        notify(
          `${okCount} 个已提交，${failCount} 个被拒（${names}）`,
          "error",
        );
      }
      await reload();
      onRefresh();
    } catch (err) {
      notify(err instanceof Error ? err.message : String(err), "error");
    } finally {
      setSubmitting(false);
    }
  }, [pending, submitting, notify, reload, onRefresh]);

  const reparse = useCallback(
    async (jobId: string) => {
      setBusyJobIds((prev) => new Set(prev).add(jobId));
      try {
        const job = await reparseDocument(jobId);
        notify(`已重新提交解析（${job.jobId.slice(0, 8)}）`, "info");
        await reload();
        onRefresh();
      } catch (err) {
        notify(err instanceof Error ? err.message : String(err), "error");
      } finally {
        setBusyJobIds((prev) => {
          const next = new Set(prev);
          next.delete(jobId);
          return next;
        });
      }
    },
    [notify, reload, onRefresh],
  );

  const remove = useCallback(
    async (jobId: string) => {
      setBusyJobIds((prev) => new Set(prev).add(jobId));
      try {
        await deleteDocument(jobId);
        notify("任务已删除", "info");
        await reload();
        onRefresh();
      } catch (err) {
        notify(err instanceof Error ? err.message : String(err), "error");
      } finally {
        setBusyJobIds((prev) => {
          const next = new Set(prev);
          next.delete(jobId);
          return next;
        });
      }
    },
    [notify, reload, onRefresh],
  );

  return (
    <div className="flex h-full flex-col">
      {/* 批量投放区 */}
      <div
        className="shrink-0 border-b p-3"
        onDragOver={(e) => e.preventDefault()}
        onDrop={(e) => {
          e.preventDefault();
          pickFiles(e.dataTransfer.files);
        }}
      >
        <div className="flex items-center gap-2">
          <button
            onClick={() => inputRef.current?.click()}
            className="flex items-center gap-1.5 rounded-lg border border-[var(--color-border)] px-2.5 py-1.5 text-[12px] text-[var(--color-fg-muted)] transition-colors hover:border-[var(--color-primary)] hover:text-[var(--color-primary)]"
          >
            <FolderOpen className="h-3.5 w-3.5" />
            选择文件
          </button>
          <button
            onClick={() => inputRef.current?.click()}
            className="flex items-center gap-1.5 rounded-lg border border-[var(--color-border)] px-2.5 py-1.5 text-[12px] text-[var(--color-fg-muted)] transition-colors hover:border-[var(--color-primary)] hover:text-[var(--color-primary)]"
          >
            <Upload className="h-3.5 w-3.5" />
            可多选
          </button>
          <input
            ref={inputRef}
            type="file"
            multiple
            className="hidden"
            onChange={(e) => {
              pickFiles(e.target.files);
              e.target.value = "";
            }}
          />
          {pending.length > 0 && (
            <button
              onClick={() => void submit()}
              disabled={submitting}
              className={cn(
                "ml-auto flex items-center gap-1.5 rounded-lg px-2.5 py-1.5 text-[12px] font-medium text-white transition-opacity",
                submitting ? "opacity-60" : "hover:opacity-90",
              )}
              style={{ background: "var(--color-primary)" }}
            >
              {submitting ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <Upload className="h-3.5 w-3.5" />
              )}
              解析 {pending.length} 个文件
            </button>
          )}
        </div>

        {pending.length > 0 && (
          <ul className="mt-2 flex flex-wrap gap-1.5">
            {pending.map((file, i) => (
              <li
                key={`${file.name}-${i}`}
                className="flex items-center gap-1 rounded-full bg-[var(--color-surface-raised)] px-2 py-0.5 text-[11px] text-[var(--color-fg-muted)]"
              >
                {file.name}
                <button
                  onClick={() =>
                    setPending((prev) => prev.filter((_, idx) => idx !== i))
                  }
                  aria-label={`移除 ${file.name}`}
                  className="text-[var(--color-fg-subtle)] hover:text-[var(--color-poor)]"
                >
                  <X className="h-3 w-3" />
                </button>
              </li>
            ))}
          </ul>
        )}
      </div>

      {/* 任务列表 */}
      <div className="min-h-0 flex-1 overflow-auto">
        {loading ? (
          <div className="grid place-items-center py-8">
            <Loader2 className="h-4 w-4 animate-spin text-[var(--color-fg-subtle)]" />
          </div>
        ) : (
          <JobTable
            jobs={jobs}
            activeJobId={activeJobId}
            busyJobIds={busyJobIds}
            onOpen={onOpenJob}
            onReparse={(id) => void reparse(id)}
            onDelete={(id) => void remove(id)}
          />
        )}
      </div>
    </div>
  );
}
