"""Live Docker Compose verification: FastAPI, MLflow, Feast, Prometheus, Grafana, and restart recovery."""

from __future__ import annotations

import json
import subprocess
import time
from pathlib import Path

import httpx

BASE = "http://127.0.0.1:8090"
API_KEY = "selia-academic-stack-key-2026"
ADMIN_KEY = "selia-academic-admin-key-2026"
H_ATLAS = {"X-API-Key": API_KEY, "X-Tenant-ID": "tenant-atlas"}
H_ACME = {"X-API-Key": API_KEY, "X-Tenant-ID": "tenant-acme"}
H_ADMIN = {"X-API-Key": API_KEY, "X-Admin-Key": ADMIN_KEY, "X-Tenant-ID": "tenant-atlas"}


def main() -> None:
    evidence: dict = {}
    with httpx.Client(timeout=20.0) as c:
        # 1. Health & Ready
        assert c.get(f"{BASE}/health").json()["status"] == "HEALTHY"
        ready = c.get(f"{BASE}/ready").json()
        assert ready["status"] == "READY"
        champ = ready["champion"]
        print(f"[1] Container /ready: {champ['model_name']} v{champ['version']} ({champ['algorithm']})")
        evidence["champion"] = champ

        # 2. Auth enforcement (401 without key, 403 admin without admin key)
        payload = {
            "lead_id": "DOCKER-LEAD-1",
            "estimated_amount_mad": 110000.0,
            "discount_pct": 7.5,
            "interactions_count": 10,
            "response_time_hours": 1.2,
            "days_in_stage": 5,
            "account_tenure_months": 24,
            "has_voice_contact": 1,
            "channel": "voice",
            "segment": "enterprise",
            "region": "casablanca",
        }
        assert c.post(f"{BASE}/predict", json=payload).status_code == 401
        assert c.post(f"{BASE}/model/rollback", json={"reason": "unauth"}, headers=H_ATLAS).status_code == 403
        print("[2] Auth & Admin RBAC enforced (401 + 403)")

        # 3. Predictions + idempotency + Feast + cross-tenant isolation + forecast + churn
        latencies_ms = []
        for i in range(10):
            t0 = time.perf_counter()
            r = c.post(
                f"{BASE}/predict",
                json={**payload, "lead_id": f"DOCKER-LEAD-{i}"},
                headers={**H_ATLAS, "Idempotency-Key": f"dk-run-{int(time.time())}-{i}"},
            )
            assert r.status_code == 200, r.text
            latencies_ms.append(round((time.perf_counter() - t0) * 1000, 2))

        idem_key = f"dk-replay-{int(time.time())}"
        r_first = c.post(f"{BASE}/predict", json=payload, headers={**H_ATLAS, "Idempotency-Key": idem_key})
        r_replay = c.post(f"{BASE}/predict", json=payload, headers={**H_ATLAS, "Idempotency-Key": idem_key})
        assert r_first.status_code == 200 and r_replay.json()["idempotent_replay"] is True
        assert r_first.json()["prediction_id"] == r_replay.json()["prediction_id"]

        t_feast = time.perf_counter()
        feast_ok = c.post(f"{BASE}/predict/by-lead", json={"lead_id": "LEAD-10000"}, headers=H_ATLAS)
        feast_ms = round((time.perf_counter() - t_feast) * 1000, 2)
        assert feast_ok.status_code == 200 and feast_ok.json()["feature_source"] == "feast_online"
        feast_cross = c.post(f"{BASE}/predict/by-lead", json={"lead_id": "LEAD-10000"}, headers=H_ACME)
        assert feast_cross.status_code == 404

        fc = c.post(
            f"{BASE}/predict/forecast",
            json={
                "day_of_week": 2,
                "day_of_month": 15,
                "month": 11,
                "lag_1": 72000,
                "lag_7": 69500,
                "rolling_mean_7": 71000,
                "active_quotes": 32,
            },
            headers=H_ATLAS,
        )
        assert fc.status_code == 200
        ch = c.post(
            f"{BASE}/predict/churn",
            json={
                "account_id": "ACC-1",
                "orders_last_90d": 1,
                "revenue_last_90d_mad": 8500,
                "days_since_last_order": 75,
                "support_tickets_90d": 6,
                "avg_payment_delay_days": 22.0,
                "account_tenure_months": 8,
            },
            headers=H_ATLAS,
        )
        assert ch.status_code == 200
        mean_ms = round(sum(latencies_ms) / len(latencies_ms), 2)
        p95_ms = sorted(latencies_ms)[int(len(latencies_ms) * 0.95) - 1]
        print(
            f"[3] Container predictions OK | mean={mean_ms}ms p95={p95_ms}ms | feast={feast_ms}ms | "
            f"forecast={fc.json()['predicted_daily_revenue_mad']} MAD | churn={ch.json()['churn_probability_30d']}"
        )
        evidence["latency_ms"] = {"samples": len(latencies_ms), "mean": mean_ms, "p95": p95_ms, "feast_online": feast_ms}

        # 4. Ground truth + delayed eval + drift simulation
        gt = c.post(f"{BASE}/ground-truth", json={"prediction_id": r_first.json()["prediction_id"], "actual_label": 1}, headers=H_ATLAS)
        assert gt.status_code == 200
        delayed = c.get(f"{BASE}/evaluation/delayed", headers=H_ATLAS).json()
        assert delayed["labeled_count"] >= 1
        drift = c.post(f"{BASE}/monitoring/drift/simulate", headers=H_ADMIN).json()
        assert drift["overall_drift_alert"] is True
        print(f"[4] Delayed eval & drift OK | max_psi={drift['custom_controls']['max_psi']}")

        # 5. Live rollback changes active model used for inference, then re-promote
        orig_v = str(champ["version"])
        rb = c.post(f"{BASE}/model/rollback", json={"reason": "Docker live rollback check"}, headers=H_ADMIN).json()
        rb_ver = str(rb["active_champion_version"])
        assert rb_ver != orig_v
        pred_after_rb = c.post(f"{BASE}/predict", json={**payload, "lead_id": "DOCKER-RB-CHECK"}, headers=H_ATLAS).json()
        assert str(pred_after_rb["model_version"]) == rb_ver
        c.post(f"{BASE}/model/promote", json={"target_version": orig_v, "reason": "Restore verified champion"}, headers=H_ADMIN)
        print(f"[5] Live Rollback verified: v{orig_v} -> v{rb_ver} (served in /predict) -> restored v{orig_v}")
        evidence["rollback"] = {"from": orig_v, "to": rb_ver, "restored": orig_v}

        # 6. Prometheus live scraping + PromQL metric check
        time.sleep(11)
        targets = c.get("http://127.0.0.1:9091/api/v1/targets").json()["data"]["activeTargets"]
        assert any(t["labels"].get("job") == "selia-mlops-api" and t["health"] == "up" for t in targets)
        prom_q = c.get("http://127.0.0.1:9091/api/v1/query", params={"query": "sum(selia_mlops_predictions_total)"}).json()
        prom_val = float(prom_q["data"]["result"][0]["value"][1])
        assert prom_val >= 11
        print(f"[6] Prometheus target UP & scraped selia_mlops_predictions_total={prom_val}")
        evidence["prometheus_predictions_total"] = prom_val

        # 7. Grafana live health + provisioned dashboard check
        gh = c.get("http://127.0.0.1:3030/api/health").json()
        assert gh["database"] == "ok"
        gd = c.get("http://127.0.0.1:3030/api/dashboards/uid/selia-mlops-overview", auth=("admin", "SeliaGrafana!2026"))
        assert gd.status_code == 200
        dash_title = gd.json()["dashboard"]["title"]
        print(f"[7] Grafana UP & provisioned dashboard loaded: {dash_title}")
        evidence["grafana_dashboard"] = dash_title

    # 8. Container restart recovery + SQLite persistence
    subprocess.run(["docker", "restart", "selia-mlops-api"], check=True, stdout=subprocess.DEVNULL)
    recovered = False
    for _ in range(25):
        time.sleep(1)
        try:
            r = httpx.get(f"{BASE}/ready", timeout=2.0)
            if r.status_code == 200:
                recovered = True
                break
        except Exception:
            pass
    assert recovered, "selia-mlops-api did not recover after restart"
    hist = httpx.get(f"{BASE}/predictions?limit=50", headers=H_ATLAS, timeout=5.0).json()
    assert hist["count"] >= 11
    print(f"[8] Container restart recovery PASS: /ready OK & SQLite persisted {hist['count']} predictions")
    evidence["restart_recovery"] = {"recovered": True, "persisted_predictions": hist["count"]}

    out = Path(__file__).resolve().parents[2] / "evidence" / "academic-mlops" / "compose_verification.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(evidence, indent=2), encoding="utf-8")
    print(f"[DONE] Evidence saved to {out}")


if __name__ == "__main__":
    main()
