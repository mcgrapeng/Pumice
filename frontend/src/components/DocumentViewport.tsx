import { useEffect, useRef, useState } from "react";
import * as pdfjsLib from "pdfjs-dist";
import pdfWorker from "pdfjs-dist/build/pdf.worker.min.mjs?url";
import { fetchSourceBlob } from "@/api";
import type { ParseResult } from "@/api";
import { TraceLayer, type TraceItem } from "./TraceLayer";
import { EmptyState } from "./EmptyState";
import { cn } from "@/lib/utils";
import type { BlockFilter } from "./InspectorPanel";

pdfjsLib.GlobalWorkerOptions.workerSrc = pdfWorker;

interface PageView {
  pageNumber: number;
  width: number;
  height: number;
}

export function DocumentViewport({
  jobId,
  result,
  selectedIndex,
  hoveredIndex,
  filter,
  onSelect,
  onHover,
  onReady,
}: {
  jobId: string;
  result: ParseResult | null;
  selectedIndex: number | null;
  hoveredIndex: number | null;
  filter: BlockFilter;
  onSelect: (index: number | null) => void;
  onHover: (index: number | null) => void;
  onReady: () => void;
}) {
  const [pdf, setPdf] = useState<pdfjsLib.PDFDocumentProxy | null>(null);
  const [pages, setPages] = useState<PageView[]>([]);
  const [scale, setScale] = useState(1.4);
  const [error, setError] = useState<string | null>(null);
  const canvasRefs = useRef<Map<number, HTMLCanvasElement>>(new Map());
  const readyRef = useRef(onReady);
  readyRef.current = onReady;

  // 载入原文 PDF。渲染视图优先：Office 文档有 bbox，但 pdf.js 打不开原文。
  useEffect(() => {
    if (!jobId || !result) return;
    let cancelled = false;
    (async () => {
      setError(null);
      for (const kind of ["render", "source"] as const) {
        try {
          const blob = await fetchSourceBlob(jobId, kind);
          const buf = await blob.arrayBuffer();
          const doc = await pdfjsLib.getDocument({ data: buf }).promise;
          if (cancelled) return;
          setPdf(doc);
          return;
        } catch (err) {
          if (kind === "source" && !cancelled) {
            setError(
              `原文不可用：${err instanceof Error ? err.message : String(err)}。该任务提交时没有带 retainSource=true，或原文已过保留期。`,
            );
          }
        }
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [jobId, result]);

  // 先按当前缩放算出每页尺寸，React 才有版面可以铺。
  useEffect(() => {
    if (!pdf) return;
    let cancelled = false;
    (async () => {
      const views: PageView[] = [];
      for (let n = 1; n <= pdf.numPages; n++) {
        const page = await pdf.getPage(n);
        const viewport = page.getViewport({ scale });
        views.push({
          pageNumber: n - 1,
          width: Math.floor(viewport.width),
          height: Math.floor(viewport.height),
        });
      }
      if (!cancelled) setPages(views);
    })();
    return () => {
      cancelled = true;
    };
  }, [pdf, scale]);

  // canvas 由 React 铺出来，pdf.js 往里画。两者共用同一个 ref 映射。
  useEffect(() => {
    if (!pdf || !pages.length) return;
    let cancelled = false;
    (async () => {
      for (const view of pages) {
        const canvas = canvasRefs.current.get(view.pageNumber);
        if (!canvas) continue;
        const page = await pdf.getPage(view.pageNumber + 1);
        const viewport = page.getViewport({ scale });
        canvas.width = Math.floor(viewport.width);
        canvas.height = Math.floor(viewport.height);
        await page.render({
          canvas,
          canvasContext: canvas.getContext("2d")!,
          viewport,
        }).promise;
        if (cancelled) return;
      }
      readyRef.current();
    })();
    return () => {
      cancelled = true;
    };
  }, [pdf, pages, scale]);

  // 选中块时滚到对应页。
  useEffect(() => {
    if (selectedIndex == null || !result) return;
    const block = result.content[selectedIndex];
    if (!block) return;
    const wrap = document.querySelector(`.page-wrap[data-page="${block.page_number}"]`);
    wrap?.scrollIntoView({ behavior: "smooth", block: "center" });
  }, [selectedIndex, result]);

  if (!result) {
    return <EmptyState />;
  }

  if (error) {
    return (
      <div className="grid h-full place-items-center p-8">
        <p className="max-w-md text-center text-[13px] text-[var(--color-fg-muted)]">{error}</p>
      </div>
    );
  }

  if (!pdf) {
    return (
      <div className="grid h-full place-items-center">
        <div className="w-64 space-y-2">
          <div className="shimmer h-3 rounded" />
          <div className="shimmer h-3 w-3/4 rounded" />
          <div className="shimmer h-3 w-1/2 rounded" />
        </div>
      </div>
    );
  }

  return (
    <div className="relative h-full">
      <div className="h-full overflow-auto px-6 py-5">
        {pages.map((page) => (
          <div
            key={page.pageNumber}
            className="page-wrap relative mx-auto mb-4 w-fit"
            data-page={page.pageNumber}
          >
            <canvas
              ref={(el) => {
                if (el) canvasRefs.current.set(page.pageNumber, el);
                else canvasRefs.current.delete(page.pageNumber);
              }}
              className="block rounded-md shadow-lg"
              style={{ width: page.width, height: page.height }}
            />
            <TraceLayer
              page={page}
              items={itemsForPage(result, page.pageNumber, filter)}
              selectedIndex={selectedIndex}
              hoveredIndex={hoveredIndex}
              onSelect={onSelect}
              onHover={onHover}
            />
          </div>
        ))}
      </div>

      {/* 缩放控制 */}
      <div className="glass absolute right-4 bottom-4 flex items-center gap-1 rounded-lg px-1.5 py-1">
        {[0.9, 1.1, 1.4, 1.8, 2.4].map((s) => (
          <button
            key={s}
            onClick={() => setScale(s)}
            className={cn(
              "rounded px-2 py-1 font-mono text-[11px] transition-colors",
              scale === s
                ? "bg-[var(--color-primary)] text-white"
                : "text-[var(--color-fg-muted)] hover:text-[var(--color-fg)]",
            )}
          >
            {Math.round(s * 100)}%
          </button>
        ))}
      </div>
    </div>
  );
}

function itemsForPage(
  result: ParseResult,
  pageNumber: number,
  filter: BlockFilter,
): TraceItem[] {
  const out: TraceItem[] = [];
  result.content.forEach((block, index) => {
    if (block.page_number === pageNumber && block.bbox && filter[block.type]) {
      out.push({ block, index });
    }
  });
  return out;
}
