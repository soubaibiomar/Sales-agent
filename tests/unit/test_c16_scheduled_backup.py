"""C16: retention, locking, status and WAL shipping rules of scripts/ops/scheduled_backup.py (no Docker needed)."""
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "scripts"), str(ROOT / "scripts" / "ops")]
import scheduled_backup as sb  # noqa: E402

NOW = datetime(2026, 12, 23, 12, tzinfo=timezone.utc)


def make(out: Path, kind: str, age_days: float, segment: str = "000000010000000000000001") -> str:
    d = out / kind
    d.mkdir(parents=True, exist_ok=True)
    stamp = (NOW - timedelta(days=age_days)).strftime(sb.STAMP)
    name = f"sales_ai_db_{stamp}.dump.enc" if kind == "logical" else f"base_{stamp}.tar.gz.enc"
    (d / name).write_bytes(b"x")
    (d / name).with_suffix(".manifest.json").write_text(json.dumps({"wal_start_segment": segment}))
    return name


def names(d: Path) -> set:
    return {p.name for p in d.iterdir()}


def test_prune_removes_only_old_backups_beyond_the_minimum(tmp_path):
    kept = [make(tmp_path, "logical", d) for d in (1, 5, 40)]
    old = [make(tmp_path, "logical", d) for d in (41, 90)]
    (tmp_path / "logical" / "notes.enc").write_bytes(b"not ours")
    assert set(sb.prune(tmp_path, "logical", 30, 3, NOW)) == set(old)
    left = names(tmp_path / "logical")
    assert set(kept) <= left and "notes.enc" in left and not left & set(old)


def test_prune_never_removes_the_newest_backup(tmp_path):
    only = make(tmp_path, "logical", 400)
    assert sb.prune(tmp_path, "logical", 1, 0, NOW) == []
    assert only in names(tmp_path / "logical")


def test_wal_is_pruned_up_to_the_oldest_retained_base(tmp_path):
    make(tmp_path, "base", 1, "000000020000000000000009")
    make(tmp_path, "base", 3, "000000010000000000000005")
    wal = tmp_path / "wal"
    wal.mkdir()
    for n in ("000000010000000000000004", "000000010000000000000005", "000000020000000000000009", "00000002.history"):
        (wal / f"{n}.gz.enc").write_bytes(b"x")
    assert sb.prune_wal(tmp_path) == ["000000010000000000000004.gz.enc"]
    assert "00000002.history.gz.enc" in names(wal)


def test_wal_is_kept_when_no_base_backup_exists(tmp_path):
    (tmp_path / "wal").mkdir()
    (tmp_path / "wal" / "000000010000000000000004.gz.enc").write_bytes(b"x")
    assert sb.prune_wal(tmp_path) == []


def test_second_run_is_refused_while_the_first_holds_the_lock(tmp_path):
    with sb.single_run(tmp_path, "logical"):
        with pytest.raises(BlockingIOError):
            with sb.single_run(tmp_path, "logical"):
                pass
    with sb.single_run(tmp_path, "logical"):  # released
        pass


def test_failure_keeps_the_last_success_time(tmp_path):
    first = sb.write_status(tmp_path, "logical", True, file="a")["logical"]["last_success_unix"]
    entry = sb.write_status(tmp_path, "logical", False, error="pg_dump failed")["logical"]
    assert entry["last_success_unix"] == first and entry["error"] and entry["last_failure_unix"] >= first
    assert "error" not in sb.write_status(tmp_path, "logical", True)["logical"]


def _args(tmp_path):
    return type("A", (), {"out": tmp_path, "container": "c", "copy_to": None})()


def test_wal_leaves_the_spool_only_after_a_verified_copy(tmp_path, monkeypatch):
    key, seg = os.urandom(32), "000000010000000000000007"
    spool = {seg: b"\x01" * 5000 + b"\x00" * 100000, ".000000010000000000000008.tmp": b"partial"}

    def fake_exec(_c, cmd, *a):
        if cmd == "ls":
            return "\n".join(spool).encode()
        n = a[0].rsplit("/", 1)[1]
        return spool[n] if cmd == "cat" else spool.pop(n) and b""
    monkeypatch.setattr(sb, "_exec", fake_exec)
    original = spool[seg]
    assert sb.run_wal_ship(_args(tmp_path), key) == {"shipped": 1, "last_segment": seg}
    f = tmp_path / "wal" / f"{seg}.gz.enc"
    assert sb.decrypt_segment(f, key) == original and f.stat().st_size < 5000
    assert list(spool) == [".000000010000000000000008.tmp"]  # an unfinished archive copy is not touched

    spool[seg] = original  # crash between copy and removal: same content is accepted, different content is not
    assert sb.run_wal_ship(_args(tmp_path), key)["shipped"] == 1
    spool[seg] = b"other"
    with pytest.raises(sb.BackupError):
        sb.run_wal_ship(_args(tmp_path), key)
    assert seg in spool


def test_key_comes_from_the_env_file_and_failure_is_recorded(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("BACKUP_ENCRYPTION_KEY", raising=False)
    env, key = tmp_path / "e.env", os.urandom(32).hex()
    env.write_text(f"OTHER=1\nBACKUP_ENCRYPTION_KEY='{key}'\n")
    assert sb.read_env_key(env) == key

    def boom(*_):
        raise sb.BackupError("pg_dump failed: no container")
    monkeypatch.setattr(sb, "run_logical", boom)
    assert sb.main(["logical", "--out", str(tmp_path / "o"), "--env-file", str(env)]) == 1
    status = json.loads((tmp_path / "o" / "status" / "status.json").read_text())
    assert "last_success_unix" not in status["logical"] and status["logical"]["last_failure_unix"]
    out = capsys.readouterr()
    assert key not in out.out + out.err


def test_unpack_returns_the_original_bytes_and_never_overwrites(tmp_path, monkeypatch, capsys):
    import base64
    raw = os.urandom(32)
    monkeypatch.setenv("BACKUP_ENCRYPTION_KEY", base64.b64encode(raw).decode())
    key = sb.pg_backup.load_key()
    (tmp_path / "base").mkdir()
    (tmp_path / "wal").mkdir()
    for stamp in ("20261221T023000Z", "20261222T023000Z"):
        with open(tmp_path / "base" / f"base_{stamp}.tar.gz.enc", "wb") as f:
            sb.pg_backup.encrypt_stream(sb.io.BytesIO(stamp.encode()), f, key)
    segment = os.urandom(5000)
    sb.encrypt_segment(segment, tmp_path / "wal" / "000000010000000000000002.gz.enc", key)
    to = tmp_path / "recovery"
    args = ["unpack", "--out", str(tmp_path), "--to", str(to)]
    assert sb.main(args) == 0
    assert (to / "base.tar.gz").read_bytes() == b"20261222T023000Z"  # the newest
    assert (to / "wal" / "000000010000000000000002").read_bytes() == segment
    assert sb.main(args) == 1 and "not empty" in capsys.readouterr().err
    assert not (tmp_path / "status" / "status.json").exists()  # a recovery is not a backup
