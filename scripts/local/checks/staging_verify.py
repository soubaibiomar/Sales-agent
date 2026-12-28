"""
Stage 20: local deployment verification of the release candidate, and the post-deployment
smoke test of local production (scripts/local/verify-production.ps1).

Pipeline mode (--image): deploys the image to an EPHEMERAL staging stack (project
selia-staging: own network/containers, tmpfs data, throwaway secrets generated in a temp
directory outside the repository and deleted afterwards, proxy on 127.0.0.1:18443), runs
the smoke checks, then stops it. Nothing persistent is created or deleted.

Verify mode (--verify-running): the same smoke checks against an already running stack.

Smoke checks (through the TLS reverse proxy, as a browser would):
  * migrations completed (the migrate container exited 0) and the API container is healthy;
  * /health 200; /ready 200 with database UP, RLS enforced (app role, not superuser) and
    the shared local Ollama UP;
  * the Selia login page is served with the strict CSP and HSTS headers;
  * an authenticated API refuses anonymous calls (401); /metrics and /api/docs are not
    reachable through the proxy (404);
  * PostgreSQL, Redis, MinIO and the API publish no host ports;
  * inside the API container, offline: Piper synthesises French speech and faster-whisper
    transcribes it from the read-only model mounts (HF_HUB_OFFLINE).
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

from common import BLOCKED, FAIL, PASS, ROOT, generate_stack_env, out, sync_models_volume, write_json

FILES = ["-f", "infra/docker-compose.yml", "-f", "infra/docker-compose.stack.yml"]


def sh(cmd, timeout=120):
    r = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, timeout=timeout)
    return r.returncode, (r.stdout or "") + (r.stderr or "")


def smoke(project: str, base_url: str, image: str = None) -> list:
    import httpx
    checks = []

    def check(name, ok, detail=""):
        checks.append({"check": name, "ok": bool(ok), "detail": detail})
        out(f"  [{'OK ' if ok else 'BAD'}] {name} {detail}")

    _, ps = sh(["docker", "ps", "-a", "--filter", f"label=com.docker.compose.project={project}",
                "--format", "{{.Names}}|{{.Status}}|{{.Ports}}"])
    rows = [l.split("|") for l in ps.splitlines() if l.strip()]
    migrate = [r for r in rows if "migrate" in r[0]]
    check("migrations completed (migrate exited 0)", migrate and "Exited (0)" in migrate[0][1],
          migrate[0][1] if migrate else "no migrate container")
    api = [r for r in rows if r[0].endswith("-api")]
    check("API container healthy", api and "(healthy)" in api[0][1], api[0][1] if api else "missing")
    for svc in ("postgres", "redis", "minio", "-api"):
        row = [r for r in rows if svc in r[0]]
        published = row and "->" in row[0][2]
        check(f"{svc.strip('-')} publishes no host port", row and not published, row[0][2] if row else "missing")
    proxy = [r for r in rows if "proxy" in r[0]]
    check("proxy bound to 127.0.0.1 only", proxy and "0.0.0.0" not in proxy[0][2] and "127.0.0.1" in proxy[0][2],
          proxy[0][2] if proxy else "missing")

    # Caddy's local CA: TLS is verified against it instead of being disabled.
    ca_path = None
    try:
        name = proxy[0][0] if proxy else None
        tmp = tempfile.mkdtemp(prefix="selia-ca-")
        ca_path = os.path.join(tmp, "root.crt")
        # `docker exec cat`, not `docker cp`: the staging proxy keeps /data on tmpfs.
        code, pem = sh(["docker", "exec", name, "cat", "/data/caddy/pki/authorities/local/root.crt"])
        if code != 0 or "BEGIN CERTIFICATE" not in pem:
            ca_path = None
        else:
            with open(ca_path, "w", encoding="ascii") as fh:
                fh.write(pem[pem.index("-----BEGIN"):])
    except Exception:  # noqa: BLE001
        ca_path = None
    check("TLS certificate verifiable against the stack's local CA", ca_path is not None)
    with httpx.Client(base_url=base_url, verify=ca_path or False, timeout=15) as c:
        # The proxy's active health check (/ready every 15 s) may still mark the API down
        # right after "healthy": wait for it, with a deadline, before judging anything.
        deadline, r = time.monotonic() + 90, None
        while time.monotonic() < deadline:
            try:
                r = c.get("/health")
                if r.status_code == 200:
                    break
            except httpx.HTTPError:
                pass
            time.sleep(3)
        check("proxy routes to the API within 90 s", r is not None and r.status_code == 200)
        r = c.get("/health")
        check("/health 200", r.status_code == 200, str(r.status_code))
        r = c.get("/ready")
        body = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
        deps = body.get("dependencies", {})
        check("/ready 200", r.status_code == 200, body.get("status", ""))
        check("database UP with RLS enforced (least-privileged role)",
              deps.get("database", {}).get("status") == "UP" and deps.get("database", {}).get("rls_enforced") is True,
              json.dumps(deps.get("database", {})))
        check("shared local Ollama reachable from the stack", deps.get("ollama", {}).get("status") == "UP",
              json.dumps(deps.get("ollama", {})))
        r = c.get("/app/login.html")
        csp = r.headers.get("content-security-policy", "")
        check("Selia login page served", r.status_code == 200 and "Selia" in r.text, str(r.status_code))
        check("strict CSP header (no unsafe-inline scripts)", "script-src" in csp and "'unsafe-inline'" not in
              csp.split("script-src", 1)[1].split(";", 1)[0], csp[:120])
        check("HSTS header", "max-age" in r.headers.get("strict-transport-security", ""))
        r = c.get("/api/v1/users/me")
        check("authenticated API refuses anonymous calls", r.status_code == 401, str(r.status_code))
        for path in ("/metrics", "/api/docs"):
            r = c.get(path)
            check(f"{path} not exposed through the proxy", r.status_code == 404, str(r.status_code))
    api_name = api[0][0] if api else None
    if api_name:
        code, txt = sh(["docker", "exec", api_name, "python", "-c",
                        "from src.backend.voice.speech_engines import TextToSpeechEngine as T, SpeechToTextEngine as S;"
                        "pcm, rate, v = T.synthesize('Bonjour, ma commande est en retard.', 'fr-FR');"
                        "t = S.transcribe(pcm, rate, hint_language='fr-FR'); print(v, '|', t.text)"], timeout=300)
        check("in-container Piper TTS + faster-whisper ASR (offline, read-only models)",
              code == 0 and "commande" in txt.lower(), txt.strip().splitlines()[-1][:160] if txt.strip() else "")
    # Functional + recovery checks seed data and pause the database: ONLY ever on the
    # ephemeral staging project, never on a running production stack (--verify-running).
    if project == "selia-staging" and api_name and image:
        import staging_functional
        try:
            staging_functional.run(check, base_url, ca_path, api_name, image)
        except Exception as exc:  # noqa: BLE001
            check("staging functional checks completed", False, f"{type(exc).__name__}: {exc}"[:200])
    if ca_path:
        shutil.rmtree(os.path.dirname(ca_path), ignore_errors=True)
    return checks


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--image")
    ap.add_argument("--report")
    ap.add_argument("--verify-running", action="store_true")
    ap.add_argument("--project", default="selia-staging")
    ap.add_argument("--base-url", default="https://localhost:18443")
    a = ap.parse_args()
    if a.verify_running:
        checks = smoke(a.project, a.base_url)
        write_json(a.report, {"project": a.project, "checks": checks})
        return PASS if checks and all(c["ok"] for c in checks) else FAIL

    if not a.image or sh(["docker", "image", "inspect", a.image])[0] != 0:
        out(f"BLOCKED: image {a.image} not built")
        return BLOCKED
    tmp = tempfile.mkdtemp(prefix="selia-staging-")
    env_path = os.path.join(tmp, "staging.env")
    values = generate_stack_env(ROOT / "infra" / "selia-prod.env.example")
    values.update({"COMPOSE_PROJECT_NAME": "selia-staging", "ENVIRONMENT": "production", "SITE_ADDRESS": "localhost"})
    with open(env_path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(f"{k}={v}" for k, v in values.items()) + "\n")
    # Speech-model volume logic first, on a disposable volume (corruption, interruption,
    # missing sources, in-use refusal, read-only), then the staging volume itself.
    report_dir = os.path.dirname(a.report) if a.report else tmp
    st = subprocess.run([sys.executable, str(ROOT / "scripts/local/checks/model_volume_selftest.py"), "--image", a.image,
                         "--report", os.path.join(report_dir, "model_volume_selftest.json")],
                        capture_output=True, text=True, timeout=1800)
    out(st.stdout.rstrip())
    if st.returncode != 0:
        out("FAIL: speech-model volume self-test")
        shutil.rmtree(tmp, ignore_errors=True)
        return FAIL
    ok_models, detail = sync_models_volume("selia-staging-models", a.image, values)
    out(("  speech models: " if ok_models else "FAIL: speech models: ") + detail)
    if ok_models and a.report:  # the release evidence carries the exact model manifest deployed
        shutil.copyfile(ROOT / "infra/models/speech-models.manifest.json",
                        os.path.join(report_dir, "speech-models.manifest.json"))
    if not ok_models:
        shutil.rmtree(tmp, ignore_errors=True)
        return FAIL
    files = FILES + ["-f", "infra/docker-compose.staging.yml", "--env-file", env_path]
    env = {**os.environ, "APP_IMAGE": a.image}
    base = ["docker", "compose", "-p", "selia-staging", *files]
    checks = []
    try:
        out(f"Deploying {a.image} to ephemeral staging (project selia-staging, tmpfs data)")
        r = subprocess.run([*base, "up", "-d", "--no-build", "--wait", "--wait-timeout", "300"], cwd=ROOT, env=env, timeout=420)
        if r.returncode != 0:
            out(f"FAIL: staging stack did not become healthy (exit {r.returncode})")
            logs = subprocess.run([*base, "logs", "--tail", "40", "sales-ai-api", "sales-ai-migrate"], cwd=ROOT, env=env,
                                  capture_output=True, text=True, timeout=60)
            out((logs.stdout + logs.stderr)[-4000:])
            checks.append({"check": "stack healthy", "ok": False})
        else:
            time.sleep(3)
            checks = smoke("selia-staging", "https://localhost:18443", a.image)
    finally:
        subprocess.run(["docker", "unpause", "selia-staging-postgres"], capture_output=True, timeout=60)
        down = subprocess.run([*base, "down", "--remove-orphans", "--timeout", "20"], cwd=ROOT, env=env,
                              capture_output=True, timeout=240)
        # A stalled Docker daemon can make `down` fail: remove the ephemeral stack by label so
        # no staging container (tmpfs data, throwaway secrets) outlives the run.
        left = subprocess.run(["docker", "ps", "-aq", "--filter", "label=com.docker.compose.project=selia-staging"],
                              capture_output=True, text=True, timeout=60).stdout.split()
        if down.returncode != 0 or left:
            if left:
                subprocess.run(["docker", "rm", "-f", *left], capture_output=True, timeout=120)
            subprocess.run(["docker", "network", "rm", "selia_staging_internal"], capture_output=True, timeout=60)
            out(f"  teardown: compose down exit {down.returncode}; removed {len(left)} leftover container(s) by label")
        shutil.rmtree(tmp, ignore_errors=True)   # throwaway secrets never persist
    write_json(a.report, {"image": a.image, "checks": checks})
    ok = checks and all(c["ok"] for c in checks)
    out("Staging deployment verification " + ("PASS" if ok else "FAIL"))
    return PASS if ok else FAIL


if __name__ == "__main__":
    raise SystemExit(main())
