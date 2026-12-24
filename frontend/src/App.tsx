import { useCallback, useEffect, useMemo, useState } from "react";
import { AnimatePresence, motion } from "motion/react";
import {
  fetchJob,
  fetchResult,
  uploadDocument,
  type JobProgress,
  type ParseResult,
} from "@/api";
import { subscribeToJob } from "@/sse";
import { TopBar } from "@/components/TopBar";
import { DocumentViewport } from "@/components/DocumentViewport";
import { InspectorPanel, type BlockFilter } from "@/components/InspectorPanel";
import { BlockDetailBar } from "@/components/BlockDetailBar";
import { CommandPalette } from "@/components/CommandPalette";
import { UploadDropzone } from "@/components/UploadDropzone";
import { JobConsole } from "@/components/JobConsole";
import { Toaster, type Toast } from "@/components/Toaster";
import { EASE_OUT } from "@/lib/utils";

export type JobStatus =
  | "idle"
  | "loading"
  | "running"
  | "succeeded"
  | "failed"
  | "canceled";

/** 服务端任务状态 → 界面状态。notStarted 归到 loading（界面还没拿到终态）。 */
function mapJobStatus(status: string): JobStatus {
  if (status === "notStarted") return "loading";
  if (
    status === "running" ||
    status === "succeeded" ||
    status === "failed" ||
    status === "canceled"
  ) {
    return status;
  }
  return "loading";
}

export interface UiState {
  jobId: string;
  status: JobStatus;
  result: ParseResult | null;
  error: string | null;
  selectedIndex: number | null;
  hoveredIndex: number | null;
  /** 已渲染的页面视口（pdf.js 加载后填充）。 */
  viewportReady: boolean;
  /** 进度/耗时快照：SSE 事件与轮询端点共用同一份字段（ADR-011）。 */
  progress: JobProgress | null;
}

export function App() {
  const [state, setState] = useState<UiState>({
    jobId: "",
    status: "idle",
    result: null,
    error: null,
    selectedIndex: null,
    hoveredIndex: null,
    viewportReady: false,
    progress: null,
  });
  const [paletteOpen, setPaletteOpen] = useState(false);
  const [sourceVisible, setSourceVisible] = useState(true);
  /** 任务台是否展开。默认展开——这是操作台的主要入口，不是附属功能。 */
  const [consoleOpen, setConsoleOpen] = useState(true);
  const [toasts, setToasts] = useState<Toast[]>([]);
  const [filter, setFilter] = useState<BlockFilter>({
    text: true,
    table: true,
    image: true,
  });

  /** 弹一条全局提示。 */
  const notify = useCallback((message: string, tone: "info" | "error" = "info") => {
    const id = Date.now() + Math.random();
    setToasts((prev) => [...prev, { id, message, tone }]);
    setTimeout(() => {
      setToasts((prev) => prev.filter((t) => t.id !== id));
    }, 4000);
  }, []);

  const dismissToast = useCallback((id: number) => {
    setToasts((prev) => prev.filter((t) => t.id !== id));
  }, []);

  const loadJob = useCallback(async (jobId: string) => {
    const trimmed = jobId.trim();
    if (!trimmed) return;
    setState((s) => ({
      ...s,
      jobId: trimmed,
      status: "loading",
      error: null,
      result: null,
      selectedIndex: null,
      // 进度快照也清：上一个任务的耗时闪在新任务上是假信息。
      progress: null,
    }));

    try {
      const job = await fetchJob(trimmed);
      if (job.status === "succeeded") {
        const full = await fetchResult(trimmed);
        setState((s) => ({
          ...s,
          status: "succeeded",
          result: full.result ?? job.result ?? null,
          progress: full.progress ?? job.progress ?? null,
        }));
        return;
      }
      if (job.status === "failed" || job.status === "canceled") {
        setState((s) => ({
          ...s,
          status: mapJobStatus(job.status),
          error: job.error?.message ?? `任务 ${job.status}`,
        }));
        return;
      }
      // 未终态：订阅进度流。
      setState((s) => ({ ...s, status: "running" }));
      subscribeToJob({
        jobId: trimmed,
        onEvent: (evt) => {
          setState((s) => ({
            ...s,
            status: mapJobStatus(evt.status),
            progress: evt.progress ?? s.progress,
          }));
        },
        onTerminal: async () => {
          try {
            const full = await fetchResult(trimmed);
            setState((s) => ({
              ...s,
              status: "succeeded",
              result: full.result ?? null,
              progress: full.progress ?? s.progress,
            }));
          } catch (err) {
            setState((s) => ({
              ...s,
              status: "failed",
              error: err instanceof Error ? err.message : String(err),
            }));
          }
        },
        onError: (msg) => setState((s) => ({ ...s, error: msg })),
      });
    } catch (err) {
      setState((s) => ({
        ...s,
        status: "failed",
        error: err instanceof Error ? err.message : String(err),
      }));
    }
  }, []);

  /**
   * 上传 → 解析 → 铺开。
   *
   * 一次请求就够：服务端同步等结果（等待窗内），拿到就直接铺对照视图。
   * 超过等待窗返回 202 + jobId，那边订阅进度流。
   */
  const handleUpload = useCallback(
    async (file: File) => {
      // 换文件重解析：旧任务的进度快照不能带过来。
      setState((s) => ({ ...s, status: "running", error: null, progress: null }));
      try {
        const job = await uploadDocument(file);
        if (job.status === "succeeded") {
          const full = await fetchResult(job.jobId);
          setState((s) => ({
            ...s,
            jobId: job.jobId,
            status: "succeeded",
            result: full.result ?? job.result ?? null,
            selectedIndex: null,
            progress: full.progress ?? job.progress ?? null,
          }));
          return;
        }
        // 202：还在跑，订阅进度。
        setState((s) => ({ ...s, jobId: job.jobId, status: "running" }));
        subscribeToJob({
          jobId: job.jobId,
          onEvent: (evt) => {
            setState((s) => ({ ...s, status: mapJobStatus(evt.status) }));
          },
          onTerminal: async () => {
            try {
              const full = await fetchResult(job.jobId);
              setState((s) => ({
                ...s,
                status: "succeeded",
                result: full.result ?? null,
                progress: full.progress ?? s.progress,
              }));
            } catch (err) {
              setState((s) => ({
                ...s,
                status: "failed",
                error: err instanceof Error ? err.message : String(err),
              }));
            }
          },
          onError: (msg) => setState((s) => ({ ...s, error: msg })),
        });
      } catch (err) {
        setState((s) => ({
          ...s,
          status: "failed",
          error: err instanceof Error ? err.message : String(err),
        }));
      }
    },
    [],
  );

  // 历史任务条发来的「载入某个任务」。
  useEffect(() => {
    const onLoad = (e: Event) => {
      const jobId = (e as CustomEvent<string>).detail;
      if (jobId) void loadJob(jobId);
    };
    window.addEventListener("pumice:load-job", onLoad);
    return () => window.removeEventListener("pumice:load-job", onLoad);
  }, [loadJob]);

  const selectBlock = useCallback((index: number | null) => {
    setState((s) => ({ ...s, selectedIndex: index }));
  }, []);

  const hoverBlock = useCallback((index: number | null) => {
    setState((s) => ({ ...s, hoveredIndex: index }));
  }, []);

  // 键盘导航：j/k 切换块。
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const tag = (e.target as HTMLElement)?.tagName;
      if (tag === "INPUT" || tag === "TEXTAREA") return;
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setPaletteOpen((v) => !v);
        return;
      }
      const blocks = state.result?.content ?? [];
      if (!blocks.length) return;
      if (e.key === "j" || e.key === "k") {
        e.preventDefault();
        const dir = e.key === "j" ? 1 : -1;
        setState((s) => {
          const current = s.selectedIndex ?? (dir > 0 ? -1 : blocks.length);
          const next = Math.min(blocks.length - 1, Math.max(0, current + dir));
          return { ...s, selectedIndex: next };
        });
      }
      if (e.key === "Escape") {
        setState((s) => ({ ...s, selectedIndex: null }));
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [state.result]);

  const blocks = state.result?.content ?? [];
  const selectedBlock = useMemo(
    () => (state.selectedIndex != null ? blocks[state.selectedIndex] : undefined),
    [blocks, state.selectedIndex],
  );

  const hasResult = state.result !== null;

  return (
    <div className="relative z-1 flex h-full flex-col">
      <TopBar
        status={state.status}
        error={state.error}
        sourceVisible={sourceVisible}
        consoleOpen={consoleOpen}
        onToggleSource={() => setSourceVisible((v) => !v)}
        onToggleConsole={() => setConsoleOpen((v) => !v)}
        onOpenPalette={() => setPaletteOpen(true)}
        onNewUpload={() => {
          setState({
            jobId: "",
            status: "idle",
            result: null,
            error: null,
            selectedIndex: null,
            hoveredIndex: null,
            viewportReady: false,
            progress: null,
          });
        }}
      />

      <main className="flex min-h-0 flex-1">
        {/*
          任务台侧栏：管理闭环的入口。

          为什么常驻在左边而不是收进菜单：操作员来这个界面的主要动作不是
          「看一次结果」，而是「有一批文件要解」——那是一连串的操作（选文件、
          提交、看哪些失败、重解析不满意的、删掉不要的）。收进菜单就等于
          把主路径藏起来了。
        */}
        <AnimatePresence initial={false}>
          {consoleOpen && (
            <motion.aside
              key="console"
              className="glass-raised flex w-[300px] shrink-0 flex-col border-r"
              initial={{ opacity: 0, x: -12 }}
              animate={{ opacity: 1, x: 0 }}
              exit={{ opacity: 0, x: -12 }}
              transition={{ duration: 0.22, ease: EASE_OUT }}
            >
              <JobConsole
                activeJobId={state.jobId || null}
                onOpenJob={(jobId) => void loadJob(jobId)}
                onRefresh={() => undefined}
                notify={notify}
              />
            </motion.aside>
          )}
        </AnimatePresence>

        <AnimatePresence initial={false}>
          {sourceVisible && (
            <motion.section
              key="viewport"
              className="min-w-0 flex-1 overflow-auto"
              initial={{ opacity: 0, x: -12 }}
              animate={{ opacity: 1, x: 0 }}
              exit={{ opacity: 0, x: -12 }}
              transition={{ duration: 0.22, ease: EASE_OUT }}
            >
              {hasResult ? (
                <DocumentViewport
                  jobId={state.jobId}
                  result={state.result}
                  selectedIndex={state.selectedIndex}
                  hoveredIndex={state.hoveredIndex}
                  filter={filter}
                  onSelect={selectBlock}
                  onHover={hoverBlock}
                  onReady={() => setState((s) => ({ ...s, viewportReady: true }))}
                />
              ) : (
                <UploadDropzone
                  onFile={handleUpload}
                  busy={state.status === "running" || state.status === "loading"}
                />
              )}
            </motion.section>
          )}
        </AnimatePresence>

        <InspectorPanel
          result={state.result}
          progress={state.progress}
          selectedIndex={state.selectedIndex}
          hoveredIndex={state.hoveredIndex}
          filter={filter}
          onFilterChange={setFilter}
          onSelect={selectBlock}
          onHover={hoverBlock}
        />
      </main>

      <BlockDetailBar block={selectedBlock} index={state.selectedIndex} />

      <CommandPalette
        open={paletteOpen}
        onOpenChange={setPaletteOpen}
        blocks={blocks}
        onSelect={(i) => {
          selectBlock(i);
          setPaletteOpen(false);
        }}
      />

      <Toaster toasts={toasts} onDismiss={dismissToast} />
    </div>
  );
}
