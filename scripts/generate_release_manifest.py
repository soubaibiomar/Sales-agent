"""
Release manifest for an ACCEPTED local pipeline run, with a local lab signature.

    .venv/Scripts/python.exe scripts/generate_release_manifest.py --run <run id> --key <private key outside the repo>
    .venv/Scripts/python.exe scripts/generate_release_manifest.py --verify

Every number is read from the run's own evidence; nothing has a default value (the November 19
version filled missing results with constants such as 381/381 tests and 82/82 controls).

The signature is "local-lab-openssl": an RSA key created on this machine. It proves that the
files did not change after signing. It does NOT prove who built the release: there is no KMS,
no Cosign/Sigstore identity and no transparency log.
"""
import argparse
import csv
import collections
import hashlib
import json
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "RELEASE_MANIFEST.json"
C15 = ROOT / "evidence/commercial/c15_local_production_qualification"  # drills and live probe, run on 73c5143
PM = ROOT / "evidence/commercial/c15_post_merge_requalification"  # scan, route audit and register of the signed release
SIG, PUB = C15 / "RELEASE_MANIFEST.json.sig", C15 / "release_signing_public.pem"
GIT_OPENSSL = Path("C:/Program Files/Git/mingw64/bin/openssl.exe")
OPENSSL = str(GIT_OPENSSL) if GIT_OPENSSL.exists() else (shutil.which("openssl") or "openssl")


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def ref(path: Path) -> dict:
    return {"path": path.relative_to(ROOT).as_posix(), "sha256": sha(path), "size_bytes": path.stat().st_size}


def openssl(*args) -> str:
    r = subprocess.run([OPENSSL, *map(str, args)], capture_output=True, text=True)
    if r.returncode != 0:
        raise SystemExit(f"openssl {args[0]} failed: {(r.stdout + r.stderr).strip()[:300]}")
    return (r.stdout + r.stderr).strip()


def verify() -> int:
    print(openssl("version"))
    print("signature:", openssl("dgst", "-sha256", "-verify", PUB, "-signature", SIG, MANIFEST))
    m, bad = json.loads(MANIFEST.read_text(encoding="utf-8")), []
    for a in m["artifacts"]:
        p = ROOT / a["path"]
        if not p.exists() or sha(p) != a["sha256"]:
            bad.append(a["path"])
    print(f"artifacts: {len(m['artifacts']) - len(bad)}/{len(m['artifacts'])} SHA-256 match" + (f"; CHANGED: {bad}" if bad else ""))
    return 1 if bad else 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--run")
    ap.add_argument("--key", type=Path)
    ap.add_argument("--verify", action="store_true")
    a = ap.parse_args()
    if a.verify:
        return verify()
    if not a.run or not a.key:
        ap.error("--run and --key are required (or --verify)")
    key = a.key.resolve()
    if ROOT in key.parents or not key.exists():
        raise SystemExit("REFUSED: the private key must exist and lie outside the repository.")
    run = ROOT / "evidence/local-pipeline" / a.run
    s = json.loads((run / "summary.json").read_text(encoding="utf-8"))
    if s["verdict"] != "ACCEPTED":
        raise SystemExit(f"REFUSED: run {a.run} is {s['verdict']}; only an ACCEPTED run gets a manifest.")
    tests = collections.Counter("skipped" if t.find("skipped") is not None else "failed" if t.find("failure") is not None or t.find("error") is not None
                                else "passed" for t in ET.parse(run / "regression-junit.xml").getroot().iter("testcase"))
    trivy = json.loads((run / "trivy.json").read_text(encoding="utf-8"))
    vulns = collections.Counter(v["Severity"] for r in trivy.get("Results", []) for v in (r.get("Vulnerabilities") or []))
    sbom = json.loads((run / "sbom.spdx.json").read_text(encoding="utf-8"))
    rollback = json.loads((C15 / "rollback_drill.json").read_text(encoding="utf-8"))
    incident = json.loads((C15 / "incident_drill.json").read_text(encoding="utf-8"))
    controls = collections.Counter(r["verdict"] for r in csv.DictReader((PM / "security_controls_82.csv").open(encoding="utf-8")))
    files = [run / n for n in ("summary.json", "summary.md", "image.json", "trivy.json", "sbom.spdx.json", "staging.json", "gitleaks.json", "regression-junit.xml",
                               "speech-models.manifest.json", "trivy-native-lockfiles.json", "guard.json")]
    files += sorted(p for p in C15.iterdir() if p.is_file() and p not in (SIG, PUB))
    files += sorted(p for p in PM.rglob("*") if p.is_file())
    files += [ROOT / "security/evidence/final-control-matrix.md", ROOT / "reports/final-release-acceptance.md"]
    openssl("pkey", "-in", key, "-pubout", "-out", PUB)
    scan = json.loads((PM / "trivy_summary.json").read_text(encoding="utf-8"))
    if scan["image"] != s["image_tag"]:
        raise SystemExit("REFUSED: trivy_summary.json is about another image.")
    manifest = {
        "release": f"selia-local-{s['source']['short']}",
        "status": "LOCAL PRODUCTION QUALIFICATION ONLY - not approved for public production (reports/final-release-acceptance.md)",
        "generated_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "source": {"commit": s["source"]["commit"], "branch": s["source"]["branch"]},
        "pipeline": {"run_id": s["run_id"], "verdict": s["verdict"], "stages": s["counts"], "tests": dict(tests)},
        "image": {"tag": s["image_tag"], "id": s["image"]["id"]},
        "container_scan": {"tool": scan["tool"], "database": scan["database"], "gate": "fails on HIGH or CRITICAL findings that have a fix",
                           "gate_findings": sum(vulns.values()), "all_findings": scan["all_findings"],
                           "distinct_high_cves_without_a_fix": scan["distinct_high_cves_without_a_fix"]},
        "sbom": {"format": sbom["spdxVersion"], "packages": len(sbom.get("packages", []))},
        "drills": {"rollback": {"image": rollback["v2"]["tag"], "result": rollback["result"]}, "incident_response": {"image": incident["image"], **incident["counts"]},
                   "repeated_on_this_release": rollback["v2"]["tag"] == incident["image"] == s["image_tag"]},
        "security_controls": {"total": sum(controls.values()), **controls},
        "signature": {"type": "local-lab-openssl", "algorithm": "RSA-3072, SHA-256 (openssl dgst)", "openssl": openssl("version"),
                      "file": SIG.relative_to(ROOT).as_posix(), "public_key": PUB.relative_to(ROOT).as_posix(), "public_key_sha256": sha(PUB),
                      "limits": "Lab key on this machine. No KMS, no Cosign/Sigstore identity, no transparency log: it shows integrity, not origin."},
        "artifacts": [ref(p) for p in files],
    }
    MANIFEST.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    openssl("dgst", "-sha256", "-sign", key, "-out", SIG, MANIFEST)
    print(f"RELEASE_MANIFEST.json written ({len(files)} artifacts) and signed")
    return verify()


if __name__ == "__main__":
    sys.exit(main())
