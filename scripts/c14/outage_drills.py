"""
C14 Track C: scripted dependency outage drills against the real backend process (uvicorn, TCP) with /ready polled
every 0.25 s.

  postgres  - docker stop / start selia-postgres (this project's dev database)
  redis     - docker stop / start selia-redis (rate limiter under the fail_closed policy)
  ollama    - a hung model runtime: a local TCP server that accepts and never answers (the shared Ollama container is
              NOT touched). A real AudioSocket call whose turn handler waits on it must get the localized fallback
              prompt (real Piper synthesis) at the turn deadline, keep the call up and answer the next turn;
              a backend pointed at the hung runtime reports Ollama DOWN while /ready stays 200 (optional dependency)
  provider  - the C13 wire-lab outage test (sustained 503 -> breaker open -> retries -> DLQ -> recovery -> redrive
              with no duplicate side effect), timed

Usage: python scripts/c14/outage_drills.py [postgres,redis,ollama,provider]
"""
from __future__ import annotations

import asyncio
import json
import math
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
from typing import Any, Dict

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts" / "c14"))
import http_load_soak as H  # noqa: E402  (fixture, server process, env)

import httpx  # noqa: E402
import psycopg  # noqa: E402

THR = H.THR["outage_drills"]
OUT = H.EVD / "outage_drills.json"
PG_CONTAINER = os.environ.get("SELIA_PG_CONTAINER", "selia-postgres")  # docker-compose.canonical.yml
REDIS_CONTAINER = os.environ.get("SELIA_REDIS_CONTAINER", "selia-redis")


def ready_code(base: str = H.BASE):
    try:
        return httpx.get(f"{base}/ready", timeout=4).status_code
    except httpx.HTTPError as exc:
        return type(exc).__name__


def wait_for(pred, limit_s: float, step: float = 0.25):
    t0 = time.perf_counter()
    while time.perf_counter() - t0 < limit_s:
        v = pred()
        if v:
            return round(time.perf_counter() - t0, 2)
        time.sleep(step)
    return None


def api_code(hdr) -> Any:
    try:
        return httpx.get(f"{H.BASE}/api/v1/crm/accounts", headers=hdr, timeout=8).status_code
    except httpx.HTTPError as exc:
        return type(exc).__name__


def pg_up() -> bool:
    try:
        with psycopg.connect(H.ADMIN_DSN, connect_timeout=2) as c:
            c.execute("SELECT 1")
        return True
    except psycopg.Error:
        return False


def container_drill(container: str, t: Dict[str, Any], hdr) -> Dict[str, Any]:
    r: Dict[str, Any] = {"container": container, "ready_before": ready_code(), "api_before": api_code(hdr)}
    t0 = time.perf_counter()
    subprocess.run(["docker", "stop", container], check=True, capture_output=True)
    r["docker_stop_s"] = round(time.perf_counter() - t0, 2)
    r["ready_503_after_stop_s"] = wait_for(lambda: ready_code() == 503, 30)
    r["ready_body_during_outage"] = {k: v.get("status") for k, v in
                                     httpx.get(f"{H.BASE}/ready", timeout=8).json().get("dependencies", {}).items()}
    r["api_during_outage"] = api_code(hdr)
    t1 = time.perf_counter()
    subprocess.run(["docker", "start", container], check=True, capture_output=True)
    r["ready_200_after_start_s"] = wait_for(lambda: ready_code() == 200, 90)
    r["outage_total_s"] = round(time.perf_counter() - t0, 2)
    r["restart_to_ready_s"] = round(time.perf_counter() - t1, 2)
    r["api_after_recovery"] = api_code(hdr)
    if container == PG_CONTAINER:
        r["post_recovery_write"] = httpx.post(f"{H.BASE}/api/v1/crm/accounts", headers=hdr, timeout=10,
                                              json={"name": "After PG restart"}).status_code
    fails = []
    if r["ready_before"] != 200:
        fails.append("not ready before the drill")
    if r["ready_503_after_stop_s"] is None or r["ready_503_after_stop_s"] > t["ready_503_within_s"]:
        fails.append(f"/ready did not turn 503 within {t['ready_503_within_s']} s")
    limit = t.get("ready_200_after_restart_within_s") or t.get("ready_200_after_start_within_s")
    if r["ready_200_after_start_s"] is None or r["ready_200_after_start_s"] > limit:
        fails.append(f"/ready did not return to 200 within {limit} s")
    if r["api_after_recovery"] != 200:
        fails.append("authenticated request failed after recovery")
    if container == REDIS_CONTAINER and r["api_during_outage"] != 503:
        fails.append("API was not refused (503) while Redis was down")
    r.update({"threshold": t, "failed_thresholds": fails, "verdict": "PASS" if not fails else "FAIL"})
    return r


# ------------------------------------------------------------------------------------------------- ollama hang
class HungServer:
    """Accepts TCP connections and never answers: a model runtime stuck mid-request."""

    def __init__(self):
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(64)
        self.port = self.sock.getsockname()[1]
        self.conns = []
        self.alive = True
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self):
        while self.alive:
            try:
                c, _ = self.sock.accept()
                self.conns.append(c)
            except OSError:
                return

    def close(self):
        self.alive = False
        for c in self.conns:
            c.close()
        self.sock.close()


async def _audiosocket_hang(hung_url: str) -> Dict[str, Any]:
    from src.backend.core.config import settings
    from src.backend.core.operations import VOICE_TURN_TIMEOUTS
    from src.backend.voice.audiosocket_bridge import (KIND_AUDIO_8K, KIND_HANGUP, KIND_UUID, AudioSocketServer,
                                                      encode_frame, read_frame)
    from src.backend.voice.language_ivr import IvrPromptCache
    cache = IvrPromptCache()
    t_warm = time.perf_counter()
    fallback_pcm, _ = cache.turn_timeout("fr-FR")  # real Piper synthesis, cached as at server start
    warm_s = round(time.perf_counter() - t_warm, 2)
    sig = fallback_pcm[:320]
    turns = {"n": 0}

    async def handler(call_uuid, tenant_id, pcm):
        turns["n"] += 1
        if turns["n"] == 1:  # the model runtime hangs on this turn
            async with httpx.AsyncClient(timeout=300) as c:
                await c.post(f"{hung_url}/api/generate", json={"model": "qwen3.5:4b", "prompt": "x"})
        return struct.pack("<2400h", *([2222] * 2400)), 8000

    timeout_s = settings.audiosocket_turn_timeout_seconds
    before = VOICE_TURN_TIMEOUTS.labels(channel="audiosocket", stage="handler")._value.get()
    server = AudioSocketServer(host="127.0.0.1", port=0, default_tenant_id="tenant-c14-hang", turn_handler=handler,
                               silence_frames_to_commit=3, energy_threshold=300, timeout_prompt=cache.turn_timeout)
    host, port = await server.start()
    r: Dict[str, Any] = {"turn_timeout_s": timeout_s, "fallback_prompt_synthesis_s": warm_s,
                         "fallback_text_language": "fr-FR (no IVR lock: default)"}
    try:
        reader, writer = await asyncio.open_connection(host, port)
        writer.write(encode_frame(KIND_UUID, uuid.uuid4().bytes))

        async def speak():
            for _ in range(3):
                writer.write(encode_frame(KIND_AUDIO_8K, struct.pack("<160h", *[int(6000 * math.sin(2 * math.pi * 500 * i / 8000)) for i in range(160)])))
            for _ in range(4):
                writer.write(encode_frame(KIND_AUDIO_8K, b"\x00" * 320))
            await writer.drain()

        await speak()
        t0 = time.perf_counter()
        last, max_gap, fallback_at, frames = t0, 0.0, None, 0
        while time.perf_counter() - t0 < timeout_s + 10:
            kind, payload = await asyncio.wait_for(read_frame(reader), timeout=3)
            n = time.perf_counter()
            max_gap, last = max(max_gap, n - last), n
            frames += 1
            if payload == sig:
                fallback_at = round(n - t0, 2)
                break
        r.update({"fallback_started_after_s": fallback_at, "keepalive_max_gap_s": round(max_gap, 3),
                  "frames_before_fallback": frames})
        # drain the prompt, then a second turn must be answered normally
        end = time.perf_counter() + 12
        while time.perf_counter() < end:
            try:
                await asyncio.wait_for(read_frame(reader), timeout=1.0)
            except asyncio.TimeoutError:
                break
        await speak()
        t1 = time.perf_counter()
        answered = None
        while time.perf_counter() - t1 < 8:
            kind, payload = await asyncio.wait_for(read_frame(reader), timeout=3)
            if payload[:2] == struct.pack("<h", 2222):
                answered = round((time.perf_counter() - t1) * 1000)
                break
        r["second_turn_answered_ms"] = answered
        writer.write(encode_frame(KIND_HANGUP, b""))
        await writer.drain()
        writer.close()
        await asyncio.sleep(0.3)
        r["leftover_tasks"] = [t.get_name() for t in asyncio.all_tasks() if t is not asyncio.current_task()
                               and "turn" in t.get_name().lower()]
        r["timeout_events"] = [{k: v for k, v in e.items() if k in ("stage", "timeout_s", "fallback_started", "language")}
                               for e in server.turn_timeouts]
    finally:
        await server.stop()
    r["metric_increment"] = VOICE_TURN_TIMEOUTS.labels(channel="audiosocket", stage="handler")._value.get() - before
    return r


def ollama_drill() -> Dict[str, Any]:
    hung = HungServer()
    url = f"http://127.0.0.1:{hung.port}"
    try:
        r = asyncio.run(_audiosocket_hang(url), loop_factory=asyncio.SelectorEventLoop)
        # a backend whose model runtime is the hung one
        port2 = H.PORT + 1
        env = {**H.ENV, "OLLAMA_BASE_URL": url}
        log = open(H.EVD / ".server-hang.log", "w", encoding="utf-8")
        p = subprocess.Popen([sys.executable, "scripts/c14/_serve.py", str(port2)], cwd=ROOT, env=env, stdout=log,
                             stderr=subprocess.STDOUT)
        try:
            base2 = f"http://127.0.0.1:{port2}"
            wait_for(lambda: ready_code(base2) in (200, 503), 60)
            t0 = time.perf_counter()
            resp = httpx.get(f"{base2}/ready", timeout=10)
            r["ready_with_hung_ollama"] = {"http": resp.status_code, "elapsed_ms": round((time.perf_counter() - t0) * 1000),
                                           "dependencies": {k: {"status": v.get("status"), "required": v.get("required"),
                                                                "error": v.get("error")}
                                                            for k, v in resp.json()["dependencies"].items()}}
        finally:
            p.terminate()
            p.wait(15)
            log.close()
            H.unlink_retry(log.name)
    finally:
        hung.close()
    fails = []
    deadline = r["turn_timeout_s"] + 2
    if r.get("fallback_started_after_s") is None or r["fallback_started_after_s"] > deadline:
        fails.append(f"fallback not started within {deadline} s")
    if r.get("keepalive_max_gap_s", 9) >= 1.0:
        fails.append("keep-alive gap >= 1 s")
    if r.get("second_turn_answered_ms") is None:
        fails.append("next turn not answered")
    if r.get("metric_increment") != 1:
        fails.append("timeout metric not incremented once")
    rw = r.get("ready_with_hung_ollama", {})
    if rw.get("http") != 200 or rw.get("dependencies", {}).get("ollama", {}).get("status") != "DOWN":
        fails.append("/ready did not report Ollama DOWN while staying 200")
    r.update({"threshold": THR["ollama_hang"], "failed_thresholds": fails, "verdict": "PASS" if not fails else "FAIL",
              "scope": "turn handler waits on a hung model runtime over real TCP; ASR/TTS of the caller's words excluded; "
                       "fallback prompt is real Piper audio; shared Ollama container untouched"})
    return r


def provider_drill() -> Dict[str, Any]:
    t0 = time.perf_counter()
    p = subprocess.run([sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-q",
                        "tests/integrations/test_c13_providers_wire.py", "-k",
                        "outage_breaker_dlq_and_redrive or 429_retry_after_then_success or circuit_breaker_opens"],
                       cwd=ROOT, capture_output=True, text=True, env=H.ENV)
    tail = [l for l in p.stdout.splitlines() if "passed" in l or "failed" in l][-1:]
    ok = p.returncode == 0
    return {"tests": ["test_outbox_outage_breaker_dlq_and_redrive_without_duplicates",
                      "test_outbox_429_retry_after_then_success",
                      "test_circuit_breaker_opens_on_sustained_503_and_half_opens"],
            "pytest_summary": tail[0] if tail else p.stdout[-300:], "wall_s": round(time.perf_counter() - t0, 2),
            "ready": "providers are not readiness dependencies (by design): /ready unaffected",
            "threshold": THR["provider_outage"], "verdict": "PASS" if ok else "FAIL"}


def main() -> int:
    which = (sys.argv[1] if len(sys.argv) > 1 else "postgres,redis,ollama,provider").split(",")
    ev: Dict[str, Any] = json.loads(OUT.read_text(encoding="utf-8")) if OUT.exists() else {}
    ev.update({"generated_at": datetime.now(timezone.utc).isoformat(),
               "commit_base": subprocess.check_output(["git", "rev-parse", "--short", "HEAD"], text=True, cwd=ROOT).strip(),
               "backend": f"uvicorn production app process on 127.0.0.1:{H.PORT}, rate limiter fail_closed"})
    if {"postgres", "redis"} & set(which):
        H.seed(10)
        srv = H.start_server()
        hdr = {"Authorization": f"Bearer {H.token()}"}
        try:
            if "postgres" in which:
                ev["postgres_restart"] = container_drill(PG_CONTAINER, THR["postgres_restart"], hdr)
                wait_for(pg_up, 60)
                print(json.dumps(ev["postgres_restart"], indent=1))
            if "redis" in which:
                ev["redis_stop_start"] = container_drill(REDIS_CONTAINER, THR["redis_stop_start"], hdr)
                print(json.dumps(ev["redis_stop_start"], indent=1))
        finally:
            srv.stop()
            wait_for(pg_up, 60)
            ev["fixture_leftover_rows"] = H.cleanup()
    if "ollama" in which:
        ev["ollama_hang"] = ollama_drill()
        print(json.dumps(ev["ollama_hang"], indent=1))
    if "provider" in which:
        ev["provider_outage"] = provider_drill()
        print(json.dumps(ev["provider_outage"], indent=1))
    OUT.write_text(json.dumps(ev, indent=2, default=str), encoding="utf-8")
    verdicts = {k: v.get("verdict") for k, v in ev.items() if isinstance(v, dict) and "verdict" in v}
    print(verdicts)
    return 0 if all(v == "PASS" for v in verdicts.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
