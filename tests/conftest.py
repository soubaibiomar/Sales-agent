"""
Shared pytest hooks.

On GitHub Actions, every failing or erroring test is also printed as a workflow command
(`::error ...::`), which GitHub turns into a check-run annotation. Annotations are readable
through the public REST API without signing in, unlike raw job logs, so CI failures can be
diagnosed from outside the GitHub UI. Outside GitHub Actions this file changes nothing.
"""
import os


def _escape(text: str) -> str:
    return text.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def pytest_runtest_logreport(report):
    if os.environ.get("GITHUB_ACTIONS") != "true" or not report.failed:
        return
    path, lineno = report.location[0], report.location[1]
    message = report.longreprtext.strip().splitlines()[-12:] if report.longreprtext else ["failed"]
    print(f"\n::error file={path},line={(lineno or 0) + 1},title={_escape(report.nodeid)} ({report.when})::"
          f"{_escape(chr(10).join(message))}", flush=True)
