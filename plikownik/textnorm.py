"""Normalization shared by indexing and searching."""

import unicodedata

# "ł" has no Unicode decomposition, so it has to be replaced explicitly.
_EXTRA = str.maketrans({"ł": "l"})


def normalize(text: str) -> str:
    """Casefold and strip diacritics: "Łącze" -> "lacze"."""
    decomposed = unicodedata.normalize("NFKD", text.casefold().translate(_EXTRA))
    return "".join(c for c in decomposed if not unicodedata.combining(c))


def clean_tag(tag: str) -> str:
    return " ".join(tag.strip().lstrip("#").split()).casefold()
