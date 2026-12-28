"""
C16: one throwaway PostgreSQL + Redis + API process (this checkout), used for two live checks.

  audit    /metrics refuses a missing token; every metric used by the alert rules and dashboard is exported
           (metric_name_audit.py); the operational gauges match rows seeded in two tenants; a paused Redis is counted.
  browser  C09: the real voice page in Chromium with a fake microphone (scripts/c16/c09_fake_mic_states.mjs).

Secrets are random, live only in environment variables, and nothing touches an existing Selia database. The local LLM
is deliberately unreachable (rules answer), so no model is loaded into the GPU. Everything started is removed at the end.

Usage: python scripts/c16/live_lab.py [audit] [browser[:granted|barge_in|denied]]
"""
from __future__ import annotations

import asyncio
import json
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
OUT = ROOT / "evidence" / "commercial" / "c16_ops_latency_qa"
RUN = uuid.uuid4().hex[:8]
LABEL = f"selia.c16.lab={RUN}"
PW, APP_PW, TOKEN = uuid.uuid4().hex, uuid.uuid4().hex, uuid.uuid4().hex + uuid.uuid4().hex
TA, TB = f"t-c16a-{RUN}", f"t-c16b-{RUN}"


def sh(*cmd: str, **kw) -> subprocess.CompletedProcess:
    return subprocess.run(list(cmd), capture_output=True, text=True, check=kw.pop("check", True), **kw)


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


PG, REDIS, API = free_port(), free_port(), free_port()
BASE = f"http://127.0.0.1:{API}"


def get(path: str, token: str | None = None) -> tuple[int, str]:
    req = urllib.request.Request(BASE + path, headers={"Authorization": f"Bearer {token}"} if token else {})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return r.status, r.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, ""


def sample(body: str, name: str) -> float:
    return float(next(l for l in body.splitlines() if l.startswith(name + " ") or l.startswith(name + "{")).rsplit(" ", 1)[1])


def start_databases() -> None:
    env = {**os.environ, "POSTGRES_PASSWORD": PW, "POSTGRES_DB": "sales_ai_db"}
    sh("docker", "run", "-d", "--name", f"selia-c16-lab-pg-{RUN}", "--label", LABEL, "-e", "POSTGRES_PASSWORD", "-e", "POSTGRES_DB",
       "-p", f"127.0.0.1:{PG}:5432", "postgres:16-alpine", env=env)
    sh("docker", "run", "-d", "--name", f"selia-c16-lab-redis-{RUN}", "--label", LABEL, "-p", f"127.0.0.1:{REDIS}:6379", "redis:7-alpine")


def seed() -> None:
    import psycopg
    end = time.monotonic() + 90
    while True:
        try:
            c = psycopg.connect(host="127.0.0.1", port=PG, dbname="sales_ai_db", user="postgres", password=PW, autocommit=True, connect_timeout=3)
            break
        except psycopg.OperationalError:
            if time.monotonic() > end:
                raise RuntimeError("throwaway PostgreSQL did not start") from None
            time.sleep(0.5)
    # the release path: every versioned migration, from an empty database
    sh(sys.executable, "-m", "src.backend.migrations.runner", cwd=ROOT,
       env={**os.environ, "MIGRATION_DATABASE_URL": f"postgresql://postgres:{PW}@127.0.0.1:{PG}/sales_ai_db", "APP_DB_PASSWORD": APP_PW})
    with c:
        for t in (TA, TB):
            c.execute("INSERT INTO tenants (id,name,slug,is_active,created_at,updated_at) VALUES (%s,'C16 lab',%s,true,now(),now())", (t, t))
        c.execute("INSERT INTO users (id,tenant_id,email,hashed_password,full_name,is_active) VALUES (%s,%s,%s,'!none','C16 lab',true)",
                  (f"u-{RUN}", TA, f"u-{RUN}@fixture.test"))
        c.execute("INSERT INTO products (id,tenant_id,sku,name,category,base_price_cents,currency,is_active) VALUES (%s,%s,'SOL-400','Panneau solaire 400W','Solaire',185000,'MAD',true)",
                  (f"p-{RUN}", TA))
        for i, (tenant, status, age) in enumerate([(TA, "PENDING", 30), (TA, "FAILED", 200), (TB, "PENDING", 90), (TB, "DEAD_LETTER", 900), (TB, "SENT", 5000)]):
            c.execute("INSERT INTO outbox_events (id,tenant_id,event_type,channel_type,recipient_identifier,payload_json,status,created_at) "
                      "VALUES (%s,%s,'message.send','EMAIL','fixture','{}',%s,now() - make_interval(secs => %s))", (f"o{i}-{RUN}", tenant, status, age))


def session_token() -> str:
    from src.backend.core.security import SecurityService
    from src.backend.core.signing_keys import keyring
    asyncio.run(keyring.load(create_if_empty=False), loop_factory=asyncio.SelectorEventLoop)
    return SecurityService.create_access_token(user_id=f"u-{RUN}", tenant_id=TA, email=f"u-{RUN}@fixture.test", roles=["tenant_admin"],
                                               permissions=[], mfa_verified=True)[0]


def audit(jwt: str) -> dict:
    checks = {"no_token_status": get("/metrics")[0], "wrong_token_status": get("/metrics", "x" * 40)[0]}
    for path in ("/api/v1/crm/accounts", "/api/v1/crm/accounts", "/api/v1/nope"):
        get(path, jwt)
    time.sleep(10.5)  # the gauges refresh at most every 10 s
    r = sh(sys.executable, "scripts/c16/metric_name_audit.py", BASE + "/metrics", "--out", str(OUT / "metric_name_audit.json"), check=False,
           cwd=ROOT, env={**os.environ, "METRICS_TOKEN": TOKEN})
    checks["name_audit"] = {"exit": r.returncode, **json.loads(r.stdout or "{}")}
    _, body = get("/metrics", TOKEN)
    (OUT / "metrics_live_sample.txt").write_text("\n".join(l for l in body.splitlines() if l.startswith("salesai_") and "_bucket" not in l) + "\n", encoding="utf-8")
    names = ("salesai_ops_metrics_up", "salesai_ready", "salesai_outbox_backlog", "salesai_outbox_oldest_pending_seconds", "salesai_outbox_dead_letters",
             "salesai_db_connections", "salesai_db_max_connections", "salesai_wal_archive_enabled")
    checks["gauges"] = {n: sample(body, n) for n in names}
    checks["tenant_ids_in_metrics"] = TA in body or TB in body
    errors = sample(body, "salesai_rate_limiter_redis_errors_total")
    redis = f"selia-c16-lab-redis-{RUN}"
    sh("docker", "pause", redis)
    try:
        t0 = time.perf_counter()
        for _ in range(3):
            get("/api/v1/crm/accounts", jwt)
        _, stalled = get("/metrics", TOKEN)
        checks["redis_paused"] = {"seconds": round(time.perf_counter() - t0, 1), "rate_limiter_errors_added": sample(stalled, "salesai_rate_limiter_redis_errors_total") - errors,
                                  "dependency_up": next(l for l in stalled.splitlines() if l.startswith('salesai_dependency_up{dependency="redis"}'))}
    finally:
        sh("docker", "unpause", redis)
    g = checks["gauges"]
    ok = (checks["no_token_status"] == checks["wrong_token_status"] == 401 and r.returncode == 0 and g["salesai_ops_metrics_up"] == 1
          and g["salesai_outbox_backlog"] == 3 and 200 <= g["salesai_outbox_oldest_pending_seconds"] < 400 and g["salesai_outbox_dead_letters"] == 1
          and g["salesai_db_connections"] >= 1 and not checks["tenant_ids_in_metrics"]
          and checks["redis_paused"]["rate_limiter_errors_added"] >= 1 and checks["redis_paused"]["dependency_up"].endswith(" 0.0"))
    return {"result": "PASS" if ok else "FAIL", "seeded": "3 waiting (oldest 200 s, FAILED), 1 dead letter, 1 sent, in two tenants", **checks}


def microphone(path: Path, parts: list) -> None:
    """A fake microphone recording: seconds of silence, or a phrase spoken by the local Piper voice."""
    import numpy as np

    from src.backend.voice.speech_engines import TextToSpeechEngine
    chunks, rate = [], 22050
    for p in parts:
        if isinstance(p, str):
            pcm, rate, _ = TextToSpeechEngine.synthesize(p, "fr-FR")
            chunks.append(np.frombuffer(pcm, dtype=np.int16))
        else:
            chunks.append(np.zeros(int(p * rate), dtype=np.int16))
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(rate)
        w.writeframes(np.concatenate(chunks).tobytes())


def warm_up(jwt: str, wav: Path) -> list[int]:
    """Two spoken turns over HTTP load Whisper and Piper in the API before a browser competes for the memory."""
    import base64

    def post(path: str, body: dict, **headers) -> dict:
        req = urllib.request.Request(BASE + "/api/v1/voice" + path, json.dumps(body).encode(), {"Content-Type": "application/json", "Authorization": f"Bearer {jwt}", **headers})
        with urllib.request.urlopen(req, timeout=180) as r:
            return json.load(r)
    s = post("/sessions", {"voice_mode": "CUSTOMER", "channel_type": "WEBRTC", "language": "fr-FR", "recording_consent": True})
    from src.backend.voice.audiosocket_bridge import resample_pcm16
    with wave.open(str(wav)) as w:
        pcm = resample_pcm16(w.readframes(w.getnframes()), w.getframerate(), 16000)
    body = {"audio_base64": base64.b64encode(pcm).decode()}
    return [post(f"/sessions/{s['session_id']}/turn", body, **{"X-Voice-Session-Token": s["session_token"]})["latency_ms"] for _ in range(2)]


def browser(jwt: str, scratch: Path, only: str) -> dict:
    turn, barge = scratch / "turn.wav", scratch / "barge.wav"
    phrase = "Je cherche un panneau solaire de quatre cents watts pour ma maison."
    # the recording starts when the device opens, which is before the page is ready to listen: hence the silence
    for path, parts in ((turn, [15.0, phrase, 1.0]), (barge, [15.0, "Attendez, une question.", 6.0]), (scratch / "warm.wav", [phrase])):
        microphone(path, parts)
    from src.backend.voice.speech_engines import TextToSpeechEngine
    TextToSpeechEngine._voices.clear()
    warm = warm_up(jwt, scratch / "warm.wav")
    print("turns before the browser starts, ms:", warm)
    r = subprocess.run(["node", "scripts/c16/c09_fake_mic_states.mjs"], cwd=ROOT, capture_output=True, text=True, encoding="utf-8", timeout=420,
                       env={**os.environ, "C09_BASE": BASE, "C09_ONLY": only, "C09_JWT": jwt, "C09_OUT": str(OUT), "C09_TURN_WAV": str(turn), "C09_BARGE_WAV": str(barge)})
    print(r.stdout[-6000:], r.stderr[-1500:])
    return {"result": "PASS" if r.returncode == 0 else "FAIL", "exit": r.returncode, "warm_up_turns_ms": warm}


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    what = {w.split(":")[0] for w in sys.argv[1:]} or {"audit", "browser"}
    only = next((w.partition(":")[2] for w in sys.argv[1:] if w.startswith("browser:")), "")
    import tempfile
    OUT.mkdir(parents=True, exist_ok=True)
    report, server = {}, None
    env = {"ENVIRONMENT": "development", "DATABASE_URL": f"postgresql+psycopg://sales_app_user:{APP_PW}@127.0.0.1:{PG}/sales_ai_db",
           "REDIS_URL": f"redis://127.0.0.1:{REDIS}/0", "REDIS_PASSWORD": "", "METRICS_TOKEN": TOKEN, "OLLAMA_BASE_URL": "http://127.0.0.1:9",
           "TTS_PROVIDER": "piper", "HF_HUB_OFFLINE": "1", "EMAIL_PROVIDER_MODE": "simulator", "PYTHONUNBUFFERED": "1"}
    os.environ.update(env)
    with tempfile.TemporaryDirectory() as tmp:
        log = open(Path(tmp) / "api.log", "w+", encoding="utf-8")
        try:
            start_databases()
            seed()
            server = subprocess.Popen([sys.executable, "scripts/c14/_serve.py", str(API)], cwd=ROOT, stdout=log, stderr=subprocess.STDOUT)
            end = time.monotonic() + 90
            while True:
                try:
                    if get("/health")[0] == 200:
                        break
                except OSError:
                    pass
                if server.poll() is not None or time.monotonic() > end:
                    log.seek(0)
                    raise RuntimeError("API did not start: " + log.read()[-1500:])
                time.sleep(0.5)
            jwt = session_token()
            if "audit" in what:
                report["audit"] = audit(jwt)
                (OUT / "live_metrics_audit.json").write_text(json.dumps(report["audit"], indent=1), encoding="utf-8")
            if "browser" in what:
                report["browser"] = browser(jwt, Path(tmp), only)
            log.flush()
            log.seek(0)
            tail = [l for l in log.read().splitlines() if "ERROR" in l or "Traceback" in l][-8:]
            report["api_errors"] = [l[:300] for l in tail]
        finally:
            if server:
                import psutil
                kids = psutil.Process(server.pid).children(recursive=True) if server.poll() is None else []
                server.terminate()
                for k in kids:  # on Windows the venv python is a launcher: end the real interpreter too
                    k.terminate()
                server.wait(15)
            log.close()
            ids = sh("docker", "ps", "-aq", "--filter", f"label={LABEL}", check=False).stdout.split()
            if ids:
                sh("docker", "rm", "-fv", *ids, check=False)
            report["containers_left"] = len(sh("docker", "ps", "-aq", "--filter", f"label={LABEL}", check=False).stdout.split())
    print(json.dumps(report, indent=1, ensure_ascii=False))
    return 0 if all(report.get(k, {}).get("result") == "PASS" for k in what) and report["containers_left"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
