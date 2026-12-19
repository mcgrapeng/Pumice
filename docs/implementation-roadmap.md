# Pumice 实施路线图

- 日期：2026-12-05
- 输入：[12 份 ADR](adr/README.md)（决策清单）、[76 条 NFR](non-functional-requirements.md)、[调研汇总](research/00-index.md)

## 前提

1. **12 份 ADR 当前状态全是「提议」，决策者「待定（架构组）」。** 每个里程碑开工的前提是对应 ADR 转「已接受」——否则实现方是照着提案写代码，返工成本由实现承担。
2. **里程碑按依赖排序，不按技术难度排序。** 对外契约层（schema 形状、API 契约）先定稿再实现——M0 的 Core Schema `1.0.0` 是后续所有实现的基准。
3. **每条 NFR 都要落到某个里程碑的出口条件上。** 落不到的就是未覆盖——目前已知的孤儿是 NFR-API-2（MCP server），需要补 ADR-013。
4. **路线图不重复 ADR 的内容。** 里程碑只写「做什么、验收什么、被什么卡住」，裁决口径一律回指 ADR。

## 里程碑总览

| 里程碑 | 目标 | 依赖 ADR | 主要出口条件 | 阻塞项 |
|---|---|---|---|---|
| **M0** | 骨架：一条文档走通内核协议 | 001 / 002 / 003 / 004 | 内核往返、超时杀组、空结果判失败、schema_version 校验、大结果落盘 | 无 |
| **M1** | 单格式闭环：上传到取回全链路 | 006 / 007 / 010 / 012 | 202 + 轮询、幂等键与排障 ID、出口四件套、错误四分类 | 无（字段面已在 M0 冻结） |
| **M2** | 多格式 + 降级链 | 002 / 005 | 格式覆盖矩阵逐格有测试、按页降级、熔断状态转换 | Pumice 官方基准集（阈值标定） |
| **M3** | 离线分发 | 008 / 009 | 断网构建 CI、权重预置、双架构、许可白名单门禁、SBOM | SPDX 全量扫描、arm64 真机、气隙复现 |
| **M4** | 企业接入面 | 007 / 010 / 011 / ADR-013 | OpenAPI 3.1 冻结 + 契约 diff 门禁、Python SDK、CLI、MCP server | 客户 Python 基线、MCP ADR |

## M0 骨架

**做什么**

- 目录结构：`src/pumice/`（`schema.py` / `plugins/` / `kernel/` / `service/`）+ `tests/`
- **Core Schema 1.0.0**（ADR-003）：顶层 `schema_version` 必填；`content` 为块列表；坐标 0..1 归一化、左上原点（09 §二 X11）；表格主形式 HTML；`page_number` 0-based 与 `page_label` 1-based 并存
- **显式插件注册表**（ADR-002）：M0 只落「注册表为主」的主轨，`entry_points` 辅轨留到 M2；每个插件声明 `capabilities` / `dependencies` / `license_id`
- **内核协议**（ADR-004）：每任务一个独立子进程；stdio 单行 JSON 请求/响应；stderr 结构化日志；超过 `result_inline_max_bytes`（初值 1 MiB）落盘、只回传路径，不进管道
- **进程隔离**（ADR-001）：独立进程组；wall-clock 超时 → `SIGTERM` → 宽限 → `SIGKILL` 杀整组。默认用 `process_group=True`（setpgid，ADR-004 选型）；平台拒绝 setpgid 时自动回退 `start_new_session=True`（setsid），两者给出的进程组语义一致，`killpg` 取消语义不变
- 一个 `txt` 插件 + 一个 FastAPI 端点

**验收**：内核往返、超时杀整组、空结果判失败（NFR-AVL-5）、`schema_version` 校验、大结果走落盘路径——五项各有测试。

**明确不做**：不接 Docling/PaddleOCR 等真实引擎（依赖面与许可门禁属 M2/M3）；不做认证与多租户（属 M1）；不实现异步队列（属 M1）。

## M1 单格式闭环

**做什么**

- ADR-006 异步任务模型：`POST /v1/parse` 返 202 + `Operation-Location`，轮询到终态；同步端点是薄封装且有硬超时（超限自动转异步）
- ADR-012 结果持久化：小结果内联、大结果外置对象存储（S3 兼容）、列表分页
- ADR-007 认证与多租户：API Key 与 Bearer 双模式，`tenant_id` 贯穿请求、队列消息、持久化
- ADR-010 可观测性最小集：OTel + Prometheus 指标骨架，含 NFR-AVL-7 出口四件套断言（非空内容 / 乱码率上限 / 未被截断 / 耗时在预算内）与 NFR-AVL-8 错误四分类（`encrypted` / `corrupt` / `unsupported` / `empty`）

**验收**：一条文档从提交到取回结果全链路跑通；幂等键与排障 ID 必带（NFR-API-6）；`error.code` 能区分 `tenant_quota_exceeded` 与 `queue_saturated`。

**卡在哪**：不卡外部确认。ADR-003 已定单一形状、字段面在 `1.0.0` 冻结，本阶段按冻结后的字段面实现即可；M1 只受自身实现质量约束。

## M2 多格式与降级链

**做什么**

- 按**格式族**收敛到默认路径（01 §1.9）：文本层快路径（`pdf-inspector`/pypdf）、OCR（Tesseract/PaddleOCR CPU 插槽）与专用 TSR 插槽（当前不引入 Docling/TableFormer，待基准证明必要后单独评估），其余走插件
- ADR-005 分层路由：文本层 → layout 模型 → OCR → VLM，**降级按页判定而非按文件**；熔断按引擎×格式维度
- 覆盖 file-parser-api 的九类格式（pdf / image / doc / docx / pptx / xlsx / txt / mhtml / 其余 rtf·odf·epub）

**验收**：格式覆盖矩阵逐格有测试用例；同一文件不同页走不同路径的用例存在；熔断开→半开→闭的状态转换可断言。

**卡在哪**：路由阈值、熔断 N、四件套阈值都要靠基准语料标定。**Pumice 官方基准集尚未建**（NFR §12 待补第 2 条），没基准之前只能拍阈值。

## M3 离线分发

**做什么**

- ADR-008 分层镜像：默认镜像不含 VLM 权重；权重按插件分目录预置；构建期产出 linux/amd64 + linux/arm64 双架构产物
- ADR-009 准入落地：per-dependency `license_id` 白名单文件、运行期遥测面声明（默认禁出网）、SBOM + CVE 扫描进 CI 门禁（NFR-SEC-11）

**验收**：断网环境构建通过并跑通；镜像内无隐式下载路径；构造一个声明 `AGPL-3.0` 的测试依赖，断言被白名单门禁拦下。

**卡在哪**：最终依赖树的一次全量 SPDX 扫描没跑过；arm64 只有 wheel 层可装性证据、没有真机冒烟；气隙「就绪」评级基于静态分析，未在断网环境实跑（00-index §五 第 2、3 条）。

## M4 企业接入面

**做什么**

- ADR-011 契约冻结：OpenAPI 3.1 先于实现、路径版本 `/v1`、状态词表与错误 `code` 冻结；契约 diff 门禁拦住 major 级改动
- 官方 Python SDK（NFR-API-3）与 CLI（NFR-API-4）
- ADR-013 MCP server（NFR-API-2）：streamable HTTP + stdio 两种传输
- ADR-010 指标面板：解析质量指标（空结果率、乱码率、跨页连续性、降级率）是一等指标，不埋在日志里

**验收**：契约 diff 门禁能拦住 major 改动；SDK 与 CLI 覆盖同一套端点；MCP 两种传输都能列工具并调用。

**卡在哪**：客户侧 Python 版本基线未定（ADR-004 要求 ≥3.11）；NFR-API-2 目前无 ADR 归属。

## 解析能力升级（2026-12-19 复审）

依据：[11-capability-upgrade-recheck.md](research/11-capability-upgrade-recheck.md)；可直接执行的任务拆分见 [plans/capability-upgrade-tasks.md](plans/capability-upgrade-tasks.md)。

- **P0 立即做**：`pdf-inspector` 作为 PDF 第一档（MIT、无 Python 依赖），逐页 `needs_ocr` 驱动现有 OCR 升档；简单表转 `TableBlock.html`，定位文本补 `BBox`。
- **P1 立即做**：拆分 `office.py`；DOCX/PPTX 自研 OOXML 结构直读（合并单元格、标题/列表、脚注/批注、notes、隐藏页、图表等）；XLSX 用 `python-calamine` 快路径 + raw XML 精细层。
- **已决定不引入 Docling**：不使用 `docling`/`docling-slim`/TableFormer 权重，不把 `certifi`（MPL-2.0）带入默认栈；当前策略是 `pdf-inspector` + 自研 OOXML/calamine + Tesseract，保持无模型下载与气隙可用。
- **P2 可选**：RapidOCR（CPU）、PaddleOCR-VL / Unlimited-OCR（GPU）作为独立插件；不进入默认镜像；暂未接入。
- **基准**：先建最小 gold corpus 与分格式指标，再据数据决定是否推进任何增量插件；不得凭 star 或厂商自报分数拍板；Docling 不在评估/引入范围内。

## 必须由人拍板的事项

| 事项 | 归属人 | 卡住 | 默认建议 |
|---|---|---|---|
| 12 份 ADR 从「提议」转「已接受」 | 架构组 | 全部里程碑 | 逐份过 README 决策清单的「结论」列 |
| Core Schema `1.0.0` 的字段面定稿 | 架构组 | M1 | 字段面在 `1.0.0` 冻结后按 semver 演进；此后任何增删走 major 流程 |
| 表格派生视图默认开关（D3） | 架构组 | M1 | 已由 ADR-003 裁决：Markdown 派生视图默认开启、可由请求参数关闭，HTML 为主形式 |
| NFR-API-2 MCP server 的 ADR 归属 | 架构组 | M4 | 补 ADR-013，首个可用版本后 |
| 客户 Python 版本基线 | 架构组 + 客户 | M4 | 提 ≥3.11（FastAPI 0.165 与 `subprocess` `process_group` 的共同下限） |
| MinerU2.5-Pro-2604 / POI / docx4j / LibreOffice 的许可原文 | 法务 | M3 | 核实前不进白名单；MinerU 维持 AGPL 保守处理 |
| setpgid 被客户环境拒绝时的隔离方式 | 架构组 | M3 | 追认 ADR-004：保留 setsid 自动回退，取消语义与 NFR-ISO-2 一致 |

已裁决、不再重开的两项：**句级定位端点**首发不做（ADR-011 §五，解除条件已写明：消费方书面确认消费并给出验收用例）；**表格主形式**为 HTML（ADR-003，Markdown 只作派生视图）。

## 明确不在路线图内

- **不是 1:1 复刻 file-parser-api 的 9 个 parser**——按格式族收敛到 3 条路径 + 插件（01 §1.9）。这是相对基线的核心架构差异，不是范围压缩。
- **不内置 MinerU / Marker / PyMuPDF / LibreOffice**（ADR-009 例外通道）：客户点名才走独立可选插件包，自备权重与许可义务。
- **不做 gRPC 对外接口**（ADR-011）：全链路 REST。
- **不承诺任何特定引擎的专有 schema**（licenses §七.2）：Core Schema 是唯一对外格式，DoclingDocument 作参考实现而非 wire format（ADR-003 方案 D 已否决）。
