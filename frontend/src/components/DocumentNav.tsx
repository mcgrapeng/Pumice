import { useEffect, useMemo, useRef, useState } from "react";
import { Search, X } from "lucide-react";
import type { ContentBlock, ParseResult } from "@/api";
import { blockLabel, blockSummary, cn, headingLabel } from "@/lib/utils";

/**
 * 文档导航：目录 + 页内搜索。
 *
 * 目录从 `content[].heading_level` 派生，搜索在 `content[]` 上前端做——
 * 都不需要服务端出新端点。缩略图先不做（2000 页文档必须虚拟化才敢画，
 * 而它带来的收益不如目录与搜索）。
 */

interface OutlineNode {
  index: number;
  level: number;
  title: string;
  page: number;
}

export function DocumentOutline({
  result,
  selectedIndex,
  onSelect,
}: {
  result: ParseResult | null;
  selectedIndex: number | null;
  onSelect: (index: number | null) => void;
}) {
  const nodes = useMemo(() => outlineOf(result?.content ?? []), [result]);
  const activeRef = useRef<HTMLButtonElement | null>(null);

  useEffect(() => {
    activeRef.current?.scrollIntoView({ block: "nearest" });
  }, [selectedIndex]);

  if (!nodes.length) {
    return (
      <p className="px-1 py-6 text-center text-[12.5px] text-[var(--color-ink-subtle)]">
        这份文档没有识别出标题层级。
      </p>
    );
  }

  return (
    <nav className="space-y-px" aria-label="文档目录">
      {nodes.map((node) => {
        const active = node.index === selectedIndex;
        // 层级缩进封顶 4 级——更深的层级缩进会把标题挤出视口。
        const indent = Math.min(node.level - 1, 4) * 12;
        return (
          <button
            key={node.index}
            ref={active ? activeRef : undefined}
            onClick={() => onSelect(node.index)}
            style={{ paddingLeft: 8 + indent }}
            className={cn(
              "flex w-full items-baseline gap-2 rounded-[var(--radius-sm)] py-1 pr-2 text-left text-[12.5px] transition-colors duration-[var(--dur-fast)]",
              active
                ? "bg-[var(--color-accent-wash)] text-[var(--color-accent)]"
                : "text-[var(--color-ink-muted)] hover:bg-[var(--color-surface-hover)] hover:text-[var(--color-ink)]",
            )}
          >
            <span className="min-w-0 flex-1 truncate">{node.title}</span>
            <span className="tnum shrink-0 font-mono text-[10.5px] text-[var(--color-ink-subtle)]">
              {node.page + 1}
            </span>
          </button>
        );
      })}
    </nav>
  );
}

function outlineOf(blocks: ContentBlock[]): OutlineNode[] {
  const out: OutlineNode[] = [];
  blocks.forEach((block, index) => {
    const level = block.heading_level;
    if (level == null || !Number.isFinite(level) || level < 1) return;
    const title = blockSummary(block, 80);
    if (!title) return;
    out.push({ index, level, title, page: block.page_number });
  });
  return out;
}

/**
 * 页内搜索。
 *
 * 搜索前先归一化（pdf.js `pdf_find_controller.js` 的做法）：连字符、引号、
 * 分数写法都会让「看起来一样」的串匹配不上。
 */
export function DocumentSearch({
  result,
  onSelect,
}: {
  result: ParseResult | null;
  onSelect: (index: number | null) => void;
}) {
  const [query, setQuery] = useState("");
  const [cursor, setCursor] = useState(0);
  const inputRef = useRef<HTMLInputElement | null>(null);

  const hits = useMemo(() => searchBlocks(result?.content ?? [], query), [result, query]);

  useEffect(() => {
    setCursor(0);
  }, [query]);

  // 命中变化时跳到第一个。
  useEffect(() => {
    if (hits.length) onSelect(hits[0].index);
    // 只跟命中列表走；onSelect 每次渲染都是新函数，不进依赖。
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [hits]);

  const step = (delta: number) => {
    if (!hits.length) return;
    const next = (cursor + delta + hits.length) % hits.length;
    setCursor(next);
    onSelect(hits[next].index);
  };

  return (
    <div className="space-y-2">
      <div className="relative">
        <Search
          className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-[var(--color-ink-subtle)]"
          aria-hidden
        />
        <input
          ref={inputRef}
          type="search"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter") {
              e.preventDefault();
              step(e.shiftKey ? -1 : 1);
            }
          }}
          placeholder="在这份文档里搜…"
          aria-label="页内搜索"
          className="w-full rounded-[var(--radius-md)] border border-[var(--color-line-control)] bg-[var(--color-surface)] py-1.5 pl-8 pr-7 text-[12.5px] text-[var(--color-ink)] placeholder:text-[var(--color-ink-subtle)] focus:border-[var(--color-accent)] focus:outline-none"
        />
        {query && (
          <button
            onClick={() => {
              setQuery("");
              inputRef.current?.focus();
            }}
            aria-label="清空搜索"
            className="absolute right-2 top-1/2 -translate-y-1/2 text-[var(--color-ink-subtle)] hover:text-[var(--color-ink)]"
          >
            <X className="h-3.5 w-3.5" />
          </button>
        )}
      </div>

      {query && (
        <p className="text-[var(--text-meta)] text-[var(--color-ink-subtle)]">
          {hits.length ? (
            <>
              {cursor + 1} / {hits.length} 处命中
              <span className="ml-2">回车下一个 · Shift+回车上一个</span>
            </>
          ) : (
            "没有命中"
          )}
        </p>
      )}

      {query && hits.length > 0 && (
        <ul className="space-y-px">
          {hits.slice(0, 50).map((hit, i) => (
            <li key={`${hit.index}-${i}`}>
              <button
                onClick={() => {
                  setCursor(i);
                  onSelect(hit.index);
                }}
                className={cn(
                  "block w-full rounded-[var(--radius-sm)] px-2 py-1 text-left transition-colors",
                  i === cursor
                    ? "bg-[var(--color-accent-wash)]"
                    : "hover:bg-[var(--color-surface-hover)]",
                )}
              >
                <span className="flex items-center gap-1.5 text-[var(--text-meta)] text-[var(--color-ink-subtle)]">
                  <span>{blockLabel(hit.block.type)}</span>
                  {hit.block.heading_level && (
                    <span>{headingLabel(hit.block.heading_level)}</span>
                  )}
                  <span className="tnum font-mono">第 {hit.block.page_number + 1} 页</span>
                </span>
                <span className="mt-0.5 block truncate text-[12.5px] text-[var(--color-ink-muted)]">
                  {hit.snippet}
                </span>
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

interface Hit {
  index: number;
  block: ContentBlock;
  snippet: string;
}

/**
 * 搜索前归一化：连字符、引号、全角空格都会让「看起来一样」的串匹配不上。
 *
 * 借鉴 pdf.js `pdf_find_controller.js` 的做法，但只做最常见的几项——
 * 变音符号折叠（`diacritics`）要一张例外表，对中文文档收益为零。
 */
function normalize(text: string): string {
  return text
    .replace(/[\u2010-\u2015]/g, "-") // 各种连字符 → ASCII
    .replace(/[\u2018\u2019]/g, "'")
    .replace(/[\u201C\u201D]/g, '"')
    .replace(/\u00A0/g, " ")
    .replace(/\s+/g, " ")
    .toLowerCase();
}

function searchBlocks(blocks: ContentBlock[], query: string): Hit[] {
  const needle = normalize(query.trim());
  if (needle.length < 2) return [];
  const hits: Hit[] = [];
  blocks.forEach((block, index) => {
    const raw = blockSummary(block, 2000);
    const hay = normalize(raw);
    const at = hay.indexOf(needle);
    if (at < 0) return;
    // 摘要窗口：命中点前后各 30 字，让操作员看得出上下文。
    const start = Math.max(0, at - 30);
    hits.push({
      index,
      block,
      snippet: `${start > 0 ? "…" : ""}${raw.slice(start, start + 80)}${
        start + 80 < raw.length ? "…" : ""
      }`,
    });
  });
  return hits;
}
