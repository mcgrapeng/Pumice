import type { IDockviewPanelProps } from "dockview-react";
import { Activity, BookOpen, Gauge, Layers, Search } from "lucide-react";
import { BlockList } from "@/components/BlockList";
import { BlockDetailBar } from "@/components/BlockDetailBar";
import { QualitySpectrum } from "@/components/QualitySpectrum";
import { DocumentOutline, DocumentSearch } from "@/components/DocumentNav";
import { PageGrid, TierTimeline } from "@/components/PageGrid";
import { DocumentViewport } from "@/components/DocumentViewport";
import { cn } from "@/lib/utils";
import { useBlocks, useReviewStore, useSelectedBlock, viewportRef, type ResultTab } from "./review-store";

/**
 * dockview 的三个面板。
 *
 * 每个面板只读 store，不自己持 state——状态在 ReviewPage 里，面板按选择器
 * 重渲染（它们是 React portal）。
 */

const TABS: { id: ResultTab; label: string; icon: typeof Layers }[] = [
  { id: "blocks", label: "块", icon: Layers },
  { id: "outline", label: "目录", icon: BookOpen },
  { id: "search", label: "搜索", icon: Search },
  { id: "spectrum", label: "质量", icon: Gauge },
  { id: "process", label: "过程", icon: Activity },
];

const TYPE_LABEL: Record<string, string> = { text: "正文", table: "表格", image: "图片" };

export function SourcePanel(_props: IDockviewPanelProps) {
  const jobId = useReviewStore((s) => s.jobId);
  const result = useReviewStore((s) => s.result);
  const selectedIndex = useReviewStore((s) => s.selectedIndex);
  const hoveredIndex = useReviewStore((s) => s.hoveredIndex);
  const filter = useReviewStore((s) => s.filter);
  const setSelectedIndex = useReviewStore((s) => s.setSelectedIndex);
  const setHoveredIndex = useReviewStore((s) => s.setHoveredIndex);
  const setCurrentPage = useReviewStore((s) => s.setCurrentPage);

  return (
    <div className="h-full overflow-hidden bg-[var(--color-canvas-sunk)]">
      <DocumentViewport
        jobId={jobId}
        result={result}
        selectedIndex={selectedIndex}
        hoveredIndex={hoveredIndex}
        filter={filter}
        onSelect={setSelectedIndex}
        onHover={setHoveredIndex}
        onReady={() => undefined}
        onPageChange={setCurrentPage}
        handleRef={viewportRef}
      />
    </div>
  );
}

export function ResultPanel(_props: IDockviewPanelProps) {
  const result = useReviewStore((s) => s.result);
  const tab = useReviewStore((s) => s.tab);
  const filter = useReviewStore((s) => s.filter);
  const selectedIndex = useReviewStore((s) => s.selectedIndex);
  const hoveredIndex = useReviewStore((s) => s.hoveredIndex);
  const progress = useReviewStore((s) => s.progress);
  const currentPage = useReviewStore((s) => s.currentPage);
  const setTab = useReviewStore((s) => s.setTab);
  const setFilter = useReviewStore((s) => s.setFilter);
  const setSelectedIndex = useReviewStore((s) => s.setSelectedIndex);
  const setHoveredIndex = useReviewStore((s) => s.setHoveredIndex);
  const blocks = useBlocks();

  return (
    <div className="flex h-full flex-col bg-[var(--color-surface)]">
      {/*
        标签栏必须不换行：窄栏里「目录/搜索/质量/过程」+ 块类型过滤挤在一起
        会折成竖排（每字一行），读不出是什么。标签组 `shrink-0` + `nowrap`，
        放不下时整条横向滚动。
      */}
      <div className="flex shrink-0 items-center gap-0.5 overflow-x-auto border-b border-[var(--color-line)] px-2 py-1">
        {TABS.map(({ id, label, icon: Icon }) => (
          <button
            key={id}
            onClick={() => setTab(id)}
            aria-pressed={tab === id}
            className={cn(
              "flex shrink-0 items-center gap-1 whitespace-nowrap rounded-[var(--radius-sm)] px-2 py-1 text-[12px] transition-colors duration-[var(--dur-fast)]",
              tab === id
                ? "bg-[var(--color-accent-wash)] text-[var(--color-accent)]"
                : "text-[var(--color-ink-muted)] hover:bg-[var(--color-surface-hover)] hover:text-[var(--color-ink)]",
            )}
          >
            <Icon className="h-3 w-3" aria-hidden />
            {label}
          </button>
        ))}

        {/* 块类型过滤：只在「块」页有意义。 */}
        {tab === "blocks" && (
          <span className="ml-auto flex shrink-0 items-center gap-1 pl-2">
            {(["text", "table", "image"] as const).map((type) => (
              <button
                key={type}
                onClick={() => setFilter({ ...filter, [type]: !filter[type] })}
                aria-pressed={filter[type]}
                title={`${filter[type] ? "隐藏" : "显示"}${TYPE_LABEL[type]}`}
                className={cn(
                  "flex min-h-6 items-center whitespace-nowrap rounded-[var(--radius-sm)] px-1.5 py-1 text-[11px] transition-colors",
                  filter[type] ? "text-[var(--color-ink)]" : "text-[var(--color-ink-subtle)]",
                )}
              >
                {TYPE_LABEL[type]}
              </button>
            ))}
          </span>
        )}
      </div>

      <div className="min-h-0 flex-1">
        {tab === "blocks" && (
          <BlockList
            result={result}
            selectedIndex={selectedIndex}
            hoveredIndex={hoveredIndex}
            onSelect={setSelectedIndex}
            onHover={setHoveredIndex}
          />
        )}
        {tab === "outline" && (
          <div className="h-full overflow-auto p-2">
            <DocumentOutline
              result={result}
              selectedIndex={selectedIndex}
              onSelect={setSelectedIndex}
            />
          </div>
        )}
        {tab === "search" && (
          <div className="h-full overflow-auto p-2">
            <DocumentSearch result={result} onSelect={setSelectedIndex} />
          </div>
        )}
        {tab === "spectrum" && (
          <div className="h-full overflow-auto p-3">
            <QualitySpectrum
              result={result}
              selectedIndex={selectedIndex}
              onSelect={setSelectedIndex}
              onPageJump={(page) => viewportRef.current?.jumpToPage(page)}
            />
          </div>
        )}
        {tab === "process" && (
          <div className="h-full space-y-4 overflow-auto p-3">
            <PageGrid
              progress={progress}
              pageCount={blocks.length ? Math.max(...blocks.map((b) => b.page_number)) + 1 : null}
              activePage={currentPage}
              onJump={(page) => viewportRef.current?.jumpToPage(page)}
            />
            <TierTimeline progress={progress} />
          </div>
        )}
      </div>
    </div>
  );
}

export function DetailPanel(_props: IDockviewPanelProps) {
  const selectedBlock = useSelectedBlock();
  const selectedIndex = useReviewStore((s) => s.selectedIndex);

  return (
    <div className="h-full overflow-auto bg-[var(--color-canvas-sunk)]">
      <BlockDetailBar block={selectedBlock} index={selectedIndex} />
    </div>
  );
}

export const PANELS: Record<string, React.FunctionComponent<IDockviewPanelProps>> = {
  source: SourcePanel,
  result: ResultPanel,
  detail: DetailPanel,
};
