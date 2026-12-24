# C16: backups and recovery, alerting, voice latency, platform checks

Branch `feat/c16-ops-latency-qa`, from `418d675`. Local only. No database migration was added.
Evidence: `evidence/commercial/c16_ops_latency_qa/`. Laptop: i7-13620H, RTX 4060 8 GB, 16 GB RAM, shared with other
projects' containers and test runs during this work.

| Area | Result |
| --- | --- |
| Scheduled encrypted backups | **PASS** as scripts. **Not installed**: registering the tasks is the owner's step |
| Point-in-time recovery, measured data loss | **PASS** |
| Alert rules and dashboard | **PASS** as configuration. **Nobody is notified yet**: no Alertmanager receiver exists |
| Voice latency (C04) | Improved, still **FAIL** against the 600 ms target |
| Web voice page (C09) | **PASS** with a fake microphone, after fixing two defects. A real microphone next to real speakers: **NOT TESTED** |
| Windows app (C11) | **PARTIAL**: the window works; its security policy blocks the backend, so sign-in cannot work |
| Android app (C10) | **NOT VERIFIED**: no device, no emulator image |
| Linux app | **PARTIAL**: the build file could not have worked; fixed, full compile not run |

## 1. Recovery drill

`python scripts/c16/pitr_restore_drill.py` (`pitr_restore_drill.json`). Throwaway containers, `archive_timeout` 60 s,
WAL shipped every 60 s, one commit every 100 ms, the server killed 52.1 s after the last archive switch.

| Recovery | Data lost | Recovery time | Checks |
| --- | --- | --- | --- |
| Database volume lost | 52.13 s (491 of 1,045 commits) | 4.17 s | 93 tables equal, no gap in the surviving commits, 90 forced-RLS tables and policies equal |
| Whole machine lost | 52.13 s in this run | 4.97 s | same |
| Just before an accidental `DELETE` | nothing before the chosen time | 4.94 s | the 50 deleted rows are back |

- Worst case by design: about 65 s for a lost volume and 125 s for a lost machine. In an earlier run the lost-machine
  case measured 60.73 s.
- The recovery times are for a database of a few megabytes, containers already on the machine. A large one takes longer.
- That earlier run was rejected: the kill came right after an archive switch and gave a flattering 0.63 s for the
  lost-volume case. The drill now kills the server close to the worst moment.

The manual steps in [Backup and restore](../docs/BACKUP_AND_RESTORE.md) were also followed once by hand on throwaway
containers: 150 of 150 rows were back after a `DELETE`.

## 2. Alerts

22 rules with 44 rule tests, and a 14-panel dashboard. `promtool` 3.1.0 checks: rules, tests and configuration all exit 0.

`python scripts/c16/live_lab.py audit` started the API on a throwaway PostgreSQL and Redis (`live_metrics_audit.json`):

- All 17 metrics used by the rules and the dashboard exist in the live `/metrics`. One, `salesai_voice_turn_timeouts_total`,
  had no sample yet because no call had timed out.
- `/metrics` answers 401 without the token and with a wrong one. No tenant id appears in it.
- Rows seeded in two tenants were reported correctly: 3 waiting, the oldest over 200 s, 1 dead letter.
- With Redis paused, 3 requests added 3 to the counter behind `RedisStall`.

The live audit ran the rules' metrics, not a running Prometheus or Grafana: the dashboard was not opened in Grafana.

## 3. Voice latency

From the caller's last word to the first audible sample, over a real AudioSocket connection, median in ms.

**Warm** (8 turns per cell, alternating, no outlier; `c04_turns.json`)

| Stage | Rules answer, before | after | LLM answer, before | after | Bound by |
| --- | --- | --- | --- | --- | --- |
| End-of-speech wait | 237 | 240 | 242 | 239 | setting |
| Whisper small, CPU | 1,190 | 1,171 | 1,180 | 1,182 | hardware |
| Agent and database | 10 | 10 | 9 | 9 | code |
| Local LLM, 4B | – | – | 3,181 | 3,053 | hardware, and waiting for the whole answer |
| First speech from Piper | 147 | **58** | 106 | **93** | code |
| Framing and sending | 55 | 43 | 110 | 53 | code |
| **Total** | **1,667** | **1,525** | **4,718** | **4,659** | |

**First call after a restart** (3 fresh processes each; `c04_cold.json`)

| | Before | After |
| --- | --- | --- |
| Whisper | 2,274 | 1,194 |
| First speech from Piper | 1,934 | 139 |
| **Total** | **4,596** | **1,731** |

The 10.7 s of loading now happens when the bridge starts, not while a caller waits.

**Kept**
- Whisper and the Piper voices are loaded before the first call.
- The first clause of a long first sentence is spoken while the rest is synthesized. The whole sentence is verified
  first. `TTS_FIRST_CLAUSE_SPLIT=false` turns it off.

**Tried and rejected**
- Whisper without segment times: 2% faster, but 5 of 25 transcripts changed and the word error rate rose from 0.292 to
  0.300 (`c04_asr.json`).
- 8 Whisper threads: 8% faster in a counterbalanced test, 1,147 to 1,055 ms (`c04_threads.json`). The production API
  container is limited to 4 CPUs, so the default stays. The 30% shown by `c04_asr.json` came from running one setting after the other.

**What remains.** Whisper (about 1.2 s) and the LLM (about 3.1 s) make up 90% of an LLM turn. Without them a turn takes about
0.4 s. No code change on this laptop reaches 600 ms: that needs speech recognition on a GPU or a streaming
recognizer, and an LLM that streams its answer.

**Compared with 8.65 s.** That earlier figure was measured under contention with another method, so it is not a "before" for
this table. Contention alone is that large: the same code took 5.4 s (rules) and 7.9 s (LLM) while other test
suites were running (`c04_turns_contended_run.json`).

**Long outliers.** Under contention some LLM turns took 12 to 69 s. Ollama is set to keep one model loaded
(`OLLAMA_MAX_LOADED_MODELS=1`), and it was seen once with the embedding model loaded and once, right after a 65 s turn, with none. Reloading the
4B model is the likely cause, not a proven one.

## 4. Platform checks

**C09, web voice page** (`c09_fake_mic_states.json`, screenshots in `c09/`). Chromium with a fake microphone playing a
spoken phrase, against the real API, Whisper and Piper. Software WebGL2, LLM off.

| Scenario | Result |
| --- | --- |
| Microphone allowed: listening, level meter 0 to 8 bars, transcribing, speaking, interrupted (button), handoff, end | **PASS** |
| Microphone refused: the page says so, never claims to listen, typed turns still work | **PASS** |
| Caller speaks over the reply: it stops, and their words are answered next | **FAIL** at first, **PASS** after the fix |

**Two defects found here and then fixed** (`src/backend/api/voice.py`, the web page and the app shell):

1. *Speaking over a reply did not interrupt it.* The server was never told that a reply was playing. The page and the app
   shell now report when playback really starts and ends, and 120 ms of voice during a reply stops it. What the caller
   said is kept and becomes the next turn.
2. *A long turn dropped the call.* The server did not read the socket during a turn, so with the microphone streaming the
   keep-alive failed after about 40 s. Reading and turns are now two tasks. The interrupt button therefore also works
   while the answer is being prepared: the reply is then shown as text, without audio.

Hanging up during a turn still finishes and saves that turn; turns waiting behind it are dropped.
`tests/voice/test_c16_web_voice_interruption.py` (7 tests) includes a real server with a 1 s + 1 s keep-alive and a 5 s
turn: the old code closes with `keepalive ping timeout`, the new code answers. `tests/frontend/test_voice_playback_reports.mjs`
(5 tests) covers both clients. On an overloaded machine a call on the page also survived a 62 s turn with the microphone streaming.

Not tested: a real microphone that hears the reply from loudspeakers. Echo cancellation is on in the web page; if some echo
remains, the reply could interrupt itself. The packaged Windows and Android apps contain the change only after a rebuild.

**C11, Windows app** (`c11_webview2_smoke.json`, screenshots in `c11/`). The release build of 13 December was
driven through the WebView2 debugging port. Start in 2.1 s, native credential store, signed-out state, refused empty sign-in, refused
voice call without a session, profile switch and refused unknown storage key: **PASS**. The policy in
`apps/desktop/src-tauri/tauri.conf.json` allows only `https:` and `wss:`, while the shell only accepts
`http://127.0.0.1:8000`: **every backend call is blocked**. Sign-in and voice in the window are therefore **NOT VERIFIED**. The fix needs a
rebuild and a decision: allow the loopback address in development builds only, or give the app an HTTPS backend.

**C10, Android**: `adb devices` is empty and no emulator is installed. The APK exists (4,150,710 bytes) and was not started.

**Linux app**: the syntax check passed, but the build could not work: 74 of the 312 locked Linux
crates need a newer Rust than the pinned 1.86 (Tauri 2.13.1 needs 1.92), and Debian's Node 18 cannot run the asset script. The file now uses
Rust 1.92 and Node 24.

| Step of the fixed file | Result |
| --- | --- |
| `docker build --check` | **PASS**, no warnings |
| Asset script and `cargo fetch --locked`, built from a copy without the package install step | **PASS**; no crate needs more than Rust 1.92 |
| Install of the Debian packages (`apt-get`) | **BLOCKED**: `deb.debian.org` answered 403 to this machine, twice |
| Full compile and starting the app | **NOT TESTED** |

## 5. Tests

Run on throwaway PostgreSQL, Redis and object storage. Every test passes, but not in one clean run: the machine was overloaded.

| Suite | First run | Failed tests, run again |
| --- | --- | --- |
| Unit | 159 of 160 | latency-limit test, 9 of 9 in its file with no build running |
| Voice | 118 of 121, 0 skipped | 2 AudioSocket tests that wait a fixed 0.15 s: 3 of 3 in their file, three times. 1 web voice test was given the wrong database by the test command: passes with its own default |
| Security | 817 passed, 1 failed, 5 errors | no object storage was running, and a model lease file is shared with other sessions: 16 of 16 with their own |
| Frontend | 60 of 60 | |

After the two web voice fixes, one clean run on fresh databases: 635 of 635 (the whole voice suite and three related security
files, 0 skipped) and 65 of 65 frontend tests.

An earlier voice run was stopped by its time limits while memory was short, and is not counted. The integration, e2e and
other suites were not run for this change.

## 6. Left for the owner

1. Register the backup tasks, with a second disk ([Backup and restore](../docs/BACKUP_AND_RESTORE.md)).
2. Choose who receives alerts and add Alertmanager ([Alerts](../infra/observability/README.md)).
3. Decide how the Windows app reaches its backend.
