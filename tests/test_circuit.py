"""熔断状态机：闭 → 开 → 半开 → 闭（M2 验收：状态转换可断言）。

时钟可注入，状态转换不依赖真实等待。
"""

from __future__ import annotations

from pumice.circuit import CLOSED, HALF_OPEN, OPEN, CircuitBreaker


def _breaker(now: list[float]) -> CircuitBreaker:
    return CircuitBreaker(
        failure_threshold=2, recovery_timeout_s=30.0, clock=lambda: now[0]
    )


def _trip(breaker: CircuitBreaker, plugin: str, fmt: str) -> None:
    breaker.record(plugin, fmt, "failed")
    breaker.record(plugin, fmt, "failed")


def test_closed_until_threshold_is_reached():
    now = [0.0]
    breaker = _breaker(now)

    assert breaker.state("pdf-text", "pdf") == CLOSED
    breaker.record("pdf-text", "pdf", "failed")
    assert breaker.state("pdf-text", "pdf") == CLOSED

    breaker.record("pdf-text", "pdf", "failed")
    assert breaker.state("pdf-text", "pdf") == OPEN
    assert breaker.skip_list("pdf") == ("pdf-text",)


def test_open_turns_half_open_after_cooldown():
    now = [0.0]
    breaker = _breaker(now)
    _trip(breaker, "pdf-text", "pdf")

    now[0] = 30.0
    assert breaker.state("pdf-text", "pdf") == HALF_OPEN


def test_half_open_admits_one_probe():
    now = [0.0]
    breaker = _breaker(now)
    _trip(breaker, "pdf-text", "pdf")
    now[0] = 30.0

    assert breaker.skip_list("pdf") == (), "半开先放一个探测"
    assert breaker.skip_list("pdf") == ("pdf-text",), "探测未回结果前不再放行"


def test_successful_probe_closes_circuit():
    now = [0.0]
    breaker = _breaker(now)
    _trip(breaker, "pdf-text", "pdf")
    now[0] = 30.0
    breaker.skip_list("pdf")

    breaker.record("pdf-text", "pdf", "ok")

    assert breaker.state("pdf-text", "pdf") == CLOSED
    assert breaker.skip_list("pdf") == ()


def test_failed_probe_reopens_circuit():
    now = [0.0]
    breaker = _breaker(now)
    _trip(breaker, "pdf-text", "pdf")
    now[0] = 30.0
    breaker.skip_list("pdf")

    breaker.record("pdf-text", "pdf", "failed")

    assert breaker.state("pdf-text", "pdf") == OPEN
    assert breaker.skip_list("pdf") == ("pdf-text",)


def test_circuit_is_per_engine_and_format():
    now = [0.0]
    breaker = _breaker(now)
    _trip(breaker, "pdf-text", "pdf")

    assert breaker.state("pdf-text", "docx") == CLOSED, "别的格式不受牵连"
    assert breaker.state("other-engine", "pdf") == CLOSED, "别的引擎不受牵连"
    assert breaker.skip_list("docx") == ()


def test_unavailable_outcome_never_opens_circuit():
    now = [0.0]
    breaker = _breaker(now)

    breaker.record("tesseract", "pdf", "unavailable")
    breaker.record("tesseract", "pdf", "unavailable")
    breaker.record("tesseract", "pdf", "skipped")

    assert breaker.state("tesseract", "pdf") == CLOSED
