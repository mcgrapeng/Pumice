import { create } from "zustand";
import type { BlockFilter, JobProgress, ParseResult } from "@/api";
import type { DocumentViewportHandle } from "@/components/DocumentViewport";

/**
 * 审阅页（溯源台）的共享状态。
 *
 * **为什么用 zustand 而不是 Context**：三栏（原文 / 结果 / 详情）共享同一份
 * 选中态。Context 的消费组件在 value 变化时**全部**重渲染——点一个块，
 * 虚拟化的块列表、pdf.js 视口、详情栏一起重渲染。zustand 的选择器只重渲染
 * 读了变化字段的那一栏。
 *
 * **为什么不用 dockview 的 params**：那条通道要 `updateParameters` 手动推，
 * 且面板拿不到 setState。
 */

export type ResultTab = "blocks" | "outline" | "search" | "spectrum" | "process";

export interface ReviewState {
  jobId: string;
  result: ParseResult | null;
  progress: JobProgress | null;
  selectedIndex: number | null;
  hoveredIndex: number | null;
  filter: BlockFilter;
  tab: ResultTab;
  /** 当前可见页（0 基）。 */
  currentPage: number;
  /** 第三栏是否展开。 */
  detailOpen: boolean;

  /** 换任务时整体重置——上一个任务的选择态不该带过来。 */
  reset: (jobId: string) => void;
  setResult: (result: ParseResult | null) => void;
  setProgress: (progress: JobProgress | null) => void;
  setSelectedIndex: (index: number | null) => void;
  setHoveredIndex: (index: number | null) => void;
  setFilter: (filter: BlockFilter) => void;
  setTab: (tab: ResultTab) => void;
  setCurrentPage: (page: number) => void;
  setDetailOpen: (open: boolean) => void;
}

const ALL_FILTER: BlockFilter = { text: true, table: true, image: true };

export const useReviewStore = create<ReviewState>((set) => ({
  jobId: "",
  result: null,
  progress: null,
  selectedIndex: null,
  hoveredIndex: null,
  filter: ALL_FILTER,
  tab: "blocks",
  currentPage: 0,
  detailOpen: true,

  reset: (jobId) =>
    set({
      jobId,
      result: null,
      progress: null,
      selectedIndex: null,
      hoveredIndex: null,
      filter: ALL_FILTER,
      tab: "blocks",
      currentPage: 0,
      detailOpen: true,
    }),
  setResult: (result) => set({ result }),
  setProgress: (progress) => set({ progress }),
  setSelectedIndex: (selectedIndex) => set({ selectedIndex }),
  setHoveredIndex: (hoveredIndex) => set({ hoveredIndex }),
  setFilter: (filter) => set({ filter }),
  setTab: (tab) => set({ tab }),
  setCurrentPage: (currentPage) => set({ currentPage }),
  setDetailOpen: (detailOpen) => set({ detailOpen }),
}));

/**
 * 原文视口的命令式句柄（`jumpToPage`）。
 *
 * 不进 store：zustand 的 state 应该可序列化，函数与 DOM 引用放进去会让
 * devtools 与持久化都出问题。dockview 的面板要跳页（质量光谱、逐页网格），
 * 但偏移算法在 DocumentViewport 里——这里放一个模块级单例，SourcePanel 写、
 * 其他面板读。
 */
let viewportHandle: DocumentViewportHandle | null = null;

export const viewportRef = {
  get current() {
    return viewportHandle;
  },
  set current(handle: DocumentViewportHandle | null) {
    viewportHandle = handle;
  },
};

const EMPTY: ParseResult["content"] = [];

/** 块列表（`result.content`）的稳定引用——多栏都要读它。 */
export function useBlocks(): ParseResult["content"] {
  return useReviewStore((s) => s.result?.content ?? EMPTY);
}

/** 选中块。 */
export function useSelectedBlock() {
  const blocks = useBlocks();
  const index = useReviewStore((s) => s.selectedIndex);
  return index != null ? blocks[index] : undefined;
}
