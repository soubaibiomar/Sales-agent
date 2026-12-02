"""
tenant_channel_integrations under FORCE RLS (migration 021), found by the local pipeline's
migration validation: the table holding every tenant's channel/payment/carrier/telephony
integrations and (encrypted) webhook secrets had no Row-Level Security at all.
Runs as the least-privileged application role against real PostgreSQL.
"""
import uuid

import psycopg
import pytest

from tests.pg_target import PG_TARGET
from tests.security.test_group_a_p0_regressions import _dev_pg_url


def _sync(url: str) -> str:
    return url.replace("postgresql+psycopg://", "postgresql://")


def test_channel_integrations_are_tenant_isolated_and_routing_reveals_only_the_owner():
    try:
        app = psycopg.connect(_sync(_dev_pg_url("app")), connect_timeout=3, autocommit=False)
    except Exception:
        pytest.skip(f"PostgreSQL at {PG_TARGET} not reachable")
    su = psycopg.connect(_sync(_dev_pg_url("su")), autocommit=True)
    x = uuid.uuid4().hex[:8]
    ta, tb = f"t_cir_a_{x}", f"t_cir_b_{x}"
    asset_a, asset_b = f"+2125{x[:6]}1", f"+2125{x[:6]}2"
    try:
        for t in (ta, tb):
            su.execute("INSERT INTO tenants(id,name,slug) VALUES (%s,%s,%s)", (t, t, t))
        su.execute("INSERT INTO tenant_channel_integrations(id,tenant_id,channel_type,provider_asset_id,webhook_secret,is_active) "
                   "VALUES (%s,%s,'VOICE_SIP',%s,'ciphertext-a',true), (%s,%s,'VOICE_SIP',%s,'ciphertext-b',false)",
                   (f"tci_a_{x}", ta, asset_a, f"tci_b_{x}", tb, asset_b))
        rel = su.execute("SELECT relrowsecurity, relforcerowsecurity FROM pg_class WHERE relname='tenant_channel_integrations'").fetchone()
        assert rel == (True, True)

        with app.cursor() as cur:
            # no tenant context: nothing is visible, nothing can be written
            cur.execute("SELECT count(*) FROM tenant_channel_integrations WHERE id IN (%s,%s)", (f"tci_a_{x}", f"tci_b_{x}"))
            assert cur.fetchone()[0] == 0
            # tenant A sees only its own row, never B's secret
            cur.execute("SELECT set_config('app.current_tenant_id', %s, true)", (ta,))
            cur.execute("SELECT tenant_id, webhook_secret FROM tenant_channel_integrations WHERE id IN (%s,%s)",
                        (f"tci_a_{x}", f"tci_b_{x}"))
            assert cur.fetchall() == [(ta, "ciphertext-a")]
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                cur.execute("INSERT INTO tenant_channel_integrations(id,tenant_id,channel_type,provider_asset_id,is_active) "
                            "VALUES (%s,%s,'EMAIL',%s,true)", (f"tci_x_{x}", tb, f"forged_{x}"))
        app.rollback()
        with app.cursor() as cur:
            # pre-tenant routing returns only the owner and its active flag
            cur.execute("SELECT * FROM channel_resolve_tenant('voice_sip', %s)", (asset_a,))
            assert cur.fetchall() == [(ta, True)]
            cur.execute("SELECT * FROM channel_resolve_tenant('VOICE_SIP', %s)", (asset_b,))
            assert cur.fetchall() == [(tb, False)]
            cur.execute("SELECT * FROM channel_resolve_tenant('VOICE_SIP', %s)", (f"unknown_{x}",))
            assert cur.fetchall() == []
            cur.execute("SELECT proname FROM pg_proc WHERE proname='channel_resolve_tenant' AND prosecdef")
            assert cur.fetchone() is not None
        app.rollback()
    finally:
        su.execute("DELETE FROM tenant_channel_integrations WHERE tenant_id IN (%s,%s)", (ta, tb))
        su.execute("DELETE FROM tenants WHERE id IN (%s,%s)", (ta, tb))
        app.close()
        su.close()


def test_channel_routing_never_discloses_the_owning_tenant():
    from pathlib import Path
    src = (Path(__file__).resolve().parents[2] / "src" / "backend" / "api" / "channels.py").read_text(encoding="utf-8")
    body = src[src.index("async def verify_channel_asset_binding"):src.index("async def", src.index("async def verify_channel_asset_binding") + 10)]
    assert "resolve_channel_tenant" in body
    assert "belongs to tenant" not in body and "owner_tenant_id}'" not in body
