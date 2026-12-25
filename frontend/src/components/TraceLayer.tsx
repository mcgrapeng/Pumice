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
 * 溯源层：bbox 反白 + 命中区。
 *
 * 三层分工：
 * - 反白层：选中块挖洞、其余压暗（**只在真有洞时压暗**）。
 * - bbox 层：命中区 + 边框（SVG，缩放时描边粗细不变）。
 * - 序号层：只在选中/悬停时显示当前块的序号。
 *
 * 坐标口径：后端给 0..1 归一化左上原点坐标，渲染时乘当前 viewport——
 * 缩放、换设备不必重新解析。
 *
 * **不做阅读顺序连线**。上一版在留白里画 1px 虚线串起各块，它回答的是
 * 「算法按什么顺序排的」——排障信息，不是操作员判断「解析对不对」时需要
 * 的东西。操作员要的是「这个块对应原文哪一块」，那是 bbox 边框的事。
 * 阅读顺序的信息没丢：块列表本身就是按顺序排的。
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
   * 选中块在**本页**的框。
   *
   * null 有两种情况，都意味着「本页不该压暗」：
   *   1. 选中的块在别的页；
   *   2. 选中的块没有 bbox（表格块常常如此——解析器给不出它在原页的位置）。
   *
   * 这两种情况下压暗都是错的：没有洞可挖，整页盖一层暗色，操作员看到的是
   * 「页面全黑、什么都没选中」。宁可这一页保持原样——「选中的东西不在这里」
   * 本身就是正确的信息。
   */
  const selectedBox = useMemo(
    () => boxes.find((b) => b.index === selectedIndex) ?? null,
    [boxes, selectedIndex],
  );
  const hasHole = selectedBox !== null;

  /**
   * 反白用的裁剪路径：外框（全页）+ 选中块矩形，**合并成同一个 path**。
   *
   * clip-rule="evenodd" 只在同一个 shape 的多条子路径之间生效，所以外框与
   * 选中块必须是同一个 <path> 的两条子路径。写成两个并列的 <rect> 会被当成
   * 两个独立 shape，洞挖不出来（踩过的坑：反白看着没生效）。
   */
  const clipPathD = useMemo(() => {
    if (selectedIndex === null) return "";
    const outer = `M0 0 H${width} V${height} H0 Z`;
    const hole = selectedBox
      ? `M${selectedBox.x.toFixed(1)} ${selectedBox.y.toFixed(1)} H${(selectedBox.x + selectedBox.w).toFixed(1)} V${(selectedBox.y + selectedBox.h).toFixed(1)} H${selectedBox.x.toFixed(1)} Z`
      : "";
    return `${outer} ${hole}`;
  }, [selectedBox, selectedIndex, width, height]);

  // 块数多的页只画命中区不画描边：300 个描边在软件合成下每帧重算。
  const drawStrokes = boxes.length <= 300;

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

      {hasHole && (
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

      {/* bbox 命中区 + 边框 */}
      {boxes.map((b) => {
        const active = b.index === selectedIndex;
        const hovered = b.index === hoveredIndex;
        const color = BLOCK_COLORS[b.type] ?? "var(--color-block-text)";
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
            strokeDasharray={active || hovered || !drawStrokes ? undefined : "3 3"}
            strokeOpacity={active ? 1 : hovered ? 0.9 : drawStrokes ? 0.45 : 0}
            vectorEffect="non-scaling-stroke"
            style={{ pointerEvents: "all", cursor: "pointer" }}
            onClick={(e) => {
              e.stopPropagation();
              onSelect(active ? null : b.index);
            }}
            onPointerEnter={() => onHover(b.index)}
            onPointerMove={() => onHover(b.index)}
            onPointerLeave={() => onHover(null)}
          />
        );
      })}

      {/* 序号徽标：只在选中或悬停时出现。常显的一排数字会压在正文上。 */}
      {boxes.map((b) => {
        const active = b.index === selectedIndex;
        const hovered = b.index === hoveredIndex;
        if (!active && !hovered) return null;
        const color = BLOCK_COLORS[b.type] ?? "var(--color-block-text)";
        const cx = Math.max(9, b.x - 10);
        const cy = b.y + b.h / 2;
        return (
          <g key={`badge-${b.index}`}>
            <circle
              cx={cx}
              cy={cy}
              r={active ? 9 : 8}
              fill="var(--color-surface)"
              stroke={color}
              strokeWidth={active ? 2 : 1.2}
            />
            <text
              x={cx}
              y={cy + 3.5}
              textAnchor="middle"
              fontSize={9}
              fontFamily="var(--font-mono)"
              fontWeight={700}
              fill={color}
            >
              {b.index + 1}
            </text>
          </g>
        );
      })}
    </svg>
  );
});
