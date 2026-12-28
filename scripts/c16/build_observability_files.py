"""
Generates infra/observability/alerts_test.yml (promtool rule tests) and the Grafana dashboard from the tables below,
so adding a rule means adding one line. Run it after editing, then:  promtool test rules alerts_test.yml
"""
import json
from pathlib import Path

import yaml

OBS = Path(__file__).resolve().parents[2] / "infra" / "observability"
API = 'job="sales-ai-api",instance="api"'
REQ, HIST = "salesai_http_requests_total", "salesai_http_request_duration_seconds_bucket"


def req(status, values):
    return {"series": f'{REQ}{{{API},method="GET",route="/x",status="{status}"}}', "values": values}


def hist(method, le_counts):
    return [{"series": f'{HIST}{{{API},method="{method}",route="/api/v1/crm/accounts",le="{le}"}}', "values": f"0+{n}x60"} for le, n in le_counts.items()]


def g(name, values, **labels):
    lab = ",".join([API] + [f'{k}="{v}"' for k, v in labels.items()])
    return {"series": f"{name}{{{lab}}}", "values": values}


def backup(kind, seconds, archiving=1):
    return [g("salesai_backup_last_success_timestamp_seconds", f"{seconds}x3000", kind=kind), g("salesai_wal_archive_enabled", f"{archiving}x3000")]


# alert -> (minute checked, series that must fire, series that must stay quiet). Samples are one minute apart.
CASES = {
    "ApiDown": (5, [g("up", "0x10")], [g("up", "1x10")]),
    "ApiNotReady": (3, [g("salesai_ready", "0x10")], [g("salesai_ready", "1x10")]),
    "DatabaseNotReady": (3, [g("salesai_dependency_up", "0x10", dependency="database")], [g("salesai_dependency_up", "1x10", dependency="database")]),
    "ModelRuntimeDown": (8, [g("salesai_dependency_up", "0x10", dependency="ollama")], [g("salesai_dependency_up", "0x3 1x10", dependency="ollama")]),
    # 900 req/min: 2 % failing fires, 0.5 % does not
    "HighErrorRate": (15, [req("2xx", "0+882x60"), req("5xx", "0+18x60")], [req("2xx", "0+896x60"), req("5xx", "0+4x60")]),
    # 90 % under 250 ms fires; 97 % does not
    "ReadLatencyP95High": (20, hist("GET", {"0.25": 90, "0.4": 100, "+Inf": 100}), hist("GET", {"0.25": 97, "0.4": 100, "+Inf": 100})),
    "WriteLatencyP95High": (20, hist("POST", {"0.25": 50, "0.4": 90, "0.5": 100, "+Inf": 100}), hist("POST", {"0.25": 50, "0.4": 97, "0.5": 100, "+Inf": 100})),
    # the C14 soak stall: 17 refused decisions between two scrapes, Redis "up" at both
    "RedisStall": (7, [g("salesai_rate_limiter_redis_errors_total", "0x5 17x10")], [g("salesai_rate_limiter_redis_errors_total", "17x20")]),
    "RedisDown": (3, [g("salesai_dependency_up", "0x10", dependency="redis")], [g("salesai_dependency_up", "1x10", dependency="redis")]),
    "RedisSlow": (3, [g("salesai_dependency_check_seconds", "0.4x10", dependency="redis")], [g("salesai_dependency_check_seconds", "0.004x10", dependency="redis")]),
    "OutboxLagHigh": (5, [g("salesai_outbox_oldest_pending_seconds", "0+60x10")], [g("salesai_outbox_oldest_pending_seconds", "7.1x10")]),
    "OutboxBacklogHigh": (5, [g("salesai_outbox_backlog", "250x10")], [g("salesai_outbox_backlog", "9x10")]),
    "OutboxLeasesExpired": (8, [g("salesai_outbox_expired_leases", "2x10")], [g("salesai_outbox_expired_leases", "0x10")]),
    "DeadLettersGrowing": (18, [g("salesai_outbox_dead_letters", "3x10 5x20")], [g("salesai_outbox_dead_letters", "5x40")]),
    "DatabaseConnectionsHigh": (5, [g("salesai_db_connections", "28x10")], [g("salesai_db_connections", "17x10")]),
    "DatabaseConnectionsNearServerLimit": (5, [g("salesai_db_connections", "85x10"), g("salesai_db_max_connections", "100x10")],
                                           [g("salesai_db_connections", "30x10"), g("salesai_db_max_connections", "100x10")]),
    "OperationalMetricsBlind": (5, [g("salesai_ops_metrics_up", "0x10")], [g("salesai_ops_metrics_up", "1x10")]),
    # minute 1800 = 30 h after a backup at time 0; the quiet case has one at hour 20 (72000 s)
    "BackupStale": (1800, backup("logical", 0), backup("logical", 72000)),
    "BaseBackupStale": (1800, backup("base", 0), backup("base", 0, archiving=0)),
    "WalShippingStale": (1800, backup("wal", 0), backup("wal", 107700)),
    "WalArchiveFailing": (5, [g("salesai_wal_archive_failing", "1x10")], [g("salesai_wal_archive_failing", "0x10")]),
    "CrossTenantAttempt": (8, [g("salesai_cross_tenant_refusals_total", "0x5 1x20", reason="TENANT_MISMATCH")],
                           [g("salesai_cross_tenant_refusals_total", "4x30", reason="TENANT_MISMATCH")]),
    # 24 failures in 5 minutes over two reasons fire; 10, a busy morning of typing errors, do not
    "LoginFailuresBurst": (12, [g("salesai_login_failures_total", "0x5 0+4x5 20x20", reason="invalid_credentials"),
                                g("salesai_login_failures_total", "0x5 0+2x5 10x20", reason="account_locked")],
                           [g("salesai_login_failures_total", "0+2x60", reason="invalid_credentials")]),
    "LoginLockouts": (12, [g("salesai_login_failures_total", "0x5 4x30", reason="lockout")],
                      [g("salesai_login_failures_total", "0x5 1x30", reason="lockout"),
                       g("salesai_login_failures_total", "0x5 9x30", reason="invalid_credentials")]),
    "VoiceTurnTimeouts": (12, [g("salesai_voice_turn_timeouts_total", "0x3 5x20", channel="audiosocket", stage="handler")],
                          [g("salesai_voice_turn_timeouts_total", "0x3 1x20", channel="audiosocket", stage="handler")]),
}

HTTP = 'route!~"/api/v1/(voice|ai).*|/metrics|/ready|/health"'
PANELS = [  # title, unit, warning line, width, [(expression, legend)]
    ("Ready", "short", None, 4, [("salesai_ready", "/ready")]),
    ("Dependencies up", "short", None, 8, [("salesai_dependency_up", "{{dependency}}")]),
    ("Hours since last successful backup", "h", 26, 12, [("(time() - salesai_backup_last_success_timestamp_seconds) / 3600", "{{kind}}")]),
    ("5xx share of requests", "percentunit", 0.01, 12, [(f'sum(rate({REQ}{{status="5xx"}}[5m])) / sum(rate({REQ}[5m]))', "5xx")]),
    ("Requests per second", "reqps", None, 12, [(f"sum by (status) (rate({REQ}[5m]))", "{{status}}")]),
    ("Read latency p95", "s", 0.25, 12, [(f'histogram_quantile(0.95, sum by (le) (rate({HIST}{{method="GET",{HTTP}}}[5m])))', "GET p95")]),
    ("Write latency p95", "s", 0.4, 12, [(f'histogram_quantile(0.95, sum by (le) (rate({HIST}{{method=~"POST|PUT|PATCH|DELETE",{HTTP}}}[5m])))', "write p95")]),
    ("Redis answer time", "s", 0.25, 12, [('salesai_dependency_check_seconds{dependency="redis"}', "connect + ping")]),
    ("Rate-limit decisions Redis did not answer", "short", 1, 12, [("increase(salesai_rate_limiter_redis_errors_total[5m])", "per 5 min")]),
    ("Oldest unsent message", "s", 120, 8, [("salesai_outbox_oldest_pending_seconds", "age")]),
    ("Outbox backlog", "short", 200, 8, [("salesai_outbox_backlog", "waiting"), ("salesai_outbox_expired_leases", "expired leases")]),
    ("Dead letters", "short", None, 8, [("salesai_outbox_dead_letters", "total")]),
    ("Database connections", "short", 25, 12, [("salesai_db_connections", "application role")]),
    ("Failed sign-ins", "short", 20, 12, [("sum by (reason) (increase(salesai_login_failures_total[5m]))", "{{reason}}")]),
    ("Refused cross-tenant attempts", "short", 1, 12, [("sum by (reason) (increase(salesai_cross_tenant_refusals_total[10m]))", "{{reason}}")]),
    ("Voice turns cut off by the deadline", "short", None, 12, [("sum by (stage) (increase(salesai_voice_turn_timeouts_total[10m]))", "{{stage}}")]),
]


def build_tests() -> dict:
    rules = {r["alert"]: r for grp in yaml.safe_load((OBS / "alerts.yml").read_text(encoding="utf-8"))["groups"] for r in grp["rules"]}
    missing = set(rules) ^ set(CASES)
    if missing:
        raise SystemExit(f"alert rules and test cases differ: {sorted(missing)}")
    tests = []
    for alert, (minute, firing, quiet) in CASES.items():
        for label, series in (("fires", firing), ("stays quiet", quiet)):
            # `count by (alertname)` ignores label values and annotation wording, which are not what is under test
            tests.append({"name": f"{alert} {label}", "interval": "1m", "input_series": series, "promql_expr_test": [{
                "expr": f'count by (alertname) (ALERTS{{alertname="{alert}",alertstate="firing"}})', "eval_time": f"{minute}m",
                "exp_samples": [{"labels": f'{{alertname="{alert}"}}', "value": 1}] if label == "fires" else []}]})
    return {"rule_files": ["alerts.yml"], "evaluation_interval": "30s", "tests": tests}


def build_dashboard() -> dict:
    panels, x, y = [], 0, 0
    for i, (title, unit, limit, w, targets) in enumerate(PANELS, 1):
        if x + w > 24:
            x, y = 0, y + 7
        stat = title in ("Ready", "Dependencies up")
        steps = [{"color": "red", "value": None}, {"color": "green", "value": 1}] if stat else \
                [{"color": "green", "value": None}] + ([{"color": "red", "value": limit}] if limit is not None else [])
        panels.append({
            "id": i, "title": title, "type": "stat" if stat else "timeseries", "gridPos": {"x": x, "y": y, "w": w, "h": 7},
            "datasource": {"type": "prometheus", "uid": "selia-prometheus"},
            "fieldConfig": {"defaults": {"unit": unit, "min": 0, "thresholds": {"mode": "absolute", "steps": steps},
                                         "custom": {} if stat else {"thresholdsStyle": {"mode": "line" if limit is not None else "off"}, "fillOpacity": 8}}, "overrides": []},
            "options": {"colorMode": "background", "graphMode": "none", "textMode": "value_and_name"} if stat else {"legend": {"displayMode": "list", "placement": "bottom"}, "tooltip": {"mode": "multi"}},
            "targets": [{"refId": chr(65 + n), "expr": e, "legendFormat": lg} for n, (e, lg) in enumerate(targets)]})
        x += w
    return {"uid": "selia-operations", "title": "Selia operations", "tags": ["selia"], "schemaVersion": 39, "version": 1, "editable": False,
            "timezone": "browser", "refresh": "30s", "time": {"from": "now-6h", "to": "now"}, "panels": panels}


if __name__ == "__main__":
    head = "# Generated by scripts/c16/build_observability_files.py. One firing and one quiet case per rule in alerts.yml.\n"
    (OBS / "alerts_test.yml").write_text(head + yaml.safe_dump(build_tests(), sort_keys=False, width=200), encoding="utf-8", newline="\n")
    (OBS / "grafana/dashboards/selia-operations.json").write_text(json.dumps(build_dashboard(), indent=1) + "\n", encoding="utf-8", newline="\n")
    print(f"{len(CASES)} rules, {2 * len(CASES)} tests, {len(PANELS)} panels")
