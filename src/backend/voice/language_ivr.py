"""
Multi-tenant DTMF language-selection IVR for inbound SIP calls (C05 extension).

Pattern B (AudioSocket-native): Asterisk 24 forwards RFC 4733 key presses to the AudioSocket connection as
0x03 frames (verified live on selia-asterisk-pbx), and Selia's AudioSocketServer already owns DTMF '0' human
transfer, prompt playback and the 2 s keepalive. The IVR is therefore a small state machine driven by that
server, not a second dialplan.

Flow: menu (interruptible by any key) -> language locked -> disclosure in the locked language (not skippable
by voice) -> conversation. Caller audio is discarded until the disclosure has been played; nothing reaches
ASR, the model or a transcript before that.

Keypad contract (per tenant, platform default when not customised):
    1 English (en-US) . 2 Francais (fr-FR) . 3 Arabic (ar-MA) . 0 human agent . * replay the menu
'0' and '*' are reserved and can never be mapped to a language.

Arabic: Selia has no native Darija voice. Key 3 locks `ar-MA` (Whisper "ar", Piper ar_JO-kareem). Darija
callers are understood through the Arabic ASR model and answered by a Jordanian-Arabic voice: approximate.

Selection sources persisted on the voice session:
    dtmf_ivr          the caller pressed a mapped key
    default_timeout   no key after the menu and one re-prompt -> tenant default language
    default_fallback  invalid keys or replays exhausted       -> tenant default language
    unspecified       IVR disabled / caller transferred before choosing
(`voice_switch` is not produced on SIP: the telephone path has always passed a fixed language hint to
Whisper, so there is no spoken language switch to preserve.)
"""
from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Mapping, Optional, Tuple

logger = logging.getLogger("SalesAI.LanguageIvr")

DEFAULT_KEYMAP: Dict[str, str] = {"1": "en-US", "2": "fr-FR", "3": "ar-MA"}
IVR_LANGUAGES = ("en-US", "fr-FR", "ar-MA", "ary-Arab")
RESERVED_KEYS = {"0", "*", "#"}
SOURCES = ("dtmf_ivr", "default_timeout", "default_fallback", "voice_switch", "unspecified")


@dataclass(frozen=True)
class IvrConfig:
    enabled: bool = False
    keymap: Tuple[Tuple[str, str], ...] = tuple(sorted(DEFAULT_KEYMAP.items()))
    default_language: str = "fr-FR"
    timeout_s: float = 5.0
    max_invalid: int = 1    # one re-prompt after an invalid key
    max_timeouts: int = 1   # one re-prompt after silence
    max_replays: int = 2    # '*' replays before falling back

    @property
    def keys(self) -> Dict[str, str]:
        return dict(self.keymap)

    @classmethod
    def from_row(cls, row: Optional[Mapping]) -> Optional["IvrConfig"]:
        """Builds a validated config from a tenant_telephony_configs row (or resolver result). A malformed
        tenant map never breaks a call: it is replaced by the platform default and logged."""
        if not row or "ivr_enabled" not in row:
            return None
        default_lang = str(row.get("ivr_default_language") or "fr-FR")
        if default_lang not in IVR_LANGUAGES:
            logger.warning("tenant IVR default language %r unsupported; using fr-FR", default_lang)
            default_lang = "fr-FR"
        keymap = validate_keymap(row.get("ivr_language_map"))
        timeout_ms = int(row.get("ivr_timeout_ms") or 5000)
        return cls(enabled=bool(row.get("ivr_enabled")), keymap=tuple(sorted(keymap.items())),
                   default_language=default_lang, timeout_s=min(15.0, max(2.0, timeout_ms / 1000.0)))


def validate_keymap(raw) -> Dict[str, str]:
    if not raw:
        return dict(DEFAULT_KEYMAP)
    try:
        items = {str(k): str(v) for k, v in dict(raw).items()}
    except (TypeError, ValueError):
        logger.warning("tenant IVR map is not an object; platform default used")
        return dict(DEFAULT_KEYMAP)
    ok = {k: v for k, v in items.items() if len(k) == 1 and k in "123456789" and v in IVR_LANGUAGES}
    if len(ok) != len(items) or not ok:
        logger.warning("tenant IVR map has reserved/unknown keys or languages; platform default used")
        return dict(DEFAULT_KEYMAP)
    return ok


@dataclass
class IvrDecision:
    action: str                      # play_menu | play_invalid | lock | ignore
    language: Optional[str] = None
    source: Optional[str] = None


@dataclass
class LanguageIvr:
    """Pure state machine (no I/O, no clock): the server feeds it key presses and timeouts."""
    config: IvrConfig
    phase: str = "MENU"              # MENU -> LOCKED, or TRANSFERRED
    invalid: int = 0
    timeouts: int = 0
    replays: int = 0
    language: Optional[str] = None
    source: str = "unspecified"
    digit: Optional[str] = None
    events: List[Tuple[str, str]] = field(default_factory=list)

    @property
    def locked(self) -> bool:
        return self.phase == "LOCKED"

    @property
    def active(self) -> bool:
        return self.phase == "MENU"

    def _lock(self, language: str, source: str, digit: Optional[str] = None) -> IvrDecision:
        self.phase, self.language, self.source, self.digit = "LOCKED", language, source, digit
        self.events.append(("lock", f"{language}:{source}"))
        return IvrDecision("lock", language, source)

    def transferred(self) -> None:
        if self.phase == "MENU":
            self.phase = "TRANSFERRED"
            self.events.append(("transfer", "0"))

    def on_digit(self, digit: str) -> IvrDecision:
        if self.phase != "MENU":
            self.events.append(("ignored", digit))      # idempotent: stray/duplicate keys after the choice
            return IvrDecision("ignore")
        self.events.append(("digit", digit))
        keys = self.config.keys
        if digit in keys:
            return self._lock(keys[digit], "dtmf_ivr", digit)
        if digit == "*":
            self.replays += 1
            if self.replays > self.config.max_replays:
                return self._lock(self.config.default_language, "default_fallback")
            return IvrDecision("play_menu")
        self.invalid += 1
        if self.invalid > self.config.max_invalid:
            return self._lock(self.config.default_language, "default_fallback")
        return IvrDecision("play_invalid")

    def on_timeout(self) -> IvrDecision:
        if self.phase != "MENU":
            return IvrDecision("ignore")
        self.timeouts += 1
        self.events.append(("timeout", str(self.timeouts)))
        if self.timeouts > self.config.max_timeouts:
            return self._lock(self.config.default_language, "default_timeout")
        return IvrDecision("play_menu")


# ------------------------------------------------------------------------------------------------- prompts
_MENU_LINE = {
    "en-US": "For English, press {d}.",
    "fr-FR": "Pour le français, tapez {d}.",
    "ar-MA": "للعربية، اضغط على {d}.",
    "ary-Arab": "للدارجة، ضغط على {d}.",
}
_AR_DIGITS = {"1": "واحد", "2": "اثنين", "3": "ثلاثة", "4": "أربعة", "5": "خمسة", "6": "ستة", "7": "سبعة",
              "8": "ثمانية", "9": "تسعة"}
_TAIL = [("fr-FR", "Pour parler à un conseiller, tapez 0. Pour réécouter, tapez étoile."),
         ("en-US", "To speak with an advisor, press 0.")]
_INVALID = [("fr-FR", "Choix non valide."), ("en-US", "Invalid choice.")]
# C14: played when a caller turn exceeds AUDIOSOCKET_TURN_TIMEOUT_SECONDS (the call stays up).
TURN_TIMEOUT_TEXT = {
    "fr-FR": "Désolé, je n'ai pas pu répondre à temps. Pouvez-vous répéter ? Pour parler à un conseiller, tapez 0.",
    "en-US": "Sorry, I could not answer in time. Could you repeat that? To speak with an advisor, press 0.",
    "ar-MA": "عذراً، لم أتمكن من الرد في الوقت المناسب. هل يمكنك الإعادة؟ للتحدث مع مستشار، اضغط على صفر.",
    "ary-Arab": "سمح ليا، ما قدرتش نجاوبك فالوقت. عاود عافاك، ولا ضغط على صفر باش تهضر مع مستشار.",
}


def turn_timeout_language(language: Optional[str]) -> str:
    """Maps the caller's locked language (or the turn's detected one) onto a prompt language. Arabizi
    (ary-Latn) is spoken from the Arabic-script Darija text; anything unknown falls back to French."""
    lang = (language or "").strip()
    if lang in TURN_TIMEOUT_TEXT:
        return lang
    low = lang.lower()
    if low.startswith("ary"):
        return "ary-Arab"
    if low.startswith("ar"):
        return "ar-MA"
    if low.startswith("en"):
        return "en-US"
    return "fr-FR"


def menu_segments(config: IvrConfig) -> List[Tuple[str, str]]:
    segs = []
    for d, lang in config.keymap:
        digit = _AR_DIGITS.get(d, d) if lang.startswith("ar") or lang.startswith("ary") else d
        segs.append((lang, _MENU_LINE[lang].format(d=digit)))
    return segs + list(_TAIL)


def disclosure_text(language: str) -> str:
    from src.backend.voice.customer_agent import CustomerVoiceAgent
    return CustomerVoiceAgent.MANDATORY_DISCLOSURE_TEXT.get(language, CustomerVoiceAgent.MANDATORY_DISCLOSURE_TEXT["fr-FR"])


Synth = Callable[[str, str], Tuple[bytes, int, str]]


class IvrPromptCache:
    """Pre-synthesised 8 kHz PCM16 prompts (Piper on CPU), cached per text so the menu starts without
    waiting for synthesis on every call."""

    def __init__(self, synthesize: Optional[Synth] = None):
        if synthesize is None:
            from src.backend.voice.speech_engines import TextToSpeechEngine
            synthesize = TextToSpeechEngine.synthesize
        self._synth = synthesize
        self._cache: Dict[Tuple[str, str], bytes] = {}
        self._lock = threading.Lock()  # prompts are synthesised on worker threads, possibly for concurrent calls
        self.synthesis_ms: Dict[str, float] = {}

    def _segment(self, language: str, text: str) -> bytes:
        key = (language, text)
        with self._lock:
            return self._segment_locked(key, language, text)

    def _segment_locked(self, key, language: str, text: str) -> bytes:
        if key not in self._cache:
            from src.backend.voice.audiosocket_bridge import resample_pcm16
            t0 = time.perf_counter()
            pcm, rate, _ = self._synth(text, language)
            pcm = pcm[44:] if pcm[:4] == b"RIFF" else pcm
            self._cache[key] = resample_pcm16(pcm, rate, 8000) + b"\x00" * 2400  # 150 ms pause
            self.synthesis_ms[f"{language}:{text[:24]}"] = round((time.perf_counter() - t0) * 1000, 1)
        return self._cache[key]

    def _join(self, segs: List[Tuple[str, str]]) -> Tuple[bytes, int]:
        return b"".join(self._segment(lang, text) for lang, text in segs), 8000

    def menu(self, config: IvrConfig) -> Tuple[bytes, int]:
        return self._join(menu_segments(config))

    def invalid(self) -> Tuple[bytes, int]:
        return self._join(list(_INVALID))

    def disclosure(self, language: str) -> Tuple[bytes, int]:
        return self._join([(language, disclosure_text(language))])

    def turn_timeout(self, language: Optional[str]) -> Tuple[bytes, int]:
        lang = turn_timeout_language(language)
        return self._join([(lang, TURN_TIMEOUT_TEXT[lang])])

    def warm(self, config: IvrConfig) -> None:
        self.menu(config)
        self.invalid()
        for lang in set(config.keys.values()) | {config.default_language}:
            self.disclosure(lang)
            self.turn_timeout(lang)


# ------------------------------------------------------------------------------------------ tenant config
async def load_tenant_ivr_config(tenant_id: str, destination_cfg: Optional[Mapping] = None,
                                 session_factory=None) -> Optional[IvrConfig]:
    """Tenant IVR settings come only from server-side routing: the SECURITY DEFINER destination lookup
    (migration 026 returns the IVR columns) or, for a single-tenant AudioSocket listener, the tenant's own
    enabled telephony row read under that tenant's RLS context. Caller ID / SIP headers are never used."""
    cfg = IvrConfig.from_row(destination_cfg) if destination_cfg else None
    if cfg is not None:
        return cfg
    from sqlalchemy import text
    from src.backend.core.database import AsyncSessionLocal, bind_tenant_context
    factory = session_factory or AsyncSessionLocal
    async with factory() as db:
        await bind_tenant_context(db, tenant_id)
        row = (await db.execute(text(
            "SELECT ivr_enabled, ivr_language_map, ivr_default_language, ivr_timeout_ms "
            "FROM tenant_telephony_configs WHERE tenant_id = :t AND is_enabled = true "
            "ORDER BY created_at ASC LIMIT 1"), {"t": tenant_id})).mappings().first()
    return IvrConfig.from_row(dict(row)) if row else None


def make_language_selection_hook(session_factory=None):
    """AudioSocketServer.on_language_selected: records the locked language on the SIP voice session and an
    audit event, under the call's server-resolved tenant. No caller number or audio is stored."""
    async def _persist(call_uuid: str, tenant_id: str, selection: Dict[str, object]) -> None:
        import uuid as _uuid
        from src.backend.core.database import AsyncSessionLocal, bind_tenant_context
        from src.backend.models.entities import AuditEvent
        from src.backend.voice.service import VoiceSessionService
        factory = session_factory or AsyncSessionLocal
        async with factory() as db:
            await bind_tenant_context(db, tenant_id)
            svc = VoiceSessionService(db)
            sess_id = f"sip_{call_uuid[:16]}"
            sess = await svc.get_session(tenant_id, sess_id)
            if sess is None:
                sess = await svc.create_session(tenant_id=tenant_id, voice_mode="CUSTOMER", channel_type="SIP",
                                                caller_identifier=f"sip:{call_uuid[:8]}",
                                                language=str(selection["language"]), session_id=sess_id)
            sess.language = str(selection["language"])
            meta = dict(sess.metadata_json or {})
            meta["language_selection"] = dict(selection)
            sess.metadata_json = meta
            db.add(AuditEvent(id=str(_uuid.uuid4()), tenant_id=tenant_id, actor_id=None,
                              event_type="VOICE_LANGUAGE_SELECTED", resource_type="voice_session",
                              resource_id=sess_id, action="SELECT", status="SUCCESS",
                              payload={k: selection[k] for k in ("language", "source", "digit", "attempts")
                                       if k in selection}))
            await db.commit()
    return _persist
