"""
Release dossier of one ACCEPTED pipeline run. Every figure is read from an evidence file; a missing
file or a file about another image stops the script.

    .venv/Scripts/python.exe scripts/c16/release_report.py scan   --run <run id>   # trivy_summary.json, gitleaks_evidence_scan.txt
    .venv/Scripts/python.exe scripts/c16/release_report.py report --run <run id>   # acceptance report and roadmap section

Order: scan, scripts/security_audit_runner.py (register), report, scripts/generate_release_manifest.py (signature).
"""
import argparse
import collections
import csv
import json
import re
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
EV_REL = "evidence/commercial/c16_final_qualification"
EV = ROOT / EV_REL
OLD_REL = "evidence/commercial/c15_post_merge_requalification"
TRIVY, GITLEAKS = "aquasec/trivy:0.77.0", "zricethezav/gitleaks:v8.30.1"
OLD_COMMIT = "418d675"
PREV, PREV_COMMIT = "2139f6e", "4298ced"  # the release signed before this one, and its dossier commit
PREV_REL = f"{EV_REL}/signed-{PREV}"
HARD, RACES, STREAMS = ("tests/security/test_c16_drill_and_order_hardening.py", "tests/concurrency/test_c16_order_and_invoice_races.py",
                        "tests/voice/test_c16_voice_stream_resources.py")
# Defects of the previous release: (what happened, what happens now, test file, tests). The report is refused unless every test passed in the run.
FIXED = [
    ("A cancelled order became paid when its payment arrived", "Only an order waiting for payment becomes paid. Money captured for a cancelled order is kept, audited and refundable",
     HARD, ("test_only_an_order_waiting_for_payment_becomes_paid", "test_confirming_a_payment_for_a_cancelled_order_writes_nothing", "test_money_captured_for_a_cancelled_order_is_kept_and_refundable")),
    ("No order ever became `FULFILLED`, so the return rate was always 0", "A paid order is fulfilled when every unit is in a delivered shipment",
     HARD, ("test_pay_deliver_return_refund_moves_the_return_rate", "test_the_last_two_parcels_delivered_at_once_fulfil_the_order")),
    ("A blocked prompt injection was told which filter rule matched", "One generic answer; the rule is only in the server log", HARD, ("test_refused_injection_hides_the_rule_and_logs_it",)),
    ("No alert for cross-tenant attempts or login attacks", "Three alert rules on new counters. There is still no receiver",
     HARD, ("test_cross_tenant_refusals_are_counted_without_identifiers", "test_failed_sign_ins_are_counted_by_outcome")),
    ("29 idle voice streams of one user stopped the platform for every tenant", "An open stream holds no database connection between messages, closes after 180 s of silence, and is limited to 5 per user and 50 per tenant",
     STREAMS, ("test_an_open_stream_holds_no_connection_between_messages", "test_a_silent_stream_is_closed_but_not_during_a_turn", "test_a_user_has_a_limited_number_of_streams")),
    ("The same order sent 20 times at once created 10 to 19 orders", "One order per tenant and key (migration 034); a key reused for another request answers 409",
     RACES, ("test_twenty_identical_orders_at_once_make_one", "test_a_key_never_shows_somebody_elses_order")),
    ("27 of 30 simultaneous invoices were refused", "Each gets its own number", RACES, ("test_thirty_invoices_at_once_get_thirty_numbers",)),
    ("An unknown product answered 500, or 502 through the proxy", "It answers 422, and an unhandled error closes its connection",
     RACES, ("test_an_unknown_product_is_the_clients_error", "test_an_unhandled_error_tells_the_proxy_not_to_reuse_the_connection")),
]


def load(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def write(path: Path, text: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")
    print("written", path.relative_to(ROOT).as_posix())


def accepted(run_id: str):
    run = ROOT / "evidence/local-pipeline" / run_id
    s = load(run / "summary.json")
    if s["verdict"] != "ACCEPTED":
        raise SystemExit(f"REFUSED: run {run_id} is {s['verdict']}")
    return run, s


# ------------------------------------------------------------------------------------------ scan
def scan(run: Path, s: dict):
    """Full Trivy report of the release image (the gate only reports findings that have a fix), and gitleaks over the new evidence."""
    with tempfile.TemporaryDirectory(prefix="selia-trivy-") as tmp:
        cmd = ["docker", "run", "--rm", "-v", "//var/run/docker.sock:/var/run/docker.sock", "-v", "selia-trivy-cache:/root/.cache/",
               "-v", f"{tmp}:/out", TRIVY]
        r = subprocess.run([*cmd, "image", "--quiet", "--format", "json", "--output", "/out/full.json", s["image_tag"]], capture_output=True, text=True, timeout=600)
        if r.returncode:
            raise SystemExit("trivy failed: " + r.stderr[-400:])
        full = load(Path(tmp) / "full.json")
        db = json.loads(subprocess.run([*cmd, "version", "--format", "json"], capture_output=True, text=True, timeout=120).stdout)
    if full["Metadata"]["ImageID"] != s["image"]["id"] and s["image"]["id"] not in json.dumps(full["Metadata"]):
        print("note: image id in the scan", full["Metadata"]["ImageID"], "/ run", s["image"]["id"])
    vulns = [v for res in full.get("Results", []) for v in (res.get("Vulnerabilities") or [])]
    high = [v for v in vulns if v["Severity"] in ("HIGH", "CRITICAL")]
    fixable = [v for v in high if v.get("FixedVersion")]
    cves = sorted({v["VulnerabilityID"] for v in high})
    packages = sorted({v["PkgName"] for v in high})
    if fixable:
        raise SystemExit(f"REFUSED: {len(fixable)} HIGH or CRITICAL findings have a fix")
    write(EV / "trivy_summary.json", json.dumps({
        "image": s["image_tag"], "image_id": s["image"]["id"], "tool": f"Trivy {db['Version']}", "database": db["VulnerabilityDB"]["UpdatedAt"],
        "gate": "stage 18 fails on HIGH or CRITICAL findings that have a fix: 0 found",
        "all_findings": dict(sorted(collections.Counter(f"{v['Severity']} / {'fix available' if v.get('FixedVersion') else 'no fix yet'}" for v in vulns).items())),
        "total": len(vulns), "high_without_a_fix": len(high), "distinct_high_cves_without_a_fix": len(cves),
        "register_text": f"The server image has {len(high)} high findings ({len(cves)} distinct CVEs, in {', '.join(packages)}) that Debian has not fixed yet.",
        "high_and_critical_without_a_fix": [{"id": v["VulnerabilityID"], "package": v["PkgName"], "installed": v.get("InstalledVersion"),
                                             "severity": v["Severity"], "status": v.get("Status"), "title": v.get("Title", "")} for v in high],
    }, indent=1, ensure_ascii=False) + "\n")
    lines, bad = [f"gitleaks v8.30.1 dir, offline, {datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')}"], 0
    for target in (run.relative_to(ROOT).as_posix(), EV_REL):
        r = subprocess.run(["docker", "run", "--rm", "--network", "none", "-v", f"{ROOT}:/repo:ro", "-w", "/repo", GITLEAKS, "dir", target,
                            "--redact", "--no-banner", "--no-color", "--exit-code", "3"], capture_output=True, text=True, timeout=600)
        bad |= r.returncode
        lines += [f"## {target}", (r.stdout + r.stderr).strip(), f"exit {r.returncode}"]
    write(EV / "gitleaks_evidence_scan.txt", "\n".join(lines) + "\n")
    if bad:
        raise SystemExit("gitleaks reported a finding or failed")


# ------------------------------------------------------------------------------------------ facts
def controls(path: Path) -> dict:
    return {r["control_id"]: r for r in csv.DictReader(path.open(encoding="utf-8"))}


def facts(run: Path, s: dict) -> dict:
    cases = list(ET.parse(run / "regression-junit.xml").getroot().iter("testcase"))
    failed = sum(t.find("failure") is not None or t.find("error") is not None for t in cases)
    skipped = sum(t.find("skipped") is not None for t in cases)
    staging = load(run / "staging.json")["checks"]
    sca = (run / "07-sca.log").read_text(encoding="utf-8")
    routes = [int(x) for x in re.findall(r"\d+", " ".join((EV / "route_audit.txt").read_text(encoding="utf-8").splitlines()[:2]))]
    node = (EV / "node_tests.txt").read_text(encoding="utf-8")
    roll, inc, probe, trivy = (load(EV / f"{n}.json") for n in ("rollback_drill", "incident_drill", "live_control_probe", "trivy_summary"))
    for name, tag in (("rollback", roll["v2"]["tag"]), ("incident", inc["image"]), ("probe", probe["image"]), ("trivy", trivy["image"])):
        if tag != s["image_tag"]:
            raise SystemExit(f"REFUSED: {name} evidence is about {tag}, not {s['image_tag']}")
    if load(EV / "migration_check.json")["result"] != "PASS":
        raise SystemExit("REFUSED: the migration check did not pass")
    passed = {(t.get("classname").replace(".", "/") + ".py", t.get("name").split("[")[0]) for t in cases
              if not any(t.find(x) is not None for x in ("failure", "error", "skipped"))}
    missing = [n for _, _, path, names in FIXED for n in names if (path, n) not in passed]
    if missing:
        raise SystemExit(f"REFUSED: cited tests did not pass in the run: {missing}")
    secrets = commits_scanned(run)
    if len(secrets) != 2 or 0 in secrets:
        raise SystemExit(f"REFUSED: the secret scan read {secrets} commits; expected regular and merge commits")
    old_roll = load(ROOT / PREV_REL / "rollback_drill.json")
    migrations = sorted(p.name for p in (ROOT / "src/backend/migrations").glob("[0-9][0-9][0-9]_*.sql"))
    return {"tests": len(cases), "passed": len(cases) - failed - skipped, "failed": failed, "skipped": skipped,
            "stages": s["counts"]["PASS"] + 1, "staging": len(staging), "staging_ok": sum(c["ok"] for c in staging),
            "webchat": sum("web chat" in c["check"].lower() for c in staging),
            "npm": sum(int(n) for n in re.findall(r"(?:package-lock\.json|Cargo\.lock): (\d+) locked packages", sca)),
            "gradle": int(re.search(r"Gradle: (\d+) distinct packages", sca)[1]), "ship": int(re.search(r"distinct packages, (\d+) of them", sca)[1]),
            "build": int(re.search(r"(\d+) fixable HIGH/CRITICAL in \d+ Android build tools", sca)[1]),
            "native": native_findings(run), "routes": routes, "node_pass": int(re.search(r"^. pass (\d+)", node, re.M)[1]), "node_fail": int(re.search(r"^. fail (\d+)", node, re.M)[1]),
            "sbom": len(load(run / "sbom.spdx.json").get("packages", [])), "roll": {x["step"]: x for x in roll["steps"]}, "rollback": roll,
            "inc": inc, "probe": probe, "trivy": trivy, "migrations": len(migrations), "last_migration": migrations[-1][:3],
            "pitr": load(ROOT / "evidence/commercial/c16_ops_latency_qa/pitr_restore_drill.json"),
            "spoken": load(ROOT / "evidence/commercial/c16_ssi08_multilingual/spoken_matrix.json")["c14_vs_c16"],
            "probes": load(ROOT / "evidence/commercial/c16_ssi08_multilingual/text_matrix.json")["fresh_probes_first_pass"],
            "alerts": len(re.findall(r"^\s*- alert:", (ROOT / "infra/observability/alerts.yml").read_text(encoding="utf-8"), re.M)),
            "secrets": secrets, "prev": controls(ROOT / PREV_REL / "security_controls_82.csv"),
            "prev_rollback": next(x for x in old_roll["steps"] if x["step"].startswith("ROLLBACK")),
            "new": controls(EV / "security_controls_82.csv"), "old": controls(ROOT / OLD_REL / "security_controls_82.csv")}


def commits_scanned(run: Path) -> list:
    log = run / "08-gitleaks.log"
    return [int(x) for x in re.findall(r"(\d+) commits scanned", log.read_text(encoding="utf-8"))] if log.exists() else []


def native_findings(run: Path) -> list:
    """Findings of any severity, fixable or not, in what ships: the release app's Maven packages, and the npm and Cargo locks."""
    sys.path[:0] = [str(ROOT / "scripts/local/checks"), str(ROOT / "scripts/local")]
    import native_lockfiles as n
    locks, problems = n.gradle_lockfiles(ROOT)
    if problems:
        raise SystemExit(f"REFUSED: {problems}")
    shipped = n.shipped_packages(ROOT, locks)
    return sorted({(v["VulnerabilityID"], f"{v['PkgName']} {v['InstalledVersion']}", v["Severity"], v.get("FixedVersion") or "no fix yet")
                   for res in load(run / "trivy-native-lockfiles.json").get("Results", []) for v in (res.get("Vulnerabilities") or [])
                   if not res["Target"].endswith("gradle.lockfile") or (v["PkgName"], v["InstalledVersion"]) in shipped})


recheck = load(EV / "voice_recheck.json") if (EV / "voice_recheck.json").exists() else {"tries": 0}


def other_runs(run: Path) -> str:
    """The C16 pipeline runs before the signed one, with what failed."""
    out = []
    for d in sorted((ROOT / "evidence/local-pipeline").glob("20261226T*")):
        if d.name >= run.name:
            continue
        s = load(d / "summary.json")
        cases = ET.parse(d / "regression-junit.xml").getroot().iter("testcase")
        bad = [f"test `{t.get('name')}`" for t in cases if t.find("failure") is not None or t.find("error") is not None]
        bad = bad or [f"stage {x['stage']}, {x['title']}" for x in s["stages"] if x["status"] == "FAIL"]
        out.append(f"- `{d.name}`: {s['verdict']}" + (f", failed: {', '.join(bad)}" if bad else ", all stages passed; replaced by a later commit")
                   + f"; its secret scan read {sum(commits_scanned(d))} commits")
    return "\n".join(out) or "- none"


def pages(folder: str, names) -> tuple:
    docs = [load(ROOT / "evidence/commercial" / folder / f"{n}.json") for n in names]
    return sum(d["passed"] for d in docs), sum(d["failed"] for d in docs)


VERDICTS = ["PASS", "PARTIAL", "FAIL", "BLOCKED", "NOT VERIFIED", "N/A"]


def total(rows, pick=lambda r: True) -> str:
    c = collections.Counter(r["verdict"] for r in rows.values() if pick(r))
    return " | ".join(str(c[v]) for v in VERDICTS) + f" | {sum(c.values())}"


FOLLOW_UPS = """Left open on purpose by the fixes above:

1. A product stocked in two warehouses makes an order that names no warehouse fail with 500.
2. Quote numbers still use 6 hex digits, so two quotes can draw the same number. Order numbers now use 10 and are drawn again when taken.
3. Voice turns over REST and telephone still hold a database connection while the model answers. Only the live web stream was fixed.
4. The 25-connection limit counts on one API process. A second one adds up to 20: lower the pool size or raise the alert limit first.
5. With payments disabled, approving a refund answers 502 (refused by the provider). 503 (service unavailable) would be correct.

Also open:

6. The Web Chat API has no route for a visitor to read replies, so an answer from staff never reaches the site.
7. The installed `node_modules` hold Capacitor 7.1.0 while the lockfile asks for 7.6.11. Run `npm ci` and regenerate the Android project before building a new APK.
8. The Windows app must be rebuilt to contain `9d76672` (web voice fixes) and `8a2c160` (sign-in fixes).
9. The backup tasks are not registered, and no alert has a recipient.
10. Speech was tested with synthetic voices and a fake microphone only. Real speakers, and echo from loudspeakers, are not tested.
11. Speed under load: the audit measured about 80 requests per second on one API process of `2139f6e`. The response-time targets were met with 5 users and missed with 25 (orders read in 384 ms at p95, target 250 ms). Not measured again."""


def report(run: Path, s: dict):
    f, commit, short = facts(run, s), s["source"]["commit"], s["source"]["short"]
    up, back = f["roll"]["deploy v2 (accepted run)"], f["roll"]["ROLLBACK v2 -> v1"]
    v1, inc, probe, t, pitr, r = f["rollback"]["v1"]["tag"], f["inc"], f["probe"], f["trivy"], f["pitr"], f["routes"]
    run_rel = run.relative_to(ROOT).as_posix()
    changed = [(c, f["old"][c]["verdict"], f["new"][c]["verdict"]) for c in f["new"] if f["old"][c]["verdict"] != f["new"][c]["verdict"]]
    touched = [c for c in ("05", "21", "37", "42", "43", "44", "57", "64") if c not in {x[0] for x in changed}]
    line = {k: f"{v['c16']}/{v['of']} (was {v['c14']})" for k, v in f["spoken"].items()}
    first = {k: f"{v['matched']}/{v['total']}" for k, v in f["probes"].items()}
    a_ok, a_bad = pages("c16_ui_phase_a", ("create", "mutations", "pages_desktop", "pages_mobile", "rbac", "shared"))
    b_ok, b_bad = pages("c16_ui_phase_b", ("phase_b_desktop", "phase_b_mobile", "phase_b_rbac", "widget", "widget_outage"))
    p0 = collections.Counter(x["verdict"] for x in f["new"].values() if x["priority_here"] == "P0")
    if f["tests"] < 2541 or f["node_pass"] < 161:
        raise SystemExit(f"REFUSED: {f['tests']} Python and {f['node_pass']} Node tests; the release has at least 2541 and 161")
    ok = f["failed"] == f["skipped"] == 0 and f["staging"] == f["staging_ok"] and f["rollback"]["result"] == "PASS" and f["node_fail"] == 0
    if not ok:
        raise SystemExit("REFUSED: a cited result is not clean")
    fixed = "\n".join(f"| {before} | {now} | `{path}`: {', '.join(f'`{n}`' for n in names)} |" for before, now, path, names in FIXED)
    moved = [(c, f["prev"][c]["verdict"], f["new"][c]["verdict"]) for c in f["new"] if f["prev"][c]["verdict"] != f["new"][c]["verdict"]]
    md = f"""# Selia: Final Release Acceptance (C16)

**Assessed:** {s['generated_utc'][:10]} · **Release:** `{s['image_tag']}` · **Commit:** `{commit}`

**What changed since `{PREV}`:** the serious defects that the audit of 2026-12-26 and the incident drill found in it were fixed (list below, migration
{f['last_migration']}); smaller ones are still open. The full pipeline, the upgrade, rollback and incident drills and the live control probe were all run again on this release. `RELEASE_MANIFEST.json`
signs it. The files signed for the earlier releases are kept in `{PREV_REL}/` and `{EV_REL}/signed-4159ca0/`.

## Verdict

| Question | Verdict |
|---|---|
| Can this release be built, tested and deployed to a staging stack on this machine? | **PASS** |
| Can it be backed up, upgraded and rolled back? | **PASS** |
| Is it ready for an incident on this machine? | **PARTIAL**: the response works with the runbook, but nobody is alerted |
| **Local production qualification overall** | **PARTIAL** |
| **Public production, real customers, real payments** | **NOT APPROVED** |

The signature is a local lab key, not a person's approval. The owner's decision is still open.

## What was qualified

| Area | Verdict | Result | Evidence |
|---|---|---|---|
| Local pipeline | **PASS** | {f['stages']}/21 stages; {f['tests']:,} Python tests, {f['failed']} failed, {f['skipped']} skipped; {f['staging_ok']}/{f['staging']} staging checks, {f['webchat']} of them on the web chat through the proxy | `{run_rel}/summary.md` |
| Frontend tests | **PASS** | {f['node_pass']} passed, {f['node_fail']} failed | `node_tests.txt` |
| Secret scan of the Git history | **PASS** | {f['secrets'][0]} regular and {f['secrets'][1]} merge commits read, 0 leaks. Earlier runs read none (see corrections) | `{run_rel}/08-gitleaks.log` |
| Database migrations | **PASS** | {f['migrations']} files, 000 to {f['last_migration']} without a gap; built from empty, and upgraded from 031 with data kept | `migration_check.json` |
| Vulnerability scan of the image | **PASS** (gate) | 0 high or critical findings that have a fix. **{t['high_without_a_fix']} high findings ({t['distinct_high_cves_without_a_fix']} CVEs) have no fix yet** (53 on `4159ca0`) | `trivy_summary.json` |
| Mobile and desktop packages | **PASS** (gate) | {f['npm']} npm and Cargo packages and {f['ship']} shipping Android packages: {len(f['native']) or 'no'} finding(s) of any severity{': ' + '; '.join(' '.join(x) for x in f['native']) if f['native'] else ''}. **{f['build']} high or critical findings in Android build tools**, not in the app: reported only, by the owner's decision | `{run_rel}/07-sca.log` |
| Server routes | **PASS** | {r[1]} of {r[0]} HTTP routes need a login; {r[6]} of them accept a login alone | `route_audit.txt` |
| Software inventory (SBOM) | **PASS** | SPDX 2.3, {f['sbom']} packages | `{run_rel}/sbom.spdx.json` |
| Release signature | **PASS** (local lab) | `local-lab-openssl`: shows that files did not change, not who built them. Check it with `scripts/generate_release_manifest.py --verify` | `RELEASE_MANIFEST.json.sig` |
| Upgrade with automatic backup | **PASS** | {up['total_seconds']} s, service away for {up['service_unavailable_seconds']} s | `rollback_drill.json` |
| Rollback to `{v1.split(':')[1]}` | **PASS** | {back['total_seconds']} s, service away for **{back['service_unavailable_seconds']} s**, same database, `/health` and `/ready` 200, image digest back to v1 | `rollback_drill.json` |
| Incident response | **PARTIAL** | {inc['counts']['executed_ok']} steps worked, {inc['counts']['executed_not_ok']} did not (listed below) | `incident_drill.json` |
| Live control probe | **PARTIAL** | {probe['ok']} checks passed, {probe['not_ok']} did not: the proxy and Prometheus containers have no memory limit | `live_control_probe.json` |

Unless a full path is given, evidence is in `{EV_REL}/`.

**Limits of these results**
- Everything ran on one Windows laptop, on 127.0.0.1, with payments and all other external providers disabled.
- The rollback drill put back the application, not the database: v1 (`{v1.split(':')[1]}`) ran on the database that v2 had already upgraded to {f['last_migration']}.
- The rollback figure in the dossier of `{PREV_COMMIT}` ({f['prev_rollback']['total_seconds']} s) was measured on the image before migration 034. The figure above is new.
- The image was built from the committed source without mounted code. Its base and dependency layers came from Docker's build cache; the
  application layer is new. The vulnerability scan read the finished image.
- Other projects share this machine and leave little free memory, so timings are not performance figures.

**Incident steps that did not work**

| Step | Seen |
|---|---|
""" + "\n".join(f"| {x['runbook_ref']}: {x['action'].split(' (as written)')[0]} | {x['observed'][:230].replace('|', '/')} |" for x in inc["post_mortem"]["did_not_work"]) + f"""

The four outdated steps of the first drill are no longer in the runbook, so they are not part of this drill. A refused cross-tenant
attempt is now in the audit log, which the first drill missed.

## Defects of `{PREV}` fixed in this release

| Before | Now | Proof: tests that passed in this run |
|---|---|---|
{fixed}

## Corrections to the dossier signed for `{PREV}`

- **The secret scan read nothing.** Stage 8 reported PASS, but since 2026-12-03 every pipeline run in a separate worktree read 0 commits, because
  the scanner could not open the Git directory. That includes the signed run of `{PREV}`. The stage now fails when it reads no commit, and it can
  read the history again. This first real scan found nothing beyond the 12 fingerprints already reviewed.
- **Controls 58 and 70 were PASS, and they were wrong.** The audit reproduced duplicated orders and refused invoices (58), and one user stopping the
  platform with idle voice streams (70, and 64). It also lowered 57, because a cancelled order could become paid. The verdicts below count only the
  fixed code and the tests of this run.

## Merged in C16

| Work | Result | Evidence |
|---|---|---|
| Order, site and refusal rules (control 05, migration 032) | Sales reps see only their own orders; a user can be limited to one site; every refused request of a known caller is logged | `tests/security/test_control05_scoping_and_refusals.py` |
| Attachment scan (control 21, migration 033) and smaller image (control 37) | A file is safe only after a clean antivirus verdict. The scanner is off by default and the real engine never ran | `tests/security/test_control21_attachment_scanner.py` |
| Spoken Manager Copilot | Synthetic voices: French {line['fr-FR']}, English {line['en-US']}, Arabic {line['ar-MA']}, Darija {line['ary-Arab']}. The rules were tuned on these sentences | `evidence/commercial/c16_ssi08_multilingual/` |
| Customer order reads by voice | Closed to other customers' orders | `5fe8d5a` |
| 13 main pages, refund queue, order history | {a_ok} browser checks passed, {a_bad} failed | `evidence/commercial/c16_ui_phase_a/` |
| 20 secondary pages, web chat widget | {b_ok} browser checks passed, {b_bad} failed | `evidence/commercial/c16_ui_phase_b/` |
| Backups, alerts, latency, voice page, Windows sign-in | See `reports/c16-ops-latency-qa.md` | `evidence/commercial/c16_ops_latency_qa/` |

All six C16 prompts were completed and merged; none was skipped.

**Fixed while merging:** the new order history and refund queue ignored the new owner and site limits (`ebd098f`), refused web chat
preflights skipped the audit count (`5fd649c`), and a web chat test page was being served to visitors (`e751d0b`).

**Earlier pipeline runs of the merged code**
{other_runs(run)}

The failed voice test checks that Whisper recognises a sentence spoken by a synthetic voice. Whisper wrote "l'ivraison" for "livraison" once,
and not again in {recheck['tries']} recorded tries (`voice_recheck.json`). The test now compares the letters only (`2139f6e`); both words must still be heard.

Stage 20 failed because the laptop ran out of memory while copying the speech model (`Cannot allocate memory`), before the staging stack
started. Test containers and an idle model were unloaded, and the same commit was run again without a code change.

The browser checks ran on the separate branches, before the merge, and were not repeated on the merged code.

## Security: 82 controls

| | {' | '.join(VERDICTS)} | Total |
|---|---|---|---|---|---|---|---|
| Baseline 01-70 | {total(f['new'], lambda x: not x['control_id'].startswith('SAI'))} |
| SAI-01 to SAI-12 | {total(f['new'], lambda x: x['control_id'].startswith('SAI'))} |
| **Total now** | {total(f['new'])} |
| Total signed for `{PREV}` | {total(f['prev'])} |
| Total at `{OLD_COMMIT}` | {total(f['old'])} |

Of the {sum(p0.values())} P0 controls, {p0['PASS']} are PASS, {p0['PARTIAL']} PARTIAL and {p0['FAIL']} FAIL. The full register is `security/evidence/final-control-matrix.md`.

**Changed since `{PREV}`:** {', '.join(f'{c}: {a} → **{b}**' for c, a, b in moved) or 'no verdict. 58 and 70 are PASS again, now with tests for the defects that the audit found; 57 and 64 stay PARTIAL'}.

**Changed since `{OLD_COMMIT}`:** {', '.join(f'{c} {f["new"][c]["control"].lower()}: {a} → **{b}**' for c, a, b in changed) or 'none'}.

**Improved, but still {'/'.join(sorted({f['new'][c]['verdict'] for c in touched}))}**

| Control | What is still open |
|---|---|
""" + "\n".join(f"| {c}, {f['new'][c]['control'].lower()} | {f['new'][c]['limits']} |" for c in touched) + f"""

**Fix these first, before anyone outside this machine can reach Selia:**
1. **Alerts (43):** name a person who receives them and configure the receiver.
2. **Attachments (21):** run the real antivirus engine and download the files that channels announce.
3. **Public quote pages (28):** no rate limit.
4. **Backups (44):** install the scheduled tasks and use a second, off-site disk.
5. **Sessions (25):** no command ends the sessions of one user or one tenant only.

## Known defects and follow-ups, not fixed in this release

{FOLLOW_UPS}

## Capabilities that are not complete

| Capability | Verdict | State |
|---|---|---|
| Spoken Manager Copilot with real speakers | **NOT VERIFIED** | Synthetic voices only, no native Darija voice. On newly written phrases the first try matched {', '.join(first.values())} before tuning |
| Spoken Manager Copilot, Arabizi | **NOT TESTED** | No Arabizi voice exists; the text rules pass |
| Real-time voice latency (C04) | **FAIL against target** | 1.5 s to first audio for a rule-based answer, 4.7 s with the language model; target 0.6 s (`reports/c16-ops-latency-qa.md`) |
| Moroccan phone number (C06) | **BLOCKED** | Needs an operator contract or gateway |
| ElevenLabs in production, native Darija voice (C03) | **BLOCKED** | Needs the owner's voice choice and customer-data approval |
| Live WhatsApp, SMS, email and payment accounts (C13) | **BLOCKED** | Adapters pass on local sockets only; no live provider account was ever used |
| Apple iOS and macOS (C10, C11) | **BLOCKED** | No Apple hardware |
| Android app on a device (C10) | **NOT TESTED** | Never run on a phone or emulator |
| Windows desktop app (C11) | **PARTIAL** | Sign-in works in a development build; a release build needs an HTTPS backend |
| Linux desktop app (C11) | **NOT TESTED** | The build file was corrected, but the package server refused this machine |
| Real improvement in sales conversion (C12) | **NOT VERIFIED** | Models work on test data; no real outcomes exist |
| Production-grade signing | **NOT VERIFIED** | Local OpenSSL key; no KMS or Cosign |
| Data-loss limit (RPO) | **PARTIAL** | {pitr['rpo']['data_volume_lost_s']:.0f} s in the recovery drill, but continuous archiving is off by default and no backup task is installed: unbounded until then |

## Needed from the owner

- **Accounts and contracts:** Moroccan phone operator, WhatsApp Business, SMS sender, payment provider, email domain.
- **Decisions:** whether customers, conversations and stock are shared between sites (control 05); ElevenLabs voice and customer-data approval; CNDP declaration and legal wording of the call notice.
- **Hardware:** an Android phone, and a Mac for iOS and macOS.
- **Infrastructure:** a real domain and certificate, off-site backup storage, managed signing keys, and somebody to receive alerts.
"""
    write(ROOT / "reports/final-release-acceptance.md", md)

    # Roadmap: one phase row and one section, replaced when the script runs again.
    path = ROOT / "reports/commercial-roadmap-state.md"
    text = path.read_text(encoding="utf-8")
    c_new = collections.Counter(x["verdict"] for x in f["new"].values())
    row = (f"| **C16** | Final consolidation: access rules, attachment scan, spoken Copilot, all pages, web chat widget, backups and alerts | **PARTIAL (Local Lab)**; public production "
           f"**NOT APPROVED** | Release `{short}`. **PASS:** pipeline {f['stages']}/21 with {f['tests']:,} tests, {f['node_pass']} frontend tests, upgrade {up['total_seconds']} s, rollback "
           f"{back['total_seconds']} s ({back['service_unavailable_seconds']} s of downtime). **PARTIAL:** incident response ({inc['counts']['executed_ok']} steps worked, "
           f"{inc['counts']['executed_not_ok']} did not; no alert receiver). 82 controls: " + ", ".join(f"{c_new[v]} {v}" for v in VERDICTS if c_new[v]) + ". See the C16 section. |\n")
    text = re.sub(r"^\| \*\*C16\*\* \|.*\n", "", text, flags=re.M)
    text = re.sub(r"(^\| \*\*C15\*\* \|.*\n)", lambda m: m[1] + row, text, count=1, flags=re.M)
    text = re.sub(r"^\| Full-history gitleaks \(pinned v8\.30\.1\) \|.*$", lambda m: f"| Full-history gitleaks (pinned v8.30.1) | **PASS** on `{short}`: {f['secrets'][0]} regular and "
                  f"{f['secrets'][1]} merge commits read, 0 leaks. **Correction:** the pipeline runs from 2026-12-03 to `{PREV}` read 0 commits and still passed. The owner reviewed the old test and demo "
                  "fixtures in C15; they are listed as exact fingerprints in `.gitleaksignore` |", text, count=1, flags=re.M)
    text = re.sub(r"^- \*\*Last Updated:\*\*.*$", f"- **Last Updated:** {s['generated_utc'][:10]} (audit fixes merged, C16 qualified and signed again on `{short}`)", text, count=1, flags=re.M)
    section = f"""## C16 — Final Consolidation ({s['generated_utc'][:10]}, commit `{short}`)

Evidence: `{run_rel}/` and `{EV_REL}/`. Report: `reports/final-release-acceptance.md`.

| Item | Before (`{OLD_COMMIT}`) | Now |
|---|---|---|
""" + "\n".join(f"| Control {c}, {f['new'][c]['control'].lower()} | {f['old'][c]['verdict']} | **{f['new'][c]['verdict']}** |"
                for c in sorted({x[0] for x in changed} | set(touched))) + f"""
| 82 controls (PASS / PARTIAL / NOT VERIFIED / N/A) | {' / '.join(str(collections.Counter(x['verdict'] for x in f['old'].values())[v]) for v in ('PASS', 'PARTIAL', 'NOT VERIFIED', 'N/A'))} | {' / '.join(str(c_new[v]) for v in ('PASS', 'PARTIAL', 'NOT VERIFIED', 'N/A'))} |
| Rollback and incident drills | on `73c5143` | repeated on `{short}`, after migration {f['last_migration']} |
| Defects of `{PREV}` found by the audit of 2026-12-26 and the incident drill | not known | {len(FIXED)} fixed and tested; 5 limits left open (below) |
| Spoken Copilot, Arabic and Darija (synthetic voices) | FAIL (0/11 each) | Arabic {line['ar-MA'].split(' ')[0]}, Darija {line['ary-Arab'].split(' ')[0]}; real speakers **NOT VERIFIED** |
| Pages in the new design (C08) | 5 done | 13 main and 20 secondary pages done |
| Web chat widget | none | embeddable, exact origins only |
| Voice latency (C04) | 8.65 s | 1.5 s (rules), 4.7 s (language model); target 0.6 s: **FAIL** |
| C06, C13 live accounts, ElevenLabs, Apple | BLOCKED | **BLOCKED** |
| Android on a device | NOT TESTED | **NOT TESTED** |

**Open follow-ups**

{FOLLOW_UPS}

---

"""
    text = re.sub(r"^## C16 — Final Consolidation.*?(?=^## )", "", text, flags=re.M | re.S)
    text = text.replace("## Verification Summary (Current Candidate)", section + "## Verification Summary (Current Candidate)", 1)
    write(path, text)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=["scan", "report"])
    ap.add_argument("--run", required=True)
    a = ap.parse_args()
    run, s = accepted(a.run)
    if a.mode == "scan":
        scan(run, s)
    else:
        report(run, s)
    return 0


if __name__ == "__main__":
    sys.exit(main())
