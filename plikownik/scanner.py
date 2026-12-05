"""Walk the indexed folders and bring the database up to date.

Steps: stat every file, recognise moved files, (re)index new and changed ones,
then mark the rest as missing. Missing entries keep their tags.
"""

import hashlib
import os
import sqlite3
import stat
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from . import config, db, extractors
from .textnorm import clean_tag, normalize

# Windows attributes of cloud placeholders; reading them would download the file.
_CLOUD_ATTRIBUTES = 0x1000 | 0x40000 | 0x400000
_COMMIT_EVERY = 100
_COMMIT_SECONDS = 1.0  # let `tag` write while a long scan runs
_JUNCTION_TAG = 0xA0000003  # Windows directory junction


def _is_junction(entry: os.DirEntry) -> bool:
    """Junctions are not reported as symlinks and may form loops."""
    return getattr(entry.stat(follow_symlinks=False), "st_reparse_tag", 0) == _JUNCTION_TAG


@dataclass
class ScanStats:
    added: int = 0
    updated: int = 0
    moved: int = 0
    missing: int = 0
    unchanged: int = 0
    unread: int = 0  # files to retry because reading failed
    warnings: list[str] = field(default_factory=list)

    def summary(self) -> str:
        return (f"added {self.added}, updated {self.updated}, moved {self.moved}, "
                f"missing {self.missing}, unchanged {self.unchanged}")


@dataclass
class Found:
    root_id: int
    relpath: str
    path: str
    size: int
    mtime_ns: int
    os_file_id: str | None
    extractor: str  # "name:version", or why the content is not read

    @property
    def key(self) -> tuple[int, str]:
        return self.root_id, self.relpath

    @property
    def readable(self) -> bool:
        return self.extractor != "cloud" and self.size <= config.MAX_CONTENT_BYTES


def _signature(relpath: str, info: os.stat_result) -> str:
    if getattr(info, "st_file_attributes", 0) & _CLOUD_ATTRIBUTES:
        return "cloud"
    extractor = extractors.for_path(relpath)
    if extractor is None:
        return "none"
    if info.st_size > config.MAX_CONTENT_BYTES:
        return "too-large"
    return f"{extractor.name}:{extractor.version}"


def _walk(root_id: int, root: Path, patterns: list[str], skip: set[str],
          stats: ScanStats, unknown: list[tuple[int, str]]):
    """Yield files under root. Unreadable places are recorded in `unknown`."""
    stack = [""]
    while stack:
        prefix = stack.pop()
        directory = os.path.join(root, prefix) if prefix else str(root)
        try:
            with os.scandir(directory) as iterator:
                entries = list(iterator)
        except OSError as error:
            stats.warnings.append(f"cannot read {directory}: {error.strerror}")
            unknown.append((root_id, prefix))
            continue
        for entry in entries:
            relpath = prefix + entry.name
            try:
                relpath.encode("utf-8")
            except UnicodeEncodeError:
                stats.warnings.append(f"skipped, name is not valid UTF-8: {relpath!r}")
                continue
            try:
                if entry.is_symlink():
                    continue
                is_dir = entry.is_dir(follow_symlinks=False)
                if config.is_excluded(relpath, is_dir, patterns):
                    continue
                if is_dir:
                    if not _is_junction(entry):
                        stack.append(relpath + "/")
                    continue
                # os.stat, not entry.stat(): the latter has no inode on Windows
                info = os.stat(entry.path, follow_symlinks=False)
            except OSError as error:
                stats.warnings.append(f"cannot read {entry.path}: {error.strerror}")
                unknown.append((root_id, relpath))
                continue
            if not stat.S_ISREG(info.st_mode) or os.path.normcase(entry.path) in skip:
                continue
            os_file_id = f"{info.st_dev}:{info.st_ino}" if info.st_ino else None
            yield Found(root_id, relpath, entry.path, info.st_size, info.st_mtime_ns,
                        os_file_id, _signature(relpath, info))


def _digest(data: bytes) -> str:
    return hashlib.blake2b(data, digest_size=32).hexdigest()


def _hash_file(found: Found) -> str | None:
    if not found.readable:
        return None
    try:
        with open(found.path, "rb") as handle:
            return _digest(handle.read(config.MAX_CONTENT_BYTES + 1))
    except OSError:
        return None


def _match_moves(new: list[Found], gone: list[sqlite3.Row]) -> list[tuple[sqlite3.Row, Found]]:
    """Pair disappeared entries with new paths, strongest evidence first."""
    if not new or not gone:
        return []
    hashes = {f.key: _hash_file(f) for f in new}

    def name(path: str) -> str:
        return path.rsplit("/", 1)[-1]

    def same_hash(row, f):
        return f.size > 0 and row["content_hash"] is not None and row["content_hash"] == hashes[f.key]

    def same_id(row, f):
        return f.os_file_id is not None and row["os_file_id"] == f.os_file_id

    rules = (
        lambda row, f: same_id(row, f) and same_hash(row, f),
        lambda row, f: same_id(row, f) and (row["size"], row["mtime_ns"]) == (f.size, f.mtime_ns),
        lambda row, f: same_hash(row, f) and name(row["relpath"]) == name(f.relpath),
        same_hash,
        # moved and edited between scans
        lambda row, f: same_id(row, f) and name(row["relpath"]) == name(f.relpath),
    )
    pairs, used_rows, used_paths = [], set(), set()
    for rule in rules:
        # index by the cheap keys to avoid comparing everything with everything
        by_key: dict = {}
        for row in gone:
            if row["id"] not in used_rows:
                for key in (("hash", row["content_hash"]), ("id", row["os_file_id"])):
                    if key[1] is not None:
                        by_key.setdefault(key, []).append(row)
        for found in new:
            if found.key in used_paths:
                continue
            candidates = (by_key.get(("id", found.os_file_id), [])
                          + by_key.get(("hash", hashes[found.key]), []))
            for row in candidates:
                same_place = (row["root_id"], row["relpath"]) == found.key
                if row["id"] not in used_rows and not same_place and rule(row, found):
                    pairs.append((row, found))
                    used_rows.add(row["id"])
                    used_paths.add(found.key)
                    break
    return pairs


def _apply_moves(con: sqlite3.Connection, pairs, rows: dict) -> None:
    moving = {row["id"] for row, _ in pairs}
    # Park the moved rows first so that no path is occupied twice.
    for row, _ in pairs:
        con.execute("UPDATE files SET relpath = ? WHERE id = ?", (f"\0{row['id']}", row["id"]))
        rows.pop((row["root_id"], row["relpath"]), None)
    for row, found in pairs:
        stale = rows.pop(found.key, None)
        if stale is not None and stale["id"] not in moving:
            con.execute("DELETE FROM files WHERE id = ?", (stale["id"],))
        con.execute("UPDATE files SET root_id = ?, relpath = ?, os_file_id = ? WHERE id = ?",
                    (found.root_id, found.relpath, found.os_file_id, row["id"]))
        con.execute("UPDATE search_index SET path = ? WHERE rowid = ?",
                    (normalize(found.relpath), row["id"]))
        rows[found.key] = con.execute("SELECT * FROM files WHERE id = ?", (row["id"],)).fetchone()


def _is_unchanged(row: sqlite3.Row, found: Found) -> bool:
    return (row["status"] == "present"
            and (row["size"], row["mtime_ns"], row["extractor"])
            == (found.size, found.mtime_ns, found.extractor))


def _index(con: sqlite3.Connection, found: Found, row: sqlite3.Row | None,
           stats: ScanStats) -> bool:
    """(Re)index one file. Return False if the existing entry was left as is."""
    data, content_hash, error = None, None, None
    size = found.size
    if found.readable:
        try:
            with open(found.path, "rb") as handle:
                data = handle.read(config.MAX_CONTENT_BYTES + 1)
            content_hash = _digest(data)
        except OSError as exc:
            error = exc.strerror or str(exc)
            stats.warnings.append(f"cannot read {found.path}: {error}")
            stats.unread += 1
            if row is not None:
                return False  # keep what we have; the next scan retries
            size = -1  # never matches, so the next scan retries

    result = extractors.Extracted()
    extractor = extractors.for_path(found.relpath)
    if data is not None and extractor is not None and found.extractor != "too-large":
        try:
            result = extractor.extract(data)
        except Exception as exc:  # one damaged file must not stop the scan
            error = str(exc)
            stats.warnings.append(f"no content for {found.path}: {error}")

    values = (found.os_file_id, size, found.mtime_ns, content_hash, found.extractor, error)
    if row is None:
        file_id = con.execute(
            "INSERT INTO files (os_file_id, size, mtime_ns, content_hash, extractor, error,"
            " root_id, relpath) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            values + found.key,
        ).lastrowid
    else:
        file_id = row["id"]
        con.execute(
            "UPDATE files SET os_file_id = ?, size = ?, mtime_ns = ?, content_hash = ?,"
            " extractor = ?, error = ?, status = 'present' WHERE id = ?",
            values + (file_id,),
        )

    # Tags from the file itself are replaced; user tags are never touched.
    con.execute("DELETE FROM file_tags WHERE file_id = ? AND source = 'native'", (file_id,))
    for tag in result.native_tags:
        if cleaned := clean_tag(tag):
            db.add_tag(con, file_id, cleaned, "native")

    # PDF and YAML text may contain lone surrogates, which SQLite rejects.
    def safe(text: str) -> str:
        return normalize(text.encode("utf-8", "replace").decode("utf-8"))

    con.execute("DELETE FROM search_index WHERE rowid = ?", (file_id,))
    con.execute(
        "INSERT INTO search_index (rowid, path, title, tags, body) VALUES (?, ?, ?, ?, ?)",
        (file_id, normalize(found.relpath), safe(result.title),
         normalize("\n".join(db.tags_of(con, file_id))),
         safe(result.text[:extractors.MAX_TEXT_CHARS])),
    )
    return True


def database_files(db_path: Path) -> set[str]:
    """Paths of our own database, which must never be indexed or watched."""
    database = str(db_path.resolve())
    return {os.path.normcase(database + s) for s in ("", "-journal", "-wal", "-shm")}


def scan(con: sqlite3.Connection, db_path: Path,
         progress: Callable[[str], None] = lambda path: None) -> ScanStats:
    stats = ScanStats()
    skip = database_files(db_path)

    found: dict[tuple[int, str], Found] = {}
    unknown: list[tuple[int, str]] = []
    scanned_roots = set()
    for root_row in con.execute("SELECT id, path FROM roots").fetchall():
        root = Path(root_row["path"])
        if not root.is_dir():
            stats.warnings.append(f"folder not available, skipped: {root}")
            continue
        try:
            patterns = config.load_ignore_patterns(root)
        except (OSError, UnicodeError) as error:
            stats.warnings.append(f"cannot read {config.IGNORE_FILE}, skipped {root}: {error}")
            continue
        scanned_roots.add(root_row["id"])
        for item in _walk(root_row["id"], root, patterns, skip, stats, unknown):
            found[item.key] = item

    rows = {(r["root_id"], r["relpath"]): r
            for r in con.execute("SELECT * FROM files").fetchall()
            if r["root_id"] in scanned_roots}

    def is_unknown(key):
        return any(key[0] == root_id and (key[1] == prefix or
                   (prefix.endswith("/") or not prefix) and key[1].startswith(prefix))
                   for root_id, prefix in unknown)

    gone = [row for key, row in rows.items() if key not in found and not is_unknown(key)]
    new = []
    for key, item in found.items():
        row = rows.get(key)
        # a different file may now occupy the path of a missing one
        if row is None or (row["status"] == "missing" and row["content_hash"] != _hash_file(item)):
            new.append(item)

    with con:
        pairs = _match_moves(new, gone)
        _apply_moves(con, pairs, rows)
    stats.moved = len(pairs)
    moved_keys = {item.key for _, item in pairs}

    pending, last_commit = 0, time.monotonic()
    for key, item in found.items():
        row = rows.get(key)
        if row is not None and _is_unchanged(row, item):
            if key not in moved_keys:
                stats.unchanged += 1
            continue
        progress(item.path)
        if _index(con, item, row, stats) and key not in moved_keys:
            if row is None:
                stats.added += 1
            else:
                stats.updated += 1
        pending += 1
        if pending >= _COMMIT_EVERY or time.monotonic() - last_commit >= _COMMIT_SECONDS:
            con.commit()
            pending, last_commit = 0, time.monotonic()

    for key, row in rows.items():
        if key not in found and not is_unknown(key) and row["status"] == "present":
            con.execute("UPDATE files SET status = 'missing' WHERE id = ?", (row["id"],))
            # do not keep the text of deleted or newly excluded files
            con.execute("DELETE FROM search_index WHERE rowid = ?", (row["id"],))
            stats.missing += 1

    db.delete_unused_tags(con)
    con.commit()
    return stats
