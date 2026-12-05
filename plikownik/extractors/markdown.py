import re

import yaml

from .base import Extracted
from .text import decode

_FRONTMATTER = re.compile(r"\A---[ \t]*\n(.*?)\n(?:---|\.\.\.)[ \t]*(?:\n|\Z)", re.DOTALL)
_FENCE = re.compile(r"^[ \t]*(```|~~~).*?^[ \t]*\1[^\n]*$", re.DOTALL | re.MULTILINE)
_INLINE_CODE = re.compile(r"`[^`\n]*`")
_HASHTAG = re.compile(r"(?<!\S)#([^\W\d_][\w/-]*)")
_HEADING = re.compile(r"^#{1,6}[ \t]+(.+?)[ \t#]*$", re.MULTILINE)


def _frontmatter(text: str) -> tuple[dict, str]:
    match = _FRONTMATTER.match(text)
    if not match:
        return {}, text
    try:
        meta = yaml.safe_load(match.group(1))
    except Exception:  # a broken header must not hide the whole document
        return {}, text
    if not isinstance(meta, dict):
        return {}, text
    return meta, text[match.end():]


def _tag_list(value) -> list[str]:
    if isinstance(value, str):
        return [t for t in re.split(r"[,\s]+", value) if t]
    if isinstance(value, list):
        return [str(t) for t in value if isinstance(t, (str, int, float))]
    return []


class MarkdownExtractor:
    name = "markdown"
    version = 1
    extensions = frozenset({".md", ".markdown"})

    def extract(self, data: bytes) -> Extracted:
        text = decode(data).replace("\r\n", "\n")
        meta, body = _frontmatter(text)
        prose = _INLINE_CODE.sub(" ", _FENCE.sub(" ", body))
        heading = _HEADING.search(_FENCE.sub(" ", body))
        title = meta.get("title") or (heading.group(1) if heading else "")
        tags = _tag_list(meta.get("tags")) + _HASHTAG.findall(prose)
        return Extracted(title=str(title), text=body, native_tags=tags)
