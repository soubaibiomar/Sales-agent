"""
RS256 token signing keys with rotation and a JWKS document (Group C: OIDC/RS256 identity).

The platform is its own local OpenID-style issuer (ADR-011): access, refresh and MFA-pending
tokens are signed RS256 with a key identified by `kid`; any verifier (API workers, the voice
gateway, a future external IdP bridge) checks them with the public keys published at
/.well-known/jwks.json. No cloud identity service is involved.

Key storage: table identity_signing_keys (migration 023), shared by every API worker and the
worker process. Private keys are stored AES-256-GCM encrypted with a key derived from
JWT_SECRET_KEY (an existing required secret; it no longer signs tokens), kid as associated
data. Public keys are stored in clear.

Lifecycle (one row per key):
  next     published in JWKS, verifies nothing yet, signs nothing   (pre-publication)
  active   the single signing key; published; verifies
  retired  no longer signs; published and verifies until verify_until (= retirement +
           the longest token lifetime), then drops out of JWKS
  revoked  compromised: never verifies again, removed from JWKS immediately
Rotation (rotate_if_due, run by the worker; or `python -m src.backend.core.signing_keys rotate`):
  publish a `next` key at least PUBLISH_AHEAD before promotion so caches holding the JWKS
  already know it, then promote next -> active and active -> retired atomically.

Verification is strict: alg must be exactly RS256 (HS256 / none / algorithm-confusion
rejected), the header must carry a known, usable kid, and iss, aud, exp, iat, sub, jti and
type are required.

Without a database (unit tests in a development environment) an ephemeral in-process key is
generated; outside development the key ring fails closed until it has loaded its keys.
"""
import asyncio
import base64
import hashlib
import logging
import os
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

logger = logging.getLogger("SalesAI.SigningKeys")

ALGORITHM = "RS256"
KEY_BITS = 3072
REFRESH_INTERVAL_S = 60.0
UNKNOWN_KID_REFRESH_MIN_S = 5.0
PUBLISH_AHEAD = timedelta(hours=1)
REQUIRED_CLAIMS = ["exp", "iat", "iss", "aud", "sub", "jti"]


class SigningKeyUnavailable(RuntimeError):
    """No usable signing key: the issuer fails closed."""


@dataclass
class KeyEntry:
    kid: str
    state: str
    public_pem: bytes
    private_key: Any = None
    verify_until: Optional[datetime] = None
    activated_at: Optional[datetime] = None

    @property
    def public_key(self):
        return serialization.load_pem_public_key(self.public_pem)

    def verifies(self, now: datetime) -> bool:
        if self.state == "active":
            return True
        if self.state == "retired":
            return self.verify_until is None or now < self.verify_until
        return False

    def published(self, now: datetime) -> bool:
        return self.state == "next" or self.verifies(now)


def _kek() -> bytes:
    from src.backend.core.config import settings
    return hashlib.sha256(b"selia-jwt-signing-kek-v1|" + settings.jwt_secret_key.encode("utf-8")).digest()


def encrypt_private_key(kid: str, pem: bytes) -> str:
    nonce = os.urandom(12)
    return "v1:" + base64.b64encode(nonce + AESGCM(_kek()).encrypt(nonce, pem, kid.encode())).decode()


def decrypt_private_key(kid: str, blob: str) -> bytes:
    raw = base64.b64decode(blob.split(":", 1)[1])
    return AESGCM(_kek()).decrypt(raw[:12], raw[12:], kid.encode())


def generate_key() -> tuple:
    """Returns (kid, private_key, public_pem, private_pem)."""
    key = rsa.generate_private_key(public_exponent=65537, key_size=KEY_BITS)
    public_pem = key.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
    private_pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                    serialization.NoEncryption())
    kid = datetime.now(timezone.utc).strftime("%Y%m%d") + "-" + hashlib.sha256(public_pem).hexdigest()[:12]
    return kid, key, public_pem, private_pem


def _b64u(n: int) -> str:
    return base64.urlsafe_b64encode(n.to_bytes((n.bit_length() + 7) // 8, "big")).rstrip(b"=").decode()


class KeyRing:
    def __init__(self):
        self._keys: Dict[str, KeyEntry] = {}
        self._lock = threading.RLock()
        self._loaded_at = 0.0
        self._last_unknown_refresh = 0.0
        self._from_db = False
        self._ephemeral = False

    # ------------------------------------------------------------------ loading
    def _apply_rows(self, rows: List[Any]) -> None:
        keys = {}
        for r in rows:
            priv = None
            if r.state in ("active", "next") and r.private_key_encrypted:
                priv = serialization.load_pem_private_key(decrypt_private_key(r.kid, r.private_key_encrypted), None)
            keys[r.kid] = KeyEntry(kid=r.kid, state=r.state, public_pem=r.public_key_pem.encode(),
                                   private_key=priv, verify_until=r.verify_until, activated_at=r.activated_at)
        with self._lock:
            if self._development():
                # Development/test only: tokens already signed with the in-process key keep
                # verifying after the database keys load (they never sign again).
                for k in self._keys.values():
                    if k.kid not in keys and k.state != "revoked":
                        keys[k.kid] = KeyEntry(kid=k.kid, state="retired", public_pem=k.public_pem)
            self._keys, self._loaded_at, self._from_db, self._ephemeral = keys, time.monotonic(), True, False

    async def load(self, session=None, create_if_empty: bool = True) -> None:
        """Loads every key from PostgreSQL (and creates the first active key if none exists)."""
        from sqlalchemy import select
        from src.backend.models.entities import IdentitySigningKey
        own = session is None
        if own:
            from src.backend.core.database import AsyncSessionLocal
            session = AsyncSessionLocal()
        try:
            rows = (await session.execute(select(IdentitySigningKey))).scalars().all()
            if create_if_empty and not any(r.state == "active" for r in rows):
                from sqlalchemy.exc import IntegrityError
                try:
                    await self._insert(session, "active")
                    await session.commit()
                except IntegrityError:
                    # Another worker created the first active key at the same moment (unique
                    # partial index): use theirs.
                    await session.rollback()
                rows = (await session.execute(select(IdentitySigningKey))).scalars().all()
            self._apply_rows(rows)
        finally:
            if own:
                await session.close()

    async def refresh_if_stale(self, max_age_s: float = REFRESH_INTERVAL_S) -> None:
        if self._from_db and time.monotonic() - self._loaded_at < max_age_s:
            return
        try:
            await self.load()
        except Exception as exc:  # noqa: BLE001
            if self._from_db:
                logger.warning(f"signing key refresh failed, keeping the cached key ring: {exc}")
            elif not self._development():
                logger.error(f"signing keys unavailable: {exc}")

    async def ensure_kid(self, token: str) -> None:
        """Before verifying: an unknown kid (fresh rotation in another worker) triggers one
        rate-limited reload."""
        try:
            kid = jwt.get_unverified_header(token).get("kid")
        except jwt.PyJWTError:
            return
        if kid and kid not in self._keys and time.monotonic() - self._last_unknown_refresh > UNKNOWN_KID_REFRESH_MIN_S:
            self._last_unknown_refresh = time.monotonic()
            await self.refresh_if_stale(max_age_s=0)
        else:
            await self.refresh_if_stale()

    @staticmethod
    def _development() -> bool:
        from src.backend.core.config import settings
        return settings.is_development

    def _ensure_usable(self) -> None:
        if self._keys:
            return
        if self._development():
            kid, key, pub, _ = generate_key()
            with self._lock:
                if not self._keys:
                    self._keys = {kid: KeyEntry(kid=kid, state="active", public_pem=pub, private_key=key)}
                    self._ephemeral = True
                    logger.warning("No signing keys loaded: using an EPHEMERAL in-process RS256 key (development only).")
            return
        raise SigningKeyUnavailable("RS256 signing keys are not loaded; refusing to issue or accept tokens.")

    # ------------------------------------------------------------------ sign / verify
    def active(self) -> KeyEntry:
        self._ensure_usable()
        act = [k for k in self._keys.values() if k.state == "active" and k.private_key is not None]
        if len(act) != 1:
            raise SigningKeyUnavailable(f"expected exactly one active signing key, found {len(act)}")
        return act[0]

    def sign(self, payload: Dict[str, Any]) -> str:
        key = self.active()
        return jwt.encode(payload, key.private_key, algorithm=ALGORITHM, headers={"kid": key.kid, "typ": "JWT"})

    def verify(self, token: str, audience: str, issuer: str) -> Dict[str, Any]:
        self._ensure_usable()
        header = jwt.get_unverified_header(token)
        if header.get("alg") != ALGORITHM:
            raise jwt.InvalidAlgorithmError(f"token algorithm {header.get('alg')!r} is not accepted (RS256 only)")
        kid = header.get("kid")
        entry = self._keys.get(kid) if kid else None
        if entry is None or not entry.verifies(datetime.now(timezone.utc)):
            raise jwt.InvalidKeyError("unknown, retired or revoked signing key")
        return jwt.decode(token, entry.public_key, algorithms=[ALGORITHM], audience=audience, issuer=issuer,
                          leeway=0, options={"require": REQUIRED_CLAIMS, "verify_signature": True})

    def jwks(self) -> Dict[str, Any]:
        self._ensure_usable()
        now = datetime.now(timezone.utc)
        out = []
        for k in sorted(self._keys.values(), key=lambda e: e.kid):
            if not k.published(now):
                continue
            nums = k.public_key.public_numbers()
            out.append({"kty": "RSA", "use": "sig", "alg": ALGORITHM, "kid": k.kid, "n": _b64u(nums.n), "e": _b64u(nums.e)})
        return {"keys": out}

    def status(self) -> Dict[str, Any]:
        return {"source": "database" if self._from_db else ("ephemeral" if self._ephemeral else "unloaded"),
                "keys": [{"kid": k.kid, "state": k.state, "verify_until": k.verify_until.isoformat() if k.verify_until else None}
                         for k in self._keys.values()]}

    # ------------------------------------------------------------------ rotation (DB)
    async def _insert(self, session, state: str) -> str:
        from src.backend.models.entities import IdentitySigningKey
        kid, _, pub, priv = generate_key()
        now = datetime.now(timezone.utc)
        session.add(IdentitySigningKey(kid=kid, algorithm=ALGORITHM, state=state, public_key_pem=pub.decode(),
                                       private_key_encrypted=encrypt_private_key(kid, priv), created_at=now,
                                       activated_at=now if state == "active" else None))
        await session.flush()
        logger.info(f"signing key {kid} created as {state}")
        return kid

    async def rotate(self, session, force: bool = False) -> Dict[str, Optional[str]]:
        """One rotation step. Without force: publish a `next` key first; promote it once it
        has been published for PUBLISH_AHEAD. Returns what happened."""
        from sqlalchemy import select, update
        from src.backend.core.config import settings
        from src.backend.models.entities import IdentitySigningKey
        now = datetime.now(timezone.utc)
        # Serialize rotations across processes.
        if session.bind.dialect.name == "postgresql":
            from sqlalchemy import text
            await session.execute(text("SELECT pg_advisory_xact_lock(7302231)"))
        rows = (await session.execute(select(IdentitySigningKey))).scalars().all()
        nxt = next((r for r in rows if r.state == "next"), None)
        act = next((r for r in rows if r.state == "active"), None)
        if nxt is None:
            kid = await self._insert(session, "next")
            if not force:
                await session.commit()
                return {"published_next": kid, "promoted": None, "retired": None}
            nxt = (await session.execute(select(IdentitySigningKey).where(IdentitySigningKey.kid == kid))).scalar_one()
        elif not force and now - (nxt.created_at if nxt.created_at.tzinfo else nxt.created_at.replace(tzinfo=timezone.utc)) < PUBLISH_AHEAD:
            return {"published_next": None, "promoted": None, "retired": None}
        max_lifetime = timedelta(days=settings.refresh_token_expire_days) + timedelta(minutes=10)
        if act is not None:
            await session.execute(update(IdentitySigningKey).where(IdentitySigningKey.kid == act.kid).values(
                state="retired", retired_at=now, verify_until=now + max_lifetime, private_key_encrypted=None))
        await session.execute(update(IdentitySigningKey).where(IdentitySigningKey.kid == nxt.kid).values(
            state="active", activated_at=now))
        await session.commit()
        return {"published_next": None, "promoted": nxt.kid, "retired": act.kid if act else None}

    async def rotate_if_due(self, session, max_age_days: int) -> Dict[str, Optional[str]]:
        from sqlalchemy import select
        from src.backend.models.entities import IdentitySigningKey
        act = (await session.execute(select(IdentitySigningKey).where(IdentitySigningKey.state == "active"))).scalar_one_or_none()
        if act is None:
            await self._insert(session, "active")
            await session.commit()
            return {"published_next": None, "promoted": "created", "retired": None}
        activated = act.activated_at or act.created_at
        if activated.tzinfo is None:  # SQLite returns naive datetimes
            activated = activated.replace(tzinfo=timezone.utc)
        due_at = activated + timedelta(days=max_age_days)
        if datetime.now(timezone.utc) < due_at - PUBLISH_AHEAD:
            return {"published_next": None, "promoted": None, "retired": None}
        return await self.rotate(session)

    async def revoke(self, session, kid: str) -> bool:
        from sqlalchemy import update
        from src.backend.models.entities import IdentitySigningKey
        r = await session.execute(update(IdentitySigningKey).where(IdentitySigningKey.kid == kid).values(
            state="revoked", retired_at=datetime.now(timezone.utc), private_key_encrypted=None, verify_until=None))
        await session.commit()
        return (r.rowcount or 0) > 0


keyring = KeyRing()


async def refresh_loop(stop: asyncio.Event) -> None:
    while not stop.is_set():
        await keyring.refresh_if_stale()
        try:
            await asyncio.wait_for(stop.wait(), timeout=REFRESH_INTERVAL_S)
        except asyncio.TimeoutError:
            pass


def _cli() -> int:
    import argparse
    import json
    ap = argparse.ArgumentParser(description="Selia RS256 signing keys")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status")
    r = sub.add_parser("rotate")
    r.add_argument("--now", action="store_true", help="promote immediately (emergency rotation)")
    v = sub.add_parser("revoke")
    v.add_argument("kid")
    a = ap.parse_args()

    async def run():
        from src.backend.core.database import AsyncSessionLocal
        async with AsyncSessionLocal() as s:
            if a.cmd == "rotate":
                print(json.dumps(await keyring.rotate(s, force=a.now)))
            elif a.cmd == "revoke":
                print(json.dumps({"revoked": await keyring.revoke(s, a.kid)}))
        await keyring.load(create_if_empty=False)
        print(json.dumps(keyring.status(), indent=1))
    asyncio.run(run())
    return 0


if __name__ == "__main__":
    raise SystemExit(_cli())
