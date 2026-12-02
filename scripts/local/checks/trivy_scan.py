"""
Stages 18-19 with the pinned local Trivy image (no GitHub runner):
  scan  - container vulnerability scan; FAIL on fixable HIGH/CRITICAL (same gate as the
          former hosted CI job); full JSON report kept as evidence;
  sbom  - SPDX JSON software bill of materials of the release image.
The vulnerability database is cached in the named volume selia-trivy-cache.
"""
import argparse
import json
import subprocess
from pathlib import Path

from common import BLOCKED, FAIL, PASS, out

IMAGE = "aquasec/trivy:0.76.2"


def trivy(args, out_dir: Path, timeout):
    cmd = ["docker", "run", "--rm", "-v", "//var/run/docker.sock:/var/run/docker.sock",
           "-v", "selia-trivy-cache:/root/.cache/", "-v", f"{out_dir}:/out", IMAGE, *args]
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=["scan", "sbom"])
    ap.add_argument("--image", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    out_dir = Path(a.out).resolve()
    if subprocess.run(["docker", "image", "inspect", IMAGE], capture_output=True, timeout=30).returncode != 0:
        out(f"BLOCKED: {IMAGE} not present locally")
        return BLOCKED
    if a.mode == "sbom":
        r = trivy(["image", "--quiet", "--format", "spdx-json", "--output", "/out/sbom.spdx.json", a.image], out_dir, 850)
        if r.returncode != 0:
            out((r.stdout + r.stderr)[-2000:])
            return FAIL
        sbom = json.loads((out_dir / "sbom.spdx.json").read_text(encoding="utf-8"))
        out(f"SBOM PASS: {len(sbom.get('packages', []))} packages, SPDX {sbom.get('spdxVersion')} -> sbom.spdx.json")
        return PASS
    r = trivy(["image", "--quiet", "--severity", "HIGH,CRITICAL", "--ignore-unfixed", "--exit-code", "1",
               "--format", "json", "--output", "/out/trivy.json", a.image], out_dir, 1750)
    report = out_dir / "trivy.json"
    vulns = []
    if report.exists():
        data = json.loads(report.read_text(encoding="utf-8"))
        for res in data.get("Results", []):
            for v in res.get("Vulnerabilities") or []:
                vulns.append((v["Severity"], v["VulnerabilityID"], v["PkgName"], v.get("InstalledVersion"), v.get("FixedVersion")))
    for v in vulns[:60]:
        out("  " + " ".join(str(x) for x in v))
    if r.returncode == 0:
        out(f"Trivy PASS: no fixable HIGH/CRITICAL vulnerabilities in {a.image}")
        return PASS
    if vulns:
        out(f"FAIL: {len(vulns)} fixable HIGH/CRITICAL vulnerabilities")
        return FAIL
    out((r.stdout + r.stderr)[-2000:])
    out(f"FAIL: trivy exited {r.returncode}")
    return FAIL


if __name__ == "__main__":
    raise SystemExit(main())
