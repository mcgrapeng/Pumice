# 现有既定契约：file-parser-api → synapse/loom 的事实标准

核验日期：2026-12-05
方法：直接读三个仓库的源码（Python 生产者 `zhiman/file-parser-api`、Rust 消费者 `zhiman/synapse`），统计字段定义与实际引用点。

## 结论要点

1. **已经存在一个跨语言的事实标准**：`ParsedFileMetadata` 约 250 个字段，在 Python 生产者与 Rust 消费者两侧各实现一遍。Pumice 不是从零设计 schema，而是要接一个既有契约。
2. **没有版本号**。`file-parser-api` 全仓 `app/` 下搜不到 `schema_version`。这是既有契约最大的缺陷，也正是 Pumice 必须补上的东西。
3. **250 个字段里，消费方实际依赖约 20 个，chunk 阶段只读约 28 个**。其余 220 个字段在下游纯粹是反序列化负担——每次解析都要在 Python 侧填、在 JSON 里传、在 Rust 侧反序列化，然后丢掉。
4. **`extra`（扩展字典）是下游引用次数最高的字段（149 次）**。这从下游实际用法上验证了"核心字段 + 扩展命名空间"的 schema 方向是对的，而不是个人偏好。
5. **前向兼容钩子已设计但从未接线**。`extra_fields_policy` 字段在生产者与消费者两侧都声明了，但生产者全仓没有任何一处给它赋值或校验——是个死字段。
6. **坐标语义已被下游硬编码依赖**：归一化 0.0~1.0，`page_number` 0-based，`page_label` 1-based 字符串。Pumice 改语义会直接打断 synapse/loom。
7. **chunking 归 synapse，Pumice 不重复造**。但 chunk 阶段的字段消费清单反过来定义了 Pumice 必须保留的输出：标题层级、段落类型、表格行列边界、阅读顺序、图片锚点、每块质量信号。
8. **Pumice 的正确姿态是"兼容优先、扩展在后"**：能产出既有契约的形状，同时加上 Pumice 自己的版本化扩展面。

## 一、契约的三方

| 角色 | 仓库 | 语言 | 位置 |
|---|---|---|---|
| 生产者 | `zhiman/file-parser-api` | Python / FastAPI | `app/models/parsed_file.py`（703 行） |
| 消费者 | `zhiman/synapse` | Rust | `src/index/parsed_file.rs`（2484 行） |
| 二级消费者 | `zhiman/loom` | Rust | RAG 检索侧，读取 `ParsedFileMetadata` 派生 chunk 与引用 |

`file-parser-api` 的 `ParsedFileMetadata` 有 210+ 平铺可选字段；synapse 侧是 254 个 `pub` 字段。两边字段名一一对应，包括 `pptx_slide_hf`、`xlsx_charts`、`doc_description`、`pdf_mineru_meta_blocks_count` 这类格式前缀与引擎前缀字段。

synapse 的解析器大量使用 `#[serde(default)]`，并为 `file_type`、`caption` 写了自定义宽松反序列化器。生产者是 Pydantic v2 且 `model_config = ConfigDict(extra="allow")`。两侧都是**默认接受未知字段**的宽松模式。

## 二、坐标与页码语义（下游硬依赖）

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

## 七、对 Pumice 的硬约束与设计含义

### 硬约束（不能违反）

1. 输出的 `ParsedFileMetadata` 形状必须能被 synapse 现有代码反序列化，至少保持 §二 的坐标与页码语义，以及 §三 中被消费的字段名与类型不变。
2. `page_number` 保持 0-based，`page_label` 保持 1-based 字符串。
3. 坐标保持归一化 0.0~1.0。

### 设计含义（Pumice 要补的）

1. **加版本号**。输出顶层带 `schema_version`（语义化版本），并提供"输出既有契约形状"与"输出 Pumice 原生形状"两种模式。前者是兼容模式，后者是前瞻模式。
2. **核心与扩展分离**。Pumice 的核心 schema 只放跨格式共有且下游真的会用的字段；格式特有信息收到按格式命名空间下（`xlsx: {...}` / `docx: {...}`），或走 `extensions` 字典。这是修掉"250 字段平铺"的正解。
3. **未知字段策略显式化**。把 `extra_fields_policy` 这个死字段真正接上，并升级为可配置且默认明确的策略。
4. **统一的诊断出口**。降级、截断、告警、空结果、引擎信息归到一个 `diagnostics` 结构，不再散落。
5. **兼容层要有契约测试**。用 synapse 真实的反序列化代码作为回归基准，Pumice 每次变更后跑一遍。这是 Pumice 对"无缝接入"最直接的兑现——**下游不改一行代码就能接上**。

## 八、待与 synapse / loom owner 确认

1. synapse 与 loom 对 `ParsedFileMetadata` 的消费字段清单，是否就是 §三 的统计结果？有没有在别处（如 `storage/`、`mcp/`）消费了我没统计到的字段？
2. 未来 synapse 是否愿意接受 Pumice 的原生 schema（带 `schema_version` 的精简核心 + 扩展命名空间）？如果愿意，迁移路径与双写窗口怎么定？
3. 既有 250 字段中，下游明确不消费的那些，生产者侧是否可以停止填充？停填会不会影响其他不在本工作区内的消费方？

## 九、给 ADR-003 的输入（不是决策）

| 备选 | 优点 | 缺点 |
|---|---|---|
| A. 完整复刻既有 250 字段形状 | 下游零改动 | 把历史包袱带进新产品；无版本号；每次解析都要填 230 个无意义字段 |
| B. 只输出下游消费的约 20 个字段 | 最简 | 丢失其他消费方可能需要的元数据；无扩展面 |
| C. 核心 + 扩展命名空间 + `schema_version`，并提供"兼容模式"输出既有形状 | 兼顾兼容与前瞻；可增量迁移 | 需要两套序列化路径；兼容模式本身要维护 |
| D. 直接换成 DoclingDocument 等外部标准 | 生态现成 | 与既有 synapse/loom 契约不兼容，迁移成本落到下游 |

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
