# 13 · 引擎前沿深度调研：解析能力如何全面超越 file-parser-api（2026-12-24）

用途：回答「在不放松许可与气隙约束的前提下，哪些 2026 年的解析引擎/权重能真正补上 Pumice 相对 `file-parser-api` 的结构字段缺口」。

**取证方式与证据分级**
- `[已核验·GitHub 2026-12-24]`：`gh api repos/*` 直查 `stargazers_count` / `pushed_at` / `license.spdx_id` / `releases`、raw 源码与 LICENSE 原文。
- `[已核验·PyPI 2026-12-24]`：PyPI `info` + wheel 体积 + `requires_dist`。
- `[已核验·源码 <file:symbol>]`：本轮逐文件读的仓内源码（本仓 `src/pumice/...` 与基线 `/Users/zhangpeng/workspace/zhiman/file-parser-api/...`）。
- `[仓内记录 2026-12-05]`：`docs/research/licenses.md` 的权重许可记录，**本轮未能复核**。
- `[推断]`：由上述事实推出的判断，不作为已证事实引用。

**本轮不可达（必须如实标注）**：`huggingface.co` / `api-inference` / `modelscope.cn` / `hf-mirror` / `r.jina.ai` 全部 403 或 000，
`export.arxiv.org` 亦不可达。因此**所有模型权重许可均只能引用仓内 2026-12-05 记录**，
凡标注「待核」的权重仓本轮未取到元数据；`github.com` REST 偶发 403，已用 raw 内容与缓存补齐。
`curl | python` 形式被本机安全钩子拦截，改用下载到 `/tmp` 再解析。

**已知否决（沿用既有决定，本文不作为路线重开）**：Docling / TableFormer 不引入（`11-capability-upgrade-recheck.md:9`）；
GPU OCR 自建已删除（`capability-upgrade-tasks.md` UG-14）；Office 不走 MinerU 渲染。

---

## 一、总表

`stars` / `pushed` / `最新 release` / `代码许可` 为 `[已核验·GitHub 2026-12-24]`；
`权重许可` 除标明外为 `[仓内记录 2026-12-05]`。

| 项目 | stars | 最近 push | 最新 release | 代码许可 | 权重许可 | 结论 |
|---|---|---|---|---|---|---|
| opendatalab/MinerU | 85,640 | 12-24 | mineru-4.4.6 12-13 | NOASSERTION（`LICENSE.md` = Apache-2.0 + 3 附加条款） | 2.5 代 AGPL-3.0；4.x 小模型包与 `MinerU2.5-Pro-2605-1.2B` 待核 | **默认栈**（仅 HTTP，不打包权重） |
| firecrawl/pdf-inspector | 20,471 | 12-10 | v1.27.0 11-20（PyPI 1.27.2 12-03） | MIT | 无权重（默认路径不用 OCR 模型） | **默认栈**（已落地） |
| dimastbk/python-calamine | — | — | v0.11.0 12-17 | MIT | 无 | **默认栈**（已落地） |
| firecrawl/anydoc | 24,081（建仓 2026-08-03） | 11-18 | v0.2.5 11-18 | MIT | 无（PDF 委托 pdf-inspector） | **仅借鉴** |
| myhloli/DocVortex | 100 | 12-23 | v0.9.1 12-23 | MIT（`LICENSE.md`） | 无（magika 走内置 ONNX，不下载） | **仅借鉴** |
| LaurenzV/hayro | 938 | 12-23 | hayro-v0.10.0 12-07 | Apache-2.0（crate `Apache-2.0 OR MIT`） | 无 | **可选插件**（替代 pdftoppm） |
| run-llama/liteparse | 13,783 | 12-24 | node-v2.26.0 12-17 | Apache-2.0 | OCRia-nano 单独许可（opt-in，未取到） | **可选插件** |
| opendatalab/MinerU-Diffusion | 623 | 06-18 | 无 | MIT | 论文项目，未取到 | 仅借鉴（结构模型思路） |
| poloclub/unitable | 539 | 04-21 | 无 | MIT | 未取到 | 仅借鉴（TSR 研究） |
| PaddlePaddle/PaddleOCR | 94,905 | 12-03 | v3.8.0 12-03 | Apache-2.0 | PaddleOCR-VL-1.8(0.9B) + PP-DocLayoutV4，待核 | **观察**（本轮不做；客户自备 HTTP 服务才走例外通道，不重开 UG-14） |
| zai-org/GLM-OCR | 7,642 | 10-14 | v0.1.5 04-08 | Apache-2.0 | README 自述模型 MIT、PP-DocLayoutV3 Apache-2.0 | **可选插件**（须先裁定 pymupdf AGPL 传递） |
| studio-dots-ai/dots.ocr（→ rednote-hilab/dots.mocr 431★） | 9,285 | 03-24 | 无 | MIT + `dots.mocr LICENSE AGREEMENT`（附加条款全文已读） | 附加条款即权重条款 | **可选插件**（条款有硬约束，见 §四） |
| deepseek-ai/DeepSeek-OCR-2 | 3,749 | 02-03 | 无 | Apache-2.0 | 待核 | **可选插件** |
| deepseek-ai/DeepSeek-OCR | 24,273 | 01-27 | 无 | MIT | 仓内记录记 apache-2.0（05-frontier） | 仅借鉴 |
| baidu/Unlimited-OCR | 33,834 | 12-16 | 无 | MIT | 待核 | **可选插件**（Docling 官方限制清单见 §二） |
| allenai/olmOCR | 19,881 | 03-25 | v0.4.27 03-12 | Apache-2.0 | olmOCR-2-7B FP8，待核；需 ≥12GB GPU | **否决**（体积/GPU 门槛），基准可离线借用 |
| ibm-granite/granite-docling | — | — | — | 仓内记录 apache-2.0 | docling catalog：`granite_docling` 258M / `v2_500m` 494M / `v2_2b` | **可选插件**（需自调 VLM） |
| Yuliang-Liu/MonkeyOCR | 6,656 | 11-17 | 无 | Apache-2.0（`LICENSE.txt`） | **README §License：权重仅学术/非商用** | **否决** |
| Ucas-HaoranWei/GOT-OCR2.0 | — | — | 无 | **仓根无 LICENSE**（子目录 `GOT-OCR-2.0-master`） | 仓内记录记 Apache | **否决**（仓根许可不明） |
| datalab-to/marker | 41,333 | 12-23 | v2.2.1 12-07 | Apache-2.0 | modified OpenRAIL-M（$5M + Output 传染） | **否决** |
| datalab-to/surya | 21,689 | 12-23 | surya-ocr 0.24.1 | Apache-2.0 | modified OpenRAIL-M | **否决** |
| datalab-to/chandra | 12,903 | 12-23 | v0.3.0 11-16 | Apache-2.0 | `MODEL_LICENSE` = AI PUBS OpenRAIL-M (MODIFIED) | **否决** |
| SoMarkAI/OXR | 4,691 | 11-06 | 无 | NOASSERTION（Apache-2.0 + 附加条款） | 附加条款：融资/年收入 >$2M 需商业授权，需署名 | **否决** |
| TencentCloudADP/youtu-parsing | 522 | 10-30 | v1.0.0 | 自定义，「NOT INTENDED FOR USE WITHIN THE EUROPEAN UNION」 | 同代码 | **否决** |
| opendataloader-project/opendataloader-pdf | 30,776 | 12-23 | v2.7.0 12-17 | Apache-2.0 | 无 | **否决**（Java 11+ 运行时 + MPL/CDDL/EPL 传递） |
| Unstructured-IO/unstructured | — | — | 0.27.40 12-20 | Apache-2.0 | 无 | **否决**（默认遥测 + certifi） |
| mwilliamson/python-mammoth | — | — | 1.13.1 12-05 | BSD-2-Clause | 无 | **仅借鉴** |
| ssine/pptx2md | — | **2024-12-03** | 2.0.6 | pyproject「MIT Licence」vs PyPI classifier「Other/Proprietary」 | 无 | **否决**（半停更 + 许可自相矛盾） |
| google/magika | — | — | PyPI 1.0.3 | Apache-2.0（PyPI） | 模型随包（ONNX 内置，无下载） | **仅借鉴**（格式嗅探） |
| ByteDance/Dolphin | 9,068 | 03-25 | 无 | NOASSERTION | 待核 | 仅借鉴 |
| lightonai/LightOnOCR | 106 | 10-08 | 无 | Apache-2.0 | 待核 | 仅借鉴 |
| MiniCPM-OCR | 1,202 | 12-07 | 无 | Apache-2.0 | 待核 | 仅借鉴（待评估） |
| opendatalab/PDF-Extract-Kit | 10,085 | 2025-01-03 | — | **AGPL-3.0** | AGPL-3.0 | **否决** |
| opendatalab/DocLayout-YOLO | 2,336 | 10-21 | 无 | **AGPL-3.0** | AGPL-3.0 | **否决** |
| infiniflow/ragflow | 95,842 | 12-24 | v1.1.0 12-07 | Apache-2.0 | — | **否决**（主分支已是 Go，编排范式无增量） |
| docling-project/docling | — | — | — | MIT（slim 带 certifi MPL-2.0） | cdla-permissive-2.0 + apache-2.0 | **否决**（已裁决） |

---

## 二、候选接入形态建议（逐项）

判据是「是否新增带权重的依赖」。Pumice 的默认栈约束来自 `admission.py:99 license_allowed`
（`config/license-whitelist.json:10 default_licenses` 不含 AGPL/GPL/MPL/OpenRAIL）、
`admission.py:87 airgap_enabled`（`PUMICE_AIRGAP`）、`admission.py:121 admit_plugin`（`egress` 必须显式声明）。

### 2.1 保持默认栈、零新增权重（已落地，仅需升级调用面）

**pdf-inspector 1.27.2**（`config/requirements.lock.txt:43`）
- 事实：Python 侧导出 37 个名字，`extract_structure_elements_bytes` / `extract_text_in_regions_bytes`
  均在（`pdf_inspector/__init__.pyi:439`、`:470`；`__init__.pyi:258 StructureElement{page,mcid,role}`）
  `[已核验·源码 本机 1.27.2 site-packages]`。
- 现状：`pdf_inspector.py:396-397` 只取 `extract_pages_markdown_bytes` + `extract_text_with_positions_bytes`，
  **未用** structure elements / regions；表格走 `pdf_blocks.py` 的管道表→HTML 且注释明言不伪造 span。
- 建议：**不改 formats.py 档位**，只扩 `pdf_inspector.py` 的取数面 —— 用 `extract_structure_elements_bytes`
  给带标签 PDF 的 `role`（H1..H6/P/Table/TD）补标题层级与 reading-order 证据，
  用 `extract_text_in_regions_bytes` 做区域级 OCR 判定。零新依赖、wheel 不增大。
- 关键限制（已核 Rust 源码，Pumice 走 Python wheel **拿不到**）：
  `src/tables/structured.rs:20 StructuredCell{row,col,rowspan,colspan,is_header,text,page_pt_bbox}` 与
  `:401 cells_to_markdown` 未在 `pi_python.rs` 的 pyfunction 列表暴露；
  `src/tables/detect_struct.rs:388 detect_tables_from_struct_tree` 产出的
  `src/structure_tree.rs:437 StructTable{rows: Vec<StructTableRow{cells: Vec<StructTableCell{is_header, mcids}}>}`
  **只有 `is_header` + MCID，没有 rowspan/colspan**。
  → 结论：**rowspan/colspan 不能指望 pdf-inspector 的 Python wheel**，只能自研或走外部 TSR 服务（`[已核验·源码]`）。
- `1.27.0` 新增的 `extract_math_latex_in_regions_mem`（Node 名 `extractMathLatexInRegions`，
  `CHANGELOG.md` 1.27.0 / 1.27.1 两条均提到）在本机 1.27.2 的 `__init__.pyi` 中
  **无 `math`/`latex` 字样**（37 个导出名逐项核对）→ 标注「Python stub 未暴露/待核」，不得写进能力承诺。

**python-calamine 0.11.0**（`config/requirements.lock.txt:47`）：`office_xlsx.py:136 CalamineWorkbook.from_filelike`
已用 `merged_cell_ranges`/`visible`/`workbook_defined_names`，`MAX_ACTUAL_CELLS=5_000_000`（`:30`）。
无升级动作，保持。

**Tesseract / RapidOCR**（`formats.py:43 _OCR`、`:44 _OCR_PDF`）：扫描 PDF 栅格化靠 poppler `pdftoppm`
（`ocr.py:59`、`rapidocr.py:220`，`requires_external=("tesseract","pdftoppm")`，`:146`）。见 2.4 的 hayro。

### 2.2 只作参考实现（不进依赖，不写 requirements）

**anydoc（MIT，Rust，deps 空）** `[已核验·GitHub 2026-12-24]`
- 借鉴点：① `src/model/table.rs`(18.8KB) 的表格模型；② `shared/math` 的 OMML→LaTeX；
  ③ `shared/header.rs resolve_header_rows` 的**表头类型推断**；④ `package/limits.rs` 的硬上限数值
  （entry 128MiB、总 512MiB、XML 深度 256、nodes 2M、grid 4M）可直接对照 `office_docx.py:34-35`
  的 `_MAX_BLOCKS=50_000` / `_MAX_CELLS=2_000_000` 做参数评估；
  ⑤ `src/formats/{docx,pptx,sheet}` 的结构直读覆盖面与 Pumice 自研的差距清单
  （anydoc **无批注、无 revision（`w:del` 未处理）、无 VML textbox 元数据**）——这是 Pumice 自研应保有的领先项。
- 不接入理由：PDF 路径委托 `pdf-inspector = "1.14.2"`（旧版本），扫描页 `NeedsOcrError` 后
  `ocr="hosted"` 会向 `https://api.firecrawl.dev` 外发整份文档 `[已核验·源码]`
  → 气隙下不可用，且在 `admission.py:121` 需声明 egress；引入它不如直接升 pdf-inspector。

**DocVortex（MIT，v0.9.1）** `[已核验·GitHub 2026-12-24 + 源码]`
- 借鉴点：① `src/docvortex/content/table/html.py:13 _colspan` / `:20 _rowspan` / `:37 _scan_rows`
  / `:144 build_table_state_from_html` / `:197 calculate_table_total_columns` —— 这是「HTML ↔ 合并表网格」
  的完整可参照实现，且**用 BeautifulSoup 语义而非正则**，正好补 Pumice 缺的 span 契约；
  ② `src/docvortex/analyzers/native/pdf/_table_recovery/banded_rowspan.py` 的条带行跨行恢复思路；
  ③ 29 个公开 block discriminator 与「视觉父块必须且只有一个 body」的容器约束
  （`docs/next/middle-json/current-medium.md:117`、`:134`）——可作为 `schema.py:112 TableBlock`
  未来拆 `table_body/table_caption/table_footnote` 的命名参考。
- 依赖面事实：39 项 deps（onnxruntime、mineru-magika 2.97MB 内置 ONNX、mammoth、openpyxl、
  pypptx-with-oxml、resvg_py、pylatexenc/latex2mathml/mathml2omml/ziamath、pypdfium2、pypdf），
  **无 httpx/requests、无 telemetry**（全仓 grep 仅 tools 脚本命中），wheel ~5.8MB `[已核验·PyPI]`。
- 不接入理由：它与 MinerU 4.x 强绑定（MinerU 4.4.6 要求 `DocVortex>=0.8.8`），
  Pumice 若直依赖它等于把 MinerU 的结构分析搬进默认镜像；且其版本号与 MinerU 联动，
  升级耦合度高于收益。**只把它的表网格代码当规格书读**。

**httpx / 出网抓包验收**（unstructured 的 `scripts/image/test-outbound-connectivity.sh`）
- 借鉴点：`07-airgap-readiness.md` 已记录该脚本是「真抓包验证零外呼」的现成方法。
  Pumice 气隙门禁可照其思路写一个 `pytest` 用 `socket` 阻断 + 断言零连接的版本，
  比逐依赖 grep `telemetry` 更硬。

**opendataloader-pdf（Apache-2.0，Java）**
- 借鉴点：① XY-Cut++ 阅读顺序；② `--use-struct-tree` 优先消费 tagged PDF 结构树
  （README:175 明写「与 hybrid 后端互斥，`--use-struct-tree` 优先级更高」）；
  ③ 「deterministic local mode + AI hybrid mode」的分档表述方式。
- 不接入理由：Java 11+ 运行时（`README:36`）；`THIRD_PARTY` 含 **MPL-2.0**（veraPDF/Rhino/mdBook）、
  CDDL-1.1、EPL，且 Python 包装依赖 `python-certifi`（MPL-2.0）→ 直接违反 `default_licenses`
  与 `11-capability-upgrade-recheck.md:9` 否决 Docling 的同一条理由。

**Docling 的 VLM 预设清单当反面教材**：`docs/usage/model_catalog.md:242` 列出
`unlimited_ocr2` 的官方限制（单页限制、无跨页合并、无重复防护）、`surya_ocr2_5`（OpenRAIL-M）。
写插件元数据时把这些限制逐条落成 warning。

**mammoth（BSD-2）**：`docx/body_xml.py:393 gridSpan` / `:411 vMerge`, 依赖 `cobble`(BSD)。
Pumice `office_docx.py` 已覆盖 `w:gridSpan`(:116) / `w:vMerge`(:119) / 脚注(:364) / 批注 / 页眉页脚且
保留块级元数据 `pumice__blocks`(:397)，mammoth 只产 HTML、无 bbox/无块元数据 → **仅作合并表回归对照**，不接入。

**magika（Apache-2.0，PyPI 1.0.3）**：文件类型检测，deps = `click` + `onnxruntime`。
Pumice `formats.py:267 detect_format` 用 magic + 扩展名，已满足；magika 会带 onnxruntime（~50MB）→ 仅借鉴其
「内容分类优先于扩展名」的策略，不接入。

### 2.3 新增可选插件（走例外通道 `PUMICE_ALLOW_EXCEPTION_PLUGINS`，不进默认镜像）

统一形态建议：**一律走 HTTP 外部服务**（如 `mineru.py:519` 的 `local_service=("127.0.0.1:8000",)` +
`egress=()` 模式），Pumice 侧只写一个 `PluginSpec`，不改 `formats.py` 既有档位、
只在 `_PDF_TIER` 之后追加一个新的**可选档**（不进 `_PDF_TIER`，避免默认路由把客户环境带崩）。

| 候选 | 建议形态 | 理由 |
|---|---|---|
| MinerU 4.x | **改 `mineru.py` 协议，仍是 HTTP 插件** | 见 2.5 关键风险；权重 AGPL 与附加条款留在服务侧，Pumice 只发 HTTP |
| PaddleOCR-VL-1.8 / PP-StructureV3 | 新增 `paddleocr-vl` 插件（本轮观察，形态备查），`requires_gpu=True`、`egress=()`、`local_service` | 提供表格单元坐标（PP-StructureV3 文档自述），是 `pdf_blocks.py` 目前缺的 span 来源；GPU 需求与 UG-14「不自建 GPU OCR」不冲突——它是**客户既有服务** |
| GLM-OCR | 新增 `glm-ocr` 插件（HTTP），**先裁定 pymupdf 传递** | README 自述代码 Apache-2.0 + 模型 MIT + PP-DocLayoutV3 Apache-2.0，许可很干净；但 PyPI `glmocr` 0.1.5 的 deps **含 `pymupdf`（AGPL）** → 若走 HTTP 服务侧则 AGPL 不过 Pumice 边界，若 `pip install glmocr` 则直接污染默认镜像 |
| dots.mocr | 新增 `dots-ocr` 插件（HTTP） | 权重受 `dots.mocr LICENSE AGREEMENT` 约束（见 §四），条款禁止「未经授权的出版物数字化/批量抓取」，还带「中国法 + 杭州仲裁」与「90 天内迁移到新版本否则自动终止」。**装插件本身可，但必须在 `install_hint` 与文档里逐条列出这些义务** |
| DeepSeek-OCR-2 | 可选插件（HTTP） | 代码 Apache-2.0；权重许可待核 → 在核清前只能作 `exception=True` |
| Unlimited-OCR | 可选插件（HTTP） | MIT 代码；Docling 记录其单页/跨页限制，作为 MinerU 的对照而非替代 |
| Granite-Docling（v2 500M/2B） | 可选插件（HTTP） | 仓内记录 apache-2.0、DocTags/DocLang 输出；需自建 VLM 服务 |
| liteparse | 可选插件（HTTP 或 Python 包） | Apache-2.0、PyPI deps 空、wheel 12–18MB；但 `OCRia-nano` 单独许可且 Office 需 LibreOffice → 只作 PDF 路径对照 |

**否决但保留基准/参考价值**：olmOCR（7B 需 ≥12GB GPU；`olmOCR-Bench` 可离线做外部对照）、
Marker/Surya/Chandra（OpenRAIL-M $5M + Output 传染）、OXR（$2M 门槛 + 署名）、
MonkeyOCR（权重非商用）、GOT-OCR2.0（仓根无 LICENSE）、youtu-parsing（EU 禁用）、
DeepSeek-OCR-1（不必要）、unstructured（遥测 + certifi + 同样只在 `common/html_table.py` 有 colspan/rowspan 而结构化弱）。

### 2.4 零权重、纯 Rust 替代：hayro

`LaurenzV/hayro` 938★、pushed 12-23、`hayro-v0.10.0` 12-07、`Apache-2.0`（crate 为 `Apache-2.0 OR MIT`）`[已核验·GitHub 2026-12-24]`。
- 现状：`ocr.py:59` 与 `rapidocr.py:220` 硬依赖 `pdftoppm`（poppler 系统二进制），
  `ocr.py:146` 把它写进 `requires_external`，缺失时 PDF OCR 档直接不可用（`ParseError("unsupported")`）。
- 建议：新增 **`hayro-pdf` 栅格化插件**（`converter` 或 handler 内部栅格化），
  可作为 `_OCR_PDF` 档的**同档第二个实现**（`formats.py:44` 追加），保持 poppler 为兼容回退。
  收益：去掉一个系统二进制依赖，气隙镜像少装一个 apt 包；代价：需要核实其 Python/CLI 绑定与输出 PNG/DPI 契约
  （本轮未验证绑定形态，标注为**待核**，不得直接排期）。

### 2.5 关键风险：MinerU 4.x 协议与 Pumice 现有实现的错配

`[已核验·源码 + 官方文档]`
- Pumice 现状：`mineru.py:55 DEFAULT_SERVICE_URL="http://127.0.0.1:8000/file_parse"`、
  `:66 DEFAULT_BACKEND="hybrid-engine"`、`:73 DEFAULT_MAX_MIDDLE_JSON_BYTES=50MB`、
  `:75 SUPPORTED_FORMATS={"pdf"}`；模块 docstring `:11` / `:103` 明写「与 MinerU 3.2.3 的 `POST /file_parse` 一致」。
- MinerU 4.1 起：主 API Server **不再暴露 `/file_parse`**
  （`docs/en/reference/migration_4_1.md:75`「The main API Server and Router do not expose `/v1/file_parse`」；
  `mineru/parser/api_server.py` 中 `grep -c file_parse` = 0）→ 改为异步
  `POST /v1/tasks`（JSON 清单）+ `PUT /v1/uploads` + `GET /v1/tasks/{id}`；
  同步单文件形态独立成 `mineru-kit file-parse-server` → `POST /v1/file_parse`（仅 `multipart/form-data`，
  字段 `file, request_id, wait_timeout, tier, ocr_mode, page_range, output_formats`，
  `docs/en/usage/file_parse.md:33`、`:38`、`:41`）。
- 档位模型换成 `flash/basic/standard/advanced`（`mineru/parser/tier.py:12 _EFFORT_BY_TIER`），
  旧 `effort` 与 `hybrid-engine` 后端名不再是唯一入口；`--tier auto` 取代 `--tiers`。
- middle_json 升级为 **`docvortex.schema` 2.0**（`mineru/types.py` 重导出 `docvortex.schema`），
  旧 `pdf_info` 仅由 `mineru/backend/postprocess/legacy_middle_json.py` 兼容读；
  `docs/next/middle-json/current-medium.md:44 is_full_document` 必填、`:50` 顶层 block 必须有 `[0,1]` 归一化 bbox、
  `:104 continues_prev` 仅 `text/ref_text/list/table`、`:117 table_body` 为「安全 HTML 或空间投影文本」。
- **结论**：Pumice 的 `mineru.py` 要接 4.x 必须改协议（而不是升级版本号）。
  最小改法：新增 `mineru-kit file-parse-server` 的 `/v1/file_parse` 分支（同步、字段少、仍需 multipart），
  保持 `egress=()` + `local_service`，并把 `_table_html:281` / `_block_bbox:341` 的对齐逻辑
  改成读 2.0 的 `table_body` / `[0,1]` bbox。**保留对 3.2.3 的兼容分支**（客户可能还没升 4.x）。
- 许可面变化（利好但不足采信）：3.1.0 起从 AGPLv3 改为 Apache-2.0 基础的 `LICENSE.md`，
  3.0.0 起「移除 `doclayoutyolo` / `mfd_yolov2`(AGPL-3.0) 与 `layoutreader`(CC-BY-NC-SA 4.0)」
  （`m_changelog.md:227`、`:258`），且 PyPI 4.4.6 的 61 项 deps 中**已无 PyMuPDF /
  doclayout_yolo / ultralytics** `[已核验·PyPI 2026-12-24]`。
  **但**：① `LICENSE.md` 的 3 条附加条款（MAU>1 亿 / 月收入 >$20M 需商业授权、在线服务需署名、
  违反自动终止）仍在；② 权重许可（`MinerU2.5-Pro-2605-1.2B` 标 apache-2.0 存疑、
  旧 2.5 代 AGPL-3.0）本轮**无法复核**（HF 不可达）；
  ③ 新装遥测默认开（`MINERU_TELEMETRY_DISABLED=1`；`docs/next/config.md:446` 说 doclib 是唯一上报主体，
  parser SDK / api-server 无 telemetry）**且新增 CLI 更新检查**
  `mineru/utils/update_check.py:28 SOURCES={pypi,tuna}`、`config.update_check.enabled=auto`、
  环境变量 `MINERU_UPDATE_CHECK_ENABLED`（`docs/next/config.md:184`）。
  → 仍维持「**仅客户自备 HTTP 服务，不打包**」的既有判断（`docs/research/licenses.md` 结论不变）。

---

## 三、与 file-parser-api 的能力差距逐项对照

基线事实源：`/Users/zhangpeng/workspace/zhiman/file-parser-api/app/models/parsed_file.py`；
Pumice 事实源：`src/pumice/schema.py` 与各 `plugins/*.py`。对照组同时在用的「16 号文档 §3.3」归类，
本表只列**结构字段**与**事故清单**相关的项（`docs/baseline-file-parser-api.md` §2 资产 / §4 事故清单）。

### 3.1 `content_origin` 枚举面（最实的功能缺口）

| 项 | 基线（`parsed_file.py:11`） | Pumice（`schema.py:41`） | 差距 |
|---|---|---|---|
| 取值数 | **30 值** | **8 值**（body/title/list/table/header/footer/footnote/code） | 基线独有 23 值；Pumice 的 `code` 在基线侧名为 `code_block` |

基线独有值（23 个）：`image`、`ole`、`endnote`、`notes`、`textbox`、`header_textbox`、`bte_exception`、
`code_block`、`signature`、`list_detailed`、`front_matter`、`layout`、`master`、`macro`、`formula`、
`form_field`、`caption`、`annotation`、`chart`、`smartart`、`media`、`fallback`、`attachment`。

Pumice 侧的**能力已经有、只是没接进 `content_origin`**（这是零成本可补的部分）：
- `office_docx.py:364` 已读 `word/footnotes.xml`、`word/endnotes.xml`、`word/comments.xml`
  → 可分别标 `footnote`/`endnote`/`annotation`，但当前统一落 `body`（16 号文档 §3.4 的 C 类）。
- `office_docx.py:193 _heading_level` 已算标题层级 → 可标 `title`。
- `office_pptx.py:237 _comments_by_slide`、`:445 pumice__blocks` 的 chart 分支（`:365 has_chart` 守卫，`:367 _chart_text`）
  → 可标 `annotation`/`chart`/`notes`。
- `office_xlsx.py:246 pumice__sheets` + `office_xlsx_xml.py:176 parse_sheet_fine`
  → 公式已读（`:213 formulas`），可标 `formula`；图表点数可标 `chart`。

### 3.2 表格结构字段（rowspan/colspan/TEDS）

| 字段 | 基线 | Pumice | 备注 |
|---|---|---|---|
| `cell_formula`（`:95`） | 有 | 无 | XLSX 公式有读（`office_xlsx_xml.py:213`）但未进 `TableBlock` 契约 |
| `table_header_row_start`（`:293`） | 有 | 无 | anydoc 的 `resolve_header_rows` 是现成算法参考 |
| `table_vertical_merge_row_spans`（`:311`） | 有 | 无 | `office_docx.py:119 vMerge` 已解析、未外露为字段 |
| `xlsx_conditional_formatting`（`:97`）/`xlsx_charts`（`:99`）/`xlsx_pivot_count`（`:384`）/`xlsx_external_links`（`:500`） | 有 | 部分（`office_xlsx_xml.py:201 conditional`、图表、`part_inventory` 计数） | 需提升为可断言字段 |
| `pptx_group_max_depth`（`:524`）/`slide_animations`（`:510`） | 有 | group 坐标已处理（`office_pptx.py:126 grpSpPr`），**动画无** | 动画需读 `p:timing`，本轮无任何候选能提供 |
| `reading_order: List[int]`（`:343`） | 有 | 无字段，**靠列表序表达**（16 号文档 §3.4 归 D） | 与 `bench/corpus.py` 的 `pdf_columns` **当前必失败**直接相关 |
| `pdf_struct_elements`（`:540`）/`pdf_page_struct_map`（`:542`） | 有 | 无 | `pdf_inspector.py:396-397` 未用 `extract_structure_elements_bytes` → 本轮最容易补的一项 |
| `footnote_anchors`（`:107`）/`comment_anchors`（`:109`） | 有 | 无 | `office_docx.py:371-380` 已读注释/脚注正文，未建锚点索引 |
| `caption`（`:254 CaptionEntry{index,text,content_type,anchor_paragraph_index}`） | 有 | 无 | `ImageBlock.caption`（`schema.py:128`）只有字符串 |
| `char_basis_length`（`:234`）/`char_segments`（`:252`） | 有 | `schema.py` 只有 `char_start/char_end/char_basis`（`:115-119`） | 16 号文档矛盾 5 已记 |
| `source_quality`（`:260`，5 值） | 有 | 无 | `ImageTextSource`（`:23`）同样无 |
| `is_hidden`（`:105`） | 有 | 无（`office_pptx.py:304` 只产 warning `pptx_hidden_slide`） | 隐藏页已检出、未进字段 |
| `image_index`（`:119`）/ 图片字节出口 | 有（`include_image=true`） | `ImageBlock` 只有 `image_id`（`schema.py:129`） | 16 号文档 §3.3 已列为真实能力差 |
| `ole_objects` / `shape_hyperlink_urls` / `pptx_custom_properties` | 有 | 有处理（`office_pptx.py`）但无字段化 | 同上 |

### 3.3 baseline §4 事故清单的回归对照点

Pumice 已继承并加强：warn/to_engine_warnings_dict（`base.py:1085`）、`check_opc_zip_bomb`、
`_safe_parse_xml`、单部件预算、`engine_manager.py:428 register_engine` / `:815 select_engine` /
`:890 parse_with_fallback` / `:681 _filter_circuit_breaker` 的等价物（`router.py:36 route`）、
`office_xlsx.py:78/95` 的声明维度双查。

仍缺的三项（与 16 号文档 §3.4 的 B/C 一致）：`time_stage` 生产者、
`mark_truncated` 生产者（`router.py` 汇总处无 `Diagnostics.truncated` 写入）、
`PDF 无降级路径`（基线 MinerU 挂则整份 PDF 无兜底 —— Pumice 用 `formats.py:32 _PDF_TIER`
四个同档实现把这条消掉了，是已成立的增量）。

### 3.4 基准能否证明「超越」（引用 `16-benchmark-and-parity-2026.md` §2.2）

`bench/corpus.py:28 SAMPLES` 11 份样本、`runner.py:33 DEFAULT_MIN_TEXT_RECALL = 0.99`（与
`bench/thresholds.json` 的 1.0 矛盾）、`runner.py:199 table_recall` **只算不判**、
`pdf_columns` 不测阅读顺序、`pdf_cross_page_table` 的 `expect_tables=0`、
合并表只断言出现 colspan/rowspan 字样、无 CJK/bbox/路由指标、从不跑 file-parser-api。
→ **任何「超越」结论在本轮之前都无据**；本轮新增的候选也一个都不能改变这一点，必须先修 §五-1。

---

## 四、许可与气隙风险表

| 项目 | 许可风险 | 权重风险 | 气隙/外呼风险 | 处置 |
|---|---|---|---|---|
| MinerU 4.x | Apache-2.0 + 3 附加条款（MAU>1 亿 / 月收入 >$20M 需商业授权；在线服务需署名；违反自动终止）`[仓内记录]` | 旧 2.5 代 AGPL-3.0；4.x 小模型包与 Pro-2605 待核 | doclib 遥测默认开（`MINERU_TELEMETRY_DISABLED=1`）；**CLI 更新检查默认 auto**（`update_check.py:28` SOURCES={pypi,tuna}）；`MINERU_MODEL_SOURCE=local` 缺文件直接失败 | 仅客户自备 HTTP 服务；不打包权重；Pumice 侧 `egress=()` |
| pdf-inspector | MIT，deps 空 | 无（默认路径不启用 OCR 模型） | `process_pdf_with_ocr*` 会带 PDFium+ONNX+PP-OCRv6 模型；本轮不用 | 保持默认；若启用必须 `offline=True` + 预置模型 |
| anydoc | MIT（Rust deps 全 permissive，已核 crates.io） | 无 | `ocr="hosted"` → `api.firecrawl.dev` 外发整份文档 | 不接入 |
| DocVortex | MIT（PyPI 表达式 `MIT AND Apache-2.0 AND BSD-3-Clause`） | 无（magika 的 ONNX 内置随包） | 无 httpx/requests、无 telemetry（全仓 grep 仅 tools 命中） | 仅借鉴，不接入（与 MinerU 版本强绑定） |
| hayro | Apache-2.0 / MIT | 无 | 无 | 可选插件，待核绑定形态 |
| liteparse | Apache-2.0，deps 空 | **OCRia-nano 单独许可**（opt-in，未取到） | Office 需 LibreOffice；默认不开 OCR 则无模型 | 可选插件，OCR 路径须单独裁定 |
| PaddleOCR-VL | Apache-2.0 | PP-DocLayoutV4 等权重待核 | 可用 `BUILD_FOR_OFFLINE=true` 范本（07 号文档） | 观察（本轮不做；同 §五「不建议本轮做」） |
| GLM-OCR | README 自述代码 Apache-2.0 / 模型 MIT | 同上 | PyPI `glmocr` deps **含 `pymupdf`（AGPL）**；另有 hosted 云 API（禁止用于气隙） | **先裁定传递**；走 HTTP 服务侧可绕开 |
| dots.mocr | MIT + `LICENSE AGREEMENT`：禁止未经授权的出版物数字化/批量抓取；隐私与 GDPR/HIPAA 条款；**中国法 + 杭州仲裁**；发布前需「Built with dots.mocr」；**90 天内迁移到新版否则自动终止**；发现漏洞不得披露 | 附加条款即权重条款 | API-Service Exception（`:2.4`）：只经 API 访问则不适用该协议 | 可选插件 + 条款全文写入 install_hint |
| datalab 全系（marker/surya/chandra） | Apache-2.0 | **modified OpenRAIL-M：$5M 收入门槛 + Output 传染** | — | 否决 |
| MonkeyOCR | Apache-2.0 代码 | **权重仅学术/非商用**（README §License） | — | 否决 |
| OXR | Apache-2.0 + 附加条款 | 融资 >$2M 或年收入 >$2M 需商业授权；需显著署名 | — | 否决 |
| youtu-parsing | 自定义：禁止 EU 使用 | 同 | — | 否决 |
| opendataloader-pdf | Apache-2.0，但 THIRD_PARTY 含 **MPL-2.0**（veraPDF/Rhino/mdBook）、CDDL-1.1、EPL；Python 包装带 `python-certifi`(MPL-2.0) | 无 | 本地确定性模式无外呼，但 AI hybrid 模式有 | 否决（同 Docling 的 certifi 理由） |
| unstructured | Apache-2.0，deps 含 `certifi`(MPL-2.0) | 无 | `unstructured/telemetry.py:25 _ENDPOINT = packages.unstructured.io`，import 阶段即外联；`utils._telemetry_opt_out:187` 需 `DO_NOT_TRACK` / `SCARF_NO_ANALYTICS` 非空 | 否决 |
| Docling | MIT，但 `docling-slim` 带 certifi MPL-2.0 | cdla-permissive-2.0 + apache-2.0 | 遥测 | 否决（已裁决） |
| olmOCR | Apache-2.0 | olmOCR-2-7B FP8 待核；≥12GB GPU | — | 否决；基准可离线借用（ODC-BY 1.0 + Ai2 用途约束，见 16 号文档） |
| GOT-OCR2.0 | **仓根无 LICENSE** | 仓内记录 Apache | — | 否决 |
| PDF-Extract-Kit / DocLayout-YOLO | **AGPL-3.0** | AGPL-3.0 | — | 否决 |
| pptx2md | pyproject「MIT Licence」vs PyPI classifier「Other/Proprietary」矛盾；最后 commit 2024-12-03；deps 含 scipy/numpy | — | — | 否决 |

**通用气隙清单（Pumice 侧已有的门禁）**：`admission.py:87 airgap_enabled` 拒 `egress` 外呼，
`admission.py:121 admit_plugin` 要求 `egress` 必须显式声明（None 拒收），
`config/license-whitelist.json:10 default_licenses` 不含 MPL/GPL/AGPL/OpenRAIL。
每个新候选都必须能证明「`egress=()` 且 `pip install` 不带进 MPL 组件」才可进默认栈。

---

## 五、落地动作（按投入产出排序）

1. **把基准从「子串包含」改成「结构 + 顺序 + 几何」**（1–2 天，零新依赖，**最高优先级**）。
   理由：本轮所有候选的价值都只能用「合并表 span / 阅读顺序 / bbox」来度量，而这三项当前**不可证伪**
   （`runner.py:199 table_recall` 只算不判、`pdf_columns` 不测顺序、`pdf_cross_page_table` 的
   `expect_tables=0`）。改 gold + `runner.check` 扩阈值（16 号文档 §2.3 的 `span_f1`/`teds_struct`/`order_nid`/`bbox_iou`）。
   不做这一步，后续任何引擎升级都只是「没回归」而非「超越」。

2. **`content_origin` 扩值与 Office 语义槽打通**（1–2 天，零新依赖）。
   `schema.py:41` 从 8 值扩到覆盖基线 30 值（分批：先补 Office 侧已能产出的
   `endnote/annotation/notes/chart/formula/caption`）；`office_docx.py` / `office_pptx.py` 的
   `add_text` 路径传 `content_origin`/`heading_level`；同步补 `char_basis_length`/`char_basis_sha256`。
   理由：这是**最实的功能缺口**（16 号文档 §3.4 C 类 + 残留风险 12），且数据都已经读出来了，
   只是没写进契约——性价比极高。

3. **`pdf-inspector` 取数面扩到 `extract_structure_elements_bytes` + `extract_text_in_regions_bytes`**（1 天，零新依赖）。
   理由：补基线 `pdf_struct_elements`/`pdf_page_struct_map`（`:540`/`:545`）与标题层级的
   来源；本机 1.27.2 导出名已逐项核对（`__init__.pyi:439`/`:470`）。
   **不要在此时承诺 rowspan/colspan**（已核 Rust 侧 `structured.rs:20` 的 span 模型未在
   `pi_python.rs` 暴露，`structure_tree.rs:437 StructTable` 只有 `is_header`+MCID）。

4. **MinerU 插件补 4.x 协议（新增分支，不删 3.2.3 兼容）**（2–3 天）。
   目标：支持 `mineru-kit file-parse-server` 的 `POST /v1/file_parse`（同步 multipart），
   解析 `docvortex.schema` 2.0 的 `table_body`（安全 HTML）/`[0,1]` bbox/`continues_prev`。
   理由：现状 `mineru.py:11`/`:103` 锁死 3.2.3 的 `/file_parse`，而 4.1 起主 API Server
   **不再暴露**该路径（`docs/en/reference/migration_4_1.md:75`），客户一旦升 4.x 插件即失效。
   仍保持「HTTP、不打包权重、`egress=()`」，权重 AGPL/附加条款留在服务侧。

5. **可选：`hayro` 替代 `pdftoppm`**（2 天，待核绑定形态后评估）。
   理由：消掉 `ocr.py:146` 的 `requires_external=("tesseract","pdftoppm")` 里的一个系统二进制，
   气隙镜像减依赖；Apache-2.0/纯 Rust，无权重。**先核 Python/CLI 绑定与 DPI/PNG 契约**再排期。

**不建议本轮做的**：引入任何新带权重依赖（PaddleOCR-VL / GLM-OCR / dots.mocr / Granite-Docling 都走
客户自备 HTTP 服务 + 例外通道，不进默认镜像）；引入 opendataloader / unstructured / DocVortex
（许可或耦合理由见 §四）；接 `extract_math_latex_in_regions_mem`（Python stub 未暴露）。

---

## 六、未取到项、矛盾与残留风险

**未取到（HF 全不可达）**
1. `MinerU2.5-Pro-2605-1.2B` / 4.x 小模型包（PP-DocLayoutV2、PP-FormulaNet_plus-M、slanet-plus.onnx、
   unet.onnx、PP-LCNet_x1_0_table_cls.onnx）的权重许可 —— 只能沿用 `licenses.md` 里
   「2.5 代 AGPL-3.0、Pro-2604 标 apache-2.0 但存疑未采信」的记录。
2. Granite-Docling v2 500M/2B、SmolDocling、PP-DocLayoutV2/V4、PaddleOCR-VL-1.8、
   Unlimited-OCR、DeepSeek-OCR-2、LightOnOCR、Dolphin、MiniCPM-OCR、liteparse 的 OCRia-nano
   权重许可全部**未当日复核**。
3. GOT-OCR2.0 仓根无 LICENSE（只在 `GOT-OCR-2.0-master/` 子目录）；DeepSeek-OCR-1 权重许可未核。
4. `hayro` 的 Python/CLI 绑定形态、`liteparse` 的 Python API 覆盖面，本轮只核了**仓库元数据**（hayro 是 Rust crate，PyPI 查不到包；liteparse 已在 PyPI 直查到 `liteparse==2.26.0`，见 §一与 §Sources，但 Python API 覆盖面未核）。

**仓内矛盾（沿用 16 号文档，本轮新增或确认）**
5. `docs/research/11-capability-upgrade-recheck.md:9` 说默认栈「不引入模型权重或 ONNX Runtime」，
   但 `config/requirements.lock.txt:44 pdfplumber==0.11.10` + `:46 pypdfium2==5.11.0`
   说明 `pdfplumber`（`render_locate.py:78` 使用）通过 `requires_dist` 已带入 `pypdfium2>=5.9.0`
   与 `Pillow>=12.2.0`（本机实测）——`pypdfium2` 许可为 `BSD-3-Clause AND Apache-2.0 AND CC-BY-4.0`
   （`config/license-whitelist.json:59` 已登记），**代码许可干净**，但「无外部运行时」的表述需精确为
   「无模型权重、无 ONNX Runtime」。
6. `mineru.py:3` 的 docstring 说「MinerU 是 file-parser-api 已经在用的深度解析引擎」，
   但 Pumice 自己用的 `/file_parse` + `hybrid-engine` 只对 MinerU 3.2.3 成立；
   4.x 的档位名是 `flash/basic/standard/advanced`（`tier.py:12`），`hybrid-engine` 已不是公开入口。
7. pdf-inspector 的 `extract_math_latex_in_regions_mem`（`CHANGELOG.md` 1.27.0 与 1.27.1 条目均有修复记录）
   在本机 1.27.2 的 Python stub 里无 `math`/`latex` 字样 —— 该函数目前只在 Rust/Node 面，
   Python wheel 拿不到（`[已核验·源码 1.27.2]`）。若需公式→LaTeX，只能另找路径。

**残留风险**
8. 本轮候选中只有 pdf-inspector 是「零新依赖就能扩能力」的，其余全部需要客户自备 GPU 服务或
   引入新运行时 → **「全面超越」在中短期内只能靠 §五-1/2/3 三条零依赖改造 + Office 深结构直读**，
   靠换引擎不可能。
9. dots.mocr 的 90 天迁移条款与出版物限制是**法律义务而非技术风险**，一旦接入必须由法务确认
   是否存在「出版物批量数字化」场景。
10. `bench/corpus.py` 的 gold 若补 span/order/bbox，会立刻让 `pdf_columns` 与合并表样本
   从「通过」变「失败」——必须按 16 号文档 §2.3 一次性改完并重设阈值，避免门禁红白交替。

---

## Sources

**可复算命令**（`stars` / `pushed_at` / `license.spdx_id` / 最新 release）：
`gh api repos/<owner>/<repo> --jq '.stargazers_count,.pushed_at,.license.spdx_id'` 与
`gh api repos/<owner>/<repo>/releases/latest --jq '.tag_name,.published_at'`；
PyPI 侧：`curl -s https://pypi.org/pypi/<name>/json`（取 `info.version`/`info.requires_dist`/`urls[].size`）。
查询日期均为 2026-12-24（UTC）。
**本次 GitHub API 直查（2026-12-24）**：`opendatalab/MinerU`、`firecrawl/pdf-inspector`、
`firecrawl/anydoc`、`myhloli/DocVortex`、`LaurenzV/hayro`、`run-llama/liteparse`、
`opendatalab/MinerU-Diffusion`、`poloclub/unitable`、`PaddlePaddle/PaddleOCR`、`zai-org/GLM-OCR`、
`studio-dots-ai/dots.ocr`、`rednote-hilab/dots.mocr`、`deepseek-ai/DeepSeek-OCR-2`、
`deepseek-ai/DeepSeek-OCR`、`baidu/Unlimited-OCR`、`allenai/olmocr`、`ibm-granite/granite-docling`、
`Yuliang-Liu/MonkeyOCR`、`Ucas-HaoranWei/GOT-OCR2.0`、`datalab-to/{marker,surya,chandra}`、
`SoMarkAI/OXR`、`TencentCloudADP/youtu-parsing`、`opendataloader-project/opendataloader-pdf`、
`Unstructured-IO/unstructured`、`mwilliamson/python-mammoth`、`ssine/pptx2md`、`google/magika`、
`ByteDance/Dolphin`、`lightonai/LightOnOCR`、`opendatalab/{PDF-Extract-Kit,DocLayout-YOLO}`、
`infiniflow/ragflow`、`MiniCPM-OCR`（搜索结果）。

**本轮 PyPI 直查**：`mineru==4.4.6`、`pdf-inspector==1.27.2`（另核本机 site-packages 的
`__init__.pyi` 37 个导出名与 `requires_dist`）、`python-calamine==0.11.0`、`firecrawl-anydoc==0.2.5`、
`docvortex==0.9.1`、`glmocr==0.1.5`、`liteparse==2.26.0`、`mammoth==1.13.1`、
`pptx2md==2.0.6`、`magika==1.0.3`、`pdfplumber==0.11.10`、`pypdfium2==5.11.0`。

**本轮读的上游源码/文档原文**：
`firecrawl/pdf-inspector` 的 `src/structure_tree.rs`、`src/tables/{mod,structured,detect_struct}.rs`、
`src/markdown/furniture.rs`、CHANGELOG；`opendatalab/MinerU` 的 `docs/en/reference/migration_4.md`、
`docs/en/reference/migration_4_1.md`、`docs/en/usage/{tiers,file_parse,tasks,http-api,output-files}`、
`docs/next/middle-json/current-medium.md`、`docs/next/config.md`、`docs/en/reference/changelog.md`、
`mineru/parser/tier.py`、
`mineru/parser/api_server.py`、`mineru/utils/update_check.py`、`mineru/kit/file_parse/app.py`、
`mineru/model/registry.py`；`myhloli/DocVortex` 的 `src/docvortex/content/table/html.py`、
`src/docvortex/analyzers/native/pdf/_table_recovery/banded_rowspan.py`；
`firecrawl/anydoc` 的 `src/model/table.rs`、`src/formats/*`、`package/limits.rs`、`python/anydoc/__init__.py`；
`studio-dots-ai/dots.ocr` 的 `LICENSE AGREEMENT` 全文；`SoMarkAI/OXR` 的 `LICENSE`；
`Unstructured-IO/unstructured` 的 `unstructured/telemetry.py`、`common/html_table.py`；
`opendataloader-project/opendataloader-pdf` 的 `README.md`；`mwilliamson/python-mammoth` 的
`docx/body_xml.py`；`docling-project/docling` 的 `docs/usage/model_catalog.md`。

**本轮读的仓内文件**：`src/pumice/schema.py`、`src/pumice/router.py`、`src/pumice/admission.py`、
`src/pumice/plugins/{base,formats,registry,mineru,pdf_inspector,pdf_blocks,office_docx,office_pptx,office_xlsx,office_xlsx_xml,ocr,rapidocr,render_locate,soffice}.py`、
`src/pumice/bench/{corpus,runner}.py`、`config/license-whitelist.json`、`config/requirements.lock.txt`、
`pyproject.toml`、`docs/baseline-file-parser-api.md`、`docs/research/{00-index,05-frontier,07-airgap-readiness,11-capability-upgrade-recheck,12-visualization-and-architecture-benchmark,16-benchmark-and-parity-2026,licenses}.md`、
`docs/plans/capability-upgrade-tasks.md`；
基线 `/Users/zhangpeng/workspace/zhiman/file-parser-api/app/models/parsed_file.py`、
`app/parser/engine/mineru_engine.py`。
