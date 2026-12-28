"""
Attachment scanning (control 21). A file is safe only after BOTH steps passed on its real bytes:
  1. structural checks: size ceiling, file name, and content that matches the declared type;
  2. an antivirus engine that explicitly answered "clean".
Everything else (no bytes, no scanner, timeout, unreachable engine, unknown reply, any exception)
is not safe. A verdict belongs to one SHA-256: whoever serves a file later must compare the hash.
"""
import asyncio
import hashlib
import io
import logging
import re
import struct
import zipfile
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Optional, Protocol

from src.backend.core.config import settings
from src.backend.core.media_security import (
    ALLOWED_MIME_TYPES, MAX_FILE_SIZE_BYTES, MIMEValidationError, validate_attachment_metadata,
)

logger = logging.getLogger(__name__)

CLEAN, UNSCANNED, REJECTED, INFECTED, ERROR = "clean", "unscanned", "rejected", "infected", "error"
STRUCTURAL_ENGINE = "structural"

# Archive limits. No archive type is allowed today (ARCHIVE_MIME_TYPES is empty), so every archive is
# refused; the limits still name the reason and already apply if a zip-based type is allowed later.
ARCHIVE_MIME_TYPES: frozenset = frozenset()
MAX_ARCHIVE_ENTRIES = 1000
MAX_ARCHIVE_UNCOMPRESSED_BYTES = 100 * 1024 * 1024
MAX_ARCHIVE_RATIO = 100
MAX_IMAGE_PIXELS = 64_000_000

DANGEROUS_EXTENSIONS = frozenset((
    "ade adp apk app appx bat chm class cmd cpl dll dmg docm dotm elf exe gadget hta htm html img ins iso jar jnlp "
    "js jse lnk mjs msc msi msix msp mst pif potm ppam ppsm pptm ps1 psm1 py rb reg scf scr sh sldm svg sys vb vbe vbs "
    "vhd vhdx ws wsc wsf wsh xhtml xlam xll xlsm xltm xml").split())
EXECUTABLE_MAGIC = (
    (b"MZ", "Windows executable"), (b"\x7fELF", "ELF executable"), (b"#!", "script"), (b"dex\n", "Android executable"),
    (b"\x00asm", "WebAssembly module"), (b"\xca\xfe\xba\xbe", "Mach-O or Java class"), (b"\xca\xfe\xba\xbf", "Mach-O executable"),
    (b"\xbe\xba\xfe\xca", "Mach-O executable"), (b"\xfe\xed\xfa\xce", "Mach-O executable"), (b"\xfe\xed\xfa\xcf", "Mach-O executable"),
    (b"\xce\xfa\xed\xfe", "Mach-O executable"), (b"\xcf\xfa\xed\xfe", "Mach-O executable"),
    (b"L\x00\x00\x00\x01\x14\x02\x00", "Windows shortcut"), (b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1", "legacy Office or MSI file"),
)
ARCHIVE_MAGIC = (b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08", b"7z\xbc\xaf\x27\x1c", b"Rar!\x1a\x07", b"\x1f\x8b", b"BZh",
                 b"\xfd7zXZ\x00", b"\x28\xb5\x2f\xfd", b"MSCF")
MARKUP_PREFIXES = (b"<!doctype", b"<html", b"<script", b"<svg", b"<?xml", b"<?php", b"<%")


@dataclass(frozen=True)
class EngineResult:
    status: str
    detail: str = ""


@dataclass(frozen=True)
class ScanVerdict:
    status: str
    detail: str
    engine: Optional[str] = None
    sha256: Optional[str] = None
    scanned_at: Optional[datetime] = None

    @property
    def is_safe(self) -> bool:
        return self.status == CLEAN and bool(self.engine and self.sha256 and self.scanned_at)


class ScannerAdapter(Protocol):
    name: str

    async def scan(self, data: bytes) -> EngineResult: ...


# ------------------------------------------------------------------------------ 1. structural checks
def _refuse(reason: str) -> None:
    raise MIMEValidationError(reason)


def _is_mp3(data: bytes) -> bool:
    if data.startswith(b"ID3"):
        return True
    if len(data) < 4 or data[0] != 0xFF or data[1] & 0xE0 != 0xE0:
        return False
    version, layer, bitrate, rate = (data[1] >> 3) & 3, (data[1] >> 1) & 3, data[2] >> 4, (data[2] >> 2) & 3
    return version != 1 and layer == 1 and bitrate not in (0, 15) and rate != 3      # layer bits 01 = Layer III


def _is_plain_text(data: bytes) -> bool:
    if data.lstrip(b"\xef\xbb\xbf \t\r\n").lower().startswith(MARKUP_PREFIXES):
        return False
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return False
    return not re.search(r"[\x00-\x08\x0b\x0e-\x1f\x7f]", text)


CONTENT_MATCHES = {
    "image/jpeg": lambda d: d.startswith(b"\xff\xd8\xff"),
    "image/png": lambda d: d.startswith(b"\x89PNG\r\n\x1a\n") and d[12:16] == b"IHDR" and len(d) >= 33,
    "image/webp": lambda d: d.startswith(b"RIFF") and d[8:12] == b"WEBP",
    "application/pdf": lambda d: d.startswith(b"%PDF-"),
    "audio/ogg": lambda d: d.startswith(b"OggS"),
    "audio/mpeg": _is_mp3,
    "audio/wav": lambda d: d.startswith(b"RIFF") and d[8:12] == b"WAVE",
    "text/plain": _is_plain_text,
}


def check_file_name(file_name: str, mime_type: str) -> None:
    """The last extension must belong to the declared type, and no earlier one may be executable."""
    if re.search(r"[\x00-\x1f\x7f\u200e\u200f\u202a-\u202e\u2066-\u2069]", file_name):
        _refuse("file name contains control or text-direction characters")
    # Windows drops trailing dots and spaces, so "a.pdf.exe. " would run as an .exe.
    parts = [p.strip().lower() for p in file_name.rstrip(". ").split(".")]
    if any(p in DANGEROUS_EXTENSIONS for p in parts[1:]):
        _refuse("file name has an executable, script or macro extension")
    if len(parts) > 1 and f".{parts[-1]}" not in ALLOWED_MIME_TYPES[mime_type]:
        _refuse("file extension does not match the declared type")


def check_zip(data: bytes) -> None:
    """Refuses zip bombs, encrypted or damaged archives, macros and nested executables or archives.
    Memory and time stay bounded: zipfile never returns more than the size an entry declares, and
    the declared sizes are limited first. An entry that lies about its size fails its CRC check."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            entries = archive.infolist()
            if len(entries) > MAX_ARCHIVE_ENTRIES:
                _refuse("archive has too many entries")
            total = sum(e.file_size for e in entries)
            if total > MAX_ARCHIVE_UNCOMPRESSED_BYTES or total > MAX_ARCHIVE_RATIO * max(len(data), 1):
                _refuse("archive expands beyond the limit (zip bomb)")
            for entry in entries:
                if entry.flag_bits & 0x1:
                    _refuse("archive is encrypted")
                base = entry.filename.replace("\\", "/").rsplit("/", 1)[-1].lower()
                if base == "vbaproject.bin":
                    _refuse("Office file contains macros")
                if base.rstrip(". ").rsplit(".", 1)[-1] in DANGEROUS_EXTENSIONS - {"xml"}:
                    _refuse("archive contains an executable or script")
                with archive.open(entry) as member:
                    head = member.read(16)
                    if head.startswith(ARCHIVE_MAGIC) or any(head.startswith(m) for m, _ in EXECUTABLE_MAGIC):
                        _refuse("archive contains an executable or another archive")
                    while member.read(1 << 16):
                        pass
    except MIMEValidationError:
        raise
    except Exception as exc:  # damaged, unsupported compression, wrong CRC: cannot be checked
        raise MIMEValidationError("archive cannot be read") from exc


def inspect_content(file_name: str, content_type: str, data: bytes) -> None:
    """Raises MIMEValidationError unless the bytes are what the sender declared."""
    validate_attachment_metadata(file_name, content_type, len(data))     # allowlist and size ceiling, on the real size
    mime_type = content_type.split(";")[0].strip().lower()
    check_file_name(file_name, mime_type)
    for magic, kind in EXECUTABLE_MAGIC:
        if data.startswith(magic):
            _refuse(f"content is a {kind}")
    # is_zipfile also finds a zip appended to another file (for example a JPEG that is also a JAR).
    if data.startswith(b"PK") or zipfile.is_zipfile(io.BytesIO(data)):
        check_zip(data)
        if mime_type not in ARCHIVE_MIME_TYPES:
            _refuse("archives are not allowed")
    elif data.startswith(ARCHIVE_MAGIC):
        _refuse("archives are not allowed")
    if not CONTENT_MATCHES[mime_type](data):
        _refuse("content does not match the declared type")
    if mime_type == "image/png":
        width, height = struct.unpack(">II", data[16:24])
        if not 0 < width * height <= MAX_IMAGE_PIXELS:
            _refuse("image dimensions exceed the limit")


# ------------------------------------------------------------------------------ 2. antivirus engines
class DisabledScanner:
    name = "disabled"

    async def scan(self, data: bytes) -> EngineResult:
        return EngineResult(UNSCANNED, "no antivirus engine is configured")


class ClamdScanner:
    """clamd INSTREAM client: 'zINSTREAM\\0', then <4-byte big-endian length><data> chunks, then a zero length."""
    name = "clamd"
    CHUNK = 64 * 1024

    def __init__(self, host: str = "127.0.0.1", port: int = 3310, socket_path: str = "", timeout: float = 10.0):
        self.host, self.port, self.socket_path, self.timeout = host, port, socket_path, timeout

    async def scan(self, data: bytes) -> EngineResult:
        try:
            async with asyncio.timeout(self.timeout):         # connect, send, scan and reply together
                reply = await self._instream(data)
        except TimeoutError:
            return EngineResult(ERROR, "clamd timed out")
        except Exception as exc:  # refused, reset, truncated or oversized reply, no unix sockets on this host
            return EngineResult(ERROR, f"clamd failed ({type(exc).__name__})")
        if reply == b"stream: OK":
            return EngineResult(CLEAN)
        if reply.startswith(b"stream: ") and reply.endswith(b" FOUND"):
            name = reply[len(b"stream: "):-len(b" FOUND")].decode("ascii", "replace")
            return EngineResult(INFECTED, re.sub(r"[^\w.\-/]", "_", name)[:120])
        return EngineResult(ERROR, "clamd returned an error or an unknown reply")

    async def _instream(self, data: bytes) -> bytes:
        if self.socket_path:
            reader, writer = await asyncio.open_unix_connection(self.socket_path, limit=4096)
        else:
            reader, writer = await asyncio.open_connection(self.host, self.port, limit=4096)
        try:
            writer.write(b"zINSTREAM\0")
            for start in range(0, len(data), self.CHUNK):
                chunk = data[start:start + self.CHUNK]
                writer.write(struct.pack(">I", len(chunk)) + chunk)
                await writer.drain()
            writer.write(struct.pack(">I", 0))
            await writer.drain()
            return (await reader.readuntil(b"\0"))[:-1]       # no terminator = cut off = IncompleteReadError
        finally:
            writer.transport.abort()


def scanner_from_settings() -> ScannerAdapter:
    if settings.attachment_scanner_mode == "clamd":
        return ClamdScanner(settings.clamd_host, settings.clamd_port, settings.clamd_socket_path,
                            settings.clamd_timeout_seconds)
    return DisabledScanner()


# ------------------------------------------------------------------------------ the pipeline
async def scan_attachment(file_name: str, content_type: str, file_size: int, content: Optional[bytes],
                          scanner: Optional[ScannerAdapter] = None) -> ScanVerdict:
    """Never raises. `content` is None while a channel only declares a file (an ID or a URL)."""
    digest = None
    try:
        if content is None:
            validate_attachment_metadata(file_name, content_type, file_size)
            return ScanVerdict(UNSCANNED, "the file content was not received")
        digest = hashlib.sha256(content).hexdigest()
        await asyncio.to_thread(inspect_content, file_name, content_type, content)
        scanner = scanner or scanner_from_settings()
        result = await scanner.scan(content)
        if result.status not in (CLEAN, INFECTED):
            status = UNSCANNED if result.status == UNSCANNED else ERROR
            return ScanVerdict(status, result.detail, sha256=digest)
        verdict = ScanVerdict(result.status, result.detail, scanner.name, digest, datetime.now(timezone.utc))
    except MIMEValidationError as exc:
        verdict = ScanVerdict(REJECTED, str(exc), STRUCTURAL_ENGINE, digest, datetime.now(timezone.utc))
    except Exception as exc:
        verdict = ScanVerdict(ERROR, f"scan failed ({type(exc).__name__})", sha256=digest)
    if not verdict.is_safe:
        logger.warning("attachment quarantined: status=%s engine=%s sha256=%s", verdict.status, verdict.engine, digest)
    return verdict


__all__ = ["CLEAN", "ERROR", "INFECTED", "REJECTED", "UNSCANNED", "MAX_FILE_SIZE_BYTES", "ClamdScanner", "DisabledScanner",
           "EngineResult", "ScanVerdict", "ScannerAdapter", "inspect_content", "scan_attachment", "scanner_from_settings"]
