"""
Reproducible Genuine SIP (RFC 3261) + RTP (RFC 3550, PCMU/8000) Live Call Harness
for Selia Phase C05 (Tasks 04, 05, 07, 10).

Places a REAL SIP/RTP call from local authenticated endpoint `1001` to Asterisk
extension `7000` (127.0.0.1:5060), transmits Piper-synthesized customer speech
over UDP RTP (G.711 mu-law), receives Asterisk's RTP reply bridged from Selia's
AudioSocketServer -> CustomerVoiceAgent -> StreamingTTSSynthesizer, saves the
received WAV file, and transcribes it with faster-whisper to verify genuine
bidirectional speech traversed the telephone protocol.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import socket
import struct
import time
import uuid
import wave
from pathlib import Path
from typing import Dict, Optional, Tuple

from src.backend.voice.audiosocket_bridge import resample_pcm16
from src.backend.voice.speech_engines import SpeechToTextEngine, TextToSpeechEngine
from src.backend.voice.telephony import G711Codec


def _md5(s: str) -> str:
    return hashlib.md5(s.encode("utf-8")).hexdigest()


def _parse_digest_challenge(header_val: str) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for k, v in re.findall(r'(\w+)="([^"]+)"', header_val):
        out[k.lower()] = v
    return out


def _build_auth_header(
    method: str,
    uri: str,
    username: str,
    password: str,
    challenge: Dict[str, str],
) -> str:
    realm = challenge.get("realm", "asterisk")
    nonce = challenge.get("nonce", "")
    ha1 = _md5(f"{username}:{realm}:{password}")
    ha2 = _md5(f"{method}:{uri}")
    resp = _md5(f"{ha1}:{nonce}:{ha2}")
    return (
        f'Digest username="{username}", realm="{realm}", nonce="{nonce}", '
        f'uri="{uri}", response="{resp}", algorithm=MD5'
    )


def _extract_sdp_rtp_port(sip_msg: str) -> Optional[int]:
    m = re.search(r"m=audio\s+(\d+)\s+RTP/AVP", sip_msg)
    return int(m.group(1)) if m else None


def _extract_header(sip_msg: str, name: str) -> str:
    m = re.search(rf"(?im)^{re.escape(name)}:\s*(.+?)\r?$", sip_msg)
    return m.group(1).strip() if m else ""


def _extract_status_code(sip_msg: str) -> int:
    first = sip_msg.splitlines()[0] if sip_msg else ""
    m = re.match(r"SIP/2\.0\s+(\d{3})", first)
    return int(m.group(1)) if m else 0


def _save_wav(path: Path, pcm16: bytes, sample_rate: int = 8000) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm16)


def run_genuine_sip_call(
    *,
    sip_host: str = "127.0.0.1",
    sip_port: int = 5060,
    username: str = "1001",
    password: str = "selia_local_dev_sip_1001",
    target_ext: str = "7000",
    utterance_text: str = "Bonjour, je cherche un panneau solaire de 400 watts.",
    language: str = "fr-FR",
    local_rtp_port: int = 10240,
    listen_seconds: float = 12.0,
    out_wav: str = "evidence/commercial/c05_sip_received_reply.wav",
) -> Dict[str, object]:
    t_start = time.perf_counter()

    # 1. Synthesize real customer speech to 8kHz G.711 mu-law
    wav_in, rate_in, _ = TextToSpeechEngine.synthesize(utterance_text, language)
    pcm_in_8k = resample_pcm16(wav_in[44:], rate_in, 8000)
    ulaw_in = G711Codec.linear16_to_ulaw(pcm_in_8k)

    # 2. Open local SIP UDP socket + local RTP UDP socket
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
        "s=Selia C05 Live SIP Test\r\n"
        "c=IN IP4 127.0.0.1\r\n"
        "t=0 0\r\n"
        f"m=audio {local_rtp_port} RTP/AVP 0\r\n"
        "a=rtpmap:0 PCMU/8000\r\n"
        "a=sendrecv\r\n"
    )

    def _build_invite(cseq: int, auth_hdr: Optional[str] = None) -> bytes:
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
        if auth_hdr:
            lines.append(f"Authorization: {auth_hdr}")
        lines.append(f"Content-Length: {len(sdp.encode('utf-8'))}")
        return ("\r\n".join(lines) + "\r\n\r\n" + sdp).encode("utf-8")

    def _send_ack(cseq: int, to_hdr: str) -> None:
        branch = f"z9hG4bK{uuid.uuid4().hex[:12]}"
        lines = [
            f"ACK {req_uri} SIP/2.0",
            f"Via: SIP/2.0/UDP 127.0.0.1:{local_sip_port};branch={branch};rport",
            "Max-Forwards: 70",
            f"From: <sip:{username}@{sip_host}>;tag={from_tag}",
            f"To: {to_hdr}",
            f"Call-ID: {call_id}",
            f"CSeq: {cseq} ACK",
            "Content-Length: 0",
        ]
        sip_sock.sendto(("\r\n".join(lines) + "\r\n\r\n").encode("utf-8"), (sip_host, sip_port))

    def _send_bye(cseq: int, to_hdr: str) -> int:
        branch = f"z9hG4bK{uuid.uuid4().hex[:12]}"
        lines = [
            f"BYE {req_uri} SIP/2.0",
            f"Via: SIP/2.0/UDP 127.0.0.1:{local_sip_port};branch={branch};rport",
            "Max-Forwards: 70",
            f"From: <sip:{username}@{sip_host}>;tag={from_tag}",
            f"To: {to_hdr}",
            f"Call-ID: {call_id}",
            f"CSeq: {cseq} BYE",
            "Content-Length: 0",
        ]
        sip_sock.sendto(("\r\n".join(lines) + "\r\n\r\n").encode("utf-8"), (sip_host, sip_port))
        try:
            data, _ = sip_sock.recvfrom(4096)
            return _extract_status_code(data.decode("utf-8", errors="ignore"))
        except socket.timeout:
            return 0

    try:
        # Step A: Initial INVITE -> expect 401 Digest challenge
        sip_sock.sendto(_build_invite(1), (sip_host, sip_port))
        challenge_msg = ""
        for _ in range(5):
            data, _ = sip_sock.recvfrom(4096)
            msg = data.decode("utf-8", errors="ignore")
            code = _extract_status_code(msg)
            if code == 401:
                challenge_msg = msg
                _send_ack(1, _extract_header(msg, "To"))
                break
            if code == 200:
                challenge_msg = msg
                break

        assert challenge_msg, "Did not receive 401/200 from Asterisk SIP"
        first_code = _extract_status_code(challenge_msg)

        if first_code == 401:
            www_auth = _extract_header(challenge_msg, "WWW-Authenticate")
            auth_hdr = _build_auth_header(
                "INVITE", req_uri, username, password, _parse_digest_challenge(www_auth)
            )
            sip_sock.sendto(_build_invite(2, auth_hdr=auth_hdr), (sip_host, sip_port))
            ok_msg = ""
            for _ in range(10):
                data, _ = sip_sock.recvfrom(4096)
                msg = data.decode("utf-8", errors="ignore")
                code = _extract_status_code(msg)
                if code == 200:
                    ok_msg = msg
                    break
                if code >= 400:
                    raise RuntimeError(f"SIP INVITE rejected with {code}: {msg.splitlines()[0]}")
        else:
            ok_msg = challenge_msg

        assert ok_msg, "Did not receive 200 OK from Asterisk"
        setup_ms = round((time.perf_counter() - t_start) * 1000.0, 1)
        remote_rtp_port = _extract_sdp_rtp_port(ok_msg)
        assert remote_rtp_port, f"No RTP port in 200 OK SDP:\n{ok_msg}"
        to_hdr = _extract_header(ok_msg, "To")
        _send_ack(2 if first_code == 401 else 1, to_hdr)

        # Step B: Stream real RTP PCMU packets (20ms = 160 bytes) + 1.0s silence for VAD commit
        ssrc = 0x12345678
        seq = 1
        ts = 0
        silence_ulaw = G711Codec.linear16_to_ulaw(b"\x00" * 320)
        packets_sent = 0

        for offset in range(0, len(ulaw_in), 160):
            chunk = ulaw_in[offset : offset + 160].ljust(160, b"\xff")
            hdr = struct.pack("!BBHII", 0x80, 0, seq & 0xFFFF, ts & 0xFFFFFFFF, ssrc)
            rtp_sock.sendto(hdr + chunk, (sip_host, remote_rtp_port))
            seq += 1
            ts += 160
            packets_sent += 1
            time.sleep(0.018)

        for _ in range(50):  # 1.0s trailing silence -> VAD commits turn
            hdr = struct.pack("!BBHII", 0x80, 0, seq & 0xFFFF, ts & 0xFFFFFFFF, ssrc)
            rtp_sock.sendto(hdr + silence_ulaw, (sip_host, remote_rtp_port))
            seq += 1
            ts += 160
            packets_sent += 1
            time.sleep(0.018)

        # Step C: Receive outbound RTP PCMU packets from Asterisk (sending silent RTP keepalives
        # every 200ms so Docker Desktop's UDP NAT pinhole stays open while LLM/TTS runs!)
        t_listen_start = time.perf_counter()
        first_rtp_ms: Optional[float] = None
        rx_ulaw = bytearray()
        rx_packets = 0
        deadline = t_listen_start + listen_seconds
        last_rx = t_listen_start
        last_ka = t_listen_start

        while time.perf_counter() < deadline:
            now = time.perf_counter()
            if (now - last_ka) >= 0.2:
                hdr = struct.pack("!BBHII", 0x80, 0, seq & 0xFFFF, ts & 0xFFFFFFFF, ssrc)
                rtp_sock.sendto(hdr + silence_ulaw, (sip_host, remote_rtp_port))
                seq += 1
                ts += 160
                last_ka = now
            try:
                pkt, _ = rtp_sock.recvfrom(2048)
                if len(pkt) > 12:
                    if first_rtp_ms is None:
                        first_rtp_ms = round((time.perf_counter() - t_listen_start) * 1000.0, 1)
                    rx_ulaw.extend(pkt[12:])
                    rx_packets += 1
                    last_rx = time.perf_counter()
            except socket.timeout:
                if rx_packets > 40 and (time.perf_counter() - last_rx) > 1.5:
                    break

        bye_code = _send_bye(3, to_hdr)
        rx_pcm_8k = G711Codec.ulaw_to_linear16(bytes(rx_ulaw)) if rx_ulaw else b""
        _save_wav(Path(out_wav), rx_pcm_8k, sample_rate=8000)

        # Step D: Transcribe received telephone audio to prove recognizable speech!
        rx_transcript = ""
        if len(rx_pcm_8k) > 3200:
            tr = SpeechToTextEngine.transcribe(rx_pcm_8k, sample_rate=8000, hint_language=language)
            rx_transcript = tr.text

        return {
            "sip_auth_challenge_401": first_code == 401,
            "sip_setup_ms": setup_ms,
            "remote_rtp_port": remote_rtp_port,
            "rtp_packets_sent": packets_sent,
            "rtp_packets_received": rx_packets,
            "first_rtp_audio_ms": first_rtp_ms,
            "received_audio_seconds": round(len(rx_pcm_8k) / 16000.0, 2),
            "received_wav_path": out_wav,
            "received_transcript": rx_transcript,
            "sip_bye_status": bye_code,
        }
    finally:
        sip_sock.close()
        rtp_sock.close()


if __name__ == "__main__":
    print(json.dumps(run_genuine_sip_call(), ensure_ascii=False, indent=2))
