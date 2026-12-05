# ADR-003: 统一输出 schema 的定义与版本化策略

- 状态：提议
- 日期：2026-12-05
- 决策者：待定（架构组）

## 背景

Pumice 不是从零设计 schema：`file-parser-api → synapse/loom` 已存在跨 Python/Rust 的事实契约 `ParsedFileMetadata`（Python 侧 210+ 平铺可选字段、Rust 侧 254 个 `pub` 字段，两边字段名一一对应，09 §一），但**全仓没有 `schema_version`**（09 §一/§六）。约束如下：

1. **下游硬依赖坐标与页码语义**：归一化 0.0~1.0、`page_number` 0-based、`page_label` 1-based 字符串，写死在 synapse `src/index/parsed_file.rs` 的 `Position` 注释里（09 §二）。改语义直接打断下游渲染与引用定位。
2. **消费面极窄**：chunk 阶段实际只读约 28 个字段（09 §四），全仓约 20 个（09 §三）；其余约 220 个字段每次解析都要填充、序列化、传输、反序列化然后丢掉。`extra` 被引用 149 次，是最高频扩展面（09 §四）。
3. **坐标口径是跨引擎最大雷**（X11，02 §结论2）：Docling `l,t,r,b`+`coord_origin`、content_list v1 0..1000 整数、pdfplumber 绝对点值、既有契约 0..1 左上原点并存。
4. **业界没有统一 schema**，只有三层碎片（02 §结论1）；版本化两极：Docling 有 `check_version_is_compatible` 兼容窗口与显式变更史，DocVortex `from_dict` 不匹配直接 raise、拒绝静默迁移，file-parser-api 无版本（02 §结论9）。
5. **表格三形式不可互转保真**，HTML（rowspan/colspan）是唯一无损中间格式，Markdown 管道表丢合并单元格（04 结论3、§2.1）。
6. **schema 应以「下游真实消费」定，不以「解析器能产出什么」定**（X12，02 §结论7、09 §字段消费画像）。
7. **既有 HTTP 调用面无路径版本号**：端点只有 4 个、无 `/v1` 前缀（09 §十 10.5），所以数据形状版本不能搭路径版本的便车，必须有自己的载体。
8. **响应体体积有真实风险**：下游已因响应体无限缓冲耗尽内存加了 `max_response_size_bytes` 两段式防护（09 §十 10.3）——220 个无用字段直接放大每次响应的字节数。

硬性要求来自 [NFR-CMP-1..5](../non-functional-requirements.md)（`schema_version`、契约先行、破坏性变更流程、字段删除视为破坏性、诊断结构化）与 NFR-API-1。要回答的问题：对外输出什么形状、怎么版本化、既有约 250 字段怎么办、坐标与表格口径锁哪套。

## 备选方案

### 方案 A：完整复刻既有 250 字段形状（09 §九 A）

- **做法**：Pumice 输出与 `ParsedFileMetadata` 逐字段对齐的平铺形状，不引入版本协商机制（09 §九记为「无版本号」）。
- **优点**：下游零改动；生产者侧行为与既有完全一致，迁移测试最少。
- **缺点**：把历史包袱带进新产品；无版本号，字段改名或改语义时下游只能靠「字段存在则用」碰运气（09 §六）；每次解析要填约 230 个下游不读的字段。
- **代价**：永久支付填充/序列化/传输/反序列化成本；NFR-CMP-1 无法满足（硬需求）；违反 X12。

### 方案 B：只输出下游消费的约 20 个字段（09 §九 B）

- **做法**：按 09 §三的引用计数裁剪，只保留约 20 个字段，无扩展面。
- **优点**：最简；直接落实 X12；单响应体积最小。
- **缺点**：09 §八 Q1 要求确认清单是否完整（`storage/`、`mcp/` 等未统计），00-index §五.4 明确该清单是抽样统计；`extra`（149 次）被裁掉等于拆掉扩展面；无 `schema_version` 承载物则违反 NFR-CMP-1。
- **代价**：一旦存在未统计到的消费点，缺字段表现为静默的 serde default 而非报错，错误潜伏到生产才暴露；返工成本落在下游。

### 方案 C：核心 + 扩展命名空间 + `schema_version`，并提供兼容模式输出既有形状（09 §九 C）——选定

- **做法**：自建 Pumice Core Schema 为唯一对外格式定义——核心字段（跨格式共有且下游真读）+ `extra` 受控扩展命名空间 + 顶层 `schema_version` 必填（semver）；同时提供兼容模式，按既有形状输出，供未迁移的下游使用。
- **优点**：兼顾兼容与前瞻；既有字段语义与坐标口径一个不改，下游可零改动接入；字段面可增量收敛；版本化承载物齐备，NFR-CMP-1..4 可测。
- **缺点**：需要两套序列化路径；兼容模式本身要维护（09 §九 C 原文）。
- **代价**：见「后果·负面」，不因选定而消失。

### 方案 D：直接采用 DoclingDocument 等外部标准（09 §九 D，D2）

- **做法**：以 DoclingDocument（或 DocVortex middle）作对外 wire format，引擎 IR 直通。
- **优点**：生态现成；表达力最强（prov+charspan+表格网格+版本迁移）；Docling 的版本化机制可直接白拿（02 §4.1）。
- **缺点**：与既有 synapse/loom 契约完全不兼容，迁移成本全部落到下游；round-trip 会丢 confidence、MinerU `anchor/continues_prev`、content_list 0..1000 整数框（02 §结论8/§4.1）；`extra="allow"` 的 `namespace__field` 策略与既有主动丢弃 extras 的行为冲突；把 docling-core 的版本节奏绑进公共契约。
- **代价**：私有化环境要额外锁定 docling-core 版本；下游改代码才能接上，违背「不改一行代码」目标。

### 方案 E：什么都不做 / 维持现状

- **做法**：不为 Pumice 定义新 schema，直接沿用 file-parser-api 的生产行为——无 `schema_version`、`extra_fields_policy` 死字段、validator 丢弃 extras（09 §五/§六）。
- **优点**：零设计成本、零迁移成本。
- **缺点**：NFR-CMP-1 是硬需求（P0 不满足则不发布），本方案直接不可发布；09 §六列出的四项缺失（版本号、弃用信号、语义协商、失败原因结构化）全部保留；字段漂移对下游是静默风险。
- **代价**：与 A 的区别是 A 主动复刻、E 根本不做设计，输出面随引擎实现漂移；每次引擎升级都可能悄悄改掉一个下游依赖的字段。

**排除理由**：A 复刻包袱且无版本机制，违反 NFR-CMP-1 与 X12；B 基于抽样统计裁剪、拆掉 `extra` 扩展面，风险不可控；D 把迁移成本推给下游且与既有契约不兼容；E 违反硬需求 NFR-CMP-1。选 C。

## 决策

选**方案 C**：自建 Pumice Core Schema 为唯一对外格式——核心 + 扩展命名空间 + 顶层 `schema_version` 必填（semver）；既有字段语义与坐标口径一个不改；字段删除须等 09 §八 消费清单确认；表格主形式 HTML。理由：只有 C 同时满足「下游零改动可接」（09 §七硬约束）、「版本化可测」（NFR-CMP-1）、「字段面按真实消费收敛」（X12）三条，而 A/B/D/E 各缺一条。

### 1. 核心 schema 字段构成

下表合并 09 §三（全仓引用计数）、09 §四（chunk 阶段引用计数）与 02 §5.1（骨架）。「兼容面」= 沿用既有字段名与语义，禁止改；「新增」= Pumice 新增，每条须过 RAG 价值门禁——必须能说清对 citation / 过滤 / 排序 / 质量门禁四者之一的价值（02 §三原则），否则不进 schema。

| 字段 | 口径 / 语义 | 下游引用（09 §三 / §四） | 分类 | 依据 |
|---|---|---|---|---|
| `content` | 主文本，全局字符串 | — | 兼容面 | 02 §5.1；08 C9 |
| `file_type` / `mime_type` | 类型判别 | 79 / 40；chunk 44 / 34 | 兼容面 | 09 §三/§四 |
| `file_name` | 来源文件名 | 21 | 兼容面 | 09 §三 |
| `page_number` | 0-based 物理页 | 156；chunk 65 | 兼容面 | 09 §二/§四；X11 |
| `page_label` / `page_label_tag` | 1-based 字符串 + 语义标签 | 60；chunk 49 | 兼容面 | 09 §二/§四 |
| `coordinates` / `x,y,width,height` | 0..1 左上原点归一化 | chunk 62 / 各 29 | 兼容面 | 09 §二/§四；08 C8 |
| `inpage_index` | 页内单调序 | 38；chunk 27 | 兼容面 | 09 §三/§四 |
| `reading_order` | 0-based 全文单调序 | 未计数 | 兼容面 | 02 §结论3/§5.1 |
| `heading_level` | 标题层级 | 24；chunk 13 | 兼容面 | 09 §三/§四；X9 |
| `content_origin` | body/title/list/table/header/footer/footnote | 28 | 兼容面 | 09 §三；02 §结论5 |
| `paragraph_index` / `paragraph_kind` / `paragraph_style` | 段落类型 | 未计数 | 兼容面 | 09 §三 |
| `caption` / `original_caption` | 内容锚点 | 69；chunk 31 / 9 | 兼容面 | 09 §三/§四 |
| `image_index` | 图片锚点 | 8 | 兼容面 | 09 §三 |
| `source_quality` | high/medium/low/synthetic/unknown | 20；chunk 11 | 兼容面 | 09 §三/§四；02 §结论6 |
| `truncated` / `truncate_reason(s)` | 截断诚实上报 | chunk 13 / 13 | 兼容面 | 09 §四 |
| `engine_warnings` | 引擎告警 | chunk 13 | 兼容面 | 09 §四 |
| `text_length` | 正文长度 | 16；chunk 10 | 兼容面 | 09 §三/§四 |
| `symbol_ratio` / `ascii_ratio` / `ocr_noise_score` / `line_fragmentation` / `layout_fragment_score` / `image_text_source` / `visual_area_ratio` | 噪声启发式质量信号 | chunk 各 6~9 | 兼容面 | 09 §四 |
| `row_start` / `row_end` / `table_formulas` / `table_sheet_*` / `table_cell_*` / `table_uses_synthetic_header` | 表格行列边界与表结构 | row_start/end chunk 各 13；其余 4~7 | 兼容面 | 09 §三/§四 |
| `char_start` / `char_end` / `char_basis` / `char_basis_length` / `char_basis_sha256` | UTF-16 码元半开区间 + 基底凭据 | 未计数 | 兼容面 | 02 §1.8/§5.1 |
| `char_bbox` / `char_segments` | 块级 / 逐段高亮锚 | 未计数 | 兼容面 | 02 §1.8/§5.1 |
| `engine_name` | 引擎标识（与降级标明配套） | 未计数 | 兼容面 | 02 §5.1；NFR-AVL-2 |
| `extra` | 受控扩展字典 | **149** | 兼容面 | 09 §四 |
| `schema_version` | 顶层 semver，**必填** | — | 新增 | NFR-CMP-1；02 §4.4 |
| `diagnostics` | 降级/截断/告警/空结果统一出口，不再散落平铺字段 | — | 新增 | NFR-CMP-5；09 §六 |
| `source_producer` | 引擎名 + 版本（name/version） | — | 新增 | 02 §5.1；DocVortex Producer |
| `confidence` | 0..1，优先引擎级而非逐块 | — | 新增 | 08 C6；02 §结论6 |
| 句级 locate 结果形状 | UTF-16 半开 + 基底凭据 + 四失败语义 | — | 新增 | 02 §4.5/§结论10 |

字段表规模：兼容面 23 行（约 50 个具体字段名，含 `table_sheet_*`、`table_cell_*` 两组通配）+ 新增 5 行。09 §三/§四 中未标计数的一律不猜数字。

### 2. 兼容面与删除门禁（写死，不许含糊）

前提事实：synapse 侧大量 `#[serde(default)]` 且接受未知字段，Pydantic 生产者 `extra="allow"`（09 §一）——**「少输出字段」不必然破坏下游，真正破坏的是改语义、改类型**（09 §七硬约束1）。但「不破坏」必须被证明，不能假设。三档门禁：

- **Tier 1 —— 现在就不输出（无需等清单）**：Pumice 第一版不复刻文档属性族与引擎内省族——`docx_*` / `xlsx_*` / `ppt_*` 文档属性、`pdf_encrypt_*`、`xmp_*`、`md_*`、`pdf_mineru_*`（09 §三明确「synapse 不消费」或零引用）。理由：这些是 Pumice 从未承诺过的产出，属于「不产出」而非「删除」；02 §三已把 `docx_*`/`xlsx_*`/`xmp_*` 族判为「装饰/负担」。**前置条件：必须先过 §7 的契约测试**（synapse 真实反序列化代码对 Tier 1 收敛后的样本全绿），测试没跑过不许宣布 Tier 1 生效。若下游 owner 反证有消费点，该字段降回 Tier 2。
- **Tier 2 —— 现在仍输出，等消费清单确认后才停填**：09 §三中引用计数 ≤ 8 的字段（`image_index` 8、`table_formulas` 7、`table_sheet_group_id` 6、`table_sheet_total` / `table_sheet_index` 4/4、`table_cell_types` / `table_cell_number_formats` 4/4）。停填的三个前置条件，缺一不可：
  1. synapse / loom owner 对 09 §八 Q1、Q3 给出书面确认（含 `storage/`、`mcp/` 等未统计目录）；
  2. 用 synapse 真实反序列化代码（`src/index/parsed_file.rs`）跑契约测试，对停填后样本全绿；
  3. 按 NFR-CMP-3 走「标 deprecated → 保留 ≥ 1 个次版本 → sunset」，兼容模式窗口内仍可按请求填充。
  停填的字段在 schema 中保留字段名并标 deprecated，JSON 中不再出现（serde default 兜底），**停填 ≠ 删字段名**（NFR-CMP-4：字段删除是破坏性变更）。
- **Tier 3 —— 永不改语义**：09 §七 硬约束 1–3 指名的坐标与页码字段（`x/y/width/height` 0..1、`page_number` 0-based、`page_label` 1-based）及其类型。要动它们 = major 升级 + 新端点或显式协商（NFR-CMP-1），实际等于关闭兼容模式，须架构组重新裁决。

### 3. 版本化策略

1. **顶层 `ParsedFile.schema_version` 必填**（与 `content` 同级，02 §4.3 骨架），semver 格式，首版 `1.0.0`。放 body 顶层而不是搭路径版本——既有契约无 `/v1`（09 §十 10.5），且 08 C14 的 `api-version` / path `/v1` 是 **API 版本**（归 ADR-011），与数据形状版本正交：同一 `/v1` 端点可返回 schema 1.x 的多个 minor。
2. **semver 语义**：major = 改语义 / 删字段 / 改坐标或页码口径（破坏性）；minor = 只增可选字段、带默认值（NFR-CMP-4）；patch = 文档与描述修正，不改 wire 形状。
3. **兼容窗口**：读方（synapse/loom）检查 major 必须相等、文档 minor ≤ 自己支持的 minor，否则拒绝——学 Docling `check_version_is_compatible`（02 §1.1/§结论9）。**改了什么**：Docling 兼容时会把文档 rewrite 为 `CURRENT_VERSION`，Pumice 读方**不做 rewrite**，只校验不改写，因为 rewrite 就是一种静默迁移。
4. **不兼容必须显式失败**：旧 major 不读，返回结构化错误并要求重解析，禁止静默降级解析——学 DocVortex `from_dict` 不匹配直接 raise（02 §结论9/§4.4），呼应 NFR-CMP-1「主版本变更须走新端点或显式协商」与 08 C10 结构化错误体。
5. **变更史**：与 schema 定义同处的常量/`docs/schema-changelog`，逐版本记变更条目——学 Docling `SCHEMA_VERSION_HISTORY`（02 §1.1），不学 file-parser-api 的无版本。
6. **学什么、不学什么**：学 Docling 的「显式历史 + 兼容窗口」、学 DocVortex 的「wire identity 必填 + 拒绝静默迁移」；不学 file-parser-api 的无版本（09 §六头号缺失）；不学 Docling 的读方 rewrite（那是静默迁移的温和形式）；不学 DocVortex 的「Literal 单版本、无窗口」——我们有未迁移的存量下游，必须有窗口。
7. **读方如何检查**：在反序列化入口加一个兼容检查函数（major 不等 / minor 超窗 → 显式错误）。在 09 §八 Q2 确认下游愿意接受原生 schema 之前，读方检查是**建议项**，兼容模式仍是唯一被下游实际使用的路径。

### 4. 坐标与页码口径

- **唯一口径**：0..1 归一化、左上原点（09 §二、X11）。所有引擎在适配层换算到这一套，不在 wire 上暴露引擎原生坐标（02 §结论2）。校验拒绝越界（`0 ≤ x0 < x1 ≤ 1`、`0 ≤ y0 < y1 ≤ 1`，学 DocVortex 严格 bbox 校验，02 §1.3）。
- **双轨页码保留**：`page_number` 0-based 整数（程序用：chunk 引用、跨页定位，chunk 阶段引用 65 次）；`page_label` 1-based 字符串（人读：目录、页码显示，引用 49 次）。两者都是 09 §七 硬约束，一个不改。
- **与商业 API 1-based（08 C7）的差异处理**：**对内对外同一口径**——不为迁就商业惯例改字段语义，改了就打断 synapse（09 §七硬约束2）。区分靠字段名而不是靠双份口径：对外文档明确「C7 语义的页码对应 `page_label`」；客户 SDK 若需要 1-based 整数，由 SDK 层做 `+1` 换算，**不在 wire schema 里新增第三个页码字段**（避免三轨并存）。08 C8 要求的「至少一套 0..1 归一化坐标」由 `x/y/width/height` 满足。

### 5. 表格输出主形式

- **主形式 = HTML**（`<table>` + rowspan/colspan 或等价 `data-rs`/`data-cs`）：唯一无损形式（04 结论3/§2.1 保真度矩阵——MD→HTML 不可逆，缺 colspan 信息，Docling #1613）。
- **不选 Markdown 作主形式**：管道表丢合并单元格、不支持嵌套表，是合并表头类问题的下游放大器（04 §二）；**不选 LaTeX**：只适合科研表，业务表/无规则表不适用（04 §二）。
- **Markdown 派生视图：给，但是派生不是真源**——由 HTML 确定性降级生成，可开关（04 §二 RAG 实务建议「HTML→行组→Markdown/纯文本」双表示）；禁止反向把 Markdown 当源再转 HTML。
- **开放项（D3）**：下游 chunker 实际消费 HTML 还是 Markdown 尚未确认（00-index D3；09 未记录既有契约中表格正文的形式字段）。处理：主形式定 HTML，兼容模式下表格相关既有字段（§1 表格行）照填；与 synapse owner 对齐后再定派生视图是否默认开启。对齐前不把派生视图写进必填契约。

### 6. 扩展字段策略

- `extra` 字典保留且语义不变（下游引用 149 次，09 §四）。
- **白名单前缀**：`pumice__*`（Pumice 派生字段）、`engine__*`（引擎原生字段）——学 Docling `namespace__field`（02 §4.4/§5.1）。
- **未知键丢弃并 warning**：顶层与 `extra` 内不匹配白名单的键一律丢弃 + 结构化 warning，不进主路径（02 §4.4/§5.2 第 6 条；02 §1.8 记载既有 validator 即是此行为）。
- **把死字段 `extra_fields_policy` 真正接上**（09 §五：生产者 `app/models/parsed_file.py:552` 与 synapse 侧都声明了 `ignore` / `warn` / `forbid`，但全仓无一处赋值或校验）。Pumice 实现该字段并默认 `warn`；`forbid` 供 CI 契约测试收紧；`ignore` 供吞噪场景。这是给 `extra="allow"` 装上设计时就想装的阀门。

### 7. 契约测试

- **基准 = 下游真实反序列化代码**：把 synapse `src/index/parsed_file.rs` 的 `ParsedFileMetadata` 反序列化逻辑抽成测试夹具（独立 crate 或 `#[path]` 引入），对 Pumice 产出的样本 JSON 做回归——**字段缺失或类型变化即失败**。loom 侧同样跑。
- **两类样本各一套**：兼容模式样本（既有形状，断言「下游不改一行代码就能接上」——09 §七.5）+ 核心 schema 样本（宽松路径，断言未知键被丢弃且不报错）。
- **Tier 1 收敛、Tier 2 停填、任何字段类型调整，全部以该夹具全绿为放行条件**（§2 三档门禁的共同前置）。
- 与 OpenAPI 3.1 契约校验（NFR-CMP-2）并行：契约管形状声明，夹具管下游真实可读。

### 8. 与其他 ADR 的边界

- 调用方如何选择兼容模式 vs 核心模式（请求参数 / Accept 头）、路径版本 `/v1`、幂等键与排障 ID：归 ADR-011（08 C14/C17）。
- 响应体内联 vs 外置对象存储、分页取回：归 ADR-012（08 C18）。本 ADR 只保证字段面收敛以缩小内联体积，上限数值本身不在此定。
- 结果落库后的读回路径：仍按本 ADR §3 的顶层 `schema_version` 校验，存储层不得绕过。
- 本 ADR 定义的是数据形状版本，与 API 版本正交：两者独立演进，互不代替（08 C14）。

## 后果

### 正面

- 下游零改动可接：兼容模式形状 + 契约测试是「不改一行代码」的可执行兑现（09 §七.5）。
- 字段面从约 250 收敛到核心约 60 个具名字段 + 受控扩展，砍掉每次解析约 220 个字段的填充/序列化/传输/反序列化负担（09 §三），同时缩小单响应体积，配合下游已有的 `max_response_size_bytes` 防护（09 §十 10.3）与 ADR-012 的上限/外置。
- 版本化有承载物：NFR-CMP-1..4 从口号变成可断言的测试项；字段漂移不再靠「存在则用」碰运气。
- 坐标与页码口径冻结，X11 的跨引擎雷被锁在适配层内。
- 表格 HTML 主形式保住合并单元格，Markdown 只作派生视图，杜绝 MD→HTML 不可逆回退。

### 负面 / 代价

- **两套序列化路径的维护成本**：兼容模式与核心模式并存，每个字段改动要在两条路径上各自验证，测试矩阵接近翻倍。这是 C 方案的固有成本（09 §九 C 缺点原文），不是可以靠文档消掉的。
- **兼容模式自身会成为历史包袱**：一旦有下游按它接入，它就获得与主 schema 同等的冻结压力——250 字段的包袱以「兼容视图」的形式续命，且 sunset 时间取决于别人。
- **字段删除门禁依赖外部依赖**：Tier 2 停填取决于 synapse/loom owner 是否及时答复 09 §八 三个问题。owner 不配合，停填无限期搁置，Pumice 持续为不读的字段付费；这是本 ADR 唯一完全不受自己控制的推进条件。
- **semver 承诺一旦做出就是对外承诺，难以收回**：major 升级要走新端点或显式协商（NFR-CMP-1），私有化客户会锁版本——一旦交付，改坐标或页码口径这类 major 级事实在合同生命周期内不可行。规则写起来容易，执行是终身负担。
- **Tier 1 的判断建立在抽样统计上**：00-index §五.4 自认「约 28 字段」来自 synapse 全仓引用计数，chunk 路径实际读取点未逐行确认。若存在未统计到的消费点，缺字段表现为静默 default 而非报错，缺陷可能潜伏到客户生产环境才暴露。
- **RAG 价值门禁是有意的摩擦**：新增字段每次都要评审证明其 citation/过滤/排序/质量门禁价值，字段新增速度会慢于「随手加一个」的基线做法。

### 需要后续处理

1. **09 §八 三个开放问题（如实为开放项，未解决）**：Q1 消费字段清单是否就是 §三统计（含 `storage/`、`mcp/`）；Q2 下游是否愿意接受原生 schema 及迁移路径/双写窗口；Q3 不消费字段能否停填、是否影响工作区外消费方。三条是 Tier 2 停填与兼容模式 sunset 的阻塞项。
2. **D3**：与 synapse owner 对齐 chunker 消费表格 HTML 还是 Markdown，再定派生视图默认值。
3. **D5**：本 ADR 已定双轨保留；ADR-011 在 API 文档与 SDK 层确认对外表述（`page_label` 对齐 C7）。
4. `extra_fields_policy` 三态接线实现与默认值 `warn` 的落地。
5. 契约测试夹具搭建（抽 synapse 反序列化代码入 CI）。
6. `docs/schema-changelog` 落位与首版 `1.0.0` 定稿。
7. metadata 内是否冗余写一份 `schema_version`（02 §5.1 标为可选）：首版不写，避免双写漂移。

## 验收

对应 [../non-functional-requirements.md](../non-functional-requirements.md) 与本 ADR 的可执行验证：

| 验收项 | NFR / 依据 | 验证手段 |
|---|---|---|
| 每个响应顶层有 `schema_version`（semver） | NFR-CMP-1 | 单测断言存在且匹配 semver pattern；缺失即失败 |
| major 变更必须换端点或显式协商 | NFR-CMP-1 | 契约 diff 门禁：判定为 major 的改动在未换端点/未开协商标记时 CI 阻断 |
| OpenAPI 3.1 先行，实现由契约校验 | NFR-CMP-2、NFR-API-1 | CI 用契约校验实际响应样本，实现与契约漂移即失败 |
| 破坏性变更走 deprecated → ≥1 次版本 → sunset | NFR-CMP-3 | 对标 deprecated 的字段断言 `Deprecation` 头与 sunset 日期的流程测试 |
| 字段新增为可选带默认；删除/改语义判破坏性 | NFR-CMP-4 | schema diff 工具分类：新增可选 → minor 放行；删除/改语义 → major 阻断 |
| 警告/截断/降级结构化暴露 | NFR-CMP-5 | 构造降级/截断/空结果样本，断言 `diagnostics` 非空可解析（联动 NFR-AVL-2、NFR-AVL-5、NFR-OBS-7） |
| **下游不改一行代码能接上** | 09 §七.5 | **把 synapse `src/index/parsed_file.rs` 反序列化代码抽成测试夹具，对 Pumice 兼容模式样本回归——字段缺失或类型变化即失败**；loom 同跑 |
| Tier 1 / Tier 2 字段动作安全 | 本 ADR §2 | 同一夹具对收敛后样本全绿才放行停填；owner 书面确认归档 |
| 坐标 0..1 左上、页码双轨 | 09 §二、X11、08 C7/C8 | fixture 断言全部 bbox ∈ [0,1] 且 x1>x0、y1>y0；`page_number` 0-based 与 `page_label` 1-based 成对断言；引擎适配层换算单测 |
| 表格 HTML 主形式无损 | 04 §2.1、D3 | 含 rowspan/colspan 的 fixture 断言 HTML 保留合并信息；Markdown 派生可从 HTML 生成；CI 中不存在 MD→HTML 真源路径 |
| `extra_fields_policy` 生效 | 09 §五 | `ignore`/`warn`/`forbid` 三态各一个测试；`forbid` 下未知键必须报错 |
| 未知键不污染主路径 | 02 §4.4 | 注入未知键样本，断言被丢弃且产生结构化 warning，下游夹具反序列化不失败 |
| 版本变更史可追溯 | 02 §结论9（学 `SCHEMA_VERSION_HISTORY`） | `docs/schema-changelog` 存在且每个已发布 `schema_version` 有对应条目；首版定稿 `1.0.0` |
| 读方兼容检查存在 | 本 ADR §3 第 3/4 条 | 构造 major 不等与 minor 超窗两份样本，断言读方显式报错而非静默解析 |
