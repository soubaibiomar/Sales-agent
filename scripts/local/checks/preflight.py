"""
Stage 1: environment preflight. Fails fast with BLOCKED and a precise reason instead of
letting later stages wait. Every probe has its own short timeout; nothing is downloaded,
installed or restarted here.
"""
import argparse
import json
import os
import re
import shutil
import socket
import subprocess
import urllib.request
from pathlib import Path

from common import BLOCKED, OLLAMA, PASS, ROOT, out, write_json

REQUIRED_MODELS = ["qwen3.5:4b", "qwen3.5:9b-q4_K_M", "embeddinggemma:latest"]
PIPER_VOICES = ["fr_FR-siwis-medium", "en_US-lessac-medium", "ar_JO-kareem-medium"]
TEST_PORTS = {55432: "selia-test-postgres", 56379: "selia-test-redis", 59000: "selia-test-minio"}
MIN_FREE_GB = 15
MIN_NODE_MAJOR = 22  # tar 8.1.8, an override in apps/mobile/package.json, does not run on older versions


def _run(cmd, timeout=20):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return r.returncode, (r.stdout or "") + (r.stderr or "")
    except FileNotFoundError:
        return 127, f"{cmd[0]} not found"
    except subprocess.TimeoutExpired:
        return 124, f"timed out after {timeout}s"


def _http_json(url, timeout=5):
    with urllib.request.urlopen(url, timeout=timeout) as r:  # noqa: S310 - fixed local URL
        return json.loads(r.read().decode())


def node_ok(version: str) -> bool:
    m = re.match(r"v(\d+)\.", version.strip())
    return bool(m) and int(m.group(1)) >= MIN_NODE_MAJOR


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--report")
    args = ap.parse_args()
    checks = []

    def check(name, ok, detail, blocking=True):
        checks.append({"check": name, "ok": bool(ok), "blocking": blocking, "detail": detail})
        out(f"  [{'OK ' if ok else ('BLOCK' if blocking else 'WARN')}] {name}: {detail}")

    # Docker
    code, txt = _run(["docker", "version", "--format", "{{.Client.Version}}"], 10)
    check("Docker CLI", code == 0, txt.strip()[:80] if code == 0 else txt.strip()[:200])
    code, txt = _run(["docker", "info", "--format", "{{.ServerVersion}} {{.OperatingSystem}}"], 25)
    engine_ok = code == 0
    check("Docker engine responds", engine_ok, txt.strip()[:120] if engine_ok else
          "Docker Desktop is not running or not responding (start it from %LOCALAPPDATA%\\Programs\\DockerDesktop)")
    code, txt = _run(["docker", "compose", "version", "--short"], 10)
    check("Docker Compose", code == 0, txt.strip()[:40])

    # GPU and Ollama
    code, txt = _run(["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader"], 15)
    check("NVIDIA GPU on host", code == 0, txt.strip()[:120])
    if engine_ok:
        code, txt = _run(["docker", "exec", "ollama", "nvidia-smi", "--query-gpu=name", "--format=csv,noheader"], 20)
        check("GPU visible inside the Ollama container", code == 0, txt.strip()[:120] if code == 0 else
              "container 'ollama' missing, stopped or started without --gpus all: " + txt.strip()[:160])
    if engine_ok:
        code, txt = _run(["docker", "exec", "ollama", "nvidia-smi", "--query-gpu=memory.used,memory.total",
                          "--format=csv,noheader,nounits"], 20)
        try:
            loaded_models = _http_json(f"{OLLAMA}/api/ps").get("models", [])
            used, total = (int(x) for x in txt.strip().splitlines()[0].split(","))
            if not loaded_models:
                check("GPU memory held by other host processes", used < 1500,
                      f"{used} of {total} MiB used with no model loaded" + (
                          ": 9B will partly offload to CPU and load slowly (close other GPU apps)" if used >= 1500 else ""),
                      blocking=False)
        except Exception:  # noqa: BLE001
            pass
    try:
        tags = _http_json(f"{OLLAMA}/api/tags")
        names = {m["name"] for m in tags.get("models", [])}
        check("Ollama reachable", True, OLLAMA)
        for m in REQUIRED_MODELS:
            check(f"Ollama model {m}", m in names, "installed" if m in names else
                  f"NOT installed (owner action: docker exec ollama ollama pull {m})")
    except Exception as exc:  # noqa: BLE001
        check("Ollama reachable", False, f"{OLLAMA} unreachable: {type(exc).__name__}: {exc}"[:200])
        for m in REQUIRED_MODELS:
            check(f"Ollama model {m}", False, "unknown (Ollama unreachable)")

    # Speech models (CPU)
    hf = Path(os.environ.get("HF_HOME", Path.home() / ".cache" / "huggingface")) / "hub"
    whisper = hf / "models--Systran--faster-whisper-small"
    has_bin = any(whisper.glob("snapshots/*/model.bin")) if whisper.exists() else False
    check("ASR model faster-whisper-small (HF cache)", has_bin, str(whisper) if has_bin else
          f"missing under {hf}: the ASR tests would download it; pre-fetch it explicitly instead")
    sys_path_cfg = None
    try:
        import sys
        sys.path.insert(0, str(ROOT))
        from src.backend.core.config import settings  # noqa: E402
        sys_path_cfg = settings.piper_voices_dir
    except Exception as exc:  # noqa: BLE001
        check("Application configuration loads", False, f"{type(exc).__name__}: {exc}"[:200])
    if sys_path_cfg:
        check("Application configuration loads", True, "src.backend.core.config.settings")
        for v in PIPER_VOICES:
            onnx, meta = Path(sys_path_cfg) / f"{v}.onnx", Path(sys_path_cfg) / f"{v}.onnx.json"
            check(f"Piper voice {v}", onnx.exists() and meta.exists(),
                  str(onnx) if onnx.exists() else f"missing in {sys_path_cfg}")

    # Project virtualenv (pinned dependencies only)
    import sys as _sys
    in_venv = Path(_sys.prefix).resolve() == (ROOT / ".venv").resolve()
    check("Project virtualenv .venv", in_venv,
          _sys.executable if in_venv else "not running in ROOT/.venv: run scripts/local/start-development.ps1 -Setup")

    # Node.js runs the frontend tests and the mobile build tools
    code, txt = _run(["node", "--version"], 10)
    check(f"Node.js {MIN_NODE_MAJOR} or later", code == 0 and node_ok(txt), txt.strip()[:80])

    # Configuration files
    test_env = ROOT / "infra" / "selia-test.env"
    check("TEST environment file infra/selia-test.env", test_env.exists(), str(test_env.relative_to(ROOT)))
    for f in ("infra/docker-compose.yml", "infra/docker-compose.test.yml", "infra/docker-compose.stack.yml",
              "infra/docker-compose.prod.yml", "Dockerfile", "requirements.txt", "requirements-dev.txt"):
        check(f"File {f}", (ROOT / f).exists(), "present" if (ROOT / f).exists() else "missing")

    # Disk space
    free_gb = shutil.disk_usage(ROOT).free / 1e9
    check("Free disk space", free_gb >= MIN_FREE_GB, f"{free_gb:.0f} GB free (minimum {MIN_FREE_GB} GB)")

    # Ports of the TEST stack: free, or already held by the TEST containers themselves
    owners = ""
    if engine_ok:
        _, owners = _run(["docker", "ps", "--format", "{{.Names}} {{.Ports}}"], 15)
    for port, name in TEST_PORTS.items():
        s = socket.socket()
        s.settimeout(1)
        in_use = s.connect_ex(("127.0.0.1", port)) == 0
        s.close()
        ours = f"127.0.0.1:{port}->" in owners and name in owners
        check(f"Port {port} ({name})", (not in_use) or ours,
              "free" if not in_use else ("held by " + name if ours else "IN USE by another process"))

    blocking = [c for c in checks if c["blocking"] and not c["ok"]]
    write_json(args.report, {"checks": checks, "blocking_failures": len(blocking)})
    if blocking:
        out(f"\nBLOCKED: {len(blocking)} prerequisite(s) missing:")
        for c in blocking:
            out(f"  - {c['check']}: {c['detail']}")
        return BLOCKED
    out("\nPreflight PASS")
    return PASS


if __name__ == "__main__":
    raise SystemExit(main())
