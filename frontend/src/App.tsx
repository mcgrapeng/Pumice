import { useCallback, useEffect, useMemo, useState } from "react";
import { AnimatePresence, motion } from "motion/react";
import { fetchJob, fetchResult, type ParseResult } from "@/api";
import { subscribeToJob } from "@/sse";
import { TopBar } from "@/components/TopBar";
import { DocumentViewport } from "@/components/DocumentViewport";
import { InspectorPanel, type BlockFilter } from "@/components/InspectorPanel";
import { BlockDetailBar } from "@/components/BlockDetailBar";
import { CommandPalette } from "@/components/CommandPalette";
import { ApiKeyDialog, hasApiKey } from "@/components/ApiKeyDialog";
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
  });
  const [paletteOpen, setPaletteOpen] = useState(false);
  const [apiKeyOpen, setApiKeyOpen] = useState(false);
  const [keySet, setKeySet] = useState(() => hasApiKey());
  const [sourceVisible, setSourceVisible] = useState(true);
  const [filter, setFilter] = useState<BlockFilter>({
    text: true,
    table: true,
    image: true,
  });

  const loadJob = useCallback(async (jobId: string) => {
    const trimmed = jobId.trim();
    if (!trimmed) return;
    // 没设 Key 就先弹设置——不然请求必然 401，用户看不到原因。
    if (!hasApiKey()) {
      setApiKeyOpen(true);
      return;
    }
    setState((s) => ({
      ...s,
      jobId: trimmed,
      status: "loading",
      error: null,
      result: null,
      selectedIndex: null,
    }));

    try {
      const job = await fetchJob(trimmed);
      if (job.status === "succeeded") {
        const full = await fetchResult(trimmed);
        setState((s) => ({
          ...s,
          status: "succeeded",
          result: full.result ?? job.result ?? null,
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
          setState((s) => ({ ...s, status: mapJobStatus(evt.status) }));
        },
        onTerminal: async () => {
          try {
            const full = await fetchResult(trimmed);
            setState((s) => ({
              ...s,
              status: "succeeded",
              result: full.result ?? null,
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

  return (
    <div className="relative z-1 flex h-full flex-col">
      <TopBar
        jobId={state.jobId}
        status={state.status}
        error={state.error}
        sourceVisible={sourceVisible}
        hasKey={keySet}
        onLoad={loadJob}
        onToggleSource={() => setSourceVisible((v) => !v)}
        onOpenPalette={() => setPaletteOpen(true)}
        onOpenApiKey={() => setApiKeyOpen(true)}
      />

      <main className="flex min-h-0 flex-1">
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
            </motion.section>
          )}
        </AnimatePresence>

        <InspectorPanel
          result={state.result}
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

      <ApiKeyDialog
        open={apiKeyOpen}
        onOpenChange={setApiKeyOpen}
        onSaved={() => {
          setKeySet(hasApiKey());
          // 设完 Key 就把当前输入的任务载入，不用再点一次。
          const pending = state.jobId.trim();
          if (pending && hasApiKey()) void loadJob(pending);
        }}
      />
    </div>
  );
}
