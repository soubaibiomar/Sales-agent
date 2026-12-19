"""
C05 extension acceptance: multi-tenant DTMF language IVR over GENUINE SIP/RTP.

Each case is a real SIP dialog (PJSIP digest auth over TCP, G.711 u-law RTP, RFC 4733 telephone-event key
presses) from local endpoint 1001 to extension 7000 on the `selia-asterisk-pbx` Asterisk 24 container.
Asterisk turns the RFC 4733 events into AudioSocket 0x03 frames for Selia's AudioSocketServer, which:
  * resolves the tenant server-side through the SECURITY DEFINER `resolve_telephony_destination('7000')`
    (a disposable tenant row on the real dev PostgreSQL, app role `sales_app_user`, FORCE RLS),
  * plays the tenant's language menu (Piper prompts), handles the keys, locks the language,
  * plays the AI/recording disclosure in that language, then runs real turns (faster-whisper with the locked
    language, CustomerVoiceAgent + local Qwen, Piper) back over RTP,
  * transfers '0' to the human agent through a real AMI Redirect to selia-transfer/2000 -> PJSIP/1002
    (a registered SIP UAS in this script answers and sends RTP).
Received audio is transcribed independently (no language hint) to check what the caller actually heard.
The disposable tenant and every row it owns are deleted at the end (count verified).

Usage:  python -m scripts.c05_language_ivr_sip_acceptance [--only key1,key2,...]
Requires: selia-asterisk-pbx (7000 -> host.docker.internal:9092, 2000 -> PJSIP/1002), dev PostgreSQL with
migration 026, Ollama (qwen3.5:4b) for the agent turns.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import socket
import struct
import subprocess
import sys
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

if sys.platform == "win32":  # psycopg async needs a selector loop on Windows
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

import psycopg
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from scripts.c05_handoff_outbound_recovery import _human_agent_1002_thread
from scripts.sip_live_call_harness import _save_wav
from scripts.ssi_sip_acceptance import SipCall
from src.backend.core.database import bind_tenant_context
from src.backend.voice import speech_engines
from src.backend.voice.audiosocket_bridge import AudioSocketServer, build_selia_audiosocket_turn_handler
from src.backend.voice.language_ivr import IvrPromptCache, load_tenant_ivr_config, make_language_selection_hook
from src.backend.voice.speech_engines import SpeechToTextEngine, TextToSpeechEngine
from src.backend.voice.tenant_telephony import AsteriskAMIClient, resolve_telephony_destination_from_db
from tests.pg_target import PG_TARGET

OUT = Path("evidence/commercial/c05_language_ivr_sip")
ADMIN = f"postgresql://postgres:postgres_dev_password_change_in_prod@{PG_TARGET}"
APP_ASYNC = f"postgresql+psycopg://sales_app_user:sales_app_dev_password@{PG_TARGET}"
TENANT = f"t-ivrsip-{uuid.uuid4().hex[:8]}"
PRODUCTS = [("p-400", "PANEL-400", "Panneau Solaire 400W", "SOLAR", 180000),
            ("p-inv", "INV-5K", "Onduleur Hybride 5kW", "INVERTER", 650000)]
UTTER = {"en-US": "Hello, I am looking for a solar panel for my house.",
         "fr-FR": "Bonjour, je cherche un panneau solaire pour ma maison.",
         "ar-MA": "مرحبا، أبحث عن لوح شمسي لمنزلي."}
CASES: List[Dict[str, Any]] = [
    {"id": "key1", "keys": ["1"], "expect": ("en-US", "dtmf_ivr"), "turn": True},
    {"id": "key2", "keys": ["2"], "expect": ("fr-FR", "dtmf_ivr"), "turn": True},
    {"id": "key3", "keys": ["3"], "expect": ("ar-MA", "dtmf_ivr"), "turn": True},
    {"id": "key9-then-2", "keys": ["9", "2"], "expect": ("fr-FR", "dtmf_ivr"), "turn": False},
    {"id": "timeout", "keys": [], "expect": ("fr-FR", "default_timeout"), "turn": False},
    {"id": "key0-in-ivr", "keys": ["0"], "expect": (None, None), "transfer": True},
    {"id": "key0-mid-call", "keys": ["1"], "expect": ("en-US", "dtmf_ivr"), "turn": True, "mid_call_zero": True},
    # regression: transcript redaction on the IVR path (a published test card number, never a real one)
    {"id": "redaction", "keys": ["2"], "expect": ("fr-FR", "dtmf_ivr"), "turn": True,
     "utterance": "Mon numéro de carte bancaire est 4111 1111 1111 1111."},
]

ASR_CALLS: List[Dict[str, Any]] = []
EVENTS: Dict[str, List] = {}
_orig_transcribe = SpeechToTextEngine.transcribe.__func__


def _logged_transcribe(cls, pcm, sample_rate=16000, hint_language=None):
    """Real faster-whisper call made by the bridge; records the language it locked (whisper `language=`)."""
    res = _orig_transcribe(cls, pcm, sample_rate, hint_language)
    ASR_CALLS.append({"hint": hint_language, "whisper_language": speech_engines.APP_TO_WHISPER_LANG.get(hint_language or ""),
                          "text": res.text, "t": time.perf_counter()})
    return res


class DtmfCall(SipCall):
    """SipCall + RFC 4733 telephone-event (PT 101) negotiation and key presses."""

    def _invite(self, cseq, auth=None):
        raw = super()._invite(cseq, auth).decode()
        head, sdp = raw.split("\r\n\r\n", 1)
        sdp = sdp.replace("RTP/AVP 0\r\n", "RTP/AVP 0 101\r\n").replace(
            "a=sendrecv", "a=rtpmap:101 telephone-event/8000\r\na=fmtp:101 0-16\r\na=sendrecv")
        head = head.rsplit("Content-Length:", 1)[0] + f"Content-Length: {len(sdp)}"
        return (head + "\r\n\r\n" + sdp).encode()

    def dtmf(self, digit: str) -> float:
        ev = "0123456789*#".index(digit)
        ts, sent = self.ts, time.perf_counter()
        for i in range(8):
            end = i >= 5
            dur = 160 * (i + 1) if not end else 160 * 6
            payload = struct.pack("!BBH", ev, (0x80 if end else 0) | 10, dur)
            marker = 0x80 if i == 0 else 0
            self.rtp.sendto(struct.pack("!BBHII", 0x80, marker | 101, self.seq & 0xFFFF, ts & 0xFFFFFFFF, self.ssrc)
                            + payload, (self.host, self.remote_rtp))
            self.seq += 1
            time.sleep(0.02)
        self.ts += 160 * 6
        return sent

    def say_in(self, text_: str, lang: str) -> float:
        return self.say(text_, lang)


def _heard(pcm: bytes) -> Dict[str, Any]:
    """Independent check of what the caller heard: whisper with NO language hint (auto-detect)."""
    if not pcm or len(pcm) < 16000:
        return {"text": "", "detected": None, "seconds": round(len(pcm) / 16000, 2)}
    tr = _orig_transcribe(SpeechToTextEngine, pcm, 8000, None)  # not logged: caller-side check
    return {"text": tr.text, "detected": tr.language, "seconds": round(len(pcm) / 16000, 2)}


def _listen_for(c: "DtmfCall", seconds: float) -> bytes:
    """Keeps the RTP leg open for a fixed time (listen() alone stops at the first long silence)."""
    end, pcm = time.perf_counter() + seconds, bytearray()
    while time.perf_counter() < end:
        pcm.extend(c.listen(max_s=max(0.2, end - time.perf_counter()))["pcm"])
    return bytes(pcm)


def run_case(case: Dict[str, Any], rtp_port: int, before_zero=None) -> Dict[str, Any]:
    out = _run_case_rtp(case, rtp_port, before_zero)
    for k, v in list(out.items()):   # transcribe only after the call: ASR time never delays a key press
        if isinstance(v, dict) and "__pcm" in v:
            out[k] = {**{x: y for x, y in v.items() if x != "__pcm"}, **_heard(v["__pcm"])}
    return out


def _pcm(pcm: bytes, **extra) -> Dict[str, Any]:
    return {"__pcm": pcm, **extra}


def _run_case_rtp(case: Dict[str, Any], rtp_port: int, before_zero=None) -> Dict[str, Any]:
    c = DtmfCall(rtp_port)
    out: Dict[str, Any] = {"id": case["id"], "keys": case["keys"]}
    try:
        out["sip_setup_ms"] = c.connect()
        out["call_started"] = time.perf_counter()
        menu = c.listen(max_s=2.0)                       # the menu is playing
        out["menu_audio_before_key_s"] = round(len(menu["pcm"]) / 16000, 2)
        out["dtmf_sent"] = []
        for k in case["keys"]:
            out["dtmf_sent"].append((k, c.dtmf(k)))
            if k == "9":
                inv = c.listen(max_s=2.5)                # invalid-choice prompt then menu again
                out["after_invalid_heard"] = _pcm(inv["pcm"])
        if case.get("transfer"):
            human = c.listen(max_s=12.0)
            out["caller_heard_after_transfer"] = _pcm(human["pcm"], voiced_packets=human["voiced_packets"])
            out["bye"] = c.bye()
            return out
        if not case["keys"]:                             # silence: menu, 5 s, menu again, 5 s, then disclosure
            out["no_key_heard_s"] = round(len(_listen_for(c, 34.0)) / 16000, 2)
        disc = c.listen(max_s=25.0)
        out["disclosure_heard"] = _pcm(disc["pcm"])
        if case.get("turn"):
            lang = case["expect"][0]
            out["utterance_end"] = c.say_in(case.get("utterance") or UTTER[lang], lang)
            reply = c.listen(max_s=150.0)                 # Arabic falls through to the local model
            out["reply_first_audio_ms"] = reply["first_audio_ms_after_speech_end"]
            out["reply_heard"] = _pcm(reply["pcm"])
            if reply["pcm"]:
                _save_wav(OUT / f"{case['id']}_reply.wav", reply["pcm"], 8000)
        if case.get("mid_call_zero"):
            if before_zero:
                before_zero()                            # human agent 1002 registers just before the key
            out["mid_call_zero_sent"] = c.dtmf("0")
            human = c.listen(max_s=12.0)
            out["caller_heard_after_transfer"] = _pcm(human["pcm"], voiced_packets=human["voiced_packets"])
        out["bye"] = c.bye()
    except Exception as exc:  # noqa: BLE001
        out["error"] = f"{type(exc).__name__}: {exc}"
    finally:
        c.close()
    return out


def _active_1001_channel() -> Optional[str]:
    p = subprocess.run(["docker", "exec", "selia-asterisk-pbx", "asterisk", "-rx", "core show channels concise"],
                       capture_output=True, text=True, check=False)
    for line in p.stdout.splitlines():
        if line.startswith("PJSIP/1001-"):
            return line.split("!")[0].strip()
    return None


def seed() -> None:
    with psycopg.connect(ADMIN, autocommit=True) as c:
        c.execute("INSERT INTO tenants (id, name, slug, is_active, created_at, updated_at) VALUES (%s,%s,%s,true,now(),now())",
                  (TENANT, "Atlas Solar (IVR acceptance)", TENANT))
        for pid, sku, name, cat, price in PRODUCTS:
            c.execute("INSERT INTO products (id, tenant_id, sku, name, category, base_price_cents, currency, is_active, "
                      "created_at, updated_at) VALUES (%s,%s,%s,%s,%s,%s,'MAD',true,now(),now())",
                      (f"{TENANT}-{pid}", TENANT, sku, name, cat, price))
        c.execute("INSERT INTO tenant_telephony_configs (id, tenant_id, inbound_destination, endpoint_name, assigned_agent_role, "
                  "is_enabled, max_concurrent_calls, human_escalation_ext, recording_enabled, recording_retention_days, "
                  "config_version, ivr_enabled, ivr_language_map, ivr_default_language, ivr_timeout_ms, created_at, updated_at) "
                  "VALUES (%s,%s,'7000','7000','customer_voice_agent',true,2,'2000',false,90,1,true,NULL,'fr-FR',5000,now(),now())",
                  (str(uuid.uuid4()), TENANT))


def cleanup() -> int:
    with psycopg.connect(ADMIN, autocommit=True) as c:
        c.execute("DELETE FROM audit_logs WHERE tenant_id = %s", (TENANT,))
        c.execute("DELETE FROM tenants WHERE id = %s", (TENANT,))
        tables = [r[0] for r in c.execute(
            "SELECT table_name FROM information_schema.columns WHERE column_name='tenant_id' AND table_schema='public' "
            "AND table_name IN (SELECT tablename FROM pg_tables WHERE schemaname='public')").fetchall()]
        return sum(c.execute(f'SELECT count(*) FROM "{t}" WHERE tenant_id = %s', (TENANT,)).fetchone()[0] for t in tables) + \
            c.execute("SELECT count(*) FROM tenants WHERE id = %s", (TENANT,)).fetchone()[0]


async def inspect_db(maker) -> Dict[str, Any]:
    async with maker() as s:
        await bind_tenant_context(s, TENANT)
        sessions = (await s.execute(text(
            "SELECT session_id, language, channel_type, metadata_json->'language_selection' AS sel, turns_count "
            "FROM voice_sessions ORDER BY created_at"))).mappings().all()
        audits = (await s.execute(text(
            "SELECT resource_id, payload FROM audit_logs WHERE event_type='VOICE_LANGUAGE_SELECTED' ORDER BY timestamp"))).mappings().all()
        transcripts = (await s.execute(text(
            # redacted text only: the evidence file never carries the raw transcript
            "SELECT session_id, turn_index, speaker_type, language, redacted_text FROM voice_transcripts "
            "ORDER BY created_at"))).mappings().all()
    return {"sessions": [dict(r) for r in sessions], "audits": [dict(r) for r in audits],
            "transcripts": [dict(r) for r in transcripts]}


async def main(only: Optional[List[str]]) -> None:
    os.environ.setdefault("RAG_EMBEDDING_BACKEND", "hashing")
    OUT.mkdir(parents=True, exist_ok=True)
    SpeechToTextEngine.transcribe = classmethod(_logged_transcribe)
    t0 = time.perf_counter()
    SpeechToTextEngine._load()
    TextToSpeechEngine.synthesize("Prêt.", "fr-FR")
    seed()
    engine = create_async_engine(APP_ASYNC, poolclass=NullPool)
    maker = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    ami = AsteriskAMIClient(host="127.0.0.1", port=5038, username="selia_ami",
                            secret=os.environ.get("SELIA_AMI_SECRET", "selia_local_dev_ami_secret_2026"))
    prompts = IvrPromptCache()
    lock_times: Dict[str, Dict[str, Any]] = {}
    transfers: List[Dict[str, Any]] = []
    persist = make_language_selection_hook(session_factory=maker)

    async def _resolver(ext):
        return await resolve_telephony_destination_from_db(ext, session_factory=maker)

    async def _ivr_loader(tenant_id, dest_cfg):
        return await load_tenant_ivr_config(tenant_id, dest_cfg, session_factory=maker)

    async def _selected(call_uuid, tenant_id, sel):
        lock_times[call_uuid] = {"t": time.perf_counter(), **sel}
        await persist(call_uuid, tenant_id, sel)

    async def _transfer(st):
        t = time.perf_counter()
        ch = None
        for _ in range(20):
            ch = await asyncio.to_thread(_active_1001_channel)
            if ch:
                break
            await asyncio.sleep(0.1)
        res = await ami.redirect_channel_to_human(channel=ch or "", human_exten=st.human_escalation_ext,
                                                  context="selia-transfer") if ch else {"transferred": False}
        transfers.append({"call_uuid": st.call_uuid, "t": t, "ivr_phase": st.ivr_phase,
                          "transferred": res.get("transferred"), "human_exten": st.human_escalation_ext})
        return {"transferred": bool(res.get("transferred")), "human_exten": st.human_escalation_ext}

    srv = AudioSocketServer(host="0.0.0.0", port=9092, default_tenant_id="unused-default", destination_ext="7000",
                            destination_resolver=_resolver,
                            turn_handler=build_selia_audiosocket_turn_handler(language="fr-FR", session_factory=maker),
                            silence_frames_to_commit=15, energy_threshold=300, on_human_transfer=_transfer,
                            ivr_config_loader=_ivr_loader, ivr_prompts=prompts, on_language_selected=_selected)
    await srv.start()
    warm_cfg = await _ivr_loader(TENANT, await _resolver("7000"))
    await asyncio.to_thread(prompts.warm, warm_cfg)
    results: List[Dict[str, Any]] = []
    left = -1
    try:
        for i, case in enumerate(c for c in CASES if not only or c["id"] in only):
            human_box: Dict[str, Any] = {}
            holder: Dict[str, threading.Thread] = {}

            def _start_human(i=i, human_box=human_box, holder=holder):
                ready = threading.Event()
                th = threading.Thread(target=_human_agent_1002_thread, daemon=True, kwargs={
                    "sip_host": "127.0.0.1", "sip_port": 5060, "local_rtp_port": 10350 + i * 2,
                    "spoken_reply": "Bonjour, je suis votre conseiller humain et je prends le relais.",
                    "ready_ev": ready, "out_box": human_box, "mode": "human_handoff"})
                th.start()
                ready.wait(timeout=8.0)
                holder["t"] = th
            if case.get("transfer"):
                _start_human()
            before = set(srv.sessions)
            asr_before = len(ASR_CALLS)
            res = await asyncio.to_thread(run_case, case, 10300 + i * 2,
                                          _start_human if case.get("mid_call_zero") else None)
            human_thread = holder.get("t")
            if human_thread:
                human_thread.join(timeout=20.0)
                res["human_agent_1002"] = {k: v for k, v in human_box.items() if k != "rx_transcript"}
            await asyncio.sleep(1.5)
            new = [u for u in srv.sessions if u not in before]
            st = srv.sessions[new[-1]] if new else None
            res["server"] = None if st is None else {
                "call_uuid": st.call_uuid, "tenant_id": st.tenant_id, "ivr_phase": st.ivr_phase,
                "selected_language": st.selected_language, "source": st.language_selection_source,
                "dtmf_digits": st.dtmf_digits, "ivr_events": st.ivr.events if st.ivr else None,
                "human_transfer_requested": st.human_transfer_requested, "transfer_result": st.transfer_result}
            lock = lock_times.get(st.call_uuid) if st else None
            if lock and res.get("dtmf_sent"):
                res["dtmf_to_lock_ms"] = round((lock["t"] - res["dtmf_sent"][-1][1]) * 1000, 1)
            res["asr_calls"] = [{k: v for k, v in a.items() if k != "t"} for a in ASR_CALLS[asr_before:]]
            res["transfers"] = [{k: v for k, v in tr.items() if k != "t"} for tr in transfers
                                if st and tr["call_uuid"] == st.call_uuid]
            for tr in transfers:
                if st and tr["call_uuid"] == st.call_uuid and res.get("dtmf_sent"):
                    zero_t = res.get("mid_call_zero_sent") or res["dtmf_sent"][-1][1]
                    res["dtmf0_to_transfer_ms"] = round((tr["t"] - zero_t) * 1000, 1)
            for k in ("call_started", "utterance_end", "mid_call_zero_sent"):
                res.pop(k, None)
            res["dtmf_sent"] = [k for k, _ in res.get("dtmf_sent", [])]
            results.append(res)
            print(json.dumps({"case": case["id"], "lang": res["server"] and res["server"]["selected_language"],
                              "source": res["server"] and res["server"]["source"], "err": res.get("error")},
                             ensure_ascii=False), flush=True)
            await asyncio.sleep(2.0)
        db = await inspect_db(maker)
    finally:
        await srv.stop()
        await engine.dispose()
        left = cleanup()
    report = {"generated_at": datetime.now(timezone.utc).isoformat(), "tenant": "disposable (deleted)",
              "asterisk": "selia-asterisk-pbx (Asterisk 24, PJSIP TCP, PCMU + telephone-event/8000)",
              "prompt_synthesis_ms": prompts.synthesis_ms, "cases": results, "db": db,
              "leftover_rows_after_cleanup": left, "wall_s": round(time.perf_counter() - t0, 1)}
    (OUT / "results.json").write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print(f"leftover rows: {left}; wrote {OUT / 'results.json'}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default="")
    a = ap.parse_args()
    asyncio.run(main([x for x in a.only.split(",") if x] or None))
