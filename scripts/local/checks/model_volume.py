"""
Speech-model volume: reproducible manifest, verified copy, atomic switch.

Why: the API reads Piper voices and faster-whisper from a Docker named volume (Windows bind
mounts broke CTranslate2's read of the 483 MB model.bin). Size checks alone do not prove the
copy is intact, an interrupted copy must never be served, and the production volume must never
change under running production services.

Pinned manifest: infra/models/speech-models.manifest.json (committed). Every file: relative
path, size, SHA-256. faster-whisper files are also checked against the upstream hashes the HF
cache records (LFS SHA-256 for model.bin, git blob ids for the small files); Piper voices are
pinned on first record (no upstream hash is cached locally).

Volume layout (the API mounts the volume read-only at /models):
    /models/releases/<manifest-id>/piper-voices/...
    /models/releases/<manifest-id>/huggingface/hub/models--Systran--faster-whisper-small/...
    /models/releases/<manifest-id>/MANIFEST.json + SHA256SUMS
    /models/current -> releases/<manifest-id>          (switched atomically: rename(2))
    /models/piper-voices -> current/piper-voices       (static)
    /models/huggingface  -> current/huggingface        (static)

Sync: same manifest already current and verified -> no-op. Otherwise copy into
releases/.incoming-<id> (any leftover incoming dir from an interrupted copy is discarded first),
verify every SHA-256 inside the volume, rename to releases/<id>, then switch `current`.
With in_use=True (production running) any change is refused.

CLI:
    python model_volume.py pin                       # (re)write the pinned manifest from host files
    python model_volume.py verify --volume NAME --image IMG
"""
import argparse
import hashlib
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import ROOT  # noqa: E402

WHISPER_REPO_DIR = "models--Systran--faster-whisper-small"
MANIFEST_PATH = ROOT / "infra" / "models" / "speech-models.manifest.json"
WHISPER_FILES = ("config.json", "model.bin", "tokenizer.json", "vocabulary.txt")


def host_dirs(values=None):
    values = values or {}
    piper = values.get("PIPER_VOICES_HOST_DIR") or str(
        Path(os.environ.get("LOCALAPPDATA", Path.home() / ".local" / "share")) / "sales-ai" / "piper-voices")
    hf_hub = values.get("HF_CACHE_HOST_DIR") or str(
        Path(os.environ.get("HF_HOME", Path.home() / ".cache" / "huggingface")) / "hub")
    return Path(piper), Path(hf_hub) / WHISPER_REPO_DIR


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(4 << 20), b""):
            h.update(block)
    return h.hexdigest()


def _git_blob_id(path: Path) -> str:
    data = path.read_bytes()
    return hashlib.sha1(b"blob %d\0" % len(data) + data, usedforsecurity=False).hexdigest()


def host_files(values=None):
    """[(relative path in the release, host path)] for every model file."""
    piper, repo = host_dirs(values)
    if not piper.is_dir() or not repo.is_dir():
        raise FileNotFoundError(f"model sources missing: {piper} / {repo}")
    rev = (repo / "refs" / "main").read_text(encoding="utf-8").strip()
    files = [(f"piper-voices/{p.name}", p) for p in sorted(piper.iterdir())
             if p.is_file() and (p.name.endswith(".onnx") or p.name.endswith(".onnx.json"))]
    base = f"huggingface/hub/{WHISPER_REPO_DIR}"
    files.append((f"{base}/refs/main", repo / "refs" / "main"))
    for name in WHISPER_FILES:
        files.append((f"{base}/snapshots/{rev}/{name}", repo / "snapshots" / rev / name))
    return rev, files


def build_manifest(values=None) -> dict:
    """Hashes the host model files and cross-checks faster-whisper against upstream hashes."""
    rev, files = host_files(values)
    _, repo = host_dirs(values)
    upstream = {}
    tree = repo / "trees" / f"{rev}.json"
    if tree.is_file():
        upstream = json.loads(tree.read_text(encoding="utf-8")).get("files", {})
    entries, problems = {}, []
    for rel, path in files:
        if not path.is_file():
            problems.append(f"missing {rel}")
            continue
        digest = _sha256(path)
        entries[rel] = {"size": path.stat().st_size, "sha256": digest}
        up = upstream.get(path.name) if "/snapshots/" in rel else None
        if up:
            if up.get("lfs_sha256") and up["lfs_sha256"] != digest:
                problems.append(f"{rel}: SHA-256 differs from upstream LFS hash")
            elif not up.get("lfs_sha256") and up.get("blob_id") and up["blob_id"] != _git_blob_id(path):
                problems.append(f"{rel}: content differs from upstream git blob")
            if up.get("size") != entries[rel]["size"]:
                problems.append(f"{rel}: size differs from upstream")
    voices = sorted({Path(r).name.removesuffix(".onnx.json").removesuffix(".onnx")
                     for r in entries if r.startswith("piper-voices/")})
    listing = "".join(f"{v['sha256']}  {k}\n" for k, v in sorted(entries.items()))
    return {
        "format": 1,
        "models": {"faster-whisper-small": {"repo": "Systran/faster-whisper-small", "revision": rev,
                                            "upstream_verified": bool(upstream)},
                   "piper": {"voices": voices}},
        "files": dict(sorted(entries.items())),
        "manifest_id": hashlib.sha256(listing.encode()).hexdigest()[:16],
        "problems": problems,
    }


def pinned_manifest() -> dict:
    return json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))


def _docker_sh(image, mounts, script, timeout=900):
    cmd = ["docker", "run", "--rm", "--user", "0", "--network", "none", "--entrypoint", "sh"]
    for src, dst, mode in mounts:
        cmd += ["-v", f"{src}:{dst}:{mode}"]
    return subprocess.run(cmd + [image, "-c", script], capture_output=True, text=True, timeout=timeout)


def _sums(manifest) -> str:
    return "".join(f"{v['sha256']}  {k}\n" for k, v in manifest["files"].items())


def verify_volume(volume: str, image: str, manifest=None) -> tuple:
    """Read-only check: `current` is this manifest's release and every SHA-256 matches."""
    manifest = manifest or pinned_manifest()
    mid = manifest["manifest_id"]
    script = (f'set -e; cd /models; [ "$(readlink current)" = "releases/{mid}" ] || '
              f'{{ echo "current is $(readlink current || echo missing), expected releases/{mid}"; exit 3; }}; '
              '[ "$(readlink piper-voices)" = current/piper-voices ] && [ "$(readlink huggingface)" = current/huggingface ] '
              '|| { echo "static links missing"; exit 4; }; '
              'cd current && sha256sum -c --quiet SHA256SUMS && echo VERIFIED')
    r = _docker_sh(image, [(volume, "/models", "ro")], script)
    ok = r.returncode == 0 and "VERIFIED" in r.stdout
    return ok, (f"{volume}: release {mid} verified ({len(manifest['files'])} files, SHA-256)" if ok
                else f"{volume}: verification failed: {(r.stdout + r.stderr).strip()[-400:]}")


def sync_volume(volume: str, image: str, values=None, in_use: bool = False) -> tuple:
    """Idempotent, verified, atomic. Returns (ok, detail)."""
    pinned = pinned_manifest()
    try:
        host = build_manifest(values)
    except FileNotFoundError as exc:
        return False, str(exc)
    if host["problems"]:
        return False, "host model files fail upstream integrity: " + "; ".join(host["problems"])
    if host["files"] != pinned["files"]:
        diff = sorted(set(host["files"].items()) ^ set(pinned["files"].items()), key=str)
        return False, ("host model files differ from the pinned manifest "
                       f"(infra/models/speech-models.manifest.json): {[d[0] for d in diff][:6]}")
    subprocess.run(["docker", "volume", "create", volume], capture_output=True, timeout=30)
    ok, detail = verify_volume(volume, image, pinned)
    if ok:
        return True, detail + " (already current, nothing copied)"
    if in_use:
        return False, ("REFUSED: the model volume of a running stack would change; stop that stack first. "
                       + detail)
    mid = pinned["manifest_id"]
    rev = pinned["models"]["faster-whisper-small"]["revision"]
    piper, repo = host_dirs(values)
    with tempfile.TemporaryDirectory() as meta:
        Path(meta, "SHA256SUMS").write_text(_sums(pinned), encoding="utf-8", newline="\n")
        Path(meta, "MANIFEST.json").write_text(json.dumps(pinned, indent=1), encoding="utf-8", newline="\n")
        inc = f"/models/releases/.incoming-{mid}"
        hub = f"{inc}/huggingface/hub/{WHISPER_REPO_DIR}"
        script = (
            "set -e; mkdir -p /models/releases; "
            "rm -rf /models/releases/.incoming-*; "               # interrupted earlier copy
            f"mkdir -p {inc}/piper-voices {hub}/refs {hub}/snapshots/{rev}; "
            f"cp /src/piper/*.onnx /src/piper/*.onnx.json {inc}/piper-voices/; "
            f"cp /src/hf/refs/main {hub}/refs/main; "
            + "".join(f"cp /src/hf/snapshots/{rev}/{n} {hub}/snapshots/{rev}/{n}; " for n in WHISPER_FILES)
            + f"cp /meta/SHA256SUMS /meta/MANIFEST.json {inc}/; "
            f"(cd {inc} && sha256sum -c --quiet SHA256SUMS); "      # verified BEFORE it can be served
            f"rm -rf /models/releases/{mid}; mv {inc} /models/releases/{mid}; "
            f"ln -sfn releases/{mid} /models/.current.tmp && mv -T /models/.current.tmp /models/current; "
            "for l in piper-voices huggingface; do "
            "  if [ ! -L /models/$l ]; then rm -rf /models/$l; ln -s current/$l /models/$l; fi; done; "
            # keep the current and the previous release, drop older ones
            f"cd /models/releases && ls -1t | grep -v '^\\.' | grep -v '^{mid}$' | tail -n +2 | xargs -r rm -rf; "
            "chown -R 10001:10001 /models; chmod -R a-w /models/releases/*; echo SYNCED")
        r = _docker_sh(image, [(str(piper), "/src/piper", "ro"), (str(repo), "/src/hf", "ro"),
                               (meta, "/meta", "ro"), (volume, "/models", "rw")], script)
    if r.returncode != 0 or "SYNCED" not in r.stdout:
        return False, f"{volume}: copy/verify failed, nothing switched: {(r.stdout + r.stderr).strip()[-400:]}"
    ok, detail = verify_volume(volume, image, pinned)
    return ok, detail + " (copied, verified, switched atomically)"


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("pin")
    v = sub.add_parser("verify")
    v.add_argument("--volume", required=True)
    v.add_argument("--image", required=True)
    a = ap.parse_args()
    if a.cmd == "pin":
        m = build_manifest()
        if m["problems"]:
            print("REFUSED: " + "; ".join(m["problems"]))
            return 1
        m.pop("problems")
        MANIFEST_PATH.parent.mkdir(parents=True, exist_ok=True)
        MANIFEST_PATH.write_text(json.dumps(m, indent=1) + "\n", encoding="utf-8", newline="\n")
        print(f"pinned {len(m['files'])} files, manifest {m['manifest_id']} -> {MANIFEST_PATH}")
        return 0
    ok, detail = verify_volume(a.volume, a.image)
    print(detail)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
