"""
Stage 14: voice AI integration on CPU.
  1. the regression run's voice tests passed (WebSocket lifecycle, binary PCM streaming,
     server-error close, telephony signatures, OTP, copilot MFA, multilingual matrix, TTS);
  2. live round trip with the installed engines: Piper synthesises a sentence, faster-whisper
     (small, int8, CPU) transcribes it; word recall is MEASURED per language.
Coverage, stated honestly: Piper voices exist for fr-FR, en-US and Arabic (ar_JO); there is
no Darija (ary-Arab) or Arabizi (ary-Latn) voice, so those two matrices are covered by text
tests only, and are reported as such.
"""
import argparse
import re
import sys
import time
import unicodedata

from common import BLOCKED, FAIL, PASS, ROOT, check_junit_subset, out, write_json

CASES = [
    ("fr-FR", "Bonjour, je voudrais suivre ma commande numéro quarante deux.", 0.6),
    ("en-US", "Hello, I would like to track my order number forty two.", 0.6),
    ("ar-MA", "مرحبا، أريد تتبع طلبي من فضلك.", 0.0),   # Arabic voice is ar_JO: measured, not gated on WER
]


def words(text):
    text = unicodedata.normalize("NFKC", text).lower()
    return [w for w in re.findall(r"\w+", text) if w]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--junit", required=True)
    ap.add_argument("--report")
    a = ap.parse_args()
    code = check_junit_subset(a.junit, r"tests/voice/|test_group_d_regressions|test_f13_|test_f15_",
                              "voice tests from the regression run")
    sys.path.insert(0, str(ROOT))
    try:
        from src.backend.voice.speech_engines import SpeechToTextEngine, TextToSpeechEngine
    except Exception as exc:  # noqa: BLE001
        out(f"BLOCKED: speech engines cannot be imported: {exc}")
        return BLOCKED
    results, problems = [], []
    for lang, text, min_recall in CASES:
        t0 = time.monotonic()
        try:
            pcm, rate, voice = TextToSpeechEngine.synthesize(text, lang)
            t1 = time.monotonic()
            tr = SpeechToTextEngine.transcribe(pcm, rate, hint_language=lang)
        except Exception as exc:  # noqa: BLE001
            out(f"BLOCKED: {lang}: {type(exc).__name__}: {exc}")
            return BLOCKED
        t2 = time.monotonic()
        ref, hyp = words(text), set(words(tr.text))
        recall = sum(1 for w in ref if w in hyp) / max(1, len(ref))
        r = {"language": lang, "voice": voice, "audio_s": round(len(pcm) / 2 / rate, 2), "tts_ms": round((t1 - t0) * 1000),
             "stt_ms": round((t2 - t1) * 1000), "transcript": tr.text, "detected": tr.language, "word_recall": round(recall, 2)}
        results.append(r)
        out(f"  {lang} voice={voice} audio={r['audio_s']}s tts={r['tts_ms']}ms stt={r['stt_ms']}ms "
            f"recall={r['word_recall']} transcript={tr.text!r}")
        if not tr.text.strip():
            problems.append(f"{lang}: empty transcript")
        elif recall < min_recall:
            problems.append(f"{lang}: word recall {recall:.2f} below {min_recall}")
    write_json(a.report, {"measured": results, "not_covered_by_tts": ["ary-Arab (Darija)", "ary-Latn (Arabizi)"],
                          "note": "Measured on CPU on this host for this run; not SLO targets."})
    for p in problems:
        out("FAIL: " + p)
    if code != PASS:
        return code
    return FAIL if problems else PASS


if __name__ == "__main__":
    raise SystemExit(main())
