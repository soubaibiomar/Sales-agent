"""
C15 live control probe: read-only checks of the running local production stack (selia-prod) and
of the release image, for controls that have no automated test. The only thing it writes is one
object in a throwaway bucket of the isolated TEST object store, deleted again at the end.

    .venv/Scripts/python.exe scripts/c15/live_control_probe.py --image selia/sales-ai-platform:<sha> --report <json>
"""
import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
import uuid
from datetime import datetime, timezone
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "local"))
from selia_local import test_env_vars  # noqa: E402

CHECKS = []


def check(control, name, ok, observed):
    CHECKS.append({"control": control, "check": name, "ok": bool(ok), "observed": str(observed)[:500]})
    print(f"  [{'OK ' if ok else 'BAD'}] {control} {name}: {str(observed)[:200]}")


def run(*cmd):
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    return r.returncode, (r.stdout + r.stderr).strip()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--image", required=True)
    ap.add_argument("--report", required=True)
    a = ap.parse_args()
    with tempfile.TemporaryDirectory(prefix="selia-ca-") as tmp:
        ca = Path(tmp) / "root.crt"
        ca.write_text(run("docker", "exec", "selia-prod-proxy", "cat", "/data/caddy/pki/authorities/local/root.crt")[1], encoding="ascii")
        with httpx.Client(base_url="https://localhost:8443", verify=str(ca), timeout=15) as c:
            pre = {"Access-Control-Request-Method": "GET", "Access-Control-Request-Headers": "authorization"}
            bad = c.options("/api/v1/users/me", headers={"Origin": "https://evil.example", **pre})
            good = c.options("/api/v1/users/me", headers={"Origin": "https://localhost", **pre})
            check("27", "foreign origin gets no CORS permission", "access-control-allow-origin" not in bad.headers,
                  f"HTTP {bad.status_code}, allow-origin={bad.headers.get('access-control-allow-origin')}")
            check("27", "own origin is allowed, not '*'", good.headers.get("access-control-allow-origin") == "https://localhost",
                  good.headers.get("access-control-allow-origin"))
            login = c.post("/api/v1/auth/login", json={"email": "nobody@example.com", "password": "wrong-password-x"})
            pages = [c.get("/app/login.html"), c.get("/health"), login]
            check("47", "no cookie is set (page, health, failed login)", not any("set-cookie" in r.headers for r in pages), [r.status_code for r in pages])
            want = ["content-security-policy", "strict-transport-security", "x-frame-options", "x-content-type-options", "referrer-policy", "permissions-policy"]
            check("46", "security headers on the login page", all(h in pages[0].headers for h in want), [h for h in want if h not in pages[0].headers] or "all present")
            err = c.get("/api/v1/does-not-exist")
            check("12", "unknown route gives no internals", err.status_code in (401, 404) and "Traceback" not in err.text, err.text[:120])
        plain = httpx.get("http://localhost:8080/app/login.html", follow_redirects=False)
        check("48", "plain HTTP redirects to HTTPS", plain.status_code in (301, 308) and plain.headers.get("location", "").startswith("https://"), plain.headers.get("location"))

    code, found = run("docker", "run", "--rm", "--network", "none", "--entrypoint", "sh", a.image, "-c",
                      "id -u; find /srv -name '*.map' -o -name '.env*' -o -name '*.pem' -o -name '*.sql.gz' | wc -l; ls /srv")
    check("36", "image runs as non-root and holds no source map, env file or key under /srv", code == 0 and found.split()[:2] == ["10001", "0"], found.replace("\n", " "))

    unlimited = []
    for name in run("docker", "ps", "--filter", "label=com.docker.compose.project=selia-prod", "--format", "{{.Names}}")[1].split():
        d = json.loads(run("docker", "inspect", name)[1])[0]["HostConfig"]
        ports = [f"{b['HostIp']}:{b['HostPort']}" for v in (d.get("PortBindings") or {}).values() for b in (v or [])]
        CHECKS.append({"control": "64", "check": f"{name}: recorded settings", "ok": None,
                       "observed": f"memory={d['Memory'] // 2**20} MB cpus={d['NanoCpus'] / 1e9} read_only={d['ReadonlyRootfs']} cap_drop={d['CapDrop']} published={ports}"})
        if not d["Memory"]:
            unlimited.append(name)
        if ports:
            check("29", f"{name} published on loopback only", all(p.startswith("127.0.0.1:") for p in ports), ports)
    check("64", "every container has a memory limit", not unlimited, f"without a limit: {unlimited or 'none'}")

    pattern = re.search(r"if \(!/(.+?)/\.test\(next\)\)", (ROOT / "src/frontend/js/pages/login.js").read_text(encoding="utf-8")).group(1)
    evil = ["https://evil.example", "//evil.example", "/\\evil.example", "javascript:alert(1)", "index.html#x//evil", "../x.html", "a.evil.example/x.html"]
    passed = [e for e in evil if re.search(pattern.replace(r"\?", r"\?"), e)]
    check("69", "redirect targets outside the app are refused", not passed and re.search(pattern, "crm.html?id=1"), f"accepted: {passed or 'none'}")

    import boto3
    e = test_env_vars()
    base = f"http://127.0.0.1:{e['SELIA_TEST_S3_PORT']}"
    s3 = boto3.client("s3", endpoint_url=base, aws_access_key_id=e["SELIA_TEST_S3_ACCESS_KEY"], aws_secret_access_key=e["SELIA_TEST_S3_SECRET_KEY"], region_name="us-east-1")
    bucket, codes = f"c15-probe-{uuid.uuid4().hex[:8]}", []
    s3.create_bucket(Bucket=bucket)
    try:
        s3.put_object(Bucket=bucket, Key="tenant-a/x.bin", Body=b"probe")
        for path in (f"/{bucket}", f"/{bucket}/tenant-a/x.bin"):
            try:
                codes.append(urllib.request.urlopen(base + path, timeout=10).status)  # noqa: S310 - fixed loopback URL
            except urllib.error.HTTPError as exc:
                codes.append(exc.code)
    finally:
        s3.delete_object(Bucket=bucket, Key="tenant-a/x.bin")
        s3.delete_bucket(Bucket=bucket)
    check("08", "anonymous list and read of a bucket are refused (TEST object store, same image as production)", codes == [403, 403], codes)

    rep = {"probe": "C15 live controls", "image": a.image, "time_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
           "ok": sum(x["ok"] is True for x in CHECKS), "not_ok": sum(x["ok"] is False for x in CHECKS), "checks": CHECKS}
    os.makedirs(os.path.dirname(a.report), exist_ok=True)
    Path(a.report).write_text(json.dumps(rep, indent=1, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    print("ok", rep["ok"], "not ok", rep["not_ok"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
