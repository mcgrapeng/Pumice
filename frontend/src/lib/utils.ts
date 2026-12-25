import { clsx, type ClassValue } from "clsx";
import { twMerge } from "tailwind-merge";

export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs));
}

/**
 * 动效曲线。
 *
 *   ease-out     进入/退出
 *   ease-in-out  屏上移动
 *   ease-drawer  抽屉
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
} as const;

/**
 * 质量等级 → 颜色与文案。
 *
 * 色相带 150→25（绿→黄绿→橙→红），与块类型的 250/165/320 不重叠——两者
 * 同屏出现也不误读。明度也单调，色觉障碍用户靠明度也能排序。
 */
export const GRADE_COLORS = {
  excellent: { color: "var(--color-grade-excellent)", label: "优秀" },
  good: { color: "var(--color-grade-good)", label: "良好" },
  fair: { color: "var(--color-grade-fair)", label: "一般" },
  poor: { color: "var(--color-grade-poor)", label: "偏差" },
  unspecified: { color: "var(--color-grade-unknown)", label: "未评估" },
} as const;

export type Grade = keyof typeof GRADE_COLORS;

/** 块类型 → 颜色。 */
export const BLOCK_COLORS = {
  text: "var(--color-block-text)",
  table: "var(--color-block-table)",
  image: "var(--color-block-image)",
} as const;

/**
 * 块类型 → 人话标签。
 *
 * **不许把 schema 枚举值直接显示给操作员**：`text` / `body` / `heading_level`
 * 是数据契约里的字段名，不是界面语言。操作员看的是「正文」「表格」「标题」。
 */
export const BLOCK_LABELS: Record<string, string> = {
  text: "正文",
  table: "表格",
  image: "图片",
};

/** `content_origin` → 人话。解析器内部的分段口径，操作员不需要知道。 */
export const ORIGIN_LABELS: Record<string, string> = {
  body: "正文",
  title: "标题",
  table: "表格",
  header: "页眉",
  footer: "页脚",
  comment: "批注",
  footnote: "脚注",
  endnote: "尾注",
  caption: "题注",
  list: "列表",
  revision: "修订",
};

/** 标题层级 → 人话。 */
const HEADING_NAMES = ["一级标题", "二级标题", "三级标题", "四级标题", "五级标题", "六级标题"];

export function headingLabel(level: number | null | undefined): string | null {
  if (level == null || !Number.isFinite(level)) return null;
  return HEADING_NAMES[level - 1] ?? `H${level}`;
}

export function blockLabel(type: string): string {
  return BLOCK_LABELS[type] ?? "其他";
}

export function originLabel(origin: string | undefined): string | null {
  if (!origin) return null;
  return ORIGIN_LABELS[origin] ?? null;
}

export function formatGrade(grade: string): Grade {
  return grade in GRADE_COLORS ? (grade as Grade) : "unspecified";
}

/** 把 HTML 表格转纯文本，用于 tooltip 与列表摘要。 */
export function stripHtml(html: string): string {
  const div = document.createElement("div");
  div.innerHTML = html;
  return div.textContent || "";
}

/**
 * 块的一行摘要（给人读的）。
 *
 * 表格块的 html 里常混着 `file://` 绝对路径、页眉页脚重复串——那些是解析
 * 噪音，不该占满卡片。取前 200 字并压掉连续空白。
 */
export function blockSummary(
  block: { type: string; text?: string; html?: string },
  limit = 200,
): string {
  const raw = block.type === "table" ? stripHtml(block.html || "") : block.text || "";
  return raw.replace(/\s+/g, " ").trim().slice(0, limit);
}

/**
 * 解析噪音 —— 界面上不该当成正文展示的串。
 *
 * `file:///Users/...` 这类绝对路径是导出链路漏进来的，操作员看到只会困惑。
 */
export function looksLikeNoise(text: string): boolean {
  return /^(file:\/\/|https?:\/\/|\/Users\/|\/home\/|[A-Z]:\\)/.test(text.trim());
}

/**
 * 页眉页脚判定 —— 跨页重复的短块。
 *
 * 实测一份 24 块的文档里 **14 块是页眉页脚**（7 条时间戳 + 7 条 file://
 * 路径），每页各重复一次，真正的正文只有 10 块。列表被它们淹没，操作员
 * 要在重复行之间找内容。
 *
 * 判定用「去数字后的骨架跨 ≥2 页重复」，不靠 `content_origin`：这份文档的
 * 页眉页脚 origin 就是 `body`，上游没把它们分出来。页脚常带页码
 * （`...html 1/7`），按原文去重会失效——所以比对用去数字的骨架。
 *
 * 只在展示层折叠，不改数据——契约里的块一个都不能少。
 */
export function markRunningHeads<T extends { text?: string; html?: string; page_number: number }>(
  blocks: ReadonlyArray<T>,
): Set<number> {
  const skeleton = (block: T): string =>
    (block.text ?? block.html ?? "").replace(/[\s\d]+/g, "");

  const pagesByKey = new Map<string, Set<number>>();
  for (const block of blocks) {
    const raw = (block.text ?? block.html ?? "").replace(/\s+/g, " ").trim();
    if (!raw || raw.length > 160) continue;
    const key = skeleton(block);
    if (!key) continue;
    const pages = pagesByKey.get(key) ?? new Set<number>();
    pages.add(block.page_number);
    pagesByKey.set(key, pages);
  }

  const running = new Set<number>();
  blocks.forEach((block, index) => {
    const raw = (block.text ?? block.html ?? "").replace(/\s+/g, " ").trim();
    if (!raw || raw.length > 160) return;
    const key = skeleton(block);
    // 出现在两个以上不同的页 = 页眉页脚；只在一页重复的是表格里的重复单元格。
    if (key && (pagesByKey.get(key)?.size ?? 0) >= 2) running.add(index);
  });
  return running;
}

/** 字节数 → 可读体积。 */
export function formatBytes(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes <= 0) return "0 B";
  const units = ["B", "KB", "MB", "GB"];
  const exp = Math.min(units.length - 1, Math.floor(Math.log(bytes) / Math.log(1024)));
  const value = bytes / Math.pow(1024, exp);
  return `${value >= 10 || exp === 0 ? Math.round(value) : value.toFixed(1)} ${units[exp]}`;
}

/** 毫秒 → 可读耗时。缺数据给「—」，不编 0。 */
export function formatMs(ms: number | null | undefined): string {
  if (ms == null || !Number.isFinite(ms)) return "—";
  if (ms >= 1000) return `${(ms / 1000).toFixed(2)}s`;
  return `${Math.round(ms)}ms`;
}

/** ISO 时间 → 相对/绝对可读文本（列表里用）。 */
export function formatTime(iso: string | null | undefined): string {
  if (!iso) return "—";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "—";
  const diff = Date.now() - date.getTime();
  if (diff < 60_000) return "刚刚";
  if (diff < 3_600_000) return `${Math.floor(diff / 60_000)} 分钟前`;
  if (diff < 86_400_000) return `${Math.floor(diff / 3_600_000)} 小时前`;
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${date.getMonth() + 1}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

/**
 * 状态 → 文案与语义色。
 *
 * 状态色与质量色共享绿/黄/红——同屏时必须靠**形状**区分（图标 + 文案），
 * 不能只靠颜色。
 */
export const STATUS_LABELS: Record<string, { label: string; tone: string }> = {
  notStarted: { label: "排队中", tone: "var(--color-idle)" },
  running: { label: "解析中", tone: "var(--color-info)" },
  succeeded: { label: "已完成", tone: "var(--color-ok)" },
  failed: { label: "失败", tone: "var(--color-danger)" },
  canceled: { label: "已取消", tone: "var(--color-idle)" },
};

export function statusMeta(status: string): { label: string; tone: string } {
  return STATUS_LABELS[status] ?? { label: status, tone: "var(--color-ink-subtle)" };
}

/**
 * 降级链档位 → 颜色。档位越深越靠后。
 *
 * 与质量分级**不共享**色相带：档位走 240→200→70→35，质量走 150→25。
 */
export const TIER_COLORS = [
  "var(--color-tier-0)",
  "var(--color-tier-1)",
  "var(--color-tier-2)",
  "var(--color-tier-3)",
] as const;

export function tierColor(tier: number | undefined): string {
  if (tier == null || !Number.isFinite(tier)) return "var(--color-idle)";
  return TIER_COLORS[Math.min(Math.max(tier, 0), TIER_COLORS.length - 1)];
}

/**
 * 截断原因 → 人话。
 *
 * `truncate_reasons` 是自由文本（`docx_block_limit` / `xlsx_chart_points_truncated`
 * / `pdf_pages_truncated:2000/3500`），直接显示等于把内部标识符扔给操作员。
 * 认不出来的原样显示——宁可露一个没翻译的串，也不要把信息吞掉。
 */
const TRUNCATE_REASONS: Record<string, string> = {
  docx_block_limit: "Word 块数超限",
  xlsx_hyperlinks_truncated: "Excel 超链接超限",
  xlsx_chart_points_truncated: "Excel 图表数据点超限",
  xlsx_table_truncated_shape: "Excel 表格尺寸超限",
  pdf_pages_truncated: "PDF 页数超限",
};

export function truncateReasonLabel(reason: string): string {
  const [head, ...rest] = reason.split(":");
  const label = TRUNCATE_REASONS[head];
  return label ? `${label}${rest.length ? `（${rest.join(":")}）` : ""}` : reason;
}

/**
 * 结论判定。
 *
 * 质检台的核心动作：一眼看出「这份能不能交」。规则从解析结果的诊断字段推：
 *   - 降级了 → 「已降级」（附降级链）
 *   - 截断了 / 有块缺坐标 → 「需复核」
 *   - 否则 → 「可交付」
 *
 * 判定只读已有的 `diagnostics`，不引入新的服务端事实。
 */
export type Verdict = {
  kind: "pass" | "review" | "degraded";
  label: string;
  reasons: string[];
};

/**
 * 缺坐标的块按类型归类，给出**准确的**理由。
 *
 * 「7/24 个块没有对应到原文位置」读起来像 29% 的内容坏了。实际往往是
 * 「表格块一律不带坐标」——解析器的系统性行为，不是这份文档解析失败。
 * 分开说，操作员才知道该不该担心。
 */
function missingBboxReason(
  blocks: ReadonlyArray<{ type: string; bbox?: unknown }>,
): string | null {
  const missing = blocks.filter((b) => !b.bbox);
  if (!missing.length) return null;

  const byType = new Map<string, number>();
  for (const b of missing) byType.set(b.type, (byType.get(b.type) ?? 0) + 1);

  // 只有一种类型缺 → 说清是哪一类、占该类的多少。
  if (byType.size === 1) {
    const [type, count] = [...byType][0];
    const total = blocks.filter((b) => b.type === type).length;
    const label = BLOCK_LABELS[type] ?? "块";
    return count === total
      ? `${label}块不带原文坐标（这类块共 ${total} 个），无法在原文上高亮`
      : `${count}/${total} 个${label}块没有对应到原文位置`;
  }

  return `${missing.length}/${blocks.length} 个块没有对应到原文位置`;
}

export function verdictOf(input: {
  degraded?: boolean;
  degraded_from?: string;
  degraded_to?: string;
  degraded_reason?: string;
  truncated?: boolean;
  truncate_reasons?: string[];
  blocks?: ReadonlyArray<{ type: string; bbox?: unknown }>;
}): Verdict {
  const reasons: string[] = [];

  if (input.degraded) {
    const from = input.degraded_from ?? "首选引擎";
    const to = input.degraded_to ?? "备用引擎";
    reasons.push(`${from} 不可用，改用 ${to}`);
    if (input.degraded_reason) reasons.push(input.degraded_reason);
    return { kind: "degraded", label: "已降级", reasons };
  }

  if (input.truncated) {
    const detail = input.truncate_reasons?.map(truncateReasonLabel).join("、");
    reasons.push(detail ? `内容被截断：${detail}` : "内容被截断");
  }
  if (input.blocks) {
    const reason = missingBboxReason(input.blocks);
    if (reason) reasons.push(reason);
  }

  if (reasons.length) return { kind: "review", label: "需复核", reasons };
  return { kind: "pass", label: "可交付", reasons: [] };
}
