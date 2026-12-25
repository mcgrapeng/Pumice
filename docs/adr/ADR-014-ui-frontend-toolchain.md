# ADR-014: 解析可视化界面的前端工具链

- 状态：已采纳（2026-12-25 按重写后的实现修订选型表与组件层约定）
- 日期：2026-12-21
- 决策者：架构组
- 关联：UG-17.3（本次偏离其原决定）、ADR-004（Python + FastAPI）、ADR-008（离线分发）、ADR-009（许可准入）

## 背景

UG-17.3 当初决定「零构建：单页 HTML + 内联 CSS/JS，pdf.js 从 `vendor/` 本地加载」，
理由是：私有化环境没有外网，也不该为了看个界面引入 Node 工具链。

那条决定在「能跑起来」这一层是对的，但在「客户验收与演示」这一层不够：

- 单文件原生 HTML 的结构总览是表格 + 徽章，解析质量一眼看不全；
- 没有动效体系，「解析过程可见」只能靠文字状态；
- bbox 叠加是静态 SVG rect，选中后没有共享元素过渡；
- 主题跟随系统，客户内网受控桌面不可控。

同时客户环境是**纯离线**的：交付镜像是 `docker build --network=none` 消费的
本地产物（ADR-008 细则 2），`Dockerfile` 里只有 `pip install --no-index`。

约束：

- ADR-008：镜像可离线分发，构建期不联网；客户机不能装 Node。
- ADR-009：默认栈只进白名单许可组件，SBOM 门禁拦未登记组件。
- ADR-003：输出 schema 已冻结，可视化不得回头改契约。
- 客户是私有化部署，界面要在客户内网长期可用，不能依赖 CDN。

## 备选方案

### 方案 A：维持零构建（手写单文件 HTML）

- 优点：零工具链、零供应链、产物最小。
- 缺点：视觉与动效上限低。要做共享元素高亮、跨面板联动、流线动效、
  图表，全部要手写 DOM 与 CSS 状态机；代码量会迅速膨胀且难维护。
- 代价：视觉验收靠不上，UG-17.3 的「客户界面要实时看到解析过程」打折扣。

### 方案 B：轻量 vendor（Preact + htm，零构建）

- 优点：无 Node 也能拿到组件化与状态管理；产物小（Preact+htm ≈ 6.2 KB gzip）。
- 缺点：生态窄。shadcn/ui、Motion、Magic UI、Animata 这些全都用不上，
  视觉上限仍要靠手写；React 生态里成熟的图表与动画方案拿不到。

### 方案 C：React 19 + Vite 8 + Tailwind 4，构建产物进 wheel

- 优点：视觉上限最高。上游 `docling-serve` 已实证这条路可行——
  React 19.3 + Vite 8.3 + Tailwind 4.3 + shadcn/ui，构建产物作为
  `package-data` 打进 wheel，PyPI 上的 wheel 实测 344 KB。
- 缺点：仓库多一个 `frontend/` 目录；CI 多一步 Node 构建；npm 供应链面变大。

### 方案 D：Web Components / 自研设计系统

- 优点：可与任意框架共存，天然本地化。
- 缺点：Shadow DOM 的样式边界让主题化只能靠 CSS 变量 + `::part()`，
  样板多；组件库要么自己写，要么引 Web Awesome 全量（dist JS 1.98 MB / 743 文件）。

## 决策

**选方案 C：React 19.3 + Vite 8.4 + Tailwind CSS 4.3 + shadcn/ui + Motion 15，
构建产物进 wheel。**

关键约束是**交付形态不变**：

| | 原方案 | 新方案 |
|---|---|---|
| 客户机器装 Node | 不需要 | **不需要** |
| 客户机器能联网 | 不能 | **不能** |
| 交付物 | 静态 HTML | 静态 HTML + assets 目录 |
| 镜像构建期联网 | 断网（`--network=none`） | **仍断网** |
| Node 出现在哪 | 无 | 只在**开发机与 CI 编译阶段** |

编译完的产物是纯静态文件，与现在手写的 `index.html` 性质完全相同。
构建产物**入库**（`src/pumice/ui/dist/`），镜像构建时只 `COPY`，不编译——
所以 ADR-008 的两段式构建（联网机备产物、断网机消费产物）不变。

### 具体选型

| 层 | 选型 | 许可 | 理由 |
|---|---|---|---|
| 框架 | React 19.3.1 | MIT | 生态最全 |
| 构建 | Vite 8.4.5 | MIT | engines 要求 Node ^20.19.0 或 >=22.12.0 |
| 样式 | Tailwind CSS 4.3.5 | MIT | 预编译产物，不引入浏览器运行时 |
| 无头组件 | Base UI 1.10.0 | MIT | Dialog 等无障碍行为；外观全由本仓 token 决定 |
| 工作台面板 | dockview-react 8.11.1 | MIT | 可拖拽 / 可停靠 / 布局持久化。**避开 `dockview-enterprise`**（商业许可） |
| 共享状态 | zustand 5.1.1 | MIT | 三栏共享选中态；选择器只重渲染读变化的那一栏 |
| 动效 | Motion 15.0.3 | MIT | spring / layout / AnimatePresence；根部 `<MotionConfig reducedMotion="user">` |
| 时间线编排 | animejs 5.1.0 | MIT | `createTimeline` + `stagger` 做块批次进场 |
| 虚拟化 | @tanstack/react-virtual 3.15.4 | MIT | 原文页与块列表；2000 页文档不挂 2000 个 canvas |
| 数字滚动 | @number-flow/react 0.6.2 | MIT | 默认尊重动效偏好、页面不可见时暂停 |
| PDF | pdf.js 6.5.438 | Apache-2.0 | 与既有 vendor 同版本 |
| 数据层 | TanStack Query 5.108.9 | MIT | 缓存与失效策略 |

**已移除**（2026-12-25 重写时）：`ECharts`（色带替代折线图，产物 gzip −166 KB）、
`react-resizable-panels`（dockview 覆盖其能力）。

### 组件层约定：无头库 + 本仓 token

**本仓没有 `components/ui/` 目录，也没有 shadcn 的源码复制式封装。**
（ADR 初稿声称 `components/ui/tabs.tsx` 用 Base UI Tabs——该文件在 git 历史里
从未存在，见 `0c0e962`；本节按实现改写。）

实际分工：

- **行为**用成熟的无头库：Base UI 的 `Dialog`（焦点陷阱、Esc、`aria-modal`、
  打开锁滚动、关闭还焦点——手写容易漏，漏了键盘用户就出不来）。
- **外观**全部由本仓 token 决定：`frontend/src/styles/tokens.css` 是唯一色源，
  两套表面（`data-surface="pipeline"` / `"trace"`）共用一份色板、只换密度变量。
- `frontend/components.json` 保留（shadcn CLI 的项目配置），但本仓不抄它的组件。

这样「无头库 + 本仓样式」的分工与 shadcn 官方一致：行为用成熟的无头组件
保证无障碍正确，外观完全由自己掌控，可私有化改主题。

**动效三级降级**（`frontend/src/motion.tsx` + `styles/base.css`）：
`full` / `lite` / `static`，三个来源取或——`prefers-reduced-motion` ∨ 界面内
开关 ∨ 运行时 rAF 探针（P95 > 33 ms 判低性能）。客户内网是受控桌面，系统偏好
本身是随机值，所以界面内开关是必需品。分级只关**成本**（backdrop-filter、
逐页 filter、骨架动画），不关**信息**（颜色、透明度、状态形状三级一致）。

**明确排除**：Aceternity（非开源，付费档）、GSAP（非 OSI 自定义许可）、
React Bits / Animate UI / Canvas UI（MIT + Commons Clause，限制转售）。

**许可纪律**：只进 MIT / Apache-2.0 / BSD / ISC / 0BSD。明确排除
GSAP（自定义免费许可，非 OSI）、React Bits / Animate UI / Canvas UI
（MIT + Commons Clause，限制转售）、Aceternity（非开源，付费档）。
运行时依赖登记在 `config/license-whitelist.json`（`npm:` 前缀），
构建期依赖不进 wheel、不需登记。

**依赖必须声明且与 lockfile 一致**：源码 import 的每个包都要在
`package.json` 里声明，`package-lock.json` 由 `npm install --package-lock-only`
生成——手拼 node_modules 会让 lockfile 与 package.json 漂移，
`npm ci` 直接失败，CI 就跑不起来。

### 保留回退路径

`src/pumice/ui/index.html`（手写单文件）与 `src/pumice/ui/vendor/`（pdf.js）
**保留**。构建产物缺失时后端自动退回旧界面——保证「没编译也能看」。
两条路径的静态资源都挂上（`/ui/assets` 与 `/ui/vendor`）。

代价是 wheel 里 pdf.js 有两份（dist 里的 1.27 MB + vendor 里的 1.37 MB，
gzip 后约 495 KB 冗余）。这是为「任何环境都能打开界面」付的保险费，
接受。

### 界面形态的纪律

沿用 UG-17 的用词纪律：**只显示结构健康度（proxy），不显示解析准确率**。
TEDS 之类的指标需要人工标注的 gold，线上拿不到——报出来就是骗客户。
四档等级给客户，原始分数只进日志与指标。

## 后果

**正面**

- 视觉与动效上限打开：渐变流线、辉光光点、共享元素高亮、质量光谱、
  跨面板联动都是现成范式，不用手写 DOM 状态机。
- 客户体验可控：主题可显式切换（内网系统主题不可控），API Key 有设置入口。
- 交付形态不变：客户机零 Node、离线可用，镜像构建仍断网。

**负面**

- 仓库多一套技术栈。团队要装 Node、懂前端构建；CI 多一步。
- npm 供应链面变大。缓解：锁版本 + lockfile 入库 + SBOM 白名单登记 +
  `LICENSES.md` 随包；构建产物入库后不依赖构建时的 registry。
- CI 加了前端构建门禁（产物入库校验、无外网引用扫描、体积门禁）。

**风险与对策**

| 风险 | 对策 |
|---|---|
| 客户内网浏览器老 | View Transitions 与 scroll-driven animations 只做渐进增强；核心信息不依赖动画；`prefers-reduced-motion` 全链路降级 |
| 产物里混入外网引用 | CI 门禁扫 `dist/`，测试也扫（`test_build_assets_have_no_external_references`） |
| 字体体积 | 系统字体栈，不打包 CJK 字体；图标用 lucide SVG |
| `.mjs` MIME | 确认 Starlette 返回 `text/javascript`（实测通过） |

## 被否决的替代

- **方案 A/B**：视觉上限不足，与「客户可见的解析可视化」这个目标冲突。
- **Web Awesome / Shoelace**：dist JS 1.98 MB / 743 文件；Shoelace 已 sunset。
- **EmbedPDF**：解包约 37 MB，且阅读顺序层仍要自写插件。
- **@docling/docling-components**：MIT 且是 Lit 3 单文件（87 KB），适合作为
  「Docling 视图」第二视图；但它强绑 DoclingDocument JSON、要求内嵌页图、
  版本仍是 0.0.x，不适合替换现有 pdf.js 层。

## 与既有 ADR 的关系

- **偏离 UG-17.3 的「不引入 Node 工具链」**，理由如上（Node 不进客户环境）。
  UG-17.3 的其余决定（pdf.js 本地 vendored、bbox 叠加口径、只显示结构健康度）
  全部保留。
- 不影响 ADR-003（输出 schema 未动）、ADR-004（服务端仍是 Python + FastAPI）、
  ADR-008（离线构建两段式不变）、ADR-009（许可准入照旧，只是多了一批前端组件）。
