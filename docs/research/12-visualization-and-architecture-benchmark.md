# 12 · 解析可视化与架构对标（2026-12-20）

调研目的：为「客户可见的解析可视化」定技术路线，并为「解析过程可视化 / 质量量化展示 / 前后端架构」找上游先例。

方法：一手来源——上游仓库源码原文（`raw.githubusercontent.com`）、GitHub API 目录树与仓库元数据、npm registry 元数据、官方文档页面。二手对比文章与厂商宣传博客未采信。

证据分级：`[已核验]` = 源码/元数据逐字核对；`[文档声称]` = 官方文档明说但未实跑；`[推断]` = 从源码结构推出。

> **事实修正两条**（会误导设计）：
> ① **RAGFlow 主分支已从 Python 重写为 Go**（仓库 `language` 字段现为 `Go`，`deepdoc/` 已不存在，改为 `internal/deepdoc/`）。网上大量资料（含 RAGFlow 官方文档站）仍在讲 Python 版。
> ② **Marker 没有 `--plot` 参数**。它的 bbox 可视化是独立的 `DebugProcessor`（`debug_layout_images` / `debug_pdf_images` / `debug_json` 三个开关）。

---

## 一、结论摘要：最值得抄的 5 个做法

| # | 做法 | 项目 | 一手依据 | 难度 |
|---|---|---|---|---|
| **1** | **bbox 叠加不用 DOM，用 SVG `viewBox` + `clipPath` 做「反白」** | `@docling/docling-components`（MIT，Lit 3） | [ImgPage.ts](https://github.com/docling-project/docling-ts/blob/main/docling-components/src/img/ImgPage.ts) | 低，~40 行 SVG |
| **2** | **双向联动：点原文高亮结果 / 点结果跳回原文**，用同一套 bbox 契约驱动 | MinerU WebUI | [WebUI 文档 §Compare results with the source](https://opendatalab.github.io/MinerU/usage/webui/#source-tracing) | 中 |
| **3** | **chunk ↔ 原文坐标与页面尺寸解耦**：后端只存 `[page,l,r,t,b]`，渲染时才填 viewport | RAGFlow | [document-util.ts:24-56 `buildChunkHighlights`](https://github.com/infiniflow/ragflow/blob/main/web/src/utils/document-util.ts) | 低，最优工程解 |
| **4** | **每阶段耗时用 `ProfilingItem{scope,count,times[]}` 而非单值**，UI 聚合成 badge | Docling Serve | [ResultView.tsx `Summary()`](https://github.com/docling-project/docling-serve/blob/main/ui/src/components/ResultView.tsx) | 低 |
| **5** | **逐页记录「走了哪档 + 每档产出 + 为何降级」**，降级与失败分开 | RAGFlow DeepDoc | [parser.go `pageResult`](https://github.com/infiniflow/ragflow/blob/main/internal/deepdoc/parser/pdf/parser.go) | 中 |

**要避开的最大坑**：Docling Serve 自己**没做 bbox 叠加**——它把 `.dclx` 打包成 postMessage 交给外部 `doclang.ai/viewer/`（[`ui/src/lib/viewer.ts`](https://github.com/docling-project/docling-serve/blob/main/ui/src/lib/viewer.ts)）。那是外部 SaaS，不适合私有化部署。真正可抄的实现在独立的 MIT 仓库 `docling-ts` 里。

---

## 二、bbox 叠加：真正的实现在 docling-ts

### 2.1 组件清单

`@docling/docling-components`（npm 最新 `0.0.11`，MIT，Lit 3）：

| 标签 | 作用 |
|---|---|
| `<docling-img>` | 页面图 + 块 bbox 叠加层（属性 `src` / `items` / `pagenumbers` / `backdrop` / `trim`） |
| `<docling-table>` | 解析结果表格化视图 |
| `<docling-tooltip>` | 悬停显示该块内容 |
| `<docling-overlay>` | 把解析内容压在块上 |
| `<docling-item-provenance>` | 把某个块单独裁出来（SVG viewBox 裁剪） |
| `<docling-trace>` | 在页图上画阅读顺序折线（连接各块中心点） |

`<docling-trace>` 对 Pumice 特别有价值：降级链本质是**多引擎竞争同一页**，多条路径的阅读顺序不同——中心点折线是表达「同一页的多个候选解析路径」的现成视觉语言。

### 2.2 SVG 反白的实现（核心可抄点）

[`src/img/ImgPage.ts`](https://github.com/docling-project/docling-ts/blob/main/docling-components/src/img/ImgPage.ts) 的 `render()`：

```
<svg class="base" width=${image.size.width} viewBox="0 0 ${width} ${height}}>
  <!-- 底图 30% 透明度 -->
  <image class="backdrop" href=${image.uri} width=${width} height=${height} />

  <!-- clipPath 把「被选中区域以外的部分」挖掉 -->
  <clippath id="clip-page-${page_no}">
    <rect x=${l} y=${t} width=${r-l} height=${b-t} />   <!-- 每个选中块一条 -->
  </clippath>

  <!-- 原图只渲染在选中区域内 -->
  <image id="image" href=${image.uri} clip-path="url(#clip-page-${page_no})" ... />

  <!-- 每个 item 叠一个透明 rect 做 hover/click 命中区 -->
  <rect x=${l} y=${t} width=${r-l} height=${b-t} vector-effect="non-scaling-stroke" ... />
</svg>
```

配套 CSS：

```css
rect {
  fill: blue;
  fill-opacity: 0.0001;   /* 几乎全透明但仍能命中 :hover（fill:none 不可命中） */
  stroke: grey;
  stroke-width: 1px;
  stroke-dasharray: 1;
  cursor: pointer;
}
rect:hover { fill-opacity: 0.1; stroke: blue; }
.backdrop { opacity: 0.3; }
```

**四个必须抄的细节**：

1. `viewBox` 用页面 PDF 点尺寸，`<image>` 用像素尺寸——SVG 自动完成缩放，**bbox 坐标无需任何换算**。
2. `vector-effect="non-scaling-stroke"`——边框宽度不随缩放变化，始终 1px。
3. `fill-opacity: 0.0001`——比 `fill: none` 可靠（`fill:none` 不可命中）。
4. 反白用 SVG `<clipPath>` 而非 CSS filter——最省事的「未选中压暗」做法。

### 2.3 唯一的坐标归一函数

[`src/item/index.ts`](https://github.com/docling-project/docling-ts/blob/main/docling-components/src/item/index.ts)：

```ts
export function normalBbox(bbox: BoundingBox, page: PageItem): BoundingBox {
  const { height = 1 } = page.size;
  return bbox.coord_origin === 'TOPLEFT'
    ? bbox
    : { ...bbox, t: height - bbox.t, b: height - bbox.b };
}
```

**全部 bbox 换算只有这一个 5 行函数**，其余全靠 SVG `viewBox` 自动缩放。坐标口径的复杂度被隔离在一处。

---

## 三、结果 ↔ 原文对应：三个数据契约

### 3.1 Docling 的 provenance（MIT）

| 类型 | 字段 | 位置 |
|---|---|---|
| `ProvenanceItem` | `page_no: int`、`bbox: BoundingBox`、`charspan: CharSpan` | [`docling_core/types/doc/common/reference.py`](https://github.com/docling-project/docling-core/blob/main/docling_core/types/doc/common/reference.py) |
| `PageItem` | `size: Size`、`image: ImageRef \| None`、`page_no: int` | 同上 |
| `BoundingBox` | `l/t/r/b: float` + `coord_origin`（`TOPLEFT`/`BOTTOMLEFT`） | [`docling_core/types/doc/base.py`](https://github.com/docling-project/docling-core/blob/main/docling_core/types/doc/base.py) |

`BoundingBox` 自带 `normalized(page_size)` / `to_top_left_origin()` / `intersection_over_union()` 等几何工具——**IoU 可直接用于逐块召回率打分**，不必自己写几何。

**三个口径差异（照抄时会踩的坑）**：

1. Docling 的 bbox 是**页面点值**，Pumice 的 `BBox` 已是 0..1 归一化左上原点——导入侧要做 `l,t,r,b → x0,y0,x1,y1` + 除以页宽高，并**先处理 `BOTTOMLEFT` 翻转**。
2. Docling 的 `page_no` 是 **1-based**，Pumice 的 `page_number` 是 0-based + `page_label` 1-based。映射 `page_number = prov.page_no - 1`。
3. **一个 item 可以有多个 provenance**（跨页表格）。`prov` 是 list 不是对象，渲染时必须按 `page_no` 过滤。

### 3.2 RAGFlow 的 5 元组（Apache-2.0）

后端产出 [`internal/deepdoc/parser/pdf/layout/boxes_sections.go`](https://github.com/infiniflow/ragflow/blob/main/internal/deepdoc/parser/pdf/layout/boxes_sections.go)：

```
_pdf_positions: [[page, left, right, top, bottom], ...]
```

前端消费 [`web/src/utils/document-util.ts`](https://github.com/infiniflow/ragflow/blob/main/web/src/utils/document-util.ts)：

| 技巧 | 做法 | 为什么重要 |
|---|---|---|
| **坐标与页面尺寸解耦** | 后端只存 `[page,l,r,t,b]`；`boundingRect.width/height` 在**渲染时**才填当前页实际 viewport | 缩放/换设备不必重新解析；后端不关心 DPI |
| **页面尺寸由前端测量** | `page.getViewport({scale:1})`，且**不能在 render 期间调**（会无限重渲染，大 PDF 卡死） | 性能坑 |
| **一个 chunk 可映射多个矩形** | `rects: [boundingRect]` | 跨页 chunk 用多个 rects |

**chunk 边界落在 block 中间时**（[`general_pdf_source_positions.go`](https://github.com/infiniflow/ragflow/blob/main/internal/ingestion/component/chunker/general_pdf_source_positions.go)）：按 **rune 数**（不是字节数，中文正确）比例线性插值裁剪 bbox。

**位置内嵌文本格式**（[`util/position.go`](https://github.com/infiniflow/ragflow/blob/main/internal/deepdoc/parser/pdf/util/position.go)）：

```
@@{page_range}\t{left}\t{right}\t{top}\t{bottom}##
// "@@0-0\t50.0\t300.0\t200.0\t400.0##"
```

把位置信息内嵌进 Markdown 文本本身，纯文本传输也不丢定位——这是「句级定位端点」的先例。

### 3.3 Marker 的 polygon + bbox（Apache-2.0）

[`marker/renderers/json.py`](https://github.com/datalab-to/marker)：

```python
class JSONBlockOutput(BaseModel):
    id: str
    block_type: str
    html: str
    polygon: List[List[float]]     # ★ 多边形
    bbox: List[float]              # ★ [x0, y0, x1, y1]
    children: List["JSONBlockOutput"] | None = None
```

**同时给 polygon 与 bbox**。若要支持非轴对齐的表格/图表块，polygon 是必需的——只有 bbox 的方案做不了斜向表格。

`ChunkOutput` 还带 `page_info: Dict[int, dict]`——**每页的页面 bbox**，前端据此归一化不必再问后端。

**三色分层语义**（[`marker/processors/debug.py`](https://github.com/datalab-to/marker)）：蓝=文本行，红=版面类别，绿=阅读顺序编号。

---

## 四、解析过程可视化

### 4.1 ★ RAGFlow 的 `pageResult`——与 Pumice 降级链同构

[`internal/deepdoc/parser/pdf/parser.go`](https://github.com/infiniflow/ragflow/blob/main/internal/deepdoc/parser/pdf/parser.go)：

```go
type pageResult struct {
    PageNumber  int
    Boxes       []pdf.TextBox
    Chars       []pdf.TextChar
    IsEnglish   bool
    IsScanNoise bool
    OCRUsed     bool
    PageHeight  float64
    PageWidth   float64
    Tables      []pdf.TableItem
    DLARegions  []pdf.DLARegions
    Err         error
}
```

**可恢复 vs 致命的策略划分**（源码注释原文）：

```
// Fatal vs recoverable policy:
//   - RenderPageToImage failure → recoverable: page may still produce
//     boxes from charsToBoxes fallback.
//   - OCR detect/recognize failure → recoverable: page falls back to
//     embedded chars.
//   - DLA/TSR failure → recoverable: page produces no tables for that page.
//   - Worker-pool orchestration bugs → fatal: panic surfaces immediately.
```

**逐页放大重试**：

```go
// Per-page zoom retry: if no boxes were produced at the default zoom
// and conditions allow, re-render at a higher zoom and re-run OCR/DLA.
if len(annotated) == 0 && p.Config.Zoom >= 1.0 && renderErr == nil {
    const maxRetryZoom = 9.0
    retryZoom := math.Min(p.Config.Zoom*pdf.DlaScale, maxRetryZoom)
```

**这就是 RAGFlow 的降级链**：`embedded chars → OCR → higher-zoom OCR`，决策**页级**，每档结果都记录在 `pageResult` 里。

**对 Pumice 的直接映射**：Pumice 的降级链（文本层 → OCR → MinerU）与此同构。要展示降级链，就得在每页记录「走了哪一档 + 每档产出什么 + 为什么降级」。而且 `Err` 被保留在结果里——**降级不是错误，UI 上要区分「降级了但有结果」和「失败了」**。

### 4.2 守恒式指标

[`internal/deepdoc/parser/type/types.go`](https://github.com/infiniflow/ragflow/blob/main/internal/deepdoc/parser/type/types.go)：

```go
type PipelineMetrics struct {
    BoxesInitial int
    BoxesTOCRemoved int
    BoxesHeaderFooterRemoved int
    BoxesTextMerge int
    BoxesVertMerge int
    BoxesFinal int
    TablesCount int
}
```

注释写明这个守恒式：`BoxesInitial - BoxesTOCRemoved - BoxesHeaderFooterRemoved >= BoxesTextMerge`。Pumice 的降级链可套同一形式：`boxes_initial - boxes_dropped_by_stageN >= boxes_after_stageN`。

### 4.3 阶段耗时

Docling 的 [`docling/utils/profiling.py`](https://github.com/docling-project/docling/blob/main/docling/utils/profiling.py) 用 `TimeRecorder` / `ProfilingItem{scope, count, times[]}` 记录每个阶段的**每一次**调用，不只是单值。UI 侧 [`ResultView.tsx`](https://github.com/docling-project/docling-serve/blob/main/ui/src/components/ResultView.tsx) 聚合成 badge：

```tsx
const timings = Object.entries(document.timings)
  .map(([name, item]) => [name, item.times.reduce((sum, t) => sum + t, 0)] as const)
  .sort((a, b) => b[1] - a[1])
  .slice(0, 6);
```

### 4.4 上游没有的：页级进度

Docling Serve 的进度 UI **只到文档级**（`num_processed / num_docs`），**没有页级进度**。

**Pumice 要做逐页状态必须自建——这是差异化点，不是抄来的。**

---

## 五、质量量化展示

### 5.1 Docling 的四维分数 + 四档等级

[`docling/datamodel/base_models.py`](https://github.com/docling-project/docling/blob/main/docling/datamodel/base_models.py)：

```python
class QualityGrade(str, Enum):
    POOR = "poor"; FAIR = "fair"; GOOD = "good"; EXCELLENT = "excellent"

class PageConfidenceScores(BaseModel):
    parse_score:  ScoreValue = np.nan
    layout_score: ScoreValue = np.nan
    table_score:  ScoreValue = np.nan
    ocr_score:    ScoreValue = np.nan
    # mean_score = np.nanmean([ocr, table, layout, parse])
    # low_score  = np.nanquantile([...], q=0.05)   # 5 分位，突出最差区域
```

等级阈值 `0.5 / 0.8 / 0.9`。文档级聚合在 [`standard_pdf_pipeline.py`](https://github.com/docling-project/docling/blob/main/docling/pipeline/standard_pdf_pipeline.py)：`layout/table/ocr_score = nanmean(页分数)`，**`parse_score = np.nanquantile(页分数, q=0.1)`**（注释写明「parse score should relate to worst 10% of pages」）。

`ConfidenceReport.pages` 的 key 是**真实 1-based 页号**。

### 5.2 ★ 用词纪律：分数是内部的，等级是给客户的

[Docling 官方 Confidence Scores 文档](https://docling-project.github.io/docling/concepts/confidence_scores) 原文：

> "**Focus on quality grades!** Users can and should safely focus on the document-level grade fields — `mean_grade` and `low_grade`... Numerical scores are used internally and are for informational purposes only; **their computation and weighting may change in the future**."

**Pumice 应照抄这个纪律**：对外只给四档等级，分数只进指标与日志。

### 5.3 ★★ TEDS 不能挂到线上单次解析

TEDS 需要 ground truth HTML。线上一次解析没有 gold——任何在解析响应里返回「TEDS=0.93」的设计，要么是拿基准集跑生产路径，要么是在骗客户。

**这条直接决定 Pumice 的 UI 词汇**：客户可见界面必须显示**结构健康度（proxy）**，不能显示**解析准确率（gold-dependent）**。

上游的 TEDS 呈现形态（OpenDataLoader bench，[Apache-2.0](https://github.com/opendatalab/OmniDocBench/blob/main/LICENSE)）永远是这四个形态，从不单独出现：

1. 一个 0..1 的数；
2. leaderboard 行 + 名次；
3. 跨语料库的分布；
4. 「这个指标对什么场景重要」的叙事。

### 5.4 Pumice 已有的原料 → 每页质量面板

[`src/pumice/quality.py`](../../src/pumice/quality.py) 已有 `QualityReport(violations, garble_ratio, truncated, continuity_breaks)` 与 `detect_continuity_breaks()`。**缺的只有两点**：

1. `garble_ratio` 目前是**整文档**算的——`_page_lines()` 已按页分组，改成逐页算是小改动；
2. `detect_continuity_breaks()` 的 `zip(pages, pages[1:])` **丢掉了页号归属**——加回页号即可得到「第 N 页与第 N+1 页之间断裂」。

补齐后 Pumice 立刻拥有一个**不需要 gold 的每页质量信号**：每页乱码率 + 每页边界连续性 + 降级记录 + 耗时。

---

## 六、服务端与前端架构

### 6.1 Docling Serve 的结构

- **后端单文件**：`docling_serve/app.py`（76 KB）**没有 `routers/` 子目录**（实测 GitHub API 返回 404），所有端点直接 `@app.post`/`@app.get`/`@app.websocket` 定义。
- **前端**：React 19.3 + Vite 8.3 + TypeScript + Tailwind CSS 4 + shadcn/ui（`radix-ui` 1.6）+ `@tanstack/react-query` + `sonner` + `fflate`（前端解 zip）+ `lucide-react`。
- **构建产物进 Python wheel**，FastAPI 用 `StaticFiles` 在 `/ui` 提供服务。**客户机器上不需要 Node**——与 Pumice「私有化、无外网依赖」完全兼容。

关键端点：`/v1/convert/file/async`、`/v1/status/poll/{task_id}`（支持 `?wait=` 长轮询）、`/v1/status/ws/{task_id}`、`/v1/result/{task_id}`、`/v1/capabilities`（无需 API key）。

### 6.2 ★ 三个安全/性能细节（直接抄）

1. **HTML 预览用 sandbox iframe**：`sandbox=""` + `srcDoc={rendered}`，注释写明 "Sandboxed: no scripts, no same-origin access."——解析产出的 HTML **绝不能**在同源 iframe 里渲染。
2. **页面图走 blob URL 且要 revoke**：`resolveDocumentImages()` 把 JSON 里的 `uri` 重写成 `URL.createObjectURL(new Blob([bytes]))`，`useEffect` 清理函数里 `URL.revokeObjectURL(url)`。**不 revoke 就是内存泄漏**。
3. **缺页面图时给出可操作提示**，而不是空白——提示内容与后端参数一一对应（"enable Include page images, use an image export mode other than placeholder, choose the zip delivery"）。

### 6.3 ★ 任务状态模型

[`docling_jobkit/datamodel/task.py`](https://github.com/docling-project/docling-jobkit/blob/main/docling_jobkit/datamodel/task.py) + [`docling/datamodel/service/responses.py`](https://github.com/docling-project/docling/blob/main/docling/datamodel/service/responses.py)：

```python
class TaskStatusResponse(BaseModel):
    task_id: str
    task_type: TaskType              # CONVERT / CHUNK / EXTRACT
    task_status: ConversionStatus    # PENDING / STARTED / SUCCESS / FAILURE
    task_position: Optional[int]     # 队列位置
    task_meta: Optional[TaskProcessingMeta]   # num_docs/num_processed/...
    error_message: Optional[str]
    failure: Optional[PublicFailureInfo]

class PublicFailureInfo(BaseModel):
    category: FailureCategory     # policy/capacity/source_unavailable/target_unavailable/timeout/internal/backend_failure/inference_failure/unknown
    message: str
    retryable: bool
    phase: FailurePhase           # admission/source_enumeration/execution/orchestration
    details: dict[str, str]
```

**Pumice 对照**：ADR-006 已定五态 `notStarted|running|succeeded|failed|canceled`（比上游多一个 `canceled`，不冲突）。真正值得抄的是上游有而 Pumice 没有的：

1. **`task_position`**：队列位置——ADR-006「需要后续处理」里已列了该指标口径。
2. **`task_meta`（5 个计数器）**：批量进度不需要新算术。
3. **`failure.category` + `phase` + `retryable`**：Pumice 现在的 `Diagnostics` 只有 `degraded/degraded_from/degraded_to/degraded_reason/truncated/truncate_reasons/warnings/empty`——**缺一个「失败分类 + 阶段 + 可重试」的通道**。

### 6.4 ★ 进度推送：Pumice 应选 SSE 而非 WebSocket

上游两条都有：`GET /v1/status/poll/{task_id}`（长轮询）与 `WS /v1/status/ws/{task_id}`。

| 维度 | SSE | WebSocket |
|---|---|---|
| 方向 | 单向 server→client | 双向 |
| FastAPI 支持 | **原生**（0.135.0 起有 `fastapi.sse.EventSourceResponse`） | 原生 |
| 浏览器重连 | 原生自动重连 + `Last-Event-ID` | 需自实现 |
| **跨副本** | **天然**：每个副本都能从同一个 DB 读权威状态 | **需要 pub/sub 扇出**（上游用 Redis） |
| 代理配置 | 一般无需改 | 常需改（idle timeout / Upgrade 头） |
| 鉴权 | 普通 header 即可（`fetch` + `ReadableStream`）；`EventSource` 不支持自定义 header | 原生 `WebSocket` 同样不支持 header——上游只能用 `?api_key=` query，**源码自陈会被 access log 记录** |

**选 SSE 的理由**：

1. 解析进度是**纯单向**语义；
2. FastAPI 已原生支持，无新依赖（与 ADR-004 的 Python+FastAPI 一致）；
3. SSE 不需要跨副本 pub/sub——**ADR-006 已定「任务状态的权威存储始终是 DB」**，SSE 端点每轮从 DB 读即可，**不引入 broker**；
4. 与轮询端点**共用同一个状态 schema**——客户端一份类型。

**上游 WS 循环里最值钱的一句**（源码注释原文）：

> "Refresh from the orchestrator each iteration so the client always sees current state — and the socket is closed on completion — **even if the real-time pub/sub push was missed**."

**push 只是优化，正确性来自每轮重读权威状态。**

配套：上游有 `GET /v1/capabilities`（无需 API key），含 `FeatureCapabilities{api_key_required, artifact_storage, callbacks, websocket}`。Pumice 应有对应的一个 `features.sse: bool`。

### 6.5 产物引用形状

上游：

```python
class ArtifactRef(BaseModel):
    artifact_type: Literal["json","html","markdown","text","chunks",...]
    mime_type: str
    uri: AnyUrl
    url_expires_at: datetime | None = None
```

`DocumentArtifactItem` 是**每个文档一组产物**（`artifacts: list[ArtifactRef]`）。

**Pumice ADR-012 现形状**是单引用 `{location, bytes, expiresAt}`——**表达不了一次解析的多个产物**。一次解析要出 markdown、html、json、**页面图（bbox 叠加的原图）**、chunks、confidence 报告。

**建议**：把引用对象改成 `ArtifactRef` 形状并允许列表。这直接决定「bbox 叠加界面能不能拿到页面图」——页面图必须是与解析 JSON 同批产出的独立 artifact。

### 6.6 pdf.js 注解层标准做法（Apache-2.0）

[`web/annotation_layer_builder.css`](https://github.com/mozilla/pdf.js/blob/master/web/annotation_layer_builder.css) 的四条硬规则：

```css
.annotationLayer            { pointer-events: none; }   /* ① 整层不接收指针 */
.annotationLayer .annotationContent { pointer-events: none; }  /* ② 内容层也不接收 */
.annotationLayer section    { pointer-events: auto; }    /* ③ 每个元素才恢复交互 */
.annotationLayer .textLayer.selecting ~ & section { pointer-events: none; }  /* ④ 选择态禁用 */
```

**这套规则正是 bbox 叠加层需要的**：矩形不能挡住用户滚轮与文本选择，但矩形本身要能被 hover/click。

**文本层缩放补偿**（最易忽略的坑）：

```css
.textLayer {
  --layer-zoom: var(--total-scale-factor, 1);
  --text-layer-screen-px: calc(1px / var(--layer-zoom));
  zoom: var(--layer-zoom);
}
.highlight { --highlight-radius: calc(4 * var(--text-layer-screen-px)); }
```

边框/圆角随缩放**反向补偿**，保证屏幕上始终是 4 物理像素。

**旋转**：`data-main-rotation` 属性挂在层容器上，`.norotate` 元素反向旋转保持水平——画 bbox 支持旋转页时必须处理。

**Viewport 换算 API**：`viewport.clone({ dontFlip: true })` 避免 Y 轴翻转。

---

## 七、许可证风险表

| 组件 | 许可 | 取证 | Pumice 处置 |
|---|---|---|---|
| `docling-project/docling-serve` | **MIT** | GitHub API `spdx_id: MIT` | 可抄代码/设计 |
| `docling-project/docling-ts`（docling-components / docling-client） | **MIT** | LICENSE 原文 | 可抄代码/设计 |
| `docling-project/docling-core` / `docling-jobkit` / `docling` | **MIT** | LICENSE 原文 | 可抄代码/设计 |
| FastAPI（含 `fastapi.sse`） | MIT | 官方仓库 | 可用（0.135.0+ 有 SSE） |
| `opendatalab/OmniDocBench` | **Apache-2.0** | LICENSE 原文 | 可抄 TEDS 算法（须带 NOTICE） |
| `opendataloader-project/opendataloader-pdf` | **Apache-2.0** | README badge + LICENSE | 可抄「Annotated PDF」形态（**Java+需 JVM，不进默认栈**） |
| `infiniflow/ragflow` | **Apache-2.0** | GitHub API | 可抄代码；但 Go 版与 Pumice 技术栈不同，只抄契约 |
| `mozilla/pdf.js` | **Apache-2.0** | LICENSE 原文 | 可用 |
| `datalab-to/marker` | 代码 Apache-2.0，**整体 GPL-3.0** | OpenDataLoader 基准表标注 | **不抄代码**（GPL）；权重另受 RAIL-M 约束 |
| `agentcooper/react-pdf-highlighter` | MIT | GitHub API | **最后 push 2024-11-22，已两年未更新**——采用需自维护或换 pdf.js 原生 |
| `opendatalab/MinerU` | Apache-2.0 + 3 项附加条款 | LICENSE.md 原文 | 代码可作可选插件；**权重 AGPL-3.0 不得进分发物**；在线服务须履行署名义务 |
| **Redis（≥8.0）** | **AGPLv3 / RSALv2 / SSPLv1 三重许可** | redis.io/blog/agplv3 | **风险**：私有化交付带 Redis = 带 AGPL 组件。ADR-006 已定 DB 队列为默认——**保持这个决定** |

---

## 八、明确的「不要抄这个」清单

| # | 不要抄 | 为什么 |
|---|---|---|
| 1 | **不要把 DoclingDocument 当 Pumice 的线上 wire format** | 上游自己就在做版本投影（`Task.target_document_version` 注释写明 "JSON files written to targets are **down-projected**"）。Pumice ADR-003 已定自建 schema——**不要为了可视化回头换 schema**，可视化只需要 bbox，Pumice 的 `BBox` 已经够用 |
| 2 | **不要抄 WebSocket 作为首选推送** | 上游 WS 依赖 Redis pub/sub 跨副本扇出，且鉴权只能用 `?api_key=` query（会被 access log 记录）。Pumice 无 broker、语义单向 → SSE 够用且无此包袱 |
| 3 | **不要抄 Redis/RQ 作为默认队列** | Redis 8 是 AGPLv3 三重许可，私有化交付是负担。ADR-006 已定 DB 默认 + `TaskQueue` 可插拔，**这个决定不该被上游实现倒逼** |
| 4 | **不要在客户界面显示 TEDS 或任何需要 gold 的准确率** | TEDS 需要 ground truth HTML，线上没有 gold。要么把基准跑在生产路径上，要么是在骗客户。**界面只显示结构健康度（乱码率/连续性/降级/耗时），用四档等级不用原始分数** |
| 5 | **不要抄 `single_use_results=true` 的默认** | 「结果只可取一次 + 300 秒后删」对客户可见产品是事故：切页面回来结果没了。应改 TTL 可配 + 默认更长，并显式返回 `expiresAt` |
| 6 | **不要把 MinerU 的代码/权重拉进 Pumice 分发物** | 权重 AGPL-3.0；代码侧还有「在线服务须署名 + 未合规自动终止」。但**可以照抄 MinerU 的 bbox 契约** |
| 7 | **不要抄 Marker 的 `DebugProcessor` 作为可视化方案** | 它是 CLI 离线出图，没有服务端契约、没有 API、没有逐页状态。且整体 GPL-3.0 + 权重 RAIL-M 双重风险 |
| 8 | **不要抄 `react-pdf-highlighter`** | 已两年未更新（2024-11-22）。自研或用 pdf.js 原生 API |
| 9 | **不要抄「解析产物 HTML 在同源 iframe 里渲染」** | 上游用 `sandbox=""` 是对的——照抄，别为了方便去掉 sandbox |
| 10 | **不要为了可视化引入 Docling 运行时** | Pumice 已决定不引入 Docling（UG-11 关闭）。可视化需要的只是 bbox + 页面图，**两者 Pumice 已能产出**（pdf-inspector 出归一化 bbox；MinerU 的 middle_json 有 bbox 但目前被丢弃）。引入 Docling 换渲染器是本末倒置 |

---

## 九、三条最该先做的动作（按投入产出排序）

1. **让 MinerU 的 bbox 进 Pumice**——上游已经在给 bbox，`src/pumice/plugins/mineru.py` 目前整个丢弃。纯读取工作，无新依赖、无许可问题。**这是「结果↔原文对照」最短的路径。**
2. **把 `quality.py` 从「整文档」拆到「每页」**——`_page_lines()` 已按页分组、`detect_continuity_breaks()` 已拿到页序，只差把页号带进结果并逐页算乱码率。**这是「每页质量」最短的路径。**
3. **按 `ArtifactRef` 形状重定义 ADR-012 的引用对象并允许列表**——页面图必须是与解析 JSON 同批产出的独立 artifact，否则前端拿不到原图、bbox 叠加无从谈起。

---

## 十、Pumice 现状对照总结

| 维度 | Pumice 现状 | 上游先例 | 差距 |
|---|---|---|---|
| 块坐标 | `BBox` 0..1 归一化已有；**只有 pdf-inspector 与 office_pptx 真填** | Docling `BoundingBox` + `normalBbox` | **所有插件都要填 bbox** |
| 逐页引擎记录 | `engine__pages` = `{页号: 插件名}` 已有 | RAGFlow `pageResult` | 缺「每档产出 + 为何降级」 |
| 质量指标 | `quality.py` 有整文档 `garble_ratio` + 连续性断裂 | Docling `PageConfidenceScores` + 四档等级 | **需拆到逐页 + 加等级** |
| 页面图产出 | 无 | Docling `PageItem.image` / Marker `page_info` | **需新增页面渲染产物** |
| 产物引用 | ADR-012 单引用 `{location,bytes,expiresAt}` | Docling `ArtifactRef` 列表 | **形状要改** |
| 任务状态 | ADR-006 五态；`JobResponse` 完整 | Docling `TaskStatusResponse` + `task_position` + `task_meta` | 缺队列位与批量计数 |
| 失败分类 | `Diagnostics` 只有 degraded/truncated/warnings/empty | Docling `PublicFailureInfo{category,phase,retryable}` | **缺失败分类通道** |
| 进度推送 | 无 | Docling WS / SSE | **需选 SSE** |
| 逐页进度 | 无 | **上游也没有**（只有文档级） | **Pumice 差异化点** |
