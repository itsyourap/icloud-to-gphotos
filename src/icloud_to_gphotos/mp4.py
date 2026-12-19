"""Conservative repair of malformed trailing data on disposable MP4 staging copies."""

import hashlib
import shutil
import struct
import subprocess
from pathlib import Path
from typing import BinaryIO


def stream_hashes(path: Path) -> str | None:
    """Hash every demuxed stream without decoding or re-encoding media."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return None
    try:
        result = subprocess.run(
            [
                ffmpeg, "-nostdin", "-v", "error", "-xerror", "-protocol_whitelist", "file",
                "-f", "mov", "-i", str(path), "-map", "0", "-c", "copy",
                "-f", "streamhash", "-hash", "sha256", "-",
            ],
            capture_output=True, text=True, timeout=900, check=False,
        )
    except (OSError, subprocess.TimeoutExpired, UnicodeError):
        return None
    if (
        result.returncode or result.stderr or ",v,SHA256=" not in result.stdout
        or hashlib.sha256(b"").hexdigest() in result.stdout
    ):
        return None
    return result.stdout


def _trailer(file: BinaryIO, length: int) -> int | None:
    """Locate junk after complete boxes. Never guess the boundary of a damaged box."""
    seen: set[bytes] = set()
    offset = 0
    while offset + 8 <= length:
        file.seek(offset)
        size, kind = struct.unpack(">I4s", file.read(8))
        header = 8
        if size == 1:
            if offset + 16 > length:
                return None
            size = int.from_bytes(file.read(8), "big")
            header = 16
        if size < header:  # Includes size=0, a box extending to EOF.
            return None
        if offset + size > length:
            # A real fourcc (especially mdat) may indicate missing media, not junk.
            if (
                {b"ftyp", b"moov", b"mdat"} <= seen
                and any(byte < 32 for byte in kind)
                and length - offset <= 1024 * 1024
            ):
                return offset
            return None
        if kind in (b"moof", b"mfra"):
            return None
        seen.add(kind)
        offset += size
    return None


def repair_trailing_atom(path: Path) -> str | None:
    """Enclose an invalid trailer in a free-space box, preserving every original byte.

    The caller must verify the returned stream hashes again after ExifTool finishes.
    """
    try:
        with path.open("r+b") as file:
            offset = _trailer(file, path.stat().st_size)
            if offset is None:
                return None
            hashes = stream_hashes(path)
            if hashes is None:
                return None
            file.seek(offset)
            trailer = file.read()
            file.seek(offset)
            file.write(struct.pack(">I4s", 8 + len(trailer), b"free"))
            file.write(trailer)
            return hashes
    except (OSError, struct.error):
        return None
