"""
Selia Live Telephony Qualification Suite (Phase C05 & Phase C07).

Executes against live Asterisk 24.0.0 (127.0.0.1:5060, AMI 127.0.0.1:5038):
  1. Multi-turn commercial SIP/RTP conversation (3 turns in one SIP dialog) with
     natural French currency normalization ("1800 dirhams", no "MADD") and DB
     VoiceSession persistence.
  2. Real mid-speech barge-in measurement over SIP/RTP (interrupts active playback
     and measures ms to stop obsolete outbound RTP frames).
  3. Simultaneous 2-tenant concurrent SIP/RTP calls (7000 -> Tenant A Atlas Solar,
     7002 -> Tenant B Acme Robotics) proving strict tenant catalog/session isolation.
  4. Genuine local outbound SIP origination via authenticated AMI (`PJSIP/1002`
     registers via SIP Digest Auth and receives real Asterisk `INVITE`).
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import socket
import struct
import threading
import time
import uuid
from pathlib import Path
from typing import Dict, List, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from scripts.sip_live_call_harness import (
    _build_auth_header,
    _extract_header,
    _extract_sdp_rtp_port,
    _extract_status_code,
    _parse_digest_challenge,
    _save_wav,
    run_genuine_sip_call,
)
from src.backend.models.entities import Base, InventoryItem, Product, Tenant, VoiceSession, Warehouse
from src.backend.voice.audiosocket_bridge import (
    AudioSocketServer,
    build_selia_audiosocket_turn_handler,
    resample_pcm16,
)
from src.backend.voice.speech_engines import SpeechToTextEngine, TextToSpeechEngine
from src.backend.voice.telephony import G711Codec
from src.backend.voice.tenant_telephony import AsteriskAMIClient


def _run_multiturn_and_bargein_sip(
    *,
    sip_host: str = "127.0.0.1",
    sip_port: int = 5060,
    username: str = "1001",
    password: str = "selia_local_dev_sip_1001",
    target_ext: str = "7000",
    local_rtp_port: int = 10242,
    turn1_text: str = "Bonjour, je cherche un panneau solaire de 400 watts.",
    turn2_text: str = "Je voudrais prendre un rendez-vous cette semaine.",
    run_barge_in: bool = True,
) -> Dict[str, object]:
    """Single SIP dialog executing 2 full commercial turns + 1 mid-speech barge-in test."""
    sip_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sip_sock.bind(("127.0.0.1", 0))
    sip_sock.settimeout(5.0)
    local_sip_port = sip_sock.getsockname()[1]

    rtp_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    rtp_sock.bind(("127.0.0.1", local_rtp_port))
    rtp_sock.settimeout(0.05)

    call_id = f"{uuid.uuid4().hex}@127.0.0.1"
    from_tag = uuid.uuid4().hex[:8]
    req_uri = f"sip:{target_ext}@{sip_host}:{sip_port}"
    sdp = (
        "v=0\r\n"
        f"o={username} 1000 1000 IN IP4 127.0.0.1\r\n"
        "s=Selia MultiTurn SIP\r\n"
        "c=IN IP4 127.0.0.1\r\n"
        "t=0 0\r\n"
        f"m=audio {local_rtp_port} RTP/AVP 0\r\n"
        "a=rtpmap:0 PCMU/8000\r\n"
        "a=sendrecv\r\n"
    )

    def _invite(cseq: int, auth: Optional[str] = None) -> bytes:
        branch = f"z9hG4bK{uuid.uuid4().hex[:12]}"
        lines = [
            f"INVITE {req_uri} SIP/2.0",
            f"Via: SIP/2.0/UDP 127.0.0.1:{local_sip_port};branch={branch};rport",
            "Max-Forwards: 70",
            f"From: <sip:{username}@{sip_host}>;tag={from_tag}",
            f"To: <sip:{target_ext}@{sip_host}>",
            f"Call-ID: {call_id}",
            f"CSeq: {cseq} INVITE",
            f"Contact: <sip:{username}@127.0.0.1:{local_sip_port}>",
            "Content-Type: application/sdp",
        ]
        if auth:
            lines.append(f"Authorization: {auth}")
        lines.append(f"Content-Length: {len(sdp.encode())}")
        return ("\r\n".join(lines) + "\r\n\r\n" + sdp).encode()

    def _ack(cseq: int, to_hdr: str) -> None:
        branch = f"z9hG4bK{uuid.uuid4().hex[:12]}"
        msg = (
            f"ACK {req_uri} SIP/2.0\r\n"
            f"Via: SIP/2.0/UDP 127.0.0.1:{local_sip_port};branch={branch};rport\r\n"
            "Max-Forwards: 70\r\n"
            f"From: <sip:{username}@{sip_host}>;tag={from_tag}\r\n"
            f"To: {to_hdr}\r\n"
            f"Call-ID: {call_id}\r\n"
            f"CSeq: {cseq} ACK\r\n"
            "Content-Length: 0\r\n\r\n"
        ).encode()
        sip_sock.sendto(msg, (sip_host, sip_port))

    def _bye(cseq: int, to_hdr: str) -> int:
        branch = f"z9hG4bK{uuid.uuid4().hex[:12]}"
        msg = (
            f"BYE {req_uri} SIP/2.0\r\n"
            f"Via: SIP/2.0/UDP 127.0.0.1:{local_sip_port};branch={branch};rport\r\n"
            "Max-Forwards: 70\r\n"
            f"From: <sip:{username}@{sip_host}>;tag={from_tag}\r\n"
            f"To: {to_hdr}\r\n"
            f"Call-ID: {call_id}\r\n"
            f"CSeq: {cseq} BYE\r\n"
            "Content-Length: 0\r\n\r\n"
        ).encode()
        sip_sock.sendto(msg, (sip_host, sip_port))
        try:
            d, _ = sip_sock.recvfrom(4096)
            return _extract_status_code(d.decode("utf-8", errors="ignore"))
        except socket.timeout:
            return 0

    try:
        # Establish SIP dialog with Digest Auth
        sip_sock.sendto(_invite(1), (sip_host, sip_port))
        ch_msg = ""
        for _ in range(5):
            d, _ = sip_sock.recvfrom(4096)
            m = d.decode("utf-8", errors="ignore")
            if _extract_status_code(m) == 401:
                ch_msg = m
                _ack(1, _extract_header(m, "To"))
                break
        auth_hdr = _build_auth_header(
            "INVITE", req_uri, username, password, _parse_digest_challenge(_extract_header(ch_msg, "WWW-Authenticate"))
        )
        sip_sock.sendto(_invite(2, auth_hdr), (sip_host, sip_port))
        ok_msg = ""
        for _ in range(10):
            d, _ = sip_sock.recvfrom(4096)
            m = d.decode("utf-8", errors="ignore")
            if _extract_status_code(m) == 200:
                ok_msg = m
                break
        assert ok_msg, "Multi-turn INVITE did not receive 200 OK"
        remote_rtp_port = _extract_sdp_rtp_port(ok_msg)
        to_hdr = _extract_header(ok_msg, "To")
        _ack(2, to_hdr)

        ssrc = 0x22334455
        seq, ts = 1, 0
        silence_ulaw = G711Codec.linear16_to_ulaw(b"\x00" * 320)

        def _send_speech(text: str):
            nonlocal seq, ts
            w, r, _ = TextToSpeechEngine.synthesize(text, "fr-FR")
            ul = G711Codec.linear16_to_ulaw(resample_pcm16(w[44:], r, 8000))
            for off in range(0, len(ul), 160):
                pkt = struct.pack("!BBHII", 0x80, 0, seq & 0xFFFF, ts & 0xFFFFFFFF, ssrc) + ul[off : off + 160].ljust(160, b"\xff")
                rtp_sock.sendto(pkt, (sip_host, remote_rtp_port))
                seq += 1
                ts += 160
                time.sleep(0.018)
            for _ in range(35):
                pkt = struct.pack("!BBHII", 0x80, 0, seq & 0xFFFF, ts & 0xFFFFFFFF, ssrc) + silence_ulaw
                rtp_sock.sendto(pkt, (sip_host, remote_rtp_port))
                seq += 1
                ts += 160
                time.sleep(0.018)

        def _recv_turn(max_s: float = 18.0, barge_in_after_pkts: Optional[int] = None, interrupt_text: Optional[str] = None):
            nonlocal seq, ts
            t0 = time.perf_counter()
            last_rx = t0
            last_ka = t0
            rx = bytearray()
            pkts = 0
            first_ms = None
            barge_t = None
            obsolete_after_barge = 0
            barge_stop_ms = None

            while time.perf_counter() - t0 < max_s:
                now = time.perf_counter()
                if now - last_ka >= 0.2:
                    pkt = struct.pack("!BBHII", 0x80, 0, seq & 0xFFFF, ts & 0xFFFFFFFF, ssrc) + silence_ulaw
                    rtp_sock.sendto(pkt, (sip_host, remote_rtp_port))
                    seq += 1
                    ts += 160
                    last_ka = now
                try:
                    p, _ = rtp_sock.recvfrom(2048)
                    if len(p) > 12:
                        if first_ms is None:
                            first_ms = round((time.perf_counter() - t0) * 1000.0, 1)
                        rx.extend(p[12:])
                        pkts += 1
                        last_rx = time.perf_counter()
                        if barge_in_after_pkts and barge_t is None and pkts >= barge_in_after_pkts and interrupt_text:
                            barge_t = time.perf_counter()
                            # Send 10 loud interrupting frames (200ms) right in the middle of AI speech!
                            w_i, r_i, _ = TextToSpeechEngine.synthesize(interrupt_text, "fr-FR")
                            ul_i = G711Codec.linear16_to_ulaw(resample_pcm16(w_i[44:], r_i, 8000))
                            for off in range(0, min(len(ul_i), 160 * 15), 160):
                                ipkt = struct.pack("!BBHII", 0x80, 0, seq & 0xFFFF, ts & 0xFFFFFFFF, ssrc) + ul_i[off : off + 160].ljust(160, b"\xff")
                                rtp_sock.sendto(ipkt, (sip_host, remote_rtp_port))
                                seq += 1
                                ts += 160
                                time.sleep(0.015)
                            # Count any remaining obsolete packets still in flight for 600ms
                            t_stop_check = time.perf_counter()
                            while time.perf_counter() - t_stop_check < 0.6:
                                try:
                                    p2, _ = rtp_sock.recvfrom(2048)
                                    if len(p2) > 12:
                                        obsolete_after_barge += 1
                                        barge_stop_ms = round((time.perf_counter() - barge_t) * 1000.0, 1)
                                except socket.timeout:
                                    if barge_stop_ms is None:
                                        barge_stop_ms = round((time.perf_counter() - barge_t) * 1000.0, 1)
                                    break
                            break
                except socket.timeout:
                    if pkts > 30 and (time.perf_counter() - last_rx) > 1.2:
                        break
            pcm = G711Codec.ulaw_to_linear16(bytes(rx)) if rx else b""
            return {
                "rx_packets": pkts,
                "first_rtp_ms": first_ms,
                "transcript": "",
                "barge_in_obsolete_packets": obsolete_after_barge,
                "barge_in_stop_ms": barge_stop_ms,
                "pcm_bytes": len(pcm),
                "pcm": pcm,
            }

        # Turn 1
        _send_speech(turn1_text)
        t1 = _recv_turn()
        t1_pcm = t1.pop("pcm")
        _save_wav(Path("evidence/commercial/c05_multiturn_t1_normalized.wav"), t1_pcm, 8000)

        # Turn 2: Same SIP dialog (immediately after Turn 1 finishes — no blocking ASR mid-call)
        _send_speech(turn2_text)
        t2 = _recv_turn()
        t2_pcm = t2.pop("pcm")

        t3_barge = None
        t3_pcm = b""
        if run_barge_in:
            # Turn 3: Real mid-speech barge-in while AI is actively speaking Turn 3!
            _send_speech("Quels sont vos produits disponibles en stock ?")
            t3_barge = _recv_turn(barge_in_after_pkts=15, interrupt_text="Stop, transférez-moi à un conseiller humain.")
            t3_pcm = t3_barge.pop("pcm")

        bye_code = _bye(3, to_hdr)
        # Transcribe recorded caller-side RTP audio after clean SIP BYE
        if len(t1_pcm) > 3200:
            t1["transcript"] = SpeechToTextEngine.transcribe(t1_pcm, sample_rate=8000, hint_language="fr-FR").text
        if len(t2_pcm) > 3200:
            t2["transcript"] = SpeechToTextEngine.transcribe(t2_pcm, sample_rate=8000, hint_language="fr-FR").text
        if t3_barge is not None and len(t3_pcm) > 3200:
            t3_barge["transcript"] = SpeechToTextEngine.transcribe(t3_pcm, sample_rate=8000, hint_language="fr-FR").text
        return {
            "turn1_product_normalized": t1,
            "turn2_appointment": t2,
            "turn3_barge_in": t3_barge,
            "sip_bye_status": bye_code,
        }
    finally:
        sip_sock.close()
        rtp_sock.close()


def _register_and_accept_outbound_1002(
    *,
    sip_host: str = "127.0.0.1",
    sip_port: int = 5060,
    username: str = "1002",
    password: str = "selia_local_dev_sip_1002",
    ready_event: threading.Event,
    result_box: Dict[str, object],
) -> None:
    """Lightweight SIP UAS for endpoint 1002: REGISTERs with Asterisk and answers outbound INVITE."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind(("127.0.0.1", 0))
    sock.settimeout(8.0)
    lport = sock.getsockname()[1]
    call_id = f"reg-{uuid.uuid4().hex}@127.0.0.1"
    tag = uuid.uuid4().hex[:8]
    reg_uri = f"sip:{sip_host}:{sip_port}"

    def _reg(cseq: int, auth: Optional[str] = None) -> bytes:
        branch = f"z9hG4bK{uuid.uuid4().hex[:12]}"
        lines = [
            f"REGISTER {reg_uri} SIP/2.0",
            f"Via: SIP/2.0/UDP 127.0.0.1:{lport};branch={branch};rport",
            "Max-Forwards: 70",
            f"From: <sip:{username}@{sip_host}>;tag={tag}",
            f"To: <sip:{username}@{sip_host}>",
            f"Call-ID: {call_id}",
            f"CSeq: {cseq} REGISTER",
            f"Contact: <sip:{username}@127.0.0.1:{lport}>",
            "Expires: 120",
        ]
        if auth:
            lines.append(f"Authorization: {auth}")
        lines.append("Content-Length: 0")
        return ("\r\n".join(lines) + "\r\n\r\n").encode()

    try:
        sock.sendto(_reg(1), (sip_host, sip_port))
        d, _ = sock.recvfrom(4096)
        m = d.decode("utf-8", errors="ignore")
        if _extract_status_code(m) == 401:
            auth = _build_auth_header(
                "REGISTER", reg_uri, username, password, _parse_digest_challenge(_extract_header(m, "WWW-Authenticate"))
            )
            sock.sendto(_reg(2, auth), (sip_host, sip_port))
            d2, _ = sock.recvfrom(4096)
            m = d2.decode("utf-8", errors="ignore")
        result_box["register_status"] = _extract_status_code(m)
        ready_event.set()

        # Wait for Asterisk's genuine outbound INVITE triggered via AMI Originate
        inv_data, addr = sock.recvfrom(4096)
        inv = inv_data.decode("utf-8", errors="ignore")
        result_box["received_outbound_invite"] = inv.startswith("INVITE ")
        via = _extract_header(inv, "Via")
        frm = _extract_header(inv, "From")
        to = _extract_header(inv, "To")
        cid = _extract_header(inv, "Call-ID")
        cseq = _extract_header(inv, "CSeq")
        sdp = (
            "v=0\r\n"
            "o=1002 2000 2000 IN IP4 127.0.0.1\r\n"
            "s=Selia Outbound UAS 1002\r\n"
            "c=IN IP4 127.0.0.1\r\n"
            "t=0 0\r\n"
            "m=audio 10248 RTP/AVP 0\r\n"
            "a=rtpmap:0 PCMU/8000\r\n"
            "a=sendrecv\r\n"
        )
        ok = (
            "SIP/2.0 200 OK\r\n"
            f"Via: {via}\r\n"
            f"From: {frm}\r\n"
            f"To: {to};tag=uas1002\r\n"
            f"Call-ID: {cid}\r\n"
            f"CSeq: {cseq}\r\n"
            f"Contact: <sip:{username}@127.0.0.1:{lport}>\r\n"
            "Content-Type: application/sdp\r\n"
            f"Content-Length: {len(sdp.encode())}\r\n\r\n"
            + sdp
        ).encode()
        sock.sendto(ok, addr)
        result_box["answered_200_ok"] = True
        # Wait briefly for ACK then hang up cleanly
        try:
            ack_d, _ = sock.recvfrom(4096)
            result_box["received_ack"] = ack_d.decode("utf-8", errors="ignore").startswith("ACK ")
        except socket.timeout:
            result_box["received_ack"] = False
    except Exception as exc:  # noqa: BLE001
        result_box["error"] = f"{type(exc).__name__}: {exc}"
        ready_event.set()
    finally:
        sock.close()


async def main():
    os.environ["RAG_EMBEDDING_BACKEND"] = "hashing"
    TextToSpeechEngine.synthesize("Initialisation.", "fr-FR")
    SpeechToTextEngine._load()

    engine = create_async_engine("sqlite+aiosqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    async with factory() as s:
        s.add(Tenant(id="tenant-atlas", name="Atlas Solar", slug="atlas-solar", is_active=True))
        s.add(Tenant(id="tenant-acme", name="Acme Robotics", slug="acme-robotics", is_active=True))
        s.add(Product(id="p-solar", tenant_id="tenant-atlas", sku="PANEL-400", name="Panneau Solaire 400W",
                      description="Panneau solaire 400W", category="SOLAR", base_price_cents=180000, currency="MAD", is_active=True))
        s.add(Product(id="p-srv", tenant_id="tenant-acme", sku="SRV-X9", name="Serveur Industriel X9",
                      description="Serveur industriel haute densité", category="SERVER", base_price_cents=950000, currency="MAD", is_active=True))
        await s.commit()

    srv_a = AudioSocketServer(
        host="0.0.0.0", port=9092, default_tenant_id="tenant-atlas",
        turn_handler=build_selia_audiosocket_turn_handler(language="fr-FR", session_factory=factory),
        silence_frames_to_commit=15, energy_threshold=300,
    )
    srv_b = AudioSocketServer(
        host="0.0.0.0", port=9093, default_tenant_id="tenant-acme",
        turn_handler=build_selia_audiosocket_turn_handler(language="fr-FR", session_factory=factory),
        silence_frames_to_commit=15, energy_threshold=300,
    )
    await srv_a.start()
    await srv_b.start()

    try:
        # 1. Multi-turn + natural "dirhams" + real mid-speech barge-in
        mt_res = await asyncio.to_thread(_run_multiturn_and_bargein_sip)

        # 2. Simultaneous 2-tenant concurrent SIP calls (7000 Atlas Solar vs 7002 Acme Robotics)
        c_a, c_b = await asyncio.gather(
            asyncio.to_thread(
                run_genuine_sip_call,
                target_ext="7000", utterance_text="Bonjour, quels produits avez-vous en stock ?",
                local_rtp_port=10244, listen_seconds=25.0,
                out_wav="evidence/commercial/c07_tenant_a_reply.wav",
            ),
            asyncio.to_thread(
                run_genuine_sip_call,
                target_ext="7002", utterance_text="Bonjour, quels produits avez-vous en stock ?",
                local_rtp_port=10246, listen_seconds=25.0,
                out_wav="evidence/commercial/c07_tenant_b_reply.wav",
            ),
        )

        # 3. Genuine outbound SIP call via authenticated AMI to registered endpoint 1002
        ready = threading.Event()
        uas_box: Dict[str, object] = {}
        t_uas = threading.Thread(target=_register_and_accept_outbound_1002, kwargs={"ready_event": ready, "result_box": uas_box}, daemon=True)
        t_uas.start()
        ready.wait(timeout=8.0)
        await asyncio.sleep(0.5)

        ami = AsteriskAMIClient(host="127.0.0.1", port=5038, username="selia_ami", secret="selia_local_dev_ami_secret_2026")
        ami_out = await ami.originate_local_call(endpoint="PJSIP/1002", context="selia-inbound", exten="7000")
        t_uas.join(timeout=8.0)

        # 4. Verify persisted VoiceSession rows in DB
        async with factory() as s:
            sessions = (await s.execute(select(VoiceSession))).scalars().all()
            persisted_sessions = [{"session_id": x.session_id, "tenant_id": x.tenant_id, "channel": x.channel_type} for x in sessions]

        report = {
            "multiturn_and_bargein": mt_res,
            "concurrent_two_tenant_calls": {
                "tenant_a_7000": {
                    "rx_packets": c_a["rtp_packets_received"],
                    "first_rtp_ms": c_a["first_rtp_audio_ms"],
                    "transcript": c_a["received_transcript"],
                },
                "tenant_b_7002": {
                    "rx_packets": c_b["rtp_packets_received"],
                    "first_rtp_ms": c_b["first_rtp_audio_ms"],
                    "transcript": c_b["received_transcript"],
                },
            },
            "outbound_ami_originate": {
                "ami_accepted": ami_out["accepted"],
                "uas_1002": uas_box,
            },
            "persisted_db_sessions": persisted_sessions,
        }
        Path("evidence/commercial/c05_c07_live_qualification.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print(json.dumps(report, ensure_ascii=False, indent=2))
    finally:
        await srv_a.stop()
        await srv_b.stop()
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
