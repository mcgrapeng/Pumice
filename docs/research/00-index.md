# 00 · 开源解析生态调研汇总索引

调研日期：2026-12-05。11 份调研，每份各自去一手来源取证（上游仓库源码与 LICENSE 原文、官方文档、模型卡元数据、GitHub API 统计、公开 issue 与 PR、arXiv 摘要、OSV 公告）。二手对比文章一律未采信；厂商自测数据在原文处标注为「自测」。

2026-12-19 增补 [11-capability-upgrade-recheck](11-capability-upgrade-recheck.md)：围绕 PDF / DOCX / PPTX / XLSX 的免费、活跃开源项目做复审，补充 `pdf-inspector`、`Docling`、`Unlimited-OCR`、`kensaku` 等候选，并给出可直接拆解的改造任务（见 [../plans/capability-upgrade-tasks.md](../plans/capability-upgrade-tasks.md)）。

2026-12-24 增补四份，分别对应四条独立课题：

- [13-engine-frontier-2026](13-engine-frontier-2026.md)：引擎前沿复审——38 个候选项目逐个核 stars / 最近 push / release / 代码许可 / 权重许可，定「默认栈 / 可选插件 / 仅借鉴 / 否决」四档。结论：**默认栈仍是 `pdf-inspector` + calamine/自研 OOXML**；权重侧的硬雷（Marker/Surya 的 modified OpenRAIL-M、PDF-Extract-Kit 的 AGPL）逐条标了出处。
- [14-viz-ui-libraries-2026](14-viz-ui-libraries-2026.md)：解析可视化的前端库选型——本机实跑 esbuild 测体积、拷贝 `frontend/` 实测 `vite build`。结论：**不必再加重型库**，缺的是用法；两笔具体收益是 ECharts 按名导入（gzip −166.4 KB）与 pdf.js `TextLayer`（文本可选中/可搜索）；并查出 pdf.js 的 `cmaps`/`standard_fonts`/`wasm` 一个都没进产物——CJK 非嵌入字体与 JPEG2000 扫描件会渲染空白。
- [15-parsing-process-viz-contracts-2026](15-parsing-process-viz-contracts-2026.md)：「解析过程可视化」的服务端契约七问（逐页进度事件、耗时落点、降级守恒式、OTel span、ArtifactRef、失败分类、trace 后端），逐问给了方案与依据。
- [16-benchmark-and-parity-2026](16-benchmark-and-parity-2026.md)：开源基准清单与 `file-parser-api` 能力对标审计——哪些基准样本可再分发、哪些指标依赖 LLM judge，以及基线第 2/4 节逐条对回 Pumice 现状。

本文件只做三件事：列出各调研的主结论、指出多份调研独立指向同一结论的地方、列出会改变架构的分歧点。具体证据在单篇调研里，ADR 引用单篇而不是复述本文件。

## 一、调研清单

| 编号 | 主题 | 主结论 | 主要支撑的 ADR |
|---|---|---|---|
| [01-engines](01-engines.md) | 引擎全景对比 | Docling 格式覆盖最全且许可干净；PyMuPDF 是 AGPL 禁入默认依赖；生产范式是分层路由 | 002 / 004 / 005 / 009 |
| [02-schema](02-schema.md) | 输出契约与 schema 演进 | 业界没有统一 schema，只有三层碎片；坐标口径不统一是最大雷；DoclingDocument 表达力最强但不适合直接当线上 wire format | 003 / 011 |
| [03-service-architecture](03-service-architecture.md) | 服务化形态 | API 层与解析层必须分离；四种任务模型；四种插件注册机制 | 001 / 002 / 006 / 010 / 011 |
| [04-tables-layout](04-tables-layout.md) | 表格与版面 | TSR 是独立模型任务；HTML 是唯一无损表格中间格式；Office 必须结构直读 | 002 / 003 / 005 |
| [05-frontier](05-frontier.md) | 学术与生产前沿 | 0.9B–3B 专用文档模型已在综合基准上超过通用大 VLM；结构保真比多认几个字更影响 RAG | 002 / 003 / 005 |
| [06-failure-modes](06-failure-modes.md) | 失败模式 | 上游没有统一安全基线；「成功但无内容」是跨引擎通病 | 001 / 002 / 010 |
| [07-airgap-readiness](07-airgap-readiness.md) | 气隙离线就绪度 | docling 离线就绪度最高；PaddleOCR 是离线镜像范本；unstructured 默认发遥测 | 008 / 009 |
| [08-commercial-api-contracts](08-commercial-api-contracts.md) | 商业云 API 契约 | 18 条业界共通惯例；提交 202 + 轮询地址是共识 | 007 / 011 / 012 |
| [09-existing-contract](09-existing-contract.md) | 既有系统的输出契约 | 250 平铺字段是平铺式 schema 的典型样本；chunk 阶段只读约 28 个；`extra` 被引用 149 次——反面教材与口径参照 | 003 |
| [10-language-stack](10-language-stack.md) | 实现语言与服务框架 | 内核语言已被生态锁死在 Python；服务层选 Python+FastAPI，Rust/Go 因双运行时税落选 | 004 |
| [licenses](licenses.md) | 许可与权重准入 | 雷区在模型权重不在代码；存在一条全 permissive 默认栈 | 009 |
| [11-capability-upgrade-recheck](11-capability-upgrade-recheck.md) | 2026-12-19 能力升级复审 | `pdf-inspector` + calamine/自研 OOXML 为落地主线；**Docling 已决定不引入**；OCRia/Unlimited-OCR 仅可选 | 002 / 003 / 005 / 009 |
| [13-engine-frontier-2026](13-engine-frontier-2026.md) | 2026-12-24 引擎前沿复审 | 38 个候选逐个核许可与活跃度；默认栈仍是 `pdf-inspector` + calamine；**权重侧的雷在模型不在代码**（Marker/Surya 的 modified OpenRAIL-M、PDF-Extract-Kit 的 AGPL）逐条标出处 | 005 / 008 / 009 |
| [14-viz-ui-libraries-2026](14-viz-ui-libraries-2026.md) | 2026-12-24 可视化前端库选型 | **不必再加重型库**，缺的是用法；ECharts 按名导入 gzip −166.4 KB；pdf.js `TextLayer` 补上文本可选中/可搜索；`cmaps`/`standard_fonts`/`wasm` 未进产物导致 CJK 与 JPEG2000 渲染空白 | 014 |
| [15-parsing-process-viz-contracts-2026](15-parsing-process-viz-contracts-2026.md) | 2026-12-24 解析过程可视化契约 | 逐页进度是 `JobEvent` 超集；**耗时不进输出**（破坏可复现）；`RouteOutcome` 补 `tiers[]`+`pages[]`+守恒式；OTel 五层 span；trace 后端**不随镜像发**（Grafana/Tempo 是 AGPL） | 003 / 010 / 011 / 012 |
| [16-benchmark-and-parity-2026](16-benchmark-and-parity-2026.md) | 2026-12-24 基准与对标审计 | 可再分发的开源基准清单与各自指标实现；哪些指标依赖 LLM judge 不能当门禁；基线第 2/4 节逐条对回 Pumice 现状 | 002 / 003 / 005 |

配套的前置文档（非调研）：[../baseline-file-parser-api.md](../baseline-file-parser-api.md) 是对标基线，[../non-functional-requirements.md](../non-functional-requirements.md) 是 76 条可验证 NFR，分 10 个硬需求域加性能目标域。

## 二、多份调研独立指向的结论

这些是交叉验证后置信度最高的部分，每条都有两处以上独立取证。

| # | 结论 | 交叉来源 | 对应 ADR |
|---|---|---|---|
| X1 | **没有单一神引擎，生产形态是按页难度分层路由**：文本层 → layout 模型 → OCR → VLM，逐级兜底 | 01 §结论2、03 §2.2、05 §一、04 §3.3 | 005 |
| X2 | **表格是全行业共同短板**，必须单独看 TEDS 分项，不能看综合分 | 01 §结论8、04 §一/§五、05 §三 | 002 / 005 |
| X3 | **引擎必须当作不可信组件**：预算、隔离、断言全部在 Pumice 边界自建 | 03 §五、06 全篇、01 §1.8 | 001 |
| X4 | **「成功但无内容」是跨引擎通病**，形态一致（exit 0 + 空输出），只能在出口拦截 | 06 §三、01 §1.7 | 001 / 010 |
| X5 | **工业服务形态是 API + 队列 + Worker**，同步端点只是薄封装 | 03 §二/§任务模型、08 §三 C1–C3 | 006 |
| X6 | **许可雷区在模型权重，不在代码**：Marker/Surya 权重 OpenRAIL-M 带 $5M 门槛与 Output 传染，MinerU2.5 与 PDF-Extract-Kit 权重 AGPL-3.0，PyMuPDF 代码本身 AGPL | 01 §结论5/6、05 §结论8、07（Marker 条目）、licenses 全篇 | 009 |
| X7 | **气隙可行但必须预置 + 逐依赖核对遥测**：unstructured 在 import 阶段就外联，MinerU 与 vLLM 遥测默认开 | 07 全篇、licenses §七 | 008 / 009 |
| X8 | **Office 必须结构直读，不能渲染再识别**；openpyxl 必须 `read_only` + 行列配额 | 04 §七、06 §四、01 §1.9 | 002 |
| X9 | **结构保真对 RAG 的边际收益大于单字识别率**；阅读顺序与标题层级的优化优先级应高于 OCR 字符准确率 | 05 §四、09 字段消费画像 | 003 |
| X10 | **0.9B–3B 专用文档模型已够用**，私有化不必绑 7B GPU，与「无 GPU 硬依赖」不冲突 | 05 §五、01 §结论4/§1.6 | 004 / 005 |
| X11 | **坐标口径跨引擎不统一是最大雷**：Docling 是 `l,t,r,b` + `coord_origin`，DocVortex 严格 0..1，content_list v1 是 0..1000 整数，pdfplumber 是绝对点值 | 02 §结论2、08 §三 C7/C8、09 §坐标语义 | 003 |
| X12 | **schema 应以「消费方真正需要什么」定，而不是「解析器能产出什么」定**：上游为通用性保留的字段在 chunk 阶段被丢弃（Unstructured 明确 DROP 坐标与置信度；Docling chunker 把 `schema_name/version/origin` 排除出 embedding 文本） | 02 §结论7、09 §字段消费画像 | 003 |

## 三、需要 ADR 裁决的分歧与开放项

| # | 分歧 | 各方主张 | 裁决归属 |
|---|---|---|---|
| D1 | **对外接口协议**：全部调研的外部生态都是 REST；Pumice 内部链路用什么协议 | 08：业界 4/4 家用 REST。03 §7.1：无一家上游用 gRPC。09 一手核验的既有事实链路（file-parser-api → synapse）走的也是 HTTP + multipart（`settings.rs:938` 的 `api_uri` 指向 `/text-extraction`，`remote_parser.rs:1030-1031` 组 multipart），全链路无 gRPC——文档解析领域没有「内部链路上 gRPC」的先例 | ADR-011，决定是否双协议 |
| D2 | **中间表示**：用 DoclingDocument 作 canonical，还是自建 | 01 §1.4 给 DoclingDocument 三星；02 §结论8 认为其 round-trip 会丢 confidence 与 MinerU 特有字段，且 `extra="allow"` 命名空间与 Pumice 主动丢弃 extras 的策略冲突，建议自建薄 IR + Docling 作参考实现；09 指既有 250 字段契约已是事实标准且被 Rust 侧硬消费 | ADR-003 |
| D3 | **表格输出主形式**：HTML（无损）还是 Markdown（通用但丢合并） | 04 §2.1 的保真度矩阵 | ADR-003（已裁决：HTML 为主形式，Markdown 派生视图默认开启） |
| D4 | **VLM 权重是否内置**：0.9B 级模型质量够、但 Granite-Docling 之外的权重许可与体积需逐个核 | 05 §五支持；licenses §五列的可用权重只有 Apache/CDLA 系 | ADR-008 / 009 |
| D5 | **坐标与页码双轨**：既有契约是归一化 0.0~1.0 + `page_number` 0-based + `page_label` 1-based，商业云多数是 1-based 页码 | 09 §坐标语义；08 §三 C7/C8 | ADR-003 / 011（已裁决：保留双轨） |
| D6 | **同步端点是否存在**：业界 4/4 提供同步与异步两条路，但同步有硬超时（docling-serve `max_sync_wait` 120 秒） | 08 §五 5.1 建议同步 + 异步并存 | ADR-011 |

## 四、12 个 ADR 的决策输入

每个 ADR 的问题陈述与候选选项。详细取舍在 ADR 正文。

| ADR | 决策问题 | 候选选项 | 依据 |
|---|---|---|---|
| 001 | 解析内核跑在同进程、进程池还是独立容器 | 同进程库调用 / 进程池 worker / 独立容器 | X3、03 §3.1、06 §九防御矩阵、NFR-ISO-*、NFR-SEC-10 |
| 002 | 格式插件如何注册与扩展 | entry_points / 装饰器 / 显式注册表 / 混合 | 03 §四（Unstructured 装饰器、Docling pluggy、Tika SPI、MinerU 硬编码表）、NFR-EXT-* |
| 003 | 输出 schema 的形状与版本化 | 完整复刻既有 250 字段 / 只输出消费方在读的那 20 个 / 核心+扩展命名空间+`schema_version`（单一形状）/ 自建薄 IR + DoclingDocument 作参考实现 / 直接用 DoclingDocument | 02 §结论2/7/8/9、09 §八（作选型参考，不作约束）、X9、X11、X12、D2、D3、D5 |
| 004 | 实现语言与服务框架 | Python ≥3.11 + FastAPI + uvicorn（Pydantic v2 单 schema 源）；内核走每任务子进程 stdio 单行 JSON，大结果落盘 | [10-language-stack](10-language-stack.md) 全篇、ADR-001/002/003、NFR-API-1/3、NFR-CMP-2 |
| 005 | 引擎降级链与熔断策略 | 分层路由链的具体顺序与熔断阈值 | X1、X2、X10、01 §四、04 §对 Pumice 的含义 |
| 006 | 任务模型与队列实现 | 同步 + 异步 + 轮询（+ WebSocket/webhook 可选）；队列选型 | X5、08 §三、D6 |
| 007 | 认证与多租户 | API Key / Bearer / JWT；租户隔离粒度 | 08 §三 C11/C15、NFR-SEC-1/2 |
| 008 | 镜像构建与离线分发 | 分层镜像、权重预置目录、离线包流程、双架构 | 07 全篇、X7、D4 |
| 009 | 第三方组件准入 | 全 permissive 白名单 + 权重逐个 SPDX + 遥测面声明 | X6、X7、licenses 全篇 |
| 010 | 可观测性栈与指标口径 | OTel + Prometheus；解析质量指标自建 | 03 §六、X4、NFR-OBS-* |
| 011 | API 契约形态与版本化 | 18 条业界惯例的取舍；REST / gRPC；版本位置；是否保留句级定位端点 | 08 §三/§五、02 §结论10、D1、D5、D6 |
| 012 | 结果持久化与对象存储 | 内联 / 分页 / 外置对象存储 | 08 §三 C18、08 §四 9、NFR-API-5 |

## 五、这份调研没有回答的问题

1. **跨引擎的同基准准确率没有可信数字。** 现有 pg/s 与准确率几乎全是厂商自测或单方榜单。在自建基准集跑出同机同语料对比之前，任何选型文档都不应写「A 比 B 准」。基准集最小构成见 01 §3.4。
2. **没有做真实气隙实机复现。** 07 的「就绪」评级基于上游文档与 Dockerfile 静态分析，未在断网环境实跑。
3. **arm64 只有 wheel 层可装性证据，没有真机冒烟。** 07 §五 的实测覆盖 PyPI wheel 可得性，未验证目标基础镜像的 glibc 与 Python 标签组合。
4. **09 号调研的字段消费画像只能当选型参考，不能当契约依据。** 「约 28 个字段」来自 synapse 全仓引用计数，chunk 路径上的实际读取点尚未逐行确认。Pumice 不承接既有消费约束，ADR-003 因此不把这份画像当字段面的依据。
5. **阿里云 REST 参考未取到**，08 用官方 SDK 源码佐证其全同步路线，属替代证据。
6. **MinerU 的许可定性未做法务复核**，licenses §八 保留了这条待办。
7. **句级定位没有业界规范可抄。** 02 §结论10 指出 file-parser-api 的 `/locate-sentence` 是本仓一手设计，四种失败语义与 UTF-16 半开区间都无上游先例；ES/OpenSearch 也没有权威的 citation 字段规范。ADR-011 已裁定首发不提供该端点，只保留 schema 层的定位字段。

## 六、证据可信度分层

调研结论按证据强度分三档，引用时不要混用：

| 档 | 含义 | 例 |
|---|---|---|
| **已核验** | 一手来源逐字核对过，能复现取证路径 | 各仓 LICENSE 原文字节数与首行、HF 模型卡 license 字段、PyPI wheel 文件名、OSV 公告 ID、上游 issue/PR 编号 |
| **文档声称** | 上游官方文档或 Dockerfile 写了，但未实跑 | docling-serve 镜像体积、MinerU 离线命令链、vLLM 遥测三重开关 |
| **厂商自测** | 利益相关方自己跑的数字 | Marker 的 pg/s、Unstructured 的表格准确率 0.426、OmniParseBench 分数 |

单篇调研的「存疑与未查到」小节逐条列了各自属于哪一档。
