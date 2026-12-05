# 10 · 实现语言与服务框架选型（服务层 / 内核集成）

调研日期：2026-12-05。方法：PyPI JSON API 与 crates.io API 实测版本/wheel/许可；GitHub REST 取 star 与 LICENSE；官方文档原文（FastAPI / Starlette / Litestar / Python subprocess / axum）；Docker Hub registry API 取基础镜像体积；对照已定 ADR 与 NFR。二手对比文未采信；性能数字凡未同机实测一律不写。

## 结论要点

1. **解析内核的语言已被生态锁死在 Python**（Docling / MinerU / PaddleOCR / pdfplumber 等全部是 Python 包）——这不是选型，是前提。「服务层用什么语言」是独立问题，但必须与「内核是 Python 子进程」（ADR-001）一起解。
2. **服务层推荐 Python + FastAPI**。四个维度里，与 Python 内核的集成代价和私有化交付代价是决定性的：单一运行时、单一依赖树、单一 SBOM 工具链；框架成熟度上 FastAPI 把 OpenAPI 生成、Pydantic 校验、结构化错误体做成了默认行为，正好对齐 ADR-011 / NFR-CMP-2。
3. **Rust 服务层落选不是因为 axum 弱**（axum 0.8.9 MIT、6.48 亿下载、tower 生态成熟），而是双运行时税：镜像里必须同时装 Rust 二进制与 Python 内核运行时，IPC schema 要在 serde 与 Pydantic 两侧各维护一份，SBOM 要跑 `cargo-audit` + `pip-audit` 双门禁——换来的收益（服务层更快）打不到瓶颈上，瓶颈在解析不在 HTTP。
4. **Go 服务层同样落选**：与 Rust 相同的双运行时问题，且 OpenAPI 走 swaggo 注解式生成，不是 schema-first；与 Python 内核无任何集成优势。
5. **服务框架在 Python 侧选 FastAPI**：相对 Starlette 省掉整层自建的请求校验与 OpenAPI；相对 Litestar 生态与生产先例压倒性（105k vs 8.5k star，docling-serve 与对标基线 file-parser-api 都是 FastAPI）；Django REST / Flask 落选理由见 §三。
6. **内核集成选「子进程 stdio JSON 行协议 + 大结果走文件路径」**。ADR-001 已定每任务独立子进程，stdio 是该模型的零额外设施通道：无端口分配、无监听生命周期、崩溃即 EOF + 非零 exit、取消即杀进程组（NFR-ISO-2 已要求）。>100MB 结果不进管道，子进程写临时文件、响应只回路径——与 ADR-012 外置通道对齐。
7. **与已定裁决零冲突**：推荐组合兼容 ADR-001（独立子进程）、ADR-003（JSON 承载 Core Schema）、ADR-011（对外 REST、无 gRPC）、ADR-012（大结果外置）。ADR-004 待写，本文是其直接输入。
8. **翻转条件**：仅当内核不再是 Python（例如全量换成 Rust 原生解析库）时，服务层语言才值得重开；「客户只有 arm64」不构成翻转——07 §五已实测默认栈 Python wheel 在 linux/arm64 全部可装。

---

## 一、前提核实：内核语言确实已被锁死

「引擎生态几乎全是 Python」这条前提，不采信转述，直接拉上游打包元数据：

| 引擎 | 打包事实 | 来源 |
|---|---|---|
| Docling | `pyproject.toml` `[project] name = "docling-slim"`，`license = "MIT"`，classifiers 含 `Programming Language :: Python :: 3.10`–`3.14` | raw.githubusercontent.com/docling-project/docling/main/pyproject.toml [实测] |
| pypdf | PyPI JSON：`pypdf 7.2.0`，`requires_python >=3.10`，`BSD-3-Clause` | pypi.org/pypi/pypdf/json [实测] |
| pdfplumber / pdfminer.six / openpyxl / python-docx / python-pptx | 07 §五已实测为 `py3-none-any` 纯 Python wheel | research/07 §五 |
| MinerU / PaddleOCR / Marker | 01-engines 全部按 Python 包盘点（pip 安装路径） | research/01 §一 |

**含义**：无论服务层选什么语言，交付镜像里必须有 Python 运行时 + 上述依赖树。服务层语言选择只能在「要不要再加第二套运行时」这个维度上做文章，不能幻想「换语言就甩掉 Python」。

同时核实 ADR-001 已定的边界（决策清单原文）：

> 每个解析任务在独立子进程（独立进程组）内跑，cgroup 限额 + wall-clock 超时 + 内存/文件配额；引擎一律按不可信组件对待

以及 ADR-001 后果节留的两个钩子：

- 「与 ADR-004 实现语言选型联动（Rust fork/exec 与 Python 的成本结构不同）」
- 「父子 IPC 的序列化格式与大小阈值（与 ADR-003 的 schema、ADR-012 的外置存储分界对齐）」

即：**IPC 协议与服务层语言本来就是 ADR-004 要一起回答的问题**，本文覆盖两者。

---

## 二、服务层语言四维对比

### 2.1 维度一：与 Python 内核的集成代价

ADR-001 选了「每任务独立子进程」，所以**同语言 ≠ 免 IPC**——父子之间永远要跨进程边界。真正的差异在边界两侧各自付出什么：

| 子项 | Python 服务层 | Rust / Go 服务层 |
|---|---|---|
| 进程边界本身 | `asyncio.create_subprocess_exec` / `subprocess.Popen`，标准库现成；`start_new_session=True`（3.2+）或 `process_group=`（3.11+）直接拿独立进程组 | Rust `tokio::process` / Go `os/exec` 同样能做；ADR-001 提到「Rust fork/exec 与 Python 成本结构不同」，但两边都必须实现进程组、僵尸回收、stderr 采集——**机制成本对等** |
| IPC schema 共享 | **一份 Pydantic 模型**可同时服务：① 内核请求/响应消息 ② 对外 API DTO ③ OpenAPI 生成源。改字段只改一处 | serde struct（Rust）/ struct tag（Go）与 Pydantic 模型**两份**，靠 JSON Schema 或 OpenAPI 代码生成对齐；生成器本身是新依赖与新失败点 |
| 类型一致性 | 同一解释器、同一套类型注解，契约测试直接 import 两侧 | 跨语言契约测试要拉起两个 toolchain；09 记录的「Python 生产者 / Rust 消费者」双实现摩擦（250 字段各写一遍）会在**服务↔内核**这条边界上再复刻一次 |
| 依赖树 | `requirements.lock.txt` 一份，`pip download --find-links` 离线包一条链（07 §3.5） | pip + cargo/go mod 双锁文件、双离线缓存、双镜像层 |
| 失败链路 | 子进程 traceback → stderr → 父侧结构化日志，同一语言可直接按异常类型分类 | Python traceback 要在 Rust/Go 侧按字符串/exit code 重新归类，错误码表双份 |

**结论**：集成维度 Python 明确占优，且优势落在「少一份 schema、少一套工具链」这种随时间线性放大的成本上，不是一次性成本。

### 2.2 维度二：服务框架成熟度

异步、OpenAPI 生成、结构化错误、后台任务、连接池——逐项对照（全部一手）：

| 能力 | FastAPI | Starlette | Litestar | axum（Rust） | Go 栈（net/http+chi / gin） |
|---|---|---|---|---|---|
| 异步 | ASGI，`async def` 端点 | ASGI 底座 | ASGI | tokio | goroutine / 标准库 |
| OpenAPI 生成 | **从类型注解 + Pydantic 自动生成**；官方文档：「Standards-based: OpenAPI and JSON Schema」；OpenAPI 3.1 字段自 FastAPI 0.99.0 起可用 | **无**（README 功能清单无 OpenAPI） | **有**（docs：「OpenAPI schema generation」） | **无内置**，靠第三方 utoipa 6.0.0（crates.io 7148 万下载） | swaggo/swag 13k star 注解式；kin-openapi / oapi-codegen 另选 |
| 结构化错误体 | `HTTPException` → `{"detail": ...}`；`@app.exception_handler` 可整体替换；`RequestValidationError` 默认 422 带 `detail` 数组 | 可自建 | Problem Details 内置 | 自建 `IntoResponse` | 自建 |
| 请求校验 | Pydantic 模型即 schema | 无 | DTO / Pydantic 可选 | extractor 需手写或配 utoipa | 手写 |
| 后台任务 | `BackgroundTasks`（响应后同进程执行；官方文档明言更重的活该上 Celery 类工具） | in-process background tasks | 有 | tokio spawn | goroutine |
| 连接池 / 中间件 | 依赖注入 + Starlette middleware | middleware | middleware + DI | tower middleware | 中间件 |

**关键对齐点**：NFR-API-1 / NFR-CMP-2 要求 **OpenAPI 3.1 契约先行**。FastAPI 的路径是「Pydantic 模型 → 同时产出校验代码与 OpenAPI」——契约与实现同源，漂移会在测试期暴露；axum + utoipa / swaggo 是「代码写完再抽注解生成」，契约先行要反过来（先写 OpenAPI 文件再 codegen），多一道工序且社区范式默认是后者。

### 2.3 维度三：私有化交付代价

| 子项 | 证据 | 判读 |
|---|---|---|
| Web 栈 wheel 可得性 | FastAPI 0.165.1 / Starlette 1.10.0 / Litestar 2.25.0 / uvicorn 0.55.0 / pydantic 2.14.4 均为 `py3-none-any`（PyPI JSON 实测） | 纯 Python，双架构零障碍 |
| arm64 二进制依赖 | 07 §五实测：torch / onnxruntime / tokenizers / numpy / pillow / orjson 均有 `manylinux_*_aarch64` | 服务层若用 orjson 加速序列化，arm64 也有轮子 |
| 运行时体积 | Docker Hub 实测压缩传输体积：`python:3.12-slim` ≈ **43.3 MB**；`golang:1.24-alpine` ≈ **83.3 MB**；`alpine:3.21` ≈ 3.6 MB；`rust:1.84-slim` ≈ 285 MB（构建期） | 单看基础镜像 Go 最小，但**最终镜像必须叠 Python 内核依赖树**（07 实测 docling-serve-cpu 1.95 GB）——服务层那几十 MB 不是变量 |
| 双运行时税 | Rust/Go 服务层 = 二进制 + CPython + pip 树同镜像 | 构建链、缓存层、CVE 扫描面全部 ×2；NFR-SEC-11 要求 SBOM + `pip-audit`，若引入 Rust 还要 `cargo-audit`（ADR-009 已预留此分支） |
| 许可 | FastAPI MIT / Starlette BSD-3 / Litestar MIT / pydantic MIT / uvicorn BSD-3（PyPI 实测） | 全在 ADR-009 permissive 白名单内 |
| 离线安装 | 07 §3.5：`pip download -d wheels/` + `--no-index --find-links` | 现成范式，无需为服务层新开离线通道 |

**结论**：交付维度 Python 占优，根因是「镜像里反正要有 Python」；Rust/Go 只增加不减少。

### 2.4 维度四：可观测性与运维生态

| 栈 | 一手事实 |
|---|---|
| Python | `opentelemetry-sdk 1.46.1` Apache-2.0 纯 wheel；`prometheus-client 0.26.0` 纯 wheel；FastAPI 0.165.1 的依赖列表**已默认包含 `opentelemetry-api>=1.44.0`**（PyPI requires_dist 实测），extras 提供 SDK 与 OTLP exporter；docling-serve 生产范式 = FastAPIInstrumentor + Prometheus + OTLP（03 §6.2） |
| Rust | crates.io `opentelemetry 0.33.1`，下载 3.58 亿；生态成熟 |
| Go | OTel Go 官方支持，本轮未单独拉版本（见存疑） |
| 基线延续 | file-parser-api 现状即「Prometheus + OTLP + 结构化日志」（baseline §一）——Python 栈已有可继承的仪表化代码路径 |

**结论**：三语言 OTel 都够用，不是区分项；Python 的区分点是**与基线和 docling-serve 范式同构**，NFR-OBS-1..9 的 span/指标口径可以照抄移植而非重写。

### 2.5 四维总排序

| 排名 | 语言 | 一句话理由 |
|---|---|---|
| 1 | **Python** | 内核同语言、单依赖树、FastAPI 把 OpenAPI/校验/错误体做成默认、交付与观测全部对齐已定裁决与基线 |
| 2 | Rust | 服务层性能与 axum 生态是真优势，但双运行时 + 双 schema 把优势吃光；仅当「服务层 CPU 成为瓶颈」时才值得重评（当前证据不支持） |
| 3 | Go | 无内核集成优势、OpenAPI 非 schema-first、双运行时同罪；相对 Rust 无翻盘点 |

**Rust 落选的正面写清楚**（避免误读为「Rust 不行」）：axum 0.8.9（MIT，star 28174，crates.io 下载 648,486,951，更新至 2026-04-14）配合 tower 中间件是一流方案；actix-web 4.21.0（Apache-2.0）与 poem 3.1.12（MIT OR Apache-2.0）也合格。落选原因是**架构位置**：Pumice 的性能关键路径在子进程内的解析引擎，不在 HTTP 层；06 §六已记录 Python 引擎的性能悬崖（openpyxl 34.2s vs Rust 4.4s 同路径），对策是热路径换引擎/设配额，不是把 API 层换成 Rust。

---

## 三、服务框架选型（Python 侧）

ADR-011 已定：对外只 REST、path `/v1`、结构化错误体、OpenAPI 描述。候选对照：

| 候选 | 事实 | 判定 |
|---|---|---|
| **FastAPI** | 0.165.1 MIT；`py3-none-any`；requires Python ≥3.11；GitHub star 105257（2026-12-05）；依赖 Starlette≥1.6 + Pydantic≥2.9；README：「Standards-based: OpenAPI and JSON Schema」「ready for production」；错误体 `{"detail": ...}` 官方文档示例 | **推荐**。OpenAPI 生成、请求校验、结构化错误、依赖注入四件套开箱即用，直接满足 NFR-CMP-2 与 ADR-011；生产先例 = docling-serve + 对标基线 |
| Starlette | 1.10.0 BSD-3；star 12857；README 自称「lightweight ASGI framework/toolkit」，功能含 WebSocket、in-process background tasks、CORS/GZip/Streaming，**无 OpenAPI、无请求校验** | **落选**：选它等于自己再包一层 FastAPI；03 已证 docling-serve 选的是 FastAPI 而非裸 Starlette |
| Litestar | 2.25.0 MIT；star 8580；docs 明确「dependency injection, security primitives, OpenAPI schema generation」 | **落选**：能力面接近，生态与生产先例差一个量级；团队若无既有 Litestar 资产，不值得为小众栈付招聘/排障成本 |
| Django REST Framework | DRF 3.18.3 BSD-3；Django 6.1.4 | **落选**：ORM/模板/admin 全家桶与「无状态解析 API」错配；引入 Django 生命周期与 ASGI 部署形状更复杂 |
| Flask + ASGI | Flask 3.1.3 BSD-3 | **落选**：Flask 的 OpenAPI 生态靠 flask-smorest 等三方件拼装，异步故事弱于原生 ASGI；无对标先例 |
| axum / actix / poem | 见 §2.5 | **随语言落选**，框架本身不是减分项 |
| Go：net/http+chi / gin / echo / fiber | chi 23285 star MIT；gin 89706 MIT；echo 32904；fiber 40417 | **随语言落选**；另注：四者 OpenAPI 均非一等公民 |

**框架层额外约束核对**：

- ADR-011 要求结构化错误体 → FastAPI `HTTPException` + 自定义 `exception_handler` 即可全局钉死形状（官方 Handling Errors 文档）。
- NFR-API-5 同步/异步双模型 → FastAPI `BackgroundTasks` 只适合轻量收尾；真正的异步任务与队列按 ADR-006 走 DB/消息中间件，**不依赖框架内置队列**——所以「框架有没有 Celery 级队列」不是选型条件。
- NFR-API-3 官方 Python SDK → 服务层是 Python 时，SDK 与服务端可共享 Pydantic 模型（或从同一份 OpenAPI 生成），摩擦最小。

---

## 四、内核集成方式

### 4.1 约束回顾

- ADR-001：每任务**独立子进程 + 独立进程组**；cgroup + wall-clock（NFR-LIM-9 = 120 s）+ 内存配额；超时杀**整个进程组**（NFR-ISO-2）。
- ADR-003：对外唯一格式 = Pumice Core Schema（JSON 承载）。
- ADR-012：小结果内联，大结果外置对象存储；`result_inline_max_bytes` 初始 1 MiB。
- ADR-011：对外无 gRPC（内部是否用 gRPC 未被禁止，但无消费方——09 / 03 §7.1 均证上下游是 HTTP/JSON）。
- 结果体可能 >100MB（题设）；ADR-001 后果节已写「大结果必须走 ADR-012 的外置通道而不是全走管道」。

### 4.2 四候选代价对照

| 通道 | 机制 | 与 ADR-001 契合 | 并发模型 | 取消/超时 | 大结果 | 崩溃观测 | 额外设施 |
|---|---|---|---|---|---|---|---|
| **stdio JSON 行协议** | 父 `create_subprocess_exec`，stdin 写请求行、stdout 读响应行，stderr 收日志 | **原生契合**：一任务一进程一管道，无复用语义 | N 任务 = N 进程，天然并行，无需多路复用 | 杀进程组即断管道；父侧 wait 拿 exit code | **不走管道**：子进程写结果文件，JSON 响应只回路径/元数据（对齐 ADR-012） | EOF + 非零 `returncode` + stderr 尾部即完整现场 | **零**（无端口、无 socket 文件、无 proto） |
| HTTP on localhost | 子进程起 HTTP server，父侧 POST | 违和：每任务起停 server 的开销与端口分配；若改常驻 server 则滑向进程池，与 ADR-001「每任务新进程」张力 | 需端口池或随机端口回传 | HTTP 超时 ≠ 进程组超时，两套时钟要对齐 | 可用 chunked/文件上传，但多一层序列化 | HTTP 5xx 与进程崩溃两种语义要区分 | 端口管理、server 生命周期、客户端重试 |
| Unix domain socket | 子进程 bind 路径，父侧 connect | 比 localhost HTTP 少端口，仍要路径清理与 server 生命周期 | 同 HTTP | 同 HTTP | 同 HTTP | 同 HTTP | socket 路径管理；容器内无额外收益 |
| gRPC | proto 定义服务，子进程起 gRPC server | **最重**：ADR-011 已排除对外 gRPC，内部无现成消费方；proto 要维护 Python + 服务层两侧代码生成 | 长连接多路复用，适合**常驻** worker，不适合一任务一进程 | deadline 与进程组 kill 双轨 | protobuf 大消息同样不该扛 100MB，仍要外置 | status code + trail | protoc 工具链、生成代码、双侧依赖 |

### 4.3 推荐：stdio JSON 行协议 + 文件路径回传

**协议形状**（概念，非实现）：

```
父进程 spawn: python -m pumice.kernel --request-fd 0 ...  （独立进程组）
父 → 子 stdin : 一行 JSON（task_id、输入路径、格式嗅探结果、限额、输出目录）
子 → 父 stdout: 一行 JSON（status、schema_version、内联结果或 result 路径、warnings、耗时）
子 → 父 stderr: 结构化日志行（request_id 贯穿，NFR-OBS-2）
超时/取消: 父对进程组 SIGTERM → 宽限期 → SIGKILL（NFR-ISO-2）
崩溃: 子非零退出，父读 stderr + exit code，映射为结构化错误体
大结果: 子写 {output_dir}/result.json（或分片），stdout 响应仅含路径与字节数；
        父侧按 ADR-012 阈值决定内联回传还是登记为外置对象
```

**为什么不是常驻进程池 + 多路复用**：ADR-001 已否决进程池（决策清单与 ADR-001 备选方案 B 落选）；在每任务新进程的前提下，stdio 的「一管道一任务」没有复用需求，多路复用协议是为不存在的场景付钱。

**为什么 JSON 行而不是 length-prefixed 二进制**：ADR-003 的 schema 本来就是 JSON；单行 JSON 对调试（`request_id` 可 grep）、契约测试（直接比对 dict）友好；解析结果走文件后，单条消息体积可控，行协议的「不能内嵌换行」弱点不成立（JSON 字符串内换行会被转义）。

**并发**：服务层用信号量限制在飞子进程数（对应 NFR-PERF-7 背压与租户配额），每任务独立进程组，互不共享内存——与 03 §3.1「进程级隔离」和 NFR-ISO-5（10000 次 fd/RSS 不涨）直接对齐。

### 4.3.1 崩溃、超时与并发的观测面（stdio 路径）

| 场景 | 父进程可见信号 | 归类去向 |
|---|---|---|
| 正常完成 | stdout 一行 JSON + `returncode=0` | 结果路径 / 内联体 → ADR-012 |
| 崩溃（引擎异常未捕获） | stdout EOF、`returncode!=0`、stderr 尾部 traceback | 结构化错误体（500 级）+ 日志，request_id 贯穿 |
| wall-clock 超时（NFR-LIM-9） | 父侧定时器触发 → `killpg(SIGTERM)` → 宽限期 → `killpg(SIGKILL)` | 超时错误（504/408 级，ADR-011 惯例）；进程组保证孙进程不残留 |
| cgroup 内存打满 | 子进程被 OOM kill，`returncode` 为信号编码 | 资源限额错误，与超时区分（exit status 不同） |
| 父侧取消（客户端断开/任务撤销） | 同超时路径，但由请求上下文取消触发 | 取消语义，不计入引擎故障率 |
| stdout 写满管道阻塞 | 子进程卡在 write | 实现阶段用 reader 协程先行规避（见存疑 5） |

四候选里只有 stdio 把上述六种场景全部收敛到「exit code + 三根管道」一套机制；HTTP/UDS/gRPC 都要把「进程死了」与「HTTP 层返回了 5xx」两套语义对齐，多一次映射就多一处漏报。


**与 ADR-012 的分界**：stdio 响应里的「内联结果」只允许 ≤ `result_inline_max_bytes`（1 MiB 起步）；超过则子进程落盘、父进程走对象存储/分页取回。管道永远不承载 100MB 级 payload。

---

## 五、推荐组合与翻转条件

### 5.1 推荐组合

| 层 | 选型 |
|---|---|
| 服务层语言 | **Python ≥3.11**（与 FastAPI requires_python、`subprocess.process_group` 参数对齐） |
| 服务框架 | **FastAPI**（当前 0.165.1）+ uvicorn（0.55.0）；Pydantic v2 作为唯一 schema 源 |
| 内核集成 | **每任务独立子进程 + stdio 单行 JSON 请求/响应 + stderr 日志 + 文件路径回传大结果**；取消/超时 = 进程组信号 |
| 对外协议 | REST + path `/v1`（ADR-011，不因本选型改变） |

### 5.2 翻转条件（什么情况下重开语言选型）

1. **内核不再是 Python**——若某天默认引擎链整体换成 Rust/Go 原生库（例如纯 Rust PDF 栈且格式覆盖达标），则「同语言集成」优势消失，服务层语言可重开；在 Docling/MinerU/PaddleOCR 仍是主力的现状下不成立。
2. **服务层自身被测出是瓶颈**——压测显示 HTTP 层 CPU/延迟占比显著高于解析子进程等待（当前架构下几乎不可能：解析以秒计，HTTP 以毫秒计）。
3. **交付形态变为「服务层二进制 + 远程内核」**——若未来内核跑在独立机器/独立池（超出 ADR-001 单机子进程模型），跨机器协议（HTTP/gRPC）会取代 stdio，届时语言耦合自然解除；这属于架构假设变更，不是本选型翻转。

**明确不构成翻转的**：

- 「客户环境只有 arm64」——07 §五：默认栈 Python wheel 在 linux/arm64 全部可装，真约束在系统二进制（tesseract 等）与 `onnxruntime-gpu` 无 aarch64，与服务层语言无关。
- 「下游是 Rust」——09 / ADR-011：下游消费的是 REST/JSON 契约，不依赖服务端语言；把服务层改成 Rust 并不能让 synapse/loom 少写一行 serde。
- 「Python 慢」——慢在解析引擎热路径（06 §六），对策是引擎级优化与配额，不是换 API 层语言。

### 5.3 与已定裁决的一致性核对

| 裁决 | 兼容性 |
|---|---|
| ADR-001 独立子进程 | ✅ stdio 就是该模型的自然通道；进程组信号即取消机制 |
| ADR-003 Core Schema | ✅ JSON 单一承载；Pydantic 模型可作为 schema 的代码态投影 |
| ADR-009 permissive 白名单 | ✅ 本选型全部依赖 MIT/BSD-3/Apache-2.0/`MIT OR Apache-2.0` |
| ADR-011 只 REST + `/v1` | ✅ FastAPI 原生 OpenAPI 3.1 描述；不引入 gRPC |
| ADR-012 内联/外置 | ✅ stdio 协议显式区分内联字段与结果路径 |
| ADR-002 entry_points 插件 | ✅ 插件跑在内核子进程（Python），与服务层语言无关 |
| 无冲突发现 | 未发现本文与任何已定裁决矛盾；ADR-004 正文待写，本文只提供输入 |

---

## 六、不要做什么

本次明确划出的不做范围（写了就会超范围或与裁决打架）：

1. **不做 gRPC 门面**（对外违反 ADR-011；内部无消费方，proto + 代码生成是纯负担）。
2. **不做跨语言绑定**——不把 Python 内核经 PyO3 / cgo / ctypes 链进 Rust/Go 服务层。那会把「子进程隔离」（ADR-001/NFR-SEC-10）重新变回同进程风险，且引擎崩溃会带走服务。
3. **不做服务↔内核的流式解析协议**（SSE/自定义 chunk 流推进度）。进度与状态归 ADR-006 任务模型（API 层轮询/可选推送），内核一次任务一次返回；要页级进度再开，不进首发。
4. **不做常驻内核进程池 + 多路复用 stdio**——与 ADR-001 每任务新进程冲突；预热 fork 留给 ADR-001 自己的「后续处理」，不在语言选型里预支。
5. **不做第二套 IPC schema 语言**（不为内核协议单独写 protobuf/FlatBuffers）——JSON + Pydantic 单源。
6. **不做 Go 服务层「先用着」**——双运行时成本从第一天就存在，没有过渡期红利。
7. **不写 ADR-004 正文**——本文是调研输入，决策文本由 ADR-004 负责。
8. **不改任何已定 ADR / NFR / 既有 10 份调研**——发现的唯一「后续处理」是 ADR-001 已列出的 IPC 格式与大小阈值，归 ADR-004/012 落笔。

---

## 来源索引（一手）

**PyPI JSON API（2026-12-05 实测）**
- https://pypi.org/pypi/fastapi/json — 0.165.1 MIT，`py3-none-any`，requires ≥3.11，requires_dist 含 starlette/pydantic/anyio/opentelemetry-api
- https://pypi.org/pypi/starlette/json — 1.10.0 BSD-3
- https://pypi.org/pypi/litestar/json — 2.25.0 MIT
- https://pypi.org/pypi/uvicorn/json — 0.55.0 BSD-3
- https://pypi.org/pypi/pydantic/json — 2.14.4 MIT
- https://pypi.org/pypi/flask/json — 3.1.3 BSD-3
- https://pypi.org/pypi/django/json — 6.1.4 BSD-3
- https://pypi.org/pypi/djangorestframework/json — 3.18.3 BSD-3
- https://pypi.org/pypi/orjson/json — 3.13.0，`manylinux_2_17_aarch64` wheel 在列
- https://pypi.org/pypi/opentelemetry-sdk/json — 1.46.1 Apache-2.0
- https://pypi.org/pypi/prometheus-client/json — 0.26.0
- https://pypi.org/pypi/pypdf/json — 7.2.0 BSD-3

**crates.io API（2026-12-05 实测）**
- https://crates.io/api/v1/crates/axum/0.8.9 — MIT，crate_size 与 created_at 可回溯
- https://crates.io/api/v1/crates/actix-web — 4.21.0
- https://crates.io/api/v1/crates/poem/3.1.12 — `MIT OR Apache-2.0`
- https://crates.io/api/v1/crates/utoipa — 6.0.0，下载 71,476,038
- https://crates.io/api/v1/crates/opentelemetry — 0.33.1

**GitHub REST / raw（2026-12-05 实测）**
- api.github.com/repos：fastapi/fastapi（105257★ MIT）、Kludex/starlette（12857★ BSD-3）、litestar-org/litestar（8580★ MIT）、tokio-rs/axum（28174★ MIT）、actix/actix-web（25029★ Apache-2.0）、poem-web/poem（4469★ Apache-2.0）、gin-gonic/gin（89706★ MIT）、labstack/echo（32904★ MIT）、gofiber/fiber（40417★ MIT）、go-chi/chi（23285★ MIT）、swaggo/swag（13048★ MIT）、getkin/kin-openapi（3329★ MIT）、oapi-codegen/oapi-codegen（8688★ Apache-2.0）
- raw.githubusercontent.com/tokio-rs/axum/master/LICENSE — 首行 `MIT License`
- raw.githubusercontent.com/gin-gonic/gin/master/LICENSE — MIT
- raw.githubusercontent.com/docling-project/docling/main/pyproject.toml — `name = "docling-slim"`，`license = "MIT"`
- raw.githubusercontent.com/Kludex/starlette/main/README.md — 功能清单无 OpenAPI
- raw.githubusercontent.com/fastapi/fastapi/master/README.md — OpenAPI/JSON Schema 声明、production 定位

**官方文档**
- https://fastapi.tiangolo.com/tutorial/handling-errors/ — `HTTPException` → `{"detail": ...}`；`exception_handler`；`RequestValidationError` 422
- https://fastapi.tiangolo.com/tutorial/background-tasks/ — BackgroundTasks 语义与「重活该上 Celery」边界
- https://fastapi.tiangolo.com/tutorial/metadata/ — OpenAPI 3.1 字段自 FastAPI 0.99.0 起可用
- https://docs.litestar.dev/latest/usage/openapi/index.html — OpenAPI schema generation
- https://docs.python.org/3/library/subprocess.html — `start_new_session`（setsid）、`process_group`（3.11+，setpgid）、`preexec_fn` 弃用说明
- https://docs.python.org/3/library/asyncio-subprocess.html — `create_subprocess_exec`
- https://docs.rs/axum/latest/axum/ 与 axum README

**Docker Hub registry API（2026-12-05 实测，压缩传输体积）**
- library/python `3.12-slim` ≈ 43,254,974 B
- library/golang `1.24-alpine` ≈ 83,286,696 B
- library/alpine `3.21` ≈ 3,625,402 B
- library/rust `1.84-slim` ≈ 285–294 MB

**本仓既有裁决与调研**
- docs/adr/README.md 决策清单（ADR-001/003/009/011/012 结论列）
- docs/adr/ADR-001-process-boundary-and-isolation.md（后果节：与 ADR-004 联动、IPC 格式待定）
- docs/adr/ADR-011-api-contract-and-versioning.md（端点面、无 gRPC）
- docs/adr/ADR-012-result-persistence-and-object-storage.md（内联阈值 1 MiB）
- docs/non-functional-requirements.md（NFR-ISO-*/LIM-9/SEC-10/API-1..6/CMP-2/OBS-*/§0 部署前提双架构）
- docs/research/00-index.md、01-engines.md、03-service-architecture.md、07-airgap-readiness.md §五、09-existing-contract.md、licenses.md

---

## 存疑与未查到

1. **未做同机基准**：服务层语言的 HTTP 吞吐/延迟对比无 Pumice 自测数据；本文拒绝引用任何第三方「Rust 比 Python 快 N 倍」的框架跑分（不同硬件、不同序列化路径，不可比）。翻转条件 2 依赖的压测是 ADR-004 落地后的验收项。
2. **Go OTel 库版本未单独拉取**——不影响结论（Go 已因双运行时落选），若重开选型需补。
3. **FastAPI 0.165.1 默认依赖 `opentelemetry-api`**（requires_dist 无 extra 标记）这一行为未在上游 changelog 逐字核对，属 PyPI 元数据实测；若版本升级后移除，NFR-OBS-5 仍需显式装 `opentelemetry-sdk`。
4. **Python ≥3.11 的客户环境基线**：NFR 未写最低 Python 版本；FastAPI 0.165.1 与 `process_group` 参数都要求 3.11+。若客户基线镜像被钉在 3.10，需降 FastAPI 大版本或改用 `start_new_session`（3.2+ 可用）——**属交付前要确认的环境事实，本轮未查客户目标 OS/Python 版本**。
5. **stdio 行协议的背压与死锁边界**（子进程 stdout 写满管道缓冲而父未读）在实现阶段要用测试钉住；协议设计本身常见解法是父侧先起 reader 协程再写 stdin，本文不展开实现。
6. **模型加载是否允许常驻**（ADR-001 后续处理第 3 条）会反过来影响「每任务新进程」的耗时预算，但不改变本文的服务层语言结论——该问题属于 ADR-001/004 联合标定。
7. **未核对 Litestar 在国内私有化项目的实际部署案例**（star 数是全球口径）；落选主因是生态位次而非能力缺陷，若团队有 Litestar 资产可重新评估，但不改变与 Python 内核集成的结构性结论。
