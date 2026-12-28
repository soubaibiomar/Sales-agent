"""
C14 Track B: real HTTP load, single-concurrency LLM, concurrent AudioSocket calls and a bounded soak.

Thresholds are read from evidence/commercial/c14_engineering_acceptance/declared_thresholds.json (written before
any run). What is real: the production FastAPI app in its own uvicorn process (TCP 127.0.0.1), dev PostgreSQL as
sales_app_user (FORCE RLS), dev Redis (rate limiter, fail_closed), the real worker process relaying the outbox,
Ollama qwen3.5:4b, the real AudioSocket bridge over TCP. What is not: the EMAIL provider is in simulator mode (no
network send), AudioSocket turns use a fixed reply (no ASR/LLM/TTS), and the load generator runs on the same host.

Usage: python scripts/c14/http_load_soak.py load|llm|voice|soak [--minutes 30]
"""
from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import statistics
import struct
import subprocess
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
if sys.platform == "win32":
    import warnings
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", DeprecationWarning)
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

import httpx  # noqa: E402
import psutil  # noqa: E402
import psycopg  # noqa: E402

PG = "127.0.0.1:5432/sales_ai_db"
ADMIN_DSN = f"postgresql://postgres:postgres_dev_password_change_in_prod@{PG}"
PORT = 8773
BASE = f"http://127.0.0.1:{PORT}"
EVD = ROOT / "evidence" / "commercial" / "c14_engineering_acceptance"
THR = json.loads((EVD / "declared_thresholds.json").read_text(encoding="utf-8"))
RUN = uuid.uuid4().hex[:8]
TENANT = f"t-c14load-{RUN}"
ADMIN = f"u-c14load-{RUN}"
ENV = {
    **os.environ,
    "ENVIRONMENT": "development",
    "DATABASE_URL": f"postgresql+psycopg://sales_app_user:sales_app_dev_password@{PG}",
    "RATE_LIMIT_REDIS_FAILURE_POLICY": "fail_closed",
    # The tenant limiter still counts every request in Redis; the ceiling is raised so it does not cap the test.
    "API_RATE_LIMIT_PER_TENANT_PER_MINUTE": "10000000",
    "EMAIL_PROVIDER_MODE": "simulator",
    "PYTHONUNBUFFERED": "1",
}
os.environ.update({k: ENV[k] for k in ("ENVIRONMENT", "DATABASE_URL")})


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def pct(values: List[float], q: float) -> float:
    if not values:
        return float("nan")
    s = sorted(values)
    return round(s[min(len(s) - 1, max(0, math.ceil(q / 100 * len(s)) - 1))], 2)


def unlink_retry(path) -> None:
    """Windows keeps a just-terminated child's log handle open for a moment."""
    for _ in range(40):
        try:
            Path(path).unlink(missing_ok=True)
            return
        except PermissionError:
            time.sleep(0.25)


def free_ram_mb() -> int:
    return round(psutil.virtual_memory().available / 2**20)


# ----------------------------------------------------------------------------------------------- fixture + server
def seed(accounts: int = 200) -> None:
    with psycopg.connect(ADMIN_DSN, autocommit=True) as c:
        c.execute("INSERT INTO tenants (id, name, slug, is_active, created_at, updated_at) VALUES (%s,'C14 load fixture',%s,true,now(),now())",
                  (TENANT, TENANT))
        c.execute("INSERT INTO users (id, tenant_id, email, hashed_password, full_name, is_active) VALUES (%s,%s,%s,'!none','C14 load admin',true)",
                  (ADMIN, TENANT, f"{ADMIN}@fixture.test"))
        with c.cursor() as cur:
            cur.executemany("INSERT INTO accounts (id, tenant_id, name) VALUES (%s,%s,%s)",
                            [(f"a-{RUN}-{i:04d}", TENANT, f"Seed account {i:04d}") for i in range(accounts)])


def cleanup() -> Dict[str, int]:
    with psycopg.connect(ADMIN_DSN, autocommit=True) as c:
        c.execute("DELETE FROM tenants WHERE id = %s", (TENANT,))
        left = {t: c.execute(f"SELECT count(*) FROM {t} WHERE tenant_id = %s", (TENANT,)).fetchone()[0]
                for t in ("users", "accounts", "outbox_events", "notification_logs", "audit_logs")}
    return left


def token() -> str:
    from src.backend.core.security import SecurityService
    from src.backend.core.signing_keys import keyring
    # Sign with the database key ring the server process verifies against (not an ephemeral dev key).
    asyncio.run(keyring.load(create_if_empty=False), loop_factory=asyncio.SelectorEventLoop)
    return SecurityService.create_access_token(user_id=ADMIN, tenant_id=TENANT, email="c14@fixture.test",
                                               roles=["tenant_admin"], permissions=[], mfa_verified=True)[0]


class Proc:
    def __init__(self, args: List[str], name: str):
        self.name = name
        self.log = open(EVD / f".{name}.log", "w", encoding="utf-8")  # removed at the end
        self.p = subprocess.Popen([sys.executable, *args], cwd=ROOT, env=ENV, stdout=self.log, stderr=subprocess.STDOUT)
        launcher = psutil.Process(self.p.pid)
        # On Windows a venv python.exe is a launcher that starts the real interpreter as a child: sample that one.
        self.ps = launcher
        for _ in range(50):
            kids = launcher.children(recursive=True)
            if kids or sys.platform != "win32":
                self.ps = kids[0] if kids else launcher
                break
            time.sleep(0.1)

    def stop(self) -> None:
        self.p.terminate()
        try:
            self.p.wait(15)
        except subprocess.TimeoutExpired:
            self.p.kill()
        self.log.close()
        unlink_retry(self.log.name)


def start_server() -> Proc:
    srv = Proc(["scripts/c14/_serve.py", str(PORT)], "server")
    t0 = time.time()
    while time.time() - t0 < 60:
        try:
            if httpx.get(f"{BASE}/health", timeout=1).status_code == 200:
                return srv
        except httpx.HTTPError:
            pass
        time.sleep(0.3)
    srv.stop()
    raise RuntimeError("backend did not start")


# ----------------------------------------------------------------------------------------------- HTTP load
def closed_loop(method: str, path: str, concurrency: int, duration_s: float, hdr: Dict[str, str], body=None):
    """Closed-loop load: one OS thread + one keep-alive sync client per virtual user. (httpx's AsyncClient on Windows
    saturated at ~60-180 req/s even against a bare FastAPI app, so it measured the generator, not the server.)"""
    import threading
    lat: List[float] = []
    codes: Dict[str, int] = {}
    failures: List[Dict[str, Any]] = []  # first failed responses, so an error is diagnosable afterwards
    lock = threading.Lock()
    stop = time.perf_counter() + duration_s

    def user(i: int):
        n = 0
        with httpx.Client(base_url=BASE, headers=hdr, timeout=30) as client:
            while time.perf_counter() < stop:
                n += 1
                payload = body(i, n) if callable(body) else body
                t = time.perf_counter()
                detail = ""
                try:
                    r = client.request(method, path, json=payload)
                    code = str(r.status_code)
                    if not r.is_success:
                        detail = r.text[:200]
                except httpx.HTTPError as exc:
                    code = type(exc).__name__
                ms = (time.perf_counter() - t) * 1000
                if not code.startswith("2") and len(failures) < 20:
                    failures.append({"at": now(), "code": code, "ms": round(ms), "body": detail})
                with lock:
                    lat.append(ms)
                    codes[code] = codes.get(code, 0) + 1

    gen = psutil.Process()
    gen.cpu_percent(None)
    threads = [threading.Thread(target=user, args=(i,)) for i in range(concurrency)]
    t0 = time.perf_counter()
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    wall = time.perf_counter() - t0
    total = len(lat)
    ok = sum(v for k, v in codes.items() if k.startswith("2"))
    return {"requests": total, "duration_s": round(wall, 2), "throughput_rps": round(total / wall, 1),
            "p50_ms": pct(lat, 50), "p95_ms": pct(lat, 95), "p99_ms": pct(lat, 99), "max_ms": round(max(lat), 1),
            "status_codes": codes, "error_rate_pct": round((total - ok) / max(1, total) * 100, 3),
            "failure_samples": failures,
            "generator": f"{concurrency} threads x sync httpx keep-alive client, same host",
            "generator_cpu_pct": round(gen.cpu_percent(None), 1)}


def judge(res: Dict[str, Any], t: Dict[str, Any]) -> Dict[str, Any]:
    fails = []
    if "p95_ms_max" in t and res["p95_ms"] > t["p95_ms_max"]:
        fails.append(f"p95 {res['p95_ms']} > {t['p95_ms_max']}")
    if "p99_ms_max" in t and res["p99_ms"] > t["p99_ms_max"]:
        fails.append(f"p99 {res['p99_ms']} > {t['p99_ms_max']}")
    if "error_rate_pct_max" in t and res["error_rate_pct"] > t["error_rate_pct_max"]:
        fails.append(f"errors {res['error_rate_pct']}% > {t['error_rate_pct_max']}%")
    if "throughput_rps_min" in t and res["throughput_rps"] < t["throughput_rps_min"]:
        fails.append(f"throughput {res['throughput_rps']} < {t['throughput_rps_min']}")
    return {**res, "threshold": t, "verdict": "PASS" if not fails else "FAIL", "failed_thresholds": fails}


def run_load() -> Dict[str, Any]:
    t = THR["http_load"]
    ev: Dict[str, Any] = {"track": "http_load", "started_at": now(), "free_ram_mb_start": free_ram_mb()}
    seed()
    srv = start_server()
    try:
        hdr = {"Authorization": f"Bearer {token()}"}
        cold = []
        with httpx.Client(base_url=BASE, headers=hdr, timeout=30) as c:
            for _ in range(50):
                s = time.perf_counter()
                r = c.get("/api/v1/crm/accounts")
                cold.append((time.perf_counter() - s) * 1000)
                assert r.status_code == 200, r.text[:200]
        ev["cold_first_50_reads"] = {"first_ms": round(cold[0], 1), "p50_ms": pct(cold, 50), "p95_ms": pct(cold, 95)}
        ev["read"] = judge(closed_loop("GET", "/api/v1/crm/accounts", t["read"]["concurrency"],
                                       t["read"]["duration_s"], hdr), t["read"])
        ev["write"] = judge(closed_loop(
            "POST", "/api/v1/crm/accounts", t["write"]["concurrency"], t["write"]["duration_s"], hdr,
            body=lambda i, n: {"name": f"Load account {i}-{n}", "industry": "c14-load"}), t["write"])
        ev["liveness"] = judge(closed_loop("GET", "/health", t["liveness"]["concurrency"],
                                           t["liveness"]["duration_s"], {}), t["liveness"])
        ev["backend_rss_mb_end"] = round(srv.ps.memory_info().rss / 2**20, 1)
    finally:
        srv.stop()
        ev["cleanup_leftover_rows"] = cleanup()
    ev["verdict"] = "PASS" if all(ev[k]["verdict"] == "PASS" for k in ("read", "write", "liveness")) else "FAIL"
    ev["free_ram_mb_end"] = free_ram_mb()
    return ev


# ----------------------------------------------------------------------------------------------- LLM
def run_llm() -> Dict[str, Any]:
    from src.ai.config import ai_config
    t = THR["llm_single_concurrency"]
    url = ai_config.ollama_base_url.rstrip("/") + "/api/generate"
    prompts = ["Résume en trois phrases les avantages d'un devis rapide pour un client B2B.",
               "Explain in three sentences why delivery dates must come from the inventory system.",
               "Rédige une relance polie pour un client qui n'a pas répondu à un devis.",
               "List three questions to qualify a wholesale lead.",
               "Donne deux arguments pour répondre à l'objection « c'est trop cher »."]
    ev: Dict[str, Any] = {"track": "llm_single_concurrency", "model": t["model"], "started_at": now(),
                          "free_ram_mb_start": free_ram_mb(), "runs": []}

    def gen(prompt: str) -> Dict[str, Any]:
        t0 = time.perf_counter()
        ttft = None
        final = {}
        with httpx.stream("POST", url, timeout=300, json={
                "model": t["model"], "prompt": prompt, "stream": True, "think": False,
                "options": {"num_predict": t["max_tokens"], "temperature": 0.2}}) as r:
            r.raise_for_status()
            for line in r.iter_lines():
                if not line:
                    continue
                d = json.loads(line)
                if ttft is None and d.get("response"):
                    ttft = (time.perf_counter() - t0) * 1000
                if d.get("done"):
                    final = d
        toks = final.get("eval_count", 0)
        tps = toks / (final.get("eval_duration", 1) / 1e9) if final.get("eval_duration") else 0.0
        return {"ttft_ms": round(ttft or -1, 1), "tokens": toks, "tokens_per_s": round(tps, 1),
                "load_ms": round(final.get("load_duration", 0) / 1e6, 1),
                "wall_ms": round((time.perf_counter() - t0) * 1000, 1)}

    ev["cold"] = gen("Bonjour.")
    for p in prompts:
        ev["runs"].append(gen(p))
    try:
        ev["ollama_ps"] = [{"name": m.get("name"), "size_vram_mb": round(m.get("size_vram", 0) / 2**20)}
                           for m in httpx.get(url.replace("/api/generate", "/api/ps"), timeout=5).json().get("models", [])]
    except Exception:  # noqa: BLE001
        ev["ollama_ps"] = "unavailable"
    # restore the idle VRAM state (no model resident) the session started with
    httpx.post(url, timeout=60, json={"model": t["model"], "keep_alive": 0})
    ttfts = [r["ttft_ms"] for r in ev["runs"]]
    tps = [r["tokens_per_s"] for r in ev["runs"]]
    ev["warm_ttft_ms_p50"] = pct(ttfts, 50)
    ev["tokens_per_s_mean"] = round(statistics.mean(tps), 1)
    fails = []
    if ev["warm_ttft_ms_p50"] > t["warm_ttft_ms_p50_max"]:
        fails.append(f"TTFT p50 {ev['warm_ttft_ms_p50']} > {t['warm_ttft_ms_p50_max']}")
    if ev["tokens_per_s_mean"] < t["tokens_per_second_mean_min"]:
        fails.append(f"tok/s {ev['tokens_per_s_mean']} < {t['tokens_per_second_mean_min']}")
    ev.update({"threshold": t, "failed_thresholds": fails, "verdict": "PASS" if not fails else "FAIL",
               "free_ram_mb_end": free_ram_mb()})
    return ev


# ----------------------------------------------------------------------------------------------- voice
async def _voice_async() -> Dict[str, Any]:
    from src.backend.voice.audiosocket_bridge import (KIND_AUDIO_8K, KIND_HANGUP, KIND_UUID, AudioSocketServer,
                                                      encode_frame, read_frame)
    t = THR["voice_concurrency"]
    REPLY = 2222

    def const(v, d=0.3):
        n = int(8000 * d)
        return struct.pack(f"<{n}h", *([v] * n))

    def tone(d):
        n = int(8000 * d)
        return struct.pack(f"<{n}h", *[int(6000 * math.sin(2 * math.pi * 500 * i / 8000)) for i in range(n)])

    async def handler(call_uuid, tenant_id, pcm):
        await asyncio.sleep(0.05)
        return const(REPLY), 8000

    server = AudioSocketServer(host="127.0.0.1", port=0, default_tenant_id="tenant-c14-voice", turn_handler=handler,
                               silence_frames_to_commit=3, energy_threshold=300,
                               timeout_prompt=lambda lang: (const(1234, 0.1), 8000))
    host, port = await server.start()
    results = []

    async def call(idx: int):
        r = {"call": idx, "turns": [], "max_gap_s": 0.0, "ok": True}
        try:
            reader, writer = await asyncio.open_connection(host, port)
            writer.write(encode_frame(KIND_UUID, uuid.uuid4().bytes))
            last = time.perf_counter()
            for _ in range(t["turns_per_call"]):
                for _ in range(3):
                    writer.write(encode_frame(KIND_AUDIO_8K, tone(0.02)))
                for _ in range(4):
                    writer.write(encode_frame(KIND_AUDIO_8K, b"\x00" * 320))
                await writer.drain()
                t0 = time.perf_counter()
                got = False
                while time.perf_counter() - t0 < 10:
                    kind, payload = await asyncio.wait_for(read_frame(reader), timeout=3)
                    n = time.perf_counter()
                    r["max_gap_s"] = max(r["max_gap_s"], n - last)
                    last = n
                    if kind == KIND_AUDIO_8K and payload and struct.unpack_from("<h", payload)[0] == REPLY:
                        got = True
                        break
                r["turns"].append(round((time.perf_counter() - t0) * 1000, 1) if got else None)
                if not got:
                    r["ok"] = False
                # drain the rest of the reply audio
                end = time.perf_counter() + 0.5
                while time.perf_counter() < end:
                    try:
                        await asyncio.wait_for(read_frame(reader), timeout=0.6)
                        n = time.perf_counter()
                        r["max_gap_s"] = max(r["max_gap_s"], n - last)
                        last = n
                    except asyncio.TimeoutError:
                        break
            writer.write(encode_frame(KIND_HANGUP, b""))
            await writer.drain()
            writer.close()
        except Exception as exc:  # noqa: BLE001
            r["ok"], r["error"] = False, type(exc).__name__
        r["max_gap_s"] = round(r["max_gap_s"], 3)
        results.append(r)

    t0 = time.perf_counter()
    try:
        await asyncio.gather(*(call(i) for i in range(t["concurrent_calls"])))
    finally:
        await server.stop()
    lat = [x for r in results for x in r["turns"] if x is not None]
    failed = sum(not r["ok"] for r in results)
    gap = max(r["max_gap_s"] for r in results)
    fails = []
    if pct(lat, 95) > t["turn_reply_latency_ms_p95_max"]:
        fails.append(f"turn p95 {pct(lat, 95)} > {t['turn_reply_latency_ms_p95_max']}")
    if gap > t["keepalive_max_gap_s_max"]:
        fails.append(f"max frame gap {gap}s > {t['keepalive_max_gap_s_max']}s")
    if failed > t["failed_calls_max"]:
        fails.append(f"failed calls {failed}")
    return {"track": "voice_concurrency", "concurrent_calls": t["concurrent_calls"],
            "turns": len(lat), "turn_reply_ms_p50": pct(lat, 50), "turn_reply_ms_p95": pct(lat, 95),
            "max_frame_gap_s": gap, "failed_calls": failed, "wall_s": round(time.perf_counter() - t0, 2),
            "scope": t["workload"], "threshold": t, "failed_thresholds": fails,
            "verdict": "PASS" if not fails else "FAIL"}


# ----------------------------------------------------------------------------------------------- soak
def sample(srv: Proc, wrk: Proc, t0: float) -> Dict[str, Any]:
    s: Dict[str, Any] = {"t_s": round(time.time() - t0), "free_ram_mb": free_ram_mb()}
    for name, p in (("backend", srv.ps), ("worker", wrk.ps)):
        mi = p.memory_info()
        s[f"{name}_rss_mb"] = round(mi.rss / 2**20, 1)
        s[f"{name}_handles"] = p.num_handles() if hasattr(p, "num_handles") else p.num_fds()
        s[f"{name}_sockets"] = len(p.net_connections(kind="tcp"))
    with psycopg.connect(ADMIN_DSN) as c:
        rows = c.execute("SELECT state, count(*) FROM pg_stat_activity WHERE usename='sales_app_user' GROUP BY 1").fetchall()
        s["pg_app_connections"] = {str(k): v for k, v in rows}
        s["pg_app_connections_total"] = sum(v for _, v in rows)
        b = c.execute("SELECT count(*) FILTER (WHERE status IN ('PENDING','FAILED')), "
                      "coalesce(extract(epoch FROM now() - min(created_at) FILTER (WHERE status IN ('PENDING','FAILED'))),0), "
                      "count(*) FILTER (WHERE status='PROCESSING' AND claim_expires_at < now()), "
                      "count(*) FILTER (WHERE status='DEAD_LETTER'), count(*) "
                      "FROM outbox_events WHERE tenant_id=%s", (TENANT,)).fetchone()
        s.update({"outbox_backlog": b[0], "outbox_oldest_pending_s": round(float(b[1]), 1), "stuck_leases": b[2],
                  "dead_letters": b[3], "outbox_total": b[4]})
        s["notifications_by_status"] = dict(c.execute(
            "SELECT status, count(*) FROM notification_logs WHERE tenant_id=%s GROUP BY 1", (TENANT,)).fetchall())
    try:
        out = subprocess.run(["docker", "stats", "ollama", "--no-stream", "--format", "{{.MemUsage}}"],
                             capture_output=True, text=True, timeout=20).stdout.strip()
        s["ollama_mem"] = out
        s["ollama_up"] = httpx.get("http://127.0.0.1:11434/api/tags", timeout=3).status_code == 200
    except Exception as exc:  # noqa: BLE001
        s["ollama_mem"], s["ollama_up"] = None, False
    try:
        s["ready"] = httpx.get(f"{BASE}/ready", timeout=5).status_code
    except httpx.HTTPError:
        s["ready"] = None
    return s


def paced_mix(hdr, duration_s: float, rps: float, stats: Dict[str, Any]):
    """Open-loop paced traffic (requests start on schedule whatever the latency) on a pool of sync clients."""
    import threading
    from concurrent.futures import ThreadPoolExecutor
    local = threading.local()
    lock = threading.Lock()

    def client() -> httpx.Client:
        if not hasattr(local, "c"):
            local.c = httpx.Client(base_url=BASE, headers=hdr, timeout=30)
        return local.c

    def one(i: int):
        k = i % 10
        t = time.perf_counter()
        detail = ""
        try:
            if k < 7:
                r = client().get("/api/v1/crm/accounts", params={"limit": 25})
            elif k < 9:
                r = client().post("/api/v1/crm/accounts", json={"name": f"Soak {i}"})
            else:
                r = client().post("/api/v1/notifications/send", json={
                    "recipient_identifier": f"soak{i % 50}@soak-c14.test", "channel_type": "EMAIL",
                    "message_class": "TRANSACTIONAL", "subject": "C14 soak", "content": f"Message {i}"})
            code = str(r.status_code)
            if not r.is_success:
                detail = r.text[:200]
        except httpx.HTTPError as exc:
            code = type(exc).__name__
        with lock:
            if not code.startswith("2") and len(stats["failures"]) < 20:
                stats["failures"].append({"at": now(), "code": code, "request_kind": k, "body": detail,
                                          "ms": round((time.perf_counter() - t) * 1000)})
            stats["lat"].append((time.perf_counter() - t) * 1000)
            stats["codes"][code] = stats["codes"].get(code, 0) + 1

    with ThreadPoolExecutor(max_workers=32) as pool:
        t0 = time.perf_counter()
        i = 0
        while time.perf_counter() - t0 < duration_s:
            delay = t0 + i / rps - time.perf_counter()
            if delay > 0:
                time.sleep(delay)
            pool.submit(one, i)
            i += 1


def run_soak(minutes: float) -> Dict[str, Any]:
    t = THR["soak"]
    ev: Dict[str, Any] = {"track": "soak", "started_at": now(), "minutes": minutes, "workload": t["workload"],
                          "free_ram_mb_start": free_ram_mb(), "samples": []}
    seed()
    srv = start_server()
    wrk = Proc(["-m", "src.backend.worker", "--poll", "2"], "worker")
    stats = {"lat": [], "codes": {}, "failures": []}
    t0 = time.time()
    try:
        hdr = {"Authorization": f"Bearer {token()}"}
        import threading
        th = threading.Thread(target=paced_mix, args=(hdr, minutes * 60, 15.0, stats), daemon=True)
        th.start()
        interval = t["sample_interval_s"]
        while th.is_alive():
            ev["samples"].append(sample(srv, wrk, t0))
            print(json.dumps({k: ev["samples"][-1][k] for k in ("t_s", "backend_rss_mb", "backend_handles",
                                                                 "pg_app_connections_total", "outbox_backlog",
                                                                 "stuck_leases", "free_ram_mb")}), flush=True)
            th.join(interval)
        # let the worker drain, then a final sample
        for _ in range(30):
            if sample(srv, wrk, t0)["outbox_backlog"] == 0:
                break
            time.sleep(2)
        ev["samples"].append(sample(srv, wrk, t0))
        ev["worker_alive_at_end"] = wrk.p.poll() is None
        ev["backend_alive_at_end"] = srv.p.poll() is None
    finally:
        wrk.stop()
        srv.stop()
        ev["cleanup_leftover_rows"] = cleanup()
    S = ev["samples"]
    lat = stats["lat"]
    total = len(lat)
    ok = sum(v for k, v in stats["codes"].items() if k.startswith("2"))
    base = statistics.median([s["backend_rss_mb"] for s in S[2:7]]) if len(S) >= 7 else S[0]["backend_rss_mb"]
    tail = statistics.median([s["backend_rss_mb"] for s in S[-5:]])
    hbase = statistics.median([s["backend_handles"] for s in S[2:7]]) if len(S) >= 7 else S[0]["backend_handles"]
    htail = statistics.median([s["backend_handles"] for s in S[-5:]])
    ev["traffic"] = {"requests": total, "status_codes": stats["codes"], "failure_samples": stats["failures"], "p50_ms": pct(lat, 50), "p95_ms": pct(lat, 95),
                     "p99_ms": pct(lat, 99), "error_rate_pct": round((total - ok) / max(1, total) * 100, 3)}
    ev["derived"] = {
        "backend_rss_growth_mb": round(tail - base, 1),
        "backend_handle_growth": round(htail - hbase),
        "pg_connections_max": max(s["pg_app_connections_total"] for s in S),
        "outbox_backlog_max": max(s["outbox_backlog"] for s in S),
        "outbox_oldest_pending_s_max": max(s["outbox_oldest_pending_s"] for s in S),
        "stuck_leases_max": max(s["stuck_leases"] for s in S),
        "outbox_final": {k: S[-1][k] for k in ("outbox_backlog", "dead_letters", "outbox_total")},
        "notifications_final": S[-1]["notifications_by_status"],
    }
    d = ev["derived"]
    checks = {
        "error_rate": ev["traffic"]["error_rate_pct"] <= t["error_rate_pct_max"],
        "rss_growth": d["backend_rss_growth_mb"] <= t["backend_rss_growth_mb_max"],
        "handle_growth": d["backend_handle_growth"] <= t["handle_growth_max"],
        "pg_connections": d["pg_connections_max"] <= t["pg_connections_max"],
        "outbox_backlog": d["outbox_backlog_max"] <= t["outbox_backlog_max"],
        "outbox_lag": d["outbox_oldest_pending_s_max"] <= t["outbox_oldest_pending_s_max"],
        "stuck_leases": d["stuck_leases_max"] <= t["stuck_leases_max"],
        "processes_alive": ev["worker_alive_at_end"] and ev["backend_alive_at_end"],
    }
    ev.update({"threshold": t, "checks": checks, "free_ram_mb_end": free_ram_mb(),
               "verdict": "PASS" if all(checks.values()) else "FAIL"})
    if minutes < t["duration_min"]:
        ev["verdict"] = f"PARTIAL (shortened run: {minutes} of {t['duration_min']} min)"
    return ev


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("track", choices=["load", "llm", "voice", "soak"])
    ap.add_argument("--minutes", type=float, default=THR["soak"]["duration_min"])
    a = ap.parse_args()
    if a.track == "load":
        ev = run_load()
    elif a.track == "llm":
        ev = run_llm()
    elif a.track == "voice":
        ev = asyncio.run(_voice_async(), loop_factory=asyncio.SelectorEventLoop)
    else:
        ev = run_soak(a.minutes)
    ev["commit_base"] = subprocess.check_output(["git", "rev-parse", "--short", "HEAD"], text=True, cwd=ROOT).strip()
    ev["finished_at"] = now()
    out = EVD / f"{a.track}.json"
    out.write_text(json.dumps(ev, indent=2, default=str), encoding="utf-8")
    summary = {k: v for k, v in ev.items() if k not in ("samples", "runs", "threshold")}
    print(json.dumps(summary, indent=1, default=str)[:4000])
    return 0 if str(ev.get("verdict", "")).startswith("PASS") else 1


if __name__ == "__main__":
    sys.exit(main())
