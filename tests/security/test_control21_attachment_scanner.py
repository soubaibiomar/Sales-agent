"""
Control 21: attachment scanning. A file is safe only when the structural checks passed AND a real
engine answered "clean". FakeClamd speaks the clamd INSTREAM wire format on a local TCP socket, so the
client is tested byte for byte without the 1.5 GB daemon. Channel tests run against real PostgreSQL.
"""
import asyncio
import hashlib
import io
import json
import struct
import zipfile
import zlib

import psycopg
import pytest
from pydantic import ValidationError

from src.backend.core import attachment_scanner as sc
from src.backend.core.attachment_scanner import (
    CLEAN, ERROR, INFECTED, REJECTED, UNSCANNED, ClamdScanner, DisabledScanner, EngineResult, ScanVerdict, scan_attachment,
)
from src.backend.core.config import Settings, settings
from src.backend.integrations.email import EmailAdapter
from src.backend.integrations.webchat import WebChatAdapter
from src.backend.integrations.whatsapp import WhatsAppAdapter
from tests.security.test_control21_attachment_safety import whatsapp_payload
from tests.security.test_webchat_sessions import run, world  # noqa: F401 (fixture)

# In two parts, so that this source file is not itself reported by the antivirus of the host.
EICAR = rb"X5O!P%@AP[4\PZX54(P^)7CC)7}$EICAR-STANDARD-" + rb"ANTIVIRUS-TEST-FILE!$H+H*"
PDF = b"%PDF-1.7\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF\n"
EXE, ELF = b"MZ\x90\x00" + b"\0" * 200, b"\x7fELF\x02\x01\x01" + b"\0" * 200


def png(width=1, height=1):
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(b"\0\0")) + chunk(b"IEND", b""))


def zipped(files, compression=zipfile.ZIP_DEFLATED):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", compression) as z:
        for name, data in files.items():
            z.writestr(name, data)
    return out.getvalue()


class FakeClamd:
    """Parses zINSTREAM strictly; `mode` selects how the daemon misbehaves after the upload."""

    def __init__(self, mode="scan"):
        self.mode, self.received, self.errors = mode, [], []

    async def __aenter__(self):
        self.server = await asyncio.start_server(self._serve, "127.0.0.1", 0)
        self.port = self.server.sockets[0].getsockname()[1]
        return self

    async def __aexit__(self, *exc):
        self.server.close()

    async def _serve(self, reader, writer):
        try:
            if self.mode == "close":
                return
            assert await reader.readexactly(10) == b"zINSTREAM\0"
            data = b""
            while size := struct.unpack(">I", await reader.readexactly(4))[0]:
                data += await reader.readexactly(size)
            self.received.append(data)
            if self.mode == "hang":
                await asyncio.sleep(30)
            reply = {"scan": b"stream: Eicar-Test-Signature FOUND\0" if EICAR in data else b"stream: OK\0",
                     "limit": b"INSTREAM size limit exceeded. ERROR\0", "error": b"stream: Can't allocate memory ERROR\0",
                     "truncated": b"stream: OK", "empty": b"\0", "garbage": b"OK\0", "flood": b"A" * 100_000}[self.mode]
            writer.write(reply)
            await writer.drain()
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self.errors.append(repr(exc))
        finally:
            writer.close()


class SaysClean:
    """An engine that approves everything: only the structural checks can stop a file."""
    name = "says-clean"
    calls = 0

    async def scan(self, data):
        self.calls += 1
        return EngineResult(CLEAN)


def scan(data, name="a.pdf", mime="application/pdf", scanner=None):
    return asyncio.run(scan_attachment(name, mime, len(data or b"x"), data, scanner or SaysClean()))


def clamd_scan(data, mode="scan", timeout=5.0):
    async def body():
        async with FakeClamd(mode) as daemon:
            verdict = await scan_attachment("a.pdf", "application/pdf", len(data), data,
                                            ClamdScanner(port=daemon.port, timeout=timeout))
        return verdict, daemon
    return asyncio.run(body())


# ------------------------------------------------------------------------------ structural checks
@pytest.mark.parametrize("name, mime, data", [
    ("a.pdf", "application/pdf", PDF), ("a.png", "image/png", png()), ("a.JPG", "image/jpeg", b"\xff\xd8\xff\xe0" + b"\0" * 32),
    ("a.webp", "image/webp", b"RIFF\x24\0\0\0WEBPVP8 " + b"\0" * 24), ("a.wav", "audio/wav", b"RIFF\x24\0\0\0WAVEfmt " + b"\0" * 24),
    ("voice.ogg", "audio/ogg; codecs=opus", b"OggS" + b"\0" * 32), ("a.mp3", "audio/mpeg", b"\xff\xfb\x90\x64" + b"\0" * 32),
    ("a.mp3", "audio/mpeg", b"ID3\x04" + b"\0" * 32), ("a.txt", "text/plain", "Prix: 100 د.م\r\n\tmerci".encode()),
    ("devis.v2.pdf", "application/pdf", PDF), ("no-extension", "application/pdf", PDF)])
def test_a_genuine_file_passes_and_is_bound_to_its_hash(name, mime, data):
    v = scan(data, name, mime)
    assert (v.status, v.is_safe, v.engine, v.sha256) == (CLEAN, True, "says-clean", hashlib.sha256(data).hexdigest())


@pytest.mark.parametrize("name, mime, data, reason", [
    ("a.pdf", "application/pdf", EXE, "Windows executable"), ("a.png", "image/png", ELF, "ELF"),
    ("a.jpg", "image/jpeg", b"\xcf\xfa\xed\xfe" + b"\0" * 64, "Mach-O"), ("a.jpg", "image/jpeg", b"\xca\xfe\xba\xbe" + b"\0" * 64, "Mach-O"),
    ("a.txt", "text/plain", b"#!/bin/sh\nid\n", "script"), ("a.pdf", "application/pdf", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\0" * 64, "Office"),
    ("a.pdf", "application/pdf", png(), "does not match"), ("a.png", "image/png", PDF, "does not match"),
    ("a.wav", "audio/wav", b"RIFF\x24\0\0\0WEBPVP8 ", "does not match"), ("a.mp3", "audio/mpeg", b"\xff\xff\xff\xff", "does not match"),
    ("a.txt", "text/plain", b"a\0b", "does not match"), ("a.txt", "text/plain", b"\xff\xfe\xfa", "does not match"),
    ("a.txt", "text/plain", b"  <SCRIPT>alert(1)</script>", "does not match"),
    ("a.pdf.exe", "application/pdf", PDF, "executable, script or macro"), ("a.exe.pdf", "application/pdf", PDF, "executable, script or macro"),
    ("a.pdf.exe. ", "application/pdf", PDF, "executable, script or macro"), ("a.docm", "application/pdf", PDF, "executable, script or macro"),
    ("a.png", "application/pdf", PDF, "extension does not match"), ("a\u202efdp.png", "image/png", png(), "text-direction"),
    ("a.exe", "application/x-msdownload", EXE, "unsupported MIME"), ("a.svg", "image/svg+xml", b"<svg/>", "unsupported MIME"),
    ("a.docm", "application/vnd.ms-word.document.macroEnabled.12", b"PK\x03\x04", "unsupported MIME"),
    ("a.png", "image/png", png(60000, 60000), "dimensions"), ("a.png", "image/png", png(0, 5), "dimensions"),
    ("a.pdf", "application/pdf", b"", "greater than 0"), ("a.pdf", "application/pdf", b"\x1f\x8b\x08" + b"\0" * 32, "archives"),
    ("a.pdf", "application/pdf", b"7z\xbc\xaf\x27\x1c" + b"\0" * 32, "archives")])
def test_a_disguised_or_dangerous_file_never_reaches_the_engine(name, mime, data, reason):
    engine = SaysClean()
    v = scan(data, name, mime, engine)
    assert (v.status, v.is_safe, v.engine, engine.calls) == (REJECTED, False, "structural", 0)
    assert reason in v.detail


def test_the_size_ceiling_applies_to_the_real_bytes_not_the_declared_size():
    data = PDF + b"\0" * sc.MAX_FILE_SIZE_BYTES
    v = asyncio.run(scan_attachment("a.pdf", "application/pdf", 10, data, SaysClean()))
    assert (v.status, v.is_safe) == (REJECTED, False) and "exceeds maximum" in v.detail


def lying_zip():
    """An entry whose header claims 5000 bytes but whose stream inflates to 5 MB."""
    data, real = bytearray(zipped({"a.txt": b"\0" * 5_000_000})), struct.pack("<I", 5_000_000)
    at = data.find(real)
    while at != -1:
        data[at:at + 4] = struct.pack("<I", 5000)
        at = data.find(real, at + 1)
    return bytes(data)


@pytest.mark.parametrize("data, reason", [
    (zipped({"bomb.txt": b"\0" * 20_000_000}), "zip bomb"), (zipped({f"{i}": b"" for i in range(1001)}), "too many entries"),
    (lying_zip(), "cannot be read"), (zipped({"a.txt": b"hello"})[:-30], "cannot be read"),
    (zipped({"word/vbaProject.bin": b"x"}), "macros"), (zipped({"run.exe": b"x"}), "executable or script"),
    (zipped({"readme": EXE}, 0), "executable or another"), (zipped({"inner": zipped({"a": b"b"})}, 0), "executable or another"),
], ids=["ratio", "entries", "lying-size", "damaged", "macro", "exe-name", "exe-content", "nested"])
def test_zip_limits(data, reason, monkeypatch):
    assert reason in scan(data).detail
    # The limits must hold by themselves, not only because archives are refused today.
    monkeypatch.setattr(sc, "ARCHIVE_MIME_TYPES", frozenset({"application/pdf"}))
    monkeypatch.setitem(sc.CONTENT_MATCHES, "application/pdf", lambda d: True)
    v = scan(data)
    assert v.status == REJECTED and reason in v.detail


def test_the_absolute_archive_limit_applies_below_the_ratio_limit(monkeypatch):
    monkeypatch.setattr(sc, "MAX_ARCHIVE_UNCOMPRESSED_BYTES", 1000)
    assert "zip bomb" in scan(zipped({"a": bytes(range(256)) * 4}, 0)).detail


def test_a_harmless_archive_and_a_zip_hidden_behind_an_image_are_refused():
    harmless = zipped({"a.txt": b"hello"})
    assert "not allowed" in scan(harmless).detail
    assert "not allowed" in scan(png() + harmless, "a.png", "image/png").detail


# ------------------------------------------------------------------------------ clamd wire protocol
def test_clamd_clean_reply_makes_a_checked_file_safe():
    v, daemon = clamd_scan(PDF)
    assert (v.status, v.is_safe, v.engine) == (CLEAN, True, "clamd") and v.scanned_at is not None
    assert daemon.received == [PDF] and daemon.errors == []


def test_clamd_receives_a_large_file_unchanged_in_chunks():
    data = PDF + bytes(range(256)) * 2000                      # about 8 chunks
    v, daemon = clamd_scan(data)
    assert v.is_safe and daemon.received == [data]


def test_clamd_infected_reply_quarantines_the_file():
    v, daemon = clamd_scan(PDF + EICAR)
    assert (v.status, v.is_safe, v.engine, v.detail) == (INFECTED, False, "clamd", "Eicar-Test-Signature")
    assert daemon.received == [PDF + EICAR]


@pytest.mark.parametrize("mode", ["close", "limit", "error", "truncated", "empty", "garbage", "flood"])
def test_every_other_clamd_answer_is_an_error(mode):
    v, _ = clamd_scan(PDF, mode)
    assert (v.status, v.is_safe, v.engine) == (ERROR, False, None)


def test_a_silent_clamd_times_out():
    v, daemon = clamd_scan(PDF, "hang", timeout=0.3)
    assert (v.status, v.is_safe, v.detail) == (ERROR, False, "clamd timed out") and daemon.received == [PDF]


def test_an_unreachable_clamd_is_an_error():
    async def body():
        async with FakeClamd() as daemon:
            port = daemon.port
        return await scan_attachment("a.pdf", "application/pdf", 9, PDF, ClamdScanner(port=port, timeout=5))
    v = asyncio.run(body())
    assert (v.status, v.is_safe) == (ERROR, False)
    v = scan(PDF, scanner=ClamdScanner(socket_path="/nonexistent/clamd.sock"))
    assert (v.status, v.is_safe) == (ERROR, False)


# ------------------------------------------------------------------------------ fail closed
def test_the_default_is_disabled_and_leaves_files_unscanned():
    assert Settings.model_fields["attachment_scanner_mode"].default == "disabled"
    assert isinstance(sc.scanner_from_settings(), DisabledScanner)
    v = asyncio.run(scan_attachment("a.pdf", "application/pdf", len(PDF), PDF))
    assert (v.status, v.is_safe, v.scanned_at) == (UNSCANNED, False, None)
    assert scan(EXE, scanner=DisabledScanner()).status == REJECTED      # the structural checks run anyway


def test_an_unknown_mode_stops_the_startup():
    with pytest.raises(ValidationError):
        Settings(attachment_scanner_mode="on")


def test_settings_select_clamd(monkeypatch):
    for key, value in (("attachment_scanner_mode", "clamd"), ("clamd_host", "av"), ("clamd_port", 1234), ("clamd_timeout_seconds", 2.5)):
        monkeypatch.setattr(settings, key, value)
    s = sc.scanner_from_settings()
    assert isinstance(s, ClamdScanner) and (s.host, s.port, s.timeout) == ("av", 1234, 2.5)


@pytest.mark.parametrize("answer", [RuntimeError("boom"), None, EngineResult("OK"), EngineResult("")])
def test_a_broken_engine_never_makes_a_file_safe(answer):
    class Broken:
        name = "broken"

        async def scan(self, data):
            if isinstance(answer, Exception):
                raise answer
            return answer
    v = scan(PDF, scanner=Broken())
    assert (v.status, v.is_safe) == (ERROR, False)


def test_a_declared_file_without_bytes_is_never_scanned():
    engine = SaysClean()
    assert scan(None, scanner=engine).status == UNSCANNED and engine.calls == 0
    assert scan(None, "a.exe", "application/x-msdownload", engine).status == REJECTED


def test_a_clean_status_without_evidence_is_not_safe():
    assert ScanVerdict(CLEAN, "").is_safe is False
    assert ScanVerdict(CLEAN, "", engine="clamd", sha256="0" * 64).is_safe is False


# ------------------------------------------------------------------------------ channels -> PostgreSQL
CLAIM = {"is_safe": True, "scan_status": "clean", "sha256": "0" * 64}


def channel_events(tenant):
    declared = {"mime_type": "application/pdf", "file_size": 10, "url": "https://files.example/a.pdf", **CLAIM}
    email = {"message_id": "m", "from": "a@b.ma", "text": "x", "attachments": [
        {"filename": "a.pdf", "content_type": "application/pdf", "size": 10, **CLAIM}]}
    chat = {"message": "x", "session_id": "s", "message_id": "m", "attachments": [{"file_name": "a.pdf", **declared}]}
    whatsapp = whatsapp_payload("pn", "wamid.X.1", id="x", mime_type="application/pdf", filename="a.pdf", **CLAIM)
    return [EmailAdapter().parse_inbound_event({}, email, tenant)[0], WebChatAdapter().parse_inbound_event({}, chat, tenant)[0],
            WhatsAppAdapter().parse_inbound_event({}, whatsapp, tenant)[0]]


def ingest(world, monkeypatch, content, mode="scan", scanner_mode="clamd"):  # noqa: F811
    """Sends one attachment through each channel; returns {channel: (row, attachment in the message JSON)}."""
    from src.backend.core.database import bind_tenant_context
    from src.backend.domains.conversations.service import ConversationService
    daemons = []

    async def body(lab):
        async with FakeClamd(mode) as daemon:
            daemons.append(daemon)
            monkeypatch.setattr(settings, "attachment_scanner_mode", scanner_mode)
            monkeypatch.setattr(settings, "clamd_port", daemon.port)
            monkeypatch.setattr(settings, "clamd_timeout_seconds", 0.3 if mode == "hang" else 5.0)
            for event in channel_events(world.a):
                event.attachments[0].update(CLAIM)          # even an adapter that vouches for the file is not believed
                if content is not None:
                    event.attachment_contents = {0: content}
                async with lab.factory() as session:
                    await bind_tenant_context(session, world.a)
                    await ConversationService.process_normalized_event(session=session, event=event)
                    await session.commit()
    run(body)
    rows = world.su.execute(
        "SELECT c.channel_type, a.is_safe, a.scan_status, a.scan_engine, a.scanned_at IS NOT NULL, a.sha256, a.file_size_bytes, "
        "m.attachments_json FROM message_attachments a JOIN conversation_messages m ON m.id = a.message_id "
        "JOIN conversations c ON c.id = m.conversation_id WHERE a.tenant_id = %s", (world.a,)).fetchall()
    assert sorted(r[0] for r in rows) == ["EMAIL", "WEB_CHAT", "WHATSAPP"]
    return {r[0]: (r[1:7], json.loads(r[7])[0]) for r in rows}, daemons[0]


def test_every_channel_stores_a_clean_verdict_bound_to_the_scanned_bytes(world, monkeypatch):  # noqa: F811
    stored, daemon = ingest(world, monkeypatch, PDF)
    digest = hashlib.sha256(PDF).hexdigest()
    for row, message in stored.values():
        assert row == (True, "clean", "clamd", True, digest, len(PDF))
        assert (message["is_safe"], message["scan_status"], message["sha256"]) == (True, "clean", digest)
    assert daemon.received == [PDF] * 3


@pytest.mark.parametrize("content, mode, scanner_mode, status, engine", [
    (None, "scan", "clamd", "unscanned", None), (PDF, "scan", "disabled", "unscanned", None),
    (PDF + EICAR, "scan", "clamd", "infected", "clamd"), (EXE, "scan", "clamd", "rejected", "structural"),
    (PDF, "hang", "clamd", "error", None), (PDF, "close", "clamd", "error", None),
], ids=["no-bytes", "disabled", "infected", "executable", "timeout", "down"])
def test_every_channel_quarantines_everything_else(world, monkeypatch, content, mode, scanner_mode, status, engine):  # noqa: F811
    stored, _ = ingest(world, monkeypatch, content, mode, scanner_mode)
    for row, message in stored.values():
        assert row[:3] == (False, status, engine)
        # The sender's own "clean" claim must not survive in the message either.
        assert (message["is_safe"], message["scan_status"]) == (False, status) and message["sha256"] != CLAIM["sha256"]


def test_the_database_refuses_safe_without_a_clean_verdict(world, monkeypatch):  # noqa: F811
    ingest(world, monkeypatch, None)
    for change in ("is_safe = true", "is_safe = true, scan_status = 'clean'", "scan_status = 'whatever'",
                   "is_safe = true, scan_status = 'infected', scan_engine = 'clamd', scanned_at = now(), sha256 = repeat('0', 64)"):
        with pytest.raises(psycopg.errors.CheckViolation):
            world.su.execute(f"UPDATE message_attachments SET {change} WHERE tenant_id = %s", (world.a,))


def test_whatsapp_media_without_a_file_name_can_still_pass_the_name_check():
    """Meta sends no file name for images and audio. The generated one holds the message ID ("wamid.HB...")."""
    event, = WhatsAppAdapter().parse_inbound_event({}, whatsapp_payload("pn", "wamid.HBgM", "image", id="x", mime_type="image/png"), "t")
    att = event.attachments[0]
    assert scan(png(), att["file_name"], att["mime_type"]).status == CLEAN
