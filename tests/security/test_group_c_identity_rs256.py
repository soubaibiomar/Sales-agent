"""
Group C: OIDC-style RS256 identity (ADR-011).

Unit: algorithm pinning (HS256 / none / algorithm confusion), kid handling, required claims,
issuer / audience / expiry, JWKS content, MFA-pending token confinement.
Real PostgreSQL: key creation, publish-next -> promote -> retire rotation with an overlap
window, revocation, concurrent first-key creation, private keys encrypted at rest.
"""
import asyncio
import base64
import json
import time
import uuid
from datetime import timedelta

import jwt
import psycopg
import pytest
from cryptography.hazmat.primitives import serialization

from src.backend.core.config import settings
from src.backend.core.security import SecurityService
from src.backend.core.signing_keys import KeyEntry, KeyRing, decrypt_private_key, generate_key
from tests.pg_target import PG_TARGET
from tests.security.test_group_a_p0_regressions import _dev_pg_url


def _ring():
    kid, key, pub, _ = generate_key()
    r = KeyRing()
    r._keys = {kid: KeyEntry(kid=kid, state="active", public_pem=pub, private_key=key)}
    return r, kid, key, pub


def _claims(**over):
    now = int(time.time())
    c = {"sub": "u1", "tenant_id": "t1", "jti": str(uuid.uuid4()), "type": "access", "iat": now, "exp": now + 300,
         "iss": settings.jwt_issuer, "aud": settings.jwt_audience}
    c.update(over)
    return c


def _verify(r, tok):
    return r.verify(tok, audience=settings.jwt_audience, issuer=settings.jwt_issuer)


def test_tokens_are_rs256_with_kid_and_verify():
    r, kid, _, _ = _ring()
    tok = r.sign(_claims())
    h = jwt.get_unverified_header(tok)
    assert h["alg"] == "RS256" and h["kid"] == kid
    assert _verify(r, tok)["sub"] == "u1"


def test_algorithm_confusion_none_and_hs256_are_rejected():
    r, kid, _, pub = _ring()
    c = _claims()
    # HS256 "signed" with the PUBLIC key bytes (classic RS/HS confusion)
    import hashlib
    import hmac
    seg = lambda d: base64.urlsafe_b64encode(json.dumps(d).encode()).rstrip(b"=").decode()  # noqa: E731
    head = seg({"alg": "HS256", "kid": kid, "typ": "JWT"}) + "." + seg(c)
    forged = head + "." + base64.urlsafe_b64encode(hmac.new(pub, head.encode(), hashlib.sha256).digest()).rstrip(b"=").decode()
    none_tok = seg({"alg": "none", "kid": kid}) + "." + seg(c) + "."
    for bad in (forged, none_tok, jwt.encode(c, "shared-secret-" * 4, algorithm="HS256", headers={"kid": kid})):
        with pytest.raises(jwt.PyJWTError):
            _verify(r, bad)


def test_unknown_missing_retired_and_revoked_kids_are_rejected():
    r, kid, key, pub = _ring()
    other_kid, other_key, _, _ = generate_key()
    c = _claims()
    with pytest.raises(jwt.PyJWTError):   # signed by a key the ring does not know
        _verify(r, jwt.encode(c, other_key, algorithm="RS256", headers={"kid": other_kid}))
    with pytest.raises(jwt.PyJWTError):   # no kid
        _verify(r, jwt.encode(c, key, algorithm="RS256"))
    tok = r.sign(c)
    r._keys[kid].state = "revoked"
    with pytest.raises(jwt.PyJWTError):
        _verify(r, tok)
    from datetime import datetime, timezone
    r._keys[kid].state, r._keys[kid].verify_until = "retired", datetime.now(timezone.utc) - timedelta(seconds=1)
    with pytest.raises(jwt.PyJWTError):
        _verify(r, tok)


@pytest.mark.parametrize("over,err", [
    ({"exp": int(time.time()) - 1}, jwt.ExpiredSignatureError),
    ({"aud": "another-api"}, jwt.InvalidAudienceError),
    ({"iss": "https://evil.example"}, jwt.InvalidIssuerError),
])
def test_issuer_audience_and_expiry_are_enforced(over, err):
    r, *_ = _ring()
    with pytest.raises(err):
        _verify(r, r.sign(_claims(**over)))


@pytest.mark.parametrize("claim", ["exp", "iat", "iss", "aud", "sub", "jti"])
def test_required_claims(claim):
    r, *_ = _ring()
    c = _claims()
    del c[claim]
    with pytest.raises(jwt.PyJWTError):
        _verify(r, r.sign(c))


def test_jwks_publishes_only_public_material_and_verifies_independently():
    r, kid, _, _ = _ring()
    doc = r.jwks()
    assert [k["kid"] for k in doc["keys"]] == [kid]
    k = doc["keys"][0]
    assert set(k) == {"kty", "use", "alg", "kid", "n", "e"} and k["alg"] == "RS256"
    pub = jwt.algorithms.RSAAlgorithm.from_jwk(json.dumps(k))
    assert jwt.decode(r.sign(_claims()), pub, algorithms=["RS256"], audience=settings.jwt_audience)["sub"] == "u1"


def test_security_service_issues_rs256_and_mfa_pending_tokens_cannot_call_apis():
    tok, _, _ = SecurityService.create_access_token("u1", "t1", "a@b.c", ["tenant_admin"], [], token_type="mfa_pending")
    assert jwt.get_unverified_header(tok)["alg"] == "RS256"
    assert SecurityService.decode_token(tok)["type"] == "mfa_pending"
    from fastapi.testclient import TestClient
    from src.backend.main import app
    r = TestClient(app).get("/api/v1/users/me", headers={"Authorization": f"Bearer {tok}"})
    assert r.status_code == 401 and "access tokens" in r.text


def test_discovery_documents():
    from fastapi.testclient import TestClient
    from src.backend.main import app
    c = TestClient(app)
    jwks = c.get("/.well-known/jwks.json").json()
    assert jwks["keys"] and all(k["alg"] == "RS256" and "d" not in k for k in jwks["keys"])
    conf = c.get("/.well-known/openid-configuration").json()
    assert conf["issuer"] == settings.jwt_issuer and conf["id_token_signing_alg_values_supported"] == ["RS256"]


# ---------------------------------------------------------------- real PostgreSQL rotation
def _run(coro):
    return asyncio.run(coro, loop_factory=asyncio.SelectorEventLoop)


@pytest.fixture()
def keydb():
    try:
        su = psycopg.connect(_dev_pg_url("su").replace("postgresql+psycopg://", "postgresql://"), autocommit=True, connect_timeout=3)
    except Exception:
        pytest.skip(f"PostgreSQL at {PG_TARGET} not reachable")
    # The table is platform-wide: run this test on an isolated copy so live keys are untouched.
    schema = f"keytest_{uuid.uuid4().hex[:8]}"
    su.execute(f"CREATE SCHEMA {schema}")
    su.execute(f"CREATE TABLE {schema}.identity_signing_keys (LIKE public.identity_signing_keys INCLUDING ALL)")
    su.execute(f"GRANT USAGE ON SCHEMA {schema} TO sales_app_user")
    su.execute(f"GRANT SELECT, INSERT, UPDATE ON {schema}.identity_signing_keys TO sales_app_user")
    try:
        yield su, schema
    finally:
        su.execute(f"DROP SCHEMA {schema} CASCADE")
        su.close()


async def _session(schema):
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
    engine = create_async_engine(_dev_pg_url("app"), connect_args={"options": f"-c search_path={schema},public"})
    return engine, async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)


def test_rotation_publish_promote_retire_and_revoke_on_postgres(keydb):
    su, schema = keydb

    async def body():
        engine, factory = await _session(schema)
        try:
            ring = KeyRing()
            ring._development = staticmethod(lambda: False)        # production semantics
            async with factory() as s:
                await ring.load(s)                                 # first active key created
            first = ring.active().kid
            old_token = ring.sign(_claims())
            async with factory() as s:
                step = await ring.rotate(s)                        # 1. publish next only
            assert step["published_next"] and step["promoted"] is None
            async with factory() as s:
                await ring.load(s)
            assert ring.active().kid == first                      # still signing with the old key
            assert {k["kid"] for k in ring.jwks()["keys"]} == {first, step["published_next"]}
            async with factory() as s:
                step2 = await ring.rotate(s, force=True)           # 2. promote (forced: skip the 1 h wait)
            assert step2 == {"published_next": None, "promoted": step["published_next"], "retired": first}
            async with factory() as s:
                await ring.load(s)
            assert ring.active().kid == step2["promoted"]
            assert _verify(ring, old_token)["sub"] == "u1"         # overlap: old tokens still verify
            assert jwt.get_unverified_header(ring.sign(_claims()))["kid"] == step2["promoted"]
            async with factory() as s:
                assert await ring.revoke(s, first)                 # 3. compromise: revoke the old key
                await ring.load(s)
            with pytest.raises(jwt.PyJWTError):
                _verify(ring, old_token)
            assert first not in {k["kid"] for k in ring.jwks()["keys"]}
        finally:
            await engine.dispose()
    _run(body())
    rows = su.execute(f"SELECT kid, state, private_key_encrypted, public_key_pem FROM {schema}.identity_signing_keys").fetchall()
    states = sorted(r[1] for r in rows)
    assert states == ["active", "revoked"]
    for kid, state, enc, pub in rows:
        assert "PRIVATE KEY" not in (enc or "") and "BEGIN PUBLIC KEY" in pub
        if state == "active":
            pem = decrypt_private_key(kid, enc)                    # encrypted at rest, decrypts with the KEK
            assert serialization.load_pem_private_key(pem, None)
        else:
            assert enc is None                                     # no private material kept
    with pytest.raises(psycopg.errors.UniqueViolation):            # never two active keys
        su.execute(f"UPDATE {schema}.identity_signing_keys SET state='active', private_key_encrypted=NULL "
                   f"WHERE state='revoked'")


def test_concurrent_first_key_creation_converges_on_one_key(keydb):
    su, schema = keydb

    async def body():
        engine, factory = await _session(schema)
        try:
            rings = [KeyRing(), KeyRing(), KeyRing()]

            async def boot(ring):
                async with factory() as s:
                    await ring.load(s)
            await asyncio.gather(*(boot(r) for r in rings))
            kids = {r.active().kid for r in rings}
            assert len(kids) == 1
        finally:
            await engine.dispose()
    _run(body())
    assert su.execute(f"SELECT count(*) FROM {schema}.identity_signing_keys WHERE state='active'").fetchone()[0] == 1
