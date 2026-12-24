# ADR-003: 统一输出 schema 的定义与版本化策略

- 状态：提议
- 日期：2026-12-05
- 决策者：待定（架构组）

## 背景

Pumice 是全新服务，不承接任何既有系统的输出形状与消费约束。它要回答的问题不是「怎么让老下游零改动接上」，而是「一份从零设计的、跨格式通用、能被任意企业或个人应用接入的解析结果契约」。

`file-parser-api → synapse/loom` 的 `ParsedFileMetadata`（Python 侧 210+ 平铺可选字段、Rust 侧 254 个 `pub` 字段，两边字段名一一对应，09 §一）在本 ADR 里只作**反面参照**与**口径参照**，不作兼容义务。它暴露的问题都是真问题，但答案不必是「照抄」或「兼容」：

1. **平铺字段面必然膨胀**：全仓约 20 个字段真被读，其余约 220 个每次解析都要填充、序列化、传输、反序列化然后丢掉。`extra` 被引用 149 次，是最高频扩展面（09 §三/§四）。新服务没有理由复制这个形状。
2. **坐标口径跨引擎不统一是最大雷**（X11，02 §结论2）：Docling `l,t,r,b`+`coord_origin`、content_list v1 0..1000 整数、pdfplumber 绝对点值并存。契约必须挑一套，换算全部关在适配层内。
3. **业界没有统一 schema**，只有三层碎片（02 §结论1）；版本化两极：Docling 有 `check_version_is_compatible` 兼容窗口与显式变更史，DocVortex `from_dict` 不匹配直接 raise、拒绝静默迁移，既有实现无版本（02 §结论9）。
4. **表格三形式不可互转保真**，HTML（rowspan/colspan）是唯一无损中间格式，Markdown 管道表丢合并单元格（04 结论3、§2.1）。
5. **schema 应以「消费方真正需要什么」定，不以「解析器能产出什么」定**（X12，02 §结论7、09 §字段消费画像）。
6. **响应体体积有真实风险**：既有下游已因响应体无限缓冲耗尽内存加了 `max_response_size_bytes` 两段式防护（09 §十 10.3）——字段面直接放大每次响应的字节数。

约束来自 [NFR-CMP-1..5](../non-functional-requirements.md)（`schema_version`、契约先行、破坏性变更流程、字段删除视为破坏性、诊断结构化）与 NFR-API-1。要回答的问题：对外输出什么形状、怎么版本化、坐标与表格口径锁哪套。

## 备选方案

### 方案 A：完整复刻既有 250 字段形状（09 §九 A）——已否决

- **做法**：Pumice 输出与 `ParsedFileMetadata` 逐字段对齐的平铺形状，不引入版本协商机制（09 §九记为「无版本号」）。
- **优点**：对已有下游零改动；生产者侧行为与既有完全一致，迁移测试最少。
- **缺点**：把历史包袱带进新产品；无版本号，字段改名或改语义时下游只能靠「字段存在则用」碰运气（09 §六）；每次解析要填约 230 个下游不读的字段。
- **代价**：永久支付填充/序列化/传输/反序列化成本；NFR-CMP-1 无法满足（硬需求）；违反 X12。**Pumice 无既有下游，这项优点对不上任何真实场景。**

### 方案 B：只输出下游消费的约 20 个字段（09 §九 B）——已否决

- **做法**：按 09 §三的引用计数裁剪，只保留约 20 个字段，无扩展面。
- **优点**：最简；单响应体积最小。
- **缺点**：裁剪依据是某个仓库的引用计数，不是通用消费需求——换个消费方就得换 schema；`extra`（149 次）被裁掉等于拆掉扩展面；无 `schema_version` 承载物则违反 NFR-CMP-1。
- **代价**：schema 的可用性被单一消费方的实现细节绑死，新服务交付给任意客户时反而是错的。

### 方案 C：核心 + 扩展命名空间 + `schema_version`，单一形状，无兼容模式——选定

- **做法**：自建 Pumice Core Schema 为唯一对外格式定义——核心字段（跨格式共有、消费方普遍需要）+ `extra` 受控扩展命名空间 + 顶层 `schema_version` 必填（semver）。**只输出这一种形状**，不提供按既有形状输出的兼容模式。
- **优点**：字段面从零设计，不背历史包袱；版本化承载物齐备，NFR-CMP-1..4 可测；一条序列化路径，测试矩阵不翻倍；接入方按公开契约实现，契约随 `schema_version` 与 OpenAPI 演进。
- **缺点**：既有下游若要接入 Pumice，需要写一层适配（改代码）。**Pumice 是新服务，没有既有下游要接，这是零成本的。**
- **代价**：见「后果·负面」。

### 方案 D：直接采用 DoclingDocument 等外部标准（09 §九 D，D2）——已否决

- **做法**：以 DoclingDocument（或 DocVortex middle）作对外 wire format，引擎 IR 直通。
- **优点**：生态现成；表达力最强（prov+charspan+表格网格+版本迁移）；Docling 的版本化机制可直接白拿（02 §4.1）。
- **缺点**：round-trip 会丢 confidence、MinerU `anchor/continues_prev`、content_list 0..1000 整数框（02 §结论8/§4.1）；`extra="allow"` 的 `namespace__field` 策略与「未知键丢弃 + 结构化 warning」的策略冲突；把 docling-core 的版本节奏绑进公共契约。
- **代价**：私有化环境要额外锁定 docling-core 版本；公共契约的演进节奏由第三方库决定，交付给客户时不可控。

### 方案 E：什么都不做 / 维持现状

- **做法**：不为 Pumice 定义新 schema，直接沿用 file-parser-api 的生产行为——无 `schema_version`、`extra_fields_policy` 死字段、validator 丢弃 extras（09 §五/§六）。
- **优点**：零设计成本。
- **缺点**：NFR-CMP-1 是硬需求（P0 不满足则不发布），本方案直接不可发布；09 §六列出的四项缺失（版本号、弃用信号、语义协商、失败原因结构化）全部保留；字段漂移对下游是静默风险。
- **代价**：与 A 的区别是 A 主动复刻、E 根本不做设计，输出面随引擎实现漂移；每次引擎升级都可能悄悄改掉一个下游依赖的字段。

**排除理由**：A 复刻包袱且无版本机制，违反 NFR-CMP-1 与 X12，且 Pumice 无既有下游，这项优点对不上任何真实场景；B 基于某个仓库的引用计数裁剪，把 schema 可用性绑死在单一消费方的实现细节上；D 把公共契约的版本节奏交给第三方库；E 违反硬需求 NFR-CMP-1。选 C。

**范围约束（2026-12-06 决策者裁定）**：Pumice 是全新服务，不承接任何既有系统的形状与包袱。原方案 C 中的「兼容模式」（按既有形状输出，供未迁移下游零改动接入）一子项据此**否决**：它要求两套序列化路径，会让 250 字段的包袱以「兼容视图」的形式续命，而它的服务对象——未迁移的既有下游——在 Pumice 这个新服务里不存在。

## 决策

选**方案 C**：自建 Pumice Core Schema 为唯一对外格式，且**只有一种形状**——核心字段 + 扩展命名空间 + 顶层 `schema_version` 必填（semver）；**不提供兼容模式，不复刻既有字段形状**；表格主形式 HTML。理由：C 是唯一同时满足「版本化可测」（NFR-CMP-1）、「字段面从零设计、按消费方需要定」（X12）、「单一序列化路径」三条的方案，而 A/B/D/E 各缺一条。字段面在 `1.0.0` 冻结后按 semver 演进，不受任何外部确认约束。

### 1. 核心 schema 字段构成

下表合并 09 §三（全仓引用计数）、09 §四（chunk 阶段引用计数）与 02 §5.1（骨架）。字段全部从零设计：「核心」= 跨格式共有、消费方普遍需要的字段，语义一经 `1.0.0` 冻结只按 semver 演进；「新增」= Pumice 特有，同样须过 RAG 价值门禁——必须能说清对 citation / 过滤 / 排序 / 质量门禁四者之一的价值（02 §三原则），否则不进 schema。引用计数一列来自 09 号调研，只作「哪些字段真的被读过」的经验参考，**不构成兼容义务**；计数低的字段仍进 schema，只是不再需要外部确认。

| 字段 | 口径 / 语义 | 历史引用计数（09 §三/§四，仅参考） | 分类 | 依据 |
|---|---|---|---|---|
| `content` | 主文本，全局字符串 | — | 核心 | 02 §5.1；08 C9 |
| `file_type` / `mime_type` | 类型判别 | 79 / 40；chunk 44 / 34 | 核心 | 09 §三/§四 |
| `file_name` | 来源文件名 | 21 | 核心 | 09 §三 |
| `page_number` | 0-based 物理页 | 156；chunk 65 | 核心 | 09 §二/§四；X11 |
| `page_label` / `page_label_tag` | 1-based 字符串 + 语义标签 | 60；chunk 49 | 核心 | 09 §二/§四 |
| `coordinates` / `x,y,width,height` | 0..1 左上原点归一化 | chunk 62 / 各 29 | 核心 | 09 §二/§四；08 C8 |
| `inpage_index` | 页内单调序 | 38；chunk 27 | 核心 | 09 §三/§四 |
| `reading_order` | 0-based 全文单调序 | 未计数 | 核心 | 02 §结论3/§5.1 |
| `heading_level` | 标题层级 | 24；chunk 13 | 核心 | 09 §三/§四；X9 |
| `content_origin` | body/title/list/table/header/footer/footnote/endnote/comment/notes/code（1.2.0） | 28 | 核心 | 09 §三；02 §结论5 |
| `paragraph_index` / `paragraph_kind` / `paragraph_style` | 段落类型 | 未计数 | 核心 | 09 §三 |
| `caption` / `original_caption` | 内容锚点 | 69；chunk 31 / 9 | 核心 | 09 §三/§四 |
| `image_index` | 图片锚点 | 8 | 核心 | 09 §三 |
| `source_quality` | high/medium/low/synthetic/unknown | 20；chunk 11 | 核心 | 09 §三/§四；02 §结论6 |
| `truncated` / `truncate_reason(s)` | 截断诚实上报 | chunk 13 / 13 | 核心 | 09 §四 |
| `engine_warnings` | 引擎告警 | chunk 13 | 核心 | 09 §四 |
| `text_length` | 正文长度 | 16；chunk 10 | 核心 | 09 §三/§四 |
| `symbol_ratio` / `ascii_ratio` / `ocr_noise_score` / `line_fragmentation` / `layout_fragment_score` / `image_text_source` / `visual_area_ratio` | 噪声启发式质量信号 | chunk 各 6~9 | 核心 | 09 §四 |
| `row_start` / `row_end` / `table_formulas` / `table_sheet_*` / `table_cell_*` / `table_uses_synthetic_header` | 表格行列边界与表结构 | row_start/end chunk 各 13；其余 4~7 | 核心 | 09 §三/§四 |
| `char_start` / `char_end` / `char_basis` / `char_basis_length` / `char_basis_sha256` | UTF-16 码元半开区间 + 基底凭据 | 未计数 | 核心 | 02 §1.8/§5.1 |
| `char_bbox` / `char_segments` | 块级 / 逐段高亮锚 | 未计数 | 核心 | 02 §1.8/§5.1 |
| `engine_name` | 引擎标识（与降级标明配套） | 未计数 | 核心 | 02 §5.1；NFR-AVL-2 |
| `extra` | 受控扩展字典 | **149** | 核心 | 09 §四 |
| `schema_version` | 顶层 semver，**必填** | — | 新增 | NFR-CMP-1；02 §4.4 |
| `diagnostics` | 降级/截断/告警/空结果统一出口，不再散落平铺字段 | — | 新增 | NFR-CMP-5；09 §六 |
| `source_producer` | 引擎名 + 版本（name/version） | — | 新增 | 02 §5.1；DocVortex Producer |
| `confidence` | 0..1，优先引擎级而非逐块 | — | 新增 | 08 C6；02 §结论6 |
| 句级 locate 结果形状 | UTF-16 半开 + 基底凭据 + 四失败语义 | — | 新增 | 02 §4.5/§结论10 |

字段表规模：核心 23 行（约 50 个具体字段名，含 `table_sheet_*`、`table_cell_*` 两组通配）+ 新增 5 行。09 §三/§四 中未标计数的一律不猜数字。

### 2. 字段面设计原则与演进规则

Pumice 没有既有消费方，字段面从第一天起就是新的，所以不需要「先输出、等确认、再停填」这类门禁。规则写死：

- **不复刻既有形状**：`docx_*` / `xlsx_*` / `ppt_*` 文档属性、`pdf_encrypt_*`、`xmp_*`、`md_*`、`pdf_mineru_*` 这些既有平铺族不进 schema。它们在 Pumice 里不是「被删掉的字段」，而是从未存在过的字段（02 §三已把 `docx_*`/`xlsx_*`/`xmp_*` 族判为「装饰/负担」）。
- **核心字段不因引用计数低而出局**：09 号调研的计数只说明「某个消费方读过它」，不说明「别的消费方不需要它」。计数低的字段照进 schema，不需要任何外部确认。
- **字段面在 `1.0.0` 冻结**：冻结后不再增删字段，只按 semver 演进（§3）。冻结前定稿，不存在「先兼容着，以后再收敛」。
- **每个字段须有独立的生命周期论证**：新增字段要过 §1 的 RAG 价值门禁，不通过就不进 schema——不是先加进去等没人用再删。删除或改语义按 NFR-CMP-3 走 deprecated 流程（NFR-CMP-4：字段删除是破坏性变更）。
- **坐标与页码口径在 `1.0.0` 冻结**：0..1 归一化、左上原点、`page_number` 0-based、`page_label` 1-based。要动 = major 升级 + 新端点或显式协商（NFR-CMP-1）。

### 3. 版本化策略

1. **顶层 `ParsedFile.schema_version` 必填**（与 `content` 同级，02 §4.3 骨架），semver 格式，首版 `1.0.0`。放 body 顶层而不是搭路径版本——08 C14 的 `api-version` / path `/v1` 是 **API 版本**（归 ADR-011），与数据形状版本正交：同一 `/v1` 端点可返回 schema 1.x 的多个 minor。
2. **semver 语义**：major = 改语义 / 删字段 / 改坐标或页码口径（破坏性）；minor = 只增可选字段、带默认值（NFR-CMP-4）；patch = 文档与描述修正，不改 wire 形状。
3. **兼容窗口**：读方检查 major 必须相等、文档 minor ≤ 自己支持的 minor，否则拒绝——学 Docling `check_version_is_compatible`（02 §1.1/§结论9）。**改了什么**：Docling 兼容时会把文档 rewrite 为 `CURRENT_VERSION`，Pumice 读方**不做 rewrite**，只校验不改写，因为 rewrite 就是一种静默迁移。
4. **不兼容必须显式失败**：旧 major 不读，返回结构化错误并要求重解析，禁止静默降级解析——学 DocVortex `from_dict` 不匹配直接 raise（02 §结论9/§4.4），呼应 NFR-CMP-1「主版本变更须走新端点或显式协商」与 08 C10 结构化错误体。
5. **变更史**：与 schema 定义同处的常量/`docs/schema-changelog`，逐版本记变更条目——学 Docling `SCHEMA_VERSION_HISTORY`（02 §1.1），不学 file-parser-api 的无版本。
6. **学什么、不学什么**：学 Docling 的「显式历史 + 兼容窗口」、学 DocVortex 的「wire identity 必填 + 拒绝静默迁移」；不学 file-parser-api 的无版本（09 §六头号缺失）；不学 Docling 的读方 rewrite（那是静默迁移的温和形式）；不学 DocVortex 的「Literal 单版本、无窗口」——保留 minor 窗口，接入方可以滞后一个小版本再升级。
7. **读方如何检查**：在反序列化入口加一个兼容检查函数（major 不等 / minor 超窗 → 显式错误）。官方 SDK（ADR-011 M4）必须实现这个检查，不做 rewrite。

### 4. 坐标与页码口径

- **唯一口径**：0..1 归一化、左上原点（09 §二、X11）。所有引擎在适配层换算到这一套，不在 wire 上暴露引擎原生坐标（02 §结论2）。校验拒绝越界（`0 ≤ x0 < x1 ≤ 1`、`0 ≤ y0 < y1 ≤ 1`，学 DocVortex 严格 bbox 校验，02 §1.3）。
- **双轨页码保留**：`page_number` 0-based 整数（程序用：chunk 引用、跨页定位）；`page_label` 1-based 字符串（人读：目录、页码显示）。两者并存是通用惯例，索引与显示各取所需，不必让接入方自己换算。
- **与商业 API 1-based（08 C7）的差异处理**：**对内对外同一口径**——不为迁就商业惯例改字段语义。区分靠字段名而不是靠双份口径：对外文档明确「C7 语义的页码对应 `page_label`」；客户 SDK 若需要 1-based 整数，由 SDK 层做 `+1` 换算，**不在 wire schema 里新增第三个页码字段**（避免三轨并存）。08 C8 要求的「至少一套 0..1 归一化坐标」由 `x/y/width/height` 满足。

### 5. 表格输出主形式

- **主形式 = HTML**（`<table>` + rowspan/colspan 或等价 `data-rs`/`data-cs`）：唯一无损形式（04 结论3/§2.1 保真度矩阵——MD→HTML 不可逆，缺 colspan 信息，Docling #1613）。
- **不选 Markdown 作主形式**：管道表丢合并单元格、不支持嵌套表，是合并表头类问题的下游放大器（04 §二）；**不选 LaTeX**：只适合科研表，业务表/无规则表不适用（04 §二）。
- **Markdown 派生视图：给，但是派生不是真源**——由 HTML 确定性降级生成，可开关（04 §二 RAG 实务建议「HTML→行组→Markdown/纯文本」双表示）；禁止反向把 Markdown 当源再转 HTML。
- **派生视图默认值（D3）**：主形式定 HTML。Markdown 派生视图**默认开启**（chunking 场景直接可用），由请求参数关闭；派生视图不进必填契约——它是可选项，HTML 才是真源。

### 6. 扩展字段策略

- `extra` 字典保留——它是跨格式扩展的唯一出口，格式特有信息（`xlsx:` / `docx:` 命名空间）挂在这里，不污染核心面。
- **白名单前缀**：`pumice__*`（Pumice 派生字段）、`engine__*`（引擎原生字段）——学 Docling `namespace__field`（02 §4.4/§5.1）。
- **未知键丢弃并 warning**：顶层与 `extra` 内不匹配白名单的键一律丢弃 + 结构化 warning，不进主路径（02 §4.4/§5.2 第 6 条；02 §1.8 记载既有 validator 即是此行为）。
- **`extra_fields_policy` 三态实现**：`ignore` / `warn` / `forbid`，默认 `warn`；`forbid` 供 CI 契约测试收紧，`ignore` 供吞噪场景。这是给 `extra="allow"` 装上设计时就想装的阀门（09 §五记载既有实现声明了三态却全仓无一处赋值或校验）。

### 7. 契约测试

- **基准 = Core Schema 自身定义 + OpenAPI 3.1 契约**：从 `schema.py` 的 Pydantic 模型生成样本与 OpenAPI 定义，双向校验——实现与定义漂移即失败（NFR-CMP-2）。
- **样本分三类**：正常样本（断言字段集合等于 Core Schema 定义集合，**不存在第二套平铺形状**）+ 降级样本（降级/截断/空结果，断言 `diagnostics` 非空可解析）+ 边界样本（跨页、跨格式、超长文本）。
- **任何字段类型调整、任何契约变更，以上述测试全绿为放行条件**；坐标与页码口径变更另需 major 升级流程（NFR-CMP-1）。
- **接入方视角的验证**：官方 SDK（ADR-011 M4）与 CLI 消费 Core Schema 样本，断言「按公开契约即可读通，不需要对既有形状做适配」——这是 Pumice 版「无缝接入」的可执行兑现。

### 8. 与其他 ADR 的边界

- 请求参数、路径版本 `/v1`、幂等键与排障 ID：归 ADR-011（08 C14/C17）。本 ADR 只定 wire 上的形状与版本。
- 响应体内联 vs 外置对象存储、分页取回：归 ADR-012（08 C18）。本 ADR 只保证字段面收敛以缩小内联体积，上限数值本身不在此定。
- 结果落库后的读回路径：仍按本 ADR §3 的顶层 `schema_version` 校验，存储层不得绕过。
- 本 ADR 定义的是数据形状版本，与 API 版本正交：两者独立演进，互不代替（08 C14）。

## 后果

### 正面

- 接入方按公开契约就能读通：Core Schema + OpenAPI 3.1 + 官方 SDK 就是全部契约，接入方不需要适配任何既有形状，也不需要知道 `file-parser-api` 的历史。
- 字段面从零设计，约 60 个具名字段 + 受控扩展，不背那 220 个平铺字段的填充/序列化/传输/反序列化负担（09 §三）；单响应体积小，配合 ADR-012 的上限/外置与既有下游遇到过的 `max_response_size_bytes` 防护需求（09 §十 10.3）。
- 版本化有承载物：NFR-CMP-1..4 从口号变成可断言的测试项；字段漂移不再靠「存在则用」碰运气。
- 坐标与页码口径冻结，X11 的跨引擎雷被锁在适配层内。
- 表格 HTML 主形式保住合并单元格，Markdown 只作派生视图，杜绝 MD→HTML 不可逆回退。
- 演进不依赖任何外部方：字段面在 `1.0.0` 定稿，此后按 semver 自己走，不需要等任何 owner 的答复。

### 负面 / 代价

- **接入方需要写适配**：想复用既有下游代码的团队要写一层转换。这是新服务的常态成本，Pumice 用 SDK 与契约文档降低它，但消不掉。
- **semver 承诺一旦做出就是对外承诺，难以收回**：major 升级要走新端点或显式协商（NFR-CMP-1），私有化客户会锁版本——一旦交付，改坐标或页码口径这类 major 级事实在合同生命周期内不可行。规则写起来容易，执行是终身负担。
- **RAG 价值门禁是有意的摩擦**：新增字段每次都要评审证明其 citation/过滤/排序/质量门禁价值，字段新增速度会慢于「随手加一个」的基线做法。

### 需要后续处理

1. **09 号调研降级为选型参考**：§八 的三个问题（消费清单完整性、是否接受原生 schema、能否停填）不再是 Pumice 的约束——没有既有消费方，也没有字段需要停填。调研结论保留为「哪些字段真被读过」的经验参考。
2. **D3 已由本 ADR 裁决**：派生视图默认开启、可关闭，开关参数在 ADR-011 的请求参数面落地。
3. **D5**：本 ADR 已定双轨保留；ADR-011 在 API 文档与 SDK 层确认对外表述（`page_label` 对齐 C7）。
4. `extra_fields_policy` 三态接线实现与默认值 `warn` 的落地。
5. 契约测试套件搭建：Core Schema 样本生成 + OpenAPI 双向校验 + SDK 消费断言入 CI。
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
| **契约面只有一种形状** | 本 ADR §决策、§2 | 断言响应顶层字段集合等于 Core Schema 定义集合，且不存在任何既有平铺族字段名（`docx_*` / `xlsx_*` / `pdf_encrypt_*` / `xmp_*` / `md_*` / `pdf_mineru_*`）——出现即失败 |
| 字段面在 `1.0.0` 冻结 | 本 ADR §2 | schema diff 工具断言 `1.0.0` 之后无字段增删；任何增删即触发 major 流程 |
| 坐标 0..1 左上、页码双轨 | X11、08 C7/C8 | 样本断言全部 bbox ∈ [0,1] 且 x1>x0、y1>y0；`page_number` 0-based 与 `page_label` 1-based 成对断言；引擎适配层换算单测 |
| 表格 HTML 主形式无损 | 04 §2.1、D3 | 含 rowspan/colspan 的 fixture 断言 HTML 保留合并信息；Markdown 派生可从 HTML 生成；CI 中不存在 MD→HTML 真源路径 |
| `extra_fields_policy` 生效 | 本 ADR §6 | `ignore`/`warn`/`forbid` 三态各一个测试；`forbid` 下未知键必须报错 |
| 未知键不污染主路径 | 02 §4.4 | 注入未知键样本，断言被丢弃且产生结构化 warning，读方不失败 |
| 版本变更史可追溯 | 02 §结论9（学 `SCHEMA_VERSION_HISTORY`） | `docs/schema-changelog` 存在且每个已发布 `schema_version` 有对应条目；首版定稿 `1.0.0` |
| 读方兼容检查存在 | 本 ADR §3 第 3/4 条 | 构造 major 不等与 minor 超窗两份样本，断言读方显式报错而非静默解析 |
