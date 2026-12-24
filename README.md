# Pumice

工业级文档解析服务。可插拔引擎架构、逐页降级、结构保真的输出，以及一个
能看出解析质量的可视化界面。

支持格式：**PDF / DOCX / XLSX / PPTX / Markdown / TXT**（另含 ODF、EPUB、
MHTML 等次要格式）。

---

## 快速开始（私有化）

### 1. 生成认证配置

Pumice **未配置认证时没有任何有效凭证**——不配就不放行。先生成一份：

```bash
pumice-init-auth --output /etc/pumice/auth.json
# 已写入 /etc/pumice/auth.json
# API Key: <你的 Key>
```

### 2. 起服务

```bash
export PUMICE_AUTH_FILE=/etc/pumice/auth.json
export PUMICE_DATA_DIR=/var/lib/pumice
pumice
```

服务默认监听 `127.0.0.1:8000`。改地址用 `PUMICE_HOST` / `PUMICE_PORT`。

**Docker 部署**：

```bash
docker compose run --rm pumice-init   # 生成 auth.json
docker compose up -d                  # 起服务
```

### 3. 调用

```bash
KEY=<你的 API Key>

# 健康检查
curl -H "X-Pumice-Api-Key: $KEY" http://127.0.0.1:8000/v1/health

# 部署自检：这套环境到底能解析什么（引擎、认证、MinerU、被拒插件及原因）
curl -H "X-Pumice-Api-Key: $KEY" http://127.0.0.1:8000/v1/ready

# 同步解析（等结果）
curl -X POST http://127.0.0.1:8000/v1/parse \
  -H "X-Pumice-Api-Key: $KEY" \
  -F "file=@report.pdf" \
  -F "retainSource=true"      # 保留原文，供可视化对照
```

**命令行客户端**：

```bash
export PUMICE_API_KEY=$KEY
pumice-client parse report.pdf --output result.json
pumice-client submit report.pdf        # 异步，返回 jobId
pumice-client wait <jobId>             # 轮询到终态
```

### 4. 看解析质量（操作台）

打开 <http://127.0.0.1:8000/ui/>——**不用填 Key，不用填任务 ID**：

**拖一个文件进去**（或点「选择文件」）→ 服务端解析 → 直接铺开对照视图。

- **左侧**：原文档渲染 + 解析块的坐标框（能直接看出哪块没识别出来）
- **右上**：解析过程——主引擎、块数、是否降级、逐页用了哪个引擎
- **右中**：逐页结构健康度——每页的乱码率与四档等级
- **右下**：解析结果块列表，点块与原文联动

界面用**服务端签发的 HttpOnly 会话 cookie**认证，绑定单一租户（ADR-015）。
操作员不碰 API Key——Key 是后端实现细节。UI 通道还接受 API Key（给脚本用），
但界面本身不需要它。

空态下方有「最近的解析」，点一下就能回到之前的任务，不用手抄任务 ID。

> 界面走独立前缀 `/ui/api/*`，正式 API `/v1/*` 一字未改（ADR-007 / ADR-011
> 的契约面零变化）。要关掉 UI 的数据通道：`auth.json` 里设 `"ui": {"enabled": false}`。

---

## 架构

### 可插拔引擎

解析引擎是**插件**，注册在 `src/pumice/plugins/`，通过 `PluginSpec` 声明
能力、依赖、许可与外呼面。降级链按格式定义在 `src/pumice/plugins/formats.py`。

| 格式 | 降级链 |
|---|---|
| PDF | `mineru` → `pdf-inspector` → `pdf-text` → `pdftotext` ／ OCR：`rapidocr-pdf` → `tesseract-pdf` |
| DOCX / PPTX / XLSX | 结构直读（`office-docx` / `office-pptx` / `office-xlsx`），失败转 `soffice-pdf` 渲染再解析 |
| Markdown | `markdown` → `plain-text` |
| 图片 | `rapidocr` → `tesseract` |

**同档插件是同一能力的多个实现，按序试；跨档才升档**（降级会被标记）。

### 隔离

每个解析任务跑在**独立子进程**里（ADR-001）：崩溃、OOM、挂死不影响服务进程，
也不污染同批次其他任务。子进程有 wall-clock 超时与内存上限，超限被杀整个
进程组。

### 输出

Core Schema `1.1.0`，位置在 `src/pumice/schema.py`，变更史同处
（`SCHEMA_HISTORY`）。三段结构：

```jsonc
{
  "schema_version": "1.1.0",
  "content": [ /* 内容块：text / table / image */ ],
  "diagnostics": { /* 降级、截断、告警 */ },
  "extra": { /* 受控扩展命名空间：pumice__ / engine__ 前缀 */ }
}
```

坐标口径：**0..1 归一化、左上原点**；`page_number` 0 基、`page_label` 1 基。
表格主形式是 **HTML**（唯一无损中间格式，Markdown 只作派生视图）。

`text` / `table` 块带 `heading_level` 与 `content_origin`——RAG 的 chunk 切分
与目录生成靠它们。

### 质量口径

界面显示的是**结构健康度**（每页乱码率 + 边界断裂 + 四档等级），**不是解析
准确率**。准确率需要人工标注的基准答案，线上拿不到——报一个没有 gold 支撑
的分数是自欺。

---

## 配置

全部通过环境变量：

| 变量 | 默认 | 说明 |
|---|---|---|
| `PUMICE_AUTH_FILE` | 无 | **必填**——认证配置文件路径 |
| `PUMICE_DATA_DIR` | `~/.local/share/pumice` | 数据目录（队列、结果） |
| `PUMICE_HOST` / `PUMICE_PORT` | `127.0.0.1` / `8000` | 监听地址 |
| `PUMICE_MINERU_URL` | 无 | 客户环境里的 MinerU 地址（如 `http://mineru:8015/file_parse`） |
| `PUMICE_MAX_UPLOAD_BYTES` | 500 MB | 单文件上传上限 |
| `PUMICE_WORKER_CONCURRENCY` | 2 | 内置 worker 并发数 |
| `PUMICE_STORE` | `fs` | 结果存储后端（`fs` / `s3`） |
| `PUMICE_AIRGAP` | `1` | 气隙模式，默认禁出网 |
| `PUMICE_LICENSE_WHITELIST` | 内置 | 许可白名单路径 |

**不配 `PUMICE_MINERU_URL` 时 MinerU 插件不加载**——只走本地引擎。这是有意的：
每个不该加载的插件都会在启动日志里给出原因。

---

## 许可与组件准入

所有第三方组件进 `config/license-whitelist.json`。准入规则（ADR-009）：

- **默认栈**只用 permissive 许可的组件（MIT / BSD / Apache-2.0 / ISC / PSF / Zlib…）
- **GPL / AGPL / MPL 系组件**（LibreOffice、poppler）不在默认镜像里——客户
  点名才装（Dockerfile 的 `--target render`）
- **例外通道**：`PUMICE_ALLOW_EXCEPTION_PLUGINS` 显式点名才加载
- 每个组件的许可由 SPDX 表达式逐个核实，SBOM 工具 `pumice-sbom` 可查

---

## 开发

```bash
pip install -e ".[dev]"

pytest                                    # 测试
ruff check src tests scripts              # lint
PYTHONPATH=src python -m pumice.contract check   # API 契约与基线一致
PYTHONPATH=src python -m pumice.bench.cli run --gate --thresholds bench/thresholds.json
```

**基准门禁**跑自造语料（`src/pumice/bench/corpus.py`），逐格式检查文本召回与
表格命中。样本由脚本现场生成，不入仓第三方文档——没有再分发许可问题。

MinerU 路径的基准需要真实实例：

```bash
PUMICE_MINERU_URL=http://mineru:8015/file_parse \
  PYTHONPATH=src python -m pumice.bench.cli mineru
```

### 在客户环境里跑台架

**一键体检**（推荐给客户）：跑一遍全部台架，出一份带结论的 Markdown 报告，
可直接交付。

```bash
docker exec pumice pumice-bench report --output /tmp/pumice-report.md
```

报告含：总体结论（全部通过 / 哪几项未达标）、环境事实（平台、OCR 栈、
MinerU 是否配置）、逐项的目标与实测、告警与备注、未执行项清单，
以及**处置建议**——缺了什么、影响哪几项、怎么补。

处置建议按缺的具体依赖给出可执行的下一步。例如默认镜像按 ADR-009
不含 poppler 与 LibreOffice，扫描件 OCR 就无法验证，报告会提示改用
`--target render` 镜像（构建前先跑 `scripts/fetch-artifacts.sh linux/amd64 exception`
拉取例外组件产物），而不是只说一句「未执行」。

建议的影响面**从插件自己的 `requires_external` 声明推导**：缺哪个外部
二进制 → 哪些插件因此不可用 → 这些插件覆盖哪些格式。新增插件或改
声明时，报告的建议自动跟着变，不另维护映射表。

`--gate` 让未达标时返回非零（可挂客户的 CI）。

单项台架也可以单独跑：

```bash
# 1. 性能：单份延迟分布（P50/P95/P99），按 NFR-PERF-1..5 的阈值判门禁
docker exec pumice pumice-bench perf --corpus perf --repeats 5 --gate

# 2. 吞吐：8 worker 并发下的页吞吐（NFR-PERF-6，目标 ≥ 50 页/s）
docker exec pumice pumice-bench throughput --workers 8 --concurrency 16 --documents 40 --pages 10 --gate

# 3. 长稳：fd 数与 RSS 是否随解析次数增长（NFR-ISO-5，阈值 5%）
docker exec pumice pumice-bench soak --iterations 1000 --gate

# 4. 畸形输入：1000 份畸形文档是否引发崩溃（NFR-ISO-1）
docker exec pumice pumice-bench fuzz --target 1000

# 5. 质量：逐格式的文本召回与表格命中
docker exec pumice pumice-bench run --gate
```

**扫描件 OCR 基准**（NFR-PERF-2）在上面的 `perf` 命令里，样本名
`perf_scan_10p`。它需要 OCR 栈：

- 默认镜像装了 `tesseract-ocr` + `chi_sim`/`eng` 语言包
- **还需要 `poppler-utils`**（扫描件 PDF 要先 `pdftoppm` 栅格化）。默认镜像
  不含 poppler（GPL-2.0-only，不进默认栈），要用例外组件镜像：

```bash
docker build --target render -t pumice:render .
docker run -d --name pumice-render -p 8000:8000 pumice:render
docker exec pumice-render pumice-bench perf --corpus perf --repeats 5 --gate
```

MinerU 路径的指标也应在客户环境测（GPU、模型版本、并发都是环境相关的）：

```bash
docker exec -e PUMICE_MINERU_URL=http://mineru:8015/file_parse \
  pumice pumice-bench mineru
```

---

## 架构决策记录

`docs/adr/` 下 13 篇 ADR，每篇记录一个决策的备选方案、取舍与后果。
`docs/research/` 下是上游调研（引擎、许可、架构、可视化），带一手源码引用。

`docs/plans/capability-upgrade-tasks.md` 是能力升级的任务清单与完成状态。
