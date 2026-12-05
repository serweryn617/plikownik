import codecs

from .base import Extracted


def decode(data: bytes) -> str:
    """UTF-8 first, then CP1250 for older Polish files."""
    if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return data.decode("utf-16", errors="replace")
    if b"\x00" in data:
        raise ValueError("file looks binary")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1250", errors="replace")


class TextExtractor:
    name = "text"
    version = 1
    extensions = frozenset({".txt"})

    def extract(self, data: bytes) -> Extracted:
        return Extracted(text=decode(data))
