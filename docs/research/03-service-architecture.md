# 服务化与规模化架构调研

调研日期：2026-12-05
方法：一手来源——官方文档原文、源码、官方 issue/PR、ADR。每条结论附来源 URL。

---

## 结论要点

1. **工业级解析服务的主流形态是"异步任务 + 轮询/WebSocket + 可选 webhook"三件套**，不是纯同步 REST。docling-serve、MinerU V1、Tika async 都走这条路；同步端点只是薄封装（内部先入队再轮询，超时返回 504）。
2. **任务模型有四层可选：同步返回、异步任务+轮询、WebSocket 推送、webhook 回调**。批量几千文件必须走异步任务 + 分页状态查询；同步只适合单文件、秒级返回的场景。docling-serve 的 `max_sync_wait` 默认 120 秒，超时即 504，这就是同步的硬边界。
3. **进程隔离有三种粒度：同进程库调用、进程池 worker、独立容器/节点**。docling-serve 的 Local 引擎是同进程线程池（`eng_loc_num_workers=2`），RQ/Ray 引擎把解析推到独立 worker；Tika 的 `tika-pipes-fork-parser` 是 fork 子进程隔离；MinerU 的 Router 把解析分发到多个独立 api-server 节点。
4. **CPU 密集解析与 IO 密集接口必须分离**：FastAPI/uvicorn 进程只做入队、鉴权、状态查询；解析在 worker 进程执行。docling-serve 的 RQ 模式正是这个结构（API Pod + Redis + Worker Pod）。
5. **插件式 parser 注册有四种上游模式**：Unstructured 的 FileType 枚举 + `@register_partitioner` 装饰器；Docling 的 `AbstractDocumentBackend.supported_formats()` + pluggy entry_points 工厂；Tika 的 `META-INF/services` ServiceLoader + CompositeParser 按 MediaType 路由；MinerU 的按扩展名硬编码表 + tier 档位。file-parser-api 缺的正是这层。
6. **资源治理的硬约束点**：文件大小/页数上限、任务超时、并发配额、临时文件生命周期、压缩炸弹防护。Tika 的 `OutputLimits`（zipBombRatio=1000、maxXmlDepth=100）和 `TempLimits`（maxTempBytes 默认 50GiB）是最完整的参考；Docling 的 `DocumentLimits` 限制 ZIP 展开（单成员 256MiB、总量 1GiB、成员数 10000）。
7. **可观测性上游分两档**：docling-serve 有完整 OTel（traces + metrics + Prometheus + OTLP + RQ/Ray 队列指标），Unstructured 只有 best-effort 遥测（发到自家端点，可 opt-out），MinerU 有结构化日志但无统一 OTel。解析质量指标（成功率、结构保真度）上游几乎都没做，需要 Pumice 自建。
8. **企业接入形态**：REST 是共识；gRPC 上游都没有；MCP 只有 MinerU-Document-Explorer 做了；SDK 有 Python client（MinerU、Unstructured）。鉴权普遍是 API Key（`X-Api-Key` / `Authorization: Bearer`），多租户靠 tenant header（docling-serve 的 `X-Tenant-Id`）。
9. **批量几千文件的正确做法**：客户端分批提交（每批 10~100 文件）→ 服务端返回 task_id → 轮询批量状态 → 分页下载结果。MinerU 的 `max_files_per_job=100` 是现成的批量上限参考。不要在一个 HTTP 请求里塞几千文件。
10. **对 Pumice 的核心建议**：API 层与解析层分离（API Pod + Queue + Worker Pod）；任务模型用异步 + 轮询为主、WebSocket 为辅、webhook 可选；插件注册表用 entry_points + 装饰器双通道；隔离用 worker 进程 + 每任务临时目录 + 资源限额；MinerU 只做可选插件（许可证约束见 licenses.md）。

---

## 一、现有服务化实现

### 1.1 docling-serve（MIT）

Docling 官方 API 服务，FastAPI + 可插拔编排引擎。

| 维度 | 实现 |
|------|------|
| 接口 | REST：`/v1/convert/source`、`/v1/convert/file`（同步）、`/v1/convert/*/async`（异步）、`/v1/convert/source/batch`、`/v1/status/poll/{task_id}`、`/v1/status/ws/{task_id}`（WebSocket）、`/v1/result/{task_id}`、`/v1/chunk/*`、`/v1/capabilities`、`/v1/callback/task/progress` |
| 并发模型 | 三种编排引擎：`local`（进程内线程池，默认 2 worker）、`rq`（Redis Queue，API 与 worker 分离）、`ray`（Ray Serve，带 autoscaling 和 per-tenant 配额） |
| 任务生命周期 | 入队 → 排队（返回 `task_position`）→ 执行 → 结果存 Redis/scratch（TTL 默认 4h）→ 拉取后延迟删除（`result_removal_delay=300s`）→ 僵尸任务回收（`_reap_zombie_tasks`，间隔 300s） |
| 鉴权 | 单静态 API Key（`X-Api-Key`），`api_key=""` 时放行；OpenShift 部署示例用 oauth-proxy sidecar |
| 多租户 | Ray 引擎支持 `X-Tenant-Id` header + per-user 并发/排队上限（`eng_ray_max_concurrent_tasks=5`） |
| 限制 | `max_sources_per_request=3`、`max_file_size`/`max_num_pages` 可配、`max_document_timeout` 默认 7 天、`max_sync_wait=120s`、`max_callbacks_per_request=5` |
| 临时文件 | `scratch_path` 可配；未配则用 tempfile，进程退出时清理；`single_use_results=true` 结果只可取一次 |
| 插件 | `DOCLING_SERVE_ALLOW_EXTERNAL_PLUGINS` 控制第三方插件；connector 需在每个 API 和 worker 进程安装 |

来源：
- https://github.com/docling-project/docling-serve/blob/main/README.md
- https://github.com/docling-project/docling-serve/blob/main/docs/usage.md
- https://github.com/docling-project/docling-serve/blob/main/docs/configuration.md
- https://github.com/docling-project/docling-serve/blob/main/docs/deployment.md
- https://github.com/docling-project/docling-serve/blob/main/docling_serve/app.py
- https://github.com/docling-project/docling-serve/blob/main/docling_serve/settings.py
- https://github.com/docling-project/docling-serve/blob/main/docling_serve/auth.py
- https://github.com/docling-project/docling-serve/blob/main/docling_serve/orchestrator_factory.py
- https://github.com/docling-project/docling-serve/blob/main/docling_serve/websocket_notifier.py
- https://github.com/docling-project/docling-serve/blob/main/docling_serve/idle_unload.py
- https://github.com/docling-project/docling-serve/blob/main/docling_serve/policy.py

官方 issue 佐证规模化痛点：
- #10 "Docling serve at scale"：vanilla FastAPI 不够，缺 dynamic batching 和 autoscaling
- #317/#467：多 worker 下 async 任务 404（local 引擎任务不跨 worker 共享）
- #226：多 uvicorn worker + async 端点非线程安全
- #701：多 local worker 导致转换不可复现
- #581：队列容量端点缺失
- #803：按 mimetype 分队列路由

来源：https://github.com/docling-project/docling-serve/issues/10 、https://github.com/docling-project/docling-serve/issues/317 、https://github.com/docling-project/docling-serve/issues/467 、https://github.com/docling-project/docling-serve/issues/226 、https://github.com/docling-project/docling-serve/issues/701 、https://github.com/docling-project/docling-serve/issues/581 、https://github.com/docling-project/docling-serve/issues/803

### 1.2 unstructured-ingest / unstructured-api

| 维度 | unstructured-ingest（CLI 批处理） | unstructured-api（REST） |
|------|----------------------------------|---------------------------|
| 形态 | Python CLI，多进程批处理 | FastAPI 单端点 `POST /general/v0/general` |
| 并发 | `--num-processes N` 多进程池 | `WORKERS` uvicorn workers；实验性 parallel PDF 模式（按页范围分发到另一 endpoint） |
| 任务模型 | 同步（CLI 内部跑完才退出） | 同步（multipart 上传 → JSON/CSV 返回）；无异步任务 |
| 流水线 | Indexer → Downloader → Partitioner → Chunker → Embedder →Uploader，每步可选 async（IO 密集）或 multiprocessing（CPU 密集） | 无流水线概念 |
| 插件 | source/destination connector 注册表（`add_source_entry`） | 无插件机制，只暴露 partition 参数 |
| 资源治理 | work_dir 落盘、hash 缓存、reprocess 标志 | `UNSTRUCTURED_API_MEMORY_FREE_MINIMUM_MB=2048`（低于则 503）、`MAX_LIFETIME_SECONDS` 优雅退出 |
| 鉴权 | 无 | `UNSTRUCTURED_API_KEY` header |

关键设计：ingest 流水线明确区分 IO 密集步骤（async）与 CPU 密集步骤（multiprocessing），并警告"如果底层代码完全阻塞，开 async 反而更慢"。

来源：
- https://github.com/Unstructured-IO/unstructured-ingest/blob/main/docs/README.md
- https://github.com/Unstructured-IO/unstructured-ingest/blob/main/docs/connector_development.md
- https://github.com/Unstructured-IO/unstructured-api/blob/main/README.md

### 1.3 MinerU API 服务

MinerU 2026 年重构后有清晰的服务分层：

| 组件 | 职责 |
|------|------|
| `mineru-kit api-server` | self-hosted 解析服务：暴露 tier、接收任务、执行解析、管理模型生命周期 |
| `mineru-kit file-parse-server` | 同步单文件包装器：收一个文件 → 建 Task → 等待 → 返回 ZIP/DOCX/HTML 附件 |
| Router | 多 worker 负载均衡 + 动态 upstream 注册/注销/ draining |
| doclib | 文件入库、SHA256 缓存、任务排队、产物存储、搜索索引、managed 生命周期 |

| 维度 | 实现 |
|------|------|
| 接口 | `POST /v1/tasks`（202）、`PUT` 上传、`GET /v1/tasks/{id}`、`POST /v1/tasks/{id}/cancel`、`GET /v1/files/{id}/content`、`GET /v1/health`、`GET /v1/tiers`、`GET /v1/usage` |
| 任务模型 | 异步任务 + 轮询（官方 Python client 支持断点续传：同 TASK_ID + 同输入顺序可恢复） |
| 批量 | 单 Task 最多 100 文件（`max_files_per_job=100`），JSON 清单提交 |
| 并发 | `--concurrency N`（逐文件执行并发上限）；`--task-timeout` 每文件超时；`--url-timeout` URL 下载超时 |
| 鉴权 | `--api-key` → `Authorization: Bearer`；未配置则匿名 |
| tier 能力发现 | `GET /v1/tiers` 公开当前部署支持的 PDF/图片档位（flash/basic/standard/advanced），按硬件自动推荐 |
| 临时文件 | `--upload-dir`；结果保留默认 24h（`--retention-seconds`），过期清理 |
| 限制 | `limits.max_files_per_job=100`、`max_concurrent_jobs`、`max_file_retention_days`；无固定页数/文件大小上限（网关另算） |
| Router 多租户 | 按调用方隔离统计；管理 API 用独立 `--admin-api-key` |

来源：
- https://github.com/opendatalab/MinerU/blob/master/docs/en/usage/http_api.md
- https://github.com/opendatalab/MinerU/blob/master/docs/next/api/README.md
- https://github.com/opendatalab/MinerU/blob/master/docs/next/api/usage-limits.md
- https://github.com/opendatalab/MinerU/blob/master/docs/en/usage/tasks.md
- https://github.com/opendatalab/MinerU/blob/master/docs/next/cli/mineru-kit-api-server.md
- https://github.com/opendatalab/MinerU/blob/master/docs/next/decisions/0017-mineru-kit-api-server-command.md
- https://github.com/opendatalab/MinerU/blob/master/docs/en/usage/file_parse.md
- https://github.com/opendatalab/MinerU/blob/master/docs/next/api/router.md
- https://github.com/opendatalab/MinerU/blob/master/mineru/parser/api_server.py
- https://github.com/opendatalab/MinerU/blob/master/mineru/kit/commands/api_server.py

### 1.4 三家对比总表

| 维度 | docling-serve | unstructured-api | MinerU api-server |
|------|---------------|------------------|-------------------|
| 许可证 | MIT | Apache-2.0 | Apache-2.0 + 附加条款 |
| 同步端点 | 有（内部入队+轮询，120s 超时） | 有（真正同步） | 无（只有 file-parse 包装器） |
| 异步任务 | 有（local/rq/ray） | 无 | 有（/v1/tasks） |
| WebSocket 推送 | 有 | 无 | 无 |
| webhook 回调 | 有 | 无 | 无 |
| 批量端点 | `/v1/convert/source/batch` | 无 | 单 Task 100 文件 |
| 多进程隔离 | RQ/Ray worker 进程 | uvicorn workers | `--concurrency` 进程内并发 |
| 队列 | Redis (RQ) / Ray | 无 | 进程内队列 + doclib |
| 鉴权 | API Key | API Key | Bearer Token |
| 多租户 | Ray tenant header | 无 | Router 按调用方隔离 |
| OTel | 完整 | 无 | 无 |
| Prometheus | 有 | 无 | 无 |
| 能力发现 | `/v1/capabilities` | 无 | `/v1/tiers` + `/v1/models` |
| 插件机制 | entry_points + 外部插件开关 | connector 注册表 | tier + 按扩展名硬编码 |

---

## 二、任务模型

### 2.1 四种模式对比

| 模式 | 适用场景 | 上游实现 | 取舍 |
|------|---------|---------|------|
| 同步返回 | 单文件、秒级~分钟级 | unstructured-api 真同步；docling-serve 同步=入队+轮询 | 简单，但大文件必超时；连接占用久 |
| 异步任务 + 轮询 | 批量、大文件 | docling-serve `/async` + `/status/poll`；MinerU `/v1/tasks` | 可靠、易实现；轮询有延迟和请求开销 |
| WebSocket 推送 | 需要实时进度 | docling-serve `/v1/status/ws/{task_id}` | 低延迟；连接管理复杂；断线需重连+补拉 |
| webhook 回调 | 服务端到服务端集成 | docling-serve `callbacks` 字段（每请求最多 5 个 URL） | 无轮询开销；需公网可达回调地址、重试、签名 |

### 2.2 批量几千文件的推荐模式

上游共识（MinerU + docling-serve）：

1. **客户端分批提交**：每批 10~100 文件（MinerU 上限 100），不要一个请求塞几千文件。
2. **服务端返回 task_id + 排队位置**：docling-serve 的 `TaskStatusResponse` 含 `task_position`。
3. **轮询批量状态**：提供按 task_id 列表批量查询的状态端点（上游缺失，Pumice 应补）。
4. **分页下载结果**：结果有 TTL（docling-serve 4h，MinerU 24h），过期前必须拉取。
5. **可选 WebSocket**：需要实时进度时订阅，断线后回退轮询。
6. **可选 webhook**：企业系统集成时用，需支持重试和 HMAC 签名。

来源：
- https://github.com/docling-project/docling-serve/blob/main/docs/usage.md
- https://github.com/opendatalab/MinerU/blob/master/docs/en/usage/tasks.md

### 2.3 同步端点的本质

docling-serve 的同步端点不是"进程内直接解析"，而是：入队 → `asyncio.sleep(sync_poll_interval=2s)` 循环等待 → 超过 `max_sync_wait=120s` 返回 504。这意味着同步端点也会占用 worker 资源，且超时后任务可能仍在后台跑（源码有 `# TODO: abort task!` 注释）。

来源：https://github.com/docling-project/docling-serve/blob/main/docling_serve/app.py

---

## 三、进程与隔离边界

### 3.1 三种隔离粒度

| 粒度 | 实现 | 崩溃隔离 | 内存泄漏隔离 | 代表 |
|------|------|---------|-------------|------|
| 同进程库调用 | 解析器作为库 import，线程池执行 | 差（一个 OOM 全挂） | 差（泄漏累积） | file-parser-api 现状、docling-serve local 引擎 |
| 进程池 worker | 解析在独立子进程执行 | 中（worker 崩溃可重启） | 中（进程重启清空） | Tika `tika-pipes-fork-parser`、docling-serve RQ/Ray |
| 独立容器/节点 | 解析服务独立部署，HTTP/gRPC 调用 | 好（Pod 级隔离） | 好（容器回收） | MinerU Router + 多 api-server、docling-serve RQ Worker Pod |

### 3.2 上游具体实现

**docling-serve 三引擎**：
- `local`：`eng_loc_num_workers=2` 线程池，模型可共享（`eng_support_models`）；多 uvicorn worker 会导致任务 404（issue #317/#467）
- `rq`：API Pod 入队 Redis → Worker Pod 消费；有僵尸任务回收、Redis 连接门控（`eng_rq_redis_gate_concurrency`）
- `ray`：Ray Serve autoscaling（`min_actors=1, max_actors=10`）、per-tenant 并发上限、mTLS 可选

**Tika**：`tika-pipes` 体系把解析推到 fork 子进程（`PipesForkParser`），每个任务独立进程，天然隔离崩溃和内存泄漏。`tika-pipes-fork-parser` 是独立模块。

**MinerU**：api-server 单进程内 `--concurrency` 并发；Router 把请求分发到多个独立 api-server 节点，节点可动态注册/注销/draining。

### 3.3 CPU 密集 vs IO 密集分离

| 层 | 密集类型 | 执行位置 |
|----|---------|---------|
| HTTP 接口（入队、鉴权、状态查询、结果下载） | IO | API 进程（uvicorn async） |
| 文件下载（URL source） | IO | API 进程或专用 fetcher |
| PDF 解析、OCR、表格识别 | CPU/GPU | Worker 进程 |
| 模型推理 | GPU | Worker 进程（或独立 GPU 池） |
| 结果序列化/上传 | IO | Worker 进程或 API 进程 |

unstructured-ingest 明确这个分层：indexer/downloader/uploader 用 async，partitioner/chunker/embedder 用 multiprocessing。

来源：
- https://github.com/docling-project/docling-serve/blob/main/docling_serve/settings.py
- https://github.com/docling-project/docling-serve/blob/main/docs/deployment.md
- https://github.com/apache/tika/tree/main/tika-pipes/tika-pipes-fork-parser
- https://github.com/Unstructured-IO/unstructured-ingest/blob/main/docs/connector_development.md

---

## 四、插件式 parser 注册表

### 4.1 四种上游模式

| 模式 | 机制 | 扩展方式 | 代表 |
|------|------|---------|------|
| FileType 枚举 + 装饰器 | 枚举成员携带 `partitioner_shortname`/`partitioner_module_qname`；`@register_partitioner(file_type)` 写入全限定名；`_PartitionerLoader` 按需 `importlib` 加载 | 加枚举成员 + 写 partition 函数 + 装饰 | Unstructured |
| AbstractBackend + entry_points | `AbstractDocumentBackend.supported_formats()` 声明格式；`BaseFactory` 用 pluggy + `importlib.metadata.entry_points` 注册模型/选项工厂；`allow_external_plugins` 开关 | 实现 Backend 类 + 注册 entry_point | Docling |
| ServiceLoader SPI | `META-INF/services/org.apache.tika.parser.Parser` 声明实现类；`ServiceLoader` 加载；`CompositeParser` 按 `MediaType` 路由到具体 Parser | 放 JAR + 写 services 文件 | Apache Tika |
| 扩展名硬编码 + tier | `PARSEABLE_EXTENSIONS` 集合按扩展名判断；`is_flash_only_parse_extension` 区分原生格式；tier 控制 PDF/图片档位 | 改代码 | MinerU |

### 4.2 详细机制

**Unstructured**：
- `FileType` 枚举每个成员绑定 `partitioner_shortname`（如 "docx" → `partition_docx`）、依赖包、pip extra、扩展名、MIME
- `_PartitionerLoader.get(file_type)` 检查依赖 → `importlib.import_module` → 返回函数
- `@register_partitioner(FileType.XXX)` 装饰器可运行时改写 `_partitioner_full_module_path`
- 依赖缺失时报错信息直接给出 `pip install "unstructured[extra]"`

来源：https://github.com/Unstructured-IO/unstructured/blob/main/unstructured/file_utils/model.py 、https://github.com/Unstructured-IO/unstructured/blob/main/unstructured/partition/auto.py

**Docling**：
- `AbstractDocumentBackend` 是抽象基类，子类实现 `supported_formats() -> set[InputFormat]`
- `InputFormat` 枚举定义 30+ 格式，`FormatToExtensions` 映射扩展名
- 模型/选项工厂用 `BaseFactory`：`register(cls, plugin_name, plugin_module)`，底层是 pluggy PluginManager + entry_points
- 内部插件（`docling`/`docling-slim` 分发包）默认激活；外部插件需 `allow_external_plugins=true`
- `docling-serve` 的 `DOCLING_SERVE_ALLOW_EXTERNAL_PLUGINS` 控制第三方 connector

来源：https://github.com/docling-project/docling/blob/main/docling/backend/abstract_backend.py 、https://github.com/docling-project/docling/blob/main/docling/datamodel/base_models.py 、https://github.com/docling-project/docling/blob/main/docling/models/factories/base_factory.py

**Tika**：
- `Parser` 接口：`getSupportedTypes(context) -> Set<MediaType>` + `parse(...)`
- `Detector` 接口：`detect(tis, metadata, context) -> MediaType`
- `ServiceLoader` 读 `META-INF/services`（不走 JDK ServiceLoader，自己实现以兼容 OSGi）
- `CompositeParser` 建 `MediaType -> Parser` 映射，后注册覆盖先注册（ContentEnricher 例外）
- `AutoDetectParser` = `DefaultDetector` + `DefaultParser`，先探测 MIME 再路由
- OSGi 环境下支持动态注册（`TikaActivator`）

来源：https://github.com/apache/tika/blob/main/tika-core/src/main/java/org/apache/tika/parser/Parser.java 、https://github.com/apache/tika/blob/main/tika-core/src/main/java/org/apache/tika/detect/Detector.java 、https://github.com/apache/tika/blob/main/tika-core/src/main/java/org/apache/tika/config/ServiceLoader.java 、https://github.com/apache/tika/blob/main/tika-core/src/main/java/org/apache/tika/parser/CompositeParser.java 、https://github.com/apache/tika/blob/main/tika-core/src/main/java/org/apache/tika/parser/AutoDetectParser.java

**MinerU**：
- 按扩展名硬编码：`PARSEABLE_EXTENSIONS`、`file_type_for_extension`、`is_flash_only_parse_extension`
- tier 是能力档位（flash/basic/standard/advanced），不是插件注册
- backend 是内部概念，不暴露到 API

来源：https://github.com/opendatalab/MinerU/blob/master/docs/next/decisions/0017-mineru-kit-api-server-command.md

### 4.3 对比与启示

| 维度 | Unstructured | Docling | Tika | Pumice 应取 |
|------|-------------|---------|------|------------|
| 格式发现 | MIME + 扩展名 + content_type | InputFormat 枚举 + 扩展名 | Detector 探测 MIME | Detector 优先（magic bytes），扩展名兜底 |
| 注册方式 | 枚举 + 装饰器 | Backend 类 + entry_points | SPI services 文件 | 显式注册表为主 + `entry_points` 为辅（ADR-002 收敛：调研原提「entry_points + 装饰器双通道」，因装饰器可运行时改写注册项、与插件隔离目标冲突，改为显式注册表） |
| 依赖检查 | 加载前检查 pip extra | 插件分发包白名单 | ClassNotFound 时报错 | 加载前检查，报错给安装指引 |
| 运行时扩展 | 装饰器可改路径 | 需重启（entry_points 启动时扫描） | OSGi 可动态 | 启动时扫描 + 可选热加载 |
| 第三方插件 | 随 pip 安装 | 需显式开关 | 放 JAR 即可 | 配置开关 + 签名/白名单 |

---

## 五、资源治理

### 5.1 上游限额对照

| 治理点 | docling-serve | MinerU | Tika | Unstructured-api |
|--------|---------------|--------|------|------------------|
| 文件大小 | `max_file_size`（默认无上限） | 无固定上限（网关另算） | 无 | 无 |
| 页数 | `max_num_pages`（默认无上限） | 无 | 无 | 无 |
| 任务超时 | `max_document_timeout` 默认 7 天；`max_sync_wait=120s` | `--task-timeout`（每文件） | `ParseTimeout` | `MAX_LIFETIME_SECONDS`（进程级） |
| 并发 | RQ/Ray worker 数；Ray per-tenant `max_concurrent_tasks=5` | `--concurrency`；`--vlm-max-concurrency` 默认 100 | fork parser 进程数 | `WORKERS` + 内存检查 |
| 队列容量 | `queue_max_size`；Ray `max_queued_tasks` + 拒绝开关 | 进程内队列 | tika-pipes 队列 | 无队列 |
| 内存 | `/v1/memory/stats`（需 management 开关）；idle unload | 无 | 无 | `MEMORY_FREE_MINIMUM_MB=2048` 低于则 503 |
| 临时文件 | `scratch_path` + `single_use_results` + `result_removal_delay` | `--upload-dir` + `--retention-seconds`（默认 24h） | `TempLimits.maxTempBytes` 默认 50GiB | 无 |
| ZIP/压缩炸弹 | `DocumentLimits`：单成员 256MiB、总展开 1GiB、成员 10000 | 无公开限制 | `OutputLimits`：zipBombRatio=1000、zipBombThreshold=1e6、maxXmlDepth=100、writeLimit | 无 |
| 磁盘配额 | 无 | retention 回收 | TempLimits + WriteLimit | 无 |

来源：
- https://github.com/docling-project/docling/blob/main/docling/datamodel/settings.py
- https://github.com/opendatalab/MinerU/blob/master/docs/next/api/usage-limits.md
- https://github.com/apache/tika/blob/main/tika-core/src/main/java/org/apache/tika/config/TempLimits.java
- https://github.com/apache/tika/blob/main/tika-core/src/main/java/org/apache/tika/config/OutputLimits.java
- https://github.com/apache/tika/blob/main/tika-core/src/main/java/org/apache/tika/sax/SecureContentHandler.java
- https://github.com/Unstructured-IO/unstructured-api/blob/main/README.md

### 5.2 压缩炸弹防护（Tika 最完整）

`SecureContentHandler` 装饰 ContentHandler，监控：
- 输出字符数 vs 输入字节数的比率（默认阈值 1000:1，超过 1e6 字符后激活检查）
- XML 嵌套深度（默认 100）
- 包条目嵌套深度（默认 20）

`OutputLimits` 统一配置 writeLimit（总字符数，可选择截断或抛异常）、maxXmlDepth、zipBombThreshold、zipBombRatio。安全限制（maxXmlDepth、zipBomb）永远抛异常，无静默截断选项。

`TempLimits.maxTempBytes` 限制单任务临时文件总字节（默认 50GiB），超限抛 `TempLimitReachedException`。tika-pipes 对每个任务强制应用。

来源：https://github.com/apache/tika/blob/main/tika-core/src/main/java/org/apache/tika/config/OutputLimits.java 、https://github.com/apache/tika/blob/main/tika-core/src/main/java/org/apache/tika/sax/SecureContentHandler.java

### 5.3 临时文件生命周期

| 上游 | 策略 |
|------|------|
| docling-serve | `scratch_path` 可配；未配用 tempfile 进程退出清理；`single_use_results=true` 取一次即删；`result_removal_delay=300s` 延迟删 |
| MinerU | `--upload-dir`；结果保留 24h，过期扫描回收；`--retention-seconds 0` 禁用回收 |
| Tika | `TemporaryResources` + `TempBytesBudget` 按任务记账 |
| file-parser-api（现状） | 临时目录请求结束即清理——对异步任务不适用 |

Pumice 必须改成：任务级临时目录 + 显式保留策略 + 过期回收器，不能"请求结束就删"。

---

## 六、可观测性

### 6.1 上游现状

| 项目 | Traces | Metrics | 质量指标 |
|------|--------|---------|---------|
| docling-serve | OTel FastAPIInstrumentor + BatchSpanProcessor(OTLP) + 自定义 HealthMetricsFilterSampler（丢弃 health/metrics 端点 span） | Prometheus（默认开）+ OTLP metrics（可选）；RQ/Ray 队列 collector（queued/started/finished/failed 计数、worker 成功/失败数、采集耗时）；`/metrics` 端点 | 无 |
| unstructured | 无 OTel；best-effort 遥测发到 `packages.unstructured.io`（可 opt-out，0.5s 超时，单槽信号量） | 无 | 记录 strategy_requested/strategy_used、ocr_used、table_extraction 等调用元数据 |
| MinerU | 无 | `GET /v1/usage`（进程内累计 pages/files/jobs） | 无 |
| Tika | 无内置 | tika-pipes reporter 模块 | 无 |

### 6.2 docling-serve 的 OTel 设计（最完整参考）

- `setup_otel_instrumentation(app, service_name, enable_metrics, enable_traces, enable_prometheus, enable_otlp_metrics, redis_url, rq_queue_names, metrics_port)`
- Trace：`FastAPIInstrumentor.instrument_app`，排除 health/metrics 端点
- Metrics：`PrometheusMetricReader` + 可选 `PeriodicExportingMetricReader(OTLPMetricExporter)`
- RQ collector：`rq_request_processing_seconds` Summary；队列状态 Gauge（queued/started/finished/failed/deferred/scheduled）；worker 状态 Gauge
- 空队列也上报零值（避免队列消失导致指标缺失）
- 采集失败时不把部分数据当真实下降（all-or-nothing 快照）

来源：https://github.com/docling-project/docling-serve/blob/main/docling_serve/otel_instrumentation.py 、https://github.com/docling-project/docling-serve/blob/main/docling_serve/rq_metrics_collector.py

### 6.3 解析质量指标（上游空白，Pumice 需自建）

| 指标 | 定义 | 采集方式 |
|------|------|---------|
| 解析成功率 | 终态成功任务数 / 终态任务总数 | 任务表聚合 |
| 结构保真度 | 表格单元格数、标题层级数、图片数与金标对比 | 抽样回归测试 + 线上采样 |
| 超时率 | TIMEOUT 类错误 / 总任务 | 错误分类字段（Docling 有 `FailureCategory.TIMEOUT`） |
| 格式覆盖率 | 按 InputFormat 统计成功率 | 任务元数据 |
| 端到端延迟分位 | P50/P95/P99 从入队到完成 | 任务时间戳 |
| 队列等待分位 | P50/P95 从入队到开始 | `task_position` + 时间戳 |
| 资源水位 | worker 内存、GPU 显存、临时目录占用 | 进程指标 + 定期扫描 |

Docling 的 `ConversionAssets` 已有 `timings`（ProfilingItem）和 `confidence`（ConfidenceReport）字段，可直接复用为质量信号。

来源：https://github.com/docling-project/docling/blob/main/docling/datamodel/document.py

---

## 七、企业接入形态

### 7.1 接口协议

| 协议 | 上游支持 | 说明 |
|------|---------|------|
| REST | 全部 | 共识；OpenAPI/Swagger 自动生成 |
| gRPC | 无 | 上游都没做；Pumice 如需高性能内部调用可加，但优先 REST |
| MCP | MinerU-Document-Explorer 有 | 独立项目，不是 api-server 本体 |
| WebSocket | docling-serve | 任务进度推送 |
| webhook | docling-serve | 回调 URL，每请求最多 5 个 |
| SDK | Python（MinerU official client、unstructured-python-client） | 无官方 JS/Java SDK |

### 7.2 鉴权与多租户

| 项目 | 鉴权 | 多租户 |
|------|------|--------|
| docling-serve | 单静态 API Key（`X-Api-Key`）；`api_key=""` 放行 | Ray 引擎 `X-Tenant-Id` header + per-tenant 并发/排队上限 |
| MinerU | `Authorization: Bearer <API_KEY>`；未配置则匿名 | Router 按调用方隔离统计；管理 API 独立 key |
| unstructured-api | `unstructured-api-key` header | 无 |
| Tika server | 可配 TLS client auth（mTLS） | 无 |

### 7.3 速率限制与 SLA

- docling-serve：无内置速率限制；靠 `queue_max_size`、Ray `max_queued_tasks` + 拒绝开关间接限流
- MinerU：明确"当前 Python 实现不承诺固定每分钟配额或 `X-RateLimit-*` 头"，限流交给反向代理
- unstructured-api：内存不足返回 503；`MAX_LIFETIME_SECONDS` 优雅退出

Pumice 应在网关层做 token bucket 限流，服务层做租户级并发配额（参考 Ray 的 `max_concurrent_tasks` + `max_queued_tasks`）。

### 7.4 能力发现

| 端点 | 项目 | 内容 |
|------|------|------|
| `GET /v1/capabilities` | docling-serve | 部署接受的 presets、targets、limits；自定义 preset 只列 id 不列配置 |
| `GET /v1/tiers` | MinerU | PDF/图片可选档位 |
| `GET /v1/models` | MinerU | 已加载模型列表 |
| `GET /version` | docling-serve | Docling 包版本（可关） |
| `GET /v1/usage` | MinerU | 用量与限额 |

企业接入方需要在调用前知道"这个部署支持哪些格式、哪些档位、多大文件、多少并发"——能力发现端点是刚需。

---

## 对 Pumice 的含义

### 部署拓扑建议

推荐三段式（借鉴 docling-serve RQ 模式 + MinerU Router）：

```
                    ┌─────────────────────────────────────┐
 企业系统 ──REST──▶ │  API Gateway / Ingress（TLS、限流、WAF）│
                    └──────────────┬──────────────────────┘
                                   │
                    ┌──────────────▼──────────────────────┐
                    │  API Pod（FastAPI async）            │
                    │  - 鉴权、入队、状态查询、结果下载       │
                    │  - 不做解析，只做 IO                  │
                    │  - 水平扩展（无状态）                 │
                    └──────┬───────────────────┬──────────┘
                           │                   │
                    ┌──────▼──────┐     ┌──────▼──────┐
                    │ Redis/队列  │     │ 对象存储     │
                    │ (任务+状态)  │     │ (源文件+产物) │
                    └──────┬──────┘     └─────────────┘
                           │
                    ┌──────▼──────────────────────────────┐
                    │  Worker Pod 池（独立进程/容器）        │
                    │  - CPU 池：文本/Office/HTML 解析       │
                    │  - GPU 池：PDF OCR/版面/表格（可选）    │
                    │  - 每 worker 进程独立、可重启          │
                    │  - 水平扩展（按队列深度）              │
                    └─────────────────────────────────────┘
```

要点：
1. **API 与解析分离**——API 崩了不影响正在跑的解析；解析 OOM 只杀 worker。
2. **队列是必须的**——file-parser-api 无队列是已知短板；Redis 是上游共识（docling-serve RQ、MinerU doclib）。
3. **CPU/GPU worker 分池**——GPU 昂贵且任务特征不同；参考 MinerU tier（flash/basic/standard/advanced）按硬件能力路由。
4. **临时目录在 worker 本地**——每任务独立目录，任务结束按保留策略清理；不要共享全局临时目录。
5. **对象存储可选**——小规模可本地磁盘；大规模接 S3/MinIO（docling-serve 已支持 presigned URL target）。
6. **MinerU 可选插件**——作为独立 worker 池接入（客户自备权重），不进默认分发物（见 licenses.md）。

### 任务模型选型

| 场景 | 选型 | 理由 |
|------|------|------|
| 单文件、<30s | 同步端点 | 简单；内部仍走队列，超时返回 504 + task_id 让客户端转异步 |
| 单文件、大/慢 | 异步 + 轮询 | 上游共识；避免连接占用 |
| 批量 10~100 文件/批 | 异步 Task（多文件清单） | MinerU 模式；单 Task 聚合多文件状态 |
| 批量几千文件 | 客户端分批 + 批量状态查询 | 不要单请求塞几千文件；提供 `GET /v1/tasks?ids=...` 批量查询 |
| 实时进度 | WebSocket 订阅 | docling-serve 模式；断线回退轮询 |
| 企业系统集成 | webhook 回调（可选） | HMAC 签名 + 重试 + 死信 |
| 结果获取 | 预签名 URL 或直接下载 | 大结果走对象存储预签名，避免 API 中转 |

**不选 gRPC**：上游无先例，企业接入方更熟 REST；如后续有高性能内部需求再加。

**不选纯同步**：大文件必超时，且同步端点内部仍占 worker。

### 插件注册表机制设计

采用 **entry_points + 装饰器双通道**（融合 Docling 的工厂模式与 Unstructured 的装饰器便捷性）：

1. **格式探测层**（Detector）：
   - 主：magic bytes（libmagic / python-magic）
   - 辅：扩展名、content_type
   - 输出：内部 `FormatId` 枚举（不直接暴露上游格式名）

2. **Parser 注册层**：
   - 每个 parser 实现 `ParserPlugin` 接口：`supported_formats() -> set[FormatId]`、`parse(stream, options) -> Document`
   - 注册方式 A（内置）：`@register_parser(FileType.PDF)` 装饰器，启动时扫描
   - 注册方式 B（第三方）：`pyproject.toml` entry_points `[pumice.parsers]`，`allow_external_plugins` 开关控制
   - 依赖检查：加载前检查可选依赖，报错给出 `pip install pumice[extra]` 指引

3. **能力声明层**：
   - 每个 plugin 声明：支持格式、是否需要 GPU、估计资源消耗（CPU/GPU/内存档位）
   - 服务启动时汇总为 `GET /v1/capabilities`（借鉴 docling-serve）

4. **隔离执行层**：
   - plugin 在 worker 进程内执行（不跨进程 import）
   - 第三方 plugin 需在每个 worker 镜像安装（docling-serve 的 `allow_external_plugins` 注释明确这点）

5. **不做的**：
   - 不做 OSGi 式热加载（复杂度不匹配需求）
   - 不做运行时远程代码下发（安全风险）

### 隔离边界方案

| 边界 | 方案 | 参考 |
|------|------|------|
| API vs 解析 | 不同 Pod/进程；API 只入队 | docling-serve RQ |
| 解析任务之间 | 每任务独立 worker 进程（或进程池任务槽）；崩溃重启 worker | Tika fork-parser、RQ worker |
| 内存泄漏 | worker 进程定期回收（处理 N 个任务或 M 秒后重启）；`idle_unload` 释放模型缓存 | docling-serve idle_unload |
| CPU vs GPU | 分池部署；GPU 池独立队列 | MinerU tier 路由 |
| 临时文件 | 每任务独立目录 `{scratch}/{task_id}/`；任务终态后按保留策略清理；TTL 扫描回收 | MinerU retention、Tika TempLimits |
| 压缩炸弹 | 解压前检查：单成员大小、总展开大小、成员数、压缩比；超限拒绝 | Tika OutputLimits、Docling DocumentLimits |
| 大文件 | 流式读取 + 大小预检；超 `max_file_size` 直接 413 | docling-serve max_file_size |
| 超时 | 每任务 wall-clock 超时（可配）；超时 kill worker 进程 | MinerU --task-timeout |
| 并发配额 | 租户级：`max_concurrent_tasks` + `max_queued_tasks`（超限拒绝或排队） | docling-serve Ray |
| 恶意文件 | 威胁模型是防恶意文件（继承 file-parser-api）；不防外部攻击者，但 API Key + 网关限流是底线 | 用户给定约束 |

**关键决策**：worker 进程级隔离（不是线程级）。理由：
- Python GIL 下 CPU 密集多线程无收益
- 一个 parser OOM/段错误只杀 worker，不杀 API
- 进程重启是廉价的内存泄漏回收手段
- 上游 issue #317/#467/#701 证明 local 多线程/多 worker 有各种坑

**不做的**：
- 不做每任务一个容器（启动开销太大，上游也没做）
- 不做 gVisor/seccomp 强隔离（威胁模型不防外部攻击者）
- 不做跨任务共享模型进程（GPU 显存配额复杂，先按 worker 池静态分配）

---

## 存疑与未覆盖

1. **MinerU Router 的生产级负载均衡算法**：ADR 提到"健康 active 节点聚合"，但未见加权/最少连接等细节，需读 `mineru/kit/router/workers.py` 源码确认。
2. **docling-serve Ray 引擎的 per-tenant 实际效果**：配置项齐全（`eng_ray_max_concurrent_tasks` 等），但未找到大规模多租户压测数据。
3. **Tika tika-pipes 的部署拓扑**：模块存在（`tika-pipes-core`、`tika-pipes-fork-parser`），但完整生产部署文档未深读。
4. **Unstructured parallel PDF 模式**：实验性（`UNSTRUCTURED_PARALLEL_MODE_ENABLED`），按页范围分发到另一 endpoint，未验证其正确性与边界情况。
5. **解析质量指标的业界基准**：上游几乎空白，"结构保真度"的具体度量方法需参考文档智能评测集（如 DocLayNet、PubLayNet 相关论文），本次未调研。
6. **gRPC 在文档解析场景的实际收益**：无上游先例，推测收益有限（瓶颈在解析不在传输），但未做基准测试。
