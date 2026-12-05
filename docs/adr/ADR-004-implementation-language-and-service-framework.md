# ADR-004: 实现语言与服务框架选型

- 状态：提议
- 日期：2026-12-05
- 决策者：待定（架构组）

## 背景

ADR-001 已定「每个解析任务在独立子进程（独立进程组）内跑」，并把两个问题挂起给本 ADR：父子之间的 IPC 序列化格式与大小阈值，以及服务层实现语言。ADR-003 定了对外唯一格式是 Pumice Core Schema（JSON 承载），ADR-011 定了对外只 REST + path `/v1`，ADR-012 定了小结果内联、大结果外置。这四条已定裁决共同约束了本 ADR 的可选空间。

约束条件：

1. **内核语言已被生态锁死，不是选型项。** [../research/01-engines.md](../research/01-engines.md) §一 的引擎矩阵里，Docling / MinerU / PaddleOCR / pdfplumber / openpyxl / python-docx / python-pptx 全部是 Python 包（Docling `pyproject.toml` 实测 `license = "MIT"`、classifiers 覆盖 Python 3.10–3.14；pypdf 7.2.0 `requires_python >=3.10`）。无论服务层选什么语言，交付镜像里必须有 CPython 与上述依赖树。服务层选择只能在「要不要再加第二套运行时」这个维度上做文章。
2. **双架构是硬要求。** NFR §0 部署前提：架构要求 `linux/amd64` + `linux/arm64`，算力要求 CPU-only 必须可用、GPU 可选。07 §五实测默认栈的 Python 依赖在 linux/arm64 全部有可装 wheel。
3. **契约先行是硬要求。** NFR-CMP-2 要求 OpenAPI 3.1 先行定义；NFR-API-1 要求 REST over HTTP + OpenAPI 3.1；NFR-API-3 要求官方 Python SDK；NFR-API-4 要求 CLI。
4. **隔离与限额不能因为语言而松。** NFR-ISO-2（超时杀整个进程组）、NFR-ISO-5（10000 次解析后 fd/RSS 不涨超 5%）、NFR-LIM-9（单次 120 s 墙钟）、NFR-SEC-9/10（隔离与不可信组件）。
5. **离线交付不得引入第二套依赖获取通道。** NFR-OFF-1…6 与 NFR-SEC-11（SBOM + `pip-audit` / `cargo-audit` 门禁）。
6. **可观测性要与既有范式同构。** NFR-OBS-1…9 要求一条文件一条 trace、结构化日志、OTLP 导出、Prometheus 抓取端点，且解析质量指标（空结果率、乱码率、跨页连续性、降级率）是一等指标（NFR-OBS-6/8/9）。

一个容易被误读的前提要先说清楚：**ADR-001 选了子进程隔离，所以「同语言」并不等于「免 IPC」**。父子之间永远跨进程边界，语言选择改变的只是边界两侧各自要付多少代价，而不是有没有边界。

## 备选方案

### 方案 A：维持现状 / 什么都不做 —— 沿用 file-parser-api 的 Python/FastAPI 单体继续演进

- **做法**：不新建服务形态，在 [../baseline-file-parser-api.md](../baseline-file-parser-api.md) 的 Python + FastAPI 单体内继续加功能，解析仍在主进程内跑。
- **优点**：零迁移成本；团队零学习成本；单进程单依赖树，交付与排障路径最短；基线已有的 Prometheus + OTLP + 结构化日志代码路径可直接继承。
- **缺点**：直接违反 NFR-ISO-2（超时无法只杀引擎而保留服务）、NFR-SEC-10（不可信引擎与主服务同进程，一个引擎崩溃带走整个服务）、NFR-ISO-5（长稳下 fd/RSS 无隔离保证）；同步端点硬上限与异步任务模型（ADR-006）无法在单进程里干净落地；基线的生产事故（引擎崩溃拖垮服务、响应体无上限导致 OOM）正是这个架构的产物。
- **代价**：把每一次引擎升级、每一个新格式带来的崩溃与资源泄漏风险，继续记在服务的可用性账上。Pumice 存在的意义（工业级、超越基线）恰是推翻这一项。

### 方案 B：Rust 服务层（axum / actix-web / poem）

- **做法**：HTTP 层用 Rust 写，解析内核仍为 Python 子进程，两者以某种 IPC 通信。
- **优点**：axum 0.8.9（MIT，crates.io 下载 648,486,951，star 28,174）配 tower 中间件是一流方案；actix-web 4.21.0（Apache-2.0）、poem 3.1.12（`MIT OR Apache-2.0`）都合格；类型系统与并发模型无 GC 停顿；`opentelemetry` 0.33.1（crates.io 下载 3.58 亿）生态成熟；10 §2.5 明确「落选不是因为 axum 弱」。
- **缺点**：镜像里必须同时装 Rust 二进制与 CPython 两套运行时——构建链、缓存层、CVE 扫描面全部 ×2，NFR-SEC-11 要同时跑 `pip-audit` 与 `cargo-audit`（ADR-009 已预留此分支）；IPC schema 要在 serde 与 Pydantic 两侧各维护一份，改字段要改两处、契约测试要拉起两个 toolchain；Python traceback 到了 Rust 侧要按字符串或 exit code 重新归类，错误码表双份；OpenAPI 无内置生成，走 utoipa / kin-openapi / oapi-codegen 的「代码写完再抽注解」范式，与 NFR-CMP-2 的契约先行要反着做。
- **代价**：换来的收益是「服务层更快」，而 Pumice 的瓶颈在解析不在 HTTP——06 §六 已记录 Python 引擎的性能悬崖（openpyxl 34.2 s vs Rust 4.4 s 同路径），对策是换引擎或设配额，不是换 API 层语言。用一次双运行时税去换不在瓶颈上的性能，账算不平。

### 方案 C：Go 服务层（net/http + chi / gin / echo / fiber）

- **做法**：HTTP 层用 Go 写，内核仍是 Python 子进程。
- **优点**：基础镜像最轻（`golang:1.24-alpine` 压缩传输 83.3 MB vs `python:3.12-slim` 43.3 MB——但见下方「这条优点被抵消」）；chi 23,285★ MIT / gin 89,706★ MIT / echo 32,904★ / fiber 40,417★ 都是成熟方案；编译期静态链接，部署简单。
- **缺点**：与 Rust 同一条双运行时税，且没有任何 Python 内核集成优势来对冲；OpenAPI 一律非 schema-first（swaggo 13,048★ 注解式生成，kin-openapi / oapi-codegen 另选），与 NFR-CMP-2 方向相反；Go 的 OTel 库本轮未单独拉版本核对。
- **代价**：相对 Rust 无任何翻盘点——Rust 至少在类型安全与并发模型上有一项真实优势，Go 连这一项都没有。

### 方案 D：Python 服务层，但框架选 Starlette / Litestar / Django REST / Flask

- **做法**：语言同方案 A 的延续，换框架。
- **优点**：Starlette 1.10.0（BSD-3，star 12,857）是 ASGI 底座，够轻；Litestar 2.25.0（MIT，star 8,580）能力面接近 FastAPI，自带 DI、安全原语与 OpenAPI 生成；Django REST Framework 3.18.3（BSD-3）有成熟的企业级 admin/ORM 生态；Flask 3.1.3（BSD-3）团队熟悉度可能最高。
- **缺点**：Starlette README 的功能清单里**没有 OpenAPI、也没有请求校验**——选它等于自己再包一层 FastAPI；Litestar 生态与生产先例差一个量级，且未核对国内私有化部署案例（star 是全球口径）；Django 的 ORM/模板/admin 全家桶与「无状态解析 API」错配，引入 Django 生命周期与 ASGI 部署形状更复杂；Flask 的 OpenAPI 生态靠 flask-smorest 等三方件拼装，异步故事弱于原生 ASGI。
- **代价**：FastAPI 0.165.1（MIT，star 105,257）在 OpenAPI 生成、请求校验、结构化错误体、依赖注入四件套上开箱即用，且生产先例是 docling-serve 与对标基线本身——换框架要换掉已有范式却不换来任何能力。

### 方案 E：跨语言绑定（PyO3 / cgo / ctypes 把 Python 内核链进 Rust/Go 服务层）

- **做法**：不经子进程，直接把 Python 解释器嵌进服务层进程。
- **优点**：省掉 IPC 与进程启动开销，调用看着像本地函数。
- **缺点**：把 ADR-001 明确否掉的「同进程」风险原样装回来——引擎异常会带走整个服务，NFR-SEC-10 的不可信组件隔离直接失效；Python 解释器的全局状态（GIL、信号处理、`sys.setrecursionlimit` 一类的全局副作用）由多请求共享，隔离性无法论证；NFR-ISO-2 的「超时杀进程组」没有对应的进程组可杀。
- **代价**：这一项不是「更省的方案 B」，而是撤销 ADR-001。ADR-001 已定子进程边界，本 ADR 无权推翻，只能否决。

### 方案 F（推荐）：Python ≥3.11 + FastAPI + 每任务子进程 stdio JSON 行协议

- **做法**：服务层与内核同语言，服务层只用 FastAPI + uvicorn + Pydantic v2；内核在独立进程组里跑，与父进程之间只走 stdin/stdout 的单行 JSON 与 stderr 日志，大结果落盘回传路径。
- **优点**：单依赖树、单 SBOM 工具链、单离线包获取通道；一份 Pydantic 模型同时充当内核消息契约、对外 API DTO 与 OpenAPI 生成源（10 §2.1）；FastAPI 的 OpenAPI 3.1 自动生成与结构化 `{"detail": ...}` 错误体直接对齐 NFR-CMP-2 与 ADR-011；官方 Python SDK（NFR-API-3）可与服务端共享模型；docling-serve 与对标基线同为 FastAPI + OTel，NFR-OBS-1…9 的仪表化代码路径可移植而非重写；stdio 是「一任务一进程」模型的零额外设施通道——无端口分配、无监听生命周期、崩溃即 EOF + 非零 exit、取消即杀进程组。
- **缺点**：服务层吞吐受 GIL 限制（本场景不构成瓶颈，见下）；Python 3.11+ 的最低版本对客户基线镜像有要求；行协议不能内嵌裸换行、且父侧必须先起 reader 协程否则管道写满会死锁；HTTP 层与内核同为 Python 意味着同一个 CVE 若命中栈框架，影响面覆盖两层。
- **代价**：放弃了 Rust 在类型安全与并发上的优势，且这个放弃是主动的——按 10 §5.2 的翻转条件，只有「内核不再是 Python」或「服务层被实测为瓶颈」才重开。

## 决策

**采纳方案 F。**

1. **服务层语言：Python ≥3.11。** 与 FastAPI 0.165.1 的 `requires_python` 和 `subprocess` 的 `process_group` 参数（3.11+）对齐。版本下限取 3.11 而非 3.10 是因为 `process_group` 是 ADR-001 取消语义（杀进程组而非杀单进程）的直接手段。
2. **服务框架：FastAPI + uvicorn，Pydantic v2 作为唯一 schema 源。** OpenAPI 3.1 从类型注解自动生成（NFR-CMP-2 契约先行），结构化错误体用 `HTTPException` + 全局 `exception_handler` 钉死形状（ADR-011）。
3. **内核集成：每任务独立子进程 + stdio 单行 JSON 请求/响应 + stderr 结构化日志 + 大结果文件路径回传。**
   - 父 → 子 stdin：一行 JSON（task_id、输入路径、格式嗅探结果、限额、输出目录）。
   - 子 → 父 stdout：一行 JSON（status、`schema_version`、内联结果或结果路径、warnings、耗时）。
   - 子 → 父 stderr：结构化日志行，`request_id` 贯穿（NFR-OBS-2）。
   - 超时/取消：父对进程组 `SIGTERM` → 宽限期 → `SIGKILL`（NFR-ISO-2）。
   - 崩溃：子非零退出，父读 stderr + exit code，映射为结构化错误体。
   - **大结果不进管道**：超过 `result_inline_max_bytes`（初值 1 MiB，ADR-012）的结果由子进程写入 `{output_dir}/result.json`，stdout 响应只回路径与字节数，父侧再决定内联回传还是登记为外置对象。管道永远不承载 100 MB 级 payload。
4. **并发控制放在服务层的信号量**，不放在协议里：限制在飞子进程数（对应 NFR-PERF-7 背压与租户配额），每任务独立进程组、互不共享内存，与 ADR-001 的进程级隔离和 NFR-ISO-5 对齐。
5. **明确不做**：gRPC 门面（ADR-011 已排除对外，内部无消费方）；跨语言绑定（方案 E）；服务↔内核的流式解析协议（SSE/自定义 chunk 推进度——进度与状态归 ADR-006 的任务模型）；常驻内核进程池 + 多路复用 stdio（与 ADR-001 每任务新进程冲突）；第二套 IPC schema 语言（JSON + Pydantic 单源）。

**服务层语言不是性能优化项。** 06 §六记录的性能悬崖发生在解析引擎热路径（openpyxl 34.2 s vs Rust 4.4 s 同路径），不在 HTTP 层。在一个「解析以秒计、HTTP 以毫秒计」的架构里，把 API 层换成 Rust 换来的是不在瓶颈上的收益，而付出的是双运行时税。

## 后果

### 正面

- **一份 schema、一次契约测试。** Pydantic 模型同时是内核 IPC 消息、对外 API DTO、OpenAPI 生成源。改一个字段改一处，漂移在测试期暴露。09 §一 记录的「Python 生产者 / Rust 消费者、250 字段各写一遍」这类摩擦不会在服务↔内核这条边界上复刻。
- **交付面只有一条依赖链。** `requirements.lock.txt` 一份，`pip download --find-links` 离线包一条链（07 §3.5），SBOM 与 CVE 门禁只需 `pip-audit` 一套（ADR-009 的 `cargo-audit` 分支不启用）。
- **进程边界天然契合。** stdio 是「一任务一进程一管道」模型的零额外设施通道；四候选里只有它把正常完成、崩溃、超时、cgroup OOM、父侧取消、管道写满这六种场景收敛到「exit code + 三根管道」一套机制（10 §4.3.1），HTTP/UDS/gRPC 都要把「进程死了」与「HTTP 返了 5xx」两套语义对齐。
- **观测范式可移植。** docling-serve 与对标基线同为 FastAPI + OTel + Prometheus，NFR-OBS-1…9 的 span 层级与指标口径照抄移植即可，不必从零设计仪表化。
- **官方 SDK 成本最低。** NFR-API-3 的 Python SDK 可与服务端共享模型，CLI（NFR-API-4）用同一套模型做参数解析。

### 负面 / 代价

- **GIL 留在服务层。** 高并发下解析子进程的等待会占住事件循环线程的调度配额。单进程内的 CPU 密集逻辑（schema 组装、大结果序列化）不能靠多线程横向扩。这是主动接受：真正的并发来自「一任务一进程」，不在服务层线程池。
- **Python 3.11+ 的客户基线是交付前提，本轮未查。** FastAPI 0.165.1 与 `process_group` 都要求 3.11+。若客户目标镜像钉在 3.10，需降 FastAPI 大版本或改用 `start_new_session=True`（3.2+ 可用，但语义是 setsid 而非 setpgid，与 NFR-ISO-2 的进程组语义不完全等价）。这是交付前必须向客户确认的环境事实。
- **同一 CVE 可能同时命中两层。** HTTP 栈与内核同为 Python，栈框架级漏洞影响面覆盖 API 层与解析层。缓解手段是 SBOM 门禁 + 快速升级通道（NFR-SEC-11），不是换语言。
- **行协议有实现陷阱。** 父侧必须先起 reader 协程再写 stdin，否则子进程写满管道缓冲会死锁；JSON 字符串内换行会被转义所以「不能内嵌换行」这条弱点在结果走文件后不成立。这两点必须在实现阶段用测试钉住。
- **双运行时税是省下的，不是白拿的。** Rust 的类型安全、并发模型、静态链接全部没拿到。若日后有人拿「Python 慢」重开选型，必须用 10 §5.2 的翻转条件回答，不能只引第三方框架跑分。
- **兼容模式让「唯一对外格式」的成本上浮。** ADR-003 的结论是 Core Schema 为唯一对外格式，但 09 §七 记录了既有的两种序列化模式，兼容模式实为第二条序列化路径，其维护成本由本 ADR 的单源 Pydantic 模型部分抵消，但并未归零。

### 需要后续处理

1. **ADR-001 的两个钩子在本 ADR 关闭**：父子 IPC 的序列化格式（单行 JSON）与大小阈值（`result_inline_max_bytes` 初值 1 MiB，超出落盘）。ADR-001 需回填这两项。
2. **NFR-API-2 的 MCP server 尚无归属 ADR。** ADR-011 §四明确把 MCP（NFR-API-2）、Python SDK（NFR-API-3）、CLI（NFR-API-4）划为「REST 之上的客户端封装，不在本 ADR 裁决」，其余 11 份 ADR 也没有认领它。本 ADR 只解决内部内核 IPC 通道，**不是** MCP 的 stdio 传输——两者是两回事，只是共用「stdio 传输」这一成熟机制。MCP 的对外形态需要单独一份 ADR（NFR-API-2 为 P1，首个可用版本后补齐）。
3. **客户目标环境的 Python 版本基线待确认**，见「负面 / 代价」第 2 条。
4. **服务层语言的同机基准数据缺失。** 本 ADR 拒绝引用任何第三方「Rust 比 Python 快 N 倍」的框架跑分（硬件不同、序列化路径不同，不可比）。ADR-004 落地后补一次同机 HTTP 吞吐/延迟压测，作为翻转条件 2 的判定依据。
5. **stdio 的背压与死锁边界要有专门测试**（实现阶段），以及 10000 次解析后 fd/RSS 不涨超 5% 的长稳测试（NFR-ISO-5）。
6. **模型加载是否允许常驻**（ADR-001 后续处理第 3 条）会反过来影响「每任务新进程」的耗时预算，需与本 ADR 联合标定。

## 验收

对应 [../non-functional-requirements.md](../non-functional-requirements.md) 的具体条目与验证手段：

| NFR | 验收方式 |
|---|---|
| NFR-API-1 / NFR-CMP-2 | OpenAPI 3.1 文档从 FastAPI 自动生成；CI 断言导出的 schema 与仓库内版本一致（契约漂移门禁） |
| NFR-API-3 | 官方 Python SDK 与服务端共用同一份 Pydantic 模型；CI 跑 SDK↔服务端的契约测试 |
| NFR-ISO-2 | 注入 sleep 型孙进程子任务，超时后 `ps` 断言无残留（父侧杀的是进程组） |
| NFR-ISO-5 | 长稳测试：连续 10000 次解析，断言 fd 数与 RSS 增长 ≤5% |
| NFR-LIM-9 | 超过 120 s 墙钟的任务被 `SIGTERM`→`SIGKILL` 打断，断言返回超时错误且 stderr 有子进程现场 |
| NFR-OBS-1/2 | 断言一条文件一条 trace、span 层级完整；断言日志为结构化格式且含 request_id / file_id / format / engine / warnings / duration |
| NFR-OBS-5 | 起 OTLP collector 断言收到 span 与 metric；`/metrics` 端点可被 Prometheus 抓取 |
| NFR-SEC-11 | CI 跑 `pip-audit`，阻断级 advisory 阻断镜像发布；产出 SBOM |
| NFR-OFF-1…6 | 气隙环境装镜像后跑原生格式解析（docx/xlsx/pptx/txt），全程无外网访问 |
| NFR §0 架构要求 | CI 同时构建 `linux/amd64` 与 `linux/arm64` 镜像，并在 arm64 上跑最小用例 |
| IPC 契约 | 子进程协议以契约测试锁定：一行 JSON 请求 → 一行 JSON 响应；崩溃（注入未捕获异常）时父侧拿到非零 exit + stderr 尾部并映射为结构化错误体 |

## 关联

- ADR-001（进程边界与隔离模型）——本 ADR 关闭其 IPC 格式与大小阈值两个钩子
- ADR-003（输出 schema 与版本化）——Pydantic 模型是 Core Schema 的代码态投影
- ADR-006（异步任务模型与队列）——队列在服务层，不在框架内置 BackgroundTasks 里
- ADR-009（组件准入与许可）——本选型全部依赖在 permissive 白名单内，`cargo-audit` 分支不启用
- ADR-011（API 契约形态与版本化）——FastAPI 原生提供 OpenAPI 3.1 描述，不引入 gRPC
- ADR-012（结果持久化与对象存储）——stdio 协议显式区分内联字段与结果路径
- [../research/10-language-stack.md](../research/10-language-stack.md)——本 ADR 的直接输入
