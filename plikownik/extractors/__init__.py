"""Extractor registry. Add new file types here."""

from pathlib import PurePath

from .base import MAX_TEXT_CHARS, Extracted, Extractor
from .markdown import MarkdownExtractor
from .pdf import PdfExtractor
from .text import TextExtractor

_EXTRACTORS: list[Extractor] = [TextExtractor(), MarkdownExtractor(), PdfExtractor()]
_BY_EXTENSION = {ext: e for e in _EXTRACTORS for ext in e.extensions}


def for_path(path: str) -> Extractor | None:
    return _BY_EXTENSION.get(PurePath(path).suffix.lower())


__all__ = ["MAX_TEXT_CHARS", "Extracted", "Extractor", "for_path"]
