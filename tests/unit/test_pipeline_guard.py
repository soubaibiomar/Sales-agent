"""Workspace / pipeline ownership safeguards (scripts/local/pipeline_guard.py)."""
import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts" / "local"))
import pipeline_guard as guard  # noqa: E402


@pytest.fixture()
def gdir(tmp_path, monkeypatch):
    monkeypatch.setattr(guard, "git_common_dir", lambda cwd=guard.ROOT: tmp_path)
    monkeypatch.delenv("SELIA_PIPELINE_LOCK_TOKEN", raising=False)
    monkeypatch.delenv("SELIA_WORKSPACE_OWNER", raising=False)
    return tmp_path


def test_lock_is_exclusive_while_holder_alive(gdir):
    info = guard.acquire_lock("a" * 40, "test")
    with pytest.raises(guard.LockHeld):
        guard.acquire_lock("b" * 40, "second")
    guard.release_lock(info)
    assert not guard.lock_path().exists()


def test_stale_lock_from_dead_process_is_kept_aside_and_taken_over(gdir, monkeypatch):
    guard.lock_path().write_text(json.dumps({"pid": 999999, "host": guard.socket.gethostname(),
                                             "commit": "c" * 40, "token": "old"}), encoding="utf-8")
    monkeypatch.setattr(guard, "pid_alive", lambda pid: False)
    info = guard.acquire_lock("d" * 40, "test")
    assert info["took_over_stale_lock"].startswith("selia-pipeline.lock.stale-")
    assert (gdir / info["took_over_stale_lock"]).exists()
    guard.release_lock(info)


def test_release_never_removes_another_holders_lock(gdir):
    info = guard.acquire_lock("e" * 40, "test")
    guard.release_lock({"token": "someone-else"})
    assert guard.lock_path().exists()
    guard.release_lock(info)


def test_commit_refused_while_pipeline_running_unless_lock_owner(gdir, monkeypatch):
    info = guard.acquire_lock("f" * 40, "test")
    assert guard.check_commit() == 1
    monkeypatch.setenv("SELIA_PIPELINE_LOCK_TOKEN", info["token"])
    assert guard.check_commit() == 0
    guard.release_lock(info)


def test_commit_refused_for_non_owner_of_workspace_lease(gdir, monkeypatch):
    monkeypatch.setattr(guard, "git", lambda *a, **k: "0" * 40)
    assert guard.claim_lease("session-a", 1, "model lifecycle") == 0
    assert guard.claim_lease("session-b", 1, "other work") == 1
    assert guard.check_commit() == 1
    monkeypatch.setenv("SELIA_WORKSPACE_OWNER", "session-a")
    assert guard.check_commit() == 0
    assert guard.release_lease("session-b") == 1
    assert guard.release_lease("session-a") == 0
    assert guard.check_commit() == 0


def test_expired_lease_does_not_block(gdir):
    guard.lease_path().write_text(json.dumps({"owner": "x", "expires_utc": "2000-01-01T00:00:00Z"}), encoding="utf-8")
    assert guard.live_lease() is None
    assert guard.check_commit() == 0
