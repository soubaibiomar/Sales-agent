"""
Selia Phase C05 Live Qualification — Tasks 01, 02, 03:
  1. Genuine Bridged Human Handoff (Caller 1001 -> AI 7000 -> AMI Redirect to
     selia-transfer/2000 -> Human UAS 1002 answers -> REAL bidirectional RTP
     speech exchanged between Caller 1001 and Human 1002, AI AudioSocket stopped!).
  2. Complete Outbound AI Conversation (AMI Originate PJSIP/1002 -> 7000 ->
     UAS 1002 answers, speaks over RTP, receives Selia AI synthesized speech back).
  3. Controlled Asterisk Restart & Recovery Drill (docker restart selia-asterisk-pbx,
     measured recovery time, post-recovery SIP/RTP call succeeds cleanly).
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import socket
import struct
import subprocess
import threading
import time
import uuid
from pathlib import Path
from typing import Dict, Optional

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
from src.backend.models.entities import Base, Product, Tenant
from src.backend.voice.audiosocket_bridge import (
    AudioSocketServer,
    build_selia_audiosocket_turn_handler,
    resample_pcm16,
)
from src.backend.voice.speech_engines import SpeechToTextEngine, TextToSpeechEngine
from src.backend.voice.telephony import G711Codec
from src.backend.voice.tenant_telephony import AsteriskAMIClient


def _register_sip_endpoint(sock: socket.socket, sip_host: str, sip_port: int, username: str, password: str) -> int:
    lport = sock.getsockname()[1]
    cid = f"reg-{uuid.uuid4().hex}@127.0.0.1"
    tag = uuid.uuid4().hex[:8]
    uri = f"sip:{sip_host}:{sip_port}"

    def _pkt(cseq: int, auth: Optional[str] = None) -> bytes:
        br = f"z9hG4bK{uuid.uuid4().hex[:12]}"
        lines = [
            f"REGISTER {uri} SIP/2.0",
            f"Via: SIP/2.0/UDP 127.0.0.1:{lport};branch={br};rport",
            "Max-Forwards: 70",
            f"From: <sip:{username}@{sip_host}>;tag={tag}",
            f"To: <sip:{username}@{sip_host}>",
            f"Call-ID: {cid}",
            f"CSeq: {cseq} REGISTER",
            f"Contact: <sip:{username}@127.0.0.1:{lport}>",
            "Expires: 120",
        ]
        if auth:
            lines.append(f"Authorization: {auth}")
        lines.append("Content-Length: 0")
        return ("\r\n".join(lines) + "\r\n\r\n").encode()

    sock.sendto(_pkt(1), (sip_host, sip_port))
    d, _ = sock.recvfrom(4096)
    m = d.decode("utf-8", errors="ignore")
    if _extract_status_code(m) == 401:
        auth = _build_auth_header(
            "REGISTER", uri, username, password, _parse_digest_challenge(_extract_header(m, "WWW-Authenticate"))
        )
        sock.sendto(_pkt(2, auth), (sip_host, sip_port))
        d2, _ = sock.recvfrom(4096)
        m = d2.decode("utf-8", errors="ignore")
    return _extract_status_code(m)


def _human_agent_1002_thread(
    *,
    sip_host: str,
    sip_port: int,
    local_rtp_port: int,
    spoken_reply: str,
    ready_ev: threading.Event,
    out_box: Dict[str, object],
    mode: str = "human_handoff",
) -> None:
    """
    SIP UAS 1002:
    - Registers with Asterisk
    - Answers incoming INVITE (from either human-transfer Dial(PJSIP/1002) or AMI Originate)
    - Exchanges real bidirectional RTP PCMU speech!
    """
    sip_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sip_sock.bind(("127.0.0.1", 0))
    sip_sock.settimeout(12.0)
    lport = sip_sock.getsockname()[1]

    rtp_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    rtp_sock.bind(("127.0.0.1", local_rtp_port))
    rtp_sock.settimeout(0.05)

    try:
        out_box["register_status"] = _register_sip_endpoint(
            sip_sock, sip_host, sip_port, "1002", "selia_local_dev_sip_1002"
        )
        ready_ev.set()

        # Wait for INVITE from Asterisk
        inv = ""
        addr = None
        for _ in range(10):
            d, addr = sip_sock.recvfrom(4096)
            m = d.decode("utf-8", errors="ignore")
            if m.startswith("INVITE "):
                inv = m
                break
        assert inv, "UAS 1002 did not receive INVITE"
        remote_rtp_port = _extract_sdp_rtp_port(inv)
        assert remote_rtp_port, "No RTP port in Asterisk INVITE SDP"

        sdp = (
            "v=0\r\n"
            "o=1002 3000 3000 IN IP4 127.0.0.1\r\n"
            "s=Selia Human Agent 1002\r\n"
            "c=IN IP4 127.0.0.1\r\n"
            "t=0 0\r\n"
            f"m=audio {local_rtp_port} RTP/AVP 0\r\n"
            "a=rtpmap:0 PCMU/8000\r\n"
            "a=sendrecv\r\n"
        )
        ok = (
            "SIP/2.0 200 OK\r\n"
            f"Via: {_extract_header(inv, 'Via')}\r\n"
            f"From: {_extract_header(inv, 'From')}\r\n"
            f"To: {_extract_header(inv, 'To')};tag=hum1002\r\n"
            f"Call-ID: {_extract_header(inv, 'Call-ID')}\r\n"
            f"CSeq: {_extract_header(inv, 'CSeq')}\r\n"
            f"Contact: <sip:1002@127.0.0.1:{lport}>\r\n"
            "Content-Type: application/sdp\r\n"
            f"Content-Length: {len(sdp.encode())}\r\n\r\n"
            + sdp
        ).encode()
        sip_sock.sendto(ok, addr)
        out_box["answered_200_ok"] = True

        # Wait briefly for ACK
        try:
            ack_d, _ = sip_sock.recvfrom(4096)
            out_box["received_ack"] = ack_d.decode("utf-8", errors="ignore").startswith("ACK ")
        except socket.timeout:
            out_box["received_ack"] = False

        # Synthesize 1002's spoken message to 8kHz G.711 mu-law
        w, r, _ = TextToSpeechEngine.synthesize(spoken_reply, "fr-FR")
        ul_out = G711Codec.linear16_to_ulaw(resample_pcm16(w[44:], r, 8000))
        sil = G711Codec.linear16_to_ulaw(b"\x00" * 320)

        ssrc, seq, ts = 0x77889900, 1, 0
        # Send spoken RTP frames (plus trailing silence in outbound AI mode so VAD commits)
        for off in range(0, len(ul_out), 160):
            pkt = struct.pack("!BBHII", 0x80, 0, seq & 0xFFFF, ts & 0xFFFFFFFF, ssrc) + ul_out[off : off + 160].ljust(160, b"\xff")
            rtp_sock.sendto(pkt, (sip_host, remote_rtp_port))
            seq += 1
            ts += 160
            time.sleep(0.018)
        for _ in range(40):
            pkt = struct.pack("!BBHII", 0x80, 0, seq & 0xFFFF, ts & 0xFFFFFFFF, ssrc) + sil
            rtp_sock.sendto(pkt, (sip_host, remote_rtp_port))
            seq += 1
            ts += 160
            time.sleep(0.018)

        # Listen for return RTP audio (either Caller 1001's voice or Selia AI's voice)
        rx = bytearray()
        rx_pkts = 0
        t0 = time.perf_counter()
        last_rx = t0
        last_ka = t0
        max_wait = 18.0 if mode == "outbound_ai" else 5.0
        while time.perf_counter() - t0 < max_wait:
            now = time.perf_counter()
            if now - last_ka >= 0.2:
                pkt = struct.pack("!BBHII", 0x80, 0, seq & 0xFFFF, ts & 0xFFFFFFFF, ssrc) + sil
                rtp_sock.sendto(pkt, (sip_host, remote_rtp_port))
                seq += 1
                ts += 160
                last_ka = now
            try:
                p, _ = rtp_sock.recvfrom(2048)
                if len(p) > 12:
                    rx.extend(p[12:])
                    rx_pkts += 1
                    last_rx = time.perf_counter()
            except socket.timeout:
                if rx_pkts > 40 and (time.perf_counter() - last_rx) > 1.2:
                    break

        pcm_rx = G711Codec.ulaw_to_linear16(bytes(rx)) if rx else b""
        out_box["rx_packets"] = rx_pkts
        out_box["rx_audio_seconds"] = round(len(pcm_rx) / 16000.0, 2)
        if mode == "outbound_ai" and pcm_rx:
            _save_wav(Path("evidence/commercial/c05_outbound_ai_reply.wav"), pcm_rx, 8000)
            out_box["rx_transcript"] = SpeechToTextEngine.transcribe(pcm_rx, sample_rate=8000, hint_language="fr-FR").text
    except Exception as exc:  # noqa: BLE001
        out_box["error"] = f"{type(exc).__name__}: {exc}"
        ready_ev.set()
    finally:
        sip_sock.close()
        rtp_sock.close()


def _find_active_1001_channel() -> Optional[str]:
    proc = subprocess.run(
        ["docker", "exec", "selia-asterisk-pbx", "asterisk", "-rx", "core show channels concise"],
        capture_output=True, text=True, check=False,
    )
    for line in proc.stdout.splitlines():
        if line.startswith("PJSIP/1001-"):
            return line.split("!")[0].strip()
    return None


async def main():
    os.environ["RAG_EMBEDDING_BACKEND"] = "hashing"
    TextToSpeechEngine.synthesize("Prêt.", "fr-FR")
    SpeechToTextEngine._load()

    engine = create_async_engine("sqlite+aiosqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with factory() as s:
        s.add(Tenant(id="tenant-atlas", name="Atlas Solar", slug="atlas-solar", is_active=True))
        s.add(Product(id="p-400", tenant_id="tenant-atlas", sku="PANEL-400", name="Panneau Solaire 400W",
                      description="Panneau solaire 400W", category="SOLAR", base_price_cents=180000, currency="MAD", is_active=True))
        await s.commit()

    ami = AsteriskAMIClient(host="127.0.0.1", port=5038, username="selia_ami", secret="selia_local_dev_ami_secret_2026")
    server = AudioSocketServer(
        host="0.0.0.0", port=9092, default_tenant_id="tenant-atlas",
        turn_handler=build_selia_audiosocket_turn_handler(language="fr-FR", session_factory=factory),
        silence_frames_to_commit=15, energy_threshold=300,
    )
    await server.start()

    try:
        # =====================================================================
        # TASK 01 — GENUINE BRIDGED HUMAN HANDOFF (Caller 1001 <-> Human 1002)
        # =====================================================================
        human_ready = threading.Event()
        human_box: Dict[str, object] = {}
        t_human = threading.Thread(
            target=_human_agent_1002_thread,
            kwargs={
                "sip_host": "127.0.0.1", "sip_port": 5060, "local_rtp_port": 10250,
                "spoken_reply": "Bonjour, je suis votre conseiller humain et je prends le relais.",
                "ready_ev": human_ready, "out_box": human_box, "mode": "human_handoff",
            },
            daemon=True,
        )
        t_human.start()
        human_ready.wait(timeout=8.0)

        # Caller 1001 dials 7000 (AI); after 2.5s we redirect the live PJSIP/1001 channel via AMI to selia-transfer/2000!
        async def _trigger_transfer():
            for _ in range(25):
                ch = _find_active_1001_channel()
                if ch:
                    await asyncio.sleep(1.0)
                    return await ami.redirect_channel_to_human(channel=ch, human_exten="2000", context="selia-transfer")
                await asyncio.sleep(0.2)
            return {"transferred": False, "error": "No active PJSIP/1001 channel found"}

        caller_task = asyncio.to_thread(
            run_genuine_sip_call,
            target_ext="7000",
            utterance_text="Bonjour, je souhaite parler à un conseiller humain.",
            local_rtp_port=10248,
            listen_seconds=10.0,
            out_wav="evidence/commercial/c05_human_handoff_received.wav",
        )
        transfer_res, caller_res = await asyncio.gather(_trigger_transfer(), caller_task)
        t_human.join(timeout=8.0)

        ai_sessions_stopped = all(not st.active for st in server.sessions.values())

        # =====================================================================
        # TASK 02 — COMPLETE OUTBOUND AI CONVERSATION (AMI Originate -> RTP AI)
        # =====================================================================
        out_ready = threading.Event()
        out_box: Dict[str, object] = {}
        t_out = threading.Thread(
            target=_human_agent_1002_thread,
            kwargs={
                "sip_host": "127.0.0.1", "sip_port": 5060, "local_rtp_port": 10252,
                "spoken_reply": "Bonjour, quels produits avez-vous en stock ?",
                "ready_ev": out_ready, "out_box": out_box, "mode": "outbound_ai",
            },
            daemon=True,
        )
        t_out.start()
        await asyncio.to_thread(out_ready.wait, 8.0)
        await asyncio.sleep(0.3)
        orig_res = await ami.originate_local_call(endpoint="PJSIP/1002", context="selia-inbound", exten="7000")
        await asyncio.to_thread(t_out.join, 25.0)

        # =====================================================================
        # TASK 03 — CONTROLLED ASTERISK RESTART & RECOVERY DRILL
        # =====================================================================
        t_rst0 = time.perf_counter()
        subprocess.run(["docker", "restart", "selia-asterisk-pbx"], check=True, capture_output=True)
        recovered = False
        for _ in range(30):
            p = subprocess.run(
                ["docker", "exec", "selia-asterisk-pbx", "asterisk", "-rx", "module show like app_audiosocket"],
                capture_output=True, text=True, check=False,
            )
            if "Running" in p.stdout:
                recovered = True
                break
            await asyncio.sleep(0.5)
        recovery_ms = round((time.perf_counter() - t_rst0) * 1000.0, 1)

        post_recovery_call = await asyncio.to_thread(
            run_genuine_sip_call,
            target_ext="7000",
            utterance_text="Bonjour, quels sont vos produits disponibles ?",
            local_rtp_port=10254,
            listen_seconds=18.0,
            out_wav="evidence/commercial/c05_post_restart_recovery_reply.wav",
        )

        report = {
            "task01_human_handoff": {
                "ami_redirect": transfer_res,
                "ai_audiosocket_stopped": ai_sessions_stopped,
                "human_1002_uas": human_box,
                "caller_1001_received_human_rtp": {
                    "rx_packets": caller_res["rtp_packets_received"],
                    "audio_seconds": caller_res["received_audio_seconds"],
                    "transcript": caller_res["received_transcript"],
                    "sip_bye_status": caller_res["sip_bye_status"],
                },
            },
            "task02_outbound_ai_conversation": {
                "ami_originate_accepted": orig_res["accepted"],
                "recipient_1002_uas": out_box,
            },
            "task03_asterisk_restart_recovery": {
                "asterisk_recovered": recovered,
                "recovery_ms": recovery_ms,
                "post_recovery_call_rx_packets": post_recovery_call["rtp_packets_received"],
                "post_recovery_call_transcript": post_recovery_call["received_transcript"],
                "post_recovery_bye_status": post_recovery_call["sip_bye_status"],
            },
        }
        Path("evidence/commercial/c05_handoff_outbound_recovery.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print(json.dumps(report, ensure_ascii=False, indent=2))
    finally:
        await server.stop()
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
