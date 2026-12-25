# 能力升级改造任务（2026-12-19）

来源：[11-capability-upgrade-recheck.md](../research/11-capability-upgrade-recheck.md)。
目标：在 PDF / DOCX / PPTX / XLSX 上补齐并超过 `file-parser-api` 的结构解析能力；保持 Pumice 的离线、许可、逐页降级与单文件职责约束。

## 实现进度（2026-12-19）

已完成并落地代码的部分（默认栈，无 ONNX Runtime / 模型下载 / 网络外呼）：

- **UG-01–UG-05**：`pdf-inspector` 已进依赖/白名单/锁文件；PDF 第一档为 `pdf-inspector`，逐页 `needs_ocr` 返回 `escalate + fallback_blocks`，路由器按页升档并在 OCR 不可用时回退；Markdown 简单表转 `TableBlock.html`，定位文本补归一化 `BBox`。
- **UG-06–UG-08**：`office.py` 已拆为 `office_common/docx/pptx/xlsx`；DOCX 直读标题/列表元数据、合并表 `gridSpan`/`vMerge`/嵌套表、脚注尾注/批注/页眉页脚/超链接/图片；PPTX 直读 group 坐标、阅读顺序、合并表、notes/comments/hidden/chart/SmartArt/OLE/图片/超链接。
- **UG-09–UG-10**：XLSX 已切 `python-calamine` 快路径（合并区/隐藏 sheet/工作簿属性/单元格预算），并用 raw XML 精细层读取公式/批注/超链接/数字格式/定义名称/数据验证/条件格式/图表缓存。
- **UG-12**：已建自造 gold corpus（`src/pumice/bench/corpus.py`，12 份样本，许可干净可再分发）与分格式指标（`src/pumice/bench/runner.py`）；`pumice-bench run --gate --thresholds bench/thresholds.json` 已进 CI 门禁。
- **UG-13**：RapidOCR 可选 CPU OCR 插件（`src/pumice/plugins/rapidocr.py`），走许可例外通道，默认不进默认镜像；仅中文场景客户点名启用。
- **UG-14**：GPU OCR 自建**已按用户决定删除**（客户已有 MinerU 服务，自建是重复投资）。GPU 插件位保留在契约里（ADR-002 要求 `requires_gpu` 元数据），准入三道闸实现于 `src/pumice/external_service.py`，将来确有必要时按同一形态重建。
- **UG-16（本轮新增）**：**MinerU 插件**（`src/pumice/plugins/mineru.py`）——复用客户既有 MinerU 部署做 PDF 版面分析与表格识别。Pumice 侧只发 HTTP（`httpx`），不 import 任何服务端库，服务端闭包里的 AGPL（PyMuPDF）整个留在服务端，不传染到私有化镜像。已对真实 MinerU 实例联调通过（**版本号记录为 3.2.3，与上游源码矛盾——见下方「版本归属更正」**）。**MinerU 是 PDF 第一档的同档首选**（不是独立降级档）——见下方「PDF 路由顺序」一节。
- **UG-15**：ZIP/XML 实体/深度/单部件预算/表格网格上限与 XLSX 声明维度限制已接入，并有回归测试（安全防护与失败模式回归**已完成**，见 UG-15 段）。

### PDF 路由顺序（2026-12-19 按上游一手实现复核后调整）

**MinerU 与本地文本层同档，MinerU 在前。** 这不是精度偏好，是行业共识——复核了上游一手实现：

| 方案 | PDF 处理方式 | 「文本层够」时 |
|---|---|---|
| **Docling**（IBM，MIT，10k+ stars） | 标准 PDF 管线**总是**先跑版面模型（DocLayNet）与表格模型（TableFormer），OCR 才按需（`pdf_aware_layout_regions` 只 OCR 图片区域、跳过纯文本区） | **仍然跑版面分析** |
| **MinerU** | `hybrid-engine` 后端 = layout + table + OCR 一体，每页都过 | **仍然全跑** |
| **Unstructured** | `auto` 策略按文档字符数在 fast/hi_res 间选 | 两档**都做版面分析** |
| **Marker** | 同上 | 同上 |
| **file-parser-api** | PDF-only-MinerU 硬规则，零降级路径 | **全跑** |

**没有一家在「文本层够」时跳过结构分析**——裸文本提取会丢多栏阅读顺序、表格结构、图片与标题的归属、页眉页脚与正文的区分。原先 Pumice 的「文本层 → OCR → MinerU」顺序与这个共识不符，已改。

**同档而非独立档的技术原因**：路由器只把「第 1 档及以后」标为 `degraded`。同档意味着 MinerU 没部署时静默落到 `pdf-inspector`（能力等价，不算降级）；真正升到 OCR 档才标 `degraded`。file-parser-api 的 PDF 无任何降级路径、MinerU 挂了整份 PDF 无兜底——那正是 Pumice 要保留的增量。

尚未推进/待裁决：

- **UG-11 Docling/TableFormer**：**已决定不引入**（包括默认栈与可选插件均不新增 Docling 依赖）；不再作为待裁决阻塞项。复杂 PDF 表格后续先由现有 `pdf-inspector` + 基准评测驱动，确需 TSR 时只评估无 Docling 依赖的专用方案。
- **GPU OCR 自建**：已删除。客户已有 MinerU 服务在跑，自建是重复投资；若将来需要，GPU 插件位与准入闸门都还在。
- **Office 格式走不走 MinerU**：file-parser-api 对 DOC/DOCX 走 MinerU（但已知无边框表格会被识别成散列文本），对 PPTX/PPTX/XLSX 明确走本地直读（实测视觉重识别会破坏表格语义）。用户已决定 Office 不走 MinerU，Pumice 侧维持结构直读。

## 任务总表

| ID | 优先级 | 任务 | 依赖 | 主要落点 | 可立即开工 |
|---|---|---|---|---|---|
| UG-01 | P0 | 引入 `pdf-inspector` 依赖、白名单与锁文件 | 无（MIT，可先核 wheel 许可元数据） | `pyproject.toml`、`config/requirements.lock.txt`、`config/license-whitelist.json` | 是 |
| UG-02 | P0 | 实现 `pdf-inspector` PDF 快路径插件与逐页 OCR 路由 | UG-01 | `src/pumice/plugins/pdf.py` 或新 `pdf_inspector.py`；`formats.py` 的 PDF `_TEXT` 档 | 是 |
| UG-03 | P0 | PDF Markdown → Pumice 块；简单表转 `TableBlock.html` | UG-02 | `src/pumice/plugins/pdf_blocks.py`（新） | 是 |
| UG-04 | P0 | 定位文本 `TextBlock.bbox` 归一化 | UG-02 | PDF 插件/独立转换 helper | 是 |
| UG-05 | P0 | PDF 能力回归样例与测试 | UG-02/03/04 | `tests/conftest.py`、`tests/test_parse_real.py` 或新 `tests/test_pdf_structured.py` | 是 |
| UG-06 | P1 | 将 `office.py` 拆分为公共 HTML 层与 docx/pptx/xlsx 模块 | 无 | `src/pumice/plugins/office*.py` | 是 |
| UG-07 | P1 | DOCX 结构直读：标题/列表/合并表/嵌套表/脚注尾注/批注/超链接/图片 | UG-06 | `src/pumice/plugins/office_docx.py`（新） | 是 |
| UG-08 | P1 | PPTX 结构直读：group 坐标、阅读顺序、合并表、notes/comments/hidden/chart/SmartArt/OLE | UG-06 | `src/pumice/plugins/office_pptx.py`（新） | 是 |
| UG-09 | P1 | XLSX `python-calamine` 快路径：合并区、隐藏 sheet、工作簿属性、配额 | UG-06 | `src/pumice/plugins/office_xlsx.py`（新）；白名单/锁文件 | 是 |
| UG-10 | P1 | XLSX 精细层：公式/批注/数字格式/defined names/数据验证/条件格式/超链接/图表 | UG-09 | `office_xlsx.py` + raw XML helper | 是（先做 raw XML，避免 openpyxl 幽灵宽） |
| UG-11 | P1 | **不引入 Docling / TableFormer**（原候选方案已否决） | 用户决定 | 不新增依赖、不新增插件 | 否（已否决） |
| UG-12 | P1 | 基准语料与评测门禁 | 无（可先建最小集） | `src/pumice/bench/`、`bench/thresholds.json`、`tests/test_bench.py` | 是（已落地） |
| UG-13 | P2 | RapidOCR 可选 CPU OCR 插件 | 依赖许可 closure（`requests`/`certifi`）与模型预置 | 新 OCR 插件、权重目录、离线开关 | 是（已落地，走 exception 通道；仅中文场景点名启用） |
| UG-14 | P2 | PaddleOCR-VL / Unlimited-OCR GPU 可选插件 | GPU 镜像层、权重预置、许可清单 | 独立插件包/镜像层 | 否（**已决定删除**：客户已有 MinerU 服务，自建是重复投资；GPU 插件位保留在契约里） |
| UG-16 | P1 | **MinerU 插件：复用客户既有 MinerU 部署** | 客户侧 MinerU 实例可达 | `src/pumice/plugins/mineru.py` | 是（已落地并对真实实例联调） |
| UG-17 | P1 | **进度推送（SSE）+ 原文取回 + 解析可视化** | 客户界面要实时看到解析过程 | `src/pumice/service/app.py`、`src/pumice/ui/` | 是（浏览器实测通过） |
| UG-18 | P1 | **Markdown 结构化解析**（此前 `.md` 走 txt 管道，结构全丢） | 无 | `src/pumice/plugins/markdown.py` | 是（已落地，schema 升 1.1.0） |
| UG-19 | P1 | **PDF 标题层级推断**（RAG chunk 切分与目录生成依赖它） | 无 | `src/pumice/headings.py` | 是（已落地） |
| UG-20 | P1 | **工业级硬指标落地**：性能基准台架、资源限额、非特权容器、畸形输入模糊测试、长稳探测、并发吞吐台架 | 无 | `src/pumice/bench/perf.py`、`src/pumice/bench/soak.py`、`src/pumice/bench/throughput.py`、`src/pumice/kernel/limits.py` | 是（已落地） |
| UG-21 | P1 | **进程组与工作目录专项验证**：超时杀整个进程组不留孤儿、每任务独立临时目录 | 无 | `src/pumice/kernel/workdir.py`、`src/pumice/kernel/fsguard.py`、`tests/test_isolation.py` | 是（已落地） |
| UG-15 | P2 | 工程防护对照：借用 kensaku 的预算/截断/回退模式补安全测试 | 无 | ZIP/XML/页数/资源预算测试；`tests/` | 是 |

## P0：PDF 快路径立即可做

### UG-01 引入 `pdf-inspector` 依赖与准入

**做什么**
- 把 `pdf-inspector==1.27.2`（或实际锁定的 1.27.x）加入 `pyproject.toml` 与 `config/requirements.lock.txt`。
- 把发行包名 `pdf-inspector` 与许可 `MIT` 写入 `config/license-whitelist.json` 的 `components`；核对 wheel 中的 license 元数据，不凭 README 概括。
- 保持 `requires_dist=[]` 的事实；确认目标平台 wheel：linux x86_64/aarch64、macOS x86_64/arm64。

**验收**
- `pumice-sbom generate` 后 `pumice-sbom check` 无 violation。
- 离线 wheelhouse 同时包含 linux/amd64 与 linux/arm64 wheel。
- 不改变现有 `pypdf` 默认依赖；`pdf-inspector` 是新快路径的优先档，pypdf 仍作为降级/互备。

### UG-02 `pdf-inspector` 插件与逐页 OCR 路由

**做什么**
- 新增插件 `pdf-inspector`，`license_id="MIT"`、`dependencies=("pdf_inspector",)`、`egress=()`。
- 先调用 `extract_pages_markdown_bytes(data, pages=list(ctx.pages) if ctx.pages else None)`：
  - `needs_ocr=False` 且 `markdown` 非空 → 产该页 `PageResult`；
  - `needs_ocr=True` 或 `markdown` 为空 → 返回空 `blocks`，让 `router.py` 按页升到 `tesseract-pdf`；
  - 记录 `ocr_reason` 到 page/extra 诊断（不把引擎原始异常直接暴露给客户端）。
- **不要**在默认路径调用 `process_pdf_with_ocr`：它需要外部 PDFium/ONNX Runtime/PP-OCRv6 模型，属于可选 OCR 运行时；如需接入，必须走单独插件并设置 `offline=True` + `model_directory` + `egress` 声明。
- 把该插件加入 `plugins/formats.py` 的 PDF `_TEXT` 档首位（`("pdf-inspector", "pdf-text", "pdftotext")`），保持 `pypdf` 为同档互备。

**验收**
- 多页 PDF 中「文本页 + 扫描页」的用例：文本页由 `pdf-inspector` 产出；扫描页 `blocks=()` 并升到 OCR；`diagnostics.degraded=True` 且 `degraded_reason="page_escalated"`。
- 无 `pdf_inspector` 包时插件 `available()` 为 false，现有 `pypdf` 路径仍工作；不出现请求期 ImportError。

### UG-03 Markdown 块转换与简单表 HTML

**做什么**
- 新增纯转换模块：把 `PageMarkdown.markdown` 转为 Pumice 块：
  - 标题/段落/列表/代码块/文本 → `TextBlock`（页级 `char_start/char_end` 按 UTF-16 重新计算）；
  - Markdown pipe table → 确定性 HTML `<table>` → `TableBlock.html`；
  - 为 `TableBlock` 保留单元格文本；明确知道 pipe table 不携带 rowspan/colspan，不能伪造合并信息。
- 保持 `packages/page_label`：`page_number` 0 基；`page_label=str(page_number+1)`（遵循现有 Pumice 行为）。

**验收**
- 简单表样例产出 `TableBlock`，HTML 含 `<table>`/`<tr>`/`<td>`；不含 Markdown 管道符作为唯一输出。
- 无表格页仅产出 `TextBlock`；空页不产空块，交给路由升档。

### UG-04 定位文本 BBox 归一化

**做什么**
- 使用 `extract_text_with_positions_bytes(data, pages=...)` 或 `extract_text_with_positions_and_rotations_bytes` 取 `TextItem`。
- `TextItem.x/y/width/height` 是 PDF points、相对 visible page box（CropBox ∩ MediaBox），左下原点、y 向上；转换为 Pumice 的 0..1、左上原点：
  - 需要页级 visible page box 尺寸（宽高）；用 PDFium/pypdfium2 或从页面对象读取 MediaBox/CropBox；
  - `x0 = (item.x) / page_w`，`x1 = (item.x + item.width) / page_w`；
  - `y0 = 1 - (item.y + item.height) / page_h`，`y1 = 1 - item.y / page_h`（与 stub 的 glyph band 说明一致）；
  - clamp 到 0..1，防止字体度量造成的轻微越界。
- 旋转页：检测 `page_rotations` 并标记/选择正确页面框；无法可靠换算时不要输出误导性 bbox，改为 `bbox=None` + warning。

**验收**
- 测试用已知坐标的 reportlab 文本，断言 bbox 近似等于预期（允许浮点误差）；y 方向正确。
- bbox 全部落 0..1，`BBox` 校验通过；无效/越界被 clamp 或降级为 None 且有 warning。

### UG-05 PDF 回归样例

**做什么**
- 在 `tests/conftest.py` 或新 fixture 增加真实 PDF：
  - 两页文本（已有）；
  - 多栏布局；
  - 简单两列表格；
  - 扫描页/无文本页（至少验证路由，不依赖本机 OCR 可用）；
  - 有 ToUnicode CMap 缺口或 `(cid:` 风险的页（若 reportlab 能构造）。
- `test_parse_real.py` 增加 `pdf-inspector` 路径断言；若包未安装则跳过测试并明确 `install_hint`，不让测试假绿。

**验收**
- `python3 -m pytest tests/test_parse_real.py tests/test_router.py tests/test_formats.py -q` 通过。
- 至少一个用例验证 `pages_needing_ocr`/`needs_ocr` 驱动逐页降级，而非整文件降级。

## P1：Office 结构直读立即可做

### UG-06 拆分 Office 插件

**做什么**
- 将 `src/pumice/plugins/office.py` 拆为：
  - `office_common.py`：表格 HTML 构造（支持 `rowspan`/`colspan`）、UTF-16 长度、block 顺序、公共防路径泄漏；
  - `office_docx.py`、`office_pptx.py`、`office_xlsx.py`；
  - `office.py` 只保留注册入口或直接删除后更新 `registry.BUILTIN_MODULES`。
- 每个文件 ≤500 行；工具函数复用，不复制三份 `_utf16_len`。
- 更新插件名称保持兼容：`office-docx`、`office-pptx`、`office-xlsx` 的 `engine_id` 不变，避免契约漂移。

**验收**
- 现有 `tests/test_parse_real.py`、`tests/test_formats.py` 全过；`load_modules()` 后三个插件仍可用。
- `grep`/代码评审确认没有 `office.py` 巨石与重复 helper。

### UG-07 DOCX 结构直读

**做什么**
- 用 python-docx/lxml 直接读 WordprocessingML：
  - 标题层级：从 `w:pPr/w:pStyle`（标题样式）或 outlineLvl 映射 `heading` 语义；输出仍用 `TextBlock`，标题信息写入 `extra` 白名单前缀或块顺序中可识别结构（需与 schema 约定一致，不擅自改 `1.0.0` 字段面）。
  - 列表：`w:numPr`（numId/ilvl）解析为列表前缀或语义标记。
  - 表格：读 `w:tblGrid`、`gridBefore/gridAfter`、`gridSpan`、`vMerge`、嵌套 `w:tbl`；生成含 `rowspan`/`colspan` 的 `TableBlock.html`，不把省略格当空字符串。
  - 附属内容：headers/footers、footnotes/endnotes、comments、超链接、tracked changes、SDT/TOC、textbox、OLE、图表按其可提取文本/结构产出块或 `extra` 标记；不静默丢弃。
  - 图片：产出 `ImageBlock`（`image_id` 可用关系 id/哈希；绝不输出本地路径）。
  - OMML 公式：保留为文本/公式标记，不静默丢；如能稳定转 LaTeX 则放 `extra`（需 schema 约定）。
- 安全：XML 实体禁用/预算、嵌套深度、表格 cell 上限、ZIP 成员预算。

**验收**
- fixture 含合并表（横向 `gridSpan` + 纵向 `vMerge`）、嵌套表、脚注/尾注、批注、超链接、图片；断言 HTML 有 `colspan`/`rowspan`、脚注/批注文本存在、图片块存在。
- 不出现 `.local` 路径；无表头/空表不崩溃。

### UG-08 PPTX 结构直读

**做什么**
- 递归 `GroupShape`，用 group 变换计算子 shape 的 slide 坐标；按位置/阅读顺序排序并输出 `BBox`（0..1，基于 slide 宽高）。
- 表格：读取 `a:tbl` 的 `gridSpan`/`rowSpan`，仅以 merge origin 输出内容；HTML 保留 span。
- 读取 notes slide（speaker notes）、comments、hidden slide（`show="0"` 显式标记）、chart 数据、SmartArt/OLE 文本、图片/媒体、超链接、placeholder/layout/master 文本。
- 文本块：保留段落/run 与列表层级；图片：`ImageBlock`。

**验收**
- fixture 含合并表、group、notes、隐藏页；断言 span、notes 文本、hidden 标记与 slide 顺序。
- 表格合并后的 HTML 不出现被 span 的更格重复内容。

### UG-09 XLSX calamine 快路径

**做什么**
- 引入 `python-calamine`（MIT，0.11.x）并加入白名单/锁文件；wheel 核验 linux amd64/arm64 与 macOS。
- 用 `CalamineWorkbook.from_filelike(BytesIO(data))`；按 `sheets_metadata` 保留 `visible`（Visible/Hidden/VeryHidden）与 sheet `typ`。
- 用 `sheet.iter_rows()` 读值（限定 `ctx.pages` 页/sheet 语义）；`merged_cell_ranges` 转 HTML `rowspan`/`colspan`。
- 保留工作簿属性（`workbook_properties`）到 `extra` 可用位置。
- 强制 NFR-LIM-4/5：声明维度与实际读取单元格配额；触限抛 `ParseError` 或显式失败，不静默截断。

**验收**
- fixture 含合并区、隐藏 sheet、空 sheet；断言 `rowspan`/`colspan` 与 hidden 标记（不丢失/不误当可见）。
- 超限夹具（伪造大 dimension/多 cell）在进入/读取过程中被拒绝；无内存爆炸。

### UG-10 XLSX 精细层

**做什么**
- 使用 raw XML（首选，避免 openpyxl 幽灵宽）或受控 openpyxl：
  - 公式：`<f>` 原文；值/显示值分离（`data_only` 的值仅作值）。
  - 批注/线程批注：`comments*.xml`。
  - 数字格式：`styles.xml` 的 numFmt + 单元格 `s` 样式索引。
  - 定义名称、数据验证、条件格式、超链接、图表/透视表缓存数据与引用关系。
  - 保留合并区已在 UG-09 处理，不重复造。
- 所有 XML 解析设置深度/实体/ZIP 预算；外部链接只记录存在与关系，不访问网络。

**验收**
- fixture 含公式、批注、隐藏 sheet、数字格式、超链接；断言各字段以结构化形式出现（字段名需在任务实现时按 schema/extra 约定冻结并写测试）。
- 不使用 openpyxl 全量 load 的路径；若使用，必须有维度/单元格上限测试。

## P1：基准与后续（Docling 已否决）

### UG-11 **已否决：不引入 Docling / TableFormer**

**决定**：用户明确决定不引入 Docling。Pumice 不新增 `docling`、`docling-slim` 或 `docling-layout.py`，不把 `certifi`（MPL-2.0）或布局/TableFormer 权重带进默认栈或可选插件清单。本轮已有的 PDF 与 Office 能力保持现状，不依赖 Docling：

- PDF 使用 `pdf-inspector`（MIT）做文本层快路径、逐页 OCR 路由、简单表 HTML 与定位文本 `BBox`；`pypdf`/`pdftotext` 保留为同档备份。
- Office 使用自研 OOXML 直读与 `python-calamine`；XLSX 精细层直接读 raw XML。
- 复杂 PDF 表格/版面若后续基准评测证明现有路径不足，再单独评估不依赖 Docling 的专用 TSR 方案，不在本计划中预埋重模型或 GPU 依赖。

**验收**：仓库、默认依赖与插件注册表中不存在 Docling 依赖/插件；后续提交不得把 Docling 重新加回计划或默认镜像。

### UG-12 基准语料与评测门禁

**做什么**
- 建最小 gold corpus（可再分发许可的公开样本 + 自造 fixture）：PDF 多栏/表/扫描，DOCX 合并表/脚注/图片，PPTX group/合并表/notes/hidden，XLSX 合并/公式/批注/隐藏 sheet。
- 指标：PDF 文本召回/阅读顺序/表 TEDS/bbox 误差/逐页 OCR 路由准确率；DOCX 合并表/标题/脚注/批注召回；PPTX 顺序/span/notes/隐藏页；XLSX span/公式/批注/隐藏 sheet。
- 输出机器可读报告；阈值先报告不设硬门槛，标定后再进门禁。

**已落地（2026-12-19）**
- 语料：`src/pumice/bench/corpus.py`，12 份样本全部**自造**（reportlab / python-docx / python-pptx / openpyxl 现场生成），没有第三方文档入仓，无再分发许可风险。
- 指标：`src/pumice/bench/runner.py`。文本召回 = 文本块 + 表格 HTML 单元格文字（表格内容不进 `TextBlock`，只查文本块会把表格正常的样本误判为失败）。
- 断言档位：`text_contains` / `table_contains` / `extra_contains`（公式、隐藏标记、超链接目标等走 extra 的字段）/ `warnings_contain`（逐页升档、隐藏页标记）。
- 门槛：`bench/thresholds.json`，当前四个格式的 `min_text_recall` 均为 1.0；`pumice-bench run --gate` 已进 CI。
- 命令：`pumice-bench run`（人读）、`pumice-bench run --json`（机器读）、`pumice-bench corpus <dir>`（导出语料与 gold 清单）。
- **MinerU 路径独立基准**：`src/pumice/bench/mineru_bench.py` + `pumice-bench mineru`。本地路径的基准测默认栈（每次 CI 都跑）；MinerU 路径要外部服务（CI 里没有），所以拆成独立命令、独立 gold——**混在一份报告里会让「门禁通过」到底是哪条路径过了变模糊**。MinerU 的表格 HTML 由服务端识别，结构与本地 Markdown 管道表解析不同，期望值不能共用。断言还包括 `engine__primary == "mineru"`——防止 MinerU 静默没被选中却显示「通过」。
  - 实测 4/4 通过，文本召回 1.0000、表格命中 1/1。
  - 这套基准上线后立刻抓到两个真实 bug：表格 HTML 在嵌套层 `blocks[].lines[].spans[].html`（第一版实现只认块自身字段，**所有表格都拿不到**）；`para_blocks` 与 `preproc_blocks` 是同一份内容（不去重会产出两份表格）。

**尚未覆盖**
- 表 TEDS、bbox 误差、PDF 扫描页 OCR 准确率需要人工标注的 gold，当前语料只覆盖确定性能力；公开基准（OmniDocBench 等）的样本不入仓，只记来源。
- 语料字节级不确定（PDF CreationDate、ZIP 成员时间戳），基准比较的是**解析结果**而非字节。
- MinerU 路径的基准不进 CI（需要外部实例），只在有 MinerU 的环境手动跑。

**验收**
- 一条命令在本地跑出分格式指标；新实现与旧实现对比可复现。
- 语料来源与许可记录在 docs；不把不可再分发样本入仓。

## P2：可选 OCR / GPU / 工程防护

### UG-13 RapidOCR 可选 CPU OCR 插件

**已落地（2026-12-19）**：`src/pumice/plugins/rapidocr.py`，两个插件 `rapidocr`（图片）与 `rapidocr-pdf`（PDF 档）。

- **许可事实（已核实）**：代码 LICENSE 原文 = 标准 Apache-2.0，无附加条款；权重许可上游专发 `MODEL_LICENSES.md` 声明全代模型为 Apache-2.0，HF 官方模型卡交叉印证。**但依赖闭包不 permissive**：MPL-2.0（certifi、tqdm、ORT 内 Eigen）、OpenCV wheel 内 LGPL-2.1/3.0、numpy/OpenCV wheel 内 GPL-3.0-or-later WITH GCC-exception-3.1 → **走 exception 通道，不进默认镜像**。
- **三个硬约束**：① 惰性 import（ADR-001：顶层 import 会把 27 MB 模型 + onnxruntime + OpenCV 拖进服务进程，绕过子进程内存上限）；② 显式 `model_path` 指向预置模型（RapidOCR 在 model_path 非空时完全不去 ModelScope 下载，这是 `egress=()` 成立的前提）；③ 显式关掉 ONNX Runtime 的 `enable_cpu_mem_arena`（上游自测开启后内存 5.3 MiB → 5618.3 MiB，单这一项即可击穿 NFR-LIM-11 的 2 GB）。
- **降级语义**：RapidOCR 排在 OCR 档**首位**——中文精度明显高于 Tesseract（OmniDocBench 归一化编辑距离 0.055 vs 0.551）。它是例外组件，默认不在能力池，路由会跳过它直接到 Tesseract；客户点名后自动成为首选，无需改格式表。
- **踩过的坑**：引擎配置键名在 3.9 与 3.10 之间变过（`EngineConfig.onnxruntime.*` → `Global.*`），硬编码任一版本都会让另一个抛「not a valid key」——实现改为先读引擎自带 config.yaml 探测支持哪些键。返回形状也变了（3.9+ 是 `RapidOCROutput`，有 `txts` 属性、不可迭代），三种形状都要认。

**未做**：RapidOCR 不在默认镜像里，客户需 `pip install rapidocr onnxruntime` 并设 `PUMICE_ALLOW_EXCEPTION_PLUGINS=rapidocr,rapidocr-pdf`；镜像体积净增约 140–160 MB/架构。

**一手实测（2026-12-25，本机 macOS arm64，Python 3.13，rapidocr + onnxruntime 1.23.2，150 DPI）**：

| 指标 | 实测值 |
|---|---|
| 引擎冷建（`_build_engine()`） | 0.48–0.71 s |
| `perf_scan_10p`（10 页无文本层扫描件，`build_perf_samples()` 自造语料） | **10.1 s**（约 **1.0 s/页**，含 `pdftoppm` 栅格化），10/10 页正文识别正确 |
| 峰值 RSS（`ru_maxrss`） | **1261 MB**（基准进程基线 17 MB → 建引擎后 185 MB → 10 页后 1261 MB） |
| 3 页扫描件（早前单次） | 1.9 s，3/3 页正确 |

结论：**峰值 RSS 1261 MB，低于 NFR-LIM-11 的 2 GB 上限，但余量只剩约 0.7 GB**——10 页 150 DPI 扫描件；页数/DPI 升高或并发解析时需按 NFR-LIM-11 的内存 watchdog 兜底。页级耗时 ~1.0 s（150 DPI），是 Tesseract 路径之外的可选 CPU OCR。回归只断言「识别出文本 + 页数守恒」（`tests/test_rapidocr.py::test_real_ocr_pdf_recognizes_rendered_pages`），不把机器速度写进门禁。

### UG-14 PaddleOCR-VL / Unlimited-OCR GPU 可选插件

**已决定删除（2026-12-19）**。删除前的调研与取舍记录如下，保留供将来需要时重建：

**方案取舍（已核实一手事实）**：

| | PaddleOCR-VL | Unlimited-OCR |
|---|---|---|
| 代码/权重许可 | Apache-2.0 / Apache-2.0（v1 与 1.6 有 LICENSE 原文；**1.8 与 PP-DocLayoutV4 权重仓无 LICENSE 文件**，按「原文核实前不进白名单」应改用 1.6） | MIT / MIT（权重 LICENSE 原文同为标准 MIT，无附加条款） |
| 权重体积 | **1.92 GB** + 布局 0.14 GB | **6.69 GB** |
| 依赖闭包雷区 | LGPL-3.0（python-bidi）、LGPL-2.1（crc32c）、MPL-2.0（certifi、tqdm） | **PyMuPDF = AGPL-3.0 OR Artifex Commercial（硬雷区）** |
| 离线交付 | 官方已提供 `-offline` 镜像（约 10 GB）与 `docker save/load` 手册 | 需自行拼装 20+ 个 CUDA 13 预编译包 |
| 架构 | `paddlepaddle-gpu` 只有 x86_64 wheel | aarch64 wheel 可用性未核实 |

**删除理由**：客户环境已有 MinerU 服务在跑（PDF 深度解析能力已含 OCR），自建 GPU OCR 服务是重复投资，且要额外交付服务端镜像（~10 GB）与权重预置脚本。

**保留的部分**：`PluginSpec.requires_gpu` 字段（ADR-002 契约要求）+ 准入三道闸（`src/pumice/external_service.py`）。将来若需要重建，形态不变：GPU OCR 不能跑在解析进程里（NFR-LIM-11 的 2 GB 上限 vs 权重 1.92–6.69 GB），必须是「独立常驻服务 + Pumice 侧 HTTP 客户端」。

### UG-16 MinerU 插件：复用客户既有部署

**已落地（2026-12-19）**：`src/pumice/plugins/mineru.py`，已对真实 MinerU 实例联调通过（两页 PDF 逐页出文本，页区间请求只返回目标页）。当时把版本记为 3.2.3——**该记录与上游源码矛盾，见下方「版本归属更正」**。

#### 版本归属更正（2026-12-25，上游 raw 源码核验）

本节原文三处说「MinerU 3.2.3」，核验后**都不成立**：

| 原文说法 | 上游实况（`opendatalab/MinerU` raw） |
|---|---|
| 「已对真实 MinerU 3.2.3 实例联调通过」 | `mineru-3.2.3-released` 的 `cli/fast_api.py` 里 `effort` 与 `hybrid-engine` **均 0 命中**（文件存在，49002 B）；`cli/backend_options.py` **404**（该文件 3.2.3 没有）；`version.py` 写 `__version__ = "3.2.2"`。**本插件的默认载荷对 3.2.3 必然失败** |
| 「MinerU 3.2.3 只允许 `medium` / `high` 两档」 | `effort` 是 **3.3.0** 才引入的（3.3.0 `cli/backend_options.py`：`HYBRID_EFFORT_CHOICES = ("medium", "high")`，`validate_effort` 拒其它值）。3.2.3 的 `AsyncParseTask` 12 个字段里没有 effort |
| 「`backend` 接受 `hybrid-engine`」 | 3.2.3 只分发 `backend == "pipeline"`（`fast_api.py:860`），其余走 `Unknown backend type` 分支。`hybrid-engine` 是 3.3.0 的 `BACKEND_HYBRID_ENGINE`；3.3.0 另有 `LEGACY_BACKEND_ALIASES` 把 `hybrid-auto-engine` 映射过来 |

**结论**：联调通过的实例几乎必然 **≥ 3.3.0**，不是 3.2.3。`mineru.py` 的默认载荷**要求服务端 ≥ 3.3.0**。

**待办**：客户实例的真实版本仍未取到。要确认得跑 `mineru version --json` 或 `GET /health` 读 `version`——**这是 3.x / 4.x 分支判据的前提**，见 `docs/research/23-mineru-4x-contract-verified.md`。

- **许可边界（本设计的核心）**：Pumice 侧只发 HTTP 请求，依赖只有 `httpx`。服务端依赖闭包里的 **PyMuPDF（AGPL-3.0 OR Artifex Commercial）整个留在服务端**——不 import 它，AGPL 就不传染到客户交付的私有化镜像。这与 file-parser-api 的现状一致（它也在服务端承担这个成本）。
  > **4.x 起这条边界更宽松**：4.5.1 的依赖闭包已无 PyMuPDF / doclayout_yolo / ultralytics，权重换成 Apache-2.0 的 `MinerU-4.5_models_*`（`PDF-Extract-Kit` / `MinerU2.5-2509` 这两个 AGPL 权重不在 4.5 的 registry 里）。见 `docs/research/17-mineru-default-2026.md` §一。
- **协议契约（实测 openapi.json，非凭记忆）**：
  - `POST /file_parse`，`multipart/form-data`，`files={"files": (name, content, mime)}`
  - `lang_list` 是**数组**（不是逗号分隔字符串）
  - `return_middle_json` 默认 **False**——不开就拿不到结构化版面结果，必须显式打开
  - 页范围用 `start_page_id` / `end_page_id`（0-based 闭区间），**不是**离散页列表
  - 响应是**异步任务形态**：`{task_id, status, results: {"<文件stem>": {md_content, middle_json}}}`，`middle_json` 是**字符串**
- **踩过的三个坑**（都是实测出来的，不是推测）：① `middle_json` 在 `results[文件stem]` 里而不在顶层；② 文本在 `lines[].spans[].content` 里，块本身没有 `text` 字段；③ 这个版本没有独立的 `table_blocks`——表格混在 `preproc_blocks` 里靠 `type == "table"` 认。
- **实测修正（第二轮）**：表格 HTML 在**嵌套层** `blocks[].lines[].spans[].html`（块本身只有 `{type, bbox, blocks, index}`），且 `para_blocks` 与 `preproc_blocks` 是**同一份内容**（不去重会产出两份表格）。第一版实现只认块自身的 `html`/`csv`，结果所有表格都拿不到——由 MinerU 路径基准发现。
- **`effort` 默认 `high`（实测依据）**：MinerU **3.3.0 起**只允许 `medium` / `high` 两档（`low` 会被 `validate_effort` 拒）。同一批样本对比——`pdf_table`（两列三行稀疏表）在 `medium` 下只认出 "VALUE"（丢掉 NAME/alpha/beta），`high` 才给出完整 `<table><tr><td>NAME</td>...`；`pdf_cross_page_table`（40 行）`medium` 缺首尾行。代价是 `high` 慢约 1.3–1.6 倍（+200~570 ms/份）。
- **内存防护（NFR-LIM-11）**：`middle_json` 在千页复杂文档上可达 200 MB+（file-parser-api 实测），`json.loads` 的峰值内存是字符串的 3–5 倍。插件在解析前按字节数卡住，超限就放弃这一页（partial 优于 failure）。
- **准入**：白名单新增 `external_services` 段登记「插件名 → 提供服务地址的环境变量」，准入规则从白名单读而非代码硬编码。没设 `PUMICE_MINERU_URL` 时插件不加载——否则每次解析都留一条噪音 warning。
- **降级链位置**：PDF 第一档的**同档首选**（`mineru` → `pdf-inspector` → `pdf-text` → `pdftotext`），不是独立降级档。MinerU 是文档级引擎（一次请求出整份版面结果），路由器是逐页升档模型，两者通过 `ctx.pages` + `page_idx` 对齐。同档意味着 MinerU 未部署时静默落到本地文本层，不标 `degraded`。

**未做**：Office 格式不走 MinerU（**用户 2026-12-19 决定**）。file-parser-api 的做法可作对照：DOC/DOCX 走 MinerU（但其 docstring 记录了已知边界——MinerU 靠视觉判断表格，**无边框表格会被识别成散列文本**，表格项丢失）；PPTX/PPT 明确永远本地（MinerU 输出 80% 是 1–13 字节微碎片，段落结构全失）；XLSX 默认本地（视觉重识别实测破坏表格结构：表头合并列同名、数字粘连进文本列、列整体空置且数值左移一列）。Pumice 侧 Office 一律结构直读，与 file-parser-api 在 PPTX/XLSX 上结论一致，在 DOCX 上更保守（本地直读不丢无边框表格）。

### UG-17 进度推送 + 原文取回 + 解析可视化

**已落地（2026-12-20）**：客户可见的解析可视化（目标 B）。三件配套的事——没有原文就画不出对照，没有进度就看不到过程。

#### 17.1 原文取回端点

- `GET /v1/jobs/{job_id}/source` 返回原始字节，MIME 按格式查，查不到退到 `application/octet-stream`（不让前端因 MIME 猜错而解析失败）。
- `retainSource=true`（multipart 与 JSON 两个入口都支持）才保留。**默认不留存**——原始文档是客户最敏感的数据（ADR-012 决策 3）。落对象存储 `inputs/{tenant}/{task_id}`，与结果 `results/` 分前缀。
- 跨租户取回是 `job_not_found`（404），未请求保留是 `source_not_retained`（404），已过保留期是 `source_expired`（410）——三个错误码分开，客户能区分「没权限」「没申请」「过期了」。
- 保留失败**不阻断任务**：存不进去就当没保留过，只记一条 warning。

#### 17.2 进度推送：SSE 而非 WebSocket

调研结论（`docs/research/12-visualization-and-architecture-benchmark.md` §6.4）：

| 维度 | SSE | WebSocket |
|---|---|---|
| 语义 | 纯单向 server→client | 双向 |
| FastAPI 支持 | 原生（0.135 起 `fastapi.sse.EventSourceResponse`） | 原生 |
| 浏览器重连 | 原生自动重连 + `Last-Event-ID` | 需自实现 |
| **跨副本** | **天然**：每副本从同一个 DB 读权威状态 | 需要 pub/sub 扇出（上游用 Redis） |
| 代理配置 | 一般无需改 | 常需改（idle timeout / Upgrade 头） |

**选 SSE 的理由**：解析进度是纯单向语义；FastAPI 已原生支持，无新依赖（对齐 ADR-004）；**ADR-006 已定「任务状态的权威存储始终是 DB」**，SSE 每轮从 DB 读即可，不引入 broker；与轮询端点共用同一份状态 schema，客户端一份类型。

实现要点：
- `GET /v1/jobs/{job_id}/events`，事件 `id:` 是**状态序号**（`Task.status_seq`，由状态在生命周期中的位置派生：notStarted=1 → running=2 → 终态=3），支持 `Last-Event-ID` 续传（重连时跳过已推过的事件）。**不能用连接内的本地计数器**——每次连接从 0 开始的话，同一任务的两个订阅者会拿到相同的 id，`Last-Event-ID` 的续传定位就不成立了。UI 侧用 `fetch` + `ReadableStream` 读 SSE，断线自动重连并带 `Last-Event-ID`。
- 轮询 DB 而非订阅通知：DB 是权威状态源，轮询的延迟是可预期的上限，也不引入 broker。间隔取 0.2s（比轮询端点的 0.05s 粗，避免 SSE 连接多时压 DB）。
- **鉴权走依赖注入**：SSE handler 是 async generator，函数体到首次迭代才执行——在里面抛 `ApiError` 时 HTTP 状态码已经发出，改不了了。依赖 `_owned_job` 在响应开始前解析，404/401 能正常返回。
- 客户端用 `fetch` + `ReadableStream` 而不是 `EventSource`：`EventSource` 不支持自定义 header，而鉴权走 `X-Pumice-Api-Key`（把 key 放 query 会进 access log，不做）。

#### 17.3 解析可视化界面

零构建：单页 HTML + 内联 CSS/JS，pdf.js 从 `vendor/` 本地加载。**私有化环境没有外网**，也不该为了看个界面引入 Node 工具链（对照 docling-serve：它的构建产物进 wheel，但那条路要引入 React + Vite + Tailwind）。

三块内容对应「直观看出解析质量」：
1. **解析过程**——主引擎、块总数、是否降级/截断、逐页引擎映射（`extra.engine__pages`）。
2. **逐页结构健康度**——每页乱码率 + 边界断裂归属 + 四档等级；文档级取**最差页**而非平均（抄 Docling 的 `parse_score = nanquantile(q=0.1)` 口径）。
3. **原文 ↔ 结果叠加**——pdf.js 渲染原文档，解析块的归一化 bbox（0..1）叠在上面。

借鉴的具体做法：
- bbox 叠加的 SVG 层 + 归一化坐标乘当前 viewport：**`@docling/docling-components`（MIT）**。
- 坐标与页面尺寸解耦（后端只给 0..1）：**RAGFlow（Apache-2.0）**。
- **不显示需要人工标注 gold 的准确率**（TEDS 等）：线上没有 gold，报了就是骗客户（Docling 的用词纪律）。

#### 17.4 支撑改动

- **MinerU 的 bbox 进 Pumice**：实测上游一直在给（`page_size: [595, 841]`、bbox `[77, 108, 257, 169]`，绝对点值 + 左上原点），Pumice 之前**整个丢弃**。现在提取并归一化到 0..1，与 Pumice 的 `BBox` 天然对齐。
- **逐页结构健康度**：`PageQuality` 挂到 `extra` 的 `pumice__page_quality` 扩展位（`Diagnostics` 字段面是 ADR-003 冻结的，不动）。
- 队列加 `retain_source` 列，**带幂等迁移**（`CREATE TABLE IF NOT EXISTS` 不会给旧库加列，缺列会让 INSERT 直接报错）。

#### 17.5 Office 的 bbox：渲染定位（已落地）

**这是格式本身的限制，不是实现缺陷。** Docling 维护者的正式答复（同 issue #997）：

> "You will not be able obtain bounding box and page information for `.docx` files, since internally `.docx` files do not track these information, they are simply a tree of text elements. Page information result from rendering `.docx` files through a viewer (e.g., MS Word). If you require these information, you should convert to `pdf` before ingestion."

**走的就是那条路**：新增 `src/pumice/plugins/render_locate.py`——先渲染成 PDF，再在渲染结果上定位块的文字。

- **为什么用渲染而不是自己算 OOXML 坐标**：字体的实际排版由渲染器决定（字体替换、行距调整、表格自动行高都会改变位置）。自己算等于重新实现一遍排版引擎——那是渲染器已经做好的事，而且会算错。
- **默认关闭**：渲染要起 LibreOffice（约 3 秒/份），每次解析都付这个成本不值。需要坐标的调用方显式开 `renderLocate` 选项。渲染或定位失败只记 warning，不阻断解析——坐标是增强，不是必需。
- **定位做法**：块文本切词后在渲染页的词序列里找连续匹配，取并集框。**找不到就不给坐标**——错的坐标会让可视化把内容对到错误位置，比没有更糟。**中文没有空格**：pdfplumber 会把整句当一个「词」，「至少两个词」的可靠性守卫必须对 CJK 改按字符数判断（否则中文段落全被拒掉，4 块里只有 3 块有坐标）。单个英文词（"Name"）仍拒——满页都可能出现，匹配到哪都不可信。
- DOCX 按段落定位，XLSX 按表格（取所有单元格文字的并集框），多个 sheet 对应多个渲染页。
- PPTX 已有 bbox（slide 归一化坐标），实测渲染后与页面归一化坐标一致（形状在 10×7.5 英寸的 1/0.5 英寸处 → 渲染后实测 0.110/0.082，差值是文本框内边距），无需额外处理。

#### 17.6 渲染视图 + 解析选项透传（已落地）

**渲染视图（`GET /v1/jobs/{job_id}/render`）**：Office 的 bbox 有了，但 pdf.js 打不开 docx/xlsx/pptx——「原文 ↔ 结果对照」没有对照物。服务端在保留原文时顺手把 Office 原文渲染成 PDF 存进对象存储（`inputs/{tenant}/{task_id}.render.pdf`，与原文同前缀同保留期），前端照常用 pdf.js 渲染它，渲染定位算出的 bbox 便与页面一一对应；PDF 任务本身就能渲染，不需要转。错误码沿用原文端点的三态约定：未请求保留 `render_not_retained`（404）、非可渲染格式或渲染缺失 `render_unavailable`（410）、跨租户仍是 `job_not_found`（404）。渲染失败只记日志、不阻断任务。

**解析选项透传（`options`）**：`renderLocate=true` 这类插件选项此前只在内核里有，HTTP 这一层没把它接进来。现在 multipart 用 `options[键]=值`、JSON 用 `options: {...}`；落到 `Task.options`（队列加列 + 幂等迁移），由 worker 传给内核，内核跨子进程协议（`protocol.py`）再交给插件。表单只能送字符串，值的语义由插件自己判（`renderLocate` 由插件把 `"true"` 转成布尔）。

**状态翻转竞态**：保留原文/渲染视图（含 soffice 渲染，数秒）原先发生在 `queue.complete` 之后——状态先翻成 `succeeded`，保留还没写完，客户端一看到 `succeeded` 就取 `/source`、`/render`，会撞上 404/410 的窗口。现在把保留动作移到状态翻转**之前**（`_fail` 同样处理），`succeeded` 一出现，原文与渲染视图必定可读。

### UG-18 Markdown 结构化解析

**已落地（2026-12-20）**：`.md` 此前被塞在 `txt` 格式里走纯文本管道——标题、列表、表格、代码块**全部压成散行**，消费方拿不到结构。现在独立成 `markdown` 格式，走结构化插件。

- **选型：markdown-it-py**（MIT，Python 侧事实标准——683M 月下载，是 mistune 的 8.3 倍；CommonMark 合规，token 结构与 JS 生态的 markdown-it 一致）。运行期依赖只有 `mdurl`（MIT，URL 规范化）。两者都已进许可白名单。
- **方言**：`commonmark` + `table`（GFM 扩展）。CommonMark 是事实标准方言，表格是 GFM 的标配。
- **输出映射**（用 ADR-003 的 `content_origin` + `heading_level` 核心字段）：

  | Markdown | 产出块 | content_origin | heading_level |
  |---|---|---|---|
  | `# 标题` | TextBlock | `title` | 1..6 |
  | 段落 | TextBlock | `body` | — |
  | 列表项 | TextBlock | `list` | — |
  | 代码块 | TextBlock | `code` | — |
  | 表格 | **TableBlock**（HTML 主形式） | `table` | — |
  | 引用 | TextBlock | `body` | — |

- **表格走 HTML 主形式**（ADR-003 定的唯一无损中间格式；Markdown 管道表会丢合并单元格）。链接目标另记到 `extra.pumice__md__links`——链接文字是正文，URL 不是。
- **schema 升 1.1.0（minor）**：补 `heading_level` 与 `content_origin`。这两个字段**ADR-003 的字段表早就列为核心字段**（依据 X9「结构保真对 RAG 的边际收益大于单字识别率」），此前是实现落后于 ADR，不是新设计。minor 的语义是「只增可选字段、带默认值」，不破坏既有消费方。
- **两个字段的耦合约束**：`heading_level` 给了就必须 `content_origin='title'`——否则消费方按 `content_origin` 过滤导航区时会漏标题，按 `heading_level` 切 chunk 时又会把正文当标题。
- **`SCHEMA_HISTORY`**：ADR-003 §3.5 要求「变更史与 schema 定义同处」，一并补上，并加测试钉住「版本号必须落在变更史里」。
- **降级**：同档第二实现是 `plain-text`——`markdown-it` 不可用时退到纯文本管道，不会整份文档解析失败。
- **基准**：新增 `markdown_structure` 样本（标题层级 / 列表 / 代码块 / 表格），防它退回纯文本管道。

### UG-19 PDF 标题层级推断

**已落地（2026-12-20）**。RAG 的 chunk 切分与目录生成依赖标题层级。ADR-003 把 `heading_level` 与 `content_origin` 列为核心字段（依据 X9「结构保真对 RAG 的边际收益大于单字识别率」），此前只有 Markdown 插件用上了。

按 **Docling 的 heading-hierarchy 阶段**（MIT，IBM）实现：

- **编号标记优先**（`1.` / `1.1` / `(a)` / `第 3 章`），没有编号才看样式——法律与监管文档的字号往往整篇统一，编号比样式可靠。
- **样式按字号定级**（字号越大层级越高），同字号再按粗体 > 常规 > 斜体 > 全大写分。
- **字号容差 5%**（Docling 的 `style_size_tolerance` 默认值）——把每个不同的字形高度都当一级会从字形噪声里凭空造出层级。
- **层级相对文档**：把实际出现的信号压缩成连续层级，文档从 `1.` 开始就是 level 1。
- **没抄的两点**：PDF 目录（bookmarks）——pdf-inspector 不暴露书签，且模糊匹配误判会把正文判成标题；样式与编号的层级对齐表——需要至少两个已知层级的编号标题做基准，收益有限。

**标题候选从定位文本流取，不从块取。** 上游布局模型会把标题与相邻正文**合并成一个 Markdown 段落**（实测 13pt 的 `Subsection 1.1.1` 被并进正文段落，表现为 `**Subsection 1.1.1**`），块级信息已经丢了标题的存在。定位文本项是行级的，字号与字重都准。

**实测踩到的三个坑**：

1. 上游的 `#` 数量不可靠——同一份标题在两页文档里是 `#`，在三页文档里变成 `##`。所以层级用字号定，Markdown 的 `#` 只当参考。
2. 上游会把孤立短句判成标题（11pt 的一句正文被判成 `###`）。字号与正文一样的「标题」降级为正文——Docling 的原则是「a wrong level is worse than a missing one」。
3. 正文字号不能按项数取众数——标题多正文少时（或每个字号只出现一次时）众数退化成任意选取。改为按字符量加权。

**块是段落单位、标题是行级属性**，粒度不匹配：标题被并进正文块时整块不能标 title（会让「过滤导航区」的逻辑把正文也滤掉），但**页级标题清单**（`extra.pumice__pdf__headings`）仍完整给出——RAG 建目录靠它。

### UG-20 工业级硬指标落地

**已完成（2026-12-21）**。NFR 里的硬指标此前只有文档，没有可执行的验证手段。这一节把四条最关键的落成可跑的资产。

#### 性能基准台架（NFR-PERF-1..6）

`src/pumice/bench/perf.py` + `bench/perf-thresholds.json`。语料按 NFR 描述的规模自造（10 页 PDF / 50 页 DOCX / 100 页 PPTX / 10 万行 × 20 列 XLSX），每份跑 N 轮采 P50/P95/P99，冷启单独报——每任务新进程的模型加载开销集中在首轮，ADR-001 已点名这个张力。

实测（本机，5 轮）：

| 样本 | P50 | P95 | NFR 目标 | 余量 |
|---|---|---|---|---|
| PDF 10 页 | 43 ms | 120 ms | 3000 ms | 25× |
| DOCX 50 页 | 535 ms | 691 ms | 2000 ms | 2.9× |
| PPTX 100 页 | 2055 ms | 2183 ms | 5000 ms | 2.3× |
| XLSX 10 万 × 20 | 13626 ms | 23813 ms | 30000 ms | 1.26× |

**台架建起来后暴露了两个真实性能缺陷**（都是先有台架、后有发现）：

1. **XLSX 大表解析失败**——10 万行 × 20 列的 sheet XML 是 114 MB，撞上 `MAX_XML_PART_BYTES`（64 MB）被整体拒收，而 NFR-LIM-4/5 允许 200 万单元格。根因是**两处预算不一致**：预检用 64 MB 硬上限，精细层用 32 MB 且「超限只告警不阻断」。改法：预检支持**软预算**——超大部件改走流式实体扫描（安全检查照做，省掉全文解析的内存开销），体积由单元格预算与文件字节预算兜底。顺带修掉一个 `NameError`（`warnings` 在 `parse_xlsx` 里未定义就被用）。
2. **DOCX 慢 4 倍**——`paragraph.style` 在 python-docx 里每次都要线性搜样式表，1000 段的文档花掉解析耗时的 66%。样式名只用来判标题层级，而 styleId 就在 `w:pPr/w:pStyle` 里——直接读它 + 缓存，1887 ms → 440 ms。

XLSX 另有一处纯浪费：表格 HTML 的单元格预算只允许输出 25 000 行，但代码先把 200 万个单元格物化成 Python 字符串再丢掉 75%。改成边读边限行，45 s → 9 s。

#### 资源限额（NFR-LIM-10 / LIM-11 / ISO-3）

`src/pumice/kernel/limits.py`。ADR-001 点名「两条限额路径都要在 CI 各测一遍」：

- **Linux cgroup v2**：子进程把自己移进新 cgroup 并写 `memory.max`，超限由内核强制（`memory.events` 的 `oom_kill` 可查）。
- **外部 RSS 监视器**（macOS 开发机、无特权容器）：父进程轮询子进程 RSS，超限 `SIGKILL` 整个进程组。这是 ADR-001 点名的「外部手段掐杀」，宿主不会因子进程吃满内存而触发内核全局 OOM。
- **CPU 时间**用 `RLIMIT_CPU`（内核级，超限 SIGXCPU），不依赖父进程存活。

限额命中必须**显式失败并说明原因**（NFR-LIM-11）：错误码 `memory_limit`，不是笼统的 `internal`。

**修掉一个掩盖原因的真 bug**：子进程被 OOM 杀死时，`communicate` 抛的是 `TimeoutExpired`，于是「内存超限」被报成「超时」——NFR-LIM-11 的触限原因不见了。现在内存限额优先于超时报告。

#### 非特权容器（NFR-ISO-6）

Dockerfile 建 `pumice` 系统用户（uid 10001），`USER pumice:pumice`，数据目录归属该用户。`scripts/assert-nonprivileged.sh` 在容器内断言三件事：非 root、能力集不含 `CAP_SYS_ADMIN`、不能写 `/etc` `/usr`（数据目录可写，否则服务起不来）。

#### 畸形输入模糊测试（NFR-ISO-1）

`src/pumice/bench/malformed.py` + `src/pumice/bench/fuzz.py`。种子集是 `research/06-failure-modes.md` 的「最小回归用例集」15 条——每条对应一个上游真实缺陷坐标（zip bomb / XXE / 路径穿越 / 循环 xref / 幽灵宽 XLSX / 加密 PDF / 无 ToUnicode / 扫描件 / 20 万 path / 2000 页 PPTX / ASCII85 截断 / 畸形 HTML / billion laughs / outline 循环 / sharedStrings 炸弹）。在种子上做**确定性变异**扩充到 1000+（同一份代码在任何机器上产出同一批字节，才能当回归基线）。

**两层策略**：批量层（进程内）跑满 1000 份，断言错误分类正确、进程不死；隔离层（子进程）抽 15 条种子，断言「子进程死了不影响宿主」。每份都起子进程的话 1000 份要 2 小时（解释器启动占 8 秒），拿不到可跑的回归门禁。

实测 1000 份：**崩溃 0、意外错误码 0、服务存活、后续请求正常**，耗时 30 s。

**台架建起来后暴露了一个真实的设计缺陷**：加密 PDF 被 pdf-inspector 判成 `scanned`，于是降级链走向 OCR——为一个解不开的文件白付 20 秒 OCR 代价，且最终报的是笼统的「空内容」而不是「已加密」。两处修掉：

1. pdf-inspector 插件入口加**早期加密探测**（扫 trailer 的 `/Encrypt`），在消耗任何外部资源前拒收（NFR-SEC-6）。
2. 路由加**致命错误终止降级链**：只有 `encrypted` 换引擎也没用（谁都读不了），立刻终止并原样带出错误码。其余文档级错误（`corrupt` / `unsupported` / `empty`）**仍要继续降级**——`corrupt` 可能只坏在某一页，`unsupported` 常常只表示「这个引擎缺能力/缺依赖」（实测 `rapidocr 未安装`、`环境里没有 tesseract` 都归这一类），换个引擎就能解（NFR-AVL-1）。

效果：加密 PDF 从 11.6 s 变成 12 ms，错误码从「空内容」变成 `encrypted`。

#### 长稳探测（NFR-ISO-5）

`src/pumice/bench/soak.py`。这条 NFR 是 ADR-001「每任务一进程」架构决策的**验收依据**——泄漏随进程回收是它的结构性优势，若这个优势不成立，说明进程边界的管理有洞，架构的代价就白付了。

测**服务进程**（父进程）的 fd 数与 RSS：子进程侧任务结束即回收，是 ADR-001 点名的结构性保障；父进程侧持有队列、metrics 标签、结果对象，是泄漏真正可能发生的地方。观测用 `psutil`（macOS 没有 `/proc/self/fd`，psutil 是跨平台的 fd/RSS 事实标准）。

**判定口径比「首尾比」严**：一次性增长（冷启动、引擎惰性加载、内存池扩张）不是泄漏，**单调微涨才是**。所以除了首尾比，还做最小二乘拟合看斜率，并把「基线」定义为**预热结束后第一个采样点**而非迭代 0 的快照——迭代 0 时引擎还没加载完，拿它当基线会把一次性开销误报成泄漏。

预热不写死次数而是**等到资源趋稳为止**（连续两点相对差 <1%），上限 200 次兜底。语料用最轻的三种格式（txt / PDF / DOCX）：泄漏来自「每次解析的固定开销」（管道、临时文件、结果对象），与文档规模无关。

实测（本机）：

| 迭代 | fd 基线 → 末点 | fd 增长 | RSS 基线 → 末点 | RSS 增长 | RSS 斜率 |
|---|---|---|---|---|---|
| 200 | 3 → 3 | +0.00% | 122.1 → 120.4 MB | **−1.33%** | −0.172 MB/次 |
| 1000 | 3 → 3 | +0.00% | 129.2 → 117.1 MB | **−9.36%** | −0.633 MB/次 |

**结论：fd 零增长，RSS 不增反降**（GC 回收了冷启动的内存）。ADR-001 的结构性保障成立，无泄漏。

#### 并发吞吐台架（NFR-PERF-6）

`src/pumice/bench/throughput.py`。NFR 原文：吞吐（文本层 PDF，8 worker）≥ 50 页/s。

这是**服务层**的端到端吞吐，不是内核函数的跑分：真起 uvicorn（`PUMICE_WORKER_CONCURRENCY=8`），并发提交 N 份 10 页文本层 PDF，每个请求同步等结果——客户端的并发数就是真实的服务端并发。量的是**页/s**（页数 ÷ 墙钟），文档固定 10 页所以页数与请求数一一对应，报告里两个口径都给。

与 `perf.py` 的分工：perf.py 量**单份文档**的延迟分布（P50/P95/P99），本台架量**并发下的总吞吐**。两者回答不同问题，不能互相替代。

**客户端只用标准库**（`http.client` + `ThreadPoolExecutor`，multipart 请求体手写）：httpx 的依赖闭包含 certifi（MPL-2.0），按 2026-12-19 的既有决定 certifi 留在例外通道、不进默认栈。台架要能在客户环境里直接 `docker exec` 跑，标准库本来就在镜像里，许可策略与默认镜像都不用动。

**台架建起来后暴露了两处真实问题**（都是先有台架、后有发现）：

1. **429 把吞吐测没了**——默认租户配额是「同时 4 个、排队 100 个」，那是防单租户压垮服务用的保护；8 路并发提交直接撞上配额被拒 429，于是测出来的是「配额拒绝率」而不是吞吐。台架的认证文件把配额按 NFR 口径放宽（配额是按**租户**登记的，不是按 API Key —— `auth.py` 的 `from_file` 读的是 `tenants` 段）。
2. **页数取错地方**——响应里没有独立的 `pageCount` 字段，页数要从 `result.extra.engine__pages`（页号 → 引擎的映射）的键数取。

实测（本机，8 worker）：

| 规模 | 客户端并发 | 墙钟 | 页吞吐 | 门槛 | 失败 |
|---|---|---|---|---|---|
| 40 份 × 10 页 | 16 | 2.03 s | **197.1 页/s** | 50 | 0 |
| 100 份 × 10 页 | 32 | 5.66 s | **176.6 页/s** | 50 | 0 |

余量 3.5～3.9 倍，失败 0。

#### 仍未落地

- NFR-PERF-2（扫描件 PDF 的 CPU OCR 性能）：需要客户环境的真实 OCR 栈与 GPU，本机测不出可用数字。

### UG-21 进程组与工作目录的专项验证（NFR-ISO-2 / NFR-ISO-4）

**已完成（2026-12-21）**。UG-20 把限额、非特权、模糊测试落成了可跑的资产，但 ADR-001 验收表里两条仍然只有口径、没有断言：

| NFR | 口径 | 此前状态 |
|---|---|---|
| NFR-ISO-2 | 超时终止整个进程组（含 fork 出的子孙），不留孤儿 | 进程组杀**已实现**（`process_group=True` + `killpg`），但**没有断言它真的能杀掉孙进程** |
| NFR-ISO-4 | 每任务独立临时目录、结束即清理；解析器不得写工作目录之外 | **完全没实现**——子进程没有独立 cwd，引擎写临时文件落在宿主临时区 |

#### NFR-ISO-4：任务级工作目录

`src/pumice/kernel/workdir.py`。父进程为每次解析建 `pumice-task-*` 目录（权限 0700），子进程的 cwd 落在其中，`TMPDIR`/`TMP`/`TEMP` 一并指向它，任务结束随目录回收。服务侧把目录建在 `data_dir/work/tasks` 下——与上传、结果同一根，运维能统一清理与排查。

**写边界分两层**：环境层（引擎写临时文件自然落在沙盒内）与权限层（目录 0700，其他用户进不去）。同 UID 可写的路径靠**文件系统快照差异断言**兜住——`src/pumice/kernel/fsguard.py` 对指定路径树做前后快照（只记路径与元信息，不读内容），能指出新增/删除/变化的路径。这是 ADR-001 验收表写的「快照文件系统差异断言」，比「禁止写入」可执行：它不依赖平台特权，客户用只读挂载收紧权限时，真正的拒绝仍由内核完成。

**两处实现缺陷在接线时暴露**：

1. **结果文件读不回来**——结果文件按 ADR-004 走落盘通道（大结果不过管道），原先写在系统临时区；改成落任务目录后，父进程的回收顺序就成了「先删目录、后读文件」。改法：任务目录的生命周期归调用方——`exchange()` 通过 `work_out` 把目录路径传出（父进程本地状态，不进协议），`parse()` 在读回结果后回收。协议层的 `exchange()` 契约不变（结果仍在文件里，`result_path` 照旧），测试不用改。
2. **超时丢掉插件的诊断信息**——超时路径上 `proc.communicate()` 的返回值被丢弃，插件已经打到 stderr 的内容全没了，NFR-OBS-2 的父子链路断在半路。改成 kill 之后把 stderr 读出来并并进结构化日志。

#### NFR-ISO-2：进程组专项断言

`tests/test_isolation.py` 注入一个**会 fork `sleep` 孙进程的测试插件**（模拟「引擎再 fork OCR 二进制」这类真实场景），触发超时后断言两件事：

- 插件 fork 出的孙进程 pid **已经不存在**（孙进程不属于插件自己的进程组，只有 `killpg` 能连它一起杀）
- 解析进程组内无残留（`ps -o pid,ppid,pgid` 逐行核对）

单测 9 条，覆盖工作目录创建/回收/权限、解析后无残留、越界写可被快照发现、快照缺失目录与删除路径的边界。

### UG-15 安全防护与失败模式回归

**已完成（2026-12-20）**。参照 kensaku 的 ZIP/XML 预算、扫描检测、OCR 回退工程模式，补齐 Pumice 边界测试。不把 kensaku 作为解析依赖，只借鉴工程模式。

- ZIP bomb / 成员数 / 压缩比超限拒绝——**含成员级压缩比闸**（借鉴 file-parser-api 的 `member_bomb_ratio`）：「1 KB 压缩 → 500 MB 解压」形态总体积可能还在 500 MB 总闸内，但解压瞬时吃爆内存。**压缩比高本身不是炸弹信号**——合法 EMF/WMF 与重复内容 XML 可达 100~400x，只有「ratio 超阈值」**且**「解压体积达绝对下限」才判炸弹。顺带修掉一个设计缺陷：原整体闸（上限 100）比成员闸（400）更严，成员闸永远不会单独触发。
- XML 实体 / 嵌套深度 / 部件体积超限拒绝——实测实现是**直接拒绝**带实体声明的 XML（比静默不展开更严格）。
- 超大 merged range / 幽灵宽 XLSX 拒绝（篡改 `dimension` 到 `A1:XFD1048576`，解析器明确拒）。
- 引擎异常不泄露原始内容给客户端——公开错误文案不含原始内容、不含堆栈细节。
- 扫描页 / 空页 / 编码坏页按页升级。

**TOCTOU 防御不适用于 Pumice**（已核）：file-parser-api 的 `ensure_file_accessible` 是为「外部调用方给路径」设计的；Pumice 的输入文件由服务自己写盘、由子进程一次性读入 bytes，中间没有「检查后换文件」的窗口。

### UG-17 进度推送 + 原文取回 + 解析可视化

### UG-23 解析可视化界面 2.0（React + Vite + Tailwind + Motion）

**已完成（2026-12-21）**。把 UG-17.3 的手写单文件界面升级为 React 19 + Vite 8 + Tailwind 4 + Base UI + Motion 15 的高视觉冲击版本。决策见 [ADR-014](../adr/ADR-014-ui-frontend-toolchain.md)。

**偏离 UG-17.3 的部分**：原决定是「零构建，不引入 Node 工具链」。新决定引入前端构建链，但 **Node 只在开发机与 CI 编译阶段**——客户机器零 Node、不能联网、交付的仍是纯静态文件，镜像构建仍 `--network=none`。UG-17.3 的其余决定（pdf.js 本地 vendored、bbox 叠加口径、只显示结构健康度）全部保留。

#### 23.1 技术栈与交付形态

| 层 | 选型 | 许可 |
|---|---|---|
| 框架 | React 19.3.1 + Vite 8.4.5 + TypeScript 7.1.2 | MIT / MIT / Apache-2.0 |
| 样式 | Tailwind CSS 4.3.5（预编译） | MIT |
| 组件 | Base UI 1.10.0 + `frontend/src/components/ui/`（shadcn 源码复制式） | MIT |
| 动效 | Motion 15.0.3 | MIT |
| 图表 | ECharts 6.1.0（按需注册 + 动态 import） | Apache-2.0 |
| 数据层 | TanStack Query 5.108.9 | MIT |
| PDF | pdf.js 6.5.438（沿用既有版本） | Apache-2.0 |

- 构建产物在 `frontend/` → `src/pumice/ui/dist/`，**入库**；镜像构建只 `COPY`，不编译。
- `pyproject.toml` 的 `package-data` 加 `"pumice.ui.dist" = ["*.html", "assets/*"]`。
- 许可：运行时依赖以 `npm:` 前缀登记进 `config/license-whitelist.json`（41 条，按**实际进产物的包**计算）；构建期依赖（vite/rolldown/tailwind）不进 wheel、不需登记。清单由 `frontend/scripts/collect-runtime-licenses.py` 从构建产物的 sourcemap 推导（不手工维护，避免漂移），CI 用 `--check` 把「产物里的包都在白名单里」变成门禁。`src/pumice/ui/vendor/LICENSES.md` 记录完整清单。
- 明确排除：GSAP（非 OSI）、React Bits / Animate UI / Canvas UI（Commons Clause）、Aceternity（非开源）。
- **回退路径保留**：构建产物缺失时自动退回手写单文件 `index.html` + `vendor/pdf.js`。

#### 23.2 视觉设计

- 色板走 oklch：深色为底（`oklch(0.16 0.02 265)`，不是纯黑），主色靛蓝到青的渐变呼应流线配色。
- 质感四层：玻璃卡片（半透明 + 细边框 + 内侧高光）、渐变流线、发光边框（选中态渐变描边）、全屏 2% 噪点。
- **主题显式切换**（跟随系统 / 浅色 / 深色）：客户内网系统主题不可控，必须能手动切。
- **API Key 设置入口**：界面本身不鉴权（只是渲染壳），数据走受保护端点；客户拿到界面要能自己填 Key。

#### 23.3 溯源层

- bbox 叠加用 SVG `clipPath` + `clipRule="evenodd"` 反白（未选中区压暗、选中区保留原图）。外框（全页）与选中块矩形重叠的区域按奇偶规则被排除，一层 `rect` 就够，不需要额外叠一层。
- 坐标与页面尺寸解耦：后端给 0..1 归一化坐标，渲染时乘当前 viewport。缩放 90%→240% 时边框恒定 1px（`vector-effect: non-scaling-stroke`）。
- **阅读顺序流线**：沿 bbox 左侧留白串成折线，不穿过正文（穿过会盖住可读内容）；渐变描边 + 双层辉光 + 辉光光点沿路径奔跑（`animateMotion` 只动 transform，交给合成器）。
- 节点：外圈光环 + 带底衬的序号徽标（SVG text，不随缩放抖动）。
- 类型配色与过滤 chips **同步作用于块列表与原文叠加层**。
- 双向联动：点原文高亮解析块、点解析块跳回原文（跨面板共享元素过渡）。

#### 23.4 动效规格

| 元素 | 规格 |
|---|---|
| 流线呼吸 | `trace-breathe` 4.5s ease-in-out 循环，只改 opacity；交互时压暗并聚焦当前段 |
| 块列表入场 | 整组一次淡入 220ms，**不做逐项 stagger**（200 个块逐个延迟要等十几秒） |
| 视图切换 | 原生 View Transition API，不支持时退回 Motion 淡入 220ms |
| 面板展开 | `clip-path` 裁切，不动 height |
| 数值 ticker | 仅首次播放 600ms 滚动，之后更新直接跳变 |
| 按钮按压 | `scale(0.97)` 160ms |
| 骨架 shimmer | 1.2s 循环扫光 |
| hover spotlight | 跟随鼠标的径向高光；写元素自身 `backgroundImage`，不靠 CSS 变量传子元素 |

曲线与时长取自 `review-animations` 的 STANDARDS.md：`--ease-out: cubic-bezier(0.23, 1, 0.32, 1)`，UI 动画全部 ≤300ms。

**降级**：`prefers-reduced-motion` 下光点不渲染、呼吸停、入场改纯淡入 150ms、hover 动效门控在精细指针上——但**颜色、渐变、辉光全部保留**，那是信息不是装饰。

#### 23.5 质量可视化

- **质量光谱**：逐页健康度用一条连续色带呈现（不是色块徽章），颜色连续变化能一眼看出哪几页连着差；悬停展开单页明细。
- 图表：逐页乱码率折线（质量光谱视图）、每页块数柱状（结构总览视图）。ECharts 按需注册并动态 import，成独立 chunk 不在首屏路径。
- **跨面板共享元素高亮**：悬停光谱某页 → 原文对应 bbox 高亮；反之亦然。
- 用词纪律沿用 UG-17：只显示结构健康度，不显示需要人工标注 gold 的准确率。

#### 23.6 离线交付验证

- 浏览器实测：21 个请求，**零外网访问**，全部资源从本地 `/ui/assets/` 取。
- 静态扫描产物里的域名：只有 XML 命名空间、库的错误提示链接、规范与许可证 URL（8 个，逐个核实过），无资源加载地址。测试 `test_build_assets_have_no_external_references` 把这条变成门禁。
- wheel 实测：原始 5.44 MB → 压缩后 1.69 MB（`ui/dist` 1.02 MB + `ui/vendor` 0.50 MB，后者是回退路径的重复 pdf.js，接受）。
- 干净 venv 安装后实测：`/ui/` 200、assets 可取、vendor 可取、`has_build()` 为真。
- CI 新增 `frontend` job：`npm ci` → 构建 → 校验产物已入库 → 扫外网引用 → 体积门禁（dist < 10 MB）。

#### 23.7 溯源层选中定位修正（2026-12-24）

**问题**：留档里「反白」看着像整页一起变暗，洞根本看不见。上一轮误判为「已修好」，实际是度量取错了区域。

**根因**（不是 clipPath 写错）：选中块时滚的是 `.page-wrap` 整页并 `block: "center"`——居中的是**整页**。一页在 140% 下高 1178px、视口只有约 900px，页面顶部 269px 被裁到视口上方；被选中的块在页内 y 0.077，落在被裁掉的那半截里。**洞确实挖出来了，但洞在画面外**，所以视觉上就是整片均匀变暗。

**修复**：按选中块的 bbox 换算页内像素偏移，直接滚到那个矩形上（目标位置：视口偏上 1/3，上方留白给上下文），不再滚整页。选中的块无论在页面哪个位置都会进视野。

**判定方法（比看截图可靠）**：遮罩 rect 只做一件事——压暗 clipPath 之外的区域。所以「移除遮罩 rect」与「有遮罩」两张图的逐像素差分，**精确等于遮罩的 footprint**：

- 洞内压暗量 = **0.00**（洞被完整保留）
- 洞外压暗量 = **52.62**
- 比值 = **0.0000**
- 边界扫描：x=95 压暗 134.1 → x=102 压暗 0.0（洞左边界 100.8）；y=78 压暗 115.2 → y=84 压暗 0.0（洞上边界 82.5）；y=430 压暗 0.0 → y=434 压暗 37.3 → y=440 压暗 151.9（洞下边界 436.5）——边界与 clipPath 几何逐像素吻合。

`frontend/scripts/record-demo.mjs` 把这套判定固化成脚本（截图 → 移除遮罩 → 差分 → 判定 → 不合格则退出非 0），留档不再靠人眼看。`tests/test_ui_trace.py` 另加几何断言，防止回退到「滚整页居中」。

**留档现状**：六帧 + 13.9s 录屏重录；视频抽帧判定：选中帧洞内/洞外亮度比 1.91，未选中帧 0.95。

#### 23.8 操作台零 Key 闭环与 UI 会话（2026-12-24）

**问题**：界面 2.0 交付后，操作台仍是个开发者工具——顶栏有「设置 Key」按钮（Key 存 localStorage），空态让人「从 API 提交任务拿到任务 ID，再回这里载入」。解析入口在 API 里，界面只是结果渲染壳；「解析 → 可视化」不是闭环，是两段要人用胶水粘的流程。

**决策**：ADR-015。UI 走独立前缀 `/ui/api/*`，服务端签发 HttpOnly 会话 cookie 绑定单一租户；**正式 API `/v1/*` 一字不改**。

| | 正式 API `/v1/*` | UI 通道 `/ui/api/*` |
|---|---|---|
| 认证 | API Key / Bearer（ADR-007 决策 1） | 会话 cookie（也接受 API Key / Bearer） |
| 租户 | 由凭证派生，可多租户 | 会话绑定**一个**租户 |
| 原文留存 | 默认**不**留存（ADR-012 决策 3） | 默认**留存**（界面要画对照） |
| 进 OpenAPI | 是 | **否**（操作台自留地） |

**为什么不让会话进 `/v1/*`**：那等于让「拿到浏览器 cookie」就能免 Key 调正式 API，放松 ADR-007，也让契约基线被迫变化。独立前缀让契约面**零变化**（`pumice-contract check` 仍报「契约与基线一致」）。

**会话机制**：HMAC-SHA256 签名覆盖租户 id，常量时间比较；密钥落数据目录（0600），重启后旧会话仍有效；cookie `HttpOnly` + `SameSite=Strict`；非安全方法额外校验 `Origin` 同源。

**租户绑定**：显式配 `ui.tenant_id` 就用它；只有单租户时用它；多租户且没配则**不签发会话**（多租户部署不该让 UI 随便落一个租户）；`ui.enabled: false` 整块关掉。

**界面改动**：

- 整个视口是投放区（`UploadDropzone`），拖进来或点「选择文件」；拖动经过时边框亮起、辉光扩散。
- 空态下方「最近的解析」——点一下回到之前的任务，不用手抄任务 ID。
- **删掉** `ApiKeyDialog` 与 localStorage 里的 Key；前端代码里不再有 Key 这个概念。
- 顶栏加「新建」，解析完想换下一个文件不用刷新页面。
- 空态下右侧面板原显示「该任务没有逐页质量报告」这类噪音，换成一份「解析完这里会看到什么」的引导。

**验证**（全新浏览器上下文）：

- 无 Key UI、无任务 ID 输入框；cookie `HttpOnly` + `SameSite=Strict`。
- 上传 → 3 页 PDF 渲染 + 6 个块（5 文本 + 1 表格）；0 控制台错误、0 外网请求。
- 反白用遮罩 footprint 差分复核：洞内压暗 **0.02**、洞外 **38.40**、比值 **0.0005**。
- **客户环境**：裸 wheel 装到独立 site → 从 `/tmp` 启动 → 浏览器实测同一闭环，全绿。
- 测试：新增 `tests/test_ui_session.py` 23 项（含「UI 会话不能免 Key 调 `/v1/*`」这条最关键的）。

**文档**：新增 `docs/architecture-and-integration.md`（整体架构与接入方式，面向客户方与实现者）；README「看解析质量」一节改写。

### 23.9 操作台的自闭环管理体系（2026-12-24）

**问题**：ADR-015 把「上传 → 可视化」这条路打通了，但**上传之后就断了**。界面上
只有一个「最近的解析」——一排 32 位十六进制 ID 的小圆角按钮。操作员能做的只有
「看一眼刚才那一个」：

- 没有**批量**：一批文件得一个一个丢。
- 没有**重解析**：解析结果不对时，只能重新找文件、重新上传。
- 没有**删除**：不要的活扔不掉，连同原文一起堆在数据目录里。
- 列表认不出文件：全是十六进制 ID，哪个是自己的文件靠猜。

**这就是「解析服务有一套完整自闭环的管理体系」的落点**。四条动作全部落在
`/ui/api/*`（ADR-015 划的自留地），**正式面 `/v1/*` 一字未动**——ADR-011 的
OpenAPI 基线（`config/openapi-baseline.json`）零变化。

#### 后端

| 端点 | 作用 | 关键口径 |
|---|---|---|
| `POST /ui/api/jobs/batch` | 批量提交 | 逐文件成败：能进的进 `jobIds`，不能的进 `rejected`（带自己的错误码） |
| `POST /ui/api/jobs/{id}/reparse` | 用同一原文重解析 | 产出**新任务**并带 `parentJobId`；**原任务结果不动** |
| `DELETE /ui/api/jobs/{id}` | 删除任务 | 任务行 + 原文 + 结果 + 渲染视图一起消失 |
| `GET /ui/api/jobs` | 任务台列表 | 返回 UI 自己的 summary：**文件名、格式、体积、血缘** |

**为什么批量是异步的**：批量等同步没有意义——等 120 秒后只回来一串 jobId，
不如立刻返回、让前端自己去订阅每个任务的进度。

**为什么重解析不覆盖原任务**：排障时「当时解析成什么样」与「现在换个引擎再
解一遍」要能并排看。覆盖了就没法比了。血缘用 `parent_job_id` 列记（DB 加列 +
幂等迁移，与 `progress`/`event_seq` 同一套迁移机制）。

**为什么删除要连对象存储一起清**：留下结果对象是泄漏——客户最敏感的就是原文。

**为什么运行中的任务不能直接删**（409 `job_running`）：worker 手里的租约会悬
着，lease 到期后它会被重新领走，却已经找不到任务行，落不了结果。要删先 cancel。

**为什么不改 `JobSummary`**：它在 ADR-011 的冻结契约面里，只有 jobId 与状态。
UI 通道用自己的 `UiJobSummary`（`src/pumice/service/ui_models.py`），契约面
零变化。

#### 前端

- **任务台侧栏常驻左侧**（可收起）：批量投放区 + 任务列表。列表每行带文件名、
  格式、体积、状态、以及重解析血缘标记；行内两个动作——重解析、删除。
- **全局提示条**：批量提交会带回一份逐文件的账（几个成功、几个被拒、被拒的
  哪些），这条信息没有别的地方能放。
- **流线改造（2026-12-24）**：原先那条带渐变、双层辉光、奔跑光点的「阅读
  顺序流线」压住了左侧正文——截图里表格首列被糊掉，操作员第一反应是「解析
  把字吃了吗」。它回答的还是「算法按什么顺序排的」——排障信息，不是操作员
  判断「解析对不对」时需要的东西。

  现在：连线是 1px 虚线、只画在左侧留白里、不发光、不动；序号徽标**只在选中
  或悬停时出现**（常显的一排徽标会在正文左侧排成一列数字）。阅读顺序的信息
  没丢（连线的走向就是顺序），但不再抢正文的注意力。

**验证**：

- 后端：新增 `tests/test_ui_console.py` 15 项（批量隔离、逐文件失败、血缘、
  删除清对象、运行中拒删、跨租户 404、契约面未变）。全量 589 passed。
- 契约：`tests/test_contract.py` 22 项通过，`config/openapi-baseline.json`
  零变化。
- 浏览器实测：批量提交 4 个文件 → 3 个进队列、1 个被拒并给出原因；任务台
  显示文件名与血缘标记；重解析产出新任务且原结果不变；删除后任务行与对象
  一起消失；选中块时正文清晰无遮挡。

## 建议的首批提交顺序

1. **UG-01 + UG-02 + UG-03 + UG-04 + UG-05**：一条可验收的 PDF 快路径升级。
2. **UG-06 + UG-07 + UG-08**：Office 拆薄与 DOCX/PPTX 结构直读。
3. **UG-09 + UG-10**：XLSX calamine 快路径与精细层。
4. **UG-12**：基准与回归门禁；随后用数据决定 OCR/TSR 插件；**Docling 已否决，不进入后续路线**。

## 已知缺口：表格块没有 bbox（2026-12-25 记）

**现象**：`pdf-inspector` 引擎产出的表格块 **100% 不带 bbox**（实测两份真实
文档：7/7 与 6/6 个表格块无坐标），正文块则 100% 有坐标。

**影响**：「原文与结果的坐标对照」是本产品的核心机制，表格块没有 bbox 就
等于表格完全无法对照——点表格块不会跳原文，原文上的框也不含表格。

**根因**：`pdf_inspector._assign_bboxes` 用块文本去定位文本流里 `find` 匹配。
表格块的 cell 在页面上是**分散**的（表头在左上、数据在下方），压掉空白后拼起来
的串与定位文本流的顺序对不上，`find` 必然返回 -1 → 整块跳过。实测表格块的目标
串（512 字）在页 0 的定位流（648 字）里根本不存在，连头尾锚点都找不到。

**已试并撤回的方案**：首尾锚点回退（取块文本开头与结尾各 12 字分别定位，
中间夹住当作块范围）。实测只把 0/7 救成 1/7，且锚点可能在无关位置偶然命中——
**认错的 bbox 比没有 bbox 更糟**（会在原文上框到无关区域）。已撤回，未留半吊子
补丁。

**上游能力**：`pdf_inspector` 的 `extract_structure_elements_bytes` 只给
`role` / `mcid` / `page`，不带坐标；`extract_pages_markdown_bytes` 的 page 对象
只有 `markdown` / `needs_ocr` / `ocr_reason` / `page`。**当前版本拿不到表格的
页面位置**。

**可选方向**（都要先验证，不是现在动手）：

1. 换引擎：`mineru` 是否给表格 bbox —— 未验证。
2. 用 `extract_text_with_positions` 的行级坐标做**聚类**：表格的 cell 共享同一
   批行，按 y 区间聚出表格范围。风险是聚错边界。
3. 上游升级：`pdf-inspector` 若给表格加区域坐标，问题自然消失。

**界面侧的处理（已落地）**：结论章按类型准确表述「表格块不带原文坐标（这类块共
7 个），无法在原文上高亮」，而不是笼统的「7/24 个块没有对应到原文位置」——后者
读起来像 29% 的内容坏了。块详情里对该块说明「没有对应到原文位置」。
