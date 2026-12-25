import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import * as pdfjsLib from "pdfjs-dist";
import pdfWorker from "pdfjs-dist/build/pdf.worker.min.mjs?url";
import { useVirtualizer } from "@tanstack/react-virtual";
import { Minus, Plus, Scan } from "lucide-react";
import { fetchSourceBlob } from "@/api";
import type { BlockFilter, ParseResult } from "@/api";
import { TraceLayer, type TraceItem } from "./TraceLayer";
import { useMotionTier } from "@/motion";
import { cn } from "@/lib/utils";

pdfjsLib.GlobalWorkerOptions.workerSrc = pdfWorker;

/**
 * pdf.js 的附加资源基址。
 *
 * **必须是绝对路径**：相对路径（`new URL("./vendor/pdfjs/", location.href)`）
 * 在深链 `/ui/jobs/abc` 下会解析成 `/ui/jobs/vendor/pdfjs/`——404，CJK 非嵌入
 * 字体与 JPEG2000 扫描件整页空白。上一版就是这么写的，审阅页一刷新就白页。
 * 与 `vite.config.ts` 的 `base: "/ui/"` 同口径。
 */
const ASSET_BASE = "/ui/vendor/pdfjs/";

interface PageView {
  pageNumber: number;
  width: number;
  height: number;
}

/** 缩放档位。`null` = 自适应（按容器宽度反算）。 */
export interface DocumentViewportHandle {
  /** 滚到指定页（0 基）。导航栏与页码输入框用它。 */
  jumpToPage: (page: number) => void;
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
  onPageChange,
  handleRef,
}: {
  jobId: string;
  result: ParseResult | null;
  selectedIndex: number | null;
  hoveredIndex: number | null;
  filter: BlockFilter;
  onSelect: (index: number | null) => void;
  onHover: (index: number | null) => void;
  onReady: () => void;
  /** 当前可见页变化（给导航栏用）。 */
  onPageChange?: (page: number) => void;
  /** 把 `jumpToPage` 交给父组件（导航栏要调）。`current` 可读可写即可。 */
  handleRef?: { current: DocumentViewportHandle | null };
}) {
  const { tier } = useMotionTier();
  const [pdf, setPdf] = useState<pdfjsLib.PDFDocumentProxy | null>(null);
  const [pageViews, setPageViews] = useState<PageView[]>([]);
  const [scale, setScale] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [sourceKind, setSourceKind] = useState<"source" | "render">("source");
  const [sourceText, setSourceText] = useState<string | null>(null);
  const [baseWidth, setBaseWidth] = useState<number | null>(null);
  const [containerWidth, setContainerWidth] = useState(0);

  const scrollerRef = useRef<HTMLDivElement | null>(null);
  const canvasRefs = useRef<Map<number, HTMLCanvasElement>>(new Map());
  const textLayerRefs = useRef<Map<number, HTMLDivElement>>(new Map());
  const renderTasksRef = useRef<Map<number, { cancel: () => void; promise: Promise<unknown> }>>(
    new Map(),
  );
  const readyRef = useRef(onReady);
  readyRef.current = onReady;

  // 载入原文。先取原文判断格式：PDF 直接用，Office 才要渲染视图。
  useEffect(() => {
    if (!jobId || !result) return;
    let cancelled = false;
    (async () => {
      setError(null);
      setSourceText(null);
      let payload: { blob: Blob; contentType: string } | null = null;
      let kind: "source" | "render" = "source";
      try {
        payload = await fetchSourceBlob(jobId, "source");
      } catch (err) {
        if (cancelled) return;
        try {
          payload = await fetchSourceBlob(jobId, "render");
          kind = "render";
        } catch {
          if (cancelled) return;
          setError(
            `原文不可用：${err instanceof Error ? err.message : String(err)}。该任务提交时没有带 retainSource=true，或原文已过保留期。`,
          );
          return;
        }
      }
      if (cancelled || !payload) return;

      const isPdf = payload.contentType.includes("pdf");
      const isText =
        payload.contentType.startsWith("text/") || /markdown/i.test(payload.contentType);
      if (isText) {
        try {
          setSourceText(await payload.blob.text());
        } catch (err) {
          if (!cancelled) {
            setError(`原文读取失败：${err instanceof Error ? err.message : String(err)}`);
          }
        }
        return;
      }
      if (!isPdf) {
        try {
          payload = await fetchSourceBlob(jobId, "render");
          kind = "render";
        } catch (err) {
          if (cancelled) return;
          setError(
            `该格式没有可渲染的视图：${err instanceof Error ? err.message : String(err)}`,
          );
          return;
        }
      }
      if (cancelled) return;

      try {
        const buf = await payload.blob.arrayBuffer();
        // pdf.js 的非嵌入字体（CJK）、JPX/JBIG2 扫描件、ICC 颜色都需要这些
        // 附加资源；不配它们时 pdf.js 抛 “Ensure that the ... API parameter
        // is provided”，页子白页。资源随包分发在 /ui/vendor/pdfjs/（离线可用）。
        const doc = await pdfjsLib.getDocument({
          data: buf,
          cMapUrl: `${ASSET_BASE}cmaps/`,
          cMapPacked: true,
          standardFontDataUrl: `${ASSET_BASE}standard_fonts/`,
          wasmUrl: `${ASSET_BASE}wasm/`,
          iccUrl: `${ASSET_BASE}iccs/`,
        }).promise;
        if (cancelled) return;
        setPdf(doc);
        setSourceKind(kind);
      } catch (err) {
        if (!cancelled) {
          setError(`原文渲染失败：${err instanceof Error ? err.message : String(err)}`);
        }
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [jobId, result]);

  // 面板宽度跟着拖动变：自适应模式下缩放要跟着算。
  useEffect(() => {
    const el = scrollerRef.current;
    if (!el) return;
    const observer = new ResizeObserver(() => setContainerWidth(el.clientWidth));
    observer.observe(el);
    setContainerWidth(el.clientWidth);
    return () => observer.disconnect();
  }, [pdf]);

  /** 最终生效的缩放：手动值优先，否则按容器宽度铺满（两侧留 48px 边距）。 */
  const effectiveScale =
    scale ??
    (baseWidth && containerWidth
      ? Math.min(2.4, Math.max(0.5, (containerWidth - 48) / baseWidth))
      : 1.4);

  // 先按当前缩放算出每页尺寸，虚拟化才有行高可以铺。
  useEffect(() => {
    if (!pdf) return;
    let cancelled = false;
    (async () => {
      if (baseWidth === null) {
        const first = await pdf.getPage(1);
        if (cancelled) return;
        setBaseWidth(first.getViewport({ scale: 1 }).width);
        return;
      }
      const views: PageView[] = [];
      for (let n = 1; n <= pdf.numPages; n++) {
        const page = await pdf.getPage(n);
        const viewport = page.getViewport({ scale: effectiveScale });
        views.push({
          pageNumber: n - 1,
          width: Math.floor(viewport.width),
          height: Math.floor(viewport.height),
        });
      }
      if (!cancelled) setPageViews(views);
    })();
    return () => {
      cancelled = true;
    };
  }, [pdf, baseWidth, effectiveScale]);

  /**
   * 虚拟化：只挂载可见 ±2 页的 canvas。
   *
   * 上一版全量渲染所有页——2000 页 = 2000 个 canvas 位图，缩放一次全部重画，
   * 无 GPU 机器上直接卡死。`@tanstack/react-virtual` 已在 package.json 里
   * 却零 import（是死依赖），现在用上。
   */
  const virtualizer = useVirtualizer({
    count: pageViews.length,
    getScrollElement: () => scrollerRef.current,
    // 页间留 16px 间隙。
    estimateSize: (i) => (pageViews[i]?.height ?? 800) + 16,
    overscan: 2,
  });

  const virtualItems = virtualizer.getVirtualItems();

  /** 当前可见页（视口顶部那一页）。 */
  useEffect(() => {
    const first = virtualItems[0];
    if (first) onPageChange?.(first.index);
  }, [virtualItems, onPageChange]);

  // 渲染可见页。canvas 由 React 铺出来，pdf.js 往里画。
  useEffect(() => {
    if (!pdf || !virtualItems.length) return;
    let cancelled = false;

    const renderPage = async (view: PageView) => {
      const canvas = canvasRefs.current.get(view.pageNumber);
      if (!canvas) return;

      // 取消同一 canvas 上未完成的旧渲染——否则 pdf.js 抛
      // 「Cannot use the same canvas during multiple render() operations」，
      // 旧 canvas 尺寸留在页面上，bbox 叠加层与文字就对不齐了。
      const prev = renderTasksRef.current.get(view.pageNumber);
      if (prev) {
        prev.cancel();
        renderTasksRef.current.delete(view.pageNumber);
      }

      const page = await pdf.getPage(view.pageNumber + 1);
      if (cancelled) return;
      const viewport = page.getViewport({ scale: effectiveScale });
      canvas.width = Math.floor(viewport.width);
      canvas.height = Math.floor(viewport.height);
      const task = page.render({
        canvas,
        canvasContext: canvas.getContext("2d")!,
        viewport,
      });
      renderTasksRef.current.set(view.pageNumber, task);

      // 文字层：canvas 上的字本质是图片，选不了也搜不到。TextLayer 把真实
      // 文本按 viewport 坐标铺到 canvas 上面（透明），浏览器因此能选中、
      // 复制、Ctrl+F 搜索——这是「解析结果与原页对照」的基本盘。
      void renderTextLayer(page, view.pageNumber, viewport);

      try {
        await task.promise;
      } catch (err) {
        // 取消引发的 rejection 不是错误（我们自己 cancel 的）。
        const name = (err as { name?: string })?.name;
        if (!cancelled && name !== "RenderingCancelledException") throw err;
      } finally {
        if (renderTasksRef.current.get(view.pageNumber) === task) {
          renderTasksRef.current.delete(view.pageNumber);
        }
      }
    };

    void (async () => {
      for (const item of virtualItems) {
        if (cancelled) return;
        const view = pageViews[item.index];
        if (view) await renderPage(view);
      }
      if (!cancelled) readyRef.current();
    })();

    return () => {
      cancelled = true;
    };

    /**
     * 把一页的文字层铺出来。
     *
     * 每次缩放都会重建：旧文字层的坐标是旧 viewport 的，留着会和 canvas
     * 错位。先清空容器再放新的，避免叠加两份文本（搜到两次）。
     */
    async function renderTextLayer(
      page: pdfjsLib.PDFPageProxy,
      pageNumber: number,
      viewport: pdfjsLib.PageViewport,
    ) {
      const container = textLayerRefs.current.get(pageNumber);
      if (!container) return;
      try {
        const textContent = await page.getTextContent();
        if (cancelled) return;
        container.replaceChildren();
        container.style.setProperty("--total-scale-factor", String(viewport.scale));
        const textLayer = new pdfjsLib.TextLayer({
          textContentSource: textContent,
          container,
          viewport,
        });
        await textLayer.render();
      } catch {
        // 文字层失败不影响看图。
      }
    }
  }, [pdf, pageViews, virtualItems, effectiveScale]);

  // 卸载或换文档时，把未完成的渲染任务取消掉。
  useEffect(() => {
    const tasks = renderTasksRef.current;
    return () => {
      for (const task of tasks.values()) task.cancel();
      tasks.clear();
    };
  }, [pdf]);

  /**
   * 滚轮 / 触控板捏合缩放。
   *
   * 只在按住 Ctrl/⌘ 时接管：不按修饰键的滚轮是滚动页面，抢过来会让长文档
   * 没法翻。触控板捏合在浏览器里就是带 `ctrlKey` 的 wheel 事件。
   */
  useEffect(() => {
    const scroller = scrollerRef.current;
    if (!scroller || !pdf) return;
    const onWheel = (event: WheelEvent) => {
      if (!event.ctrlKey && !event.metaKey) return;
      event.preventDefault();
      const factor = event.deltaY < 0 ? 1.1 : 1 / 1.1;
      setScale((prev) => {
        const next = (prev ?? effectiveScale) * factor;
        return Math.min(4, Math.max(0.5, Math.round(next * 100) / 100));
      });
    };
    scroller.addEventListener("wheel", onWheel, { passive: false });
    return () => scroller.removeEventListener("wheel", onWheel);
  }, [pdf, effectiveScale]);

  /**
   * 选中块时滚到**那个块**，而不是那一页。
   *
   * 滚整页并居中时，一页在 140% 下有 1178px 高、视口只有约 836px，页面顶部
   * 342px 被裁掉——选中块若落在那半截里，反白的洞挖出来了但在画面外，
   * 看上去整页一起变暗。
   *
   * 现在按选中块的 bbox 换算成页内偏移，直接滚到那个矩形上。
   */
  useEffect(() => {
    if (selectedIndex == null || !result) return;
    const block = result.content[selectedIndex];
    if (!block) return;
    const view = pageViews.find((v) => v.pageNumber === block.page_number);
    const scroller = scrollerRef.current;
    if (!view || !scroller) return;

    // 虚拟项的 start 就是该页顶部的滚动偏移。`getOffsetForIndex` 在 v3 返回
    // 元组（偏移 + 实际对齐方式），不是数——直接读 measurementsCache。
    const offset = virtualizer.measurementsCache[pageViews.indexOf(view)]?.start ?? 0;

    if (!block.bbox) {
      scroller.scrollTo({
        top: offset,
        behavior: tier === "static" ? "instant" : "smooth",
      });
      return;
    }

    // bbox 是 0..1 归一化坐标；叠加层与 canvas 等尺寸。
    const top = block.bbox.y0 * view.height;
    const left = block.bbox.x0 * view.width;

    // 目标：让选中块落在视口偏上 1/3 处——上方留白给上下文，下方给后续块。
    const distance = offset + top - scroller.scrollTop;
    const instant = tier === "static" || Math.abs(distance) > scroller.clientHeight * 2;
    scroller.scrollTo({
      top: Math.max(0, offset + top - scroller.clientHeight / 3),
      left: Math.max(0, left - scroller.clientWidth / 3),
      behavior: instant ? "instant" : "smooth",
    });
  }, [selectedIndex, result, pageViews, virtualizer, tier]);

  const itemsByPage = useMemo(() => {
    const map = new Map<number, TraceItem[]>();
    result?.content.forEach((block, index) => {
      if (!block.bbox || !filter[block.type]) return;
      const list = map.get(block.page_number) ?? [];
      list.push({ block, index });
      map.set(block.page_number, list);
    });
    return map;
  }, [result, filter]);

  const jumpToPage = useCallback(
    (pageNumber: number) => {
      const scroller = scrollerRef.current;
      if (!scroller) return;
      const offset = virtualizer.measurementsCache[pageNumber]?.start ?? 0;
      const distance = Math.abs(offset - scroller.scrollTop);
      scroller.scrollTo({
        top: offset,
        behavior: tier === "static" || distance > scroller.clientHeight * 2 ? "instant" : "smooth",
      });
    },
    [virtualizer, tier],
  );

  // 父组件通过 handleRef 拿到 jumpToPage——导航栏要跳页，但它不该知道
  // 虚拟化的偏移怎么算。
  useEffect(() => {
    if (handleRef) handleRef.current = { jumpToPage };
    return () => {
      if (handleRef) handleRef.current = null;
    };
  }, [handleRef, jumpToPage]);

  if (!result) return null;

  if (error) {
    return (
      <div className="grid h-full place-items-center p-8">
        <p className="max-w-md text-center text-[13px] text-[var(--color-ink-muted)]">{error}</p>
      </div>
    );
  }

  if (sourceText !== null) return <SourceTextView text={sourceText} />;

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
      <div ref={scrollerRef} className="h-full overflow-auto px-6 py-5">
        <div style={{ height: virtualizer.getTotalSize(), position: "relative" }}>
          {virtualItems.map((item) => {
            const view = pageViews[item.index];
            if (!view) return null;
            return (
              <div
                key={view.pageNumber}
                className="page-wrap absolute left-0 right-0 mx-auto w-fit"
                data-page={view.pageNumber}
                style={{ transform: `translateY(${item.start}px)` }}
              >
                <canvas
                  ref={(el) => {
                    if (el) canvasRefs.current.set(view.pageNumber, el);
                    else canvasRefs.current.delete(view.pageNumber);
                  }}
                  className="block rounded-[2px] shadow-[var(--shadow-sm)] ring-1 ring-[var(--color-line)]"
                  style={{ width: view.width, height: view.height }}
                />
                <div
                  ref={(el) => {
                    if (el) textLayerRefs.current.set(view.pageNumber, el);
                    else textLayerRefs.current.delete(view.pageNumber);
                  }}
                  className="textLayer"
                  style={{ width: view.width, height: view.height }}
                />
                <TraceLayer
                  page={view}
                  items={itemsByPage.get(view.pageNumber) ?? []}
                  selectedIndex={selectedIndex}
                  hoveredIndex={hoveredIndex}
                  onSelect={onSelect}
                  onHover={onHover}
                />
              </div>
            );
          })}
        </div>
      </div>

      {/*
        缩放条。不透明底——它浮在滚动的 canvas 之上，backdrop-filter 在软件
        合成下每帧重算（底下还是不断变化的 canvas），是最贵的一处。
      */}
      <div className="absolute bottom-4 right-4 flex items-center gap-1 rounded-[var(--radius-lg)] border border-[var(--color-line-strong)] bg-[var(--color-surface)] px-2 py-1 shadow-[var(--shadow-md)]">
        <button
          onClick={() => setScale(null)}
          title="按面板宽度铺满"
          className={cn(
            "flex items-center gap-1 rounded-[var(--radius-sm)] px-2 py-1 text-[11px] transition-colors",
            scale === null
              ? "bg-[var(--color-accent)] text-[var(--color-accent-fg)]"
              : "text-[var(--color-ink-muted)] hover:text-[var(--color-ink)]",
          )}
        >
          <Scan className="h-3 w-3" aria-hidden />
          自适应
        </button>
        <span className="h-4 w-px bg-[var(--color-line)]" />
        <button
          onClick={() => setScale((prev) => Math.max(0.5, (prev ?? effectiveScale) - 0.2))}
          aria-label="缩小"
          className="flex min-h-6 min-w-6 items-center justify-center rounded-[var(--radius-sm)] p-1 text-[var(--color-ink-muted)] hover:bg-[var(--color-surface-hover)] hover:text-[var(--color-ink)]"
        >
          <Minus className="h-3 w-3" />
        </button>
        <span className="tnum w-11 text-center font-mono text-[11px] text-[var(--color-ink-muted)]">
          {Math.round(effectiveScale * 100)}%
        </span>
        <button
          onClick={() => setScale((prev) => Math.min(4, (prev ?? effectiveScale) + 0.2))}
          aria-label="放大"
          className="flex min-h-6 min-w-6 items-center justify-center rounded-[var(--radius-sm)] p-1 text-[var(--color-ink-muted)] hover:bg-[var(--color-surface-hover)] hover:text-[var(--color-ink)]"
        >
          <Plus className="h-3 w-3" />
        </button>
        <span className="h-4 w-px bg-[var(--color-line)]" />
        <span className="px-1 font-mono text-[11px] text-[var(--color-ink-subtle)]">
          {pdf.numPages} 页
        </span>
      </div>

      {/* 页面来源：原文（PDF）还是服务端渲染视图（Office）。 */}
      <span className="sr-only">
        页面渲染自{sourceKind === "render" ? "服务端渲染视图（原文为 Office 格式）" : "原文 PDF"}
      </span>
    </div>
  );
}

/**
 * 文本类格式（markdown / txt）的原文视图。
 *
 * 这些格式没有页面，没有 bbox，做不了坐标叠层——它们的「原文对照」就是
 * 源码本身。给行号与等宽字体，让它能跟块列表并排看。
 */
function SourceTextView({ text }: { text: string }) {
  const lines = text.split("\n");
  return (
    <div className="h-full overflow-auto px-6 py-5">
      <div className="mx-auto max-w-3xl rounded-[var(--radius-lg)] border border-[var(--color-line)] bg-[var(--color-surface)]">
        <pre className="overflow-x-auto p-4 font-mono text-[12px] leading-relaxed text-[var(--color-ink-muted)]">
          <code>
            {lines.map((line, index) => (
              <span key={index} className="block">
                <span className="mr-3 inline-block w-8 shrink-0 select-none text-right text-[var(--color-ink-subtle)]">
                  {index + 1}
                </span>
                {line || " "}
              </span>
            ))}
          </code>
        </pre>
      </div>
    </div>
  );
}
