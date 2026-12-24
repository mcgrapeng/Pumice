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
  /** 页面渲染自哪里：原文（PDF）还是服务端渲染视图（Office）。 */
  const [sourceKind, setSourceKind] = useState<"source" | "render">("source");
  /** 文本类格式（markdown/txt）的原文——它们渲染不成 PDF，直接给源码视图。 */
  const [sourceText, setSourceText] = useState<string | null>(null);
  const canvasRefs = useRef<Map<number, HTMLCanvasElement>>(new Map());
  const scrollerRef = useRef<HTMLDivElement | null>(null);
  const currentPageInputRef = useRef<HTMLInputElement | null>(null);

  /** 滚到指定页（1-based）。 */
  const jumpToPage = (pageNumber: number) => {
    const wrap = document.querySelector<HTMLElement>(
      `.page-wrap[data-page="${pageNumber - 1}"]`,
    );
    wrap?.scrollIntoView({ behavior: "smooth", block: "start" });
  };
  /** 文字层容器（每页一个）：pdf.js 把文本 run 铺进去，让 canvas 上的字可选中/可复制/可搜索。 */
  const textLayerRefs = useRef<Map<number, HTMLDivElement>>(new Map());
  /** 未完成的 pdf.js 渲染任务——换缩放前要先 cancel，否则同 canvas 并发渲染会抛错。 */
  const renderTasksRef = useRef<Map<number, { cancel: () => void }>>(new Map());
  const readyRef = useRef(onReady);
  readyRef.current = onReady;

  // 载入原文 PDF。先取原文判断格式：PDF 直接用，Office 才要渲染视图。
  useEffect(() => {
    if (!jobId || !result) return;
    let cancelled = false;
    (async () => {
      setError(null);
      setSourceText(null);
      /**
       * 先取原文，看它是不是 pdf.js 能直接打开的 PDF。
       *
       * 之前是先试 /render 再退回 /source——但 /render 是给 Office 文档用的
       * （服务端把 docx/xlsx/pptx 渲染成 PDF），PDF 任务本身就能渲染，
       * 所以每个 PDF 任务都会白发一次 410。改成按格式选路。
       */
      let payload: { blob: Blob; contentType: string } | null = null;
      let kind: "source" | "render" = "source";
      try {
        payload = await fetchSourceBlob(jobId, "source");
      } catch (err) {
        if (cancelled) return;
        // 原文取不到：可能是 Office 文档（需要渲染视图），再试 /render。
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

      // Office 文档原文 pdf.js 打不开，得用服务端渲染出来的 PDF；
      // 文本类格式（markdown/txt）压根没有页面概念——它们的「原文对照」
      // 就是源码，直接当文本读出来做逐行对照。
      const isPdf = payload.contentType.includes("pdf");
      const isText =
        payload.contentType.startsWith("text/") ||
        /markdown/i.test(payload.contentType);
      if (isText) {
        try {
          setSourceText(await payload.blob.text());
        } catch (err) {
          if (!cancelled) {
            setError(
              `原文读取失败：${err instanceof Error ? err.message : String(err)}`,
            );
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
        // 附加资源；不配它们时 pdf.js 会抛 “Ensure that the ... API parameter
        // is provided”，页子白页。资源随包分发在 /ui/vendor/pdfjs/（离线可用）。
        const assetBase = new URL("./vendor/pdfjs/", window.location.href).href;
        const doc = await pdfjsLib.getDocument({
          data: buf,
          cMapUrl: `${assetBase}cmaps/`,
          cMapPacked: true,
          standardFontDataUrl: `${assetBase}standard_fonts/`,
          wasmUrl: `${assetBase}wasm/`,
          iccUrl: `${assetBase}iccs/`,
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
        const viewport = page.getViewport({ scale });
        canvas.width = Math.floor(viewport.width);
        canvas.height = Math.floor(viewport.height);
        const task = page.render({
          canvas,
          canvasContext: canvas.getContext("2d")!,
          viewport,
        });
        renderTasksRef.current.set(view.pageNumber, task);
        // 文字层：canvas 上的字本质是图片，选不了也搜不到。TextLayer 把
        // 真实文本按 viewport 坐标铺到 canvas 上面（透明），浏览器因此能
        // 选中、复制、Ctrl+F 搜索——这是「解析结果与原页对照」的基本盘。
        // 失败不阻断渲染：文字层只是叠加能力。
        void renderTextLayer(page, view.pageNumber, viewport);
        try {
          await task.promise;
        } catch (err) {
          // 取消引发的 rejection 不是错误（我们自己 cancel 的）。
          const name = (err as { name?: string })?.name;
          if (!cancelled && name !== "RenderingCancelledException") {
            throw err;
          }
        } finally {
          if (renderTasksRef.current.get(view.pageNumber) === task) {
            renderTasksRef.current.delete(view.pageNumber);
          }
        }
        if (cancelled) return;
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
  }, [pdf, pages, scale]);

  // 卸载或换文档时，把未完成的渲染任务取消掉。
  useEffect(() => {
    const tasks = renderTasksRef.current;
    return () => {
      for (const task of tasks.values()) task.cancel();
      tasks.clear();
    };
  }, [pdf]);

  /**
   * 滚轮 / 触控板捧合缩放。
   *
   * 只在按住 Ctrl/⌘ 时接管：不按修饰键的滚轮是滚动页面，抢过来会让长文档
   * 没法翻。触控板捧合在浏览器里就是带 `ctrlKey` 的 wheel 事件，所以两者
   * 用同一条路径。`passive:false` 才能 preventDefault（不然浏览器会先放大
   * 整个页面）。缩放后滚轮位置下的内容会跳——对本工具（看坐标叠层）比
   * “保持光标下的点不动”次要，不做锚点换算。
   */
  useEffect(() => {
    const scroller = scrollerRef.current;
    if (!scroller || !pdf) return;
    const onWheel = (event: WheelEvent) => {
      if (!event.ctrlKey && !event.metaKey) return;
      event.preventDefault();
      const factor = event.deltaY < 0 ? 1.1 : 1 / 1.1;
      setScale((prev) => {
        const next = prev * factor;
        // 与固定档位同下限上限：太小看不清字，太大一页要渲染很久。
        return Math.min(4, Math.max(0.5, Math.round(next * 100) / 100));
      });
    };
    scroller.addEventListener("wheel", onWheel, { passive: false });
    return () => scroller.removeEventListener("wheel", onWheel);
  }, [pdf]);

  /**
   * 选中块时滚到**那个块**，而不是那一页。
   *
   * 之前滚的是 `.page-wrap` 并 `block: "center"`——居中的是整页。一页在
   * 140% 下有 1178px 高，视口只有约 836px，页面顶部 342px 被裁掉；选中
   * 的标题块在页内 y 0.077，落在被裁掉的那半截里。结果是：反白的洞确实
   * 挖出来了，但洞在画面外，看上去整页一起变暗。
   *
   * 现在按选中块的 bbox 换算成页内偏移，直接滚到那个矩形上。若该块没有
   * bbox（无坐标块），退回滚整页。
   */
  useEffect(() => {
    if (selectedIndex == null || !result) return;
    const block = result.content[selectedIndex];
    if (!block) return;
    const wrap = document.querySelector<HTMLElement>(
      `.page-wrap[data-page="${block.page_number}"]`,
    );
    if (!wrap) return;

    const b = block.bbox;
    if (!b) {
      wrap.scrollIntoView({ behavior: "smooth", block: "center" });
      return;
    }

    // bbox 是 0..1 归一化坐标；overlay 的 SVG 与 canvas 等尺寸，
    // 所以页内像素偏移 = 归一化值 × 页面渲染尺寸。
    const canvas = wrap.querySelector<HTMLCanvasElement>("canvas");
    if (!canvas) {
      wrap.scrollIntoView({ behavior: "smooth", block: "center" });
      return;
    }
    const pageH = canvas.height;
    const pageW = canvas.width;
    const top = b.y0 * pageH;
    const left = b.x0 * pageW;

    // 滚动容器是 overflow-auto 的那层，找到它才能用 scrollTo 精确控制。
    const scroller = wrap.closest<HTMLElement>(".overflow-auto") ?? wrap.parentElement;
    if (!scroller) {
      wrap.scrollIntoView({ behavior: "smooth", block: "center" });
      return;
    }
    const scrollerRect = scroller.getBoundingClientRect();
    const wrapRect = wrap.getBoundingClientRect();
    // wrap 相对滚动容器顶部的偏移。
    const wrapTop = wrapRect.top - scrollerRect.top + scroller.scrollTop;
    const wrapLeft = wrapRect.left - scrollerRect.left + scroller.scrollLeft;

    // 目标：让选中块落在视口偏上 1/3 处——上方留白给上下文，下方留白给后续块。
    const target = wrapTop + top - scroller.clientHeight / 3;
    const targetX = wrapLeft + left - scroller.clientWidth / 3;

    scroller.scrollTo({
      top: Math.max(0, target),
      left: Math.max(0, targetX),
      behavior: "smooth",
    });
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

  if (sourceText !== null) {
    return <SourceTextView text={sourceText} />;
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
      <div ref={scrollerRef} className="h-full overflow-auto px-6 py-5">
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
            <div
              ref={(el) => {
                if (el) textLayerRefs.current.set(page.pageNumber, el);
                else textLayerRefs.current.delete(page.pageNumber);
              }}
              className="textLayer"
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

      {/* 缩放与页码导航 */}
      <div className="glass absolute right-4 bottom-4 flex items-center gap-2 rounded-lg px-2 py-1">
        <div className="flex items-center gap-1">
          {[0.9, 1.1, 1.4, 1.8, 2.4].map((s) => (
            <button
              key={s}
              onClick={() => setScale(s)}
              className={cn(
                "rounded px-2 py-1 font-mono text-[11px] transition-colors",
                Math.abs(scale - s) < 0.005
                  ? "bg-[var(--color-primary)] text-white"
                  : "text-[var(--color-fg-muted)] hover:text-[var(--color-fg)]",
              )}
            >
              {Math.round(s * 100)}%
            </button>
          ))}
        </div>
        <span className="h-4 w-px bg-[var(--color-border)]" />
        {/* 页码跳转：页多时靠滚动找页不现实，直接填页号回去。 */}
        <form
          className="flex items-center gap-1"
          onSubmit={(event) => {
            event.preventDefault();
            if (!pdf) return;
            const target = currentPageInputRef.current?.value ?? "";
            const n = Number.parseInt(target, 10);
            if (!Number.isFinite(n)) return;
            jumpToPage(Math.min(Math.max(n, 1), pdf.numPages));
          }}
        >
          <input
            ref={currentPageInputRef}
            type="text"
            inputMode="numeric"
            aria-label="跳转页码"
            defaultValue={1}
            onKeyDown={(event) => {
              if (event.key === "Enter") {
                event.currentTarget.form?.requestSubmit();
              }
            }}
            className="w-9 rounded bg-transparent px-1 py-1 text-right font-mono text-[11px] text-[var(--color-fg)] outline-none focus:bg-[var(--color-surface-raised)]"
          />
          <span className="font-mono text-[11px] text-[var(--color-fg-subtle)]">
            / {pdf?.numPages ?? 0}
          </span>
        </form>
      </div>

      {/* 页面来源：原文（PDF）还是服务端渲染视图（Office）。 */}
      <span className="sr-only">
        页面渲染自{sourceKind === "render" ? "服务端渲染视图（原文为 Office 格式）" : "原文 PDF"}
      </span>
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
      <div className="mx-auto max-w-3xl rounded-md border border-[var(--color-border)] bg-[var(--color-surface)]">
        <pre className="overflow-x-auto p-4 font-mono text-[12px] leading-relaxed text-[var(--color-fg-muted)]">
          <code>
            {lines.map((line, index) => (
              <span key={index} className="block">
                <span className="mr-3 inline-block w-8 shrink-0 select-none text-right text-[var(--color-fg-subtle)]">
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
