# 19 · `file-parser-api` 真实能力逐项审计与「全面超越」判据（2026-12-25）

用途：把 `file-parser-api` 的**代码事实**（不是文档声称）逐项审计一遍，对回 Pumice 现状，
给出「全面超越」的可复现判据。

**取证方式**：全部结论来自本次逐文件读的源码与**实际运行**。对标仓
`/Users/zhangpeng/workspace/zhiman/file-parser-api`（分支 `main`，HEAD `faf84fa`，2026-11-24，
工作树干净，仅 `.pi/`、`.playwright-mcp/`、`catalog/` 未跟踪）。字段写入面用 AST 全量扫描
（40 个 `app/**/*.py` 全部可解析，0 个 SyntaxError）+ 命名变量→sink 数据流追踪；
Pydantic 行为用该仓 `.venv`（Python 3.11.14 / pydantic 2.11.7）**实跑**验证。
Pumice 侧读 `src/pumice/**`、`tests/**`、`bench/thresholds.json`、`.github/workflows/ci.yml`，
并实跑 `detect_format` / `format_for_extension` / `is_encrypted_container` / `parse_txt`。

证据分级：`[已核验·源码]` 读到行号 / `[已核验·实跑]` 本次运行输出 /
`[文档声称]` 上游写了未实跑 / `[推断]`。

---

## 一、结论摘要

| # | 结论 | 档 |
|---|---|---|
| 1 | 对标仓 `app/` 实测 **40 个 .py、61,548 行**；`ParsedFileMetadata` 实测 **205 个注解字段**（197 个 `Optional`），不是基线文档写的「210+」 | 已核验·源码 |
| 2 | **205 个字段里只有 185 个有写入点，20 个是纯死字段**（`slide_animations` / `slide_layout_names` / `table_cell_types` / `xlsx_pivots` 等）。其中 6 个的采集器**写完了但没接线**（`_extract_slide_layout_names` 零调用者；`_collect_xlsx_workbook_level_metadata` 的结果算出来后无人写入 metadata） | 已核验·源码 |
| 3 | **未声明字段能绕过 schema 落到响应 JSON**：`_validate_model_copy_update` 对未声明 key 直接 `continue`（`parsed_file.py:577-578`），`model_copy` 不重跑 validator ⇒ `ppt_company` / `ppt_manager` / `ppt_template` / `ppt_keywords` / `ppt_description` / `picture_alt_text` 实测出现在 `model_dump_json()`。这与该仓自己写的「Rust 侧 strict 反序列化会整批失败」注释**直接冲突** | 已核验·实跑 |
| 4 | **基线 §3.3「引擎选择双路径重复」在 HEAD 已修复**：`select_engine`（`:848`/`:864`）与 `parse_with_fallback`（`:1111`/`:1122`）都走 `_filter_circuit_breaker` + `_build_capable_pool`。但 `select_engine` **生产零调用者**（只有测试调），真正跑的只有 716 行的 `parse_with_fallback` | 已核验·源码 |
| 5 | **基线 §2.1 列为「最值得继承」的两项是死代码**：`time_stage` 生产零调用者（`base.py:1160` 定义 + `:1165` docstring 示例，全仓无 `with ctx.time_stage(...)`）；`to_engine_warnings_dict` 零调用者。`warn`（18 处）与 `mark_truncated`（16 处）是真的在用 | 已核验·源码 |
| 6 | **PDF 是单一引擎、零降级**：`EngineType` 枚举只有 `MINERU`（`engine/base.py:46-48`），`should_fallback_to_local('pdf')` 硬编码 `False`（`engine_manager.py:2241`）。MinerU 不可达时 PDF 100% 硬失败——**气隙环境下对手没有可用路径** | 已核验·源码 |
| 7 | **对标仓不支持独立图片**：`test_factory_photo_extension_returns_none`（`tests/parser/test_parser_format_matrix.py:316-320`）断言 `get_parser("image/png") is None`。Pumice 有 6 个图片格式 id + OCR 档 —— 这是**格式覆盖上的净领先**，不是差距 | 已核验·源码 |
| 8 | **Pumice 领先项**：22 格式 id（对 10 个 dispatch 分支）、16 插件可插拔 + 按页降级 + 引擎×格式熔断、schema 1.2.0 版本化、队列/批量/SSE/取消/幂等、鉴权 + 多租户、子进程隔离 + 内存 watchdog、8 个质量指标 + 真 OTel span、零内容判失败、SBOM/许可/气隙 CI 门禁 | 已核验·源码 |
| 9 | **Pumice 真实缺失（按投入产出排序）**：① PDF 业务保真 8 类（outline/批注/AcroForm/附件/签名/JS/线性化/Tagged）+ 文档页标签 + `/Info` 8 字段；② DOCX 修订跟踪/域代码/文本框/OLE/SmartArt/chart；③ `.doc`/`.xls`/`.ppt` 原生 OLE 直读；④ Office 内嵌图 OCR；⑤ 图片字节出口；⑥ docx/pptx 文档属性；⑦ 文本编码探测；⑧ JSON/YAML/XML 格式；⑨ CSV 表格化；⑩ 引擎层重试；⑪ URL scheme 白名单 | 已核验·源码 |
| 10 | **「全面超越」目前不能宣称**：`pumice-bench` 只跑自造语料、从不跑对标仓；公开基准一次未跑；且 Pumice 的 `content_origin` 只有 11 值（对 30 值）、无 `source_quality`、无 `reading_order` 字段、无 `char_basis_length/sha256`——**语义槽窄于对手** | 已核验·源码 |

---

## 二、审计对象与第二副本判定

| 项 | `zhiman/file-parser-api`（审计对象） | `orca/file-parser-api/turban` |
|---|---|---|
| 性质 | 主仓工作树 | **同一仓的 git worktree**（`.git` 指向 `zhiman/.../.git/worktrees/54416-…`） |
| 分支 / HEAD | `main` / `faf84fa`（2026-11-24） | `zhangpeng/turban` / `f2d2d5e`（2026-11-03） |
| 与 main 关系 | — | **落后 1351 个提交、领先 0**（`git rev-list --left-right --count`） |
| `app/` 行数 | 61,548 | 61,293 |
| `test_*.py` | 558 | 550 |
| 工作树 | 干净（3 个未跟踪目录） | 干净 |

**判定：orca 副本更旧，不是更新版，也不是不同实现。** 它缺 2026-11-18 之后的一批修复，最显眼的是
**解析并发准入闸**（`text_extraction.py:44-67` 的 `_PARSE_INFLIGHT` + `PARSE.MAX_CONCURRENCY` → 503 背压）
在 orca 副本里完全不存在；`tests/test_real_parse_contracts.py`（331 行）、`scripts/coverage_gate.py`、
`scripts/MINERU_FORCED_OFFICE_PARSING.md` 也在 main 上被删/新增。**本报告一律以 `main@faf84fa` 为准。**

---

## 三、端点与参数实测清单

路由注册：`app/main.py:274-277`（4 个 router）；Prometheus `/metrics` 由
`Instrumentator().instrument(app).expose(app)`（`main.py:164`）挂载，`/health` 与 `/metrics`
排除在 OTel 之外（`main.py:192`）。**无 API 版本前缀**（`rg '/v1' app/main.py` 零命中）。

| 端点 | 定义位置 | 请求参数（实测签名） | 响应 | 错误码 |
|---|---|---|---|---|
| `POST /text-extraction` | `app/api/text_extraction.py:477` | `file: UploadFile`；query：`enable_ocr=True`、`include_image=True`、`parse_channel="general"`、`ocr_engine=None`、`ocr_lang=None` | `List[ParsedFile]`（`content: str` + `metadata: ParsedFileMetadata`，`models/parsed_file.py:699-703`） | 400 不支持 / 413 超限 / 422 加密·损坏·不可抽取 / 500 / 502 外部服务 / 503 引擎不可用（映射表 `api/_shared.py:89-125`；并发闸 503 见 `text_extraction.py:622-635`） |
| `POST /preview-pdf` | `app/api/preview_pdf.py:75` | `file`（单字段） | **`application/pdf` 整份字节** + `X-Preview-Source-Mime` / `X-Preview-Bytes`（`:259-262`） | 400 MIME 判不出 / 413 / 422 不支持预览 / 500 渲染失败 |
| `POST /locate-sentence` | `app/api/locate_sentence.py:219` | `file`；form：`query: Annotated[str, Form()]`、`max_pages: Annotated[int, Form()] = 0` | `{status, error_code, detail, file_name, format, basis, char_offset_unit, query, match, candidates, candidates_truncated, total_matches, pages_scanned, total_pages, scan_truncated}`（`:193-216`） | `sentence_not_found` 404 / `sentence_ambiguous` 409 / `no_text_layer` 422 / `scan_truncated` 422 / `empty_query` 400 / `unsupported_format` 400（`:93-96`、`:79-89`） |
| `GET /health` | `app/api/health.py:10` | — | `{status: ok\|degraded, mineru_alive, mineru_url_safe, mineru_warmup_*}`；**永远 200**（无 `status_code=`） | — |
| `GET /metrics` | `main.py:164` | — | Prometheus 文本；**只有 HTTP 层指标**，无 `prometheus_client` 自定义指标（全仓 `rg 'Counter(|Histogram(|Gauge(' app` 只命中 `base.py:408` 的 `collections.Counter`） | — |

**两处 README/注释漂移（已核验）**：
- `README.md:122` 写 `/preview-pdf` 是「pdftoppm → base64 PNG」，源码返回 `application/pdf`。**页面图双方都没有。**
- `text_extraction.py:490` 的 docstring 写 `include_image`「default False」，签名（`:481`）是 `True`。

**`/locate-sentence` 支持面**：`_FORMAT_BY_EXT`（`:104-111`）只收 `.pdf` / `.doc` / `.docx` / `.txt` / `.md` / `.markdown`。
office 路径先 `convert_office_to_pdf`（`api/office_pdf.py:38`，`.doc` 走 doc→docx→PDF 两跳）再走 PDF 文本层。

---

## 四、字段实测：205 声明 / 185 写入 / 20 死字段

### 4.1 计数与口径

| 项 | 实测值 | 位置 |
|---|---:|---|
| `ParsedFileMetadata` 注解字段 | **205** | `app/models/parsed_file.py`（AST `AnnAssign`） |
| 其中 `Optional[...]` | 197（文本里 `Optional[` 出现 199 次） | 同上 |
| **必填字段** | **5**：`file_name`、`mime_type`、`page_number`、`page_label`、`file_type` | 实跑 `model_fields[...].is_required()` |
| `model_config` | `extra="allow"` + `populate_by_name=True` | `parsed_file.py:47` |
| `ContentOrigin` | **30 值** | `parsed_file.py:11-29` |
| `SourceQuality` | 5 值 | `:31-38` |
| `ImageTextSource` | 9 值 | `:40-50` |
| `PageLabelTag` | 13 值 | `:52-63` |
| `file_type` Literal | 12 值（`text/image/table/title/footnote/header_text/footer_text/macro_text/endnote_text/list/annotation_text/attachment`） | `:210-212` |
| `CaptionEntry` 子模型 | `index` / `text` / `content_type` / `anchor_paragraph_index` | `:557-567` |
| **有写入点的字段** | **185** | AST 全量扫描（见 4.2 方法） |
| **零写入点字段** | **20** | 见 4.3 |

### 4.2 写入点判定方法（可复现）

静态扫描四类写入机制 + 命名变量→sink 数据流：
① `ParsedFileMetadata(...)` ctor kwarg；② dict literal key（含赋给变量、再以
`model_copy(update=VAR)` / `ParsedFileMetadata(**VAR)` / `_update_metadata(pf, VAR)` 流入的）；
③ `metadata.<field> =` 与 `metadata['field'] =`；④ `setattr(x, 'field', …)` 与 `dict.setdefault/update`。
另加三张显式映射表：`CORE_FIELD_MAP`（`utils/office_docprops_injector.py:23-103`）、
`_OLE_FIELD_MAP`（`pptx_parser.py:6097-6110`）、PDF `field_map`（`pdf_parser.py:2483-2492`、
`engine_manager.py:1849-1858`）与 pptx 的 `for (app_key, schema_key) in (...)` 元组循环。
**注入器路径额外过一道 `_KEPT_FIELDS = set(ParsedFileMetadata.model_fields.keys())` 闸**
（`office_docprops_injector.py:259`、`:322-323`），未声明字段在此被丢弃——
这解释了为什么 `docx_last_modified_by` / `xlsx_last_modified_by` 映射存在却永不生效。

### 4.3 20 个死字段（声明了、全仓无任何写入点）

| 字段 | 声明行 | 是否有采集器 | 备注 |
|---|---:|---|---|
| `slide_animations` / `slide_transition` | 510 / 512 | 有变量声明，**无采集函数** | `pptx_parser.py:644-645` 建了 `_anims_by_idx` / `_trans_by_idx` 两个空 dict 后再无引用；`:5981-5982` 的 trace 硬编码 `animations_count=0` / `transitions_count=0` |
| `slide_layout_names` | 514 | **有函数、零调用者** | `_extract_slide_layout_names`（`pptx_parser.py:3341`）实现完整，`rg` 全仓无调用；`:5984` trace 硬编码 `layout_count=0` |
| `pptx_animations` / `pptx_custom_properties` / `pptx_presentation_meta` / `pptx_group_max_depth` | 518 / 520 / 522 / 524 | 无 | 纯占位 |
| `shape_alt_text_source` | 506 | 无 | — |
| `table_cell_types` / `table_cell_number_formats` | 490 / 492 | **有采集、算完丢弃** | `_extract_xlrd_cell_types_and_formats`（`table_parser.py:5174`）与 openpyxl 侧（`:4875`）都算出 `out_types` / `out_formats`，`_read_file_to_sheets_with_metadata` 返回 6 元组（`:7633-7644`），`get_full_text` 在 `:9169-9170` 接住后**再无引用** |
| `xlsx_pivots` / `xlsx_pivot_cache_count` / `xlsx_external_links` / `xlsx_very_hidden_sheet_count` | 496 / 498 / 500 / 502 | **有采集、算完丢弃** | `_collect_xlsx_workbook_level_metadata`（`:4096`）返回三键 dict，`:9269-9276` 取出 `_pivot_cache_count` / `_external_links` / `_very_hidden_count` 三个局部变量后**再无引用** |
| `compatibility_ideograph_count` | 428 | 无 | — |
| `doc_description_legacy` | 458 | 无 | — |
| `docx_template` | 193 | 无 | `doc_parser.py:1500` 注释提到，无写入 |
| `extra_fields_policy` / `unknown_file_type` / `show_properties` | 552 / 554 / 516 | 无 | 纯占位 |

**这 20 个字段在 `tests/parser/test_corpus_full_regression_real.py:78-106` 的字段清单里被列为期望字段**
（`xlsx_pivots`、`table_cell_types`、`slide_animations` 等），但代码里没有生产者——
即该回归脚本对它们只能读到 `None`。**这是「声明面 ≠ 实现面」的直接证据，也是「字段数」不能当能力指标的理由。**

### 4.4 未声明字段泄漏到响应（实测）

`parsed_file.py:570-579` 覆写了 `model_copy` 以补类型校验，但 `_validate_model_copy_update`
第一件事是 `if key not in model_fields: continue`——**未声明 key 不校验**；且 `model_copy`
不重跑 `@model_validator(mode="after")`，所以 `_warn_extra_fields`（`:49-67`）的清空逻辑不生效。
在该仓 `.venv` 实跑（pydantic 2.11.7）：

```
1) ctor 传未声明 image_anchor_type → 打印 schema_extras_dropped，dump 里没有（被拦）
2) model_copy(update={"ppt_company": "ACME"}) → dump 里有，__pydantic_extra__ = {'ppt_company': 'ACME'}
3) model_dump_json() 含 "ppt_company"
4) model_copy(update={"page_number": "not-an-int"}) → ValueError（已声明字段确实被校验）
```

泄漏路径（未声明 key 经 `model_copy` 落到响应）：

| key | 写入点 | 后果 |
|---|---|---|
| `ppt_company` / `ppt_manager` | `pptx_parser.py:5881-5883`（`_parse_pptx` 的 `docprops_updates` → `:5925` `model_copy`）；另 `_apply_ole_metadata_to_results:6097-6110` 的 `_OLE_FIELD_MAP` → `:6135` | 落进响应 JSON |
| `ppt_template` / `ppt_keywords` / `ppt_description` | `_OLE_FIELD_MAP`（同上，`.ppt` 路径） | 落进响应 JSON |
| `picture_alt_text` | `pptx_parser.py:652`（`updates` → `:794` `model_copy`） | 落进响应 JSON |
| `image_anchor_type` | `table_parser.py:6856`、`:6899`（**ctor** kwarg） | 被 validator 拦下并 warning，**不落响应** |
| `annotation_cl_text` / `annotation_cl_merged` / `annotation_grf_raw` | `doc_parser.py:2541-2549`（`**ph_extra_meta` 展开进 ctor） | 同上，被拦 |

该仓 `parsed_file.py:51-56` 的注释写明理由是「下游 Rust（synapse）serde 是 strict 反序列化，
多余字段会让整批解析失败」。**`model_copy` 路径恰好绕过了这道防线**——这是一个可复现的契约漏洞。

---

## 五、逐格式能力矩阵（对标仓实际实现）

`parser_factory.get_parser`（`:355-683`）共 **10 个 dispatch 分支**，实例化 **9 个 parser 类**
（`PdfParser` / `ExcelParser` / `CsvParser` / `DocParser` / `DocxParser` / `PptxParser` /
`PptParser` / `TxtParser` / `MhtmlParser`；`PptPdfParser` 只作 `.ppt` 降级）。

| 格式 | parser（行号） | 引擎路径 | 表格 | 公式 | 图片 | 批注/脚注尾注 | 页眉页脚 | 图表 | 隐藏内容 | 修订 | 超链接 | 宏 | 坐标 | 字符锚点 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| pdf | `pdf_parser.py:3417` | **仅 MinerU**（HTTP），零降级；分批 `_parse_in_page_batches` | MinerU `table_format=html` | MinerU `formula_enable` | MinerU + base64 出口 | 批注/AcroForm/签名/附件（`_extract_pdf_business_fidelity_extras:2872`） | — | — | JS/OpenAction/线性化/Tagged/PDF-A 探测 | — | `_extract_pdf_hyperlink_urls:3109` | — | MinerU 归一化 x/y/w/h（6 处 ctor） | `annotate_pdf_char_offsets`（`char_anchor.py:742`）+ `char_bbox` + `char_segments` |
| docx | `docx_parser.py:1052` | MinerU 优先（`should_try_mineru` 默认 True）→ 本地 python-docx 降级 | `_table_to_matrix:2195` + `_extract_table_merge_info:3470` + 嵌套表（深度 5） | OMML `m:t` | `_extract_images_from_block:5266` + OCR(pytesseract) | footnotes/endnotes/comments 三部件（`:4815-4846`）+ `footnote_anchors`/`comment_anchors` | 12 列表（`_extract_docx_section_h_f_text:4275`） | 部件计数（`:4039`） | — | **`w:ins`/`w:del`（`:3143-3149`）** | 外链 + 内部引用（`:351`/`:416`） | — | 无块级 x/y；靠 `annotate_office_char_offsets`（LibreOffice→PDF）出 `char_segments` | 块级 + 段级（`docx_parser.py:60-100`） |
| doc | `doc_parser.py:840` | MinerU 优先 → **原生 OLE**（olefile + FIB + piece table + WPS 兜底） | `_parse_table_rows:6112` | — | `_extract_embedded_images:6312`（BMP/WMF/TIFF 头校验） | PlcfFtn/PlcfAtn/PlcfEdn（`:4060-4190`）+ GRF 标志 | `_extract_header_footer_content:4607` | — | — | `revision_tracking`（FIB） | `:5806` | `macro_text` | 无 | 块级（`doc_parser.py:1302`） |
| pptx | `pptx_parser.py:1139` | **永不走 MinerU**（`should_try_mineru` 硬编码 False，理由：MinerU 输出 80% 是 1-13 字节微碎片） | `_extract_table_from_shape:4098` + 合并信息 `:4160` | `pptx_table_formulas` | `_extract_shapes_recursive:4312` + OCR | 备注 `:3869`、批注+作者 `_count_pptx_comments_and_authors:159` | `_extract_pptx_slide_hf:3381` | `_extract_chart_text:4878` | 隐藏页 `is_hidden`、layout/master 文本 `:3950` | — | 形状级 + 内部跳转（`:2681-2915`） | `_detect_vba_project:3254` | **有**（`:5704-5707` 归一化 x/y/w/h） | **无**（全仓无 char_anchor 调用） |
| ppt | `pptx_parser.py:6314` | LibreOffice→pptx→PptxParser；失败降级 `PptPdfParser`（ppt→pdf→MinerU） | 同 pptx | 同 pptx | 同 pptx | 同 pptx | 同 pptx | 同 pptx | 同 pptx | — | 同 pptx | OLE SummaryInformation 12 字段（`utils/ppt_ole_metadata_helper.py`） | 同 pptx | 无 |
| xlsx / xlsm / xls / ods | `table_parser.py:1447` | **默认本地**（`MINERU_ENABLED.XLSX` 默认 False，理由：转 PDF 后表格结构被系统性破坏） | calamine 无；openpyxl `read_only` + 21 个 `MAX_*` 配额 | `_collect_openpyxl_formulas:1835` / `_collect_xlrd_formulas:5271` | `_extract_openpyxl_images:6807`（内嵌，不 OCR） | `_collect_openpyxl_comments:2113` | sheet 页脚 caption `:6324` | `_collect_openpyxl_charts:2921` + subtypes | 隐藏/veryHidden sheet（`:1795`、`:4416`） | — | `:2740` | `_detect_xlsm_vba:6756` | 无（只有 `image_anchor_cell_range`） | 无 |
| csv | `table_parser.py:570` | 本地 pandas + `MAX_ROWS=100000` | `_sheet_to_md` / `_sheet_to_html` | — | — | — | — | — | — | — | — | — | — | — |
| txt / md / html / xml / json / jsonl / yaml | `txt_parser.py:778` | 本地；charset-normalizer + `MAX_FFFD_RATIO=0.05` + binary magic 嗅探 | md 表格（`:393-460`） | — | — | — | — | — | — | — | `md_links`（**过 `sanitize_url`**，`:596`/`:617`） | — | — | `annotate_normalized_text_char_offsets`（`:2242`） |
| mhtml | `mhtml_parser.py:235` | 本地 stdlib `email` + lxml.html；`render_pdf` 走 weasyprint | — | — | data-URL 重写 + OCR | — | — | — | — | — | — | — | — | — |
| **独立图片** | **不支持** | — | — | — | — | — | — | — | — | — | — | — | — | — |

**跨格式共享机制**：`ParserContext`（`base.py:1085`）的 `warn`（18 处调用）/ `mark_truncated`（16 处）
/ `inject_ctx_signals_to_metadata`（15 处）真在用；`time_stage` 与 `to_engine_warnings_dict` 零调用者。
`char_anchor` 只覆盖 pdf / docx / doc / txt，**pptx / xlsx / mhtml 无字符锚点**。

**引擎层**：`EngineManager`（`engine_manager.py:33`）只注册 `MinerUEngine`（`:50-141`）；
熔断器 `_filter_circuit_breaker`（`:681`）+ 能力池 `_build_capable_pool`（`:640`）双路径共用；
`parse_with_fallback` 716 行（`:890-1605`）；重试 = tenacity `stop_after_attempt(2)` +
`wait_exponential(1,1,4)`（`mineru_engine.py:763`）+ LibreOffice retry-once（`utils/file.py:467-672`）；
并发 = 进程级 `_PARSE_INFLIGHT`（默认 2 → 503）+ MinerU `Semaphore(3)` + `max_connections=10`；
**无结果缓存**（只有 `probe_alive_cached` 30s TTL 的探活缓存）。

---

## 六、三列矩阵：缺失 / 持平 / 领先

### 6.1 缺失（对标仓有、Pumice 无）——附补齐方案

| # | 能力 | 对标仓证据 | Pumice 现状 | 补齐方案 | 代价 |
|---|---|---|---|---|---|
| M1 | **PDF 业务保真 8 类**：outline、markup 批注、AcroForm、嵌入附件、签名（含验签）、JS/OpenAction、线性化、Tagged/PDF-A | `pdf_parser.py:376/913/1696/1864/2014/2148/2285/2345` | 无（全仓 `rg 'outline\|Annots\|AcroForm'` 零命中） | **零新依赖**：`pypdf`（BSD-3-Clause，已在 `pyproject.toml:20` 与白名单）已具备全部 API。新增 `plugins/pdf_fidelity.py`，产出 `content_origin` 为 `annotation`/`form_field`/`attachment`/`signature` 的块 + `page_label` 覆盖 + `engine__pdf_fidelity` 扩展位 | 1.5–2 天；schema 需 minor 升版（`ContentOrigin` 补 4 值） |
| M2 | **PDF 文档页标签**（`/PageLabels`，如 `i`/`ii`/`1-1`） | `_resolve_user_visible_page_label`（`pdf_parser.py:888`）+ `page_labels_cache` | `page_label` 恒为 `str(page_number+1)`（`pdf_inspector.py:365`） | 同 M1，`reader.page_labels` | 0.5 天 |
| M3 | **PDF `/Info` 8 字段 + XMP 5 字段** | `pdf_parser.py:2483-2492`、`:2606-2620`；引擎层兜底 `engine_manager.py:1849-1907` | 无 | 同 M1；落 `extra.engine__pdf_info`（不进核心 schema，避免重蹈 205 字段覆辙） | 0.5 天 |
| M4 | **PDF 结构树**（`/StructTreeRoot` → `pdf_struct_elements` / `pdf_page_struct_map`） | `_extract_pdf_struct_tree`（`:617`） | 无 | 同 M1；先只产统计 + 标题层级线索 | 1 天 |
| M5 | **DOCX 修订跟踪**（`w:ins`/`w:del` + author/date） | `docx_parser.py:3143-3149` | `_text_of` 显式**跳过** `w:delText`（`office_docx.py:59`），插入/删除都不上报 | `lxml` 已在依赖；新增 `content_origin` 值 `revision`（schema minor）或落 `extra.pumice__revisions` | 1 天 |
| M6 | **DOCX 域代码 / 文本框 / OLE-VML / SmartArt / chart 部件** | `docx_parser.py:2885-2910`（fldSimple、instrText、txbxContent、`w:object`/`v:shape`）、`:4039-4070`（diagrams/charts 计数） | 全部缺失（`rg 'txbxContent\|fldSimple\|instrText\|oleObject\|diagrams'` 零命中） | 文本框/域代码走 lxml 直读（1 天）；OLE 需 `olefile`（BSD，实测本机 0.47）；SmartArt/chart 先只做部件计数 | 2–3 天 |
| M7 | **`.doc` 原生 OLE 直读**（olefile + FIB + piece table + WPS 兜底 + 样式表 + 书签/字体名/批注 Plcf） | `doc_parser.py:1333-6748`（约 5,400 行） | `.doc` 走 `soffice→PDF→文本层`（`formats.py:228-234`） | **不建议自研**（5,400 行 FIB 解析器是对手最大资产也是最大债）。若必须离线免 LibreOffice：`olefile`（BSD）+ 最小 piece-table 读取（只取正文，不做样式/批注） | 3–5 天（只做正文）；完整对等不现实 |
| M8 | **`.xls` 原生直读** | `_try_parse_as_xls`（`table_parser.py:5652`，xlrd 2.0.2 BSD） | `.xls` 走 soffice | **零新依赖**：`python-calamine`（MIT，已在依赖）本身支持 `.xls`/`.xlsb`/`.ods`。把 `xls` / `ods` 从 `_RENDER` 档改为 `Tier(plugins=("office-xlsx",))` | 0.5–1 天；须实测 calamine 的 xls 合并区与隐藏 sheet 覆盖 |
| M9 | **`.ppt` 原生 OLE 元数据** | `utils/ppt_ole_metadata_helper.py`（12 字段 SummaryInformation） | `.ppt` 走 soffice | `olefile`（BSD）；或接受「渲染路径拿不到 OLE 属性」并写进文档 | 1 天 |
| M10 | **Office 内嵌图 OCR** | `base.py:1812-1900` `extract_ocr_text_with_source`（pytesseract，缺库静默降级）+ 三 parser 的 `_should_run_ocr_for_image` | 无（`rg 'ocr' plugins/office_*.py` 零命中） | 复用已有 `tesseract` / `rapidocr` 插件的识别函数，在 office 插件里对 `ImageBlock` 补 `caption`/文本块；**必须走 `PUMICE_ALLOW_EXCEPTION_PLUGINS`**（rapidocr 是例外组件） | 1–2 天；须定「OCR 文本算 `content_origin` 什么」 |
| M11 | **图片字节出口** | `include_image=true` → base64 Data URI + 三重限额（count 50 / 单张 10MB / 总 50MB，`text_extraction.py:94-120`）；`image_path` 在所有 omit 分支置 `None`（**唯一例外：`:152-154` vision-unsafe 分支只置 `image_base64`，`image_path` 未清**） | `ImageBlock` 只有 `image_id`（sha256 前 16 位）+ `caption`，**无字节出口、无二次取回端点** | 新增 `GET /v1/jobs/{id}/images/{image_id}`（按 `image_id` 从任务目录/对象存储取回），或 `includeImage=true` 时内联 base64。**推荐前者**——保 NFR-SEC-8（不泄本地路径）且不膨胀响应 | 1–1.5 天；须定图片保留期（ADR-012） |
| M12 | **docx / pptx 文档属性**（`docProps/core.xml` + `app.xml`，docx 23 字段） | `utils/office_docprops_injector.py:23-103` | 只有 xlsx 有 `workbook_properties`（`office_xlsx_xml.py:399`）；docx/pptx 只把 `docProps/` 列进 `precheck_xml_parts` | 零新依赖；抽 `workbook_properties` 的通用版给 docx/pptx，落 `extra.engine__docprops` | 1 天 |
| M13 | **文本编码探测** | charset-normalizer + `MAX_FFFD_RATIO=0.05` + `_detect_binary_magic`（`txt_parser.py:125`） | `plain-text` 插件**只解 UTF-8**，实测 GBK → `ParseError("corrupt")` | `charset-normalizer`（MIT，**已在白名单**）；加 FFFD 比例阈值与 binary magic 拒收 | 0.5 天 |
| M14 | **JSON / JSONL / NDJSON / YAML / XML 格式** | `parser_factory.py:636-649` 全走 `TxtParser` | 实测 `format_for_extension('.json'/'.jsonl'/'.yaml'/'.yml'/'.xml')` 全 `None` | 加 5 个 `FormatSpec`（复用 `plain-text` 档）；XML 须过 `parse_xml_bytes` 的实体/深度闸 | 0.5 天 |
| M15 | **CSV 表格化** | `CsvParser`（`table_parser.py:570`）→ `_sheet_to_md`/`_sheet_to_html` | `.csv` 归到 `txt` 格式、走 `plain-text`（`formats.py:303-305`），**无 `TableBlock`** | 新增 `csv` 格式 id + 插件（stdlib `csv` 即可，带行列配额） | 0.5 天 |
| M16 | **MHTML → PDF 渲染** | `mhtml_parser.py:417` `render_pdf`（weasyprint） | `mhtml` 插件只取正文，无渲染 | **不做**：`/v1/jobs/{id}/render` 已覆盖 office；MHTML 渲染是对手为 synapse 定制的能力，无 Pumice 消费方 | — |
| M17 | **引擎层重试** | tenacity 2 次 + 指数退避（`mineru_engine.py:763`）；LibreOffice retry-once（`utils/file.py:467-672`） | **全仓零重试**（`rg 'retry\|backoff\|tenacity'` 只命中 `tier0_attempted` 变量名） | 在 `router.py` 的档位循环里对**幂等可重试**错误（超时/5xx/连接失败）加 1 次重试 + 退避；**必须与熔断计数语义一致**（重试不重复喂熔断器） | 1 天；须先定哪些 `ParseError.code` 可重试 |
| M18 | **URL scheme 白名单** | `base.py:852` `sanitize_url`；md 链接逐条过闸（`txt_parser.py:596/617`） | **无**（`rg 'javascript:\|data:text\|vbscript'` 零命中）；`markdown.py:238` 把 `href` 原样写进 `extra.pumice__md__links` | 加一个 `sanitize_url` 等价函数（stdlib `urllib.parse`），在 markdown/html/docx/pptx/xlsx 五处链接出口统一过闸 | 0.5 天；**这是安全项，优先级应高于 M13–M15** |
| M19 | **Markdown front matter / emphasis 段** | `_extract_front_matter:721`、`_extract_md_emphasis:492` | 有 heading/list/code/table/links，**无 front matter、无 emphasis** | `markdown-it-py`（MIT，已在依赖）加 `front_matter` 插件或手写 `---` 块切分 | 0.5 天 |
| M20 | **`/locate-sentence` 端点** | 四失败语义 + UTF-16 半开 + `char_offset_unit` + `pages_scanned` + `scan_truncated`（`locate_sentence.py:24-32`、`:193-216`） | **有意不做**（ADR-011 §五）；守卫测试在 `tests/test_service.py:249` | 维持决策。**但段级锚点能力（`char_segments`）对手有、Pumice 无**——若做引用定位，缺的是「块内第 N 句 → 紧致矩形」，不是端点 | 见 M21 |
| M21 | **段级字符锚点**（`char_segments`：块内逐段/逐单元格的 `char_start/char_end` + 紧致 bbox） | `char_anchor.py:826-860`（PDF）、`:1157-1240`（Word 族） | `TextBlock` 只有块级 `char_start/char_end/char_basis`；无段级结构 | 落 `extra.pumice__segments`（不进核心 schema）；PDF 侧可用 `pdfplumber`（MIT，已在依赖）字符框 | 2 天；**这是「引用原话→精确定位」的核心差距** |
| M22 | **`source_quality` 语义槽** | 5 值 + `_apply_source_quality_fallback` 按 `file_type` 兜底（`engine_manager.py:1606-1728`） | 无该字段；替代物 `quality.py:37 PageQuality.grade` 是**结构健康度**，语义不同（16 §2.4-2 已记） | 落 `extra.pumice__source_quality`（不新增核心字段） | 0.5 天 |
| M23 | **`char_basis_length` / `char_basis_sha256`** | `char_anchor.py:652/723/1231` 写入 | `schema.py:99/135` 只有 `char_basis`；**ADR-003:92 与 ADR-011:131 称已在 schema，实现里没有** | 加两个可选字段（schema minor 1.3.0）+ 写 `SCHEMA_HISTORY` | 0.5 天；顺带消掉文档与实现的矛盾 |
| M24 | **`reading_order` 显式字段** | `base.py:357-402` `_inject_engine_name_and_reading_order` | 以 `content[]` 列表序表达；`bench` 的 `order_nid` 从列表序反推 | 落 `extra.pumice__reading_order`（每块一个整数），或维持列表序并在文档写明 | 0.5 天 |

### 6.2 持平

| 能力 | 对标仓 | Pumice |
|---|---|---|
| 流式上传 + 413 | `_stream_upload_to_temp_file` 1MB chunk（`api/_shared.py:34-60`） | `uploads.py:88-105` 先看 `content-length` 再 `request.form()`；`:110-112` 再看 `upload.size` |
| ZIP 炸弹 / XXE / XML 深度 | `check_opc_zip_bomb:993`、`member_bomb_ratio:976`、`_safe_parse_xml:505` | `common.py:106 open_zip_safely`（成员 10k / 总 500MB / 整体比 100 / 单成员比 400）、`:156 parse_xml_bytes`、`:178 _check_depth`（100）、`:271 _scan_for_entities` |
| 加密文档入口拒收 | 四轮嗅探（`parser_factory.py:180-352`）→ 422 | `formats.py:139 is_encrypted_container` + `uploads.py:191` → 422 `encrypted`；**实测加密 OOXML 报 `encrypted` 而非 `unsupported`**（16 §2.5-5 的缺口已闭合） |
| 宏启用 OOXML 声明 | `_EXTENSION_TO_MIME:139-150` 含 `.docm/.xlsm/.pptm/.ppsm` | `formats.py:204/211/223` 扩展名与 MIME 都已声明；**实测 `format_for_extension('.docm'/'.xlsm'/'.pptm'/'.ppsm')` 全部有值** |
| OLE2 三格式分派 | `_EXTENSION_TO_MIME` 含 `.doc/.xls/.ppt` | `formats.py:228-249` 三个独立 id + `_ole2_kind` 按流名区分；**实测 `.xls`→`xls`、`.ppt`→`ppt`**（16 §2.5-4 的误判已修） |
| 熔断器 | `_filter_circuit_breaker:681`（连续失败 + cooldown 半开） | `circuit.py:29`（3 连败 / 30s 半开），维度 = 引擎×格式 |
| 截断结构化上报 | `mark_truncated` 16 处 → `metadata.truncated` / `truncate_reasons` | `router.py:285` + `office_pptx.py:304-352` + `office_xlsx.py:221-224` → `Diagnostics.truncated` / `truncate_reasons`（16 §3.1-2 的「无生产者」已闭合） |
| 引擎告警结构化出口 | `to_engine_warnings_dict`（**零调用者**） | `router.py:250 _merge_extra` 只收 `pumice__`/`engine__` 前缀 |
| 表格无损主形式 | MinerU `table_format=html`；xlsx 走 `_sheet_to_html` | `TableBlock.html`（ADR-003 裁决 HTML 为主形式） |
| 健康检查 | `GET /health` 永远 200，`status: ok\|degraded` | `GET /v1/health` + `GET /v1/ready`（子进程探引擎可用性） |

### 6.3 领先

| 维度 | 对标仓 | Pumice | 证据 |
|---|---|---|---|
| 格式 id 数 | 10 个 dispatch 分支，**无独立图片** | **22 个 `FormatSpec`**（含 png/jpg/gif/bmp/tiff/webp、rtf/odt/ods/odp/epub、html、xls、ppt 独立 id） | 实跑 `len(FORMATS)==22` |
| 引擎可插拔 | `EngineType` 只有 `MINERU`；PDF 零降级 | **16 个插件**、按格式多档 `Tier`、按页升级（`router.py:40`）、`plugin` 参数可锁链 | `plugins/*.py` 的 `register(PluginSpec(...))` |
| 降级粒度 | 按文件（MinerU 失败 → 本地 parser） | **按页**（`page_unfilled:{n}` / `pagesEscalated`） | `router.py:247-272` |
| schema 契约 | 205 平铺字段 + `extra="allow"` + 无版本号 + **未声明字段可泄漏** | `schema_version` 1.2.0 + `SCHEMA_HISTORY` + 三段结构（content/diagnostics/extra）+ `extra` 前缀白名单 + `pumice-contract check` 进 CI | `schema.py:16-56`；`ci.yml:63` |
| 任务模型 | 一请求一文件、同步返回 | 队列五态 + 游标分页 + 取消 + SSE（`/v1/jobs/{id}/events`）+ 幂等键 + 同步 120s 等待窗（`config.py:47`）+ **`/ui/api/jobs/batch` 批量提交** | `service/app.py:138-340`；`ui_api.py:193` |
| 鉴权与多租户 | **无**（`README.md:59`、`:334`） | API Key + Bearer/JWKS 双模式、租户由凭证派生、两个 429（队列饱和 / 租户配额） | `auth.py`；`service/app.py:560-564` |
| 进程隔离 | 同进程 `asyncio.to_thread`；无内存上限 | 每任务子进程 + CPU/内存限额 + `MemoryWatchdog` + cgroup + 任务工作目录（`TMPDIR/TMP/TEMP` + `cwd`） | `kernel/runner.py:140-180`；`kernel/limits.py:109-242` |
| 「成功但无内容」 | 空列表是合法结果（`text_extraction.py:393-397` 注释「A5_zero_doc 合法」） | **零内容判失败**（`kernel/runner.py:125`） | 已核验·源码 |
| 可观测性 | 只有 HTTP 层 Prometheus 指标；OTel 仅自动埋点（`main.py:178` 的 `get_tracer` 未使用） | 8 个自定义指标（含 `parse_empty_ratio` / `text_cjk_garble_ratio` / `page_continuity_break_total` / `parse_degraded_ratio` / `truncated_total` / `engine_circuit_state`）+ **真 OTel span**（`kernel/runner.py:86`、`worker.py:127/311`）+ 阶段耗时 read/parse/persist | `observability.py:28-76`；`worker.py:205-250` |
| 基准门禁 | 无（`tests/` 有 558 个文件但无统一质量门禁；`scripts/coverage_gate.py` 已被删） | `pumice-bench run --gate` 进 CI；11 份自造语料；阈值覆盖 text/table recall、order_nid、span_f1、teds_struct、cer、heading_seq、bbox_iou | `ci.yml:65`；`bench/thresholds.json` |
| 许可与供应链 | `requirements.txt` 逐条带 `R27`/`R32`/`R51` 补丁号注释（13 处），无 lockfile 约束生成 | SPDX SBOM + 白名单比对 + `pip-audit` + 断网构建 + 气隙验收，全进 CI | `ci.yml:67-120` |
| 导出 | 无 | `GET /ui/api/jobs/{id}/export?format=md\|json\|html` | `ui_manage.py:346` |
| 独立图片 OCR | **不支持** | 6 个图片格式 + `rapidocr` / `tesseract` 档 | `formats.py:311-340` |

---

## 七、基线文档（`docs/baseline-file-parser-api.md`，2026-12-05）差异表

基线写的是分支 `fix/serious-bug-analysis-20261122`。该分支存在（`3bc1930`，2026-11-23），
相对 `main@faf84fa` **领先 5、落后 21**。下表「基线值」= 该分支实测，「HEAD 值」= `main` 实测。

| # | 基线声明 | 基线分支实测 | HEAD 实测 | 判定 |
|---|---|---|---|---|
| 1 | `app/` 61,536 行 Python | 61,536（40 文件） | **61,548**（40 文件） | 准确（+12 行） |
| 2 | parser 数量 9（pdf/doc/docx/pptx/xlsx/txt/mhtml/image/通用） | 9 个 parser 类 | 同 | **归类错**：实际是 Pdf/Docx/Pptx/Ppt/Doc/Excel/Csv/Txt/Mhtml，**没有 image parser**（`test_factory_photo_extension_returns_none` 断言 `image/png → None`）。「通用」= TxtParser 收 text/*+json/yaml/xml |
| 3 | 560 个 `test_*.py`，tests/ 共 2,754 个文件 | 560 / **646**（tracked） | 558 / **644**（tracked）；磁盘上 2,752 个文件 | **2,754 是错的**：它把 2,106 个 `.pyc` 算了进去（`find tests -type f` 按扩展名分布：pyc 2106 / py 605 / json 11 / docx 8 / md 7 / …） |
| 4 | 最大单文件 `table_parser.py` 10,641 行 | 10,645 | **10,605** | 数量级对，精确值三个版本都不同 |
| 5 | 第二 `mineru_engine.py` 9,025 行 | 9,025 | 9,032 | 准确 |
| 6 | docx 7,686 / pptx 6,974 / doc 6,831 / pdf 4,163 / base 2,355 / engine_manager 2,250 | 全部逐字命中 | docx 7,686 / pptx 6,974 / doc 6,831 / pdf **4,171** / base 2,355 / engine_manager **2,254** | 准确（pdf/engine_manager 各 +8/+4） |
| 7 | schema 字段 210+ 个平铺可选字段 | **205**（197 Optional） | 205（197 Optional） | **偏大**：205 不是 210+ |
| 8 | 端点 4 个（`/text-extraction`、`/locate-sentence`、`/preview-pdf`、`/health`） | 4 | 4（+ 未文档化的 `/metrics`、`/docs`） | 准确 |
| 9 | 观测 = Prometheus + OTel + 结构化日志 | 是 | 是，但 **Prometheus 只有 HTTP 层指标、OTel 只有自动埋点**（无自定义指标、无自定义 span） | **表述过强**：应写「HTTP 层指标 + 自动埋点」 |
| 10 | §2.1 `ParserContext.warn` / `mark_truncated` / `time_stage` / `to_engine_warnings_dict` 是「最值得继承的设计」 | warn 18 处、mark_truncated 16 处在用；**`time_stage` 与 `to_engine_warnings_dict` 生产零调用者** | 同 | **需修正**：`base.py:1098` 自己写着「time_stage 已实现, 但跨 parser 接入是后续按需补充」 |
| 11 | §2.2 全部安全原语「都在 `app/parser/base.py`」 | 6/7 在 base.py；**`resolve_original_file_name` 在 `app/log_context.py:11`**，且它**不做净化**（只有 `Path().name`） | 同 | **需修正**：文件位置错，且「文件名净化」的说法不成立（净化在 `api/_shared.py:17 _sanitize_for_log`，只服务日志） |
| 12 | §2.3 `register_engine` 第 428 行 / `unregister_engine` 第 456 行 / `select_engine` 第 815 行 / `parse_with_fallback` 第 890 行 / `_filter_circuit_breaker` 第 681 行 | 428 / 456 / 815 / 890 / 681 | 完全一致 | **行号全部准确**（罕见） |
| 13 | §3.3 `select_engine` 与 `parse_with_fallback` 双路径重复、`parse_with_fallback` 700 行单体 | 716 行 | **双路径已修**（`:848/864` 与 `:1111/1122` 共用两个 helper）；716 行单体仍在；`select_engine` 生产零调用者 | **需修正**：双路径问题已闭合，剩下的是「死代码 + 716 行单体」 |
| 14 | §3.7 16 个 `safe_*_ns()` 样板函数 | 16 | 16 | 准确 |
| 15 | §3.9 MinerU 远端强耦合 | 是 | 是（PDF 零降级） | 准确 |
| 16 | §3.10 无鉴权 | 是 | 是 | 准确 |
| 17 | §4 事故 7「`image_utils.strip_local_paths` 未生效」 | 该函数**已不存在**（全仓 `rg strip_local_paths` 零命中） | 同 | **需修正**：应改为「`image_path` 在响应装配的 omit 分支被置 `None`，但 `:152-154` vision-unsafe 分支只置 `image_base64`」 |
| 18 | §4 事故 5「`.so` 遮蔽 `.py`」 | 仓内确有 20 个 `.so` + 20 个 `.c`（Cython 编译产物，如 `base.cpython-311-darwin.so` 505KB） | 同 | 准确，且**当前仍是活风险**：`.so` 与 `.py` 同目录共存 |
| 19 | §一「验收基线：Pumice 至少覆盖上表所有格式与端点能力」 | — | Pumice 覆盖 22 格式（超）、4 端点中 3 个有对等物（`/locate-sentence` 有意不做） | **需细化**：格式已超，端点差 1 个（有意），但**语义槽与业务保真层落后**（见 §6.1） |

---

## 八、「全面超越」的可复现判据

**原则**：每条判据都必须能**失败**；未跑过的维度禁止在对外材料写「超越」（沿用 12 §5.2 用词纪律）。
**明确排除**：厂商自测数字（MinerU 的 ODB 分数、marker 的 OPB 分数、Unstructured 的 0.426）一律不作为判据。

### 8.1 能力矩阵判据（可机器判定，逐条对应 §6.1）

对每条 M1–M24 给出三态之一，**「缺失」项必须清零或显式裁决**：

| 判据 | 载体 | 当前状态 |
|---|---|---|
| P1 PDF 8 类保真各产出一个可断言的块或扩展位（outline/annot/AcroForm/attachment/signature/JS/linearized/tagged） | `pytest` 参数化，一类一条 | 全部缺失 |
| P2 `page_label` 尊重 `/PageLabels`（罗马数字样本断言 `page_label == "iv"`） | `pumice-bench` gold `page_label_expected` | ✅ 已落地（`corpus.py` 样本 `pdf_page_labels` + `runner.py` 判 `page_label_expected`；`tests/test_bench.py::test_page_label_sample_uses_document_page_labels_not_page_order`、`test_page_label_gold_fails_when_label_is_page_order`） |
| P3 DOCX 修订：含 `w:ins`/`w:del` 的样本必须产出可区分的块或扩展位 | `pytest` | 缺失 |
| P4 `.xls` / `.ods` 走结构直读（不启 soffice）：`Tier(plugins=("office-xlsx",))` | `tests/test_formats.py` 逐格 | 缺失（走 `_RENDER`） |
| P5 Office 内嵌图 OCR：带图 DOCX/PPTX 样本的图块必须有 OCR 文本或显式 warning | `pumice-bench` | 缺失 |
| P6 图片字节可取回：`GET /v1/jobs/{id}/images/{image_id}` 返回字节且响应体不含本地路径 | `pytest` | 缺失 |
| P7 docx/pptx docProps 落 `extra.engine__docprops` | `pytest` | ✅ 已落地（`47174d0`/`2e43138`；`common.docprops` 读 `docProps/core.xml` + `app.xml`，`workbook_properties` 委托同一实现；`tests/test_formats.py::test_docprops_read_from_docx_pptx_and_xlsx`、`test_docprops_omits_empty_fields`） |
| P8 非 UTF-8 文本（GBK/GB18030/Big5）不报 `corrupt` | `pytest` 参数化 | ⚖ 显式裁决：**有意拒绝**（`897de86`）——无 BOM 的非 UTF-8 一律 `corrupt`，不猜（GBK 会被探成 Big5 乱码）。判据改为「拒收且错误码是 `corrupt`」：`tests/test_failure_modes.py::test_non_utf8_text_without_bom_is_rejected_not_guessed` |
| P9 `.json`/`.jsonl`/`.yaml`/`.xml` 的 `detect_format` 不返回 `None` | `tests/test_formats.py` | ✅ 已落地（`897de86`；`tests/test_formats.py::test_structured_text_formats_are_declared`，实测 `detect_format("a.json", b'{"k":"v"}') == "json"` 等五条） |
| P10 `.csv` 产出 `TableBlock`（不是 `TextBlock`） | `pumice-bench` | ✅ 已落地（`97d7f35`；`tests/test_formats.py::test_csv_is_its_own_format_not_txt`、`test_csv_produces_a_table_block`） |
| P11 链接出口过 scheme 白名单：`javascript:` / `data:text/html` / `vbscript:` 必须被丢 | `pytest` 五处出口 | ✅ 已落地（`897de86`；`common.sanitize_url`，Office 三格式 + Markdown 出口；`tests/test_formats.py::test_office_links_are_filtered_end_to_end`、`test_sanitize_url_*`） |
| P12 段级锚点：块内第 N 句能拿到紧致 bbox | `pytest` | 缺失 |
| P13 `char_basis_length` / `char_basis_sha256` 在 schema 里（消掉 ADR-003/011 与实现的矛盾） | `pumice-contract check` | ✅ 已落地（`f6da8fd`；schema 2.0.0；`tests/test_formats.py::test_basis_credential_lets_consumer_retrieve_block_text`、`test_page_text_basis_is_per_page`） |
| P14 引擎重试：可重试错误（超时/5xx）重试 1 次且不重复喂熔断器 | `pytest` + 注入式假引擎 | 缺失 |

### 8.2 质量判据（`bench/thresholds.json` + `runner.check`）

现状已覆盖（已核验·源码 `runner.py:143-290`、`bench/thresholds.json`）：
`text_recall` / `table_recall` / `order_nid` / `span_f1` / `teds_struct` / `cer` / `heading_seq` / `bbox_iou`，
`DEFAULT_MIN_TEXT_RECALL = 1.0`（16 §2.2-13 的 0.99 漂移已修）。

仍需补：

| 判据 | 说明 |
|---|---|
| Q1 `per_format` 必须覆盖全部**有样本**的格式，缺一即报错（防漏配） | 当前 `per_format` 5 档，样本 12 份 |
| Q2 语料补齐：`docx` 脚注/尾注/批注/图片、`pptx` 图片、`pdf` 旋转页与 CJK 非嵌入字体 | 现状 `rg 'footnote\|comment\|add_picture' corpus.py` 命中 0（PDF 图片样本有） |
| Q3 gold 漂移守卫：`corpus.py` docstring 声称的能力必须有对应样本，否则测试失败 | 16 §6-6 的矛盾仍在 |
| Q4 公开基准只作**离线对照**，写进 `docs/research/16a-bench-external.md`，标注数据集条款与版本；**不进 CI** | OmniDocBench 非商用、olmOCR-Bench ODC-BY + Ai2 用途约束、OPB 逐来源混合；唯一可再分发的是 PureDocBench（CC BY 4.0） |

### 8.3 对照判据（证明「超越」而非「没回归」）

| 判据 | 做法 |
|---|---|
| R1 **固定对照协议** | 同一份自造语料、同一版本、同机，对 Pumice 与 `file-parser-api` 各跑一遍，结果落 `bench/ab-report.json`。**对标仓不能离线独立运行**（PDF 零降级只走 MinerU），因此对照只在带 MinerU 的环境成立；气隙场景应表述为「对手无可用路径」——**是能力差，不是精度差** |
| R2 对照指标至少覆盖 | 文本召回、表格结构（span_f1 / teds_struct）、阅读顺序（order_nid）、CJK CER、bbox IoU、错误码分类正确率、图片字节出口有无、截断上报正确率 |
| R3 未跑对照的维度禁止写「超越」 | 沿用 12 §5.2 用词纪律 |
| R4 失败模式回归清单 | 对标仓 §4 的 10 条事故逐条一条测试（16 §3.2 已归类 A/B/C/D，本轮复核后 7 条 A、1 条 B、2 条 C/D） |
| R5 契约不变量 | ① 任何 `warnings` 含 `*_truncated*`/`*_limit*` 的结果必须 `diagnostics.truncated is True` 且 `truncate_reasons` 非空；② 任何 `content_origin != "body"` 的块必须有对应来源部件；③ 任何响应体不得含任务目录路径 |

### 8.4 不可用作判据的东西

- 厂商自测：MinerU 的 OmniDocBench 分数、marker 的 OPB 分数、Unstructured 表格 0.426、Docling 的自报吞吐。
- 字段数量：205 vs Pumice 的 ~20 核心字段——**对标仓 205 里有 20 个死字段、6 个未声明泄漏字段**。
- 代码行数：61,548 vs 19,066——**行数少是结构优势，不是能力证据**。
- 「支持某格式」的口头声明：必须能指到写入点（本报告 §5 每格都带行号）。

---

## 九、存疑与未查到

| # | 项 | 状态 |
|---|---|---|
| 1 | **Pumice 的 PDF 路径在真实 MinerU 环境下的精度** | 未跑。`mineru_bench.py` 独立、不进 CI（`capability-upgrade-tasks.md` UG-16）。任何「精度更高」的说法目前无据 |
| 2 | **对标仓在气隙环境的实际行为** | 未实跑。静态结论：PDF 零降级 + MinerU HTTP 硬依赖 ⇒ 无可用路径；Office 侧可降级到本地 parser（`should_fallback_to_local` 默认 True），因此**气隙下 Office 格式对手仍可用**——「对手无可用路径」只对 PDF 成立 |
| 3 | **对标仓 `.so` 与 `.py` 的实际优先级** | 未实跑导入。本机 `.venv` 是 editable 安装（`__editable__.file_parser_api-2.1.0.pth`），本次用 `importlib.util.spec_from_file_location` 强制读 `.py` 绕开。**生产镜像里 `.so` 是否遮蔽 `.py` 未验证** |
| 4 | **20 个死字段是否曾有生产者后被删** | 未查 git 历史。仅确认 HEAD 无写入点 |
| 5 | **6 个未声明泄漏字段是否真的导致 synapse 反序列化失败** | 未验证（无 synapse 源码访问）。结论只到「Pumice 侧实测 `model_dump_json()` 含这些 key」 |
| 6 | **`image_path` 在 vision-unsafe 分支的残留** | `[推断]`：该分支（`text_extraction.py:152-154`）只在 `existing_image_base64` 为真时进入，此时 `image_path` 通常已被 parser 置 `None`；但两条路径同时为真的组合未排除。**未构造样本验证** |
| 7 | **对标仓的 `parse_channel=offline` 3000s 超时档** | 读到 yaml（`config/production/env.yaml`）与 `_outer_cap_s`（`mineru_engine.py:1089`），未实跑 |
| 8 | **orca 副本的 1351 个提交差** | 只核了文件级差异与关键能力（并发闸缺失）。未逐提交审阅 |
| 9 | **`huggingface.co` / `pypi.org` 在本机不可达**（SSL 证书校验失败） | 候选依赖许可改用**本机已装包的 dist-info 元数据**核对：`charset-normalizer` 3.4.9 MIT、`xlrd` 2.0.2 BSD、`olefile` 0.47 BSD、`pypdf` 6.4.1 BSD-3-Clause。**未做当日 PyPI 直查** |
| 10 | **Pumice 侧 16 号调研的部分结论已过时** | 16 §3.4 的「B 未覆盖：`time_stage` 阶段耗时」「C：`mark_truncated` 生产者（完全没有）」「C：`content_origin` 在 Office 侧整体失效」「C：`.xls`/`.ppt` 分类」「C：加密 OOXML 分类」「C：macroEnabled 声明」**均已在 `d24ee91`/`c36bc18`/`0774c22`/`0ebd50e` 闭合**。16 §3.3 的「ADR-011 验收 11 缺守卫」也已由 `54dd964` 补上（`tests/test_service.py:249`） |

---

## 附：本次实际运行

```bash
# 对标仓（zhiman/file-parser-api @ faf84fa）
git log -1 --format='%H %ad' --date=iso          # faf84fa 2026-11-24
git rev-list --left-right --count f2d2d5e...HEAD # orca 副本：0 领先 / 1351 落后
find app -name '*.py' | xargs wc -l | tail -1     # 61548 total
find tests -name 'test_*.py' | wc -l              # 558
# AST 全量扫描：40 个 app/**/*.py 全部可解析，0 SyntaxError
# 字段写入面：205 声明 / 185 写入 / 20 死字段 / 6 未声明泄漏
.venv/bin/python -c "..."  # pydantic 2.11.7 实跑：ctor 拦未声明、model_copy 放行未声明

# Pumice（liaohe/Pumice @ fecdc5b + 未提交的前端改动）
python3 -c "from pumice.plugins.formats import FORMATS; print(len(FORMATS))"  # 22
detect_format('a.docx', 加密OOXML)   # None（配合 is_encrypted_container → 422 encrypted）
format_for_extension('.docm'/'.xlsm'/'.pptm'/'.ppsm'/'.xls'/'.ppt'/'.html')  # 全部有值
format_for_extension('.json'/'.jsonl'/'.yaml'/'.yml'/'.xml')                # 全部 None
parse_txt('中文'.encode('gbk'), ctx)  # ParseError: corrupt
```

**未运行**：任何构建、测试套件、服务启动（按任务约束）。Pumice 侧的 `detect_format` 等为纯函数调用，
不落盘、不起服务。
