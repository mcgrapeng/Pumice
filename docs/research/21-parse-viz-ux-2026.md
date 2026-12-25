# 21 · 解析过程的视觉体验与交互范式（2026-12-25）

用途：为「解析过程要有极优秀的视觉体验」找可借鉴的真实开源实现，并把交互清单落到 Pumice 现有 `/ui/api/*` 与 SSE 契约上。回答四件事：① 参考系里谁真的做了「过程可视化」，具体在哪个文件、怎么做的；② 12 条以上交互清单，每条写清数据依赖能否支撑；③ 无 GPU 客户机上哪些效果会掉帧、降级策略是什么；④ research/15 的服务端契约还缺什么。

**取证边界**（2026-12-25 当日）：`gh api` 仓库元数据（stars / pushed_at / license / archived）、`gh api .../contents/<path>` 读上游源码原文、npm registry 元数据（version / license / unpackedSize / time.modified）、解包 npm tarball 扫产物里的外网 host、MDN `browser-compat-data` 核浏览器下限、`node_modules` 内读 pdfjs-dist / framer-motion / react-dom 源码、本仓 `frontend/src` 与 `src/pumice` 定点读。**未实跑**任何构建或浏览器。证据分级：`[已核验]` 一手来源逐字核过；`[文档声称]` 上游写了未实跑；`[厂商自测]` 不作客观结论用；`[仓内]` 本仓源码。

---

## 一、结论摘要

| # | 结论 | 分档 |
|---|---|---|
| 1 | **MinerU WebUI 是唯一把「结果↔原文溯源」做成完整交互范式的开源解析产品**，且实现全部是可直接读的 vanilla JS（`webui/mineru_webui/resources/pdf_preview/trace.mjs` 618 行 + `preview_scroll.js` 45 行）。它的六个机制——归一化 bbox 百分比定位、命中层与布局层分离、跨页合并连线走 body 级 SVG + rAF 合批、标签避让、从页框反算滚动终点（不等命中层）、状态从文档重建而非持 DOM 引用——都是 Pumice 现在缺的 | 已核验 |
| 2 | **上游没有第二家做「解析过程」的过程动画**。docling-serve 只有轮询 + 静态 timings 徽章；RAGFlow 进度是快照轮询；chunkr 进度是自由文本；MinerU 的过程只有「本地秒表 + 排队圆点」（`gradio_status_timer.js`）。**「逐页进度网格 / 版面框生长 / 块流式出现」在开源解析产品里没有先例**，Pumice 要自己设计，参考系只能取自标注工具与流水线 UI | 已核验 |
| 3 | **标注工具这一档没有可直接抄的 bbox 叠加**：Label Studio 的 `Pdf.jsx` 至今是 `<embed>`（无叠加层）；doccano 用 konva（Vue2/Nuxt2 栈）；Argilla 全仓无 PDF 渲染；napari 是 Qt+vispy（GPU）。真正可抄的叠加层只有两处：docling-ts 的 `ImgPage.ts`/`ImgTrace.ts`（MIT）与 MinerU 的 `trace.mjs` | 已核验 |
| 4 | **「跨页表合并」有现成视觉语言**：MinerU 用「前块右下角 → 后块左上角」的线段 + 中点标签表示同一结果块由多个物理来源合并，线段画在覆盖滚动视口的独立 SVG 上、整段在视口外时不建 DOM。这正好回答 Pumice 的跨页表问题 | 已核验 |
| 5 | **大文档性能的真解法在 EmbedPDF 的瓦片金字塔**（`packages/plugin/render/src/{paint-plan,strategy,tile-manager}.ts`）：需求对象 `PageViewDemand{desiredDeviceWidth, visibleRect, velocity}` → 计划 `TilePaintPlan{engaged, paint[], fetching[], stamp}`，只在已解析的栅格里绘制、遮挡即释放、epoch 失效整体丢弃。pdf.js 官方 viewer 的对应机制是 `DEFAULT_CACHE_SIZE=10` + `max(10, 2*可见页+1)` 的页缓冲 + 30 s 空闲清理 | 已核验 |
| 6 | **本仓已领先的两处不要重做**：pdf.js 文本层已实现（`DocumentViewport.tsx:273 renderTextLayer` + `index.css .textLayer`），`cmaps/standard_fonts/wasm/iccs` 已随包（`src/pumice/ui/vendor/pdfjs` 3.8 MB，`DocumentViewport.tsx:141-147` 传四个 URL）——research/14 记的「资源未进产物」缺口已闭合。ECharts 也已改按名导入（`Chart.tsx:19-27` 走 `echarts/lib/chart/*`），实测 dist gzip 0.915 MiB | 已核验（仓内） |
| 7 | **过程遥测只有终态快照，没有运行中事件**：`worker._record_progress` 在 `kernel.parse_with_meta` 返回后才写 `tasks.progress`，内核仍是一次性 `communicate`（`kernel/runner.py:177`），全仓无 `progress.jsonl` / `on_progress`。所以「看着它跑」目前做不出来——这是服务端契约的第一缺口 | 已核验（仓内） |
| 8 | **失败任务完全看不到过程**：`worker._fail`（`:275-302`）不写 progress，只有 Prometheus 计数。research/15 §3.4 说的「失败任务也要能看过程」未落地 | 已核验（仓内） |
| 9 | **前端有一处真 bug**：`ProcessPanel.tsx:81` 读 `tier.plugin`，而 `router.py:146/182/236` 写的是 `engine`——降级链每档都显示成「档 N」，引擎名永远不出现 | 已核验（仓内） |
| 10 | **动效库不必再加，但要改用法**：`motion` 已在栈内（MIT，15.0.3）；它的组件动画**不自动尊重** `prefers-reduced-motion`（`MotionConfigContext` 默认 `reducedMotion:"never"`，`useReducedMotionConfig` 只被 `useAnimate` 消费），本仓 8 个用 `motion` 的文件里只有 3 个调 `useReducedMotion`。`number-flow`（MIT，8,010★）默认尊重动效偏好且页面不可见时暂停，是「数字滚动」的更省事替换；GSAP 许可不是 SPDX（`Standard 'no charge' license`）过不了白名单 | 已核验 |

---

## 二、参考实现总表

四档结论：**采用 / 可选插件 / 仅借鉴 / 否决**。活跃度 = `pushed_at`（`gh api repos/<o>/<r>`，2026-12-25 取）。

### 2.1 文档与版面标注查看

| 项目 | stars / pushed / license | 关键路径 | 借鉴点 | 结论 |
|---|---|---|---|---|
| **MinerU WebUI** | 85,674 / 2026-12-24 / `LicenseRef-MinerU-Open-Source-License`（`webui/LICENSE.md`：Apache-2.0 + MAU>1 亿或月营收>2000 万美元须另购商用授权 + 在线服务署名义务） | `webui/mineru_webui/resources/pdf_preview/trace.mjs`、`preview_scroll.js`、`gradio_trace.js`、`gradio_trace_html.js`、`gradio_outline.js`、`gradio_status_timer.js`、`artifacts.py:232-289` | 溯源层全部机制（见 §3.1）；目录面板；本地秒表 | **仅借鉴**（代码是 vanilla JS 且绑 Gradio iframe/postMessage 协议；许可是带附加条款的自定义许可，不进默认栈） |
| **docling-ts** | 38 / 2026-12-24 / MIT | `docling-components/src/img/ImgPage.ts`、`ImgTrace.ts`、`item/index.ts` | `clippath` 逐块挖洞 + `vector-effect="non-scaling-stroke"`；`normalBbox()` 单一坐标归一函数；trace 双描边（halo+trace）带箭头 marker | **仅借鉴**（38★ 的 0.0.x 包；本仓 `TraceLayer.tsx` 已实现同构且更克制） |
| **pdf.js** | 54,320 / 2026-12-25 / Apache-2.0 | `web/pdf_viewer.js`、`pdf_rendering_queue.js`、`pdf_page_view.js`、`base_pdf_page_view.js`、`pdf_thumbnail_view.js`、`pdf_find_controller.js`、`ui_utils.js`、`pdf_viewer.css` | 页缓冲与可见页计算、30 s 空闲清理、渲染优先级（页先于缩略图）、`intent:"display"`、取消级联、`getVisibleElements` 二分、`contain: strict/content` | **采用（已在）**；viewer 类**可选插件**（见 §3.5 的三个硬约束） |
| **Hypothesis client** | 744 / 2026-12-17 / BSD-2-Clause（`package.json`；`LICENSE` 是 BSD-2 + 一段 MIT 文本） | `src/annotator/highlighter.ts`、`anchoring/pdf.ts`、`anchoring/text-in-rect.ts` | 高亮形状用 `calc(百分比 − 固定描边px)`，缩放时不漂移；重锚定用 TextQuote/TextPosition 选择器 + `pageTextCache`/`quotePositionCache`；**「原文变了之后高亮还指对了没有」是它的一等公民** | **仅借鉴**（锚定思路可用于「换引擎重解析后，同一块还能对上吗」） |
| **OpenSeadragon** | 3,554 / 2026-12-16 / BSD-3-Clause | `src/navigator.js`、`tilecache.js`、`tiledimage.js`、`openseadragon.js:1525`、`viewer.js:187-192` | 缩略导航器（小视口 + 可交互框）；coverage 字典 `[level][x][y]` 决定「哪级已铺满」；`maxImageCacheCount=200`；drawer 候选 WebGL→canvas 回退 | **仅借鉴**（深图查看器；Pumice 的页面是矢量 PDF，瓦片化收益小） |
| **EmbedPDF** | 4,737 / 2026-12-24 / `packages/` Apache-2.0；`cloudpdf/server` 是 **FCL-1.0-ALv2**（`LICENSING.md`） | `packages/plugin/render/src/{paint-plan,strategy,tile-manager,tiles}.ts` | 需求/计划分离、遮挡释放、epoch 失效、`MAX_IN_FLIGHT=8` 背压 | **仅借鉴**（只读 `packages/` 的设计；不引包——`@embedpdf/core` 1.5 MB unpacked 且整套插件体系与本仓 pdf.js 手写层重叠） |
| **CVAT** | 17,353 / 2026-12-24 / MIT | `cvat-ui/src/components/annotation-page/canvas/grid-layout/{canvas-layout.tsx,canvas-layout.conf.tsx}`、`cvat-canvas/src/typescript/canvasView.ts` | 多视图网格 + `shift+v` 单视图全屏；`hiddenZLayers` 按层隐藏 | **仅借鉴**（konva 栈，React 18） |
| **Mirador** | 629 / 2026-12-18 / Apache-2.0 | `src/components/GalleryView.jsx`、`CanvasAnnotations.jsx` | 缩略图网格；批注列表 hover/select 双向 + `window.getSelection()` 非空时不触发选中 | **仅借鉴** |
| **Universal Viewer** | 576 / 2026-12-23 / MIT（`LICENSE.txt` + `package.json`） | — | 无针对性可抄点 | **仅借鉴** |
| **Label Studio** | 28,924 / 2026-12-25 / Apache-2.0 | `web/libs/editor/src/tags/object/{Pdf.jsx,PagedView.jsx,Table.jsx}`、`Paragraphs/Phrases.jsx` | **反例**：`Pdf.jsx` 只有 `<embed src=… type="application/pdf">`；`Table.jsx` 是 antd Table + papaparse | **仅借鉴**（分页与 hotkey 组织方式）；它的 PDF 标注不可抄 |
| **doccano** | 10,834 / 2026-12-22 / MIT | `frontend/components/tasks/boundingBox/{VBoundingBox.vue,VRectangle.vue}` | konva `v-stage` + `v-transformer` 的框编辑 | **仅借鉴**（Vue2/Nuxt2 + konva 8） |
| **Argilla** | 5,251 / 2026-12-21 / Apache-2.0 | `argilla-frontend/components/features/annotation/*` | **反例**：全仓无 PDF 渲染（代码搜索 `pdf` 只命中 Python 侧 markdown/media） | **否决**（无能力可借鉴） |
| **napari** | 2,838 / 2026-12-23 / BSD-3-Clause | `pyproject.toml:78` `vispy>=0.17` | **反例**：Qt + vispy，桌面 GPU 应用 | **否决**（形态不适用） |
| **Recogito-js** | 405 / **2025-09-30（archived）** / BSD-3-Clause | — | — | **否决**（已归档） |
| **react-pdf-highlighter** | 1,416 / **2024-11-22** / MIT | `src/components/HighlightLayer.tsx`、`src/lib/{coordinates,optimize-client-rects}.ts` | `viewportToScaled` 坐标换算；合并相邻 client rects | **否决**（两年未更新，React 18 时代；RAGFlow 锁 `^6.1.0` 也没救） |

### 2.2 解析产品自带界面

| 项目 | stars / pushed / license | 关键路径 | 借鉴点 | 结论 |
|---|---|---|---|---|
| **docling-serve UI** | 1,982 / 2026-12-15 / MIT | `ui/src/components/{ResultView.tsx,DocumentView.tsx}`、`ui/src/lib/document.ts` | `ResultView.tsx:133-136` 五行把 `timings` 按 `times` 求和排序取 Top-6 做徽章；`DocumentView.tsx:12` web components 首次使用时动态 `import()`；`useEffect` 清理里 `revokeObjectURL` | **仅借鉴**（技术栈与本仓几乎同构：React 19.3 + Vite + Tailwind + sonner） |
| **Marker** | 41,340 / 2026-12-23 / Apache-2.0（权重 modified OpenRAIL-M） | `marker/renderers/__init__.py` | `page_stats` 的「每页按类型计数」 | **仅借鉴**（无前端） |
| **Unstructured** | 16,027 / 2026-12-25 / Apache-2.0 | — | 无前端 | **否决**（无界面） |
| **Documind**（`DocumindHQ/documind`） | 1,527 / **2025-05-15** / NOASSERTION | — | — | **否决**（停更 19 个月） |
| **chunkr**（`lumina-ai-inc/chunkr`） | 4,160 / 2026-09-09 / **AGPL-3.0** | `core/src/models/task.rs` | 自由文本进度是反面教材 | **否决**（AGPL） |

### 2.3 过程与流水线可视化

| 项目 | stars / pushed / license | 关键路径 | 借鉴点 | 结论 |
|---|---|---|---|---|
| **Temporal UI** | 455 / 2026-12-23 / MIT | `docs/timeline-architecture.md`、`src/lib/components/lines-and-dots/{workflow-timeline.svelte,timeline-graph/timeline.svelte.ts,timeline-scale.svelte.ts}`、`src/lib/services/grouped-event-buffer.ts` | **「事件是权威、分组是派生」**：事件存一份（`events[eventId-1]`），分组只是轻量记录、按需物化；乱序到达先到先建组；单一去重守卫；未变的组返回同一对象（引用稳定→不重渲染）。Pumice 的逐页事件天然乱序（docling 注释同款），这套模型直接适用 | **仅借鉴**（Svelte；文档本身就是设计说明） |
| **Trigger.dev** | 17,013 / 2026-12-23 / Apache-2.0 | `apps/webapp/app/components/run/RunTimeline.tsx`、`runs/v3/LiveTimer.tsx` | 时间线项的**状态×形态**矩阵：`complete/error/inprogress/delayed` × `start-cap/dot-hollow/dot-solid/end-cap-thick/end-cap`，连线 `light/normal/open`（`open` = 还没开始的虚线缺口）；`LiveTimer` 250 ms 轮询、到 `endTime` 自清 | **仅借鉴** |
| **Langfuse** | 39,032 / 2026-12-25 / MIT（`ee/` 另有许可） | `web/src/features/traces/components/{TraceTree.tsx,VirtualizedTree.tsx,VirtualizedTreeNodeWrapper.tsx}` | 虚拟化树 + **树形骨架屏**（`LOADING_ROWS` 预置 8 行带 depth/treeLines 的占位，加载态就有树的形状）；`maxVisualDepth` 上限防 1400 层深树把行内容挤出视口 | **仅借鉴** |
| **Arize Phoenix** | 12,799 / 2026-12-25 / **Elastic License 2.0** | `js/app/src/components/trace/{TraceTree.tsx,TraceTreeEdges.tsx,traceTreeStyles.ts}`、`components/timeline/TimelineBar.tsx` | 树连线是纯 CSS `div`（`SpanTreeEdge`/`SpanTreeEdgeConnector`，`aria-hidden`），不是 SVG；行高/标题高全走 CSS 变量 | **仅借鉴**（ELv2 不可进默认栈，只读设计） |
| **Jaeger UI** | 1,555 / 2026-12-25 / Apache-2.0 | `packages/jaeger-ui/src/components/TracePage/TraceTimelineViewer/{store.timeline.ts,TimelineScrollbar.tsx}` | 交互态全进 zustand store（`collapsedSpanIDs`、`detailStates`、`spanFilter`）→ 换文档时只清 ephemeral 字段；时间轴滚动条 `MIN_THUMB_WIDTH_PX=16` + clamp + ResizeObserver | **仅借鉴** |
| **Dagster** | 16,585 / 2026-12-23 / Apache-2.0 | `js_modules/ui-core/src/runs/{RunTimeline.tsx,batchRunsForTimeline.ts}` | `useVirtualizer` + 固定 `ROW_HEIGHT=32`；同状态连续 run 合并成批（`batchRunsForTimeline`）——2000 页里连着 300 页同档时不必画 300 个格子 | **仅借鉴** |
| **Airflow** | 48,064 / 2026-12-25 / Apache-2.0 | `airflow-core/src/airflow/ui/src/layouts/Details/Grid/Grid.tsx` | run 网格用 `useVirtualizer`；`useGridTISummariesStream` 流式摘要 | **仅借鉴** |
| **Prefect** | 24,376 / 2026-12-24 / Apache-2.0 | `ui/src/components/FlowRunGraphs.vue` | Vue 3 栈，无针对性 | **仅借鉴** |
| **Inngest** | 6,149 / 2026-12-25 / **SSPL-1.0 + Apache-2.0 Future** | `ui/apps/dashboard/src/components/RunDetails/RunDetails.tsx` | `pollInterval=1000` 的一屏式 run 详情 | **否决**（SSPL） |
| **BullMQ / bull-board** | 9,701 / 3,550 / 2026-12-25 / MIT | `packages/ui/src/components/{JobCard,LatencyChart,JobFlow}` | 队列看板形态 | **否决**（绑 Redis/BullMQ，Pumice 队列是 SQLite） |
| **React Flow（xyflow）** | 39,486 / 2026-12-23 / MIT | `packages/react/dist/index.js` | 节点图画布 | **否决**（产物含 `https://reactflow.dev/` 字符串常量（`F("React Flow","https://reactflow.dev/")`），会踩 `check-external-refs.py`；且 50.8 KB gz + zustand/classcat/@xyflow/system 依赖换不到「质检台」需要的东西） |
| **elkjs**（`kieler/elkjs`） | 2,965 / 2026-12-18 / **EPL-2.0 OR GPL-3.0-or-later** | — | 分层布局 | **否决**（许可不在 `default_licenses`；npm 0.12.2 unpacked 8.2 MB） |
| **dagre**（`@dagrejs/dagre`） | 5,897 / 2026-12-11 / MIT | `dist/dagre.esm.js`（17.4 KB gz，产物零外网串） | 有向图分层布局 | **可选插件**（只在真要画「降级链拓扑图」时引；当前 `tiers[]` 是线性链，列表足够） |

### 2.4 动效编排

| 库 | 版本 / license / 活跃 | 实测体积（库 dist，gzip -9） | 产物外网串 | 结论 |
|---|---|---|---|---|
| **motion** | 15.0.3 / MIT / 2026-12-24 | 已在产物（`motion-*.js` 44,989 B gz） | 无（`motion.dev` 在白名单） | **采用（已在）**；`motion/react-animate-view` 的 `AnimateView`（`framer-motion/animate-view`）**可选**：要求 React ≥19.3（本仓 19.3.1 满足），浏览器不支持时 React DOM 的 `startViewTransition` 有 `try/catch` 退路（`react-dom-client.development.js:24468`），安全 |
| **number-flow** | 0.6.2 / MIT / repo 2026-09-20，8,010★ | `@number-flow/react` 四块合计 ≈ 9.1 KB gz（lite 4,586 + ssr 1,828 + client 2,292 + index 433）+ `esm-env`（MIT，3.8 KB unpacked） | `developer.mozilla.org`（注释内）、`github.com` | **可选插件**：默认 `respectMotionPreference = true`、页面不可见时暂停（`lite.mjs:83/114`），比自写 rAF `Ticker` 更省事；需登记 3 个包 |
| **anime.js** | 5.1.0 / MIT / 2026-12-16，76,472★ | `anime.esm.min.js` 45,526 B gz | **零**（min 产物内无 host） | **可选插件**：时间线 + SVG `drawable`/`motionpath` 是「版面框生长」「阅读顺序连线」的现成引擎；但 45 KB gz 对 1 MB 预算偏贵，且 `motion` 已能覆盖 |
| **GSAP** | 3.15.1 / **`Standard 'no charge' license`** / 2026-11-04，32,988★ | — | — | **否决**（npm `license` 字段不是 SPDX，`collect-runtime-licenses.py` 精确比对会报 `bad_license`；许可含「不得用于与 Webflow 可视化建站竞争的产品」条款） |
| **@formkit/auto-animate** | 0.11.0 / MIT / 2026-11-23 | `index.min.js` 4,320 B gz | 产物内无（`cdn.formk.it` 只在 README） | **可选插件**：列表增删一行式过渡；本仓已有 `motion` 时边际收益低 |
| **react-bits** / **animate-ui** | 55,005 / 5,554 | — | — | **否决**（两者都是 **MIT + Commons Clause**，禁止单独再分发组件本身；`gh api` 报 `NOASSERTION`） |
| **View Transitions（原生）** | — | 0 | — | **渐进增强**：BCD 实测 `startViewTransition` chrome 111 / safari 18 / **firefox 144**——本仓 `firefox >=128` 覆盖不到 128–143，必须走 React 的 catch 退路或 CSS 兜底 |
| **CSS `animation-timeline`** | — | 0 | — | **否决**（chrome 115 / **safari 26** / firefox 159，远超下限） |
| **CSS `content-visibility`** | — | 0 | — | **仅借鉴**（chrome 85 / **safari 18** / firefox 125）：Safari 15–17 没有，本仓只在 `.table-host[data-large="1"] tbody tr` 用了，行为正确（不支持即忽略） |

### 2.5 大文档性能（已核验的机制）

| 机制 | 上游路径 | 做法 |
|---|---|---|
| 页缓冲 + 可见页 | `pdf.js web/pdf_viewer.js:78,1988,1375` | `DEFAULT_CACHE_SIZE=10`；`newCacheSize = max(10, 2*numVisiblePages+1)`；`PDFPageViewBuffer` 淘汰离屏页 |
| 可见页计算 | `pdf.js web/ui_utils.js:446-565` | `getVisibleElements` 先二分定位首个可见元素，再线性扫，算每页 `visibleArea` 与占比 |
| 渲染优先级 + 空闲清理 | `pdf.js web/pdf_rendering_queue.js:24,69-93` | `renderHighestPriority` 先页后缩略图；`onIdle` 在 30 s 后触发清理 |
| 取消级联 | `pdf.js web/pdf_page_view.js:857-902` | `cancelRendering` 连带取消 textLayer / annotationLayer / drawLayer / annotationEditorLayer / xfaLayer |
| 缩略图离屏绘制 | `pdf.js web/pdf_thumbnail_view.js:59-67,227-229` | `new OffscreenCanvas(w,h)` + `getContext("2d",{alpha:false})`；固定 `THUMBNAIL_WIDTH` 反算 scale |
| 需求/计划分离 | `EmbedPDF plugin/render/src/paint-plan.ts` | `PageViewDemand`（期望设备宽度 + 可见矩形 + 滚动速度）→ `TilePaintPlan`；`samePageViewDemand()` 让每帧新建的需求对象只在真变了才重排 |
| 遮挡释放 + epoch | `EmbedPDF plugin/render/src/tile-manager.ts:41-70` | `MAX_IN_FLIGHT=8`；被更清晰瓦片盖住的旧栅格退出绘制列表但留在 store（降级不淘汰）；invalidation bump 时旧 epoch 整体丢弃 |
| 合成层隔离 | `pdf.js web/pdf_viewer.css:152,155,262` | `contain: content` / `contain: strict` |
| 缩略导航器 | `OpenSeadragon src/navigator.js` | 独立小视口 + 可交互框，`maxImageCacheCount=200`（`openseadragon.js:1525`） |

---

## 三、逐项证据

### 3.1 MinerU 溯源层（`trace.mjs`，618 行，vanilla JS）——最值得抄的六个机制

1. **归一化 bbox → 百分比定位**：`placeRegion(node, bbox)`（`:167-172`）只写 `left/top/width/height` 的 `%`。缩放、改 DPR、换页尺寸都不需要重算像素。
2. **命中层与布局层分离**：命中层是每块一个 `<button>`（`:404-424`，带 `aria-label="来源 · 页码 · 类型 · 序号"`、合并块加 `aria-description`）；布局层 `mineru-layout-layer` 是 `aria-hidden` 的纯视觉框（`:361-363`）。「正文过滤掉的区域」另给一个 `role="img"` + `tabIndex=0` 的只读 inspector（`:388-400`）——**被过滤掉的东西仍可被检查**。
3. **跨页合并连线**：一个挂在 `document.body` 上的独立 SVG（`:41`），覆盖整个滚动视口，线段从前块右下角到后块左上角（`:121-126`），两端各一个 `r=2.5` 的圆点，中点放标签；**整段在视口外时直接不建 DOM**（`:127-129`）；一帧内 hover/滚动/缩放/pdf.js 重绘共用一次几何测量（`scheduleConnections` → 单个 rAF，`:155-158`）；线段颜色取前一块的类型色（`:131`）。
4. **标签避让**：`positionLabels`（`:204-234`）按「展开态优先」排序，只与同一行附近的标签比较，沿框上沿找空位，冲突时右移。
5. **从页框反算滚动终点**：`finishNavigation`（`:298-325`）用 `viewer.getPageView(pageIdx).div.getBoundingClientRect()` + 归一化 bbox 直接算 `scrollTop/scrollLeft`，把选中块居中（`max(16, (clientHeight - min(height, clientHeight-32))/2)`），**不等命中层挂载**；滚完后若 pdf.js 的 `currentPageNumber` 没跟上，显式设一次再在同一帧把滚动位置恢复（`:318-323`）。
6. **状态从文档重建，不持 DOM 引用**：`updateSelection`（`:247-287`）每次从 `selectedId/selectedSourceKey/hoveredBox/focusedBox` 重算全部 class 与 `--trace-color`；注释原话「重绘时从文档状态恢复选中样式，避免依赖已销毁的 DOM 引用」。`inspectOnFocus`（`:272-294`）对 `pointerenter/pointermove/focus/blur` 统一入口，已销毁元素自动失效。

配套的 `preview_scroll.js`（45 行）是**滚动动画的最小正确实现**：`duration = min(360, 190 + 80*sqrt(距离/容器高))`；每帧用**初始位置 + 单调时间**求值（丢帧不拖长）；`prefers-reduced-motion` 或距离 <1 px 时直接 `behavior:"instant"`；用户接管时 `cancel()` 返回「是否打断了未完成的动画」，调用方据此丢弃待定位请求。

`gradio_trace.js`（114 行）是父页面协调器：两个 iframe 之间用 `postMessage` 通信，消息带 `channel/documentId/sourceId`，**只接受来自自己 iframe 且 origin 匹配的消息**；`reset()` 在切换文档或重提时立刻让旧来源与待定位请求失效；页码联动（`page-sync`）是**用户可关的开关**，不是默认强绑。

`artifacts.py:232-289` 的 `_add_trace_preview` 注入 `layoutRegions`（来自 `docvortex.visualization.collect_layout_regions`）、`initialPageIdx`、`pdfPageSync`；`LayoutRegion{page_idx, block_index, child_path, bbox, type, index, color}`（`DocVortex src/docvortex/visualization.py:57-79`）——**物理来源的身份是「页 + 顶层块号 + 子路径」，跨页合并后仍能精确关联**。这是 Pumice 缺的字段（见 §6）。

### 3.2 Hypothesis：锚定与重锚定

`highlighter.ts:44-72` 的 `highlightShape`：位置用百分比、宽高用 `calc(${width*100}% - ${2*borderWidth}px)`，注释写明「这样在页面缩放时高亮仍与锚点元素对齐」。`anchoring/pdf.ts` 的重锚定走 TextQuote（引文）+ TextPosition（偏移）双选择器，带 `pageTextCache`（页文本 Promise 缓存）与 `quotePositionCache`（`{quote}:{offset}` → 位置）。对本仓的用处：**换引擎重解析后，同一个「块」还能不能对上**——现在 `content[]` 只有数组下标，两次解析的下标没有稳定关系。

### 3.3 Temporal UI：乱序事件流怎么组织

`docs/timeline-architecture.md` 的五条 tenets：一份存储一份拷贝（`events[slot]`）、分组零成本（`LazyGroup` 就是记录本身，够过滤/排序/布局）、只物化要渲染的、单一去重守卫（`if (events[slot]) return false`）、身份跟随内容（未变的组返回同一对象）。事件 ID 是无洞序列所以 ID 即下标；「若 ID 稀疏，数组只是有洞，每次读都跳过空槽，代价是内存而非正确性」。两个来源（双向 fetch + live poll）并发写入同一个 `ingestHistoryEvent`，**组由先到的成员创建**，所以没有事件需要等它的组存在。

Pumice 的 `pages[]` 天然乱序（router 按页填 `filled`，档位越往后补的页越晚），这套模型直接适用。

### 3.4 流水线 UI 的三条可迁移做法

- **状态×形态矩阵**（Trigger.dev `RunTimeline.tsx:14-33`）：把「状态」与「形状」解耦成两个正交枚举，一条时间线项可以是「进行中 + 空心点」「延迟 + 虚线缺口」。Pumice 的逐页格子同理：档位（0/1/2）× 结果（filled/escalated/fallback/unfilled）不该挤进一个色块。
- **树形骨架屏**（Langfuse `TraceTree.tsx:38-47`）：加载态预置带 `depth`/`treeLines`/`isLastSibling` 的 8 行占位。Pumice 的逐页网格在页数未知时也该先铺一片「未定」的格子，而不是一根进度条。
- **批合并**（Dagster `batchRunsForTimeline`）：连续同状态合并成一批。2000 页文档里连着 300 页同档同结果时，网格画 300 格不如画一段。

### 3.5 pdf.js viewer 类：三个硬约束（本轮核验）

1. **npm 包里没有缩略图与目录查看器**：`node_modules/pdfjs-dist/web/` 只有 `pdf_viewer.mjs`（322,241 B / 71,690 B gz）+ `pdf_viewer.css`（168,800 B / 25,333 B gz）。`pdf_viewer.mjs` 的 export 列表含 `PDFViewer / PDFSinglePageViewer / PDFFindController / PDFPageView / TextLayerBuilder / EventBus / SimpleLinkService / RenderingStates`，但 `grep PDFThumbnailViewer` 与 `grep PDFOutlineViewer` **均为 0**。要缩略图/目录只能自己写（缩略图用 `page.render` 到小 canvas；目录用 `pdf.getOutline()` + `pdf.getDestination()`，两者在 `build/pdf.mjs` 里都有）。
2. **viewer 依赖 l10n**：包内有 `class L10n`（`:3596`），而 npm 包**不含任何 `.ftl` 文件**。用 `PDFViewer` 就得自己喂 l10n 或只用不依赖文案的子集。
3. **worker 渲染是可选且有前置条件**：`RendererWorker.isAvailable`（`pdf.mjs:15526-15527`）要求 `rendererSrc` 或 `rendererPorts` + `OffscreenCanvas` + `document.fonts`；`pdf.renderer.min.mjs` 121,785 B / 36,000 B gz，产物内只有 `apache.org`。**注意 `enableHWA` 默认 false**（`pdf.mjs:7944-7948`，`CanvasFactory` 用 `willReadFrequently: !enableHWA`）——即默认走软件 canvas 路径；`canvasMaxAreaInBytes` 默认 `-1`（不限）。

外网串核验：`pdf_viewer.mjs` 与 `pdf.min.mjs` 内的 host 只有 `example.com / apache.org / mozilla.org / w3.org / foo.bar`，全在 `check-external-refs.py` 白名单里。

---

## 四、交互清单（14 条）

数据依赖列写「现有 `/ui/api/*` + SSE 能否支撑」：**✅ 够** / **⚠️ 缺字段** / **❌ 需新事件或端点**。

**1. 上传与排队**
- 视觉表现：投放区接收多文件后，列表里每行三态（待提交 / 排队中 / 解析中），排队中显示「前面还有 N 个」或至少显示已等待时长；被拒文件单独一行给错误码（不混进成功列表）。
- 触发时机：投放 / 选文件 / 批量提交返回 / 每 2–5 s 轮询。
- 数据依赖：⚠️ `POST /ui/api/jobs/batch` 已返回 `{jobIds, rejected[{fileName, code, message}]}`（`ui_api.py:193-266`）✅；但**队列位置与等待时长拿不到**——`queue.lease` 写了 `started_at`（`queue.py:307`）却没进 `job_body`/`_summary`，`count_active` 只给 (running, queued) 两个数。
- 参考路径：MinerU `gradio_status_timer.js`（排队圆点 + 本地单调时钟，不读服务端耗时）；Trigger.dev `RunTimeline.tsx` 的 `open` 虚线缺口 = 「还没开始」。
- 复杂度：低（前端 + `job_body` 加 `startedAt` 一个字段）。

**2. 逐页进度网格**
- 视觉表现：一片按页号排的格子（每行 N 个自适应），格子状态 = 档位色 × 结果（已填 / 已升档 / 兜底 / 未填 / 失败）；页数未知时先铺「未定」占位（树形骨架思路）；连续同状态合并成一段。
- 触发时机：SSE 每来一批新页事件就点亮对应格子；终态后一次性补齐。
- 数据依赖：❌ **运行中拿不到逐页事件**——`worker._record_progress` 在解析返回后才写（`worker.py:185-192`），内核是 `communicate`（`runner.py:177`），无 `progress.jsonl`。终态后 `progress.pages[]` ✅（含 `page/engine/tier/outcome/reason/counts`，`durationMs` 恒为 `None`）。
- 参考路径：Temporal `docs/timeline-architecture.md`（乱序事件、组按需物化）；Langfuse `TraceTree.tsx:38-47`（骨架）；Dagster `batchRunsForTimeline`；docling `progress.py` 注释「用 `completed_pages` 而不是 `page_no` 驱动进度条」。
- 复杂度：高（需先做 §6-G1 的 live 通道）。

**3. 版面框扫描与生长动画**
- 视觉表现：解析中在原文页面上，框沿阅读顺序依次「长出来」（描边从 0 到全长 + 极淡填充淡入），每页最多同时 N 个；已完成的页停止动画。**不做流光、不做奔跑光点**（本仓 2026-12-24 已因「压正文 + 答错问题」删掉，见 `TraceLayer.tsx:22-40` 的注释）。
- 触发时机：页事件到达（`page` 级）时启动该页的框序列；`prefers-reduced-motion` 下直接静态显示。
- 数据依赖：❌ 框的坐标在 `ParsedFile.content[].bbox` 里，**解析完成前不存在**；运行中只有 `progress.pages[].counts.blocks`。要么等服务端出「页完成即推该页 bbox」的增量事件（§6-G2），要么把动画降级为「格子点亮 + 页缩略图变清晰」。
- 参考路径：anime.js `drawable`（SVG 描边生长）；MinerU `trace.mjs` 的 `placeRegion`（百分比定位）；pdf.js `base_pdf_page_view.js:142-153`（大 canvas 限频更新）。
- 复杂度：高（依赖 G2；无 G2 时可先做「页级揭示」：整页从骨架变清晰，复杂度中）。

**4. 块流式出现与阅读顺序连线**
- 视觉表现：中间栏块列表按页分组、从上到下逐块出现（**整组一次淡入，不逐项 stagger**——`BlockList.tsx:30` 已写明 200 块逐个延迟要等十几秒）；左侧留白里一条 1px 虚线把块串起来，选中段加深。
- 触发时机：结果到达后一次性播放（当前）；有增量事件后按页批次播放。
- 数据依赖：✅ 现有 `content[]` 顺序即阅读顺序（router 按 `sorted(filled)` 组装，`router.py:263-272`）；⚠️ **没有显式阅读顺序字段**——顺序只隐含在数组下标里，跨引擎对比时无法把「同一块」对上。
- 参考路径：MinerU `trace.mjs:103-152`（连线在留白、整段视口外不建 DOM、rAF 合批）；docling-ts `ImgTrace.ts`（中心点折线 + 箭头 marker，本仓已改为留白虚线，更克制）。
- 复杂度：中（现状可做；增量需 G2）。

**5. bbox 选中反白与原文联动**
- 视觉表现：选中块时原文对应区域挖洞反白（外框 + 选中块合并成同一个 `<path>`，`clip-rule="evenodd"`），其余压暗；**只在真有洞时压暗**（选中块在别的页或无 bbox 时不压暗）；点原文框选中列表项、点列表项滚到那个块（不是那一页）。
- 触发时机：点击 / hover / 键盘选中。
- 数据依赖：✅ 全部现有（`content[].bbox` 0..1 归一化 + `DocumentViewport` 按 bbox 精确滚动 `:344-380`）。
- 参考路径：本仓 `TraceLayer.tsx:143-330`（已实现且带 `vector-effect`）；docling-ts `ImgPage.ts`（`clippath` 逐块）；MinerU `trace.mjs:298-325`（从页框反算滚动终点）。
- 复杂度：**已完成**；补两点：命中 rect 的 `pointerEvents:"all"`（`:332`）在文本层之上是否遮挡选区需实测；hover 用 `pointerenter/pointermove` 双事件（MinerU `:275-283`）避免重绘后首次移动不触发。

**6. 缺坐标 / 降级 / 截断的可视语言**
- 视觉表现：三类缺失各有固定形状而非都靠颜色——缺坐标 = 块卡片上一个小「无位置」标记（只在该块出现，不做全屏噪音）；降级 = 结论章「已降级」+ 逐页格子换档位色；截断 = 结论章「需复核」+ 受影响的块/页上一条斜纹。理由按类型归类说人话（「表格块不带原文坐标（这类块共 7 个）」）。
- 触发时机：结果到达即计算（纯前端派生，不引入新服务端事实）。
- 数据依赖：✅ `diagnostics.{degraded,degraded_from,degraded_to,degraded_reason,truncated,truncate_reasons}` + `content[].bbox` 缺失情况；⚠️ 逐页降级原因在 `progress.pages[].reason`（终态才有）；⚠️ `truncate_reasons` 是**自由文本**（`docx_block_limit` / `xlsx_chart_points_truncated` / `pdf_pages_truncated:2000/3500`），界面要有一张映射表才能说人话。
- 参考路径：本仓 `VerdictStamp.tsx` + `lib/utils.ts:269-302 verdictOf`（已实现三档）；DESIGN.md 的「缺失信息只在该块出现」。
- 复杂度：低（映射表 + 斜纹样式）。

**7. 表格就地展开**
- 视觉表现：表格块选中时在**中间栏就地**展开真表格（保留 colspan/rowspan，横向滚动，绝不逐字换行成竖排），不在侧栏重复渲染。
- 触发时机：选中表格块。
- 数据依赖：✅ `TableBlock.html`（ADR-003 主形式）+ `BlockTable.tsx` 白名单清洗。
- 参考路径：本仓 `BlockList.tsx:174-177` + `BlockTable.tsx`（已实现）；`.table-host[data-large="1"]` 的 `content-visibility`（Safari<18 无效，退回全量）。
- 复杂度：**已完成**；补一条：大表（>200 行）展开时给「已截断」提示（`truncate_reasons` 里有 `xlsx_table_truncated_shape`）。

**8. 质量光谱与结论章**
- 视觉表现：逐页一条连续色带（不是一列徽章）+ 乱码率折线；文档级一枚结论章（三档各有色相与图标，色觉障碍靠图标分辨）+ 摊开的理由。
- 触发时机：结果到达。
- 数据依赖：✅ `extra.pumice__page_quality{grade, pages[{page, grade, garbleRatio, breaks}]}`（`worker.py:509-522`）。⚠️ 用词纪律：这是**结构健康度**不是准确率（`quality.py:43-52`），界面不许出现「准确率」。
- 参考路径：本仓 `QualitySpectrum.tsx` + `VerdictStamp.tsx`（已实现）；docling 的四档等级 + `_score_to_grade` 阈值。
- 复杂度：**已完成**；风险在性能（每页一个 `filter: brightness()` + `mix-blend-luminosity`，见 §5）。

**9. 跨页表合并过程**
- 视觉表现：同一结果块由多页来源合并时，在原文上画「前块右下角 → 后块左上角」的线段 + 中点标签「合并」，线段在独立 SVG 上、可跨页、整段在视口外时不建 DOM；点线段两端都能选中该块。
- 触发时机：选中一个跨页块时；hover 时预览。
- 数据依赖：❌ **完全没有**——`ParsedFile.content[]` 里一个块只有一个 `page_number` + 一个 `bbox`，没有「来源列表」。`quality.detect_continuity_breaks` 只判「相邻页边界断了」（`quality.py:132-168`）并把 `breaks` 挂到前页，**不告诉你是哪两个块**。
- 参考路径：MinerU `trace.mjs:103-152` + `DocVortex visualization.py:57-79`（`LayoutRegion` 的 `page_idx/block_index/child_path` 身份）；`artifacts.py:249-253`（注入 `layoutRegions`）。
- 复杂度：高（需 §6-G3 的来源字段；没有它只能做「页边界断裂」提示——在页与页之间画一个小缺口标记，复杂度低，可先做）。

**10. 换引擎重解析的前后对比 diff**
- 视觉表现：重解析产出新任务（原任务不动），审阅页给一个「对比」视图：左右两栏同一页、同一块高亮；差异按「新增 / 消失 / 文本变了 / 坐标挪了」四类标出；血缘树保留。
- 触发时机：`POST /ui/api/jobs/{id}/reparse?plugin=` 返回新 jobId 后。
- 数据依赖：⚠️ 血缘 ✅（`GET /ui/api/jobs/{id}/lineage` 给整棵树，节点只有 `jobId/status/fileName/createdAt/depth`）；❌ **没有稳定块身份**——两次解析的 `content[]` 下标无关，`char_start/char_end` 也不是跨引擎稳定的；也没有任何 diff 端点。
- 参考路径：Hypothesis `anchoring/pdf.ts`（TextQuote + TextPosition 双选择器重锚定）；MinerU `sourceKey = JSON.stringify([page_idx, block_index, child_path])`（物理身份）；本仓 `ReviewPage.tsx:522-556 LineagePanel`（已有血缘列表）。
- 复杂度：高（需 §6-G4：块级稳定身份或服务端 diff；否则只能做「页级对比」——同一页两栏并排 + 逐页等级/块数差异，复杂度中）。

**11. 大文档导航（缩略图 / 目录 / 搜索）**
- 视觉表现：左侧可折叠导航栏三选一——缩略图（每页一张小图 + 质量色边）、目录（按 `heading_level` 的树）、页内搜索（命中块高亮 + 上下跳转）；页码输入框保留。
- 触发时机：打开文档时懒加载缩略图（只画可见的）；搜索输入防抖 200 ms。
- 数据依赖：✅ 目录可从 `content[].heading_level` + `content_origin="title"` 派生；✅ 搜索可在 `content[].text` / `TableBlock.html` 上前端做；⚠️ 缩略图要 pdf.js 逐页渲染（无服务端出图；research/15 §3.5 已定「页面图默认不落盘」）。❌ 2000 页文档的缩略图必须虚拟化，否则一次性渲染会卡死。
- 参考路径：pdf.js `web/pdf_thumbnail_view.js:59-67`（OffscreenCanvas + 固定宽度反算 scale）、`web/pdf_rendering_queue.js:69-93`（页先于缩略图）；OpenSeadragon `src/navigator.js`；Mirador `GalleryView.jsx`；MinerU `gradio_outline.js:189`（目录面板，只显示两层、层级跳跃归属最近低级标题、滚动位置失效重算）；pdf.js `web/pdf_find_controller.js:31-58`（搜索前归一化：连字符/引号/分数 + 变音符号例外表）。
- 复杂度：中（目录/搜索低，缩略图虚拟化中）。

**12. 键盘流**
- 视觉表现：审阅页内 `j/k` 或 `↑/↓` 上下块、`n/p` 上下页、`/` 聚焦搜索、`Enter` 展开表格、`Esc` 取消选中、`?` 显示快捷键表；焦点进抽屉后能出来。
- 触发时机：按键。
- 数据依赖：✅ 纯前端。
- 参考路径：本仓 `hooks/useHotkeys.ts`（已支持 `mod+k` / `g f` 双键序列 / 输入框内忽略）；Label Studio `Paragraphs/HtxParagraphs.jsx:22-40`（`phrases:next-region` / `previous-region` 等语义化 hotkey id）；CVAT `canvas-layout.tsx:54-62`（`registerComponentShortcuts` + scope）。
- 复杂度：低。**现状**：`ReviewPage.tsx` 里 `useHotkeys`/`onKeyDown` 出现 **0 次**，全局只有 `mod+k` 与 `g f/t/s` 四条（`AppShell.tsx:65-74`）。

**13. `prefers-reduced-motion` 降级**
- 视觉表现：位置与运动类动画停掉，颜色/透明度/渐变保留（那是信息不是装饰）；滚动跳转从 smooth 改 instant。
- 触发时机：系统偏好；另加一个**界面内的「减少动效」开关**（客户内网常是受控桌面，系统偏好可能是随机值——与「主题不跟随系统」同一条理由）。
- 数据依赖：✅ 纯前端。
- 参考路径：本仓 `index.css:361-375`（已有全局 `animation-duration: 0.01ms` + `transition-duration: 0.15s`）；MinerU `preview_scroll.js:23-27`（`matchMedia` 命中即 instant）；number-flow `lite.mjs:83`（默认尊重）。
- 复杂度：低，但**必须补三个漏点**（见 §5 末）：`motion` 组件动画不自动尊重（`MotionConfigContext` 默认 `"never"`）；`DocumentViewport` 的四处 `scrollIntoView({behavior:"smooth"})` 不尊重；8 个用 `motion` 的文件只有 3 个调 `useReducedMotion`。

**14. 失败任务的过程回放**
- 视觉表现：失败任务也能看到「走到哪一档、哪一页、为什么停」——降级链时间线 + 已完成的页格子 + 失败分类（可重试/不可重试）。
- 触发时机：任务进 failed 终态。
- 数据依赖：❌ `worker._fail`（`:275-302`）**不写 progress**；无 `failure{category,phase,retryable}`（research/15 §3.6 的通道未落地）。
- 参考路径：docling `public_errors.py`（分类由类型判定不由文案匹配 + `details` 白名单）；RAGFlow `pageResult` 的两级信号（`Err` 非空=明确失败 / `Err` 空而 `Warnings` 非空=可恢复降级）；Trigger.dev `TimelineEventState` 的 `error` 态。
- 复杂度：中（需 §6-G5）。

---

## 五、无 GPU 客户机上的性能风险与降级策略

前提：无 GPU 时浏览器走软件光栅化（CPU 合成），`backdrop-filter`、`filter`、大 canvas 位图、SVG 重绘的成本全部落在 CPU。以下「会掉帧」= 软件合成下每帧成本随面积/元素数线性增长。

| # | 效果 | 现状位置 | 无 GPU 风险 | 降级策略 |
|---|---|---|---|---|
| 1 | `backdrop-filter: blur(14px) saturate(140–150%)` | `index.css:250,257`；8 处使用，其中 **`DocumentViewport.tsx:459` 的缩放条浮在滚动 canvas 之上** | **高**：模糊半径 14px 的背景滤镜在滚动时每帧重算，底下还是不断变化的 canvas | ① 缩放条改用不透明底（它不需要透出内容）；② `@media (prefers-reduced-transparency: reduce)` 与界面内「低性能模式」下把 `.glass/.glass-raised` 的 `backdrop-filter` 置 `none`、背景改不透明；③ 顶栏/浮层保留（不滚动时成本低） |
| 2 | 全屏 `backdrop-blur-[2px]` 抽屉遮罩 | `Sheet.tsx:37` | 中（打开期间整屏模糊） | 遮罩改纯色半透明（`bg-black/40`），去掉 blur |
| 3 | 每页一个 SVG 叠加层（`clipPath evenodd` + N 个 rect） | `TraceLayer.tsx:185-330` | **高**：页数 × 块数线性；`clipPath` 在软件合成下要逐帧重算 | ① **页面虚拟化**（只渲染可见 ±1 页，`@tanstack/react-virtual` 已在 `package.json` 但**全仓未 import**）；② 每页 SVG 加 `contain: layout paint`（pdf.js `pdf_viewer.css:152` 同款）；③ 块数 >300 的页只画命中 rect、不画描边（描边合并成一条 path） |
| 4 | 全量渲染所有页 canvas（无虚拟化） | `DocumentViewport.tsx:213-271`（`for (const view of pages)` 顺序 `await`） | **高**：2000 页 = 2000 个 canvas 位图；缩放一次全部重画 | ① 虚拟化 + 保留现有 `renderTasksRef` 的 cancel 语义（同 canvas 并发 render 会抛错，代码已有注释）；② 离屏页用 `OffscreenCanvas` 画完转 `ImageBitmap`（pdf.js 缩略图同款，`pdf_thumbnail_view.js:59`）；③ 可选开 pdf.js worker 渲染（`rendererSrc` 指向 `pdf.renderer.min.mjs`，+36 KB gz）——**注意 `enableHWA` 默认 false**，软件路径下 worker 渲染仍可能有收益（把光栅化移出主线程），但**未实跑，不作结论** |
| 5 | `filter: brightness()`（每页一个按钮）+ `mix-blend-luminosity` | `QualitySpectrum.tsx:156-183` | 中高：每页一个 filter 层，2000 页 = 2000 个离屏表面 | ① 改成 `background-color` 直接换色（不用 filter）；② 页数 >200 时只画色带、hover 才建明细；③ `mix-blend-luminosity` 的页号文字改用固定对比色 |
| 6 | `motion` 的 `layout` / `layoutId`（投影测量） | `TasksPage.tsx:171,198`（`layout`）；`BlockList.tsx:101`（`layoutId`） | 中：layout 投影每帧测量所有参与元素 | ① 列表超过 50 行时关掉 `layout`；② `layoutId` 只在选中项唯一时保留（现状已如此）；③ `MotionConfig reducedMotion="user"` 全局兜底 |
| 7 | `shimmer` 无限动画（`transform: translateX`） | `index.css:310-317` | 低（transform 在合成层）；但软件合成下仍是每帧重绘 | 骨架屏超过 300 ms 未消失就停掉动画改静态（现状 `1.2s linear infinite` 永不自己停） |
| 8 | `Ticker` rAF 数字滚动（每帧 `setState`） | `Ticker.tsx:38-55` | 低（只播一次 600 ms） | 保持；或换 `number-flow`（页面不可见时自动暂停） |
| 9 | ECharts canvas 渲染 2000 点折线 | `Chart.tsx` + `QualitySpectrum`/`StructureOverview` | 中 | 页数 >500 时改用 `large: true` + `progressive`；或直接降级为色带（不画折线） |
| 10 | `content-visibility: auto` 大表 | `index.css:513` | — | Safari 15–17 不支持（BCD：safari 18），退回全量渲染；`contain-intrinsic-size: auto 30px` 已给，属正确写法 |
| 11 | `scrollIntoView({behavior:"smooth"})` ×4 | `DocumentViewport.tsx:59,354,362,373` | 中：软件合成下长距离平滑滚动明显掉帧 | 距离 >2 屏或 reduced-motion 时用 `behavior:"instant"`；或照 MinerU `preview_scroll.js` 自写 rAF（单调时间求值，丢帧不拖长） |
| 12 | 表格块就地展开（`dangerouslySetInnerHTML` 真表格） | `BlockTable.tsx` | 中：>500 行的表展开即卡 | 展开前先看行数；>200 行加 `content-visibility`（已有）+ 展开区限高 + 横向滚动（已有） |

**统一的降级开关设计**（建议，不是现状）：
- **检测**：不做 UA/硬件猜测（本轮核 `navigator.deviceMemory`/`hardwareConcurrency` 的 BCD 条目未取到，标记存疑）。用**运行时探针**：首屏后 2 s 内采样 rAF 帧间隔，P95 > 33 ms 就置 `lowPower=true`（写 localStorage，同一会话不再重测）。
- **三个来源取或**：`prefers-reduced-motion: reduce` ∨ 界面内「减少动效」开关 ∨ `lowPower`。
- **分级**：`full`（现状）/ `lite`（关 1、2、5、6、11，虚拟化 3、4 必开）/ `static`（再加关 7、8、9，动画全停）。
- **CSS-only 优先**：能用 `transition`/`@keyframes` 做的不要用 JS 逐帧；能只用 `transform`/`opacity` 的不要动 `filter`/`backdrop-filter`；`will-change` 只在确认要提升合成层时加（本仓目前 **0 处** `will-change`——这是对的，别为了「优化」乱加）。

**reduced-motion 的三个漏点（必须补）**：
1. `MotionConfigContext` 默认 `reducedMotion: "never"`，`useReducedMotionConfig` 只被 `animation/hooks/use-animate.mjs` 消费——`motion.div` 的 `animate`/`layout` **不会**因为系统偏好而停。修法：根部包 `<MotionConfig reducedMotion="user">`（该 prop 会传进 `use-visual-element.mjs:16,39`）。
2. 8 个用 `motion` 的文件里只有 `Ticker`/`UploadDropzone`/`EmptyState` 调了 `useReducedMotion`（其余：`StructureOverview`、`AppShell`、`BlockDetailBar`、`BlockList`、`QualitySpectrum`、`FilesPage`、`TasksPage`）。
3. `scrollIntoView` 的 `behavior:"smooth"` 四处都没判偏好。

---

## 六、服务端契约缺口清单（不改代码，只列需要新增的事件/字段）

对照 `docs/research/15-parsing-process-viz-contracts-2026.md`，**已落地**的部分：`tasks.progress` + `event_seq` 两列与幂等迁移（`queue.py:67-68,250-253`）；`update_progress` 浅合并（`stages` 按段名合并，`queue.py:538-577`）；`worker._record_progress` 写 read/parse 两段 + `tiers/pages/metrics`（`:196-237`）；`_record_persist_stage` 在翻状态前补写 persist 段（`:239-253,347-350`）；`shared.event_stream` 把 `progress` 放进同一事件体（`shared.py:186-190`）；`GET /v1/jobs/{id}/timings` 与 `/ui/api/jobs/{id}/timings` 同形；`JobProgress`/`JobTimings` 模型；`memory_limit` 已进 `errors.py` 且两处 `_STATUS_BY_CODE` 都是 503、`_DECLARED_ERROR_STATUSES` 含 `"503"`；OTel sdk/exporter 已进 `config/requirements.lock.txt:25-31`（research/15 的待裁决项 1 已闭）；`span()` 助手 + 4 个 span（`job.submit`/`job.parse`/`kernel.parse`/`job.persist`）。

**缺口**（按对交互清单的阻塞程度排序）：

| # | 缺口 | 阻塞的交互 | 需要什么 | 落点 |
|---|---|---|---|---|
| **G1** | **运行中没有逐页/阶段事件**：`progress` 只在解析返回后写一次；内核 `communicate` 无流式通道；全仓无 `progress.jsonl` / `on_progress` | 2、3、4 | 内核在工作目录写 `progress.jsonl`（每行一页 JSON，`flush`），`Kernel.exchange` 用轮询线程读新增行 → `queue.update_progress`；SSE 端点（0.2 s 轮询 DB）自然看到。**注意**：`event_seq` 每次 `update_progress` +1，2000 页会写 2000 次整块 JSON（research/15 §六已标 SQLite 写放大）——需按里程碑节流（每 ≥0.2 s 或每 N 页取先到者） | `kernel/worker.py`、`kernel/runner.py`、`worker.py` |
| **G2** | **页完成时拿不到该页的 bbox**：逐页事件的 `counts.blocks` 有数，但 `content[]` 里的框要等终态 | 3 | 页事件里带 `blocks: [{index, type, bbox}]`（只带本页、只带 bbox 与类型，不带全文）；或新增 `GET /ui/api/jobs/{id}/pages/{page}/blocks` 增量端点 | `router.py` 遥测、`api_models.py` |
| **G3** | **没有跨页来源字段**：一个块只有一个 `page_number` + 一个 `bbox` | 9 | 块级 `sources: [{page, bbox, blockIndex, childPath}]`（MinerU/DocVortex 的 `LayoutRegion` 形状）。**这会动 Core Schema**——若不想动 1.2.0 冻结面，可放 `extra.pumice__sources`（受控前缀） | `schema.py` 或 `worker.py` 的 `extra` |
| **G4** | **没有稳定块身份，也没有 diff**：两次解析的 `content[]` 下标无关 | 10 | ① 块级稳定 id（`page + 归一化 bbox 量化 + 类型` 的哈希，或 MinerU 式 `page_idx/block_index/child_path`）；② `GET /ui/api/jobs/{a}/diff/{b}` 返回页级与块级差异（新增/消失/文本变/坐标挪） | `schema.py`（id）、`service/ui_manage.py`（diff） |
| **G5** | **失败任务不写 progress；无失败分类通道** | 14 | ① `_fail` 也落一份 `progress`（已跑完的档位与页）；② `JobResponse.failure{category, phase, retryable}`（research/15 §3.6 的三元组，去掉 `message`/`details`） | `worker.py:275`、`api_models.py` |
| **G6** | **逐页耗时恒为 `None`**：`router._telemetry` 硬写 `"durationMs": None`（`:353,369`）；`PageResult` 无 `duration_ms` 字段（`plugins/base.py:33-52`） | 2（甘特/热力） | `PageResult` 加可选 `duration_ms: float | None`（ADR-002 增可选字段），pdf-inspector/OCR/MinerU 逐页循环处填；填不了就保持 `null`，界面不许编 0 | `plugins/base.py`、各插件 |
| **G7** | **页遥测缺 `pageLabel`**：`pages[]` 只有 0 基 `page`（`:344-371`），而 `Block.page_label` 有 1 基/文档自带标签 | 2、11（页码显示） | `pages[]` 补 `pageLabel` | `router._telemetry` |
| **G8** | **降级原因枚举不全**：只有 `ok / page_escalated / ocr_fallback_text / page_unfilled`（`router.py:218,227,258,369`）；research/15 §3.4 列的 `render_ocr / plugin_rejected / plugin_unavailable / circuit_open / adapter_error` 未产出 | 6、14 | `page_reason` 补齐枚举（`render_ocr` 在 `router.py:230` 已有判定但只写进 `degraded_reason` 单值） | `router.py` |
| **G9** | **`startedAt` 未对外**：`queue.lease` 写 `started_at`（`queue.py:307`），`job_body`/`_summary` 都不含 | 1 | `job_body` 与 `UiJobSummary` 加 `startedAt`（可选）；队列位置另需 `queue` 层的排队序号（现在只有 `count_active`） | `service/shared.py:74`、`ui_api.py:412` |
| **G10** | **前端 `JobTier` 字段名与后端不一致**：`api.ts:101` 声明 `plugin`，`router.py` 写 `engine`；`ProcessPanel.tsx:81` 读 `tier.plugin` | 过程面板显示「档 N」 | 统一为 `engine`（后端已用），前端改字段名 | `frontend/src/api.ts`、`ProcessPanel.tsx` |
| **G11** | **SSE 客户端是死代码**：`sse.ts` 的 `subscribeToJob` 全仓无 import；`ReviewPage` 用 2 s 轮询 `fetchResult`+`fetchTimings` | 2、3、4（实时性） | 接上 `subscribeToJob`（服务端 `/ui/api/jobs/{id}/events` 已就绪），或明确「轮询 2 s 是有意的」并写进 ADR | `frontend/src/pages/ReviewPage.tsx` |
| **G12** | **span 树缺三层**：无 `router.tier`（`router.py` 里 `span(` 出现 0 次）、无 `quality.check`、无 `assemble` | 排障（非界面） | 按 research/15 §3.9 补；`router.tier` 的属性直接取 `tier_stats` | `router.py`、`worker.py` |
| **G13** | **`artifacts[]` 未落地**（research/15 §3.5）：`JobResponse` 无 `artifacts` | 11（若要服务端出页面图） | 可选 `artifacts: [{artifactType, mimeType, location, bytes, expiresAt}]`；页面图仍按需渲染不落盘 | `api_models.py` |

---

## 七、对 Pumice 的可开工建议（任务粒度）

**A. 零服务端改动，先把体验补齐（每条独立可验证）**
1. `ProcessPanel.tsx` + `api.ts`：字段名 `plugin` → `engine`（G10，3 行）——降级链现在每档都显示「档 N」。
2. 根部加 `<MotionConfig reducedMotion="user">`；`DocumentViewport` 四处 `scrollIntoView` 按 `matchMedia` 决定 smooth/instant；`index.css` 的 `.glass/.glass-raised` 加低性能/减透明度降级（§5 漏点 1–3）。
3. 缩放条改不透明底（`DocumentViewport.tsx:459`）；`Sheet` 遮罩去 blur；`QualitySpectrum` 的 `filter: brightness()` 改直接换色。
4. 审阅页键盘流（交互 12）：`j/k` 上下块、`n/p` 上下页、`/` 搜索、`Esc` 取消、`?` 快捷键表——`useHotkeys` 已就绪，`ReviewPage` 零改动即可挂。
5. 目录与页内搜索（交互 11 的前两项）：目录从 `heading_level` 派生，搜索在 `content[]` 上前端做；缩略图先不做。
6. 缺坐标/降级/截断的说人话映射表（交互 6）：`truncate_reasons` → 中文短语；斜纹样式。
7. 接上 `sse.ts`（G11）——服务端已就绪，前端从 2 s 轮询切 SSE。

**B. 一次服务端小改，解锁「看着它跑」**
8. G1（`progress.jsonl` + runner 轮询线程 + 节流）+ G6（`PageResult.duration_ms`）+ G7（`pageLabel`）+ G8（原因枚举）+ G9（`startedAt`）。改动集中在 `kernel/{worker,runner}.py`、`worker.py`、`router.py`、`api_models.py`；**契约面**：`JobProgress` 里的 `pages[]` 元素加两个可选字段 = minor。
9. G5（失败也写 progress + `failure` 三元组）——让失败任务能看过程。
10. 逐页网格（交互 2）+ 页级揭示（交互 3 的降级版：整页从骨架变清晰，不做框生长）。

**C. 需要动数据模型，排在后面**
11. G3（块级 `sources`）→ 跨页合并连线（交互 9）。
12. G4（稳定块 id + diff 端点）→ 换引擎前后对比（交互 10）。
13. 页面虚拟化（`@tanstack/react-virtual` 已在 `package.json` 但未 import，也未登记许可）→ 2000 页文档不卡（§5 第 3、4 项）。**注意**：`test_no_dead_runtime_dependencies` 只查白名单与 runtime-licenses 的一致性；一旦真 import，`collect-runtime-licenses.py --write` 会新增 `@tanstack/react-virtual` + `@tanstack/virtual-core` 两个条目，白名单要同步（`tests/test_ui_licenses.py:40-51`）。
14. 框生长动画（交互 3 的完整版）依赖 G2；`anime.js` 只在 G2 落地且 `motion` 不够用时再引（+45 KB gz）。

**D. 明确不做**
15. 不引 React Flow / elkjs / GSAP / react-bits / animate-ui / Inngest / Phoenix / chunkr（许可或外网串或体积，理由见 §2）。
16. 不做流光/奔跑光点/辉光描边的阅读顺序连线（`TraceLayer.tsx:22-40` 已记录它压正文且答错问题）。
17. 不把耗时写进 `ParsedFile`（NFR-OFF-3 可复现性）；不随镜像发 trace 后端（research/15 §3.8）。

---

## 八、存疑与未查到

1. **无 GPU 实机未测**：§5 的风险等级是基于「软件合成下成本随面积/元素数线性增长」与源码位置推的，**未在无 GPU 机器上实跑帧率**。`enableHWA=false` 的默认行为是读源码确认的（`pdf.mjs:7944-7948`），但「开 worker 渲染在软件路径下是否有收益」**未实跑**，不作结论。
2. **`navigator.deviceMemory` / `hardwareConcurrency` / `prefers-reduced-transparency` 的 BCD 条目本轮未取到**（`mdn/browser-compat-data` 里按我猜的路径 404）。因此「用硬件 API 检测低性能」的建议**只有运行时 rAF 探针这一条是可靠的**。
3. **候选库的体积是库 dist 文件的 gzip -9**，不是合入本仓 Vite 8（rolldown）后的实测；`number-flow` 的 esbuild 合包因 `esm-env` 解析失败未跑成（按四块 dist 相加估 ≈9.1 KB gz）。
4. **`react-zoom-pan-pinch` 的外网串在注释里**（`twitter.com` / `medium.com` / `developer.mozilla.org`，`dist/index.esm.js:287,289,1627,1739`）——minify 通常会剥注释，但**未在本仓构建里验证**；若要引需先跑 `check-external-refs.py`。同理 `@number-flow/react` 的 `developer.mozilla.org` 也在注释里。
5. **`@xyflow/react` 的 `reactflow.dev` 是运行时字符串**（`F("React Flow","https://reactflow.dev/")` 在 `dist/index.js` 里，minify 后仍在）——判定会踩门禁是**已核验**，但「加进 `ALLOWED_HOSTS` 是否可接受」是产品决定，本稿不预设。
6. **MinerU WebUI 的许可定性未做法务复核**：`webui/LICENSE.md` 的附加条款（MAU>1 亿 / 月营收>2000 万美元 / 在线服务署名）对「私有化交付给客户内网」是否触发，**本稿只读原文，不作判断**（与 `licenses.md §八` 的待办同源）。
7. **Label Studio / doccano / Argilla 的「没有可抄的 PDF 叠加层」是否定性结论**：Label Studio 的 `Pdf.jsx` 是逐字读过的（`<embed>`）；Argilla 的「无 PDF」只覆盖代码搜索命中的路径；doccano 只读了 `boundingBox/` 两个组件。
8. **research/14 与 research/15 的若干数字已过期**（本轮核到）：pdf.js `cmaps/standard_fonts/wasm/iccs` 已在 `src/pumice/ui/vendor/pdfjs`（3.8 MB）且前端已传四个 URL；ECharts 已改按名导入（dist gzip 0.915 MiB，ECharts 块 188 KB gz）；OTel sdk/exporter 已进 lock；`memory_limit` 已修。**建议在 00-index 里回填这三处**，否则后续选型会重复劳动。
9. **未核 `pdfjs-dist` 的 `web/pdf_viewer.mjs` 在本仓 Vite 8 下能否直接打包**（它 import 了 `pdfjs-dist` 的内部模块且带 l10n 依赖），也未核 `L10n` 在不给 `.ftl` 时是否降级为空操作。
10. **Hypothesis 的 `LICENSE` 是 BSD-2-Clause 正文 + 一段 MIT 文本**（`package.json` 写 `BSD-2-Clause`）——若要抄代码需法务确认这不是双许可混编；本稿只借思路，不抄代码。
