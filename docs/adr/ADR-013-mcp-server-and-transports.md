# ADR-013: MCP server 与两种传输

- 状态：提议
- 日期：2026-12-09
- 决策者：架构组

## 背景

NFR-API-2 要求「MCP server：至少支持 streamable HTTP 与 stdio 两种传输」。
ADR-011 §一 明确把 MCP 划为「REST 之上的客户端封装，不构成第二套协议门面」，
所以它不在 ADR-011 裁决范围内，12 份 ADR 都没认领这条需求
（[README §尚未认领的 NFR](./README.md)）。本文补上这个缺口。

约束：

- ADR-011 已冻结对外协议面只有 REST `/v1`。MCP 不得成为第二套业务语义。
- ADR-007：租户只由服务端从凭证派生，跨租户读返回 404 而非 403；
  API Key 与 JWT 不得出现在日志或错误响应里。
- ADR-008：镜像可离线分发，构建期不联网。
- ADR-009：默认栈只进白名单许可组件，且 SBOM 门禁会拦未登记组件。
- ADR-004 的内核 stdio IPC 是**内部**通道，与 MCP 的对外 stdio 传输无关，
  两者不可混用。

## 备选方案

### 方案 A：官方 `mcp` Python SDK 的 `FastMCP`，进程内实现

工具函数直接调本仓库的服务装配（`Runtime`），不经 HTTP。

- 优点：零网络跳转；工具集与 REST 端点一一对应容易核对；SDK 是 MIT，
  传递依赖全在白名单许可内；streamable HTTP 与 stdio 两种传输 SDK 都给。
- 缺点：MCP 成为一个新的接入面，要单独做认证与租户隔离；
  SDK 的依赖树会让默认镜像变大（httpx、jsonschema、pydantic-settings、
  sse-starlette 等约 12 个包）。
- 代价：多一个需要长期维护的接入层。

### 方案 B：MCP server 作为独立进程，经 HTTP 调本服务

MCP 进程只做协议翻译，凭证从环境变量读，用现有 SDK 打 `/v1/*`。

- 优点：与 REST 契约零重复，认证、配额、幂等全复用现有实现；
  MCP 进程崩了不影响解析服务；镜像可分两个。
- 缺点：多一跳网络与多一份进程；stdio 场景下 MCP 进程要能连到服务，
  纯离线单机部署要自己起服务；两边版本要配套。
- 代价：部署拓扑变复杂。

### 方案 C：只做 stdio，streamable HTTP 留待后续

- 优点：工作量最小，stdio 只需一个入口。
- 缺点：不满足 NFR-API-2「至少两种传输」的字面要求，验收过不了。
- 代价：M4 验收第三条无法关闭。

### 方案 D：什么都不做

- 优点：零成本。
- 缺点：NFR-API-2 是 P1 且已在 roadmap M4 的出口条件上，
  不做等于 M4 不能验收；企业客户接 AI 助手时缺标准接口。
- 代价：roadmap 的「每条 NFR 都要落到某个里程碑的出口条件上」这条前提被破坏。

## 决策

**选方案 A：进程内实现，用官方 `mcp` SDK 的 `FastMCP`。**

理由：

1. NFR-API-2 只要求「两种传输」，没有要求独立部署形态。进程内实现是
   满足该需求的最短路径，且工具集与 REST 端点一一对应，契约漂移一眼能看出来。
2. 认证不走 HTTP 头而走工具参数与进程环境（见下），租户仍由服务端推导，
   ADR-007 的「租户不由客户端声明」不被破坏。
3. 依赖许可已逐个核过：mcp(MIT)、httpx(BSD-3-Clause)、httpx-sse(MIT)、
   jsonschema(MIT)、pydantic-settings(MIT)、sse-starlette(BSD-3-Clause)、
   attrs(MIT)、jsonschema-specifications(MIT)、referencing(MIT)、
   rpds-py(MIT)、python-dotenv(BSD-3-Clause)——全部落在
   ADR-009 的 `default_licenses` 内，逐条登记进 `config/license-whitelist.json`。

### 一、工具集：与 REST 端点同构

| MCP 工具 | 对应 REST 端点 | 语义 |
|---|---|---|
| `parse_document` | `POST /v1/parse` | 提交并等到终态，返回完整结果 |
| `submit_document` | `POST /v1/jobs` | 提交后立即返回，不等 |
| `get_job` | `GET /v1/jobs/{job_id}` | 查状态 |
| `get_result` | `GET /v1/jobs/{job_id}/result` | 取回结果 |
| `cancel_job` | `DELETE /v1/jobs/{job_id}` | 取消 |
| `list_jobs` | `GET /v1/jobs` | 列本租户任务 |
| `health` | `GET /v1/health` | 自省 |

工具集不许超出 REST 面。REST 没有的能力（改配额、删任务、跨租户查询）
MCP 也不许有——否则 MCP 就成了绕过 ADR-007 的后门。

### 二、认证：凭证从进程环境读，不作工具参数

- 两种传输共用一套凭证来源：`PUMICE_API_KEY` 或 `PUMICE_TOKEN` 环境变量，
  与 CLI（NFR-API-4）一致。stdio 传输下工具调用没有 HTTP 头，
  走环境变量是唯一能既认证又不把密钥塞进对话上下文的做法。
- streamable HTTP 传输下额外接受 `X-Pumice-Api-Key` / `Authorization` 请求头，
  与 REST 完全同源，方便同一个 AI 客户端同时接两种面。
- 认证失败时工具返回结构化错误体（`error.code` + `error.message`），
  不抛裸异常；密钥本身永不出现在任何返回体、日志或异常文本里（ADR-007）。
- **凭证是进程级而非请求级**：一个 MCP 进程一个租户。这是有意的取舍——
  stdio 传输下一个进程就是一个客户端，进程级凭证足够；多租户场景用
  streamable HTTP 的请求头。

### 三、传输

- **stdio**：`pumice-mcp` 入口，`FastMCP.run(transport="stdio")`。
  本机 AI 客户端（Claude Code、Cursor 等）直接起进程即可。
- **streamable HTTP**：挂在服务进程的 `/mcp` 路径上，与 `/v1/*` 同进程同端口，
  复用 uvicorn。这样私有化部署不需要多开一个端口，
  也不需要多一份 TLS 配置。

### 四、依赖分层：MCP 不进核心依赖

`mcp` 放进 `pyproject.toml` 的可选 extra `mcp`，不进 `dependencies`。
理由：不接 AI 助手的客户不该为它付镜像体积与许可面成本。
`config/requirements.lock.txt` 与 `config/license-whitelist.json` 同步登记，
SBOM 门禁照样核对。

## 后果

### 正面

- NFR-API-2 有了归属决策，roadmap「每条 NFR 都要落到某个里程碑」的前提成立。
- M4 验收第三条（MCP 两种传输都能列工具并调用）可测。
- 工具集与 REST 端点同构，契约漂移由测试断言，不靠人盯。

### 负面 / 代价

- 默认镜像多约 12 个传递依赖（httpx、jsonschema、pydantic-settings 等），
  镜像体积与许可面都变大。
- MCP 成为第二个接入面，认证与租户隔离要单独测一遍，不能假设
  「REST 测过了所以 MCP 也没事」。
- 凭证是进程级的：stdio 场景下同一台机器上多个租户要起多个 MCP 进程。
- SDK 的 `FastMCP` 是它自己的抽象，SDK 大版本升级可能改动工具注册方式。

### 需要后续处理

- MCP 的进度上报（`report_progress`）目前不用；等真实的长文档场景再开。
- MCP resources（把解析结果当资源暴露）暂不做——它会让「结果保留期」
  与「资源 URI 生命周期」两套语义纠缠。
- 多租户 stdio（一个进程服务多个租户）不做，见 §二 的取舍。

## 验收

- NFR-API-2：两种传输各起一次，各断言 `list_tools` 返回的工具名集合
  与本文 §一 的表一致，且 `call_tool` 调 `health` 与 `parse_document` 都成功。
- ADR-007：无凭证时所有工具返回 `error.code = "unauthorized"`；
  返回体与日志里不出现密钥原文。
- ADR-011：工具集与 REST 端点的对应关系由测试断言，新增 REST 端点而
  不加 MCP 工具时测试提醒。
- ADR-009：`pumice-sbom check` 在装了 mcp extra 的环境里通过。
