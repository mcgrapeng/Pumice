# 01 · 主流解析引擎全景对比与选型依据

盘点日期：2026-12-05。方法：GitHub REST（star / license / 近 30 日 commit / 近期 open issue 标题）、官方 README 与官方文档、arXiv 摘要、各仓 LICENSE 原文。二手对比文未采信；Marker 自报 benchmark 单独标注为「厂商自测」。许可条款细节以 [licenses.md](licenses.md) 为准，本文不重复。

> **2026-12-19 增补**：见 [11-capability-upgrade-recheck.md](11-capability-upgrade-recheck.md)。新增结论：PDF 第一档改为 `pdf-inspector`（MIT、零 Python 依赖），Office 主路径为 `calamine`/自研 OOXML；`Unlimited-OCR` 仅作 GPU 可选；`LiteParse` 的 OCRia-nano 权重受改版 OpenRAIL-M 限制，不能默认引入。**用户已决定不引入 Docling/TableFormer**（保留调研与对照记录，不作为实现路线）；当前稳定运行时不依赖模型下载、ONNX Runtime 或 GPU。本文原结论中与增补冲突之处，以 11 号复审为准。

## 结论要点

1. 格式覆盖最全的是 **Docling**（30+ 输入格式 + 统一 DoclingDocument），其次 **Tika**（1000+ MIME，但表格/版面浅）与 **MinerU**（PDF + Office + OFD/EPUB 等）；纯 PDF 库（pypdf/pdfplumber/pdfminer.six）只做文本层，不覆盖 Office。
2. 生产上真正能打的不是「纯规则」也不是「全页 VLM」，而是**混合式**：干净页走文本层/小模型，难页才进 OCR 或 VLM——Marker `balanced`、MinerU `standard`、Docling standard→VLM 可选，三家官方文档都收敛到这一范式。
3. 纯规则抽取仍是 **born-digital PDF 与 Office 的默认快路径**（pdfplumber / pypdf / MarkItDown / Tika），CPU 即可、无模型下载、确定性最高；扫描件与复杂表格必须走 layout+OCR 或 VLM。
4. VLM 端到端（Nougat / olmOCR / PaddleOCR-VL / Surya）精度上限高，但 **7B 级需 ≥12GB 显存、不能 CPU-only**，与 Pumice「无 GPU 硬依赖」冲突，只能做可选插件。
5. 许可干净可做默认依赖的：**Docling(MIT)、MarkItDown(MIT)、pypdf(BSD-3)、pdfplumber(MIT)、pdfminer.six(MIT)、Unstructured/Tika/PaddleOCR(Apache-2.0)、OCRmyPDF(MPL-2.0)**；**PyMuPDF 是 AGPL-3.0，禁止进默认依赖**；MinerU 附加条款 + 底层 PDF-Extract-Kit AGPL，只适合可选插件且必须标注。**POI 与 docx4j 虽同为 Apache-2.0，但 LICENSE 原文未核、核实前进不了白名单**（licenses §一/§八；默认栈用 python-docx/openpyxl/python-pptx，不需要它们）。
6. Marker 代码 Apache-2.0，但 **surya 模型权重是改版 OpenRAIL-M**（README：年营收/融资超 $5M 要买商业授权）——代码能用 ≠ 模型能商用，插件化时必须把模型许可写进插件元数据。
7. 近 30 日 commit 显示活跃度分层：Docling/MinerU/Tika/pypdf/OCRmyPDF/POI/docx4j ≥80+；marker 43、unstructured 60、PyMuPDF 71；**pdfminer.six 2、PaddleOCR 1、PDF-Extract-Kit 0、olmOCR 0**——后三者进入维护/半停更状态。
8. 质量短板集中在表格与边界：MinerU 伪合并/无框表格、Marker 多线程 SIGSEGV 与 fast 空页崩溃、PyMuPDF 旋转页表格与数字乱序、Unstructured OSS 表格准确率仅 0.426（厂商自报）——**没有一家表格是免测的**。
9. 批处理与并发：Tika（fork 隔离 + tika-server）、OCRmyPDF（`--jobs` 多核）、Docling（batch + GPU batch 配置）、olmOCR（多 worker + vLLM server）是现成的；多数 Python 库仍是单进程单文件，队列要 Pumice 自己做。
10. 对 Pumice：**默认引擎 = Docling（结构化 PDF/Office 主路径）+ pypdf/pdfplumber（文本层快路径）+ PaddleOCR/Tesseract（扫描件 CPU OCR）**；MinerU、Marker、olmOCR、Tika、Unstructured、PyMuPDF 按许可与资源画像降级为可选插件。

---

## 一、引擎对比矩阵

### 1.1 元数据与许可（GitHub REST，2026-12-05）

| 引擎 | 仓库 | Star | 许可 | 近 30 日 commit | open issues | 备注 |
|---|---|---:|---|---:|---:|---|
| Docling | docling-project/docling | 71.5k | **MIT** | 100+ | 1205 | LF AI & Data；IBM 出品 |
| Docling-serve | docling-project/docling-serve | 1.9k | MIT | — | 173 | 官方 API 服务壳 |
| MinerU | opendatalab/MinerU | 84.8k | **Apache-2.0+附加** | 100+ | **18** | issue 控制极好；底层 PDF-Extract-Kit AGPL |
| PDF-Extract-Kit | opendatalab/PDF-Extract-Kit | 10.1k | **AGPL-3.0** | **0** | 108 | 2025-01 后无推送，MinerU 模型来源 |
| Marker | datalab-to/marker | 41.2k | 代码 Apache-2.0；**模型 OpenRAIL-M** | 43 | 95 | 原 VikParuchuri 仓已迁 datalab-to |
| Surya | datalab-to/surya | 21.7k | 代码 Apache-2.0；模型 OpenRAIL-M | 19 | 6 | Marker 的 OCR/layout VLM |
| Chandra | datalab-to/chandra | 12.8k | Apache-2.0（代码） | 活跃 | — | Datalab 新旗舰 OCR 模型 |
| Unstructured | Unstructured-IO/unstructured | 15.8k | Apache-2.0 | 60 | 478 | 主推付费 Transform API |
| Tika | apache/tika | 4.2k | Apache-2.0 | 100+ | 59 | 4.x 默认 Markdown + fork 隔离 |
| MarkItDown | microsoft/markitdown | **199.8k** | MIT | 9 | 866 | 轻量转 MD，PDF 深度有限 |
| PyMuPDF | pymupdf/PyMuPDF | 11.3k | **AGPL-3.0** | 71 | 83 | 商用闭源需购授权 |
| pypdf | py-pdf/pypdf | 10.3k | **BSD-3-Clause** | 100+ | 167 | 纯 Python，零重依赖 |
| pdfplumber | jsvine/pdfplumber | 11.0k | MIT | 6 | 150 | 基于 pdfminer.six |
| pdfminer.six | pdfminer/pdfminer.six | 7.1k | MIT | **2** | 242 | 低速维护 |
| pdfminer（原版） | euske/pdfminer | 5.3k | MIT | — | 243 | **archived**，指向 six |
| PaddleOCR | PaddlePaddle/PaddleOCR | 93.8k | Apache-2.0 | **1** | 301 | commit 少但有 VL 大版本；含 PP-StructureV3 / PaddleOCR-VL |
| OCRmyPDF | ocrmypdf/OCRmyPDF | 35.5k | **MPL-2.0** | 97 | 69 | 加 OCR 层，不产 MD |
| Apache POI | apache/poi | 2.3k | Apache-2.0（ASF） | 86 | 42 | Java Office 读写事实标准 |
| docx4j | plutext/docx4j | 2.4k | Apache-2.0（pom 声明） | 100+ | 190 | JAXB 系 Word/PPT/XLS |
| python-docx | python-openxml/python-docx | 5.8k | MIT | — | 563 | Office 读写库 |
| python-pptx | scanny/python-pptx | 3.6k | MIT | — | 549 | |
| openpyxl | （PyPI） | — | MIT | — | — | XLSX 读写 |
| Tesseract | tesseract-ocr/tesseract | 77.8k | Apache-2.0 | 活跃 | 493 | OCRmyPDF 默认引擎 |
| olmOCR | allenai/olmocr | 19.9k | Apache-2.0 | **0**（2026-03 后） | 98 | 7B VLM，需 GPU |
| Nougat | facebookresearch/nougat | 10.1k | MIT | 2025-02 后停 | 143 | 学术 PDF→LaTeX MD，研究原型 |
| DeepSeek-OCR | deepseek-ai/DeepSeek-OCR | 24.2k | MIT | 2026-01 后 | — | 上下文光学压缩，VLM 路线 |
| Tabula | tabulapdf/tabula-java | 2.0k | MIT | 2025-03 后 | 197 | 只抽表 |
| Camelot | camelot-dev/camelot | 3.9k | MIT | 活跃 | 53 | 只抽表 |
| Surya/Indra 等 | 见上 | — | — | — | — | Marker 生态组件 |

### 1.2 格式覆盖矩阵（输入）

图例：● 原生支持　◐ 依赖外部工具（LibreOffice / 模型 / 云 API）　○ 不支持　▲ 仅该类（如仅 PDF）

| 引擎 | PDF | 扫描 PDF | DOCX | DOC | PPTX | PPT | XLSX | HTML | 图片 | TXT/MD | EPUB | 邮件 | RTF | ODF | MHTML | 音视频 | 专用 XML | 其他 |
|---|:-:|:-:|:-:|:-:|:-:|:-:|:-:|:-:|:-:|:-:|:-:|:-:|:-:|:-:|:-:|:-:|:-:|---|
| **Docling** | ● | ● | ● | ◐ | ● | ◐ | ● | ● | ● | ● | ● | ● | ◐ | ● | ● | ● | ● | iWork、Wiki、LaTeX、CSV、AFP、日历、XBRL/JATS/USPTO |
| **MinerU** | ● | ● | ● | ● | ● | ● | ● | ● | ● | ◐ | ● | ○ | ● | ● | ● | ○ | ○ | OFD、CSV |
| **Marker** | ● | ● | ● | ○ | ● | ○ | ● | ● | ● | ○ | ● | ○ | ○ | ○ | ○ | ○ | ○ | — |
| **Unstructured** | ● | ● | ● | ● | ● | ● | ● | ● | ● | ● | ● | ● | ● | ◐ | ○ | ○ | ○ | CSV/TSV/XML/code |
| **Tika** | ● | ◐ | ● | ● | ● | ● | ● | ● | ◐ | ● | ◐ | ● | ● | ● | ● | ◐ | ○ | 1000+ MIME，浅抽取 |
| **MarkItDown** | ◐ | ○ | ● | ○ | ● | ○ | ● | ● | ◐ | ● | ● | ○ | ○ | ○ | ○ | ◐ | ○ | ZIP/YouTube；PDF 依赖 pypdfium2 |
| **PyMuPDF** | ● | ◐ | ◐ | ◐ | ◐ | ◐ | ◐ | ● | ● | ● | ○ | ○ | ○ | ○ | ○ | ○ | ○ | Office 走 MuPDF Office，AGPL |
| **pypdf / pdfplumber / pdfminer.six** | ▲ | ○ | ○ | ○ | ○ | ○ | ○ | ○ | ○ | ○ | ○ | ○ | ○ | ○ | ○ | ○ | ○ | 仅 PDF 文本/表 |
| **PaddleOCR** | ● | ● | ◐ | ○ | ◐ | ○ | ◐ | ○ | ● | ○ | ○ | ○ | ○ | ○ | ○ | ○ | ○ | 3.5+ 官方称 Office→MD |
| **OCRmyPDF** | ◐ | ● | ○ | ○ | ○ | ○ | ○ | ○ | ●→PDF | ○ | ○ | ○ | ○ | ○ | ○ | ○ | ○ | 输出可检索 PDF/A |
| **Apache POI** | ○ | ○ | ● | ● | ● | ● | ● | ○ | ○ | ○ | ○ | ○ | ○ | ○ | ○ | ○ | ○ | 纯 Office |
| **docx4j** | ○ | ○ | ● | ○ | ● | ○ | ● | ○ | ○ | ○ | ○ | ○ | ○ | ○ | ○ | ○ | ○ | 纯 OOXML |
| **olmOCR / Nougat / DeepSeek-OCR** | ▲ | ● | ○ | ○ | ○ | ○ | ○ | ○ | ● | ○ | ○ | ○ | ○ | ○ | ○ | ○ | ○ | 仅 PDF/图片→MD |

**谁最全**：Docling 在「一个库覆盖 file-parser-api 全部 9 类格式 + 扩展格式」上断层第一；MinerU 次之（Office 深度好，但无邮件/日历/iWork）；Tika MIME 数量第一但对表格/阅读序是浅抽取；Unstructured 覆盖广但 PDF 深度依赖外部 OCR 栈；Marker 故意收窄到 PDF/Office 高质量转 MD。

**覆盖差距**：file-parser-api 的 **mhtml** 只有 Docling/Tika 明确原生；**legacy .doc/.ppt** 依赖 LibreOffice（Docling/Unstructured）或 POI/docx4j（Java 栈）；**图片 OCR** 需 PaddleOCR/Tesseract/Surya 任一，没有任何「Python 库免费自带」方案。

### 1.3 架构范式与 pipeline 阶段

| 范式 | 代表 | 关键阶段 | 输出 | 纯本地？ |
|---|---|---|---|---|
| 纯规则 / 结构抽取 | pypdf、pdfplumber、pdfminer.six、POI、docx4j、MarkItDown 内置转换器、Tika 默认路径 | 解容器 → 解析对象流/OPC → 规则组装 | 文本、dict、MD | 是，零模型 |
| Layout + OCR 两阶段 | Docling standard、MinerU basic、Unstructured hi_res、PP-StructureV3、OCRmyPDF | 渲染/读文本层 → 版面检测 → OCR → 表格结构 → 阅读序 → 组装 | DoclingDocument / MD / JSON / HTML | 是，需下载小模型 |
| VLM 端到端 | Nougat、olmOCR、PaddleOCR-VL、Surya 全页、MinerU2.5 | 渲染页图 → VLM 生成 → 后处理 | MD / DocTags / mmd | 权重本地，但需 GPU 推理服务 |
| **混合（生产主流）** | **Marker balanced、MinerU standard、Docling 可选 VLM convert** | 文本层快路径 → 难页路由 → OCR/VLM 兜底 | MD/JSON/HTML/Chunks | 可 CPU 可 GPU |

**Docling 标准链路**（官方 architecture + model catalog）：格式 backend → pipeline 编排 → layout（RT-DETR 系 docling-layout-heron/egret）→ OCR（Tesseract/EasyOCR/RapidOCR/Surya/Nemotron 可插拔）→ TableFormer 表结构 → picture classifier → DoclingDocument；VLM 模式整页换 Granite-Docling 等，输出 DocLang/DocTags/Markdown。（https://docling-project.github.io/docling/concepts/architecture/ ，https://docling-project.github.io/docling/usage/model_catalog/ ，arXiv:2408.09869）

**MinerU 4.x 四档**（官方 Discussion #5709）：`flash` 规则+原生内容为主 → `basic` CV 小模型（layout/MFR/table/OCR，ONNX 可 CPU）→ `standard` layout 小模型 + VLM 处理公式/表格/难文本（官方推荐默认）→ `advanced` 连 layout 也走 VLM，更贵且官方明言「精度不一定比 standard 高」。Office 等原生格式恒走 flash。（https://github.com/opendatalab/MinerU/discussions/5709 ，arXiv:2409.18839）

**Marker 四模式**（官方 README）：`no_ocr`（文本层+Indra ONNX，约 57 pg/s CPU）→ `fast`（CPU 上 ONNX OCR，约 23.6 pg/s）→ `balanced`（干净页 CPU，公式/复杂表/CJK/扫描页进 Surya VLM，约 16.9 pg/s GPU）→ `vllm`（每页全量 Surya VLM，约 4.5 pg/s）。（https://github.com/datalab-to/marker ）吞吐为厂商自测 OmniParseBench，需自建基准复核。

**Unstructured**：`partition()` 按 MIME 分派；PDF 策略 `fast|hi_res|ocr_only|auto`；hi_res 走 layout 模型 + Tesseract，表格转 HTML。输出 `Element` 列表（Title/NarrativeText/Table/…）。官方自报 OSS 表格单元格内容准确率 0.426，远低于其付费 Transform 0.866。（https://docs.unstructured.io/open-source/core-functionality/partitioning ，https://github.com/Unstructured-IO/unstructured ）

**Tika 4.x**：Detector → Parser SPI → 默认 Markdown；解析在 **crash-isolated forked process**（tika-pipes）；4.0 起内置 Tesseract OCR 与 Claude/Gemini/OpenAI VLM parser（后者需出网，私有化不可用）。（https://github.com/apache/tika ）

**MarkItDown**：按扩展名/魔数选 converter（pdf/pptx/docx/xlsx…），可选 Azure Document Intelligence / Content Understanding 云路径与 LLM 图片描述——**默认路径离线可用但 PDF 表格弱**；插件机制 `#markitdown-plugin`。（https://github.com/microsoft/markitdown ）

### 1.4 输出数据结构

| 引擎 | 核心输出 | 可否作统一中间表示 |
|---|---|---|
| Docling | **DoclingDocument**（JSON/MD/HTML/DocTags/DocLang） | ★★★ 官方 schema + 版本，最适合 Pumice 中间层候选 |
| MinerU | Markdown + 中间 JSON（含坐标、表、公式） | ★★ 坐标丰富，schema 不如 Docling 稳定 |
| Marker | Markdown / JSON / HTML / Chunks | ★★ JSON 带 block 树，Chunks 利好 RAG |
| Unstructured | `List[Element]` + metadata | ★ 元素级强，跨格式结构弱于 DoclingDocument |
| Tika | 纯文本 / Markdown / -J 结构化 JSON（rmeta） | ★ 偏元数据+文本，无版面树 |
| MarkItDown | Markdown 字符串 | ☆ 无结构树 |
| pypdf/pdfplumber/pdfminer | 文本、字/线/矩形坐标、表 | ☆ 局部，需自组装 |
| PaddleOCR | JSON/MD（VL/Structure）+ 坐标 | ★★ 细粒度坐标 |
| OCRmyPDF | 可检索 PDF/A + sidecar | ☆ 不产 MD |
| POI/docx4j | DOM/对象模型 | ☆ 需自映射 |
| VLM 系 | Markdown/DocTags/mmd | ☆ 无稳定坐标树 |

### 1.5 并发、批处理、流式

| 引擎 | 批处理 | 并发 | 流式/分页 |
|---|---|---|---|
| Docling | batch conversion 示例 + `page_batch_size`/OCR batch（GPU） | ThreadPool pipeline 可配 | 按页 batch，非真流式 |
| MinerU | server / Doclib / page_range | 多进程 worker，vLLM 高吞吐档 | 支持 page_range 分段 |
| Marker | `--page_range`、server 模式 | vLLM/llama.cpp 推理服务并行；**issue 曾报多线程 SIGSEGV** | 分页处理 |
| Unstructured | 部分区函数 max_partition / 批量 API | 弱（进程级） | 弱 |
| Tika | tika-server 多请求 | **fork 进程隔离**，天然抗单文件崩溃 | 可按 chunk |
| OCRmyPDF | 单文件多页 | `--jobs N` 默认多核 | 页级并行 |
| pypdf/pdfplumber | 可自拼 | GIL 限制，进程级并行 | **pdfplumber 页迭代**；pdfminer 可逐页 |
| olmOCR | workspace 多 PDF | `--workers` + 远程 vLLM `max_concurrent_requests` | 页图队列 |
| PaddleOCR | pipeline 批推理 | Paddle 推理线程/服务 | 中 |

**对 NFR-PERF-6（8 worker ≥50 页/s 文本层 PDF）**：只有「文本层快路径」（pypdf/pdfplumber/pdftotext 类 + Docling no-OCR 变体）能无 GPU 达标；layout+OCR 全链路 50 页/s 在 8 核 CPU 上不现实，必须分档。

### 1.6 资源画像（CPU / 显存 / 耗时）

| 引擎 | CPU-only | GPU | 显存量级（官方/README） | 单文件耗时量级 | 离线模型 |
|---|---|---|---|---|---|
| pypdf/pdfplumber/pdfminer.six | ✔ | — | 0 | 10 页文本层：亚秒~秒级 | 无模型 |
| Docling standard | ✔ | 可选 | 小模型 CPU/ONNX 可跑；VLM 走 vLLM/Ollama | 文本层 PDF 快；扫描+OCR 慢数倍 | 首次下载 layout/TableFormer/OCR 权重 |
| Docling VLM | ✖ | ✔ | 258M–2B 级起步 | 页级 VLM 吞吐 | 权重本地可预置 |
| MinerU flash/basic | ✔（ONNX） | 可选 | basic 明确「CPU 兼容」 | flash 近原生抽取速度 | basic/standard 需权重 |
| MinerU standard/advanced | 勉强 | ✔ 推荐 | VLM 1.2B（MinerU2.5）～更大；可 vLLM | 官方未给 pg/s；第三方称慢于 Marker | 可离线 |
| Marker no_ocr/fast | ✔ | — | ~29MB ONNX | 23.6–57 pg/s（自测） | Indra ONNX 内嵌或小权重 |
| Marker balanced/vllm | ✖ | ✔ | Surya 0.69B；issue 要 12GB FP8 档 | 4.5–16.9 pg/s（自测） | surya 权重 |
| Unstructured hi_res | ✔ | 可选 | layout 模型较小 | 中 | tesseract+layout 权重 |
| Tika | ✔ | VLM parser 需云 | 0（默认） | 快（无版面模型） | 无 |
| MarkItDown | ✔ | 云可选 | 0 | 快 | 无（PDF 用 pypdfium2） |
| PyMuPDF | ✔ | — | 0 | 快 | 无，但 AGPL |
| OCRmyPDF | ✔ | 插件可换引擎 | Tesseract 小 | 与页数/核数线性 | tessdata |
| PaddleOCR PP-OCRv6 | ✔（tiny/small/medium） | ✔ | medium 34.5M；CPU OpenVINO 5.2× 提速（自报） | 场景 OCR 很快 | 权重需预置 |
| PaddleOCR-VL | ✖ | ✔ | 0.9B 级 | 中 | HF/ModelScope 下载 |
| olmOCR | ✖ | ✔ **必须** | **≥12GB**，7B FP8 | $200/M 页成本自报 | 权重+poppler+字体 |
| Nougat | 部分 | ✔ | 小–中 | 学术 PDF 慢，有 MISSING_PAGE 启发式 | 权重 |

### 1.7 公开 issue 暴露的质量短板（近期 open issue 标题采样）

| 引擎 | 短板主题（issue 证据） |
|---|---|
| Docling | 长尾格式边角：LaTeX 空格粘连、iWork Numbers 文本丢失、DOCX 韩文列表编号、JATS 附录标签丢弃、EPUB 非 ASCII 文件名——**广覆盖带来广边角**（https://github.com/docling-project/docling/issues ） |
| MinerU | **表格**：缺分隔符、伪合并/颜色合并、无框表、Excel 列错位、VLM 档丢表头合并行；**远程 page_range 全挂**；公式误识别；docker vLLM 起不来（https://github.com/opendatalab/MinerU/issues ） |
| Marker | **稳定性**：LLM 多线程渲染 SIGSEGV、fast 空页 `children=None` 崩溃；**幻觉** bleed-through 页 58 词编造；无 HTML 表格丢字；需 12GB GPU profile 文档（https://github.com/datalab-to/marker/issues ） |
| Unstructured | 分类器把 txt 判成 CSV/JSON；TSV 非阻塞读截断；xlsx 重复表头改名；chunk 重叠按字符而非 token（https://github.com/Unstructured-IO/unstructured/issues ） |
| MarkItDown | DOCX OMML 缺 `*Pr` 即 KeyError；HTML 标题不可 pickle；大量偏产品向 issue（https://github.com/microsoft/markitdown/issues ） |
| PyMuPDF | **表格**：`Table.extract` 数字被空格劈开、`/Rotate 90` 幽灵 2×2 表；`to_markdown` 旋转页空输出；数字阅读序 7,0→0,7；DOCX 样式环 segfault；阿拉伯文数字反转（https://github.com/pymupdf/PyMuPDF/issues ） |
| PaddleOCR | VL-1.6 合成表句子重复顶满 4096 token；PP-OCRv6 未注册进 PaddleX；单行被拆两词；doc2md 丢超链接（https://github.com/PaddlePaddle/PaddleOCR/issues ） |
| OCRmyPDF | 共享 form XObject 上 `fonts_in` 导致 output-type **hang**；多语言分隔符；CJK/韩文词边界（https://github.com/ocrmypdf/OCRmyPDF/issues ） |

**解读**：没有任何引擎表格是免测的；「空结果/幻觉/崩溃」三类必须进 Pumice 的 NFR-AVL-5 与模糊测试语料，而不是假设上游修好。

### 1.8 离线/私有化与 arm64 细节（对照 NFR §0 部署前提 / NFR-OFF）

| 关注点 | 现状（一手） | Pumice 动作 |
|---|---|---|
| 首次权重下载 | Docling / MinerU / Marker / PaddleOCR 默认 HF 或 ModelScope 拉取；Tesseract 要 tessdata；OCRmyPDF 要 ghostscript+tesseract 二进制 | 镜像内**预置权重与语言包**；运行期禁外呼（NFR-OFF） |
| arm64 | pypdf/pdfplumber/pdfminer.six/POI(docx4j 除外需 JVM)/python-docx 纯 Python 或 JVM 跨平台；Docling 布局模型 PyTorch CPU 有 arm64 wheel；PaddleOCR 官方 arm64 支持弱于 x86、靠 OpenVINO/CPU 路径；Tesseract 有 arm64 包；olmOCR/GPU VLM **仅 x86+GPU** | 默认栈优先纯 Python + Tesseract；Paddle/Docling 在 CI 上双架构冒烟 |
| 模型体积 | Docling layout+TableFormer 通常 <200MB 级；MinerU standard 含 VLM 权重更大；olmOCR 7B 权重 GB 级 | 默认镜像控制在「小模型 OCR+layout」档；大模型走可选层 |
| 出网面 | Tika 4.x VLM parser（Claude/Gemini/OpenAI）与 MarkItDown Azure 路径默认**不可用**；Unstructured 付费 Transform 是云 API | 插件清单里显式标 `requires_network: true` 并默认禁用 |
| 二进制系统依赖 | Docling 可选 LibreOffice；Unstructured 要 poppler/pandoc/libreoffice；OCRmyPDF 要 Ghostscript；Marker fast 走 pdfium | 镜像按插件分层安装，**默认层不带 LibreOffice**（体积+GPL 面） |
| 许可与 SBOM | AGPL：PyMuPDF、MuPDF、PDF-Extract-Kit；GPL：LibreOffice；OpenRAIL 阈值：surya；MinerU 附加条款 | 默认依赖白名单见 §四；SBOM 记 `license_id` + 模型许可 |

### 1.9 file-parser-api 九类格式 → 新引擎映射（继承视角）

| 现有 parser | 现状弱点（baseline） | 建议落点 |
|---|---|---|
| pdf | 直连 MinerU HTTP、无文本层快路径 | 快路径 pypdf/pdfplumber → 主路径 Docling；MinerU 降为可选插件 |
| image | 无独立 OCR 路由 | Tesseract/PaddleOCR（Docling OCR 插槽或独立 parser） |
| doc/docx | OOXML 解析 + 部分转换 | docx：python-docx/Docling；doc：LibreOffice 子进程或 POI sidecar |
| pptx | 同上 | python-pptx / Docling；ppt 同 doc |
| xlsx | openpyxl 幽灵宽 sheet 事故 | openpyxl 稀疏读 + 行列配额；Docling xlsx backend 备选 |
| txt | 简单直读 | 保留，最先命中（格式嗅探短路） |
| mhtml | 长尾 | Docling 或 Tika（仅此二者原生） |
| 其余（rtf/odf/epub…） | 未单列 | Docling 原生优先，缺口用 Tika 兜底 |

**含义**：不必按 1:1 复刻 9 个 parser——按**格式族**收敛到 3 条默认路径（文本层 / Docling 结构化 / OCR）+ 插件，文件数从「一格式一文件」降到「一路径一适配器」，直接消解 baseline 里 10k 行巨石。

---

## 二、分引擎展开（压缩版）

### 2.1 Docling —— 默认结构化引擎首选
- **范式**：混合（标准 pipeline 小模型；可选 VLM convert）。**格式**：见矩阵，覆盖最全。
- **输出**：DoclingDocument（含版面、表格、公式、图片分类），可导出 MD/HTML/DocTags。
- **本地**：MIT 代码；模型分权（layout/TableFormer 经 docling-ibm-models MIT 系；VLM 另计）。CPU 可跑，GPU 可配 batch。
- **活跃**：71.5k★，30 日 100+ commit，LF AI & Data。
- **短板**：长尾格式 bug 多（广覆盖副作用）；扫描件质量取决于所选 OCR 引擎；VLM 路径引入新依赖。
- 来源：https://github.com/docling-project/docling ；https://docling-project.github.io/docling/usage/supported_formats/ ；arXiv:2408.09869

### 2.2 MinerU —— 质量强、许可带刺的可选 PDF 引擎
- **范式**：四档混合（flash 规则 → basic 小模型 → standard 小模型+VLM → advanced 全 VLM）。
- **格式**：PDF/图 + Office + OFD/EPUB/HTML/MHTML/CSV；**无邮件/iWork**。
- **输出**：MD + 坐标 JSON；表格与公式是主打。
- **许可**：Apache-2.0 + MAU/营收阈值 + **对外在线服务须显著标注使用 MinerU** + 违约自动终止；底层 PDF-Extract-Kit **AGPL-3.0 且仓库停更**。
- **活跃**：84.8k★，issue 仅 18（治理优秀），30 日 100+ commit。
- **短板**：伪合并表、远程解析、公式、VLM 表头；CPU 档与 GPU 档质量差大。
- 来源：https://github.com/opendatalab/MinerU ；https://github.com/opendatalab/MinerU/discussions/5709 ；arXiv:2409.18839 ；arXiv:2509.22186 ；LICENSE.md

### 2.3 Marker + Surya —— 吞吐/精度 Pareto 的强竞争者，模型许可是门槛
- **范式**：四模式混合；`fast`/`no_ocr` 纯 CPU 可用，`balanced` 路由难页进 VLM。
- **格式**：PDF/图 + DOCX/PPTX/XLSX/HTML/EPUB（`[full]`）。
- **输出**：MD/JSON/HTML/Chunks；页级 block 树利于溯源。
- **许可**：代码 Apache-2.0；**surya/chandra 模型 OpenRAIL-M 改版**，README 写明 >$5M 资助/营收需商业授权——**企业客户默认插件必须评估这条**。
- **活跃**：41.2k★，43 commit/30d，issue 有 breaking 级稳定性问题。
- **短板**：多线程崩溃、fast 空页、表格丢字、偶发幻觉。
- 来源：https://github.com/datalab-to/marker ；https://github.com/datalab-to/surya ；MODEL_LICENSE

### 2.4 Unstructured —— 元素级 ETL 广度，PDF 深度不默认信任
- **范式**：策略分派 fast/hi_res/ocr_only；依赖 libmagic/poppler/tesseract/LibreOffice/pandoc。
- **输出**：`Element` 流，利于 RAG chunk，不利于版面还原。
- **许可**：Apache-2.0，但**高质量模型推到付费 Transform**（自报 OSS 表格 0.426 vs Transform 0.866）。
- **活跃**：15.8k★，60 commit/30d，478 open issues。
- **短板**：类型误判、xlsx/tsv 边界、chunk 重叠。
- 来源：https://github.com/Unstructured-IO/unstructured ；https://docs.unstructured.io/open-source/core-functionality/partitioning

### 2.5 Tika —— 格式广度兜底与进程隔离范本
- **范式**：规则抽取为主；4.x 默认 MD、fork 崩溃隔离、可插 OCR/VLM。
- **格式**：1000+ MIME（PPT/XLS/PDF/…），**深度浅**：无阅读序表格结构保证。
- **输出**：text/MD/-J JSON rmeta。
- **许可**：Apache-2.0；Java 栈，需 sidecar 或 JNI 桥进 Python 服务。
- **活跃**：4.2k★ 但 ASF 高强度维护（30 日 100+）。
- 来源：https://github.com/apache/tika ；https://tika.apache.org/

### 2.6 MarkItDown —— 轻量 MD 适配层，不是 PDF 深度解析器
- **范式**：格式转换器集合；PDF 走 pypdfium2，图片描述/OCR 走 LLM 或云（默认无）。
- **许可**：MIT；199.8k★ 但 30 日仅 9 commit，866 issues。
- **适用**：Office/HTML/CSV→MD 快路径与「无缝接入」的兼容层；**不适合**当扫描件/复杂表引擎。
- 来源：https://github.com/microsoft/markitdown

### 2.7 PyMuPDF / pypdf / pdfplumber / pdfminer.six —— PDF 文本层三件套
- **pypdf（BSD-3）**：合并拆分、加密、文本抽取；零依赖，**可进默认**。
- **pdfplumber（MIT）**：字级坐标与表格，适合定位与简单表；维护温和。
- **pdfminer.six（MIT）**：布局分析老牌，**30 日 2 commit**，依赖可用但预期低维护。
- **PyMuPDF（AGPL-3.0）**：功能最全（含 find_tables、to_markdown、Office），**license 禁止进默认依赖**；issue 显示表格与旋转页缺陷仍在。
- 来源：https://github.com/py-pdf/pypdf ；https://github.com/jsvine/pdfplumber ；https://github.com/pdfminer/pdfminer.six ；https://github.com/pymupdf/PyMuPDF （license API 返回 AGPL-3.0）

### 2.8 PaddleOCR / Tesseract / OCRmyPDF —— 扫描件 CPU OCR 基座
- **Tesseract（Apache-2.0）**：语言包齐全，CPU 稳；准确率低于学习型 OCR，但无 GPU 门槛。
- **PaddleOCR（Apache-2.0）**：PP-OCRv6 三档（1.5M/7.7M/34.5M）CPU 友好；**PP-StructureV3** 出坐标 JSON/MD；**PaddleOCR-VL 0.9B** 走 VLM（需 GPU）。**30 日 commit=1**，版本节奏靠大版本而非日更。
- **OCRmyPDF（MPL-2.0）**：给扫描 PDF 加可检索文本层 + PDF/A，默认 Tesseract，`--jobs` 并行，可插件换 Paddle/EasyOCR；**不输出 MD**，适合「存证型 PDF」而非「喂 LLM」。
- 来源：https://github.com/PaddlePaddle/PaddleOCR ；https://github.com/tesseract-ocr/tesseract ；https://github.com/ocrmypdf/OCRmyPDF

### 2.9 Apache POI / docx4j / python-docx 系 —— Office 原生深度
- **POI（Apache-2.0，Java）**：HSSF/XSSF/SLFW 最完整，含加密 OLE2——与 file-parser-api 的 OLE2/宏识别教训对齐；需 JVM。
- **docx4j（pom 声明 Apache-2.0）**：OOXML JAXB，Word 强，PPT/XLS 覆盖弱于 POI。
- **python-docx / python-pptx / openpyxl（均 MIT）**：Python 进程内；openpyxl 幽灵宽 sheet 是已知生产事故源（见 baseline），必须稀疏读+配额。
- **LibreOffice（GPL-3.0，原文未核，见 licenses §一）**：legacy .doc/.ppt/.rtf 转换事实标准，**GPL 进程隔离可接受，不可链接进闭源主程序**。
- **对比结论**：默认栈**优先 Python 三库 + Docling Office backend**；只有当客户文件以加密 OLE2 / 复杂域代码为主时再挂 `plugin:poi`（JVM sidecar，启动慢、内存大，但语义最完整）。docx4j 与 POI 功能重叠，二选一即可，不必双栈。

### 2.9b 纯 PDF 库选型细则（默认快路径内部）
| 库 | 许可 | 适用 | 不适用 |
|---|---|---|---|
| pypdf | BSD-3 | 打开/加密探测、页数、文本抽取入口、合并拆分 | 版面/表格结构 |
| pdfplumber | MIT | 字级坐标、简单表格、跨页对齐 | 复杂合并单元格、扫描件 |
| pdfminer.six | MIT | 无 pdfplumber 时的兜底布局分析 | **30 日 2 commit**，锁版本 |
| PyMuPDF | **AGPL-3.0** | （不进默认）功能最全但传染 | 闭源私有化交付 |

快路径伪代码级策略（概念，非实现）：`若 PDF 无扫描层且页数×单页文本量正常 → pypdf 文本 + pdfplumber 表；若空/过少 → 升级 Docling/OCR`——与 NFR-AVL-5「空结果是失败」直接挂钩。

### 2.10 VLM 端到端（Nougat / olmOCR / PaddleOCR-VL / DeepSeek-OCR / Chandra）
- **Nougat（MIT，停更）**：学术 PDF→mmd，失败检测 MISSING_PAGE，**研究原型，不进生产默认**。arXiv:2308.13418
- **olmOCR（Apache-2.0，半停更）**：7B VLM，**硬性 ≥12GB GPU**，自带 olmOCR-bench（1400 文档/7000+ 用例）——是跨引擎比质量的可用基准。https://arxiv.org/abs/2502.18443
- **PaddleOCR-VL / DeepSeek-OCR / Chandra / Surya**：0.7–3B 级文档 VLM，精度竞赛激烈；**共同点：GPU、权重预置、页级幻觉风险**。
- **生产判断**：VLM 适合「难页兜底」与「GPU 可选客户」，不适合 CPU-only 默认路径；全页 VLM 对 born-digital 是浪费（Marker README 同样这样论证）。

---

## 三、三个重点问题的直接回答

### 3.1 格式覆盖谁最全、差距在哪
- **最全：Docling**（含 iWork/邮件/日历/音频视频/专用 XML），且统一 DoclingDocument。
- **第二梯队：Tika（MIME 广但浅）、MinerU（Office+PDF 深、长尾少）、Unstructured（广、PDF 依赖外部栈）**。
- **差距**：扫描件 OCR 没有单库完美方案；legacy Office 要 LibreOffice/POI；mhtml 只有 Docling/Tika 一档；表格精度全行业未解。

### 3.2 架构演进：哪条路线生产能打
1. **纯规则**：仍是 born-digital 与 Office 的速度与确定性之王，作为快路径不可抛弃。
2. **Layout+OCR 两阶段**：当前**默认可交付**的扫描件/复杂版路线（Docling standard、MinerU basic、PP-StructureV3）。
3. **VLM 端到端**：精度上限与研究热点，但资源与幻觉使其**只能是插件/难页路由**。
4. **混合路由**（text → layout → OCR/VLM）是三家一线项目的共同收敛点，也是 Pumice 引擎链该抄的作业。

**时间线证据**（一手 README/讨论，非二手编年史）：
- 2023-08 Nougat（MIT）证明「整页 VLM→MD」可行，但 MISSING_PAGE 启发式暴露幻觉/漏页；仓库 2025-02 后停更。
- 2024-08 Docling 技术报告（arXiv:2408.09869）明确「commodity hardware、小资源预算」，把 layout 检测 + TableFormer 工业化。
- 2024-09 MinerU（arXiv:2409.18839）把 PDF-Extract-Kit 模型 + 规则前后处理打包；2025-09 MinerU2.5（arXiv:2509.22186）1.2B 粗定位+精识别两阶段，VLM 开始内嵌但**分档**而非一刀切。
- Marker README 反复论证「干净页不该进 VLM」，四模式本质是**按页难度路由**，而非换引擎。
- olmOCR（arXiv:2502.18443）与 PaddleOCR-VL 把 0.9–7B VLM 做成可部署 OCR 替代，但硬性 GPU——与「CPU 默认」冲突。
- **结论**：范式没有「取代」，只有「路由分层」；Pumice 应抄的是**难度分层的引擎链**，不是单一神引擎。

### 3.3 谁适合私有化默认、谁适合插件

| 角色 | 引擎 | 依据 |
|---|---|---|
| **PDF/Office 结构化默认** | **Docling** | MIT、CPU 可跑、格式最全、schema 可当中间表示、活跃 |
| **文本层快路径默认** | **pypdf + pdfplumber**（或等价 pdftotext） | BSD/MIT、无模型、满足 NFR-PERF-1/6 |
| **扫描件 CPU OCR 默认** | **Tesseract 或 PaddleOCR PP-OCRv6 medium**（经 Docling OCR 插槽或独立适配） | Apache-2.0、离线权重可预置 |
| **可检索 PDF 存证** | **OCRmyPDF** 插件 | MPL-2.0、多核、与 MD 管线并行 |
| **广度兜底** | **Tika** sidecar 插件 | Apache-2.0、1000+ MIME、fork 隔离范本 |
| **Office 专用深抽** | **python-docx/openpyxl/python-pptx**（已有 parser 迁移）；POI（若接受 JVM）待许可原文核实 | python 系 MIT/BSD，POI 原文未核（licenses §八） |
| **可选 PDF 高质量引擎** | **MinerU**（须许可标注 + 可关断） | 质量强但附加条款+AGPL 底层 |
| **可选高吞吐 MD** | **Marker**（须评估模型 OpenRAIL-M 商用阈值） | 代码 Apache，模型有门槛 |
| **可选 GPU VLM** | **olmOCR / PaddleOCR-VL / Surya balanced** | 12GB+ 显存，NFR 允许「GPU 可选」 |
| **禁止进默认依赖** | **PyMuPDF（AGPL）、LibreOffice 链入主程序（GPL）、MinerU 无标注对外服务、未评估阈值的 OpenRAIL 模型** | 许可传染/义务 |

### 3.4 公开基准：能信什么、不能信什么

| 基准 | 维护方 | 覆盖 | 可用性 |
|---|---|---|---|
| **olmOCR-bench** | Allen AI（olmOCR README） | ~1400 文档 / 7000+ 用例，多源 PDF；表内对比 olmOCR-2 82.4、PaddleOCR-VL 80.0、Marker 76.1、MinerU 2.5.4 75.2、DeepSeek-OCR 75.7 | 跨引擎分数**出自 olmOCR 仓**，仍属一方；但分套件思想可借鉴 |
| **OmniParseBench** | Marker 引用 | balanced 80.5 / 16.9 pg/s；fast 78.6 / 23.6；vllm 85.9 / 4.5；no_ocr 57 pg/s | **厂商自测**，只作吞吐量级线索 |
| **TableBank / FinTabNet / DocLayNet** | 学术 | 表格/版面训练与评测集 | 作语料选型参考，不作引擎总分 |
| **TreasuryQA 等企业文档 QA** | 学术/社区 | 最接近「企业票据/报告」的可见基准 | 覆盖窄，不能代表 Pumice 全格式 |

**Pumice 自建基准最小集**（不等上游）：born-digital 文本层 PDF、扫描件 PDF、双栏+表格 PDF、公式 PDF、DOCX 表、XLSX 幽灵宽表、PPTX、MHTML、图片 OCR、空文件/加密/损坏——每档打 `准确率代理（字符/单元格保留）+ 页/s + 峰值 RSS + 是否空结果`。没有同机同语料的跨引擎数字前，**禁止在选型文档里写「A 比 B 准」**。

---

## 四、对 Pumice 的含义

1. **默认引擎组合（CPU-only、离线、ARM64 可交付）**
   - 主路径：`Docling`（standard pipeline，OCR 插槽选 RapidOCR/Tesseract）负责 PDF 复杂版与跨格式统一 `DoclingDocument`。
   - 快路径：`pypdf`/`pdfplumber` 先探测文本层；干净 born-digital 直接抽文本，绕过 layout 模型 → 直接打 NFR-PERF-1/6。
   - Office：沿用并拆薄现有 python-docx/openpyxl/python-pptx 逻辑（或 MarkItDown 作兼容垫片），**不引入 PyMuPDF**；legacy .doc/.ppt 用 LibreOffice **子进程**隔离（GPL 仅约束分发源码义务面，不链入）。
   - 扫描件：Docling OCR 插槽 → Tesseract/PaddleOCR；产出 MD 之外可选用 OCRmyPDF 出可检索 PDF。

2. **插件位（按客户环境启用，对应 NFR-EXT-1..5）**
   - `plugin:mineru`（许可标志 `mineru-notice-required`，默认关）
   - `plugin:marker`（模型许可 `openrail-m-commercial-threshold`）
   - `plugin:vlm-olmocr` / `plugin:vlm-paddleocr`（`requires_gpu: true`）
   - `plugin:tika`（JVM sidecar，广 MIME 兜底）
   - `plugin:unstructured`（hi_res 策略，表格结果降级标记）

3. **统一中间表示**：优先把 **DoclingDocument** 作为跨引擎 canonical schema 候选（MIT、有版本、含坐标与表格），Pumice 的 `ParsedFileMetadata` 收敛为「核心字段 + 按格式扩展」并带 `schema_version`——与 research/02-schema.md 对齐。非 Docling 引擎（MinerU/Marker/自研 Office）写适配器映射进去。

4. **引擎链形态**：继承 file-parser-api 的 `register_engine / 选择 / 熔断 / fallback`，但**只保留一条选择路径**；每插件声明 MIME、资源上限、`license_id`、`requires_gpu`、模型是否需下载。降级顺序建议：
   `快路径文本层 → Docling standard → OCR 插件 → （可选）MinerU/Marker/VLM → 格式原生纯文本`，每步 `mark_truncated`/`warn` 显式化（NFR-AVL-2/3/5）。

5. **性能对齐**：50 页/s 吞吐只对快路径承诺；扫描件单独基线（NFR-PERF-2）。Marker 自测 pg/s 仅作线索，Pumice 必须自建基准集（可借鉴 olmOCR-bench 分套件思想，但不直接采信厂商总分）。

6. **风险闸门**
   - 许可：默认依赖只收 BSD/MIT/Apache-2.0/MPL-2.0；AGPL 与 OpenRAIL 阈值进 SBOM 与 [licenses.md](licenses.md) 核对。
   - 供应链：MinerU 底层 PDF-Extract-Kit **AGPL + 停更**，即使插件启用也不得 vendoring 进主镜像默认层。
   - 质量：表格/空结果/幻觉三类必须有回归语料，不信任「上游 star 高」。

7. **默认镜像分层（离线交付）**
   - `layer-base`：pypdf + pdfplumber + python-docx/pptx + openpyxl + 格式嗅探 + Tika 之外的纯 Python 路径；无模型。
   - `layer-docling`：Docling + 小模型 layout/TableFormer + Tesseract/RapidOCR 权重与语言包（CPU）。
   - `layer-plugin-*`：mineru / marker / vlm / tika-jvm / poi-jvm，按客户 license 与 GPU 勾选；每层独立 SBOM 条目。
   - 运行期只挂一个选择路径与 fallback 链；插件失败走熔断，不把整进程拖死（继承 baseline 的 engine-select/fallback，但**删除双路径**）。

8. **接入契约（对齐 ParsedFileMetadata）**
   - 每个引擎适配器输出必须映射到既有语义槽位（页数、语言、是否扫描、表格有无、截断标志、engine_id、schema_version）。
   - `mark_truncated` / `warn` 从 ParserContext 继续透传；空文本且无图无表 → **一等失败**，不返回「成功但空」。
   - 坐标与块级树是可选扩展槽（DoclingDocument / MinerU JSON 均可挂），核心字段不依赖某一引擎。

9. **验证顺序（落地时）**
   1) 快路径吞吐是否打到 NFR-PERF-6；2) 扫描件 OCR 是否双架构；3) 表格回归集；4) 插件熔断与空结果；5) SBOM+license 门禁；6) 再谈 MinerU/Marker 质量对比——**没有 1–5 不做 6**。

---

## 来源索引（一手）

- GitHub REST `api.github.com/repos/*`（star、license SPDX、pushed_at、open_issues，抓取于 2026-12-05）
- https://github.com/docling-project/docling · https://docling-project.github.io/docling/usage/supported_formats/ · /concepts/architecture/ · /usage/model_catalog/ · /usage/gpu/ · /concepts/OCR/
- https://github.com/opendatalab/MinerU · LICENSE.md · Discussions #5709
- https://github.com/datalab-to/marker · MODEL_LICENSE · https://github.com/datalab-to/surya · https://github.com/datalab-to/chandra
- https://github.com/Unstructured-IO/unstructured · https://docs.unstructured.io/open-source/core-functionality/partitioning
- https://github.com/apache/tika · https://tika.apache.org/
- https://github.com/microsoft/markitdown
- https://github.com/py-pdf/pypdf（pyproject `license = "BSD-3-Clause"`）· https://github.com/jsvine/pdfplumber · https://github.com/pdfminer/pdfminer.six · https://github.com/pymupdf/PyMuPDF（GitHub license API = AGPL-3.0）
- https://github.com/PaddlePaddle/PaddleOCR · https://github.com/ocrmypdf/OCRmyPDF · https://github.com/tesseract-ocr/tesseract
- https://github.com/apache/poi · https://github.com/plutext/docx4j（pom licenses Apache 2）· python-docx / python-pptx · openpyxl（PyPI license MIT）
- https://github.com/opendatalab/PDF-Extract-Kit · https://github.com/allenai/olmocr · https://github.com/facebookresearch/nougat
- arXiv:2408.09869（Docling）· arXiv:2409.18839（MinerU）· arXiv:2509.22186（MinerU2.5）· arXiv:2308.13418（Nougat）· arXiv:2502.18443 / 2510.19817（olmOCR）

### 存疑与未查到

- **单文件耗时的跨引擎同基准数字**：只有 Marker/olmOCR 自测与非官方转述，未找到独立第三方同机对比论文原文；表中 pg/s 均标注厂商自测。
- **Docling/VLM 各权重的逐模型 SPDX**：model catalog 列了模型名，未逐一拉 HF license 字段；接入前需在 research/licenses.md 补模型级清单。
- **Apache POI 仓内 LICENSE 文件路径**在 mirror 上未直接命中（ASF 项目默认 Apache-2.0，pom/官网未再逐字核对）；docx4j 以 pom `<license>Apache 2</license>` 为准，历史双许可版本未排除，**商用前建议再核一次当前发布构件**。
- **LibreOffice 的许可构成**：本文按 GPL-3.0 记述，但未拉上游 LICENSE 原文核对，核心库与部分组件的条款构成未核；核实前按未核实登记（licenses §一/§八）。
- **PaddleOCR 近 30 日 commit=1** 与 README 活跃发布并存：可能主开发在私有/其他仓，**维护性存疑，插件需锁版本**。
- openpyxl 官方 Heptapod 仓需登录，许可以 PyPI 元数据 MIT 为准。
- **第三方同机同语料横评论文**未在本轮一手检索中命中；若后续有人给出可复现榜单，应覆盖 §3.4 的最小集再更新本文结论。
- Marker 的 `MODEL_LICENSE` / surya OpenRAIL-M 具体阈值以仓库原文为准，本文只采信 README 公开表述（>$5M 资助/营收需商业授权）；签约前法务复核。
