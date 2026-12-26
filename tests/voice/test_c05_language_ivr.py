"""
C05 extension: multi-tenant DTMF language-selection IVR (src/backend/voice/language_ivr.py).

1. The pure state machine: mapped keys, invalid key (one re-prompt), silence (one re-prompt, then the tenant
   default as `default_timeout`), '*' replay (max 2), idempotent keys after the lock, '0' reserved.
2. The real AudioSocketServer over loopback TCP with a scripted AudioSocket peer (0x03 DTMF frames, 0x10
   audio): DTMF barge-in on the menu, language locked into the turn handler, caller audio discarded until
   the disclosure in the chosen language has played, '0' transfer during the menu and mid-call, legacy
   turn handlers without a `language` argument, servers without an IVR unchanged.
3. Real PostgreSQL (app role, FORCE RLS): tenant IVR settings through the SECURITY DEFINER destination lookup
   and the tenant's own row; the language record on the voice session plus its audit event.
The genuine SIP/RTP (RFC 4733) runs through selia-asterisk-pbx are in scripts/c05_language_ivr_sip_acceptance.py.
"""
from __future__ import annotations

import asyncio
import math
import struct
import sys
import uuid
from typing import Dict, List

import pytest

from src.backend.voice.audiosocket_bridge import (
    AudioSocketServer,
    KIND_AUDIO_8K,
    KIND_DTMF,
    KIND_HANGUP,
    KIND_UUID,
    encode_frame,
    read_frame,
)
from src.backend.voice.language_ivr import (
    DEFAULT_KEYMAP,
    IvrConfig,
    IvrPromptCache,
    LanguageIvr,
    menu_segments,
    validate_keymap,
)


# ------------------------------------------------------------------------------------------ state machine
def test_mapped_key_locks_once_and_later_keys_are_ignored():
    ivr = LanguageIvr(IvrConfig(enabled=True))
    d = ivr.on_digit("2")
    assert (d.action, d.language, d.source) == ("lock", "fr-FR", "dtmf_ivr") and ivr.digit == "2"
    for k in ("1", "2", "3", "9", "*"):
        assert ivr.on_digit(k).action == "ignore"
    assert ivr.language == "fr-FR" and ivr.on_timeout().action == "ignore"


@pytest.mark.parametrize("key,lang", [("1", "en-US"), ("2", "fr-FR"), ("3", "ar-MA")])
def test_default_keypad_contract(key, lang):
    assert LanguageIvr(IvrConfig(enabled=True)).on_digit(key).language == lang


def test_invalid_key_reprompts_once_then_falls_back_to_tenant_default():
    ivr = LanguageIvr(IvrConfig(enabled=True, default_language="en-US"))
    assert ivr.on_digit("9").action == "play_invalid"
    d = ivr.on_digit("8")
    assert (d.action, d.language, d.source) == ("lock", "en-US", "default_fallback")


def test_invalid_then_valid_key_locks_the_valid_choice():
    ivr = LanguageIvr(IvrConfig(enabled=True))
    assert ivr.on_digit("9").action == "play_invalid"
    assert ivr.on_digit("2").language == "fr-FR" and ivr.source == "dtmf_ivr" and ivr.invalid == 1


def test_silence_reprompts_once_then_uses_default_without_hanging_up():
    ivr = LanguageIvr(IvrConfig(enabled=True, default_language="ar-MA"))
    assert ivr.on_timeout().action == "play_menu"
    d = ivr.on_timeout()
    assert (d.action, d.language, d.source) == ("lock", "ar-MA", "default_timeout")


def test_star_replays_twice_then_default():
    ivr = LanguageIvr(IvrConfig(enabled=True))
    assert [ivr.on_digit("*").action for _ in range(2)] == ["play_menu", "play_menu"]
    d = ivr.on_digit("*")
    assert (d.language, d.source) == ("fr-FR", "default_fallback")


def test_keymap_validation_rejects_reserved_keys_and_unknown_languages():
    assert validate_keymap(None) == DEFAULT_KEYMAP
    assert validate_keymap({"0": "en-US"}) == DEFAULT_KEYMAP          # '0' is the human-transfer key
    assert validate_keymap({"*": "fr-FR"}) == DEFAULT_KEYMAP
    assert validate_keymap({"1": "de-DE"}) == DEFAULT_KEYMAP          # no German ASR/TTS profile
    assert validate_keymap({"4": "ary-Arab", "1": "fr-FR"}) == {"4": "ary-Arab", "1": "fr-FR"}
    assert validate_keymap("not a map") == DEFAULT_KEYMAP


def test_config_from_row_clamps_and_requires_the_026_columns():
    assert IvrConfig.from_row({"tenant_id": "t"}) is None                 # database without migration 026
    cfg = IvrConfig.from_row({"ivr_enabled": True, "ivr_language_map": None, "ivr_default_language": "xx",
                              "ivr_timeout_ms": 60000})
    assert cfg.enabled and cfg.keys == DEFAULT_KEYMAP and cfg.default_language == "fr-FR" and cfg.timeout_s == 15.0


def test_menu_lists_each_language_in_its_own_voice_and_never_offers_0_as_a_language():
    segs = menu_segments(IvrConfig(enabled=True))
    langs = [l for l, _ in segs]
    assert langs[:3] == ["en-US", "fr-FR", "ar-MA"]
    assert "ثلاثة" in segs[2][1]                                          # Arabic prompt names the key in Arabic
    assert any("0" in t for _, t in segs[3:])                             # advisor key stated in the tail


# ----------------------------------------------------------------------------- AudioSocket server (TCP)
def _tone(seconds: float, amp: int = 6000) -> bytes:
    n = int(8000 * seconds)
    return b"".join(struct.pack("<h", int(amp * math.sin(2 * math.pi * 500 * i / 8000))) for i in range(n))


def _fake_synth(text: str, language: str):
    """1.2 s of audio per prompt segment at 16 kHz, tagged by length so tests can tell prompts apart."""
    return b"\x10\x00" * int(16000 * 1.2), 16000, language


class Peer:
    """Scripted AudioSocket client (what Asterisk does after AudioSocket())."""

    def __init__(self, r, w):
        self.r, self.w = r, w
        self.audio_frames = 0
        self._task = asyncio.create_task(self._drain())

    async def _drain(self):
        try:
            while True:
                kind, _ = await read_frame(self.r)
                if kind == KIND_AUDIO_8K:
                    self.audio_frames += 1
        except Exception:
            return

    async def send(self, kind, payload=b""):
        self.w.write(encode_frame(kind, payload))
        await self.w.drain()

    async def speak(self):
        for _ in range(10):
            await self.send(KIND_AUDIO_8K, _tone(0.02))
        for _ in range(6):
            await self.send(KIND_AUDIO_8K, b"\x00" * 320)

    async def close(self):
        await self.send(KIND_HANGUP)
        self._task.cancel()
        self.w.close()


async def _server(cfg: IvrConfig, handler=None, transfer=None):
    selections: List[Dict] = []
    turns: List[Dict] = []

    async def _turn(call_uuid, tenant_id, pcm, language=None):
        turns.append({"language": language, "bytes": len(pcm)})
        return _tone(0.04), 8000

    async def _loader(tenant_id, dest_cfg):
        assert tenant_id == "tenant-ivr"          # server-side tenant, never anything from the caller
        return cfg

    async def _selected(call_uuid, tenant_id, sel):
        selections.append({"tenant": tenant_id, **sel})

    async def _transfer(st):
        return {"transferred": True}

    srv = AudioSocketServer(host="127.0.0.1", port=0, default_tenant_id="tenant-ivr",
                            turn_handler=handler or _turn, silence_frames_to_commit=4, energy_threshold=300,
                            ivr_config_loader=_loader, ivr_prompts=IvrPromptCache(_fake_synth),
                            on_language_selected=_selected, on_human_transfer=transfer or _transfer)
    host, port = await srv.start()
    return srv, host, port, selections, turns


async def _call(host, port, srv=None):
    r, w = await asyncio.open_connection(host, port)
    cu = uuid.uuid4()
    peer = Peer(r, w)
    await peer.send(KIND_UUID, cu.bytes)
    if srv is not None:
        await _until(lambda: str(cu) in srv.sessions)
    return str(cu), peer


async def _until(pred, timeout=8.0):
    end = asyncio.get_running_loop().time() + timeout
    while not pred():
        if asyncio.get_running_loop().time() > end:
            raise AssertionError("condition not reached")
        await asyncio.sleep(0.05)


@pytest.mark.asyncio
async def test_dtmf_barge_in_locks_language_into_turns_and_blocks_audio_before_disclosure():
    srv, host, port, selections, turns = await _server(IvrConfig(enabled=True))
    try:
        cu, peer = await _call(host, port, srv)
        await _until(lambda: peer.audio_frames >= 5)              # menu (6 x 1.2 s segments) is playing
        st = srv.sessions[cu]
        assert st.ivr_phase == "MENU"
        await peer.speak()                                        # talking over the menu: no turn
        await asyncio.sleep(0.3)
        assert turns == []
        before = peer.audio_frames
        await peer.send(KIND_DTMF, b"2")
        await _until(lambda: st.ivr_phase == "DISCLOSURE")
        assert st.selected_language == "fr-FR" and st.language_selection_source == "dtmf_ivr"
        assert before < 60                                        # pressed well before the ~7 s menu ended
        await peer.speak()                                        # during the disclosure: still discarded
        await asyncio.sleep(0.2)
        assert turns == []
        await _until(lambda: st.ivr_phase == "CONVERSATION")
        await peer.send(KIND_DTMF, b"1")                          # stray key after the lock: ignored
        await peer.speak()
        await _until(lambda: len(turns) == 1)
        assert turns[0]["language"] == "fr-FR" and st.selected_language == "fr-FR"
        await _until(lambda: len(selections) == 1)
        sel = selections[0]
        assert sel["tenant"] == "tenant-ivr" and sel["language"] == "fr-FR" and sel["source"] == "dtmf_ivr"
        assert sel["digit"] == "2" and sel["asr_language_locked"] is True
        await peer.close()
    finally:
        await srv.stop()


@pytest.mark.asyncio
async def test_silent_caller_gets_one_reprompt_then_default_language_and_stays_connected():
    cfg = IvrConfig(enabled=True, default_language="en-US", timeout_s=0.3)
    srv, host, port, selections, turns = await _server(cfg)
    try:
        cu, peer = await _call(host, port, srv)
        st = srv.sessions[cu]
        await _until(lambda: st.ivr_phase == "CONVERSATION", timeout=40)   # 2 menus + disclosure
        assert st.selected_language == "en-US" and st.language_selection_source == "default_timeout"
        assert st.ivr.timeouts == 2 and st.active
        await peer.speak()
        await _until(lambda: len(turns) == 1)
        assert turns[0]["language"] == "en-US"
        await peer.close()
    finally:
        await srv.stop()


@pytest.mark.asyncio
async def test_invalid_key_then_valid_key():
    srv, host, port, selections, _ = await _server(IvrConfig(enabled=True))
    try:
        cu, peer = await _call(host, port, srv)
        st = srv.sessions[cu]
        await _until(lambda: peer.audio_frames >= 3)
        await peer.send(KIND_DTMF, b"9")
        await asyncio.sleep(0.3)
        assert st.ivr_phase == "MENU" and st.ivr.invalid == 1
        await peer.send(KIND_DTMF, b"2")
        await _until(lambda: st.selected_language == "fr-FR")
        await _until(lambda: len(selections) == 1)
        assert selections[0]["attempts"]["invalid"] == 1 and selections[0]["source"] == "dtmf_ivr"
        await peer.close()
    finally:
        await srv.stop()


@pytest.mark.asyncio
async def test_zero_during_menu_and_mid_call_transfers_once():
    transfers = []

    async def _transfer(st):
        transfers.append(st.call_uuid)
        return {"transferred": True}

    srv, host, port, selections, turns = await _server(IvrConfig(enabled=True), transfer=_transfer)
    try:
        cu, peer = await _call(host, port, srv)
        st = srv.sessions[cu]
        await _until(lambda: peer.audio_frames >= 3)
        await peer.send(KIND_DTMF, b"0")
        await _until(lambda: len(transfers) == 1)
        assert st.ivr_phase == "TRANSFERRED" and st.selected_language is None and selections == []
        await peer.send(KIND_DTMF, b"2")                          # after the transfer: no language, no turn
        await peer.speak()
        await asyncio.sleep(0.3)
        assert turns == [] and st.selected_language is None
        await peer.close()

        cu2, peer2 = await _call(host, port, srv)                      # mid-call '0' after a language choice
        st2 = srv.sessions[cu2]
        await _until(lambda: peer2.audio_frames >= 3)
        await peer2.send(KIND_DTMF, b"1")
        await _until(lambda: st2.ivr_phase == "CONVERSATION")
        await peer2.send(KIND_DTMF, b"0")
        await peer2.send(KIND_DTMF, b"0")
        await _until(lambda: len(transfers) == 2)
        await asyncio.sleep(0.2)
        assert len(transfers) == 2 and st2.human_transfer_requested and st2.selected_language == "en-US"
        await peer2.close()
    finally:
        await srv.stop()


@pytest.mark.asyncio
async def test_legacy_turn_handler_without_language_argument_still_works():
    calls = []

    async def _legacy(call_uuid, tenant_id, pcm):
        calls.append(call_uuid)
        return _tone(0.04), 8000

    srv, host, port, _, _ = await _server(IvrConfig(enabled=True), handler=_legacy)
    try:
        cu, peer = await _call(host, port, srv)
        await _until(lambda: peer.audio_frames >= 3)
        await peer.send(KIND_DTMF, b"3")
        await _until(lambda: srv.sessions[cu].ivr_phase == "CONVERSATION")
        await peer.speak()
        await _until(lambda: len(calls) == 1)
        await peer.close()
    finally:
        await srv.stop()


@pytest.mark.asyncio
async def test_tenant_with_ivr_disabled_keeps_the_previous_flow():
    turns = []

    async def _turn(call_uuid, tenant_id, pcm, language=None):
        turns.append(language)
        return _tone(0.04), 8000

    async def _loader(t, d):
        return IvrConfig(enabled=False)

    srv = AudioSocketServer(host="127.0.0.1", port=0, default_tenant_id="tenant-ivr", turn_handler=_turn,
                            silence_frames_to_commit=4, energy_threshold=300, ivr_config_loader=_loader,
                            ivr_prompts=IvrPromptCache(_fake_synth))
    host, port = await srv.start()
    try:
        cu, peer = await _call(host, port, srv)
        await peer.speak()
        await _until(lambda: len(turns) == 1)
        assert turns == [None] and srv.sessions[cu].ivr_phase == "OFF"
        await peer.close()
    finally:
        await srv.stop()


@pytest.mark.asyncio
async def test_ivr_config_failure_never_drops_the_call():
    async def _broken(t, d):
        raise RuntimeError("db down")

    turns = []

    async def _turn(call_uuid, tenant_id, pcm, language=None):
        turns.append(language)
        return _tone(0.04), 8000

    srv = AudioSocketServer(host="127.0.0.1", port=0, default_tenant_id="tenant-ivr", turn_handler=_turn,
                            silence_frames_to_commit=4, energy_threshold=300, ivr_config_loader=_broken,
                            ivr_prompts=IvrPromptCache(_fake_synth))
    host, port = await srv.start()
    try:
        cu, peer = await _call(host, port, srv)
        await peer.speak()
        await _until(lambda: len(turns) == 1)
        assert srv.sessions[cu].active
        await peer.close()
    finally:
        await srv.stop()


# --------------------------------------------------------------------------- real PostgreSQL (app role)
try:
    import psycopg
    from tests.pg_target import PG_TARGET
    ADMIN = f"postgresql://postgres:postgres_dev_password_change_in_prod@{PG_TARGET}"
    APP_ASYNC = f"postgresql+psycopg://sales_app_user:sales_app_dev_password@{PG_TARGET}"

    def _pg026() -> bool:
        try:
            with psycopg.connect(ADMIN, connect_timeout=3) as c:
                return c.execute("SELECT count(*) FROM information_schema.columns WHERE "
                                 "table_name='tenant_telephony_configs' AND column_name='ivr_enabled'").fetchone()[0] == 1
        except Exception:
            return False
except ImportError:  # pragma: no cover
    def _pg026() -> bool:
        return False


@pytest.mark.skipif(not _pg026(), reason="dev PostgreSQL with migration 026 not reachable")
def test_tenant_ivr_settings_and_language_record_on_real_postgres():
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    import json
    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
    from sqlalchemy.pool import NullPool
    from src.backend.core.database import bind_tenant_context
    from src.backend.voice.language_ivr import load_tenant_ivr_config, make_language_selection_hook
    from src.backend.voice.tenant_telephony import resolve_telephony_destination_from_db

    t, other = f"t-ivr-{uuid.uuid4().hex[:8]}", f"t-ivr-{uuid.uuid4().hex[:8]}"
    dest = f"ivr-{uuid.uuid4().hex[:8]}"
    with psycopg.connect(ADMIN, autocommit=True) as c:
        for x in (t, other):
            c.execute("INSERT INTO tenants (id, name, slug, is_active, created_at, updated_at) VALUES (%s,%s,%s,true,now(),now())",
                      (x, "IVR test", x))
        c.execute("INSERT INTO tenant_telephony_configs (id, tenant_id, inbound_destination, endpoint_name, assigned_agent_role, "
                  "is_enabled, max_concurrent_calls, human_escalation_ext, recording_enabled, recording_retention_days, "
                  "config_version, ivr_enabled, ivr_language_map, ivr_default_language, ivr_timeout_ms, created_at, updated_at) "
                  "VALUES (%s,%s,%s,'7000','customer_voice_agent',true,2,'2000',false,90,1,true,%s,'en-US',4000,now(),now())",
                  (str(uuid.uuid4()), t, dest, json.dumps({"1": "fr-FR", "2": "en-US"})))
        with pytest.raises(psycopg.errors.CheckViolation):           # '0' can never become a language key
            c.execute("UPDATE tenant_telephony_configs SET ivr_language_map = '{\"0\":\"fr-FR\"}' WHERE tenant_id=%s", (t,))

    async def run():
        engine = create_async_engine(APP_ASYNC, poolclass=NullPool)
        maker = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
        try:
            row = await resolve_telephony_destination_from_db(dest, session_factory=maker)
            via_resolver = await load_tenant_ivr_config(row["tenant_id"], row, session_factory=maker)
            via_row = await load_tenant_ivr_config(t, None, session_factory=maker)
            none_for_other = await load_tenant_ivr_config(other, None, session_factory=maker)
            call = str(uuid.uuid4())
            hook = make_language_selection_hook(session_factory=maker)
            await hook(call, t, {"language": "en-US", "source": "dtmf_ivr", "digit": "2",
                                 "attempts": {"invalid": 0, "timeouts": 0, "replays": 0}})
            async with maker() as s:
                await bind_tenant_context(s, t)
                sess = (await s.execute(text("SELECT language, metadata_json, channel_type FROM voice_sessions "
                                             "WHERE session_id = :s"), {"s": f"sip_{call[:16]}"})).mappings().first()
                audit = (await s.execute(text("SELECT payload FROM audit_logs WHERE resource_id = :s AND "
                                              "event_type = 'VOICE_LANGUAGE_SELECTED'"), {"s": f"sip_{call[:16]}"})).scalar()
            async with maker() as s:                                     # other tenant cannot see the record
                await bind_tenant_context(s, other)
                leak = (await s.execute(text("SELECT count(*) FROM voice_sessions WHERE session_id = :s"),
                                        {"s": f"sip_{call[:16]}"})).scalar()
            return row, via_resolver, via_row, none_for_other, dict(sess), audit, leak
        finally:
            await engine.dispose()
    try:
        row, via_resolver, via_row, none_for_other, sess, audit, leak = asyncio.run(run())
        assert row["tenant_id"] == t and row["ivr_enabled"] is True
        for cfg in (via_resolver, via_row):
            assert cfg.enabled and cfg.keys == {"1": "fr-FR", "2": "en-US"}
            assert cfg.default_language == "en-US" and cfg.timeout_s == 4.0
        assert none_for_other is None
        assert sess["language"] == "en-US" and sess["channel_type"] == "SIP"
        assert sess["metadata_json"]["language_selection"]["source"] == "dtmf_ivr"
        assert audit["language"] == "en-US" and audit["source"] == "dtmf_ivr" and audit["digit"] == "2"
        assert leak == 0
    finally:
        with psycopg.connect(ADMIN, autocommit=True) as c:
            for x in (t, other):
                c.execute("DELETE FROM audit_logs WHERE tenant_id = %s", (x,))
                c.execute("DELETE FROM tenants WHERE id = %s", (x,))
            left = c.execute("SELECT (SELECT count(*) FROM voice_sessions WHERE tenant_id = ANY(%s)) + "
                             "(SELECT count(*) FROM tenant_telephony_configs WHERE tenant_id = ANY(%s)) + "
                             "(SELECT count(*) FROM audit_logs WHERE tenant_id = ANY(%s))", ([t, other],) * 3).fetchone()[0]
        assert left == 0
