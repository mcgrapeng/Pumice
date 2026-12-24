import { useMemo, useState } from "react";
import { Gauge, Layers, ListTree, Sparkles } from "lucide-react";
import type { ContentBlock, JobProgress, ParseResult } from "@/api";
import { GroupEntrance, Panel } from "./primitives";
import { TabsContent, TabsIndicator, TabsList, TabsRoot, TabsTrigger } from "./ui/tabs";
import { QualitySpectrum } from "./QualitySpectrum";
import { StructureOverview } from "./StructureOverview";
import { BlockList } from "./BlockList";
import { BLOCK_COLORS, cn, formatGrade, GRADE_COLORS } from "@/lib/utils";
import { Ticker } from "./Ticker";
import { ProcessPanel } from "./ProcessPanel";

type Tab = "spectrum" | "structure" | "blocks" | "process";

const TABS: { id: Tab; label: string; icon: typeof Sparkles }[] = [
  { id: "spectrum", label: "质量光谱", icon: Sparkles },
  { id: "structure", label: "结构总览", icon: Layers },
  { id: "blocks", label: "块列表", icon: ListTree },
  { id: "process", label: "解析过程", icon: Gauge },
];

/** 块类型过滤。空集 = 不筛。 */
export type BlockFilter = Record<ContentBlock["type"], boolean>;

const ALL_ON: BlockFilter = { text: true, table: true, image: true };

export function InspectorPanel({
  result,
  progress,
  selectedIndex,
  hoveredIndex,
  filter,
  onFilterChange,
  onSelect,
  onHover,
}: {
  result: ParseResult | null;
  /** 进度/耗时遥测（来自 SSE 事件或 /timings），与解析结果分开。 */
  progress?: JobProgress | null;
  selectedIndex: number | null;
  hoveredIndex: number | null;
  filter: BlockFilter;
  onFilterChange: (filter: BlockFilter) => void;
  onSelect: (index: number | null) => void;
  onHover: (index: number | null) => void;
}) {
  const [tab, setTab] = useState<Tab>("spectrum");

  const toggleFilter = (type: ContentBlock["type"]) => {
    const next = { ...filter, [type]: !filter[type] };
    // 全关 = 全开，避免出现「什么都不显示」的死状态。
    onFilterChange(next.text || next.table || next.image ? next : ALL_ON);
  };

  const filtered = useMemo(() => {
    if (!result) return null;
    const types = (Object.keys(filter) as ContentBlock["type"][]).filter((t) => filter[t]);
    return {
      ...result,
      content: result.content.filter((b) => types.includes(b.type)),
    };
  }, [result, filter]);

  const stats = useMemo(() => {
    if (!result) return null;
    const pages = result.extra?.pumice__page_quality?.pages ?? [];
    const grades = pages.map((p) => formatGrade(p.grade));
    const worst = pages.length
      ? pages.reduce((acc, p) => {
          const g = formatGrade(p.grade);
          return GRADE_COLORS[g].hue < GRADE_COLORS[acc].hue ? g : acc;
        }, formatGrade(pages[0].grade))
      : "unspecified";
    return {
      pageCount: pages.length,
      blockCount: result.content.length,
      worst,
      degraded: result.diagnostics?.degraded ?? false,
      truncated: result.diagnostics?.truncated ?? false,
      primary: result.extra?.engine__primary ?? "—",
      gradeCounts: grades.reduce<Record<string, number>>((acc, g) => {
        acc[g] = (acc[g] ?? 0) + 1;
        return acc;
      }, {}),
    };
  }, [result]);

  const counts = useMemo(() => {
    const c: Record<string, number> = { text: 0, table: 0, image: 0 };
    result?.content.forEach((b) => {
      c[b.type] = (c[b.type] ?? 0) + 1;
    });
    return c;
  }, [result]);

  // 没有结果时，面板显示的每一项都是「0」或「没有报告」——纯噪音。
  // 空态下换成一份「解析完这里会看到什么」的引导。
  if (!result) {
    return (
      <aside className="glass-raised flex w-[400px] shrink-0 flex-col border-l">
        <div className="flex min-h-0 flex-1 flex-col items-center justify-center px-6 text-center">
          <p className="text-[13px] font-medium text-[var(--color-fg-muted)]">
            解析结果会在这里展开
          </p>
          <ul className="mt-4 space-y-2.5 text-left">
            {[
              ["质量光谱", "逐页的结构健康度——乱码率与四档等级"],
              ["结构总览", "文档的章节骨架，一眼看出层级对不对"],
              ["块列表", "逐块的内容，点一下左侧原文就跳过去"],
              ["解析过程", "分阶段耗时与降级链——慢在哪一段一眼可见"],
            ].map(([title, desc]) => (
              <li key={title} className="flex gap-2.5">
                <i className="mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full bg-[var(--color-primary)]" />
                <span className="text-[12px] leading-relaxed">
                  <span className="text-[var(--color-fg)]">{title}</span>
                  <span className="text-[var(--color-fg-subtle)]"> · {desc}</span>
                </span>
              </li>
            ))}
          </ul>
        </div>
      </aside>
    );
  }

  return (
    <aside className="glass-raised flex w-[400px] shrink-0 flex-col border-l">
      <TabsRoot value={tab} onValueChange={(v) => setTab(v as Tab)} className="flex min-h-0 flex-1 flex-col">
      {/* 视图切换：Base UI Tabs 负责键盘导航与 ARIA 关联 */}
      <TabsList className="relative shrink-0 gap-1 border-b p-2">
        {TABS.map(({ id, label, icon: Icon }) => (
          <TabsTrigger
            key={id}
            value={id}
            className={cn(
              "relative z-10 flex flex-1 items-center justify-center gap-1.5 rounded-lg px-2 py-1.5 text-[12px] transition-colors",
              "text-[var(--color-fg-muted)] hover:text-[var(--color-fg)]",
              "data-[active]:text-white",
            )}
          >
            <Icon className="relative h-3.5 w-3.5" />
            <span className="relative">{label}</span>
          </TabsTrigger>
        ))}
        {/* 选中态指示条：Base UI 自动定位，不用自己算 */}
        <TabsIndicator className="tabs-indicator" />
      </TabsList>

      {/* 类型过滤 chips：影响块列表与原文叠加层 */}
      <div className="flex shrink-0 items-center gap-1.5 border-b px-3 py-2">
        {(["text", "table", "image"] as const).map((type) => {
          const on = filter[type];
          const label = type === "text" ? "文本" : type === "table" ? "表格" : "图片";
          return (
            <button
              key={type}
              onClick={() => toggleFilter(type)}
              aria-pressed={on}
              className={cn(
                "flex items-center gap-1.5 rounded-full border px-2 py-0.5 text-[11px] transition-all duration-150",
                on
                  ? "border-transparent text-[var(--color-fg)]"
                  : "border-[var(--color-border)] text-[var(--color-fg-subtle)] opacity-50",
              )}
              style={
                on
                  ? {
                      background: `color-mix(in oklch, ${BLOCK_COLORS[type]} 18%, transparent)`,
                      borderColor: `color-mix(in oklch, ${BLOCK_COLORS[type]} 45%, transparent)`,
                    }
                  : undefined
              }
            >
              <i
                className="h-1.5 w-1.5 rounded-full transition-opacity"
                style={{
                  background: BLOCK_COLORS[type],
                  opacity: on ? 1 : 0.4,
                }}
              />
              {label}
              <span className="font-mono text-[10px] opacity-70">{counts[type] ?? 0}</span>
            </button>
          );
        })}
      </div>

      <div className="min-h-0 flex-1 overflow-auto p-3">
        {/* Base UI 自己管理面板的显隐与过渡（data-hidden / data-starting-style），
            不再套 AnimatePresence —— 两层动画会打架。 */}
        <TabsContent value="spectrum" className="outline-none">
          <GroupEntrance>
            <QualitySpectrum
              result={result}
              stats={stats}
              selectedIndex={selectedIndex}
              hoveredIndex={hoveredIndex}
              onSelect={onSelect}
              onHover={onHover}
            />
          </GroupEntrance>
        </TabsContent>
        <TabsContent value="structure" className="outline-none">
          <GroupEntrance>
            <StructureOverview
              result={filtered}
              selectedIndex={selectedIndex}
              hoveredIndex={hoveredIndex}
              onSelect={onSelect}
              onHover={onHover}
            />
          </GroupEntrance>
        </TabsContent>
        <TabsContent value="blocks" className="outline-none">
          <GroupEntrance>
            <BlockList
              result={filtered}
              selectedIndex={selectedIndex}
              hoveredIndex={hoveredIndex}
              onSelect={onSelect}
              onHover={onHover}
            />
          </GroupEntrance>
        </TabsContent>
        <TabsContent value="process" className="outline-none">
          <GroupEntrance>
            <ProcessPanel progress={progress ?? null} />
          </GroupEntrance>
        </TabsContent>
      </div>

      {stats && (
        <Panel className="m-3 mt-0 shrink-0 rounded-xl p-2.5">
          <dl className="grid grid-cols-4 gap-2 text-center">
            <Stat label="页数" value={stats.pageCount} />
            <Stat label="块数" value={stats.blockCount} />
            <Stat label="主引擎" value={stats.primary} small />
            <Stat
              label="最差页"
              value={GRADE_COLORS[stats.worst].label}
              color={`oklch(0.75 0.15 ${GRADE_COLORS[stats.worst].hue})`}
              small
            />
          </dl>
        </Panel>
      )}
      </TabsRoot>
    </aside>
  );
}

function Stat({
  label,
  value,
  color,
  small,
}: {
  label: string;
  value: string | number;
  color?: string;
  small?: boolean;
}) {
  return (
    <div>
      <dt className="text-[10px] text-[var(--color-fg-subtle)]">{label}</dt>
      <dd
        className={cn("font-semibold", small ? "text-[12px]" : "text-[15px]")}
        style={color ? { color } : undefined}
      >
        {typeof value === "number" ? <Ticker value={value} /> : value}
      </dd>
    </div>
  );
}
