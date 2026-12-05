"""Managing indexed folders and user tags."""

import os
import sqlite3
from pathlib import Path

from . import db
from .textnorm import clean_tag


class LibraryError(Exception):
    pass


def _inside(path: Path, parent: Path) -> bool:
    return Path(os.path.normcase(path)).is_relative_to(os.path.normcase(parent))


def add_root(con: sqlite3.Connection, folder: str) -> Path:
    path = Path(folder).expanduser().resolve()
    if not path.is_dir():
        raise LibraryError(f"not a folder: {path}")
    for row in con.execute("SELECT path FROM roots"):
        other = Path(row["path"])
        if _inside(path, other) or _inside(other, path):
            raise LibraryError(f"overlaps with an indexed folder: {other}")
    with con:
        con.execute("INSERT INTO roots (path) VALUES (?)", (str(path),))
    return path


def list_roots(con: sqlite3.Connection) -> list[str]:
    return [r["path"] for r in con.execute("SELECT path FROM roots ORDER BY path")]


def remove_root(con: sqlite3.Connection, folder: str) -> None:
    """Forget a folder, including the tags of its files. Files stay on disk."""
    path = os.path.normcase(Path(folder).expanduser().resolve())
    for row in con.execute("SELECT id, path FROM roots").fetchall():
        if os.path.normcase(row["path"]) == path:
            with con:
                con.execute("DELETE FROM search_index WHERE rowid IN "
                            "(SELECT id FROM files WHERE root_id = ?)", (row["id"],))
                con.execute("DELETE FROM roots WHERE id = ?", (row["id"],))
                db.delete_unused_tags(con)
            return
    raise LibraryError(f"folder is not indexed: {folder}")


def find_file(con: sqlite3.Connection, file: str) -> int:
    path = Path(file).expanduser().resolve()
    for root in con.execute("SELECT id, path FROM roots").fetchall():
        if not _inside(path, Path(root["path"])):
            continue
        relpath = Path(*path.parts[len(Path(root["path"]).parts):]).as_posix()
        for row in con.execute(
                "SELECT id, relpath FROM files WHERE root_id = ? AND status = 'present'",
                (root["id"],)):
            if os.path.normcase(row["relpath"]) == os.path.normcase(relpath):
                return row["id"]
    raise LibraryError(f"file is not in the index (run scan first?): {path}")


def edit_tags(con: sqlite3.Connection, file: str, add: list[str], remove: list[str]) -> list[str]:
    """Add or remove user tags and return all tags of the file."""
    file_id = find_file(con, file)
    with con:
        for tag in filter(None, map(clean_tag, add)):
            db.add_tag(con, file_id, tag, "user")
        for tag in filter(None, map(clean_tag, remove)):
            con.execute(
                "DELETE FROM file_tags WHERE file_id = ? AND source = 'user' "
                "AND tag_id = (SELECT id FROM tags WHERE name = ?)", (file_id, tag))
        db.refresh_indexed_tags(con, file_id)
        db.delete_unused_tags(con)
    return db.tags_of(con, file_id)
