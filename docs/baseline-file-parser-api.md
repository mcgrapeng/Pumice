# 基线：file-parser-api 能力盘点与缺陷清单

对标对象：`/Users/zhangpeng/workspace/zhiman/file-parser-api`（分支 `fix/serious-bug-analysis-20261122`）
盘点日期：2026-12-05
用途：Pumice 的架构决策输入。保留什么、推翻什么、超越什么，都以本文为准。

## 一、量化基线

| 项 | 数值 |
|---|---|
| app/ 代码量 | 61,536 行 Python |
| parser 数量 | 9（pdf / doc / docx / pptx / xlsx / txt / mhtml / image / 通用） |
| 测试文件 | 560 个 `test_*.py`，tests/ 共 2,754 个文件 |
| 最大单文件 | `app/parser/table_parser.py` 10,641 行 |
| 第二 | `app/parser/engine/mineru_engine.py` 9,025 行 |
| 其余 | docx_parser 7,686 / pptx_parser 6,974 / doc_parser 6,831 / pdf_parser 4,163 / base 2,355 / engine_manager 2,250 |
| schema 字段 | `ParsedFileMetadata` 210+ 个平铺可选字段 |
| API 端点 | `/text-extraction`、`/locate-sentence`、`/preview-pdf`、`/health` |
| 观测 | Prometheus 指标 + OpenTelemetry（OTLP 导出）+ 结构化解析日志 |

验收基线：Pumice 至少覆盖上表所有格式与端点能力，且在代码结构、schema 契约、隔离性、批量能力四个维度上明确优于上表。

## 二、必须继承的资产

这些是已经用生产事故换来的，迁移时不能丢。

### 2.1 ParserContext

`app/parser/base.py:1085` 定义的上下文对象，是整个服务最值得继承的设计。

| 能力 | 作用 |
|---|---|
| `warn(msg)` | 收集非致命告警，随结果返回给调用方 |
| `mark_truncated(reason)` | 显式标记内容被截断，不静默丢数据 |
| `time_stage(name)` | 上下文管理器，记录各阶段耗时 |
| `to_engine_warnings_dict()` | 引擎告警的结构化出口 |

`mark_truncated` 和 `warn` 的价值在于：解析失败不再是二元的"成功/失败"，而是带原因的降级。这个模式应当保留并扩展。

### 2.2 安全原语

全部在 `app/parser/base.py`，是"防御恶意文件"这条威胁模型的具体实现：

| 函数 | 作用 |
|---|---|
| `ensure_file_accessible` | TOCTOU 双层校验 |
| `defensive_size_check_only` / `defensive_open_and_size_check` | 大小上限前置检查 |
| `check_opc_zip_bomb` / `member_bomb_ratio` | ZIP 炸弹与压缩比检测 |
| `sanitize_url` | URL scheme 白名单 |
| `_safe_parse_xml` / `_try_lxml` / `_try_etree` | XXE 阻断与降级 |
| `resolve_original_file_name` | 文件名净化 |

### 2.3 引擎选择与熔断

`app/parser/engine/engine_manager.py`：

- `register_engine` / `unregister_engine`（第 428、456 行）：PDF 引擎注册表
- `select_engine`（第 815 行）：已启用 → 熔断过滤 → 能力池过滤 → 按优先级取首个
- `parse_with_fallback`（第 890 行）：降级链
- `_filter_circuit_breaker`（第 681 行）：熔断器

注册表 + 能力声明 + 优先级 + 熔断 + 降级链，这套组合是"工业级"的正确骨架，需要保留并泛化到所有格式（当前只覆盖 PDF 引擎）。

### 2.4 业务语义槽

`ParsedFileMetadata` 里真正有价值的字段不是数量，而是这几类语义：

- `content_origin`：内容来源（文本层 / OCR / 引擎抽取 / 推断）
- `source_quality`：来源质量评级
- 归一化坐标：跨引擎统一的版面位置表达
- 跨段锚点 / 句级定位偏移：支撑 `/locate-sentence` 的"引用原话 → 精确定位"

这套语义配合 `/locate-sentence` 端点，是本项目区别于普通"PDF 转文本"工具的地方，必须继承并做稳。

### 2.5 格式嗅探与分派

`app/parser/parser_factory.py` 已实现的判定链：

1. MIME + 扩展名
2. `macroEnabled` OOXML 变体（`.docm` / `.xlsm` / `.pptm`）
3. `.docx` ZIP magic 兜底
4. OLE2 头识别（`.doc` / `.xls` / `.ppt`）
5. 加密文档入口拒收（不消耗 MinerU 配额）

第 2、3、5 条是生产教训换来的，规则要照搬到 Pumice。

## 三、必须推翻的缺陷

### 3.1 巨型文件与上帝函数

10,641 行的 `table_parser.py` 意味着：任何表格相关的改动都要在 10K 行里做回归；review 无法做；改动风险不可控。Pumice 必须以"单文件单职责、单文件行数硬上限"作为结构性约束。

### 3.2 上帝 schema

`ParsedFileMetadata` 是一个 210+ 平铺可选字段的 `BaseModel`，且 `model_config = ConfigDict(extra="allow")`。

三个具体问题：

1. **格式前缀命名**：`pptx_slide_hf`、`pptx_enable_ocr_actual`、`pptx_description`、`pptx_last_modified_by`、`pptx_created_at`、`pptx_modified_at`、`xlsx_conditional_formatting`、`xlsx_charts`、`xlsx_cell_ref`、`xlsx_cell_formula`、`doc_description`、`doc_revision`、`doc_created_at`、`doc_modified_at`……每加一个格式就往同一个类里加一批带前缀的字段。
2. **`extra="allow"`**：任意未声明字段都能通过校验，契约形同虚设。
3. **无法演进**：加字段、改语义、删字段都没有版本化的承载物。

Pumice 需要的是一个有明确核心（跨格式共有）+ 明确扩展面（按格式/按来源）的 schema，且带版本号。

### 3.3 引擎选择逻辑双路径重复

`select_engine` 与 `parse_with_fallback` 各自实现了一遍过滤链，历史上多次出现"一边修了另一边没修"的 REGRESSION。代码注释自己承认：

> 修复 `_build_capable_pool` helper 二次过滤（`can_handle` + `max_file_size_mb`），`select_engine` + `parse_with_fallback` 双路径复用。旧实现：`select_engine` 漏掉 `max_file_size_mb`，`parse_with_fallback` 漏掉过滤。

而且 `parse_with_fallback` 本身是 700 行单体。Pumice 必须只有一条选择路径，且选择逻辑与执行逻辑分离。

### 3.4 无格式插件注册表

注册表只覆盖 PDF 引擎。格式 parser 本身是 `parser_factory.py` 里硬编码的 if/elif 分派。加一个格式要改工厂文件。这意味着 Pumice 无法做"按客户环境动态启用格式"（比如客户环境不允许 LibreOffice，就要把 .ppt 转换路径关掉），也无法按格式做独立版本与灰度。

### 3.5 无批量与队列

现有服务是"一个请求一个文件，同步返回"。工业级接入需要一次几千个文件的批处理、进度查询、失败重试、结果回填。这是最大的能力缺口。

### 3.6 依赖治理方式

`requirements.txt` 里每个 pin 都带一个补丁编号注释（`R27` / `R30` / `R32` / `R51` / `R157`），例如：

> `# 关键修复 (R51-G-1-D Fix 1, P0_HIGH): 嗅探加密 .doc (MS-OFFCRYPTO)... 5.x → 6.x 是 API 增量，6.x 是 5.x 严格超集。锁主版本防上游 7.x breaking change。`

这些注释记录的是"我们被坑过几次"，但没解决根因：依赖树没有约束生成，升级靠人肉判断。Pumice 需要的是有 lockfile、有兼容性契约测试、有升级流水线的东西。

### 3.7 样板函数群

`base.py` 里 16 个 `safe_*_ns()` 函数（`safe_word_ns` / `safe_math_ns` / `safe_vml_ns` / `safe_ole_ns` / `safe_mc_ns` / `safe_word2012_ns` / `safe_word2016_ns` / `safe_xpath_ns` / `safe_relationships_ns` / `safe_drawing_ns` / `safe_diagram_ns` / `safe_ole_pptx_ns` / `safe_ext_props_ns` / `safe_dc_ns` / `safe_pkg_core_ns` / `safe_dcterms_ns`），每个结构相同。这是配置化数据被硬编码成代码的典型，应该收敛成一张命名空间表。

### 3.8 运维陷阱

陈旧的 `.so` 编译产物会遮蔽 `.py` 修改，导致本地改动不生效，排查成本高。Pumice 的构建必须保证源码与二进制的单一真源。

### 3.9 MinerU 远端强耦合

现有服务直连 MinerU 远端 HTTP。这带来三重问题：

- **可用性**：MinerU 挂了整个服务降级
- **许可证**：MinerU 是 Apache-2.0 + 三项附加条款，其中"对外提供基于 MinerU 的在线服务必须显著标注使用 MinerU"是硬义务，且违反即"许可自动终止且无需通知"；底层 `PDF-Extract-Kit` 与 `DocLayout-YOLO` 是 AGPL-3.0。完整核验见 [research/licenses.md](research/licenses.md)
- **私有化**：客户环境未必有 MinerU，需要可替换的引擎

Pumice 必须让引擎层可插拔，MinerU 只是一个可选实现，且内置一个许可证干净的本地默认引擎。

### 3.10 无鉴权

README 明确写了："无鉴权，威胁模型是防御恶意文件，不是防外部攻击者"。作为内网服务这说得通，作为"任何企业、个人应用都能无缝接入"的公开产品不成立。Pumice 需要至少 API Key / Bearer Token 与多租户隔离。

## 四、生产事故清单（迁移时必须逐条回归）

来自 file-parser-api 的真实线上问题，是 Pumice 验收用例的种子：

| 事故 | 根因 | Pumice 应对 |
|---|---|---|
| XLSX 幽灵宽 Cell 洪泛 | openpyxl 按最大行×最大列铺 Cell 对象，伪造宽 sheet 内存爆掉 | 稀疏化读取 + 维度上限 + 单元格数硬配额 |
| iterparse events 类型错误 | 合并区间提取时 events 不是元组，静默失效 | 流式路径必须有契约测试 |
| 采集器漏传 max_col | 直接放大上一条 | 参数一致性检查 |
| dimension ref 按范围解析 | 引用解析错，流式快路径失效 | 覆盖单值与范围两种形态 |
| .so 遮蔽 .py | 编译产物陈旧 | 构建单一真源 |
| PPTX image_index wiring | 成功路径漏调 injector / pydantic 别名不匹配 / fallback 缺 per-slide walk | 端到端断言图片索引数量 |
| image_utils.strip_local_paths 未生效 | OCR 回显本地路径，LLM 渲染截断 presigned URL | 输出前路径脱敏 |
| PPTX shape_type 判断错误 | 枚举误判 | 枚举白名单 |
| Excel MinerU 只读 cwd | 漏传 request_temp_dir，且引擎 fallback 假设 cwd 可写 | 显式传递工作目录 |
| 测试断言与行为漂移 | 行为改了但断言没同步 | 契约测试与实现同源 |

## 五、待验证问题

这些需要在 Pumice 决策前拿到答案，其中多数由 OSS 生态调研回答：

1. 统一 schema 是否直接采用 `DoclingDocument` 作为中间表示，还是自建（见 research/02-schema.md）
2. 默认本地引擎选谁（见 research/01-engines.md）
3. 表格抽取路线：自研、用 Docling TableFormer，还是走 VLM 端到端（见 research/04-tables-layout.md）
4. 解析内核的进程边界怎么划（见 research/03-service-architecture.md）
5. VLM 端到端路线在私有化部署的成本模型（见 research/05-frontier.md）
6. 上游各自的失败模式清单（见 research/06-failure-modes.md）
7. 气隙环境下各引擎的离线安装与权重预置路径（见 research/07-airgap-readiness.md）
8. Pumice 自身的许可选择，以及每个适配器的许可清单如何暴露给部署方（见 research/licenses.md）
