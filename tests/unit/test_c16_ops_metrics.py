"""C16: operational gauges degrade loudly, and the alert files stay consistent with the exported metrics."""
import asyncio
import json
import re
import sys
from pathlib import Path

import pytest
import yaml

from src.backend.core import ops_metrics as M
from src.backend.core.operations import REGISTRY, render_metrics

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "c16"))
import build_observability_files as build  # noqa: E402
import metric_name_audit as audit  # noqa: E402


def value(name, **labels):
    return REGISTRY.get_sample_value(name, labels)


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    monkeypatch.setattr(M, "_last", float("-inf"))
    monkeypatch.setattr(M, "_task", None)
    monkeypatch.setattr(M, "_lock", asyncio.Lock())


@pytest.mark.asyncio
async def test_a_hanging_database_is_reported_within_the_budget(monkeypatch):
    async def hang(_):
        await asyncio.sleep(30)
    monkeypatch.setattr(M, "_refresh_database", hang)
    monkeypatch.setattr(M, "BUDGET_S", 0.05)
    await asyncio.wait_for(M.refresh_operational_gauges(object()), 1)
    assert value("salesai_ops_metrics_up") == 0


@pytest.mark.asyncio
async def test_refresh_is_rate_limited_and_recovers(monkeypatch):
    calls = []

    async def ok(_):
        calls.append(1)
    monkeypatch.setattr(M, "_refresh_database", ok)
    await M.refresh_operational_gauges(object())
    await M.refresh_operational_gauges(object())
    assert len(calls) == 1 and value("salesai_ops_metrics_up") == 1


@pytest.mark.parametrize("content,expected", [
    (None, 0), ("{broken", 0), ("[]", 0), ('{"logical": {"last_success_unix": "x"}}', 0),
    ('{"logical": {"last_success_unix": 1798000000, "error": "later failure"}}', 1798000000)])
def test_backup_age_source(tmp_path, monkeypatch, content, expected):
    f = tmp_path / "status.json"
    if content is not None:
        f.write_text(content)
    monkeypatch.setattr(M.settings, "backup_status_file", str(f))
    M.refresh_backup_gauges()
    assert value("salesai_backup_last_success_timestamp_seconds", kind="logical") == expected
    assert value("salesai_backup_last_success_timestamp_seconds", kind="wal") == 0


@pytest.mark.asyncio
async def test_redis_errors_are_counted():
    from src.backend.core.rate_limit import RateLimiter, RateLimitUnavailable

    class Down:
        async def eval(self, *_):
            raise TimeoutError
    before = value("salesai_rate_limiter_redis_errors_total")
    with pytest.raises(RateLimitUnavailable):
        await RateLimiter(client=Down(), policy="fail_closed").hit("k", 60)
    assert value("salesai_rate_limiter_redis_errors_total") == before + 1


def test_rules_and_panels_use_only_exported_metrics():
    live = audit.parse(render_metrics()[0].decode())
    used = {n for _, e in audit.expressions() for n, _ in audit.METRIC.findall(e)} - audit.SYNTHETIC
    assert len(used) > 12 and used <= set(live)


def test_generated_files_are_up_to_date():
    assert yaml.safe_load((build.OBS / "alerts_test.yml").read_text(encoding="utf-8")) == build.build_tests()
    assert json.loads((build.OBS / "grafana/dashboards/selia-operations.json").read_text(encoding="utf-8")) == build.build_dashboard()


def test_no_label_can_carry_a_tenant():
    names = [ln for ln in Path(M.__file__).read_text(encoding="utf-8").splitlines() if "_gauge(" in ln]
    assert names and not any(re.search(r"\[.*tenant", ln) for ln in names)
