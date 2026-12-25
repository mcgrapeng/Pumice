# 18 · 除 MinerU 外的补齐来源：能力缺口 × 开源候选（2026-12-25）

用途：回答「默认引擎是 MinerU 的前提下，还有哪些开源项目能补齐能力缺口，使 Pumice 全面超越 `file-parser-api`」。
本轮只做调研，不改产品代码。

**取证方式与分级**
- `[已核验·GitHub 2026-12-25]`：`gh api repos/*` 直查 `stargazers_count` / `pushed_at` / `license.spdx_id` / `releases`。
- `[已核验·源码 <repo>:<file>]`：本轮 `git clone --depth 1` 到 `/tmp` 后定点读的原文（读完即删）。
- `[已核验·PyPI/npm/crates]`：包元数据（版本、`license_expression`、`requires_dist`、wheel 体积与平台标签）。
- `[已核验·本机]`：在本机实跑（Pumice 源码、`pdf_inspector` 已装 wheel、`pypdfium2` 渲染冒烟）。
- `[文档声称]`：上游 README/LICENSE 写了但未实跑，或依赖不可达的一手源。
- `[厂商自测]`：利益相关方自跑的数字，**不作为客观结论**。

**本轮不可达（如实标注）**：`huggingface.co` / `hf-mirror.com` / `modelscope.cn` / `arxiv.org` 全部 `curl` 返回 `000`（exit 56）。
因此**所有模型权重许可只能引用仓内 README / LICENSE / MODEL_LICENSE 原文**，HF 模型卡的 `license` 字段一律未核。
GitHub Code Search 在本轮中途触发限流，源码级结论改用 clone 后本地 grep 取得。

---

## 一、结论摘要（10 条）

| # | 结论 | 档 | 关键依据 |
|---|---|---|---|
| 1 | **「全面超越」的主线不是换引擎，而是三笔零/低依赖改造**：pypdfium2 替掉 `pdftoppm`（消 GPL-2.0 例外）、`pdf-inspector` 的结构树/区域/条目类型取数面扩开、`pdf_oxide` 作 PDF 第二实现（补带 span 的表格 HTML + 结构树阅读顺序 + 损坏分级） | 已核验 | 本机实跑 pypdfium2 150 DPI 渲染成功；`pdf_oxide` 的 `to_html_pages` 走 `HtmlOutputConverter` 且 `html.rs:3502-3506` 吐 `colspan`/`rowspan` |
| 2 | **`pdf-inspector` 的 Python wheel 只有 20 个导出函数**；napi 侧独有的 6 个（`extract_math_latex_in_regions`、`extract_tables_in_regions`、`detect_vector_grid_in_region`、`extract_tables_with_structure{,_cells,_auto}`）**Python 拿不到**。公式→LaTeX 与 span 表格在 Python 侧无路 | 已核验·源码 | `src/python.rs` 的 `m.add_function` 全列（20 条）逐条核；`napi/src/lib.rs` 六个函数在 python.rs 中 grep 命中 0 |
| 3 | **`pdf_oxide`（MIT OR Apache-2.0，1,257★，pushed 12-25）是本轮最实的 PDF 增量**：`deny.toml` 明文「no MPL-2.0, no GPL/AGPL/SSPL」且 allow-list 只含 permissive；Rust 核 + 19 语言绑定；PyPI wheel 8.4–26.9 MB、cp311-abi3、含 aarch64 | 已核验 | `deny.toml:13-66`、`pyproject.toml`、`Cargo.lock`（无 MPL/GPL crate） |
| 4 | **`lynxtsr`（Apache-2.0 代码+权重，11.88M 参数，48+36 MB FP32）是表格 span 的最短路**：`TableReader` 只出结构、`Table.assign(words)` 把已有词填进格子 → 正好接 Pumice 现有的词级 bbox；`LYNXTSR_WEIGHTS` 目录 + SHA-256 钉死可完全离线 | 已核验·源码 | `src/lynxtsr/weights.py:10,44-70`、`src/lynxtsr/table.py:205-219`、`NOTICE`（SLANet+ 派生 + PP-OCRv6 未改权重，均 Apache-2.0） |
| 5 | **`myna-ocr`（Apache-2.0，CPU-only，全部模型 <1M 参数）是能力面最全的单点补齐**：版面 10 类 + 阅读顺序、表格 span→HTML、公式→LaTeX、**矢量图表→数据表**、26 文字系统、手写、逐框 regions 提示 | 文档声称（权重许可）+ 已核验（代码/依赖/输出结构） | `README.md` 的 Licence 节、`myna_ocr/export.py:70-101` 的 `page_json` 契约、`pyproject.toml` 运行时依赖 8 项 |
| 6 | **`indra`（datalab-to，2,210★）默认权重是 modified OpenRAIL-M（$5M 营收/融资门槛 + Competing Service）→ 与 Marker/Surya 同类否决**；其 `tiny` 变体权重单独 Apache-2.0（975 KB，仅拉丁印刷体）可作观察项 | 已核验 | `MODEL_LICENSE` 第 2 条 Commercial (a)(b)(c) 原文；`MODEL_CARD.md` 的 License 节写明 tiny 例外 |
| 7 | **OFD 无许可干净的开源方案**：唯一活跃的 `renoyuan/easyofd`（435★）运行时依赖含 `PyMuPDF>=1.23.4`（AGPL-3.0 OR Artifex Commercial） | 已核验·PyPI | `easyofd` 的 `requires_dist` |
| 8 | **印章/签名没有生产可用的开源项**：`seal`/`stamp`/`signature` 三组搜索的全部结果 star ≤9，且多数无 LICENSE；`RapidOCR` 的 `default_models.yaml` 里 seal 命中 0 | 已核验 | GitHub 搜索三组结果；本机 rapidocr 的 `default_models.yaml` grep |
| 9 | **跨页表合并唯一开源实现是 `OCRFlux`（2,534★，Apache-2.0），但已停更 8 个月**（最后 commit 2026-04-14）、3B VLM 需 GPU、权重许可未核 → 不可依赖 | 已核验 | `repos/chatdoc-com/OCRFlux/commits?per_page=1` |
| 10 | **`admission.license_allowed` 不支持括号 SPDX 表达式**：`MIT AND (BSD-2-Clause OR LGPL-2.1-or-later)`（`marisa-trie` 的真实表达式）被判 False，尽管存在 permissive 分支 → 会误拒可合规组件 | 已核验·本机 | 用 `admission.py` 的同款正则实跑 7 个表达式 |

---

## 二、Pumice 现状能力面与缺口（已核验·本机源码）

**能力面**：20 个格式（`formats.py:FORMATS`）、13 个内置插件模块（`registry.py:31-45`）、schema 1.2.0（`ContentOrigin` 11 值）。

| 轴 | 已有 | 缺口（G 编号） |
|---|---|---|
| PDF 文本/坐标 | `pdf-inspector` 定位文本 + 归一化 bbox；`pdf_images.py` 出 `ImageBlock` | G14 旋转页只标记不重排（`_page_rotated`） |
| PDF 表格 | 管道表→HTML（`pdf_blocks.py`，注释明言**不伪造 span**） | **G1 合并单元格 span 缺失** |
| PDF 阅读顺序 | `pdf_inspector.py:344` 按 `(-y, x)` 排序 | **G2 多栏顺序错**（16 号文档实跑证据） |
| PDF 结构 | 无 | **G3 未用 `extract_structure_elements_bytes`**（标题层级只靠字号聚类 `headings.py`） |
| PDF 公式 | 无 | **G4 无公式→LaTeX** |
| PDF 图表 | 无 | **G5 图表只作为图片丢出** |
| PDF 注释/表单/书签 | 无（`pdf-inspector` 的 `item_type` 有 `Link`/`FormField`/`Image`，Pumice 未读） | **G11 无注释/AcroForm/书签产出** |
| OCR | tesseract（`chi_sim+eng`）+ rapidocr（exception） | **G6 无印章**、**G7 无手写**、**G8 CJK 精度依赖 exception 通道** |
| 跨页 | 无 | **G9 无跨页表/段合并** |
| Office DOCX | gridSpan/vMerge/footnotes/endnotes/comments/header/footer/sdt/hyperlink/图片 | **G10 无 `w:ins`/`w:del` 修订（只跳过 `delText`）、无 `txbxContent` 文本框、OMML 只取文本不转 LaTeX** |
| Office PPTX | group 坐标变换/阅读顺序/合并格/notes/comments/hidden/chart/SmartArt-OLE 文本 | **G10 无 `p:timing` 动画** |
| Office XLSX | calamine 合并区/defined names/formulas/hyperlinks/validations/charts/pivot 计数 | 无（已领先） |
| 损坏/加密 | `pdf_open.py` 区分口令/权限加密；`quality.py` 四分类 | **G12 无「部件级损坏分级」**（Office 侧只有 corrupt/unsupported 二元） |
| OFD | 无（`rg -i ofd src/` 命中 0） | **G13 无 OFD** |
| 批量/增量 | `queue.py` lease(batch) + `Idempotency-Key` + sha256 幂等键 + `batch-reparse` | **G15 无内容级增量（无逐页 hash 缓存）** |

---

## 三、候选总表

`stars`/`pushed`/`release`/`代码许可` 为 `[已核验·GitHub 2026-12-25]`；`权重许可` 除注明外为 `[文档声称]`（HF 不可达）。

| 项目 | stars | pushed | 最新 release | 代码许可 | 权重许可（出处） | 格式 | bbox+顺序+表格HTML | 离线 | GPU | 成熟度 | 典型失败模式 | 结论 |
|---|---:|---|---|---|---|---|---|---|---|---|---|
| firecrawl/pdf-inspector | 20,480 | 12-10 | v1.27.0（PyPI 1.27.2） | MIT | 无（OCR 路径用 PP-OCRv6 Small，oar-ocr v0.7.0，Apache-2.0） | PDF | bbox✓ 顺序△ HTML✗（Markdown 管道表） | ✓（`offline=True`+`model_directory`） | 否 | 20k★，292 issue | Python 侧缺 6 个函数；`furniture` 剥离无 Python 入口 | **采用**（默认栈，已落地） |
| yfedoseev/pdf_oxide | 1,257 | 12-25 | v0.3.81 | MIT OR Apache-2.0 | 无（OCR 需外部 PP-OCR ONNX，SHA-256 钉死） | PDF | bbox✓ 顺序✓（`structure`/`column_aware`）HTML✓（含 span） | ✓（wheel 自带） | 否 | 40 贡献者，292 issue | 加密 PDF 直接 `EncryptedPdf`；OCR 模型许可未核 | **可选插件→建议升为默认栈第二实现** |
| yfedoseev/office_oxide | 187 | 12-23 | PyPI 0.1.17 | MIT OR Apache-2.0 | 无 | DOCX/XLSX/PPTX/**DOC/XLS/PPT** | 无 bbox；IR 有 col/row_span | ✓ | 否 | 32 fork | 注释只在 IR 里以 `Comment (Author)` 文本出现，无锚点 | **可选插件**（legacy Office 结构直读） |
| extend-hq/office-kit（extend-pages 0.6.7 / extend-slides 0.6.4） | 62 | 12-22 | 无 release | MIT AND Apache-2.0 AND OFL-1.1 | 无 | DOCX/**DOC**/ODT、PPTX/ODP | 无 bbox；**UTF-16 源偏移 + 修订 + 批注锚点** | ✓ | 否 | 1 贡献者，建仓 12-22 | 建仓 3 天，无 release；`parse_bundle` 契约未版本化 | **可选插件**（补 G10 修订/锚点） |
| torvexlabs/lynxtsr | 10 | 12-24 | v0.2.0 | Apache-2.0 | **Apache-2.0**（`NOTICE`：SLANet+ 派生 + PP-OCRv6 未改权重） | 表格图片 | 单元格 bbox✓；`to_html` 带 span | ✓（`LYNXTSR_WEIGHTS` + SHA-256） | 可选 | 1 贡献者；已被 MinerU 4.5 / camelot 2.3 / RapidDoc / docTR 采用 | 列线错位（PubTabNet 1.0%）；单图单表；>2,560 格不合并；乌尔都语最弱（74.36） | **可选插件**（TSR 首选） |
| BevinV/myna-ocr | 64 | 12-24 | v1.1.0 | Apache-2.0 | Apache-2.0（README「Code and weights」，HF 未核） | PDF/图片 | 三口径 bbox（px/norm/pt）✓ 顺序✓ 表格 HTML✓ | ✓（`Converter("models/")` 本地目录） | 否 | 1 贡献者，建仓 12-18 | 权重体积未核；`python-bidi`(LGPL-3.0) 是死依赖；部分训练器不可复现 | **可选插件**（CPU 全能力档） |
| datalab-to/indra | 2,210 | 12-23 | v1.3.1 | Apache-2.0 | **modified OpenRAIL-M**（$5M + Competing Service）；`tiny` 变体 Apache-2.0 | PDF/图片 | bbox✓ 顺序✓ 表格✓ | ✓ | 否 | 2.2k★，建仓 10-13 | 默认权重不可商用；tiny 无数学/手写/非拉丁 | **否决**（默认权重）/ 观察（tiny） |
| Pleias/pleias-ocr | 16 | 12-18 | 无 release | MIT（`omr_runtime`/`musicxml2abc` 为 Apache-2.0） | MIT（README，HF 未核） | 图片行/页 | 无版面（行级识别器 + 路由） | ✓（本地 onnx 目录） | 可选 | 建仓 12-15，无 PyPI 包 | 只读图（无 PDF 文本层）；需 `pip install git+` | **仅借鉴**（历史手写/乐谱/古文字） |
| GreatV/oar-ocr | 240 | 12-24 | crate 0.12.0 | Apache-2.0 | PP-OCRv6 等 Apache-2.0；**OCRia-nano-1 权重受限**（不入 registry） | 图片 | bbox✓ | ✓ | 可选 | 46 万次 crate 下载 | Rust only；`pdf-inspector` 已内嵌其 OCR 栈 | **仅借鉴** |
| xberg-io/xberg | 9,739 | 12-25 | PyPI 1.5.5 | MIT | 第三方含 **MPL-2.0**（libwpd/librevenge）+ GPL-3.0-with-GCC-exception | 116 格式 | bbox✓ 顺序✓ 表格✓ | 部分（模型需下载） | 否 | 9.7k★ | 闭包 MPL-2.0；wheel 0.7–87 MB；模型许可逐个未核 | **否决**（闭包 MPL-2.0） |
| chatdoc-com/OCRFlux | 2,534 | **2026-04-14** | 无 release | Apache-2.0 | 3B VLM，未核 | PDF/图片 | 无 bbox；跨页合并✓ | 需 GPU | **是** | 停更 8 个月 | 权重许可未核；3B 需 ≥8 GB 显存 | **否决**（停更 + GPU + 权重未核） |
| lumina-ai-inc/chunkr | 4,160 | 2026-09-09 | — | **AGPL-3.0** | — | PDF/PPT/DOC/图 | — | — | — | 4.1k★ | AGPL | **否决**（AGPL） |
| docling-project/docling | 72,416 | 12-24 | docling-slim 2.159.2 | MIT | CDLA-Permissive-2.0 / Apache-2.0 | 全格式 | 全部✓ | ✓ | 可选 | 72k★ | `docling-slim` 基础依赖含 `certifi`（MPL-2.0）+ `requests` | **否决**（已裁决，见 §六-1） |
| opendatalab/MinerU | 85,674 | 12-24 | mineru-4.5.1 | `LicenseRef-MinerU-Open-Source-License`（Apache-2.0 + 3 条款） | 4.5 小模型包未核；2.5 代 AGPL-3.0（仓内记录） | PDF/图/Office/ODF/RTF/EPUB/OFD/HTML/MHTML/CSV | 全部✓ | ✓（`MINERU_MODEL_SOURCE=local`） | Basic 可 CPU | 85k★ | 4.1 起主 API Server 无 `/file_parse`；CLI 更新检查默认 auto | **采用**（仅 HTTP，不打包） |
| PaddlePaddle/PaddleOCR | 94,950 | 12-03 | v3.8.0 | Apache-2.0 | PP-OCRv6 Apache-2.0（RapidOCR `MODEL_LICENSES.md` 交叉印证） | PDF/图 | 全部✓ | ✓（`BUILD_FOR_OFFLINE`） | 可选 | 95k★ | 闭包非 permissive | **可选插件**（客户自备服务） |
| RapidAI/RapidOCR | 8,913 | 12-24 | 3.10.1 | Apache-2.0 | **全部注册模型 Apache-2.0**（`python/MODEL_LICENSES.md` 原文） | 图/PDF | bbox✓，无版面 | ✓（`model_path` 显式） | 否 | 8.9k★ | 闭包含 MPL-2.0/LGPL/GPL-3.0-with-GCC-exception；**无 seal 模型** | **采用**（exception，已落地） |
| RapidAI/RapidDoc | 308 | 12-23 | 0.9.13 | Apache-2.0 | 含 lynxtsr + PP-OCRv4 seal（`licenses/PADDLE-SEAL.txt` Apache-2.0） | PDF | 全部✓ | 部分（`RAPID_MODELS_DIR`） | 可选 | 308★ | 依赖含 `requests`/`robust-downloader`/`openai`/`pdftext` | **仅借鉴**（印章裁剪+校正算法参考） |
| camelot-dev/camelot | 3,866 | 12-24 | 2.3.0 | MIT | `lynxtsr` extra | PDF | 表格专项 | ✓ | 否 | 3.9k★ | 依赖 pandas/matplotlib/playa-pdf | **可选插件**（PDF 表格专项对照） |
| ispras/dedoc | 742 | 12-03 | 2.8 | Apache-2.0 | — | 多格式 | — | ✗ | — | 742★，停更 | `opencv-python<4.6`/`pytesseract`/`pdf2image`/`huggingface-hub` 重闭包 | **否决**（闭包 + 停更） |
| microsoft/markitdown | 204,286 | 12-14 | 0.1.10 | MIT | — | 多格式 | 弱 | — | — | 204k★ | 基础依赖含 `certifi`（MPL-2.0）；PDF 结构弱 | **否决** |
| pymupdf/pymupdf4llm | 2,326 | 12-22 | 2.3 | **AGPL-3.0** | — | PDF | 全部✓ | ✓ | 否 | 2.3k★ | AGPL；PyPI 2.3 的 `license` 字段自述「Dual Licensed - GNU AFFERO GPL 3.0 or Artifex Commercial」 | **否决**（AGPL，见 §六-2） |
| mindee/doctr | 6,478 | 12-23 | 1.2.0 | Apache-2.0 | — | 图/PDF | 全部✓ | 部分 | 可选 | 6.5k★ | 强依赖 `torch>=2.11` + `opencv-python`（非 headless） | **否决**（torch 硬依赖） |
| datalab-to/{marker,surya,chandra} | 41,340/21,693/12,905 | 12-23 | v2.2.1/0.24.1/v0.3.0 | Apache-2.0 | **modified OpenRAIL-M** | — | — | — | — | — | $5M 门槛 + Output 传染 | **否决** |
| opendatalab/{PDF-Extract-Kit,DocLayout-YOLO} | 10,085/2,336 | 2025-01-03/10-21 | — | **AGPL-3.0** | AGPL-3.0 | — | — | — | — | — | AGPL | **否决** |
| renoyuan/easyofd | 435 | 2026-06-11 | 20260427 | Apache-2.0 | — | OFD | — | — | — | 435★ | 运行时依赖 `PyMuPDF>=1.23.4`（AGPL） | **否决**（AGPL 闭包） |

---

## 四、能力缺口 × 候选矩阵

`●` = 直接补齐；`○` = 部分/需二次加工；`—` = 不覆盖。

| 缺口 | pdf-inspector（扩取数面） | pdf_oxide | lynxtsr | myna-ocr | office_oxide | extend-pages/slides | MinerU 4.5（HTTP） | 无解 |
|---|---|---|---|---|---|---|---|---|
| G1 PDF 表格 span | —（Python 无入口） | ●（`to_html_pages`） | ●（`TableReader`+`assign`） | ●（TabNet→HTML） | — | — | ●（UNet/LynxTSR 自动选） | |
| G2 阅读顺序 | ○（结构树 role 可作证据） | ●（`extract_spans(reading_order="structure")`） | — | ●（WordGraph） | — | — | ● | |
| G3 标题层级/结构树 | ●（`extract_structure_elements_bytes`） | ●（`structure_tree`） | — | ●（10 类标签） | — | ●（headingLevel） | ● | |
| G4 公式→LaTeX | —（Python 无入口） | — | — | ●（GlyphTree，文本层+扫描） | — | — | ●（PP-FormulaNet Plus-M Lite） | |
| G5 图表→数据 | — | ○（`extract_paths` 矢量图元） | — | ●（`vchart.py`，无权重） | — | ○（`includeCharts`） | ○ | |
| G6 印章/签名 | — | — | — | — | — | — | ●（PP-OCRv4 seal） | **无干净开源项** |
| G7 手写 | — | — | — | ●（`text_type="handwritten"`） | — | — | ○ | |
| G8 CJK/多语言 OCR | ●（`process_pdf_with_ocr*`，PP-OCRv6 Small 31 MB） | ○（外部 ONNX） | ○（LynxOCR=PP-OCRv6） | ●（26 文字系统） | — | — | ● | |
| G9 跨页表合并 | — | — | — | — | — | — | ○（`continues_prev`） | **仅 OCRFlux（停更）** |
| G10 Office 修订/文本框/OMML/动画 | — | — | — | — | ○（`w:ins` 透明包装、`w:del` 排除） | ●（`includeRevisions` + `revisionInlines` + UTF-16 偏移） | — | 动画无解 |
| G11 PDF 注释/表单/书签 | ●（`item_type` = Link/FormField/Image） | ●（`get_annotations`/`get_form_fields`） | — | — | — | — | ○ | |
| G12 损坏分级 | ○（`cmap_gaps`/`has_encoding_issues`） | ●（`structured_warnings`） | — | — | ●（`damage()` 三分类） | — | — | |
| G13 OFD | — | — | — | — | — | — | ●（4.5 支持 OFD） | **无干净开源项** |
| G14 坐标/旋转 | ●（`page_rotations`） | ●（`page_bbox` 旋转解算） | — | ●（三口径） | — | — | ● | |
| G15 批量/增量 | — | — | — | — | — | — | — | **自建** |

---

## 五、逐项证据（重点候选）

### 5.1 pdf-inspector：Python 侧的硬边界（已核验·源码 + 本机）

`src/python.rs` 的 `m.add_function` 共 **20** 条，逐一为：`process_pdf{,_bytes}`、`process_pdf_with_ocr{,_bytes}`、`detect_pdf{,_bytes}`、`classify_pdf{,_bytes}`、`extract_text{,_bytes}`、`extract_text_with_positions{,_bytes}`、`extract_text_with_positions_and_rotations{,_bytes}`、`extract_structure_elements{,_bytes}`、`extract_text_in_regions{,_bytes}`、`extract_pages_markdown{,_bytes}`。
以下 6 个函数在 `napi/src/lib.rs` 有实现、在 `python.rs` 中 grep 命中 **0**：

| 函数 | 能力 | Python 可得 |
|---|---|---|
| `extract_math_latex_in_regions` | 区域公式→一行 LaTeX（含 `MathGate` 五态） | ✗ |
| `extract_tables_in_regions` | 区域表格 | ✗ |
| `detect_vector_grid_in_region` | 矢量网格检测 | ✗ |
| `extract_tables_with_structure` | 外部 TSR token + cell bbox → Markdown 表 | ✗ |
| `extract_tables_with_structure_cells` | 同上，返回 `{row,col,rowspan,colspan,isHeader,text,pagePtBbox}` | ✗ |
| `extract_tables_with_structure_auto` | 带 `fallbackReason` 的自动回退 | ✗ |

补充三条本轮新核事实：
- `src/markdown/furniture.rs`（短文档页眉页脚剥离）在 `python.rs`/`lib.rs` 均无导出 → **Python 侧拿不到页眉页脚判定**。
- OCR 路径可完全离线：`process_pdf_with_ocr_bytes(..., offline=True, model_directory=...)`；模型清单 `src/vision/models.rs:63-83` 钉死三个文件（`pp-ocrv6_small_det.onnx` 9,880,512 B / `pp-ocrv6_small_rec.onnx` 21,159,378 B / `ppocrv6_dict.txt` 74,947 B，SHA-256 齐备，源 `GreatV/oar-ocr` v0.7.0 release）；运行时需 `PDFIUM_LIB_PATH` + `ORT_DYLIB_PATH` 两个动态库（`docs/ocr-runtime.md`）。本机已装 wheel 的 `.so` 里能 grep 到这些字符串与 `ORT_DYLIB_PATH`，说明该路径在 wheel 内。
- `TextItem` 的 `item_type` 覆盖 `Text`/`Image`/`Link(url)`/`FormField`（`src/extractor/links.rs:135,480`；`src/types.rs:545`），但 `item_type` 在 `.pyi` 里**无取值文档**——要用必须先做一次本地枚举实测。

### 5.2 pdf_oxide：为什么它是本轮最实的 PDF 增量（已核验·源码）

- **许可面**：`deny.toml:13-66` 明文「Locked decision (v0.3.35 plan, PLAN-1): no MPL-2.0, no GPL/AGPL/SSPL」，allow-list 仅 `MIT/Apache-2.0/Unicode-3.0/Zlib/BSD-2/BSD-3/ISC/CC0-1.0/BSL-1.0/Apache-2.0 WITH LLVM-exception/NCSA/CDLA-Permissive-2.0/OpenSSL`；`Cargo.lock` 内无 MPL/GPL crate（`unicode-bidi` 在锁内，许可在 allow-list 覆盖范围内）。代码 `MIT OR Apache-2.0`，另有 `TRADEMARKS.md`/`FORKS.md`（不得把衍生品命名为 PDFOxide）。
- **表格 span**：`document.rs:48826 to_html_unfolded` → `HtmlOutputConverter.convert_with_tables` → `src/pipeline/converters/html.rs:3502-3506` 吐 `colspan`/`rowspan`；`src/structure/table_extractor.rs:84-106` 的 `TableCell{text,spans,colspan,rowspan,mcids,bbox,is_header}`；tagged 表额外带 `/ID`/`/Scope`/`/Headers`（ISO 32000-1 Table 349）。空间检测器也产 span（`spatial_table_detector.rs:4786,4817`）。
- **阅读顺序**：`python.rs:3180-3195` 的 `extract_spans(page, region, reading_order)` 支持 `top_to_bottom`/`column_aware`/`structure`/`content_stream`；`markdown.rs:771-784` 在有 MCID 时按结构树重排，否则回落图算法。
- **Python 读侧表格 API 的坑**：`extract_tables(page)` 返回的 dict 只有 `col_count/row_count/bbox/has_header/rows[].is_header/cells[].text/cells[].bbox`——**不含 span**。要 span 必须走 `to_html`/`to_html_pages` 再解析 HTML。
- **损坏与加密**：`structured_warnings()`（`python.rs:3703`）、`get_form_fields()`（`:3719`）、`get_annotations(page)`（`:3318`）；`document.rs:6568 require_authenticated` 对加密 PDF 抛 `EncryptedPdf`。
- **体积**：`pdf_oxide-0.3.80-cp311-abi3-*` wheel 8.4–26.9 MB，覆盖 manylinux_2_17/2_28 x86_64+aarch64、musllinux、macOS、win_amd64；`requires_dist` 仅 `onnxruntime>=1.20.1; extra=="ocr"`。
- **Office 转换**：`src/converters/office/mod.rs` 走 `office_oxide` IR（feature `office`，默认开），是**渲染成 PDF** 而非结构直读——Pumice 的 Office 主路径不该用它。

### 5.3 lynxtsr：接 Pumice 现有词级 bbox 的最短路（已核验·源码）

- `src/lynxtsr/table.py:21-31` 的 `Cell{row,col,row_span,col_span,box}`；`Table.cells` 保证「网格每格恰属一格」；`Table.assign(words)`（`:205-219`）把 `(text, (x0,y0,x1,y1))` 按中心点落格 → **Pumice 的 `extract_text_with_positions_bytes` 词框可直接喂进去**，不必跑 LynxOCR。
- `src/lynxtsr/weights.py`：`ENV="LYNXTSR_WEIGHTS"`；目录给定则**不 import `huggingface_hub`**（`:64-68`），且每个文件强制 SHA-256 比对（`:36-41` 全部 15 个哈希）。
- 依赖：`numpy/opencv-python-headless/huggingface_hub` + `onnxruntime>=1.22`（`[cpu]` extra）；wheel 是 `py3-none-any`（源码 ~0 MB，权重另取）。
- 许可：`LICENSE` = Apache-2.0；`NOTICE` 逐条列 SLANet+（PaddleOCR，Apache-2.0）派生与 PP-OCRv6 未改权重；README「The code and the weights are released under the Apache License 2.0」。
- 已被上游采用（README 声称，本轮部分交叉核验）：MinerU 4.5（`mineru/model/table/rec/lynxtsr/` 存在，registry 列 `Table/LynxTSR/eyes_splitter.onnx`+`head.onnx`）、camelot 2.3（PyPI `lynxtsr[cpu]>=0.2; extra=="lynxtsr"`）、RapidDoc（`licenses/` 与 `pyproject` package-data 含 lynxtsr）、docTR（README 的 TSR 段落列 LynxTSR）。
- 门槛风险：1 贡献者、0 issue、0 fork、建仓 2026-12-08。

### 5.4 myna-ocr：能力面最全，但三处必须先解决（已核验·源码 + 文档声称）

- 输出契约（`myna_ocr/export.py:70-101` 的 `page_json`）：`blocks[{id,order,label,box,lines,text,html}]`（**按阅读顺序**）+ `lines[{id,block,box,text,conf,direction,source,words}]`；每个 box 同时给 `px`/`norm`(0..1)/`pt`；`source` 区分 `"text"`（文本层）与 `"ocr"`。标签集（`ordernet.py:19`）= `text/heading/list/caption/footnote/equation/code/table/form/figure`。
- 图表：`myna_ocr/vchart.py` 头部注释「de-render vector charts in born-digital PDF pages into data tables. **No weights**」——这是本轮找到的唯一「无权重图表→数据」实现。
- 运行时依赖 8 项：`numpy/onnxruntime/opencv-python-headless>=4.8,<5/pypdfium2>=4.30,<5/python-bidi/threadpoolctl/marisa-trie/Pillow`；**无 `requests`/`httpx`/`huggingface_hub`**（后者只在 `train` extra）。全仓 egress grep 只命中 `detector/`、`recdata/`、`tools/` 的训练数据抓取脚本。
- **三个必须先解决的问题**：
  1. **`python-bidi` 是 LGPL-3.0**（`MeirKriheli/python-bidi` SPDX `LGPL-3.0`），且它在 `myna_ocr/labels.py` 的两处 import（`:66 to_classes`、`:121 from_classes`）**都只在训练标签路径**；运行时识别走 `from_classes_aligned`（不 import bidi）→ 该依赖对运行时是死的，但仍在 `dependencies` 里，会把 LGPL-3.0 拖进闭包。
  2. **`marisa-trie` 的 SPDX 是 `MIT AND (BSD-2-Clause OR LGPL-2.1-or-later)`**，Pumice 的 `license_allowed` 因不支持括号判 False（见 §一-10）。
  3. **`pypdfium2>=4.30,<5` 与 Pumice 锁文件的 `pypdfium2==5.11.0` 冲突**（`pdfplumber 0.11.10` 要求 `>=5.9.0`）→ 同进程不可共存，只能子进程隔离。
- 权重许可为 README 声明（`## Licence: Code and weights are released under the Apache License 2.0`），HF `greasebird/myna-ocr` 未核；`NOTICE` 列训练数据来源（FinePDFs ODC-By 1.0、DocLayNet CDLA-Permissive-1.0、PubTables-1M CDLA-Permissive-2.0 等）。

### 5.5 office_oxide / office-kit：legacy Office 与修订（已核验·源码）

- **office_oxide**（`MIT OR Apache-2.0`，PyPI 0.1.17，wheel 1.3–2.9 MB，cp310-abi3 含 aarch64/musllinux）：`DocumentFormat` 覆盖 `Docx/Xlsx/Pptx/Doc/Xls/Ppt`；`src/ir.rs:914-942` 的 `Element` 有 `Heading/Paragraph/Table/List/Image/TextBox/PageBreak/Footnote/Endnote/CodeBlock/Shape`；`TableCell{col_span,row_span,...}`（`:1642-1662`）；`src/limits.rs` 八项硬上限（部件 512 MiB、包 2 GiB、条目 10 万、膨胀比 1000、嵌入深度 3、文本预算 256 MiB、内存 1 GiB）；`Document.damage()`（`lib.rs:598`）返回 `DamageKind{UnreadablePart,Truncated,Recovered}`——**这正好对上 Pumice `Diagnostics` 缺的生产者**。缺：无 bbox；批注只在 IR 里以 `Comment (Author)` 文本出现，无锚点；`to_ir()` 的 `NoteBody` 未 derive serde（`docx/mod.rs:187`），走 JSON IR 时注释可能丢失——**需实测**。
- **office-kit / extend-pages**（`MIT AND Apache-2.0 AND OFL-1.1`，过白名单）：`docs/structured-export.md` 明确 `parse_document_bundle` 支持 **DOCX 与 legacy DOC**、返回 comments、可选 `includeRevisions`/`includeCharts`/`includeWords`；`revision_inlines` 给出 `unchanged`/`insertion`/`deletion` 三态且「Removed text is anchored at an empty current-text range」；块 ID 稳定、**UTF-16 源偏移**（与 Pumice `char_basis="utf16"` 同口径）；`extend-pages 0.6.7` wheel 4.3–9.6 MB、`extend-slides 0.6.4` 4.0–7.4 MB，均 cp310-abi3 含 aarch64。风险：建仓 2026-12-22、1 贡献者、无 release。

### 5.6 印章 / OFD / 跨页：三个「无解或近乎无解」（已核验）

- **印章**：GitHub 搜索 `seal detection ocr` / `stamp detection document` / `signature detection pdf` 三组，命中项 star 全部 ≤9 且多数无 LICENSE。可用的只有 PP-OCRv4 seal 检测器（`GreatV/oar-ocr` 的 `pp-ocrv4_mobile_seal_det.onnx` 4.6 MiB / server 108.2 MiB；MinerU 4.5 的 `OCR/paddleocr/seal_PP-OCRv4_det_infer.*`；RapidDoc 的 `licenses/PADDLE-SEAL.txt` 记 Apache-2.0）。**RapidOCR 的 `default_models.yaml` 里 seal 命中 0** → Pumice 现有 `rapidocr` 插件拿不到印章。
- **OFD**：`renoyuan/easyofd`（435★，Apache-2.0）`requires_dist` 含 `PyMuPDF>=1.23.4`（AGPL）→ 否决。其余 OFD 项目 star ≤205 且多为无 LICENSE 或 LGPL-2.1。**唯一干净的 OFD 路径是 MinerU 4.5（HTTP 外部服务）**。
- **跨页表/段合并**：`chatdoc-com/OCRFlux`（2,534★，Apache-2.0）自述「to our best this is the first to support this feature in all the open sourced project」，但最后 commit 2026-04-14、3B VLM 需 GPU、权重许可未核。MinerU 的 `docvortex.schema` 2.0 有 `continues_prev`（仅 `text/ref_text/list/table`）可作部分替代。

---

## 六、与 13 号调研的冲突：逐条新证据与取舍

| # | 13 号结论 | 本轮新证据 | 取舍 |
|---|---|---|---|
| 1 | **Docling 不引入**（`11-capability-upgrade-recheck.md:9` 用户决定；理由 `docling-slim` 含 `certifi` MPL-2.0） | 本轮复核 `docling-slim 2.159.2` 基础依赖仍含 `certifi>=2024.7.4` + `requests>=2.32.2`；`docling-core 2.110.0` 单独看也含 `requests<3.0.0,>=2.34.2` → `certifi` 仍在闭包。**结论不变** | **维持否决**。若要引入，合规路径只有两条：① 走 HTTP 外部服务（`external_services` 段登记，`egress=()` 指向客户内网，Pumice 侧只依赖 httpx）——代价：客户须自建 docling-serve，且 docling-serve 自身带 certifi，义务落在客户侧；② 只取 `docling-core` 的**数据结构定义**作参考实现（不 import）——代价：需自写等价 IR，且其 `extra="allow"` 命名空间与 Pumice 主动丢弃 extras 的策略冲突（02 号文档已记）。**默认栈不动**。 |
| 2 | **PyMuPDF AGPL 禁入** | 本轮复核 PyPI `pymupdf 2.3` 的 `license` 字段自述「Dual Licensed - GNU AFFERO GPL 3.0 or Artifex Commercial」，`requires_dist` 含 `pymupdf_layout==2.3`+`pymupdf4llm==2.3`+`onnxruntime`；wheel 63–89.7 MB | **维持否决**。但本轮找到两条**实测过的 permissive 替代**：`pdf_oxide`（MIT OR Apache-2.0，deny.toml 禁 MPL/GPL）与 `pypdfium2`（已在锁文件与白名单，本机 150 DPI 渲染冒烟通过）。若客户坚持要 PyMuPDF 的能力，唯一合规路径是**独立子进程 + 文件/stdio 通信**（AGPL §13 的触发条件是「修改后通过网络提供服务」与「构成衍生作品」，未修改的独立进程不构成链接）——代价：需自建进程池与超时/内存隔离（`process.py` 已有 `run`/`CommandTimeout` 可复用），且 Artifex 商业许可的采购责任在客户。 |
| 3 | **默认栈定为 `pdf-inspector`** | 维持，但补三条 13 号未记的边界：① Python wheel 只有 20 个导出，napi 独有 6 个（公式/区域表格/矢量网格/TSR 三态）Python 拿不到；② `furniture` 剥离无 Python 入口；③ OCR 路径可 `offline=True`+`model_directory` 完全离线（PP-OCRv6 Small 31 MB，SHA-256 钉死），只需 `PDFIUM_LIB_PATH`+`ORT_DYLIB_PATH` | **维持采用 + 扩取数面**。新增判断：`pdf-inspector` 的 OCR 路径可以取代 `rapidocr` 的 exception 通道（同样 PP-OCRv6、同样 Apache-2.0 权重、且无需 poppler），但需要 PDFium + ORT 两个动态库进镜像——**这是「少一个 exception 条目」与「多两个系统库」的取舍，需 ADR 裁决**。 |
| 4 | **`hayro` 可选插件替代 `pdftoppm`（待核绑定形态）** | 已核：`LaurenzV/hayro` 仓内**无 python 目录**、PyPI 无 `hayro`/`hayro-python` 包、release 只有 crate（`hayro-v0.10.0` 等）、crates.io 下载 957 万但无 Python 绑定 | **改判：不做 hayro**。改用**已在锁文件与白名单的 `pypdfium2`**（本机实跑 `page.render(scale=150/72).to_pil()` → 1754×1241 RGB，非白像素 1382，正常）。收益：`ocr.py:59` 与 `rapidocr.py:220` 的 `pdftoppm` 硬依赖消失，`config/license-whitelist.json` 的 `pdftotext`（GPL-2.0-only）例外条目可缩小到只剩 `pdftotext` 插件本身。 |
| 5 | **MinerU 4.x 协议错配（建议 2–3 天改协议）** | 4.5 新事实：`mineru-kit file-parse-server` 的 `POST /v1/file_parse` 字段为 `file`(必)/`tier`(`flash/basic/standard/advanced`)/`ocr_mode`(`auto/txt/ocr`)/`page_range`/`output_formats`（**重复表单字段**，非 JSON 或逗号串）/`wait_timeout`(0–3600)/`request_id`；同步成功返回**原始附件字节**（zip/docx/html），等待超时返回 202 + `Location`+`Retry-After: 2`；`include_model_output` 已移除（传了 400）。4.5.0 起 Basic 档按表线与文字布局在 UNet 与 LynxTSR 间自动选；4.5.1 修标题片段合并、页下半误判为正文的脚注、OCR 模式下 VLM 表结构保留；模型包 ONNX 433 MB / Torch 412 MB；seal 用 PP-OCRv4 mobile；PyPI 4.5.1 的 61 项 deps 已无 pymupdf/doclayout_yolo/ultralytics | **维持「改协议」判断，工作量估计不变**。新增可利用项：4.5 的 OFD 支持是 Pumice 唯一干净的 OFD 路径（走 HTTP）；4.5 的 seal 检测可作印章能力的第一来源（但要走外部服务）。 |
| 6 | 13 号把 `datalab-to/indra` 记为「仅借鉴」 | 本轮核到 `MODEL_LICENSE` 第 2 条 Commercial (a)(b)(c) 原文（$5M 营收 / $5M 融资 / Competing Service），与 Marker/Surya 同型；`MODEL_CARD.md` 写明 `tiny` 变体权重 Apache-2.0 | **改判：默认权重否决**（与 Marker/Surya 同类理由），`tiny`（975 KB，仅拉丁印刷体，无数学/手写/非拉丁）列为观察项。 |

---

## 七、对 Pumice 的可开工建议（任务粒度）

按「投入产出」排序。**T1–T3 零新依赖**，T4–T5 各新增 1 个 permissive 依赖。

| ID | 任务 | 依赖变化 | 许可代价 | 预计体积 | 运维负担 | 关闭的缺口 |
|---|---|---|---|---|---|---|
| **T1** | 用 `pypdfium2` 替换 `ocr.py:59` / `rapidocr.py:220` 的 `pdftoppm`（本机已冒烟通过） | 无（已在锁文件） | 无（`BSD-3-Clause AND Apache-2.0 AND CC-BY-4.0` 已登记） | 0 | 减一个 apt 包；`pdftotext` 例外条目缩小 | 消 GPL-2.0 例外 |
| **T2** | `pdf_inspector.py` 扩取数面：`extract_structure_elements_bytes`（role→标题层级/表格证据）+ `extract_text_in_regions_bytes`（区域级 OCR 判定） | 无 | 无 | 0 | 0 | G3 |
| **T3** | 读 `TextItem.item_type`（`Link`/`FormField`/`Image`）产出注释/表单/图片块；先做本地枚举实测（`.pyi` 无取值文档） | 无 | 无 | 0 | 0 | G11 |
| **T4** | 新增 `pdf-oxide` 插件作 PDF 第二实现：`to_html_pages` 取带 span 的表 HTML、`extract_spans(reading_order="structure")` 取顺序、`structured_warnings` 补 `Diagnostics`、`get_annotations`/`get_form_fields` | +`pdf-oxide`（MIT OR Apache-2.0） | 无（deny.toml 已禁 MPL/GPL） | wheel 8.4–26.9 MB | 多一个 abi3 wheel 平台矩阵要覆盖 | G1 G2 G3 G11 G12 G14 |
| **T5** | 新增 `lynxtsr` 插件作 TSR 档：`TableReader().read(crop)` + `table.assign(words)`（喂 Pumice 现有词框），`LYNXTSR_WEIGHTS` 预置 + SHA-256 校验 | +`lynxtsr[cpu]`（Apache-2.0 代码+权重） | 无 | 权重 48+36 MB（FP32，README 声称） | 模型目录预置；`huggingface_hub` 只在未预置时才 import | **G1** |
| **T6** | 修 `admission.license_allowed` 支持括号 SPDX 表达式（现 `MIT AND (BSD-2-Clause OR LGPL-2.1-or-later)` 判 False） | 无 | 无 | 0 | 0 | 避免误拒合规组件 |
| **T7** | 新增 `office-oxide` 插件作 legacy Office（doc/xls/ppt）结构直读，替代 `soffice` 渲染档；`damage()` 三分类映射 `Diagnostics` | +`office-oxide`（MIT OR Apache-2.0） | 无 | wheel 1.3–2.9 MB | 减 LibreOffice（MPL-2.0 例外）压力 | G12 + legacy Office |
| **T8** | 新增 `extend-pages` 补 DOCX 修订（`w:ins`/`w:del`）+ 批注锚点 + UTF-16 源偏移 | +`extend-pages`（MIT AND Apache-2.0 AND OFL-1.1） | 无（三者均在 `default_licenses`） | wheel 4.3–9.6 MB | 建仓 3 天/1 贡献者/无 release → 需 pin 版本 + 契约测试 | **G10** |
| **T9** | 新增 `myna-ocr` 插件作 CPU 全能力档（版面/表格 span/公式/图表→数据/26 文字/手写/regions 提示），**子进程隔离**（因 `pypdfium2<5` 与锁文件冲突） | +`myna-ocr`（Apache-2.0） | 需先解决：`python-bidi`(LGPL-3.0) 死依赖、`marisa-trie` 括号 SPDX | wheel 0.4 MB + 权重未核 | 子进程池 + 模型目录；权重体积未知 | G4 G5 G7 G8 |
| **T10** | `mineru.py` 增 4.5 协议分支（`mineru-kit file-parse-server` 的 `/v1/file_parse`，`output_formats` 用重复表单字段），保留 3.2.3 兼容 | 无 | 无（仍 HTTP） | 0 | 0 | 客户升 4.x 不失效 |
| **T11** | `ContentOrigin` 扩值 + Office 侧已读数据接进契约（`chart`/`formula`/`caption`/`endnote` 等；`office_docx.py:364` 的三部件与 `office_pptx.py:237` 的 comments 已有数据） | 无 | 无 | 0 | 0 | 13 号 §3.1 的 23 值差距 |
| **T12** | 印章：**只做「检出即 warning」占位**，不承诺识别（无干净开源项；PP-OCRv4 seal 只能走 MinerU HTTP 或自建服务） | 无 | 无 | 0 | 0 | G6（诚实降级） |

**明确不做**：引入任何带 OpenRAIL-M 权重的项目（Marker/Surya/Chandra/indra 默认权重）；引入 xberg（MPL-2.0 闭包）；引入 OCRFlux（停更 + GPU + 权重未核）；为 OFD 引入 easyofd（AGPL 闭包）；引入 Docling/PyMuPDF（见 §六-1/2）。

---

## 八、存疑与未查到

1. **HF 全不可达**（`huggingface.co` / `hf-mirror.com` / `modelscope.cn` / `arxiv.org` 全部 `000`）→ 本轮**没有任何一个权重许可经过 HF 模型卡核验**。`myna-ocr`（`greasebird/myna-ocr`）、`lynxtsr`（`torvexlabs/lynxtsr`）、`Pleias-OCR`、`pdf_oxide` 的 OCR 模型（`deepghs/paddleocr`、`monkt/paddleocr-onnx`）、MinerU 4.5 小模型包的许可**全部是 `[文档声称]`**。落地前必须逐个核 SPDX。
2. **`myna-ocr` 权重体积未核**（README 只给模型清单，无总大小）；`lynxtsr` 的 48+36 MB 是 README 声称。
3. **`office_oxide` 的 `NoteBody` 未 derive serde**（`src/docx/mod.rs:187`），走 `to_ir()` JSON 时注释是否丢失**未实测**。
4. **`xberg` 的 MPL-2.0 是否可按 feature 裁掉**（libwpd/librevenge 是 vendored 源码）**未核** → 否决结论按「闭包整体」计。
5. **`pdf-inspector` 的 `TextItem.item_type` 取值集合**在 `.pyi` 里无文档，T3 需先做本地枚举实测。
6. **`extend-hq/office-kit` 建仓 2026-12-22、1 贡献者、无 release**，`parse_bundle` 契约未版本化 → T8 必须 pin 版本并加契约测试。
7. **GitHub Code Search 中途限流**，egress 面（`requests`/`urlopen`/`telemetry`/`posthog`/`sentry`）的代码搜索未完成；已改用 clone 后本地 grep 覆盖 `myna-ocr`（运行时无 egress）与 `pdf_oxide`/`office_oxide`（无 telemetry 命中）。
8. **`license_allowed` 的括号解析缺陷**是本轮新发现，仓内既有文档未记录。
9. **没有跑任何同机同语料质量对比**。本文所有「补齐某能力」的判断都是**源码/契约级**，不是准确率级；`myna-ocr`/`lynxtsr`/`indra` 的基准分数全部是 `[厂商自测]`，不得写进承诺值（沿用 00-index §五第 1 条）。
10. **动画（PPTX `p:timing`）与跨页表合并**在许可干净的开源生态里**没有可用实现**——前者无候选，后者唯一候选已停更。这两项应从「超越」清单里显式排除或降级为「已知差距」。
