# Pumice 架构与接入方式

面向两类读者：

- **客户方**：想把 Pumice 接进自己的系统（离线、内网、零外网）。
- **使用者**：想弄明白「这东西到底怎么跑、数据怎么流、我在哪一环插进去」。

---

## 一、它是什么

Pumice 是一个**文档解析 HTTP 服务**。你给它一份文档（PDF / Word / Excel /
PPT / Markdown / 图片），它给你一份**带坐标的结构化 JSON**——每个内容块在
原文的哪一页、哪个位置、是什么类型、有几级标题、从哪来的。

它的位置在 RAG 管线的**最前面**：

```
原始文档
   │
   ▼
┌──────────────┐
│  Pumice      │  解析：切块 + 定坐标 + 标标题层级 + 判质量
│  （本项目）  │
└──────────────┘
   │  结构化 JSON（Core Schema 1.2.0）
   ▼
┌──────────────┐
│  向量库 /    │  embedding、切分、检索
│  RAG 检索层  │
└──────────────┘
   │
   ▼
  LLM 问答
```

**为什么中间需要它**：直接把 PDF 丢给 LLM，模型看到的是一堆没有结构的字符流——
表格变成一串数字，标题和正文混在一起，多页文档的分页信息全丢了。Pumice 做的事
是把这些结构**先抽出来并钉在坐标上**，后面的环节才有东西可用。

**它不做的事**：不做 embedding、不做向量检索、不做问答、不调 LLM。它只解析。

---

## 二、内部结构

```
                 ┌──────────────────────────────────────────────┐
   HTTP 请求 ───▶ │  FastAPI 接入层（src/pumice/service/）        │
                 │                                              │
                 │  /v1/*        正式 API（ADR-007 认证必填）    │
                 │  /ui/api/*    操作台数据通道（会话 cookie）     │
                 │  /ui/         操作台页面（静态产物）           │
                 │  /mcp         MCP server（可选 extra）        │
                 └───────────────┬──────────────────────────────┘
                                 │
                    ┌────────────▼────────────┐
                    │  队列（SQLite，权威状态） │  ADR-006
                    └────────────┬────────────┘
                                 │ worker 认领
                    ┌────────────▼────────────┐
                    │  内核子进程（每任务一个） │  ADR-001
                    │  ↓                      │
                    │  引擎链（按页降级）      │  ADR-005
                    │  pdf-inspector → OCR →… │
                    └────────────┬────────────┘
                                 │
                    ┌────────────▼────────────┐
                    │  结果 + 原文（对象存储）  │  ADR-012
                    │  fs 或 S3 兼容           │
                    └─────────────────────────┘
```

### 六个关键设计

| 设计 | 为什么 | 在哪 |
|---|---|---|
| **每个任务一个子进程** | 解析引擎当不可信组件。崩溃、OOM、挂死只杀子进程，不影响服务进程，也不污染同批次的其他任务。有 wall-clock 超时与内存上限，超限杀整个进程组 | ADR-001 |
| **按页降级，不是按文件** | 一个 100 页的 PDF 里可能只有第 7 页是扫描件。整文件降级会浪费前面 99 页的精度；按页判定才能「好的页用好的引擎，差的页才升级」 | ADR-005 |
| **DB 是任务状态的权威** | 队列状态存 SQLite，不在内存里。多副本部署时任一副本都能认领任务；状态轮询与 SSE 订阅读的都是同一份真相 | ADR-006 |
| **坐标 0..1 归一化** | bbox 与页面尺寸解耦。前端按当前缩放换算，缩放/换设备不必重新解析 | ADR-003 |
| **租户贯穿全链路** | `tenant_id` 从凭证派生，进请求上下文、队列消息、持久化行、对象存储路径、日志标签。跨租户读一律 404（不泄漏存在性） | ADR-007 |
| **结果分内联与外置** | 小结果内联在响应里；大的落对象存储，列表接口分页 | ADR-012 |

---

## 三、怎么接

### 3.1 三种接入面

| 面 | 用途 | 认证 | 契约 |
|---|---|---|---|
| **REST** `/v1/*` | 程序化集成：RAG 管线、批处理、CLI | API Key 或 Bearer | **冻结**，OpenAPI 基线在门禁里 |
| **操作台** `/ui/` | 人看解析质量：拖文件进去，看原文与块的对照 | 会话 cookie（操作员不碰 Key） | 不进 OpenAPI |
| **MCP** `/mcp` | AI 助手直连（Claude Code 等） | 进程环境里的凭证 | 工具集与 REST 同构 |

三个面**共用同一套核心**——队列、内核、存储、输出 schema。换个面只是换调用方式，
不换行为。

### 3.2 部署形态

**客户机零 Node、零外网**。Node 只在开发机与 CI 编译阶段存在。

```bash
# 一次性：生成认证配置
pumice-init-auth --output /etc/pumice/auth.json

# 起服务
export PUMICE_AUTH_FILE=/etc/pumice/auth.json
export PUMICE_DATA_DIR=/var/lib/pumice
pumice
```

**Docker**：

```bash
docker compose run --rm pumice-init   # 生成 auth.json（含 ui 段）
docker compose up -d
```

`docker-compose.yml` 的 `PUMICE_BIND` 默认 `127.0.0.1`——界面与 API 都在本机。
要让客户内网其他人访问，改成 `0.0.0.0` 并在网关层做访问控制。

**离线**：镜像构建断网（`docker build --network=none`），只 COPY 本地产物。
运行时 `PUMICE_AIRGAP=1`（默认）禁出网。

### 3.3 认证

正式 API 用 **API Key**（简单）或 **Bearer JWT**（接客户既有 IdP，零出网本地验签）：

```bash
curl -H "X-Pumice-Api-Key: $KEY" http://127.0.0.1:8000/v1/parse \
  -F "file=@report.pdf" \
  -F "retainSource=true"
```

Key 走 **header 不走 query**——query 会进 access log。

操作台**不需要 Key**。打开 `/ui/` 服务端就签一个 HttpOnly 会话 cookie（ADR-015）。

### 3.4 同步还是异步

```bash
# 同步：等结果。等待窗（默认 120s）内没做完就自动转异步，返回 202 + jobId
curl -X POST .../v1/parse -F "file=@big.pdf"

# 显式异步：立即返回 202 + Operation-Location
curl -X POST .../v1/jobs -F "file=@big.pdf"

# 轮询
curl .../v1/jobs/<jobId>

# 订阅进度（SSE，支持 Last-Event-ID 续传）
curl -N .../v1/jobs/<jobId>/events
```

**同步端点是异步的薄封装**（ADR-006 决策 2），两条路共用同一条入队-认领-执行
路径与同一份输出 schema。所以从同步切到异步不用改业务逻辑。

### 3.5 拿结果

```bash
curl .../v1/jobs/<jobId>/result
```

```jsonc
{
  "schema_version": "1.2.0",
  "content": [
    {
      "type": "text",
      "text": "第一节 概述",
      "heading_level": 1,
      "content_origin": "title",
      "page_number": 0,          // 0 基
      "bbox": { "x0": 0.12, "y0": 0.05, "x1": 0.66, "y1": 0.07 }  // 0..1 归一化
    },
    {
      "type": "table",
      "html": "<table>…</table>",  // 表格主形式是 HTML（唯一无损中间格式）
      "page_number": 0,
      "bbox": { … }
    }
  ],
  "diagnostics": {
    "degraded": true,             // 是否发生降级
    "degraded_from": "layout-model",
    "degraded_to": "ocr",
    "warnings": [ … ]
  },
  "extra": {
    "engine__primary": "pdf-inspector",
    "pumice__page_quality": { "pages": [ { "page": 1, "grade": "good", "garbleRatio": 0.004 } ] }
  }
}
```

**给下游用的三个字段**：

- `bbox` —— 块在原文的位置（用于高亮、溯源、切片时的上下文扩展）
- `heading_level` —— 标题层级（RAG 切分时按标题分节）
- `content_origin` —— 块从哪来（`body` / `title` / `list` / `table` / `header` /
  `footer` / `footnote` / `endnote` / `comment` / `notes` / `code`）

**质量字段**：界面显示的是**结构健康度**（逐页乱码率 + 四档等级），**不是解析
准确率**。准确率需要人工标注的 gold，线上拿不到——报一个没有 gold 支撑的分数
是自欺。

### 3.6 原文留存

**原始文档默认不留存**（ADR-012 决策 3）——它是客户最敏感的数据。

- 正式 API：要原文得显式带 `retainSource=true`。
- 操作台：**默认留存**。界面要把 bbox 叠在原文上画对照，没原文就没得画。

留存期与结果一致，过期后取回返回 410。

---

## 四、典型接入场景

### 场景 A：RAG 管线（最常见）

```
上传 → Pumice 解析 → 按 heading_level 切分 → embedding → 向量库
```

```python
from pumice.client import Client

client = Client(base_url="http://pumice:8000", api_key=KEY)
job = client.parse("manual.pdf")
for block in job.result["content"]:
    if block.get("heading_level"):
        # 标题块 → 新的 chunk 起点
        ...
    # block["bbox"] 带着 → 检索命中后能回原文高亮
```

> 客户端**不暴露** ``retain_source``——原文留不留存是服务端的事（ADR-012
> 决策 3）。要原文就直接打 REST，显式带 ``retainSource=true``。

### 场景 B：批量预处理

```bash
# 逐个提交（不阻塞前面的）
for f in docs/*.pdf; do
  pumice-client submit "$f"
done

# 或者等终态，并把结果写进文件
pumice-client parse manual.pdf --output result.json

# 批量：每个结果写一个同名 json
pumice-client batch 'docs/*.pdf' --output-dir out/
```

### 场景 C：解析质量验收

打开 `/ui/`，拖进客户的真实文档。看：

- **哪块没识别出来** —— 左边原文上没被框住的地方
- **哪页降级了** —— 右上「逐页用了哪个引擎」
- **哪页质量差** —— 右中的四档等级与乱码率

这是给客户看的**质检台**，不是给工程师用的调试器。

### 场景 D：AI 助手直连（MCP）

```
Claude Code / 其他 MCP 客户端 → /mcp → Pumice 工具集
```

工具集与 REST 端点同构：`parse_document`、`submit_document`、`get_job`、
`get_result`、`cancel_job`、`list_jobs`、`health`。不多不少。

---

## 五、怎么判断环境可用

**部署自检**（私有化交付时客户首先要确认的）：

```bash
curl -H "X-Pumice-Api-Key: $KEY" http://127.0.0.1:8000/v1/ready
```

回答「这套环境到底能解析什么」：引擎加载了吗、认证配了吗、MinerU 通不通、
哪些插件被拒了及原因。

**台架报告**（一键体检，产出可交付的 Markdown）：

```bash
docker exec pumice pumice-bench report --output /tmp/pumice-report.md
```

含总体结论、环境事实、逐项目标与实测、处置建议（缺什么、影响哪几项、怎么补）。

---

## 六、失败时怎么查

| 症状 | 先看 |
|---|---|
| 401 | Key 配了吗？`auth.json` 路径对吗？两种凭证别同时带（400 `ambiguous_credentials`） |
| 403 `ui_disabled` | `auth.json` 里 `ui.enabled: false` |
| 401 `ui_session_required` | 多租户部署且没配 `ui.tenant_id` → 会话不签发（ADR-015） |
| 404 `job_not_found` | 任务不存在**或**不属于你的租户——两者故意不区分（不泄漏存在性） |
| 429 `tenant_quota_exceeded` | 租户配额用尽；`auth.json` 的 `tenants` 段可调 |
| 429 `queue_saturated` | 全局队列满，退避重试 |
| 410 `result_expired` / `source_expired` | 结果或原文过了保留期 |
| 415 `unsupported` | 格式不支持，或该格式的引擎没就绪（看 `/v1/ready`） |
| 422 `encrypted` / `corrupt` | 文档加密或损坏 |

**排障 ID**：每个响应体都带 `requestId`，日志与响应体对得上。

---

## 七、决策记录

`docs/adr/` 下 15 篇 ADR，每篇记录一个决策的备选方案、取舍与后果：

| ADR | 决策 |
|---|---|
| 001 | 解析内核的进程边界与隔离模型 |
| 002 | 格式插件注册表与扩展契约 |
| 003 | 统一输出 schema 的定义与版本化策略 |
| 004 | 实现语言与服务框架选型 |
| 005 | 引擎适配层、降级链与熔断 |
| 006 | 异步任务模型与队列实现 |
| 007 | 认证、授权与多租户隔离 |
| 008 | 镜像构建、离线分发与权重预置 |
| 009 | 第三方组件准入与许可策略 |
| 010 | 可观测性栈与指标口径 |
| 011 | API 契约形态与版本化 |
| 012 | 结果持久化与对象存储抽象 |
| 013 | MCP server 与两种传输 |
| 014 | 解析可视化界面的前端工具链 |
| 015 | UI 操作台的会话认证与零 Key 闭环 |
