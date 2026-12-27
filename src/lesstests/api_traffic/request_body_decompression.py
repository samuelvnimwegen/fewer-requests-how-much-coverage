"""Read recorded bodies without changing HTTP negotiation."""

import gzip
import zlib
from importlib import import_module


class Brotli:
    """Optional decoder with an output limit for each recorded body."""

    LIMIT = 8 * 1024 * 1024
    HELP = "For br, install Brotli with bounded decoding support and check the recorded stream."

    @classmethod
    def read(cls, data: bytes) -> bytes | None:
        """Decode a single complete stream.

        Returns:
            The plain bytes, or None for missing support, errors or excess output.
        """
        try:
            module = import_module("brotli")
        except ImportError:
            return None
        try:
            decoder = module.Decompressor()
            body = decoder.process(data, output_buffer_limit=cls.LIMIT + 1)
            if decoder.is_finished() and len(body) <= cls.LIMIT:
                return body
        except (module.error, TypeError, AttributeError):
            pass
        return None


def plain_body(data: bytes, coding: str) -> bytes | None:
    """Open one coding, allowing a client to have already decoded the body.

    Returns:
        The decoded bytes or None for unreadable labelled binary data.
    """
    if not data:
        return data
    if not coding or coding == "gzip":
        try:
            return gzip.decompress(data) if coding or data[:2] == b"\x1f\x8b" else data
        except (OSError, EOFError, zlib.error):
            if not coding:
                return data
    if coding == "br" and (plain := Brotli.read(data)) is not None:
        return plain
    try:
        data.decode("utf-8")
        return data
    except UnicodeDecodeError:
        return None
