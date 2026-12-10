"""Benchmark statistics and report (Phase 6, PERF-01): nearest-rank percentiles, errors kept
out of latency, targets met only below the p95 target, and a failing operation is reported as
missing its target rather than as unmeasured."""

from __future__ import annotations

from app.devtools.bench import Sample, markdown, percentile, report, summarize


def test_percentile_nearest_rank() -> None:
    values = [float(v) for v in range(1, 101)]
    assert percentile(values, 50) == 50
    assert percentile(values, 95) == 95
    assert percentile(values, 99) == 99
    assert percentile([7.0], 95) == 7
    assert percentile([], 95) is None


def test_summary_separates_errors_and_checks_targets() -> None:
    samples = [Sample("customer_overview", float(ms), 200) for ms in range(100, 1100, 10)]
    samples += [Sample("customer_overview", 5.0, 500), Sample("customer_overview", 3.0, 0)]
    samples += [Sample("customer_graph", 10.0, 503)]
    samples += [Sample("action_queue", 20.0, 200)]
    out = summarize(samples)
    ov = out["customer_overview"]
    assert ov["count"] == 102 and ov["errors"] == 2
    assert ov["p50_ms"] == 590.0 and ov["p95_ms"] == 1040.0
    assert ov["met"] is False  # p95 1040 ms is not below 1000 ms
    assert out["customer_graph"]["met"] is False and out["customer_graph"]["p95_ms"] is None
    assert out["action_queue"]["met"] is None  # no target for this operation


def test_report_and_markdown_state_hardware_and_label() -> None:
    env = {
        "platform": "Linux",
        "cpu_count": 4,
        "memory_gib": 16.0,
        "postgres": "18.7",
        "database_size_mib": 10.0,
        "data": {"party": 10},
        "runner": None,
    }
    rep = report(
        samples=[Sample("customer_overview", 12.0, 200)],
        lags=[1.5, None, 2.5],
        env=env,
        sessions=1,
        duration=10,
        think_ms=100,
        wealth=False,
    )
    assert rep["projection"]["applied"] == 2 and rep["projection"]["met"] is True
    assert "sector_dossier" not in rep["workload"]["mix"]
    text = markdown(rep)
    assert "not a service level" in text
    assert "4 CPUs, 16.0 GiB RAM" in text
    assert "| customer_overview | 1 | 0 |" in text
