"""Worker：认领任务 → 调内核 → 回写终态（ADR-006）。

认领用 DB 租约原语，任务状态跨进程共享。出口四件套的判定结果同时喂给
指标，判定逻辑与指标口径只有一份实现（ADR-010 决策 4）。

出口四件套的处置（NFR-AVL-7）：
- 空内容 → 判失败，错误码 `empty`（NFR-AVL-5）
- 乱码率超限 / 被截断 / 耗时超预算 → 判降级，带 warning 交还调用方

降级不等于失败：内容仍有价值，但客户端必须能看出它不可全信。
"""

from __future__ import annotations

import logging
import shutil
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any
from urllib.parse import quote

from pumice.circuit import CLOSED, HALF_OPEN, OPEN, CircuitBreaker
from pumice.errors import ParseError, public_message
from pumice.kernel.runner import Kernel
from pumice.observability import (
    engine_circuit_state,
    engine_decision_total,
    parse_degraded_ratio,
    parse_duration_seconds,
    parse_empty_ratio,
    parse_error_total,
    page_continuity_break_total,
    span,
    task_wait_seconds,
    tasks_total,
    text_cjk_garble_ratio,
    truncated_total,
)
from pumice.plugins.base import EngineContext
from pumice.quality import (
    DEFAULT_TIME_BUDGET_S,
    QualityReport,
    check_result,
    classify_error,
)
from pumice.queue import Task, TaskQueue
from pumice.schema import ParsedFile
from pumice.storage import ObjectStore, render_key, source_key

logger = logging.getLogger("pumice.worker")

# 能被 LibreOffice 渲染成 PDF 的格式——只有这些格式需要「渲染视图」
# （PDF 本身就能在前端渲染，不需要再转一遍）。
_RENDERABLE_FORMATS = frozenset(
    {"doc", "docx", "rtf", "odt", "ods", "odp", "epub", "xlsx", "pptx"}
)

RESULT_RETENTION_S = 86400

# 熔断状态映射到指标值：0=closed 1=half_open 2=open
_CIRCUIT_STATE_VALUE = {CLOSED: 0.0, HALF_OPEN: 1.0, OPEN: 2.0}

# 原始异常文本只进服务端日志，且截断——里面可能带文档片段
DETAIL_MAX = 500


class Worker:
    def __init__(
        self,
        queue: TaskQueue,
        kernel: Kernel,
        store: ObjectStore,
        *,
        worker_id: str | None = None,
        poll_interval_s: float = 0.2,
        inline_max_bytes: int = 1 << 20,
        garble_ceiling: float = 0.02,
        time_budget_s: float = DEFAULT_TIME_BUDGET_S,
        concurrency: int = 2,
        breaker: CircuitBreaker | None = None,
    ) -> None:
        self.queue = queue
        self.kernel = kernel
        self.store = store
        self.worker_id = worker_id or f"worker-{uuid.uuid4().hex[:8]}"
        self.poll_interval_s = poll_interval_s
        self.inline_max_bytes = inline_max_bytes
        self.garble_ceiling = garble_ceiling
        self.time_budget_s = time_budget_s
        self.concurrency = max(1, concurrency)
        self.breaker = breaker or CircuitBreaker()
        self._total = 0
        self._empty = 0
        self._degraded = 0
        self._lock = threading.Lock()
        self._stop = False

    def run_once(self) -> int:
        """认领一批任务并执行完，返回本次处理条数。"""
        leased = self.queue.lease(self.worker_id, self.concurrency)
        if not leased:
            return 0
        if len(leased) == 1:
            self._execute(leased[0])
        else:
            with ThreadPoolExecutor(max_workers=len(leased)) as pool:
                list(pool.map(self._execute, leased))
        return len(leased)

    def run_forever(self) -> None:
        logger.info("worker.started", extra={"worker_id": self.worker_id})
        while not self._stop:
            try:
                done = self.run_once()
            except Exception:  # worker 循环不能因单次异常退出
                logger.exception("worker.loop_error")
                done = 0
            if not done:
                time.sleep(self.poll_interval_s)
        logger.info("worker.stopped", extra={"worker_id": self.worker_id})

    def stop(self) -> None:
        self._stop = True

    def _execute(self, task: Task) -> None:
        with span(
            "pumice.job.parse",
            **{
                "pumice.task.id": task.task_id,
                "pumice.format": task.format,
                "pumice.input.bytes": task.input_bytes,
            },
        ):
            self._execute_inner(task)

    def _execute_inner(self, task: Task) -> None:
        if not task.tenant_id:
            # 队列消息缺租户即拒（ADR-007 验收 3）
            logger.error("worker.missing_tenant", extra={"task_id": task.task_id})
            self.queue.fail(task.task_id, "internal", "任务缺少租户归属，拒绝执行")
            return

        started = time.monotonic()
        skip = self.breaker.skip_list(task.format)
        parse_started = time.monotonic()
        # 边跑边写：内核在逐页落地时发事件，这里收到就聚合进 `tasks.progress`，
        # SSE 靠 event_seq 递增把它们推给界面。聚合器自己管并发——worker 用
        # 线程池并发跑任务，但每个任务一个聚合器，不共享。
        live = _LiveProgress(self, task, started, parse_started)
        try:
            result, events, route_meta = self.kernel.parse_with_meta(
                task.format,
                task.plugin,
                task.input_path,
                options=dict(task.options),
                skip_engines=skip,
                progress=live.sink,
            )
        except ParseError as exc:
            # 内核已把引擎异常收敛成稳定错误码，这里直接沿用
            self._feed_breaker(task, getattr(exc, "engine_events", []))
            live.finish(state="failed")
            self._fail(task, exc.code, f"{type(exc).__name__}: {exc}", started)
            return
        except Exception as exc:  # noqa: BLE001 - 引擎不可信，异常必须收敛成协议内错误码
            live.finish(state="failed")
            self._fail(task, classify_error(exc), f"{type(exc).__name__}: {exc}", started)
            return

        self._feed_breaker(task, events)
        duration = time.monotonic() - started
        parse_duration = time.monotonic() - parse_started
        read_duration = max(0.0, parse_started - started)
        report = check_result(result, duration, self.time_budget_s, self.garble_ceiling)
        if "empty_content" in report.violations:
            live.finish(state="failed")
            self._fail(task, "empty", "解析成功但内容为空", started)
            return

        warnings = list(result.diagnostics.warnings)
        if not report.ok:
            warnings.extend(report.violations)
            result.diagnostics.degraded = True
            result.diagnostics.degraded_reason = ",".join(report.violations)
        result.diagnostics.warnings = warnings
        if result.diagnostics.truncated and not result.diagnostics.truncate_reasons:
            result.diagnostics.truncate_reasons = ["unknown"]

        _attach_page_quality(result, report)

        self._record_metrics(task, result, report, duration)
        # 终态快照仍走 `_record_progress`——它带 route_meta 的完整 metrics
        # （含 blocksFinal / tablesFinal / 守恒式），live 聚合器只有页级计数。
        # live 已经把 parse 段标成 finished，这里再写一遍不会回退状态：
        # `update_progress` 的 stages 按段名合并，同名段后者覆盖前者。
        live.finish(state="succeeded")
        self._record_progress(
            task,
            route_meta,
            duration,
            report,
            read_duration=read_duration,
            parse_duration=parse_duration,
        )
        persist_started = time.monotonic()
        self._persist(task, result, warnings, persist_started)

    def _record_progress(
        self,
        task: Task,
        route_meta: dict[str, object],
        duration_s: float,
        report: object,
        *,
        read_duration: float = 0.0,
        parse_duration: float = 0.0,
    ) -> None:
        """把路由遥测写进 `tasks.progress` 并推进 `event_seq`（research/15 §3.3）。

        遥测进独立的进度列而不进结果体：耗时写进 `ParsedFile` 会破坏
        NFR-OFF-3 的可复现性口径。

        `stages` 分 read / parse / persist 三段：单给一段总耗时，UI 只能画
        一根柱，看不出「是引擎慢还是落盘（保留原文 + soffice 渲染视图）慢」。
        persist 段要等 `_persist` 跑完才有数，由 `_record_persist_stage` 补写。
        """
        metrics = dict(route_meta.get("metrics") or {})  # type: ignore[arg-type]
        metrics["durationMs"] = round(duration_s * 1000, 1)
        snapshot: dict[str, object] = {
            "stages": [
                {
                    "name": "read",
                    "state": "finished",
                    "durationMs": round(read_duration * 1000, 1),
                },
                {
                    "name": "parse",
                    "state": "finished",
                    "durationMs": round(parse_duration * 1000, 1),
                    "pagesDone": metrics.get("pagesFilled"),
                    "pagesTotal": metrics.get("pagesKnown"),
                },
            ],
            "tiers": list(route_meta.get("tiers") or []),  # type: ignore[arg-type]
            "pages": list(route_meta.get("pages") or []),  # type: ignore[arg-type]
            "metrics": metrics,
            "fallback": False,
        }
        self._write_progress(task, snapshot)

    def _record_persist_stage(self, task: Task, persist_started: float) -> None:
        """补写 persist 段耗时（含保留原文与渲染视图）。"""
        persist_duration = time.monotonic() - persist_started
        self._write_progress(
            task,
            {
                "stages": [
                    {
                        "name": "persist",
                        "state": "finished",
                        "durationMs": round(persist_duration * 1000, 1),
                    }
                ]
            },
        )

    def _write_progress(self, task: Task, snapshot: dict[str, object]) -> None:
        update = getattr(self.queue, "update_progress", None)
        if update is None:
            return
        try:
            update(task.task_id, snapshot)
        except Exception:  # 遥测写入失败不能把已成功的解析拖下水
            logger.exception("worker.progress_write_failed", extra={"task_id": task.task_id})

    def _feed_breaker(self, task: Task, events: list[dict[str, str]]) -> None:
        """把内核回报的逐引擎成败喂进熔断器（熔断维度 = 引擎 × 格式）。"""
        for event in events:
            plugin = event.get("plugin", "")
            if not plugin:
                continue
            self.breaker.record(plugin, task.format, event.get("outcome", ""))
            engine_circuit_state.labels(engine=plugin, format=task.format).set(
                _CIRCUIT_STATE_VALUE[self.breaker.state(plugin, task.format)]
            )

    def _fail(self, task: Task, code: str, detail: str, started: float) -> None:
        """对外只给稳定错误码与固定文案；`detail` 只进服务端日志。"""
        duration = time.monotonic() - started
        engine = task.plugin or "auto"
        parse_error_total.labels(format=task.format, error_class=code).inc()
        tasks_total.labels(status="failed").inc()
        parse_duration_seconds.labels(
            format=task.format, engine=engine, degraded="false"
        ).observe(duration)
        with self._lock:
            self._total += 1
            if code == "empty":
                self._empty += 1
            self._publish_ratios(task, engine)
        logger.warning(
            "parse.failed",
            extra={
                "task_id": task.task_id,
                "tenant_id": task.tenant_id,
                "format": task.format,
                "engine": engine,
                "error_code": code,
                "error_detail": detail[:DETAIL_MAX],
                "duration": round(duration, 3),
            },
        )
        self._cleanup(task)
        self.queue.fail(task.task_id, code, public_message(code))

    def _persist(
        self,
        task: Task,
        result: ParsedFile,
        warnings: list[str],
        persist_started: float | None = None,
    ) -> None:
        with span(
            "pumice.job.persist",
            **{
                "pumice.task.id": task.task_id,
                "pumice.result.blocks": len(result.content),
            },
        ):
            self._persist_inner(task, result, warnings, persist_started)

    def _persist_inner(
        self,
        task: Task,
        result: ParsedFile,
        warnings: list[str],
        persist_started: float | None = None,
    ) -> None:
        payload = result.model_dump_json().encode("utf-8")
        result_inline: str | None = None
        result_ref: dict[str, object] | None = None
        if len(payload) > self.inline_max_bytes:
            key = f"results/{quote(task.tenant_id, safe='')}/{task.task_id}.json"
            self.store.put(key, payload)
            result_ref = {
                "location": f"/v1/jobs/{task.task_id}/result",
                "bytes": len(payload),
                "expiresAt": _iso(time.time() + RESULT_RETENTION_S),
            }
        else:
            result_inline = payload.decode("utf-8")

        # 保留原文/渲染视图必须在状态翻成 succeeded 之前落盘——客户端
        # 一看到 succeeded 就会去取 /source 与 /render。先翻状态再继续
        # 写，取回会撞上竞态窗口（soffice 渲染要好几秒），拿到不该有的
        # 404/410。
        self._cleanup(task)

        # 阶段耗时必须在翻状态之前写：一翻 succeeded，SSE 就收流了，之后再写
        # 的 persist 段客户端永远看不到。
        if persist_started is not None:
            self._record_persist_stage(task, persist_started)

        self.queue.complete(
            task.task_id,
            result_inline=result_inline,
            result_ref=result_ref,
            warnings=warnings,
        )
        tasks_total.labels(status="succeeded").inc()
        logger.info(
            "parse.succeeded",
            extra={
                "task_id": task.task_id,
                "tenant_id": task.tenant_id,
                "format": task.format,
                "engine": _engine_label(task, result),
                "warnings": warnings,
                "request_id": task.request_id,
            },
        )

    def _record_metrics(
        self, task: Task, result: ParsedFile, report: QualityReport, duration: float
    ) -> None:
        degraded = "true" if result.diagnostics.degraded else "false"
        engine = _engine_label(task, result)
        parse_duration_seconds.labels(
            format=task.format, engine=engine, degraded=degraded
        ).observe(duration)
        text_cjk_garble_ratio.labels(
            format=task.format, engine=engine, page_class="document"
        ).set(report.garble_ratio)
        self._record_decisions(task, result)
        if result.diagnostics.truncated:
            truncated_total.labels(
                format=task.format,
                limit_id=result.diagnostics.truncate_reasons[0],
            ).inc()
        for break_type in report.continuity_breaks:
            page_continuity_break_total.labels(
                break_type=break_type, format=task.format
            ).inc()
        with self._lock:
            self._total += 1
            if result.diagnostics.degraded:
                self._degraded += 1
            self._publish_ratios(task, engine)
        if task.started_at and task.created_at:
            task_wait_seconds.observe(max(0.0, task.started_at - task.created_at))

    def _record_decisions(self, task: Task, result: ParsedFile) -> None:
        """预路由决策进指标（ADR-017 / NFR-OBS-4）。

        只读结果里已经确定的决策记录（`engine__decision`，确定性、无耗时）
        与实际选中的引擎（`engine__pages`），不把选择逻辑复制到宿主。
        """
        extra = result.extra or {}
        decision = extra.get("engine__decision")
        if not isinstance(decision, dict):
            return
        pages = decision.get("pages")
        if not isinstance(pages, list):
            return
        chosen = extra.get("engine__pages")
        chosen_map = chosen if isinstance(chosen, dict) else {}
        for item in pages:
            if not isinstance(item, dict):
                continue
            page = item.get("page")
            engine = chosen_map.get(str(page)) if page is not None else None
            if not isinstance(engine, str) or not engine:
                # 未落地的页没有「选中引擎」，不虚报引擎维度。
                continue
            reason = str(item.get("reason") or "tier_default")
            if reason.startswith("policy:"):
                # policy:<version>:<rule> → 只留规则名，版本不膨胀标签
                parts = reason.split(":", 2)
                reason = parts[2] if len(parts) == 3 else reason
            if engine:
                engine_decision_total.labels(
                    format=task.format, engine=engine, reason=reason
                ).inc()

    def _publish_ratios(self, task: Task, engine: str) -> None:
        parse_empty_ratio.labels(format=task.format, engine=engine).set(
            self._empty / self._total
        )
        parse_degraded_ratio.labels(
            format=task.format,
            engine=engine,
            reason="any",
        ).set(self._degraded / self._total)

    def _cleanup(self, task: Task) -> None:
        """清掉工作目录里的临时文件。

        原文默认不留存——它是客户最敏感的数据，解析完就该删（ADR-012
        决策 3）。只有请求方显式要 `retainSource` 时，才在删之前把它
        落到对象存储的 `inputs/` 前缀，由回收器按保留期清理。
        """
        if task.retain_source:
            self._retain_source(task)
        shutil.rmtree(Path(task.input_path).parent, ignore_errors=True)

    def _retain_source(self, task: Task) -> None:
        """把原始文档存进对象存储。

        失败不阻断任务——保留原文是附加能力，不是解析的前置条件。存
        不进去就当没保留过，不该让已经解析成功的结果变成失败。
        """
        try:
            data = Path(task.input_path).read_bytes()
        except OSError:
            logger.warning(
                "source.retain_failed",
                extra={"task_id": task.task_id, "reason": "unreadable"},
            )
            return
        try:
            self.store.put(source_key(task.tenant_id, task.task_id), data)
        except OSError:
            logger.warning(
                "source.retain_failed",
                extra={"task_id": task.task_id, "reason": "store_unavailable"},
            )
            return
        self._retain_render_view(task, data)
        logger.info(
            "source.retained",
            extra={
                "task_id": task.task_id,
                "tenant_id": task.tenant_id,
                "bytes": len(data),
            },
        )

    def _retain_render_view(self, task: Task, data: bytes) -> None:
        """把原文渲染成 PDF 存进对象存储，作为「原文对照」的视图。

        Office 文档没有固定页面——docx/xlsx/pptx 的坐标只在渲染后才有
        意义（Docling 维护者的说法：页码与 bbox 是渲染的产物，文件本身
        不记录）。前端用 pdf.js 渲染原文做坐标叠加，Office 文件 pdf.js
        打不开，所以要服务端给一份渲染 PDF。

        失败不阻断——渲染视图只是「看得见对照」的附加能力，缺了只是
        前端退回到纯文本列表。
        """
        if task.format not in _RENDERABLE_FORMATS:
            return
        try:
            from pumice.plugins.soffice import convert_to_pdf

            pdf = convert_to_pdf(
                data, EngineContext(format=task.format, options={})
            )
        except Exception as exc:  # noqa: BLE001 — 附加能力，失败只记日志
            logger.info(
                "render_view.skipped",
                extra={"task_id": task.task_id, "reason": type(exc).__name__},
            )
            return
        try:
            self.store.put(render_key(task.tenant_id, task.task_id), pdf)
        except OSError:
            logger.info(
                "render_view.skipped",
                extra={"task_id": task.task_id, "reason": "store_unavailable"},
            )
            return
        logger.info(
            "render_view.retained",
            extra={"task_id": task.task_id, "bytes": len(pdf)},
        )


def _engine_label(task: Task, result: ParsedFile) -> str:
    """指标里的引擎维度：路由后的主引擎，客户端指定引擎优先。"""
    primary = result.extra.get("engine__primary") if result.extra else ""
    if isinstance(primary, str) and primary:
        return primary
    return task.plugin or "auto"


def _attach_page_quality(result: ParsedFile, report: QualityReport) -> None:
    """把逐页结构健康度挂到 `extra` 的受控命名空间。

    放在 `extra` 而不是 `Diagnostics`：ADR-003 冻结了 `Diagnostics` 的字段
    面（降级/截断/告警/空结果），逐页质量是新增维度，走 `pumice__` 前缀
    的扩展位。

    对外只给四档等级与原始分数——客户界面按 Docling 的用词纪律显示等级
    （分数会随算法演进变化，不适合当契约）。
    """
    if not report.pages:
        return
    result.extra["pumice__page_quality"] = {
        "grade": report.grade,
        "pages": [
            {
                "page": page.page_number,
                "grade": page.grade,
                "garbleRatio": round(page.garble_ratio, 6),
                "breaks": list(page.breaks),
            }
            for page in report.pages
        ],
    }


def _iso(timestamp: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(timestamp))


class _LiveProgress:
    """把内核的逐页事件聚合成 `tasks.progress` 快照，边跑边写。

    ## 为什么需要它

    改动前 `tasks.progress` 只在解析**返回后**写一次（`_record_progress`），
    失败时根本不写（`_fail` 只写指标与日志）。结果：

    - 解析过程中界面拿不到任何进度——「看着解析跑」无从谈起；
    - 任务失败时 `progress` 是空的，而失败恰恰是操作员最需要看过程的时刻
      （跑到第几页、哪一档炸的）。

    ## 线程模型

    `sink` 在内核 stderr 的读取线程里被调（`kernel/runner.py::_pump`），
    **不是** worker 的主线程。所以聚合器自己持锁——两个线程会同时碰它：
    读线程发事件，主线程在 `finish()` 里收尾。

    ## 节流

    2000 页的文档会产生 2000+ 条事件，逐条写 DB 就是 2000 次 UPDATE + 每次
    一个 SSE 事件，界面反而被淹没。所以：

    - `page` 事件**攒批**：最多攒 `PAGE_BATCH` 条或隔 `FLUSH_INTERVAL_S` 才写一次；
    - `tier` 的 `end` 事件**立即写**——档位切换是界面最想立刻看到的节点。

    写失败不抛：遥测不能拖垮解析（与 `_write_progress` 同一口径）。
    """

    #: 攒够这么多页就写一次。
    PAGE_BATCH = 24
    #: 或者隔这么久写一次（秒）——解析很慢时也要有动静。
    FLUSH_INTERVAL_S = 0.5

    def __init__(
        self,
        worker: Worker,
        task: Task,
        started: float,
        parse_started: float,
    ) -> None:
        self._worker = worker
        self._task = task
        self._started = started
        self._parse_started = parse_started
        self._lock = threading.Lock()
        self._pages: dict[int, dict[str, Any]] = {}
        self._tiers: dict[tuple[int, str], dict[str, Any]] = {}
        self._pages_known: int | None = None
        self._pending_pages = 0
        self._last_flush = time.monotonic()
        self._seen = 0
        self._finished = False

    def sink(self, event: Any) -> None:
        """内核事件回调。签名见 `kernel/progress.py::ProgressSink`。"""
        kind = getattr(event, "kind", "")
        fields = dict(getattr(event, "fields", {}) or {})
        if kind == "page":
            self._on_page(fields)
        elif kind == "tier":
            self._on_tier(fields)

    def _on_page(self, fields: dict[str, Any]) -> None:
        page = fields.get("page")
        if not isinstance(page, int):
            return
        with self._lock:
            self._seen += 1
            known = fields.get("pagesKnown")
            if isinstance(known, int):
                self._pages_known = max(self._pages_known or 0, known)
            entry = {k: v for k, v in fields.items() if k != "pagesKnown"}
            # 同一页可能被多档碰过（先升档后补上）：后到的覆盖先到的，
            # 终态以最终产出的那一档为准。
            self._pages[page] = entry
            self._pending_pages += 1
            due = (
                self._pending_pages >= self.PAGE_BATCH
                or (time.monotonic() - self._last_flush) >= self.FLUSH_INTERVAL_S
            )
        if due:
            self.flush()

    def _on_tier(self, fields: dict[str, Any]) -> None:
        tier = fields.get("tier")
        engine = fields.get("engine")
        phase = fields.get("phase", "")
        if not isinstance(tier, int) or not isinstance(engine, str):
            return
        with self._lock:
            key = (tier, engine)
            current = self._tiers.get(key)
            if phase == "start":
                # start 只带 tier/engine/pagesRequested；不要用它覆盖 end 的结果。
                if current is None:
                    self._tiers[key] = {
                        "tier": tier,
                        "engine": engine,
                        "outcome": "running",
                        "pagesRequested": fields.get("pagesRequested"),
                    }
            else:
                self._tiers[key] = {k: v for k, v in fields.items() if k != "phase"}
        # 档位切换立刻写——这是界面最想马上看到的节点。
        self.flush()

    def flush(self) -> None:
        """把当前聚合状态写进 `tasks.progress`。"""
        with self._lock:
            if self._finished:
                return
            pages = [self._pages[key] for key in sorted(self._pages)]
            tiers = [self._tiers[key] for key in sorted(self._tiers)]
            known = self._pages_known
            filled = sum(1 for page in pages if page.get("outcome") == "filled")
            self._pending_pages = 0
            self._last_flush = time.monotonic()

        now = time.monotonic()
        snapshot: dict[str, Any] = {
            "stages": [
                {
                    "name": "read",
                    "state": "finished",
                    "durationMs": round(
                        max(0.0, self._parse_started - self._started) * 1000, 1
                    ),
                },
                {
                    "name": "parse",
                    "state": "running",
                    "durationMs": round((now - self._parse_started) * 1000, 1),
                    "pagesDone": filled,
                    "pagesTotal": known if known is not None else len(pages),
                },
            ],
            "tiers": tiers,
            "pages": pages,
            "metrics": {
                "pagesKnown": known if known is not None else len(pages),
                "pagesFilled": filled,
            },
            "fallback": False,
        }
        self._worker._write_progress(self._task, snapshot)

    def finish(self, *, state: str) -> None:
        """收尾：把 parse 段标成终态再写一次。

        **失败路径也必须走这里**——否则失败任务的 `progress` 里 parse 段永远
        停在 `running`，界面显示「还在跑」，而任务已经是 failed。
        """
        with self._lock:
            if self._finished:
                return
            self._finished = True
            pages = [self._pages[key] for key in sorted(self._pages)]
            tiers = [self._tiers[key] for key in sorted(self._tiers)]
            known = self._pages_known
            filled = sum(1 for page in pages if page.get("outcome") == "filled")

        now = time.monotonic()
        self._worker._write_progress(
            self._task,
            {
                "stages": [
                    {
                        "name": "parse",
                        "state": "finished" if state == "succeeded" else "failed",
                        "durationMs": round((now - self._parse_started) * 1000, 1),
                        "pagesDone": filled,
                        "pagesTotal": known if known is not None else len(pages),
                    }
                ],
                "tiers": tiers,
                "pages": pages,
                "metrics": {
                    "pagesKnown": known if known is not None else len(pages),
                    "pagesFilled": filled,
                },
            },
        )
