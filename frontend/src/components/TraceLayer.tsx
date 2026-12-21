import { memo, useMemo } from "react";
import { useReducedMotion } from "motion/react";
import type { ContentBlock } from "@/api";
import { BLOCK_COLORS } from "@/lib/utils";

export interface TraceItem {
  block: ContentBlock;
  index: number;
}

interface PageView {
  pageNumber: number;
  width: number;
  height: number;
}

/**
 * 叠加层：bbox 反白 + 阅读顺序流线。
 *
 * 三层分工：
 * - bbox 层：命中区 + 边框 + 序号徽标（DOM 定位在缩放时会抖，SVG text 不会）。
 * - 流线层：沿块的**左侧边缘**串成折线，不穿过文字——穿过文字会盖住
 *   可读内容，流线应该示意顺序，不是遮挡正文。
 * - 光点层：一个辉光点沿路径奔跑，只动 transform，交给合成器。
 *
 * 坐标口径：后端给 0..1 归一化左上原点坐标，渲染时乘当前 viewport——
 * 缩放、换设备不必重新解析（抄 RAGFlow 的 document-util.ts）。
 */
export const TraceLayer = memo(function TraceLayer({
  page,
  items,
  selectedIndex,
  hoveredIndex,
  onSelect,
  onHover,
}: {
  page: PageView;
  items: TraceItem[];
  selectedIndex: number | null;
  hoveredIndex: number | null;
  onSelect: (index: number | null) => void;
  onHover: (index: number | null) => void;
}) {
  const { width, height } = page;
  const gradId = `trace-grad-${page.pageNumber}`;
  const pathRef = `trace-path-${page.pageNumber}`;
  const clipRef = `trace-clip-${page.pageNumber}`;
  // reduced-motion 下光点停住，但渐变与辉光保留——那是信息，不是装饰。
  // （CSS 的 display:none 对 SVG 动画元素无效，只能在 React 层不渲染它。）
  const reduce = useReducedMotion();

  const boxes = useMemo(
    () =>
      items
        .filter((it) => it.block.bbox)
        .map((it) => {
          const b = it.block.bbox!;
          return {
            /** 全局块索引（与 result.content 的下标一致）。 */
            index: it.index,
            x: b.x0 * width,
            y: b.y0 * height,
            w: (b.x1 - b.x0) * width,
            h: (b.y1 - b.y0) * height,
            type: it.block.type,
          };
        }),
    [items, width, height],
  );

  /**
   * 流线路径：沿块的左侧边缘走，读起来像「从上到下串行」。
   *
   * 每个块取左边缘中点作为锚点，往下连到下一块的左边缘中点，
   * 用二次贝塞尔做平滑转弯。锚点在块外侧（x - 6），不压正文。
   */
  const tracePath = useMemo(() => {
    if (boxes.length < 2) return "";
    const sorted = [...boxes].sort((a, b) => a.index - b.index);
    const gutter = 10; // 流线走在 bbox 左侧留白里
    const anchors = sorted.map((b) => ({
      x: Math.max(4, b.x - gutter),
      y: b.y + b.h / 2,
      index: b.index,
    }));
    let d = `M ${anchors[0].x.toFixed(1)} ${anchors[0].y.toFixed(1)}`;
    for (let i = 1; i < anchors.length; i++) {
      const prev = anchors[i - 1];
      const cur = anchors[i];
      const midY = (prev.y + cur.y) / 2;
      // 竖直方向为主，转弯处用平滑曲线。
      d += ` C ${prev.x.toFixed(1)} ${midY.toFixed(1)}, ${cur.x.toFixed(1)} ${midY.toFixed(1)}, ${cur.x.toFixed(1)} ${cur.y.toFixed(1)}`;
    }
    return d;
  }, [boxes]);

  /** 节点位置：徽标锚点，跟流线一致。 */
  const nodes = useMemo(() => {
    if (boxes.length < 2) return [];
    const sorted = [...boxes].sort((a, b) => a.index - b.index);
    const gutter = 10;
    return sorted.map((b) => ({
      index: b.index,
      x: Math.max(4, b.x - gutter),
      y: b.y + b.h / 2,
      type: b.type,
    }));
  }, [boxes]);

  const activeIndex = hoveredIndex ?? selectedIndex;
  const dimmed = activeIndex !== null;
  const hasSelection = selectedIndex !== null;

  /**
   * 反白用的裁剪路径：外框（全页）+ 选中块矩形，**合并成同一个 path**。
   *
   * clip-rule="evenodd" 只在同一个 shape 的多条子路径之间生效，所以外框与
   * 选中块必须是同一个 <path> 的两条子路径。写成两个并列的 <rect> 会被当成
   * 两个独立 shape，洞挖不出来（踩过的坑：反白看着没生效）。
   */
  const clipPathD = useMemo(() => {
    if (!hasSelection) return "";
    const outer = `M0 0 H${width} V${height} H0 Z`;
    const holes = boxes
      .filter((b) => b.index === selectedIndex)
      .map((b) => `M${b.x.toFixed(1)} ${b.y.toFixed(1)} H${(b.x + b.w).toFixed(1)} V${(b.y + b.h).toFixed(1)} H${b.x.toFixed(1)} Z`)
      .join(" ");
    return `${outer} ${holes}`;
  }, [boxes, selectedIndex, hasSelection, width, height]);

  /**
   * 选中段的路径：选中节点 → 下一个节点。
   *
   * 交互时整条线压暗，但这一段恢复亮色——「现在读到哪」一眼可见。
   */
  const focusPath = useMemo(() => {
    if (selectedIndex == null || boxes.length < 2) return "";
    const sorted = [...boxes].sort((a, b) => a.index - b.index);
    const pos = sorted.findIndex((b) => b.index === selectedIndex);
    if (pos < 0 || pos >= sorted.length - 1) return "";
    const gutter = 10;
    const a = sorted[pos];
    const b = sorted[pos + 1];
    const ax = Math.max(4, a.x - gutter);
    const ay = a.y + a.h / 2;
    const bx = Math.max(4, b.x - gutter);
    const by = b.y + b.h / 2;
    const midY = (ay + by) / 2;
    return `M ${ax.toFixed(1)} ${ay.toFixed(1)} C ${ax.toFixed(1)} ${midY.toFixed(1)}, ${bx.toFixed(1)} ${midY.toFixed(1)}, ${bx.toFixed(1)} ${by.toFixed(1)}`;
  }, [boxes, selectedIndex]);

  return (
    <svg
      className="pointer-events-none absolute inset-0"
      width={width}
      height={height}
      viewBox={`0 0 ${width} ${height}`}
      aria-hidden
    >
      <defs>
        <linearGradient id={gradId} x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stopColor="var(--color-primary)" />
          <stop offset="50%" stopColor="var(--color-accent)" />
          <stop offset="100%" stopColor="var(--color-warm)" />
        </linearGradient>
        <filter id={`${gradId}-glow`} x="-60%" y="-60%" width="220%" height="220%">
          <feGaussianBlur stdDeviation="4" result="b" />
          <feMerge>
            <feMergeNode in="b" />
            <feMergeNode in="SourceGraphic" />
          </feMerge>
        </filter>
      </defs>

      {/*
        未选中的区域压暗：整页盖一层暗色，选中区挖掉。

        **外框与选中块必须写进同一个 <path>**：clip-rule="evenodd" 只在
        同一个 shape 的多条子路径之间生效。写成两个并列的 <rect> 会被当成
        两个独立 shape，洞根本挖不出来（踩过的坑）。合并成一个 path 后，
        外框与选中块重叠的区域按奇偶规则被排除，选中区保持原样。
      */}
      {hasSelection && (
        <>
          <clipPath id={clipRef}>
            <path clipRule="evenodd" d={clipPathD} />
          </clipPath>
          <rect
            x={0}
            y={0}
            width={width}
            height={height}
            fill="oklch(0.08 0.02 265)"
            opacity={0.6}
            clipPath={`url(#${clipRef})`}
          />
        </>
      )}

      {/* 阅读顺序流线 */}
      {tracePath && (
        <>
          {/* 底层辉光：加宽的模糊副本，制造光晕 */}
          <path
            d={tracePath}
            fill="none"
            stroke={`url(#${gradId})`}
            strokeWidth={dimmed ? 5 : 9}
            strokeLinecap="round"
            opacity={dimmed ? 0.08 : 0.22}
            filter={`url(#${gradId}-glow)`}
            className="trace-breath"
          />
          {/* 主线 */}
          <path
            d={tracePath}
            fill="none"
            stroke={`url(#${gradId})`}
            strokeWidth={dimmed ? 1.5 : 2.5}
            strokeLinecap="round"
            strokeLinejoin="round"
            opacity={dimmed ? 0.28 : 0.95}
            className={dimmed ? undefined : "trace-breath"}
          />
          {/* 隐藏的路径本体，供 animateMotion 引用 */}
          <path id={pathRef} d={tracePath} fill="none" stroke="none" />
          {focusPath && (
            <path id={`${pathRef}-focus`} d={focusPath} fill="none" stroke="none" />
          )}
          {/* 选中段：压暗的底线上叠一条亮线，指明当前阅读位置 */}
          {focusPath && dimmed && (
            <>
              <path
                d={focusPath}
                fill="none"
                stroke={`url(#${gradId})`}
                strokeWidth={2.5}
                strokeLinecap="round"
                opacity={0.95}
              />
              <path
                d={focusPath}
                fill="none"
                stroke={`url(#${gradId})`}
                strokeWidth={8}
                strokeLinecap="round"
                opacity={0.22}
                filter={`url(#${gradId}-glow)`}
              />
            </>
          )}
          {/* 辉光光点：只动 transform。交互时沿选中段跑，速度翻倍。 */}
          {!reduce && (
            <circle r={dimmed ? 3.5 : 4} fill="white" filter={`url(#${gradId}-glow)`}>
              <animateMotion
                dur={dimmed ? "1.8s" : "3.6s"}
                repeatCount="indefinite"
                rotate="auto"
              >
                <mpath href={`#${focusPath && dimmed ? `${pathRef}-focus` : pathRef}`} />
              </animateMotion>
            </circle>
          )}
        </>
      )}

      {/* 节点：外圈光环 + 序号徽标 */}
      {nodes.map((n) => {
        const active = n.index === selectedIndex;
        const hovered = n.index === hoveredIndex;
        const color = BLOCK_COLORS[n.type] ?? BLOCK_COLORS.text;
        const r = active ? 11 : hovered ? 10 : 8;
        return (
          <g key={n.index} opacity={dimmed && !active ? 0.3 : 1}>
            {/* 外圈光环 */}
            <circle
              cx={n.x}
              cy={n.y}
              r={r}
              fill="oklch(0.13 0.02 265)"
              stroke={color}
              strokeWidth={active ? 2 : 1.2}
              opacity={active ? 0.95 : 0.65}
            />
            {active && (
              <circle
                cx={n.x}
                cy={n.y}
                r={r + 4}
                fill="none"
                stroke={color}
                strokeWidth={1}
                opacity={0.4}
                filter={`url(#${gradId}-glow)`}
              />
            )}
            {/* 序号 */}
            <text
              x={n.x}
              y={n.y + 3.5}
              textAnchor="middle"
              fontSize={9}
              fontFamily="var(--font-mono)"
              fontWeight={700}
              fill={active ? "#fff" : color}
            >
              {n.index + 1}
            </text>
          </g>
        );
      })}

      {/* bbox 命中区 + 边框 */}
      {boxes.map((b) => {
        const active = b.index === selectedIndex;
        const hovered = b.index === hoveredIndex;
        const color = BLOCK_COLORS[b.type] ?? BLOCK_COLORS.text;
        return (
          <rect
            key={b.index}
            x={b.x}
            y={b.y}
            width={b.w}
            height={b.h}
            fill={color}
            fillOpacity={active ? 0.26 : hovered ? 0.14 : 0.0001}
            stroke={color}
            strokeWidth={active ? 2 : hovered ? 1.5 : 1}
            strokeDasharray={active || hovered ? undefined : "3 3"}
            strokeOpacity={active ? 1 : hovered ? 0.9 : 0.45}
            vectorEffect="non-scaling-stroke"
            style={{ pointerEvents: "all", cursor: "pointer" }}
            onClick={(e) => {
              e.stopPropagation();
              onSelect(active ? null : b.index);
            }}
            onMouseEnter={() => onHover(b.index)}
            onMouseLeave={() => onHover(null)}
          />
        );
      })}
    </svg>
  );
});
