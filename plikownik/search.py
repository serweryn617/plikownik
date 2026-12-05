"""Full-text search over names, titles, tags and content."""

import sqlite3
from dataclasses import dataclass
from pathlib import Path

from . import db
from .textnorm import clean_tag, normalize


@dataclass
class Hit:
    path: Path
    tags: list[str]


def search(con: sqlite3.Connection, query: str = "", tags: list[str] | None = None,
           limit: int = 20) -> list[Hit]:
    """Return files containing every word of the query and having every tag."""
    words = normalize(query).split()
    where, params = ["f.status = 'present'"], []
    # The trigram tokenizer cannot MATCH fewer than 3 characters.
    long_words = [w for w in words if len(w) >= 3]
    if long_words:
        where.append("search_index MATCH ?")
        params.append(" AND ".join('"' + w.replace('"', '""') + '"' for w in long_words))
    for word in words:
        if len(word) < 3:
            where.append("instr(s.path || ' ' || s.title || ' ' || s.tags || ' ' || s.body, ?) > 0")
            params.append(word)
    for tag in tags or []:
        where.append(
            "EXISTS (SELECT 1 FROM file_tags ft JOIN tags t ON t.id = ft.tag_id "
            "WHERE ft.file_id = f.id AND norm(t.name) = ?)")
        params.append(normalize(clean_tag(tag)))
    order = "bm25(search_index, 10.0, 5.0, 8.0, 1.0)" if long_words else "f.mtime_ns DESC"
    rows = con.execute(
        "SELECT f.id, f.relpath, r.path AS root FROM search_index s "
        "JOIN files f ON f.id = s.rowid JOIN roots r ON r.id = f.root_id "
        f"WHERE {' AND '.join(where)} ORDER BY {order} LIMIT ?",
        (*params, limit),
    ).fetchall()
    return [Hit(Path(r["root"]) / r["relpath"], db.tags_of(con, r["id"])) for r in rows]
