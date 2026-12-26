"""C16: first-clause synthesis and warm-up. The safety order (verify the whole sentence, then split) must hold."""
import types

import numpy as np
import pytest

from src.backend.voice import audiosocket_bridge as B
from src.backend.voice import speech_engines as E
from src.backend.voice import streaming_tts as ST
from src.backend.voice.tts_providers import SynthesisResult

LONG = "Notre panneau solaire de 400 watts convient à votre maison, je vous propose de vérifier la surface de votre toit."


class FakeSpeech:
    def __init__(self, split=True, provider="piper"):
        self.cfg = types.SimpleNamespace(tts_first_clause_split=split, tts_provider=provider)
        self.spoken = []

    async def synthesize_async(self, text, language, **_):
        self.spoken.append(text)
        return SynthesisResult(b"\x01\x00" * 100, 22050, "fake", provider="piper")


async def speak(monkeypatch, text, speech):
    monkeypatch.setattr(ST, "get_speech_service", lambda: speech)

    async def tokens():
        yield text
    return [c async for c in ST.StreamingTTSSynthesizer().stream_audio(tokens(), language="fr-FR")]


@pytest.mark.parametrize("text,parts", [
    (LONG, 2),
    ("Oui, je vous écoute.", 1),                                        # first clause too short to stand alone
    ("Nous pouvons livrer votre commande demain, oui.", 1),             # nothing worth waiting for after the comma
    ("Le montant exact de cette offre est 1,5 fois plus élevé que prévu", 1),  # a decimal comma is not a clause
    ("لدينا ألواح شمسية تناسب منزلك، هل تريد أن أعرض عليك الأسعار؟", 2),      # Arabic comma
])
def test_split_points(text, parts):
    got = ST.split_first_clause(text)
    assert len(got) == parts and " ".join(got) == text


@pytest.mark.asyncio
async def test_first_clause_is_spoken_first_and_nothing_is_lost(monkeypatch):
    speech = FakeSpeech()
    chunks = await speak(monkeypatch, LONG + " Souhaitez-vous un devis, ou préférez-vous en parler à un conseiller ?", speech)
    assert len(speech.spoken) == 3                      # only the first sentence is split
    assert [c.seq for c in chunks] == [0, 1, 2]
    assert speech.spoken[0].endswith("maison,") and "conseiller" in speech.spoken[2]


@pytest.mark.asyncio
@pytest.mark.parametrize("speech", [FakeSpeech(split=False), FakeSpeech(provider="elevenlabs")])
async def test_not_split_when_disabled_or_remote(monkeypatch, speech):
    assert len(await speak(monkeypatch, LONG, speech)) == 1


@pytest.mark.asyncio
async def test_a_claim_in_the_second_clause_blocks_the_first_clause_too(monkeypatch):
    speech = FakeSpeech()
    await speak(monkeypatch, "Notre panneau solaire convient très bien à votre maison, et il coûte seulement 950 MAD aujourd'hui.", speech)
    said = " ".join(speech.spoken)
    assert "950" not in said and "panneau solaire" not in said and "vérifier" in said


@pytest.mark.asyncio
async def test_bridge_start_warms_whisper_before_the_voices(monkeypatch):
    import asyncio
    order, done = [], asyncio.Event()
    loop = asyncio.get_running_loop()
    monkeypatch.setattr(E.SpeechToTextEngine, "warm_up", classmethod(lambda cls: order.append("whisper") or (_ for _ in ()).throw(RuntimeError("no model"))))

    def voices(self):
        order.append("voices")
        loop.call_soon_threadsafe(done.set)
    monkeypatch.setattr(B.AudioSocketServer, "_warm_timeout_prompts", voices)

    async def handler(*_):
        return b"", 16000
    server = B.AudioSocketServer(port=0, turn_handler=handler, warm_timeout_prompts=True)
    await server.start()
    try:
        await asyncio.wait_for(done.wait(), 5)
    finally:
        await server.stop()
    assert order == ["whisper", "voices"]               # a failed Whisper warm-up does not stop the rest


def test_whisper_receives_the_timestamp_setting(monkeypatch):
    seen = {}

    class Model:
        def transcribe(self, audio, **kw):
            seen.update(kw)
            return iter([types.SimpleNamespace(text=" bonjour", avg_logprob=-0.1)]), types.SimpleNamespace(language="fr")
    monkeypatch.setattr(E.SpeechToTextEngine, "_model", Model())
    pcm = np.zeros(1600, dtype=np.int16).tobytes()
    for value in (True, False):
        monkeypatch.setattr(E._settings(), "stt_without_timestamps", value)
        assert E.SpeechToTextEngine.transcribe(pcm, 16000, "fr-FR").text == "bonjour"
        assert seen["without_timestamps"] is value and seen["beam_size"] == 1 and seen["vad_filter"] is True
