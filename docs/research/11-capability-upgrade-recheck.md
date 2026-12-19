# 11 · 解析能力升级复审（2026-12-19）

复审日期：2026-12-19。对象：开源文档解析项目与模型，限定**代码/权重可免费商用、活跃维护、star 规模足够、可进入 Pumice 气隙交付路径**。目标：在 PDF / DOCX / PPTX / XLSX 四个格式上，明确超越 `file-parser-api` 的现有解析能力。

方法：GitHub REST（star / license / pushed_at）、PyPI JSON（版本 / wheel / 依赖）、HuggingFace 模型卡与 LICENSE 原文、上游源码与 README、Pumice 当前插件源码与本机 openpyxl 行为复现。**本轮没有跑同机同语料质量基准**；下文「能力」为源码/文档级核验，质量排序仍需基准语料验证（00-index §五第 1 条）。

## 结论摘要

> **后续决定（2026-12-19）：不引入 Docling。** 用户明确决定 Pumice 不新增 `docling`/`docling-slim`/TableFormer 依赖或插件。本文其余关于 Docling 的候选分析保留作调研记录，但不再作为实现路线；当前默认路径为 `pdf-inspector` + 自研 OOXML/`python-calamine` + Tesseract，不引入模型权重或 ONNX Runtime。

1. **默认栈推荐组合（原调研建议，已按用户决定收窄）：`pdf-inspector`（PDF 快路径）+ `calamine + 自研 OOXML`（Office 主路径）**；Docling/TableFormer **不引入**。OCR 使用 Tesseract 保底；RapidOCR 作为可选 CPU 增强；PaddleOCR-VL / Unlimited-OCR 作为 GPU 可选插件，不进默认镜像。
2. **Pumice 当前最大缺口不是 PDF，而是 Office。** 现有 `pdf.py` 只有 pypdf/pdfplumber 文本层；`office.py` 的 DOCX/PPTX 只读简单段落与 `<td>` 表格，XLSX 只有 `read_only=True, data_only=True` 的值；`TableBlock`、`ImageBlock`、`BBox` 在 Office/PDF 侧都缺少完整生产者。
3. **Office 必须结构直读，不能靠渲染再 OCR。** 合并单元格、脚注/尾注、批注、标题层级、幻灯片 notes、隐藏页、Excel 隐藏 sheet/公式/批注都要从 OOXML 或专用结构库取，渲染识别只允许作显式降级并标记 `degraded`。
4. **PDF 第一档换成 `pdf-inspector` 的收益最大且风险最低。** MIT、纯 Rust 预编译 wheel（CPython 3.8 abi3，约 6 MB）、Python 依赖为空；能给出 PDF 分类、逐页 OCR 路由、定位文本、阅读顺序、Markdown、表格检测、tagged structure tree 与 CMap 缺口。它的 Python 表格输出是 Markdown 管道表，**不保留 rowspan/colspan**；复杂表另行交专用 TSR（本轮不引入 Docling/TableFormer）。
5. **Docling 已明确不引入。** 原准入阻塞点是 `docling-slim` 基础依赖包含 `certifi>=2024.7.4`（MPL-2.0），`certifi` 目前只在 `config/license-whitelist.json` 的 `exception`，不在 `default_licenses`；2026-12-19 用户决定不使用 Docling/TableFormer，因此不再作为默认栈或可选插件待办，也不修改 `certifi` 的例外定位。
6. **高 star 不等于可进默认栈。** MinerU（权重 AGPL-3.0、代码附加条款）、Marker/Surya/Chandra（权重 OpenRAIL-M）、PyMuPDF（AGPL-3.0）、LiteParse 的 OCRia-nano 权重（改版 OpenRAIL-M，$2M 门槛与 Competing Service 限制）都不能按「仓库开源」概括处理。
7. **`file-parser-api` 的优势主要是 Office 结构深度，而不是 PDF 引擎质量。** 它的 PDF 主链路直连 MinerU 远端，存在离线不可用与许可/服务耦合；它的 DOCX/PPTX/XLSX 源码覆盖大量结构字段（合并表、notes、批注、公式、图表等），但被 7K–10K 行巨石文件和组织耦合拖累。Pumice 应保持「薄插件 + 结构 IR + 分层路由」，用较小的模块补齐能力，而不是复刻巨石。

---

## 一、候选项目复审

### 1.1 GitHub / PyPI / HF 核验（抓取于 2026-12-19）

| 项目 | 关键核验数据 | 代码/权重许可 | 结论 |
|---|---|---|---|
| **firecrawl/pdf-inspector** | 约 20.4k stars；最近推送 2026-12-10；PyPI 1.27.2；wheel 5.8–6.6 MB（linux x86_64/aarch64、macOS、Windows）；`requires_dist=[]` | MIT | **立即纳入 PDF 快路径** |
| **docling-project/docling** | 约 72.1k stars；最近推送 2026-12-18；PyPI 2.159.1；`docling-slim` 2.159.1 基础依赖含 `certifi>=2024.7.4`、`requests>=2.32.2` | 代码 MIT；layout-heron Apache-2.0；TableFormer CDLA-Permissive-2.0/Apache-2.0 | **不引入（用户 2026-12-19 决定）**；不增加重运行时/模型权重/许可依赖 |
| **baidu/Unlimited-OCR** | 约 33.7k stars；最近推送 2026-12-16；HF 模型卡 `license: mit`；模型权重约 6.69 GB；README 要求 A800-80GB 级 GPU 与本地定制 SGLang wheel | 仓库 MIT，模型卡 MIT | **GPU 长文档可选插件** |
| **yjid/kensaku** | 约 2.15k stars；最近推送 2026-12-15；MIT | MIT | **不做解析依赖，仅参考工程防护** |
| **run-llama/liteparse** | 约 13.8k stars；最近推送 2026-12-18；PyPI 2.26.0；代码 Apache-2.0 | 代码 Apache-2.0；**OCRia-nano 模型为改版 OpenRAIL-M** | **只用 Apache-2.0 代码能力，不带 OCRia 权重** |
| **opendataloader-project/opendataloader-pdf** | 约 30.5k stars；最近推送 2026-12-17；PyPI 2.7.0；Java 11+ | 主代码 Apache-2.0；第三方清单含 MPL/EPL/CDDL | **作对照/可选，不进默认栈** |
| **PaddlePaddle/PaddleOCR** | 约 94.7k stars；最近推送 2026-12-03；Apache-2.0 | 代码 Apache-2.0；官方 PP-OCR/PP-StructureV3 权重多为 Apache-2.0（逐权重核验） | **CPU 中文 OCR/结构可选增强** |
| **RapidAI/RapidOCR** | 约 8.9k stars；最近推送 2026-12-18；PyPI 3.10.1；Apache-2.0 | Apache-2.0；模型源自 PaddleOCR，许可见上游 MODEL_LICENSES | **Tesseract 之后的 CPU OCR 候选，注意 requests/模型下载** |
| **mwilliamson/python-mammoth** | Python 仓约 1.1k stars（JS 仓约 6.4k）；最近推送 2026-12-05；BSD-2-Clause | BSD-2-Clause | **DOCX 语义 HTML 参考/交叉校验** |
| **ssine/pptx2md** | 约 1.3k stars；最近推送 2026-04-21；Apache-2.0 | Apache-2.0 | **PPTX 合并表/notes/阅读顺序参考** |
| **dimastbk/python-calamine / tafia/calamine** | 约 0.5k / 2.5k stars；最近推送 2026-12-18 / 2026-12-07；PyPI 0.11.0（Python >=3.11）；MIT | MIT | **XLSX 快路径与合并区读取首选** |
| **xberg-io/xberg** | 约 9.7k stars；最近推送 2026-12-18；MIT；wheel 50–83 MB，内含大量模型/子组件 | 代码 MIT；权重/子组件需逐项核 | **不作默认依赖，作能力对照** |
| **jsvine/pdfplumber** | 约 11.0k stars；最近推送 2026-11-21；MIT | MIT | **表格几何实验/黄金对照** |
| **camelot-dev/camelot** | 约 3.9k stars；最近推送 2026-12-17；MIT | MIT | **仅 PDF 表格专项/可选** |

### 1.2 不进入默认栈的高 star 项目

| 项目 | 为什么不能进默认栈 |
|---|---|
| **MinerU** | 代码 Apache-2.0+附加条款；已核权重 AGPL-3.0；不能作为默认依赖或任何格式唯一路径（licenses §三） |
| **Marker / Surya / Chandra** | 代码 Apache-2.0，但模型权重为 modified OpenRAIL-M / openrail，带营收门槛、竞业与 Output 条款 |
| **PyMuPDF** | AGPL-3.0；禁止进默认依赖（licenses §一） |
| **OCRia-nano / LiteParse 权重路径** | OCRia 模型 LICENSE 明确：>$2M 营收或融资限制；Competing Service 明确包含 document parsing / OCR / extraction；许可条款同时覆盖 Licensed Code 与 Output；文件原文写“Licensed Code is not open-source software” |
| **opendataloader-pdf** | Java 11+ 与 MPL/EPL/CDDL 第三方混合，和 ADR-009 全 permissive 默认栈不适配 |
| **xberg** | 体积大、内部模型许可难按单一 MIT 概括；默认镜像引入审计成本高 |
| **MarkItDown** | 202k+ stars 但 PDF 表格/结构弱，不能作为文档解析质量基座 |

### 1.3 关键能力差异（相对 Pumice 当前实现）

| 能力 | Pumice 当前 | file-parser-api 基线（源码/基线文档） | 升级目标 |
|---|---|---|---|
| PDF 文本层 | pypdf + pdftotext；仅 `TextBlock` | pypdf 本地探测；主解析直连 MinerU 远端 | `pdf-inspector` 分类 + 阅读顺序 + 定位文本 + Markdown |
| PDF 逐页 OCR 路由 | 仅空页升 `tesseract-pdf` | 依赖远端引擎/本地探测 | 使用 `extract_pages_markdown_bytes` 的 `needs_ocr`/`ocr_reason` 按页升档 |
| PDF 表格 | 无 `TableBlock` 生产者（升级前） | 依赖 MinerU / pypdf 能力，表格深度有限且远端耦合 | `pdf-inspector` 简单表 + 无 Docling 依赖的专用 TSR（后续按基准决定） |
| PDF 坐标/图片 | `BBox`/`ImageBlock` 无生产者（升级前） | 有字符 bbox、outline、annotations、AcroForm、structure 等 | `pdf-inspector` 定位文本；图片/版面证据后续补 |
| DOCX | 段落 + 简单 `<table>`（无 span） | 标题层级、列表编号、`vMerge`/`gridSpan`、嵌套表、图片 OCR、caption、超链接、页眉页脚、脚注尾注、批注、tracked changes、SDT/TOC、textbox、OLE、图表 | 自研 OOXML 结构直读；Docling/mammoth 作为参考/校验 |
| PPTX | `slide.shapes` 文本 + 简单表 | group 递归/坐标变换、阅读顺序、shape bbox、`gridSpan`/`rowSpan`、超链接、图片 OCR、caption、chart、SmartArt、OLE、media、notes、comments、hidden、layout/master | 自研 OOXML 结构直读；`pptx2md`/Docling 参考合并表与 notes |
| XLSX | `openpyxl(read_only=True, data_only=True)` 只读值；**本机 openpyxl 3.1.5 `ReadOnlyWorksheet` 无 `.merged_cells`** | 合并区填充、数字格式、公式、批注、defined names、data validation、条件格式、超链接、图表、透视表、外部链接、隐藏/very hidden sheet、嵌入图片、ZIP bomb 防护与 cap | `calamine` 快路径 + `openpyxl`/raw XML 精细层；合并 span 必须产出 HTML |

**关键判断：** Pumice 当前 PDF 侧缺的是「有结构的快路径 + 复杂页兜底」；Office 侧缺的是「结构字段的完整生产者」。两个问题分开做，不要用一个巨型引擎统一承担。

---

## 二、推荐架构与分层

### 2.1 PDF

```
PDF bytes
  ├─ Tier 0: pdf-inspector（MIT / 零 Python 依赖）
  │     ├─ pdf_type / confidence / pages_needing_ocr
  │     ├─ extract_text_with_positions_bytes → TextBlock(bbox)
  │     ├─ extract_pages_markdown_bytes → Markdown + TableBlock（简单表）
  │     └─ 只有 needs_ocr 为真的页进 Tier 1/2
  ├─ Tier 1: 复杂表/版面专用 TSR（当前不引入；待基准证明必要后单独评估）
  │     ├─ layout / TableCell(rowspan,colspan) → TableBlock.html
  │     ├─ Provenance → BBox
  │     └─ PictureItem → ImageBlock
  ├─ Tier 2: Tesseract（现有，CPU 保底）/ RapidOCR（可选）
  └─ 可选 GPU: PaddleOCR-VL 或 Unlimited-OCR（requires_gpu）
```

- `pdf-inspector` 的 OCR 路径需要外部 PDFium + ONNX Runtime + PP-OCRv6 Small 模型；默认只使用 clean/native 路径，OCR 路由仍交给 Pumice 现有 `tesseract-pdf` 或独立 OCR 插件，避免把外部运行时与模型下载带进默认镜像。若使用 `process_pdf_with_ocr`，必须 `offline=True`、`model_directory` 预置，并在插件元数据声明外呼面。
- `pdf-inspector` 的定位文本坐标为 PDF points、左下原点、y 向上；转换为 Pumice `BBox` 时必须使用每页可见页框（CropBox ∩ MediaBox）做归一化与 y 翻转。旋转页按其 `page_rotations` 处理并标记，不要静默当作普通页。
- `pdf-inspector` 的 Python API 目前只产出 Markdown 表格；Pumice `TableBlock` 主形式是 HTML（ADR-003）。简单表可在 HTML 转换层做确定性转换；**凡需要 rowspan/colspan 的表，不能从 Markdown 反推，必须由后续无 Docling 依赖的 dedicated TSR 生产**。

### 2.2 DOCX

**主路径：自研 OOXML 结构直读（python-docx/lxml 现有依赖即可）**

按 WordprocessingML 结构直接遍历：

- 块级：`w:p`、`w:tbl`、`w:sdt`、`m:oMathPara`、drawing/picture、textbox。
- 段落：样式/标题级别、编号（`numPr`/`abstractNum`）、run 文本、粗斜体/下划线、超链接、bookmark、注释引用。
- 表格：`w:tblGrid`、`gridBefore/gridAfter`、`gridSpan`、`vMerge`、嵌套 `w:tbl`；输出 `TableBlock.html`，保留 `colspan`/`rowspan`，不要用 `cell.text` 拍平。
- 附属：headers/footers、footnotes/endnotes、comments、tracked changes、docProps、OMML 公式。
- 图片：产出 `ImageBlock`（有 `image_id` 时写入，避免输出本地路径，遵循 NFR-SEC-8）。

**辅助：** `python-mammoth`（BSD-2-Clause）可用于语义 HTML 交叉校验/次要降级；Docling msword backend 仅作历史字段覆盖清单参考，不引入依赖。

### 2.3 PPTX

**主路径：自研 OOXML 结构直读（python-pptx + lxml）**

- 递归展开 `GroupShape`，正确合成子形状坐标到 slide 坐标；按 y/x 或阅读顺序排序，而不是只按 shape 声明顺序。
- 表格：读 `a:tbl` 的 `gridSpan`/`rowSpan`，以 merge origin 为准还原 HTML；
- 保留：speaker notes、comments、hidden slide（`show="0"` 标记而非静默丢）、chart 数据表、SmartArt/OLE 文本、图片/媒体、超链接、placeholder/layout/master 文本。
- 输出归一化 `BBox`（slide 尺寸为分母）与 `TextBlock`/`TableBlock`/`ImageBlock`；对未知 shape 明确 warning。

**辅助：** `pptx2md` 的合并表/notes/颜色/阅读顺序实现可作参考或次要 fallback；Docling mspowerpoint backend 仅作历史能力清单对照，不引入依赖。

### 2.4 XLSX

**主路径：`python-calamine` 快路径 + `openpyxl`/raw XML 精细层。**

- `python-calamine`（MIT）负责低内存读取、合并区、sheet 可见性、工作簿属性；`python_calamine` 0.11.0 支持 `merged_cell_ranges` 与 `SheetVisibleEnum`，wheel 覆盖 cp311–cp313 manylinux x86_64/aarch64 与 macOS。
- 合并区用 `merged_cell_ranges` 生成 `rowspan`/`colspan` HTML，避免 `openpyxl` `ReadOnlyWorksheet` 没有 `.merged_cells` 的缺陷。
- 公式、批注、数字格式、defined names、数据验证、条件格式、超链接、图表/透视表等精细属性：优先直接读 ZIP 内 XML（`xl/worksheets/*.xml`、`comments*.xml`、`styles.xml`、`workbook.xml`）并用硬配额防护；需要 openpyxl 时只用受控的非 read-only 路径并保留维度/单元格上限。
- 绝不允许触发 openpyxl 幽灵宽 Cell 洪泛：`NFR-LIM-4`（声明维度 1000 万单元格）与 `NFR-LIM-5`（实际读取 500 万单元格）必须在进入引擎前/读取过程中强制执行。

**不建议**把 XLSX 交给 Docling 做全部单元格语义：Docling 适合结构化表格/版面，但公式、批注、隐藏 sheet、数据验证等 workbook 细粒度更接近原始 OOXML 语义。

---

## 三、接入 Pumice 的约束与任务原则

1. **插件粒度：** 每个插件声明 `license_id`、`dependencies`、`egress`、`requires_gpu`、`exception`（ADR-002/009）。PDF 快路径插件命名 `pdf-inspector`；用户已决定不引入 Docling，因此不建设 `docling-layout` 插件、不修改锁文件或默认栈。
2. **默认栈：** 只有 `default_licenses` 内的代码与权重进默认镜像；新增 `pdf-inspector`（MIT）、`python-calamine`（MIT）可直接走白名单；Docling 不在评估/引入范围内，`certifi`（MPL-2.0）继续只在例外通道。
3. **离线：** `pdf-inspector` clean 路径无模型、无下载；RapidOCR 模型、PaddleOCR/Unlimited-OCR 权重如后续启用，必须预置目录并设置离线开关（`HF_HUB_OFFLINE=1`、`HF_HUB_DISABLE_TELEMETRY=1` 等）；默认栈不依赖模型下载。
4. **逐页降级：** 保持 `route()` 的页级语义——`pdf-inspector` 对 `needs_ocr` 页返回空块，由路由升到 OCR 档；复杂表由 `TableBlock` 生产者直接返回，不通过「空块」伪装。
5. **安全预算：** `pdf-inspector` 只处理 PDF 字节；RapidOCR 等可选插件进入前仍需 ZIP/XML/页数/模型资源预算；Office 结构直读必须防范 ZIP 炸弹、XML 实体、嵌套深度与超大 merged range。
6. **单文件职责：** `office.py` 当前已接近职责混合；拆成 `office_docx.py` / `office_pptx.py` / `office_xlsx.py` 与公共 `office_html.py`（目标每个文件 ≤500 行）。

---

## 四、评价指标与基准

**本轮不做同机质量排序，接入时必须建立基准。** 建议最小指标集：

| 格式 | 指标 |
|---|---|
| PDF | 文本召回、阅读顺序（NID 或等价）、表结构 TEDS、简单表 HTML 还原率、bbox 归一化误差、逐页 `needs_ocr` 路由准确率、扫描页 CER |
| DOCX | 合并单元格 grid 还原率、标题层级准确率、footnote/endnote/comment/超链接召回、嵌套表保留率、char offset UTF-16 一致性 |
| PPTX | slide 阅读顺序、shape 归一化 bbox IoU、合并表 span、notes/comments/隐藏页召回、chart/SmartArt/OLE 召回 |
| XLSX | 合并区 span 正确率、隐藏 sheet 检出率、公式/批注/数字格式召回、超限拒绝行为（NFR-LIM-4/5） |

公开对照可参考 opendataloader-bench、OmniDocBench、ParseBench，但必须用 Pumice 自建真实语料跑同机同版本对比；上游自报分数（pdf-inspector README benchmark 等）只作为线索，不写进承诺值。

## 五、许可证与待裁决项（本轮新增）

| 项 | 事实 | 处理 |
|---|---|---|
| `pdf-inspector` | MIT；wheel 无 Python 依赖；可选 OCR 需外部 PDFium/ONNX Runtime/模型 | 可直接补充白名单组件；默认只走 native 路径 |
| `python-calamine` | MIT；0.11.0；wheel 支持目标平台 | 可补充默认白名单/锁文件；需验证 arm64 镜像 |
| Docling `certifi` | `docling-slim` 基础依赖含 `certifi>=2024.7.4`（MPL-2.0）；`default_licenses` 不含 MPL，`certifi` 目前仅在 `exception` | **用户已决定不引入 Docling**，不再作为待裁决项；`certifi` 保持例外定位 |
| Docling 权重 | layout-heron Apache-2.0；TableFormer CDLA-Permissive-2.0/Apache-2.0 | 不进入 SBOM/默认镜像；仅保留调研记录 |
| LiteParse / OCRia | 代码 Apache-2.0；OCRia 模型为改版 OpenRAIL-M（$2M 营收/融资门槛 + Competing Service + Output 条款） | 默认不引入；仅评估 Apache-2.0 代码能力，不带 OCRia 权重 |
| Unlimited-OCR | 仓库 MIT，模型卡 MIT；约 6.69 GB，GPU 要求高，SGLang 本地 wheel | 仅 `requires_gpu` 可选插件，不进默认镜像 |
| RapidOCR | Apache-2.0；依赖 `requests`（并引入 certifi），默认有模型下载路径 | 预置模型、禁网、依赖白名单审核；作可选插件 |

## 六、来源索引

- GitHub REST：`firecrawl/pdf-inspector`、`docling-project/docling`、`baidu/Unlimited-OCR`、`yjid/kensaku`、`run-llama/liteparse`、`opendataloader-project/opendataloader-pdf`、`PaddlePaddle/PaddleOCR`、`RapidAI/RapidOCR`、`mwilliamson/python-mammoth`、`ssine/pptx2md`、`dimastbk/python-calamine`、`tafia/calamine`、`xberg-io/xberg`、`jsvine/pdfplumber`、`camelot-dev/camelot`（抓取于 2026-12-19）
- PyPI JSON：`pdf-inspector` 1.27.2、`docling`/`docling-slim` 2.159.1、`docling-core` 2.110.0、`python-calamine` 0.11.0、`rapidocr` 3.10.1
- HuggingFace：`llamaindex/OCRia-nano` LICENSE、`baidu/Unlimited-OCR` README/model card
- 源码：`pdf-inspector` `pdf_inspector.pyi` 与 `docs/python.md`；`docling` Office backend；`openpyxl` 本机 3.1.5 行为复现；`python-calamine` API stub/tests
- 关联文档：[01-engines](01-engines.md)、[04-tables-layout](04-tables-layout.md)、[licenses](licenses.md)、[00-index](00-index.md)
