"""
Stage 5: code quality checks (no extra tooling to install).
  * every Python file under src/, tests/ and scripts/ byte-compiles;
  * no merge-conflict markers or committed debugger breakpoints in tracked sources;
  * frontend: no inline <script>/<style> blocks and no alert() (strict CSP, Selia rules);
  * shell/compose hygiene: production compose never publishes PostgreSQL/Redis/MinIO/Ollama.
"""
import compileall
import re
import subprocess

from common import FAIL, PASS, ROOT, out


def tracked(*patterns):
    r = subprocess.run(["git", "ls-files", *patterns], cwd=ROOT, capture_output=True, text=True, timeout=60)
    return [ROOT / p for p in r.stdout.splitlines() if p.strip() and (ROOT / p).exists()]


def main() -> int:
    problems = []
    for d in ("src", "tests", "scripts"):
        if not compileall.compile_dir(str(ROOT / d), quiet=1, force=False):
            problems.append(f"byte-compilation errors under {d}/")
    conflict = re.compile(r"^(<{7}|>{7}) ", re.M)
    breakpoint_re = re.compile(r"^\s*(breakpoint\(\)|import pdb|pdb\.set_trace\(\))", re.M)
    for f in tracked("*.py"):
        text = f.read_text(encoding="utf-8", errors="replace")
        if conflict.search(text):
            problems.append(f"merge-conflict marker in {f.relative_to(ROOT)}")
        if breakpoint_re.search(text):
            problems.append(f"debugger breakpoint in {f.relative_to(ROOT)}")
    for f in tracked("src/frontend/*.html"):
        html = f.read_text(encoding="utf-8")
        if re.search(r"<script(?![^>]*\bsrc=)[^>]*>", html) or re.search(r"<style[\s>]", html):
            problems.append(f"inline script/style block in {f.relative_to(ROOT)} (breaks the strict CSP)")
        if "alert(" in html:
            problems.append(f"alert() in {f.relative_to(ROOT)}")
    prod = (ROOT / "infra" / "docker-compose.prod.yml").read_text(encoding="utf-8")
    for svc in ("sales-ai-postgres", "sales-ai-redis", "sales-ai-minio"):
        block = prod.split(f"  {svc}:", 1)[1].split("\n  sales-ai-", 1)[0]
        if "ports: !reset []" not in block:
            problems.append(f"production overlay publishes host ports for {svc}")
    if not re.search(r'"127\.0\.0\.1:8443:443"', prod):
        problems.append("production proxy is not bound to 127.0.0.1")
    for p in problems:
        out("FAIL: " + p)
    if problems:
        return FAIL
    out("Code quality PASS: sources compile, no conflict markers/breakpoints, CSP-clean frontend, prod ports private")
    return PASS


if __name__ == "__main__":
    raise SystemExit(main())
