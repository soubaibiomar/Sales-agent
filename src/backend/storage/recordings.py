"""
Tenant-scoped voice recording storage and retention enforcement (F-13 follow-up, Group C).

Object layout (bucket S3_BUCKET_RECORDINGS, private):
    tenants/<tenant_id>/recordings/<session_id>/<recording_id>.wav.enc
Audio is encrypted by the application with AES-256-GCM before it reaches the object store
(key derived from INTEGRATION_SECRET_KEY with a recordings-specific label; the object key is
bound as associated data, so a ciphertext copied to another tenant's path does not decrypt).

Retention (RecordingRetentionService.purge_due, run per tenant by the worker under RLS):
  1. due = expires_at or created_at + tenant audio_days passed, no legal hold, retry time reached;
  2. the storage key must lie under this tenant's prefix, otherwise the row is never
     deleted, an alert audit event is written and nothing in storage is touched;
  3. the object is deleted (an already absent object counts as deleted: idempotent) and its
     absence is VERIFIED with HEAD (404) before the row goes;
  4. row deletion and a RECORDING_PURGED audit event (hash-chained audit log, migration 014)
     commit together; the event carries the key digest, size and verification, never audio;
  5. a storage failure keeps the row, counts the attempt and retries with exponential
     backoff (5 min .. 24 h); the error is recorded on the row and in the cycle result.
"""
import hashlib
import logging
import os
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

logger = logging.getLogger("SalesAI.RecordingRetention")

PLATFORM_MAX_AUDIO_DAYS = 90
PLATFORM_MAX_TRANSCRIPT_DAYS = 365
PURGE_BATCH = 200


class CrossTenantStorageKeyError(PermissionError):
    pass


def tenant_prefix(tenant_id: str) -> str:
    if not tenant_id or "/" in tenant_id or ".." in tenant_id:
        raise ValueError("invalid tenant id")
    return f"tenants/{tenant_id}/recordings/"


def recording_key(tenant_id: str, session_id: str, recording_id: str) -> str:
    for part in (session_id, recording_id):
        if not part or "/" in part or ".." in part:
            raise ValueError("invalid key component")
    return f"{tenant_prefix(tenant_id)}{session_id}/{recording_id}.wav.enc"


def assert_tenant_key(tenant_id: str, key: str) -> None:
    """A storage key may only ever be touched on behalf of the tenant that owns its prefix."""
    prefix = tenant_prefix(tenant_id)
    if not key or not key.startswith(prefix) or ".." in key or "//" in key or key.startswith("/"):
        raise CrossTenantStorageKeyError(f"storage key outside tenant prefix {prefix!r}")


def _key_material() -> bytes:
    from src.backend.core.config import settings
    return hashlib.sha256(b"selia-recordings-v1|" + settings.integration_secret_key.encode("utf-8")).digest()


def encrypt_audio(key: str, audio: bytes) -> bytes:
    nonce = os.urandom(12)
    return b"SR1" + nonce + AESGCM(_key_material()).encrypt(nonce, audio, key.encode("utf-8"))


def decrypt_audio(key: str, blob: bytes) -> bytes:
    if blob[:3] != b"SR1":
        raise ValueError("not a Selia recording object")
    return AESGCM(_key_material()).decrypt(blob[3:15], blob[15:], key.encode("utf-8"))


class RecordingStore:
    """Thin S3 (MinIO) adapter. Every call checks the tenant prefix first."""

    def __init__(self, client=None, bucket: Optional[str] = None):
        from src.backend.core.config import settings
        self.bucket = bucket or settings.s3_bucket_recordings
        self._client = client

    @property
    def client(self):
        if self._client is None:
            import boto3
            from botocore.config import Config
            from src.backend.core.config import settings
            self._client = boto3.client(
                "s3", endpoint_url=settings.s3_endpoint_url, aws_access_key_id=settings.s3_access_key,
                aws_secret_access_key=settings.s3_secret_key, region_name="us-east-1",
                config=Config(connect_timeout=3, read_timeout=10, retries={"max_attempts": 2}))
        return self._client

    def put(self, tenant_id: str, key: str, audio: bytes) -> int:
        assert_tenant_key(tenant_id, key)
        blob = encrypt_audio(key, audio)
        self.client.put_object(Bucket=self.bucket, Key=key, Body=blob, ContentType="application/octet-stream")
        return len(blob)

    def get(self, tenant_id: str, key: str) -> bytes:
        assert_tenant_key(tenant_id, key)
        return decrypt_audio(key, self.client.get_object(Bucket=self.bucket, Key=key)["Body"].read())

    def exists(self, tenant_id: str, key: str) -> bool:
        from botocore.exceptions import ClientError
        assert_tenant_key(tenant_id, key)
        try:
            self.client.head_object(Bucket=self.bucket, Key=key)
            return True
        except ClientError as exc:
            if str(exc.response.get("Error", {}).get("Code")) in ("404", "NoSuchKey", "NotFound"):
                return False
            raise

    def delete(self, tenant_id: str, key: str) -> bool:
        """Deletes and verifies absence. True only when the object is confirmed gone."""
        assert_tenant_key(tenant_id, key)
        self.client.delete_object(Bucket=self.bucket, Key=key)  # idempotent in S3
        return not self.exists(tenant_id, key)


@dataclass
class PurgeResult:
    deleted: int = 0
    held: int = 0
    failed: int = 0
    refused_cross_tenant: int = 0
    transcripts_deleted: int = 0
    errors: List[str] = field(default_factory=list)

    def as_dict(self) -> Dict[str, object]:
        return {"deleted": self.deleted, "held": self.held, "failed": self.failed,
                "refused_cross_tenant": self.refused_cross_tenant, "transcripts_deleted": self.transcripts_deleted,
                "errors": self.errors[:10]}


def _backoff(attempts: int) -> timedelta:
    return min(timedelta(hours=24), timedelta(minutes=5) * (2 ** max(0, attempts - 1)))


class RecordingRetentionService:
    def __init__(self, session, store: Optional[RecordingStore] = None):
        self.s = session
        self.store = store or RecordingStore()

    async def policy(self, tenant_id: str) -> Dict[str, int]:
        from sqlalchemy import select
        from src.backend.core.config import settings
        from src.backend.models.entities import TenantRetentionPolicy
        audio = min(settings.data_retention_days_audio, PLATFORM_MAX_AUDIO_DAYS)
        transcripts = min(settings.data_retention_days_transcripts, PLATFORM_MAX_TRANSCRIPT_DAYS)
        row = (await self.s.execute(select(TenantRetentionPolicy).where(
            TenantRetentionPolicy.tenant_id == tenant_id))).scalar_one_or_none()
        if row is not None:  # a tenant can only shorten retention
            audio, transcripts = min(audio, row.audio_days), min(transcripts, row.transcript_days)
        return {"audio_days": audio, "transcript_days": transcripts}

    async def _commit(self, tenant_id: str) -> None:
        """Commit, then re-bind the tenant: the RLS setting is transaction-local."""
        from src.backend.core.database import bind_tenant_context
        await self.s.commit()
        await bind_tenant_context(self.s, tenant_id)

    async def _audit(self, tenant_id: str, rec, event: str, status: str, payload: dict) -> None:
        from src.backend.models.entities import AuditEvent
        self.s.add(AuditEvent(tenant_id=tenant_id, actor_id=None, event_type=event, resource_type="voice_recording",
                              resource_id=rec.id, action="DELETE", status=status, payload=payload))

    async def purge_due(self, tenant_id: str, now: Optional[datetime] = None) -> PurgeResult:
        """Binds the tenant (RLS) itself; commits per recording so one failure never undoes another."""
        from src.backend.core.database import bind_tenant_context
        await bind_tenant_context(self.s, tenant_id)
        from sqlalchemy import delete, func, or_, select
        from src.backend.models.entities import VoiceRecording, VoiceTranscript
        now = now or datetime.now(timezone.utc)
        pol = await self.policy(tenant_id)
        audio_cutoff = now - timedelta(days=pol["audio_days"])
        due_filter = (VoiceRecording.tenant_id == tenant_id,
                      or_(VoiceRecording.expires_at < now, VoiceRecording.created_at < audio_cutoff),
                      or_(VoiceRecording.next_deletion_attempt_at.is_(None), VoiceRecording.next_deletion_attempt_at <= now))
        res = PurgeResult()
        res.held = (await self.s.execute(select(func.count()).select_from(VoiceRecording).where(
            *due_filter, VoiceRecording.legal_hold.is_(True)))).scalar_one()
        rows = (await self.s.execute(select(VoiceRecording).where(*due_filter, VoiceRecording.legal_hold.is_(False))
                                     .order_by(VoiceRecording.expires_at).limit(PURGE_BATCH))).scalars().all()
        for rec in rows:
            key_digest = hashlib.sha256(rec.storage_path.encode("utf-8")).hexdigest()[:24]
            try:
                assert_tenant_key(tenant_id, rec.storage_path)
            except (CrossTenantStorageKeyError, ValueError):
                res.refused_cross_tenant += 1
                rec.last_deletion_error = "refused: storage key outside the tenant prefix"
                rec.next_deletion_attempt_at = now + timedelta(hours=24)
                await self._audit(tenant_id, rec, "RECORDING_PURGE_REFUSED", "FAILURE",
                                  {"reason": "storage key outside tenant prefix", "key_sha256_24": key_digest})
                await self._commit(tenant_id)
                continue
            try:
                gone = self.store.delete(tenant_id, rec.storage_path)
                if not gone:
                    raise RuntimeError("object still present after delete")
            except Exception as exc:  # noqa: BLE001 - retried with backoff, never masked
                res.failed += 1
                rec.deletion_attempts = (rec.deletion_attempts or 0) + 1
                rec.last_deletion_error = f"{type(exc).__name__}: {str(exc)[:300]}"
                rec.next_deletion_attempt_at = now + _backoff(rec.deletion_attempts)
                res.errors.append(f"{rec.id}: {rec.last_deletion_error}")
                await self._commit(tenant_id)
                continue
            await self._audit(tenant_id, rec, "RECORDING_PURGED", "SUCCESS", {
                "key_sha256_24": key_digest, "session_id": rec.session_id, "size_bytes": rec.file_size_bytes,
                "expires_at": rec.expires_at.isoformat() if rec.expires_at else None,
                "retention_audio_days": pol["audio_days"], "object_absent_verified": True,
                "attempts": (rec.deletion_attempts or 0) + 1, "purged_at": now.isoformat()})
            await self.s.execute(delete(VoiceRecording).where(VoiceRecording.id == rec.id,
                                                              VoiceRecording.tenant_id == tenant_id))
            await self._commit(tenant_id)
            res.deleted += 1
        # Transcripts of sessions with a recording under legal hold are kept with it.
        held_sessions = select(VoiceRecording.session_id).where(VoiceRecording.tenant_id == tenant_id,
                                                               VoiceRecording.legal_hold.is_(True))
        r = await self.s.execute(delete(VoiceTranscript).where(
            VoiceTranscript.tenant_id == tenant_id,
            VoiceTranscript.created_at < now - timedelta(days=pol["transcript_days"]),
            VoiceTranscript.session_id.not_in(held_sessions)))
        res.transcripts_deleted = r.rowcount or 0
        await self._commit(tenant_id)
        if res.failed or res.refused_cross_tenant:
            logger.error(f"recording retention tenant={tenant_id}: {res.as_dict()}")
        return res

    async def set_legal_hold(self, tenant_id: str, recording_id: str, hold: bool, actor_id: str, reason: str) -> bool:
        from sqlalchemy import select
        from src.backend.models.entities import AuditEvent, VoiceRecording
        if hold and len((reason or "").strip()) < 10:
            raise ValueError("a legal hold needs a reason (at least 10 characters)")
        rec = (await self.s.execute(select(VoiceRecording).where(
            VoiceRecording.id == recording_id, VoiceRecording.tenant_id == tenant_id))).scalar_one_or_none()
        if rec is None:
            return False
        rec.legal_hold = hold
        rec.legal_hold_reason = reason.strip() if hold else None
        rec.legal_hold_set_by = actor_id
        rec.legal_hold_set_at = datetime.now(timezone.utc)
        self.s.add(AuditEvent(tenant_id=tenant_id, actor_id=actor_id,
                              event_type="RECORDING_LEGAL_HOLD_SET" if hold else "RECORDING_LEGAL_HOLD_RELEASED",
                              resource_type="voice_recording", resource_id=recording_id, action="UPDATE",
                              payload={"reason": (reason or "").strip()[:500]}))
        await self._commit(tenant_id)
        return True
