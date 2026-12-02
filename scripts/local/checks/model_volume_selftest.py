"""
Negative / recovery tests of the speech-model volume logic (model_volume.py), run ONLY on a
disposable volume created and deleted by this script. Never touches selia-prod-models or
selia-staging-models.

  1. fresh sync: copied, verified, switched
  2. idempotent re-sync: verify only, nothing copied
  3. corrupted file in the volume: verification fails
  4. corrupted + in_use (running stack): refused, volume left as it was
  5. corrupted, not in use: re-sync repairs (new verified copy, atomic switch)
  6. interrupted copy (leftover .incoming dir): discarded, current release still served
  7. missing model sources on the host: refused before anything is touched
  8. read-only mount: the application cannot write into the volume
Usage: python model_volume_selftest.py --image IMAGE [--report FILE]
"""
import argparse
import json
import secrets
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import FAIL, PASS, out, write_json  # noqa: E402
import model_volume as mv  # noqa: E402


def sh(image, volume, script, mode="rw"):
    return mv._docker_sh(image, [(volume, "/models", mode)], script)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--image", required=True)
    ap.add_argument("--report")
    a = ap.parse_args()
    vol = f"selia-selftest-models-{secrets.token_hex(4)}"
    assert "prod" not in vol and "staging" not in vol
    results = []

    def check(name, ok, detail=""):
        results.append({"check": name, "ok": bool(ok), "detail": detail})
        out(f"  [{'OK ' if ok else 'BAD'}] {name} {detail}")

    mid = mv.pinned_manifest()["manifest_id"]
    try:
        t0 = time.monotonic()
        ok, d = mv.sync_volume(vol, a.image)
        check("1 fresh sync copies, verifies (SHA-256) and switches", ok and "copied" in d, f"{d} [{time.monotonic() - t0:.0f}s]")
        t0 = time.monotonic()
        ok, d = mv.sync_volume(vol, a.image)
        check("2 re-sync is idempotent (verify only)", ok and "nothing copied" in d, f"{d} [{time.monotonic() - t0:.0f}s]")

        # flip one byte in the middle of model.bin (same size: a size check would not see it)
        r = sh(a.image, vol, "set -e; f=$(find /models/current/ -name model.bin); chmod u+w $f; "
                             "printf 'X' | dd of=$f bs=1 seek=1000000 conv=notrunc 2>/dev/null; stat -c %s $f")
        ok, d = mv.verify_volume(vol, a.image)
        check("3 same-size corruption detected by SHA-256 verification", r.returncode == 0 and not ok, d[-120:])

        ok, d = mv.sync_volume(vol, a.image, in_use=True)
        still_bad, _ = mv.verify_volume(vol, a.image)
        check("4 corrupted volume of a running stack: change refused, volume untouched",
              not ok and "REFUSED" in d and not still_bad, d[:120])

        ok, d = mv.sync_volume(vol, a.image)
        check("5 corrupted volume repaired by a verified re-copy and atomic switch", ok and "copied" in d, d[-120:])

        r = sh(a.image, vol, f"set -e; mkdir -p /models/releases/.incoming-{mid}/piper-voices; "
                             f"head -c 1000 /dev/urandom > /models/releases/.incoming-{mid}/piper-voices/partial.onnx")
        ok_cur, _ = mv.verify_volume(vol, a.image)
        check("6a interrupted copy leaves the current release intact and served", r.returncode == 0 and ok_cur)
        r = sh(a.image, vol, "set -e; rm /models/current")  # simulate: crash before any switch ever happened
        ok, d = mv.sync_volume(vol, a.image)
        r2 = sh(a.image, vol, "ls -a /models/releases")
        check("6b leftover partial copy discarded, fresh verified release switched in",
              ok and ".incoming" not in r2.stdout, d[-100:])

        ok, d = mv.sync_volume(vol, a.image, {"PIPER_VOICES_HOST_DIR": str(Path.home() / "selia-no-such-dir"),
                                              "HF_CACHE_HOST_DIR": str(Path.home() / "selia-no-such-dir")})
        check("7 missing model sources refused before touching the volume", not ok and "missing" in d, d[:120])

        r = sh(a.image, vol, "touch /models/current/x 2>&1; echo rc=$?", mode="ro")
        check("8 read-only mount: writes refused", "rc=0" not in r.stdout, r.stdout.strip()[-60:])
    finally:
        subprocess.run(["docker", "volume", "rm", "-f", vol], capture_output=True, timeout=60)
    write_json(a.report, {"volume": vol, "manifest_id": mid, "checks": results})
    ok = results and all(r["ok"] for r in results)
    out("Model volume self-test " + ("PASS" if ok else "FAIL"))
    return PASS if ok else FAIL


if __name__ == "__main__":
    raise SystemExit(main())
