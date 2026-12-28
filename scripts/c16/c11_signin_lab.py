"""
C16 / C11: sign-in in the Windows desktop app against a throwaway PostgreSQL + Redis + API process (this checkout).

The desktop shell only accepts http://127.0.0.1:8000, so the API needs that port: if another program holds it, this
stops without touching that program. It also stops if this Windows account already holds a Selia credential, which a
sign-in would overwrite. The test account and its password are random; everything started is removed at the end.

Usage: python scripts/c16/c11_signin_lab.py <path to selia-desktop.exe>
"""
from __future__ import annotations

import os
import socket
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import live_lab as lab  # noqa: E402

PORT = 8000
CREDENTIAL = "salesai.refresh_token"


def port_in_use() -> bool:
    with socket.socket() as s:
        s.settimeout(1)
        return s.connect_ex(("127.0.0.1", PORT)) == 0


def credential_present() -> bool:
    return CREDENTIAL in lab.sh("cmdkey", "/list").stdout


def main() -> int:
    exe = Path(sys.argv[1]).resolve(strict=True)
    if port_in_use():
        print(f"BLOCKED: another program is using port {PORT}; nothing was started.")
        return 2
    if credential_present():
        print("BLOCKED: this Windows account already holds a Selia sign-in; nothing was started.")
        return 2
    lab.API, lab.BASE = PORT, f"http://127.0.0.1:{PORT}"
    email, password = f"desk-{lab.RUN}@fixture.example.com", uuid.uuid4().hex + "Aa1!"
    os.environ.update({
        "ENVIRONMENT": "development", "DATABASE_URL": f"postgresql+psycopg://sales_app_user:{lab.APP_PW}@127.0.0.1:{lab.PG}/sales_ai_db",
        "REDIS_URL": f"redis://127.0.0.1:{lab.REDIS}/0", "REDIS_PASSWORD": "", "METRICS_TOKEN": lab.TOKEN, "OLLAMA_BASE_URL": "http://127.0.0.1:9",
        "TTS_PROVIDER": "piper", "HF_HUB_OFFLINE": "1", "EMAIL_PROVIDER_MODE": "simulator", "PYTHONUNBUFFERED": "1",
        # the page the desktop window serves itself from on Windows
        "CORS_ALLOWED_ORIGINS": "http://tauri.localhost"})
    code, server = 1, None
    with tempfile.TemporaryDirectory() as tmp, open(Path(tmp) / "api.log", "w+", encoding="utf-8") as log:
        try:
            lab.start_databases()
            lab.seed()
            import psycopg

            from src.backend.core.security import SecurityService
            with psycopg.connect(host="127.0.0.1", port=lab.PG, dbname="sales_ai_db", user="postgres", password=lab.PW, autocommit=True) as c:
                c.execute("INSERT INTO users (id,tenant_id,email,hashed_password,full_name,is_active) VALUES (%s,%s,%s,%s,'Desktop lab',true)",
                          (f"desk-{lab.RUN}", lab.TA, email, SecurityService.hash_password(password)))
            server = subprocess.Popen([sys.executable, "scripts/c14/_serve.py", str(PORT)], cwd=lab.ROOT, stdout=log, stderr=subprocess.STDOUT)
            end = time.monotonic() + 120
            while True:
                try:
                    if lab.get("/health")[0] == 200:
                        break
                except OSError:
                    pass
                if server.poll() is not None or time.monotonic() > end:
                    log.seek(0)
                    raise RuntimeError("API did not start: " + log.read()[-1500:])
                time.sleep(0.5)
            code = subprocess.run(["node", "scripts/c16/c11_webview2_signin.mjs", str(exe)], cwd=lab.ROOT, timeout=300,
                                  env={**os.environ, "C11_EMAIL": email, "C11_PASSWORD": password}).returncode
            log.flush()
            log.seek(0)
            print("api errors:", [l[:300] for l in log.read().splitlines() if "ERROR" in l or "Traceback" in l][-8:])
        finally:
            if server:
                import psutil
                kids = psutil.Process(server.pid).children(recursive=True) if server.poll() is None else []
                server.terminate()
                for k in kids:  # on Windows the venv python is a launcher: end the real interpreter too
                    k.terminate()
                server.wait(15)
            ids = lab.sh("docker", "ps", "-aq", "--filter", f"label={lab.LABEL}", check=False).stdout.split()
            if ids:
                lab.sh("docker", "rm", "-fv", *ids, check=False)
            if credential_present():  # only this run can have written it: there was none at the start
                lab.sh("cmdkey", f"/delete:{CREDENTIAL}.ma.selia.commercial", check=False)
            print("credential left:", credential_present(), "| containers left:",
                  len(lab.sh("docker", "ps", "-aq", "--filter", f"label={lab.LABEL}", check=False).stdout.split()))
    return code


if __name__ == "__main__":
    sys.exit(main())
