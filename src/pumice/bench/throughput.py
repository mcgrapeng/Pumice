"""并发吞吐台架（NFR-PERF-6）。

NFR 原文：吞吐（文本层 PDF，8 worker）≥ 50 页/s。

这是**服务层**的端到端吞吐，不是内核函数的跑分：
- 真起 uvicorn，`PUMICE_WORKER_CONCURRENCY=8`；
- 并发提交 N 份 10 页文本层 PDF（对齐 NFR 的场景描述）；
- 每个请求同步等结果，所以客户端的并发数就是真实的服务端并发。

量的是**页/s**（页数 ÷ 墙钟），不是请求/s —— NFR 的口径是页。
文档固定 10 页，这样页数就是请求数 × 10，报告里两个口径都能给。

与 `perf.py` 的分工：perf.py 量**单份文档**的延迟分布（P50/P95/P99），
本台架量**并发下的总吞吐**。两者回答不同问题，不能互相替代。
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

#: NFR-PERF-6 的场景：8 worker 并发，文本层 PDF，每份 10 页。
DEFAULT_WORKERS = 8
DEFAULT_PDF_PAGES = 10
DEFAULT_DOCUMENTS = 40
DEFAULT_CLIENT_CONCURRENCY = 16

#: 页吞吐门槛（NFR-PERF-6：≥ 50 页/s）。
THROUGHPUT_FLOOR_PAGES_PER_S = 50.0


@dataclass
class ThroughputSample:
    """单份文档的端到端耗时。"""

    index: int
    ok: bool
    duration_s: float
    pages: int
    error: str = ""

    def to_json(self) -> dict[str, Any]:
        return {
            "index": self.index,
            "ok": self.ok,
            "duration_s": round(self.duration_s, 4),
            "pages": self.pages,
            "error": self.error,
        }


@dataclass
class ThroughputReport:
    """并发吞吐报告。"""

    workers: int
    client_concurrency: int
    documents: int
    pages_per_document: int
    total_pages: int
    wall_s: float
    pages_per_s: float
    requests_per_s: float
    failed: int
    samples: list[ThroughputSample] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    server_log: str = ""

    def to_json(self) -> dict[str, Any]:
        return {
            "workers": self.workers,
            "client_concurrency": self.client_concurrency,
            "documents": self.documents,
            "pages_per_document": self.pages_per_document,
            "total_pages": self.total_pages,
            "wall_s": round(self.wall_s, 3),
            "pages_per_s": round(self.pages_per_s, 2),
            "requests_per_s": round(self.requests_per_s, 2),
            "failed": self.failed,
            "samples": [s.to_json() for s in self.samples],
            "problems": self.problems,
        }


def build_text_pdf(pages: int) -> bytes:
    """造一份 N 页的文本层 PDF（每页有真实文字层）。"""
    from reportlab.pdfgen import canvas

    from pumice.bench.corpus import _BytesSink

    sink = _BytesSink()
    pdf = canvas.Canvas(sink, pagesize=(595, 842))
    for page in range(pages):
        pdf.drawString(72, 760, f"throughput probe page {page + 1}")
        for line in range(20):
            pdf.drawString(72, 720 - line * 16, f"line {line} of page {page + 1}: lorem ipsum dolor sit amet")
        pdf.showPage()
    pdf.save()
    return sink.getvalue()


def _auth_file(directory: Path) -> Path:
    """写一份单租户认证文件。

    配额按 NFR-PERF-6 的口径放宽：默认租户配额是「同时 4 个、排队 100 个」，
    那是给普通客户防单租户压垮服务用的。台架要压的是服务端吞吐，
    8 路并发提交会撞上默认配额被拒 429 —— 那测的是配额，不是吞吐。
    """
    path = directory / "auth.json"
    path.write_text(
        json.dumps(
            {
                "api_keys": {
                    "bench-key": {"tenant_id": "bench", "label": "bench"},
                },
                # 配额按租户登记（不是按 API Key）——见 auth.py 的 from_file。
                "tenants": {
                    "bench": {
                        "max_concurrent_tasks": 64,
                        "max_queued_tasks": 4096,
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    path.chmod(0o600)
    return path


def _free_port() -> int:
    import socket

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _wait_ready(port: int, deadline_s: float = 30.0) -> bool:
    """等服务健康检查通过。"""
    import urllib.error
    import urllib.request

    end = time.monotonic() + deadline_s
    while time.monotonic() < end:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/v1/health", timeout=2) as resp:
                if resp.status == 200:
                    return True
        except (urllib.error.URLError, OSError):
            time.sleep(0.2)
    return False


def _multipart_body(filename: str, payload: bytes) -> tuple[bytes, str]:
    """拼 multipart/form-data 请求体（标准库手写，不引 httpx）。

    不用 httpx 是许可上的取舍：httpx 的闭包含 certifi（MPL-2.0），按
    2026-12-19 的既有决定 certifi 留在例外通道、不进默认栈。台架要在
    客户环境里能直接跑，所以客户端只用标准库 —— 镜像里本来就有。
    """
    boundary = f"----pumicebench{uuid.uuid4().hex}"
    body = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="file"; filename="{filename}"\r\n'
        "Content-Type: application/pdf\r\n\r\n"
    ).encode("ascii") + payload + f"\r\n--{boundary}--\r\n".encode("ascii")
    return body, f"multipart/form-data; boundary={boundary}"


def _post_document(
    port: int,
    api_key: str,
    body: bytes,
    content_type: str,
    timeout_s: float = 120.0,
) -> tuple[int, dict[str, Any]]:
    """发一次解析请求，返回 (状态码, 响应 JSON)。"""
    import http.client

    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout_s)
    try:
        conn.request(
            "POST",
            "/v1/parse",
            body=body,
            headers={
                "Content-Type": content_type,
                "Content-Length": str(len(body)),
                "X-Pumice-Api-Key": api_key,
            },
        )
        resp = conn.getresponse()
        raw = resp.read()
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            payload = {}
        return resp.status, payload
    finally:
        conn.close()


def _measure_requests(
    port: int,
    api_key: str,
    payload: bytes,
    documents: int,
    concurrency: int,
) -> tuple[list[ThroughputSample], float]:
    """并发提交 documents 份文档，返回每份耗时与墙钟时长。"""
    from concurrent.futures import ThreadPoolExecutor

    body, content_type = _multipart_body("probe.pdf", payload)

    def one(index: int) -> ThroughputSample:
        started = time.perf_counter()
        try:
            status, response = _post_document(port, api_key, body, content_type)
        except Exception as exc:  # noqa: BLE001 - 网络异常也要计入
            return ThroughputSample(index, False, time.perf_counter() - started, 0, str(exc))
        duration = time.perf_counter() - started
        if status != 200:
            return ThroughputSample(index, False, duration, 0, f"HTTP {status}")
        result = response.get("result") or {}
        # 页数从 engine__pages 的键数取 —— 那是「页号 → 引擎」的映射，
        # 键数就是这份文档的页数（响应里没有独立的 pageCount 字段）。
        pages_map = (result.get("extra") or {}).get("engine__pages") or {}
        return ThroughputSample(index, True, duration, len(pages_map), "")

    started = time.perf_counter()
    with ThreadPoolExecutor(max_workers=concurrency) as pool:
        samples = list(pool.map(one, range(documents)))
    wall = time.perf_counter() - started
    return samples, wall


def run_throughput(
    documents: int = DEFAULT_DOCUMENTS,
    workers: int = DEFAULT_WORKERS,
    client_concurrency: int = DEFAULT_CLIENT_CONCURRENCY,
    pages_per_document: int = DEFAULT_PDF_PAGES,
    workdir: Path | None = None,
) -> ThroughputReport:
    """跑并发吞吐台架：真起服务 → 并发提交 → 算页吞吐。"""
    import tempfile

    temp_ctx = None
    if workdir is None:
        temp_ctx = tempfile.TemporaryDirectory(prefix="pumice-throughput-")
        workdir = Path(temp_ctx.name)
    workdir = Path(workdir)
    workdir.mkdir(parents=True, exist_ok=True)

    port = _free_port()
    auth = _auth_file(workdir)
    data_dir = workdir / "data"
    data_dir.mkdir(parents=True, exist_ok=True)

    env = dict(os.environ)
    env.update(
        {
            "PYTHONPATH": str(Path(__file__).resolve().parents[2]),
            "PUMICE_AUTH_FILE": str(auth),
            "PUMICE_DATA_DIR": str(data_dir),
            "PUMICE_WORKER_CONCURRENCY": str(workers),
        }
    )

    log_path = workdir / "server.log"
    with log_path.open("w", encoding="utf-8") as log_file:
        proc = subprocess.Popen(  # noqa: S603 - 命令是本仓库自己的入口
            [
                sys.executable,
                "-m",
                "uvicorn",
                "pumice.service.app:create_app",
                "--factory",
                "--port",
                str(port),
                "--host",
                "127.0.0.1",
            ],
            env=env,
            stdout=log_file,
            stderr=subprocess.STDOUT,
        )
        try:
            if not _wait_ready(port):
                raise RuntimeError(f"服务未就绪，日志见 {log_path}")
            payload = build_text_pdf(pages_per_document)
            samples, wall = _measure_requests(
                port, "bench-key", payload, documents, client_concurrency
            )
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=15)
            except subprocess.TimeoutExpired:
                proc.kill()
            proc.wait(timeout=10)
            if temp_ctx is not None:
                temp_ctx.cleanup()

    total_pages = sum(s.pages for s in samples if s.ok)
    failed = sum(1 for s in samples if not s.ok)
    pages_per_s = total_pages / wall if wall > 0 else 0.0
    report = ThroughputReport(
        workers=workers,
        client_concurrency=client_concurrency,
        documents=documents,
        pages_per_document=pages_per_document,
        total_pages=total_pages,
        wall_s=wall,
        pages_per_s=pages_per_s,
        requests_per_s=documents / wall if wall > 0 else 0.0,
        failed=failed,
        samples=samples,
    )
    if workdir.exists():
        report.server_log = (workdir / "server.log").read_text(encoding="utf-8", errors="replace")[-4000:]
    return report


def check_gate(report: ThroughputReport) -> list[str]:
    """按 NFR-PERF-6 判定：页吞吐 ≥ 50 页/s。"""
    problems: list[str] = []
    if report.failed:
        problems.append(f"{report.failed}/{report.documents} 份解析失败")
    if report.pages_per_s < THROUGHPUT_FLOOR_PAGES_PER_S:
        problems.append(
            f"页吞吐 {report.pages_per_s:.1f} 页/s，低于 "
            f"{THROUGHPUT_FLOOR_PAGES_PER_S:.0f} 页/s 下限"
        )
    report.problems = problems
    return problems


def format_report(report: ThroughputReport) -> str:
    lines = [
        f"{report.workers} worker 客户端并发 {report.client_concurrency}，"
        f"{report.documents} 份 × {report.pages_per_document} 页",
        f"墙钟 {report.wall_s:.2f} s   总页数 {report.total_pages}",
        f"页吞吐 {report.pages_per_s:.1f} 页/s（门槛 {THROUGHPUT_FLOOR_PAGES_PER_S:.0f}）"
        f"   请求吞吐 {report.requests_per_s:.1f}/s",
        f"失败 {report.failed}",
    ]
    if report.problems:
        lines.append("未过：")
        lines.extend(f"  - {p}" for p in report.problems)
    return "\n".join(lines)
