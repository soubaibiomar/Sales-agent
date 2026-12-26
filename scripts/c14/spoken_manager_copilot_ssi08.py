"""
C14 / SSI-08: spoken Manager Copilot harness.

What is real here: the production FastAPI app served by uvicorn on 127.0.0.1 (TCP), dev PostgreSQL as sales_app_user
(FORCE RLS), an authenticated manager token (sales_manager, MFA-verified session) for a disposable fixture tenant,
Piper TTS (CPU) synthesising each spoken command to a WAV file, and the server's own CPU faster-whisper transcription
behind POST /api/v1/voice/copilot/command {audio_base64, language}.

What is NOT real: a human voice and a microphone channel. The audio is synthetic (Piper), clean, single-speaker and
noise-free, so ASR accuracy here is an upper bound, not a field measurement. ar-MA / ary-Arab use the only Arabic
Piper voice installed (ar_JO-kareem, Levantine MSA): it does not pronounce Moroccan Darija natively. ary-Latn
(Arabizi) has no TTS voice at all: it is read by the French voice and is reported as NOT TESTED for ASR quality.

Per command it records: the transcript, detected language and confidence, the SSI-08 intent the server answered
with, latency, and a word error rate against the scripted text. No LLM is called on this path (SSI-08 answers are
deterministic queries), so the GPU is not used.

Usage: python scripts/c14/spoken_manager_copilot_ssi08.py [--langs fr-FR,en-US,ar-MA,ary-Arab,ary-Latn]
"""
from __future__ import annotations

import argparse
import asyncio
import base64
import io
import json
import os
import re
import subprocess
import sys
import threading
import time
import unicodedata
import uuid
import wave
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
PG = "127.0.0.1:5432/sales_ai_db"
ADMIN_DSN = f"postgresql://postgres:postgres_dev_password_change_in_prod@{PG}"
PORT = 8772
API = f"http://127.0.0.1:{PORT}/api/v1"
OUT = ROOT / "evidence" / "commercial" / "c14_engineering_acceptance" / "spoken_copilot_ssi08.json"

os.environ.update({
    "ENVIRONMENT": "development",
    "DATABASE_URL": f"postgresql+psycopg://sales_app_user:sales_app_dev_password@{PG}",
})
if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())  # psycopg async on Windows

import httpx  # noqa: E402
import psycopg  # noqa: E402
import uvicorn  # noqa: E402

from src.backend.core.config import settings  # noqa: E402
from src.backend.core.security import SecurityService  # noqa: E402
from src.backend.main import app  # noqa: E402
from src.backend.voice.speech_engines import APP_LANG_TO_VOICE, TextToSpeechEngine  # noqa: E402

RUN = uuid.uuid4().hex[:8]
TENANT = f"t-c14ssi-{RUN}"
MANAGER = f"u-c14ssi-mgr-{RUN}"

# The 11 SSI-08 intents (src/backend/sales_intel/sales_analytics.py INTENTS) as a manager would say them.
COMMANDS: Dict[str, Dict[str, str]] = {
    "NEXT_ACTION": {
        "fr-FR": "Quelle est la prochaine meilleure action pour ce prospect ?",
        "en-US": "What is the next best action for this prospect?",
        "ar-MA": "ما هو الإجراء التالي الموصى به لهذا العميل؟",
        "ary-Arab": "شنو هي الخطوة الجاية اللي خاصني ندير مع هاد الكليان؟",
        "ary-Latn": "chno hiya lkhatwa jaya li khassni ndir m3a had client?",
    },
    "COACHING": {
        "fr-FR": "Comment l'agent peut-il s'améliorer, quels sont ses points faibles ?",
        "en-US": "How can the agent improve, what are the weak points?",
        "ar-MA": "كيف يمكن للوكيل أن يحسن أداءه وما هي نقاط ضعفه؟",
        "ary-Arab": "كيفاش يقدر الوكيل يتحسن وشنو هوما نقط الضعف ديالو؟",
        "ary-Latn": "kifach y9der l'agent yt7assen o chno homa no9at da3f dyalo?",
    },
    "WHY_HOT": {
        "fr-FR": "Pourquoi ce prospect est-il classé chaud ?",
        "en-US": "Why is this lead classified as hot?",
        "ar-MA": "لماذا تم تصنيف هذا العميل كعميل ساخن؟",
        "ary-Arab": "علاش هاد الكليان مصنف سخون؟",
        "ary-Latn": "3lach had client msennef skhoun?",
    },
    "TOP_QUALIFIED": {
        "fr-FR": "Quels sont les prospects les plus qualifiés ?",
        "en-US": "Who are the most qualified prospects?",
        "ar-MA": "من هم العملاء المحتملون الأكثر تأهيلا؟",
        "ary-Arab": "شكون هوما الكليان اللي مؤهلين كثر؟",
        "ary-Latn": "chkoun homa les clients li mo2ahalin ktar?",
    },
    "OBJECTIONS": {
        "fr-FR": "Quelles sont les objections les plus fréquentes ?",
        "en-US": "What are the most common objections?",
        "ar-MA": "ما هي الاعتراضات الأكثر تكرارا؟",
        "ary-Arab": "شنو هوما الاعتراضات اللي كتعاود بزاف؟",
        "ary-Latn": "chno homa les objections li kat3awed bezzaf?",
    },
    "QUOTES_AWAITING": {
        "fr-FR": "Quels devis attendent une décision du client ?",
        "en-US": "Which quotes are awaiting a decision?",
        "ar-MA": "ما هي عروض الأسعار التي تنتظر قرار العميل؟",
        "ary-Arab": "شنو هوما الدوفي اللي كيتسناو القرار ديال الكليان؟",
        "ary-Latn": "chno homa les devis li kaytsennaw décision dyal client?",
    },
    "FOLLOW_UPS": {
        "fr-FR": "Quels clients faut-il relancer aujourd'hui ?",
        "en-US": "Which customers need a follow-up today?",
        "ar-MA": "ما هم العملاء الذين يجب متابعتهم اليوم؟",
        "ary-Arab": "شكون هوما الكليان اللي خاصنا نعاودو نتاصلو بيهم اليوم؟",
        "ary-Latn": "chkoun homa les clients li khassna nrelanciwhom lyoum?",
    },
    "LOST_REASONS": {
        "fr-FR": "Pourquoi avons-nous perdu des affaires ce mois-ci ?",
        "en-US": "Why did we lose deals this month?",
        "ar-MA": "لماذا خسرنا صفقات هذا الشهر؟",
        "ary-Arab": "علاش خسرنا الصفقات هاد الشهر؟",
        "ary-Latn": "3lach khserna les affaires had chher?",
    },
    "PRODUCT_INTEREST": {
        "fr-FR": "Quels produits suscitent le plus d'intérêt ?",
        "en-US": "Which products have the most interest?",
        "ar-MA": "ما هي المنتجات التي تثير أكبر قدر من الاهتمام؟",
        "ary-Arab": "شنو هوما المنتوجات اللي عليهم الطلب كثر؟",
        "ary-Latn": "chno homa les produits li 3lihom demande ktar?",
    },
    "ATTENTION": {
        "fr-FR": "Quelles opportunités sont à risque ou bloquées ?",
        "en-US": "Which opportunities are at risk?",
        "ar-MA": "ما هي الفرص المعرضة للخطر؟",
        "ary-Arab": "شنو هوما الفرص اللي فيهم الخطر؟",
        "ary-Latn": "chno homa les opportunités li à risque?",
    },
    "FORECAST": {
        "fr-FR": "Quelle est la prévision des ventes pour le trimestre ?",
        "en-US": "What is the sales forecast for this quarter?",
        "ar-MA": "ما هي توقعات المبيعات لهذا الربع؟",
        "ary-Arab": "شنو هي التوقعات ديال المبيعات هاد الربع؟",
        "ary-Latn": "chno hiya la prévision dyal les ventes had trimestre?",
    },
}
LANG_NOTES = {
    "fr-FR": "Piper fr_FR-siwis voice; Whisper fr.",
    "en-US": "Piper en_US-lessac voice; Whisper en.",
    "ar-MA": "Piper ar_JO-kareem (Levantine/MSA) voice reading MSA text; Whisper ar.",
    "ary-Arab": "Darija text read by the ar_JO-kareem voice: NOT native Darija pronunciation; Whisper ar has no Darija model.",
    "ary-Latn": "Arabizi has no TTS voice: read by the French voice, digits (3, 7, 9) spoken as numbers. ASR quality NOT TESTED.",
}


def _norm(s: str) -> List[str]:
    s = unicodedata.normalize("NFKC", s or "").lower()
    s = "".join(ch for ch in unicodedata.normalize("NFD", s) if unicodedata.category(ch) != "Mn")  # accents, harakat
    return re.findall(r"[\w']+", s)


def wer(ref: str, hyp: str) -> float:
    r, h = _norm(ref), _norm(hyp)
    d = list(range(len(h) + 1))
    for i in range(1, len(r) + 1):
        prev, d[0] = d[0], i
        for j in range(1, len(h) + 1):
            cur = min(d[j] + 1, d[j - 1] + 1, prev + (r[i - 1] != h[j - 1]))
            prev, d[j] = d[j], cur
    return round(d[len(h)] / max(1, len(r)), 3)


def _wav(pcm: bytes, rate: int) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm)
    return buf.getvalue()


def seed() -> None:
    with psycopg.connect(ADMIN_DSN, autocommit=True) as c:
        c.execute("INSERT INTO tenants (id, name, slug, is_active, created_at, updated_at) VALUES (%s,%s,%s,true,now(),now())",
                  (TENANT, "C14 SSI-08 spoken fixture", TENANT))
        c.execute("INSERT INTO users (id, tenant_id, email, hashed_password, full_name, is_active) VALUES (%s,%s,%s,%s,%s,true)",
                  (MANAGER, TENANT, f"{MANAGER}@fixture.test", "!fixture-no-login", "C14 fixture manager"))


def cleanup() -> Dict[str, int]:
    with psycopg.connect(ADMIN_DSN, autocommit=True) as c:
        c.execute("DELETE FROM tenants WHERE id = %s", (TENANT,))
        return {tb: c.execute(f"SELECT count(*) FROM {tb} WHERE tenant_id = %s", (TENANT,)).fetchone()[0]
                for tb in ("users", "audit_logs")} | {
            "tenants": c.execute("SELECT count(*) FROM tenants WHERE id = %s", (TENANT,)).fetchone()[0]}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--langs", default="fr-FR,en-US,ar-MA,ary-Arab,ary-Latn")
    langs = ap.parse_args().langs.split(",")
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=PORT, log_level="warning"))
    th = threading.Thread(target=lambda: asyncio.run(server.serve(), loop_factory=asyncio.SelectorEventLoop), daemon=True)
    th.start()
    for _ in range(150):
        if server.started:
            break
        time.sleep(0.2)
    if not server.started:
        print("backend did not start")
        return 2
    ev: Dict[str, Any] = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "commit_base": subprocess.check_output(["git", "rev-parse", "--short", "HEAD"], text=True, cwd=ROOT).strip(),
        "backend": f"uvicorn production app on 127.0.0.1:{PORT} (temporary, stopped at the end)",
        "database": "dev PostgreSQL as sales_app_user (FORCE RLS), disposable fixture tenant (no sales data: answers are empty-state)",
        "asr": f"faster-whisper {settings.stt_model_size} ({settings.stt_compute_type}, CPU)",
        "tts": "Piper (CPU), synthetic clean audio: ASR figures are an upper bound, not a field measurement",
        "llm_used": False,
        "language_notes": {l: LANG_NOTES[l] for l in langs},
        "results": [],
    }
    seed()
    tok = SecurityService.create_access_token(user_id=MANAGER, tenant_id=TENANT, email="c14@fixture.test",
                                              roles=["sales_manager"], permissions=[], mfa_verified=True)[0]
    hdr = {"Authorization": f"Bearer {tok}"}
    try:
        with httpx.Client(timeout=120) as client:
            # warm-up (model load is a one-off cost, reported separately)
            pcm, rate, _ = TextToSpeechEngine.synthesize("Bonjour.", "fr-FR")
            t0 = time.perf_counter()
            client.post(f"{API}/voice/copilot/command", headers=hdr,
                        json={"audio_base64": base64.b64encode(_wav(pcm, rate)).decode(), "language": "fr-FR"})
            ev["asr_cold_load_seconds"] = round(time.perf_counter() - t0, 2)
            for lang in langs:
                for intent, texts in COMMANDS.items():
                    text = texts[lang]
                    tts_lang = "fr-FR" if lang == "ary-Latn" else lang
                    pcm, rate, voice = TextToSpeechEngine.synthesize(text, tts_lang)
                    audio = _wav(pcm, rate)
                    t0 = time.perf_counter()
                    r = client.post(f"{API}/voice/copilot/command", headers=hdr,
                                    json={"audio_base64": base64.b64encode(audio).decode(), "language": lang})
                    ms = round((time.perf_counter() - t0) * 1000)
                    body = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
                    got = (body.get("sales_intelligence") or {}).get("intent")
                    row = {"language": lang, "expected_intent": intent, "scripted_text": text, "voice": voice,
                           "audio_seconds": round(len(pcm) / 2 / rate, 2), "http_status": r.status_code,
                           "transcript": body.get("transcript"), "transcript_language": body.get("transcript_language"),
                           "transcript_confidence": body.get("transcript_confidence"),
                           "wer": wer(text, body.get("transcript") or ""), "answered_intent": got,
                           "intent_match": got == intent, "latency_ms": ms}
                    ev["results"].append(row)
                    print(f"{lang:9s} {intent:16s} {r.status_code} match={got == intent!s:5s} wer={row['wer']:.2f} "
                          f"{ms:5d}ms  heard={row['transcript']!r}")
    finally:
        server.should_exit = True
        th.join(timeout=15)
        ev["cleanup_leftover_rows"] = cleanup()

    summary = {}
    for lang in langs:
        rows = [r for r in ev["results"] if r["language"] == lang]
        if not rows:
            continue
        lat = sorted(r["latency_ms"] for r in rows)
        summary[lang] = {"commands": len(rows), "http_200": sum(r["http_status"] == 200 for r in rows),
                         "intent_matches": sum(r["intent_match"] for r in rows),
                         "mean_wer": round(sum(r["wer"] for r in rows) / len(rows), 3),
                         "latency_ms_p50": lat[len(lat) // 2], "latency_ms_max": lat[-1]}
    ev["summary"] = summary
    for lang, s in summary.items():
        if lang == "ary-Latn":
            s["verdict"] = "NOT TESTED (no Arabizi TTS voice; recorded for information only)"
        elif s["http_200"] == s["commands"] and s["intent_matches"] == s["commands"]:
            s["verdict"] = "PASS"
        elif s["intent_matches"] > 0:
            s["verdict"] = "PARTIAL"
        else:
            s["verdict"] = "FAIL"
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(ev, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    print(f"evidence: {OUT.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
