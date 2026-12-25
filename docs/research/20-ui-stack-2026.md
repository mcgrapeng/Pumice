# 20 · 前端推倒重写的技术栈选型（2026-12-25）

用途：现有 UI 与「卷宗袋」视觉方向已被否决，要重写。本篇只回答选型：组件基座、样式、动效、工作台布局、表格/虚拟滚动、图表、文档渲染、标注缩放、流式富文本、状态、图标字体，各自选谁、四档结论、代价多大。**不改产品代码。**

**取证边界（2026-12-25 当日）**

- `[已核验·npm]`：`registry.npmjs.org/<pkg>` 取 version / license / dist.unpackedSize / time.modified / dependencies / peerDependencies；`api.npmjs.org/downloads/point/last-week` 取周下载。
- `[已核验·GitHub]`：`gh api repos/*` 取 stars / pushed_at / license.spdx_id / archived；`gh api .../git/trees/<b>?recursive=1` 列全仓文件后定点 `raw.githubusercontent.com` 读原文；LICENSE 读原文逐字核。
- `[已核验·本机]`：在 `/tmp/ui-stack/bench` 用 `esbuild@0.28.0 --bundle --minify --format=esm --target=es2022` 测每个候选的**上限**（`export *`，全部导出）与**实际**（按名导入真实会用的符号）min+gzip（`gzip -9`），并扫产物里的 `https?://host` 与 `check-external-refs.py` 的 `ALLOWED_HOSTS` 比对；**另把 `frontend/` 拷到 `/tmp` 装候选依赖跑真实 `vite build`（Vite 8.4.5 / rolldown）与 `tsc -b`**——仓库内未改任何文件。
- `[已核验·MDN BCD]`：`mdn/browser-compat-data` 主分支原始 JSON 核浏览器下限。
- `[文档声称]`：上游 README/许可页写了但未实跑。`[厂商自测]`：不作客观结论用。`[仓内]`：本仓源码。

---

## 一、结论摘要

| # | 结论 | 分档 |
|---|---|---|
| 1 | **组件基座维持 Base UI 1.10.0 + shadcn 源码复制模式**，但 shadcn 上游结构已变：组件现在在 `apps/v4/registry/bases/{base,radix,aria,ui-sdk}/ui/`（base 变体 65 个文件，用 `@base-ui/react` + `cn` + `cva`），样式在 `apps/v4/registry/styles/style-*.css`（9 套，每套 ~1,840 行 / ~79 KB / ~444 个 `cn-*` 类）。**`new-york` 注册表项仍声明 radix 依赖**（`apps/v4/public/r/styles/new-york/button.json` → `["@radix-ui/react-slot"]`），直接抄会引错基座 | 已核验 |
| 2 | **GSAP 现行许可是「Standard 'no charge' license」，不是 OSI 许可**：npm `license` 字段原文即 `Standard 'no charge' license: https://gsap.com/standard-license.`（非 SPDX），`collect-runtime-licenses.py` 会把它记进清单、`test_runtime_licenses_are_whitelisted` 精确比对必然失败；条款含「Webflow 可随时修改许可」「禁止用于可视化动画搭建工具」「不得移除版权声明」，产物里还带 `gsap.com` 串。**否决**（许可 + 外链门禁双杀） | 已核验 |
| 3 | **React Bits / Animate UI / Canvas UI 的 LICENSE.md 是「MIT + Commons Clause」**（逐字核过三份），限制「不得单独或打包转售组件本身」。SPDX 判定为 `NOASSERTION`，不在 `default_licenses` 内。**否决**（许可）。它们的动效实现本身可读，但抄进仓库即带入 Commons Clause | 已核验 |
| 4 | **「无外网串」这条硬约束又淘汰了一批看起来很好的库**：`@xyflow/react`（`reactflow.dev` 署名链接）、`@mantine/core`（`mantine.dev`）、`chart.js`（`www.chartjs.org`）、`nuqs`（`nuqs.dev`）、`immer`（`bit.ly`）、`lightweight-charts`（`www.tradingview.com`）、`react-mosaic-component`（7 个 host）、`openseadragon`（5 个，含默认瓦片源 `tile.openstreetmap.org`）。与体积结论同向 | 已核验 |
| 5 | **真资源加载（不是文本常量）的四个必须否决**：`@rive-app/react-canvas`（`unpkg.com`/`cdn.jsdelivr.net` 拉 wasm）、`@embedpdf/engines`（`cdn.jsdelivr.net` 拉 7 套字体 + pdfium.wasm）、`@iconify/react`（`api.iconify.design`）、`@anaralabs/lector`（默认 `cdn.jsdelivr.net`） | 已核验 |
| 6 | **两套组合都实测过真实 Vite 构建**（基线 3,072 KB / 959,152 B gz）：**A「稳妥轻量」** 3,180 KB / **988,612 B gz**（+29 KB，新增 9 包，门禁通过）；**B「高动态表现」懒加载** 4,248 KB / **1,295,137 B gz**（新增 28 包，入口 chunk 从 267 KB gz 降到 300 KB gz，去掉 `@xyflow/react` 后门禁通过）。全部 28 个新包的 `license` 字段逐个核过，均在 `default_licenses` 内 | 已核验·本机 |
| 7 | **带 sourcemap 的产物已经超 CI 体积门禁**：基线开 sourcemap 是 12,096 KB（`du -sk`），CI 门禁是 `< 10240`（`.github/workflows/ci.yml:50`）。`sourcemap: false` 必须保持；`collect-runtime-licenses.py` 在临时目录开 sourcemap 构建，不入库，不受影响 | 已核验·本机 |
| 8 | **CJK 字体不要用 fontsource 的切片包**：`@fontsource-variable/noto-sans-sc` 4.76 MB / 101 个 woff2；按 `frontend/src` 实际用字（845 个唯一 CJK 字符 + ASCII）只需 97 个切片中的 22 个，仍要 **1,229 KB**。改用 OFL 的 NotoSansSC 可变字体（17.8 MB）按实际用字子集化：**保留 wght 轴 272 KB woff2，静态 400 字重 143 KB**。OFL-1.1 已在白名单 | 已核验·本机 |
| 9 | **仓内两处与文档不符，重写时会踩到**：① ADR-014:96 说 `frontend/src/components/ui/` 有 `tabs.tsx`——**该目录不存在**；② `DocumentViewport.tsx:140` 的 `new URL("./vendor/pdfjs/", location.href)` 在深链 `/ui/jobs/abc` 下解析成 `/ui/jobs/vendor/pdfjs/`（404），CJK 非嵌入字体在审阅页会白页。routes 是单段 `/jobs/:jobId`（`App.tsx:33`） | 已核验（仓内） |
| 10 | **pdf.js 资源缺口已闭合**：`src/pumice/ui/vendor/pdfjs/{cmaps,standard_fonts,wasm,iccs}` 已在包内（3.8 MB raw / 2.04 MB gz），`DocumentViewport.tsx:141-147` 传了四个 URL。research/14 记的「一个都没进产物」不再成立 | 已核验（仓内） |

---

## 二、候选总表

体积口径：`[本机]` esbuild 单入口，`react`/`react-dom`/`react/jsx-runtime`/`pdfjs-dist` 标 external，只算**新增**字节；「上限」= `export *`（全导出），「实际」= 按名导入真实会用的符号。`gate` = 产物里出现、且不在 `check-external-refs.py` `ALLOWED_HOSTS` 内的 host。React 19 一栏只标 peer 不满足的情况。

### 2.1 组件基座

| 包 | 版本 | 周下载 | stars / pushed | 许可 | 上限 gz | 实际 gz | gate | React 19.3 | 离线 | 结论 |
|---|---|---|---|---|---|---|---|---|---|---|
| `@base-ui/react` | 1.10.0 | 36.56M | 11,727 / 2026-12-25 | MIT | 186 KB | **54 KB**（Dialog+Tabs+Tooltip+Progress+Popover） | — | ✅ `^17\|\|^18\|\|^19` | ✅ | **采用（已在）** |
| `radix-ui`（统一包） | 1.9.1 | 32.52M | 19,870 / 2026-12-24 | MIT | 84 KB | 37 KB | — | ✅ | ✅ | **可选插件**：55 个传递依赖，与 Base UI 功能重叠 |
| `react-aria-components` | 1.23.0 | 8.75M | 16,174 / 2026-12-23 | Apache-2.0 | 282 KB | 60 KB | — | ✅ | ✅ | **可选插件**：a11y 最强（Adobe），代价是自带设计系统与 60 KB |
| `@chakra-ui/react` v3 | 3.38.0 | 2.31M | 40,838 / 2026-12-22 | MIT | 335 KB | 54 KB | — | ✅ `>=18` | ✅ | **仅借鉴**：底层就是 `@ark-ui/react` + emotion，两层间接 |
| `@ark-ui/react` | 5.40.3 | 1.56M | 5,527 / 2026-12-22 | MIT | 302 KB | 41 KB | — | ✅ `>=18` | ✅ | **仅借鉴**：69 个 `@zag-js/*` 依赖 |
| `@mantine/core` | 9.9.2 | 4.61M | 32,151 / 2026-12-24 | MIT | 230 KB | 51 KB | **`mantine.dev`** | ✅ `^19.2.0` | ✅ | **否决**（外链门禁） |
| `@heroui/react` | 3.2.9 | 1.22M | 31,486 / 2026-12-23 | Apache-2.0 | 371 KB | **124 KB** | — | ✅ `>=19` | ✅ | **否决**（体积：同 6 个组件是 Base UI 的 2.3×） |
| shadcn/ui（源码复制） | 仓 131,534★ | — | 131,534 / 2026-12-24 | MIT | 0（复制） | 单组件 1.5–2.0 KB 源码 | — | ✅ | ✅ | **采用（复制式）**：走 `bases/base/` 变体，见 §四 |
| `class-variance-authority` | 0.7.1 | 93.04M | 6,931 / 2026-12-24 | Apache-2.0 | 0.5 KB | 0.5 KB | — | — | ✅ | **采用**：shadcn base 变体的变体类依赖 |
| `cn`（shadcn 自研） | 0.5.2 | 31.28M | 1,842 / 2026-11-02 | MIT | 10.8 KB | 10.8 KB | — | — | ✅ | **否决**：比 `clsx`+`tailwind-merge`（合计 9.0 KB）还大，无收益 |
| `tailwind-variants` | 4.2.0 | 7.36M | 3,344 / 2026-12-23 | MIT | 17 KB | 17 KB | — | — | ✅ | **否决**（体积，cva 0.5 KB 够用） |
| `@shadcn/react` | 0.3.1 | 8.16M† | 131,534（同仓） | MIT | — | 6.1 KB（`message-scroller`） | — | ✅ `>=19` | ✅ | **仅借鉴**：只导出 `./questionnaire` 与 `./message-scroller` 两个入口 |
| `@floating-ui/react-dom` | 2.1.10 | 134.22M | — | MIT | 9.3 KB | 5.4 KB | — | ✅ | ✅ | **可选插件**：Base UI 已内含 |

† `@shadcn/react` 的 815 万周下载与「只有两个导出」不相称，疑为 CLI 拉取穿透，**不作为热度证据**。

### 2.2 样式体系

| 项 | 事实 | 结论 |
|---|---|---|
| Tailwind CSS 4.3.5 | MIT，99,193★，203.51M 周下载，npm 2026-12-09 | **采用（已在）** |
| oklch / color-mix | MDN BCD：oklch chrome 111 / **safari 15.4** / firefox 113；color-mix chrome 111 / **safari 16.2** / firefox 113。仓内 `index.css` 有 86 处 oklch、8 处 color-mix、**0 处 hex/rgb 回退**；但**构建产物里 oklch 已被 Lightning CSS 全部降级**（`oklch(` 0 次、`lab(` 85 次、hex 回退 67 处，且回退写在 `lab()` 之前）→ Safari 15.0–15.3 走 hex 回退 | **采用**：下限安全由构建链保证，不需手写回退 |
| 容器查询 `@container` | chrome 105 / safari 16 / firefox 110；Tailwind 4.3.5 + Lightning CSS 实测能产出 `container-type:inline-size` 与 `@container (width>=300px)` | **采用**：三栏面板按容器宽度而非视口断点排版 |
| `:has()` | chrome 105 / safari 15.4 / firefox 121 | **采用** |
| `text-wrap: balance` | chrome 114 / safari 17.5 / firefox 121 | **渐进增强**（Firefox 128 满足，Safari 15–17.4 无效，不影响可读性） |
| `backdrop-filter` | 无前缀需 **safari 18** / firefox 103 / chrome 76。**实测 Lightning CSS：源码同时写 `-webkit-` 与标准属性时只保留 `-webkit-`；只写标准属性时两个都产出**——仓内 `index.css:246` 的注释结论正确，产物里 5 处 `-webkit-` + 5 处标准属性 | **采用**：只写标准属性 |
| `light-dark()` | chrome 123 / **safari 17.5** / firefox 120 | **否决**（下限 safari 15 不满足；主题已是显式 `data-theme`，不用系统色） |
| `@starting-style` / `transition-behavior` | chrome 117 / **safari 17.5–17.4** / firefox 129 | **渐进增强**（入场动画在 Safari 15–17.4 直接无动画，不影响信息） |
| CSS anchor positioning | chrome 125 / **safari 26** / firefox 147 | **否决**（下限差 11 个大版本；浮层定位继续用 Base UI 的 Floating UI） |
| View Transitions API | chrome 111 / **safari 18** / **firefox 144** | **渐进增强**：见 §2.3 的 react-dom 兜底事实 |
| `@scope` / `field-sizing` / `interpolate-size` | safari 26.4 / 26.2 / preview | **否决**（下限不满足） |
| `tw-animate-css` 1.5.0 | MIT，55.50M 周下载，829★，30.6 KB CSS（几乎全是 `@property`） | **可选**：shadcn 的 `data-open:`/`data-closed:` 动画变体依赖它 |
| `tailwindcss-motion` 1.1.1 | MIT，npm 2025-06-10 / repo push 2026-02-12 | **否决**（活跃度） |

### 2.3 动效

| 包 | 版本 | 周下载 | stars / pushed | 许可 | 上限 gz | 实际 gz | gate | 结论 |
|---|---|---|---|---|---|---|---|---|
| `motion` | 15.0.3 | 39.04M | 37,362 / 2026-12-24 | MIT | 73 KB | **58 KB**（`motion/react` 的 motion+AnimatePresence） | — | **采用（已在）** |
| `motion/mini` | 同上 | — | — | MIT | — | **3.3 KB**（`animate`） | — | **采用**：不需要 React 组件时的最小入口 |
| `motion`（dom 入口） | 同上 | — | — | MIT | — | 31 KB（`animate`+`stagger`） | — | **可选** |
| `motion/vgpu` | 同上 | — | — | MIT | — | 5.1 KB（`vgpuEffect`） | — | **仅借鉴**：WebGL 后端，客户机无 GPU 风险未测 |
| `motion/react-animate-view` | 同上 | — | — | MIT | — | **3.4 KB**（`AnimateView`） | — | **采用**：官方桥接 React 19 `<ViewTransition>`；源码 `framer-motion/dist/es/components/AnimateView/index.mjs` 明确 `throw new Error("AnimateView requires React 19.3 or later.")`，本仓 react 19.3.1 实测 `typeof React.ViewTransition === "symbol"` 满足 |
| `@number-flow/react` | 0.6.2 | 3.26M | 8,009 / 2026-09-20 | MIT（`LICENSE.md` 逐字核） | 5.2 KB | **6.0 KB** | — | **采用**：数字滚动；`number-flow` 核心同 MIT |
| `@formkit/auto-animate` | 0.11.0 | 2.80M | 14,029 / 2026-11-24 | MIT | 4.2 KB | 4.1 KB | — | **采用**：列表增删一行式过渡 |
| `animejs` | 5.1.0 | 1.13M | 76,472 / 2026-12-16 | MIT | 47 KB | **16 KB**（animate+stagger+createTimeline） | — | **可选插件**：需要「时间线编排」（多段解析阶段依次播放）时用 |
| `@react-spring/web` | 10.1.2 | 6.22M | 29,414 / 2026-12-24 | MIT | 20 KB | 17 KB | — | **可选插件**：物理驱动连续动画；Motion 的 spring 已覆盖多数场景 |
| `gsap` | 3.15.1 | 9.00M | 32,988 / 2026-11-04 | **非 SPDX**「Standard 'no charge' license」 | 27 KB | 27 KB | **`gsap.com`** | **否决**（许可 + 门禁），见 §一.2 |
| `lenis` | 1.3.32 | 3.13M | 18,016 / 2026-12-23 | MIT | — | 6.8 KB | — | **否决**（场景）：平滑滚动是营销页手法，质检台是工作面，惯性滚动会干扰按 bbox 精确定位 |
| `@paper-design/shaders-react` | 0.0.84 | 1.36M | 4,281 / 2026-12-18 | Apache-2.0 | 80 KB | **8.2 KB**（`MeshGradient`） | — | **可选插件**：背景质感；WebGL 在无 GPU 客户机的帧率未测 |
| `three` / `@react-three/fiber` | 0.188.0 / 9.8.2 | 47.85M / 9.84M | 122,570 / 34,644 | MIT / MIT | 188 / 248 KB | 131 / **247 KB** | r3f：`docs.pmnd.rs`、`opencollective.com` | **否决**（体积 + 门禁 + 过度设计） |
| `lottie-react` | 3.1.2 | 4.62M | 33,388 / **2025-09-01** | MIT | 198 KB | 80 KB | — | **否决**（体积 + 上游活跃度；且要额外带动画资产文件） |
| `@rive-app/react-canvas` | 4.45.0 | 937k | 1,084 / 2026-12-25 | MIT | 99 KB | 99 KB | **`cdn.jsdelivr.net`、`unpkg.com`、`rive.app`** | **否决**（离线：wasm 默认从 CDN 拉） |
| `ogl` | 1.0.11 | 1.04M | — | Unlicense | 38 KB | 12 KB | — | **仅借鉴** |
| React Bits / Animate UI / Canvas UI | — | — | 55,005 / 5,554 / 6,101 | **MIT + Commons Clause** | — | — | — | **否决**（许可），见 §一.3 |
| FLIP / rAF | 原生 | — | — | — | 0 | 0 | — | **采用**：`layoutId` 已由 Motion 提供；跨面板联动用 rAF 合批 |

**View Transitions 的降级事实（已核验）**：`react-dom@19.3.1` 的 `startViewTransition`（`cjs/react-dom-client.development.js:24283`）**没有 `typeof` 守卫**，直接 `ownerDocument.startViewTransition({...})`，仅靠外层 `try/catch` 兜底——catch 里依次调 `mutationCallback()` / `layoutCallback()` / `finishedAnimation()` 后返回 `null`。所以 Firefox 128–143 上 React 19.3 的 `<ViewTransition>` 是「更新照做、无动画」，不会抛错。**未在浏览器实跑**。

### 2.4 工作台布局

| 包 | 版本 | 周下载 | stars / pushed | 许可 | 上限 gz | 实际 gz | gate | 结论 |
|---|---|---|---|---|---|---|---|---|
| `react-resizable-panels` | 4.28.1 | 34.09M | 5,505 / 2026-12-24 | MIT | 56 KB | **18 KB**（Group+Panel+Separator） | — | **采用（已在）**：v4 已改名 `Group`/`Panel`/`Separator`，源码在 `lib/flex/components/` |
| `dockview-react` | 8.11.1 | 1.11M（`dockview`） | 3,612 / 2026-12-25 | MIT（`packages/dockview*/LICENCE.md` 逐字核；**`dockview-enterprise` 是专有商业许可，必须避开**） | 98 KB | **102 KB**（`DockviewReact`）+ CSS 12.7 KB gz | — | **可选插件**：要「可拖拽标签页 / 浮动面板 / 布局持久化」时才值 100 KB；CSS 里只有 `github.com` 文本常量 |
| `@xyflow/react` | 13.1.0 | 25.83M | 39,486 / 2026-12-23 | MIT | 90 KB | 85 KB | **`reactflow.dev`** | **否决（默认栈）**：产物含署名链接常量；源码里 `proOptions.hideAttribution` 能不渲染该 `<a>`，但 URL 字符串仍在产物里，门禁照拦。要用需先决定是否把 `reactflow.dev` 加进 `ALLOWED_HOSTS`（它是文本常量不是资源加载，但这是门禁口径变更） |
| `@dnd-kit/core` | 6.3.1 | 47.67M | 18,057 / 2026-12-21 | MIT | 14 KB | 12 KB | — | **采用**：块拖拽重排 / 面板拖放 |
| `vaul` | 1.1.2 | 31.61M | 8,893 / 2026-12-23 | MIT | 26 KB | 26 KB | — | **可选插件**：底部抽屉（依赖 `@radix-ui/react-dialog`，已在产物里） |
| `embla-carousel-react` | 8.6.0 | 28.91M | 8,646 / 2026-12-23 | MIT | — | 7.9 KB | — | **否决**（场景：逐页对照不需要轮播） |
| `golden-layout` | 2.6.0 | 33k | 6,724 / 2026-09-12 | MIT | 30 KB | 30 KB | — | **否决**（活跃度：npm 最后发布 2023-02-21） |
| `react-mosaic-component` | 7.3.0 | 113k | 4,805 / 2026-12-16 | Apache-2.0 | 44 KB | 41 KB | **7 个 host** | **否决**（门禁 + 依赖 `react-dnd`/`lodash-es`/`uuid`） |

### 2.5 数据表与虚拟滚动

| 包 | 版本 | 周下载 | stars / pushed | 许可 | 上限 gz | 实际 gz | 结论 |
|---|---|---|---|---|---|---|---|
| `@tanstack/react-table` | 9.3.7 | 41.05M | 28,828 / 2026-12-24 | MIT | 35 KB | **9.3 KB** | **采用**：v9 导出 `useTable`（**`useReactTable` 已不存在**，实测 `'useReactTable' in m === false`）+ `tableFeatures`/`createColumnHelper`；写代码前须读 v9 迁移指南 |
| `@tanstack/react-virtual` | 3.15.4 | 48.92M | 7,268 / 2026-12-23 | MIT | 13 KB | 13 KB | **采用**：已在 `package.json`，但**源码零 import**，且不在 `runtime-licenses.json` 里——真用上才登记，否则会成死依赖 |
| `@tanstack/react-query` | 5.108.9 | 99.63M | 50,843 / 2026-12-23 | MIT | 14 KB | 9.8 KB | **采用（已在）** |
| `@tanstack/react-router` | 1.172.1 | 34.34M | 15,494 / 2026-12-25 | MIT | 33 KB | 25 KB | **否决**（迁移成本：`react-router` 8.5.5 已在栈内且够用） |
| `@tanstack/react-form` | 1.33.6 | 7.38M | 6,791 / 2026-12-24 | MIT | 18 KB | 16 KB | **可选插件**：设置页表单变多时 |
| `@tanstack/react-store` | 0.11.4 | 47.15M | 922 / 2026-12-18 | MIT | 3.9 KB | 1.4 KB | **可选**（react-table v9 已带） |
| `@tanstack/react-pacer` | 0.24.1 | 1.46M | 802 / 2026-12-25 | MIT | 10.6 KB | 4.2 KB | **可选**：节流/防抖/限速 |
| `@tanstack/react-db` | 1.0.0-rc.1.10 | 2.24M | 4,019 / 2026-12-24 | MIT | 121 KB | 74 KB | **否决**（rc + 体积 + 门禁 `tanstack.com`） |

### 2.6 图表

| 包 | 版本 | 周下载 | stars / pushed | 许可 | 上限 gz | 实际 gz | gate | 结论 |
|---|---|---|---|---|---|---|---|---|
| `echarts` | 6.1.0 | 12.59M | 68,037 / 2026-12-15 | Apache-2.0 | 374 KB | **185 KB**（Bar+Line+Grid+Tooltip+Legend+Canvas） | — | **采用（已在）**：`Chart.tsx:19-27` 已改走 `echarts/lib/chart/*` 子路径；产物 `echarts-*.js` 实测 188 KB gz |
| `@tanstack/charts` | 1.6.1 | 1.88M | 892 / 2026-12-23（**2026-07-28 新建**，44 个版本） | MIT | 70 KB | **33.7 KB**（`defineChart`+`tooltip`+`Chart`，11 个包：`d3-{array,color,format,interpolate,path,scale,shape,time,time-format}`+`internmap`） | — | **可选插件**：唯一把 a11y 写进类型签名的图表库（`ariaLabel` 必填、`ariaDescription`、`onFocusChange` 键盘焦点）；README 明确「新应用用 `@tanstack/charts/react`，`@tanstack/react-charts` 是兼容包」。**未实跑渲染** |
| `d3`（子集） | 7.9.2 | 37.63M | 114,256 / 2026-12-12 | ISC | 104 KB | **14 KB**（scaleLinear+line+extent+max） | — | **可选**：手绘 SVG（质量光谱的 radar / 树状图） |
| `uplot` | 1.6.32 | 1.34M | 10,769 / 2026-12-23（**npm 2025-03-14**） | MIT | 22 KB | 22 KB | — | **可选**：>10 万点才值；逐页数据几百点 |
| `chart.js` | 4.6.4 | 18.37M | 67,908 / 2026-12-24 | MIT | 75 KB | 50 KB | **`www.chartjs.org`** | **否决**（门禁） |
| `lightweight-charts` | 5.4.0 | 1.81M | 18,488 / 2026-12-18 | Apache-2.0 | 62 KB | 53 KB | **`www.tradingview.com`** | **否决**（门禁 + 场景：金融 K 线） |
| `recharts` | 3.11.3 | 72.71M | 27,968 / 2026-12-24 | MIT | 191 KB | 123 KB | **`bit.ly`、`redux.js.org`、`redux-toolkit.js.org`** | **否决**（门禁 + 体积 + 10 个依赖含 redux/immer）。**shadcn 的 `chart.tsx` 依赖 `recharts@3.8.0`——抄它就必须抄 recharts** |
| `@visx/xychart` | 4.0.0 | 540k | 21,149 / **2026-06-22** | MIT | 71 KB | 47 KB | **`jedwatson.github.io`** | **否决**（门禁 + 16 个依赖） |
| `@nivo/core` + `@nivo/line` | 0.99.0 | 1.95M | 14,150 / 2026-07-21（**npm 2025-05-23**） | MIT | 64 / 96 KB | 96 KB | — | **否决**（活跃度 + 体积） |
| `@observablehq/plot` | 0.6.19 | 1.35M | 5,472 / 2026-12-12 | ISC | 138 KB | 138 KB | — | **否决**（体积，全量 138 KB 无法 tree-shake） |
| `@tremor/react` | 3.18.7 | 546k | 3,799 / **2025-10-10** | license 字段是 `"Apache 2.0"`（无连字符） | — | — | — | **否决**（活跃度 + peer 只到 React 18 + license 字段过不了精确比对）。`tremorlabs/tremor` 的 `BarList.tsx` 可抄（Apache-2.0） |

### 2.7 文档渲染

| 包 | 版本 | 周下载 | stars / pushed | 许可 | 上限 gz | 实际 gz | gate | 结论 |
|---|---|---|---|---|---|---|---|---|
| `pdfjs-dist` | 6.5.438 | 70.33M | 54,320 / 2026-12-25 | Apache-2.0 | — | 已在产物（worker 378 KB gz） | — | **采用（已在）**：`TextLayer` 已实现（`DocumentViewport.tsx:273`）；资源已随包（§一.10） |
| `react-pdf` | 11.1.0 | 10.67M | 11,203 / 2026-12-23 | MIT | 13 KB | 12 KB | — | **可选插件**：依赖 `pdfjs-dist 6.5.438`（与本仓同版），只在要 `<Outline>/<Thumbnail>` 现成组件时；现有手写层已等价 |
| `@embedpdf/core` + `engines` | 3.10.0 / 2.15.1 | 1.17M / 980k | 4,737 / 2026-12-24 | Apache-2.0 / MIT | 32 / 198 KB | — | engines：**`cdn.jsdelivr.net`、`emscripten.org`** | **否决**（离线：7 套字体与 pdfium.wasm 默认从 jsDelivr 拉；`@embedpdf/viewer` 解包 37.8 MB）。仓库 LICENSE 明确「库 Apache-2.0，`cloudpdf/server` 是 FCL-1.0-ALv2 公平源码」——**别装 `@cloudpdf/*`** |
| `mupdf` | 1.28.6 | 1.12M | 615 / 2026-07-01 | **AGPL-3.0-or-later** | — | — | — | **否决**（许可） |
| `@hyzyla/pdfium` | 3.0.1 | 1.62M | 201 / 2026-12-03 | MIT | 40 KB | — | **`emscripten.org`** | **否决**（门禁 + 只有 201★） |
| `pdf-lib` | 1.17.1 | 40.92M | 8,731 / **2024-07-17** | MIT | 177 KB | 175 KB | — | **否决**（活跃度 + 体积：只用来生成/改 PDF，质检台不需要） |
| `react-pdf-highlighter` | 8.0.0-rc.0 | 102k | 1,416 / **2024-11-22** | MIT | — | — | — | **否决**（活跃度：两年未动，React 18 时代） |

### 2.8 标注 / 高亮 / 缩放

| 包 | 版本 | 周下载 | stars / pushed | 许可 | 上限 gz | 实际 gz | gate | 结论 |
|---|---|---|---|---|---|---|---|---|
| `react-zoom-pan-pinch` | 4.4.0 | 4.09M | 1,980 / 2026-12-23 | MIT | 18 KB | **15.5 KB** | — | **采用**：滚轮/双指/双击缩放 + 平移；`onTransformed` 把 scale 写进 `--total-scale-factor` 供文本层用 |
| `@use-gesture/react` | 10.3.1 | 9.85M | 9,639 / **2024-07-15** | MIT | 9 KB | 8.7 KB | — | **可选**（活跃度：仓库两年未推） |
| `panzoom` | 9.4.4 | 216k | 2,018 / 2026-03-30 | MIT | 7 KB | 7 KB | — | **可选**：非 React 的最小平移缩放 |
| `d3-zoom` | 3.0.1 | 61.27M | 537 / 2026-11-03 | ISC | 18 KB | 18 KB | — | **可选** |
| `openseadragon` | 6.1.1 | 202k | 3,554 / 2026-12-16 | BSD-3-Clause | 87 KB | 87 KB | **5 个 host**（含 `tile.openstreetmap.org` 默认瓦片源） | **否决**（门禁 + 场景：瓦片金字塔是给超大图/地图的） |
| `react-konva` / `konva` | 19.3.2 / 10.14.0 | 2.64M / 3.69M | 15,512 / 2026-12-25 | MIT（LICENSE 逐字核） | 104 / 59 KB | 104 / 59 KB | **`flattr.com`、`konvajs.org`、`konvajs.github.io`、`www.quasimondo.com`** | **否决**（门禁；SVG 叠加层已够） |

### 2.9 流式与富文本

| 包 | 版本 | 周下载 | stars / pushed | 许可 | 上限 gz | 实际 gz | gate | 结论 |
|---|---|---|---|---|---|---|---|---|
| `marked` | 18.4.4 | 149.22M | 37,378 / 2026-12-25 | MIT（LICENSE 逐字核，含 CLA 段） | 21 KB | 21 KB | — | **采用**：Markdown 导出预览 |
| `react-markdown` | 10.1.0 | 63.14M | 15,959 / 2026-10-03 | MIT | 36 KB | 36 KB | — | **可选**（11 个依赖） |
| `katex` | 0.19.1 | 52.31M | 20,635 / 2026-12-24 | MIT | 75 KB | 75 KB | — | **可选插件**：公式块渲染；解析结果里真有公式才引 |
| `highlight.js`（core+单语言） | 11.13.0 | 57.25M | 25,040 / 2026-12-23 | BSD-3-Clause | 314 KB | **8.5 KB**（core + json） | — | **可选**：必须按 `lib/languages/*` 逐语言引，全量 314 KB |
| `shiki` / `react-shiki` | 4.8.2 / 0.11.3 | 47.57M / 252k | 13,992 / 2026-12-23 | MIT | **1,740 KB** / 1,791 KB | 1,714 / 1,790 KB | — | **否决**（体积：把全部语言与主题打进包） |
| `mermaid` | 13.0.0 | 31.34M | 91,633 / 2026-12-24 | MIT | 910 KB | 910 KB | — | **否决**（体积） |
| `ai` / `@ai-sdk/react` | 7.1.20 / 4.0.216 | 51.72M / 14.93M | 28,725 / 2026-12-24 | Apache-2.0（LICENSE 逐字核） | 188 / 63 KB | 105 / 26 KB | **6 个 vercel host + `json-schema.org`** | **否决**（门禁 + 场景：操作台不接 LLM） |
| `streamdown` | 2.8.4 | 12.96M | 5,828 / 2026-12-24 | Apache-2.0 | 193 KB | 192 KB | **`a.invalid`、`b.invalid`、`www.ibm.com`** | **否决**（门禁 + 体积；`rehype-raw` 也带 `www.ibm.com`） |

### 2.10 状态与数据

| 包 | 版本 | 周下载 | stars / pushed | 许可 | 上限 gz | 实际 gz | gate | 结论 |
|---|---|---|---|---|---|---|---|---|
| `zustand` | 5.1.1 | 104.16M | 59,163 / 2026-12-24 | MIT | 0.4 KB | **0.4 KB** | — | **采用**：跨面板 UI 状态（选中块、对比模式、抽屉开合） |
| `jotai` | 3.1.1 | 11.34M | 21,401 / 2026-12-24 | MIT | 3.5 KB | 3.2 KB | — | **可选**：原子化派生状态 |
| `xstate` + `@xstate/react` | 5.33.5 / 6.1.0 | 8.82M / 4.73M | 30,694 / 2026-12-24 | MIT | 15 / 5 KB | 12 / 4.6 KB | — | **可选插件**：任务生命周期状态机；服务端已有 SSE，收益有限 |
| `react-error-boundary` | 6.1.7 | 21.19M | 7,990 / 2026-12-07 | MIT | 1.0 KB | 0.6 KB | — | **采用**：渲染失败不能整页白 |
| `nuqs` | 2.10.3 | 9.18M | 10,933 / 2026-12-23 | MIT | 6.7 KB | 5.0 KB | **`nuqs.dev`** | **否决**（门禁） |
| `immer` | 11.2.26 | 102.70M | 28,995 / 2026-12-22 | MIT | 8.5 KB | 5.1 KB | **`bit.ly`** | **否决**（门禁） |

### 2.11 图标与字体

| 项 | 版本 | 周下载 | stars / pushed | 许可 | 4 个图标实际 gz | 结论 |
|---|---|---|---|---|---|---|
| `lucide-react` | 1.96.0（仓内 1.94.0） | 153.22M | 26,734 / 2026-12-24 | ISC（LICENSE 逐字核） | **2.1 KB** | **采用（已在）**：tree-shake 良好 |
| `@tabler/icons-react` | 3.62.0 | 6.26M | 23,117 / 2026-12-24 | MIT | **0.9 KB** | **可选**：图标语言不同，全量 632 KB 但按名引极小 |
| `@phosphor-icons/react` | 2.1.10 | 8.92M | 1,824 / **2026-01-06** | MIT | 3.2 KB | **否决**（活跃度：仓库近一年未推） |
| `@iconify/react` | 6.0.5 | 1.65M | 6,460 / 2026-12-24 | MIT | 6.9 KB | **否决**（离线：默认从 `api.iconify.design` 拉图标数据） |
| CJK 字体 | — | — | — | OFL-1.1（`ofl/notosanssc/OFL.txt` 逐字核，含 Reserved Font Name 'Source'） | — | **采用子集化方案**，见下 |

**CJK 字体实测（`[本机]`）**

| 方案 | 体积 | 结论 |
|---|---|---|
| 现状：系统字体栈（`index.css:102-106`，无打包） | 0 | 客户机有 Noto CJK 时好看，没有则退到系统默认 |
| `@fontsource-variable/noto-sans-sc` 全量 | 4.76 MB / 101 个 woff2 | 否决 |
| 同上，按实际用字只取需要的切片 | **1,229 KB**（956 字符命中 97 个切片中的 22 个） | 否决 |
| **NotoSansSC 可变 TTF（17.8 MB）按实际用字子集化，保留 wght 轴** | **272 KB woff2** | **采用** |
| 同上，静态 400 字重 | 143 KB woff2 | 备选（不要字重动画时） |
| Inter latin（`@fontsource-variable/inter` `latin-wght-normal`） | 47.2 KB | 可选 |
| JetBrains Mono latin（`@fontsource-variable/jetbrains-mono` `latin-wght-normal`） | 39.5 KB | 可选（`--font-mono` 已引用但未打包） |

子集化工具：`subset-font@2.10.0`（BSD-3-Clause，npm 2026-12-01）——**构建期依赖，不进 wheel、不需登记**。字集必须从源码扫（`frontend/src` 现为 845 个唯一 CJK 字符），不能手维护；漏字会退到系统字体。

---

## 三、两套推荐组合及其代价

### 组合 A「稳妥轻量」——在现有栈上加 5 个包

| 层 | 选型 | 新增 gz |
|---|---|---|
| 组件基座 | Base UI 1.10.0（已在）+ shadcn `bases/base/` 源码复制 + `class-variance-authority` 0.7.1 | 0.5 KB |
| 样式 | Tailwind 4.3.5（已在）+ oklch token（已在）+ `@container` + `:has()` | 0 |
| 动效 | `motion` 15.0.3（已在）+ `motion/react-animate-view` 3.4 KB + `@number-flow/react` 6.0 KB + `@formkit/auto-animate` 4.1 KB | 13.5 KB |
| 布局 | `react-resizable-panels` 4.28.1（已在）+ `@dnd-kit/core` 12 KB | 12 KB |
| 表格/虚拟 | `@tanstack/react-table` 9.3.7 9.3 KB + `@tanstack/react-virtual` 13 KB | 22 KB |
| 图表 | ECharts 6.1.0（已在，按名导入 185 KB gz） | 0 |
| 文档 | `pdfjs-dist` 6.5.438（已在）+ `react-zoom-pan-pinch` 15.5 KB | 15.5 KB |
| 状态 | `zustand` 5.1.1 + `react-error-boundary` 6.1.7 | 1.0 KB |
| 图标/字体 | `lucide-react`（已在）+ CJK 子集 272 KB | 272 KB |
| 富文本 | `marked` 18.4.4 | 21 KB |

**实测（真实 `vite build`，`/tmp` 拷贝）**：dist **3,180 KB raw / 988,612 B gz（0.943 MiB）**，比基线 959,152 B gz 多 29 KB；**新增 9 个包**（`@number-flow/react`、`number-flow`、`@tanstack/react-table`、`@tanstack/table-core`、`@tanstack/react-store`、`@tanstack/store`、`class-variance-authority`、`react-zoom-pan-pinch`、`zustand`）；`check-external-refs.py` **通过**；9 个包的 `license` 字段全部在 `default_licenses` 内。

**代价**：视觉上限靠 shadcn 源码 + Motion 组合，动态表现力取决于自己写的动效；没有可拖拽标签页与浮动面板；`@tanstack/react-table` v9 是破坏性 API（`useTable` + feature 组合），要读迁移指南。

### 组合 B「高动态表现」——A + 8 个重型库，全部动态 `import()`

在 A 之上加：

| 层 | 选型 | 单独 gz | 加载时机 |
|---|---|---|---|
| 工作台布局 | `dockview-react` 8.11.1 + `dockview/dist/styles/dockview.css` | 102 + 12.7 KB | 进审阅页时 |
| 图表（a11y 强） | `@tanstack/charts` 1.6.1 | 33.7 KB | 图表可见时 |
| 背景质感 | `@paper-design/shaders-react` `MeshGradient` | 8.2 KB | 落地页/空状态 |
| 时间线 | `animejs` 5.1.0 | 16 KB | 解析过程动画 |
| 物理 | `@react-spring/web` 10.1.2 | 17 KB | 数值/连续动画 |
| 拖拽 | `@dnd-kit/core` 6.3.1 | 12 KB | 交互触发 |
| 抽屉 | `vaul` 1.1.2 | 26 KB | 抽屉首次打开 |
| 流程图（**需门禁决策**） | `@xyflow/react` 13.1.0 | 85 KB | 降级链视图 |

**实测（真实 `vite build`，懒加载）**：dist **4,248 KB raw / 1,295,137 B gz（1.235 MiB）**；**入口 chunk 300 KB gz**（同步全量引入时是 501 KB gz）；**新增 28 个包**；`check-external-refs.py` **通过**（已去掉 `@xyflow/react`；带上它则因 `reactflow.dev` 失败）。同步全量引入（不懒加载）实测 1,269,683 B gz、入口 chunk 501 KB gz——**懒加载让入口只多 33 KB gz，代价是总量多 26 KB**。

**代价**：28 个新包全部要登记（清单从 45 → 73 条）；`dockview` 必须确认没装 `dockview-enterprise`；`animejs`/`@react-spring/web` 与 Motion 三套动效模型并存，团队要定「什么时候用哪套」；WebGL 着色器在无 GPU 客户机的帧率未测；`@xyflow/react` 需要一次门禁口径决策。

### 两套的共同硬约束

- 全部新包许可在 `default_licenses` 内（逐个核 `node_modules/<pkg>/package.json` 的 `license` 字段，28 个全部 OK）。
- 产物无外网引用（B 已验证；A 已验证）。
- 客户机零 Node、镜像构建期断网均不变（产物仍是静态文件）。
- **CJK 子集 272 KB 是两套都建议加的**——它比 A 的全部 JS 增量（29 KB）大一个数量级，预算讨论要把它算进去。

---

## 四、「抄谁、抄哪段」清单

全部路径已用 `raw.githubusercontent.com` 逐个 HTTP 200 核过（分支写在括号里）。

**组件与外壳**

| 抄什么 | repo（分支） | 路径 | 许可 |
|---|---|---|---|
| Base UI 版 shadcn 组件（65 个） | `shadcn-ui/ui`（main） | `apps/v4/registry/bases/base/ui/{button,tabs,dialog,tooltip,progress,select,popover,sidebar,sheet,command,empty,spinner,field,item,kbd,scroll-area,table,resizable}.tsx` | MIT |
| 9 套主题 token（`cn-*` 类） | 同上 | `apps/v4/registry/styles/style-vega.css`（1,841 行 / 79 KB / 444 个类）；另有 nova/lyra/maia/mira/luma/sera/rhea | MIT |
| Tailwind 变体与主题骨架 | 同上 | `apps/v4/app/globals.css`（14 KB）+ npm `shadcn@4.24.1/dist/tailwind.css`（16 KB） | MIT |
| 带排序/筛选的表格块 | 同上 | `apps/v4/registry/bases/base/blocks/dashboard-01/components/data-table.tsx`（953 行） | MIT |
| 流式消息滚动容器 | 同上 | `packages/react/src/message-scroller/components.tsx` | MIT |
| 表格 / 树 / 拖放区 / 状态徽章 / 加载 / 数字滚动 / 看板 | `shadcnblocks/kibo`（main） | `packages/{table,tree,dropzone,status,spinner,ticker,kanban}/index.tsx` | MIT（`license.md` 逐字核） |
| 另一套 Base UI 表格 | `keenthemes/reui`（main） | `registry/bases/base/ui/table.tsx` | MIT（`LICENSE.md` 逐字核） |
| Ark UI 版组件（对照用） | `chakra-ui/park-ui`（main） | `components/react/src/components/ui/*.tsx` | MIT |
| 行内分段条（每页一行） | `tremorlabs/tremor`（main） | `src/components/BarList/BarList.tsx` | Apache-2.0 |

**动效（全部只依赖 `react` + `motion/react` + `cn`，可直接搬）**

| 抄什么 | repo（分支） | 路径 | 行数 |
|---|---|---|---|
| 数字滚动 | `magicuidesign/magicui`（main） | `apps/www/registry/magicui/number-ticker.tsx` | 84 |
| 流光文字 | 同上 | `apps/www/registry/magicui/animated-shiny-text.tsx` | 43 |
| 描边流光 | 同上 | `apps/www/registry/magicui/shine-border.tsx` / `border-beam.tsx` | 63 / 107 |
| 环形进度 | 同上 | `apps/www/registry/magicui/animated-circular-progress-bar.tsx` | 114 |
| 列表逐项进场 | 同上 | `apps/www/registry/magicui/animated-list.tsx` | 86 |
| 边缘渐隐 | 同上 | `apps/www/registry/magicui/progressive-blur.tsx` | 118 |
| 跨元素连线（引擎降级流） | 同上 | `apps/www/registry/magicui/animated-beam.tsx` | 232 |
| 水波 / 文件树 / 模糊淡入 / 滚动进度 | 同上 | `apps/www/registry/magicui/{ripple,file-tree,blur-fade,scroll-progress}.tsx` | 61 / 531 / 104 / 35 |
| 弹簧数字 / 文字微光 / 面板切换 / 聚光 / 视口触发 / 数字滑块 / 批量进场 / 辉光 | `ibelick/motion-primitives`（main） | `components/core/{animated-number,text-shimmer,transition-panel,spotlight,in-view,sliding-number,animated-group,glow-effect}.tsx` | 35 / 57 / 48 / 85 / 58 / 122 / 143 / 151 |
| AnimatePresence 退出时序 | `motiondivision/motion`（main） | `packages/framer-motion/src/components/AnimatePresence/PresenceChild.tsx` | — |
| AnimateView（React 19 ViewTransition 桥） | 同上 | `packages/framer-motion/src/components/AnimateView/index.tsx` | — |

Magic UI 与 motion-primitives 的 LICENSE 均为 MIT（逐字核 `magicuidesign/magicui/LICENSE.md`、`ibelick/motion-primitives/LICENCE.md`），**与 React Bits / Animate UI / Canvas UI 的 Commons Clause 不是一回事**——这两家可以抄。

**文档渲染与标注**

| 抄什么 | repo（分支） | 路径 | 许可 |
|---|---|---|---|
| 文本层 / 注释层 CSS | `mozilla/pdf.js`（master） | `web/text_layer_builder.css`、`web/annotation_layer_builder.css` | Apache-2.0（需带 NOTICE） |
| bbox 叠加双描边 + `non-scaling-stroke` | `docling-project/docling-ts`（main） | `docling-components/src/img/{ImgTrace,ImgPage}.ts` | MIT |
| 坐标换算收敛函数 | 同上 | `docling-components/src/item/index.ts` | MIT |
| 动态加载 web components、blob URL 回收、timings 徽章 | `docling-project/docling-serve`（main） | `ui/src/components/{DocumentView,ResultView}.tsx` | MIT |
| 高亮坐标与页面尺寸解耦 | `infiniflow/ragflow`（main） | `web/src/utils/document-util.ts` | Apache-2.0 |

**布局与图表**

| 抄什么 | repo（分支） | 路径 | 许可 |
|---|---|---|---|
| 分组面板与分隔条（v4 命名） | `bvaughn/react-resizable-panels`（main） | `lib/flex/components/{Group,Separator}.tsx` | MIT |
| 标签页拖拽 / 网格布局 | `dockview/dockview`（master） | `packages/dockview-core/src/{dockview/dockviewComponent,gridview/gridview}.ts` | MIT（**别碰 `packages/dockview-enterprise/`**） |
| 图表定义与 tooltip 组合 | `TanStack/charts`（main） | `packages/charts-core/src/bar.ts`、`packages/react-charts/src/{RendererChart,tooltip}.tsx` | MIT |

**CLI 注意**：走 copy-paste 流程时**只用 `shadcn` CLI**（4.24.1，32 个依赖，**无遥测依赖**，仓库 `packages/shadcn/` 内无 telemetry/posthog/analytics 文件）。`boardui`（`posthog-node` + `@posthog/mcp`）、`aceternity-ui` 与 `magicui-cli`（均含 `posthog-node`）**都带遥测依赖，别在客户环境或 CI 里跑**。

---

## 五、迁移风险清单

| # | 风险 | 事实 | 对策 |
|---|---|---|---|
| R1 | **sourcemap 一开就破体积门禁** | 基线开 sourcemap 是 12,096 KB，CI 门禁 `du -sk < 10240`（`ci.yml:47-50`） | `vite.config.ts:28` 的 `sourcemap: false` 必须保持；`collect-runtime-licenses.py` 在临时目录构建，不入库 |
| R2 | **许可登记三处必须同步，否则 CI 红** | `tests/test_ui_licenses.py:40-51` 断言白名单 `npm:` 集合与 `runtime-licenses.json` **完全相等**；`:93-107` 禁止「登记了但产物里没有」的死依赖 | 每加一个包走 4 步：① `package.json` 声明 + `npm install --package-lock-only`；② `collect-runtime-licenses.py --write`；③ `config/license-whitelist.json` 加 `npm:` 条目（**含全部传递依赖**）+ `cp` 到 `src/pumice/data/`（`test_delivery_deps.py:143-161` 逐字节比对）；④ 人工同步 `src/pumice/ui/vendor/LICENSES.md` 计数（**无测试断言**）。A 加 9 条、B 加 28 条 |
| R3 | **`@tanstack/react-virtual` 是当前死依赖** | 在 `package.json` 里，源码零 import，不在 `runtime-licenses.json` 也不在白名单 | 真用上再登记；不引就别登记（登记了会被 `test_no_dead_runtime_dependencies` 判死依赖） |
| R4 | **`motion` 包本身不进产物** | 仓内 import `motion/react`，实测 Vite 产物里是 `framer-motion`/`motion-dom`/`motion-utils`（`runtime-licenses.json` 无 `motion`，与测试注释一致）。但 esbuild 的 metafile 会把 `node_modules/motion/dist/es/react.mjs`（846 B 的再导出壳）算作输入 | 登记口径以 `collect-runtime-licenses.py` 的真实 sourcemap 为准，不要按 esbuild metafile 推断 |
| R5 | **shadcn `chart.tsx` 绑死 recharts** | `apps/v4/public/r/styles/new-york/chart.json` 与 `bases/base/ui/_registry.ts` 都声明 `recharts`（2.15.4 / 3.8.0） | 抄 shadcn 组件时**逐个看 `dependencies` 字段**；`chart.tsx` 不要抄（继续用 ECharts 或 `@tanstack/charts`） |
| R6 | **shadcn base 变体依赖 `cn` 包** | `bases/base/ui/button.tsx` 首行 `import { cn } from "cn"` | 要么把 `cn` 换成本仓 `lib/utils.ts` 的 `clsx + tailwind-merge`，要么装 `cn@0.5.2`（10.8 KB gz，比现组合还大，不建议） |
| R7 | **shadcn 主题 CSS 是 79 KB/套** | `style-vega.css` 1,841 行、444 个 `cn-*` 类，全量进产物会显著抬 CSS 体积 | 只挑实际用到的 `cn-*` 类重写成自己的 token，或整套引但用 Tailwind 的 `@source` 限定扫描范围 |
| R8 | **dockview 有专有包** | `packages/dockview-enterprise/LICENCE.md` 是商业许可（Licensor: Dockview Ltd） | 依赖写 `dockview-react`，`npm ls dockview-enterprise` 必须在 CI 里断言为空 |
| R9 | **`@xyflow/react` 的门禁决策** | 产物含 `https://reactflow.dev?utm_source=attribution`；`proOptions.hideAttribution` 能不渲染 `<a>`，但字符串仍在 | 要么不用，要么显式把 `reactflow.dev` 加进 `ALLOWED_HOSTS` 并在 ADR 里记「这是署名文本常量、且运行时 `hideAttribution` 打开」 |
| R10 | **View Transitions 在 Firefox 128–143 无效** | MDN BCD：firefox 144；react-dom 无 `typeof` 守卫、靠 `try/catch` 兜底（已核源码，未实跑） | 核心信息不依赖动画；`<ViewTransition>` 只做增强；`prefers-reduced-motion` 全链路降级（仓内已有） |
| R11 | **Safari 15.0–15.3 无 oklch** | BCD：oklch safari 15.4；产物已由 Lightning CSS 降级为「hex 回退 + `lab()`」（`lab()` safari 15） | 不要手写 `@supports` 回退；改 token 时确认产物里 hex 回退仍在 |
| R12 | **深链下 pdf.js 资源基址解析错误** | `DocumentViewport.tsx:140` 用 `new URL("./vendor/pdfjs/", location.href)`；`/ui/jobs/abc` → `/ui/jobs/vendor/pdfjs/`（404）。路由是单段 `/jobs/:jobId`（`App.tsx:33`） | 重写时改成绝对路径 `/ui/vendor/pdfjs/`（与 `vite.config.ts` 的 `base: "/ui/"` 同口径） |
| R13 | **ADR-014 描述的 `components/ui/tabs.tsx` 不存在** | ADR-014:96-97 声称该文件用 Base UI Tabs；实测 `frontend/src/components/ui/` 目录不存在 | 重写时同步订正 ADR-014，或补上该目录 |
| R14 | **CJK 字体子集会随文案漂移** | 子集按 `frontend/src` 扫出的 845 字生成；新增文案里的生僻字会退到系统字体 | 把「扫字集 + 子集化」做成构建步骤（`subset-font`，构建期依赖不进 wheel）；CI 断言产物里没有未覆盖字符 |
| R15 | **零 Node 与离线不变** | 产物仍是静态文件，随 wheel 分发（`pyproject.toml` 的 `package-data` 已含 `dist/assets/*` 与 `vendor/pdfjs/*/*`） | 新增的 wasm/字体资源若走 `dist/assets`，要同步扩 `package-data` glob |
| R16 | **体积预算没有真门禁** | CI 只查 raw `< 10 MB`；ADR-014 正文无 gzip 预算条款（`grep 预算` 零命中），「gzip 1 MB」只存在于 CI 注释 | 建议把 gzip 预算写成门禁并选一个数：A 实测 0.943 MiB、B 实测 1.235 MiB（含 272 KB CJK 子集后分别约 1.21 / 1.50 MiB） |

---

## 六、存疑与未查到

- **Origin UI / Aceternity / ReUI 官网**：GitHub 上找不到官方仓库（`originui` 只搜到 Vue/Svelte 移植版；`aceternity-ui` 无仓库）。它们的组件只能从官网复制，**官网条款未核**。`aceternity-ui` npm 包（0.2.2，2024-07-22）依赖 `posthog-node`。
- **BoardUI**：仓库 `BoardUI/boardui` 1,714★ / MIT / 2026-09-01 创建，但 npm `boardui@0.5.13` 的 `repository` 指向 `mertcanesmergul/boardui`（**404**），且依赖 `posthog-node` + `@posthog/mcp`。**仓库与包对不上，未采用**。
- **2026 年新出的组件库未深入评估**：`kuratlielia/uiarc`（1,648★ / MIT / 2026-09-24）、`deeplethe/solid-glass`（1,556★ / MIT / npm 周下载 94）、`@web-canvas-ui/react` 2.1.0（MIT / 周下载 355 / 仓库 5★ / 2026-11-19 创建）、`oil-oil/oil-ui`（4,847★ / MIT，但是 agent skill 不是组件库）。都太新，**不作为默认栈候选**。
- **`shadcn-ui/lint`**（3,883★ / MIT / 2026-11-02）：面向 agent 的 Tailwind 设计系统 linter，可能对「设计规则 enforceable」有用，**本轮未评估**。
- **`@tanstack/charts` 未实跑**：只在类型层确认 `ariaLabel` 必填与 `onFocusChange` 存在，SVG 动画与 tooltip 组合未在浏览器验证。
- **`@paper-design/shaders-react` 在无 GPU 客户机的帧率未测**。
- **React 19.3 `<ViewTransition>` 在 Firefox 128–143 的兜底未在浏览器实跑**（只读了 react-dom 源码的 `try/catch`）。
- **`@tanstack/react-table` v9 的 `useTable` + feature 组合 API 只在导出层确认**（`useTable`、`tableFeatures`、`createColumnHelper` 存在，`useReactTable` 不存在），未读迁移文档、未写示例。
- **体积口径差异**：单包数字是 esbuild 单入口（`gzip -9`），两套组合数字是真实 Vite 8/rolldown 构建；esbuild 数字与 Vite 数字不可直接相加。
- **周下载口径**：scoped 包的周下载可能含 CI/镜像拉取；`@shadcn/react` 的 815 万与 `@shadcn/registry` 的 1,196 万明显是 CLI 穿透，不作热度证据。
- **Safari 15.0–15.3 的实际渲染未测**（只确认产物里有 hex 回退 + `lab()`）。
- **`dockview-react` 的 CSS 只核了外链**（仅 `github.com` 文本常量），未核它对 `:focus-visible`/键盘导航的实现质量。
