# 既有输出契约：file-parser-api → synapse/loom（反面参照与口径参照）

核验日期：2026-12-05
方法：直接读三个仓库的源码（Python 生产者 `zhiman/file-parser-api`、Rust 消费者 `zhiman/synapse`），统计字段定义与实际引用点。

> **本篇的定位（2026-12-06 修订）**：Pumice 是全新服务，不承接既有系统的输出形状与消费约束。本篇调研因此从「Pumice 要接的既有契约」降级为**反面参照与口径参照**：它记录既有契约暴露的真问题（平铺字段膨胀、无版本号、兼容钩子没接线、坐标口径硬编码），以及可直接沿用的坐标与页码口径。ADR-003 据此裁定单一形状、无兼容模式。

## 结论要点

1. **这是一份平铺式 schema 的典型样本**：`ParsedFileMetadata` 约 250 个字段，在 Python 生产者与 Rust 消费者两侧各实现一遍。它是 Pumice 的反面参照，不是 Pumice 要接的标准。
2. **没有版本号**。`file-parser-api` 全仓 `app/` 下搜不到 `schema_version`。这是既有契约最大的缺陷，也正是 Pumice 必须补上的东西。
3. **250 个字段里，既有消费方实际依赖约 20 个，chunk 阶段只读约 28 个**。其余 220 个字段是纯粹的反序列化负担——每次解析都要在 Python 侧填、在 JSON 里传、在 Rust 侧反序列化，然后丢掉。
4. **`extra`（扩展字典）是引用次数最高的字段（149 次）**。这从实际用法上验证了"核心字段 + 扩展命名空间"的 schema 方向是对的，而不是个人偏好。
5. **前向兼容钩子已设计但从未接线**。`extra_fields_policy` 字段在生产者与消费者两侧都声明了，但生产者全仓没有任何一处给它赋值或校验——是个死字段。
6. **坐标语义是本调研最值钱的部分**：归一化 0.0~1.0，`page_number` 0-based，`page_label` 1-based 字符串。Pumice 沿用这套口径（口径参照），但不因此背负既有字段形状。
7. **chunking 不归 Pumice**。但 chunk 阶段实际消费的字段反过来定义了 Pumice 该保留的输出：标题层级、段落类型、表格行列边界、阅读顺序、图片锚点、每块质量信号。
8. **Pumice 的正确姿态是从零设计、单一形状**：不复刻既有形状，也不提供兼容模式；字段面在 `1.0.0` 冻结后按 semver 演进。

## 一、契约的三方

| 角色 | 仓库 | 语言 | 位置 |
|---|---|---|---|
| 生产者 | `zhiman/file-parser-api` | Python / FastAPI | `app/models/parsed_file.py`（703 行） |
| 消费者 | `zhiman/synapse` | Rust | `src/index/parsed_file.rs`（2484 行） |
| 二级消费者 | `zhiman/loom` | Rust | RAG 检索侧，读取 `ParsedFileMetadata` 派生 chunk 与引用 |

`file-parser-api` 的 `ParsedFileMetadata` 有 210+ 平铺可选字段；synapse 侧是 254 个 `pub` 字段。两边字段名一一对应，包括 `pptx_slide_hf`、`xlsx_charts`、`doc_description`、`pdf_mineru_meta_blocks_count` 这类格式前缀与引擎前缀字段。

synapse 的解析器大量使用 `#[serde(default)]`，并为 `file_type`、`caption` 写了自定义宽松反序列化器。生产者是 Pydantic v2 且 `model_config = ConfigDict(extra="allow")`。两侧都是**默认接受未知字段**的宽松模式。

## 二、坐标与页码语义（口径参照）

synapse 的 `src/index/parsed_file.rs:60` 处 `Position` 结构的文档注释写得很清楚：

> `x`, `y`, `width`, `height` 为 **归一化值 (0.0 ~ 1.0)**，由 file-parser-api 将绝对 bbox 坐标除以 page_size 得到。
> `page_number`：**0-based**（第一页 = 0）
> `page_label`：**1-based 人类可读字符串**（第一页 = "1"）

归一化的来源是 MinerU 引擎——注释原文："数据来源：file-parser-api 的 MinerU 引擎将绝对 bbox 坐标除以 page_size 后得到归一化值"。

**这条对 Pumice 意味着**：即使 Pumice 不用 MinerU，输出的坐标也必须是 0.0~1.0 的归一化值，且页码 0-based。偏离会让 synapse 的渲染与引用定位整体错位。

## 三、字段使用统计

synapse 全仓（`src/index/`、`src/retrieval/`）对 metadata 字段的引用计数：

| 字段 | 引用数 | 字段 | 引用数 |
|---|---|---|---|
| `page_number` | 156 | `file_name` | 21 |
| `file_type` | 79 | `source_quality` | 20 |
| `caption` | 69 | `text_length` | 16 |
| `page_label` | 60 | `image_index` | 8 |
| `mime_type` | 40 | `table_formulas` | 7 |
| `inpage_index` | 38 | `table_sheet_group_id` | 6 |
| `content_origin` | 28 | `table_sheet_total` / `table_sheet_index` | 4 / 4 |
| `heading_level` | 24 | `table_cell_types` / `table_cell_number_formats` | 4 / 4 |

加上 `paragraph_index`、`paragraph_kind`、`paragraph_style`、`truncated`、`engine_warnings`、`table_uses_synthetic_header` 等，实际被消费的字段在 20~25 个量级。

**约 250 个字段里，下游真正读的大约 20 个。** 其余包括全部 `docx_*` / `xlsx_*` / `ppt_*` 文档属性族、`pdf_encrypt_*` 族、`xmp_*` 族、`md_*` 族，以及 `pdf_mineru_*` 引擎内省字段。synapse 侧的注释对其中不少直接标注"producer 侧...synapse 不消费"。

这说明两件事：

1. **消费面其实很窄**。Pumice 若提供一个精简的核心 schema，下游用得上的部分不会丢。
2. **生产面极宽是有历史包袱的**。`docx_app_version`、`xlsx_pivot_cache_count`、`pdf_encrypt_string_filter` 这类字段对 RAG 检索没有任何价值，却每次解析都要填充、序列化、传输、存储。

## 四、更窄的真相：chunk 阶段实际只读约 28 个字段

synapse 的 chunk 模块（`src/index/chunk/`，含 `docx.rs` / `pptx.rs` / `table.rs` / `layout.rs` / `markdown.rs` / `size_guard.rs` / `sanitize.rs` / `semantic_text.rs` / `protocol_enrichment.rs`）对 metadata 字段的实际引用计数：

| 类别 | 字段 | 引用数 |
|---|---|---|
| 结构定位 | `page_number` / `coordinates` / `x`·`y`·`width`·`height` / `page_label` / `inpage_index` | 65 / 62 / 各 29 / 49 / 27 |
| 类型判别 | `file_type` / `mime_type` | 44 / 34 |
| 内容锚点 | `caption` / `original_caption` | 31 / 9 |
| 质量信号 | `truncated` / `truncate_reason` / `source_quality` / `text_length` / `engine_warnings` | 13 / 13 / 11 / 10 / 13 |
| 噪声启发式 | `symbol_ratio` / `ascii_ratio` / `ocr_noise_score` / `line_fragmentation` / `layout_fragment_score` / `image_text_source` / `visual_area_ratio` | 6~9 |
| 层级与表格 | `heading_level` / `row_start` / `row_end` | 各 13 |
| **扩展透传** | **`extra`** | **149** |

模块文档注释原话：

> chunker 只读其中一小部分（mime_type/file_type/coordinates/caption），其余字段反序列化进 `ParsedFileMetadata` 后从未到达

两点结论：

1. **真正被读的约 28 个字段**（不含 `extra`）。剩下 220 个字段在 chunk 阶段是纯粹的反序列化负担——每次解析都要在 Python 侧填、在 JSON 里传、在 Rust 侧反序列化，然后丢掉。
2. **`extra` 是使用次数最高的字段（149 次）**。`protocol_enrichment.rs` 的职责就是把协议键透传进 `extra`。这从下游实际用法上验证了"核心字段 + 扩展字典"的 schema 设计是对的，而不是我的偏好。

**职责边界**：chunking 归 synapse（它已有成套的格式专属 chunker 与 size_guard），Pumice 不重复造。但这份清单反过来定义了 **Pumice 输出必须保留什么**：标题层级、段落类型、表格行列边界、阅读顺序、图片锚点、每块的质量信号。Pumice 若只输出纯文本 + 坐标，下游 chunker 只能退化成按字符切。

## 五、已有但未完成的前向兼容尝试

`extra_fields_policy` 在生产者 `app/models/parsed_file.py:552` 声明为 `Optional[str] = None`，synapse 侧同样声明并注释：

> file-parser-api 的 extra_fields_policy 标记（`"ignore"` / `"warn"` / `"forbid"`，灰度中）。切换 Pydantic v2 严格模式的前向兼容钩子。

但全仓搜索，除声明处外**没有任何一处给它赋值、校验或断言**（`app/` 与 `tests/` 皆无）。

结论：设计意图是给 `extra="allow"` 这个决定装一个可开关的阀门，阀门造好了没接电。

## 六、缺失的部分

| 缺失项 | 后果 |
|---|---|
| `schema_version` | 消费者无法判断拿到的是哪个版本的契约。字段被改名或语义变更时，下游只能靠"字段存在则用"的方式碰运气 |
| 弃用信号 | 没有字段级的 deprecated 标记，没有 sunset 时间表 |
| 语义协商 | 无法在同一个端点上返回 v1 或 v2 形状 |
| 失败原因的结构化 | 引擎降级、截断、告警散落在 `engine_warnings`、`truncated`、`truncate_reason` 等多个平铺字段里，没有统一出口 |

## 七、对 Pumice 的设计含义（2026-12-06 修订：不再是硬约束）

> **定性变更**：Pumice 是全新服务，不承接既有系统的输出形状与消费约束。本节原为「硬约束」（保持既有形状供既有 Rust 消费侧反序列化），现降级为**反面参照与口径参照**：既有契约暴露的问题都是真问题，但答案不必是「照抄」或「兼容」。ADR-003 已据此裁定单一形状、无兼容模式。

### 口径参照（可以沿用，不构成兼容义务）

1. `page_number` 0-based、`page_label` 1-based 字符串——两者并存是跨格式通用惯例，沿用。
2. 坐标归一化 0.0~1.0、左上原点——沿用。
3. 既有字段名与类型可作命名参考，但取舍按 Pumice 自己的生命周期论证来定，不按引用计数来定。

### 设计含义（Pumice 要补的）

1. **加版本号**。输出顶层带 `schema_version`（语义化版本），字段面在 `1.0.0` 冻结后按 semver 演进。
2. **核心与扩展分离**。Pumice 的核心 schema 只放跨格式共有、消费方普遍需要的字段；格式特有信息收到按格式命名空间下（`xlsx: {...}` / `docx: {...}`），或走 `extensions` 字典。这是修掉「250 字段平铺」的正解。
3. **未知字段策略显式化**。把 `extra_fields_policy` 这个死字段真正接上，并升级为可配置且默认明确的策略。
4. **统一的诊断出口**。降级、截断、告警、空结果、引擎信息归到一个 `diagnostics` 结构，不再散落。
5. **契约测试以 Core Schema 自身定义为准**。基线 = Core Schema 定义 + OpenAPI 3.1 契约；接入方视角的断言是「按公开契约即可读通，不需要对既有形状做适配」。

## 八、原有待确认事项（2026-12-06 降级：不再 gate Pumice）

以下三问在原计划里是「兼容模式」的前置条件——必须知道既有消费方到底读哪些字段，才敢定停填与双写窗口。Pumice 确定为全新服务后，它们**不再是 Pumice 的推进条件**：

1. 既有消费方对 `ParsedFileMetadata` 的实际消费字段清单，是否就是 §三 的统计结果？有没有在别处（如 `storage/`、`mcp/`）消费了没统计到的字段？
2. 既有消费方是否愿意接受 Pumice 的原生 schema（带 `schema_version` 的精简核心 + 扩展命名空间）？如果愿意，迁移路径与双写窗口怎么定？
3. 既有 250 字段中，明确不消费的那些，生产者侧是否可以停止填充？停填会不会影响其他不在本工作区内的消费方？

**为什么不再 gate**：Pumice 没有既有下游要接，也没有任何既有字段需要停填。ADR-003 的字段面在 `1.0.0` 冻结后按 semver 自己走，不等任何 owner 的答复。若日后确有团队要把既有下游接进来，那时再问这三条——那时它们是**接入方的调研问题**，不是 Pumice 的设计约束。

## 九、给 ADR-003 的输入（不是决策）

| 备选 | 优点 | 缺点 |
|---|---|---|
| A. 完整复刻既有 250 字段形状 | 既有下游零改动 | 把历史包袱带进新产品；无版本号；每次解析都要填 230 个无意义字段 |
| B. 只输出既有消费方在读的约 20 个字段 | 最简 | 裁剪依据是某个仓库的引用计数，不是通用消费需求——换个消费方就得换 schema；无扩展面 |
| C. 核心 + 扩展命名空间 + `schema_version`，单一形状 | 单一序列化路径；版本化可测；字段面能按通用消费需求设计 | 想复用既有下游代码的团队要写一层适配（全新服务无既有下游，这项代价为零） |
| D. 直接换成 DoclingDocument 等外部标准 | 生态现成 | wire format 版本被上游锁死；与 Pumice 自有字段面/扩展命名空间策略冲突 |

**ADR-003 裁决**：选 C，且**不提供兼容模式**（2026-12-06 决策者裁定：全新服务不承接历史包袱；兼容模式要两套序列化路径，它的服务对象在 Pumice 里不存在）。

## 十、复核补记：既有 HTTP 调用面的实测事实

复核日期：2026-12-05。方法：直接读 `zhiman/synapse/src/index/parse/remote_parser.rs`（客户端）与 `zhiman/file-parser-api/app/api/`（服务端）源码。补记六条前九节没写、但直接影响 ADR-005 / ADR-011 / ADR-012 的事实。

### 10.1 下游走的是 HTTP + multipart，不是 gRPC

`synapse/src/config/settings.rs:938` 与 `config/config.default.yaml:345`：

```
api_uri: "${FILE_PARSER_API_URI:-http://localhost:8080/text-extraction}"
```

`remote_parser.rs` 用 `reqwest` + `multipart` 上传：`multipart::Part::stream(file_body).file_name(file_name)` 包成 `Form::new().part("file", part)`（第 1030–1031 行）。文件体从磁盘流式送出（`FramedRead` + `BytesCodec`），不是整文件读进内存再发。

结论：内部链路本来就是 HTTP/JSON。**gRPC 不是刚需**，Pumice 对外不提供 gRPC 门面是有依据的，不是省事。

### 10.2 既有请求契约：query 开关 + multipart 文件

`POST /text-extraction?enable_ocr={bool}&include_image={bool}&parse_channel={offline|general}`

`parse_channel` 由 `normalize_parse_channel` 归一，**只有两个值**：`offline` 与 `general`（默认 general，见第 959–964 行）。这是既有的粗粒度路由维度，粒度远低于 ADR-005 要定的分层路由。

另有 `custom_filename` 机制：调用方可指定带扩展名的文件名（临时文件无扩展名时纠正嗅探），且服务端/客户端拒绝含 `/` 或 `\` 的文件名做路径穿越防护。

### 10.3 下游已经踩过「响应体无限缓冲耗尽内存」的坑

`remote_parser.rs` 第 1093–1143 行有一段带完整理由注释的两段式防护：

1. `Content-Length` 预检，超 `max_response_size_bytes` 直接拒，不拉字节；
2. 按 chunk 读取到上限为止，不用 `response.bytes()`（那会无条件缓冲成 `Vec<u8>`，使上限形同虚设）。

注释原话点明触发原因：「一个恶意或有 bug 的 MinerU 响应（或任何 chunked TE 且无 Content-Length 的 multipart）都能通过 `response.json().await` 把整个载荷缓冲进内存，耗尽进程内存。」

结论：**Pumice 的响应体必须有上限，或者走外置引用**。这条是 ADR-012 的直接依据，不是理论担忧。

### 10.4 下游已有成熟的断路器错误分类

`remote_parser.rs` 第 470–540 行与第 821–832 行：

| 类别 | 是否触发断路器 |
|---|---|
| `TIMEOUT` | 触发（2026-10-07 订正后归入触发臂） |
| `NETWORK` | 触发 |
| `HTTP_5XX_TRANSIENT` / `HTTP_5XX_FATAL` | 触发 |
| `HTTP_SYSTEM_ERROR` / `UNKNOWN` | 触发（保守策略） |
| `HTTP_4XX` | 不触发（客户端错误，文件问题） |
| `PARSE`（JSON 解析错误） | 不触发，但**停止重试** |
| `FILE_PARSER_ERROR` / `IO` | 不触发 |
| `CANCELLED` | 不触发（有意为之，非服务故障） |

另有一条经验：MinerU 故障时返回 HTML，此时不重试——重试不会改变结果，且应让断路器统计。

结论：ADR-005 的熔断分类可以直接继承这套分类，不必从零发明。

### 10.5 既有端点面只有 4 个，且没有路径版本号

`file-parser-api/app/api/` 下四个 router，注册于 `app/main.py:274-277`：

| 方法 | 路径 | 下游消费者 |
|---|---|---|
| GET | `/health` | 有 |
| POST | `/text-extraction` | 有（synapse 主解析路径） |
| POST | `/preview-pdf` | 有（MHTML 等 soffice 处理不了的格式分流过去） |
| POST | `/locate-sentence` | **零** |

没有 `/v1` 之类的路径前缀；`remote_parser.rs:200` 甚至是从 `api_uri` 里 `find("/text-extraction")` 截前缀来推导其他端点基址的——既有契约假设「单服务多端点、无版本前缀」。

### 10.6 `/locate-sentence` 在整个下游生态零消费者

`synapse/src`、`loom/src`、`innies-biz` 全仓 grep `locate_sentence` / `locate-sentence`：

| 仓库 | 命中数 |
|---|---|
| `zhiman/synapse` | 0 |
| `zhiman/loom` | 0 |
| `zhiman/innies-biz` | 0 |

只有生产者自身有实现与测试：`file-parser-api/app/api/locate_sentence.py`、`app/main.py`、`tests/api/test_locate_sentence.py`、`tests/api/test_locate_sentence_contract.py`。

含义：这个端点是**已实现但无人使用**的能力。加上 02 §结论10 的外部生态无先例，ADR-011 若把它列为 Pumice 的核心端点，等于把一份没人用的契约固化下来。
