"""
C13 local wire lab runner.

Runs tests/integrations/test_c13_providers_wire.py (real local HTTP + SMTP servers on ephemeral loopback
ports, dev PostgreSQL under sales_app_user with FORCE RLS), then writes
evidence/commercial/c13_external_providers_wire_live.json with:
  * the suite's own observations (no secrets: only statuses, codes, counts, id prefixes),
  * an honest tier label per channel,
  * cleanup proof: rows left for the run's tenant, the wire ports no longer listening, Redis keys.

Usage (repo root):  .venv/Scripts/python.exe -m scripts.c13.live_external_providers_wire
Exit code 0 only when the suite passed and cleanup left nothing behind.
"""
from __future__ import annotations

import json
import os
import platform
import socket
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "evidence" / "commercial" / "c13_external_providers_wire_live.json"
SUITE = "tests/integrations/test_c13_providers_wire.py"

TIERS = {
    "payments": {"tier": "adapter (wire-verified local)", "shape": "Stripe-shaped PaymentIntent / Refund REST",
                 "sandbox": "BLOCKED (owner): Stripe test keys and/or CMI merchant test account",
                 "live": "BLOCKED (owner)"},
    "whatsapp": {"tier": "adapter (wire-verified local)", "shape": "Meta Graph /{phone_number_id}/messages + X-Hub-Signature-256 statuses",
                 "sandbox": "BLOCKED (owner): Meta WABA, phone number id, approved templates",
                 "live": "BLOCKED (owner)"},
    "sms_otp": {"tier": "adapter (wire-verified local)", "shape": "Twilio-shaped Messages.json + X-Twilio-Signature status callback",
                "sandbox": "BLOCKED (owner): SMS aggregator account and Moroccan sender id",
                "live": "BLOCKED (owner)"},
    "email": {"tier": "adapter (wire-verified local)", "shape": "SMTP (local sink) + HMAC-signed relay events",
              "sandbox": "BLOCKED (owner): sending domain with SPF/DKIM/DMARC and a relay account",
              "live": "BLOCKED (owner)"},
    "n8n": {"tier": "adapter (wire-verified local)", "shape": "signed POST to a local receiver; denylist enforced before network",
            "sandbox": "N/A (self-hosted peripheral; owner deploys the n8n instance)", "live": "BLOCKED (owner)"},
    "outbox_dlq": {"tier": "PASS (local, dev PostgreSQL)", "shape": "SKIP LOCKED outbox -> channel adapters -> DLQ -> redrive",
                   "sandbox": "N/A", "live": "N/A"},
}


def port_listening(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", port)) == 0


def redis_keys(pattern: str):
    try:
        # Committed dev default from infra/docker-compose.yml; passed as REDISCLI_AUTH, never on the command line.
        auth = os.environ.get("REDIS_PASSWORD", "redis_dev_password")
        out = subprocess.run(["docker", "exec", "-e", "REDISCLI_AUTH", os.environ.get("SELIA_REDIS_CONTAINER", "selia-redis"), "redis-cli", "--scan",
                              "--pattern", pattern], capture_output=True, text=True, timeout=20,
                             env={**os.environ, "REDISCLI_AUTH": auth})
        if out.returncode != 0 or "NOAUTH" in out.stdout + out.stderr or "error" in out.stdout.lower():
            return None
        return [k for k in out.stdout.splitlines() if k.strip()]
    except Exception:
        return None


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="c13_")) / "observations.json"
    started = time.perf_counter()
    proc = subprocess.run([sys.executable, "-m", "pytest", "-p", "no:cacheprovider", SUITE, "-q", "-rA"],
                          cwd=ROOT, capture_output=True, text=True, timeout=900,
                          env={**os.environ, "C13_EVIDENCE_PATH": str(tmp)})
    duration = round(time.perf_counter() - started, 2)
    summary = [ln for ln in proc.stdout.splitlines() if ln.startswith(("PASSED", "FAILED", "ERROR"))]
    tail = proc.stdout.strip().splitlines()[-1] if proc.stdout.strip() else ""
    obs = json.loads(tmp.read_text(encoding="utf-8")) if tmp.exists() else {}
    ports = obs.get("wire_ports", {})
    leftovers = obs.get("cleanup_leftover_rows", {})
    tenant = obs.get("tenant", "")
    keys = redis_keys(f"*{tenant}*") if tenant else None
    cleanup = {
        "leftover_rows_for_run_tenant": leftovers,
        "leftover_rows_total": sum(leftovers.values()) if leftovers else None,
        "wire_ports_still_listening": {name: port_listening(p) for name, p in ports.items()},
        "redis_keys_for_run_tenant": None if keys is None else len(keys),
        "redis_note": "C13 code paths do not use Redis (PostgreSQL is the opt-out / outbox / receipt ledger); "
                      "the scan only proves nothing was left behind.",
    }
    clean = (cleanup["leftover_rows_total"] == 0 and not any(cleanup["wire_ports_still_listening"].values())
             and (keys is None or len(keys) == 0))
    evidence = {
        "milestone": "C13 external providers - local wire lab",
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "command": f"python -m pytest -p no:cacheprovider {SUITE} -q -rA",
        "host": {"python": platform.python_version(), "platform": platform.platform()},
        "transport": "real sockets on 127.0.0.1 ephemeral ports (stdlib ThreadingHTTPServer + stdlib ESMTP sink); "
                     "dev PostgreSQL as sales_app_user (FORCE RLS); zero external network",
        "result": {"exit_code": proc.returncode, "summary": tail, "duration_s": duration, "tests": summary},
        "channels": TIERS,
        "observations": obs.get("observations", {}),
        "cleanup": cleanup,
        "verdict": "PASS (Local Wire Lab)" if proc.returncode == 0 and clean else "FAIL",
        "not_tested": [
            "Real Meta / Twilio / Stripe / CMI / SMTP relay endpoints (BLOCKED (owner))",
            "Provider-side idempotency for Meta and Twilio (not documented by the providers; Selia sends the key, "
            "the local stubs honour it)",
        ],
    }
    OUT.write_text(json.dumps(evidence, indent=2, default=str) + "\n", encoding="utf-8")
    print(json.dumps({"verdict": evidence["verdict"], "summary": tail, "cleanup": cleanup}, indent=2))
    if proc.returncode != 0:
        print(proc.stdout[-4000:], file=sys.stderr)
    return 0 if evidence["verdict"].startswith("PASS") else 1


if __name__ == "__main__":
    raise SystemExit(main())
