"""
Shared pytest hooks.

On GitHub Actions, test failures are also printed as workflow commands, which GitHub turns
into check-run annotations. Annotations are readable through the public REST API without
signing in, unlike raw job logs, so CI failures can be diagnosed from outside the GitHub UI.

GitHub keeps at most 10 annotations of each level per step, so:
  * each failing test is a `::warning` (the first 10 keep their traceback tail);
  * one `::error` at the end lists every failed test with its duration, plus the slowest
    tests of the run, so a test killed by --timeout is always visible.
Outside GitHub Actions this file changes nothing.
"""
import os

import pytest

_ON_GITHUB = os.environ.get("GITHUB_ACTIONS") == "true"


class _NoRedis:
    """Makes the shared rate limiter use fresh in-process counters in each test: no test
    leaks counters into the next, and tests never write to a developer's Redis."""
    def __getattr__(self, name):
        raise ConnectionError("rate-limit Redis not used in unit tests")


@pytest.fixture(autouse=True)
def _isolated_rate_limiter():
    from src.backend.core import rate_limit
    rate_limit.reset_rate_limiter_for_tests(rate_limit.RateLimiter(client=_NoRedis()))
    yield
    rate_limit.reset_rate_limiter_for_tests(None)


_durations = []


def _escape(text: str) -> str:
    return text.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def _thread_stacks():
    """Current stack of every other live thread: a test blocked in Thread.join() is waiting
    on one of these (for example the TestClient's event-loop thread)."""
    import sys
    import threading
    import traceback
    names = {t.ident: t.name for t in threading.enumerate()}
    me = threading.get_ident()
    lines = []
    for ident, frame in sys._current_frames().items():
        if ident == me:
            continue
        lines.append(f"[thread {names.get(ident, ident)}]")
        for fs in traceback.extract_stack(frame)[-8:]:
            lines.append(f"  {fs.filename}:{fs.lineno} {fs.name}")
    return lines


def pytest_runtest_logreport(report):
    if not _ON_GITHUB:
        return
    _durations.append((report.duration, report.nodeid, report.when))
    if not report.failed:
        return
    path, lineno = report.location[0], report.location[1]
    message = report.longreprtext.strip().splitlines()[-12:] if report.longreprtext else ["failed"]
    # A test killed by --timeout is the most important signal: report it as an error with a
    # longer traceback tail, so it is never lost behind the 10-warning cap.
    text = report.longreprtext or ""
    level = "error" if ("Timeout" in text and "pytest-timeout" in text) else "warning"
    if level == "error":
        # The tail of a timeout traceback is stdlib code; list every frame as file:line so
        # the test and application lines that led to the block are visible.
        frames = []
        for entry in getattr(getattr(report.longrepr, "reprtraceback", None), "reprentries", []) or []:
            loc = getattr(entry, "reprfileloc", None)
            if loc is not None:
                frames.append(f"{loc.path}:{loc.lineno}")
            else:
                frames.append(" ".join(str(entry).split())[:160])
        message = ["frames (outermost first):"] + frames + ["--- tail ---"] + text.strip().splitlines()[-8:]
        message += ["--- other live threads (innermost 8 frames each) ---"] + _thread_stacks()
    print(f"\n::{level} file={path},line={(lineno or 0) + 1},title={_escape(report.nodeid)} ({report.when})::"
          f"{_escape(chr(10).join(message))}", flush=True)


def pytest_terminal_summary(terminalreporter, exitstatus, config):
    if not _ON_GITHUB:
        return
    failed = terminalreporter.stats.get("failed", []) + terminalreporter.stats.get("error", [])
    lines = [f"{len(failed)} failed/errored test(s), exit status {int(exitstatus)}:"]
    lines += [f"  {r.duration:7.1f}s  {r.nodeid} ({r.when})" for r in failed]
    lines.append("Slowest phases:")
    lines += [f"  {d:7.1f}s  {n} ({w})" for d, n, w in sorted(_durations, reverse=True)[:10]]
    print(f"\n::error title=pytest summary::{_escape(chr(10).join(lines))}", flush=True)
