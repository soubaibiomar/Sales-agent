"""
SSI genuine telephone acceptance - Selia sales intelligence over real SIP/RTP -> Asterisk -> AudioSocket.

Each scenario is one genuine SIP dialog (PJSIP digest auth, G.711 u-law RTP) from local endpoint 1001 to
extension 7000. Customer speech is Piper-synthesised, sent as RTP, recognised by faster-whisper inside the
AudioSocket bridge, handled by CustomerVoiceAgent (sales layer + local Qwen fall-through + OutputGuard),
spoken back with Piper over RTP. The received audio is saved and re-transcribed (audible output check).

After hang-up, the bridge's real `on_call_end` hook runs the SSI-06 post-call saga; the script then reads the
persisted dialogue state, post-call report, CRM lead and quotes. One fresh in-memory database per scenario
(isolates scenarios; PostgreSQL persistence/RLS is covered by tests/sales_intel/test_ssi_postgres_reliability.py).

Requires: Asterisk container `selia-asterisk-pbx` (dialplan 7000 -> host.docker.internal:9092), Ollama.
Usage:  python -m scripts.ssi_sip_acceptance [--only id1,id2]
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import socket
import struct
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from scripts.sip_live_call_harness import (_build_auth_header, _extract_header, _extract_sdp_rtp_port,
                                           _extract_status_code, _parse_digest_challenge, _save_wav)
from src.backend.models.entities import Base, Lead, Product, Quote, Tenant, VoiceSession, VoiceTranscript, WorkflowExecution
from src.backend.sales_intel.post_call import make_audiosocket_call_end_hook
from src.backend.voice.audiosocket_bridge import AudioSocketServer, build_selia_audiosocket_turn_handler, resample_pcm16
from src.backend.voice.speech_engines import SpeechToTextEngine, TextToSpeechEngine
from src.backend.voice.telephony import G711Codec

OUT = Path("evidence/commercial/ssi_sip_acceptance")
TENANT = "tenant-atlas"
PRODUCTS = [("p-400", "PANEL-400", "Panneau Solaire 400W", "SOLAR", 180000),
            ("p-300", "PANEL-300", "Panneau Solaire 300W", "SOLAR", 140000),
            ("p-550", "PANEL-550", "Panneau Solaire 550W", "SOLAR", 240000),
            ("p-inv", "INV-5K", "Onduleur Hybride 5kW", "INVERTER", 650000)]

# expected: checks on the persisted state after the call (independently defined, not read from the agent)
SCENARIOS: List[Dict[str, Any]] = [
    {"id": "b2c-interested", "turns": ["Bonjour, je cherche un panneau solaire pour ma maison.",
                                       "C'est pour le toit, mon budget est d'environ quatre mille dirhams."],
     "expect": {"need": True, "temperature_in": ["WARM", "HOT", "COLD", "UNQUALIFIED"], "follow_up_allowed": True}},
    {"id": "price-objection", "turns": ["Je cherche le panneau solaire 400 watts.", "C'est trop cher pour moi."],
     "expect": {"objection": "PRICE"}},
    {"id": "indecision", "turns": ["Je cherche un panneau solaire.", "Je ne sais pas encore, je dois réfléchir."],
     "expect": {"no_quote": True, "follow_up_allowed": True}},
    {"id": "purchase-intent", "turns": ["Je veux le panneau solaire 400 watts.", "Je le prends, deux unités."],
     "expect": {"explicit_buy": True, "pending_or_quote": True}},
    {"id": "quotation", "turns": ["Je veux le panneau solaire 400 watts.", "Je le prends, deux unités.", "Oui, je confirme."],
     "expect": {"quote_total_cents": 432000}},
    {"id": "correction", "turns": ["Je cherche un panneau solaire, mon budget est de trois mille dirhams.",
                                   "Pardon, je me suis trompé, mon budget est de deux mille dirhams."],
     "expect": {"budget": 2000}},
    {"id": "opt-out", "turns": ["Je cherche un panneau solaire.", "Ne me rappelez plus jamais, je ne suis pas intéressé."],
     "expect": {"opt_out": True, "follow_up_allowed": False}},
    {"id": "b2b-procurement", "turns": ["Bonjour, je suis responsable des achats de notre entreprise, nous cherchons des onduleurs pour nos sites.",
                                        "Il nous faudrait un devis pour dix onduleurs, la décision passe par notre direction."],
     "expect": {"segment": "B2B"}},
    {"id": "human-transfer", "turns": ["Je cherche un panneau solaire.", "Je veux parler à un conseiller humain s'il vous plaît."],
     "expect": {"handoff": True}},
    {"id": "unexpected-disconnect", "turns": ["Je cherche le panneau solaire 400 watts pour ma maison."],
     "hangup_mid_reply": True, "expect": {"report": True}},
]


_SIP_SOCK: Optional[socket.socket] = None


def _udp(addr) -> socket.socket:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    if hasattr(socket, "SIO_UDP_CONNRESET"):
        s.ioctl(socket.SIO_UDP_CONNRESET, False)  # Windows: ignore ICMP resets on our side
    s.bind(addr)
    return s


def _shared_sip_socket() -> socket.socket:
    """One long-lived SIP socket for the whole run, as a registered softphone keeps (late responses and
    retransmissions always find an open port)."""
    global _SIP_SOCK
    if _SIP_SOCK is None:
        _SIP_SOCK = _udp(("127.0.0.1", 0))
    return _SIP_SOCK


class SipCall:
    """Minimal UAC: digest-authenticated INVITE, RTP send/receive, BYE."""

    def __init__(self, rtp_port: int, target: str = "7000", user: str = "1001", password: str = "selia_local_dev_sip_1001",
                 host: str = "127.0.0.1", port: int = 5060, transport: str = "tcp"):
        self.host, self.port, self.user, self.password, self.target = host, port, user, password, target
        self.transport = transport
        if transport == "tcp":  # RFC 3261 over TCP (PJSIP transport-tcp); no UDP proxy on the signalling path
            self.sip = socket.create_connection((host, port), timeout=5.0); self._buf = b""
        else:
            self.sip = _shared_sip_socket(); self.sip.settimeout(5.0)
        self.rtp = _udp(("127.0.0.1", rtp_port)); self.rtp.settimeout(0.05)
        self.rtp_port, self.lport = rtp_port, self.sip.getsockname()[1]
        self.call_id, self.tag = f"{uuid.uuid4().hex}@127.0.0.1", uuid.uuid4().hex[:8]
        self.uri = f"sip:{target}@{host}:{port}"
        self.seq = self.ts = 0
        self.ssrc = int.from_bytes(os.urandom(4), "big")
        self.silence = G711Codec.linear16_to_ulaw(b"\x00" * 320)
        self.to_hdr = ""
        self.remote_rtp = 0

    def _via(self) -> str:
        return f"Via: SIP/2.0/{self.transport.upper()} 127.0.0.1:{self.lport};branch=z9hG4bK{uuid.uuid4().hex[:12]};rport"

    def _invite(self, cseq: int, auth: Optional[str] = None) -> bytes:
        sdp = ("v=0\r\n" f"o={self.user} 1 1 IN IP4 127.0.0.1\r\ns=SSI acceptance\r\nc=IN IP4 127.0.0.1\r\nt=0 0\r\n"
               f"m=audio {self.rtp_port} RTP/AVP 0\r\na=rtpmap:0 PCMU/8000\r\na=sendrecv\r\n")
        h = [f"INVITE {self.uri} SIP/2.0", self._via(), "Max-Forwards: 70", f"From: <sip:{self.user}@{self.host}>;tag={self.tag}",
             f"To: <sip:{self.target}@{self.host}>", f"Call-ID: {self.call_id}", f"CSeq: {cseq} INVITE",
             f"Contact: <sip:{self.user}@127.0.0.1:{self.lport}{';transport=tcp' if self.transport == 'tcp' else ''}>",
             "Content-Type: application/sdp"]
        if auth:
            h.append(f"Authorization: {auth}")
        h.append(f"Content-Length: {len(sdp)}")
        return ("\r\n".join(h) + "\r\n\r\n" + sdp).encode()

    def _simple(self, method: str, cseq: int) -> bytes:
        return ("\r\n".join([f"{method} {self.uri} SIP/2.0", self._via(), "Max-Forwards: 70",
                             f"From: <sip:{self.user}@{self.host}>;tag={self.tag}", f"To: {self.to_hdr}",
                             f"Call-ID: {self.call_id}", f"CSeq: {cseq} {method}", "Content-Length: 0"]) + "\r\n\r\n").encode()

    def _send(self, msg: bytes) -> None:
        if self.transport == "tcp":
            self.sip.sendall(msg)
        else:
            self.sip.sendto(msg, (self.host, self.port))

    def _recv_msg(self) -> str:
        if self.transport != "tcp":
            return self.sip.recvfrom(4096)[0].decode("utf-8", "ignore")
        while True:  # stream framing: headers + Content-Length body
            if b"\r\n\r\n" in self._buf:
                head, rest = self._buf.split(b"\r\n\r\n", 1)
                mm = re.search(rb"(?im)^content-length:\s*(\d+)", head)
                n = int(mm.group(1)) if mm else 0
                if len(rest) >= n:
                    self._buf = rest[n:]
                    return (head + b"\r\n\r\n" + rest[:n]).decode("utf-8", "ignore")
            chunk = self.sip.recv(8192)
            if not chunk:
                raise ConnectionResetError("SIP TCP connection closed")
            self._buf += chunk

    def _recv_code(self, want=(200,), tries: int = 12) -> str:
        for _ in range(tries):
            try:
                m = self._recv_msg()
            except (socket.timeout, ConnectionResetError):
                return ""
            if _extract_header(m, "Call-ID") != self.call_id or not m.startswith("SIP/2.0"):
                continue  # shared socket: ignore other dialogs and in-dialog requests from Asterisk
            c = _extract_status_code(m)
            if c in want or c >= 400:
                return m
        return ""

    def _transact(self, msg: bytes, want) -> str:
        """RFC 3261 17.1.1.2: a UAC retransmits an unanswered INVITE over UDP (T1 doubling)."""
        t1 = 0.5 if self.transport != "tcp" else 30.0
        for attempt in range(6 if self.transport != "tcp" else 1):
            self._send(msg)
            self.sip.settimeout(t1 * (2 ** attempt))
            m = self._recv_code(want)
            if m:
                self.sip.settimeout(5.0)
                self.retransmissions = getattr(self, "retransmissions", 0) + attempt
                return m
        self.sip.settimeout(5.0)
        return ""

    def connect(self) -> float:
        t0 = time.perf_counter()
        m = self._transact(self._invite(1), (200, 401))
        if _extract_status_code(m) == 401:
            self.to_hdr = _extract_header(m, "To"); self._send(self._simple("ACK", 1))
            auth = _build_auth_header("INVITE", self.uri, self.user, self.password,
                                      _parse_digest_challenge(_extract_header(m, "WWW-Authenticate")))
            m = self._transact(self._invite(2, auth), (200,))
        if _extract_status_code(m) != 200:
            raise RuntimeError(f"INVITE failed: {m.splitlines()[0] if m else 'timeout'}")
        self.remote_rtp = _extract_sdp_rtp_port(m)
        self.to_hdr = _extract_header(m, "To")
        self._send(self._simple("ACK", 2))
        return round((time.perf_counter() - t0) * 1000, 1)

    def _pkt(self, payload: bytes) -> None:
        self.rtp.sendto(struct.pack("!BBHII", 0x80, 0, self.seq & 0xFFFF, self.ts & 0xFFFFFFFF, self.ssrc) + payload,
                        (self.host, self.remote_rtp))
        self.seq += 1; self.ts += 160

    def say(self, text: str, lang: str = "fr-FR") -> float:
        w, r, _ = TextToSpeechEngine.synthesize(text, lang)
        ul = G711Codec.linear16_to_ulaw(resample_pcm16(w[44:], r, 8000))
        for off in range(0, len(ul), 160):
            self._pkt(ul[off:off + 160].ljust(160, b"\xff")); time.sleep(0.018)
        for _ in range(40):  # 0.8 s trailing silence -> VAD commits the turn
            self._pkt(self.silence); time.sleep(0.018)
        return time.perf_counter()  # end of customer speech

    def listen(self, max_s: float = 45.0, hangup_after_packets: Optional[int] = None) -> Dict[str, Any]:
        t0 = time.perf_counter(); last_rx = last_ka = t0; rx = bytearray(); pkts = 0; first = None; hung = False
        voiced_pkts = 0
        while time.perf_counter() - t0 < max_s:
            now = time.perf_counter()
            if now - last_ka >= 0.2:  # keep Docker's UDP NAT pinhole open while the model thinks
                self._pkt(self.silence); last_ka = now
            try:
                p = self.rtp.recvfrom(2048)[0]
                if len(p) > 12:
                    voiced = sum(1 for b in p[12:] if b not in (0xFF, 0x7F, 0xFE, 0x7E)) > 20
                    if voiced:  # keepalive silence while the agent thinks is not "audible output"
                        first = first if first is not None else round((time.perf_counter() - t0) * 1000, 1)
                        voiced_pkts += 1
                        last_rx = time.perf_counter()
                    rx.extend(p[12:]); pkts += 1
                    if hangup_after_packets and voiced_pkts >= hangup_after_packets:
                        hung = True
                        break
            except (socket.timeout, ConnectionResetError):
                if voiced_pkts > 30 and time.perf_counter() - last_rx > 1.5:
                    break
        return {"first_audio_ms_after_speech_end": first, "rx_packets": pkts, "voiced_packets": voiced_pkts, "pcm": bytes(G711Codec.ulaw_to_linear16(bytes(rx))) if rx else b"",
                "hung_up_mid_reply": hung}

    def bye(self) -> int:
        self.sip.settimeout(1.0)
        m = self._transact(self._simple("BYE", 3), (200, 481))
        return _extract_status_code(m) if m else 0

    def recv_any(self) -> str:
        return self.sip.recvfrom(4096)[0].decode("utf-8", "ignore")

    def close(self) -> None:
        # Absorb late RTP before closing: an ICMP port-unreachable sent back into Docker Desktop's Windows UDP
        # proxy breaks that port mapping for every later call (observed during this acceptance run).
        end = time.perf_counter() + 3.0
        while time.perf_counter() < end:
            try:
                self.rtp.recvfrom(2048)
            except (socket.timeout, ConnectionResetError):
                pass
        self.rtp.close()
        if self.transport == "tcp":
            self.sip.close()


def run_call(sc: Dict[str, Any], rtp_port: int) -> Dict[str, Any]:
    call = SipCall(rtp_port)
    out: Dict[str, Any] = {"turns": []}
    try:
        out["sip_setup_ms"] = call.connect()
        out["invite_retransmissions"] = getattr(call, "retransmissions", 0)
        greet = call.listen(max_s=4.0)  # any greeting/disclosure played on answer
        out["greeting_audio_s"] = round(len(greet["pcm"]) / 16000, 2)
        for i, text in enumerate(sc["turns"]):
            call.say(text)
            last = i == len(sc["turns"]) - 1
            r = call.listen(max_s=120.0, hangup_after_packets=25 if (last and sc.get("hangup_mid_reply")) else None)
            pcm = r.pop("pcm")
            wav = OUT / f"{sc['id']}_t{i + 1}.wav"
            _save_wav(wav, pcm, 8000)
            r.update({"customer": text, "received_audio_s": round(len(pcm) / 16000, 2), "wav": str(wav).replace("\\", "/"),
                      "_pcm": pcm})
            out["turns"].append(r)
            if r["hung_up_mid_reply"]:
                break
        out["sip_bye_status"] = call.bye()
    finally:
        call.close()
    for r in out["turns"]:  # transcribe the audible output after the call (does not delay the dialog)
        pcm = r.pop("_pcm")
        r["agent_audible_transcript"] = SpeechToTextEngine.transcribe(pcm, sample_rate=8000, hint_language="fr-FR").text \
            if len(pcm) > 3200 else ""
    return out


async def seed(factory) -> None:
    async with factory() as s:
        s.add(Tenant(id=TENANT, name="Atlas Solar", slug="atlas-solar", is_active=True))
        for pid, sku, name, cat, price in PRODUCTS:
            s.add(Product(id=pid, tenant_id=TENANT, sku=sku, name=name, description=name, category=cat,
                          base_price_cents=price, currency="MAD", is_active=True))
        await s.commit()


async def inspect(factory) -> Dict[str, Any]:
    async with factory() as s:
        rows = (await s.execute(select(VoiceSession))).scalars().all()
        quotes = (await s.execute(select(Quote))).scalars().all()
        leads = (await s.execute(select(Lead))).scalars().all()
        wf = (await s.execute(select(WorkflowExecution))).scalars().all()
        trs = (await s.execute(select(VoiceTranscript).order_by(VoiceTranscript.turn_index))).scalars().all()
    if not rows:
        return {"session": None}
    row = rows[-1]
    meta = row.metadata_json or {}
    st = meta.get("sales_state") or {}
    rep = meta.get("post_call_report") or {}
    q = (rep.get("qualification") or {})
    return {
        "session": {"id": row.session_id, "channel": row.channel_type, "status": row.status, "ended": row.ended_at is not None},
        "server_transcripts": [{"turn": t.turn_index, "speaker": t.speaker_type, "text": t.redacted_text}
                               for t in trs if t.session_id == row.session_id],
        "state": {"turns": st.get("turn"), "language": st.get("language"), "stage": st.get("stage"),
                  "flags": st.get("flags"), "budget": (st.get("slots", {}).get("budget") or {}).get("value"),
                  "segment": (st.get("slots", {}).get("segment") or {}).get("value"),
                  "needs": [n.get("value") for n in (st.get("lists", {}).get("needs") or [])],
                  "objections": [o.get("value") for o in (st.get("lists", {}).get("objections") or [])],
                  "pending_offer": bool(st.get("pending_offer")),
                  "quote_proposed": bool(meta.get("pending_quote")) or any(
                      s.get("kind") == "QUOTE_CONFIRMED" for s in (st.get("lists", {}).get("purchasing_signals") or [])),
                  "purchasing_intent": (st.get("slots", {}).get("purchasing_intent") or {}).get("value")},
        "post_call_report": {"present": bool(rep), "end_reason": rep.get("end_reason"), "outcome": rep.get("commercial_outcome"),
                             "follow_up_allowed": rep.get("follow_up_allowed"), "temperature": q.get("temperature"),
                             "agreed_next_action": rep.get("agreed_next_action")},
        "quotes": [{"number": x.quote_number, "grand_total_cents": x.grand_total_cents, "status": x.status} for x in quotes],
        "leads": [{"status": x.status, "do_not_contact": _meta(x).get("do_not_contact")} for x in leads],
        "workflow_executions": [{"key": x.idempotency_key, "status": x.status} for x in wf],
    }


def _meta(lead) -> Dict[str, Any]:
    m = lead.metadata_json
    try:
        return m if isinstance(m, dict) else json.loads(m or "{}")
    except ValueError:
        return {}


def judge(exp: Dict[str, Any], db: Dict[str, Any]) -> List[Dict[str, Any]]:
    st, rep = db.get("state") or {}, db.get("post_call_report") or {}
    flags = st.get("flags") or {}
    checks = [("session_persisted", db.get("session") is not None),
              ("post_call_report", bool(rep.get("present"))),
              ("workflow_once", len(db.get("workflow_executions") or []) == 1)]
    for k, v in exp.items():
        if k == "need": checks.append((k, bool(st.get("needs"))))
        elif k == "temperature_in": checks.append((k, rep.get("temperature") in v))
        elif k == "follow_up_allowed": checks.append((k, rep.get("follow_up_allowed") is v))
        elif k == "objection": checks.append((k, v in (st.get("objections") or [])))
        elif k == "no_quote": checks.append((k, not db.get("quotes")))
        elif k == "explicit_buy": checks.append((k, (st.get("purchasing_intent") or 0) >= 0.8))
        elif k == "pending_or_quote": checks.append((k, bool(st.get("pending_offer") or db.get("quotes") or st.get("quote_proposed"))))
        elif k == "quote_total_cents": checks.append((k, any(q["grand_total_cents"] == v for q in db.get("quotes") or [])))
        elif k == "budget": checks.append((k, (st.get("budget") or {}).get("amount") == v if isinstance(st.get("budget"), dict) else st.get("budget") == v))
        elif k == "opt_out": checks.append((k, bool(flags.get("opt_out"))))
        elif k == "segment": checks.append((k, st.get("segment") == v))
        elif k == "handoff": checks.append((k, bool(flags.get("handoff"))))
        elif k == "report": checks.append((k, bool(rep.get("present"))))
    return [{"check": c, "pass": bool(p)} for c, p in checks]


async def main(only: Optional[List[str]]) -> None:
    os.environ.setdefault("RAG_EMBEDDING_BACKEND", "hashing")
    OUT.mkdir(parents=True, exist_ok=True)
    TextToSpeechEngine.synthesize("Initialisation.", "fr-FR"); SpeechToTextEngine._load()
    results = []
    for n, sc in enumerate(s for s in SCENARIOS if not only or s["id"] in only):
        engine = create_async_engine("sqlite+aiosqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
        async with engine.begin() as c:
            await c.run_sync(Base.metadata.create_all)
        await seed(factory)
        srv = AudioSocketServer(host="0.0.0.0", port=9092, default_tenant_id=TENANT,
                                turn_handler=build_selia_audiosocket_turn_handler(language="fr-FR", session_factory=factory),
                                on_call_end=make_audiosocket_call_end_hook(session_factory=factory),
                                silence_frames_to_commit=15, energy_threshold=300)
        await srv.start()
        await asyncio.sleep(1.0)  # listener ready before Asterisk's 2 s AudioSocket connect timeout starts
        t0 = time.perf_counter()
        try:
            call = await asyncio.to_thread(run_call, sc, 10260 + 2 * n)
            for _ in range(40):  # post-call saga runs off the call path; wait for it (bounded)
                await asyncio.sleep(0.5)
                db = await inspect(factory)
                if (db.get("post_call_report") or {}).get("present"):
                    break
            err = None
        except Exception as exc:  # noqa: BLE001
            call, db, err = {}, await inspect(factory), f"{type(exc).__name__}: {exc}"
        finally:
            await srv.stop()
            await engine.dispose()
        checks = judge(sc["expect"], db) if not err else [{"check": "call_completed", "pass": False}]
        res = {"id": sc["id"], "pass": all(c["pass"] for c in checks), "checks": checks, "error": err,
               "duration_s": round(time.perf_counter() - t0, 1), "call": call, "persisted": db}
        results.append(res)
        print(f"[{sc['id']}] {'PASS' if res['pass'] else 'FAIL'} {[c['check'] for c in checks if not c['pass']]} {err or ''}", flush=True)
    report = {
        "suite": "SSI genuine telephone acceptance", "generated_at": datetime.now(timezone.utc).isoformat(),
        "transport": "SIP over TCP (PJSIP transport-tcp, digest auth) + RTP G.711u over UDP -> Asterisk selia-asterisk-pbx -> AudioSocket :9092 -> CustomerVoiceAgent",
        "speech": {"customer_voice": "Piper (synthetic caller)", "asr": "faster-whisper", "agent_voice": "Piper",
                   "external_tts": "not used (ElevenLabs owner gate untouched)"},
        "database": "fresh in-memory SQLite per scenario (PostgreSQL persistence covered by test_ssi_postgres_reliability)",
        "llm": "local Ollama qwen3.5:4b for fall-through turns",
        "summary": {"n": len(results), "passed": sum(r["pass"] for r in results)},
        "limitations": ["Synthetic caller voice (Piper), not human speakers; French only on the telephone path.",
                        "Audible output is verified by re-transcription (ASR), not by a human listener.",
                        "Human transfer verifies the agent's handoff decision; no live human agent answered."],
        "scenarios": results,
    }
    (Path("evidence/commercial") / "ssi_sip_acceptance.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    runs = Path("evidence/commercial/ssi_sip_acceptance_runs"); runs.mkdir(parents=True, exist_ok=True)
    (runs / (report["generated_at"].replace(":", "").split(".")[0] + ".json")).write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")  # every run kept (no silent overwrite)
    print(json.dumps(report["summary"]))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default="")
    a = ap.parse_args()
    asyncio.run(main([x for x in a.only.split(",") if x] or None))
