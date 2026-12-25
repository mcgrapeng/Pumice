# 22 · 渲染态视觉门禁与 2026 新库复审（2026-12-25）

用途：本会话专攻视觉与前端库动态。回答四件事：① dev 环境为什么「打开页面什么都看不到」——根因与已修方案；② 渲染态（真实浏览器）下 Pumice 的对比度实测，以及 `DESIGN.md` 的主张是否成立；③ 字号 token 漂移的量化；④ 2026-06 之后新建的前端库逐个核验（npm 包名 / 许可 / 门禁口径下的外链 / 体积 / 是不是组件库），以及两个能把设计规则变成 CI 门禁的工具能不能进本仓。

**取证边界（2026-12-25 当日）**

- `[已核验·npm]`：`registry.npmjs.org/<pkg>` 取 version / license / dist.tarball / time.modified / dependencies / peerDependencies / exports / bin / engines；`api.npmjs.org/downloads/point/last-week` 取周下载；解包 tarball 逐文件扫 `https?://host`。
- `[已核验·GitHub]`：`gh api repos/*`（stars / created_at / pushed_at / license.spdx_id / archived）、`gh api .../contents/<path>` 读 README 与源码原文、`gh api .../git/trees/HEAD?recursive=1` 列全仓文件。
- `[已核验·本机]`：Chromium 里对 4 个页面 × 2 主题做渲染态对比度实测（canvas `getImageData` 解析 `getComputedStyle` 给出的 `oklch()`/`oklab()` 真实色，不是 token 推算）；`vite build` 到 `/tmp`（不动 `src/pumice/ui/dist`）；`tsc -b tsconfig.node.json`；`curl` 打通 dev 代理的每条路径。
- `[文档声称]`：上游 README 写了但未实跑。`[厂商自测]` 不作客观结论用。`[仓内]` 本仓源码。
- **未实跑**：renderlint 与 `@shadcn/lint` 都只读了源码与 README，没有在浏览器里跑过。

---

## 一、结论摘要

| # | 结论 | 分档 |
|---|---|---|
| 1 | **dev 环境三处断链，已修并逐条实测**：`vite.config.ts` 的 `server.proxy` 指向 `127.0.0.1:8000`（本机是 chroma，全 404），Pumice 后端在 **8001**；**没有 `/ui/api` 代理**，该前缀被 SPA 回退当成页面返回 `index.html`；dev 下 HTML 由 Vite 给，浏览器永远碰不到后端签发会话 cookie 的 `GET /ui/`，所以 `/ui/api/*` 一律 401。三条都在 `frontend/vite.config.ts` 里补齐（未改 `src/`） | 已核验·本机 |
| 2 | **渲染态失败 27 条**（文本 6 / 图标 5 / 点按 16；首轮只报了 1 处，见 §3.6 的口径更正）。文本侧最重的三处：暗色 kbd 压 `accent-wash` **4.00**、任务台 `opacity-80` 整段压暗后 **3.62**、设置页 `opacity-60` 禁用态 **2.43**。根因是 `DESIGN.md` 的矩阵只算「文字压四个中性背景」——漏了 `surface-hover` / `accent-wash` 作背景，也**没算 opacity**。**P0–P6 全部已修**（`2e1082d` + `a3855e6` + `52bb759`），文本失败 132 实例 → **0**。**本行的「27 条」是首轮计数**：精确重测为 **31 条**（文本 7 / 图标 5 / 点按 19），复测又新扫出 P5（3 条）与 P6（1 条）——**逐条改法与执行进度见 `docs/plans/contrast-remediation-2026-12-25.md`，本文只留首轮取证** | 已核验·本机 |
| 3 | `DESIGN.md` 的「浅色 40 组、暗色 40 组全部通过」**成立**：按 4 背景 × 10 前景复算，唯一 < 4.5 的是 `--color-line-control` 的 4 组（3.05–3.61），而它按 `DESIGN.md` 自己的三档划分是控件边框、阈值 3.0 → 过。对端新增的 `--color-line-control` 我复算最坏 3.05（浅）/ 3.05（暗），**刚好卡线** | 已核验 |
| 4 | **审阅页没有主题与动效开关**：`ReviewPage.tsx` 里 `ThemePicker` / `MotionPicker` / `useTheme` / `useMotionTier` 命中 **0**；两个开关只在 `AppShell.tsx`。审阅页是操作员停留最久的页面，切不了主题也降不了动效 | 已核验（仓内） |
| 5 | **字号 token 漂移已量化**：`tokens.css` 定义 6 档（10.5 / 11.5 / 13 / 14 / 16 / 22），源码里用 token 类的只有 **40 处**（`text-meta` 38 + `text-lead` 1 + `text-figure` 1），用任意值 `text-[Npx]` 的有 **110 处**——其中 **36 处有对应 token**（可直接替换）、**74 处无 token**（12.5px ×28 是最大档，跨 11 个文件） | 已核验（仓内） |
| 6 | **两个工具能把设计规则变成门禁，但都要先补前置**：`@yitec/renderlint`（806★ / MIT / 69 条规则 / 浏览器渲染态）适配本仓的 `<Routes>` JSX 路由与 `vite build && renderlint dist`，但 **硬依赖 `playwright`**；`@shadcn/lint`（3,885★ / MIT）的 `no-arbitrary-values` 正好命中上面 110 处、`no-raw-colors` 本仓已 0 命中，但**本仓没有任何 eslint**。本仓前端 CI 现在只有 5 道门禁（`tsc -b`、`vite build`、外链、许可登记、`du -sk < 10240`） | 已核验 |
| 7 | **2026-06 后新建的库里，真正能进默认栈的候选是 0 个**：核了 14 个仓库，5 个根本不是组件库（agent skill / 素材库 / 索引仓）、4 个未在 npm 发布、3 个被体积或门禁否决、2 个与现有 Base UI 重叠。唯一值得记住的是 `morphicons`（MIT / 零依赖 / 42 KB gz / 门禁后缀无外链） | 已核验 |
| 8 | **门禁口径差异会误判**：`check-external-refs.py` 只扫 `.js/.mjs/.css/.html`。`@shadcn/lint` 的 `twitter.com` 在 `.json`/`.svg` 里（门禁不扫 → 无影响），`ascii.rest` 的 7 处在 `dist/ascii.js` 的注释里（**门禁会扫 → 但注释经 minify 会被剥掉，得看构建产物而不是 npm tarball**） | 已核验 |

---

## 二、dev 环境断链：根因与已修方案

### 2.1 三处断链（已核验）

| # | 事实 | 后果 |
|---|---|---|
| 1 | `frontend/vite.config.ts` 的 `server.proxy` 写死 `http://127.0.0.1:8000`；本机 8000 是 chroma（`/ui/`、`/v1/jobs` 全 404），`python -m pumice.service` 实际听 **8001** | 代理过去全是 404 |
| 2 | `server.proxy` 只有 `/v1` 与 `/ui/vendor`，**没有 `/ui/api`**。Vite 的代理中间件排在 `htmlFallbackMiddleware` 之前（`node.js:26927` vs `:26946`），但没注册就是没注册 | dev 下 `/ui/api/jobs` 返回 `200 text/html`（`index.html`），前端 `res.json()` 拿到 HTML |
| 3 | 会话 cookie 由后端 `GET /ui/`（及 SPA 回退）签发（`app.py:_attach_ui_session`，HttpOnly + `Path=/`）。dev 下 `/ui/*` 的 HTML 由 Vite 自己给，浏览器碰不到那个签发点 | 没有 cookie → `/ui/api/*` 一律 401 `ui_session_required` |

另有第四处只在非安全方法上出现：服务端 `_check_origin`（`ui_api.py:124`）比 `Origin` 与 `base_url`。dev 下页面在 5173、后端在 8001，浏览器原样带的 `Origin` 会被判跨源。**实测直连 8001 带 `Origin: http://127.0.0.1:5180` → 403 `cross_origin_denied`**。`changeOrigin` 只改 `Host`，不改 `Origin`。

### 2.2 修法（只改 `frontend/vite.config.ts`，未碰 `src/`）

| 改动 | 内容 |
|---|---|
| `API_TARGET = "http://127.0.0.1:8001"` | 三条代理统一指向真实后端 |
| `proxy["/ui/api"]` | 新增一条，否则该前缀被 SPA 回退吃掉 |
| `uiApiProxy.configure` 里 `proxy.on("proxyReq")` | 把 `Origin` 改写成后端自己的源（等同真实同源部署） |
| `uiDevSession()` 插件（`configureServer`） | HTML 导航请求缺 `pumice_ui` cookie 时，服务端向 `${API_TARGET}/ui/` 代取一次 `Set-Cookie` 转发给浏览器；`AbortSignal.timeout(2000)` 上限，后端卡住不拖死 dev server |

**为什么在 Vite 侧代取**：cookie 是 HttpOnly，页面里的 JS 读不到也没法自己去要；dev server 与后端同机，代取不引入新的信任假设。插件只挂在 `configureServer`，**不进构建产物**。

### 2.3 逐条实测结果

| 检查 | 结果 |
|---|---|
| `tsc -b tsconfig.node.json --force` | exit 0 |
| 无 cookie `GET /ui/files`（`Accept: text/html`） | `200` + `Set-Cookie: pumice_ui=…` ×1 |
| 带 cookie `GET /ui/api/jobs` | `200 application/json` |
| 无 cookie `GET /ui/api/jobs` | `401 application/json` `ui_session_required`（不是 HTML） |
| `POST /ui/api/jobs/batch-delete`，`Origin: http://127.0.0.1:5180` / `http://localhost:5180` | 都 `200`（对照：直连 8001 同 Origin → 403） |
| `GET /ui/api/jobs/{id}/events`（SSE） | `200` `text/event-stream` + `Transfer-Encoding: chunked` + `x-accel-buffering: no`，首帧立刻到，无缓冲 |
| `POST /ui/api/jobs/batch`（multipart） | `200`；探针建的 1 个任务已 `DELETE` 清掉，`/ui/api/stats` 回到 `total: 4` |
| `GET /v1/ready` | `200`（该端点免鉴权） |
| `GET /ui/vendor/pdfjs/cmaps/78-EUC-H.bcmap` | `200 text/plain` |
| `vite build --outDir /tmp/pumice-build-check` | exit 0；产物 3,104 KB（门禁 < 10,240）；`check-external-refs.py` 通过；产物里无 `pumice-dev-ui-session`；`src/pumice/ui/dist` 未被碰 |
| 页面正常路径耗时 | 0.004 s |

### 2.4 附带发现：`5173` 被别的项目占着

`127.0.0.1:5173` 上跑的是 `/Users/zhangpeng/workspace/zhiman/RAGCaliper/frontend` 的 vite（pid 29629，`--strictPort`）。Pumice 的 dev server 用 `--strictPort` 起不来——本次验证跑在 **5180**。

---

## 三、渲染态对比度实测

### 3.1 方法（口径要写清，否则数字不可比）

`getComputedStyle` 给的是 `oklch()` / `oklab()` 串，不是 `rgb()`——直接拿正则解析会漏掉全部现代色。做法：1×1 canvas，`fillStyle = <串>` 后 `getImageData` 读回真实 sRGB 字节；前景带 alpha 时按有效背景合成；有效背景沿祖先链找第一个 alpha > 0.95 的 `background-color`，找不到退到 `body`。

三个必须排除/分类的口径：

- **pdf.js 文本层**（审阅页 467 个 span）的 `color` 是 `transparent`——字形画在 canvas 上，DOM 色值无意义。**排除**，不报。
- **边框分两类**：控件边框（`INPUT`/`BUTTON`/`SELECT`/`TEXTAREA`/`A`、`role=checkbox|switch|button`）需 ≥ 3:1；分隔线按 `DESIGN.md` 自己的三档划分是「纯装饰，WCAG 1.4.11 不要求」，单列不判违规。
- **主题切换用界面自己的开关点**（`observe()` 找 `主题：…` 按钮），不用脚本写 `data-theme`——`theme.tsx` 会覆盖。审阅页没有开关（见 §3.4），所以那一页只能外部改属性，主题标签如实记为 `NO_TOGGLE`。

第二轮补测（§3.5）加了三个维度，第一轮都没有：

- **祖先链 `opacity`**：沿祖先链把 `opacity` 连乘，作用到前景上（`opacity` 会把整棵子树一起压向背景）。第一轮漏了它，所以 `TasksPage` 的 `opacity-80` 与 `EnginePicker` 的 `opacity-60` 没被抓到。
- **纯图标按钮**：`aria-hidden` 的 SVG 若在 `button`/`a` 内且宿主没有文本，图标就是唯一可视内容 → 按 WCAG 1.4.11 需 ≥ 3:1。
- **点按目标**：WCAG 2.5.8 最小 24×24 CSS px。

**静态扫描的局限**（§3.6）：`bg-[var(--color-x)]/15` 的 `/N` 与 `hover:` 前缀必须解析，且背景要取**实测值**而不是「五个中性背景取最坏」——否则会误判严重程度。

### 3.2 结果（4 页 × 2 主题，第一轮口径）

下表是**第一轮**脚本的覆盖面：只比静态态的文本色与背景色，不含 opacity、图标、点按目标（那三项见 §3.5）。

| 页面 | 元素 | 文本 < 4.5 | 控件边框 < 3:1 | 装饰边框 < 3:1 |
|---|---|---|---|---|
| 文件库 | 242 | 暗 1 / 浅 0 | 0 | 5 |
| 任务台 | 117 | 暗 1 / 浅 0 | 1 | 5 |
| 设置 | 386 | 暗 1 / 浅 0 | 0 | 13 |
| 审阅页 | 720（跳过 467 个 pdf 文本层） | 0 / 0 | 0 | 7 |

**这一轮唯一的文本失败**（三页同一处）：

| 元素 | 前景 | 背景 | 浅 | 暗 | 需 |
|---|---|---|---|---|---|
| `AppShell.tsx:98` `<kbd>`（`g f` / `g t` / `g s`），父级 `AppShell.tsx:81` 活跃态 `bg-[var(--color-accent-wash)]` | `--color-ink-subtle` | `--color-accent-wash` | 4.61 ✓ | **4.00 ✗** | 4.5 |

10px / 400 字重，属小字，阈值 4.5 不打折。**hover 态还有一处**：暗色行 hover 时 TD 里的格式名（`FilesPage.tsx:608` 的 `--color-ink-subtle`）压 `--color-surface-hover` = **4.25**（推算 4.27，实测 4.25）。`--color-ink-subtle` 压六个背景的完整矩阵（`DESIGN.md` 只算了四个）：

| 背景 | 浅 | 暗 | 暗 @ L=0.66 |
|---|---|---|---|
| `canvas` | 4.97 | 5.34 | 6.25 |
| `canvas-sunk` | 4.59 | 5.50 | 6.44 |
| `surface` | 5.34 | 4.98 | 5.82 |
| `surface-raised` | 4.87 | 4.52 | 5.29 |
| `surface-hover` | 4.68 | **4.27 ✗** | 5.00 |
| `accent-wash` | 4.61 | **4.01 ✗** | 4.70 |

`--color-ink-subtle` 提到 L=0.66 后六背景最坏 4.70，全过。代价：与 `--color-ink-muted`（0.75）的可分辨度从 1.64 降到 1.40——三级文字层级还在，但差距变小。

**唯一的控件边框失败**：任务台行按钮的 `border-b` 用 `--color-line`（浅 1.35 / 暗 1.38）。但它语义是行分隔线（同一行里没有相邻可点目标靠它区分），按三档划分属装饰。

**装饰边框**全部是 `--color-line`（1.16–1.53）与 `--color-line-strong`（2.00–2.33），符合 `DESIGN.md` 的「无阈值」。

### 3.3 `DESIGN.md` 的主张复核

| 主张 | 复算 |
|---|---|
| 「文字色压四个背景（canvas / canvas-sunk / surface / surface-raised）全部 ≥ 4.5:1」 | **成立**。4 背景 × 10 前景 = 40 组里唯一 < 4.5 的是 `--color-line-control` 的 4 组（3.05–3.61），而它是控件边框、阈值 3.0 |
| 「控件边框 ≥ 3:1」 | **成立**。`--color-line-control` 最坏 3.05（浅）/ 3.05（暗），刚好卡线 |
| 「`line-strong` 浮层边界，无阈值」 | **成立**。剩余 17 处引用是 toast 边框、滚动条 thumb、hover 态边框，无一在控件静态边框上 |
| 矩阵完整性 | **漏两类背景**：只算了四个中性面，没算 `--color-surface-hover`（暗 4.27，实测 4.25）与 `--color-accent-wash`（暗 4.01，实测 4.00）；**也没算 opacity**——`TasksPage.tsx:137` 的 `opacity-80` 与 `EnginePicker.tsx:180` 的 `opacity-60` 把有效前景压到 3.62 / 2.43。见 §3.5 |

### 3.4 主题与动效开关的覆盖面

| 文件 | `ThemePicker` | `MotionPicker` | `useTheme` | `useMotionTier` |
|---|---|---|---|---|
| `components/AppShell.tsx` | 2 | 2 | ✓ | ✓ |
| `pages/ReviewPage.tsx` | 0 | 0 | 0 | 0 |
| `pages/review-panels.tsx` | 0 | 0 | 0 | 0 |

`AppShell` 提供两个开关，但审阅页（`App.tsx` 里**不走 AppShell**，独立路由）一个都没有。`base.css` 的动效三级（`data-motion="lite|static"`）与 `prefers-reduced-motion` 在审阅页仍生效（`DocumentViewport` / `BlockList` / `useBlockEntrance` 都读 `useMotionTier`），只是**界面上没法手动降**——而 `PRODUCT.md` 明说「客户内网常是受控桌面，系统偏好本身是随机值，所以界面内开关是必需品」。

### 3.5 opacity、图标、点按目标（第二轮补测）

第一轮脚本只比文本色与背景色，漏了三类：**祖先链上的 `opacity`**（会把整棵子树的有效前景压向背景）、**纯图标按钮**（无文本，但图标是唯一可视内容，WCAG 1.4.11 需 ≥ 3:1）、**点按目标尺寸**（WCAG 2.5.8 最小 24×24）。

#### 文本：opacity 造成的失败

| 位置 | 元素 | opacity | 浅 | 暗 | 需 |
|---|---|---|---|---|---|
| `TasksPage.tsx:137` `muted && "opacity-80"`（整段 section） | 「最近完成 4」13px `--color-ok` | 0.8 | **3.62** | 过 | 4.5 |
| 同上 | 计数「4」11px `--color-ink-muted` | 0.8 | **4.35** | 过 | 4.5 |
| 同上 | 「已完成」12px `--color-ok` | 0.8 | **3.80** | 过 | 4.5 |
| `EnginePicker.tsx:180` `text-[var(--color-ink-subtle)] opacity-60`（禁用插件名） | 「rapidocr」11px | 0.6 | **2.43** | **2.60** | 4.5 |

`opacity-80` 那三处同源：整段 section 一压，里面所有语义色文字一起掉到 4.5 以下。`rapidocr` 是不可用插件的名字——**「不可用」这个信息本身是操作员要读的**，压到 2.43 等于把它藏起来。

#### 图标：行内操作按钮（< 3:1）

`FilesPage.tsx:624/633/642/650` 与 `:581` 的 `text-[var(--color-ink-subtle)] opacity-55`（或 `opacity-60`）：14×14 与 11×11 的图标，有效对比度浅 **2.17–2.35**、暗 **2.40–2.63**。这些是「重解析 / 详情 / 删除 / 取消 / 选择」——**纯图标按钮，没有文本兜底**，图标认不出就点不对。

#### 点按目标 < 24×24（16 个）

| 页面 | 元素 | 实测尺寸 |
|---|---|---|
| 文件库 | 全选 / 行选择复选框 | 14×14 |
| 文件库 | 重解析 / 详情 / 删除 | 22×22 |
| 文件库 | 行选择按钮（3 行，宽度够、高度不够） | 328×20 / 302×20 / 276×20 |
| 审阅页 | dockview 面板关闭（原文 / 结果） | 19×19 |
| 审阅页 | 缩小 / 放大 | 20×20 |
| 审阅页 | 导出 md / json 链接 | 25×21 / 39×21 |
| 审阅页 | 「隐藏正文」/「显示」 | 34×21 / 38×24 |

复选框 14×14 尤其要紧：它旁边 14px 内没有别的目标（WCAG 2.5.8 的间距例外不适用），批量操作全靠它。行选择按钮宽度远超 24，只有高度 20 不达标——按 2.5.8 的字面要求仍算不足，但实际误点风险低。

#### 潜在失败：导航徽章（当前不渲染）

`AppShell.tsx:89`（`info/15` + `info` 字）与 `:94`（`danger/15` + `danger` 字）在 `running > 0` / `failed > 0` 时才出现，当前数据是 0，所以没渲染。**压实测 header 底（`--color-surface`）推算**：

| 组合 | 浅 | 暗 |
|---|---|---|
| `info/15` ← `info`（10.5px） | **4.33** ✗ | 6.13 ✓ |
| `danger/15` ← `danger`（10.5px） | 4.75 ✓ | **4.49** ✗ |

修法（都算过）：文字换成 `--color-ink-muted` → 5.25–5.82 全过；或 `--color-ink` → 10.28–12.71 全过。降底色不透明度不成立（浅 `info` 要降到 `/1` 才过，等于没底色）。

### 3.6 口径更正：静态扫描会误判

第一轮我把 `bg-[var(--color-danger)]` 直接当纯 danger 色、把「五个中性背景取最坏」当结论，两处都错了：

- **不透明度修饰符**：`bg-[var(--color-danger)]/15` 是 15% 叠在父背景上，不是纯色。解析 `/N` 后重算，7 个「失败」里只有 `info/15`（浅 4.33）与 `danger/15`（暗 4.49）是真失败。
- **背景要取实测值而不是「最坏中性背景」**：徽章实际只压 header 的 `--color-surface`。按「五个背景取最坏」会报浅 `info/15` 3.77（误判为更严重），按实测 surface 是 4.33。

**结论：静态 token 推算只能做初筛，定案要靠渲染态实测**——这正是 §六 那两个工具的价值所在。

---

## 四、字号 token 漂移

`tokens.css` 的 `@theme` 定义 6 档（Tailwind 4 直接生成同名类）：

| token | px | line-height | 源码用 token 类的次数 |
|---|---|---|---|
| `--text-micro` | 10.5 | 1.35 | 0 |
| `--text-meta` | 11.5 | 1.4 | 38 |
| `--text-ui` | 13 | 1.5 | 0 |
| `--text-body` | 14 | 1.65 | 0 |
| `--text-lead` | 16 | 1.5 | 1 |
| `--text-figure` | 22 | 1.15（weight 580） | 1 |

用任意值 `text-[Npx]` 的 **110 处**：

| px | 处数 | 有对应 token？ | 可替换成 |
|---|---|---|---|
| 12.5 | 28 | ✗ | — |
| 11 | 19 | ✗ | — |
| 12 | 18 | ✗ | — |
| 13 | 19 | ✓ | `text-ui` |
| 11.5 | 6 | ✓ | `text-meta` |
| 10.5 | 5 | ✓ | `text-micro` |
| 10 | 5 | ✗ | — |
| 14 | 4 | ✓ | `text-body` |
| 13.5 | 3 | ✗ | — |
| 16 | 2 | ✓ | `text-lead` |
| 15 | 1 | ✗ | — |

- **36 处可直接替换**（有 token 却写任意值），零风险。
- **74 处无 token**。12.5px 是最大档，跨 11 个文件（`FilesPage` 8 处、`SettingsPage` 4、`DocumentNav` 4、`TasksPage` 3、`EnginePicker` 3…），多为次要说明文字。**补 token 还是归并到 13px 是设计决策，不是事实**——归并到 `text-ui` 会让 28 处同时变大 0.5px。
- 非字号任意值只有 4 种（`2px` ×9、`3px` ×2、`12vh`、`280px`），量级可忽略。
- 颜色侧已经干净：**0 处默认调色板工具类**、**0 处死 CSS 变量引用**、**0 个定义但零引用的 `--color-*`**；剩 2 处硬编码色字面量（`TraceLayer.tsx` 的 `oklch(0.08 0.02 265)`、`PageGrid.tsx` 的 `oklch(1 0 0 / 55%)`）。

---

## 五、2026-06 后新建的前端库：逐个核验

筛选口径：GitHub `created:>2026-06-01` + stars 门槛 + topic（animation / react+ui / design-system / motion），去重后 14 个仓库。**先判「是不是组件库」，再判能不能用**。

| 仓库 | ★ | created | pushed | 许可 | npm 包 | 门禁后缀里的外链 | js+css gz | 结论 |
|---|---|---|---|---|---|---|---|---|
| `guillermolg00/morphicons` | 3,338 | 2026-08-01 | 2026-12-05 | MIT | `morphicons@2.0.2` | 无 | 42 KB | **可选插件**：零依赖、peer `react>=18`；SVG 图标形变（Lucide/Tabler/Heroicons/Material/Phosphor）。质检台场景弱（没有需要形变的图标），但体积与门禁都干净 |
| `YusufCeng1z/ding` | 951 | 2026-11-05 | 2026-12-08 | MIT | 未发布（`ding-monorepo`，无 dist-tags） | — | — | **不评估**（registry 无此包） |
| `ddoemonn/interior` | 1,316 | 2026-07-30 | 2026-12-24 | MIT | 未发布（`interior-dev`） | — | — | **不评估** |
| `lucasmarkes/hairline` | 5,370 | 2026-10-01 | 2026-11-13 | MIT | `@lucasmarkes/hairline@0.5.1` | 无 | 62 KB | **否决**（场景：33 个等距线稿插画，与质检台无关） |
| `bas3line/ascii` | 1,446 | 2026-10-07 | 2026-12-21 | MIT | `ascii.rest@0.4.0` | **`ascii.rest` ×7** | 892 KB | **否决**（体积 + 门禁双杀；且注释里的串要 minify 后才剥，得看构建产物而非 tarball） |
| `deeplethe/solid-glass` | 1,556 | 2026-10-12 | 2026-10-31 | Apache-2.0 | `solid-glass@0.0.3` | 无 | 18 KB | **否决**（周下载 94；「AI 应用的设计系统」，与质检台无关） |
| `appica-dev/appica-ui` | 511 | 2026-07-09 | 2026-12-24 | MIT | `@appica/ui-react@1.7.0` | 无 | 213 KB | **仅借鉴**（75 个组件；deps 带 `embla-carousel` / `date-fns` / `react-day-picker`，与栈内 Base UI 功能重叠） |
| `kuratlielia/uiarc` | 1,649 | 2026-09-24 | 2026-12-24 | MIT | 未发布（`uiarc@0.0.0` 无 dist-tags） | — | — | **不评估** |
| `ngocanhnckh/renderlint` | 806 | 2026-10-25 | 2026-12-15 | MIT | `@yitec/renderlint@0.2.0` | `127.0.0.1` / `mysite.local` / `host` / `x`（全是示例值） | 391 KB | **工具，见 §六** |
| `shadcn-ui/lint` | 3,885 | 2026-09-02 | 2026-11-02 | MIT | `@shadcn/lint@0.2.5` | 无（`twitter.com` 在 `.json`/`.svg` 里，门禁不扫） | 69 KB | **工具，见 §六** |
| `oil-oil/oil-ui` | 4,850 | 2026-09-30 | 2026-12-22 | MIT | — | — | — | **不是组件库**（Python；agent skill） |
| `patch-gg/pixelfx` | 14,036 | 2026-10-30 | 2026-11-13 | MIT | — | — | — | **不是组件库**（244 个像素风特效 + Claude Code skill） |
| `VoltAgent/official-design-md` | 549 | 2026-06-27 | 2026-12-21 | MIT | — | — | — | **不是组件库**（各公司官方 `DESIGN.md` 的索引仓） |
| `flohoeller/affectui` | 2,354 | 2026-10-03 | 2026-12-23 | MIT | 仓库根无 `package.json`（monorepo 布局未探） | — | — | **不评估** |

**`morphicons` 是唯一在「许可 + 门禁 + 体积 + 零依赖」四项上都干净的候选**，但它解决的是图标形变，质检台没有这个需求——所以结论仍是「可选插件」而非「采用」。

---

## 六、两个把设计规则变成门禁的工具

### 6.1 本仓前端 CI 现在有什么

| 门禁 | 命令 | 能拦住什么 |
|---|---|---|
| 类型 | `node node_modules/typescript/bin/tsc -b` | 类型错 |
| 构建 | `node node_modules/vite/bin/vite.js build` | 编译错 |
| 外链 | `python3 frontend/scripts/check-external-refs.py src/pumice/ui/dist` | 产物里的外网 URL |
| 许可 | `python3 frontend/scripts/collect-runtime-licenses.py --check` | 登记与产物不一致 / 许可不在白名单 / 死依赖 |
| 体积 | `du -sk src/pumice/ui/dist` < 10240 | 产物过大 |

**没有 lint 工具**（`frontend/` 与仓库根都没有 eslint / biome / oxlint / prettier，`package.json` 无 `lint` 脚本），也**没有渲染态检查**——所以 §三 那 27 条失败（文本 6 / 图标 5 / 点按 16）与 §四 那 110 处只能靠人眼。这正是本轮要手工写脚本的原因，也是 §6.2/6.3 两个工具的价值所在。（**「27 条」是首轮计数，精确重测为 31 条并已全部修完——见 `docs/plans/contrast-remediation-2026-12-25.md`**；这句结论本身不受影响：没有工具就还得靠人眼。）

### 6.2 `@yitec/renderlint`（渲染态）

| 项 | 事实 |
|---|---|
| 许可 / 活跃 | MIT；806★；2026-10-25 创建，2026-12-15 push |
| 规则数 | 69 条，「tuned so that a finding is almost always a real defect」 |
| 与本仓的适配 | `docs/frameworks/react.md` 明确支持 **Vite + React Router 的 `<Routes>` JSX**（本仓 `App.tsx` 正是），路由从源码读；也读运行中路由表（`navigate()` 才到的页面也能发现）。动态路由 `/users/:id` 从链接、API 列表或 `params` 取值 |
| 用法 | `vite build && renderlint dist`（SPA fallback）；或 Vite 插件 `@yitec/renderlint/vite`（dev 浮层 + **build 后无头浏览器渲染，有 error 级缺陷就让 build 失败**）；`--format github` 出 PR 行内注释；`renderlint baseline` 冻结存量、只拦新增 |
| 硬依赖 | `playwright@^1.45.0` + `pngjs@^7.0.0`（**不是 peer，是 dependencies**）→ 装它就要装 Playwright 浏览器 |
| 对比度实现 | `src/analyzer/rules/a11y.js` 的注释写「contrast (DOM approximation)」，README 写「measured from real pixels, so it works on gradients and images」——**两套实现并存，未实跑，无法判断哪套默认生效** |
| 对本仓的价值 | **本轮 27 条失败里它能自动查到的至少 3 类**：`contrast`（§3.5 的 6 处文本 + 5 条图标）、`tap-target`（§3.5 的 16 个，默认阈值 24px，与 WCAG 2.5.8 同值）、`font-size-min`（默认 12px——本仓有 5 处 10px、19 处 11px）。另有手工查不到的面：13 档宽度扫（320–1920px）+ 断点两侧 + 长文本/大数字重测、`text-clipped` / `element-overlap` / `popup-obscured` / `focus-indicator` / `unlabeled-control`。**opacity 与「图标在纯图标按钮里」这两类是否覆盖未核实**（`a11y.js` 里只见 `tap-target` / `font-size-min` / `contrast` 的实现片段）。**「至少 3 类」这个判断不受计数更正影响**（精确重测是 31 条 + P5/P6 共 4 条，逐条见 `docs/plans/contrast-remediation-2026-12-25.md`）；但本轮实测的失败里，opacity 类（P0 三条、P5 两条、P6 一条）占比不低，若它不覆盖 opacity，价值会打折 |
| 落地代价 | ① CI 要装 Playwright 浏览器（构建时间与镜像体积）；② 产物门禁会从「能编译」变成「渲染过」；③ 私有化交付不受影响（工具是 dev/CI 期，不进 wheel） |

### 6.3 `@shadcn/lint`（源码态）

| 项 | 事实 |
|---|---|
| 许可 / 活跃 | MIT；3,885★；2026-09-02 创建，2026-11-02 push |
| 规则 | `no-restyle`、`no-raw-colors`、`no-arbitrary-values`、`no-inline-styles`、`no-unknown-classes`、`require-static-classes`；错误信息带「基于你的组件 / 变体 / 主题」的修法提示 |
| 对本仓的命中 | `no-arbitrary-values` 正好命中 §四 的 110 处 `text-[Npx]`；`no-raw-colors` **本仓已 0 命中**（可以直接开）；`no-unknown-classes` 能拦住拼错的类 |
| 前置 | peer `eslint>=9.30.0` + `@typescript-eslint/parser>=8.40.0`——**本仓没有任何 eslint**，要先引工具链 |
| deps | `cn` + `@eslint/core` |
| 周下载 | 5.21M（与「只有 6 条规则」不相称，疑 CLI 拉取穿透，**不作热度证据**） |
| 落地代价 | 引 eslint（+ parser）+ 写 `settings` / `rules` 配置；收益是 §四 那种漂移从此有门禁 |

### 6.4 建议的引入顺序（未实施）

1. 先引 `@shadcn/lint` + eslint：成本低、直接命中已量化的 110 处漂移，且 `no-raw-colors` 零改动即过。
2. `renderlint` 作为第二步，先在本地跑一次 `npx renderlint` 看存量规模（它自带 `baseline` 机制），再决定要不要进 CI——**不要一上来就挂 Vite 插件让 build 变红**。

两者都是 dev/CI 期依赖，不进 wheel、不需登记进 `config/license-whitelist.json`（ADR-014 的口径是「构建期依赖不进 wheel、不需登记」）。

---

## 七、存疑与未查到

- **renderlint 与 `@shadcn/lint` 都未实跑**：只读了 tarball 里的源码、README 与 `docs/`。规则数、阈值、误报率都是上游声称。
- **renderlint 的 contrast 到底用哪套实现**（DOM 近似 vs 真实像素）未确认——`a11y.js` 注释与 README 说法不一致。
- **`flohoeller/affectui`**（2,354★）是 monorepo，仓库根没有 `package.json`，子包路径未探，未评估。
- **`morphicons` 的 42 KB gz 是整包 js+css 合计**（`gzip -9`），不是按名导入的实际体积。
- **12.5px 该补 token 还是归并到 13px** 是设计决策，本篇只给数量与分布，不给结论。
- **审阅页缺主题/动效开关**是事实（命中 0），但「该不该补」取决于产品判断：审阅页可以认为「跟随全局设置、不单独提供」。
- **本篇的对比度实测只覆盖 4 个页面在 1440×900 一个视口**；renderlint 那套 13 档宽度扫没做。
- **opacity 只算了祖先链连乘**，没算 `filter` / `mix-blend-mode` / `backdrop-filter`（`.overlay` 用了 `backdrop-filter: blur(12px)`，浮层下的真实底色会变，脚本按祖先链取到的是模糊前的色）。
