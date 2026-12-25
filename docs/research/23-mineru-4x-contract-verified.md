# 23 · MinerU 4.x 协议契约逐条核验（2026-12-25）

对 `docs/research/17-mineru-default-2026.md` 里 15 条 4.x 破坏性变更声明做**独立一手核验**。
17 号报告自标「客户实例版本未知」「未在断网环境实跑」，本报告不引用它的结论，只用上游源码 / 官方文档 / 包元数据重新取证。

## 〇、核验方法与三档定义

| 档位 | 含义 | 本报告怎么取得 |
|---|---|---|
| **源码核验** | 读上游 tag 下的文件原文（必要时跑起来） | `git archive mineru-4.5.1-released`（`33da3bd`）解到 `/tmp/mineru-451`；另定点读 `3.2.3 / 3.3.0 / 3.4.5 / 4.0.0 / 4.0.12 / 4.1.0 / 4.2.0 / 4.3.0 / 4.4.0 / 4.4.6 / 4.5.0` |
| **运行核验**（源码核验的加强档） | 用上游真实代码跑出响应 | ① 从 PyPI 取 `docvortex-0.9.2` wheel（4.5.1 硬钉 `docvortex>=0.9.2,<0.10`），解包后用 `MiddleJson.model_json_schema(by_alias=True)` 生成 JSON Schema；② 用 `fastapi.testclient.TestClient` 挂**真实** `mineru.kit.file_parse.app.create_app` + `httpx.MockTransport` 假上游，跑完整请求矩阵 |
| **文档声称** | 上游文档写了，但本轮未实跑 | `docs/en/**`、`docs/next/**` |
| **取不到** | 拿不到一手证据 | 明确标注，不推断 |

元数据直查：PyPI JSON API（`mineru` / `docvortex` / `mineru-vl-utils` / `mineru-llama-cpp` / `magic-pdf` / `pdftext` 等）、Hugging Face `api/models/*`、ModelScope `api/v1/models/*`。
依赖闭包用自写 BFS 遍历 PyPI `requires_dist`（跳过 `extra ==`），得 **104 个包**。

---

## 一、15 条逐条判定

### 1. 4.1 起主 API Server 与 Router 都不暴露 `/file_parse`；同步单文件形态独立成 `mineru-kit file-parse-server`，端点 `POST /v1/file_parse`，只收 multipart，字段白名单 7 个，未知/重复标量字段 400，`include_model_output` 传了即 400

**判定：真**（一处需要补精确：`include_model_output` 不是专门分支，是"不在白名单"顺带 400）

- `mineru-4.5.1-released:mineru/parser/api_server.py:1389` `_router = APIRouter(prefix="/v1")`；该 router 只有 7 个 GET（`:1443 /health`、`:1467 /models`、`:1484 /models/{model}`、`:1510 /tiers`、`:1529 /files/{file_id}`、`:1574 /files/{file_id}/content`、`:1688 /usage`）；Tasks router（`mineru/tasks/http.py:200-277`）只有 `POST /v1/tasks`、`GET /v1/tasks/{id}`、`PUT /v1/tasks/{id}/uploads/{file_id}`、`POST /v1/tasks/{id}/cancel`。**全仓无 `/file_parse` 路由**。
- Router：`mineru/kit/router/app.py:324,353,364,373,394,409,421` + `include_router(build_task_router(...))`（`:437`），同样无 `/file_parse`。
- 4.1.0 定点复核：`git grep file_parse mineru-4.1.0-released -- mineru/parser mineru/kit/router` → **空**；`mineru-4.1.0-released:mineru/kit/file_parse/app.py:279` 首次出现 `@application.post("/v1/file_parse")`。
- **⚠ 补一条 17 号报告没写的**：4.0.0–4.0.12 的**主 API Server 自己暴露 `/v1/file_parse`**（`mineru-4.0.12-released:mineru/parser/task_api.py:379` `APIRouter(prefix="/v1")` + `:425-426` `@router.post("/file_parse")`），但形态是第三种：选项走 **query string**，multipart 只允许 `files`（`:213-219`，任何非 `files` 表单字段直接 `_invalid`）。4.0.0 则完全没有该端点。所以「4.x」实际有 **三种** `/file_parse` 形态，不能只做 3.x/4.x 二分。
- 入口注册：`mineru/kit/main.py:39-41` `file-parse-server` → `file_parse_server_cmd`；默认 `127.0.0.1:8003`（`mineru/kit/commands/file_parse_server.py:17-18`）。
- 字段白名单与 400 —— **代码级精确项 ①**：
  - `mineru/kit/file_parse/app.py:144`：`allowed = {"file", "request_id", "wait_timeout", "tier", "ocr_mode", "page_range", "output_formats"}`
  - `mineru/kit/file_parse/app.py:149-150`：`if set(form) - allowed or any(len(form.getlist(key)) != 1 for key in form if key != "output_formats"): raise GatewayError("invalid_request", "Unknown or repeated scalar multipart fields", 400)`
  - 4.1.0 同款在 `:136` / `:142`。
  - `include_model_output` 不在 `allowed` 里 → 走同一条 400 分支；上游专门有回归测试 `tests/unittest/test_file_parse.py:603-616`（`"false"` / `"true"` 两种取值都断言 400 且不创建上游任务）。
- **运行核验**（真实 wrapper + mock 上游）：

| 请求 | 实测 |
|---|---|
| `files={"file": ...}` 正常 | 200 附件 |
| 多带 `backend=pipeline` | 400 `invalid_request` / `Unknown or repeated scalar multipart fields` |
| `tier` 重复两次 | 400 `invalid_request` / 同上 |
| `include_model_output=false` | 400 `invalid_request` |
| 3.x 全套载荷（`files` 复数 + `lang_list`/`backend`/`parse_method`/`return_middle_json`/`effort`） | 400 `invalid_request` / 同上 |
| `?wait_timeout=5` 查询串 | 400 `invalid_request` / `Parameters must be supplied as multipart fields`（`app.py:140-141`） |
| `application/json` 或 `application/octet-stream` | 415 `unsupported_media_type`（`app.py:142-143`） |
| 两个 `file` | 400（`max_files=1`，`app.py:148`） |
| 空文件 | 400 `invalid_request`（`app.py:187-188`） |
| OpenAPI 声明 | `additionalProperties: false`，properties = 7 个白名单字段 |

档位：**源码核验 + 运行核验**。

### 2. multipart 字段名从复数 `files` 变成单数 `file`

**判定：真**

- 3.x：`mineru-3.2.3-released:mineru/cli/api_request.py:56-62` `files: Annotated[list[UploadFile], File(...)]`（复数、可多文件）。
- 4.0.12：`mineru-4.0.12-released:mineru/parser/task_api.py:216-217` `request.form(max_files=MAX_TASK_FILES, max_fields=0)` + `files = form.getlist("files")`。
- 4.1+ wrapper：`mineru/kit/file_parse/app.py:148` `request.form(max_files=1, ...)`、`:151` `upload = form.get("file")`、`:152-155` 断言"恰好一个文件且其余字段都是文本"。
- 运行核验：`files={"files": ...}` → 400。

档位：**源码核验 + 运行核验**。

### 3. 成功响应从 JSON 变成原始附件字节，带 `Content-Disposition`/`X-Request-ID`/`X-Task-ID`；202 = `StatusResponse` + `Location` + `Retry-After: 2`

**判定：真**（补精确：扩展名规则是「单 docx→.docx、单 html→.html、其余一律 .zip」）

- `mineru/kit/file_parse/app.py:215-224`：扩展名 `formats[0] if len(formats) == 1 and formats[0] in {"docx", "html"} else "zip"`；`TemporaryFileResponse(path, filename=f"{stem}.{extension}", media_type=MIME_TYPES[extension], headers={"X-Request-ID": ..., "X-Task-ID": ...})`。`MIME_TYPES` 在 `:33-37`。
- 202：`app.py:231-235` `headers={"Location": payload["status_url"], "X-Request-ID": ..., "Retry-After": "2"}`（`X-Task-ID` 仅在已确认时加），body = `StatusResponse`（`:40-49`，7 个字段全在）。
- `Content-Disposition` 由 Starlette `FileResponse(filename=...)` 生成。
- 运行核验：

| 场景 | 实测 |
|---|---|
| 同步成功（default） | 200，`content-type: application/zip`，`content-disposition: attachment; filename="report.zip"`，`x-request-id`、`x-task-id` 都在 |
| 单 docx | 200，`application/vnd.openxmlformats-officedocument.wordprocessingml.document`，`filename="x.docx"` |
| 单 html | 200，`text/html; charset=utf-8`，`filename="x.html"` |
| latex / 多格式 / 重复 docx | 200，`application/zip`（latex 与多格式都是 zip；`docx,docx` 去重后按单 docx 走） |
| `wait_timeout=0` | **202**，`location: .../v1/file_parse/probe-202`、`retry-after: 2`、`x-request-id`、`x-task-id`，body 7 字段 |
| `GET /v1/file_parse/{id}` | 200 StatusResponse |
| `GET /v1/file_parse/{id}/result` 未完成 | 409 `result_not_ready` |
| `GET /v1/file_parse/{不存在的 id}` | 404 `request_not_found` |

- 3.x 对照：`mineru-3.2.3-released:mineru/cli/fast_api.py:693-742`，非 ZIP 时返回 `JSONResponse({**task_payload, "backend", "version", "results": result_dict})`；ZIP 时才走附件。

档位：**源码核验 + 运行核验**。

### 4. `output_formats` ∈ `{default, docx, html, latex}`；`default` = ZIP（`markdown.md` + `middle_json.json` + `structured_content.json` + `images/`；分页时附 `pagination/source.pdf` + `pagination/plan.json`）

**判定：真** —— **代码级精确项 ②**

- 合法取值定义处：`mineru/task_types.py:6-7`
  ```python
  TaskOutputFormat = Literal["default", "docx", "html", "latex"]
  TASK_OUTPUT_FORMATS: tuple[TaskOutputFormat, ...] = ("default", "docx", "html", "latex")
  ```
  被 `mineru/kit/file_parse/app.py:26,121`（OpenAPI enum）和 `mineru/tasks/contracts.py:110`（`output_formats: list[TaskOutputFormat]`，`extra="forbid"`）消费；wrapper 侧 pydantic 校验失败 → 400（`app.py:175-176`）。
  4.1.0 同款：`mineru-4.1.0-released:mineru/task_types.py:6-7`。
- ZIP 内容：`mineru/parser/task_outputs.py:27-41`（default 三件 + `pagination/source.pdf` / `pagination/plan.json`）、`:42-50`（`document.docx` / `document.html` / `document.tex`）、`:58-71`（单 docx/html 直接写裸文件，其余 `result.zip`；`images/` 目录项在 `:67-68`，素材在 `:69-70`）。
- 运行核验（`default` 的 ZIP namelist，原样透传上游产物）：
  `['images/', 'images/page_0_image_0.webp', 'markdown.md', 'middle_json.json', 'pagination/plan.json', 'pagination/source.pdf', 'structured_content.json']`
- 非法值 `output_formats=pdf` / 空串 → 400 `invalid_request` / `Invalid parsing parameters or wait_timeout`。
- 文档声称同款：`docs/en/usage/tasks.md:238-247`、`docs/en/usage/file_parse.md:78-84`。

档位：**源码核验 + 运行核验**。

### 5. `lang_list` 在 4.x 已移除；`backend`→`tier`（`flash/basic/standard/advanced`）；`parse_method`→`ocr_mode`

**判定：真**（`lang_list` 需精确到「4.0.0 有一个内部同名函数，不是协议字段」）

- `lang_list`：`mineru-4.5.1-released` 全树 `grep -rn "lang_list"` → **0 命中**；`git grep -l lang_list` 在 `4.0.12 / 4.1.0 / 4.5.1` → **空**。`mineru-4.0.0-released` 唯一命中是 `mineru/model/ocr/language.py:118-121` 的内部校验函数 `validate_public_ocr_lang_list(lang_list)`，**不是 HTTP 字段**。3.x 侧是公开表单字段：`mineru-3.2.3-released:mineru/cli/api_request.py:63-86`（`lang_list: Annotated[list[str], Form(...)] = ["ch"]`）。
- `backend`：`4.5.1` 无任何 `backend` 请求字段；4.x HTTP 层只有 `tier`（`mineru/tasks/contracts.py:98-107`，`mineru/types.py:87-99` `TIERS = ("flash","basic","standard","advanced")`）。wrapper OpenAPI enum 实测 = `["flash","basic","standard","advanced"]`。3.x 侧 `backend` 是表单字段（`api_request.py:87-97`，默认 `hybrid-auto-engine`）。
- `parse_method`：`4.1.0 / 4.5.1` 全树 grep → **0 命中**（4.0.12 只在 `docs/next/api/tasks.md` 里出现过一次文字）；4.x 对应字段是 `ocr_mode: Literal["auto","txt","ocr"] = "auto"`（`mineru/tasks/contracts.py:108`）。实测 `ocr_mode=nope` → 400。
- **额外发现**：Pumice 现在发的 `effort`（`mineru.py:115`）在 4.x **没有 HTTP 对应物**——`effort` 只作为内部解析档位存在（`mineru/backend/analysis/pdf/window.py:223` `effort: Literal["medium","high","xhigh"]`），由 `tier` 决定（`mineru/parser/api_server.py:1713-1715` "执行 effort 仍由 tier 决定"）。
- 运行核验：`tier=nope` → 400；OpenAPI `tier.enum` = 四档。

档位：**源码核验 + 运行核验**。

### 6. 页范围 `start_page_id`/`end_page_id`（0 基闭区间）→ `page_range`（1 基字符串），支持离散集合，倒序报 `page_range_invalid`

**判定：真**（补精确：经 wrapper 时 HTTP 状态是 **502**，不是 400；错误码才是 `page_range_invalid`）

- 3.x：`mineru-3.2.3-released:mineru/cli/api_request.py:168-175` `start_page_id: int = 0` / `end_page_id: int = 99999`，描述写明 "beginning from 0"。
- 4.x 字段：`mineru/tasks/contracts.py:109` `page_range: str = ""`；wrapper 侧 `mineru/kit/file_parse/app.py:144,171`。
- 语法实现（4.5.1 硬钉的 `docvortex 0.9.2`，wheel 内 `docvortex/document/page_range.py`）：
  - `PAGE_RANGE_DESCRIPTION`："1-based inclusive ranges, e.g. '1-5,8,r3-r1'; 'r1' is the last page and 'all' selects every page… Reversed ranges, '~' and negative page numbers are invalid."
  - `_SEGMENT_PATTERN = re.compile(r"(r?[1-9][0-9]*)(?:\s*-\s*(r?[1-9][0-9]*))?")`；`_parse_segments` 逐段 `fullmatch`，失败 → `page_range_invalid`；`(start > 0) == (end > 0) and start > end` → "reversed ranges are not supported"；`parse_page_range` 把 1 基转成 0 基索引。
  - MinerU 侧薄封装：`mineru/parser/page_range.py:21-34`。
- 运行核验（直接调用 docvortex 0.9.2 解析器）：

| 输入 | `normalize_page_range_input` |
|---|---|
| `5` / `1-5` / `1-3,7,10-12` / `all` / `r1` / `r5-r1` / `1-5,8,r3-r1` / `""` / `" 1 - 5 "` | 通过（`" 1 - 5 "` 归一为 `1-5`；`1,1,2` 去重成 `1-2`） |
| `0` / `-1` / `1~5` / `abc` / `r0` / `１-５` | `page_range_invalid`（param=`page_range`） |
| `5-1` / `r1-r5` | `page_range_invalid` / "reversed ranges are not supported" |

  对 10 页文档求值：`1-3,7,10-12` → 0 基 `[0,1,2,6,9]`（越界页被丢弃）；`r5-r1` → `[5..9]`；`r1` → `[9]`。
- **wrapper 的行为（重要）**：`mineru/kit/file_parse/models.py:46-53` 的 `ParseOptions.normalize` **只做 `strip()` 和把 `all` 归一成 `""`**，不校验语法；语法错误由上游 Tasks 拒绝后回传。实测：wrapper 收到 `5-1` / `0` / `-1` / `abc` / `r1-r5` → **HTTP 502**，body `error.code = "page_range_invalid"`、`error.upstream_status = 400`。合法值（`1-5` / `all` / `r5-r1` / `1-3,7,10-12`）→ 202/200。直接打 Tasks API（`mineru/tasks/http.py:47-55`）才是 400。
- 文档声称：`docs/en/usage/tasks.md:37,194`、`docs/en/usage/file_parse.md:40`。

档位：**源码核验 + 运行核验**。

### 7. `middle_json` 从字符串变成 `docvortex.middle` 2.0 对象：`{schema, schema_version:"2.0", metadata:{file_suffix, producer:{name,version}, document?}, extensions, is_full_document, pages}`

**判定：部分** —— 字段集合对，但**「后五项必填」不准确**：`extensions` 不在 JSON Schema 的 `required` 里

- 3.x 是字符串：`mineru-3.2.3-released:mineru/cli/fast_api.py:401-410` `get_infer_result()` 直接 `fp.read()` 返回 `str`；`:462-463` `data["middle_json"] = get_infer_result("_middle.json", ...)`。
- 4.x 是对象：`docvortex 0.9.2` `docvortex/schema.py:1076-1099` `class MiddleJson(DocumentModel)`：`schema_id: Literal["docvortex.middle"] = Field(alias="schema")`、`pages: list[PageInfo]`、`is_full_document: bool`（无默认值，必填）。
- 实际 `required`（`MiddleJson.model_json_schema(by_alias=True)`）：**`["schema", "schema_version", "metadata", "pages", "is_full_document"]`** —— `extensions` **不在其中**（`schema.py:951` `extensions: dict[str, JsonValue] = Field(default_factory=dict)`）。顶层 `additionalProperties: false`（`schema.py:283` `extra="forbid"` + 生成的 schema 已确认）。
  实践上 MinerU 写出的文档**一定带** `extensions`：`schema.py:975-989` 的 `_serialize_document` 无条件回填 `schema_id/schema_version/extensions`。所以「读入不强制、写出必有」。
- `metadata`：`schema.py:928-934` `DocumentMetadata{file_suffix: FileSuffix, producer: Producer, document: DocumentProperties | None}`，`required = ["file_suffix", "producer"]`，`additionalProperties: false`；`Producer`（`:896-900`）`required = ["name","version"]`。
- 读入必须同时匹配身份：`schema.py:991-1002` `from_dict` 校验 `value["schema"] == "docvortex.middle"` 且 `schema_version == "2.0"`，否则 `ValueError("…reparse the source document")`；`_require_document_wire_identity`（`:936-939`）把身份塞进 JSON Schema 的 `required`。
- 文档声称：`docs/next/middle-json/envelope.md`、`current-medium.md:39-51`。

档位：**源码核验 + 运行核验**（JSON Schema 由 4.5.1 硬钉的 wheel 现场生成）。

### 8. 页形状从 `{preproc_blocks, para_blocks, discarded_blocks, page_size:[w,h], page_idx}` 变成只有两个键 `{page_idx, blocks}`（`additionalProperties: false`）

**判定：真**

- 4.x：`docvortex/schema.py:1048-1052` `class PageInfo(_StrictMiddleModel): page_idx: int = Field(ge=0); blocks: list[PageBlock] = Field(default_factory=list)`。生成 schema：`properties = ["blocks","page_idx"]`、`required = ["page_idx"]`、**`additionalProperties: false`**。
- 3.x 对照：`mineru-3.4.5-released:docs/en/reference/output_files.md:117-132` 列出 `pdf_info` → `preproc_blocks / page_idx / page_size / images / tables / interline_equations / discarded_blocks / para_blocks`。
- 生成 schema 全文检索：`"lines"` / `"spans"` / `preproc_blocks` / `para_blocks` / `page_size` / `discarded_blocks` / `pdf_info` → **全部 False**（一个都没有）。
- 页尺寸不在页上，在 `extensions.docvortex_layout.pages[].width_pt/height_pt`（`docvortex/foundation/_pdf_layout.py:5` `LAYOUT_EXTENSION = "docvortex_layout"`；MinerU 写入处 `mineru/backend/analysis/pdf/pipeline.py:178-186`、`mineru/backend/analyze.py:166-169`）。
- 附带硬约束（17 号报告没写，Pumice 解析时会踩）：`schema.py:1054-1073` 顶层 block 的 `index` 必填、唯一、严格递增；嵌套 block 禁止带 `continues_prev`；`schema.py:1083-1099` `file_suffix ∈ {pdf, ofd}` 时**每个顶层 block 必须有 bbox**。
- `bbox` 恒为归一化 `[0,1]` 且要求 `x1>x0`、`y1>y0`（`schema.py:472-487`）。

档位：**源码核验 + 运行核验**。

### 9. 块类型从自由字符串变成 16 个顶层 discriminator；视觉父块 `content` 只能是 `{table_body, table_caption, table_footnote}` 之类

**判定：真**

- `docvortex/schema.py:148-163` `PageBlockTypes` = **16 个**，与声明逐字一致：
  `aside_text, chart, code, doc_title, equation, footer, header, image, index, list, page_footnote, page_number, paragraph_title, ref_text, table, text`
- 生成 schema 的 `PageInfo.blocks.items.discriminator.mapping` 实测 16 个键，同上。
- `PageBlock` 联合体在 `schema.py:765-782`（`Field(discriminator="type")`）。
- 完整 `BlockType` 枚举是 **29 个**（`schema.py:72-115`），多出的 13 个是子块：`image_body/image_caption/image_footnote`、`table_body/table_caption/table_footnote`、`chart_body/chart_caption/chart_footnote`、`code_body/algorithm_body/code_caption/code_footnote`。
- 视觉父块 `content` 的 discriminator mapping（生成 schema 实测）：`TableBlock.content` → `{table_body, table_caption, table_footnote}`；`ImageBlock.content` → `{image_body, image_caption, image_footnote}`；`ChartBlock` 同构；`CodeBlock.content` → `{code_body, algorithm_body, code_caption, code_footnote}`。
- `_VisualBlockBase`（`schema.py:670-688`）强制**恰好一个 body**，且 body 的 `index`/`bbox` 必须与父块一致。
- 文档声称：`docs/next/middle-json/current-medium.md:106-119`。

档位：**源码核验 + 运行核验**。

### 10. 文本从 `lines[].spans[].content` 三层嵌套变成 `content: [InlineSpan]`；span 类型 `text`（`content` + `styles` ∈ 7 种）/ `equation_inline` / `code_inline` / `hyperlink`（`url` + 子 span，禁嵌套）

**判定：真**

- `docvortex/schema.py:496-505` `InlineContentBlock.content: list[InlineSpan]`；`InlineSpan`（`:410-413`）= `Union[TextSpan, EquationInlineSpan, CodeInlineSpan, HyperlinkSpan]` + `Field(discriminator="type")` —— **四种**变体，与声明一致。
- `TextSpan`（`:343-357`）：`type="text"`、`content: str (min_length=1)`、`styles: list[InlineStyle]`；`InlineStyle`（`:322-330`）实测 enum = `["bold","italic","underline","emphasis","strikethrough","superscript","subscript"]`；`superscript` 与 `subscript` 互斥；样式按固定顺序去重。
- `EquationInlineSpan`（`:360-372`）/ `CodeInlineSpan`（`:375-379`）：只有 `type` + `content`（公式禁纯空白）。
- `HyperlinkSpan`（`:388-407`）：`url`（过 `sanitize_hyperlink_target`，危险协议/本地路径/控制字符被拒）+ `content: list[NonLinkInlineSpan]`（`:382-385` = text/equation_inline/code_inline）→ **结构上禁止嵌套 hyperlink**；生成 schema 的 mapping 实测只有 `code_inline / equation_inline / text`。
- 归一化：相邻同样式 TextSpan 合并、相邻同 url hyperlink 合并（`:419-452`）。
- 生成 schema 全文无 `"lines"` / `"spans"`（见第 8 条）。
- 文档声称：`docs/next/middle-json/current-medium.md:53-92`（含 `[IMG-1]` 段内小图 HyperlinkSpan 的页内编号规则）。

档位：**源码核验 + 运行核验**。

### 11. 4.5 默认开启页面矫正，矫正页 bbox 是矫正后坐标，回原文要左乘 `extensions.mineru_source_transforms`

**判定：真**（补精确：**4.5.0** 引入，4.4.6 没有；且只在 `parse_mode == "ocr"` 且版面模型支持几何预测时生效）

- 默认值：`mineru/config.py:624` `page_rectification: bool = True`（`ModelConfig`）。
  - `mineru-4.5.0-released:mineru/config.py:624` 同款；`mineru-4.4.6-released:mineru/config.py` grep `page_rectification` → **空**。
- 生效条件：`mineru/backend/analysis/pdf/window.py:416` `if parse_mode != "ocr" or not supports_geometry or not get_config().model.page_rectification: return layout_model.batch_predict(...)`（不做矫正）。
- 写入 transforms：`mineru/backend/analysis/pdf/pipeline.py:191` `transforms = {str(idx): page.to_source for idx, page in (rectified_pages or {}).items()}` → `mineru/backend/analyze.py:170-173` `extensions[SOURCE_TRANSFORMS] = remap_source_transforms(result.source_transforms, page_index_map)`。
- 常量与回映射实现：`mineru/integrations/source_geometry.py:14` `SOURCE_TRANSFORMS = "mineru_source_transforms"`；`:13` 注释「页号为原文零基页码，矩阵作用于显示方向的归一化坐标，不重复应用 PDF 的 /Rotate」；`:32-48` `_source_bbox` 投影四角点 → 取外接框 → 裁到 `[0,1]`；`:51-58` `source_page` 按 `str(page.page_idx)` 取矩阵，**没有矩阵就原样返回**。
- 关闭开关：`MINERU_MODEL_PAGE_RECTIFICATION=false`（通用前缀机制 `mineru/config.py:161-181` `_collect_env_overrides`；文档 `docs/en/reference/changelog.md:39`）。
- 文档声称：`docs/next/middle-json/envelope.md:41-51`（左乘 3×3 逆矩阵后除以第三分量）、`docs/en/reference/output_files.md:166`。

档位：**源码核验**（未实跑矫正）。

### 12. 能力发现 `GET /health` → `/v1/health`（`features` 改为 `{task_output_formats, sources}`，新增 `runtime.device`）；`/v1/tiers` 只描述 PDF/图片档位

**判定：部分** —— 路径变更与 `/v1/tiers` 语义为真；`features` / `runtime` 的形状**随小版本演进**，不是一次性切换

| 版本 | health 路径 | `features` | `runtime` |
|---|---|---|---|
| 3.2.3 / 3.4.5 | `GET /health`（`fast_api.py:1348` / `:1352`），无 `/v1` 前缀 | 无 `features`；有 `protocol_version`、`queued_tasks` 等计数 | 无 |
| 4.0.0–4.0.12 | `GET /v1/health`（`api_server.py:1854+1909`） | `{webhook, output_formats, sources}`（`api_server.py:300-304`），`sources = ("file_id","url","inline")`，`output_formats = ("markdown","middle_json","structured_content","zip")` | 无 |
| 4.1.0 | `/v1/health` | `{webhook, task_output_formats, sources}`，`sources = ["upload","url"]` | 无 |
| 4.2.0 | `/v1/health` | 同上 + `webhook` | `runtime: {device: "cpu"\|"gpu"}` 出现 |
| 4.3.0–4.5.1 | `/v1/health` | `{task_output_formats, sources}`（`webhook` 已删） | `runtime.device` |

- 4.5.1 定义：`mineru/parser/api_server.py:184-202`（`HealthFeatures` / `HealthRuntime` / `HealthResponse`，`response_model_exclude_none=True` 意味着 `runtime` 为 `None` 时不出现）；handler `:1443-1461`。
- **4.x 没有根路径 `/health`**：`api_server.py` 只有 `prefix="/v1"` 下的 `"/health"`（`:1389` + `:1444`）；Router 只有 `@application.get("/v1/health")`（`mineru/kit/router/app.py:324`）。实测等价 app：`GET /health` → 404 `{"detail":"Not Found"}`。
- Router 的 `/v1/health` 是**聚合**健康 worker 的能力（`router/app.py:336-351`），`runtime` 只在 `managed_webui` 且单 worker 时才带（`:344-345`）；无健康 worker 时 503 `upstream_unavailable`。
- `/v1/tiers` 只描述 PDF/图片档位：`mineru/parser/api_server.py:1510-1523` docstring「发布 PDF/图片可选档位；原生文档的固定 Flash 能力不由该列表控制」；`docs/en/reference/migration_4_1.md`「`/v1/tiers` describes PDF/image capabilities only」。
- 4.5.1 认证中间件把 `/v1/health`、`/v1/models`、`/v1/tiers` 列为**公开路径**（`api_server.py:2158`）。

档位：**源码核验**（跨 tag 逐版比对）。

### 13. 4.x 有 `--api-key` Bearer（`invalid_api_key` 401）

**判定：真**（补精确：file-parse-server **自身没有任何鉴权**；3.x 完全没有 API key）

- 4.5.1：`mineru/parser/api_server.py:2161-2180` 中间件——`api_key` 为空则放行；否则要求 `Authorization: Bearer <key>` 精确相等，不符即 `_error_response(401, ErrorDetail(code="invalid_api_key", message="Invalid or missing API key"))`。公开路径 `:2158-2159`。
- CLI：`mineru/kit/commands/api_server.py:38` `--api-key`；Router 另有 `--admin-api-key`（`mineru/kit/router/cli.py:49-53`）与 worker Bearer（`mineru/kit/router/app.py:300-310`，401 `invalid_api_key`）。
- 4.0.12 已有：`mineru-4.0.12-released:mineru/parser/api_server.py:2815-2836`。
- **file-parse-server 自身不鉴权**：`docs/en/usage/file_parse.md:27`「The wrapper has no API-key authentication of its own… Add authentication at a reverse proxy」；`--api-key` 只是**转发给上游**的凭据（`mineru/kit/commands/file_parse_server.py:16`），且入站 `Authorization` 不转发（`client.py:96-110` 只对同源附加 key，跨源拒绝）。
- 3.x：`git grep -n "api_key|Authorization|Bearer" mineru-3.2.3-released / 3.4.5-released -- mineru/cli/fast_api.py mineru/cli/router.py` → **空**。

档位：**源码核验 + 文档声称**（wrapper 无鉴权一条只有文档 + 代码间接证据）。

### 14. 4.5.1 依赖闭包已无 PyMuPDF / doclayout_yolo / ultralytics

**判定：真** —— 但要连带修正 `mineru.py:7-8` 的注释：**PyMuPDF 从来不在 `mineru` 这个包名里**

- `mineru-4.5.1-released:pyproject.toml:40-80` 基础依赖 **39** 项（`tomllib` 实数；其中第 42 行 `mineru[torch]` 是 macOS arm64 的自引用条件依赖），逐项无 `PyMuPDF / pymupdf / doclayout_yolo / ultralytics / magic-pdf`；`vllm` 只在 `full` extra（`:107`）。
- PyPI `mineru==4.5.1` `requires_dist` 实查：同样 0 命中（`vllm` 仅 `extra == "full"`）。
- **传递闭包**：自写 BFS 遍历 PyPI `requires_dist`（跳过 extras），**104 个包**，对 `pymupdf / fitz / doclayout / ultralytics / magic-pdf` 五个关键字 → **0 命中**。闭包含 `docvortex 0.9.2`、`mineru-vl-utils 2.1.1`、`mineru-llama-cpp 0.2.4`、`pypdfium2 5.16.0`、`onnxruntime*`、`fastapi-offline` 等。
- 源码侧：`mineru-4.5.1-released` 全树 `grep -rn -i "pymupdf|import fitz"` → 只有 `docs/**/changelog.md` 的历史文字（`docs/en/reference/changelog.md:567`「Completely eliminated the dependency on `pymupdf`」）。PDF 渲染后端由环境变量切换（`mineru/backend/analysis/pdf/images.py:74,101` `DOCVORTEX_PDF_RENDER_BACKEND`）。
- 历史对照（用来判断 `mineru.py` 注释哪一段过期）：
  - `magic-pdf 1.3.12`（PyPI，AGPL-3.0）：`requires_dist` 含 **`PyMuPDF<1.25.0,>=1.24.9`** —— PyMuPDF 在 **1.x 的 `magic-pdf`** 里。
  - `mineru 2.0.0 / 2.5.4`（AGPL-3.0）：`pymupdf` **0 命中**；但 `pipeline` extra 有 `doclayout_yolo==0.0.4` + `ultralytics>=8.3.48,<9`（ultralytics 是 AGPL-3.0）。
  - `mineru 3.2.3 / 3.4.5`（`LicenseRef-MinerU-Open-Source-License`）：三者均 **0 命中**（3.2.3 基础依赖 29 项见 `mineru-3.2.3-released:pyproject.toml`）。
- 结论：`src/pumice/plugins/mineru.py:7-8`「MinerU 的依赖闭包含 PyMuPDF（AGPL-3.0 OR Artifex Commercial）」对 **2.0.0 及以后所有 `mineru` 版本都不成立**；真正的 AGPL 暴露面在 2.x 的 `pipeline` extra（ultralytics / doclayout_yolo）与 1.x 的 `magic-pdf`（PyMuPDF）。4.x 侧另外要看的许可是 `LicenseRef-MinerU-Open-Source-License`（`pyproject.toml:8`）本身。

档位：**源码核验 + 元数据核验**。

### 15. 4.5 权重只 `MinerU-4.5_models_torch/onnx`（HF `cardData.license: apache-2.0`），`PDF-Extract-Kit-1.0` / `MinerU2.5-2509`（AGPL-3.0）不在 4.5 registry 里

**判定：部分** —— 「不在 registry」与许可为真；「只 4.5 torch/onnx」不准确，registry 还有 VLM 权重

- `mineru/model/registry.py:84-89` `MODEL_REPOS` 恰好 4 项：
  1. `MinerU-4.5_models_torch`（`:15-34`，HF `opendatalab/MinerU-4.5_models_torch`）
  2. `MinerU-4.5_models_onnx`（`:45-69`，HF `opendatalab/MinerU-4.5_models_onnx`）
  3. `MinerU2.5-Pro-2605-1.2B`（`:36-42`，HF `opendatalab/MinerU2.5-Pro-2605-1.2B`）
  4. `MinerU2.5-Pro-2605-1.2B-GGUF`（`:72-82`，HF **`jinzhenj/`** 第三方上传）
  → 准确说法：**小模型只 4.5 torch/onnx；VLM 用 MinerU2.5-Pro-2605（+ 第三方 GGUF）**。
- 许可（HF `api/models/*` 实查）：

| 仓库 | `cardData.license` / tags |
|---|---|
| `opendatalab/MinerU-4.5_models_torch` | `apache-2.0`（tag `license:apache-2.0`） |
| `opendatalab/MinerU-4.5_models_onnx` | `apache-2.0` |
| `opendatalab/MinerU2.5-Pro-2605-1.2B` | `apache-2.0` |
| `jinzhenj/MinerU2.5-Pro-2605-1.2B-GGUF` | **无** `license:*` tag、`cardData` 缺失 |
| `opendatalab/MinerU2.5-2509-1.2B` | `agpl-3.0`（**不在** registry） |
| `opendatalab/PDF-Extract-Kit-1.0` | HF tags 无 license 标签；README front-matter `license: agpl-3.0`（**不在** registry） |

- ModelScope `OpenDataLab/MinerU-4.5_models_torch`：`License: "Apache License 2.0"`，`TotalStorageSize: 411648652`（≈411.6 MB）。
- `PDF-Extract-Kit-1.0` / `MinerU2.5-2509-1.2B` 在 `mineru-4.5.1-released` 全树 grep → 不出现在 `registry.py`（也未在 `mineru/model/download.py` 被引用）。

档位：**源码核验 + 元数据核验**。

---

## 二、三条代码级精确项（验收要点）

| # | 问题 | 确切位置 |
|---|---|---|
| ① | file-parse-server 字段白名单在哪一行、是否真的 400 未知字段 | 白名单 `mineru/kit/file_parse/app.py:144`；400 判定 `:149-150`（`set(form) - allowed` 或任一非 `output_formats` 字段 `getlist` 长度 ≠ 1）。4.1.0 对应 `:136` / `:142`。运行核验：未知字段 / 重复标量 / `include_model_output` / 3.x 全套载荷 → 全部 400 `invalid_request` |
| ② | `output_formats` 合法取值集合的定义位置 | `mineru/task_types.py:6-7`（`TaskOutputFormat` Literal + `TASK_OUTPUT_FORMATS` 元组）；wrapper OpenAPI enum `mineru/kit/file_parse/app.py:119-124`；pydantic 校验 `mineru/tasks/contracts.py:110`（`extra="forbid"`）。4.1.0 同在 `mineru/task_types.py:6-7` |
| ③ | ZIP 里 `middle_json.json` 的确切路径（有无目录前缀） | **无目录前缀，ZIP 根层**：`mineru/parser/task_outputs.py:31` `"middle_json.json": exported.to_json().encode(...)`，`:64-66` `zipfile.ZipFile(target, "w", ...) / archive.writestr(name, content)` 直接按 `entries` 的键写。唯一的嵌套项是 `pagination/source.pdf`、`pagination/plan.json`（`:40-41`）和 `images/`（`:67-70`）。运行核验 namelist = `['images/', 'images/page_0_image_0.webp', 'markdown.md', 'middle_json.json', 'pagination/plan.json', 'pagination/source.pdf', 'structured_content.json']` |

补充（③ 的素材命名规则，决定 Pumice 怎么引用图片）：`docvortex 0.9.2` `docvortex/export/_images.py::_register_image` 生成 `images/page_{page_idx}_{owner.type}[_image]_{owner.index}[_{ordinal}].{ext}`，冲突时追加 `_duplicate_{n}`；扩展名白名单 `jpg/jpeg/png/gif/webp/bmp/tiff/svg`。`mineru/parser/task_outputs.py:67-68` 在 `default` 或 `latex` 时总是先写一个空的 `images/` 目录项。

---

## 三、版本探测判据（4.x 分支要同时支持 3.x）

### 3.1 各形态的可观测指纹

| 指纹 | 3.x（3.2.3–3.4.5） | 4.0.0–4.0.12 api-server | 4.1+ api-server / Router | 4.1+ file-parse-server |
|---|---|---|---|---|
| `GET /health` | **200**，`{status:"healthy", version, protocol_version, queued_tasks, …}`（`fast_api.py:1348-1388`；不健康时 503 `{status:"unhealthy", error}`） | 404 | 404 | 404 |
| `GET /v1/health` | 404 | **200**，`features = {webhook, output_formats, sources}` | **200**，`features = {task_output_formats, sources}`（4.1 起），`runtime.device`（4.2 起） | 404 |
| `GET /openapi.json` paths | `/file_parse`, `/tasks`, `/tasks/{id}`, `/tasks/{id}/result`, `/health` | `/v1/health`, `/v1/tasks`, `/v1/file_parse`, … | `/v1/health`, `/v1/tasks`, …（**无** `/v1/file_parse`） | `/v1/file_parse`, `/v1/file_parse/{request_id}`, `/v1/file_parse/{request_id}/result`（title `MinerU File Parse`） |
| 同步单文件端点 | `POST /file_parse`（multipart `files` + 9 个表单字段，JSON 响应） | `POST /v1/file_parse`（选项走 **query**，multipart 仅 `files`） | 不存在 | `POST /v1/file_parse`（multipart `file` + 7 字段白名单，**二进制附件**响应） |
| 鉴权 | 无 | `--api-key` Bearer | `--api-key` Bearer | **无**（只转发上游 key） |

### 3.2 404 形状**不能**用来判版本

实测（等价 FastAPI app，注册了 `fastapi.HTTPException` 与 `Exception` 两个 handler，与 4.5.1 `api_server.py:2128-2156` 同构）：路由未命中一律是 Starlette 默认的 `404 {"detail":"Not Found"}`——**3.x 与 4.x 完全相同**（handler 按异常类 MRO 查找，路由 404 抛的是 `starlette.exceptions.HTTPException`，`fastapi.HTTPException` 是它的子类，注册不到）。
所以「看 404 形状」这条判据作废。可用的判据只有**路径是否存在** + **成功响应的字段**。

### 3.3 建议的探测顺序（只读、无副作用）

1. `GET {base}/v1/health`（超时 5 s）
   - 200 且 `features.task_output_formats` 存在 → **4.1+ api-server 或 Router**；再读 `version` 决定 `runtime`/`webhook` 是否可期。
   - 200 且 `features.output_formats` 存在（无 `task_output_formats`）→ **4.0.x api-server**，走第三形态（本次不做，但必须识别出来而不是当 3.x）。
   - 404 → 继续第 2 步。
2. `GET {base}/health`
   - 200 且含 `protocol_version` → **3.x**（`protocol_version == 2`，`mineru-3.2.3-released:mineru/cli/api_protocol.py:4`）。
   - 404 → 继续第 3 步。
3. `GET {base}/openapi.json`
   - 200 且 `info.title == "MinerU File Parse"` 或 paths 含 `/v1/file_parse` → **file-parse-server**（4.1+）。
   - 200 且 paths 含 `/file_parse` 且**无** `/v1/` 前缀 → 3.x 兜底确认。
   - 注意：两端都能用 `MINERU_API_ENABLE_FASTAPI_DOCS=0` 关掉（`api_server.py:2050,2060`；3.x `fast_api.py:213-217`），所以 openapi 404 **不能**当否定证据。
4. 全部拿不到（网络不可达 / 全部 404 / 5xx）→ **默认走 3.x 分支**。

### 3.4 为什么默认 3.x

- 现状 `mineru.py` 的 3.x 载荷是唯一有联调记录的形态；4.x 分支是新增代码，尚未在真实实例上跑过。
- 探测失败意味着「连不上」或「对面不是 MinerU」，此时两种分支都会失败，回落到已有实现不会引入新的失败模式。
- 4.0.x 这个第三形态**两种分支都跑不通**（它的 `/v1/file_parse` 会因多余表单字段 400），探测到就明确报「不支持的 MinerU 版本」比静默走 3.x 更好。

---

## 四、给 `mineru.py` 4.x 分支的实现要点（核验结论汇总，不含代码）

1. 端点 `POST {base}/v1/file_parse`（**不是** `/file_parse`），`Content-Type: multipart/form-data`，字段名 `file`（单数），**不要**带任何 query 参数。
2. 只发白名单字段；`lang_list / backend / parse_method / effort / return_middle_json / return_md / formula_enable / table_enable / image_analysis / start_page_id / end_page_id` **一个都不能带**（带了即 400）。3.x 的 `effort` 没有 4.x 对应物，质量档位改用 `tier`。
3. 页范围：`page_range` 字符串，**1 基**；`start/end`（0 基闭区间）要转换：`page_span=(s, e)` → `f"{s+1}-{e+1}"`；离散集合直接拼逗号；`all` / 空串等价（wrapper 会把 `all` 归一成 `""`）。倒序 / 0 / 负数 / `~` 会被上游拒。
4. 成功响应是**二进制附件**，按 `Content-Type` 分派：`application/zip` → 解 ZIP 取**根层** `middle_json.json`；`…wordprocessingml.document` → docx；`text/html` → html。Pumice 只要 middle JSON，所以 `output_formats` 固定发 `default`（默认就是 `["default"]`，可以不传）。
5. `wait_timeout` 建议显式给（默认 3600）；超时/0 会得到 **202** + `Location` + `Retry-After: 2`，随后轮询 `GET /v1/file_parse/{request_id}`，`completed` 后 `GET /v1/file_parse/{request_id}/result` 取同一份附件。202 不取消上游工作。
6. middle JSON 解析要整体重写：顶层 `schema/schema_version/metadata/extensions/is_full_document/pages`；页只有 `page_idx` + `blocks`；顶层 block 的 `index` 必填且严格递增；pdf/ofd 的顶层 block 必有归一化 `bbox`；文本走 `content: [InlineSpan]`（4 种 span）；表格 HTML 在 `table.content[type=table_body].content`；页尺寸在 `extensions.docvortex_layout.pages[].width_pt/height_pt`；`extensions.mineru_source_transforms[str(page_idx)]` 是 3×3 逆矩阵，缺页沿用原坐标。
7. 保留现有的响应体字节上限逻辑（`PUMICE_MINERU_MAX_MIDDLE_JSON_BYTES`），但 4.x 要卡在 **ZIP 解压后** 的 `middle_json.json` 上，并防 ZIP 炸弹（`middle_json.json` 单条目大小 + 总解压大小双卡）。
8. 3.x 与 4.x 的错误码体系不同：3.x 是 FastAPI 默认 `{"detail": …}` / 422；4.x api-server 是 `{"error": {code, message, param?}}`（`api_server.py:127-131`），wrapper 是 `{"error": {code, message, upstream_status}}`（`models.py:38-40`）。`invalid_api_key`(401) / `page_range_invalid` / `request_not_found`(404) / `result_not_ready`(409) / `unsupported_media_type`(415) 需要分别映射到 Pumice 的错误类型。

---

## 五、证据清单（本轮实际读过的文件）

上游源码（`opendatalab/MinerU`，tag `mineru-4.5.1-released` = `33da3bd`）：
`mineru/kit/file_parse/{app,models,service,client,settings,store}.py`、`mineru/kit/commands/file_parse_server.py`、`mineru/kit/main.py`、`mineru/kit/router/{app,cli,proxy,admin,workers}.py`、`mineru/parser/{api_server,task_api→tasks/http,task_outputs,page_range,pagination,base,tier,server_tiers}.py`、`mineru/tasks/{contracts,errors,http}.py`、`mineru/task_types.py`、`mineru/types.py`、`mineru/filetypes.py`、`mineru/config.py`、`mineru/model/registry.py`、`mineru/integrations/source_geometry.py`、`mineru/backend/analyze.py`、`mineru/backend/analysis/pdf/{pipeline,window,images}.py`、`mineru/backend/postprocess/legacy_schema_adapter.py`、`pyproject.toml`、`tests/unittest/test_file_parse.py`、`docs/en/usage/{file_parse,tasks,tiers}.md`、`docs/en/reference/{changelog,migration_4,migration_4_1,output_files}.md`、`docs/next/middle-json/{envelope,current-medium}.md`。

历史 tag 定点：`3.2.3`（`mineru/cli/{fast_api,api_request,api_protocol}.py`）、`3.3.0`（effort 引入）、`3.4.5`（`fast_api.py`、`docs/en/reference/output_files.md`）、`4.0.0`（无 `/file_parse`）、`4.0.12`（`parser/task_api.py`、`parser/api_server.py`）、`4.1.0`（`kit/file_parse/app.py`、`task_types.py`、`docs/en/reference/migration_4_1.md`）、`4.2.0 / 4.3.0 / 4.4.0`（health 形状）、`4.4.6 / 4.5.0`（`config.py` 页面矫正）。

第三方：`docvortex 0.9.2` wheel（`docvortex/schema.py`、`docvortex/document/page_range.py`、`docvortex/export/{files,_images,middle}.py`、`docvortex/assets/store.py`、`docvortex/foundation/_pdf_layout.py`）。
元数据：PyPI `mineru`（1.3.12 404 / 2.0.0 / 2.5.4 / 3.2.3 / 3.4.5 / 4.5.1）、`docvortex`、`mineru-vl-utils`、`mineru-llama-cpp`、`magic-pdf`、`pdftext`（0.6.3/0.7.0/0.7.1）、`metafile-render`、`mineru-magika`、`resvg-py`、`pypptx-with-oxml`、`pypdfium2`、`ziamath`、`nh3`、`mathml2omml`、`latex2mathml`、`fonttools`、`olefile`、`mammoth`、`openpyxl`、`python-docx`、`beautifulsoup4`、`lxml`；HF `api/models/*`（6 个仓库）；ModelScope `api/v1/models/OpenDataLab/MinerU-4.5_models_torch`。

---

## 版本探测判据

> 本节是**独立第二轮取证**（与 §三 同题不同路径）：§三 用真实 4.5.1 `create_app` 跑请求矩阵；本节用 `git show <tag>:<file>` 逐 tag 读**路由注册与响应模型原文**，并用 FastAPI 0.135.4 / Starlette 0.50.0 的**等价最小副本**跑探针矩阵交叉验证。两轮结论一致，本节补三处 §三 未覆盖的判据：**`/health` 在带 `--api-key` 的 4.x 上返回 401 而不是 404**、**探针的副作用边界**、**405 `Allow` 头可作方法级判据**。

### A.1 取证基线

| 对象 | 取法 | 档位 |
|---|---|---|
| `opendatalab/MinerU` master `c354f49`（`mineru/version.py = 4.5.1`） | `/tmp/mineru-src` 浅克隆，`sed -n` 逐行读 | 源码核验 |
| tag `mineru-3.2.3 / 3.3.1 / 3.4.0 / 3.4.5 / 4.0.12 / 4.1.0 / 4.2.0 / 4.2.1 / 4.2.2 / 4.2.3 / 4.4.2-released` | `git show <tag>:<path>` | 源码核验 |
| 探针行为（状态码 / 响应体 / `Allow` 头） | 用 `fastapi.testclient.TestClient` 挂三个**与上游同构**的最小 app（3.x 裸路由、4.x `/v1` 前缀 + 鉴权中间件 + `HTTPException`/`Exception` handler、file-parse wrapper 三路由），跑 6 探针 × 5 形态矩阵 | 运行核验（等价副本，非上游 app 本体） |
| `myhloli/DocVortex` @ `17f5105`（`version.py = 0.9.2`） | `/tmp/docvortex-src` | 源码核验 |
| `docvortex==0.9.2` wheel | PyPI JSON API → 下载 macOS arm64 wheel → 解包；`docvortex/schema.py` 与仓库克隆 **sha256 相同**（`a9a0db2f9cad31bc…`，39056 B） | 运行核验 |

### A.2 各形态的路由与响应原文

**3.x（`mineru/cli/fast_api.py`，四个 tag 全部逐字核过）**

- 路由**无前缀**：`git grep -n "APIRouter\|include_router"` 在 3.2.3 的 `fast_api.py` 上**零命中**；全树 `/v1` 只出现在 `mineru/data/io/s3.py`（boto3 文档 URL），不是路由。端点：`POST /file_parse`（3.2.3 `:1224`）、`POST /tasks`（`:1272`）、`GET /tasks/{task_id}`（`:1292`）、`GET /tasks/{task_id}/result`（`:1301`）、`GET /health`（`:1348`；3.3.1 / 3.4.0 / 3.4.5 均为 `:1352`）。
- `GET /health` 200 体（3.2.3 `:1374-1387`）：`{status:"healthy", version, protocol_version, queued_tasks, processing_tasks, completed_tasks, failed_tasks, max_concurrent_requests, processing_window_size, task_retention_seconds, task_cleanup_interval_seconds}`。不健康时 **503** `{status:"unhealthy", version, error}`（`:1350-1369`）。
- `protocol_version` 来自 `mineru/cli/api_protocol.py:2` `API_PROTOCOL_VERSION = 2`——**3.2.3 / 3.3.1 / 3.4.0 / 3.4.5 四个 tag 逐字相同**。
- **无鉴权**：`api_key` / `Authorization` / `Bearer` 在 3.2.3 与 3.4.5 的 `fast_api.py` 上零命中；中间件只有 `GZipMiddleware`（`:236`）。
- **无自定义 exception handler**：`git grep exception_handler` 零命中 → 走 FastAPI 默认（404 `{"detail":"Not Found"}`、405 `{"detail":"Method Not Allowed"}` + `Allow`、校验失败 422 `{"detail":[…]}`）。
- 3.x Router（`mineru/cli/router.py`）同构：`GET /health`（`:1554`）、`POST /tasks`（`:1459`）、`POST /file_parse`（`:1519`）；`health_payload()`（`:810-831`）同样带 `protocol_version`，多一个 `servers` 数组，无健康 worker 时 503 + `error`。同样无鉴权。
- **版本字符串不可信**：tag 名与 `version.py` 偏移——`mineru-3.2.3-released` 写 `3.2.2`、`3.3.1` 写 `3.3.0`、`3.4.0` 写 `3.3.1`、`3.4.5` 写 `3.4.4`。**所以判 3.x 只能靠 `protocol_version` 存在，不能靠 `version` 数值。**

**4.x api-server（master 4.5.1）**

- `_router = APIRouter(prefix="/v1")`（`mineru/parser/api_server.py:1389`），`application.include_router(_build_v1_router())`（`:2183`）。**因此 `:1444` 的 `"/health"` 实际是 `GET /v1/health`**；全仓 `"/health"` 字面量在 `mineru/**/*.py` 里只有这一处 + Router 的 `@application.get("/v1/health")`（`kit/router/app.py:324`）——**4.x 没有裸 `/health`**。
- `GET /v1/health` 200 模型（`:184-202`）：`HealthResponse{status:"ok", version, features:HealthFeatures{task_output_formats, sources}, runtime:HealthRuntime{device:"cpu"|"gpu"}|None}`，装饰器带 `response_model_exclude_none=True`（`:1446`）→ **未发布设备快照时 `runtime` 键直接缺席**（不是 `null`）。
- `protocol_version` 在 **4.5.1 全树零命中**（`grep -rn protocol_version mineru/`），4.0.12 / 4.1.0 tag 同样零命中 → **`protocol_version` 是干净的 3.x 专属标记**。
- 完整路由清单（由装饰器正则枚举）：`GET /v1/health`、`/v1/models`、`/v1/models/{model}`、`/v1/tiers`、`/v1/files/{file_id}`、`/v1/files/{file_id}/content`、`/v1/usage`；Tasks 路由（`mineru/tasks/http.py:202-270`）：`POST /v1/tasks`、`GET /v1/tasks/{task_id}`、`PUT /v1/tasks/{task_id}/uploads/{file_id}`、`POST /v1/tasks/{task_id}/cancel`。**无 `/file_parse`、无 `/v1/file_parse`**。
- 鉴权中间件（`:2158-2181`）：`_PUBLIC_PATHS = {"/v1/health","/v1/models","/v1/tiers"}`、`_PUBLIC_PREFIXES = ("/openapi","/docs","/redoc")`、另放行 `/v1/models/` 前缀；其余路径在**路由之前**比对 `Bearer`，不匹配即 `401 {"error":{"code":"invalid_api_key","message":"Invalid or missing API key"}}`。
- `GET /v1/tiers` = `{object:"list", data:[{id, description, current_model}]}`（`:1510-1521`；模型 `:234-244`）。

**4.x Router（`mineru/kit/router/app.py`）**：`GET /v1/health`（`:324-350`）键集与 api-server 相同（`status`/`version`/`features.task_output_formats`/`features.sources`），`runtime` 仅在 `managed_webui` 且单 worker 时透传；无健康 worker 时 503 `upstream_unavailable` / `recovery_failed`。鉴权只在 `managed_webui and worker_api_key` 时生效，公开集合与 api-server 逐字一致（`:299-311`）。

**4.x file-parse-server（`mineru/kit/file_parse/app.py`）**：`FastAPI(title="MinerU File Parse", version="1")`（`:273`）；只有三条路由 `POST /v1/file_parse`（`:288`）、`GET /v1/file_parse/{request_id}`（`:307`）、`GET /v1/file_parse/{request_id}/result`（`:317`）。**`grep -rn health mineru/kit/file_parse/` 零命中——wrapper 完全没有健康端点**。**自身无鉴权**（`docs/en/usage/file_parse.md`：「The wrapper has no API-key authentication of its own」；`--api-key` 只用于上游，`client.py:104-108`）。**OpenAPI 不受 `MINERU_API_ENABLE_FASTAPI_DOCS` 门控**（`app.py` 里无 `openapi_url`/`docs_url` 设置）→ `GET /openapi.json` 恒 200，`info.title == "MinerU File Parse"`。

**4.x 内的版本分界（判「能不能用」而不是「是不是 4.x」）**

| 字段 | 4.0.12 | 4.1.0 | 4.2.0 | 4.2.1 | 4.2.2 | 4.2.3 | 4.4.2 | 4.5.1 |
|---|---|---|---|---|---|---|---|---|
| `features.output_formats` | ✔ | — | — | — | — | — | — | — |
| `features.webhook` | ✔ | ✔ | ✔ | ✔ | — | — | — | — |
| `features.task_output_formats` | — | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ |
| `runtime.device` | — | — | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ |
| 主 server 自带 `/v1/file_parse` | ✔（query 选项 + multipart `files`） | — | — | — | — | — | — | — |

（4.1.0 的 `/file_parse` 已从 `parser/api_server.py` 消失，迁到 `mineru/kit/file_parse/`；`HealthFeatures` 在 4.1.0 同时有 `webhook` 与 `task_output_formats`；4.2.0 起 `HealthRuntime` + `response_model_exclude_none=True`；`webhook` 在 **4.2.2** 移除。）

### A.3 探针矩阵（等价副本实测，6 探针 × 5 形态）

| 探针 | 3.x api-server | 4.x api-server（无 key） | 4.x api-server（`--api-key`，未带 Bearer） | 4.x api-server（带 Bearer） | 4.x file-parse-server |
|---|---|---|---|---|---|
| `GET /v1/health` | 404 `{"detail":"Not Found"}` | **200** `{status,version,features:{task_output_formats,sources}}` | **200**（公开路径，鉴权绕过） | **200** | 404 |
| `GET /health` | **200** `{status:"healthy",version,protocol_version,…}` | 404 `{"detail":"Not Found"}` | **401** `{"error":{"code":"invalid_api_key",…}}` | 404 | 404 |
| `GET /file_parse` | **405** `Allow: POST` | 404 | **401** `invalid_api_key` | 404 | 404 |
| `GET /v1/file_parse` | 404 | 404 | **401** `invalid_api_key` | 404 | **405** `Allow: POST` |
| `GET /v1/tiers` | 404 | **200** `{object:"list",data:[…]}` | **200**（公开路径） | **200** | 404 |
| `GET /openapi.json` | 200，`info.title="FastAPI"`，paths `/file_parse`,`/health` | 200，`"MinerU API"`，paths 全 `/v1/*` | 200（`/openapi` 前缀公开） | 200 | 200，`"MinerU File Parse"`，paths `/v1/file_parse*` |

**三条 §三 未覆盖的判据（本轮新增）**

1. **带 `--api-key` 的 4.x 上，裸 `GET /health` 是 401 而不是 404。** 鉴权中间件在路由之前执行，`/health` 不在 `_PUBLIC_PATHS` 里（只有 `/v1/health` 在）。所以「`/health` 拿不到 200」不能直接判成「不是 4.x」——**必须先看状态码**：`401 + error.code == "invalid_api_key"` ⇒ 4.x（且需要凭据），`404 {"detail":"Not Found"}` ⇒ 真的没有这条路由。
2. **405 + `Allow: POST` 是可用判据。** `GET /v1/file_parse` → 405 `Allow: POST` 只有 wrapper 会给；`GET /file_parse` → 405 `Allow: POST` 只有 3.x 会给。方法级探针是 GET、命中 POST-only 路由，**不上传、不落盘、无状态变化**（wrapper 的 `_receive_file` 在 `app.py:142-143` 先看 `Content-Type`，非 multipart 直接 415；路由层就已经 405）。
3. **404 响应体形状确实不能判版本（复现确认）。** 路由未命中时 Starlette 抛 `starlette.exceptions.HTTPException`（`starlette/routing.py` `Router.not_found`），handler 查找按 `type(exc).__mro__` 走（`starlette/_exception_handler.py::_lookup_exception_handler`）；4.5.1 注册的是 `fastapi.HTTPException`（`:2143`），而它是 starlette 那个的**子类**，按 MRO 永远匹配不到。实测：注册了 handler 的 4.x 副本与无 handler 的 3.x 副本，未命中一律 `404 {"detail":"Not Found"}`，**handler 一次都没被调用**。结论与 §三 一致：只有「路径是否存在」+「成功响应的字段」可判。

### A.4 探针代价与副作用边界

| 探针 | 需要凭据？ | 副作用 | 依据 |
|---|---|---|---|
| `GET /v1/health` | **否**（4.x 公开路径；3.x 无鉴权） | 正常只读；**但引擎已死时会 latch**：`get_health` → `_require_model_preload_ready`（`:1430-1441`）→ `ExecutionStore.require_ready()`（`:887-897`），若 `runtime_owner.engine_error` 已置位则调 `fail_engine()`（`:872-885`）把在飞执行全部标 `engine_dead` 并取消。设备快照读取本身无副作用（`mineru/model/runtime/device_state.py:32-35` 注释「无副作用地读取本进程已发布快照」），`get_health` docstring 明说「不在请求中触发选型或模型初始化」（`:1452`） | `api_server.py:1430-1462, 872-897` |
| `GET /health` | 3.x 否；4.x **会 401** | 3.x 只读 `task_manager.is_healthy()`（3.2.3 `:1066-1080`），不派发任务 | 3.2.3 `fast_api.py:1348-1387` |
| `GET /openapi.json` | **否**（`/openapi` 前缀在 4.x 公开；3.x 无鉴权） | 无 | `api_server.py:2159` |
| `GET /v1/file_parse` / `GET /file_parse`（方法探针） | 4.x api-server 可能 401 | 无（不读 body、不落盘） | `app.py:142-143`；路由层 405 |

**503 不是「不是 MinerU」**：`/v1/health` 的 503 形状是 `{"error":{"code":…}}`，`code ∈ {engine_dead, engine_unavailable, model_preload_dependency_missing, model_preload_files_missing, model_preload_device_unavailable, model_preload_failed, task_timeout, server_shutting_down}`（`require_ready` `:887-897` + `_ModelPreloadError` `:1779-1782`）；3.x 的 503 是 `{status:"unhealthy", version, error:<str>}`。**两者都算「协议已识别、但服务不健康」**，应保留分支选择结果 + 熔断降级，而不是回落到默认分支。

### A.5 探测顺序（明确判据 + 失败回退）

前置：探测必须打**服务根**，不能打现在 `PUMICE_MINERU_URL` 里那个带 `/file_parse` 的完整 URL；超时 5 s；探针结果按 base URL 缓存（服务重启不改变协议，不必每次调用都探）。

1. **`GET {base}/v1/health`**
   - `200` 且含 `features.task_output_formats` ⇒ **4.1+ api-server 或 Router**。顺手读 `version`（判 4.2+ 是否有 `runtime`）、`runtime.device`（缺键即「未选型」，别当 `null`）。
   - `200` 且含 `features.output_formats`（无 `task_output_formats`）⇒ **4.0.x 第三形态**——它的 `/v1/file_parse` 走 query 选项 + multipart `files`，两种分支都跑不通，**显式报「不支持的 MinerU 版本」**，不要静默当 3.x。
   - `503` 且 `error.code` 属上表 ⇒ **4.x 但不健康**：分支仍选 4.x，走降级 + 熔断。
   - `401` 且 `error.code == "invalid_api_key"` ⇒ 4.x 公开路径**不会** 401，所以这不是 4.x api-server，多半是反向代理在拦；记「需要凭据」并继续第 2 步。
   - `404` ⇒ 第 2 步。
2. **`GET {base}/health`**
   - `200` 且含 `protocol_version` ⇒ **3.x**（`protocol_version == 2`）。`version` 只作诊断，不参与判定（tag 偏移）。
   - `200` 且有 `status` 但**无** `protocol_version` ⇒ 未知形态 ⇒ 报「不认识的 MinerU」。
   - `503` `{status:"unhealthy", error}` ⇒ **3.x 但不健康**：分支仍选 3.x，走降级 + 熔断。
   - `401` `invalid_api_key` ⇒ **4.x（带 `--api-key`）**，健康端点在 `/v1/health`。
   - `404` ⇒ 第 3 步。
3. **`GET {base}/openapi.json`**
   - `200` 且 `info.title == "MinerU File Parse"`（或 paths 含 `/v1/file_parse`）⇒ **file-parse-server（4.1+）**。
   - `200` 且 `info.title ∈ {"MinerU API", "MinerU V1 Router"}` ⇒ 4.x。
   - `200` 且 `info.title == "FastAPI"` 且 paths 含 `/file_parse`/`/health` 且**无 `/v1/` 前缀** ⇒ 3.x 兜底确认。
   - `404` ⇒ **不能当否定证据**：3.x（`fast_api.py:212-217`）与 4.x api-server（`api_server.py:2050,2060`）都能用 `MINERU_API_ENABLE_FASTAPI_DOCS=0` 关掉；只有 wrapper 的 OpenAPI 不受门控。⇒ 第 4 步。
4. **方法探针**（仅在前三步全 inconclusive 时）
   - `GET {base}/v1/file_parse` → `405 + Allow: POST` ⇒ **wrapper**；`404` ⇒ 不是 wrapper。
   - `GET {base}/file_parse` → `405 + Allow: POST` ⇒ **3.x**。
5. **全部失败**（网络不可达 / 超时 / 全 404 / 5xx / 形状不认识）⇒ **默认走 3.x 分支**。理由：
   - 3.x 载荷是 `mineru.py` 现状、唯一有联调记录的形态；4.x 分支是新增代码，尚未在真实实例上跑过。
   - 探测失败意味着「连不上」或「对面不是 MinerU」——此时两种分支都会失败，回落到已有实现**不引入新的失败模式**。
   - 反向默认 4.x 的风险不对称：把 3.x 实例当 4.x 会拿到 `422 {"detail":[{"loc":["body","files"],"msg":"Field required"}]}`（实测：4.x 的单数字段名 `file` 打 3.x 端点就是 422），属于**响亮失败**；而 3.x 端点对**未知表单字段一律忽略**（实测：4.x 的 `tier`/`output_formats` 混进 3.x 载荷照样 200），默认错方向可能静默产出错结果。所以默认必须是「有联调记录且失败可见」的那一侧。
   - 4.0.x 第三形态显式报错，不落默认。

**探测失败 ≠ 放弃**：默认 3.x 之后仍要保留「本次调用返回的形状提示」，例如 422 `loc: ["body","files"]` 出现时打一条 warning「疑似 4.x 实例被当成 3.x」，便于下次人工校正 `PUMICE_MINERU_URL`。

---

## docvortex.middle 2.0 字段清单

> 本节是对 §一 第 7–11 条的**字段级补全**，判据来自两条互相独立的路径，且结果**逐字节一致**：
> ① `myhloli/DocVortex` @ `17f5105` 的 `schemas/middle-2.0.json`（2647 行）+ `src/docvortex/schema.py`（1182 行）；
> ② PyPI `docvortex-0.9.2` wheel（4.5.1 硬钉 `docvortex>=0.9.2,<0.10`）解包后 `docvortex/schema.py` 与仓库克隆 **sha256 相同**（`a9a0db2f9cad31bc…`，39056 B），且用它现场生成的 `MiddleJson.model_json_schema()`（validation 与 serialization 两种 mode）与仓库 `schemas/middle-2.0.json` **完全相等**（31 个 `$defs`，逐项比对无差异）。
> 严格性用真实 0.9.2 模型实测：绝对 bbox、页上多余键、块上多余键、嵌套 `continues_prev`、顶层缺 `index` **全部被拒**。

### B.1 顶层（`MiddleJson`，`schema.py:1076-1099`）

| 键 | JSON Schema | 必填 | 说明 |
|---|---|---|---|
| `schema` | `const "docvortex.middle"` | **是** | Python 属性名是 `schema_id`，序列化键是 `schema`（`schema.py:953,1079`，`serialize_by_alias=True`）。读写 JSON 一律用 `schema` |
| `schema_version` | `const "2.0"` | **是** | |
| `metadata` | `$ref DocumentMetadata` | **是** | |
| `pages` | `array[PageInfo]` | **是** | `page_idx` 唯一且**严格递增**（`:1086-1090`） |
| `is_full_document` | `boolean` | **是** | 无默认值。Model 侧由 `not page_index_map` 派生（`:1035-1038`）：`true` = 整本解析，`false` = 选页/分页子集 |
| `extensions` | `object`，值为 `JsonValue` | **否** | **不在 JSON Schema 的 `required` 里**（`required = ["schema","schema_version","metadata","pages","is_full_document"]`）；只是 `_serialize_document`（`:975-990`）写出时无条件回填。读取侧不能假定它存在 |

顶层 `additionalProperties: false`。读取是**严格身份校验**：`from_dict` 要求 `schema` 与 `schema_version` 逐字相等，否则抛 `ValueError("Expected … reparse the source document")`（`:993-1005`），**不迁移历史格式**。

### B.2 `metadata`（`DocumentMetadata`，`:928-933`）

| 键 | 类型 | 必填 | 约束 |
|---|---|---|---|
| `file_suffix` | enum | **是** | 17 值（`FileSuffix`，`:50-70`）：`pdf, doc, docx, ppt, pptx, xls, xlsx, rtf, csv, tsv, epub, html, mhtml, ofd, odt, ods, odp` |
| `producer` | `$ref Producer` | **是** | `Producer`（`:896-900`）：`name`、`version` 均 `min_length=1`，两者必填，`additionalProperties:false` |
| `document` | `DocumentProperties \| null` | 否 | 默认 `null` |

`DocumentProperties`（`:903-926`）全部可选且都有默认值：`title`（str\|null）、`authors`/`keywords`/`languages`/`identifiers`（`list[str]`，读取时 strip + 去重，`:921-925`）、`subject`/`description`/`publisher`/`created_at`/`modified_at`/`creator_application`/`producer_application`（str\|null）、`page_count`（int ≥ 0 \| null）、`page_count_kind` ∈ `{physical, declared, slide, sheet, spine, logical}` \| null。计数属于**完整源文件**而非当前选页。

MinerU 实际填法：`producer = Producer(name="mineru", version=mineru_version)`（`mineru/backend/analyze.py:179`）；`document` 来自 `read_source_properties`（`mineru/integrations/docvortex.py:74-90`，失败只记 warning）。

### B.3 `pages[]`（`PageInfo`，`:1048-1073`）

**只有两个键**，`additionalProperties: false`（实测传 `page_size` 直接被拒）：

| 键 | 类型 | 必填 | 约束 |
|---|---|---|---|
| `page_idx` | int | **是** | `ge=0`；**零基**（与 1 基的 `page_range` 相反，`docs/en/reference/output_files.md:113`） |
| `blocks` | `array[PageBlock]` | 否 | 默认 `[]` |

额外校验（`:1054-1072`）：
- 顶层 block 的 `index` **必填、唯一、严格递增**（实测缺 `index` 报 `top-level block index is required`）。
- **嵌套块禁止携带 `continues_prev`**（实测报 `nested blocks must not contain continues_prev`）。
- `metadata.file_suffix ∈ {pdf, ofd}` 时，**每个顶层 block 必须有 `bbox`**（`:1091-1098`）。

**序列化陷阱（实测）**：`to_dict(skip_defaults=True)` 会把空页写成 `{"page_idx": 0}`——**`blocks` 键直接消失**。Pumice 读取必须用 `page.get("blocks") or []`，不能 `page["blocks"]`。

### B.4 16 个顶层 discriminator（`PageBlockTypes`，`:148-165`）

`aside_text, chart, code, doc_title, equation, footer, header, image, index, list, page_footnote, page_number, paragraph_title, ref_text, table, text`

（与 `$defs/PageInfo.blocks.discriminator.mapping` 的 16 个键完全一致。完整 `BlockTypes` 是 **29 个**（`:116-146`），多出的 13 个是子块：`image_body/image_caption/image_footnote`、`table_body/table_caption/table_footnote`、`chart_body/chart_caption/chart_footnote`、`code_body/algorithm_body/code_caption/code_footnote`。）

### B.5 逐块字段（全部 `additionalProperties: false`；公共基类 `BlockBase`，`:465-487`）

公共可选字段：`index: int|None ≥0`、`bbox: BBox|None`。

| 顶层 `type` | 类（行号） | `content` 类型 | 其它字段 |
|---|---|---|---|
| `text` | `TextBlock`（`:514-517`） | `[InlineSpan]` | `continues_prev: bool\|None`、`anchor: str\|None` |
| `ref_text` | `RefTextBlock`（`:519-521`） | `[InlineSpan]` | `continues_prev` |
| `doc_title` | `DocTitleBlock`（`:530-533`） | `[InlineSpan]` | **`level` 必填**，`ge=1, le=1`（只能 1）；`anchor` |
| `paragraph_title` | `ParagraphTitleBlock`（`:535-538`） | `[InlineSpan]` | **`level` 必填**，`ge=2, le=6`；`anchor` |
| `header` / `footer` / `page_number` / `aside_text` | `PageAuxTextBlock`（`:540-549`） | `[InlineSpan]` | 无 |
| `page_footnote` | `PageFootnoteBlock`（`:551-554`） | `[InlineSpan]` | `anchor` |
| `equation` | `EquationBlock`（`:592-594`） | **`str`**（行间 LaTeX） | `image_base64` / `image_path` / `image_url` |
| `list` | `ListBlock`（`:652-658`） | `[TextBlock \| RefTextBlock \| ListBlock]`（**递归**） | `sub_type ∈ {"text","ref_text"}\|None`、`continues_prev` |
| `index` | `IndexBlock`（`:665-668`） | `[TextBlock \| DocTitleBlock \| ParagraphTitleBlock \| IndexBlock]`（**递归**） | 无 |
| `image` | `ImageBlock`（`:697-702`） | `[image_body \| image_caption \| image_footnote]` | `sub_type: str\|None` |
| `table` | `TableBlock`（`:710-716`） | `[table_body \| table_caption \| table_footnote]` | `continues_prev`、`cell_merge: list[Literal[0,1]]\|None` |
| `chart` | `ChartBlock`（`:724-729`） | `[chart_body \| chart_caption \| chart_footnote]` | `sub_type: str\|None` |
| `code` | `CodeBlock`（`:737-758`） | `[code_body \| algorithm_body \| code_caption \| code_footnote]` | **`sub_type` 必填** ∈ `{"code","algorithm"}`；`guess_lang: str\|None` |

子块（视觉 body / annotation）：

| `type` | 类（行号） | `content` | 其它 |
|---|---|---|---|
| `table_body` | `TableBodyBlock`（`:600-603`） | **`str`** | `image_base64` / `image_path` / `image_url` |
| `image_body` / `chart_body` | `:596-599` / `:604-607` | **`str`** | 同上 |
| `code_body` | `CodeBodyBlock`（`:608-610`） | **`str`** | 无图片载荷 |
| `algorithm_body` | `AlgorithmBodyBlock`（`:612-616`） | `[InlineSpan]` | 无 |
| `table_caption` / `table_footnote`（`image_*` / `chart_*` / `code_*` 同构） | `TableAnnotationBlock`（`:625-630`）等 | `[InlineSpan]` | `anchor` |

**视觉父块约束**（`_VisualBlockBase`，`:670-688`）：
- `content` 里**必须且只能有一个 body**（`image`→`image_body`、`table`→`table_body`、`chart`→`chart_body`、`code(sub_type=code)`→`code_body`、`code(sub_type=algorithm)`→`algorithm_body`），否则 `ValueError("<type> must contain exactly one …")`。
- 父块有 `index` 时 body 的 `index` 必须相等；父子都有 `bbox` 时必须相等。
- `code` 校验（`:744-758`）：`sub_type == "code"` ⇒ body 必须是 `code_body` 且 `guess_lang` 非空；`sub_type == "algorithm"` ⇒ body 必须是 `algorithm_body` 且 **禁止** `guess_lang`。

### B.6 `InlineSpan`（4 型，`discriminator="type"`，`:410-415`）

| `type` | 类（行号） | 必填字段 | 约束 |
|---|---|---|---|
| `text` | `TextSpan`（`:343-357`） | `content`（`min_length=1`） | `styles: list[InlineStyle]`，默认 `[]`；**7 个取值**：`bold, italic, underline, emphasis, strikethrough, superscript, subscript`（`:322-330`）。读取时去重并按固定顺序 `INLINE_STYLE_ORDER` 归一化（`:332-340, 350-357`）；**`superscript` 与 `subscript` 互斥**（同时出现报错）。纯空白/换行合法 |
| `equation_inline` | `EquationInlineSpan`（`:360-372`） | `content`（`min_length=1`） | 不含外层定界符的 LaTeX；**strip 后不得为空白**（`:369-372`） |
| `code_inline` | `CodeInlineSpan`（`:375-379`） | `content`（`min_length=1`） | 按字面量显示 |
| `hyperlink` | `HyperlinkSpan`（`:388-408`） | `url`（`min_length=1`）、`content`（`min_length=1`） | `content` 的元素类型是 `NonLinkInlineSpan`（`:382-385`）= `text \| equation_inline \| code_inline` → **结构上禁止嵌套 hyperlink**。`url` 走 `sanitize_hyperlink_target(allowed_schemes=OFFICE_EXTERNAL_HYPERLINK_SCHEMES, allow_relative=True, allow_fragment=True)`（`docvortex/foundation/_hyperlink.py:8-9, 15-51`）：允许 `http/https/mailto/tel/ftp`、相对路径、`#fragment`；拒绝危险协议、`//` 开头、含 `<`/`>`/`\`、控制字符、畸形 URL |

**归一化副作用**（`_normalize_typed_inline_spans`，`:419-453`，在 `InlineContentBlock._normalize_content` 里对每个块的 `content` 生效，`:501-505`）：
- 相邻且 `styles` 相同的 `TextSpan` 被**合并成一个**（`content` 直接拼接）。
- 相邻且 `url` 相同的 `HyperlinkSpan` 被合并。
- 子节点归一化后为空的 hyperlink 被**整体丢弃**。

⇒ Pumice 不能假设 span 与模型原始输出 1:1。span **不携带** bbox、字体、score、图片或块级字段（`docs/next/middle-json/current-medium.md`）。

段内小图引用形态：`[IMG-1]` 文本包在 `HyperlinkSpan` 里，`url` 形如 `#mineru-inline-p5-img-1`，与同页 `image_caption` 的 `anchor` 配对；编号**每页从 1 重启**（`current-medium.md`）。

### B.7 `bbox`（`BBox = tuple[float,float,float,float]`，`:261, 472-487`）

- 必须恰好 4 个数（`bool` 被显式排除），全部 `math.isfinite`，且**每个分量都在 `[0, 1]`**——绝对点值（3.x 的 `page_size` 换算结果）**直接被拒**（实测报 `blocks.0.text.bbox`）。
- 必须 `x1 > x0` 且 `y1 > y0`（退化框被拒）。
- ⇒ 4.x 分支**不需要**「靠是否 >1.0 猜绝对值再除页尺寸」的启发式；页尺寸只在需要换算成点值时用。

### B.8 表格 HTML 的确切位置（验收要点）

**在 `middle_json.json` 里，不在 `structured_content.json`。**

```
pages[i].blocks[j]                 # block.type == "table"
  .content[k]                      # k 唯一满足 child.type == "table_body"
    .content                       # ← 字符串：安全 HTML，或空间投影文本
```

- 类型依据：`TableBodyBlock.content: str`（`schema.py:600-603`，经 `ImagePayloadContentBlock` `:588-591`）；语义依据 `docs/next/middle-json/current-medium.md`「保持专用字符串的 block」表：`table_body` = 「安全 HTML 或空间投影文本」。
- 表格内文字样式用标准标签 `strong/em/u/s/sup/sub`，**不再有** `<text style="...">` 私有协议；表格/Chart HTML 里的公式走受限安全 DOM，不进 InlineSpan 流水线。
- **两种内容形态都要处理**：MinerU 在 Flash OCR 表格上回填的是「OCR 空间投影文本」而非 HTML（`mineru/backend/analysis/pdf/tables.py:1056`「为 Flash OCR 表格回填 OCR 空间投影文本」；`:941-988` `_trim_medium_table_html` 走 HTML 分支）。所以 Pumice 拿到 `table_body.content` 后应先判是否含 `<table`，再决定当 HTML 解析还是当纯文本。
- 兄弟块：`table_caption` / `table_footnote` 是同一 `content` 数组里的**其它元素**（`content: [InlineSpan]` + `anchor`），不是父块字段。
- 合并信息：`table.cell_merge` 是 0/1 标志数组（`:714`）；`table.continues_prev=True` 指向**紧邻上一页**的最近顶层表格，标记只确认关系、**不保证内容已合并**（`current-medium.md`；跨页关系由 `docvortex/postprocess/pdf_structure.py:67-92` 按 Tagged PDF 源节点身份写入）。
- **`structured_content` 不能当 HTML 源**：`render_structured_content`（`docvortex/render/_internal/structured_content/renderer.py:60-141`）把视觉父块交给 `render_visual_body_content` → `_render_table_content`（`render/_internal/markdown/blocks.py:454-472, 501-517`）→ `render_html_table`（`render/_internal/markdown/table.py:213-240`），**简单表会转成 GFM Markdown，只有复杂表才保留嵌入 HTML**——对 Pumice 是有损的。要原始 HTML 就读 `middle_json.json`。

### B.9 `extensions` 的三个已知键

**① `extensions.mineru`**（`MinerUMetadata`，`mineru/integrations/docvortex.py:57-71`）
`{"tier": "flash"|"basic"|"standard"|"advanced", "parse_mode": "txt"|"ocr"}`，`extra="forbid"`，只存**实际执行**值：effort 映射 `flash→flash / medium→basic / high→standard / xhigh→advanced`（`tier.py:12-17` 同款映射），`parse_mode` 只接受 `txt`/`ocr`，**不存请求值或 `auto`**，也不重复存 `effort` / `mineru_version`（生产者版本在 `metadata.producer.version`）。

**② `extensions.docvortex_layout`**（常量 `LAYOUT_EXTENSION`，`docvortex/foundation/_pdf_layout.py:6`）
```json
{"version": 1,
 "pages": [{"page_idx": 0, "width_pt": 595, "height_pt": 842,
            "image_rotations": {"2": 90}}]}
```
- 写入：`extract_layout_geometry`（`docvortex/document/pdf/layout.py:56-72`）取源页可见尺寸；`attach_layout_image_rotations`（`:116-131`）按块索引挂 90/180/270。
- 尺寸是**整数 pt，四舍五入、`.5` 进位**（`342.5 → 343`，`_pdf_layout.py:9-16`），`type(value) is int` 时原样保留、`≤0` 视为无效；读取旧浮点值按同规则转换（`DocumentModel._normalize_layout_dimensions`，`schema.py:955-960`）。
- `image_rotations` 键是**块索引的十进制字符串**，值只能是 `0/90/180/270`；严格读取器 `read_layout_geometry`（`layout.py:75-114`）要求每个输出页都有条目、且每个顶层 block 都有 bbox。
- **矫正页的 `width_pt/height_pt` 是矫正后的逻辑尺寸**（`mineru/backend/analysis/pdf/pipeline.py:178-187` 用 `rectified.logical_page_size` 覆盖）。
- 选页时 `page_idx` 随 `page_index_map` 映射回源页号（`remap_layout_geometry`，`layout.py:17-27`）。

**③ `extensions.mineru_source_transforms`（结构写清——决定 Pumice 的 bbox 能不能回原文）**

| 项 | 值 | 出处 |
|---|---|---|
| 常量名 | `"mineru_source_transforms"` | `mineru/integrations/source_geometry.py:14` |
| 顶层类型 | `dict[str, list[list[float]]]`——键是**原文零基 `page_idx` 的十进制字符串**（第 5 页是 `"4"`），值是 **3×3 齐次矩阵** | `mineru/backend/analysis/contracts.py:37`；`docs/en/reference/output_files.md:160-168` |
| 方向 | **逆变换**：矫正页归一化坐标 → 原页归一化坐标 | `source_geometry.py:13` 注释；`docs/next/middle-json/envelope.md`「矫正页的原文定位」 |
| 施加方式 | `[u, v, w]ᵀ = M · [x, y, 1]ᵀ`，原页点 = `(u/w, v/w)`；**必须除以第三分量** | `envelope.md`；`output_files.md:160-168` |
| 语义范围 | 矩阵作用于**显示方向**的归一化坐标，**不再重复应用 PDF 自带的 `/Rotate`**（原 PDF 旋转已计入显示方向） | `source_geometry.py:13` |
| 是仿射还是投影 | **一般 3×3 投影（单应）矩阵，不是平移+缩放，也不是纯仿射。** 联合矫正时 `build_page_homography`（`rectify.py:98-131`）依次复合透视（keystone `kx, ky`）、旋转、剪切，再乘居中矩阵与宽高比恢复矩阵；`RectifiedPage.geometry()`（`rectify.py:70-74`）算 `inverse = diag(1/w, 1/h, 1) @ inv(matrix) @ diag(new_w, new_h, 1)`，把原图像素尺寸与新画布尺寸一起折进逆矩阵 | `rectify.py:52-74, 98-131, 307-355` |
| 纯直角旋转的情形 | homography 为 `None` 时退化成 `rectify.py:330-335` 的**整数旋转+平移矩阵**，如 `k=1`：`[[0,1,0],[-1,0,w],[0,0,1]]`（`w`/`h` 是原图像素宽高） | `rectify.py:323-336` |
| 稀疏性 | **只记录已矫正的页**；没有矩阵的页沿用原坐标 | `source_geometry.py:51-58`（`source_page` 取不到矩阵就原样返回）；`output_files.md:166` |
| 选页重映射 | `remap_source_transforms`（`:17-29`）按 `page_index_map` 改键，越界或负页号抛 `ValueError` | `source_geometry.py:17-29`；`mineru/backend/analyze.py:170-173` |
| 产生条件 | 仅当 `parse_mode == "ocr"` **且** 版面模型支持 `batch_predict_with_geometry` **且** `model.page_rectification` 为真 | `mineru/backend/analysis/pdf/window.py:416`；默认 `True`（`mineru/config.py:624`），可用 `MINERU_MODEL_PAGE_RECTIFICATION=false` 关（env 前缀 `MINERU_` + 字段路径，`config.py:30,134-148,161-181`；`docs/en/reference/changelog.md:39`） |
| 写入链 | `window.py:449` `rectified_pages[page_idx] = rectified.geometry(old_size)` → `pipeline.py:191` `transforms = {str(idx): page.to_source for idx, page in …}` → `analyze.py:170-173` `extensions[SOURCE_TRANSFORMS] = remap_source_transforms(...)` → Model→Middle 深拷贝 `extensions`（`docvortex/postprocess/document.py:9-18`） | |

**Pumice 侧必须照抄的参考实现**（`source_geometry.py:32-48` `_source_bbox`）：
1. 对 bbox 的四个角 `(x0,y0),(x0,y1),(x1,y0),(x1,y1)` 各算 `z = g·x + h·y + i`；**`z <= 1e-6` 直接返回 `None`**（不产生框）。
2. `u = (a·x + b·y + c)/z`、`v = (d·x + e·y + f)/z`；非有限值返回 `None`。
3. 取四角投影的外接框，**裁到 `[0,1]`**；若 `left >= right` 或 `top >= bottom`（白边/无效投影）返回 `None`。
4. `source_page`（`:51-77`）**先转子块再写父块**，正文父块、子块与 HTML 来源共用同一坐标——即表格/图片 body 的 bbox 也要一起变换。

**结论**：矫正页的 block `bbox` 是**矫正后**的归一化坐标。Pumice 若要把框叠回原文（旋转/倾斜扫描件），**必须**左乘该页矩阵并按上面 4 步投影；不处理则旋转/倾斜页的叠加框全错。未矫正的页（无该键）直接用原 bbox。

**④ `extensions.docvortex_pdf_structure`**（`docvortex/document/pdf/structure.py:12`，Tagged PDF 的文档级语义树）可能出现，Pumice 可忽略；它只参与 `continues_prev` 的推导（`docvortex/postprocess/pdf_structure.py:67-92`）。

### B.10 与 3.x 的对照（只列会踩的差异）

| 面 | 3.x `middle_json` | `docvortex.middle` 2.0 |
|---|---|---|
| 顶层 | `{pdf_info:[…], _backend, _ocr_enable, _vlm_ocr_enable, _version_name}` | `{schema, schema_version, metadata, pages, is_full_document, extensions?}` |
| 页 | `{preproc_blocks, para_blocks, discarded_blocks, page_size:[w,h], page_idx}` | `{page_idx, blocks}`（`additionalProperties:false`，多余键被拒） |
| 文本 | `lines[].spans[].content` 三层 | `content: [InlineSpan]`（4 型） |
| 表格 HTML | `blocks[type=table_body].lines[].spans[].html`（三层） | `block.content[type=table_body].content`（**字符串**） |
| bbox | 绝对点值，需除 `page_size` | 恒 `[0,1]` 且要求 `x1>x0`、`y1>y0` |
| 页尺寸 | `page["page_size"]` | `extensions.docvortex_layout.pages[].width_pt/height_pt`（整数 pt） |
| 标题层级 | `type=title` + `level` | `doc_title.level=1`（必填）、`paragraph_title.level=2..6`（必填） |
| 跨页 | 无显式标记 | 顶层 `text/ref_text/list/table` 可带 `continues_prev`；嵌套块禁止携带 |
| 严格性 | 宽松 | `extra="forbid"` + `strict=True` + `validate_assignment=True`（`:280-283`） |

### B.11 本节「取不到」项

- 未在真实 MinerU 4.5.1 实例上跑出 `middle_json.json` 样本（本轮无 GPU/无实例）：**字段清单来自类型定义与 JSON Schema（可机械核验），实际取值分布（例如 `table_body.content` 里 HTML 与空间投影文本的比例、`cell_merge` 的填充率）未实测**。档位：**源码核验 + Schema 运行核验；取值分布取不到**。
- `producer.version` 在 4.5.1 走 `mineru_version` 变量（`analyze.py:179`），本轮未追到该变量的赋值处是否等于 `mineru/version.py`；17 号报告已记录「tag 名与 `version.py` 偏移」，故**不要用 `producer.version` 反推精确 release**。
- `extensions` 是开放 `JsonValue` 字典：除上面四个键外，第三方应用扩展可任意存在（`envelope.md`「DocVortex 不依赖产品枚举，完整保留其他应用扩展」），**Pumice 不应把未知扩展键当错误**。
