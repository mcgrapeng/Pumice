# 08 · 商业文档智能服务 REST API 契约调研

> 调研对象：Azure AI Document Intelligence、Google Cloud Document AI、AWS Textract、百度智能云 OCR（国内代表）。
> 一手来源：官方 REST API reference / 官方 discovery 文档 / 官方 SDK 与 botocore 服务模型。
> 标注约定：**[原文]** = 文档原句；**[推断]** = 我基于原文的推断，非文档原句；**[未核实]** = 本次未抓到可引用原文。

## 结论要点

1. **异步是主流，同步是补充**：Azure 只有异步（`analyze` 恒返回 202）；Google 两条都有（`process` 同步 / `batchProcess` 异步）；AWS 两条都有（`AnalyzeDocument` 同步 / `StartDocumentAnalysis` 异步）；百度主接口同步、仅个别接口提供异步。→ Pumice 必须同时提供同步与异步两端点，不能只做一种。
2. **提交异步任务的响应 = HTTP 202 + 一个"去哪轮询"的地址**，但地址放哪三家不同：Azure 放响应头 `Operation-Location`，Google/AWS 放响应体（`name` / `JobId`）。这是客户既有集成代码写死的分支逻辑，必须对齐其中一种。
3. **`Retry-After` 只有 Azure 明确给了**（202 响应头，integer）；Google 只说"按服务端建议的间隔轮询"；AWS 反而**劝你别轮询**（走 SNS/SQS，Get 接口会被限流）。Pumice 应给 `Retry-After`，这是成本最低的兼容项。
4. **完成状态表达三家三样**：Azure 用字符串枚举 `notStarted|running|succeeded|failed|canceled|skipped`；Google 用布尔 `done` + 独立 `error` 字段（metadata 里另有 `state` 枚举）；AWS 用 `JobStatus: IN_PROGRESS|SUCCEEDED|FAILED|PARTIAL_SUCCESS`。→ 状态词表是客户代码里 switch 的对象，选一套就别改。
5. **失败信息的位置**：Azure 放在同一个轮询响应的 `status=failed` + 错误对象；Google 放在 Operation 的 `error`（`google.rpc.Status`）；AWS 放在 `JobStatus=FAILED` + `StatusMessage`。三家都**不**用 HTTP 状态码表达业务失败（轮询期间恒 200）。
6. **结果本体**：Azure / Google(`process`) / AWS 都在轮询或同步响应里直接给；**Google `batchProcess` 是例外**——结果写 GCS，响应体为空对象。AWS 还多一层：结果用 `NextToken` 分页，一次拿不全。
7. **版本化**：Azure 用 query 参数 `api-version=2024-11-30`（日期格式）；Google 用 URL 路径 `/v1`；AWS 用协议层目标名 `Textract_20180627`（`apiVersion: 2018-06-27`）；百度用路径 `/rest/2.0/ocr/v1/`。→ **query `api-version` 与 path `/v1` 是唯二主流**，别发明第三种。
8. **认证**：Azure 是自定义 Header `Ocp-Apim-Subscription-Key` 或 Bearer；Google 是 Bearer（`cloud-platform` scope）；AWS 是 SigV4 签名；百度是 `?access_token=` query 参数。→ 除 AWS 外都是 Bearer/静态 Key，Pumice 支持 `Authorization: Bearer` + 静态 API Key Header 即可覆盖三家形态。
9. **文件传递**：Azure / Google 都是 **JSON body 内 base64**（`base64Source` / `rawDocument.content`），**没有 multipart**；百度是 `application/x-www-form-urlencoded` + base64 后再 urlencode；AWS 只收 **S3 对象引用**，不收 inline 字节。→ 四家没有一家用 multipart/form-data。
10. **错误模型**：Azure `{error:{code,message,target,details[],innererror}}`；Google `google.rpc.Status{code:int, message, details[]}`；AWS 用异常名 + HTTP 400/500；百度用 `error_code`(int) + `error_msg` + `log_id`。**百度的 `log_id` 是四家里唯一明确写"用于问题定位"的排障 ID**。
11. **幂等只有 AWS 正式做了**：`ClientRequestToken`（1–64 字符，`^[a-zA-Z0-9-_]+$`），同 token 返回同 `JobId`，参数不一致抛 `IdempotentParameterMismatchException`。Azure / Google / 百度的 REST reference 中均未见幂等键约定。
12. **结果层级**：Azure 与 Google 是嵌套（page → 段落/行/词），AWS 是**扁平 Block 列表**（`BlockType` + `Id` + `Relationships` 自引用）。三家都以 page 为根、页码 1-based。
13. **坐标单位三家不同**：Azure 每个响应带 `unit`（图片=pixel，PDF=inch，绝对值）；Google 同时给 `vertices`（原图像素）与 `normalizedVertices`（0..1）；AWS 只给归一化 0..1（`BoundingBox`）。→ 归一化坐标是唯一跨格式稳定的表达。
14. **置信度是标配**：Azure word/style 有 `confidence`，Google `layout.confidence`（明确 Range [0,1]），AWS Block 有 `Confidence`，百度行级给 `probability.{average,variance,min}`。四家全有。
15. **同步端点**：Google `process`、AWS `AnalyzeDocument`、百度全部主接口都有同步；**Azure 没有**。同步 + 异步成对出现是常态，不是过度设计。

---

## 一、横向对照矩阵

| 关注点 | Azure Document Intelligence | Google Document AI | AWS Textract | 百度智能云 OCR |
|---|---|---|---|---|
| **提交返回形状** | `POST …:analyze` → **202**，响应头 `Operation-Location` + `Retry-After` | `POST …:batchProcess` → 200/202 **[推断]**，body 为 `Operation{name,…}`；同步 `process` → 200 body `ProcessResponse` | `StartDocumentAnalysis` → 200，body `{JobId}` | `POST …/form_ocr/request` → 200，body `{result:[{request_id}], log_id}` |
| **轮询端点** | `GET …/documentModels/{modelId}/analyzeResults/{resultId}?api-version=…`（= Operation-Location 原样） | `GET https://documentai.googleapis.com/v1/{name}`（`operations.get`） | `GetDocumentAnalysis`（body 带 `JobId`） | `POST` 获取结果接口（body 带 `request_id`） |
| **完成状态表达** | `status`: `notStarted`/`running`/`succeeded`/`failed`/`canceled`/`skipped` | `done: bool`；失败在 `error`；metadata 内 `state`: `WAITING`/`RUNNING`/`SUCCEEDED`/`CANCELLING`/`CANCELLED`/`FAILED` | `JobStatus`: `IN_PROGRESS`/`SUCCEEDED`/`FAILED`/`PARTIAL_SUCCESS` | `ret_code`: 1 未开始 / 2 进行中 / 3 已完成 |
| **失败信息放哪** | 轮询响应内 `status=failed` + `error` 对象 | `Operation.error`（`google.rpc.Status`） | `StatusMessage` 字段 | `ret_msg` + `error_code`/`error_msg` |
| **Retry-After** | ✅ 202 响应头 `Retry-After: integer` | ❌ 仅文字"at intervals as recommended by the API service" | ❌ 且**劝阻轮询**（Get 会被限流，建议 SNS/SQS） | ❌ 未见 |
| **结果本体位置** | 轮询响应内联 `analyzeResult` | `process` 内联 `document`；`batchProcess` **写 GCS，body 空** | 轮询响应内联，但 **`NextToken` 分页** | 获取结果接口返回 `result_data` |
| **版本化** | query `api-version=2024-11-30`（日期） | URL 路径 `/v1` | 协议层 `apiVersion 2018-06-27` / `Textract_20180627` | 路径 `/rest/2.0/ocr/v1/` |
| **认证** | Header `Ocp-Apim-Subscription-Key` 或 OAuth2 Bearer | OAuth2 Bearer（scope `cloud-platform`） | AWS Signature Version 4 | `?access_token=`（OAuth2 client_credentials，30 天） |
| **文件传递** | JSON body：`base64Source`(byte) 或 `urlSource`(uri)，二选一；**无 multipart** | JSON body union：`rawDocument{mimeType,content(base64)}` / `inlineDocument` / `gcsDocument`；**无 multipart** | 仅 `DocumentLocation.S3Object{Bucket,Name}`，不收 inline 字节 | `application/x-www-form-urlencoded`，`image` = base64 后再 urlencode；或 `url`/`pdf_file`/`ofd_file` |
| **大小限制（写在哪）** | reference 未列，见配额/限制文档 **[未核实]** | 同左 **[未核实]** | 写在异常说明里：同步 10 MB、异步 PDF 500 MB | 写在接口参数表：base64+urlencode ≤8M（`general_basic`），调用方式总则写 ≤4M；最短边 15px、最长边 4096px |
| **错误模型** | `{error:{code,message,target,details[],innererror}}` | `google.rpc.Status{code:int,message,details[]}` | 异常名 + HTTP 400/500 | `{error_code:int, error_msg, log_id}` + 数字错误码表 |
| **request-id / 排障 ID** | REST reference 未列出 **[未核实]** | `Operation.name` 可作追踪 ID | `JobId` | **`log_id`（明确"用于问题定位"）** |
| **幂等键** | ❌ 未见 | ❌ 未见 | ✅ `ClientRequestToken`（1–64，`^[a-zA-Z0-9-_]+$`），冲突抛 `IdempotentParameterMismatchException` | ❌ 未见 |
| **同步端点** | ❌（analyze 恒 202） | ✅ `process` | ✅ `AnalyzeDocument` | ✅ 全部主接口 |
| **结果层级** | 嵌套：`pages[]` → words/lines/paragraphs/tables/keyValuePairs；另有全局 `content` + `span{offset,length}` | 嵌套：`pages[]` → `blocks/paragraphs/lines/tokens/symbols`，各带 `layout` | **扁平**：`Blocks[]`，`BlockType`(WORD/LINE/TABLE/CELL/KEY_VALUE_SET…) + `Id` + `Relationships` | 扁平：`words_result[]`（行级）+ 可选 `paragraphs_result` |
| **页码** | 1-based | `pageNumber` 1-based | `Page` block | 无页级结构（单图接口） |
| **坐标单位** | `unit` 字段：图片=pixel、PDF=inch；polygon 为绝对值 | `vertices`(原图像素) + `normalizedVertices`(0..1) 双份 | 仅归一化：`BoundingBox{Left,Top,Width,Height}` 0..1 + `Polygon` | 未核实（含位置版）**[未核实]** |
| **置信度** | word/style 有 `confidence`（示例值 1） | `layout.confidence`，文档明写 Range `[0,1]` | Block 级 `Confidence` | 行级 `probability.{average,variance,min}` |

---

## 二、各家详解

### 2.1 Azure AI Document Intelligence

**端点与提交**

> [原文] `POST {endpoint}/documentintelligence/documentModels/{modelId}:analyze?_overload=analyzeDocument&api-version=2024-11-30`
>
> [原文] Responses — `202 Accepted`: "The request has been accepted for processing, but processing has not yet completed." Headers: `Operation-Location: string`, `Retry-After: integer`
>
> [原文] Request Body — `base64Source string (byte)`: "Base64 encoding of the document to analyze. Either urlSource or base64Source must be specified." / `urlSource string (uri)`

中文说明：提交体是 **JSON**（不是 multipart），内容要么 base64 字节要么 URL；成功返回 **202**，轮询地址放在 **`Operation-Location` 响应头**（注意精确拼写，不是 `Operation-URL`），并给出整数型 `Retry-After`。

来源：
- https://learn.microsoft.com/en-us/rest/api/aiservices/document-models/analyze-document?view=rest-aiservices-2023-07-31&preserve-view=true&tabs=HTTP
- 响应示例中 Operation-Location 实际值：`https://myendpoint.cognitiveservices.azure.com/documentintelligence/documentModels/prebuilt-layout/analyzeResults/3b31320d-8bab-4f88-b19c-2322a7f11034?api-version=2024-11-30`

**轮询与结果**

> [原文] `GET {endpoint}/documentintelligence/documentModels/{modelId}/analyzeResults/{resultId}?api-version=2024-11-30` → `200 OK`
>
> [原文] Sample response:
> ```json
> { "status": "succeeded", "createdDateTime": "2021-09-24T13:00:46Z",
>   "lastUpdatedDateTime": "2021-09-24T13:00:49Z",
>   "analyzeResult": { "apiVersion": "2024-11-30", "modelId": "prebuilt-invoice", … } }
> ```
>
> [原文] `Document Intelligence Operation Status` Enumeration:
> `notStarted` = "The operation has not started yet." / `running` = "The operation is in progress." / `failed` = "The operation has failed." / `succeeded` = "The operation has succeeded." / `canceled` / `skipped`

中文说明：轮询响应 **200**，`status` 是字符串枚举，**结果本体 `analyzeResult` 直接内联在同一响应里**——不需要"再取一次结果"的第二跳。响应还带 `createdDateTime` / `lastUpdatedDateTime`。

**版本 / 认证 / 错误**

> [原文] URI Parameter `api-version` query "Required… The API version to use for this operation."（取值形如 `2024-11-30`）
>
> [原文] Security — `Ocp-Apim-Subscription-Key` Type: apiKey In: header；`OAuth2Auth` Type: oauth2 Flow: accessCode，Scope `https://cognitiveservices.azure.com/.default`
>
> [原文] 错误对象字段：`code` / `message` / `target` / `details: Document Intelligence Error[]` / `innererror: Document Intelligence Inner Error`；外层 `Document Intelligence Error Response` = `{ error: … }`

**结果结构与坐标**

> [原文] (concept) "The Analyze operation is an async API. Submitting a document returns an Operation-Location header that contains the URL to poll for completion."
>
> [原文] (concept) "Each region specifies the page number (1-indexed) and bounding polygon… Each point represents its x, y coordinate in the page unit specified by the `unit` property. In general, unit of measure for images is pixels while PDFs use inches."
>
> [原文] (schema) `Length Unit`: "The unit used by the width, height, and polygon properties. For images, the unit is \"pixel\". For PDF, the unit is \"inch\"."
>
> [原文] (示例) word 节点：`{ "content": "CONTOSO", "polygon": [0.5911,0.6857,1.7451,…], "confidence": 1, "span": { "offset": 0, "length": 7 } }`
>
> [原文] (concept) 顶层 `content` 为"Concatenate string representation of all textual and visual elements in reading order"，所有元素用 `span{offset,length}` 指回这个字符串。

中文说明：**全局 content 字符串 + span 回指**是 Azure 最有辨识度的设计（RAG 场景极好用）；坐标带显式 `unit`，同一契约下图片与 PDF 单位不同。

**同步 / 幂等**：analyze 的 REST reference 只列 `202 Accepted`（`Status code: 200` 出现 0 次）→ **无同步端点**；全文未见 idempotency / Repeatability 头 → **无官方幂等键** **[推断：基于未搜到]**。

---

### 2.2 Google Cloud Document AI

**两条处理路径**

> [原文] `POST https://documentai.googleapis.com/v1/{name}:process` — "Processes a single document." Response: `ProcessResponse`
>
> [原文] `POST https://documentai.googleapis.com/v1/{name}:batchProcess` — "LRO endpoint to batch process many documents. The output is written to Cloud Storage as JSON in the [Document] format." Response: `google.longrunning.Operation`
>
> [原文] Request body source 为 union：`inlineDocument` | `rawDocument` | `gcsDocument`，其中 `RawDocument` = `{ mimeType, content (format: byte), displayName }`

中文说明：**同步 `process` 与异步 `batchProcess` 成对**；字节走 JSON 里的 base64（`format: byte`），不是 multipart。batch 的产物**写到 GCS**，不是回在响应里。

来源：
- https://cloud.google.com/document-ai/docs/reference/rest/v1/projects.locations.processors/process
- https://cloud.google.com/document-ai/docs/reference/rest/v1/projects.locations.processors/batchProcess
- Discovery 文档：`https://documentai.googleapis.com/$discovery/rest?version=v1`（revision 20261126）

**轮询**

> [原文] `operations.get`: "Gets the latest state of a long-running operation. Clients can use this method to poll the operation result at intervals as recommended by the API service."
>
> [原文] `GET https://documentai.googleapis.com/v1/{name}`，`name` 形如 `projects/{project}/locations/{location}/operations/{operation}`；Request body must be empty；Response body 为 `Operation`
>
> [原文] `GoogleLongrunningOperation`：`done` (boolean) — "If the value is `false`, it means the operation is still in progress. If `true`, the operation is completed, and either `error` or `response` is available."；`name` / `metadata` / `response` / `error`
>
> [原文] `google.rpc.Status` = `{ code: int32, message: string, details: [] }`

中文说明：完成与否是**布尔 `done`**，不是 status 枚举；错误独立在 `error` 字段且是 Google AIP 标准 `Status` 模型。轮询间隔只有文字建议，**没有 `Retry-After`**。

**metadata 里的二级状态（batchProcess）**

> [原文] `BatchProcessMetadata.state` enum：`STATE_UNSPECIFIED` / `WAITING` / `RUNNING` / `SUCCEEDED` / `CANCELLING` / `CANCELLED` / `FAILED`；另有 `createTime` / `updateTime` / `stateMessage`（"For example, the error message if the operation is failed."）/ `individualProcessStatuses`

**取消**

> [原文] `POST v1/{+name}:cancel` — "Starts asynchronous cancellation on a long-running operation. The server makes a best effort to cancel the operation, but success is not guaranteed."

**版本 / 认证 / 错误**

> [原文] 路径前缀 `v1`；Authorization scope `https://www.googleapis.com/auth/cloud-platform`；IAM 权限 `documentai.processors.processOnline` / `documentai.processors.processBatch`
>
> [原文] `google.rpc.Status` 文档指向 https://cloud.google.com/apis/design/errors

**结果层级与坐标**

> [原文] `DocumentPage`：`pageNumber` (1-based)、`layout`、`blocks[]`、`paragraphs[]`、`lines[]`、`tokens[]`、`symbols[]`、`tables[]`、`visualElements[]`、`detectedLanguages[]`
>
> [原文] `DocumentPageLayout`：`textAnchor`（"Text anchor indexing into the Document.text."）、`boundingPoly`、`orientation`、`confidence` — "Range `[0, 1]`."
>
> [原文] `Vertex`："(starts from the top of the image)… the vertex coordinates are in the same scale as the original image."；`NormalizedVertex`： "the normalized vertex coordinates are relative to the original image and range from 0 to 1."

中文说明：**同时给绝对像素与 0..1 归一化两套坐标**，并用 `textAnchor` 做全局文本回指——比 Azure 的 span 表达更结构化。

**幂等**：discovery 全文搜 `idempotency`/`requestId` 零命中 → **无官方幂等键** **[推断：基于未搜到]**。

---

### 2.3 AWS Textract

**异步提交**

> [原文] `StartDocumentAnalysis` — "Starts the asynchronous analysis of an input document… The documents are stored in an Amazon S3 bucket. Use `DocumentLocation` to specify the bucket name and file name of the document. `StartDocumentAnalysis` returns a job identifier (`JobId`) that you use to get the results of the operation."
>
> [原文] `ClientRequestToken`: "The idempotent token that you use to identify the start request. If you use the same token with multiple StartDocumentAnalysis requests, the same JobId is returned. Use ClientRequestToken to prevent the same job from being accidentally started more than once." Type: String, Length 1–64, Pattern `^[a-zA-Z0-9-_]+$`
>
> [原文] `IdempotentParameterMismatchException`: "A ClientRequestToken input parameter was reused with an operation, but at least one of the other input parameters is different from the previous call to the operation." HTTP Status Code: 400

中文说明：**四家里唯一有正式幂等键的**——同 token 返回同 `JobId`，参数漂移直接报 400。输入只接受 **S3 引用**，不收 inline base64。

**获取结果**

> [原文] `GetDocumentAnalysis` Response Elements：`JobStatus` — "The current status of the text detection job." Valid Values: `IN_PROGRESS | SUCCEEDED | FAILED | PARTIAL_SUCCESS`；`NextToken` — "If the response is truncated, Amazon Textract returns this token… retrieve the next set of text detection results."；`StatusMessage` — "Returns if the detection job could not be completed. Contains explanation for what error occured."；`Warnings`；`DocumentMetadata.Pages`；`Blocks`
>
> [原文] "If the action is successful, the service sends back an HTTP 200 response."

**官方对轮询的态度（重要）**

> [原文] "Avoid getting the request completion status by repeatedly calling the Amazon Textract Get operation. This is because Amazon Textract throttles the Get operation if too many requests are made. If you're processing multiple documents at the same time, it's simpler and more efficient to monitor one SQS queue for the completion notification than to poll Amazon Textract for the status of each job individually."
>
> [原文] 完成通知走 SNS：`{ "JobId": "…", "Status": "SUCCEEDED", "API": "StartDocumentTextDetection", "JobTag": "Receipt", "Timestamp": …, "DocumentLocation": {…} }`

中文说明：AWS 推 **推（SNS/SQS）而不是拉**；且结果分页（`NextToken`），一次 GET 拿不全。`PARTIAL_SUCCESS` 是四家独有的"部分成功"态。

来源：
- https://docs.aws.amazon.com/textract/latest/APIReference/API_StartDocumentAnalysis.html
- https://docs.aws.amazon.com/textract/latest/APIReference/API_GetDocumentAnalysis.html
- https://docs.aws.amazon.com/textract/latest/dg/api-async.html
- https://docs.aws.amazon.com/textract/latest/APIReference/API_AnalyzeDocument.html（同步）

**同步 / 大小限制**

> [原文] `DocumentTooLargeException`: "The maximum document size for synchronous operations 10 MB. The maximum document size for asynchronous operations is 500 MB for PDF files." HTTP Status Code: 400
>
> [原文] `AnalyzeDocument` 同步端点存在（单请求近实时返回）

**协议 / 认证（来自官方 botocore 服务模型）**

> [原文] `botocore/data/textract/2018-06-27/service-2.json`：`"apiVersion":"2018-06-27"`, `"endpointPrefix":"textract"`, `"jsonVersion":"1.1"`, `"signatureVersion":"v4"`, `"targetPrefix":"Textract"`, `"uid":"textract-2018-06-27"`
>
> 来源：https://raw.githubusercontent.com/boto/botocore/develop/botocore/data/textract/2018-06-27/service-2.json

中文说明：**无 URL / query 版本参数**，版本活在协议层目标名里；认证是 **AWS Signature Version 4**（与另外三家的 Bearer/Key 完全不同形态）。

**结果层级与坐标**

> [原文] 响应为扁平 `Blocks[]`，每项含 `BlockType`（`WORD`/`LINE`/`TABLE`/`CELL`/`KEY_VALUE_SET`/`SELECTION_ELEMENT`…）、`Id`、`Relationships`、`Geometry`；`DocumentMetadata.Pages` 给总页数。
>
> [原文]（geometry 定义见 Block 类型）`Geometry.BoundingBox` 归一化 `Left/Top/Width/Height`，`Polygon` 为点数组；Block 级带 `Confidence`。

**幂等**：见上，`ClientRequestToken` ✅。

---

### 2.4 百度智能云 OCR（国内代表）

> ⚠️ 百度/阿里云帮助中心均为 JS SPA，静态抓取常拿到导航壳。本节以可抓到正文的官方页面为准；阿里云另见文末备注。

**同步主接口**

> [原文] 请求示例 — "HTTP 方法：POST　请求URL：`https://aip.baidubce.com/rest/2.0/ocr/v1/general_basic`　URL参数：`access_token`… Header：`Content-Type: application/x-www-form-urlencoded`"
>
> [原文] `image` — "图像数据，base64编码后进行urlencode，要求base64编码和urlencode后大小不超过8M，最短边至少15px，最长边最大4096px"；与 `url` / `pdf_file` / `ofd_file` **四选一**
>
> [原文] 返回参数 — `log_id` "唯一的log id，用于问题定位"；`words_result_num`；`words_result[]` → `words`；`probability`（"识别结果中每一行的置信度值，包含average：行置信度平均值，variance：行置信度方差，min：行置信度最小值"）
>
> 来源：https://ai.baidu.com/ai-doc/OCR/zk3h7xz52

**调用方式总则**

> [原文] "Content-Type为 application/x-www-form-urlencoded，然后通过 urlencode 格式化请求体。" / "返回格式：JSON格式"
>
> [原文] "必须在URL上带上参数：access_token… access_token的有效期为30天"，获取方式 `https://aip.baidubce.com/oauth/2.0/token?grant_type=client_credentials&client_id=【AK】&client_secret=【SK】`
>
> 来源：https://cloud.baidu.com/doc/OCR/s/Ck3h7y2ia

**错误模型**

> [原文] 错误码表（节选）：`110` "Access token invalid or no longer valid"、`111` "Access token expired"、`18` "Open api qps request limit reached"（"免费额度并发限制为2QPS…10QPS"）、`216100` "invalid param"、`216101` "not enough param"
>
> 来源：https://cloud.baidu.com/doc/OCR/s/dk3h7y5vr
>
> [原文] 失败返回示例（异步表接口）：`{ "log_id": 149319909347709, "error_code": 282000, "error_msg": "internal error" }`

中文说明：错误**永远在 body 里**，HTTP 状态不承载业务语义；`log_id` 是四家里唯一被文档明确定位为排障句柄的字段。

**异步（表格文字识别 · 异步接口）**

> [原文] 提交：`POST https://aip.baidubce.com/rest/2.0/solution/v1/form_ocr/request?access_token=…`
>
> [原文] 参数 `is_sync` — "true/false 是否同步返回识别结果。取值为\"false\"，需通过 获取结果接口 获取识别结果…默认取值为\"false\""
>
> [原文] 提交返回：`result: [ { "request_id": "1234_6789" } ]` + `log_id`
>
> [原文] 获取结果接口 body：`request_id`（必填）+ `result_type`(json/excel)；返回 `result.request_id`、`result.percent`（"表格识别进度（百分比）"）、`ret_code` — "识别状态，1：任务未开始，2：进行中,3：已完成"、`ret_msg`
>
> 来源：https://cloud.baidu.com/doc/OCR/s/Ik3h7y238

中文说明：百度的异步是**同一个接口用 `is_sync` 开关** + 独立"获取结果"接口；状态用**数字枚举 1/2/3**，且带**百分比进度**（四家独有）。查询端点完整 URL 本次未能从页面正文提取（页面含图片/SPA 渲染）→ **[未核实]**，不臆造。

**版本 / 幂等 / 坐标**：路径 `/rest/2.0/ocr/v1/`（产品代次 + 资源版本拼在一起）；未见幂等键；坐标结构未在本次抓取页面核实 → **[未核实]**。

---

### 2.5 备注：阿里云（替代证据，非 REST reference）

- 阿里云帮助中心 REST reference 页面本次抓取均返回 SPA 壳或 404（`help.aliyun.com/zh/ocr/developer-reference/api-…` → 404 错误页）→ **未找到可引用的官方 REST 参考**。
- 替代证据：官方 SDK `alibabacloud-ocr-api20210707`（PyPI 3.1.3）`client.py` 共 302 个 `def`，方法名全部为 `recognize_*` / `recognize_*_with_options(_async)`，**未见 `SubmitTask` / `GetTaskResult` 类异步任务接口**。
  - 来源：https://pypi.org/project/alibabacloud-ocr-api20210707/ → `alibabacloud_ocr_api20210707/client.py`
- 结论 **[推断]**：阿里云 OCR API 走"**全同步**"路线，异步任务形态与百度不同；Pumice 不应以阿里云为异步契约参照。

---

## 三、业界共通惯例清单（Pumice 应当遵守）

| # | 惯例 | 观察到几家 |
|---|---|---|
| C1 | **同时提供同步与异步两端点**，且共用同一份结果 schema | 4/4（Azure 仅异步是唯一例外，但其 SDK 用内部轮询抹平） |
| C2 | **异步提交返回 202 + 显式轮询地址**；地址要么在 `Operation-Location` 头、要么在 body 的 `name`/`jobId` | 4/4 |
| C3 | **轮询期间 HTTP 恒 200**，业务成败只在 body 状态字段 | 4/4 |
| C4 | **状态词表用小写/大写字符串枚举**（不用数字），并含 `running`、`succeeded`、`failed` 至少三态 | 3/4（百度用数字 1/2/3，属反例） |
| C5 | **失败详情与状态同处一个响应体**（不靠 HTTP 状态码、不靠二次请求） | 4/4 |
| C6 | **每个元素带 0..1 置信度** | 4/4 |
| C7 | **以 page 为根、页码 1-based**，层级 page → 块/段落/行/词 | 4/4（百度为单图无页级，3/4 明确） |
| C8 | **至少提供一套 0..1 归一化坐标**（跨 PDF/图片稳定） | 3/4（Google/AWS 明确，Azure 以 unit 换算） |
| C9 | **全局 `content` 字符串 + span/textAnchor 回指**，方便 RAG 与高亮 | 2/4（Azure、Google） |
| C10 | **错误体是结构化对象**（`code` + `message`，可带 `details`/`innererror`），不是纯文本 | 4/4 |
| C11 | **提供排障 ID**（request-id / log_id / JobId / Operation.name），要求客户端报错时带上 | 4/4 |
| C12 | **文件用 JSON body 内 base64 或 URL 引用，不用 multipart/form-data** | 4/4 |
| C13 | **大小/尺寸限制写在接口参数表或异常说明里**，随接口文档走 | 4/4（百度写参数表，AWS 写异常） |
| C14 | **版本放 query `api-version` 或 path `/v1`，二选一** | 4/4（AWS 走协议层，等价于"别放 URL 上"） |
| C15 | **认证用 `Authorization: Bearer <token>` 或静态 Key Header** | 3/4（AWS SigV4 是例外） |
| C16 | **提供 `Retry-After` 或等价的轮询间隔指引** | 1/4 明确（Azure）；Google 文字提及；AWS 反向劝阻 |
| C17 | **幂等键：可选 Header/字段，同键返回同一任务 ID，参数冲突报 400** | 1/4（仅 AWS）——但一旦客户在弱网下接了，就是刚需 |
| C18 | **结果可分页或可外置**（`NextToken` / 写对象存储），大结果不塞一个响应 | 2/4（AWS 分页、Google 写 GCS） |

---

## 四、各家特有、值得 Pumice 借鉴的好设计

1. **Azure：`Operation-Location` 响应头 + `Retry-After`**
   好在哪：轮询地址与退避策略随提交响应一起给，客户端**零硬编码**就能写对重试循环。比让客户端拼 URL 稳健得多。

2. **Azure：轮询响应内联 `analyzeResult`（单跳取结果）**
   好在哪：省掉"查状态 → 再取结果"的第二跳，减少一次 404/竞态窗口。Google `batchProcess` 的"写 GCS"反而是给超大结果准备的另一条路，两者不冲突。

3. **Azure：全局 `content` 字符串 + `span{offset,length}`**
   好在哪：一个字符串即可做全文检索与前端高亮，所有结构化元素都锚定到它。RAG 场景下这比"只给树、不给线性文本"好用一个量级。

4. **Azure：`unit` 字段显式声明坐标单位（pixel / inch）**
   好在哪：同一契约同时服务图片与 PDF 且不撒谎。避免客户端拿像素公式去算 PDF 产生系统性偏移。

5. **Google：同步 `process` 与异步 `batchProcess` 成对、共享 `Document` schema**
   好在哪：小文件走同步、大文件走异步，**客户端解析结果的代码完全复用**。这是"无缝接入"的关键一环。

6. **Google：`google.rpc.Status` 标准错误模型 + `done` 布尔 + `cancel` 端点**
   好在哪：错误码是跨语言跨服务通用的整数枚举，客户端可按 code 分支重试；`cancel` 是可运营的服务该有的能力。

7. **Google：`textAnchor` + `normalizedVertices` 双坐标**
   好在哪：文本回指结构化（比裸 offset 更易扩展），归一化坐标让前端不需要知道 DPI。

8. **AWS：`ClientRequestToken` 幂等键**
   好在哪：弱网/超时重发不会产生重复计费与重复任务，还给出明确的参数冲突错误。这是四家里唯一把"重试安全"写进契约的。

9. **AWS：`PARTIAL_SUCCESS` 状态 + `Warnings[]` + `NextToken` 分页**
   好在哪：真实世界文档常"大部分成功"，二元成功/失败会逼客户端丢弃可用结果；分页让 500MB 文档的结果不至于撑爆单响应。

10. **AWS：官方劝阻高频轮询、提供 SNS 推送**
    好在哪：把"轮询风暴"这个运维事故在文档层面就挡掉了。Pumice 若规模上来，可加 webhook 作为第三种完成通知。

11. **百度：`log_id` 作为排障句柄 + 数字错误码表**
    好在哪：客户报障只要贴一个 ID，服务端就能全链路查。比让客户描述"大约几点钟哪个接口"高效得多。

12. **百度：`percent` 进度字段 + `is_sync` 开关**
    好在哪：进度让前端能画真进度条；`is_sync` 开关让同一个接口同时覆盖两种时延档位，客户端少记一个端点。

---

## 五、Pumice API 契约建议（草案 · 供 ADR 讨论，非最终决定）

> 标注：**[惯例]** = 来自上文共通惯例；**[借鉴]** = 来自某家特有设计；**[差异化]** = Pumice 自有选择，需 ADR 权衡。

### 5.1 端点清单

| 方法 | 路径 | 说明 | 来源 |
|---|---|---|---|
| `POST` | `/v1/parse` | **同步**解析，直接返回结果 | **[惯例]** C1（Google `process` / AWS `AnalyzeDocument`） |
| `POST` | `/v1/jobs` | **异步**提交，返回 `202` + `Operation-Location` | **[惯例]** C2 + **[借鉴]** Azure 头名 |
| `GET` | `/v1/jobs/{job_id}` | 轮询：状态 + **内联结果** | **[惯例]** C3/C5 + **[借鉴]** Azure 单跳取结果 |
| `DELETE` | `/v1/jobs/{job_id}` | 取消 | **[借鉴]** Google `:cancel` |
| `GET` | `/v1/jobs/{job_id}/result` | 大结果分页/外置取回（可选） | **[惯例]** C18（AWS `NextToken`） |
| `GET` | `/v1/health` / `/v1/version` | 健康与版本自省 | **[差异化]** 私有化部署运维需要 |
| `POST` | `/v1/webhooks`（可选） | 完成通知订阅 | **[借鉴]** AWS SNS 思路，**[差异化]** 私有化内网常用 |

**[差异化]** 不做 Google 式"结果写对象存储"作为默认路径——客户内网未必有 S3；默认内联 + 超限才分页/外置。

### 5.2 提交（异步）请求/响应草案

```
POST /v1/jobs?api-version=2026-01-01          # [惯例] C14：query api-version（Azure 形态）
Authorization: Bearer <token>                  # [惯例] C15
Content-Type: application/json
Idempotency-Key: <client-uuid>                 # [惯例] C17 / [借鉴] AWS ClientRequestToken
                                                 #   同键返回同一 job_id；参数冲突 → 409
Body:
{
  "source": { "kind": "base64", "content": "...", "mimeType": "application/pdf" },
           // [惯例] C12：JSON body 内 base64；也接受 { "kind":"url", "url":"..." }
  "options": { "pages": "1-3,5", "features": ["layout","tables"] }
}

202 Accepted
Operation-Location: /v1/jobs/3b31320d-…        # [惯例] C2 + [借鉴] Azure 头名
Retry-After: 2                                  # [惯例] C16 + [借鉴] Azure
{ "jobId": "3b31320d-…", "status": "running", "createdDateTime": "…" }
```

**[差异化]** 同时给头与 body 两份 job 地址，兼容"只读头"与"只读 body"两类既有客户端。

### 5.3 轮询响应草案

```
GET /v1/jobs/{jobId}?api-version=2026-01-01
200 OK
Retry-After: 2                                  # [惯例] C16，轮询期间也给
{
  "jobId": "…",
  "status": "running",                          # [惯例] C4：notStarted|running|succeeded|failed|canceled
  "createdDateTime": "…", "lastUpdatedDateTime": "…",
  "progress": 42,                               # [借鉴] 百度 percent（差异化：可选）
  "error": null,                                # [惯例] C5：失败时 {code, message, details[], requestId}
  "result": null                                # status=succeeded 时内联，见 5.4
}
```

**[差异化]** 不采用 Google 的 `done: bool`——字符串状态对人类日志更友好，且与 Azure/AWS 词表更接近；但 **`error` 独立字段**保留 Google 形态（比塞进 status 更干净）。

### 5.4 结果结构草案

```jsonc
{
  "apiVersion": "2026-01-01",
  "content": "全文按阅读顺序拼接…",              // [惯例] C9 + [借鉴] Azure content
  "contentFormat": "text",
  "pages": [{
    "pageNumber": 1,                            // [惯例] C7：1-based
    "unit": "pixel",                            // [借鉴] Azure unit（或另给 normalized）
    "width": 2480, "height": 3508,
    "blocks": [{
      "type": "word|line|paragraph|table|cell|figure",
      "text": "…",
      "confidence": 0.98,                       // [惯例] C6：0..1
      "boundingBox": { "unit": "pixel", "points": [[x,y], …] },
      "normalizedBoundingBox": { "points": [[0..1], …] },   // [惯例] C8
      "span": { "offset": 12, "length": 7 }     // [借鉴] Azure span 回指 content
    }]
  }],
  "warnings": [ { "code": "…", "message": "…" } ],   // [借鉴] AWS Warnings
  "requestId": "…"                              // [惯例] C11
}
```

**[差异化]** 层级用**嵌套**（Azure/Google 形态）而非 AWS 扁平 Block——嵌套对新客户端更直观；如需 AWS 风格，另提供 `?shape=flat` 转换 **[差异化·可选，ADR 决定是否做]**。

### 5.5 错误模型草案

```jsonc
// HTTP 400/401/404/409/413/429/500 —— 状态码表达"请求本身"的问题
{
  "error": {
    "code": "document_too_large",              // [惯例] C10：稳定字符串 code
    "message": "…",                            // 人读
    "target": "source.content",                // [借鉴] Azure target
    "details": [ { "code": "…", "message": "…" } ],
    "requestId": "…"                           // [惯例] C11
  }
}
```

**[差异化]** code 用**字符串**（Azure/Google 语义），不用百度的纯数字；但额外提供 `requestId` 顶层字段便于日志串联。

### 5.6 明确不做（写进 ADR 的"非目标"）

- 不做 multipart/form-data 上传 —— **[惯例]** C12（四家全都不用）。
- 不做 AWS 式"S3-only 输入"作为唯一路径 —— **[差异化]** 私有化客户多为 HTTP 直传。
- 不做百度式数字状态枚举 —— **[惯例]** C4。
- 不强制 SigV4 类请求签名 —— **[惯例]** C15。

### 5.7 待 ADR 决策的开放项

1. `api-version` 日期格式是否跟 Azure（`2026-01-01`）还是语义化（`v1.2`）？
2. `Idempotency-Key` 是 Header 还是 body 字段？冲突返回 409 还是 422？
3. 大结果分页阈值与 `NextToken` 是否首发即支持，还是 v2？
4. 是否首发提供 webhook（AWS SNS 形态的私有化等价物）？
5. 坐标是否同时给绝对与归一化两套（内存/体积代价 vs 前端便利）？

---

## 附：本次使用的来源清单

**Azure**
- https://learn.microsoft.com/en-us/rest/api/aiservices/document-models/analyze-document?view=rest-aiservices-2023-07-31&preserve-view=true&tabs=HTTP
- https://learn.microsoft.com/en-us/rest/api/aiservices/document-models/get-analyze-result?view=rest-aiservices-2023-07-31&preserve-view=true&tabs=HTTP
- https://learn.microsoft.com/en-us/azure/ai-services/document-intelligence/concept/analyze-document-response?view=doc-intel-4.0.0
- https://learn.microsoft.com/en-us/rest/api/aiservices/operation-groups?view=rest-aiservices-v4.0%20(2024-11-30)

**Google**
- https://documentai.googleapis.com/$discovery/rest?version=v1 （官方 discovery，revision 20261126）
- https://cloud.google.com/document-ai/docs/reference/rest/v1/projects.locations.processors/process
- https://cloud.google.com/document-ai/docs/reference/rest/v1/projects.locations.processors/batchProcess
- https://cloud.google.com/document-ai/docs/reference/rest/v1/projects.locations.operations/get

**AWS**
- https://docs.aws.amazon.com/textract/latest/APIReference/API_StartDocumentAnalysis.html
- https://docs.aws.amazon.com/textract/latest/APIReference/API_GetDocumentAnalysis.html
- https://docs.aws.amazon.com/textract/latest/APIReference/API_AnalyzeDocument.html
- https://docs.aws.amazon.com/textract/latest/dg/api-async.html
- https://docs.aws.amazon.com/textract/latest/dg/security-iam.html
- https://raw.githubusercontent.com/boto/botocore/develop/botocore/data/textract/2018-06-27/service-2.json

**百度智能云**
- https://ai.baidu.com/ai-doc/OCR/zk3h7xz52 （通用文字识别接口）
- https://cloud.baidu.com/doc/OCR/s/Ck3h7y2ia （调用方式）
- https://cloud.baidu.com/doc/OCR/s/dk3h7y5vr （错误码）
- https://cloud.baidu.com/doc/OCR/s/Ik3h7y238 （表格文字识别·异步接口）

**阿里云（替代证据）**
- https://pypi.org/project/alibabacloud-ocr-api20210707/ （官方 SDK，`client.py` 方法名清单）
