"""
C14: scripts/benchmark_full_platform_load.py reports FAIL whenever a declared threshold is missed.
(Its Nov-19 version passed a 5.8 tok/s run against a 25 tok/s target.)
"""
from __future__ import annotations

import json
import time
from types import SimpleNamespace

import pytest

from scripts import benchmark_full_platform_load as B

STAGES = ("benchmark_direct_safe_read", "benchmark_db_rls_pool", "benchmark_model_gateway_inference",
          "benchmark_concurrent_voice_telephony")


@pytest.fixture(autouse=True)
def _isolated_output(monkeypatch, tmp_path):
    """Never touch the tracked step-12 evidence."""
    monkeypatch.setattr(B, "REPORT_PATH", str(tmp_path / "report.json"))
    monkeypatch.setattr(B, "LOG_PATH", str(tmp_path / "bench.log"))
    monkeypatch.setattr(B, "get_vram_and_system_metrics", lambda: {"vram_used_mb": 0.0})


@pytest.mark.asyncio
@pytest.mark.parametrize("missed", [None, *STAGES])
async def test_one_missed_stage_fails_the_whole_run(monkeypatch, missed):
    lat = {"p50": 1, "p95": 1, "p99": 1}
    for name in STAGES:
        res = {"passed": name != missed, "measured_rps": 1, "measured_qps": 1, "latency_ms": lat,
               "average_tokens_per_second": 1, "vad_latency_p95_ms": 1}
        if name == "benchmark_model_gateway_inference":
            async def stage(*_a, _res=res, **_k):
                return _res
        else:
            def stage(*_a, _res=res, **_k):
                return _res
        monkeypatch.setattr(B, name, stage)
    report = await B.run_full_load_benchmark()
    assert report["status"] == ("PASSED" if missed is None else "FAIL")
    assert json.loads(open(B.REPORT_PATH, encoding="utf-8").read())["status"] == report["status"]


@pytest.mark.parametrize("delay_s,passed", [(0.0, True), (0.15, False)])
def test_slow_reads_miss_the_real_latency_threshold(monkeypatch, delay_s, passed):
    def route(_q):
        time.sleep(delay_s)
        return SimpleNamespace(is_adversarial=False, execution_class="DIRECT_SAFE_READ")
    monkeypatch.setattr(B.ConversationRouter, "route", staticmethod(route))
    res = B.benchmark_direct_safe_read(total_requests=20, concurrency=4)
    assert res["error_count"] == 0 and res["passed"] is passed


@pytest.mark.asyncio
@pytest.mark.parametrize("tokens,passed", [(1, False), (1000, True)])
async def test_producing_tokens_below_target_rate_fails(monkeypatch, tokens, passed):
    class Gateway:
        async def generate(self, _req):
            time.sleep(0.1)  # about 10 tok/s for 1 token, against the declared 25 tok/s
            return SimpleNamespace(completion_tokens=tokens, content="x", ttft_ms=1.0)
    monkeypatch.setattr(B, "ModelGateway", Gateway)
    res = await B.benchmark_model_gateway_inference(prompt_count=2)
    assert res["passed"] is passed
