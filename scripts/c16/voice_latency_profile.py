"""
C16 / C04: where the time goes between the caller's last word and the first audible byte of the answer.

  turns   a real AudioSocketServer with the production turn handler (faster-whisper, CustomerVoiceAgent, OutputGuard,
          local Ollama, Piper), called over TCP the way Asterisk does: 20 ms frames at real-time pace. The reply is
          timed when its first non-silent frame arrives at the client. Settings "before" and "after" alternate turn
          by turn in one process, so host contention hits both alike.
  cold    one fresh process per case: the first call after a start, with and without the C16 warm-up.
  threads Whisper thread counts, counterbalanced
  asr     accuracy guard: the same utterances through each ASR configuration (word error rate and time).

Every stage is a time.perf_counter() difference measured around the production function (wrapped, not re-implemented).
Caller speech is Piper audio: clean and optimistic, so WER here compares configurations and is not field accuracy.
Nothing is downloaded (HF_HUB_OFFLINE) and no external service is called.

Usage: python scripts/c16/voice_latency_profile.py {turns|cold|asr|threads} [--reps N]
"""
from __future__ import annotations

import os

os.environ.setdefault("HF_HUB_OFFLINE", "1")
os.environ.setdefault("TTS_PROVIDER", "piper")

import argparse  # noqa: E402
import asyncio  # noqa: E402
import json  # noqa: E402
import statistics  # noqa: E402
import subprocess  # noqa: E402
import sys  # noqa: E402
import time  # noqa: E402
import uuid  # noqa: E402
from datetime import datetime, timezone  # noqa: E402
from pathlib import Path  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

import numpy as np  # noqa: E402
import psutil  # noqa: E402

from src.backend.core.config import settings  # noqa: E402
from src.backend.voice import audiosocket_bridge as B  # noqa: E402
from src.backend.voice import speech_engines as E  # noqa: E402

OUT = ROOT / "evidence" / "commercial" / "c16_ops_latency_qa"
CONFIGS = {"before": {"stt_without_timestamps": False, "tts_first_clause_split": False},
           "after": {"stt_without_timestamps": False, "tts_first_clause_split": True}}
# One call per language. The first turn is answered by rules, the second needs the local LLM.
CALLS = {"fr-FR": ["Je cherche le panneau solaire 400W pour ma maison.", "Est-ce que l'installation abîme la toiture ?"],
         "en-US": ["I'm looking for the 400W solar panel.", "How long does the installation usually take?"]}
STAGES = ("vad_wait", "asr", "agent", "llm", "tts_first_audio", "framing_and_send", "total")


def host() -> dict:
    gpu = subprocess.run(["nvidia-smi", "--query-gpu=memory.used,memory.total", "--format=csv,noheader"], capture_output=True, text=True)
    return {"at": datetime.now(timezone.utc).isoformat(), "free_ram_mb": round(psutil.virtual_memory().available / 2**20),
            "cpu_percent": psutil.cpu_percent(0.5), "gpu_memory": gpu.stdout.strip()}


def stats(xs) -> dict:
    xs = sorted(x for x in xs if x is not None)
    return {"n": len(xs), "p50": round(statistics.median(xs)), "min": round(xs[0]), "max": round(xs[-1])} if xs else {"n": 0}


async def quiet_moment(limit_percent: float = 35, patience_s: float = 25) -> int:
    """Other programs share this laptop: wait a little for a calm second, and record the load the call starts with."""
    end = time.perf_counter() + patience_s
    while True:
        load = await asyncio.to_thread(psutil.cpu_percent, 1.0)
        if load < limit_percent or time.perf_counter() > end:
            return round(load)


def loaded_models() -> list[str]:
    """Another program can make Ollama swap the 4B model out; a turn that has to reload it is explained by this."""
    import httpx
    from src.ai.config import ai_config
    try:
        return [m["name"] for m in httpx.get(ai_config.ollama_base_url + "/api/ps", timeout=3).json()["models"]]
    except Exception as exc:
        return [type(exc).__name__]


class Probe:
    """Wraps the production functions and keeps the timestamps of the current turn."""

    def __init__(self):
        self.t: dict = {}
        real_asr, real_tts = E.SpeechToTextEngine.transcribe, E.TextToSpeechEngine.synthesize
        from src.backend.voice.customer_agent import CustomerVoiceAgent
        real_agent = CustomerVoiceAgent.process_turn
        probe = self

        def asr(*a, **k):
            probe.t["asr0"] = time.perf_counter()
            r = real_asr(*a, **k)
            probe.t["asr1"], probe.t["heard"] = time.perf_counter(), r.text
            return r

        def tts(text, language):
            r = real_tts(text, language)
            if "asr1" in probe.t and "tts1" not in probe.t:
                probe.t["tts1"], probe.t["first_part"] = time.perf_counter(), text
            return r

        async def agent(self_, *a, **k):
            r = await real_agent(self_, *a, **k)
            probe.t["agent1"], probe.t["reply"] = time.perf_counter(), r.get("agent_response")
            probe.t["llm_ms"] = (r.get("responder") or {}).get("llm_latency_ms")
            return r
        E.SpeechToTextEngine.transcribe, E.TextToSpeechEngine.synthesize = staticmethod(asr), staticmethod(tts)
        CustomerVoiceAgent.process_turn = agent
        self.speak = real_tts


async def database(lang: str):
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
    from sqlalchemy.pool import StaticPool
    from scripts.ssi_benchmark import PRODUCTS
    from src.backend.models.entities import Base, Product, Tenant
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    async with engine.begin() as c:
        await c.run_sync(Base.metadata.create_all)
    tenant = f"t-c16-{uuid.uuid4().hex[:8]}"
    async with factory() as db:
        db.add(Tenant(id=tenant, name="Atlas Solar", slug=tenant, is_active=True))
        for pid, sku, name, cat, price in PRODUCTS:
            db.add(Product(id=f"{tenant}-{pid}", tenant_id=tenant, sku=sku, name=name, category=cat, base_price_cents=price,
                           currency="MAD", is_active=True))
        await db.commit()
    return engine, factory, tenant


async def call(probe: Probe, lang: str, audio: list[bytes], config: str, warm: bool = False) -> list[dict]:
    for k, v in CONFIGS[config].items():
        setattr(settings, k, v)
    engine, factory, tenant = await database(lang)
    server = B.AudioSocketServer(port=0, default_tenant_id=tenant, turn_timeout_s=110,
                                 turn_handler=B.build_selia_audiosocket_turn_handler(language=lang, session_factory=factory))
    if warm:
        await asyncio.to_thread(server._warm_speech_engines)
    _, port = await server.start()
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    writer.write(B.encode_frame(B.KIND_UUID, uuid.uuid4().bytes))
    pending: list[bytes] = []
    state = {"last_word": 0.0, "first_audio": None}

    async def microphone():
        """20 ms per frame on an absolute schedule: speech when there is some, silence otherwise."""
        t0, n = time.perf_counter(), 0
        while True:
            frame = pending.pop(0) if pending else b"\x00" * B.FRAME_8K_20MS_BYTES
            if B.AudioSocketServer._frame_rms(frame) >= server.energy_threshold:
                state["last_word"] = time.perf_counter()
            writer.write(B.encode_frame(B.KIND_AUDIO_8K, frame))
            n += 1
            await asyncio.sleep(max(0.0, t0 + n * 0.02 - time.perf_counter()))

    async def earpiece():
        while True:
            kind, payload = await B.read_frame(reader)
            if kind == B.KIND_AUDIO_8K and state["first_audio"] is None and "tts1" in probe.t and max(np.abs(np.frombuffer(payload, dtype=np.int16)), default=0) > 50:
                state["first_audio"] = time.perf_counter()
    tasks = [asyncio.create_task(microphone()), asyncio.create_task(earpiece())]
    rows = []
    try:
        for i, pcm in enumerate(audio):
            probe.t = {}
            state["first_audio"] = None
            pending.extend(pcm[o:o + 320].ljust(320, b"\x00") for o in range(0, len(pcm), 320))
            end = time.perf_counter() + 120
            while state["first_audio"] is None and time.perf_counter() < end:
                await asyncio.sleep(0.005)
            t = dict(probe.t)
            if state["first_audio"] is None:
                rows.append({"language": lang, "config": config, "error": "no audio within 120 s", "heard": t.get("heard")})
                break
            w, ms = state["last_word"], lambda a, b: round((b - a) * 1000, 1)
            rows.append({"language": lang, "config": config, "kind": "llm" if t.get("llm_ms") else "rules", "turn": i + 1,
                         "vad_wait": ms(w, t["asr0"]), "asr": ms(t["asr0"], t["asr1"]), "agent": round(ms(t["asr1"], t["agent1"]) - (t.get("llm_ms") or 0), 1),
                         "llm": t.get("llm_ms"), "tts_first_audio": ms(t["agent1"], t["tts1"]), "framing_and_send": ms(t["tts1"], state["first_audio"]),
                         "total": ms(w, state["first_audio"]), "heard": t["heard"], "reply_chars": len(t["reply"] or ""), "first_part": t["first_part"]})
            await asyncio.sleep(2.5)  # let the rest of the reply be synthesized before the next measured turn
    finally:
        for x in tasks:
            x.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        writer.close()
        await server.stop()
        await engine.dispose()
    return rows


def recordings(probe: Probe, lang: str) -> list[bytes]:
    out = []
    for text in CALLS[lang]:
        pcm, rate, _ = probe.speak(text, lang)
        out.append(B.resample_pcm16(pcm, rate, 8000))
    return out


async def turns(reps: int) -> dict:
    probe, before = Probe(), host()
    audio = {lang: recordings(probe, lang) for lang in CALLS}
    for lang in CALLS:  # not measured: loads Whisper, the voices and the 4B model
        await call(probe, lang, audio[lang], "after", warm=True)
    rows = []
    for rep in range(reps):
        for lang in CALLS:
            for cfg in (("before", "after") if rep % 2 == 0 else ("after", "before")):
                load, models = await quiet_moment(), loaded_models()
                got = [{**r, "cpu_percent_before_call": load, "models_before_call": models} for r in await call(probe, lang, audio[lang], cfg)]
                rows += got
                print(json.dumps([{k: r.get(k) for k in ("config", "language", "kind", "asr", "llm", "tts_first_audio", "total", "error", "cpu_percent_before_call")} for r in got]), flush=True)
    table = {kind: {cfg: {s: stats(r.get(s) for r in rows if r.get("kind") == kind and r["config"] == cfg) for s in STAGES} for cfg in CONFIGS} for kind in ("rules", "llm")}
    return {"measurement": "warm turns", "configs": CONFIGS, "host_before": before, "host_after": host(), "reps": reps, "stages_ms": table, "turns": rows}


async def cold_child(config: str, warm: bool) -> dict:
    """A new process: the caller's audio comes from a file, so nothing is loaded before the call."""
    pcm = (OUT / ".cold_fr.pcm").read_bytes()
    probe = Probe()
    t0 = time.perf_counter()
    if warm:
        server = B.AudioSocketServer(turn_handler=lambda *a: None)
        await asyncio.to_thread(server._warm_speech_engines)
    warm_ms = round((time.perf_counter() - t0) * 1000)
    rows = await call(probe, "fr-FR", [pcm], config)
    return {"warm_up_before_the_call_ms": warm_ms if warm else 0, **rows[0]}


def cold(reps: int) -> dict:
    before = host()
    clip = OUT / ".cold_fr.pcm"
    pcm, rate, _ = E.TextToSpeechEngine.synthesize(CALLS["fr-FR"][0], "fr-FR")
    clip.write_bytes(B.resample_pcm16(pcm, rate, 8000))
    E.TextToSpeechEngine._voices.clear()
    rows = {"before": [], "after": []}
    try:
        for _ in range(reps):
            for name, extra in (("before", []), ("after", ["--warm"])):
                r = subprocess.run([sys.executable, __file__, "cold-child", "--config", name, *extra], capture_output=True, text=True, encoding="utf-8")
                if r.returncode:
                    raise RuntimeError(r.stderr[-800:])
                rows[name].append(json.loads(r.stdout.strip().splitlines()[-1]))
                print(name, rows[name][-1]["total"], flush=True)
    finally:
        clip.unlink(missing_ok=True)
    return {"measurement": "first call after a process start (rules turn, fr-FR)", "host_before": before, "host_after": host(),
            "stages_ms": {n: {s: stats(r.get(s) for r in rs) for s in (*STAGES, "warm_up_before_the_call_ms")} for n, rs in rows.items()}, "turns": rows}


def asr(reps: int) -> dict:
    from scripts.benchmark_real_voice_turn import wer
    texts = {  # (language, text): prices, quantities and product names, where a wrong word matters
        "fr-FR": ["Je cherche le panneau solaire 400W pour ma maison.", "Quel est le prix pour dix unités ?", "Est-ce que l'installation abîme la toiture ?",
                  "Je voudrais un devis pour deux onduleurs.", "C'est trop cher, vous pouvez faire une remise ?"],
        "en-US": ["I'm looking for the 400W solar panel.", "What is the price for ten units?", "How long does the installation usually take?",
                  "I would like a quote for two inverters.", "Can I speak to a human advisor please?"],
        "ar-MA": ["أريد معرفة سعر الألواح الشمسية.", "هل لديكم ألواح شمسية متوفرة في المخزن؟", "أريد عرض سعر لوحدتين.", "متى يصل طلبي؟", "أريد التحدث مع مستشار."],
        "ary-Arab": ["بغيت نعرف الثمن ديال اللوحة الشمسية.", "واش عندكم فالمخزن؟", "بغيت جوج ديال الوحدات.", "غالي بزاف، نقص شوية.", "بغيت نهضر مع مستشار."],
        "ary-Latn": ["bghit panneau solaire", "chhal taman dyal jouj", "wach l installation katkhser saqf", "ghali bezzaf", "bghit nhder m3a conseiller"]}
    before, model = host(), E.SpeechToTextEngine
    clips = [(lang, t, *E.TextToSpeechEngine.synthesize(t, lang)[:2]) for lang, ts in texts.items() for t in ts]
    clips = [(lang, t, B.resample_pcm16(B.resample_pcm16(p, r, 8000), 8000, 16000)) for lang, t, p, r in clips]  # telephone band, like a call
    default = settings.stt_cpu_threads
    result = {}
    for threads in (default, 8):
        settings.stt_cpu_threads, model._model = threads, None
        model.warm_up()
        rows = {False: [], True: []}
        for rep in range(reps):
            for i, (lang, text, pcm) in enumerate(clips):
                for flag in ((False, True) if (i + rep) % 2 == 0 else (True, False)):
                    settings.stt_without_timestamps = flag
                    t0 = time.perf_counter()
                    tr = model.transcribe(pcm, 16000, lang)
                    rows[flag].append({"language": lang, "ms": (time.perf_counter() - t0) * 1000, "wer": wer(text, tr.text), "text": tr.text})
        for flag, rs in rows.items():
            result[f"threads={threads or 'default'}, without_timestamps={flag}"] = {
                "ms": stats(r["ms"] for r in rs), "mean_wer": round(statistics.mean(r["wer"] for r in rs), 4),
                "wer_by_language": {lang: round(statistics.mean(r["wer"] for r in rs if r["language"] == lang), 4) for lang in texts},
                "texts": [r["text"] for r in rs[:len(clips)]]}
    base = result[f"threads={default or 'default'}, without_timestamps=False"]
    for r in result.values():
        r["identical_transcripts_to_baseline"] = f"{sum(x == y for x, y in zip(r['texts'], base['texts']))}/{len(clips)}"
    return {"measurement": "ASR configurations on identical telephone-band clips", "model": f"faster-whisper {settings.stt_model_size} {settings.stt_compute_type} CPU",
            "host_before": before, "host_after": host(), "clips": len(clips), "reps": reps, "configs": result}


def threads(_reps: int) -> dict:
    """Whisper thread counts in the order a b c d d c b a, so that drifting host load cannot favour one of them."""
    texts = [("fr-FR", t) for t in CALLS["fr-FR"]] + [("en-US", t) for t in CALLS["en-US"]] + [("ar-MA", "أريد معرفة سعر الألواح الشمسية."), ("ary-Latn", "bghit panneau solaire")]
    clips = [(lang, B.resample_pcm16(B.resample_pcm16(p, r, 8000), 8000, 16000)) for lang, t in texts for p, r, _ in [E.TextToSpeechEngine.synthesize(t, lang)]]
    model, before, rows = E.SpeechToTextEngine, host(), {n: [] for n in (0, 6, 8, 10)}
    heard = {n: set() for n in rows}
    for n in (*rows, *reversed(rows)):
        settings.stt_cpu_threads, model._model = n, None
        model.warm_up()
        for _ in range(2):
            for i, (lang, pcm) in enumerate(clips):
                t0 = time.perf_counter()
                text = model.transcribe(pcm, 16000, lang).text
                rows[n].append((time.perf_counter() - t0) * 1000)
                heard[n].add((i, text))
    return {"measurement": "Whisper threads, counterbalanced blocks (0 = CTranslate2 default)", "clips": len(clips), "logical_cpus": os.cpu_count(),
            "physical_cores": psutil.cpu_count(logical=False), "host_before": before, "host_after": host(),
            "stages_ms": {str(n): {**stats(r), "same_text_as_default": heard[n] == heard[0]} for n, r in rows.items()}}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("what", choices=["turns", "cold", "asr", "threads", "cold-child"])
    ap.add_argument("--reps", type=int)
    ap.add_argument("--config", default="after")
    ap.add_argument("--warm", action="store_true")
    a = ap.parse_args()
    if a.what == "cold-child":
        print(json.dumps(asyncio.run(cold_child(a.config, a.warm))))
        sys.exit(0)
    res = asyncio.run(turns(a.reps or 3)) if a.what == "turns" else {"cold": cold, "asr": asr, "threads": threads}[a.what](a.reps or {"cold": 2}.get(a.what, 1))
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / f"c04_{a.what}.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(res.get("stages_ms") or {k: {x: v[x] for x in ("ms", "mean_wer", "identical_transcripts_to_baseline")} for k, v in res["configs"].items()}, indent=1))
