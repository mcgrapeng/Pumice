import { memo, useMemo } from "react";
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
 * 叠加层：bbox 反白 + 阅读顺序连线。
 *
 * 三层分工：
 * - bbox 层：命中区 + 边框（DOM 定位在缩放时会抖，SVG text 不会）。
 * - 连线层：沿块的**左侧留白**串起来，示意阅读顺序。
 * - 徽标层：只在选中时显示当前块的序号。
 *
 * 坐标口径：后端给 0..1 归一化左上原点坐标，渲染时乘当前 viewport——
 * 缩放、换设备不必重新解析（抄 RAGFlow 的 document-util.ts）。
 *
 * **连线为什么这么素**（2026-12-24 改）：
 *
 * 早先这里是一条带渐变、双层辉光、奔跑光点的「流线」，走 9px 宽的辉光
 * 描边。它有两个问题：
 *
 * 1. **压正文**。辉光一扩散就盖住左侧文字，表格行被糊掉——操作员最先
 *    怀疑的是「解析把字吃了吗」。设计文档写的是「不穿过正文」，但辉光
 *    的扩散半径让 10px 的留白远远不够。
 * 2. **答错了问题**。流线回答的是「解析算法按什么顺序排的」——这是排障
 *    信息，不是操作员判断「解析对不对」时需要的东西。操作员要的是
 *    「这个块对应原文哪一块」，那是 bbox 边框的事。
 *
 * 所以现在：连线是 1px 的虚线、只画在留白里、不发光、不动；序号徽标
 * 只在选中时出现。阅读顺序的信息没丢（连线的形状就是顺序），但不再
 * 抢正文的注意力。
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
  const clipRef = `trace-clip-${page.pageNumber}`;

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
   * 阅读顺序连线：沿块的左侧留白走，读起来像「从上到下串行」。
   *
   * 每个块取左边缘中点作为锚点，往下连到下一块的左边缘中点，
   * 用二次贝塞尔做平滑转弯。锚点在块外侧（x - gutter），不压正文。
   */
  const tracePath = useMemo(() => {
    if (boxes.length < 2) return "";
    const sorted = [...boxes].sort((a, b) => a.index - b.index);
    const gutter = 10; // 连线走在 bbox 左侧留白里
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

  /** 节点位置：徽标锚点，跟连线一致。 */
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
        <clipPath id={clipRef}>
          <path clipRule="evenodd" d={clipPathD} />
        </clipPath>
      </defs>

      {/*
        未选中的区域压暗：整页盖一层暗色，选中区挖掉。

        **外框与选中块必须写进同一个 <path>**：clip-rule="evenodd" 只在
        同一个 shape 的多条子路径之间生效。写成两个并列的 <rect> 会被当成
        两个独立 shape，洞根本挖不出来（踩过的坑）。合并成一个 path 后，
        外框与选中块重叠的区域按奇偶规则被排除，选中区保持原样。
      */}
      {hasSelection && (
        <rect
          x={0}
          y={0}
          width={width}
          height={height}
          fill="oklch(0.08 0.02 265)"
          opacity={0.6}
          clipPath={`url(#${clipRef})`}
        />
      )}

      {/*
        阅读顺序连线：细虚线、只画在左侧留白里。

        **不发光、不动**（2026-12-24）。早先这里是 9px 宽的辉光描边加一个
        奔跑的光点，它压住了左侧正文（截图里表格首列被糊掉），而它回答的
        是「算法怎么排的」——排障信息，不是操作员判断解析对错时需要的。
        顺序的信息没丢：连线的走向就是顺序。
      */}
      {tracePath && (
        <>
          <path
            d={tracePath}
            fill="none"
            stroke="var(--color-fg-subtle)"
            strokeWidth={1}
            strokeDasharray="2 4"
            strokeLinecap="round"
            strokeLinejoin="round"
            opacity={dimmed ? 0.15 : 0.35}
            vectorEffect="non-scaling-stroke"
          />
          {/* 选中段：从当前块到下一个块，连线加深——「现在读到哪」一眼可见。 */}
          {focusPath && (
            <path
              d={focusPath}
              fill="none"
              stroke="var(--color-primary)"
              strokeWidth={1.5}
              strokeLinecap="round"
              opacity={0.75}
              vectorEffect="non-scaling-stroke"
            />
          )}
        </>
      )}

      {/*
        序号徽标：只在选中或悬停时出现。

        常显的一排徽标（早先的行为）会在正文左侧排成一列数字——20 个块
        就是 20 个圆圈叠在文字上。它回答「这是第几块」，而操作员在正文上
        更需要知道「选中的是哪个」。所以只给当前关注的那一个。
      */}
      {nodes.map((n) => {
        const active = n.index === selectedIndex;
        const hovered = n.index === hoveredIndex;
        if (!active && !hovered) return null;
        const color = BLOCK_COLORS[n.type] ?? BLOCK_COLORS.text;
        const r = active ? 9 : 8;
        return (
          <g key={n.index}>
            <circle
              cx={n.x}
              cy={n.y}
              r={r}
              fill="var(--color-surface)"
              stroke={color}
              strokeWidth={active ? 2 : 1.2}
            />
            <text
              x={n.x}
              y={n.y + 3.5}
              textAnchor="middle"
              fontSize={9}
              fontFamily="var(--font-mono)"
              fontWeight={700}
              fill={color}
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
