"""Control 37: the release image holds only the OS packages that the service and the local scripts need."""
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DOCKERFILE = (ROOT / "Dockerfile").read_text(encoding="utf-8")
REMOVED = set(re.sub(r"[\\&]", " ", " ".join(re.findall(r"&& remove ((?:[^&]|\\\n)+)", DOCKERFILE))).split())


def test_the_image_starts_from_scratch_so_removed_files_are_really_gone():
    final = DOCKERFILE.split("\nFROM ")[-1]
    assert final.startswith("scratch AS runtime") and "COPY --from=rootfs / /" in final
    assert "USER 10001:10001" in final and "RUN " not in final


def test_unused_packages_are_removed_and_the_tools_of_the_scripts_stay():
    assert {"mount", "login", "passwd", "util-linux", "perl-base", "libsqlite3-0", "ncurses-bin", "apt", "dpkg"} <= REMOVED
    # scripts/local runs these inside the image (model_volume.py, staging_functional.py).
    assert not REMOVED & {"dash", "coreutils", "grep", "sed", "findutils", "libc6", "libssl3t64", "ca-certificates", "tzdata", "libgcc-s1", "libstdc++6"}


def test_findings_are_removed_and_never_hidden():
    """Deleting a record from the package database, or an ignore list, would hide a CVE without fixing it."""
    code = "\n".join(line for line in DOCKERFILE.splitlines() if not line.lstrip().startswith("#"))
    assert "/var/lib/dpkg" not in code
    tracked = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True).stdout.splitlines()
    assert not [f for f in tracked if Path(f).name.startswith((".trivyignore", "trivyignore"))]


def test_the_service_does_not_use_the_removed_standard_modules():
    files = [p for p in (ROOT / "src").rglob("*.py")]
    used = [p.name for p in files if re.search(r"^\s*(?:import|from) (?:sqlite3|readline|curses|_uuid)\b", p.read_text(encoding="utf-8"), re.M)]
    assert len(files) > 100 and used == []
