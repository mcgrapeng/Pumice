"""并发吞吐台架的判定逻辑（NFR-PERF-6）。

台架实跑要起真服务、压真并发，比较慢；这里钉的是**判定逻辑**与
**请求构造**（multipart 手写不能拼错，否则服务端解不出文件）。
"""

from __future__ import annotations

import json

from pumice.bench.throughput import (
    THROUGHPUT_FLOOR_PAGES_PER_S,
    ThroughputReport,
    ThroughputSample,
    _multipart_body,
    check_gate,
)


def _report(**overrides: object) -> ThroughputReport:
    report = ThroughputReport(
        workers=8,
        client_concurrency=16,
        documents=40,
        pages_per_document=10,
        total_pages=400,
        wall_s=2.0,
        pages_per_s=200.0,
        requests_per_s=20.0,
        failed=0,
    )
    for key, value in overrides.items():
        setattr(report, key, value)
    return report


def test_multipart_body_is_well_formed() -> None:
    body, content_type = _multipart_body("probe.pdf", b"%PDF-1.7 payload")
    assert content_type.startswith("multipart/form-data; boundary=")
    boundary = content_type.split("boundary=", 1)[1]
    assert body.startswith(f"--{boundary}\r\n".encode())
    assert body.endswith(f"\r\n--{boundary}--\r\n".encode())
    assert b'name="file"' in body
    assert b'filename="probe.pdf"' in body
    assert b"%PDF-1.7 payload" in body


def test_multipart_body_keeps_payload_bytes_intact() -> None:
    """二进制载荷不能被当成文本处理 —— PDF 里有非 UTF-8 字节。"""
    payload = bytes(range(256))
    body, _ = _multipart_body("x.pdf", payload)
    assert payload in body


def test_gate_passes_above_the_floor() -> None:
    report = _report(pages_per_s=60.0)
    assert check_gate(report) == []


def test_gate_fails_below_the_floor() -> None:
    report = _report(pages_per_s=20.0)
    problems = check_gate(report)
    assert len(problems) == 1
    assert "页/s" in problems[0]


def test_gate_fails_when_requests_failed() -> None:
    report = _report(pages_per_s=200.0, failed=3)
    problems = check_gate(report)
    assert any("解析失败" in p for p in problems)


def test_floor_matches_the_nfr() -> None:
    """NFR-PERF-6 原文：吞吐（文本层 PDF，8 worker）≥ 50 页/s。"""
    assert THROUGHPUT_FLOOR_PAGES_PER_S == 50.0


def test_sample_serializes_to_json() -> None:
    sample = ThroughputSample(index=1, ok=True, duration_s=0.25, pages=10)
    payload = json.loads(json.dumps(sample.to_json()))
    assert payload["pages"] == 10
    assert payload["ok"] is True
