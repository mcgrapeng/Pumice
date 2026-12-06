# ADR-007: 认证、授权与多租户隔离

- 状态：提议
- 日期：2026-12-05
- 决策者：待定（架构组）

## 背景

Pumice 私有化交付到客户环境（[../non-functional-requirements.md](../non-functional-requirements.md) 部署前提：无外网依赖、OCI 镜像），必须回答三件事：谁能调、调用以什么身份进来、身份对应的隔离边界在哪。

约束条件：

- NFR-SEC-1：认证必填（API Key 或 Bearer Token），支持多租户隔离。
- NFR-SEC-2：跨租户不可见：文件、结果、任务、配额全部按租户隔离。
- NFR-OFF-6：无遥测、默认无出网。认证链路不能在运行时依赖外部服务。
- [../research/08-commercial-api-contracts.md](../research/08-commercial-api-contracts.md) §三 C15 与结论要点 8：四家商业云里 3/4 用 `Authorization: Bearer` 或静态 Key Header，AWS SigV4 是唯一例外；百度用 `?access_token=` query。
- [../research/03-service-architecture.md](../research/03-service-architecture.md) §7.2：上游服务鉴权普遍是 API Key（`X-Api-Key` / `Authorization: Bearer`），多租户靠 tenant header（docling-serve Ray 引擎的 `X-Tenant-Id` + per-tenant 并发上限）；§7.3 建议网关层限流 + 服务层租户级并发配额；部署拓扑第一段就是客户已有的 API Gateway / Ingress。
- 私有化客户通常已有企业 IAM 或网关。Pumice 要能被接进客户既有身份体系，而不是要求客户换一套。
- 威胁边界（03 §隔离边界方案表）：主威胁是恶意文件，不防外部攻击者，但「API Key + 网关限流是底线」——本 ADR 定的就是这条底线的形状。
- 03 §7.2 的四家上游鉴权对照里，多租户要么没有（unstructured、Tika），要么靠自报 header（docling-serve `X-Tenant-Id`）或按调用方统计（MinerU Router）——**没有一家给出「凭证绑定租户」的完整形态**，Pumice 不能照抄，只能自定。

尚无裁决的开放问题：租户隔离粒度（tenant_id / 项目 / 团队）、凭证与租户的绑定方式、气隙环境下的 token 校验路径。

## 备选方案

### 方案 A：什么都不做（维持网络隔离现状）

- 做法：不实现认证与租户，靠内网部署 + 防火墙，服务默认放行。
- 优点：零实现、零测试成本，对接最快。
- 缺点：直接违反 NFR-SEC-1/2（硬需求，P0），不可发布；端口暴露或网关误配即全体数据可见；文件、任务、配额无法分账。
- 代价：出了跨系统串数据事故没有审计锚点，事后无法定位是哪条链路漏的。

### 方案 B：仅静态 API Key 单模式

- 做法：只支持一个静态 Key Header，一租户一 Key，Key 即租户。
- 优点：实现最小；天然离线；运维心智与 docling-serve / unstructured-api 一致（03 §7.2）。
- 缺点：接不进客户既有 IdP/OIDC；Key 泄漏即完全冒用（无过期、无吊销状态）；只对上 08 C15 两个主流形态中的一个。
- 代价：后续加 Bearer 时要在同一条链路开第二种凭证解析，测试矩阵翻倍，且要处理两种凭证并存的边角状态。

### 方案 C：仅 Bearer Token + 外部 IdP

- 做法：只支持 `Authorization: Bearer`，token 由客户 IdP 签发，Pumice 在线校验（introspection 或在线 JWKS）。
- 优点：对齐 Google 形态（08 §2.2）；复用客户 IAM，可吊销、可带 claims。
- 缺点：气隙环境（NFR-OFF-6、部署前提「无外网依赖」）拿不到 IdP 就全线 401；没有 IdP 的小客户被迫先搭一套；08 结论要点 8 的三家非 SigV4 形态只覆盖一家。
- 代价：为离线可用最终还是要补一条本地验签路径，等于变相做了双模式，却砍掉了最便宜的静态 Key 接入。

### 方案 D：API Key 与 Bearer 双模式，tenant_id 贯穿

- 做法：同一组端点接受两种凭证——静态 API Key（离线、简单接入）与 `Authorization: Bearer <JWT>`（客户 IdP 签发，用预置公钥/JWKS 本地验签，零出网）；服务端由凭证唯一解析出 `tenant_id`，客户端自报的 tenant 字段不作信任依据；`tenant_id` 写入请求上下文、队列消息、持久化行与指标标签。
- 优点：覆盖 08 C15 观察到的全部非 SigV4 形态（3/4 家）；离线可用；客户网关签 token 或只发 Key 都能接；单租户小客户用 Key 零门槛。
- 缺点：两套凭证 = 两套签发、轮换、错误语义与测试矩阵；JWT 要管 JWKS 分发与 `kid` 轮换；租户上下文贯穿全链路是长期纪律成本。
- 代价：见「后果」负面项。不采纳 AWS SigV4（08 C15 的例外形态）：签名协议实现与客户端 SDK 成本高，08 四家里也只有 AWS 一家用。

## 决策

采纳方案 D，与 [README.md](README.md) 决策清单 ADR-007 行一致：**API Key 与 Bearer 双模式；`tenant_id` 贯穿请求、队列消息与持久化。**

1. **认证（双模式）**：静态 API Key 走 `X-Pumice-Api-Key`；Bearer 走 `Authorization: Bearer <JWT>`，验签用部署时预置的公钥/JWKS，**校验过程零出网**。同时携带两种凭证返回 400（拒绝歧义请求）。凭证缺失或无效一律 401，响应体为 ADR-011 的结构化错误（`code` + `message` + `requestId`）。

   | 凭证 | 形态 | 签发方 | 适用 | 离线 |
   |---|---|---|---|---|
   | API Key | `X-Pumice-Api-Key: <key>` 静态头 | Pumice 管理面生成，按租户一 Key | 单租户小客户、内网批处理、CLI 调试 | 可 |
   | Bearer | `Authorization: Bearer <JWT>` | 客户 IdP / 网关签发，claim 映射租户 | 已有 IAM 的客户、网关统一鉴权 | 可（本地验签） |

   - **JWT 校验强度**：`exp` 必填（缺 `exp` 的令牌永不过期，直接拒）；`iss` 与 `aud` 必验，且**配置了 JWKS 就必须配 `issuer` 与 `audience`——缺一个服务启动即失败**，不做「放行任意签发方」的运行时降级。时钟偏移容忍 30 秒（`leeway_seconds` 可配），过期单独用 `error.code = token_expired`，与「令牌无效」区分。

2. **租户解析**：`tenant_id` 只能由服务端从凭证派生（Key 记录、或 JWT claim 到租户的映射配置）。**不接受客户端自报**——docling-serve 的 `X-Tenant-Id` 是内网单租户形态，不作信任依据。
3. **授权粒度**：授权停在租户级 + 一个部署级管理员角色（管理端点用独立 admin key，参考 03 §1.3 MinerU 的 `--admin-api-key`）。租户内不做项目/团队二级 ACL，直到出现真实需求再开新 ADR。
4. **隔离粒度结论**：`tenant_id` 是唯一硬隔离单元，贯穿 HTTP 请求上下文 → 队列消息体（worker 取任务必读 tenant）→ 持久化（文件、结果、任务、幂等键、配额行均带 tenant 列）→ 缓存键、对象存储路径、指标与日志标签。跨租户读一律返回 404（不泄漏存在性）。
5. **租户配额**：服务层按 tenant 执行并发与排队上限，超限 429（03 §7.3 的 per-tenant `max_concurrent_tasks` / `max_queued_tasks` 形态；与 NFR-PERF-7 的队列背压同构）。
6. **与 ADR-011 的衔接**：幂等键作用域是「租户 + 端点 + 键」——不同 tenant 携带相同 `Idempotency-Key` 互不可见，依赖本条的凭证→tenant 解析。
7. **不采纳的形态**：AWS SigV4 请求签名（实现与客户端成本高，08 四家里仅 AWS 一家）；百度 query `?access_token=`（凭证进 URL 会落进访问日志，违反 NFR-SEC-5 的精神）；纯网络层 mTLS 作为唯一认证（03 §7.2 Tika 有此形态，但客户网关后方无法保证每条连接都挂证书）。

## 后果

### 正面

- 满足 NFR-SEC-1/2（P0 硬需求），跨租户泄漏在契约层被堵死，且可用契约测试断言。
- 双模式覆盖 08 C15 的 3/4 家形态：客户网关签 JWT、或直接发 Key，两条路都能接入，不要求客户换身份体系。
- JWT 本地验签 + 静态 Key，气隙环境认证完全可用，与 NFR-OFF-6、NFR-AVL-6（离线启动）不冲突。
- `tenant_id` 在**日志与 trace** 里始终在场（每层都要带，见「负面 / 代价」首条），空结果率（NFR-OBS-6）、降级率（NFR-AVL-2）可按租户定位问题。注意指标**标签**口径由 ADR-010 裁决：`tenant_id` 不进 Prometheus 时序标签（避免时序数随租户数线性膨胀），改由 exemplar 与结构化日志承载；需要租户级告警时走受控的 recording rule。

### 负面 / 代价

- **每层都要带 tenant_id**：API 中间件、队列序列化、每个仓储查询、缓存键、对象存储路径、trace 与日志标签——漏一处就是跨租户泄漏，静态检查抓不到，只能靠契约测试兜底。这个纪律成本覆盖项目全生命周期，不是一次性投入。
- **认证方案一多就难做**：两套凭证意味着签发、轮换、吊销、错误码、测试矩阵全部 ×2；JWT `kid` 轮换与 API Key 轮换是两条运维流程；「两种凭证同时携带」「token 已过期但 Key 有效」「Key 属于租户 A 但 JWT claim 映射到 B」这类边角状态都要逐一定义行为并测试。
- **离线环境无法用外部 IdP**：气隙里在线 introspection 必挂，所以 Bearer 只能本地验签；代价是吊销只能靠短 TTL 或整体换 JWKS——客户必须接受「token 签发后最长 TTL 窗口内无法单条吊销」。
- 凭证→tenant 映射表本身成为高价值攻击面：映射被改 = 租户被接管，需要审计日志与最小权限的管理入口，这是一块首发就要做、但很难做对的面。
- 指标按 tenant 扇出的需求真实存在，但**不进 Prometheus 时序标签**（ADR-010 已裁决）：租户归属由 exemplar + 结构化日志承载，租户级聚合走受控 recording rule。这条把「租户数增长导致时序数膨胀」的风险从「未决」变成「已定规避路径」，代价是租户级告警不能靠现成面板直接切片。

### 需要后续处理

- Key 的生成、轮换、吊销管理面（首发可为配置文件级，但必须写清轮换窗口与旧 Key 失效行为）。
- JWT claim → tenant 映射的配置格式与 claim 命名约定（客户 IdP 的 claim 名各不相同）。
- 免认证端点清单（`/v1/health`、`/v1/version` 是否匿名可见）与 ADR-011 对齐。
- 租户级配额默认值、429 错误码进 OpenAPI（NFR-CMP-2）。租户配额超限用 `error.code = tenant_quota_exceeded`，与 ADR-011 定的 `queue_saturated`（系统队列满，NFR-PERF-7）区分——两者 HTTP 状态码都是 429，但客户端处置动作相反。
- 认证失败的审计事件（谁、哪把 Key、哪个 IP、何时被拒）进结构化日志字段，与 NFR-OBS-2 同批落地。
- 时钟偏移容忍度已定（见「决策」第 1 条）：默认容忍 30 秒，`exp` 缺失即拒，过期错误码 `token_expired`。客户 IdP 的 NTP 偏差超过容忍度时，由客户调大 `leeway_seconds` 或修 IdP 时钟。
- 多副本部署下 Key 与 JWKS 配置的分发方式（挂载文件热更新 vs 重启生效），首发二选一写进部署文档。
- 跨租户 404 与「资源不存在」的响应体是否共用同一 `error.code`（防枚举语义下应共用），在 OpenAPI 评审时定稿。


## 验收

对应 [../non-functional-requirements.md](../non-functional-requirements.md)：

1. **NFR-SEC-1（认证必填）**——契约测试三条：
   - 不带 `Authorization` 也不带 `X-Pumice-Api-Key` 请求 `POST /v1/parse` → 断言 401；
   - 带伪造/过期 Bearer → 断言 401，且响应体含结构化错误 `error.code`、`error.message`、`error.requestId`；
   - 带有效 API Key → 断言 200。
2. **NFR-SEC-1（多租户）+ NFR-SEC-2（跨租户不可见）**：tenant A 凭证提交任务得 `job_id`，换 tenant B 凭证 `GET /v1/jobs/{job_id}` → 断言 404（不是 403，不泄漏存在性）；tenant B 列任务 → 断言列表不含 A 的 id；直接向存储注入缺 `tenant_id` 的行 → 断言读路径拒绝或过滤不到。
3. **队列消息缺 tenant 即拒**：构造无 `tenant_id` 的队列消息投给 worker → 断言 worker 拒收并告警，不执行解析。
4. **NFR-SEC-5（秘密不入日志/错误响应）**：跑完整认证流程后抓日志与错误响应体 → 断言不含 API Key 明文与 JWT 原文子串。
5. **NFR-OFF-6（离线认证）**：断网 CI 内跑上述 401/401/200 三条用例 → 全部按预期通过，期间抓包断言零外联（无 IdP、无在线 JWKS 拉取）。
6. **幂等作用域（配合 NFR-API-6，裁决细节在 ADR-011）**：两个不同 tenant 使用相同 `Idempotency-Key` 提交 → 断言各自创建独立任务，互不可见。
7. **租户配额**：对单 tenant 灌入超过 `max_concurrent_tasks` 的并发提交 → 断言 429 且错误码为配额类，同时段其他 tenant 请求不受影响。
8. **凭证歧义**：同一请求同时带 `X-Pumice-Api-Key` 与 `Authorization: Bearer` → 断言 400（歧义拒绝），且错误体结构化。
9. **自报租户不生效**：带有效 tenant A 的 Key、同时在 header/body 里声明 tenant B 的 id → 断言资源仍落在 tenant A（派生值覆盖自报值）。
10. **管理端点隔离**：用普通租户 Key 访问 admin 端点 → 断言 401/403，且 admin key 不可用于业务解析端点之外的越权读取。

验收方式归类：1/8/9/10 为契约测试（进 CI）；2/3/6/7 为集成测试（含真实队列与存储）；4/5 为日志抓取 + 断网 CI 门禁。

回归基线：以上用例全部挂在认证中间件与租户仓储两个改动面上——这两处的任何 PR 必须全量重跑本节用例，不接受抽样。
