"""
Group C: recording retention is enforced in object storage (F-13 follow-up).

Real PostgreSQL (application role, FORCE RLS) and real MinIO (S3 API). The local pipeline
points both at the isolated TEST stack (SELIA_TEST_PG_*, SELIA_TEST_S3_*); by hand they use
the development containers. Each test uses its own tenants and its own bucket.
"""
import asyncio
import os
import uuid
from datetime import datetime, timedelta, timezone

import psycopg
import pytest

from src.backend.storage.recordings import (CrossTenantStorageKeyError, RecordingRetentionService, RecordingStore,
                                            assert_tenant_key, decrypt_audio, encrypt_audio, recording_key)
from tests.pg_target import PG_TARGET
from tests.security.test_group_a_p0_regressions import _dev_pg_url

NOW = datetime.now(timezone.utc)


# ---------------------------------------------------------------- pure unit
def test_storage_keys_are_confined_to_the_tenant_prefix():
    k = recording_key("tA", "s1", "r1")
    assert k == "tenants/tA/recordings/s1/r1.wav.enc"
    assert_tenant_key("tA", k)
    for bad in ("tenants/tB/recordings/s1/r1.wav.enc", "tenants/tA/recordings/../../tB/recordings/x",
                "/tenants/tA/recordings/x", "tenants/tA/recordingsX/x", "", "tenants/tA//recordings/x"):
        with pytest.raises((CrossTenantStorageKeyError, ValueError)):
            assert_tenant_key("tA", bad)
    for bad_tenant in ("", "a/b", ".."):
        with pytest.raises(ValueError):
            recording_key(bad_tenant, "s", "r")


def test_audio_is_encrypted_and_bound_to_its_key():
    from cryptography.exceptions import InvalidTag
    k = recording_key("tA", "s1", "r1")
    blob = encrypt_audio(k, b"RIFF....pcm")
    assert b"pcm" not in blob and decrypt_audio(k, blob) == b"RIFF....pcm"
    with pytest.raises(InvalidTag):  # copied under another tenant's key: does not decrypt
        decrypt_audio(recording_key("tB", "s1", "r1"), blob)


# ---------------------------------------------------------------- real PostgreSQL + MinIO
def _s3():
    import boto3
    port = os.environ.get("SELIA_TEST_S3_PORT", "9000")
    return boto3.client("s3", endpoint_url=f"http://127.0.0.1:{port}", region_name="us-east-1",
                        aws_access_key_id=os.environ.get("SELIA_TEST_S3_ACCESS_KEY", "minio_dev_access_key"),
                        aws_secret_access_key=os.environ.get("SELIA_TEST_S3_SECRET_KEY", "minio_dev_secret_key"))


class _World:
    def __init__(self):
        try:
            self.su = psycopg.connect(_dev_pg_url("su").replace("postgresql+psycopg://", "postgresql://"),
                                      autocommit=True, connect_timeout=3)
        except Exception:
            pytest.skip(f"PostgreSQL at {PG_TARGET} not reachable")
        x = uuid.uuid4().hex[:8]
        self.ta, self.tb = f"t_ret_a_{x}", f"t_ret_b_{x}"
        for t in (self.ta, self.tb):
            self.su.execute("INSERT INTO tenants(id,name,slug) VALUES (%s,%s,%s)", (t, t, t))
        self.s3 = _s3()
        self.bucket = f"selia-ret-{x}"
        self.s3.create_bucket(Bucket=self.bucket)
        self.store = RecordingStore(client=self.s3, bucket=self.bucket)

    def recording(self, tenant, *, expired=True, hold=False, upload=True, key_tenant=None, age_days=1):
        sid, rid = f"vs_{uuid.uuid4().hex[:10]}", f"vr_{uuid.uuid4().hex[:10]}"
        key = recording_key(key_tenant or tenant, sid, rid)
        self.su.execute("INSERT INTO voice_sessions(id,tenant_id,session_id,channel_type,voice_mode,status,language,"
                        "is_caller_verified,recording_consent_given,disclosure_played,turns_count,started_at,"
                        "metadata_json,created_at,updated_at) VALUES (%s,%s,%s,'SIP','CUSTOMER','COMPLETED','fr-FR',"
                        "false,true,true,1,now(),'{}',now(),now())", (str(uuid.uuid4()), tenant, sid))
        exp = NOW - timedelta(hours=1) if expired else NOW + timedelta(days=30)
        self.su.execute("INSERT INTO voice_recordings(id,tenant_id,session_id,storage_path,duration_seconds,file_size_bytes,"
                        "mime_type,encryption_algorithm,expires_at,created_at,legal_hold,legal_hold_reason) VALUES "
                        "(%s,%s,%s,%s,3,100,'audio/wav','AES-256-GCM',%s,%s,%s,%s)",
                        (rid, tenant, sid, key, exp, NOW - timedelta(days=age_days), hold,
                         "litigation 2026-117 (court order)" if hold else None))
        if upload:
            self.store.put(key_tenant or tenant, key, b"RIFF" + os.urandom(64))
        return rid, key, sid

    def row(self, rid):
        return self.su.execute("SELECT deletion_attempts, last_deletion_error, next_deletion_attempt_at, legal_hold "
                               "FROM voice_recordings WHERE id=%s", (rid,)).fetchone()

    def present(self, key):
        try:
            self.s3.head_object(Bucket=self.bucket, Key=key)
            return True
        except Exception:  # noqa: BLE001
            return False

    def audits(self, tenant, event):
        return self.su.execute("SELECT resource_id, payload FROM audit_logs WHERE tenant_id=%s AND event_type=%s",
                               (tenant, event)).fetchall()

    def close(self):
        for t in (self.ta, self.tb):
            # audit rows are append-only for the app role; the superuser may erase test tenants
            self.su.execute("DELETE FROM tenants WHERE id=%s", (t,))
        objs = self.s3.list_objects_v2(Bucket=self.bucket).get("Contents", [])
        for o in objs:
            self.s3.delete_object(Bucket=self.bucket, Key=o["Key"])
        self.s3.delete_bucket(Bucket=self.bucket)
        self.su.close()


async def _purge(world, tenant, now=None, store=None):
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
    engine = create_async_engine(_dev_pg_url("app"))
    try:
        async with async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)() as s:
            return await RecordingRetentionService(s, store or world.store).purge_due(tenant, now or NOW)
    finally:
        await engine.dispose()


def _run(coro):
    return asyncio.run(coro, loop_factory=asyncio.SelectorEventLoop)


@pytest.fixture()
def world():
    w = _World()
    try:
        yield w
    finally:
        w.close()


def test_expired_recordings_are_removed_from_storage_and_database_with_audit(world):
    r_exp, k_exp, _ = world.recording(world.ta)
    r_hold, k_hold, s_hold = world.recording(world.ta, hold=True)
    r_live, k_live, _ = world.recording(world.ta, expired=False)
    r_gone, k_gone, _ = world.recording(world.ta, upload=False)       # object already absent
    r_b, k_b, _ = world.recording(world.tb)                             # other tenant, also expired
    assert world.present(k_exp) and world.present(k_b)

    res = _run(_purge(world, world.ta))
    assert (res.deleted, res.held, res.failed, res.refused_cross_tenant) == (2, 1, 0, 0)
    assert not world.present(k_exp) and world.row(r_exp) is None       # object verified gone, row gone
    assert world.row(r_gone) is None                                    # absent object: idempotent success
    assert world.present(k_hold) and world.row(r_hold) is not None      # legal hold respected
    assert world.present(k_live) and world.row(r_live) is not None      # not yet due
    assert world.present(k_b) and world.row(r_b) is not None            # other tenant untouched
    ev = {rid: p for rid, p in world.audits(world.ta, "RECORDING_PURGED")}
    assert set(ev) == {r_exp, r_gone}
    assert all(p["object_absent_verified"] is True and k_exp not in str(p) for p in ev.values())
    # second pass: nothing left to do (idempotent), the held recording is still counted as held
    again = _run(_purge(world, world.ta))
    assert (again.deleted, again.held) == (0, 1)
    # releasing the hold makes it purgeable
    world.su.execute("UPDATE voice_recordings SET legal_hold=false WHERE id=%s", (r_hold,))
    assert _run(_purge(world, world.ta)).deleted == 1 and not world.present(k_hold)


def test_a_storage_key_in_another_tenants_prefix_is_never_deleted(world):
    # tenant A's row (e.g. tampered) points at tenant B's object
    victim_rid, victim_key, _ = world.recording(world.tb, expired=False)
    sid = f"vs_{uuid.uuid4().hex[:8]}"
    world.su.execute("INSERT INTO voice_sessions(id,tenant_id,session_id,channel_type,voice_mode,status,language,"
                     "is_caller_verified,recording_consent_given,disclosure_played,turns_count,started_at,metadata_json,"
                     "created_at,updated_at) VALUES (%s,%s,%s,'SIP','CUSTOMER','COMPLETED','fr-FR',false,true,true,1,now(),"
                     "'{}',now(),now())", (str(uuid.uuid4()), world.ta, sid))
    rid = f"vr_{uuid.uuid4().hex[:8]}"
    world.su.execute("INSERT INTO voice_recordings(id,tenant_id,session_id,storage_path,expires_at,created_at,"
                     "duration_seconds,file_size_bytes,mime_type,encryption_algorithm) VALUES "
                     "(%s,%s,%s,%s,%s,%s,1,1,'audio/wav','AES-256-GCM')",
                     (rid, world.ta, sid, victim_key, NOW - timedelta(hours=1), NOW - timedelta(days=1)))
    res = _run(_purge(world, world.ta))
    assert (res.deleted, res.refused_cross_tenant) == (0, 1)
    assert world.present(victim_key)                                    # B's audio intact
    assert world.row(rid)[1].startswith("refused")                      # A's row kept, flagged
    assert [r for r, _ in world.audits(world.ta, "RECORDING_PURGE_REFUSED")] == [rid]


def test_storage_failure_keeps_the_row_and_retries_with_backoff(world):
    rid, key, _ = world.recording(world.ta)

    class Failing(RecordingStore):
        def delete(self, tenant_id, k):
            raise ConnectionError("minio unreachable")
    res = _run(_purge(world, world.ta, store=Failing(client=world.s3, bucket=world.bucket)))
    assert (res.deleted, res.failed) == (0, 1) and world.present(key)
    attempts, err, next_at, _ = world.row(rid)
    assert attempts == 1 and "minio unreachable" in err and next_at > NOW
    assert _run(_purge(world, world.ta)).deleted == 0                   # not before its retry time
    res = _run(_purge(world, world.ta, now=next_at + timedelta(seconds=1)))
    assert res.deleted == 1 and not world.present(key) and world.row(rid) is None


def test_tenant_policy_can_shorten_but_never_extend_retention(world):
    rid, key, _ = world.recording(world.ta, expired=False, age_days=10)
    rid_b, key_b, _ = world.recording(world.tb, expired=False, age_days=10)
    world.su.execute("INSERT INTO tenant_retention_policies(tenant_id,audio_days,transcript_days) VALUES (%s,7,30)", (world.ta,))
    assert _run(_purge(world, world.ta)).deleted == 1 and not world.present(key)
    assert _run(_purge(world, world.tb)).deleted == 0 and world.present(key_b)   # B keeps the 90-day default
    with pytest.raises(psycopg.errors.CheckViolation):
        world.su.execute("INSERT INTO tenant_retention_policies(tenant_id,audio_days,transcript_days) VALUES (%s,120,30)", (world.tb,))


def test_retention_policies_are_tenant_isolated_for_the_app_role(world):
    world.su.execute("INSERT INTO tenant_retention_policies(tenant_id,audio_days,transcript_days) VALUES (%s,7,30)", (world.ta,))
    with psycopg.connect(_dev_pg_url("app").replace("postgresql+psycopg://", "postgresql://")) as app:
        assert app.execute("SELECT count(*) FROM tenant_retention_policies WHERE tenant_id=%s", (world.ta,)).fetchone()[0] == 0
        app.execute("SELECT set_config('app.current_tenant_id', %s, true)", (world.tb,))
        assert app.execute("SELECT count(*) FROM tenant_retention_policies WHERE tenant_id=%s", (world.ta,)).fetchone()[0] == 0
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            app.execute("INSERT INTO tenant_retention_policies(tenant_id,audio_days,transcript_days) VALUES (%s,1,1)", (world.ta,))


def test_legal_hold_and_retention_routes_require_their_permissions():
    from src.backend.core.policy_service import DEFAULT_ROLE_PERMISSIONS
    from tests.security.test_permission_catalog_coverage import _route_permissions
    used = _route_permissions()
    assert used["recordings:legal_hold"] == ["/api/v1/voice/recordings/{recording_id}/legal-hold"]
    assert used["recordings:retention"] == ["/api/v1/voice/retention-policy"]
    holders = {role for role, perms in DEFAULT_ROLE_PERMISSIONS.items() if "recordings:legal_hold" in perms}
    assert holders == {"tenant_admin"}
