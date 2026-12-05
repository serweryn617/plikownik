"""SQLite schema and the few queries shared between modules."""

import sqlite3
from pathlib import Path

from .textnorm import normalize

SCHEMA = """
CREATE TABLE IF NOT EXISTS roots (
    id    INTEGER PRIMARY KEY,
    path  TEXT NOT NULL UNIQUE
);
CREATE TABLE IF NOT EXISTS files (
    id            INTEGER PRIMARY KEY,
    root_id       INTEGER NOT NULL REFERENCES roots(id) ON DELETE CASCADE,
    relpath       TEXT NOT NULL,
    os_file_id    TEXT,
    size          INTEGER NOT NULL,
    mtime_ns      INTEGER NOT NULL,
    content_hash  TEXT,
    extractor     TEXT NOT NULL,
    error         TEXT,
    status        TEXT NOT NULL DEFAULT 'present',  -- 'present' | 'missing'
    UNIQUE (root_id, relpath)
);
CREATE TABLE IF NOT EXISTS tags (
    id    INTEGER PRIMARY KEY,
    name  TEXT NOT NULL UNIQUE
);
CREATE TABLE IF NOT EXISTS file_tags (
    file_id  INTEGER NOT NULL REFERENCES files(id) ON DELETE CASCADE,
    tag_id   INTEGER NOT NULL REFERENCES tags(id) ON DELETE CASCADE,
    source   TEXT NOT NULL,  -- 'user' | 'native' | later 'auto'
    PRIMARY KEY (file_id, tag_id, source)
);
-- rowid = files.id; all columns hold normalized text
CREATE VIRTUAL TABLE IF NOT EXISTS search_index USING fts5(
    path, title, tags, body, tokenize = 'trigram'
);
"""


def connect(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path, timeout=30)
    con.row_factory = sqlite3.Row
    # searching and tagging keep working while `watch` writes
    con.execute("PRAGMA journal_mode = WAL")
    con.execute("PRAGMA foreign_keys = ON")
    con.create_function("norm", 1, normalize, deterministic=True)
    con.executescript(SCHEMA)
    return con


def tags_of(con: sqlite3.Connection, file_id: int) -> list[str]:
    rows = con.execute(
        "SELECT DISTINCT t.name FROM file_tags ft JOIN tags t ON t.id = ft.tag_id "
        "WHERE ft.file_id = ? ORDER BY t.name",
        (file_id,),
    )
    return [r["name"] for r in rows]


def add_tag(con: sqlite3.Connection, file_id: int, name: str, source: str) -> None:
    con.execute("INSERT OR IGNORE INTO tags (name) VALUES (?)", (name,))
    con.execute(
        "INSERT OR IGNORE INTO file_tags (file_id, tag_id, source) "
        "SELECT ?, id, ? FROM tags WHERE name = ?",
        (file_id, source, name),
    )


def refresh_indexed_tags(con: sqlite3.Connection, file_id: int) -> None:
    con.execute(
        "UPDATE search_index SET tags = ? WHERE rowid = ?",
        (normalize("\n".join(tags_of(con, file_id))), file_id),
    )


def delete_unused_tags(con: sqlite3.Connection) -> None:
    con.execute("DELETE FROM tags WHERE id NOT IN (SELECT tag_id FROM file_tags)")
