# 15 · 解析过程可视化的服务端契约与架构（2026-12-24）

用途：为 Pumice 的「解析过程可视化」定服务端契约与落点。回答七个问题：① 逐页进度事件如何建模并与现有 SSE `seq`/`Last-Event-ID` 兼容；② 阶段与逐页耗时放哪（schema `extra` vs `diagnostics` vs 独立端点）；③ 「每档产出 + 为何降级 + 守恒式」如何从 `router.py`/`worker.py` 采集；④ OTel 真正建 span 的最小改动面（对齐 NFR-OBS-1）；⑤ ArtifactRef 列表要不要改（对齐 ADR-012）；⑥ 失败分类通道（`PublicFailureInfo{category,phase,retryable}`）取舍；⑦ 引 Jaeger/Tempo/Grafana 还是自建轻量视图。

**取证边界**：本轮用 `gh api` + `raw.githubusercontent.com` + 克隆仓库读源码（docling 整套、docling-jobkit、ragflow 稀疏克隆、chunkr、xberg、liteparse、marker、olmocr、MinerU 文件级读取）。GitHub 代码搜索中途被限流，因此「某能力上游都没有」这类**否定性结论**只覆盖已读路径，不等于全量枚举（见 §六）。证据分级：`[源码]` = 本轮直接读到的文件与符号；`[文档]` = 上游官方文档/README 原文；`[推断]` = 基于源码的推论或设计建议；`[仓内]` = Pumice 本仓源码。

---

## 一、七问结论摘要

| # | 问题 | 结论（一句话） | 依据 |
|---|---|---|---|
| ① | 逐页进度事件 | 事件体是 **JobEvent 的超集**（必带 `status`），新增 `event=page\|stage`；`id:` 改为**持久化的任务级单增序号** `Task.event_seq`，无逐页事件时取值仍是 1/2/3（与今天一致） | docling `PageCompletedProgress` 的乱序语义、RAGFlow 的「权威状态 + 进度快照」两层 |
| ② | 阶段/逐页耗时放哪 | **不进 `ParsedFile`（含 `extra`）**——会破坏 NFR-OFF-3 的输出可复现；放「任务行进度列 + SSE 事件 + 独立端点 `GET /v1/jobs/{id}/timings`」 | `tests/test_bench.py` 的复现口径、ADR-012「元数据比结果活得久」 |
| ③ | 每档产出/降级原因/守恒式 | `RouteOutcome` 补 `tiers[]` + `pages[]` + 守恒式三项；内核一次解析内测时，**经 `ParseResponse` 回传**，宿主再写库/发 span | RAGFlow `PipelineMetrics` 守恒式、`pageResult` 的两级信号 |
| ④ | OTel 最小改动面 | `observability.py` 加 tracer 助手；**5 层 span**：`job.submit` → `job.parse` → `kernel.parse` → `router.tier`（每个引擎一跨）→ `job.persist`；子进程 span 以**结构化元组回传、由宿主代发**，实现「一次测量、两处消费」 | NFR-OBS-1 阶段表；xberg 的 `xberg.*` 命名空间；docling 的 trace 上下文跨队列传播 |
| ⑤ | ArtifactRef 列表 | **不改**已冻结的 `ResultRef` 与 `JobResponse.result`；在 `JobResponse` 上**只增可选字段 `artifacts: list[ArtifactRef]`**（minor，`pumice-contract` 判 minor 放行）；页面图按需渲染、不落盘 | ADR-012、ADR-011 字段兼容规则、docling `ArtifactRef` 形状 |
| ⑥ | 失败分类通道 | 新增**可选** `failure:{category,phase,retryable}`，与 `error:{code,message,requestId}` 并存不替代；顺带修一个真 bug：`memory_limit` 不在 `ALL_ERROR_CODES`，被报成 `corrupt` | `errors.py` 实测、docling `public_errors.py` 的分类规则 |
| ⑦ | trace 后端 | **不随镜像发 Grafana/Tempo**（AGPL-3.0，过不了 `default_licenses`）；OTLP 端点保持「不配则零出网」；自建轻量视图 = SSE 进度 + `/timings` + 现有 UI 面板 | `config/license-whitelist.json`、Grafana/Tempo LICENSE 原文、NFR-OFF-6 |

---

## 二、上游实现对照表

| 项目 | 源码路径（本轮实读） | 数据结构 / 机制 | 能抄什么 | License |
|---|---|---|---|---|
| **docling** （库里） | `docling/datamodel/progress.py`、`docling/pipeline/base_pipeline.py`、`docling/document_converter.py` | `ConversionProgressKind{DOCUMENT_STARTED, PHASE_STARTED, PAGE_COMPLETED, ENRICHMENT_PROGRESS, DOCUMENT_COMPLETED}`；`ConversionPhase{initialize, build, assemble, enrich}`；`PageCompletedProgress{page_no, success, completed_pages, total_pages}`；`ProgressReporter` 去重 `_finished_page_nos`、回调异常被吞；`base_pipeline.execute` 逐阶段 `phase_started()`（L100–110）、`_build_document` 每页 `page_completed(p.page_no, total_pages, success=…)`（L385） | **逐页事件的语义骨架**；两条源码注释尤其值钱：「**Pages may finish out of order, so use `completed_pages` rather than `page_no` to drive a progress bar**」与「回调抛异常必须吞掉，不能弄坏解析」 | MIT |
| **docling** 耗时 | `docling/utils/profiling.py`、`docling/datamodel/service/responses.py`、pipeline 与 `models/stages/*` | `ProfilingItem{scope, count, times[], start_timestamps[], total()/avg()/std()/percentile()}`；`TimeRecorder(conv_res, key, scope)` 每次进入/退出追加一条。实读 key：`page_parse` `page_assemble` `layout` `layout_postprocess` `ocr` `table_structure` `reading_order` `doc_build` `doc_assemble` `doc_enrich` `pipeline_total`。开关 `DOCLING_DEBUG_PROFILE_PIPELINE_TIMINGS` `[文档: configuration.md]` | 「**阶段 = 多次采样**，不是单值」——UI 能取总和/分位；`scope` 区分页级与文档级 | MIT |
| **docling-serve** | `docling_serve/app.py`（1944 行，单文件无 routers）、`docling_serve/otel_instrumentation.py`、`docling_serve/capabilities.py`、`ui/src/components/ResultView.tsx`、`ui/src/components/ConvertView.tsx`、`ui/src/lib/document.ts`、`ui/src/lib/results.ts` | `TaskStatusResponse{task_id, task_type, task_status, task_position, task_meta, error_message, failure}`；`TaskProcessingMeta{num_docs, num_processed, num_succeeded, num_partially_succeeded, num_failed}`；`ArtifactRef{artifact_type(10 值), mime_type, uri, url_expires_at}`；`DocumentArtifactItem{…, timings, artifacts[], confidence}`；`FeatureCapabilities{api_key_required, artifact_storage, callbacks, websocket}`；轮询 `?wait=`；WS 每轮**重读权威状态**再发（进程内注释原文见 §六）；`ResultView.tsx` 把 `document.timings` 按 `times` 求和取 Top-6 做徽章 | ① 页级进度在 HTTP 面上**没做**（见下行）；② timings 的 UI 聚合只有 5 行代码；③ `include_page_images`（默认 false）+ `image_export_mode: placeholder\|embedded\|referenced` `[文档: usage.md L34]`；UI 把 `artifacts/page_000001_*.png` 经 `URL.createObjectURL` 重写并在清理时 `revokeObjectURL` | MIT |
| **docling-jobkit** | `docling_jobkit/convert/manager.py:2411`（`converter.convert_all(...)`）、`docling_jobkit/convert/results.py`（`ProgressSetNumDocs`/`ProgressDocumentCompleted`/`ProgressUpdateProcessed`）、`orchestrators/base_orchestrator.py` | **全仓 grep 无 `progress_callback`** → `DocumentConverter` 的逐页回调**没有被服务化路径接出来**；对外只有文档级 `num_processed` 与 webhook `ProgressUpdateProcessed{docs[], num_succeeded, num_partially_succeeded, num_failed}` | 修正 research/12 §4.4 的表述：**库里有页级进度，HTTP 面没有** —— 这正是 Pumice 可差异化之处 | MIT |
| **docling** 失败分类 | `docling/datamodel/base_models.py`（L331–355）、`docling/datamodel/service/responses.py`（L261–273）、`docling_jobkit/public_errors.py` | `PublicFailureInfo{category, message, retryable, phase, details}`；`FailureCategory{policy, capacity, source_unavailable, target_unavailable, timeout, internal, backend_failure, inference_failure, unknown}`；`FailurePhase{admission, source_enumeration, execution, orchestration}`；`details` 经 `_ALLOWED_DETAIL_KEYS{source_kind, target_kind, timeout_class, task_size}` 白名单过滤；`MemoryError`→`capacity`/`retryable=True`；HTTP 401/403/404/413/415/422→`policy` 不可重试，429/502/503/504→`source_unavailable` 可重试 | **分类由类型判定、不由文案匹配**；`details` 白名单防泄漏（对齐 NFR-SEC-5/8） | MIT |
| **docling-serve** OTel | `docling_serve/otel_instrumentation.py`、`rq_job_wrapper.py`、`rq_instrumentation.py` | `HealthMetricsFilterSampler` 丢弃 `/metrics,/health,/healthz,/ready,/readyz,/livez`；`FastAPIInstrumentor.instrument_app(excluded_urls=…)` 同时压 metrics；worker 侧 `tracer.start_as_current_span("rq.job.docling_task", context=parent_context, kind=SpanKind.CONSUMER)`，属性 `rq.job.id/func_name`、`rq.queue.name`、`docling.task.id/type/num_sources`；阶段子 span `phase_cm("convert_documents"/"process_results")`；`add_event(f"source_{i}_prepared", …)` | **跨进程/跨队列的 trace 传播模式**：API span 的 traceparent 写进任务载体，worker 取出当 `parent_context` 续同一条 trace | MIT |
| **RAGFlow** 页面结果 | `internal/deepdoc/parser/type/page_wire.go`、`internal/deepdoc/parser/pdf/parser.go`（L555–570） | `PageParseResult{PageNumber, PageHeight, PageWidth, Boxes, Tables, DLARegions, Chars, MedianH, MedianW, IsEnglish, IsScanNoise, OCRUsed, Err, Cancelled, Warnings}`；源码注释定义了**两级信号**：`Err` 非空 = 该页明确失败；`Err` 空而 `Warnings` 非空 = **可恢复降级**（调用方保留文档、上报 warning）。逐页 zoom 重试：`len(pr.Boxes)==0 && Err=="" && len(Warnings)==0 && Zoom>=1.0` 时按 `min(Zoom*DlaScale, 9)` 重渲染再跑解析 | 「降级 ≠ 失败」的**字段级编码**（`Err` 与 `Warnings` 分开）；「已经降级过就别再重试」的守卫 | Apache-2.0 |
| **RAGFlow** 守恒式 | `internal/deepdoc/parser/type/types.go`（L32–45）+ `parser.go` `buildLayout`（L279–367） | `PipelineMetrics{BoxesInitial, BoxesTOCRemoved, BoxesHeaderFooterRemoved, BoxesTextMerge, BoxesVertMerge, BoxesFinal, TablesCount}`；注释写明可对账式：`BoxesInitial - BoxesTOCRemoved - BoxesHeaderFooterRemoved >= BoxesTextMerge`；每个阶段就地记录「进 - 出」 | Pumice 的同类守恒式：进入块数、按规则丢弃/合并、最终块数——可视化上能直接回答「这一档产出了什么、丢了多少」 | Apache-2.0 |
| **RAGFlow** 进度快照 | `internal/service/ingestprogress/progress.go`、`internal/service/dataset/progress.go`、`internal/router/router.go:375` | `Snapshot{PipelineLogID, DocID, DatasetID, Status, UpdatedAt, Stages[], AttemptID, AttemptStartedAt}`；`Stage{Name, Phase, Active, Units map[string]UnitProgress}`；`UnitProgress{Current, Total}`；unit 名如 `page:parse`、`chunk:tags`、`chunk:final`。**Attempt 栅栏**：旧 attempt 的写被拒（`snap.AttemptID != attemptID` 直接 return false）；attempt 内 `current <= prev.Current` 的写被拒（单调）；终态不可被迟到事件重开（`isTerminal` 直接 return true）。文件头注释：快照是「running-state convenience, **not a system of record**；缺失或过期要**降级回权威状态**」；汇总响应 `IngestionProgressResponse{status, phase, stage, unit, current, total, percent, startedAt, durationS, updatedAt, chunkNum, fallback}`——**快照缺失时置 `fallback=true` 而不是伪造 0/0**。端点 `GET /v1/datasets/:id/ingestions/:log_id/progress` | Pumice 逐页进度的**两层模型与栅栏**几乎可以照搬：权威状态在任务行，进度快照是可缺失的加速层；`fallback` 布尔替代假数字；重试/租约重发下防旧写污染 | Apache-2.0 |
| **MinerU** | `mineru/tasks/contracts.py`、`mineru/tasks/http.py`、`mineru/kit/router/app.py`、`docs/next/middle-json/current-medium.md`、`mineru/backend/postprocess/legacy_middle_json.py` | `TaskProgress{completed, failed, total}`（文件级计数）；`FileParseInfo{tier, duration_ms, parser_version}`；`TaskDetailResponse{…, progress, files[], error}`；`ErrorDetail{code, message, param}`。`/v1/tasks` 两阶段上传（返回 `upload` 链接）→ 查询；router 进程 `_reconcile_jobs_once` 后台核对 worker 状态。数据契约：`MiddleJson{pages[], is_full_document, schema, schema_version="2.0", metadata, extensions}`；`PageInfo` 只有 `page_idx`+`blocks`；PDF/OFD 顶层块**必须**带 `[0,1]` 归一化 bbox；`InlineSpan` 联合；历史分支 `page_size`/`preproc_blocks`/`para_blocks`/`discarded_blocks` | 每个文件带 `duration_ms` 的**位置**（放 files[] 的 `parse` 对象里，不放结果体）；进度是整数计数而非百分比 | Apache-2.0 + 附加条款（MAU>1 亿或月收入>$2000 万需商业许可；在线服务须署名；未合规自动终止） |
| **marker** | `marker/renderers/__init__.py`（`generate_page_stats`）、`marker/renderers/chunk.py`（`page_info`）、`marker/schema/groups/page.py`、`marker/processors/debug.py` | `page_stats[{page_id, text_extraction_method, block_counts(Counter of block_type), block_metadata}]`；`ChunkOutput.page_info = {page_id: {bbox, polygon}}`；`PageGroup{lowres_image, highres_image, ocr_errors_detected, …}`；`DebugProcessor` 出图到磁盘 | 仅作对照：`block_counts` 的「每页按类型计数」可作逐页产出计数的字段灵感；`ocr_errors_detected` 是页级布尔标记 | **代码 Apache-2.0**（`LICENSE`、`pyproject.toml` `license={text="Apache-2.0"}`、README 原文「Our code is licensed under **Apache 2.0**」）；**权重** modified OpenRAIL-M。⚠️ research/12 §七记「代码 Apache-2.0，整体 GPL-3.0」——本轮源码核验**未见 GPL**，以源码为准；即便许可已澄清仍不抄代码（依赖权重 + 无服务端契约） |
| **olmOCR** | `olmocr/pipeline.py`（L95 `PageResult`、L293–360）、`olmocr/metrics.py` | `PageResult{s3_path, page_num, response, input_tokens, output_tokens, is_fallback, is_valid}`；`metrics.add_metrics(completed_pages=1, finished_on_attempt_k=1)` / `failed_pages=1`；`WorkerTracker.track_work(worker_id, item_id, state∈{started, finished, errored})`；`MetricsKeeper(window=300s)`；失败页 `make_fallback_result` 回退 pdftotext 锚文本并标 `is_fallback` | 「每页打了几个回退轮次」「回退结果单独打标」；**无 HTTP 服务、无 SSE**（CLI 批处理 + vLLM） | Apache-2.0 |
| **chunkr** | `core/src/models/task.rs`、`core/src/models/pipeline.rs`、`core/src/configs/otel_config.rs`、`core/src/models/output.rs` | `Status{Starting, Processing, Succeeded, Failed, Cancelled}`；`Task.message: Option<String>` 是**自由文本进度**（「Task started」「Task initialized」「Converting pages to images」「Cropping segments」「Processing segments」，重试时拼 `\| retry n/max`）；`task.update(status, message, config, page_count, started_at, finished_at, expires_at)`；`SpanName` 枚举（`process_task`/`pipeline_init`/`generate_html`/`generate_markdown`/`generate_llm`/`process_segment`/`open_ai_call`…）；队列负载里带 `trace_context`（`TraceContextPropagator.inject_context`） | 反面教材：**自由文本进度不可程序消费**（Pumice 用结构化枚举）；正面：span 名做成枚举、trace 上下文随任务载体传播 | **AGPL-3.0**（`LICENSE` 原文）→ **只可对照设计，不抄代码**；且私有化交付带 AGPL 过不了 ADR-009 |
| **xberg**（原 kreuzberg） | `crates/xberg/src/telemetry/{conventions.rs, spans.rs, metrics.rs}`、`crates/xberg/src/types/extraction.rs`、`crates/xberg/src/api/{jobs.rs, types.rs}` | 属性常量全在 `xberg.*` 命名空间：`xberg.operation`、`xberg.document.{mime_type,size_bytes,filename}`、`xberg.extractor.{name,priority}`、`xberg.pipeline.{stage,processor_name}`、`xberg.ocr.{backend,language}`、`xberg.model.{name,inference_ms}`、`xberg.batch.{size,index}`；span 名 `xberg.extract` / `xberg.pipeline` / `xberg.batch`；`sanitize_filename` 防 PII 进 trace。结果侧：`DocumentCounts{pages, tables, images}` **总是填充**（注释：报告/成本/进度/配额可读它而不materialize pages）；`OcrPageFailure{page, error, recovered}`——`recovered` = 该页内容是否经别的路径保住；`ProcessingWarning{source, message}`；`quality_score`（明确写了「不是召回率，干净文本可能漏内容」）；`JobStatus{job_id, state, created_at, updated_at, result, error}` | **span 属性命名空间规范**（Pumice 用 `pumice.*`）；「便宜计数总是可得」；`recovered` 布尔把「降级了但有结果」编码进逐页记录 | MIT |
| **liteparse** | `crates/liteparse/src/parser.rs`（`ParseResult`）、`crates/liteparse/src/types.rs`（`PageError`） | `ParseResult{total_pages, pages, page_errors: Vec<PageError{page_number, message}>, text, outline, images, screenshots}`；`continue_on_page_error` 开关让单页失败不炸整份；`ParsedPage{page_number, page_label, page_width, page_height, …}` | **逐页失败单独成表**（`page_errors[]`）而不是塞进顶层 warning 字符串——与 Pumice 现在 `warnings` 里塞 `page_unfilled:3` 形成对照 | Apache-2.0 |

**「2026 年有 SSE / 逐页进度 / 阶段耗时 / provenance / trace 的开源解析服务」核验结果**（`[源码]`）：docling-serve **无 SSE**（只有长轮询 + WS，全仓 grep 无 `text/event-stream`）；MinerU **无 SSE**；RAGFlow 的 SSE 只用于对话/agent 流，解析进度走**轮询** `GET …/ingestions/:log_id/progress`；chunkr 无 SSE、进度是自由文本；olmOCR 与 liteparse 是库/CLI；xberg 是同步+轮询 job。**结论：解析过程的 SSE 在已读的上游里没有先例** —— Pumice 现有的 `/v1/jobs/{id}/events` 已领先，缺的是「事件里有过程」（逐页/阶段），而不是「有没有推送」。

---

## 三、给 Pumice 的契约草案

前提（`[仓内]`）：`schema_version = "1.1.0"`，`Diagnostics` 字段面冻结，`extra` 只收 `pumice__*` / `engine__*`；`api_models.py` 的 `JobResponse` 与 `ResultRef` 在 `config/openapi-baseline.json` 里已冻结；`pumice-contract check` 把「新增可选字段」判 **minor 放行**、删字段/改必填判 **major**（`contract.py`、`tests/test_contract.py`）。

### 3.1 三层划分（照 RAGFlow 的两层 + Pumice 的结果层）

| 层 | 载体 | 生命周期 | 能否缺失 | 谁维护 |
|---|---|---|---|---|
| A 权威状态 | `tasks` 行：`status`、`created_at/started_at/finished_at`、`error_code`、`warnings` | 永久（元数据长于结果，ADR-012 决策 4） | 否 | worker 原子更新（`queue.complete/fail`） |
| B 进度与耗时快照 | `tasks` 新列 `progress`（JSON）+ `event_seq`（整型） | 随任务行；`progress` 可被清空/过期（标 `fallback`） | 是，缺失时置 `fallback: true`，**不伪造 0/0** | worker 增量写 + `queue.update_progress` |
| C 结果 | `ParsedFile`（内联或对象存储） | 24 h | 过期后 410 | 现状不变 |

**硬约束（`[推断]`，由测试口径推出）**：逐页/阶段耗时**不得写进 `ParsedFile.extra`**。`tests/test_bench.py::test_corpus_parses_to_identical_results_across_builds` 要求同一输入跨构建产出同一份内容摘要，而 NFR-OFF-3 要求「同一输入 + 同一镜像 → 同一输出」；把墙钟耗时塞进结果体，等于让每次解析的结果字节都不同。（现有 `pumice__page_quality` 是确定性派生值，不进这个陷阱。）另一个理由：结果 24 h 后过期，而排障需要耗时数据比结果活得久。

### 3.2 逐页进度事件（问题 ①）

**事件体是 `JobEvent` 的超集**——现有前端 `sse.ts` 只读 `event.seq` 与 `event.status`（`App.tsx` 用 `mapJobStatus(evt.status)`，未知值退 `loading`），所以每个事件**必须带当前 `status`**，否则老客户端会把进度事件误判成状态回退。同时守住 ADR-011 的「单一 schema」原则。

```jsonc
// 事件名 event: "progress"（状态/终态，维持现状）
{ "seq": 2, "status": "running", "jobId": "...", "requestId": "...", "createdAt": "...",
  "finishedAt": null, "warnings": [], "error": null, "result": null }

// 新增 event: "stage"（阶段起止）
{ "seq": 3, "status": "running", "jobId": "...", "requestId": "...", "createdAt": "...",
  "stage": { "name": "parse",           // sniff|route|parse|assemble|persist
             "state": "finished",        // started|finished
             "engine": "pdf-inspector",  // 该阶段主引擎，可空
             "durationMs": 412,
             "pagesDone": 12, "pagesTotal": 12 } }

// 新增 event: "page"（逐页完成，乱序可接受——同 docling 的 completed_pages 语义）
{ "seq": 4, "status": "running", "jobId": "...", "requestId": "...", "createdAt": "...",
  "page": { "page": 3,                 // 0 基，与 Core Schema page_number 同口径
            "pageLabel": "4",
            "stage": "parse",
            "engine": "tesseract-pdf",  // 该页最终由谁产出
            "tier": 1,                  // 档位下标，0 = 首档
            "outcome": "filled",        // filled|escalated|fallback|unfilled|failed
            "degraded": true,           // 该页是否降级（outcome != filled 或 tier>0）
            "reason": "page_escalated", // 为何降级/为何升档（枚举，非自由文本）
            "durationMs": 380,          // 该页耗时；引擎未给则为 null
            "counts": { "blocks": 7, "chars": 1830, "tables": 1 },
            "completedPages": 5, "totalPages": 12 } }
```

**`seq` / `Last-Event-ID` 兼容方案**（关键决策）：

- 现状：`Task.status_seq` 由状态派生（`notStarted=1 / running=2 / 终态=3`，`queue.py:127`），事件 `id:` 用它。终态三者同序号是有意为之（互斥）。
- 问题：加了逐页事件后，`status_seq` 只有 1/2/3，**同一 `id` 会对应多个事件**，`Last-Event-ID` 续传逻辑（`seq > last_event_id` 才推）会把 `3` 之后的页事件全部吞掉或全部重推。
- 方案：**新增持久化列 `tasks.event_seq`**，定义 `Task.event_seq` 为「该任务已对外可见事件的最大序号」，写库时自增（与 `progress` 同一次 UPDATE，原子）。取值规则：
  - 状态翻转 `notStarted→running` 时 `event_seq = 2`（与今天相同）；
  - 每次进度快照变化（新页完成 / 阶段起止）`event_seq += 1`；
  - 终态翻转时 `event_seq = max(event_seq, status_seq + 1)`（无页事件时 `max(2, 3) = 3`，**与今天完全一致**）。
- 保留 `Task.status_seq` 属性不动 → `tests/test_sse_events.py`（3 个测试、5 处 assert）继续成立。
- **回归风险（必看）**：`tests/test_sse.py` 两条会被实际实现打红：`:78-79` 断言 `seqs == sorted(seqs)` 且无重复；`:107` 断言「已终态任务再订阅只推 1 条」（`len(second) == 1`）。按 §3.2 的差集快照实现，终态后新订阅（`last_event_id=0`）会把历史 `page`/`stage` 事件一并补推 → `second` 长度 > 1。**需定义「终态后是否重放页事件」**（建议：终态后只推终态一条，页/阶段事件不重放）。
- 兼容性：`/v1/jobs/{id}/events` 的 OpenAPI 条目是通用 `itemSchema`（`config/openapi-baseline.json` 里无 `JobEvent` 组件），`pumice-contract` 不会报 major；但**语义上 `id` 的含义从「状态序号」变成「任务事件序号」**，需在 `ADR-011`/UG-17 的说明里改口径（无字段增删，`seq` 字段名与类型不变）。事件对老客户端是超集：新事件带 `status`，老前端照常工作。
- `_last_event_id` 已按整型解析（`app.py:330`），无需改动；非整数仍退 0（从头推）。
- 事件名与 SSE `event:` 字段：现状统一 `event="progress"`。新增 `stage`/`page` 两种事件名可让新前端按类型 `switch`，但 `sse.ts` 只读 `data:` 行、不读 `event:`，所以**同时保留 `event="progress"` 之外的新名字**也不破坏老前端（老前端只看 data）。推荐：state 事件保持 `progress`；页/阶段事件用 `page`/`stage`。
- **两处同构实现（**P0 要点**，否则界面看不到）**：`/v1/*` 的事件流在 `service/app.py::_event_stream:339-384`，而前端唯一订阅入口是 `frontend/src/sse.ts:35` → `/ui/api/jobs/{id}/events` → `service/ui_api.py:288` → **`service/shared.py::event_stream:155-198`**。响应体也走 `shared.py::job_body:74-98`（`ui_api.py:150/213/223` 用），错误码→HTTP 状态在 `shared.py:44-54` 与 `app.py:101-111` 各有一份重复的 `_STATUS_BY_CODE`。两处必须同构改动：（a）事件流按 `event_seq` 推送与快照差集两处都改；（b）`progress` 可选字段必须进 `job_body`，否则 `/ui/api/jobs/{id}` 与 `/v1/jobs/{id}` 形状分叉；（c）`memory_limit` 的状态码两处都要补，否则 `/ui/api/*` 退 500 与 `/v1/*` 分叉。
- 乱序：会话 `pagesDone` 用**已完成页数**而非页号算进度条（docling 同款注释）；`page` 字段仅作定位。`_event_stream`（`app.py`）与 `shared.py::event_stream`（UI）每轮从 DB 读 `progress` 快照并做差集（已推过的页集合按 `seq` 切分即可，因为 `event_seq` 是单增的）。

### 3.3 存储与端点（问题 ②）

- `tasks` 加两列（**幂等迁移**，沿用 `queue._migrate` 的 `PRAGMA table_info` 检查模式，UG-17 已有 `retain_source`/`options` 先例）：
  - `progress TEXT NOT NULL DEFAULT '{}'`：`{ "stages": [{name,state,engine,durationMs,pagesDone,pagesTotal}], "pages": [{page,stage,engine,tier,outcome,degraded,reason,durationMs,counts}], "tiers": [...], "metrics": {...}, "fallback": false }`
  - `event_seq INTEGER NOT NULL DEFAULT 0`
- 队列协议（`queue.py::TaskQueue`，目前只有 `DbTaskQueue` 一个实现，改动面小）：新增 `update_progress(task_id, snapshot, event_seq)`；`complete()`/`fail()` 顺手写终态的 `progress.summary`。
- **`GET /v1/jobs/{job_id}/timings`**（新端点，只读，鉴权与 `_owned_job` 同款）：返回 `{ "jobId", "fallback": bool, "stages": [...], "tiers": [...], "pages": [...], "metrics": {...} }`。语义面与轮询/SSE 共用同一份结构；任务未跑完时也返回当前快照（轮询恒 200 的原则）。OpenAPI diff 判 **minor（新增路径）**。
- `JobResponse` 加**可选** `progress` 摘要字段（`{phase, pagesDone, pagesTotal, elapsedMs}`）供轮询客户端与 MCP `get_job` 看到「进行到哪」，判 minor。**必须在 `service/app.py::_job_body`（`:635-658`）与 `service/shared.py::job_body`（`:74-98`）两处同构添加**（与 §3.2 的 (b) 同一条要求，否则 `/v1/jobs/{id}` 与 `/ui/api/jobs/{id}` 形状分叉）。重型逐页数组只在 `/timings` 与 SSE 里给，不塞进轮询体（轮询 0.05s 间隔，体量要稳）。
- **不动** `ParsedFile`、`Diagnostics`、`extra`、`schema_version`（1.1.0 冻结面零改动）。

### 3.4 每档产出 + 为何降级 + 守恒式（问题 ③）

`router.route` 目前能拿到的原料（`[仓内]`）：`events`（`[{plugin, outcome}]`，只有 str）、`produced[plugin]`（块数，注意 `router.py:157` 在「页已填则 continue」**之前**累加，口径是「引擎声称产出的块数」）、`page_plugin`（页→引擎）、`escalated`、`fallback_used`、`degraded_to`/`degraded_reason`（单值，**首个**升档页写入，见 `router.py:170` 的 `degraded_to is None` 守卫）、`known_pages`、`tier_index`、`rendered`。缺的是：**每档的页级进/出计数、每页的档位与原因、耗时、守恒式**。

`RouteOutcome` 扩展为结构化遥测（`[推断]`，与 §3.2 `progress` 里的 `tiers`/`pages`/`metrics` 同形）：

```jsonc
"tiers": [
  { "tier": 0, "engine": "pdf-inspector", "outcome": "ok",
    "pagesRequested": 12, "pagesFilled": 11, "pagesEscalated": 1,
    "blocksProduced": 412, "blocksKept": 401, "durationMs": 208 },
  { "tier": 1, "engine": "tesseract-pdf", "outcome": "ok",
    "pagesRequested": 1, "pagesFilled": 1, "pagesEscalated": 0,
    "blocksProduced": 9, "blocksKept": 9, "durationMs": 1900 }
],
"pages": [
  { "page": 3, "engine": "tesseract-pdf", "tier": 1, "outcome": "filled",
    "reason": "page_escalated", "durationMs": null,
    "counts": { "blocks": 9, "chars": 2104, "tables": 0 } }
],
"metrics": {                       // 守恒式（可对账，RAGFlow 同形）
  "pagesKnown": 12, "pagesFilled": 12, "pagesEscalated": 1, "pagesUnfilled": 0,
  "pagesFallback": 0,              // fallback_blocks 兜住的页
  "blocksProducedTotal": 421,      // 各档声称产出之和
  "blocksDroppedDuplicatePage": 0, // 页已填/被 blocked 而丢弃的块
  "blocksDroppedByConverter": 0,   // 转换器重置（filled.clear）丢掉的已填页块
  "blocksFallback": 0,             // fallback_blocks 补齐的块（不来自 produced）
  "blocksFinal": 410,              // len(result.content)
  "tablesFinal": 3
}
```

**守恒式（写进测试，不写进注释就算数）**：`pagesKnown ≥ pagesFilled + pagesUnfilled`；`pagesFilled ≥ pagesEscalated`；
`blocksProducedTotal − blocksDroppedDuplicatePage − blocksDroppedByConverter + blocksFallback == blocksFinal`。
**不能只写 `blocksProducedTotal − blocksDroppedDuplicatePage == blocksFinal`**：核验 `router.py` 后两条真实路径不闭合——
① `produced` 只在 `:157` 累加 `result.blocks`，escalate 页的 `fallback_blocks` 从不进 `produced`，但 `:174-182` 把 `fallback_blocks` 塑成 `PageResult` 塞进 `filled` 并计入 `blocksFinal`；
② converter 成功后 `:78` `filled.clear()` 但 `produced` 不清，`_RENDER` 路径（docx/pptx/doc/rtf/odt/ods/odp/epub）必有悬空差额。
若坚持单档无转换器口径的简短等式，必须在测试里排除 fallback 与 converter 两类任务。出唯一一处不满足说明路由有块丢失（RAGFlow 的 `BoxesInitial − TOC − HeaderFooter ≥ BoxesTextMerge` 是同一形式）。

**为何降级**：现在是单值 `degraded_reason ∈ {render_ocr, page_escalated}` 加 `warnings` 里的字符串（`page_unfilled:3`、`ocr_fallback_text:3`、`pdf_ocr_reason:…`、`plugin_rejected:…`）。改成页级枚举：
`reason ∈ {ok, page_escalated（文本层空/needs_ocr）, render_ocr（转换器渲染后降级）, ocr_fallback_text（升档失败退回尽力文本）, page_unfilled（各档都没产出）, plugin_rejected, plugin_unavailable, circuit_open, adapter_error}`。`Diagnostics.degraded_*` 保持现状（冻结）；新枚举只进进度遥测，`warnings` 里的既有字符串**保留**（有消费方与测试依赖）。

**采集路径**（跨子进程）：内核是**一次性子进程**（`runner._run` 用 `proc.communicate` 一行请求/一行响应），没有流式通道，所以：
1. **路由遥测随 `ParseResponse` 一次回传**：`ParseResponse` 加 `route_meta: dict[str, Any]`（新字段，`to_line` 只在非空时写，老宿主能忽略）。`kernel/worker.py:70` 调 `route()` 后把 `outcome.tiers/pages/metrics` 放进响应。
2. **逐页耗时**：插件契约 `PageResult` 加可选 `duration_ms: float | None = None`（ADR-002 增可选字段）。pdf-inspector、OCR、MinerU 都在内部按页循环，填它是几行；不填就是 `null`——界面显示「该档总耗时」而非编造。**档级耗时**在 `router.route` 用 `time.monotonic()` 包住 `plugin.handler(...)` / `_convert(...)` 即可，零插件改动。
3. **运行中（live）逐页事件**：只有 `ParseResponse` 回传意味着页事件在终态才到，不满足「看过程」。最小 live 通道：内核在任务工作目录写 `progress.jsonl`（每行一页 JSON，`flush`），宿主侧 `Kernel.exchange` 用轮询线程读新增行并回调 `on_progress`；回调在 worker 线程里 `queue.update_progress(...)`，SSE 端点（每 0.2 s 读 DB）自然看到。选文件而不选 stdout：stdout 是协议行（`kernel/worker.py` 已 `dup2` 把插件打印并入 stderr），往 stderr 加结构化行会与「插件噪声」混流；工作目录 0700、属主即宿主（`kernel/workdir.py`），不新增攻击面，也不改动 `communicate` 模型（轮询线程内等待即可）。

### 3.5 ArtifactRef 列表（问题 ⑤）

**结论：不重定义 `ResultRef`，在 `JobResponse` 上加可选 `artifacts` 列表。** 理由：`ResultRef{location,bytes,expiresAt}` 与 `JobResponse.result` 的 `ParsedFile | ResultRef` 联合已冻结在 `config/openapi-baseline.json`；改形状是 major（`_diff_schema` 会判「类型收窄/字段删除」）。而 artifact 面还缺的是「页面图」「渲染视图」「原文」在同一个响应里可发现。

```jsonc
"artifacts": [
  { "artifactType": "result-json", "mimeType": "application/json",
    "location": "/v1/jobs/{id}/result", "bytes": 84213, "expiresAt": "2026-12-25T06:00:00Z" },
  { "artifactType": "source", "mimeType": "application/pdf",
    "location": "/v1/jobs/{id}/source", "bytes": 1203948, "expiresAt": "2026-12-25T06:00:00Z" },
  { "artifactType": "render-pdf", "mimeType": "application/pdf",
    "location": "/v1/jobs/{id}/render", "bytes": 981234, "expiresAt": "2026-12-25T06:00:00Z" }
]
```

- `expiresAt` 必须是 ISO 时间、**不可为 null**：与 ADR-012 决策 4 一致（结果与原文同保留期 24 h），也与 `ResultRef.expiresAt` 的非可空 `str`（`api_models.py:31`）同形。过期后取回仍按现有码：`source_expired` 410 / `render_unavailable` 410。
- `artifactType` 枚举沿用上游 10 值的可读风格但**按 Pumice 实际产物裁剪**：`result-json | source | render-pdf | page-image`（仓内无任何 chunk 产物/端点，不得列入）；`location` 是**API 路径**（ADR-012 决策 2：不暴露存储端点/不默认预签名）。
- 页面图（`page-image`）：**默认不落盘**。前端已经用 pdf.js 渲染保留的原文（`/source` 或 `/render`），叠加 bbox 不需要服务端出图；只有「HTML-only 客户端」需要。需要时走**按需渲染** `GET /v1/jobs/{id}/pages/{page}.png`（`pypdfium2` 已在锁文件与白名单里，`config/requirements.lock.txt:46`），原文未保留时按 `/source` 的三态错误码（`source_not_retained` 404 / `source_expired` 410）。
- `JobResponse.artifacts` 为可选、缺省 `None`（老客户端不读即无影响），OpenAPI diff 判 **minor**。

### 3.6 失败分类通道（问题 ⑥）

**取 `PublicFailureInfo` 的三元组，但只取 `{category, phase, retryable}`，去掉 `message`（已有 `error.message`）与 `details`（Pumice 不放引擎原文，NFR-SEC-5/8）。** 放在 `JobResponse` 与 `ErrorResponse.error` 的**可选**字段上：

```jsonc
"failure": { "category": "policy", "phase": "execution", "retryable": false }
```

Pumice 错误码 → 分类（`[推断]`；`phase` 上游四值中 `source_enumeration` 在 Pumice 不适用——Pumice 不收 URL 输入，见 `api_models.py` `JsonParseRequest` 注释）：

| `error.code` | category | phase | retryable | 备注 |
|---|---|---|---|---|
| `encrypted` / `corrupt` / `unsupported` / `empty` | `policy` | `execution` | false | 文档自身的问题（`DOCUMENT_ERROR_CODES`） |
| `too_large` | `policy` | `admission` / `execution` | false | NFR-LIM-*；**分两路**：请求体超限在准入期拒（`api_models` 上传上限），而表格网格/ZIP/XML 预算大量在**内核解析期**抛（`plugins/common.py:75/79/115/120/123/134/148/159/208/218/255`、`pdf_inspector.py:48`、`office_xlsx.py:79/96`、`office_docx.py:124`） |
| `timeout` | `timeout` | `execution` | **true** | 同 docling：超时可重试（换预算/降载） |
| `memory_limit` | `capacity` | `execution` | true | docling `MemoryError→capacity, retryable=True` |
| `spawn_failed` | `internal` | `orchestration` | true | 进程起不来是运行环境问题 |
| `plugin_error` / `internal` | `internal` | `execution` / `orchestration` | false | 服务缺陷，重试无意义（docling 同判） |
| `job_not_found` 等接入层 `ApiError` | `policy` | `admission` | false | 走 `ErrorResponse.error.failure` |

**顺带修一个真缺口（本轮实测）**：`errors.ALL_ERROR_CODES` 不含 `memory_limit`，而 `kernel/runner.py:187-191` 在内存超限时 `raise ParseError("memory_limit", …)`——`ParseError.__init__` 先 `if code not in ALL_ERROR_CODES: raise ValueError`，于是超限被抛成 `ValueError("未知错误码 'memory_limit'")`，`worker._execute` 的通用 `except` 交给 `classify_error`，按文案匹配不到任何标记，落到 `corrupt`（422）。即**「进程被内存限额杀掉」对外报成「文档已损坏」**。修法：`errors.py` 的 `KERNEL_ERROR_CODES` 加 `memory_limit`、`PUBLIC_MESSAGES` 加固定文案、**`app._STATUS_BY_CODE` 与 `service/shared.py::_STATUS_BY_CODE` 两处**加 503/507 一档（503 vs 507 尚未裁决，见 §六），**并往 `app._DECLARED_ERROR_STATUSES`（`:88-99`）加 `"503"`（或选定码）**——`_declare_responses`（`app.py:973-1003`，补响应码的循环在 `:980-981`）只按这张固定列表补 OpenAPI 响应，不加则实际可返 503 而 OpenAPI 里没有，违反 ADR-011「OpenAPI 先行」（contract diff 会报 minor 新增响应码，需重落基线），并在 `bench/fuzz.py::EXPECTED_ERROR_CODES` 已有 `memory_limit`（L35）这一事实下对齐。
**为何长期绿**：`tests/test_limits.py:203` 断言 `"memory_limit" in message or "内存上限" in message`，而 `ParseError.__init__` 抛的是 `ValueError("未知错误码 'memory_limit'")`——文案里恰好含 `memory_limit`，断言被掩盖。修 bug 时**必须同时收紧这条断言**（断言异常是 `ParseError` 且 `code == "memory_limit"`）。这条也说明分类通道的必要性：现在这类失败**连表示都表示不出来**。

### 3.7 与 Core Schema 1.1.0 的关系（冻结面声明）

| 冻结面 | 是否改动 |
|---|---|
| `ParsedFile` / `Blocks` / `Diagnostics` / `BBox` / `schema_version` / `extra` 白名单前缀 | **零改动**（阶段耗时改走 3.3，不进结果体） |
| `JobResponse` / `ErrorResponse` / `JobList` / `HealthResponse` | **只增可选字段**：`progress`、`artifacts`、`failure`（minor） |
| 新增路径 `GET /v1/jobs/{id}/timings`（与可选 `/pages/{page}.png`） | minor（`test_adding_a_path_is_minor`） |
| `/v1/jobs/{id}/events` 事件体与 `id:` 语义 | 事件体为超集；`id:` 由 `status_seq` 变为 `event_seq`（字段名/类型不变；**需改文档口径**） |
| `config/openapi-baseline.json` | 改动后需 `pumice-contract freeze` 重新落基线（minor 放行，但基线要更新） |

### 3.8 trace 后端选型（问题 ⑦）

- Grafana `LICENSE` = **AGPL-3.0**、Tempo `LICENSE` = **AGPL-3.0**、chunkr = AGPL-3.0。`config/license-whitelist.json` 的 `default_licenses` 注释明写「AGPL-3.0、GPL 系与 OpenRAIL 系一律不在内」→ **Grafana/Tempo 不可能进默认镜像**；客户自带那是客户的事（走 OTLP，不进分发物）。
- Jaeger（Apache-2.0）与 OTel Collector（Apache-2.0）许可上可进，但 ADR-008 要求他们把离线产物打进镜像且气隙可用——运维面换功能有限。**本稿建议：默认不打包**；`PUMICE_OTLP_ENDPOINT` 不配就不导 span（`service/__main__.py` 现状 + NFR-OFF-6）。文档给一条「有 collector 的客户」路径即可。**注：该建议偏离 ADR-010 决策 6（`:61` collector 必须进离线交付物）**，需在 ADR-010 回填决策或交用户裁决（见 §六）。
- **必须先修的事实**：`config/requirements.lock.txt` 只有 `opentelemetry-api==1.46.1`，而 `pyproject` 的 `otel` extra 才带 `opentelemetry-sdk` 与 `opentelemetry-exporter-otlp-proto-grpc`——**交付镜像（只吃 lock）里 `setup_tracing` 会走 `except ImportError` 并 log「OTel 组件缺失」**。要让 NFR-OBS-5 成立，先决定 sdk/exporter 是否进 lock（进则 `config/license-whitelist.json` 补 Apache-2.0 条目）。
- **自建轻量视图**（推荐主路径）：不新增任何服务——解析界面的「过程」面板吃 SSE + `/timings`；排障走 `GET /v1/jobs/{id}/timings` 的全量 JSON；同一个 `durationMs` 既是界面数字也是 span 的 duration（一次测量两处消费，ADR-010 决策 4 的口径）。

### 3.9 OTel 最小改动面（问题 ④，对齐 NFR-OBS-1）

NFR-OBS-1 要求「每个文件一条 trace，span 覆盖 内容嗅探 → 引擎选择 → 解析各阶段 → 输出组装 → 持久化，且层级完整」。现状：`observability.py::setup_tracing` 只 `set_tracer_provider`，**全仓无 `get_tracer`/`start_as_current_span`**（grep 0 命中）→ span 一个都没建。

最小 span 树（`[推断]` + 上游先例）：

```
pumice.job.submit        （service/app.py::_submit）        attr: pumice.task.id, pumice.format, pumice.input.bytes, pumice.endpoint
└─ pumice.job.parse      （worker.py::_execute，父上下文来自 tasks 行里的 traceparent）
   ├─ pumice.kernel.parse（kernel/runner.py::parse）        attr: pumice.kernel.timeout_s, pumice.pages.requested
   │  └─ pumice.router.tier  ×N（router.py::route）        attr: pumice.engine, pumice.tier, pumice.pages.requested,
   │                                                              pumice.pages.filled, pumice.outcome, pumice.degraded
   ├─ pumice.quality.check（worker.py::_execute → check_result）attr: pumice.garble.ratio, pumice.grade, pumice.violations
   ├─ pumice.assemble     （router.py 末尾/worker 组装）     attr: pumice.blocks.final
   └─ pumice.job.persist  （worker.py::_persist）            attr: pumice.result.inline(bool), pumice.result.bytes
```

要点：
- **跨进程传播**：API 与 worker 在同一进程（`embedded_worker` 默认 true），但任务可能被租约给另一个 worker；权威载体是 **DB**（ADR-006）。因此在 `tasks` 行里加可选 `trace_parent`（W3C `traceparent` 字符串），worker 认领后 `extract` 出来当父上下文 → 与 docling-serve `rq_job_wrapper.py` 用 `extract_trace_context(job)`、chunkr 把 `trace_context` 塞队列负载是同一招。内核子进程同理：`ParseRequest` 或环境变量传 `traceparent`，或更省事——子进程的 tier span **以元组回传由宿主代发**（这样内核不需要 OTel exporter，默认零出网不变）。
- **属性命名空间** `pumice.*`，对齐 xberg 的 `xberg.*` 与 OTel semconv 的 `service.*`/`http.*`；错误时写 `otel.status_code=ERROR` + `error.type`（xberg `record_error_on_current_span` 同款）。
- `tenant_id` 不作 span/metric 标签主体（ADR-010 决策 7 只禁时序标签；span 属性可留但建议只放 `pumice.tenant.hashed`，减少审计面暴露）。
- 无端点时必须是**零开销 no-op**：用一个 `_ctx(name, **attrs)` 助手在 `endpoint is None` 时返回 `contextlib.nullcontext()`，避免为了埋点让热路径每次建 span 对象。
- 验收（NFR-OBS-1 写法）：测试装 `InMemorySpanExporter`，断言 span 名集合 ⊇ 上述 5 类且父子关系成立（span 层级完整）；`tests/test_observability_config.py` 已有「指标存在且进面板」的守卫，可扩一条「span 名常量表 → 代码里都在用」。

---

## 四、改动落点清单（具体到文件与函数）

| 文件 | 函数/位置 | 改什么 | 问题域 |
|---|---|---|---|
| `src/pumice/queue.py` | `_SCHEMA`、`_migrate`、`Task`、`DbTaskQueue`、`TaskQueue` 协议 | 加 `progress`/`event_seq`/`trace_parent` 三列 + 幂等迁移；`Task` 加字段与 `event_seq`、`status_seq` 并存；新增 `update_progress(task_id, snapshot, event_seq)`；`complete`/`fail` 写终态 `event_seq` | ①②④ |
| `src/pumice/router.py` | `RouteOutcome`、`route`、`_degraded_from`、`_event` | 加 `tiers`/`pages`/`metrics` 三个字段；在 `plugin.handler`/`_convert` 调用处包 `time.monotonic()`；记录每页 `tier/outcome/reason/counts`；守恒式计数；`degraded_reason` 枚举化（保留既有 `Diagnostics` 字段与 warnings 字符串） | ③ |
| `src/pumice/plugins/base.py` | `PageResult` | 加 `duration_ms: float \| None = None`（可选，向后兼容） | ③ |
| `src/pumice/plugins/{pdf_inspector,ocr,mineru}.py` | 逐页循环处 | 填 `duration_ms`（可分批做） | ③ |
| `src/pumice/kernel/protocol.py` | `ParseResponse` | 加 `route_meta: dict[str, Any] = field(default_factory=dict)`；`to_line` 非空才写 | ③ |
| `src/pumice/kernel/worker.py` | `main`（`route()` 调用处 L70） | 把 `tiers/pages/metrics` 放进 `ParseResponse`；可选：向 `progress.jsonl` 追加页事件 | ③ |
| `src/pumice/kernel/runner.py` | `parse`、`exchange`、`_run` | `parse`/`exchange` 接受 `on_progress` 回调；`_run` 用轮询线程读 `progress.jsonl`（替代直接 `communicate` 阻塞或并行）；把 `traceparent` 注入子进程 env | ①②④ |
| `src/pumice/worker.py` | `_execute`、`_record_metrics`、`_persist`、`_fail`、新 `_attach_progress` | 建 `pumice.job.parse`/`quality.check`/`assemble`/`persist` span；把内核遥测写进 `tasks.progress`（含 stages/tiers/pages/metrics）；逐页质量仍挂 `extra.pumice__page_quality` 不动；`_fail` 时也落一份 progress（失败任务也要能看过程） | ②③④ |
| `src/pumice/quality.py` | 新 `classify_failure(code) -> {category, phase, retryable}` | 由错误码派生三元组，HTTP 与 MCP 共用一份（ADR-010 决策 4「一套判定两处使用」） | ⑥ |
| `src/pumice/errors.py` | `KERNEL_ERROR_CODES`、`PUBLIC_MESSAGES` | 补 `memory_limit` 与固定文案（**修 bug**） | ⑥ |
| `src/pumice/api_models.py` | `JobResponse`、`ErrorInfo`、新 `FailureInfo`/`JobProgress`/`JobTimings`/`ArtifactRef` | 加可选 `progress`/`artifacts`/`failure`；新增 `/timings` 响应模型；`JobEvent` 注释更新（`seq` 口径） | ①②⑤⑥ |
| `src/pumice/service/app.py` | `_event_stream`、新增 `get_timings`、`_submit`、`_owned_job` 不变；`_STATUS_BY_CODE`、`_DECLARED_ERROR_STATUSES` | 事件流按 `event_seq` 推送，从 `progress` 快照差集生成 `stage`/`page` 事件（事件体带 `status`）；新增 `GET /v1/jobs/{id}/timings`；`_submit` 建 `pumice.job.submit` span 并写 `trace_parent`；`_DECLARED_ERROR_STATUSES` 补新状态码（503/507） | ①②④⑤⑥ |
| **`src/pumice/service/shared.py`** | **`event_stream`（:155-198）、`job_body`（:74-98）、`_STATUS_BY_CODE`（:44-54）** | **与 `app.py` 同构改动（**P0**）**：UI 的唯一事件流就是这里的 `event_stream`（`ui_api.py:288` 调用），响应体是 `job_body`（`ui_api.py:150/213/223`），`progress` 可选字段与 `memory_limit` 状态码必须同步，否则前端看不到逐页事件、`/ui/api/*` 与 `/v1/*` 形状/状态码分叉 | ①②⑥ |
| **`src/pumice/service/ui_api.py`** | `get_events`（:288）、`_owned_ui_job` | 不新增逻辑，只确认透传 `event_stream` / `job_body` 的新字段与新状态码（依赖 `shared.py` 改动） | ①②⑥ |
| `src/pumice/observability.py` | 新 `tracer(name)`、`span(name, **attrs)`、`record_error(span, code)` | 端点为空返回 no-op；`setup_tracing` 保持「不配不出网」 | ④ |
| `src/pumice/mcp_server.py` | `_body`、新增 `get_timings` 工具 | 透传 `progress`/`failure`；加一个 `get_timings`（MCP 与 HTTP 共用结构，ADR-013 单一契约） | ②⑥ |
| `src/pumice/contract.py` 基线 | 重新 `freeze` | 加 `/timings` 与三个可选字段后必须重落 `config/openapi-baseline.json`，否则 `check` 会在 CI 报 minor（不拦但要更新） | ⑤⑥ |
| `frontend/src/{api.ts,sse.ts}` + 组件 | `JobEvent`、`subscribeToJob`、新过程面板 | 事件类型扩展（读 `event.page/stage`）；`/timings` 面板（阶段条 + 逐页甘特/热力）；**前端不消费 `failure` 也能跑**，可选显示 | ①② |
| `config/requirements.lock.txt` + `config/license-whitelist.json` | 包清单 | 决定 OTel sdk/exporter 是否进交付镜像（否则 NFR-OBS-5 静态不成立）——**需用户裁决**（§六） | ④⑦ |
| 文档 | `ADR-006`（进度快照与事件序号）、`ADR-010`（span 清单）、`ADR-011`（新端点与可选字段）、`ADR-012`（`artifacts`）、UG-17 事件名 | 四处口径同步；不改 Core Schema | 全部 |

---

## 五、落地动作（按投入产出排序）

1. **修 3 个让需求「说了做不到」的既成事实（最小 diff，先于新功能）**：① `errors.py` 补 `memory_limit`（现在超限被报成 `corrupt`）；② `requirements.lock.txt` 与白名单决定 OTel sdk/exporter 是否进镜像（否则 NFR-OBS-5 永远不成立）；③ `observability.py` 加 `span()` 助手并在 `worker._execute`/`_persist`/`service._submit` 埋 4 个 span（NFR-OBS-1 有第一版证据）。改动量 ≈ 60 行 + 2 个测试，收益：一条 P0 验收从「不满足」变「可断言」。
2. **`RouteOutcome` 加 `tiers/pages/metrics` 并随 `ParseResponse` 回传（终态快照）**：零 live 通道、零 DB 改列，先让 `/v1/jobs/{id}` 与界面上能显示「每档产出 + 为何降级 + 守恒式」。守恒式写成测试（`blocksProducedTotal − blocksDroppedDuplicatePage − blocksDroppedByConverter + blocksFallback == blocksFinal`，见 §3.4；仅单档无转换器时才能用简式）。改动量 ≈ 150 行。
3. **`tasks.progress` + `event_seq` + `GET /v1/jobs/{id}/timings` + SSE 页事件**：解决 ① ②。`event_seq` 规则保证无页事件时序号仍为 1/2/3；`fallback: true` 替代 0/0（RAGFlow 先例）；任务行保留，结果过期后仍可看过程。改动量 ≈ 250 行 + 契约重冻结。
4. **运行中逐页事件（`progress.jsonl` + runner 轮询回调）**：把终态快照升级为「看着它跑」。放在 2/3 之后：先有数据结构再要实时性，避免协议与字段同时变。附带把 `PageResult.duration_ms` 在 pdf-inspector/OCR 填上（逐页耗时）。
5. **`failure{category,phase,retryable}` + `artifacts` 列表（可选字段）**：低风险收尾；`failure` 同时进 `ErrorResponse.error` 与 MCP。页面图按需渲染端点按真实需求再开（前端已用 pdf.js，不是必需）。

---

## 六、未核项、矛盾与残留风险

- **否定性结论的边界**：GitHub 代码搜索中途限流（403），「没有开源解析服务用 SSE 推解析进度」是在已读的 9 个项目（docling-serve/docling-jobkit/MinerU/RAGFlow/chunkr/olmOCR/liteparse/xberg/marker）范围内成立，不是全网枚举。若后续发现同类服务有 SSE 先例，值得回填本节。
- **与 research/12 的两处出入（以源码为准）**：① §4.4「上游没有页级进度」——准确说法是「**HTTP 面**没有；`docling/datamodel/progress.py` 的库里已有 `PageCompletedProgress` 且 `DocumentConverter` 收 `progress_callback`，只是 `docling-jobkit` 没把它接出来」（grep `progress_callback` 在 jobkit 全仓 0 命中）；② §七把 marker 记成「整体 GPL-3.0」，源 LICENSE/pyproject/README 均为 Apache-2.0（权重 OpenRAIL-M）。两处都不改变「不抄 Marker 代码」的结论。
- **`event_seq` 的语义变化是真口径变更**：`seq` 字段名与整数类型不变、老客户端不受影响，但「同一任务同一状态总是同一个 id」这句话将不再成立（状态翻转后可能有多个页事件 id）。`tests/test_sse_events.py` 只断言 `status_seq` 属性（保留不变），不会误报；**需要人工确认**的是没有外部文档把 `id` 写成「状态序号」而客户代码依赖。仓内至少 5 处按旧口径写，改时需同步：`frontend/src/sse.ts:9-10`、`src/pumice/ui/index.html:300-301`（回退页注释）、`src/pumice/api_models.py:59-62`（`JobEvent` docstring，会进 OpenAPI description）、`src/pumice/queue.py:122-138`（`Task.status_seq` docstring）、`docs/plans/capability-upgrade-tasks.md` UG-17（§17.2）。
- **SQLite 写放大**：`progress` JSON 每完成一页重写一次，2000 页（NFR-LIM-2 上限）会写 2000 次整块 JSON。缓解：按页完成里程碑节流（如每 1 页或 ≥0.2 s 取先到者），或改子表 `task_pages`。**本稿按 JSON 列给最小实现，节流阈值待压测标定**（与 ADR-010「需要后续处理」同型的待标定项）。
- **SSE 事件频率**：每页一个事件在最坏情形下 2000 个事件，`_event_stream` 的 0.2 s 轮询会把同一批页事件一次推完（差集），不会爆单次写；但单条连接的内存/背压未做（`EventSourceResponse` 无内置队列上限）。属于既有 SSE 的遗留风险，不在本次契约范围。
- **逐页耗时的真实性**：`PageResult.duration_ms` 由插件填，是「插件自报」而非内核计时；不同插件精度不一致（MinerU 是文档级返回、无法拆到页）。界面必须能显示 `null`（不编 0）。
- **OTel 依赖**：`opentelemetry-api` 已在 lock，但 sdk/exporter 只在 `pyproject` extra——**当前交付镜像装上后 span 一个都导不出去**。是否把 sdk/exporter 进 lock 要过 ADR-008（离线产物体积、气隙）与 ADR-009（白名单登记），本稿不替它决定（**需用户裁决**）。
- **collector 是否进离线交付物：与 ADR-010 决策 6 冲突**：`docs/adr/ADR-010:61` 明文写「collector 本身必须进 ADR-008 的离线交付物」；而 §3.8 的建议是「默认不打包 collector」。**这是对现行 ADR 的偏离**，需在 ADR-010 回填决策或交用户裁决（**需用户裁决**），本稿不预设结论。
- **`/v1/capabilities`**：research/12 §6.4 建议 Pumice 补一个带 `features.sse: bool` 的自省端点；本轮未在 Pumice 找到对应物（`/v1/ready` 只报引擎）。可作为 ⑤ 之后的顺手项，不在本稿契约草案内。

### 待用户裁决的 5 件事项（本稿不预设结论）

| # | 事项 | 现象/依据 | 不裁定的代价 |
|---|---|---|---|
| 1 | **OTel sdk/exporter 是否进 `requirements.lock.txt` 与交付镜像** | lock 只有 `opentelemetry-api==1.46.1`（`:19`），sdk/exporter 只在 `pyproject` extra | NFR-OBS-5「起 collector 断言收到 span」静态不成立 |
| 2 | **pdf.js 资源 vs 1 MB 预算（research/14）** | 全量补齐 +2.04 MB gz，与 gzip 1 MB 预算互斥 | CJK 非嵌入字体/JPX/JBIG2 扫描件渲染空白 |
| 3 | **OTel Collector 是否进离线交付物** | 本稿 §3.8 建议默认不打包 vs `ADR-010:61` 决策 6 要求必须进 | 与现行 ADR 直接冲突 |
| 4 | **SSE 事件 `id:` 语义从「状态序号」改「任务事件序号」是否对客户可见地放开** | §3.2 的方案；仓内 5 处文档/注释按旧口径写（见 §六第 3 条） | 口径不明会造成实现与文档矛盾 |
| 5 | **`memory_limit` 的 HTTP 码：503 还是 507** | 任何 ADR 未固定；选定后要同时改 `app.py` 与 `shared.py` 两份 `_STATUS_BY_CODE` + `_DECLARED_ERROR_STATUSES` | 错误分类与 OpenAPI 响应不一致 |
