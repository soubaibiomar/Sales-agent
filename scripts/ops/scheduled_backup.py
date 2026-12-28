"""
Scheduled encrypted backups for Selia (C16): what a scheduler runs. It never registers itself anywhere.

  logical    whole-database pg_dump (scripts/pg_backup.py, AES-256-GCM), authenticated end to end, then pruned
  base       physical base backup (pg_basebackup), the starting point of a point-in-time recovery
  wal-ship   moves archived WAL segments out of the container spool into encrypted files
  prune      retention only
  unpack     decrypts one base backup + the WAL into a new directory for a recovery (docs/BACKUP_AND_RESTORE.md)
  status     prints the status file

Needs infra/docker-compose.pitr.yml for `base` + `wal-ship` to be useful; `logical` works on any stack.

Layout under --out (default backups/ops, gitignored):
  logical/<db>_<UTC>.dump.enc + .manifest.json     base/base_<UTC>.tar.gz.enc + .manifest.json
  wal/<segment>.gz.enc                             status/status.json   (read by the API's /metrics)

Key: BACKUP_ENCRYPTION_KEY from the environment, or from --env-file (read by this process: the key never appears in
a scheduler definition or on a command line).

Retention removes only files this tool names, only after a successful run, and always keeps the newest --keep-min
backups whatever their age. WAL older than the oldest retained base backup is useless and removed with it.

Exit codes: 0 done, 1 failed (recorded in the status file), 3 another run holds the lock.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import io
import json
import os
import re
import subprocess
import sys
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
import pg_backup  # noqa: E402
from pg_backup import BackupError  # noqa: E402

STAMP = "%Y%m%dT%H%M%SZ"
WAL_FILE = re.compile(r"^(?:[0-9A-F]{24}(?:\.[0-9A-F]{8}\.backup)?|[0-9A-F]{8}\.history)$")
BACKUP_FILE = {"logical": re.compile(r"^\w+_(\d{8}T\d{6}Z)\.dump\.enc$"),
               "base": re.compile(r"^base_(\d{8}T\d{6}Z)\.tar\.gz\.enc$")}
WAL_DIR = "/wal_archive"


def read_env_key(path: Path) -> str:
    for line in path.read_text(encoding="utf-8").splitlines():
        name, _, value = line.partition("=")
        if name.strip() == "BACKUP_ENCRYPTION_KEY":
            return value.strip().strip("\"'")
    raise BackupError(f"BACKUP_ENCRYPTION_KEY is not in {path.name}")


@contextmanager
def single_run(out: Path, name: str):
    """OS file lock: released by the kernel if the process dies, so a crash never blocks later runs."""
    out.mkdir(parents=True, exist_ok=True)
    f = open(out / f".{name}.lock", "a+b")
    try:
        f.seek(0)
        if sys.platform == "win32":
            import msvcrt
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        f.close()
        raise BlockingIOError(name) from None
    try:
        yield
    finally:
        f.close()


def write_status(out: Path, kind: str, ok: bool, **details) -> dict:
    """Atomic replace, so a reader never sees half a file. A failure keeps the last success time."""
    d = out / "status"
    d.mkdir(parents=True, exist_ok=True)
    with single_run_wait(out, "status"):
        path = d / "status.json"
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        entry = data.setdefault(kind, {})
        entry["last_success_unix" if ok else "last_failure_unix"] = int(time.time())
        entry.update(details)
        if ok:
            entry.pop("error", None)
        tmp = d / "status.json.tmp"
        tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
        os.replace(tmp, path)
    return data


@contextmanager
def single_run_wait(out: Path, name: str, seconds: float = 10.0):
    end = time.monotonic() + seconds
    while True:
        try:
            with single_run(out, name):
                yield
                return
        except BlockingIOError:
            if time.monotonic() > end:
                raise
            time.sleep(0.05)


def verify_encrypted(path: Path, key: bytes) -> None:
    """Every chunk is authenticated: proves the file on disk can be decrypted with this key."""
    with open(path, "rb") as src, open(os.devnull, "wb") as null:
        pg_backup.decrypt_stream(src, null, key)


def run_logical(a, key: bytes) -> dict:
    m = pg_backup.backup(f"docker://{a.user}@{a.container}/{a.db}", a.db, a.user, a.out / "logical", key, a.container,
                         Path(a.copy_to) / "logical" if a.copy_to else None)
    verify_encrypted(Path(m["path"]), key)
    return {k: m[k] for k in ("file", "size_bytes", "sha256", "tables", "duration_s")}


def run_base(a, key: bytes) -> dict:
    d = a.out / "base"
    d.mkdir(parents=True, exist_ok=True)
    started, now = time.perf_counter(), datetime.now(timezone.utc)
    url = f"docker://{a.user}@{a.container}/{a.db}"
    # Taken before the backup starts, so it is never later than the segment recovery really needs.
    first_segment = pg_backup._query(url, "SELECT pg_walfile_name(pg_current_wal_lsn())")[0][0]
    path = d / f"base_{now.strftime(STAMP)}.tar.gz.enc"
    proc = pg_backup._tool(a.container, "pg_basebackup", "-U", a.user, "-D", "-", "-Ft", "-X", "fetch",
                           "-Z", "client-gzip:1", "--checkpoint=fast", "--no-password")
    with open(path, "wb") as dst:
        pg_backup.encrypt_stream(proc.stdout, dst, key)
    err = proc.stderr.read().decode(errors="replace")
    if proc.wait() != 0:
        path.unlink(missing_ok=True)
        raise BackupError(f"pg_basebackup failed: {err.strip()[:300]}")
    verify_encrypted(path, key)
    m = {"format": "SAIBK2 (pg_basebackup tar.gz, AES-256-GCM)", "file": path.name, "created_at": now.strftime(STAMP),
         "size_bytes": path.stat().st_size, "sha256": pg_backup.sha256_file(path), "wal_start_segment": first_segment,
         "postgres_version": pg_backup._query(url, "SHOW server_version")[0][0],
         "duration_s": round(time.perf_counter() - started, 3)}
    path.with_suffix(".manifest.json").write_text(json.dumps(m, indent=1), encoding="utf-8")
    copy_offsite(a, "base", [path, path.with_suffix(".manifest.json")])
    return {k: v for k, v in m.items() if k != "format"}


def copy_offsite(a, kind: str, paths: list[Path]) -> None:
    if not a.copy_to:
        return
    import shutil
    dst = Path(a.copy_to) / kind
    dst.mkdir(parents=True, exist_ok=True)
    for p in paths:
        shutil.copy2(p, dst / p.name)
        if pg_backup.sha256_file(dst / p.name) != pg_backup.sha256_file(p):
            raise BackupError(f"off-site copy checksum mismatch: {p.name}")


def encrypt_segment(data: bytes, dst: Path, key: bytes) -> None:
    """gzip first: a segment closed early by archive_timeout is mostly zeros (16 MB -> a few KB)."""
    part = dst.with_name(dst.name + ".part")
    with open(part, "wb") as f:
        pg_backup.encrypt_stream(io.BytesIO(gzip.compress(data, 1)), f, key)
    if hashlib.sha256(decrypt_segment(part, key)).digest() != hashlib.sha256(data).digest():
        part.unlink(missing_ok=True)
        raise BackupError(f"verification of {dst.name} failed")
    os.replace(part, dst)


def decrypt_segment(path: Path, key: bytes) -> bytes:
    buf = io.BytesIO()
    with open(path, "rb") as f:
        pg_backup.decrypt_stream(f, buf, key)
    return gzip.decompress(buf.getvalue())


def _exec(container: str, *cmd: str) -> bytes:
    r = subprocess.run(["docker", "exec", container, *cmd], capture_output=True)
    if r.returncode != 0:
        raise BackupError(f"{cmd[0]} in {container} failed: {r.stderr.decode(errors='replace').strip()[:200]}")
    return r.stdout


def run_wal_ship(a, key: bytes) -> dict:
    """A segment leaves the spool only after its encrypted copy has been read back and compared."""
    d = a.out / "wal"
    d.mkdir(parents=True, exist_ok=True)
    names = sorted(n for n in _exec(a.container, "ls", "-1", WAL_DIR).decode().split() if WAL_FILE.match(n))
    for n in names:
        data, dst = _exec(a.container, "cat", f"{WAL_DIR}/{n}"), d / f"{n}.gz.enc"
        if dst.exists():  # an earlier run died between the copy and the removal
            if decrypt_segment(dst, key) != data:
                raise BackupError(f"{n} was already shipped with different content; nothing overwritten")
        else:
            encrypt_segment(data, dst, key)
        copy_offsite(a, "wal", [dst])
        _exec(a.container, "rm", f"{WAL_DIR}/{n}")
    res = {"shipped": len(names)}
    if names:
        res["last_segment"] = names[-1]
    return res


def unpack(a, key: bytes) -> dict:
    """Decrypts one base backup and the shipped WAL into a new directory, ready for a recovery container."""
    if a.to is None:
        raise BackupError("unpack needs --to <new directory>")
    if a.to.exists() and any(a.to.iterdir()):
        raise BackupError(f"{a.to} is not empty; nothing overwritten")
    base = a.base or max((a.out / "base").glob("base_*.tar.gz.enc"), default=None)
    if base is None:
        raise BackupError(f"no base backup in {a.out / 'base'}")
    (a.to / "wal").mkdir(parents=True, exist_ok=True)
    with open(base, "rb") as src, open(a.to / "base.tar.gz", "wb") as dst:
        pg_backup.decrypt_stream(src, dst, key)
    segments = sorted((a.out / "wal").glob("*.gz.enc"))
    for f in segments:
        (a.to / "wal" / f.name.removesuffix(".gz.enc")).write_bytes(decrypt_segment(f, key))
    return {"base": base.name, "wal_files": len(segments), "to": str(a.to), "note": "NOT encrypted: delete this directory after the recovery"}


def prune(out: Path, kind: str, days: float, keep_min: int, now: datetime | None = None) -> list[str]:
    now, d, removed = now or datetime.now(timezone.utc), out / kind, []
    found = []
    for p in d.glob("*.enc") if d.is_dir() else ():
        m = BACKUP_FILE[kind].match(p.name)
        if m and p.with_suffix(".manifest.json").exists():
            found.append((datetime.strptime(m[1], STAMP).replace(tzinfo=timezone.utc), p))
    found.sort(reverse=True)
    for created, p in found[max(1, keep_min):]:
        if now - created > timedelta(days=days):
            p.unlink()
            p.with_suffix(".manifest.json").unlink()
            removed.append(p.name)
    if kind == "base":
        removed += prune_wal(out)
    return removed


def prune_wal(out: Path) -> list[str]:
    starts = [json.loads(p.read_text(encoding="utf-8"))["wal_start_segment"] for p in (out / "base").glob("base_*.manifest.json")]
    if not starts:
        return []  # nothing proves these segments are useless
    oldest, removed = min(s[8:] for s in starts), []  # the first 8 characters are the timeline (as pg_archivecleanup)
    for p in (out / "wal").glob("*.gz.enc"):
        name = p.name.removesuffix(".gz.enc")
        if WAL_FILE.match(name) and not name.endswith(".history") and name[8:24] < oldest:
            p.unlink()
            removed.append(p.name)
    return removed


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.strip().split("\n")[0])
    p.add_argument("command", choices=["logical", "base", "wal-ship", "prune", "status", "unpack"])
    p.add_argument("--container", default=os.environ.get("SELIA_PG_CONTAINER", "selia-prod-postgres"))
    p.add_argument("--db", default="sales_ai_db")
    p.add_argument("--user", default="postgres")
    p.add_argument("--out", type=Path, default=ROOT / "backups" / "ops")
    p.add_argument("--copy-to", help="second location (external disk, mounted remote storage), checksum-verified")
    p.add_argument("--env-file", type=Path, help="file holding BACKUP_ENCRYPTION_KEY=...")
    p.add_argument("--logical-days", type=float, default=30)
    p.add_argument("--base-days", type=float, default=7)
    p.add_argument("--keep-min", type=int, default=3)
    p.add_argument("--base", type=Path, help="unpack: the base backup to use (default: the newest)")
    p.add_argument("--to", type=Path, help="unpack: new directory for the decrypted files")
    a = p.parse_args(argv)
    if a.command == "status":
        f = a.out / "status" / "status.json"
        print(f.read_text(encoding="utf-8") if f.exists() else "{}")
        return 0
    kind = {"wal-ship": "wal"}.get(a.command, a.command)
    try:
        with single_run(a.out, kind):
            if a.command == "prune":
                res = {"removed": prune(a.out, "logical", a.logical_days, a.keep_min) + prune(a.out, "base", a.base_days, a.keep_min)}
            else:
                if a.env_file and not os.environ.get("BACKUP_ENCRYPTION_KEY"):
                    key = pg_backup.load_key(read_env_key(a.env_file))
                else:
                    key = pg_backup.load_key()
                res = {"logical": run_logical, "base": run_base, "wal": run_wal_ship, "unpack": unpack}[kind](a, key)
                if kind != "unpack":
                    write_status(a.out, kind, True, **res)
                if kind in ("logical", "base"):
                    res["pruned"] = prune(a.out, kind, a.logical_days if kind == "logical" else a.base_days, a.keep_min)
    except BlockingIOError:
        print(f"{kind}: another run is still in progress; skipped", file=sys.stderr)
        return 3
    except (BackupError, OSError) as exc:
        if a.command not in ("prune", "unpack"):
            write_status(a.out, kind, False, error=str(exc)[:200])
        print(f"BACKUP ERROR ({kind}): {exc}", file=sys.stderr)
        return 1
    print(json.dumps({"command": a.command, **res}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
