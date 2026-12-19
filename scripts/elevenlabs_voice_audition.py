"""
Bounded ElevenLabs voice audition (owner decision support).

Dry-run by default: prints the plan and the exact character cost, sends nothing.
Paid generation requires BOTH --execute and --budget-chars N, and is refused if the plan exceeds N.
Synthetic phrases only; WAVs are written OUTSIDE the repository (default %LOCALAPPDATA%/selia/voice-audition).
The API key is read server-side from settings and is never printed.

    python scripts/elevenlabs_voice_audition.py                         # plan only
    python scripts/elevenlabs_voice_audition.py --voices Sarah,Chris --phrases fr_price,ary_arab \
        --execute --budget-chars 600
"""
import argparse
import json
import os
import sys
import time
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default=str(ROOT / "config/voice/elevenlabs_audition.json"))
    ap.add_argument("--voices", default="")
    ap.add_argument("--phrases", default="")
    ap.add_argument("--profile", default="customer_sales_agent")
    ap.add_argument("--execute", action="store_true")
    ap.add_argument("--budget-chars", type=int, default=0)
    ap.add_argument("--out", default=os.path.join(os.environ.get("LOCALAPPDATA", str(Path.home())), "selia", "voice-audition"))
    a = ap.parse_args()
    cfg = json.loads(Path(a.config).read_text(encoding="utf-8"))
    voices = [v for v in cfg["candidate_voices"] if not a.voices or v["name"] in a.voices.split(",")]
    phrases = [p for p in cfg["phrases"] if not a.phrases or p["id"] in a.phrases.split(",")]
    chars = sum(len(p["text"]) for p in phrases) * len(voices)
    print(f"plan: {len(voices)} voice(s) x {len(phrases)} phrase(s) = {chars} characters "
          f"(~{chars * 0.5:.0f} estimated credits at the eleven_v4_turbo x0.5 multiplier; actual charge not observable)")
    if not a.execute:
        print("dry-run: nothing sent. Add --execute --budget-chars N to generate.")
        return 0
    if a.budget_chars <= 0 or chars > a.budget_chars:
        print(f"refused: plan needs {chars} chars, budget is {a.budget_chars}")
        return 2
    os.environ["TTS_PROVIDER"] = "elevenlabs"
    from src.backend.core.config import Settings
    from src.backend.voice.tts_providers import SpeechSynthesisService
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    rows = []
    for v in voices:
        s = Settings(elevenlabs_voice_id=v["voice_id"], elevenlabs_quota_backend="memory")
        svc = SpeechSynthesisService(s)
        for p in phrases:
            r = svc.synthesize(p["text"], p["language"], tenant_id="audition", profile=a.profile, synthetic=True)
            f = out / f"{v['name']}_{p['id']}.wav"
            with wave.open(str(f), "wb") as w:
                w.setnchannels(1); w.setsampwidth(2); w.setframerate(r.sample_rate); w.writeframes(r.pcm)
            rows.append({"voice": v["name"], "phrase": p["id"], "provider": r.provider, "fallback": r.fallback_reason,
                         "ttfb_ms": r.ttfb_ms, "file": f.name})
            print(rows[-1])
    (out / f"audition_{int(time.time())}.json").write_text(json.dumps(rows, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
