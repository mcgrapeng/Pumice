import { clsx, type ClassValue } from "clsx";
import { twMerge } from "tailwind-merge";

export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs));
}

/**
 * 动效曲线。
 *
 * 取值来自 review-animations 的 STANDARDS.md：
 *   --ease-out:    cubic-bezier(0.23, 1, 0.32, 1)   进入/退出
 *   --ease-in-out: cubic-bezier(0.77, 0, 0.175, 1)   屏上移动
 *   --ease-drawer: cubic-bezier(0.32, 0.72, 0, 1)    抽屉
 *
 * 时长上限：UI 动画 <300ms；弹层 200ms；tooltip 125–200ms。
 */
export const EASE_OUT = [0.23, 1, 0.32, 1] as const;
export const EASE_IN_OUT = [0.77, 0, 0.175, 1] as const;

export const DURATION = {
  press: 0.16,
  tooltip: 0.15,
  panel: 0.2,
  entrance: 0.22,
  ticker: 0.6,
  shimmer: 1.2,
} as const;

/** 质量等级 → 光谱色（质量光谱色带与徽章共用一套）。 */
export const GRADE_COLORS = {
  excellent: { hue: 158, label: "优秀" },
  good: { hue: 205, label: "良好" },
  fair: { hue: 68, label: "一般" },
  poor: { hue: 18, label: "偏差" },
  unspecified: { hue: 265, label: "未评估" },
} as const;

export type Grade = keyof typeof GRADE_COLORS;

/** 块类型 → 颜色。文本靛蓝、表格青、图片琥珀。 */
export const BLOCK_COLORS = {
  text: "var(--color-text-block)",
  table: "var(--color-table-block)",
  image: "var(--color-image-block)",
} as const;

export function formatGrade(grade: string): Grade {
  return grade in GRADE_COLORS ? (grade as Grade) : "unspecified";
}

/** 把 HTML 表格转纯文本，用于 tooltip 与列表摘要。 */
export function stripHtml(html: string): string {
  const div = document.createElement("div");
  div.innerHTML = html;
  return div.textContent || "";
}
