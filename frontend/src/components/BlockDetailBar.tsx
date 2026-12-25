import type { ContentBlock } from "@/api";
import {
  BLOCK_COLORS,
  blockLabel,
  headingLabel,
  originLabel,
  stripHtml,
} from "@/lib/utils";

/**
 * 选中块的详情。
 *
 * **说人话**：schema 里的 `content_origin`（body/title/table）、`heading_level`、
 * bbox 四位小数都是数据契约的字段名，不是界面语言。这里全部换成人话，
 * 原始坐标只以「相对位置」的形式给出（页面上偏左/偏上），不给数字。
 *
 * 表格块**不在这里重复渲染**：它已经在块列表里就地展开了（那里有横向
 * 空间）。这里只有 18–26% 宽，同一张表再塞一遍只会是一列竖排。
 */
export function BlockDetailBar({
  block,
  index,
}: {
  block: ContentBlock | undefined;
  index: number | null;
}) {
  if (!block || index === null) {
    return (
      <div className="flex h-full flex-col items-center justify-center gap-2 px-4 py-8 text-center">
        <p className="text-[13px] text-[var(--color-ink-subtle)]">
          在原文或结果里选一个块
        </p>
        <p className="text-[var(--text-meta)] text-[var(--color-ink-subtle)]">
          详情会出现在这里
        </p>
      </div>
    );
  }

  const color = BLOCK_COLORS[block.type] ?? "var(--color-block-other)";
  const heading = headingLabel(block.heading_level);
  const origin = originLabel(block.content_origin);
  const text = block.type === "table" ? stripHtml(block.html || "") : block.text || "";

  return (
    <div className="space-y-3 p-3.5">
      <div className="flex flex-wrap items-center gap-2">
        <span className="h-2.5 w-2.5 shrink-0 rounded-[2px]" style={{ background: color }} />
        <span className="text-[13px] font-semibold">{blockLabel(block.type)}</span>
        {heading && (
          <span className="text-[var(--text-meta)] text-[var(--color-ink-muted)]">{heading}</span>
        )}
        {origin && origin !== blockLabel(block.type) && (
          <span className="text-[var(--text-meta)] text-[var(--color-ink-muted)]">{origin}</span>
        )}
        <span className="ml-auto text-[var(--text-meta)] text-[var(--color-ink-subtle)]">
          第 {block.page_number + 1} 页
        </span>
      </div>

      {!block.bbox && (
        <p className="rounded-[var(--radius-md)] border border-[var(--color-line)] bg-[var(--color-surface)] px-2.5 py-2 text-[12px] leading-snug text-[var(--color-ink-muted)]">
          这个块没有对应到原文位置，所以不能在原文上高亮。
        </p>
      )}

      {block.type === "table" ? (
        <p className="text-[13px] leading-[1.65] text-[var(--color-ink-subtle)]">
          表格已在块列表里就地展开（那里有横向空间）。
        </p>
      ) : (
        <p className="whitespace-pre-wrap text-[13.5px] leading-[1.65] text-[var(--color-ink-muted)]">
          {text || "（空）"}
        </p>
      )}

      <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 border-t border-[var(--color-line)] pt-3 text-[var(--text-meta)]">
        <dt className="text-[var(--color-ink-subtle)]">序号</dt>
        <dd className="tnum font-mono text-[var(--color-ink-muted)]">{index + 1}</dd>
        {block.bbox && (
          <>
            <dt className="text-[var(--color-ink-subtle)]">原文位置</dt>
            <dd className="text-[var(--color-ink-muted)]">
              {describePosition(block.bbox)}
            </dd>
          </>
        )}
      </dl>
    </div>
  );
}

/**
 * bbox → 人话。
 *
 * 不给「x0 0.1234 y0 0.5678」——操作员读不出四位小数在页面哪里。
 * 说「页面上部偏左」他能立刻在原文里找到。
 */
function describePosition(bbox: { x0: number; y0: number; x1: number; y1: number }): string {
  const cx = (bbox.x0 + bbox.x1) / 2;
  const cy = (bbox.y0 + bbox.y1) / 2;
  const vertical = cy < 0.33 ? "上部" : cy < 0.67 ? "中部" : "下部";
  const horizontal = cx < 0.33 ? "偏左" : cx < 0.67 ? "居中" : "偏右";
  const w = bbox.x1 - bbox.x0;
  const h = bbox.y1 - bbox.y0;
  const size = w > 0.7 && h > 0.7 ? "，占满整页" : w > 0.6 ? "，横跨整行" : "";
  return `页面${vertical}${horizontal}${size}`;
}
