"""
Stage 17: build the release image locally, tagged with the exact commit
(selia/sales-ai-platform:<short-sha>, "-dirty" if the tree had uncommitted changes) and
labelled with the full revision. Records the image id (content digest) and size.
Previous images are never deleted, so every earlier release stays available for rollback.
"""
import argparse
import json
import subprocess
from datetime import datetime, timezone

from common import FAIL, PASS, ROOT, out, write_json


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tag", required=True)
    ap.add_argument("--report", required=True)
    a = ap.parse_args()
    sha = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    # Refresh the official base image so Debian security fixes are picked up (a stale cached
    # base carried fixable HIGH CVEs). Offline, the cached base is used and Trivy (stage 18)
    # still gates the result.
    base = next((l.split("=", 1)[1].strip() for l in (ROOT / "Dockerfile").read_text(encoding="utf-8").splitlines()
                 if l.startswith("ARG PYTHON_IMAGE=")), None)
    if base:
        try:
            p = subprocess.run(["docker", "pull", "-q", base], capture_output=True, text=True, timeout=300)
            out(f"base image {base}: " + ("refreshed " + p.stdout.strip() if p.returncode == 0 else
                                          "NOT refreshed (offline?), using the cached copy: " + p.stderr.strip()[:200]))
        except subprocess.TimeoutExpired:
            out(f"base image {base}: refresh timed out, using the cached copy")
    created = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    # The build context is the COMMITTED tree (git archive of the exact revision), never the
    # working directory: an edit made while the pipeline runs cannot reach the image, and the
    # image provably corresponds to the revision in its label.
    cmd = ["docker", "build", "--pull=false", "-t", a.tag,
           "--label", f"org.opencontainers.image.revision={sha}",
           "--label", f"org.opencontainers.image.created={created}",
           "--label", "org.opencontainers.image.vendor=Selia (local build)", "-"]
    out(f"$ git archive --format=tar {sha} | " + " ".join(cmd))
    archive = subprocess.Popen(["git", "archive", "--format=tar", sha], cwd=ROOT, stdout=subprocess.PIPE)
    tree = subprocess.run(["git", "rev-parse", f"{sha}^{{tree}}"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    out(f"source: commit {sha}, tree {tree}")
    r = subprocess.run(cmd, cwd=ROOT, stdin=archive.stdout, timeout=2300)
    archive.stdout.close()
    if archive.wait() != 0:
        out("FAIL: git archive failed")
        return FAIL
    if r.returncode != 0:
        out(f"FAIL: docker build exited {r.returncode}")
        return FAIL
    info = json.loads(subprocess.run(["docker", "image", "inspect", a.tag], capture_output=True, text=True).stdout)[0]
    report = {"tag": a.tag, "id": info["Id"], "revision": sha, "source_tree": tree, "created": created, "size_mb": round(info["Size"] / 1e6, 1),
              "user": info["Config"].get("User"), "labels": info["Config"].get("Labels")}
    write_json(a.report, report)
    out(json.dumps(report, indent=1))
    if report["user"] in ("", "0", "root", None):
        out("FAIL: image runs as root")
        return FAIL
    return PASS


if __name__ == "__main__":
    raise SystemExit(main())
