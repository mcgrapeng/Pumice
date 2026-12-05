# ADR-011: API 契约形态与版本化

- 状态：提议
- 日期：2026-12-05
- 决策者：待定（架构组）

## 背景

Pumice 要对外暴露解析能力，必须先定：协议长什么样、版本放哪、同步还是异步、错误与幂等怎么表达。约束条件：

- NFR-API-1：REST over HTTP，OpenAPI 3.1。
- NFR-API-5：同步与异步两种任务模型；NFR-API-6：同一 idempotency key 重复提交返回同一任务。
- NFR-CMP-1..5：`schema_version`、OpenAPI 先行、破坏性变更流程、字段兼容规则、诊断信息结构化。
- [../research/08-commercial-api-contracts.md](../research/08-commercial-api-contracts.md) §三给出 18 条业界共通惯例 C1–C18（四家商业云横向对照）；结论要点 2：提交异步 = 202 + 显式轮询地址；结论要点 7：版本放 query `api-version` 或 path `/v1` 是唯二主流。
- [../research/00-index.md](../research/00-index.md) 分歧 D1（对外 REST vs 内部 gRPC）、D5（坐标与页码双轨）、D6（同步端点是否存在）；开放项 7：句级定位无业界规范、无下游消费确认。
- [../research/03-service-architecture.md](../research/03-service-architecture.md) §2.3：docling-serve 的同步端点是「入队 + 轮询等待，`max_sync_wait` 默认 120 秒，超时 504」，且超时后任务可能仍在后台跑；§7.1：gRPC 上游零先例，「优先 REST」。
- [../research/09-existing-contract.md](../research/09-existing-contract.md)：既有生产者 file-parser-api 是 Python/FastAPI，消费者 synapse/loom 是 Rust，两侧通过 JSON 字段契约（`ParsedFileMetadata`）耦合，全篇无 gRPC；§六：既有契约最大缺陷是没有 `schema_version`。

## 备选方案

### 方案 A：什么都不做（实现即契约）

- 做法：不写 OpenAPI、不做版本化，接口形状随实现漂移（对标 file-parser-api 现状：全仓无 `schema_version`，无契约测试）。
- 优点：首发最快，零规范成本。
- 缺点：违反 NFR-CMP-1/2（硬需求）；下游 Rust 侧只能靠「字段存在则用」碰运气（09 §六）；破坏性变更无预警通道。
- 代价：每次改接口都要全链路人工排查谁在消费，09 记录的 250 字段历史包袱就是这么长出来的。

### 方案 B：双协议，REST 对外 + gRPC 同时提供

- 做法：同一业务逻辑暴露 REST 与 gRPC 两套门面，内部服务间走 gRPC。
- 优点：理论上传输效率更高、强类型契约可生成桩代码；满足 D1 中「内部链路已是 gRPC」的主张。
- 缺点：03 §7.1 全部上游零 gRPC 先例，外部生态 4/4 是 REST（08）；双门面 = 双份序列化层、双份鉴权中间件、双份契约测试；09 显示下游本来就是 HTTP/JSON 事实契约，gRPC 没有现成消费方。
- 代价：ADR-007 的认证、租户上下文、幂等语义要在两个协议上各实现一遍；03 存疑 6 明确「gRPC 收益未做基准测试，瓶颈在解析不在传输」。

### 方案 C：只做异步（Azure 形态），无同步端点

- 做法：所有提交恒返回 202，客户端一律轮询。
- 优点：只有一条任务路径，无超时竞态；Azure 已验证此形态可行。
- 缺点：08 C1 是 4/4 惯例（Azure 例外靠 SDK 内部轮询抹平）；NFR-API-5 明确要求同步与异步两种模型；小文件、交互式调试场景被迫轮询，体验与集成成本都差。
- 代价：CLI（NFR-API-4）与内部联调全要自带轮询循环；客户既有「一次调用拿结果」的集成代码接不进来。

### 方案 D：REST 单协议 + path `/v1` + 同步/异步并存（同步超限转异步）+ 幂等键与排障 ID 必带

- 做法：对外只提供 REST（OpenAPI 3.1 描述）；版本走 path `/v1`；同步与异步端点成对、共用同一份结果 schema；同步有硬上限，超限自动转异步；请求带 `Idempotency-Key`，响应带排障 ID。18 条惯例逐条裁决（见「决策」表）。
- 优点：对齐 08 的最大公约数形态，客户既有集成代码的分支逻辑（读头还是读 body、状态词表、错误结构）可以照抄主流；NFR-API-1/5/6、NFR-CMP-1..4 一次落位；单协议使 ADR-007 的认证只做一遍。
- 缺点：同步端点引入第二条语义路径（硬超时、转异步的响应形状分叉）；幂等键需要持久化去重状态；状态词表一旦发布就被客户代码 switch，改不动（08 结论要点 4）。
- 代价：见「后果」负面项。

## 决策

采纳方案 D，与 [README.md](README.md) 决策清单 ADR-011 行一致：**对外只提供 REST，版本走 path `/v1`；gRPC 门面对外不提供；同步端点存在但有硬上限，超限自动转异步；幂等键与排障 ID 必带。**

### 一、端点面（首发）

| 方法 | 路径 | 说明 |
|---|---|---|
| `POST` | `/v1/parse` | 同步解析；超同步硬上限自动转异步（见下） |
| `POST` | `/v1/jobs` | 异步提交 → 202 + `Operation-Location` 头 + body `jobId` 双份地址 |
| `GET` | `/v1/jobs/{job_id}` | 轮询：状态 + `status=succeeded` 时内联结果（单跳取结果，08 §四 2） |
| `DELETE` | `/v1/jobs/{job_id}` | 取消 |
| `GET` | `/v1/jobs/{job_id}/result` | 大结果分页/外置取回，阈值与存储形态归 ADR-012 |
| `GET` | `/v1/health`、`/v1/version` | 自省；是否免认证见 ADR-007 后续处理 |

不做首发：webhook 订阅（AWS SNS 形态的私有化等价物）、WebSocket 进度推送——待真实需求触发再开。MCP（NFR-API-2）、Python SDK（NFR-API-3）、CLI（NFR-API-4）是 REST 之上的客户端封装，不构成第二套协议门面，不在本 ADR 裁决。

### 二、同步端点的硬上限与转异步

- 同步端点内部仍走队列（X5：工业形态是 API + 队列 + Worker，同步只是薄封装；03 §2.3 docling-serve 同款实现）。
- 硬上限 = 同步等待上限，取值对齐 NFR-LIM-9 的单次解析墙钟 120 s：入队后在等待窗内完成 → 200 内联结果；窗内未完成 → **返回 202 + `Operation-Location`，自动转为异步任务**（不返回 504 让客户端猜）。08 C1 满足，且避开 03 §2.3 记录的 504 后任务仍跑、客户端以为失败的坑。
- 文件体积超 NFR-LIM-1（500 MB）直接 413，不属于「转异步」——那是拒绝不是改道。
- **202 一律视为「尚未终态」，客户端必须轮询到 `succeeded` / `failed` 再取结果。** 这条同时覆盖两条转异步触发路径：① 等待窗内未完成（本文档口径）；② 任务已完成但结果超内联阈值 `result_inline_max_bytes`（ADR-012 的外置路径）。客户端不区分这两条路径——都收到同一个 202 + `Operation-Location`，都必须轮询终态后经 `GET /v1/jobs/{job_id}/result` 取回。这样 OpenAPI 只有一套「202 之后该做什么」的语义，客户端实现不会因为「已跑完但太大」而误判。

### 三、18 条惯例逐条裁决

| # | 惯例 | 裁决 | 理由 |
|---|---|---|---|
| C1 | 同步+异步并存，共用结果 schema | 采纳 | 08 4/4；NFR-API-5 硬需求；客户端解析结果的代码两条路复用（08 §四 5） |
| C2 | 202 + 显式轮询地址 | 采纳 | 08 4/4；头（`Operation-Location`）与 body（`jobId`）双给，兼容只读头与只读 body 两类客户端（08 §5.2 差异化） |
| C3 | 轮询期间 HTTP 恒 200 | 采纳 | 08 4/4；业务成败只在 body 状态字段 |
| C4 | 字符串状态枚举（running/succeeded/failed 至少三态） | 采纳 | 08 3/4；拒绝百度数字 1/2/3（08 结论要点 4：状态词表是客户 switch 的对象，选一套就别改） |
| C5 | 失败详情与状态同处一个响应体 | 采纳 | 08 4/4；不靠 HTTP 状态码表达业务失败 |
| C6 | 每元素 0..1 置信度 | 采纳（字段定义归 ADR-003） | 08 4/4；本 ADR 只锁「契约含置信度」，形状由 ADR-003 裁 |
| C7 | page 为根、页码 1-based | **部分采纳** | 09 §二硬约束：`page_number` 0-based、`page_label` 1-based 字符串，下游 Rust 已硬编码，改了直接打断 synapse/loom——**保留双轨**（D5 裁决：对外两字段都给，文档标明语义）；满足人类可读 1-based 的部分由 `page_label` 承担 |
| C8 | 至少一套 0..1 归一化坐标 | 采纳 | 08 3/4；09 §二硬约束归一化 0.0~1.0，坐标口径细节归 ADR-003 |
| C9 | 全局 `content` + span/textAnchor 回指 | 采纳 | 08 2/4（Azure/Google）；RAG 高亮刚需，08 §5.4 草案已含 |
| C10 | 结构化错误体（code + message） | 采纳 | 08 4/4；code 用稳定字符串，不用百度纯数字（08 §5.6 非目标） |
| C11 | 排障 ID | **必带（README 已定）** | 08 4/4；百度 `log_id` 是唯一被文档明确定位为排障句柄的字段（08 §四 11）；每个响应体与错误体带 `requestId`，并进结构化日志（NFR-OBS-2） |
| C12 | JSON base64 / URL 引用，不用 multipart | 采纳为**目标形态**，但首发保留 multipart 兼容入口（见下方「既有 multipart 消费者的迁移路径」） | 08 4/4 无一家用 multipart；代价：500 MB 文件 base64 后请求体约 667 MB，网关 `client_max_body_size` 必须同步放宽，大文件走 URL 引用路径。**注意**：既有唯一消费者 synapse 用的是 multipart（09 §10.1/10.2 一手核验：`POST /text-extraction` + `multipart::Part::stream` + `Form::new().part("file", part)`），不能一刀切 |
| C13 | 大小限制写进接口文档 | 采纳 | 08 4/4；NFR-LIM-* 默认值进 OpenAPI 参数描述，超限返回 413 + 明确错误码 |
| C14 | 版本放 query `api-version` 或 path `/v1` | 采纳 path `/v1`（README 已定） | 08 4/4 只有这两种主流；path 形态对私有化客户更直观，且与既有 `/v1` 生态（docling-serve、MinerU）一致 |
| C15 | Bearer 或静态 Key Header | 采纳，归 ADR-007 双模式 | 08 3/4；SigV4 不做（08 结论要点 8） |
| C16 | `Retry-After` 或等价轮询间隔指引 | 采纳 | 08 只有 Azure 明确给，但是成本最低的兼容项（08 结论要点 3）；202 与轮询响应都给 |
| C17 | 幂等键，同键同任务，参数冲突报错 | **必带（README 已定）** | 08 仅 AWS 正式做了（C17，1/4），但弱网重发是刚需；Header `Idempotency-Key`（1–64，`^[a-zA-Z0-9-_]+$`，对齐 AWS `ClientRequestToken` 规格）；作用域 = **租户 + 端点 + 键**（与 ADR-007 凭证→tenant 解析一致）；参数指纹不一致 → 409 |
| C18 | 结果可分页或可外置 | 采纳（契约允许，实现归 ADR-012） | 08 2/4；默认内联 + 超限分页/外置，不做 Google 式「结果必写对象存储」（私有化客户内网未必有 S3，08 §5.1 差异化） |

明确不做（非目标）：multipart/form-data（**首发作为 deprecated 兼容入口保留，见下**）、S3-only 输入、数字状态枚举、百度式 query `access_token`、AWS SigV4、Google `done: bool`、默认写对象存储取结果、首发 webhook/WebSocket。

**既有 multipart 消费者的迁移路径与兼容期**（补 C12 与 09 §10.1/10.2 的冲突）：

- 09 一手核验：现有唯一消费者 synapse 用 `multipart/form-data` 向 `POST /text-extraction` 提交文件，请求编码是既有事实契约的一部分。Pumice 首发直接只收 JSON 会打断这条链路，而 Pumice 的定位是「无缝接入」，不是「要求下游先改造」。
- **决策**：`POST /v1/parse` 与 `POST /v1/jobs` **同时接受** `multipart/form-data` 与 `application/json` 两种请求编码。multipart 入口在 OpenAPI 里标 `deprecated: true`，响应体带 `Deprecation` 头与迁移指引；JSON 入口是目标形态。两者返回**完全相同**的响应 schema（ADR-003 的 Core Schema），不存在两条结果路径。
- **兼容期终止条件**（满足任一即下线 multipart 入口）：① synapse 迁到 JSON 或 URL 引用形态并经 owner 确认；② 下一个大版本（`/v2`）发布。multipart 入口下线写进发布说明。
- **代价**：首发多一个请求解码分支与一条契约测试用例；multipart 的 500 MB 上限与 base64 的 667 MB 请求体两个问题同时存在（ADR-012 已把大结果外置，但**请求方向**的大文件仍需 multipart 或 URL 引用）。不裁掉 multipart 的理由是：无它则 Pumice 首发无法被现有下游直接接入，「无缝接入」这条硬要求落空；裁掉的代价是下游必须先改造，与硬要求相悖。

**两个 429 必须用 `error.code` 分开**（C10 与 ADR-007 的接口）：429 在 Pumice 里有两种完全不同的成因，客户端的处置动作相反，合并成一个码会让客户端无法自动决策。

| `error.code` | 成因 | 依据 | 客户端应有的动作 |
|---|---|---|---|
| `tenant_quota_exceeded` | 租户自身的配额/速率超限 | ADR-007 的租户级授权与配额 | 降低提交速率；`Retry-After` 给配额重置时刻而非退避秒数 |
| `queue_saturated` | 系统侧队列已满（背压） | NFR-PERF-7「队列满时返回 429，不无限堆积」 | 指数退避重试；`Retry-After` 给建议退避秒数（C16 的轮询间隔指引同源） |

两者 HTTP 状态码都是 429，但**错误码字符串不同**，OpenAPI 里以 `oneOf` 枚举固化，客户端可按 `error.code` 分支。

### 四、gRPC：对外不提供，内部也暂不做

- **对外**：不提供 gRPC 门面（README 已定）。外部生态 4/4 是 REST（08），没有客户在等 gRPC。
- **内部（D1 裁决说明）**：synapse / loom 也不是刚需。09 一手核验：生产者 file-parser-api 是 REST/FastAPI，消费者 synapse/loom 是 Rust，双方耦合在 JSON 字段契约（`ParsedFileMetadata`，254 个 `pub` 字段 + `#[serde(default)]`）上，**全篇无 gRPC**；03 §7.1 亦记录「gRPC 上游都没有」。内部链路本来就是 HTTP/JSON，gRPC 不是既有事实的一部分。
- **重启本决策的触发条件**（满足任一则新开 ADR 修订，不改本 ADR 结论列）：
  1. 基准测试证实传输耗时在调用 p99 中占比 > 10%（03 存疑 6：瓶颈在解析不在传输，未做过基准）；
  2. synapse / loom owner 明确要求 gRPC 强类型契约，且 OpenAPI → Rust 代码生成无法满足；
  3. 内部部署出现真实的 gRPC 服务网格（即 D1 所称「内部链路已是 gRPC」成为可核验事实——当前 09 无此证据）。

### 五、句级定位端点：不做

`POST /v1/locate-sentence` 类端点**首发不提供**，理由：

1. 外部生态无先例：08 四家均无句级定位；02 §结论10 与 §4.5 确认主流 schema 只有块级 `charspan`/`page_number`/bbox，file-parser-api 的 `/locate-sentence`（四失败语义 `not_found`/`ambiguous`/`no_text_layer`/`scan_truncated` + UTF-16 半开区间 + 基底凭据）是本仓一手设计，无上游可抄。
2. 下游消费未确认：00-index 开放项 7 明确「ADR-011 若决定保留该端点，只能靠下游是否存在消费者来证价值」；09 §八的待确认清单里也没有消费方为该端点背书。
3. 无消费者的端点是纯负债：四失败语义、`compact_with_index` 匹配口径、基底凭据校验的实现与回归测试全要维护，却没有任何调用方。

保留的资产：句级定位的**设计原则**（UTF-16 半开区间、四失败语义不合并、基底凭据）进 ADR-003 的 schema 字段（`char_start`/`char_end`/`char_basis`/`char_basis_length`/`char_basis_sha256` 已在 02 §5.1 骨架里），端点层等触发条件满足再开——触发条件：synapse/loom owner 或明确的引用定位产品需求方书面确认消费，且给出失败语义的验收用例。

## 后果

### 正面

- 单协议 + path `/v1` 使 NFR-API-1、NFR-CMP-1..4 一次落位，OpenAPI 3.1 成为唯一契约源（NFR-CMP-2）。
- 同步/异步成对 + 共用结果 schema，覆盖 08 C1/C2/C3/C5 的全部主流分支，客户集成代码可照抄 Azure/Google 形态。
- 幂等键 + `requestId` 把弱网重发与报障定位写进契约（C11/C17），报障只需贴一个 ID。
- 砍掉句级定位端点，首发契约面减一个高维护端点，且不损失 schema 层的定位字段。

### 负面 / 代价

- **同步端点有硬超时与语义分叉的维护成本**：同一业务两条响应形状（200 内联 vs 202 转异步），转异步的自动分支、等待窗与队列实际进度的竞态、以及 03 §2.3 记录的「超时后任务仍后台跑」的资源归属问题，都要各写一套测试；同步路径内部仍占 worker，压测时要单独盯。
- **幂等键要持久化状态**：键→任务映射必须落库（含 tenant 列、参数指纹、TTL），要处理并发同键去重（唯一索引或分布式锁）、过期窗口内重放返回旧任务、参数不一致返回 409、以及跨租户同键互不可见（ADR-007 作用域）——这是一块有状态的存储与一组并发正确性测试，不是加个 Header 就完。
- **句级定位端点若无消费者就是纯负债**（已通过砍掉规避，但代价是：引用定位产品要等新触发条件，首发期间只能靠消费方读 schema 字段自己做匹配）。
- 状态词表、头名（`Operation-Location`）、错误 `code` 字符串一旦发布就是客户代码 switch 的对象，08 结论要点 4「选一套就别改」——首发后修正余地极小，OpenAPI 评审必须当不可逆事件对待。
- base64 内联文件使请求体膨胀约 33%（C12），500 MB 上限下网关配置与内存峰值都要按 ~667 MB 请求体设计。
- OpenAPI 先行（NFR-CMP-2）需要生成/校验管线与 CI 门禁，首发有一次性搭建成本；两份地址（头 + body）要断言永远同步。

### 需要后续处理

- `Idempotency-Key` 的存储后端、TTL 与参数指纹算法（与 ADR-006 队列、ADR-012 持久化对齐）。
- 状态词表冻结版（`notStarted|running|succeeded|failed|canceled`）写进 OpenAPI 并加契约守卫。
- webhook / WebSocket 完成通知的触发条件与形态（08 §四 10、03 任务模型表）。
- D5 残留：`?shape=flat`（AWS 扁平 Block 视图）是否提供——默认不提供，等有 AWS 风格消费方再说。

## 验收

对应 [../non-functional-requirements.md](../non-functional-requirements.md)：

1. **NFR-API-1 + NFR-CMP-2（契约先行）**：仓库内存在 OpenAPI 3.1 spec；CI 契约测试（如 schemathesis）打真实服务，断言实现与 spec 零偏离；spec 未合入而实现先行的 PR 被门禁拦下。
2. **path 版本**：断言 `GET /v1/health` 可达、`GET /v2/health` 返回 404；spec 中所有路径以 `/v1` 开头。
3. **NFR-API-5（同步）**：小文件 `POST /v1/parse` → 断言 200 且 body 含结果与 `requestId`；构造预计超 120 s 的任务（NFR-LIM-9 上限页数 PDF）→ 断言返回 202 + `Operation-Location` 头（自动转异步），而非 504/挂死。
4. **NFR-API-5（异步）**：`POST /v1/jobs` → 断言 202，`Operation-Location` 头与 body `jobId` 指向同一任务；`Retry-After` 存在且为整数（C16）。
5. **C3/C4/C5（状态与错误）**：轮询进行中 → 断言 HTTP 200 + `status: "running"`；人为注入引擎失败 → 断言 `status: "failed"` 且同响应体含 `error.code`/`error.message`（不是靠 4xx/5xx 表达业务失败）。
6. **NFR-API-6（幂等）**：同一幂等键并发提交 10 次 → 断言只创建一个任务，10 个响应 `jobId` 相同；同键不同参数 → 断言 409；同键不同 tenant → 断言各自创建独立任务（与 ADR-007 联测）。
7. **排障 ID（C11 + NFR-OBS-2）**：断言每个 2xx/4xx/5xx 响应体含 `requestId`，且该 ID 出现在服务端结构化日志的同一条记录里。
8. **NFR-LIM-1（C13）**：提交 > 500 MB 载荷 → 断言 413 + `error.code` 为体积类稳定码，spec 参数描述中写明 500 MB。
9. **NFR-PERF-7**：打满队列后提交 → 断言 429 + 结构化错误。
10. **NFR-CMP-3（破坏性变更流程）**：把一个已标 deprecated 的请求字段置为必填发布 → 断言响应带 `Deprecation` 头。
11. **句级定位守卫**：断言 `POST /v1/locate-sentence` 返回 404（端点不存在），防止其在无消费者情况下被顺手加回；解除条件满足后先改本 ADR 再改实现。
