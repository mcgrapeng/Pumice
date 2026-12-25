# Pumice 架构决策记录（ADR）

状态取值：`提议` / `已接受` / `已废弃` / `被 ADR-xxxx 取代`
每份 ADR 落在同目录，文件名 `ADR-xxxx-<短横线英文标题>.md`。

决策依据来自三份前置文档，引用它们而不是复述内容：

- [../baseline-file-parser-api.md](../baseline-file-parser-api.md) — 对标基线的能力、缺陷与生产事故
- [../non-functional-requirements.md](../non-functional-requirements.md) — 可验证的非功能需求，ADR 的验收依据
- [../research/00-index.md](../research/00-index.md) — 开源生态调研汇总（12 份调研的索引与交叉结论）

各 ADR 可直接引用单篇调研，不必经过汇总：

| 调研 | 主题 | 主要支撑的 ADR |
|---|---|---|
| [01-engines](../research/01-engines.md) | 引擎全景与选型 | 002 / 004 / 005 / 009 |
| [02-schema](../research/02-schema.md) | 输出契约与 schema 版本化 | 003 / 011 |
| [03-service-architecture](../research/03-service-architecture.md) | 服务化形态与规模化 | 001 / 006 / 010 / 011 |
| [04-tables-layout](../research/04-tables-layout.md) | 表格与版面 | 002 / 003 / 005 |
| [05-frontier](../research/05-frontier.md) | 学术前沿 | 002 / 003 / 005 |
| [06-failure-modes](../research/06-failure-modes.md) | 失败模式与安全 | 001 / 002 / 010 |
| [07-airgap-readiness](../research/07-airgap-readiness.md) | 气隙离线就绪度 | 008 / 009 |
| [08-commercial-api-contracts](../research/08-commercial-api-contracts.md) | 商业云 API 契约 | 011 / 012 |
| [09-existing-contract](../research/09-existing-contract.md) | 既有系统的输出契约（反面参照与口径参照） | 003 |
| [10-language-stack](../research/10-language-stack.md) | 实现语言与服务框架选型 | 004 |
| [licenses](../research/licenses.md) | 许可证与权重准入 | 009 |
| [11-capability-upgrade-recheck](../research/11-capability-upgrade-recheck.md) | 2026-12-19 四格式能力升级复审 | 002 / 003 / 005 / 009 |
| [13-engine-frontier-2026](../research/13-engine-frontier-2026.md) | 2026-12-24 引擎前沿复审（38 个候选的许可与活跃度） | 005 / 008 / 009 |
| [14-viz-ui-libraries-2026](../research/14-viz-ui-libraries-2026.md) | 2026-12-24 解析可视化前端库选型与体积实测 | 014 |
| [15-parsing-process-viz-contracts-2026](../research/15-parsing-process-viz-contracts-2026.md) | 2026-12-24 解析过程可视化契约七问 | 003 / 010 / 011 / 012 |
| [16-benchmark-and-parity-2026](../research/16-benchmark-and-parity-2026.md) | 2026-12-24 开源基准清单与能力对标审计 | 002 / 003 / 005 |

## 决策清单

「结论」列是已定的裁决口径，各 ADR 正文必须与之一致。改结论先改本表，再改 ADR。

| ID | 决策 | 状态 | 结论 | 依赖 |
|---|---|---|---|---|
| ADR-001 | 解析内核的进程边界与隔离模型 | 提议 | 每个解析任务在独立子进程（独立进程组）内跑，cgroup 限额 + wall-clock 超时 + 内存/文件配额；引擎一律按不可信组件对待 | NFR-ISO-*, NFR-LIM-*, NFR-SEC-9/10, research/03, research/06 |
| ADR-002 | 格式插件注册表与扩展契约 | 提议 | 显式注册表为主、Python `entry_points` 为辅的双轨；每个插件须声明能力、依赖与许可，插件间不互相 import | NFR-EXT-*, ADR-001, research/03, research/04 |
| ADR-003 | 统一输出 schema 的定义与版本化策略 | 提议 | 自建 Pumice Core Schema 为唯一对外格式，**只有一种形状**：核心字段 + 扩展命名空间 + 顶层 `schema_version` 必填（semver）；不复刻任何既有字段形状、不提供兼容模式；字段面在 `1.0.0` 冻结后按 semver 演进；表格主形式 HTML，Markdown 派生视图默认开启 | NFR-CMP-*, research/02, research/04 |
| ADR-004 | 实现语言与服务框架选型 | 提议 | 服务层 Python ≥3.11 + FastAPI + uvicorn，Pydantic v2 为唯一 schema 源；内核走每任务独立子进程的 stdio 单行 JSON 协议，大结果落盘回传路径（不进管道）；翻转条件仅「内核不再是 Python」或「服务层被实测为瓶颈」 | NFR-API-1/3, NFR-CMP-2, NFR-ISO-2/5, NFR-SEC-11, ADR-001, ADR-003, research/01, research/10 |
| ADR-005 | 引擎适配层、降级链与熔断 | 提议 | 按**页**难度分层路由：文本层 → layout 模型 → OCR → VLM，逐级兜底；降级是逐页判定不是逐文件；熔断按引擎×格式维度 | NFR-AVL-*, ADR-002, research/01, research/05 |
| ADR-006 | 异步任务模型与队列实现 | 提议 | 异步为主（202 + `Operation-Location` + 轮询），同步端点是薄封装且有硬超时；队列实现抽象化可插拔 | NFR-API-5/6, ADR-004, research/03, research/08 |
| ADR-007 | 认证、授权与多租户隔离 | 提议 | API Key 与 Bearer 双模式；`tenant_id` 贯穿请求、队列消息与持久化 | NFR-SEC-1/2, research/08 |
| ADR-008 | 镜像构建、离线分发与权重预置 | 提议 | 默认镜像不含 VLM 权重；权重按插件分目录预置，镜像可离线分发；构建期即产出双架构产物 | NFR-OFF-*, ADR-004, research/07 |
| ADR-009 | 第三方组件准入与许可策略 | 提议 | 全 permissive 白名单；权重逐个核 SPDX；每依赖声明运行期遥测面；SBOM + CVE 扫描入 CI 门禁 | research/licenses.md, research/01, research/07 |
| ADR-010 | 可观测性栈与指标口径 | 提议 | OpenTelemetry + Prometheus；解析质量指标（空结果率、乱码率、跨页连续性、降级率）是一等指标，不埋在日志里 | NFR-OBS-*, research/03, research/06 |
| ADR-011 | API 契约形态与版本化 | 提议 | 对外只提供 REST，版本走 path `/v1`；gRPC 门面对外不提供；同步端点存在但有硬上限，超限自动转异步；幂等键与排障 ID 必带 | research/08, ADR-003 |
| ADR-012 | 结果持久化与对象存储抽象 | 提议 | 小结果内联响应，大结果外置对象存储（S3 兼容），列表接口分页 | NFR-API-5, ADR-006, research/08 |
| ADR-013 | MCP server 与两种传输 | 提议 | 进程内用官方 `mcp` SDK 的 `FastMCP`；工具集与 REST 端点同构不多不少；凭证从进程环境读（stdio 无 HTTP 头），streamable HTTP 另接受 REST 同源请求头；`mcp` 作可选 extra，不进核心依赖 | NFR-API-2, ADR-007, ADR-009, ADR-011 |
| ADR-014 | 解析可视化界面的前端工具链 | 提议 | React 19 + Vite 8 + Tailwind 4 + shadcn/ui + Motion 构建产物进 wheel；Node 只在开发机与 CI 编译阶段，客户机零 Node、镜像构建仍断网；产物入库并保留手写单文件回退 | UG-17.3（偏离其「不引入 Node」）, ADR-008, ADR-009, research/12 |
| ADR-015 | UI 操作台的会话认证与零 Key 闭环 | 提议 | UI 走独立前缀 `/ui/api/*`，服务端签发 HttpOnly 会话 cookie 绑定单一租户；正式 API `/v1/*` 一字不改，契约面零变化；上传默认留存原文以便画「原文 ↔ 块」对照 | ADR-007（不放松其正式面）, ADR-011, ADR-012, ADR-014 |
| ADR-016 | 引擎能力描述层 | 提议 | `PluginSpec` 增受控词表的能力声明（`capabilities` / `cost_class` / `page_select` / `protocol` / `probe`），词表集中在 `plugins/signals.py`，`register()` 校验、`_identity()` 纳入指纹、`describe_engines()` 透出；不改变路由/选择逻辑 | ADR-002, ADR-005, ADR-009, ADR-011 |
| ADR-017 | 页级预路由（策略表 + 候选计划） | 提议 | `pre_route()` 用页信号 + 策略表 + 能力声明产出逐页有序候选 `PreRoutePlan`；`router.route()` 仍走唯一执行路径、按候选排序、失败回落档位链并标 `preroute_fallback`；决策记录确定性进 `extra.engine__decision`；无信号时退回现状 | ADR-005, ADR-016, ADR-002, ADR-010, ADR-011 |

## 模板

```markdown
# ADR-xxxx: <标题>

- 状态：提议
- 日期：YYYY-MM-DD
- 决策者：

## 背景

要解决什么问题。包含约束条件（引用 NFR 编号或调研结论），不写解决方案。

## 备选方案

每个方案写：做法、优点、缺点、代价。
必须包含"维持现状/什么都不做"这一项。

## 决策

选哪个，理由是什么。

## 后果

### 正面

### 负面 / 代价

### 需要后续处理

## 验收

对应到 [../non-functional-requirements.md](../non-functional-requirements.md) 的具体条目，
以及验证手段（测试类型 / 压测 / 契约测试 / CI 门禁）。
```

## 规则

1. **一份 ADR 一个决策。** 决策捆在一起会导致后来者只推翻其中一半。
2. **必须写备选方案，包括"什么都不做"。** 没有对比的决策不是决策。
3. **后果里的负面项必须写。** 只写好处的 ADR 是宣传材料。
4. **被取代的 ADR 不删不改内容**，只在原文件顶部加 `状态：被 ADR-yyyy 取代` 并指向新文件。
5. **ADR 编号只增不减**，不复用。

## 尚未认领的 NFR

决策清单覆盖 13 份 ADR，以下 NFR 还没有归属决策，写在这里是为了不让它们悄悄消失：

| NFR | 内容 | 状态 |
|---|---|---|
| — | 无 | NFR-API-2 已由 ADR-013 认领 |
