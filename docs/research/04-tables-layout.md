# 表格抽取与版面分析技术调研

> 调研日期：2026-12-05。一手来源：论文 arXiv abs 页、官方文档、源码、官方 issue、HF 权重元数据。
> 许可证交叉结论见 `docs/research/licenses.md`；基线与事故背景见 `docs/baseline-file-parser-api.md`。
>
> **2026-12-19 增补**：[11-capability-upgrade-recheck.md](11-capability-upgrade-recheck.md) 明确：`pdf-inspector` 的 Markdown 表格**不保留 rowspan/colspan**，不能反推合并信息；复杂表由专用 TSR 产 HTML；XLSX 以 `python-calamine` 的 `merged_cell_ranges` 补合并区（本机 openpyxl 3.1.5 `ReadOnlyWorksheet` 无 `.merged_cells`）。**用户已决定不引入 Docling/TableFormer**，本文 Docling/TableFormer 相关段落仅保留调研记录，不是实现路线。

## 结论要点

1. **表格结构识别（TSR）仍是独立模型任务，不是 OCR 的附属品。** 主流开源路线是 TableFormer（Docling，MIT 代码 + CDLA/Apache 权重）与 TATR/UniTable（均 MIT 权重）；Paddle 系是 SLANet/SLANeXt/TableMaster 端到端 HTML。VLM 端到端（SmolDocling/Granite-Docling/PaddleOCR-VL/MinerU VLM）在表格上仍系统性弱于专用 TSR。
2. **自研 TableFormer 不划算。** Docling 的 TableFormer 已是生产级（ACCURATE/FAST 双模式、PubTabNet/FinTabNet/TableBank 训练、OTSL 序列），许可证干净；Pumice 应直接集成 Docling 的 tableformer 权重与推理，而不是重训。
3. **输出三形式不可互转保真：HTML（rowspan/colspan）是唯一无损中间格式；Markdown 管道表丢合并单元格；LaTeX 只适合科研论文表。** 下游 RAG 应以 HTML 或结构化 JSON 为源，Markdown 仅作展示/嵌入变体。
4. **版面检测模型在可解释、可裁剪、需要坐标的场景下不可被 VLM 完全取代**：多栏阅读顺序、表/图标题关联、页眉页脚脚注剔除、跨页表拼接都依赖检测框。VLM 端到端适合「整页转 Markdown/DocTags」快路径，不适合作为唯一路径。
5. **公式与图表是两条独立子产线**：公式用 PP-FormulaNet/CodeFormulaV2（输出 LaTeX，可转 MathML/OMML）；图表用 figure classifier + DePlot/Chart2Table 转「伪表」；流程图与表格靠版面类别（figure vs table）区分，不要靠 TSR。
6. **阅读顺序是独立后处理**：检测框 + 规则/轻量排序模型（Docling reading-order、PP-StructureV3 多栏恢复）；DocLayout-YOLO 官方明确不提供阅读顺序（issue #198）。
7. **已知失败模式高度收敛**：跨页表拆分、无边框/纯空白对齐表、宽表+合并表头列数错、嵌套表、多行单元格拼接丢框、VLM 丢合并头行、HTML 有行无 cell 崩溃。每个主流引擎都有对应 open issue。
8. **Office（xlsx/docx/pptx）应结构直读，绝不渲染再识别。** openpyxl 必须 `read_only=True` + 维度/单元格配额，否则重演 file-parser-api 的「幽灵宽 Cell 洪泛」事故；docx/pptx 的 `grid_span`/`vMerge`/`is_merge_origin` 可无损还原合并表。
9. **闭源 API（Textract 等）定位是「云端兜底/对照基线」，不是私有化主路径**；Pumice 硬约束离线，只能把它们当评测对照。
10. **指标选型**：结构用 TEDS / TEDS(IOU) / GriTS（Top/Con/Loc）；版面用 mAP@0.5；端到端用 OmniDocBench 表格/阅读顺序子项。PubTables-1M 的 canonicalization 是可复用的数据清洗方法论。

## 一、主流表格结构识别模型

### 1.1 对比总表

| 模型 | 输入 | 输出 | 训练数据（规模） | 本地部署 | 代码许可 | 权重许可 | 关键出处 |
|------|------|------|------------------|----------|----------|----------|----------|
| **TableFormer**（Docling） | 表格区域图像（可选匹配 PDF 文本格） | HTML / OTSL token 序列；Docling 侧再转 HTML/MD | PubTabNet 516k+、FinTabNet 112k+、TableBank 417k | CPU/CUDA/XPU；Docling 内默认 ACCURATE | MIT（docling-ibm-models） | CDLA-Permissive-2.0 + Apache-2.0（`ds4sd/docling-models`） | [HF docling-models](https://huggingface.co/ds4sd/docling-models)、[docling-ibm-models README](https://github.com/docling-project/docling-ibm-models)、[model catalog](https://raw.githubusercontent.com/docling-project/docling/main/docs/usage/model_catalog.md) |
| **TATR / Table Transformer**（PubTables-1M） | 表格区域图像（+可选词框） | 检测框 + 结构 HTML/CSV；需独立 OCR 取文本 | PubTables-1M：575k 页 / 947k 表 | HF `bsmock/TATR-v1.1-*`；Torch | MIT | MIT | [arXiv 2110.00061](https://arxiv.org/abs/2110.00061)、[microsoft/table-transformer README](https://github.com/microsoft/table-transformer) |
| **UniTable** | 纯像素表格图 | 结构 + 单元格内容 + bbox 统一为语言建模目标 | PubTabNet / SynthTabNet / FinTabNet / ICDAR / PubTables-1M（论文混合） | HF `poloclub/unitable` | MIT | **MIT** | [arXiv 2403.04822](https://arxiv.org/abs/2403.04822)、[HF](https://huggingface.co/poloclub/unitable) |
| **TSR early-conv / SSP** | 表格图 | 结构 token | 继承 TSR 基准（PubTabNet 等） | 研究向 | 见论文 | 见论文 | [arXiv 2311.05565](https://arxiv.org/abs/2311.05565)、[arXiv 2402.15578](https://arxiv.org/abs/2402.15578) |
| **SLANet / SLANet_plus / SLANeXt**（Paddle） | 表格图 | **端到端 HTML** | Paddle 自建中文高难表数据集；PubTabNet 复现 | Paddle Inference / ONNX；CPU 友好 | Apache-2.0 | Apache-2.0（PaddleX 官方推理/训练权重） | [table_structure_recognition.md](https://raw.githubusercontent.com/PaddlePaddle/PaddleOCR/main/docs/version3.x/module_usage/table_structure_recognition.md) |
| **TableMaster**（Paddle，ICDAR'21） | 表格图 | HTML 结构 token | PubTabNet（复现 acc 77.47%） | 同上 | Apache-2.0 | Apache-2.0 | [algorithm_table_master.md](https://raw.githubusercontent.com/PaddlePaddle/PaddleOCR/main/docs/version2.x/algorithm/table_recognition/algorithm_table_master.md)、[arXiv 2105.01848](https://arxiv.org/pdf/2105.01848.pdf) |
| **PP-TableMagic / table_recognition_v2** | 表格图（+可选版面） | HTML | 多模块：分类 + 结构 + **单元格检测** 串联 | PaddleX 产线 | Apache-2.0 | Apache-2.0 | [table_recognition_v2.md](https://raw.githubusercontent.com/PaddlePaddle/PaddleOCR/main/docs/version3.x/pipeline_usage/table_recognition_v2.md) |
| **VLM 端到端**（SmolDocling / Granite-Docling / PaddleOCR-VL / MinerU VLM） | 整页或表格 crop 图 | DocTags / Markdown / OTSL / HTML | 各家文档语料 + 合成数据 | 需 GPU（0.2B–1.2B+） | 见 licenses.md | 多为 Apache；MinerU2.5 VLM 为 **AGPL** | [arXiv 2503.11576](https://arxiv.org/abs/2503.11576)、[model catalog](https://raw.githubusercontent.com/docling-project/docling/main/docs/usage/model_catalog.md) |
| **闭源 API**（AWS Textract 等） | 云端图像/PDF | Block 树：TABLE / CELL / MERGED_CELL / TITLE / FOOTER | 闭源 | 云 API，**不满足离线** | 闭源 | 闭源 | [Textract Tables](https://docs.aws.amazon.com/textract/latest/dg/how-it-works-tables.html) |

### 1.2 TableFormer（Docling）细节

- **架构定位**：视觉编码器 + Transformer 解码器，预测 OTSL（Open Table Structure Language）token 序列，再解码为 HTML。OTSL 源码在 `tableformer/otsl.py`（`pad_to_square` 等）。
- **双模式**（Docling ≥1.16）：`TableFormerMode.ACCURATE`（默认，难表）与 `FAST`（快但弱，issue #5454 曾报告 FAST 拆多行行）。
- **文本回填**：`do_cell_matching=True` 时把识别结构映射回 PDF 文本格；关掉则用结构模型预测的文本（可改善「多列被并成一列」，见 Docling advanced_options）。
- **注意**：arXiv [2203.00274 TableFormer](https://arxiv.org/abs/2203.00274) 是 **table-text 编码**（NLP 注意力偏置），与 Docling 做 **表格结构识别** 的 TableFormer **不是同一篇论文**。结构版训练细节主要在 IBM 数据集 README 与权重配置里，没有单列同名 arXiv 结构论文——引用时勿混。
- **权重**：HF `ds4sd/docling-models`，license 字段 `cdla-permissive-2.0` + `apache-2.0`（API 实测）。

### 1.3 Paddle 系细节

- **SLANet 系**：轻量 PP-LCNet 骨干，SLANet_plus 明确针对**无线表**；SLANeXt **有线/无线分权**（wired/wireless 各 69.65% 内部指标）。适合 CPU/边缘与中文业务表。
- **TableMaster**：ICDAR 2021 方案，PubTabNet 复现 77.47%；与 2025 年另一篇 [TableMaster 语言模型理解配方 arXiv 2501.19378](https://arxiv.org/abs/2501.19378) **同名不同物**，勿混。
- **PP-TableMagic（v2）**：「表格分类 + 结构识别 + 单元格检测」多模型串联；保留端到端 SLANet 路径，支持有线/无线分别配置——说明工业界仍认为「纯端到端一张网打天下」在复杂表上不够。
- **PP-StructureV3**：表格识别子产线可选启用；输出解析结果列表按**阅读顺序**排列（`block_order`），并有 Markdown 导出。

### 1.4 闭源 API 定位差异

- **AWS Textract**：`FeatureTypes=["TABLES"]` 返回 Block 关系树，显式建模 **Merged Cells、TABLE_TITLE、TABLE_FOOTER、表格类型（structured/semi-structured）、summary cells**；cell 下挂 WORD/复选框。定位是「结构关系 API」，不是 HTML 字符串。一页可同时返回 TABLE 块与嵌套 CHILD 关系，适合「要框和关系、不要 HTML」的场景。
- **Azure Document Intelligence / Google Document AI / Mistral OCR**：本次官方文档 URL 多处 404/改版（learn.microsoft、cloud.google 路径变更；Mistral OCR 文档页仅返回站点壳），**未能抓到稳定一手 URL**，细节以产品页为准——见文末存疑清单。
- **共性**：闭源给的是云端高精度 + 关系化 JSON；**无法私有化**，Pumice 只能作离线评测对照或混合云兜底（若客户允许出网）。
- **与开源的差异轴**：闭源通常不公开 TEDS/GriTS 复现脚本，也难对齐训练数据；对比时只能用**同一套自建 fixture** 跑端到端（导出 HTML 后统一算 TEDS），避免「厂商宣称指标」直接进 ADR。

### 1.5 训练数据与指标口径（选型时别混表）

| 数据集 | 规模（官方 README/论文） | 特点 | 谁在用 |
|--------|--------------------------|------|--------|
| PubTabNet | 516k+ 图像+HTML | 科学文献异构表 | TableMaster、SLANet 复现、UniTable |
| FinTabNet | 112k+ | 财报表、位置+结构 GT | TableFormer、UniTable |
| TableBank | 417k | Word/LaTeX 弱监督 | TableFormer README 列表 |
| PubTables-1M | 575k 页 / **947,642** 全标注表 | 含空格、列头/行头、功能角色；**canonicalization 抗 oversegmentation** | TATR 全家 |
| DocSynth-300K | 30 万页级合成 | Mesh-candidate BestFit 二维装箱合成 | DocLayout-YOLO |
| 各家自建中文高难表 | 未公开规模 | 中文、无线表、竖排等 | Paddle SLANet/PP-Structure 系 |

**PubTables-1M 功能分析（functional analysis）** 与结构识别共享检测骨干：列头、投影行头、空格都有框——这是「结构 + 语义角色」一次出的范例，Pumice IR 若只存 HTML 会丢角色信息，可考虑额外存 `header_row` / `projected_header` 标记（TATR README）。

**跨集不可比**：[arXiv 2303.00716](https://arxiv.org/abs/2303.00716) 固定 TATR 架构，ICDAR-2013 exact match 在 PubTables-1M 训练为 65%、FinTabNet 训练为 42%。选权重时必须对齐「训练集 → 目标域」。

### 1.6 何时自研 / 集成

| 路线 | 建议 | 理由 |
|------|------|------|
| 直接用 Docling TableFormer 权重 + 自研薄封装 | **默认** | 许可干净、指标公开、与 Docling 生态一致；Pumice 只需管 crop、模式选择、文本回填、失败降级 |
| 重训 TableFormer / UniTable | 仅当中文竖排/行业表占比极高且有标注预算 | 数据与算力成本高；先用现有权重 + 错误分析再决定 |
| Paddle SLANeXt 作 CPU 轻量档 | 可选第二档 | 无线表/中文有优势；与 Docling 栈并存需双运行时 |
| MinerU TableFormer 变体 / AGPL 权重 | **禁止进默认栈** | licenses.md 已裁定 |

## 二、表格输出三形式与 RAG 适配

| 形式 | 能力 | 丢什么 | 下游 RAG | 出处 |
|------|------|--------|----------|------|
| **HTML** `<table>` + rowspan/colspan | 无损表达合并、嵌套（可再套 table）、表头语义 | 体积大；需清洗脚本/样式 | **源格式**：chunk 时按行/逻辑块切，保留 `data-rs`/`data-cs` 或等价属性 | Docling export / OTSL 解码 |
| **Markdown 管道表** | 紧凑、embedding 友好、LLM 熟悉 | **不支持嵌套表**（Docling #1613）；合并单元格只能近似（空格/重复/丢弃） | **展示与向量变体**：从 HTML 确定性降级生成；禁止当唯一源 | [docling #1613](https://github.com/docling-project/docling/issues/1613) |
| **LaTeX / LaTeX+MathML** | 科研表、与公式混排；MathML 便于浏览器 | 业务表/无规则表不适用；转 MD/HTML 再损一次 | 公式 enrichment 用 LaTeX；HTML 导出时公式可转 MathML（Docling enrichments） | [Docling enrichments](https://raw.githubusercontent.com/docling-project/docling/main/docs/usage/enrichments.md) |
| **DocTags / DocLang**（VLM） | 整页结构化标记，含位置 | 新格式，生态工具少；表格精度依赖 VLM | 需自研解析器；适合「整页快路径」归一后再进统一 IR | [SmolDocling arXiv 2503.11576](https://arxiv.org/abs/2503.11576)、[supported_formats](https://raw.githubusercontent.com/docling-project/docling/main/docs/usage/supported_formats.md) |
| **OTSL token** | 模型原生序列，可再生成 HTML | 非人类可读 | 只作内部中间态 | docling-ibm-models `otsl.py` |

**RAG 实务建议**：统一中间表示用 **HTML 或 DoclingDocument JSON**；入库 chunk 用「HTML→行组→Markdown/纯文本」双表示；检索命中后再展开 HTML。Markdown-only 会系统性丢合并表头（正是 Docling #5686、#5687 一类问题的下游放大器）。

### 2.1 形式转换保真度矩阵（谁 → 谁）

| 源 → 目标 | 合并单元格 | 嵌套表 | 单元格内多行 | 单元格 bbox | 建议 |
|-----------|------------|--------|--------------|-------------|------|
| HTML → Markdown | 有损（近似/丢） | **不支持**（#1613） | 需转 `<br>` 再拍平 | 丢（除非保留属性） | 仅展示 |
| HTML → LaTeX | 有损 | 难 | 难 | 丢 | 科研导出 |
| HTML → JSON IR | 无损 | 无损 | 无损（run 列表） | 可保留 | **默认** |
| OTSL → HTML | 由解码器决定 | 有限 | 有限 | OTSL 含格位置信息 | 内部中间态 |
| MD → HTML | **不可逆**（缺 colspan 信息） | 无 | 无 | 无 | 禁止反向当真源 |
| VLM DocTags → HTML | 依赖 VLM 是否输出 span | 可能丢 | 可能丢 | DocTags 含位置 | 需 schema 校验 |

**HTML 属性约定**：Docling 导出与 OTSL 解码后的表，合并格应带 rowspan/colspan 或等价 `data-rs`/`data-cs`；Pumice 的 `html_normalize` 只做属性规范化与白名单清洗，**不重写结构**。

## 三、版面分析：检测模型 vs VLM 端到端

### 3.1 模型对比

| 模型 | 架构 | 数据 | 输出 | mAP/指标 | 许可 | 出处 |
|------|------|------|------|----------|------|------|
| **LayoutLMv3** | 多模态 Transformer（文本+图像 mask） | 文档预训练语料 | token 级布局 | 预训练/下游任务指标 | 见微软模型卡 | [arXiv 2204.08387](https://arxiv.org/abs/2204.08387) |
| **DocLayout-YOLO** | YOLOv10 + Mesh-candidate BestFit 合成 | **DocSynth-300K** | 检测框 + 类别 | DocStructBench 等 | **代码 AGPL-3.0**；HF `DocStructBench` 权重 **Apache-2.0**（API 实测）；v12 权重协议曾有 issue #205 | [arXiv 2410.12628](https://arxiv.org/abs/2410.12628)、[issue #205](https://github.com/opendatalab/DocLayout-YOLO/issues/205) |
| **PP-DocLayout / _plus / V4** | RT-DETR 系（L/M/S） | 中英论文/杂志/报纸/PPT/合同/古籍/竖版等自建集 | 17–23 类版面 | **PP-DocLayout-L mAP@0.5 90.4%**（论文）；plus-L 文档写 83.2（评估集不同） | Apache-2.0 | [arXiv 2503.17213](https://arxiv.org/abs/2503.17213)、[layout_detection.md](https://raw.githubusercontent.com/PaddlePaddle/PaddleOCR/main/docs/version3.x/module_usage/layout_detection.md) |
| **RT-DETR** | 实时端到端 DETR（去 NMS） | 通用检测 | 框 | 通用目标检测 | 见原论文 | [arXiv 2304.08069](https://arxiv.org/abs/2304.08069) |
| **Docling layout heron/egret** | RT-DETR 系（heron ⭐ / egret 多尺寸） | Docling 生态 | TEXT/TABLE/PICTURE/… 框 | 产品内默认 | **Apache-2.0**（HF `docling-layout-heron` API 实测） | [model catalog](https://raw.githubusercontent.com/docling-project/docling/main/docs/usage/model_catalog.md) |
| **VLM OCR-free**（SmolDocling、PaddleOCR-VL、MinerU VLM 等） | 端到端生成 DocTags/MD/HTML | 各家 | 整页结构（含隐式版面） | OmniDocBench 等（见存疑） | 见 licenses.md | [PaddleOCR-VL 文档](https://raw.githubusercontent.com/PaddlePaddle/PaddleOCR/main/docs/version3.x/algorithm/PaddleOCR-VL/PaddleOCR-VL.md) |

### 3.2 什么阶段仍需要检测模型

1. **多栏 / 侧栏阅读顺序**：需要列分割与区域拓扑；DocLayout-YOLO 官方对「如何排序」无方案（[issue #198](https://github.com/opendatalab/DocLayout-YOLO/issues/198)）。
2. **表/图/公式 crop 与子模块并行**：TSR、公式识别、图表解析都是「先检测再裁剪」。
3. **页眉页脚脚注剔除与 furniture 分层**：Docling `included_content_layers`、PP-StructureV3 20/23 类含页眉页脚脚注印章侧栏。
4. **跨页表与标题关联**：caption 与 table 的 owner 关系依赖邻接框（Docling enrichments 描述）。
5. **需要 bbox 的检索高亮 / 区域级 RAG**。
6. **可解释与审计**：业务要「第 3 页第 2 个表」时，检测框是硬需求。

### 3.2b 版面类别词表（检测标签集对齐）

Pumice 不必自造类别，应对齐一条**可组合**的词表（PP-StructureV3 20/23 类与 Docling `DocItemLabel` 的超集）：

| 组 | 类别（示例） | 下游动作 |
|----|--------------|----------|
| 正文 | title, section_header, text, list, caption | 进阅读顺序树 |
| 表 | table, table_caption, table_footnote | crop → TSR；caption 关联 |
| 图 | picture, chart, figure_caption, diagram | classifier / chart→table / 保留图 |
| 公式 | formula, formula_number | crop → 公式识别 |
| furniture | header, footer, page_number, seal, aside_text | 默认剔出 body（可配置保留） |
| 参考 | reference, reference_content | 可选保留层 |

PP-StructureV3 导出 Markdown 时**默认忽略** `['number','footnote','header','header_image','footer','footer_image','aside_text']`——与 Docling `FURNITURE` layer 同一思想。Pumice 应把「默认丢弃标签」做成配置，而不是写死。

### 3.3 何时可被 VLM 端到端取代

- **目标是整页 Markdown/DocTags、不关心中间框、文档域与 VLM 训练域接近、有 GPU**：可走 VLM 快路径（Docling VLM Convert、MinerU VLM、PaddleOCR-VL）。
- **仍建议双路径**：检测+TSR 为默认可审计路径，VLM 为加速/兜底；Docling 已同时维护两条管线（model catalog 分 Layout/Table vs VLM Convert）。
- **VLM 不可单独承担**的已知点：跨页表、合并头、无边框表（见第六节 issue，VLM 与标准管线都有拆表问题）。

## 四、公式与图表

### 4.1 公式识别

| 能力 | 方案 | 输出 | 出处 |
|------|------|------|------|
| 端到端公式识别 | **PP-FormulaNet** S/L/plus（含中文公式、token 上限 1024→2560）；UniMERNet；LaTeX-OCR | LaTeX 源码 | [formula_recognition.md](https://raw.githubusercontent.com/PaddlePaddle/PaddleOCR/main/docs/version3.x/pipeline_usage/formula_recognition.md) |
| Docling enrichment | **CodeFormulaV2**（⭐），crop 边距默认 0.18，可调 expansion_factor | LaTeX → HTML 导出用 **MathML** | [enrichments](https://raw.githubusercontent.com/docling-project/docling/main/docs/usage/enrichments.md)、HF `ds4sd/CodeFormula` |
| Office 公式 | PPTX 中 OMML 方程转 LaTeX formula item；HTML `data-math-tex` 可进 Docling | LaTeX / MathML | [supported_formats](https://raw.githubusercontent.com/docling-project/docling/main/docs/usage/supported_formats.md) |
| LaTeX ↔ OMML | Word 生态用 OMML；解析侧统一到 LaTeX/MathML，导出 docx 再转 OMML | 双向转换库需单独选型 | Docling 公式归一化行为（memory 已记） |

### 4.1b 公式路径决策

| 输入形态 | 路径 | 输出归一 |
|----------|------|----------|
| 数字 PDF 内嵌公式区 | 版面 `formula` 类 crop → CodeFormulaV2 / PP-FormulaNet | LaTeX → IR formula 节点 |
| 扫描公式 | 同上 + 方向矫正（Paddle 公式产线含 unwarp） | LaTeX |
| Office OMML（PPTX/DOCX） | **结构解析** OMML → LaTeX（Docling 已做 PPTX OMML→LaTeX） | LaTeX，禁止截图再 OCR |
| HTML `data-math-tex` | 直接读属性 | LaTeX |
| 导出 | HTML 用 MathML；docx 用 OMML；md 用 `$...$` | 派生视图 |

**与表格的关系**：公式**不要**塞进 TSR；表内公式应是 cell 内联 formula 子节点，避免整表结构被公式 token 打乱。

### 4.2 图注、图内文字、流程图 vs 表格

- **图注**：版面类「图标题/表标题/图表标题」+ 邻接关联到 picture/table（PP-StructureV3 20/23 类；Docling caption owner 规则）。
- **图内文字**：不做通用 OCR 进表；图表走 **DePlot / PP-Chart2Table / chart_extraction enrichment** 转「伪表」数据，原图保留为 picture。
- **流程图 vs 表格**：靠版面类别（`figure`/`chart` vs `table`）与 figure classifier（DocumentFigureClassifier）区分；**不要**把流程图丢给 TSR。
- **表内脚注符号**：结构模型常把 `1)`、`*` 当单元格文本或丢弃；需在 IR 层保留 cell 原文并标记 footnote 关联（失败模式见第六节）。

## 五、阅读顺序与评测指标

### 5.1 阅读顺序策略

| 场景 | 策略 | 出处 |
|------|------|------|
| 多栏正文 | 列聚类 → 列内 y 排序；Docling 规则阅读顺序可用 PDF **可见分隔线**（`use_reading_order_separators`） | [Docling advanced_options](https://raw.githubusercontent.com/docling-project/docling/main/docs/usage/advanced_options.md) |
| 侧栏 | furniture/侧栏标签剔除或降权后再排序 | PP-StructureV3 类别含侧栏文本 |
| 页眉页脚 | 检测类别过滤 + content layer | Docling FURNITURE layer |
| 脚注 | 类别=脚注，挂到所属段/表而非正文流中部 | PP-StructureV3 |
| 跨页表 | **检测/结构之上做跨页合并启发式**（同宽列网格 + 标题重复/无标题续表）；上游普遍未根治（见 #2976） | Docling #2976、MinerU #5345 |
| 表内顺序 | TSR 输出已含行列序；表块在页级阅读顺序中整体插入（Docling #1480 曾报表位置/表内顺序错） | [docling #1480](https://github.com/docling-project/docling/issues/1480) |

**结论**：阅读顺序 = 检测框 + 几何/规则排序 + 可选轻量模型；**不是** TSR 的输出，也不是 VLM 默认保证。

### 5.1b Docling 文档树与阅读顺序（IR 参考）

DoclingDocument（`docs/concepts/docling_document.md`）要点：

- **body 树**表达阅读顺序：节点是 `NodeItem`，父子用 JSON pointer 引用；`children` 顺序即阅读顺序。
- **furniture 根**收拢页眉/页脚等非正文；默认 Markdown 可不导出该层。
- **tables** 是一等 `TableItem`，可带结构注解；caption/picture 与 owner 关联。
- 分组（list 等）在 `groups` 字段，挂在对应 heading 下。

**对 Pumice 的含义**：若采用 DoclingDocument 作 IR，阅读顺序问题部分被「body 树顺序」吸收；但**跨页表合并**仍要在树外做页间缝合——树是单页结构为主，跨页是文档级后处理。

### 5.1c 跨页表拼接启发式（可落地的最小规则）

1. 同文档相邻页，检测到 `table`，且列数相同或列宽网格高度相似；  
2. 前表末行无明显表尾合计/无重复表头，后表首行**不是**完整新表头，或后表首行与前表表头同构；  
3. 合并后 TEDS 不下降（有 GT 时）或结构校验通过；  
4. 失败则**保留多表 + `table_continues` 标记**，禁止假装已合并。

上游 #2976 / MinerU #5345 说明「全自动合并」仍不可靠——Pumice 至少要**告警可追溯**，而不是静默拆表。

### 5.2 评测指标表

| 指标 | 测什么 | 要点 | 出处 |
|------|--------|------|------|
| **TEDS** | 表结构编辑距离式相似 | 经典；对空格/文本对齐敏感 | TSR 文献惯例 |
| **TEDS(IOU)** | 用 bbox IoU 替代文本对齐 | 更稳处理空格与空单元格 | [arXiv 2208.00385](https://arxiv.org/abs/2208.00385) |
| **GriTS Top/Con/Loc** | 矩阵拓扑 / 拓扑+内容 / 拓扑+位置 | 2D-MSS 启发式；TATR 官方主指标 | [arXiv 2203.12555](https://arxiv.org/abs/2203.12555)、[table-transformer README](https://github.com/microsoft/table-transformer) |
| **mAP / AP50 / AP75** | 版面/表检测 | PP-DocLayout-L 论文 90.4% mAP@0.5 | [arXiv 2503.17213](https://arxiv.org/abs/2503.17213) |
| **Acc（PubTabNet 等）** | 端到端 HTML 准确率 | SLANet/TableMaster 复现值见上表 | Paddle 算法文档 |
| **OmniDocBench 表格/阅读顺序子项** | 端到端文档解析 | PaddleOCR-VL 宣称 SOTA；**完整 benchmark 论文 arXiv ID 本次未核到** | PaddleOCR-VL 文档 |
| **编辑距离（字符级）** | 导出 MD/HTML 文本质量 | 适合回归，不适合结构正确性 | 实务 |
| **Exact Match** | 整表 HTML/结构串全等 | 极敏感，适合门禁「无回归」 | PubTabNet 等惯例 |
| **单元格级 P/R/F1** | 格是否对上（含空格） | 直观，需定义 IoU 阈值 | TATR 结构评估可参考 |

**TATR 官方读数（PubTables-1M test）**：结构模型 AP50≈0.970、GriTS_Top≈0.9849、GriTS_Con≈0.9850、Acc_Con≈0.8243（README Evaluation Metrics）——说明「拓扑易、内容对齐难」；Pumice 门禁应**同时**看 GriTS 类与内容准确率，不能只看 mAP。

**数据清洗方法论**：PubTables-1M 的 **canonicalization / 抗 oversegmentation** 与跨基准对齐（[arXiv 2303.00716](https://arxiv.org/abs/2303.00716)：同一 TATR 架构下换训练集，ICDAR-2013 exact match 65% vs 42%）说明：**评测集不清洗，模型对比不可信**。

## 六、已知失败模式（上游 issue 证据）

| 失败模式 | 现象 | 上游证据 | Pumice 防护 |
|----------|------|----------|-------------|
| **跨页表拆分** | 续表变多张独立表；VLM 与标准管线都有 | [docling #2976](https://github.com/docling-project/docling/issues/2976)；MinerU #5345（closed） | 页级 IR 暂存 + 跨页合并启发式 + 人工可合并标记 |
| **无边框/空白对齐表** | 结构整体丢失，退化为正文 | [docling #3749](https://github.com/docling-project/docling/issues/3749) | 文本层对齐探测；无线表专用模型（SLANet_plus/SLANeXt_wireless）；降级为「对齐文本块」 |
| **宽表 + 合并表头列数错** | 列数错、表头拆分、数据行并成一格；32 项检查 14 失败 | [docling #5686](https://github.com/docling-project/docling/issues/5686)；#1472、#5705 | 默认 ACCURATE；列数启发式校验；宽表分块或降采样策略单独测 |
| **嵌套表** | Markdown 不支持；DOCX 嵌套表被静默丢弃 | [docling #1613](https://github.com/docling-project/docling/issues/1613)；Paddle #18435 | IR 保留嵌套；MD 导出显式降级策略（拍平或引用） |
| **多行单元格 / 表内换行** | 空格拼接、丢 bbox、列错位 | docling #5171；MinerU #5817 | cell 内保留 run 列表；禁止单格 collapse 成一行字符串 |
| **VLM 丢合并头信息** | standard/advanced 丢表头前合并行，basic 反而保留 | MinerU #5554 | 不默认 VLM 表格路径；回归集锁合并头 |
| **HTML 有行无 cell → 崩溃** | ZeroDivisionError 写 Word | [Paddle #18496](https://github.com/PaddlePaddle/PaddleOCR/issues/18496) | 导出前 schema 校验：每行 cell 数>0 |
| **数字表被当成 OCR 图** | 无 HTML 表丢文本层文本 | marker #1124（disable_ocr / OCR 拒绝） | 数字 PDF 表优先走文本格匹配（`do_cell_matching`） |
| **表头误当数据 / 表前文本当列头** | accurate 与 fast 都出现 | docling #525 | 标题行启发式 + 不自动把表前段落灌入表头 |
| **旋转页 / 横表** | 方向错导致结构乱 | docling #1690；PP-StructureV3 表格方向分类选项 | 页/表 90° 矫正子模块；失败则标记 `orientation_unreliable` |
| **中文竖排 / 繁体** | 检测与 OCR 边界塌缩 | pdfminer 竖排问题（memory）；Paddle 竖版数据训练 | 优先 PP-DocLayout 含竖版训练的权重；竖排单独评测集 |
| **扫描件手写表** | 结构与字都不可靠 | 手写在 FormulaNet-L 场景描述中；表手写无通用 SOTA | 标 `low_confidence`；走人工抽检队列 |
| **超宽表内存/性能** | crop 上采样破坏结构、列边界丢 | docling #5426（1024 上采样）；#1472 | 限制最长边策略按表宽分支；流式处理 |
| **表内脚注符号** | 符号进单元格或丢失 | marker #913 等 | cell 原文保留 + 脚注剥离规则可配置 |
| **Excel 列错位 / 丢末行** | 读表结构错 | MinerU #5715/#5716 | Office **结构直读**，不走渲染识别（见第七节） |
| **openpyxl 幽灵宽 Cell 洪泛** | 按 max_row×max_col 铺 Cell，内存爆 | file-parser-api 生产事故（baseline） | `read_only=True` + `calculate_dimension`/`reset_dimensions` + 单元格硬配额 |
| **docx cell span clamp / 省略格** | 合并格读错 | docling #5702；python-docx omitted cells | 按 layout grid 解析，不假设每行满格 |

## 七、Office 表格：结构直读 vs 渲染识别

**结论：xlsx/docx/pptx 一律结构直读；渲染成图再跑 TSR 只允许作「直读失败」的显式降级，且要打标。**

### 7.1 openpyxl（xlsx）

| 能力 | API | 边界 / 陷阱 |
|------|-----|-------------|
| 流式读 | `load_workbook(..., read_only=True)` → `ReadOnlyCell` | 非 read_only 会按网格物化 cell |
| 真实范围 | `calculate_dimension()` / `reset_dimensions()` | `max_row/max_col` 可被幽灵格式撑大 → **事故根因** |
| 合并区 | `merged_cells.ranges` | 只读模式下部分行为与全量模式不同，需测 |
| 公式/样式 | `data_only=False` 读公式字符串 | 条件格式、图表另议 |

**硬规则**：维度上限（如 1e6 cell / 单表）、read_only 默认、禁止 `ws[x,y]` 全表遍历物化。

### 7.2 python-docx（docx）

| 能力 | API | 边界 |
|------|-----|------|
| 横向合并 | `grid_span` / `tc.gridSpan` | 与 layout grid 一起解释 |
| 纵向合并 | `vMerge`（`continue` 表示延续省略） | 省略格不是「空格」，是 span 一部分 |
| 缺省格 | 行首/行尾 omitted cells | 不能假设 `len(row.cells)==n` |
| 合并操作 | `merge()` | 读路径只读属性即可 |

### 7.3 python-pptx（pptx）

| 能力 | API | 边界 |
|------|-----|------|
| 定位表 | GraphicFrame → `has_table` | 形状内嵌表 |
| 合并 origin | `is_merge_origin` | 仅 origin 可信 |
| 被跨过的格 | `is_spanned` | 内容在 origin |
| span 尺寸 | `span_height` / `span_width` | **非 origin 时常为 1，误导**（源码 docstring 明确） |
| 写入合并 | `merge()` 写 `rowSpan`/`gridSpan`/`vMerge` | 读时同样依赖 origin/spanned |

### 7.4 Docling 的 Office 路径（对照）

Docling **原生**支持 DOCX/XLSX/PPTX（及旧格式经 LibreOffice），不走「截图+TSR」；表格、公式、嵌套在 supported_formats 中有专门处理（含 ODS 重复行/列标记 `table:number-rows-repeated`）。说明工业级解析库默认就是结构直读。

### 7.5 直读 vs 渲染决策表

| 输入 | 路径 | 理由 |
|------|------|------|
| .xlsx/.xlsm | openpyxl 结构直读 | 单元格即真相；渲染丢公式/合并/多 sheet |
| .docx | python-docx（或 Docling docx 后端） | grid_span/vMerge 无损 |
| .pptx | python-pptx | is_merge_origin 语义正确 |
| 旧 .xls/.doc | LibreOffice 转 OOXML 后直读；或 Docling legacy 路径 | 避免 OCR |
| 损坏/加密/极端样式表 | 显式降级：LibreOffice 转 PDF → 检测+TSR，并标记 `degraded=render_ocr` | 可审计 |
| 纯图像表 / 扫描件 | 检测+TSR（或 VLM） | 无结构可读 |

### 7.6 Office 直读的契约测试最小集

| 用例 | 断言 |
|------|------|
| 幽灵宽 sheet（仅 A1 有值但 dimension 到 XFD） | read_only 路径不 OOM；cell 数 ≤ 配额；产出 1×1 表 |
| 合并区 + 公式 | 合并 origin 文案唯一；`data_only` 双模式语义正确 |
| docx 行首/行尾 omitted + vMerge continue | 网格还原后 `grid_span` 与视觉一致 |
| pptx 非 origin 格 `span_height==1` | 不把 1 当成真实跨度；内容读 origin |
| 多 sheet 隐藏表 | 默认是否导出可配置；不静默丢 sheet 名 |
| 嵌套 docx 表 | 结构保留或显式 `nested_dropped` 警告（对照 Paddle #18435） |

### 7.7 何时仍可能「渲染」

仅当同时满足：① OOXML 损坏/加密无法解包；② LibreOffice 转 PDF 仍失败或版式语义在 PDF 中更完整；③ 业务接受 `degraded=render_ocr` 与精度损失。满足不了就返回结构化错误，**禁止**静默走图识别当成功。

## 对 Pumice 的含义

### 1. 表格抽取技术路线（推荐）

```
输入
 ├─ Office ──► 结构直读（openpyxl / python-docx / python-pptx 或 Docling Office 后端）
 │              └─ 失败/极端 ──► 显式降级渲染识别（打标）
 ├─ 数字 PDF ──► 版面检测（docling-layout-heron 或 PP-DocLayout）
 │                └─ TABLE crop ──► TableFormer ACCURATE + 文本格匹配
 │                                   └─ 导出 HTML（源）→ MD（展示）
 └─ 扫描 PDF ──► OCR + 检测 + 同上 TSR
                  └─ 高复杂/无边框 ──► 可选第二档 SLANeXt_wireless 或 VLM 兜底（打标）
```

- **默认栈（与 licenses.md 一致）**：Docling MIT + TableFormer（CDLA/Apache）+ layout-heron（Apache）+ CodeFormulaV2 + PaddleOCR 可选 Apache 组件。
- **禁止进默认分发**：MinerU 权重、PDF-Extract-Kit、DocLayout-YOLO **pip/代码 AGPL**、Marker/Surya 权重。
- **IR**：以 HTML/DoclingDocument 为表格真源；MD/LaTeX 为派生视图。

### 2. 自研 vs 直接用 Docling TableFormer

| 选项 | 裁定 |
|------|------|
| **直接集成 Docling TableFormer 权重 + 薄封装** | **采纳**。封装层只做：区域裁剪、ACCURATE/FAST 配置、`do_cell_matching`、HTML schema 校验、失败降级、指标回归。 |
| 自研结构解码器 / 重训 | **不做**（除非后续错误分析证明中文竖排/行业表在现权重下 TEDS 不达标且有标注预算）。 |
| 复制 10K 行 table_parser | **不做**。对应 baseline「单文件单职责 + 行数硬上限」；表格能力拆成 `detect` / `tsr` / `html_normalize` / `office_direct` 小模块。 |

### 3. Office：结构直读还是渲染识别

- **结构直读为唯一主路径**；渲染识别只作降级且必须 `degraded` 标记，禁止静默。
- openpyxl **强制** `read_only` + 维度与 cell 配额（对齐事故根因）。
- 多 sheet、隐藏行列、合并区、公式与 `data_only` 语义写进契约测试。

### 4. 必须防的失败模式清单（验收用）

1. 跨页表被拆成多张且未告警  
2. 无边框表静默变成段落  
3. 宽表+合并头列数错误  
4. 嵌套表在 MD 路径静默丢失  
5. 多行单元格被拼成一行且丢位置  
6. VLM 路径丢表头合并行却报成功  
7. 导出 Word/HTML 遇空行 cell 崩溃  
8. 数字表因 OCR 关闭而丢文本  
9. 表前段落被写成全表列头  
10. 旋转表未矫正仍标 `ok`  
11. xlsx 幽灵维度导致 OOM  
12. pptx 非 merge-origin 的 `span_*==1` 被当成真实跨度  
13. 竖排中文/繁体列边界塌缩  
14. 扫描手写表无 `low_confidence`  
15. 表内脚注符号污染单元格语义  

每条对应可回归的 fixture（上游 issue 可作复现线索）。

### 4b. 失败模式 → 模块归属（避免又写成 10K 行上帝文件）

| 失败类 | 归属模块 | 不要放进 |
|--------|----------|----------|
| 检测漏表/错类 | `detect` | `tsr` |
| 结构/合并/宽表 | `tsr` + `html_normalize` | `office_direct` |
| 跨页缝合 | 文档级 `table_stitch` | 单页 TSR |
| MD 降级丢 span | `export_md`（显式策略） | 源 IR |
| xlsx 幽灵格 | `office_direct` 配额 | 通用 IO |
| 导出崩溃 | `export_*` schema 校验 | 模型侧静默 catch |

对应 baseline 要求：单文件单职责、行数硬上限；`table_parser.py` 10641 行的教训是把上述全部塞进一个文件。

### 5. 评测与门禁（呼应 eval-gate）

- 结构：TEDS + TEDS(IOU) 或 GriTS 子集；检测：mAP@0.5；端到端：自建阅读顺序/跨页表小集。  
- 基线值进 `baseline.json`，硬地板与 `*_max_drop_pp` 分离（见全局 ai-testing-system）。  
- 不在各引擎仓库内改闸门逻辑；Pumice 只维护 `promptfooconfig.yaml` / 等价配置 + fixture。

### 6. 存疑点（本调研未闭合）

1. Azure / Google Document AI / Mistral OCR **稳定官方文档 URL** 本次 404 或未取到正文；闭源对比细节需再核。  
2. **OmniDocBench**、**LatexOCR/pix2tex**、**PP-FormulaNet 论文**、**TableFormer 结构识别专文** 的 arXiv ID 未能在限流下全部核验（部分仅产品/模型卡引用）。  
3. TableFormer **结构版** 与 arXiv 2203.00274 的关系需在写 ADR 时再确认引用口径（本文件已按「非同一论文」处理）。  
4. DocLayout-YOLO **v12 权重**许可证仍可能 unknown（issue #205）；默认栈应锁定已标 Apache-2.0 的 `DocStructBench` 或 heron，不依赖 v12。  
5. 阅读顺序**专文**（非产线文档）与 OmniDocBench 阅读顺序子项协议细节未逐条打开原文。

---

### 主要来源索引

- Docling model catalog / enrichments / advanced_options / supported_formats：`https://raw.githubusercontent.com/docling-project/docling/main/docs/usage/{model_catalog,enrichments,advanced_options,supported_formats}.md`  
- TableFormer 数据：`https://github.com/docling-project/docling-ibm-models`；权重 `https://huggingface.co/ds4sd/docling-models`  
- TATR：`https://arxiv.org/abs/2110.00061`；`https://github.com/microsoft/table-transformer`  
- UniTable：`https://arxiv.org/abs/2403.04822`；`https://huggingface.co/poloclub/unitable`  
- DocLayout-YOLO：`https://arxiv.org/abs/2410.12628`；issue #198/#205  
- PP-DocLayout：`https://arxiv.org/abs/2503.17213`；PaddleOCR `layout_detection.md` / `PP-StructureV3.md` / `table_structure_recognition.md` / `table_recognition_v2.md` / `formula_recognition.md`  
- GriTS：`https://arxiv.org/abs/2203.12555`；TEDS(IOU)：`https://arxiv.org/abs/2208.00385`  
- LayoutLMv3：`https://arxiv.org/abs/2204.08387`；RT-DETR：`https://arxiv.org/abs/2304.08069`  
- SmolDocling：`https://arxiv.org/abs/2503.11576`  
- Textract Tables：`https://docs.aws.amazon.com/textract/latest/dg/how-it-works-tables.html`  
- 失败模式 issues：docling #525/#1472/#1480/#1613/#1690/#2976/#3749/#5426/#5454/#5686/#5702/#5705；Paddle #18435/#18462/#18496；MinerU #5345/#5554/#5715/#5716/#5817；marker #913/#1124  
- 许可证总表：`docs/research/licenses.md`；基线事故：`docs/baseline-file-parser-api.md`  
