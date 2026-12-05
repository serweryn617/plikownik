from dataclasses import dataclass, field
from typing import Protocol

# Upper bound on the indexed text of a single file.
MAX_TEXT_CHARS = 1_000_000


@dataclass
class Extracted:
    title: str = ""
    text: str = ""
    native_tags: list[str] = field(default_factory=list)


class Extractor(Protocol):
    name: str
    version: int  # bump to re-index files after changing the extractor
    extensions: frozenset[str]

    def extract(self, data: bytes) -> Extracted: ...
