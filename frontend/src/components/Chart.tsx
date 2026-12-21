import { useEffect, useRef } from "react";
import type { EChartsOption } from "echarts";
import { useTheme } from "@/theme";

/**
 * ECharts 按需引入。
 *
 * 只注册实际用到的图表与组件（全量 bundle 360 KB gz，按需后 186 KB gz），
 * 而且**动态加载**——图表不在首屏，不该拖慢首屏。
 */
type EChartsModule = typeof import("echarts/core");

let echartsPromise: Promise<EChartsModule> | null = null;

async function loadECharts(): Promise<EChartsModule> {
  if (!echartsPromise) {
    echartsPromise = (async () => {
      const [core, charts, components, renderers] = await Promise.all([
        import("echarts/core"),
        import("echarts/charts"),
        import("echarts/components"),
        import("echarts/renderers"),
      ]);
      core.use([
        charts.BarChart,
        charts.LineChart,
        charts.PieChart,
        components.GridComponent,
        components.LegendComponent,
        components.TooltipComponent,
        renderers.CanvasRenderer,
      ]);
      return core;
    })();
  }
  return echartsPromise;
}

export interface ChartColors {
  text: string;
  muted: string;
  grid: string;
  primary: string;
  accent: string;
  warm: string;
}

export type ChartOptionFn = (colors: ChartColors) => EChartsOption;

/**
 * 主题色从 CSS 变量读，跟随明暗主题。
 *
 * 注意：getComputedStyle 会把 oklch() 归一化成 lab()/color() 形式，
 * 拼 alpha 后（如 `lab(...)55`）canvas 解析不了。所以这里不拼 alpha，
 * 透明度用 ECharts 自己的 opacity 参数控制。
 */
function cssVar(name: string, fallback: string): string {
  if (typeof window === "undefined") return fallback;
  const v = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  return v || fallback;
}

export function Chart({
  option,
  className,
  height = 160,
  /** 数据变了就重绘。传一个能标识数据版本的字符串。 */
  dataKey,
}: {
  option: ChartOptionFn;
  className?: string;
  height?: number;
  dataKey?: string;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const chartRef = useRef<import("echarts").ECharts | null>(null);
  const { resolved } = useTheme();
  // option 每次渲染都是新函数，用 ref 存住，避免它成为 effect 依赖——
  // 否则 setOption → 重渲染 → 新 option → 再 setOption，死循环。
  const optionRef = useRef(option);
  optionRef.current = option;

  useEffect(() => {
    let disposed = false;
    const el = ref.current;
    if (!el) return;
    // 图表不在首屏：动态加载，加载期间显示骨架。
    el.innerHTML = '<div class="shimmer h-full w-full rounded-md"></div>';
    loadECharts().then((echarts) => {
      if (disposed || !el) return;
      el.innerHTML = "";
      const chart = echarts.init(el, undefined, { renderer: "canvas" });
      chartRef.current = chart as import("echarts").ECharts;
      chart.setOption(buildOption(optionRef.current), true);
    });
    return () => {
      disposed = true;
      chartRef.current?.dispose();
      chartRef.current = null;
    };
  }, []);

  useEffect(() => {
    const chart = chartRef.current;
    if (!chart) return;
    chart.setOption(buildOption(optionRef.current), true);
  }, [resolved, dataKey]);

  // 容器尺寸变化时重排——右栏可折叠、窗口可缩放。
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const observer = new ResizeObserver(() => chartRef.current?.resize());
    observer.observe(el);
    return () => observer.disconnect();
  }, []);

  return <div ref={ref} className={className} style={{ height }} />;
}

function buildOption(option: ChartOptionFn): EChartsOption {
  return option({
    text: cssVar("--color-fg", "#e6e9f2"),
    muted: cssVar("--color-fg-subtle", "#8b93a7"),
    grid: cssVar("--color-border", "#262c3d"),
    primary: cssVar("--color-primary", "#6d8cff"),
    accent: cssVar("--color-accent", "#3ddc97"),
    warm: cssVar("--color-warm", "#ffb648"),
  });
}
