# 渲染态视觉修复清单（2026-12-25）

来源：`docs/research/22-visual-gate-and-2026-libs-2026.md` §三的渲染态实测（Chromium，1440×900，canvas 读真实像素）。
本清单给分派用：**每条含文件行号、当前值、实测失败值、具体改法、验收口径**。

**计数更正**：22 号文档写「27 条（文本 6 / 图标 5 / 点按 16）」。本清单按精确重测（`getBoundingClientRect` 逐个量、块页过滤钮真实点击后测、2.5.8 间距例外逐个判）更新为 **31 条（文本 7 / 图标 5 / 点按 19）**：

- 点按 16 → **19**：审阅页上一轮漏了 `html` 导出链接与「隐藏表格 / 隐藏图片」两个过滤钮。
- 文本 6 → **7**：新增 `review-panels.tsx:107` 的 `opacity-40`——**默认态三个过滤钮全开（`opacity-100`）所以上一轮没抓到**，点击关掉一个后暴露。
- **点按 19 条按 WCAG 2.5.8 全部适用间距例外（0 个拥挤）**，严格说**不违规**；列出来是产品性建议，优先级低于 P0–P2。

**全部失败值都是渲染态实测，不是 token 推算**。阈值：文本 ≥ 4.5（大字 ≥ 3）、纯图标 ≥ 3.0（WCAG 1.4.11）、点按 ≥ 24×24（WCAG 2.5.8）。

---

## 执行状态（2026-12-25 17:0x · 全部收口）

| 优先级 | 状态 | 复测 |
|---|---|---|
| **P0**（3 条） | ✅ 已改 | 文本失败 132 → 0 |
| **P1**（1 条） | ✅ 已改 | 同上；暗色 `ink-subtle` 六背景最坏 4.70 |
| **P2**（5 条） | ✅ 已改 | 图标失败 10 → **0**（含行 hover 19 图标、按钮 hover） |
| **P3**（19 条） | ✅ 已改 | 不足 24×24 的目标 32 → **0**（4 页 × 3 视口 × 2 指针） |
| **P4**（2 条） | ✅ 已改 | 导航徽章 24 组合失败 **0**，最坏 4.92 |
| **P5**（本轮新发现 3 条） | ✅ 已改 | 禁用态文字 + 状态徽章 + 粗指针，见下 |
| **P6**（复测新发现 1 条） | ✅ 已改 | 命令面板图标 228 实例失败 **0**，见下 |

**P5 是复测 P3/P4 时顺带扫出来的，原清单没有**：

| 项 | 文件行号 | 修复前 | 修复后 |
|---|---|---|---|
| 导出禁用态文字 | `ReviewPage.tsx:360` | `ink-subtle` × `opacity-50` → 2.4 左右（12px 需 4.5） | 删 `opacity-50` → 浅 5.32 / 暗 5.84 |
| 重解析禁用态按钮 | `ReviewPage.tsx:403` | 同上 | 同上 |
| **状态徽章** | `ReviewPage.tsx:236` | 语义色文字压自己的 `color-mix 14%` 底：**10 组合里 5 个不过**（浅 idle 4.41 / info 4.40、暗 idle 4.25、浅/暗 canceled 4.41/4.25） | 文字换 `ink-muted` → 10 组合 **6.17–6.95**，全过 |

状态徽章的三个备选方案都算过：底色降到 8% 最坏 4.79（余量薄）；底色去掉最坏 5.34（但丢掉色相线索）；文字换 `ink` 最坏 10.91（与正文同级，徽章不像徽章）。选 `ink-muted` 是 4.68–6.95 且与 AppShell 导航徽章同口径。

**粗指针已实测**（不再是推算）：`Emulation.setTouchEmulationEnabled({ enabled: true, maxTouchPoints: 5 })` 让 `matchMedia("(pointer: coarse)")` 翻 true，dockview 关闭钮 `padding` 变 8px、尺寸 **27×27**，`min-*` 不再约束但仍 ≥ 24。两种指针都过。

**P6 是核 8001 产物时扫出来的，原清单与 P5 都没有**：

| 项 | 文件行号 | 修复前 | 修复后 |
|---|---|---|---|
| 命令面板兜底图标 | `CommandPalette.tsx:137` | `<CornerDownLeft className="h-3.5 w-3.5 opacity-50">` → 未选中 **2.36**、选中态压 `accent-wash` **2.06**（14×14 需 3:1），4 个实例全不过 | 删 `opacity-50` → 未选中 7.78 / 8.18、选中态 4.83 / 5.86 |

**为什么这条原本会被漏掉**：全量扫是「面板关闭」态，⌘K 打开后才渲染。要手动触发（⌘K → 上下键移动触发选中态）才量得到。

**定级**：它 `aria-hidden` 且紧邻文字标签（「文件库」等），按 WCAG 1.4.11 属装饰性图形、**可豁免**——与 P2 那 5 个无文本兜底的纯图标按钮不是一类。修它的理由不是合规，是**病根**：用 `opacity` 表达「次要」这个写法在 `2e1082d` 重写时复发了一次，留着下次还会再犯。次要靠字号与位置表达。

**实测**（⌘K 真实按键 + 上下键移动）：2 主题 × 3 状态（面板关闭 / 打开 / 选中态）= **228 个图标实例，失败 0**，`errors: []`。

**改动**：`EnginePicker.tsx` 删两处 `opacity-60`（`:90` / `:180`）、`review-panels.tsx:107` 的 `opacity-40` 换成 `text-[var(--color-ink-subtle)]`（激活态同时显式给 `text-[var(--color-ink)]`，`transition-opacity` → `transition-colors`）、`TasksPage.tsx` 删 `muted` 三处（`:110` / `:126` / `:133`）+ `:137` 的 `opacity-80`、`tokens.css:161` 暗色 `ink-subtle` 0.62 → 0.66、`FilesPage.tsx` 删 `:624` / `:633` / `:642` / `:650` 的 `opacity-55` + `hover:opacity-100` + `group-hover:opacity-90`、`:581` 的 `opacity-60` + `group-hover:opacity-100`（四个按钮的 `transition-all` → `transition-colors`，复选框 `transition-opacity` → `transition-colors`）。

**P3 改动**（全部用 `min-h-6` / `min-w-6` + `flex items-center justify-center` 兜底，不靠算 padding）：

- `FilesPage.tsx`：`:300` 表头全选与 `:578` 行选择加 `h-6 w-6`（14×14 → 24×24）；`:592` 文件名按钮加 `min-h-6`（19.5 → 24）；`:624` / `:633` / `:642` / `:650` 四个操作按钮加 `min-h-6 min-w-6`（22×22 → 24×24）。
- `ReviewPage.tsx:374` 导出 md/json/html：`py-0.5` → `py-1` + `min-h-6`（20.5 → 24）。
- `DocumentViewport.tsx:517` / `:527` 缩小/放大：加 `min-h-6 min-w-6`（20×20 → 24×24）。
- `review-panels.tsx:106` 过滤钮：`py-0.5` → `py-1` + `min-h-6`（20.5 → 24）。
- `BlockList.tsx:96` 显示/收起：`py-0.5` → `py-1` + `min-h-6`（23.5 → 24）。
- `index.css:58` 新增 dockview 关闭钮覆盖 `.dv-dockview .dv-tab .dv-default-tab .dv-default-tab-action { min-width: 24px; min-height: 24px; }`（19×19 → 24×24）。
  - 上游 `dockview.css` 里 `padding: 4px` 是顶层规则，`padding: 8px` 在 `@media (pointer: coarse)` 里——**桌面端只有 4px 生效**（实测 11px svg + 4×2 = 19px 吻合）。
  - 上游 **9 条** `.dv-default-tab-action` 规则里**没有任何一条设 `min-width` / `min-height` / `width` / `height`**（已逐条核），所以 `min-*` 与上游无同属性冲突。
  - 粗指针下 `padding: 8px` 生效时按钮是 11 + 8×2 = **27px**，`min-*` 不再约束但仍 ≥ 24 → 两种指针都过。**已实测**（CDP `setTouchEmulationEnabled` + `setEmitTouchEventsForMouse`，`matchMedia("(pointer: coarse)")` 翻 true，尺寸 27×27，`min-width`/`min-height` 仍 24px 不生效）。
  - 选择器多带一层 `.dv-dockview` 是保险（压过上游 0,3,0）；实际上 `min-*` 无冲突时单类选择器也够用。

**验证**：`tsc -b --force` exit 0；UI 测试 **93 passed**（`PUMICE_DATA_DIR=$(mktemp -d)`）。

全量回归（dev server 5180，1440×900）：

| 指针 | 覆盖 | 文本节点 | 文本失败 | 交互目标 | 不足 24×24 |
|---|---|---|---|---|---|
| 细指针 | 4 页 × 2 主题 | 784 | **0** | 178 | **0** |
| 粗指针 | 3 页 × 2 主题（无 pdf.js） | 650 | **0** | 110 | **0** |

粗指针下 3 页 `matchMedia("(pointer: coarse)")` 与 `(hover: none)` 均实测为 true（6/6 组）。**审阅页在粗指针下未跑通全量扫**——触屏模拟 + pdf.js 渲染会让 headless Chromium 掉主帧（`main frame detached`），但已单独实测该页唯一受粗指针影响的元素：dockview 关闭钮 **27×27**（`padding: 8px`），`min-*` 不再约束但仍 ≥ 24。产物 CSS 里 `@media (pointer…)` 的三个块中两个只改尺寸、第三个只改 sash 的 `background: transparent`（非文字），**指针类型不影响任何文字对比度**。

**顺带发现 `base.css:188` 的 `@media not all and (hover: hover) and (pointer: fine) { .hover-only { display: none !important } }` 是死 CSS**——`.hover-only` 在 `frontend/src` 全域 **0 引用**。粗指针下无任何元素被隐藏，所以「触屏下有信息消失」这个风险不成立。不删（留着无害），但要知道它不生效。

**P2 的取舍**：清单原本建议「保留压暗 + 补可见文本」或「图标常显、hover 只换底色」两个选项，实际选了最省事的**常显全对比度**——因为「压暗」与「可辨认」在纯图标上互斥，而 `group-hover:opacity-90` 这个「行 hover 才显眼」的层次感，代价是默认态图标认不出（2.10–2.64）。现在四个操作按钮在默认态就是 `ink-subtle` 满不透明度（浅 4.59 / 暗 6.44），hover 换色 + 换底表达交互态。

**复测踩的坑**：改完第一次复测仍是 10 个失败——Vite 的 `node_modules/.vite` 模块缓存没失效，磁盘已是新代码但服务端仍发旧模块（`curl /ui/src/...` 可验证）。`rm -rf node_modules/.vite` + 重启 dev server 后归零。**改完 token 或 className 后必须清缓存重启再测**。

**回归扫新发现 2 个组合**（本次改动无关，是 `accent-wash` 作背景这一类首次被扫到）：暗色 `--color-danger` 压 `accent-wash` 4.32、`--color-idle` 压 `accent-wash` 4.06。代码里 `accent-wash` 的 9 处用法**全部**配 `text-[var(--color-accent)]` 或纯图标，没有 `danger`/`idle` 文字压它的实际场景——**当前不构成缺陷**，但如果以后往 `accent-wash` 上放语义色文字会踩到。

---

## P0 · 文字被 opacity 压到读不出（3 条）

这三条的共性：**用整体 `opacity` 表达「次要 / 禁用」，把操作员要读的信息一起压没了**。

### P0-1 `frontend/src/components/EnginePicker.tsx:180`

```tsx
: !m.supported
  ? "text-[var(--color-ink-subtle)] opacity-60"     // ← 删 opacity-60
  : "bg-[var(--color-danger)]/10 text-[var(--color-danger)]",
```

| | 浅 | 暗 |
|---|---|---|
| 现状 `@0.6` | **2.43** | **2.60** |
| 删 opacity（`ink-subtle`） | 5.34 | 4.98 |
| 换 `ink-muted` | 7.75 | 8.14 |

「不可用 / 不适用于该格式」是操作员判断引擎能不能用的唯一信息，2.43 等于藏起来。**建议删 `opacity-60` 保留 `ink-subtle`**（层级语义不变）；要更明确就换 `ink-muted`。
同文件 `:90` 的 `disabled` 分支是同一写法（`cursor-not-allowed text-[var(--color-ink-subtle)] opacity-60`），**本轮未实测**（该状态下拉框未展开），改时一并处理。

### P0-2 `frontend/src/pages/review-panels.tsx:107`

```tsx
filter[type] ? "opacity-100" : "opacity-40"   // ← 40 → 100，或换成显式色
```

关掉某个块类型过滤后实测（`title` 变「显示正文」）：浅 **2.56** / 暗 **3.50**（11px，继承父级 `ink`，底为 `--color-surface`）。
`opacity-40` 无论继承哪个 token 都不过（继承 `ink` 也只有 2.56 / 3.50），**必须去掉**。

**当前状态**：按钮 className 里**没有 `text-*`**，激活态继承父级 `--color-ink`（实测浅 18.04 / 暗 15.89）。所以只把 `opacity-40` 换成 `opacity-100` 会让「已隐藏」与「显示中」在视觉上完全一样——**必须同时补一个状态区分**。

已算过的替换组合（底 = `--color-surface`，11px）：

| 激活态 | 未激活态 | 浅 | 暗 |
|---|---|---|---|
| 继承 `ink`（不变，18.04 / 15.89） | `text-[var(--color-ink-subtle)]` | 5.34 | 4.98 |
| 继承 `ink`（不变） | `text-[var(--color-ink-muted)]` | 7.75 | 8.14 |
| `bg-[var(--color-accent-wash)] text-[var(--color-accent)]`（4.81 / 5.87） | `text-[var(--color-ink-subtle)]` | 5.34 | 4.98 |

推荐第一行：激活态不动，未激活态加 `text-[var(--color-ink-subtle)]`——「已隐藏」仍比「显示中」轻，但读得出来。

### P0-3 `frontend/src/pages/TasksPage.tsx:137`

```tsx
<section className={cn(muted && "opacity-80")}>   // ← 删 opacity-80
```

唯一调用点 `:110`（`<Section title="最近完成" muted>`）。整段压暗后（三处各自的真实背景已由实测值反推确认，与下表完全吻合）：

| 元素 | 底 | 浅 | 暗 |
|---|---|---|---|
| 标题「最近完成 4」13px `--color-ok` | `--color-canvas` | **3.62** | 5.99 过 |
| 计数「4」11px `--color-ink-muted`（徽章底） | `--color-surface-raised` | **4.33** | 5.24 过 |
| 行内「已完成」12px `--color-ok`（卡片底） | `--color-surface` | **3.81** | 5.71 过 |

删掉 opacity 后：标题浅 5.26 / 暗 8.89，计数浅 7.07 / 暗 7.40，行内浅 5.65 / 暗 8.29 —— **全部过**。
**靠 opacity 修不通**：浅色 `--color-ok` 压 canvas 要 `opacity ≥ 0.96` 才过，等于没压。「最近完成」要表达「次要」，改用标题色（`tone` 换 `--color-ink-muted`，浅 7.22 / 暗 8.73）而不是整段 opacity。

> ⚠️ **只删 `opacity-80` 会编译失败**。`muted` 在 `Section` 里只被 `cn(muted && "opacity-80")` 消费，删掉后解构参数未使用，`tsconfig.app.json` 的 `noUnusedLocals` 报 **TS6133**（已用本仓 `frontend/node_modules/.bin/tsc` 实测确认）。
> 必须连带删三处：`:126` 解构里的 `muted,`、`:133` 类型里的 `muted?: boolean;`、`:110` 调用点的 `muted`。
> 或者保留 `muted` 但改成别的消费方式（例如 `muted && "text-[var(--color-ink-muted)]"` 只作用于标题）——这样 `:110` 的 `muted` 不动，只改 `:137`。

---

## P1 · token 一行修两条（1 条）

### P1-1 `frontend/src/styles/tokens.css:158`

```css
:root[data-theme="dark"] {
  --color-ink-subtle: oklch(0.62 0.014 250);   /* → oklch(0.66 0.014 250) */
```

修掉的两条（都在暗色）：

| 组合 | 现状 | L=0.66 |
|---|---|---|
| `AppShell.tsx:98` `<kbd>` 压 `:81` 的 `--color-accent-wash` | **4.00** | 4.70 |
| `FilesPage.tsx:608` 格式名压 `--color-surface-hover`（行 hover 态） | **4.25** | 5.00 |

六个背景全过（最坏 4.70）：`canvas` 6.25 / `canvas-sunk` 6.44 / `surface` 5.82 / `surface-raised` 5.29 / `surface-hover` 5.00 / `accent-wash` 4.70。
**代价**：`ink-muted`(0.75) 与 `ink-subtle`(0.66) 的可分辨度 1.64 → 1.40。三级文字层级仍在，但差距变小——若实际渲染里分不开，用字号差承担层级，不要把 `ink-subtle` 压回去。
**浅色不用动**（六个背景 4.59–5.34 全过）。

**已核验的副作用**（都扫过全量组合）：

- 扫暗色全部前景 × 六个背景，**没有任何组合因这次改动变差**——只有 `ink-subtle` 自身变化，且全部是变好。
- **P1 不修 P2**：图标按钮的 `opacity-55` / `opacity-60` 在 L=0.66 下是 2.64 / 2.94，**仍 < 3**。P2 必须单独删 opacity，别指望 token 改动兜住。
- 浅色段 `:45` 的 `--color-ink-subtle: oklch(0.527 0.014 250)` 与 `:40` 的注释「压四个背景最坏 4.59」**不动**（浅色本来就过）。

---

## P2 · 纯图标按钮（5 条，无文本兜底）

`frontend/src/pages/FilesPage.tsx` —— 图标 14×14 与 11×11，`opacity-55` / `opacity-60`：

| 行号 | 按钮 | className 片段 | 浅 | 暗 |
|---|---|---|---|---|
| `:624` | 取消 | `text-[var(--color-ink-subtle)] opacity-55 … group-hover:opacity-90` | 2.17 | 2.40 |
| `:633` | 重解析 | 同上 | 2.17 | 2.40 |
| `:642` | 详情 | 同上 | 2.17 | 2.40 |
| `:650` | 删除 | 同上 | 2.17 | 2.40 |
| `:581` | 行选择复选框 | `text-[var(--color-ink-subtle)] opacity-60 group-hover:opacity-100` | 2.35 | 2.63 |

**改法**：删掉 `opacity-55` / `opacity-60`（保留 `group-hover:opacity-90`）。`ink-subtle` 压 `canvas-sunk` 满不透明度：浅 **4.59** / 暗 **5.50**，过 3:1。
想保留「行 hover 才显眼」的视觉层次，**不能同时满足 3:1**——「压暗」与「可辨认」在纯图标上互斥。选项：① 常显全对比度（最省事）；② 保留压暗但补 `title`/`aria-label` 之外的可见文本；③ 图标常显、hover 只换底色。

---

## P3 · 点按目标 < 24×24（19 个元素 / 32 个实例）

**WCAG 2.5.8 判定更正**：这一组**全部适用间距例外**——实测 32 个不足 24×24 的目标里，**0 个拥挤**（以每个目标为圆心画 24px 直径圆，不与任何其他目标或其 24px 圆相交）。所以严格按 2.5.8 它们**不违规**。

但仍建议修，理由是产品性的而非合规性的：14×14 的复选框与 19×19 的关闭钮在受控桌面的低 DPI 屏上误点成本高，且这些是高频操作（批量选择、关面板）。**优先级低于 P0–P2。**

### 文件库（8 个元素，21 个实例——4 行 × 每行 5 个 + 表头 1 个）

| 行号 | 元素 | 实测 | padding | 改法 |
|---|---|---|---|---|
| `FilesPage.tsx:297-307` | 表头「全选」 | **14×14** | 0 | 加 `min-h-6 min-w-6` + `flex items-center justify-center` |
| `FilesPage.tsx:574-589` | 行选择复选框 | **14×14** | 0 | 同上 |
| `FilesPage.tsx:624` | 取消 | 22×22 | 4px | `p-1` → `p-1.5`（26px），或 `min-h-6 min-w-6` |
| `FilesPage.tsx:633` | 重解析 | 22×22 | 4px | 同上 |
| `FilesPage.tsx:642` | 详情 | 22×22 | 4px | 同上 |
| `FilesPage.tsx:650` | 删除 | 22×22 | 4px | 同上 |
| `FilesPage.tsx:591-603` | 文件名按钮（3 行） | 327.9×**19.5** / 301.8×**19.5** / 275.8×**19.5** | 0 | 加 `min-h-6`（宽度远超 24，只缺高度） |

复选框 14×14 最要紧：批量操作全靠它，14px 命中区在低 DPI 屏上容易点空（**不是** 2.5.8 违规——间距例外适用，见上）。

### 审阅页（11 个元素）

| 行号 | 元素 | 实测 | 改法 |
|---|---|---|---|
| `ReviewPage.tsx:371-377` | 导出 md / json / html | 25.3×**20.5** / 38.5×**20.5** / 38.5×**20.5** | `py-0.5` → `py-1`（+4px 高） |
| `DocumentViewport.tsx:516-517` | 缩小 | **20×20** | `p-1` → `p-1.5`，或 `min-h-6 min-w-6`（`:516` 是 `aria-label`，`:517` 是 className） |
| `DocumentViewport.tsx:526-527` | 放大 | **20×20** | 同上 |
| `review-panels.tsx:100-111` | 隐藏正文 / 表格 / 图片 | 34×**20.5** ×3 | `py-0.5` → `py-1` |
| `BlockList.tsx:94-99` | 「显示」/「收起」 | 38×**23.5** | `py-0.5` → `py-1`（差 0.5px） |
| dockview `.dv-default-tab-action` | 面板关闭（原文 / 结果） | **19×19** ×2 | **第三方组件**，改 `index.css` 的 `--dv-*` 覆盖不到尺寸，需加一条 `.dv-default-tab-action { min-width: 24px; min-height: 24px; }` |

**不要靠算 padding**：实测 22×22 = 14px 图标 + 4px×2 padding（Tailwind `p-1` = 4px），所以 `p-1.5`（6px）→ 26px。统一用 `min-h-6 min-w-6` 兜底更稳。

---

## P4 · 导航徽章（2 条）· ✅ 已改

`frontend/src/components/AppShell.tsx:93` / `:98` —— `running > 0` 显示 `info` 徽章，`running === 0 && failed > 0` 显示 `danger` 徽章（**两者条件互斥**，同一时刻只出现一个）。

**改法**：文字色从语义色换成 `--color-ink-muted`，底色保持 `语义色/15`。加了一段注释说明为什么不保留语义色文字。

**为什么不能保留语义色文字**（推算 + 实测都做了）：

| 组合（压三个父背景） | 浅 | 暗 |
|---|---|---|
| `info/15` ← `info` | 未激活 4.33 / hover 3.84 / **激活 3.79** ✗ | 6.13 / 5.16 / 4.83 ✓ |
| `danger/15` ← `danger` | 4.75 / 4.20 / **4.13** ✗ | 4.49 / 3.83 / **3.68** ✗ |

8 个组合里 5 个不过（10.5px 需 4.5）。**降底色不透明度不成立**（浅 `info` 要降到 `/2`、暗 `danger` 降到 `/1` 也不够）；**加浓到 `/25` 更差**（3.22–4.92）；**同色相调 L 需新增两个 token**（浅 `info` 需 L≤0.477、暗 `danger` 需 L≥0.713），且与 `ink-muted` 的可分辨度会掉。

**色相不丢**：底色 `/15` 与父底的 RGB 距离是 32–47（>20 肉眼可辨），`info` 与 `danger` 两种底色彼此距离 34–36。语义由底色承担，文字只需可读。

**实测**（网络层桩 `/ui/api/stats`，不创建真实任务）：2 模式 × 3 页 × 2 主题 × 2 nav 态 = **24 组合，失败 0**，最坏 4.92（`running` / 暗 / nav 激活，底 `rgb(34,63,91)`）。8001 交付形态（`index-BlLSwh4H.js`）复测同值，产物里旧写法 `text-[10.5px] text-[var(--color-info|danger)]` 命中 **0**。

---

## 验收口径（分派时一并交给对方）

1. **必须渲染态实测，不能只算 token**：用 1×1 canvas `fillStyle = getComputedStyle(...).backgroundColor` 后 `getImageData` 读回真实 sRGB（`getComputedStyle` 给的是 `oklch()`/`oklab()` 串，正则解析会漏掉全部现代色）。
2. **祖先链 `opacity` 连乘**后作用到前景；**半透明背景**（`/15`、`/10`）按 alpha 合成到有效背景，不是纯色。
3. **有效背景要按 alpha 逐层合成**，不是「取第一个不透明祖先」——这是本轮最后才修对的口径。徽章的底是 `语义色/15` 叠在 nav 的 `surface` / `surface-hover` / `accent-wash` 上：早期脚本取「第一个不透明祖先」拿到 `surface`，报 7.78（偏乐观）；正确合成后是 6.30 / 5.57 / 5.51。**取祖先会系统性高估对比度**。
4. **pdf.js 文本层**（审阅页 467 个 span，`color: transparent`）排除。
5. **默认态测不到的要手动触发**：过滤钮要真点击关掉一个；行 hover 要真 hover；**徽章要在网络层桩 `/ui/api/stats`**（Puppeteer `setRequestInterception`）——不要为了量徽章去造真实失败任务，那会污染数据目录。
6. **stub 必须在同一个 `tab.run` 里设**：跨 cell 重复 `tab.run` 时 `page` 句柄会换，请求拦截的 handler 跟着丢（表现为徽章「未渲染」但无报错）。
7. **实测色块前景时，背景要取父容器而不是自己**。质量光谱的色块是实心 `background`，若把 `effBg(el)` 算上自己，前景与背景变成同一个色 → 恒报 1.0 假失败（本轮 12 个）。正确口径：前景 = 自己的 `background` × 祖先 opacity 合成到**父容器底**。
8. **粗指针可实测**：`Emulation.setTouchEmulationEnabled({ enabled: true, maxTouchPoints: 5 })` + `Emulation.setEmitTouchEventsForMouse` 会让 `matchMedia("(pointer: coarse)")` 翻成 true（`Emulation.setEmulatedMedia({ features: [{ name: "pointer", value: "coarse" }] })` **不会**，Puppeteer 的 `emulateMediaFeatures` 也不支持）。注意关闭时 `maxTouchPoints: 0` 会被 CDP 拒（`Touch points must be greater than 0`），所以两种指针要开**两个 tab**，不能在同一个 tab 里来回切。
9. **未覆盖**：`filter` / `mix-blend-mode` / `backdrop-filter`（`.overlay` 用了 `backdrop-filter: blur(12px)`，脚本取到的是模糊前的色）。

改完请回 `docs/research/22-visual-gate-and-2026-libs-2026.md` §三复测，或直接给我改后的实测值。

---

## 附：点按目标的判定方法（供复测）

`getBoundingClientRect` 逐个量 → 宽或高 < 24 即列入 → 对每个列入的目标画 **24px 直径圆**（圆心为目标中心）→ 圆与任何其他目标的**矩形**相交，或与另一个不足 24 的目标的**圆**相交（圆心距 < 24）→ 拥挤 → 2.5.8 间距例外不适用 → 违规。

本轮结果：文件库 21 个实例、审阅页 11 个实例，**拥挤 0 个**。
