"""
SSI acceptance over the genuine Voice WebSocket transport.

A real uvicorn server (TCP, 127.0.0.1) serves the production FastAPI app; a `websockets` client connects to
/api/v1/voice/ws/{session_id} with the signed session token, sends TEXT_TURN frames (the browser/mobile widget
performs ASR client-side), receives TURN_COMPLETED frames with Piper audio, and ends the call through
POST /sessions/{id}/end with the X-Voice-Session-Token (or drops the socket for the disconnect scenario, which
the periodic recovery sweep then analyses). Persisted state, post-call report, lead and quotes are then read.

Lab substitutions (stated in the evidence): file SQLite database instead of PostgreSQL; session creation
uses an injected staff SecurityContext (the endpoint requires an authenticated staff caller).
Usage: python -m scripts.ssi_ws_acceptance [--only id1,id2]
"""
from __future__ import annotations

import argparse
import asyncio
import base64
import json
import os
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

import httpx
import uvicorn
import websockets
from sqlalchemy import create_engine
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from scripts.ssi_sip_acceptance import PRODUCTS, SCENARIOS, TENANT, inspect, judge
from src.backend.core.database import get_db_session
from src.backend.main import app
from src.backend.models.entities import Base, Product, Tenant
from src.backend.voice.audiosocket_bridge import resample_pcm16
from src.backend.voice.speech_engines import SpeechToTextEngine, TextToSpeechEngine

PORT = 8765
AUDIO_INPUT = True  # spoken input over binary frames; --text for TEXT_TURN frames
BASE = f"http://127.0.0.1:{PORT}/api/v1/voice"


def _fresh_db(path: Path):
    if path.exists():
        path.unlink()
    sync = create_engine(f"sqlite:///{path.as_posix()}")
    Base.metadata.create_all(sync)
    from sqlalchemy.orm import Session
    with Session(sync) as s:
        s.add(Tenant(id=TENANT, name="Atlas Solar", slug="atlas-solar", is_active=True))
        for pid, sku, name, cat, price in PRODUCTS:
            s.add(Product(id=pid, tenant_id=TENANT, sku=sku, name=name, description=name, category=cat,
                          base_price_cents=price, currency="MAD", is_active=True))
        s.commit()
    sync.dispose()
    eng = create_async_engine(f"sqlite+aiosqlite:///{path.as_posix()}", poolclass=NullPool)
    return eng, async_sessionmaker(eng, expire_on_commit=False, class_=AsyncSession)


async def _create_session(client: httpx.AsyncClient) -> Dict[str, str]:
    from src.backend.core.auth_middleware import SecurityContext, get_security_context

    async def _staff():
        return SecurityContext(user_id="u_acceptance", tenant_id=TENANT, email="acceptance@selia.local", roles=["support_agent"],
                               permissions=[], mfa_verified=False, jti="jti_acceptance", correlation_id="corr_acceptance")
    app.dependency_overrides[get_security_context] = _staff
    try:
        r = await client.post(f"{BASE}/sessions", json={"voice_mode": "CUSTOMER", "channel_type": "WEBSOCKET",
                                                         "caller_identifier": "+212611223344", "language": "fr-FR"})
        r.raise_for_status()
        return r.json()
    finally:
        app.dependency_overrides.pop(get_security_context, None)


async def run_scenario(sc: Dict[str, Any], factory) -> Dict[str, Any]:
    async with httpx.AsyncClient(timeout=120) as client:
        s = await _create_session(client)
        sid, token = s["session_id"], s["session_token"]
        turns = []
        async with websockets.connect(f"ws://127.0.0.1:{PORT}/api/v1/voice/ws/{sid}?token={token}", max_size=2 ** 24) as ws:
            init = json.loads(await ws.recv())
            for text in sc["turns"]:
                if AUDIO_INPUT:  # spoken input: Piper PCM16 16 kHz in 20 ms binary frames -> server VAD + ASR
                    pcm, rate, _ = TextToSpeechEngine.synthesize(text, "fr-FR")
                    pcm = resample_pcm16(pcm, rate, 16000)
                    for off in range(0, len(pcm), 640):
                        await ws.send(pcm[off:off + 640].ljust(640, b"\x00"))
                        await asyncio.sleep(0.02)
                    t0 = time.perf_counter()
                    for _ in range(40):  # 800 ms trailing silence ends the turn (server VAD timeout 500 ms)
                        await ws.send(b"\x00" * 640)
                        await asyncio.sleep(0.02)
                else:
                    t0 = time.perf_counter()
                    await ws.send(json.dumps({"type": "TEXT_TURN", "text": text}))
                while True:
                    fr = json.loads(await asyncio.wait_for(ws.recv(), timeout=240))
                    if fr.get("type") in ("TURN_COMPLETED", "ERROR"):
                        break
                audio = base64.b64decode(fr.get("audio_base64") or "") if fr.get("audio_base64") else b""
                turns.append({"customer": text, "asr_transcript": fr.get("user_transcript"), "frame": fr.get("type"),
                              "agent": fr.get("agent_response"),
                              "detected_language": fr.get("detected_language"), "audio_bytes": len(audio),
                              "turn_ms": round((time.perf_counter() - t0) * 1000, 1)})
            dropped = bool(sc.get("hangup_mid_reply"))
            if dropped:
                await ws.close()  # transport drop: no /end call
        if not dropped:
            r = await client.post(f"{BASE}/sessions/{sid}/end", json={"reason": "COMPLETED"},
                                  headers={"X-Voice-Session-Token": token})
            end_status = r.status_code
        else:
            end_status = None
    if dropped:  # what the periodic sweep does for a call whose end never arrived (threshold shortened for the run)
        from src.backend.sales_intel.post_call import sweep_once
        recovered = await sweep_once(factory, older_than_seconds=0, abandoned_after_seconds=0)
    else:
        recovered = None
    return {"session_initialized": init.get("type"), "disclosure_present": bool(init.get("disclosure_text")),
            "turns": turns, "end_status": end_status, "recovery_sweep": recovered}


def _serve(server: uvicorn.Server) -> None:
    asyncio.run(server.serve())


async def main(only: Optional[List[str]]) -> None:
    os.environ.setdefault("RAG_EMBEDDING_BACKEND", "hashing")
    TextToSpeechEngine.synthesize("Initialisation.", "fr-FR"); SpeechToTextEngine._load()
    import tempfile
    scratch = Path(os.environ.get("SSI_WS_DB_DIR", tempfile.gettempdir())) / "selia_ssi_ws"
    scratch.mkdir(parents=True, exist_ok=True)
    results = []
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=PORT, log_level="warning", lifespan="off", ws="websockets"))
    th = threading.Thread(target=_serve, args=(server,), daemon=True)
    state = {"factory": None}

    async def _db():
        async with state["factory"]() as session:
            yield session
            await session.commit()
    app.dependency_overrides[get_db_session] = _db
    th.start()
    for _ in range(100):
        if server.started:
            break
        await asyncio.sleep(0.1)
    try:
        for sc in (s for s in SCENARIOS if not only or s["id"] in only):
            eng, factory = _fresh_db(scratch / "acceptance.sqlite3")
            state["factory"] = factory
            t0 = time.perf_counter()
            try:
                call = await run_scenario(sc, factory)
                for _ in range(60):
                    await asyncio.sleep(0.5)
                    db = await inspect(factory)
                    if (db.get("post_call_report") or {}).get("present"):
                        break
                err = None
            except Exception as exc:  # noqa: BLE001
                call, db, err = {}, await inspect(factory), f"{type(exc).__name__}: {exc}"
            finally:
                await eng.dispose()
            checks = judge(sc["expect"], db) if not err else [{"check": "call_completed", "pass": False}]
            if not err:
                checks.append({"check": "audible_reply_every_turn", "pass": all(t["audio_bytes"] > 0 and t["agent"] for t in call["turns"])})
            res = {"id": sc["id"], "pass": all(c["pass"] for c in checks), "checks": checks, "error": err,
                   "duration_s": round(time.perf_counter() - t0, 1), "call": call, "persisted": db}
            results.append(res)
            print(f"[{sc['id']}] {'PASS' if res['pass'] else 'FAIL'} {[c['check'] for c in checks if not c['pass']]} {err or ''}", flush=True)
    finally:
        server.should_exit = True
        th.join(timeout=10)
        app.dependency_overrides.pop(get_db_session, None)
    report = {"suite": "SSI Voice WebSocket acceptance", "generated_at": datetime.now(timezone.utc).isoformat(),
              "transport": f"uvicorn TCP 127.0.0.1:{PORT} + websockets client; input " + ("spoken Piper PCM16 16 kHz binary frames -> server VAD + faster-whisper" if AUDIO_INPUT else "TEXT_TURN frames") + "; output TURN_COMPLETED + Piper audio",
              "database": "file SQLite per scenario (PostgreSQL covered by test_ssi_postgres_reliability)",
              "llm": "local Ollama qwen3.5:4b for fall-through turns",
              "summary": {"n": len(results), "passed": sum(r["pass"] for r in results)},
              "limitations": ["Session creation uses an injected staff SecurityContext (no RS256 login in this harness).",
                              "Spoken input is synthetic (Piper); audio output checked by byte presence, not a human listener.",
                              "Disconnect recovery runs sweep_once with a 0 s threshold instead of waiting the 30 min production default."],
              "scenarios": results}
    Path("evidence/commercial/ssi_ws_acceptance.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    runs = Path("evidence/commercial/ssi_ws_acceptance_runs"); runs.mkdir(parents=True, exist_ok=True)
    (runs / (report["generated_at"].replace(":", "").split(".")[0] + ".json")).write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")  # every run kept (no silent overwrite)
    print(json.dumps(report["summary"]))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default="")
    ap.add_argument("--text", action="store_true", help="send TEXT_TURN frames instead of spoken audio")
    a = ap.parse_args()
    AUDIO_INPUT = not a.text
    asyncio.run(main([x for x in a.only.split(",") if x] or None))
