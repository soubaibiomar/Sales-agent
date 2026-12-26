"""
C12 commercial predictive intelligence (backend side).

unit      : point-in-time features, leakage exclusions, temporal splits, walk-forward backtest, governance floors,
            service gates (403 TRAINING_NOT_AUTHORIZED / 422 INSUFFICIENT_HISTORY), tenant-scoped run lookups,
            heuristic fallback labelling, fail-closed client, BNA provenance notes, bridge RBAC/MFA.
live-PG   : migration 027 tables under FORCE RLS as `sales_app_user` (cross-tenant invisibility, append-only run log,
            CHECK floors, attributed consent) and the RLS-context guard of the extractor.
The commercial MLOps API is replaced by a recorded fake here (labelled); the live run is scripts/c12/live_commercial_ml.py.
Lead/account rows below are a UNIT-TEST FIXTURE built in code, not customer data.
"""
from __future__ import annotations

import asyncio
import sys
import uuid
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool, StaticPool

from src.backend.core.config import settings
from src.backend.domains.analytics.forecasting import ForecastingEngine
from src.backend.ml import client as commercial_client
from src.backend.ml import features as F
from src.backend.ml import governance, service
from src.backend.models.entities import Account, Activity, Base, CommercialMlRun, Lead, SalesOrder, generate_uuid
from src.backend.sales_intel import next_action as BNA

NOW = datetime.now(timezone.utc)


# ------------------------------------------------------------------------------------------------ fixtures
@pytest.fixture
def sqlite_factory():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", poolclass=StaticPool,
                                 connect_args={"check_same_thread": False})

    async def _init():
        async with engine.begin() as c:
            await c.run_sync(Base.metadata.create_all)
    asyncio.run(_init())
    yield async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    asyncio.run(engine.dispose())


@pytest.fixture
def configured(monkeypatch):
    monkeypatch.setattr(settings, "mlops_service_url", "http://127.0.0.1:8092")
    monkeypatch.setattr(settings, "commercial_ml_tenant_key_secret", "unit-test-secret")   # test-only value
    monkeypatch.setattr(settings, "mlops_admin_api_key", "unit-test-admin")                # test-only value


class FakeCommercialApi:
    """Records requests and answers like /commercial/* (UNIT-TEST FAKE, not the live service)."""

    def __init__(self, champion=True):
        self.calls, self.champion, self.version = [], champion, 0

    async def __call__(self, method, url, *, payload, params, headers, timeout):
        self.calls.append({"method": method, "url": url, "payload": payload, "headers": dict(headers)})
        path = url.split(":8092", 1)[1]
        if path == "/commercial/train":
            self.version += 1
            body = {"gate_passed": True, "gate_reasons": [], "metrics": {"test_roc_auc": 0.81}, "baseline_metrics": {},
                    "counts": {"n_train": 1, "n_test": 1}, "feature_schema_sha256": "f" * 64,
                    "mlflow_run_id": f"run{self.version}", "mlflow_model_name": "m", "mlflow_model_version": str(self.version)}
            return httpx.Response(200, json=body)
        if path.startswith("/commercial/predict/"):
            if not self.champion:
                return httpx.Response(404, json={"detail": {"code": "NOT_FOUND_FOR_TENANT", "message": "NO_TENANT_CHAMPION"}})
            return httpx.Response(200, json={"provenance": "tenant_historical", "win_probability": 0.7, "model_version": "2",
                                             "explanation": {"drivers": [{"feature": "has_email", "direction": "positive"}]}})
        if path == "/commercial/model/promote":
            return httpx.Response(200, json={"new_champion_version": payload["version"]})
        return httpx.Response(500, json={"detail": "unexpected"})


async def _seed_leads(s, tenant, n_conv=20, n_disq=20, early=3, open_=4):
    for i in range(n_conv + n_disq + early + open_):
        created = NOW - timedelta(days=200 - i * 3)
        if i < n_conv:
            status, upd = "CONVERTED", created + timedelta(days=12)
        elif i < n_conv + n_disq:
            status, upd = "DISQUALIFIED", created + timedelta(days=15)
        elif i < n_conv + n_disq + early:
            status, upd = "CONVERTED", created + timedelta(days=2)      # decided before the prediction time
        else:
            status, upd = "NEW", created
        lid = generate_uuid()
        s.add(Lead(id=lid, tenant_id=tenant, status=status, source="REFERRAL" if i % 2 else "WEB_CHAT",
                   email="x@example.test" if status == "CONVERTED" else None, score=99, created_at=created, updated_at=upd))
        for k in range(3 if status == "CONVERTED" else 1):
            s.add(Activity(id=generate_uuid(), tenant_id=tenant, activity_type="CALL", subject="c", lead_id=lid,
                           created_at=created + timedelta(hours=5 + k)))
        # an activity AFTER the window must never count
        s.add(Activity(id=generate_uuid(), tenant_id=tenant, activity_type="MEETING", subject="late", lead_id=lid,
                       created_at=created + timedelta(days=9)))
    await s.commit()


# ------------------------------------------------------------------------------------------------ features (unit)
def test_lead_features_use_only_the_observation_window_and_no_leaky_columns():
    created = NOW - timedelta(days=30)
    lead = {"id": "l1", "status": "CONVERTED", "source": "WHATSAPP", "email": True, "phone": False, "company_name": True,
            "created_at": created, "updated_at": created + timedelta(days=20), "score": 95}
    acts = [{"activity_type": "CALL", "created_at": created + timedelta(hours=3)},
            {"activity_type": "EMAIL", "created_at": created + timedelta(days=6)},
            {"activity_type": "MEETING", "created_at": created + timedelta(days=8)}]       # outside the window
    f = F.lead_features(lead, acts, created + timedelta(days=F.LEAD_WINDOW_DAYS))
    assert f["activities_in_window"] == 2 and f["meetings_in_window"] == 0 and f["hours_to_first_activity"] == 3.0
    assert set(f) == set(F.LEAD_FEATURES)
    assert not set(F.EXCLUDED_LEAKY_LEAD_COLUMNS) & set(f)                                 # score/status never features


def test_leads_decided_before_prediction_time_are_excluded_and_split_is_temporal():
    created = NOW - timedelta(days=100)
    leads = [{"id": f"l{i}", "status": "CONVERTED" if i % 2 else "DISQUALIFIED", "source": "EMAIL", "email": True,
              "phone": True, "company_name": False, "created_at": created + timedelta(days=i),
              "updated_at": created + timedelta(days=i + (2 if i == 0 else 10))} for i in range(20)]
    leads.append({"id": "open", "status": "NEW", "source": "EMAIL", "created_at": created, "updated_at": created})
    ds = F.build_lead_dataset(leads, {}, {})
    assert ds["excluded"] == {"open_leads": 1, "decided_before_prediction_time": 1} and len(ds["rows"]) == 19
    train = [r for r in ds["rows"] if r["split"] == "train"]
    test = [r for r in ds["rows"] if r["split"] == "test"]
    assert train and test and max(r["event_ts"] for r in train) < min(r["event_ts"] for r in test)


def test_churn_training_label_windows_never_overlap_the_test_snapshot():
    test_t, train_ts = F.churn_snapshots(NOW)
    assert all(t + timedelta(days=F.CHURN_HORIZON_DAYS) <= test_t for t in train_ts)
    acc = {"id": "a", "created_at": NOW - timedelta(days=400)}
    orders = [{"created_at": NOW - timedelta(days=d), "grand_total_cents": 10_000} for d in range(5, 400, 20)]
    f = F.churn_features(acc, orders, [], [], NOW - timedelta(days=100))
    assert f["days_since_last_order"] >= 0 and set(f) == set(F.CHURN_FEATURES)
    assert f["orders_90d"] == sum(1 for o in orders if NOW - timedelta(days=190) <= o["created_at"] < NOW - timedelta(days=100))


def test_dataset_hash_is_deterministic_and_order_independent():
    rows = [{"event_ts": "2026-01-0%dT00:00:00.000000+00:00" % i, "split": "train", "label": i % 2,
             "features": {"a": float(i)}} for i in range(1, 6)]
    before = F.canonical_dataset_sha256(["a"], rows)
    assert before == F.canonical_dataset_sha256(["a"], list(reversed(rows)))
    rows[0]["label"] = 1 - rows[0]["label"]
    assert F.canonical_dataset_sha256(["a"], rows) != before                    # any label change changes the fingerprint


def test_walk_forward_backtest_is_out_of_sample_with_naive_baselines():
    series = [1000.0 + 25 * i + (300 if i % 7 in (5, 6) else 0) for i in range(70)]
    bt = ForecastingEngine.walk_forward_backtest(series)
    assert bt["status"] == "OK" and len(bt["folds"]) == 8
    assert all(f["train_days"] >= 14 for f in bt["folds"])
    assert bt["model_metrics"]["points"] == 56 and bt["naive_persistence_metrics"]["wape_pct"] is not None
    assert ForecastingEngine.walk_forward_backtest([5.0] * 10)["status"] == "INSUFFICIENT_HISTORY"


def test_heuristics_are_labelled_points_not_probabilities():
    h = F.heuristic_lead_score({**{k: 0.0 for k in F.LEAD_FEATURES}, "activities_in_window": 2, "has_email": 1,
                                "hours_to_first_activity": 3})
    assert h["heuristic_score"] == 41.0 and "not a probability" in h["explanation"]["method"]


# ------------------------------------------------------------------------------------------------ governance (unit)
@pytest.mark.asyncio
async def test_governance_fails_closed_and_floors_cannot_be_lowered(sqlite_factory):
    t = f"t-gov-{uuid.uuid4().hex[:6]}"
    async with sqlite_factory() as s:
        assert (await governance.get_policy(s, t))["ml_training_authorized"] is False
        with pytest.raises(governance.GovernanceValidationError):
            await governance.set_policy(s, t, "u1", ml_training_authorized=True, consent_version=None, thresholds={})
        with pytest.raises(governance.GovernanceValidationError, match="floor"):
            await governance.set_policy(s, t, "u1", ml_training_authorized=True, consent_version="v1",
                                        thresholds={"min_lead_closed": 10})
        p = await governance.set_policy(s, t, "u1", ml_training_authorized=True, consent_version="c12-consent-v1",
                                        thresholds={"min_roc_auc": 0.7})
        assert p["ml_training_authorized"] and p["authorized_by"] == "u1" and p["min_roc_auc"] == 0.7


# ------------------------------------------------------------------------------------------------ service (unit)
@pytest.mark.asyncio
async def test_training_gates_consent_then_history(sqlite_factory, configured, monkeypatch):
    fake = FakeCommercialApi()
    monkeypatch.setattr(commercial_client, "_send", fake)
    t = f"t-svc-{uuid.uuid4().hex[:6]}"
    async with sqlite_factory() as s:
        with pytest.raises(HTTPException) as e403:
            await service.train(s, t, "u1", "lead_scoring")
        assert e403.value.status_code == 403 and e403.value.detail["error"] == "TRAINING_NOT_AUTHORIZED"
        await governance.set_policy(s, t, "u1", ml_training_authorized=True, consent_version="v1", thresholds={})
        await _seed_leads(s, t, n_conv=4, n_disq=4)
        with pytest.raises(HTTPException) as e422:
            await service.train(s, t, "u1", "lead_scoring")
        d = e422.value.detail
        assert e422.value.status_code == 422 and d["error"] == "INSUFFICIENT_HISTORY"
        assert d["observed"]["closed_leads_usable"] == 8 and d["required"]["closed_leads_usable"] == 30
        for fam in ("churn", "forecast_backtest"):
            with pytest.raises(HTTPException) as e:
                await service.train(s, t, "u1", fam)
            assert e.value.status_code == 422 and e.value.detail["error"] == "INSUFFICIENT_HISTORY"
    assert fake.calls == []                                     # nothing reached the model service


@pytest.mark.asyncio
async def test_training_sends_only_features_and_records_an_append_only_run(sqlite_factory, configured, monkeypatch):
    fake = FakeCommercialApi()
    monkeypatch.setattr(commercial_client, "_send", fake)
    t, other = f"t-svc-{uuid.uuid4().hex[:6]}", f"t-oth-{uuid.uuid4().hex[:6]}"
    async with sqlite_factory() as s:
        await governance.set_policy(s, t, "u1", ml_training_authorized=True, consent_version="v1", thresholds={})
        await _seed_leads(s, t)
        run = await service.train(s, t, "u1", "lead_scoring")
        assert run["status"] == "trained" and run["row_count"] == 40 and run["data_source"] == "tenant_historical"
        assert run["metrics"]["observed"]["excluded"] == {"open_leads": 4, "decided_before_prediction_time": 3}
        sent = fake.calls[0]
        assert sent["headers"]["X-Selia-Tenant-ID"] == t and sent["headers"]["X-API-Key"] == \
            commercial_client.derive_tenant_key("unit-test-secret", t) and sent["headers"]["X-Admin-Key"]
        row = sent["payload"]["rows"][0]
        assert set(row) == {"event_ts", "split", "label", "features"}               # no ids / PII leave Selia
        assert sent["payload"]["dataset_sha256"] == F.canonical_dataset_sha256(sent["payload"]["feature_names"],
                                                                               sent["payload"]["rows"])
        assert all(r["features"]["meetings_in_window"] == 0 for r in sent["payload"]["rows"])  # day-9 meeting excluded
        # promotion: own version ok, unknown version 404, other tenant cannot see the run
        p = await service.promote(s, t, "u1", "lead_scoring", "1", "first champion")
        assert p["status"] == "promoted" and p["parent_run_id"] == run["run_id"]
        with pytest.raises(HTTPException) as e404:
            await service.promote(s, t, "u1", "lead_scoring", "99", "nope")
        assert e404.value.status_code == 404
        with pytest.raises(HTTPException) as cross:
            await service.promote(s, other, "u2", "lead_scoring", "1", "steal")
        assert cross.value.status_code == 404
        assert len(await service.list_runs(s, t)) == 2 and await service.list_runs(s, other) == []


@pytest.mark.asyncio
async def test_rejected_gate_version_cannot_be_promoted(sqlite_factory, configured, monkeypatch):
    monkeypatch.setattr(commercial_client, "_send", FakeCommercialApi())
    t = f"t-rej-{uuid.uuid4().hex[:6]}"
    async with sqlite_factory() as s:
        s.add(CommercialMlRun(id=generate_uuid(), tenant_id=t, model_family="lead_scoring", data_source="tenant_historical",
                              gate_passed=False, gate_reasons=["below gate"], mlflow_model_version="3",
                              status="rejected_gate", triggered_by="u1"))
        await s.commit()
        with pytest.raises(HTTPException) as e:
            await service.promote(s, t, "u1", "lead_scoring", "3", "try")
        assert e.value.status_code == 409 and e.value.detail["error"] == "QUALITY_GATE_FAILED"


@pytest.mark.asyncio
async def test_inference_without_champion_is_labelled_heuristic(sqlite_factory, configured, monkeypatch):
    monkeypatch.setattr(commercial_client, "_send", FakeCommercialApi(champion=False))
    t = f"t-heu-{uuid.uuid4().hex[:6]}"
    async with sqlite_factory() as s:
        await _seed_leads(s, t, n_conv=1, n_disq=0, early=0, open_=0)
        lead_id = (await s.execute(select(Lead.id).where(Lead.tenant_id == t))).scalar()
        out = await service.predict_lead(s, t, lead_id)
        assert out["provenance"] == "heuristic" and out["win_probability"] is None and out["heuristic_score"] > 0
        assert out["is_production_conversion_validated"] is False and out["fallback_reason"] == "NO_TENANT_CHAMPION"
        with pytest.raises(HTTPException) as nf:
            await service.predict_lead(s, "another-tenant", lead_id)                       # RLS-equivalent filter
        assert nf.value.status_code == 404


@pytest.mark.asyncio
async def test_client_fails_closed(monkeypatch):
    monkeypatch.setattr(settings, "commercial_ml_tenant_key_secret", "")
    with pytest.raises(HTTPException) as e:
        await commercial_client.call("GET", "/commercial/overview", "t1")
    assert e.value.status_code == 503
    monkeypatch.setattr(settings, "commercial_ml_tenant_key_secret", "s")
    monkeypatch.setattr(settings, "mlops_service_url", "http://127.0.0.1:8090")      # academic port: always refused
    with pytest.raises(HTTPException) as e2:
        await commercial_client.call("GET", "/commercial/overview", "t1")
    assert e2.value.status_code == 503 and "8090" in e2.value.detail
    monkeypatch.setattr(settings, "mlops_service_url", "http://127.0.0.1:1")          # nothing listens: 503, no guess
    with pytest.raises(HTTPException) as e3:
        await commercial_client.call("GET", "/commercial/overview", "t1", timeout=2)
    assert e3.value.status_code == 503


def test_bna_note_follows_the_real_provenance():
    lead = type("L", (), {"id": "l1", "status": "NEW"})()
    for prov, text in (("tenant_historical", "this tenant's promoted model"), ("heuristic", "not a probability"),
                       (None, "SYNTHETIC")):
        sig = {"win_probability": 0.6, "model_version": "2"} if prov != "heuristic" else {"heuristic_score": 40}
        if prov:
            sig["provenance"] = prov
        out = BNA._finish(lead, [], [], {"lead_score": sig}, NOW)
        s = out["predictive_signals"]["lead_score"]
        assert text in s["note"] and s["provenance"] == (prov or "synthetic_bootstrap")
        assert s["is_production_conversion_validated"] is False and text in " ".join(out["disclosures"])


# ------------------------------------------------------------------------------------------------ bridge RBAC (unit)
@pytest.mark.asyncio
async def test_bridge_admin_routes_need_ai_manage_and_mfa():
    """RBAC is asserted on the policy itself: the verified identity is injected so a 403 cannot come from the
    user lookup (an unknown user is also 403), and the response detail names the missing control."""
    from httpx import ASGITransport, AsyncClient
    from src.backend.core.auth_middleware import SecurityContext, get_security_context
    from src.backend.main import app

    def ctx(roles, mfa):
        return SecurityContext(user_id="u-rbac", tenant_id="t-rbac", email="x@example.test", roles=roles, permissions=[],
                               mfa_verified=mfa, jti="jti-rbac", correlation_id="corr-rbac")
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        for path, body in (("/api/v1/mlops/commercial/train", {"model_family": "lead_scoring"}),
                           ("/api/v1/mlops/commercial/promote", {"model_family": "lead_scoring", "version": 1}),
                           ("/api/v1/mlops/commercial/rollback", {"model_family": "lead_scoring"})):
            assert (await c.post(path, json=body)).status_code == 401
            for roles, mfa, expected in ((["sales_rep"], True, "ai:manage"), (["tenant_admin"], False, "MFA")):
                app.dependency_overrides[get_security_context] = lambda r=roles, m=mfa: ctx(r, m)
                try:
                    r = await c.post(path, json=body)
                finally:
                    app.dependency_overrides.pop(get_security_context, None)
                assert r.status_code == 403 and expected in r.text, (path, roles, mfa, r.text)
        app.dependency_overrides[get_security_context] = lambda: ctx(["sales_rep"], True)
        try:
            r = await c.put("/api/v1/mlops/governance", json={"ml_training_authorized": True})
        finally:
            app.dependency_overrides.pop(get_security_context, None)
        assert r.status_code == 403 and "ai:manage" in r.text


# ------------------------------------------------------------------------------------------------ live PostgreSQL
try:
    import psycopg
    from tests.pg_target import PG_TARGET
    ADMIN = f"postgresql://postgres:postgres_dev_password_change_in_prod@{PG_TARGET}"
    APP_ASYNC = f"postgresql+psycopg://sales_app_user:sales_app_dev_password@{PG_TARGET}"

    def _pg027() -> bool:
        try:
            with psycopg.connect(ADMIN, connect_timeout=3) as c:
                return c.execute("SELECT to_regclass('commercial_ml_runs')").fetchone()[0] is not None
        except Exception:
            return False
except ImportError:  # pragma: no cover
    def _pg027() -> bool:
        return False


@pytest.mark.skipif(not _pg027(), reason="dev PostgreSQL with migration 027 not reachable")
def test_migration_027_rls_append_only_and_floors_on_real_postgres():
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    from sqlalchemy import text
    from src.backend.ml import extraction
    a, b = f"t-c12pg-{uuid.uuid4().hex[:8]}", f"t-c12pg-{uuid.uuid4().hex[:8]}"
    with psycopg.connect(ADMIN, autocommit=True) as c:
        for x in (a, b):
            c.execute("INSERT INTO tenants (id, name, slug, is_active, created_at, updated_at) VALUES (%s,%s,%s,true,now(),now())",
                      (x, "C12 RLS test", x))

    async def run():
        engine = create_async_engine(APP_ASYNC, poolclass=NullPool)
        maker = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
        out = {}
        try:
            async with maker() as s:
                assert await extraction.verify_rls_context(s, a) is True
                await governance.set_policy(s, a, "u-a", ml_training_authorized=True, consent_version="v1", thresholds={})
                s.add(CommercialMlRun(id=generate_uuid(), tenant_id=a, model_family="lead_scoring",
                                      data_source="tenant_historical", gate_passed=True, status="trained", triggered_by="u-a"))
                await s.commit()
            async with maker() as s:                                   # tenant B sees nothing of A
                await extraction.verify_rls_context(s, b)
                out["b_runs"] = await service.list_runs(s, b)
                out["b_sees_a"] = (await s.execute(text("SELECT count(*) FROM commercial_ml_runs WHERE tenant_id=:a"), {"a": a})).scalar()
                out["b_policy"] = await governance.get_policy(s, a)
            async with maker() as s:                                   # B cannot write a row for A
                await extraction.verify_rls_context(s, b)
                try:
                    await s.execute(text("INSERT INTO commercial_ml_runs (id, tenant_id, model_family, data_source, status, triggered_by) "
                                         "VALUES (:i, :a, 'churn', 'tenant_historical', 'trained', 'x')"), {"i": generate_uuid(), "a": a})
                    out["cross_insert"] = "allowed"
                except Exception as exc:  # noqa: BLE001
                    out["cross_insert"] = type(exc).__name__
            for stmt in ("UPDATE commercial_ml_runs SET status='promoted' WHERE tenant_id=:a",
                         "DELETE FROM commercial_ml_runs WHERE tenant_id=:a",
                         "UPDATE tenant_ml_governance SET min_lead_closed=10 WHERE tenant_id=:a",
                         "UPDATE tenant_ml_governance SET consent_version=NULL WHERE tenant_id=:a"):
                async with maker() as s:
                    await extraction.verify_rls_context(s, a)
                    try:
                        await s.execute(text(stmt), {"a": a})
                        await s.commit()
                        out[stmt] = "allowed"
                    except Exception as exc:  # noqa: BLE001
                        out[stmt] = type(exc).__name__
            async with maker() as s:                                   # no tenant context: extractor refuses
                async def no_bind(session, tid):
                    return None
                orig = extraction.bind_tenant_context
                extraction.bind_tenant_context = no_bind
                try:
                    await extraction.verify_rls_context(s, a)
                    out["unbound"] = "allowed"
                except extraction.RlsContextError:
                    out["unbound"] = "refused"
                finally:
                    extraction.bind_tenant_context = orig
        finally:
            await engine.dispose()
        return out
    try:
        out = asyncio.run(run())
        assert out["b_runs"] == [] and out["b_sees_a"] == 0 and out["b_policy"]["configured"] is False
        assert out["cross_insert"] != "allowed"
        assert all(v != "allowed" for k, v in out.items() if k.startswith(("UPDATE", "DELETE"))), out
        assert out["unbound"] == "refused"
    finally:
        with psycopg.connect(ADMIN, autocommit=True) as c:
            for x in (a, b):
                c.execute("DELETE FROM tenants WHERE id = %s", (x,))
            left = c.execute("SELECT (SELECT count(*) FROM commercial_ml_runs WHERE tenant_id = ANY(%s)) + "
                             "(SELECT count(*) FROM tenant_ml_governance WHERE tenant_id = ANY(%s)) + "
                             "(SELECT count(*) FROM audit_logs WHERE tenant_id = ANY(%s))", ([a, b],) * 3).fetchone()[0]
        assert left == 0
