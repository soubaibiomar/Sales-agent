"""
Functional checks of a running ephemeral staging stack, exercised through the reverse proxy
against the exact release image (stage 20). Called by staging_verify.smoke().

A disposable identity is created directly in the staging database (tmpfs, destroyed with the
stack): two tenants, the same e-mail in both as tenant_admin with TOTP enabled. Password and
TOTP seed are random per run and never printed or written to disk. The password hash and the
encrypted TOTP seed are produced inside the API container with the application's own code and
the stack's own keys (passed on stdin).

Covers: login, MFA, TOTP replay refusal, tenant switch (member / non-member), RAG ingest and
tenant-isolated retrieval, real local AI generation, voice session + WebSocket (valid and
forged token), public web chat (staging_webchat.py), model volume read-only + SHA-256 verification, controlled failure while the
database is down (liveness vs readiness), recovery, API and proxy restart recovery, data
persisting across an API restart.
"""
import asyncio
import base64
import hashlib
import hmac
import json
import secrets
import ssl
import struct
import subprocess
import time
import uuid

import httpx

PG = ["docker", "exec", "-i", "selia-staging-postgres", "psql", "-U", "postgres", "-d", "sales_ai_db",
      "-v", "ON_ERROR_STOP=1", "-q", "-t", "-A"]


def totp(secret_b32: str, t: float = None) -> str:
    key = base64.b32decode(secret_b32.upper() + "=" * (-len(secret_b32) % 8))
    counter = int((t or time.time()) // 30)
    mac = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    o = mac[-1] & 0x0F
    return str((struct.unpack(">I", mac[o:o + 4])[0] & 0x7FFFFFFF) % 1_000_000).zfill(6)


def _run(cmd, stdin=None, timeout=120):
    r = subprocess.run(cmd, input=stdin, capture_output=True, text=True, timeout=timeout)
    return r.returncode, (r.stdout + r.stderr).strip()


def seed_identity(api_container: str) -> dict:
    """Creates the disposable identity; returns the credentials in memory only."""
    pw, seed = secrets.token_urlsafe(18), base64.b32encode(secrets.token_bytes(20)).decode().rstrip("=")
    code, outp = _run(["docker", "exec", "-i", api_container, "python", "-c",
                       "import sys,json;from src.backend.core.security import SecurityService as S;"
                       "d=json.load(sys.stdin);"
                       "print(json.dumps({'h':S.hash_password(d['pw']),'a':S.encrypt_mfa_secret(d['s']),"
                       "'b':S.encrypt_mfa_secret(d['s'])}))"], stdin=json.dumps({"pw": pw, "s": seed}))
    if code != 0:
        raise RuntimeError("could not hash the staging identity: " + outp[-300:])
    h = json.loads(outp.strip().splitlines()[-1])
    ids = {k: str(uuid.uuid4()) for k in ("ta", "tb", "tc", "ua", "ub", "uc")}
    email = f"staging-{ids['ua'][:8]}@staging.selia.example.com"
    sql = f"""
INSERT INTO tenants (id, name, slug, tier, is_active, created_at, updated_at) VALUES
 ('{ids['ta']}', 'Staging A', 'stg-a-{ids['ta'][:8]}', 'standard', true, now(), now()),
 ('{ids['tb']}', 'Staging B', 'stg-b-{ids['tb'][:8]}', 'standard', true, now(), now()),
 ('{ids['tc']}', 'Staging C', 'stg-c-{ids['tc'][:8]}', 'standard', true, now(), now());
INSERT INTO users (id, tenant_id, email, hashed_password, full_name, is_active, is_verified, mfa_enabled,
                   mfa_secret, failed_login_attempts, created_at, updated_at) VALUES
 ('{ids['ua']}', '{ids['ta']}', '{email}', '{h['h']}', 'Staging Admin', true, true, true, '{h['a']}', 0, now(), now()),
 ('{ids['ub']}', '{ids['tb']}', '{email}', '{h['h']}', 'Staging Admin', true, true, true, '{h['b']}', 0, now(), now()),
 ('{ids['uc']}', '{ids['tc']}', 'other-{ids['uc'][:8]}@staging.selia.example.com', '{h['h']}', 'Other', true, true, false, NULL, 0, now(), now());
INSERT INTO user_roles (user_id, role_id, tenant_id) VALUES
 ('{ids['ua']}', 'role_tenant_admin', '{ids['ta']}'), ('{ids['ub']}', 'role_tenant_admin', '{ids['tb']}');
"""
    code, outp = _run(PG, stdin=sql)
    if code != 0:
        raise RuntimeError("could not seed the staging identity: " + outp[-300:])
    return {"email": email, "pw": pw, "seed": seed, **ids}


def wait_status(c, path, want, deadline_s):
    end, last = time.monotonic() + deadline_s, None
    while time.monotonic() < end:
        try:
            last = c.get(path).status_code
            if last == want:
                return True, last
        except httpx.HTTPError as exc:
            last = type(exc).__name__
        time.sleep(2)
    return False, last


def run(check, base_url: str, ca_path, api_container: str, image: str) -> None:
    verify = ca_path or False
    ident = seed_identity(api_container)
    check("disposable staging identity seeded (2 tenants, TOTP)", True)
    with httpx.Client(base_url=base_url, verify=verify, timeout=30) as c:
        # ---- authentication + MFA
        r = c.post("/api/v1/auth/login", json={"email": ident["email"], "password": "wrong-password-x",
                                               "tenant_id": ident["ta"]})
        check("wrong password refused", r.status_code == 401, str(r.status_code))
        r = c.post("/api/v1/auth/login", json={"email": ident["email"], "password": ident["pw"], "tenant_id": ident["ta"]})
        body = r.json() if r.status_code == 200 else {}
        check("login requires MFA for the privileged role", body.get("mfa_required") is True and not body.get("access_token"),
              str(r.status_code))
        code = totp(ident["seed"])
        r = c.post("/api/v1/auth/mfa/verify", json={"temp_token": body.get("temp_token", ""), "mfa_code": code})
        token_a = r.json().get("access_token") if r.status_code == 200 else None
        check("TOTP verification issues an access token", bool(token_a), str(r.status_code))
        r2 = c.post("/api/v1/auth/login", json={"email": ident["email"], "password": ident["pw"], "tenant_id": ident["ta"]})
        r2 = c.post("/api/v1/auth/mfa/verify", json={"temp_token": r2.json().get("temp_token", ""), "mfa_code": code})
        check("replayed TOTP code refused", r2.status_code in (401, 403), str(r2.status_code))
        ha = {"Authorization": f"Bearer {token_a}"}
        r = c.get("/api/v1/tenants/current", headers=ha)
        check("authenticated tenant is A", r.status_code == 200 and r.json().get("id") == ident["ta"], str(r.status_code))

        # ---- RS256 identity (ADR-011): verified independently with the published JWKS
        import jwt as _jwt
        jwks = c.get("/.well-known/jwks.json")
        hdr = _jwt.get_unverified_header(token_a or "e30.e30.")
        try:
            key = next(k for k in jwks.json()["keys"] if k["kid"] == hdr.get("kid"))
            claims = _jwt.decode(token_a, _jwt.algorithms.RSAAlgorithm.from_jwk(json.dumps(key)), algorithms=["RS256"],
                                 audience="sales-ai-api", issuer="sales-ai-platform")
            independent = claims.get("tenant_id") == ident["ta"] and claims.get("mfa_verified") is True
        except Exception as exc:  # noqa: BLE001
            independent, key = False, None
            hdr["error"] = f"{type(exc).__name__}: {exc}"[:120]
        check("access token is RS256 with a kid published in /.well-known/jwks.json and verifies independently",
              hdr.get("alg") == "RS256" and independent and all("d" not in k for k in jwks.json().get("keys", [])),
              f"alg={hdr.get('alg')} kid={hdr.get('kid')} keys={len(jwks.json().get('keys', []))} {hdr.get('error', '')}")
        payload_b64 = token_a.split(".")[1] if token_a else ""
        seg = lambda d: base64.urlsafe_b64encode(json.dumps(d).encode()).rstrip(b"=").decode()  # noqa: E731
        forged_hs = None
        if key:
            pub_pem = _jwt.algorithms.RSAAlgorithm.from_jwk(json.dumps(key)).public_bytes(
                __import__("cryptography.hazmat.primitives.serialization", fromlist=["Encoding"]).Encoding.PEM,
                __import__("cryptography.hazmat.primitives.serialization", fromlist=["PublicFormat"]).PublicFormat.SubjectPublicKeyInfo)
            head = seg({"alg": "HS256", "kid": hdr.get("kid"), "typ": "JWT"}) + "." + payload_b64
            forged_hs = head + "." + base64.urlsafe_b64encode(hmac.new(pub_pem, head.encode(), hashlib.sha256).digest()).rstrip(b"=").decode()
        forged_none = seg({"alg": "none", "kid": hdr.get("kid")}) + "." + payload_b64 + "."
        codes = [c.get("/api/v1/tenants/current", headers={"Authorization": f"Bearer {t}"}).status_code
                 for t in (forged_hs or "x.y.z", forged_none)]
        check("algorithm confusion (HS256 keyed with the public key) and alg=none refused", codes == [401, 401], str(codes))
        r = c.post("/api/v1/auth/login", json={"email": ident["email"], "password": ident["pw"], "tenant_id": ident["ta"]})
        pending = r.json().get("temp_token", "") if r.status_code == 200 else ""
        r = c.get("/api/v1/tenants/current", headers={"Authorization": f"Bearer {pending}"})
        check("MFA-pending token (password only) cannot call the API", r.status_code == 401, str(r.status_code))

        # ---- tenant switching
        r = c.post("/api/v1/tenants/switch", headers=ha, json={"target_tenant_id": ident["tc"]})
        check("switch to a non-member tenant refused", r.status_code == 403, str(r.status_code))
        r = c.post("/api/v1/tenants/switch", headers=ha,
                   json={"target_tenant_id": ident["tb"], "mfa_code": totp(ident["seed"])})
        token_b = r.json().get("access_token") if r.status_code == 200 else None
        hb = {"Authorization": f"Bearer {token_b}"}
        r = c.get("/api/v1/tenants/current", headers=hb)
        check("switch to member tenant B", bool(token_b) and r.status_code == 200 and r.json().get("id") == ident["tb"],
              str(r.status_code))

        # ---- RAG (real embeddings), tenant isolation
        marker = f"SELIA-STG-{secrets.token_hex(4)}"
        r = c.post("/api/v1/ai/rag/documents", headers=ha, timeout=180, json={
            "title": "Garantie staging", "acl_roles": ["public", "tenant_admin"],
            "content": f"La garantie {marker} couvre les panneaux solaires pendant 24 mois a partir de la livraison."})
        doc_id = r.json().get("id") if r.status_code in (200, 201) else None
        check("RAG document ingested (tenant A)", bool(doc_id), f"{r.status_code} {r.text[:120] if not doc_id else ''}")
        r = c.post("/api/v1/ai/rag/query", headers=ha, timeout=120, json={"query": f"garantie {marker} panneaux"})
        hits_a = [h.get("document_id") for h in r.json()] if r.status_code == 200 else []
        check("RAG retrieval finds the document in tenant A", doc_id in hits_a, str(r.status_code))
        r = c.post("/api/v1/ai/rag/query", headers=hb, timeout=120, json={"query": f"garantie {marker} panneaux"})
        hits_b = [h.get("document_id") for h in r.json()] if r.status_code == 200 else None
        check("RAG retrieval in tenant B cannot see tenant A's document",
              hits_b is not None and doc_id not in hits_b, str(r.status_code))

        # ---- real local AI inference through the API
        t0 = time.monotonic()
        r = c.post("/api/v1/ai/generate", headers=ha, timeout=300, json={
            "tenant_id": "ignored-server-sets-it", "prompt": "Reponds par un seul mot: bonjour.", "max_tokens": 16})
        g = r.json() if r.status_code == 200 else {}
        check("real AI generation (local Ollama, 4B)", g.get("status") == "SUCCESS" and g.get("provider", "").lower() != "mock"
              and bool(g.get("content")), f"{r.status_code} {g.get('provider')}/{g.get('model')} "
              f"{round(time.monotonic() - t0, 1)}s {g.get('error_message') or ''}"[:160])

        # ---- voice session + WebSocket through the proxy
        r = c.post("/api/v1/voice/sessions", headers=ha, json={"voice_mode": "CUSTOMER", "channel_type": "WEB_VOICE",
                                                               "language": "fr-FR", "recording_consent": True})
        sess = r.json() if r.status_code == 201 else {}
        check("voice session created with a signed token", bool(sess.get("session_token")), str(r.status_code))
        ws_ok, ws_forged = asyncio.run(_ws_checks(base_url, ca_path, sess.get("session_id", "x"), sess.get("session_token", "")))
        check("voice WebSocket upgrade + SESSION_INITIALIZED through the proxy", ws_ok[0], ws_ok[1])
        check("voice WebSocket with a forged token refused", ws_forged[0], ws_forged[1])

        # ---- public web chat (controls 16, 21, 28, 34)
        import staging_webchat
        staging_webchat.run(check, c, PG, ident["ta"], api_container)

    # ---- model volume: read-only for the app, SHA-256 verified
    code, outp = _run(["docker", "exec", api_container, "sh", "-c", "touch /models/current/x 2>&1; echo rc=$?"])
    check("speech model volume is read-only inside the API", "rc=0" not in outp, outp[-80:])
    from model_volume import verify_volume
    ok, detail = verify_volume("selia-staging-models", image)
    check("speech model volume matches the pinned SHA-256 manifest", ok, detail[-160:])

    # ---- readiness vs liveness, dependency loss and recovery, restarts
    def in_container(path):
        code, outp = _run(["docker", "exec", api_container, "python", "-c",
                           "import urllib.request as u,urllib.error as e\n"
                           f"try: print(u.urlopen('http://127.0.0.1:8000{path}', timeout=10).status)\n"
                           "except e.HTTPError as x: print(x.code)"], timeout=30)
        return outp.strip().splitlines()[-1] if outp.strip() else "?"

    with httpx.Client(base_url=base_url, verify=verify, timeout=20) as c:
        _run(["docker", "pause", "selia-staging-postgres"], timeout=60)  # unresponsive DB, tmpfs data kept
        try:
            t0 = time.monotonic()
            ready = in_container("/ready")
            check("database unresponsive: API /ready answers 503 within its deadline (no hang)",
                  ready == "503", f"{ready} in {round(time.monotonic() - t0, 1)}s")
            live = in_container("/health")
            check("database unresponsive: API /health liveness stays 200 (process not restarted)", live == "200", live)
            ok, last = wait_status(c, "/app/login.html", 503, 45)
            r = c.get("/app/login.html")
            check("database unresponsive: proxy takes the API out of rotation (controlled 503, no hang)",
                  ok and r.status_code == 503, f"{last}; HSTS on 503: {'strict-transport-security' in r.headers}")
        finally:
            _run(["docker", "unpause", "selia-staging-postgres"], timeout=60)
        ok, last = wait_status(c, "/ready", 200, 120)
        check("database responsive again: proxy routes and /ready recovers to 200", ok, str(last))

        t0 = time.monotonic()
        _run(["docker", "restart", "-t", "10", api_container], timeout=120)
        ok, last = wait_status(c, "/ready", 200, 150)
        check("API restart: ready again through the proxy", ok, f"{last} after {round(time.monotonic() - t0)}s")

    t0 = time.monotonic()
    _run(["docker", "restart", "-t", "10", "selia-staging-proxy"], timeout=120)
    # Staging keeps Caddy's data on tmpfs: a restarted proxy has a new local CA; fetch it again.
    pem, end = "", time.monotonic() + 60
    while time.monotonic() < end and "BEGIN CERTIFICATE" not in pem:
        _, pem = _run(["docker", "exec", "selia-staging-proxy", "cat", "/data/caddy/pki/authorities/local/root.crt"])
        time.sleep(2)
    import os
    import tempfile
    ca2 = os.path.join(tempfile.mkdtemp(prefix="selia-ca2-"), "root.crt")
    with open(ca2, "w", encoding="ascii") as fh:
        fh.write(pem[pem.index("-----BEGIN"):] if "BEGIN CERTIFICATE" in pem else "")
    with httpx.Client(base_url=base_url, verify=ca2 if "BEGIN CERTIFICATE" in pem else False, timeout=20) as c:
        ok, last = wait_status(c, "/health", 200, 90)
        r = c.get("/app/login.html") if ok else None
        check("proxy restart: routes again with security headers", ok and r is not None and
              "strict-transport-security" in r.headers and "content-security-policy" in r.headers,
              f"{last} after {round(time.monotonic() - t0)}s")

        # persistence across the restarts (PostgreSQL data survived API + proxy restarts and the pause)
        r = c.post("/api/v1/auth/login", json={"email": ident["email"], "password": ident["pw"], "tenant_id": ident["ta"]})
        tmp = r.json().get("temp_token", "") if r.status_code == 200 else ""
        r = c.post("/api/v1/auth/mfa/verify", json={"temp_token": tmp, "mfa_code": totp(ident["seed"])})
        tok = r.json().get("access_token") if r.status_code == 200 else None
        docs = c.get("/api/v1/ai/rag/documents", headers={"Authorization": f"Bearer {tok}"}) if tok else None
        check("data persists across API/proxy restarts and the database outage (login + RAG document)",
              docs is not None and docs.status_code == 200 and any(d.get("id") == doc_id for d in docs.json()),
              str(docs.status_code if docs is not None else r.status_code))
        # Last: F-29 shared brute-force limits through the proxy, on the release image.
        import sys
        from common import ROOT
        sys.path.insert(0, str(ROOT))
        from src.backend.core.rate_limit import AUTH_FAILURES_PER_IP_SUBJECT
        victim = f"nobody-{secrets.token_hex(3)}@staging.selia.example.com"
        bad = {"email": victim, "password": "wrong-password-1"}
        # Every attempt forges a different X-Forwarded-For / X-Real-IP / Forwarded: if the
        # API trusted client-supplied headers, each attempt would look like a new client and
        # the cap would never trigger.
        codes = []
        for i in range(AUTH_FAILURES_PER_IP_SUBJECT + 1):
            spoof = f"203.0.113.{i + 1}"
            codes.append(c.post("/api/v1/auth/login", json=bad, headers={
                "X-Forwarded-For": spoof, "X-Real-IP": spoof, "Forwarded": f"for={spoof}"}).status_code)
        last = c.post("/api/v1/auth/login", json=bad)
        _, logs = _run(["docker", "logs", "--since", "30m", api_container])
        check("failed-login cap per client+account through the proxy (429 + Retry-After), spoofed forwarding headers ignored",
              codes[-1] == 429 and set(codes[:-1]) == {401} and last.status_code == 429
              and last.headers.get("retry-after") == "300" and "Redis unavailable for rate limiting" not in logs,
              f"codes={codes} retry-after={last.headers.get('retry-after')}")
        other = c.post("/api/v1/auth/login", json={"email": f"colleague-{secrets.token_hex(3)}@staging.selia.example.com",
                                                    "password": "wrong-password-1"})
        check("another account from the same client IP is not locked out (shared-NAT safety)",
              other.status_code == 401, str(other.status_code))
        # A second, independent process (not the serving worker) reads the same counters from
        # Redis: the limit is shared across workers, keys are hashed and they expire.
        probe = chr(10).join([
            "import asyncio,json,os,redis.asyncio as r",
            "async def m():",
            " c=r.Redis.from_url(os.environ['REDIS_URL'])",
            " out=[]",
            " async for k in c.scan_iter(match='selia:rl:*:auth-failures*'):",
            "  out.append([k.decode(),int(await c.get(k) or 0),await c.ttl(k)])",
            " print(json.dumps(out))",
            "asyncio.run(m())"])
        code, outp = _run(["docker", "exec", api_container, "python", "-c", probe])
        try:
            keys = json.loads(outp.strip().splitlines()[-1])
        except (ValueError, IndexError):
            keys = []
        subj = [k for k in keys if ":auth-failures-subject:" in k[0]]
        check("counters live in Redis, visible to an independent process, hashed identifiers, 0 < TTL <= 300 s",
              code == 0 and any(v == AUTH_FAILURES_PER_IP_SUBJECT for _, v, _ in subj)
              and all(0 < t <= 300 for _, _, t in keys) and not any(victim in k for k, _, _ in keys)
              and not any("203.0.113" in k for k, _, _ in keys),
              f"{len(keys)} keys, subject counts {[v for _, v, _ in subj]}, ttls {[t for _, _, t in keys][:4]}")
        # Redis outage: fail_closed refuses authentication (503 + Retry-After), never unmetered.
        _run(["docker", "stop", "-t", "5", "selia-staging-redis"], timeout=60)
        try:
            down = c.post("/api/v1/auth/login", json={"email": ident["email"], "password": ident["pw"], "tenant_id": ident["ta"]})
            check("Redis down: authentication refused with 503 + Retry-After (fail_closed, no silent local fallback)",
                  down.status_code == 503 and down.headers.get("retry-after") == "30", str(down.status_code))
        finally:
            _run(["docker", "start", "selia-staging-redis"], timeout=60)
        t0, rec = time.monotonic(), None
        while time.monotonic() - t0 < 60:
            rec = c.post("/api/v1/auth/login", json={"email": ident["email"], "password": ident["pw"], "tenant_id": ident["ta"]})
            if rec.status_code == 200:
                break
            time.sleep(2)
        check("Redis restarted: authentication recovers automatically",
              rec is not None and rec.status_code == 200, f"{rec.status_code if rec else None} after {round(time.monotonic() - t0)}s")
    import shutil
    shutil.rmtree(os.path.dirname(ca2), ignore_errors=True)


async def _ws_checks(base_url, ca_path, session_id, token):
    import websockets
    ctx = ssl.create_default_context(cafile=ca_path) if ca_path else ssl._create_unverified_context()  # noqa: S323
    ws_base = base_url.replace("https://", "wss://")
    good = (False, "")
    try:
        async with websockets.connect(f"{ws_base}/api/v1/voice/ws/{session_id}?token={token}", ssl=ctx,
                                      open_timeout=20) as ws:
            msg = json.loads(await asyncio.wait_for(ws.recv(), 20))
            good = (msg.get("type") == "SESSION_INITIALIZED", msg.get("type", ""))
    except Exception as exc:  # noqa: BLE001
        good = (False, f"{type(exc).__name__}: {exc}"[:150])
    forged = (False, "")
    try:
        async with websockets.connect(f"{ws_base}/api/v1/voice/ws/{session_id}?token=forged.token", ssl=ctx,
                                      open_timeout=20) as ws:
            await asyncio.wait_for(ws.recv(), 10)
            forged = (False, "forged token accepted")
    except websockets.exceptions.ConnectionClosed as exc:
        code = exc.rcvd.code if exc.rcvd else None
        forged = (code == 4401, f"close {code}")
    except websockets.exceptions.InvalidStatus as exc:
        # Closed before accept: Starlette answers the upgrade with HTTP 403 (no socket opened).
        forged = (exc.response.status_code == 403, f"HTTP {exc.response.status_code} (refused before accept)")
    except Exception as exc:  # noqa: BLE001
        forged = (False, f"{type(exc).__name__}: {exc}"[:150])
    return good, forged
