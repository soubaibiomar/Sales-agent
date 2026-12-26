"""
C16: every metric (and label value) used by the alert rules and the Grafana dashboard must exist in a real /metrics.

Usage: METRICS_TOKEN=... python scripts/c16/metric_name_audit.py http://127.0.0.1:8000/metrics [--out report.json]
Exit 1 if a rule or panel refers to a series the API does not export.
"""
import argparse
import json
import os
import re
import sys
import urllib.request
from pathlib import Path

import yaml

OBS = Path(__file__).resolve().parents[2] / "infra" / "observability"
METRIC = re.compile(r"\b(salesai_[a-z_]+|up)\b(\{[^}]*\})?")
LABEL = re.compile(r'(\w+)\s*(=~|!~|!=|=)\s*"([^"]*)"')
SYNTHETIC = {"up"}  # produced by Prometheus itself for every scrape target


def expressions() -> list[tuple[str, str]]:
    rules = yaml.safe_load((OBS / "alerts.yml").read_text(encoding="utf-8"))
    out = [(f"alert {r['alert']}", r["expr"]) for g in rules["groups"] for r in g["rules"]]
    board = json.loads((OBS / "grafana" / "dashboards" / "selia-operations.json").read_text(encoding="utf-8"))
    return out + [(f"panel {p['title']}", t["expr"]) for p in board["panels"] for t in p.get("targets", [])]


def parse(body: str) -> dict[str, list[dict]]:
    series: dict[str, list[dict]] = {}
    for line in body.splitlines():
        m = re.match(r"^([a-zA-Z_:][\w:]*)(?:\{(.*)\})? ", line)
        if m and not line.startswith("#"):
            series.setdefault(m[1], []).append(dict(re.findall(r'(\w+)="((?:[^"\\]|\\.)*)"', m[2] or "")))
    # a labelled counter that has not been incremented has a HELP/TYPE header but no sample yet
    for name, kind in re.findall(r"^# TYPE (\S+) (\w+)$", body, re.M):
        series.setdefault(name + "_bucket" if kind == "histogram" else name, [])
    return series


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("url")
    ap.add_argument("--out")
    a = ap.parse_args()
    req = urllib.request.Request(a.url, headers={"Authorization": f"Bearer {os.environ.get('METRICS_TOKEN', '')}"})
    with urllib.request.urlopen(req, timeout=15) as r:
        live = parse(r.read().decode())
    problems, used, no_sample = [], {}, set()
    for where, expr in expressions():
        for name, selector in METRIC.findall(expr):
            if name in SYNTHETIC:
                continue
            used.setdefault(name, []).append(where)
            if name not in live:
                problems.append(f"{where}: {name} is not exported")
                continue
            if not live[name]:
                no_sample.add(name)
                continue
            for label, op, value in LABEL.findall(selector):
                values = {s[label] for s in live[name] if label in s}
                if not values:
                    problems.append(f"{where}: {name} has no label {label}")
                elif op == "=" and value not in values and label in ("dependency", "kind"):
                    problems.append(f"{where}: {name} has no {label}={value!r} (live: {sorted(values)})")
    report = {"url": a.url, "metrics_used": {k: sorted(set(v)) for k, v in sorted(used.items())},
              "exported_but_without_a_sample_yet": sorted(no_sample), "problems": problems, "result": "FAIL" if problems else "PASS"}
    if a.out:
        Path(a.out).write_text(json.dumps(report, indent=1), encoding="utf-8")
    print(json.dumps({"metrics_used": len(used), "no_sample_yet": sorted(no_sample), "problems": problems, "result": report["result"]}, indent=1))
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
