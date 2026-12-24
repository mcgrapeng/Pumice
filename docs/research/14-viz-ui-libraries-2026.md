# 14 · 解析过程可视化的现代动态 UI 库选型（2026-12-24）

用途：为「解析过程中提供极其优秀视觉体验」做前端库选型。回答四件事：① 哪些库值得进默认栈（许可 + 离线 + 体积 + React 19.3/Vite 8.4/Tailwind 4.3 兼容）；② 每个 UI 场景该用哪个、抄哪段源码；③ `frontend/src` 已有能力与差距；④ 按投入产出排序的落地动作（落到具体文件）。

**取证方式**（2026-12-24 当日）：`npm view` / `registry.npmjs.org` 元数据 + `api.npmjs.org` 周下载、`gh api` 仓库元数据、`raw.githubusercontent.com` 读上游源码、**本机实跑 esbuild 打包测 min+gz**、**在临时目录拷贝 `frontend/` 实测 `vite build`/`tsc -b`**（仓库内未改任何文件）。证据分级：`[实测]` = 本机跑出来的数字；`[源码]` = 直接读到文件与符号；`[文档]` = 官方 README/文档原文；`[推断]` = 由源码结构推出。

---

## 一、结论摘要

1. **不需要为「视觉体验」再加任何重型库**。`pdfjs-dist` + `motion` + `@base-ui/react` + `echarts` + `cmdk` 已在栈内，版本分别是 6.5.438 / 15.0.3 / 1.10.0 / 6.1.0 / 1.1.1（前四个与 npm latest 同版；`lucide-react` 仓内 1.94.0 vs npm 1.96.0、`cmdk` latest 仍是 1.1.1）。缺的是**用法**（按名导入、文本层、虚拟化、手势），不是**库**。
2. **最大单笔收益是 4 行改动**：`Chart.tsx` 现在是 `import("echarts/charts")` **整命名空间**再挑 3 个图表用，实测产物里还带着 candlestick/parallel/treemap/sankey 等未用图表族。改成按名导入后 **gzip −166.4 KB**（1.008 MiB → 0.845 MiB），实测 `tsc -b` 与 `vite build` 均通过。
3. **第二笔是 pdf.js `TextLayer`**。现状只有 canvas，**文本不可选中、不可复制、不可搜索**——这是「文档阅读体验」最刺眼的缺口。`pdfjs-dist@6.5.438` 已导出 `TextLayer`（`class` 在 `build/pdf.mjs` 里，无需新依赖），配 ~40 行 CSS 即可。
4. **明确否决**：`react-pdf`（与现有 pdf.js 手写层功能重叠，+13 KB gz 换不到东西）、`@docling/docling-components`（强绑 DoclingDocument，见 ADR-014 否决结论，本轮复核仍 0.0.x/397 周下载）、`recharts`（+133 KB gz 且拉进 redux-toolkit/immer 共 29 个包）、`@visx/*`（39 个包）、`AG Grid`（+386 KB gz）、`fabric.js`/`pixi.js`/`react-konva`（87–170 KB gz，且都踩外网引用门禁）、`@tremor/react`（2025-01 停更 + peer 只到 React 18 + license 字段写法过不了白名单）、`@anaralabs/lector`（peer 要求 `pdfjs-dist ^5.5.207`，与本仓 6.5.438 不匹配；且默认资源基址写死 `cdn.jsdelivr.net`）。
5. **体积真风险不是 JS 而是 pdf.js 资源**：`cmaps`（169 文件 / 983 KB gz）、`standard_fonts`（16 文件 / 545 KB gz）、`wasm`（15 文件 / 508 KB gz）、`iccs`（10 KB gz）现在**一个都没进产物**。后果：CJK 非嵌入字体 PDF 与 JPEG2000/JBIG2 扫描件会渲染空白。[推断] 全量随包 +2 MB gz，必然炸 1 MB 预算 → 必须按需、按格式路由。
6. **零许可风险**：全部候选均为 MIT / Apache-2.0 / BSD-3-Clause / ISC / 0BSD，落在 `config/license-whitelist.json` 的 `default_licenses` 内。唯一商业雷区是 `ag-grid-enterprise`（Commercial）；上游 AGPL 雷区（MinerU 权重、Grafana/Tempo）与 research/15 结论一致，未变。

---

## 二、总表（候选逐项核验）

体积口径：`[实测]` 用本机 `esbuild@0.27.7 --bundle --minify --format=esm`，`react`/`react-dom`/已在本仓的 `pdfjs-dist` 标 external，只统计**新增**字节；gzip 用 `gzip -9`（比 Vite 报告的 gzip 略小 ~1%）。周下载为 `api.npmjs.org` last-week。

### 2.1 文档渲染与叠加

| 库 | 版本 | 周下载 / stars | 最近更新 | license | 新增 min+gz | React 19.3 / Vite 8 / TW4 | 离线 | 结论 |
|---|---|---|---|---|---|---|---|---|
| `pdfjs-dist` | 6.5.438 | 69.74M / 54,320★ | 2026-12-23 | Apache-2.0 | **已在产物**（worker 378.4 KB gz） | ✅ 在用 | ✅ worker 本地 | **采用（已在）** |
| `react-pdf` | 11.1.0 | 10.83M / 11,203★ | 2026-12-23 | MIT | 36.5 KB raw / **13.1 KB** | ✅ peer `react ^19`；依赖 `pdfjs-dist 6.5.438` **与本仓同版本** | ✅ 无外网串（实测） | **备选**：只在要 `<Outline>/<Thumbnail>` 现成组件时；现有 canvas 层已等价 |
| `@docling/docling-components` | 0.0.11 | 397 / 38★ | 2026-10-06 | MIT | 55.0 KB / **17.4 KB**（lit 被 tsup 内联进 dist） | 中立（Lit 3，非 React） | ✅ 无外网串 | **否决**（ADR-014 已否决；强绑 DoclingDocument）但**源码可抄**（见 §三.1） |
| `react-zoom-pan-pinch` | 4.4.0 | 4.11M / 1,980★ | 2026-12-23 | MIT | 51.9 KB / **15.9 KB** | ✅ peer `react *` | ✅ 无外网串 | **采用**（缩放/平移，见 §三.2） |
| `@use-gesture/react` | 10.3.1 | 9.91M / 9,637★ | npm 2024-03 / repo push 2024-07 | MIT | 28.7 KB / **9.0 KB** | ✅ peer `react >=16.8` | ✅ 无外网串 | **备选**：只要滚轮/双指缩放、不想引入整套 Transform 组件时 |
| `react-konva` + `konva` | 19.3.2 / 10.14.0 | 2.62M / 6,453★；3.70M / 15,499★ | 2026-10-15 / 2026-12-09 | MIT | 343 KB / **106.4 KB** | ✅ konva 10 + react-konva 19 | ❌ 含 `konvajs.org`/`flattr.com` 等 4 个外网串（文本常量，会踩门禁） | **否决**（SVG 已够；见 §三.1 的 SVG 路线） |
| `fabric` | 7.4.0 | 1.49M / 31,602★ | 2026-12-12 | MIT | 282 KB / **87.8 KB**（unpacked 22 MB） | 中立 | 未核 | **否决**（编辑型画布，非审阅） |
| `pixi.js` | 8.24.0 | 2.06M / 49,289★ | 2026-12-18 | MIT | 584 KB / **170.2 KB**（unpacked 81 MB） | 中立 | 未核 | **否决**（WebGL 对文本层是过度设计） |
| `@anaralabs/lector` | 3.17.5 | 47.3k / 413★ | 2026-12-23 | MIT | 177.9 KB / **58.8 KB** | ⚠️ **peer `pdfjs-dist ^5.5.207`**，本仓 6.5.438 | ❌ `ASSET_CDN_BASE = "https://cdn.jsdelivr.net/npm/pdfjs-dist"`（`dist/index.js:8967`，可经 `documentOptions` 覆盖） | **否决**（peer 不匹配 + CDN 默认值触门禁），但**分层架构可抄** |
| `react-pdf-highlighter` | 8.0.0-rc.0 | 101k / 1,416★ | **最后提交 2024-09-14**（repo push 2024-11-22） | MIT | — | ❌ React 18 时代 | — | **否决**（复核 research/12 §八，仍未更新；RAGFlow 锁在 `^6.1.0`） |

### 2.2 动效与过渡

| 库 | 版本 | 周下载 / stars | 最近更新 | license | 新增 min+gz | 兼容 | 离线 | 结论 |
|---|---|---|---|---|---|---|---|---|
| `motion` | 15.0.3 | 39.29M / 37,309★ | 2026-12-24 | MIT | **已在产物**（45.0 KB gz） | ✅ 在用（`motion/react` 由 `framer-motion` 实现） | ✅ | **采用（已在）** |
| `motion/react-animate-view` | 同 15.0.3 | 同上 | — | MIT | 8.5 KB / **3.4 KB** | ✅ **要求 React ≥19.3**（`AnimateView` 内部 `throw` 检查），本仓 19.3.1 满足；`tsc -b` 实测通过 | ✅ | **采用（新发现）**：官方桥接 React 19 `<ViewTransition>`，替代手写 `ViewSwap` |
| `@react-spring/web` | 10.1.2 | 6.50M / 29,411★ | 2026-11-26 | MIT | 42.7 KB / **17.2 KB** | ✅ peer `react ^19` | ✅ 无外网串 | **备选**（Motion spring 已够；除非要数值/物理驱动的连续动画） |
| `@formkit/auto-animate` | 0.11.0 | 2.81M / 14,026★ | 2026-11-23 | MIT | 11.0 KB / **4.4 KB** | ✅ 无 peer（`useAutoAnimate` 钩子） | ✅ 无外网串 | **采用（可选）**：列表增删的一行式过渡 |
| View Transitions API（原生） | — | — | — | — | 0 | ⚠️ `document.startViewTransition`：Chrome 111 / Safari 18 / **Firefox 144**（MDN BCD 实测）。本仓 browserslist `firefox >=128` → 128–143 无原生支持 | ✅ | **渐进增强**（`primitives.tsx` 的 `ViewSwap` 已按此写） |

### 2.3 数据可视化

| 库 | 版本 | 周下载 / stars | 最近更新 | license | 新增 min+gz | 依赖闭包 | 离线 | 结论 |
|---|---|---|---|---|---|---|---|---|
| `echarts` | 6.1.0 | 12.70M / 68,036★ | 2026-12-15 | Apache-2.0 | **已在产物**：现状 1,079.9 KB / **352.2 KB**；**按名导入后 544.5 KB / 181.7 KB**（+PieChart 562.8 KB / 188.4 KB） | `zrender` | ✅ | **采用（已在）+ 改导入方式** |
| `recharts` | 3.11.3 | 72.20M / 27,959★ | 2026-12-23 | MIT | 461.2 KB / **133.1 KB** | **29 个包**（`@reduxjs/toolkit`、`redux`、`immer`、`react-redux`、`victory-vendor`、`decimal.js-light`、`d3-*`×8 …） | ❌ 含 `bit.ly`、`redux.js.org`、`redux-toolkit.js.org` | **否决**（体积 + 依赖面 + 踩门禁；已用 ECharts） |
| `@visx/xychart` | 4.0.0 | 579k / 21,147★ | 2026-06-22 | MIT | 170.8 KB / **59.9 KB** | **39 个包**（`@react-spring/web`、`d3-*`×9、`math-expression-evaluator`…） | ❌ `jedwatson.github.io` | **否决**（要自己写像素级自定义图时才值） |
| `uplot` | 1.6.32 | 1.34M / 10,768★ | repo 2026-12-23 / **npm 2025-03-14** | MIT | 52.0 KB / **23.0 KB**，无 peer、无外网串 | 0 | ✅ | **备选**：>10 万点的时间序列；逐页数据（几百点）用不上 |
| `d3`（子集 `d3-scale`+`d3-shape`+`d3-array`） | 7.9.2 | 37.91M / 114,241★ | 2026-12-12 | ISC | 39.8 KB / **14.8 KB** | 0 | ✅（仅 w3.org） | **备选**：手绘 SVG 图（如质量光谱的 radar/dendrogram） |
| `@tremor/react` | 3.18.7 | 564k / 3,799★ | **2025-01-13** | `Apache 2.0`（**字符串写法**） | — | peer `react ^18` | — | **否决**：停更 + 不支持 React 19 + license 字段不匹配白名单精确比对（`Apache 2.0` ≠ `Apache-2.0` → `bad_license`）。**npm 上 `tremor` 是另一个 2013 年 0.0.1 包，别装错。** 但 `tremorlabs/tremor`（Apache-2.0）的 copy-paste 组件可抄（见 §三.3） |

### 2.4 高性能列表 / 表格

| 库 | 版本 | 周下载 / stars | 最近更新 | license | 新增 min+gz | 兼容 | 结论 |
|---|---|---|---|---|---|---|---|
| `@tanstack/react-virtual` | 3.15.4 | 49.00M / 7,267★ | 2026-12-18 | MIT | 46.2 KB / **13.4 KB**（+`virtual-core` MIT） | ✅ peer `react ^19` | **采用**（页面/块列表虚拟化） |
| `@tanstack/react-table` | 9.3.7 | 41.07M / 28,752★ | 2026-12-22 | MIT | 29.2 KB / **9.5 KB**（+`table-core`/`react-store`/`store` 均 MIT） | ✅ peer `react >=18` | **备选**：**v9 破坏性改名**——`useReactTable` 已不在出口（实测 `'useReactTable' in m === false`），改用 `useTable` + feature 组合（`tableFeatures`/`createColumnHelper`）。块列表用不上表格排序筛选时不引 |
| `react-virtuoso` | 4.18.27 | 5.32M / — | 2026-12-17 | MIT | 64.5 KB / **21.7 KB** | ✅ `react >=19` | **否决**（TanStack 已够，且更小） |
| `virtua` | 0.56.1 | 1.77M / — | 2026-12-18 | MIT | — | ⚠️ 实测 `export … from "virtua/react"` 解析失败（exports 里无 `./react`，只有 `./vue`/`./solid`/`./svelte`/`./angular`） | **否决**（入口不自明，不值得为它试错） |
| `ag-grid-react` + `ag-grid-community` | 37.0.0 | 3.89M / 15,723★ | 2026-12-09 | npm 字段均 MIT；`LICENSE.txt` 原文：**community/react 是 MIT，`ag-grid-enterprise` 是 Commercial** | 1,357.3 KB / **385.6 KB**（unpacked 25.9 MB） | ✅ peer `react ^19` | **否决**：+386 KB gz 必然炸预算；且含 `www.ag-grid.com`。**必须避免误装 enterprise**（商业许可不在白名单） |

### 2.5 进度 / 流式体验 / 基础件

| 库 | 版本 | 周下载 / stars | 最近更新 | license | 新增 min+gz | 结论 |
|---|---|---|---|---|---|---|
| SSE（自研 `sse.ts`） | 仓内 | — | — | — | 0 | **采用（已在）**：`fetch`+`ReadableStream`+`Last-Event-ID`，走 `/ui/api/jobs/{id}/events`。缺的只是事件里没有逐页/阶段字段（research/15 已给契约草案） |
| `@base-ui/react/toast` | 1.10.0 | — | — | MIT | 71.7 KB / **26.4 KB**，**另需补登记 4 个包**：`@floating-ui/core|dom|react-dom`、`use-sync-external-store`（均 MIT，实测） | **备选**：想少一个依赖时用 |
| `sonner` | 2.0.8 | 62.02M / 13,590★ | 2026-12-21 | MIT | 34.3 KB / **9.7 KB**，无外网串；需 `import "sonner/dist/styles.css"` | **采用**（比 Base UI toast 小 2.7×，`docling-serve` 也选它） |
| `@base-ui/react/tooltip` | 1.10.0 | — | — | MIT | 96.0 KB / **33.9 KB** + 同上 4 个包 | **备选**：已在基座里但首次引入要补登记；`title=` 属性已够用时别急 |
| `@base-ui/react/progress` | 1.10.0 | — | — | MIT | 8.5 KB / **3.55 KB**，**零新包**（只依赖 `@base-ui/react`/`@base-ui/utils`，均已登记，实测） | **采用**（逐页进度条） |
| `@radix-ui/react-tooltip` | 1.5.1 | 80.31M / 19,862★（primitives） | 2026-12-17 | MIT | 会再拉 radix 一族 | **否决**（Base UI 已替代 radix） |
| `lucide-react` | 1.94.0（仓内）/ 1.96.0（npm） | 151.22M / — | 2026-12-23 | ISC | **已在产物**；4 个图标实测 4.6 KB / **2.2 KB**（tree-shake 良好） | **采用（已在）** |
| `cmdk` | 1.1.1 | 52.02M / 13,382★ | 2025-08-27 | MIT | **已在产物** | **采用（已在）** |

---

## 三、按 UI 场景：推荐库 + 实现要点 / 可抄源码路径

### 3.1 bbox 叠加与反白（已经做得对，差三处细节）

**现状**（`TraceLayer.tsx`，344 行）：SVG `viewBox` + `clipPath` + `clip-rule="evenodd"` 把「外框 + 选中块」合成一条 `path` 挖洞、渐变流线沿块左缘、`animateMotion` 光点、`useReducedMotion` 停光点保颜色。这是 research/12 推荐的路线，**不需要换库**。

可再补三点，全部来自上游源码：

1. **`vector-effect="non-scaling-stroke"`** —— `docling-trace`（[`docling-ts/docling-components/src/img/ImgTrace.ts`](https://github.com/docling-project/docling-ts/blob/main/docling-components/src/img/ImgTrace.ts)）的 halo(5px 白) + trace(3px 蓝) 双描边就靠它，缩放时线宽恒 1 物理像素。**命中 rect 已加**（`TraceLayer.tsx:331`）；缺的是**流线与节点描边**（`:208`/`:219`/`:237`/`:245`/`:282`/`:292` 的 `strokeWidth` 写死且未加 `vectorEffect`，实际值依次为 `{dimmed ? 5 : 9}`、`{dimmed ? 1.5 : 2.5}`、`2.5`、`8`、`{active ? 2 : 1.2}`、`1`，缩放后会变粗）。
2. **`fill-opacity: 0.0001`**（而非 `fill: none`）做命中区——[`ImgPage.ts`](https://github.com/docling-project/docling-ts/blob/main/docling-components/src/img/ImgPage.ts) 的原注：`fill:none` 收不到 `:hover`。**本仓已有**（`TraceLayer.tsx:326` `fillOpacity={active ? 0.26 : hovered ? 0.14 : 0.0001}`），无需重做。
3. **唯一坐标换算函数** [`item/index.ts normalBbox()`](https://github.com/docling-project/docling-ts/blob/main/docling-components/src/item/index.ts)（5 行）——本仓 `BBox` 已是 0..1 左上原点，不需要翻转，但值得在 `lib/utils.ts` 里放一个同名的 `toPageRect(bbox, viewport)`，把换算收敛到一处。

**图层 pointer-events 分级**（`pdf.js` [`web/annotation_layer_builder.css`](https://github.com/mozilla/pdf.js/blob/master/web/annotation_layer_builder.css)）：层 `pointer-events: none` → 内容 `none` → 每个命中元素 `auto` → 选择态 `none`。**层已经是 `pointer-events-none`**（`TraceLayer.tsx:154`），只有命中 rect 是 `pointerEvents: "all"`（`:332`）——加文本层后需复核这个 `all` 是否遮挡文本选区，而不是重做分层。

### 3.2 缩放 / 平移

- **推荐**：`react-zoom-pan-pinch@4.4.0`（15.9 KB gz，MIT，2026-12-23 push）。`<TransformWrapper>` + `<TransformComponent>` 包住 `.page-wrap` 列表，`wheel={{ step: 0.1 }}` + `pinch` + `doubleClick`，`onTransformed` 回调里把当前 `scale` 写进 `--total-scale-factor` 供文本层用。
- **更轻**：`@use-gesture/react`（9.0 KB）自己算 `transform`，但要自己写边界与惯性。
- 现状只有 5 档按钮（`[0.9, 1.1, 1.4, 1.8, 2.4]`，`DocumentViewport.tsx`），每次点击触发**全量重渲染所有页**（`useEffect(…, [pdf, pages, scale])` 里循环 `pages` 重画 canvas）——20 页文档点一次缩放要串行重画 20 个 canvas。这是体验的主要瓶颈之一，靠缩放组件 + 虚拟化一起解决。

### 3.3 数据可视化（逐页质量光谱 / 引擎降级流 / 耗时分布 / 守恒式指标）

- **逐页质量光谱**：已有（`QualitySpectrum.tsx` 色带 + `Chart` 折线）。色带是纯 DOM `oklch`，无需库。
- **引擎降级流 / 守恒式**：不要用 Sankey（ECharts 的 `sankey` 不在已注册的 3 个图表族里，加一处 `use()` 会再加体积）。用**行内分段条**（`StructureOverview.tsx` 已有雏形——每页一行、块宽按内容量）。上游同类形态：tremor 的 [`BarList.tsx`](https://github.com/tremorlabs/tremor/blob/main/src/components/BarList/BarList.tsx)（Apache-2.0，copy-paste 型，可抄 JSX 与密度感）。
- **耗时分布**：ECharts `BarChart` 横向条形足够。`docling-serve` 的 [`ResultView.tsx`](https://github.com/docling-project/docling-serve/blob/main/ui/src/components/ResultView.tsx) 只用了 5 行把 `document.timings` 按 `times` 求和取 Top-6 做徽章——照抄。
- **若要更自定义**：`d3` 子集（15 KB gz）比 `@visx`（60 KB gz / 39 包）划算得多。

### 3.4 高性能列表

- `@tanstack/react-virtual`（13.4 KB gz）。两个落点：`BlockList.tsx`（现在 `blocks.map` 全量渲染，200 块文档产生 200 个带 `motion` 的 button + 200 个 spotlight span）与 `DocumentViewport.tsx`（现在 `pages.map` 全量建 canvas，每页一张 canvas + 一份 TraceLayer）。
- 页面虚拟化要点：pdf.js 渲染是异步链式的（`DocumentViewport.tsx` 里 `for (const view of pages)` 顺序 `await task.promise`），改成「只渲染视口 ±1 页」时**必须保留 `renderTasksRef` 的 cancel 语义**（同 canvas 并发 render 会抛 `Cannot use the same canvas during multiple render() operations`，代码里已有注释）——改成虚拟化后这条约束更强。

### 3.5 进度 / 流式体验

- **逐页进度**：`@base-ui/react/progress`（3.55 KB gz，零新包）。数据侧要等服务端按 research/15 的 `event=page|stage` 出事件——**前端 `api.ts:67-70` 的 `JobEvent` 只声明了 `seq` + `status`**（后端 `api_models.py:64-72` 已发全量状态字段 9 个：seq/status/jobId/requestId/createdAt/finishedAt/warnings/error/result，但没有逐页信息），UI 拿不到逐页数据，现在动手只能做假进度条（不要做）。
- **块级渐显高亮**：`motion` 的 `staggerChildren` 慎用——`primitives.tsx` 里已写明「整组一次升起淡入即可；200 个块的文档逐个延迟会让人等十几秒」。要「块级渐显」应做**视口内触发**（IntersectionObserver + `whileInView`），且限前 N 项。
- **toast**：`sonner`（9.7 KB gz）。当前失败反馈只有顶栏一行文字（`TopBar` 的 `error`）——SSE 断流、原文 410、渲染失败都会静默变成状态栏文本，用户会以为没反应。
- **命令面板 / 图标**：已在（`cmdk` + `lucide-react`）。

### 3.6 现成开源界面可借鉴 / 直接用

| 项目 | stars / 最近 push / license | 前端栈 | 能抄什么 | 结论 |
|---|---|---|---|---|
| **docling-serve** UI | 1,982★ / 2026-12-15 / MIT | React 19.3 + Vite 8.3 + Tailwind 4.3 + `radix-ui` 1.6 + `@tanstack/react-query` + `sonner` 2.0.8 + `@docling/docling-components` | ① **`DocumentView` 的做法是把 web components 首次使用时动态 `import()`**（注释原文 "Loaded on first use, so the web components stay out of the main bundle"）；② 图片 blob URL 必须在 `useEffect` 清理里 `revokeObjectURL`；③ timings 徽章 5 行 | **可抄**（技术栈几乎同构，MIT） |
| **RAGFlow** web | 95,842★ / 2026-12-24 / Apache-2.0（主分支已是 Go） | React **18.2** + Vite **7.3** + Tailwind **3**（不是 19/8/4！） | ① [`web/src/utils/document-util.ts`](https://github.com/infiniflow/ragflow/blob/main/web/src/utils/document-util.ts) 的 `buildChunkHighlights`（坐标与页面尺寸解耦）；② [`web/src/components/document-preview/pdf-preview.tsx`](https://github.com/infiniflow/ragflow/blob/main/web/src/components/document-preview/pdf-preview.tsx) 用 `react-pdf-highlighter`（锁 `^6.1.0`）+ `workerSrc="/pdfjs-dist/pdf.worker.min.js"` 本地路径；③ 它依赖 `@tanstack/react-table`+`react-virtual` | **只抄契约**：它用的 highlighter 已两年未更新，别跟着引 |
| **MinerU** WebUI | 85,640★ / 2026-12-24 / 代码 Apache-2.0（权重 AGPL） | **Gradio ≥6.21,<7**（`mineru/kit/commands/webui.py` 强制检查版本） | 无前端源码可抄；但它的「点原文区域 → 高亮解析结果 / 点结果 → 跳回原文」交互语义（`docs/en/usage/webui.md` §Compare results with the source）是产品级的参照 | **只作交互参照** |
| **pdf.js 官方 demo**（`web/`） | 54,320★ / 2026-12-23 / Apache-2.0 | 原生 JS + 自研 CSS | 文本层/注释层 CSS 与本仓要补的东西完全对应（`web/text_layer_builder.css` 4.4 KB / `annotation_layer_builder.css` 12.2 KB） | **源码复制即可**（Apache-2.0，需带 NOTICE；注意本仓 `node_modules/pdfjs-dist/web/` 只有 `pdf_viewer.css`，builder 文件需从上游 repo 取） |
| **label-studio** | 28,922★ / 2026-12-24 / Apache-2.0 | React 18.3 + konva 8 + d3 5 + `@tanstack/react-table` 8 | `web/libs/editor/src/tags/object/Pdf.jsx`（PDF 标注标签）；KonvaVector 一批组件 | **只作参照**（栈差异大、React 18） |
| **2026 新项目** | `run-llama/liteparse`（13,783★，Apache-2.0，Rust，含 WASM 包）：`docs/.../visual-citations.mdx` 用 **PDF 点值 + 左上原点** 给 `text_items[{text,x,y,width,height}]`，与 Pumice 0..1 归一化可互转；`myhloli/DocVortex`（100★，MIT，与 research/12 §3.1 的 DocVortex ratio 结论一致）；`afizs/docnano`（71★，Python+Gradio） | — | — | 无可直接复用的 UI 组件；liteparse 的坐标口径可作对照 | **观察** |

---

## 四、现有 `frontend/src` 能力与差距

| 能力 | 现状（文件/行数） | 上游先例 | 差距 |
|---|---|---|---|
| PDF 逐页渲染 | `DocumentViewport.tsx`（350 行）：pdf.js canvas、5 档缩放、换缩放先 `cancel` 旧任务、选中块按 bbox 滚到 1/3 处 | pdf.js 官方 viewer | ⚠️ **每次缩放全量重画所有页**；无虚拟化 |
| **文本层** | **无**（只有 canvas） | pdf.js `TextLayer`（`pdfjs-dist` 已导出，无需新包） | ❌ **文本不可选中 / 不可复制 / 不可搜索** —— 最大缺口 |
| 注释层 | 无 | pdf.js `AnnotationLayer`（同样已导出） | 需要链接/表单热区时再补 |
| bbox 反白叠加 | `TraceLayer.tsx`（344 行）：`viewBox` + `clipPath evenodd`、渐变流线、`animateMotion` 光点、reduced-motion 降级；命中 rect 已有 `fillOpacity=0.0001`（`:326`）与 `vectorEffect="non-scaling-stroke"`（`:331`） | docling-ts `ImgPage.ts` / `ImgTrace.ts` | ⚠️ 流线与节点描边（`:208/219/237/245/282/292`）缺 `vector-effect`；命中 rect `pointerEvents:"all"`（`:332`）在叠文本层后需复核是否遮挡选区 |
| 缩放/平移 | 5 档按钮，无滚轮/拖拽/双指 | `react-zoom-pan-pinch` | ❌ 无手势 |
| 逐页质量光谱 | `QualitySpectrum.tsx`（268 行）+ `Chart` | docling confidence 四档 | ✅ 已领先（上游 HTTP 面无逐页） |
| 结构总览 / 每页分段条 | `StructureOverview.tsx`（229 行） | RAGFlow page 视图 / tremor `BarList` | ✅ 已有 |
| 图表 | `Chart.tsx`（130 行）：ECharts **命名空间**导入 3 图表 + 动态加载 + 主题跟随 + ResizeObserver | — | ❌ **未用图表族仍进包**（实测 352.2 KB gz vs 181.7 KB） |
| 块列表 | `BlockList.tsx`（123 行）：全量 `map` + hover spotlight + `layoutId` | `@tanstack/react-virtual` | ❌ 无虚拟化 |
| 命令面板 | `CommandPalette.tsx`（75 行，`cmdk`） | — | ✅ 已有（且已刻意不做开合动画） |
| 路由式视图过渡 | `primitives.tsx` `ViewSwap`（原生 `startViewTransition`） | `motion/react-animate-view` | ⚠️ **零调用**（`grep ViewSwap` 只命中定义）——死代码，且 Firefox 128–143 需回退 |
| 数字滚动 | `Ticker.tsx`（72 行） | — | ✅ 已有 |
| 落地态反馈 | `TopBar.tsx` 的 `error` 一行文本 | `sonner` | ❌ 无 toast：SSE 断流/410/渲染失败无声 |
| 逐页进度 | 无（前端 `api.ts:67-70` 的 `JobEvent` 只声明 `seq`+`status`） | research/15 §3 契约草案 | ❌ 依赖服务端先出事件 |
| 页面图 / pdf.js 资源 | dist 内**无** `cmaps`/`standard_fonts`/`wasm`/`iccs` | Lector 默认从 CDN 取（不能抄） | ❌ **CJK 非嵌入字体、JPX/JBIG2 扫描件渲染空白** |
| 虚拟化 / 表格 | 无 | TanStack | ❌ 无 |

---

## 五、体积 / 离线 / 许可合规检查清单

**体积（实测，2026-12-24）**

- 当前 `src/pumice/ui/dist`：`du -sk` = **3,348 KB**；全文件 gzip 合计 **1,057,151 B = 1.008 MiB**。CI 门禁只查原始 <10 MB（`.github/workflows/ci.yml:47-50`），其注释写「ADR-014 预算：gzip 后 1 MB 内」但 `docs/adr/ADR-014` 正文并无该预算条款，`grep 预算` 零命中——**gzip 预算只存在于 CI 注释，门禁并不查**，这是应补的缺口（照现状「已贴着线」这个事实不成立，只是无约束）。
- 大头拆解：`pdf.worker.min` 378.4 KB gz、`echarts` 352.2 KB gz、`index` 204.5 KB gz、`react` 67.1 KB gz、`motion` 45.0 KB gz、`css` 7.7 KB gz。
- **ECharts 按名导入实测**：改 `Chart.tsx` + 新增 `chart-parts.ts`（只导出 `BarChart`/`LineChart`/`Grid|Legend|Tooltip|CanvasRenderer`）→ 产物 2,828 KB / **886,486 B gz = 0.845 MiB**，省 **170,355 B（166.4 KB gz）**；`tsc -b` 退出 0、`vite build` 成功（在 `/tmp/fe2` 拷贝上跑，未动仓库）。带 `PieChart` 时 188.4 KB gz（`PieChart` 在 `Chart.tsx:27` 注册了但 `src/` 里**没有任何 option 用 `type: "pie"`** → 可以直接删）。
- **pdf.js 资源绝不能全量随包**（实测 gzip）：`cmaps` 169 文件 982,813 B；`standard_fonts` 16 文件 544,973 B；`wasm` 15 文件 507,602 B（`jbig2.wasm` 41.1 KB、`openjpeg.wasm` 70.6 KB、`qcms_bg.wasm` 35.5 KB、`quickjs-eval.wasm` 216.7 KB，其余为 `*_nowasm_fallback.js` 与许可文件）；`iccs` 2 文件 10,484 B。合计 **+2.04 MB gz**。
- 按需口径建议（`[推断]`）：CJK 常用 cmap 取 4 个 `Uni*-UCS2-H`（实测 gzip：GB 36.6 KB + CNS 41.4 KB + JIS 21.5 KB + KS 22.0 KB ≈ 122 KB gz）；`jbig2.wasm`+`openjpeg.wasm` ≈ 111.6 KB gz；`standard_fonts` 只取 `LiberationSans-Regular`（实测 87.8 KB gz）+ 2 个 Foxit pfb ≈ 150 KB。合计 ≈ 0.38 MB gz —— 比省下的 166 KB 多一倍，所以「补齐 pdf.js 资源」与「1 MB 预算」**不可能同时成立**，必须二选一：要么按需路由 + 接受预算上调（建议 1.5 MB），要么不做 CJK 非嵌入字体支持并写进已知限制。

**离线（CI 门禁 `frontend/scripts/check-external-refs.py` 是对抗式检查，实测各候选的新增外网串）**

| 候选 | 新增 host（会失败） | 性质 |
|---|---|---|
| `recharts` | `bit.ly`、`redux.js.org`、`redux-toolkit.js.org` | 文本常量（immer 的报错链接） |
| `react-konva`/`konva` | `konvajs.org`、`konvajs.github.io`、`flattr.com`、`www.quasimondo.com` | 文本常量 |
| `@visx/xychart` | `jedwatson.github.io` | 文本常量 |
| `@anaralabs/lector` | **`cdn.jsdelivr.net`** | **真资源加载**（pdf.js wasm/cmaps/fonts/iccs 默认基址）——**不可接受** |
| `ag-grid-community` | `www.ag-grid.com` | 文本常量 |
| `react-pdf` / `react-zoom-pan-pinch` / `sonner` / `@tanstack/*` / `@formkit/auto-animate` / `uplot` / `@react-spring/web` / `@use-gesture/react` / `@docling/docling-components` | **无** | ✅ |

- 结论：**「无外网串」是选型的硬约束**——它把 recharts / konva / visx / ag-grid 都自动淘汰，与体积结论同向。

**许可（`config/license-whitelist.json`）**

- 白名单 `npm:` 条目现状 **41 个**，与 `frontend/runtime-licenses.json` 完全一致（实测 `equal: True`）。`tests/test_ui_licenses.py` 会断言两边一致 + 许可在 `default_licenses` 内。
- 新进产物的每个包（含**传递依赖**，由 sourcemap `sources` 推导）都要登记，否则 CI 红。预判登记量：`react-zoom-pan-pinch` **0 个**（无依赖，实测 bundle 仅自身）；`sonner` **0 个**；`@tanstack/react-virtual` +1（`virtual-core`）；`react-pdf` +8（`clsx` 已有、其余 8 个 MIT）；`@base-ui/react/tooltip|toast` +4（`@floating-ui/core|dom|react-dom`、`use-sync-external-store`）；`@base-ui/react/progress` **0 个**（实测）；`@docling/docling-components` sourcemap 口径只报 1 个包，但它的 dist 内联了 `lit`/`lit-html`（BSD-3）——**若采用需在 `LICENSES.md` 里补 lit 的许可声明**。
- 全表无 GPL/AGPL/MPL 组件。需警惕的三个雷区（均不在本表默认栈内）：`ag-grid-enterprise`（Commercial）、MinerU 权重（AGPL-3.0）、Marker 权重（OpenRAIL-M）——见 research/12 §七与 licenses.md。
- `@tremor/react` 的 license 字段是 `"Apache 2.0"`（无连字符）：`collect-runtime-licenses.py` 用 `license in allowed` 精确比对 → 会报 `bad_license`。即使想用也得改白名单口径，不值得。

---

## 六、落地动作（按投入产出排序）

**先读：每引一个新前端依赖都要走完这 4 步（前 3 步有测试/CI 钉住，第 4 步靠人工同步）**

1. `frontend/package.json` 声明（ADR-014:113-116：「依赖必须声明且与 lockfile 一致」，源码 import 的每个包都要声明）+ `npm install --package-lock-only` 重生成 `package-lock.json`（手拼 `node_modules` 会让 `npm ci` 失败；CI 的 `npm ci --prefix frontend`（`.github/workflows/ci.yml:20` 缓存 `frontend/package-lock.json`）就是这条的守卫）。
2. 跑 `python3 frontend/scripts/collect-runtime-licenses.py --write` 重生成 `frontend/runtime-licenses.json`（`tests/test_ui_licenses.py:40-51` 要求白名单 `npm:` 集合与它完全相等；`:93-107` 还禁止「登记了但产物里没有」的死依赖）。
3. `config/license-whitelist.json` 的 `npm:` 前缀登记新包及其传递依赖 → 再 `cp config/license-whitelist.json src/pumice/data/license-whitelist.json`（`tests/test_delivery_deps.py:143-161` 的 `test_packaged_whitelist_copy_matches_the_source_of_truth` 逐字节比对两份，`assert packaged == source` 在 `:157`）。
4. 更新 `src/pumice/ui/vendor/LICENSES.md` 的「运行时依赖（N 个）」计数与条目——**这一步没有测试断言**（`tests/test_ui.py:49-53` 只查 `/ui/vendor/LICENSE` 正文含 "Apache License"，不查 `LICENSES.md` 的计数），靠人工同步。

---

### 落地动作清单

1. **`frontend/src/components/Chart.tsx` + 新 `frontend/src/components/chart-parts.ts`：ECharts 改按名导入，删掉未用的 `PieChart`。**
   改法（已验证编译通过）：新文件只 `export { BarChart, LineChart } from "echarts/charts"`、`export { GridComponent, LegendComponent, TooltipComponent } from "echarts/components"`、`export { CanvasRenderer } from "echarts/renderers"`；`Chart.tsx` 里把 `Promise.all([import("echarts/core"), import("echarts/charts"), import("echarts/components"), import("echarts/renderers")])` 换成 `Promise.all([import("echarts/core"), import("./chart-parts")])`，`use` 用 `parts.XXX`。收益：**−166.4 KB gz**（1.008 → 0.845 MiB），零新依赖、零许可变更、零外网串。风险：`EChartsOption` 类型仍从 `"echarts"` 引（保持原样即可，不影响运行时）。

2. **`frontend/src/components/DocumentViewport.tsx`：加 pdf.js 文本层。**
   `import { TextLayer } from "pdfjs-dist"`（`build/pdf.mjs` 已导出，`types/src/display/text_layer.d.ts` 给出 `new TextLayer({ textContentSource: page.streamTextContent(), container, viewport })` + `render()`）；每页在 `<canvas>` 之上加一个 `<div className="textLayer">`；CSS 直接从本仓已有的 `node_modules/pdfjs-dist/web/pdf_viewer.css` 拄 `.textLayer` 段（本仓该目录**无** `text_layer_builder.css`）：**并自己把 `--total-scale-factor` 与 `--scale-round-x/y` 设到 `.page-wrap` 上**（pdf.js 自己的 `.pdfViewer .page` 才定义这两个变量，见 `pdf_viewer.css:6370-6374`；`TextLayer` 构造函数会调 `setLayerDimensions`，这两个变量未定义时 width 声明无效、尺寸算不出）。配套把 `TraceLayer` 的**命中 rect** `pointerEvents:"all"`（`:332`）复核是否遮挡文本选区（层本身已 `pointer-events-none`，`:154`）。收益：文本可选/可复制/可搜索 + 高亮，是本轮**视觉体验**最大提升。

3. **`frontend/src/components/DocumentViewport.tsx` + 新 `frontend/src/hooks/useViewportZoom.ts`：手势缩放平移，并只重画视口内页面。**
   优先 `react-zoom-pan-pinch@4.4.0`（15.9 KB gz）；同时把现有 `for (const view of pages)` 的全量渲染改成「可见页 ±1」，保留 `renderTasksRef` 的 cancel 语义。收益：去掉「点一次缩放等 20 个 canvas」的卡顿。

4. **`frontend/src/components/BlockList.tsx` + `DocumentViewport.tsx`：`@tanstack/react-virtual`（13.4 KB gz）虚拟化块列表与页面列表。**
   注意 `BlockList` 的 `spotlightRefs`（`Map<index, span>`）在虚拟化后会随卸载消失，需要改成事件内联查 `e.currentTarget.querySelector`；选中项滚入视野的 `querySelector` 也要换成 `virtualizer.scrollToIndex`。

5. **`frontend/src/main.tsx` / `App.tsx` + 新 `frontend/src/components/Toaster.tsx`：接 `sonner`（9.7 KB gz），并把 `motion/react-animate-view` 的 `AnimateView`（3.4 KB gz，React 19.3 原生 ViewTransition）引到具体视图切换点（需先定落点；`ViewSwap` 零调用，单独决定删留）。**
   `sonner` 用在：SSE 断流（`sse.ts` 的 `onError`）、原文 410、渲染失败；`AnimateView` 用在分栏/视图切换。需走上方「4 步」（无传递依赖）、`import "sonner/dist/styles.css"`。
   逐页进度条（`@base-ui/react/progress`，3.55 KB gz 零新包）**排在服务端按 research/15 出 `event=page|stage` 之后**——现在做只能画假进度。

---

## 七、未核项与残留风险

- `[推断]` CJK 非嵌入字体 / JPX / JBIG2 的「空白页」影响面本轮**未实跑**：只看源码确认默认不配 `cMapUrl`/`wasmUrl` 时 `BaseBinaryDataFactory.fetch` 会抛 `Ensure that the ... API parameter is provided`。建议拿一份带非嵌入中文字体或 JBIG2 扫描件的样本实测一次。
- `[推断]` `cmaps`/`standard_fonts`/`wasm` 按需子集的精确字节数按「取 4 个 `Uni*-UCS2-H` + 2 个 wasm + 1 个 TTF + 2 个 pfb」估算（单个文件已实测），未实测裁剪后的构建产物。
- `[实测]` 的体积基线取测量当时（2026-12-24 15:3x）的 `src/pumice/ui/dist`；该目录当日有其他任务在改（`index-*.js` 哈希已变），基线数字（1,057,151 B gz / 3,348 KB）以测量时快照为准，绝对量级不受影响。
- `[实测]` 中 `react-zoom-pan-pinch`/`@tanstack/*`/`sonner` 等的体积是 esbuild 单入口 bundle，**未在本仓 Vite 8（rolldown）里合入实测**；ECharts 按名导入那项是真实 `vite build` 实测。
- `@tanstack/react-table` v9 的 `useTable` 新 API 只在类型层确认（导出符号），未读迁移文档；若真要表格得先读 v9 指南。
- `react-pdf` 的 13.1 KB gz 是「不含 pdf.js、不含 CSS」；它的 `TextLayer.css`/`AnnotationLayer.css` 另计（1.5 KB + 2.3 KB gz）。
- 上游 `ViewSwap`（`primitives.tsx`）零调用——是否删除由后续任务决定（本轮不改代码）。
