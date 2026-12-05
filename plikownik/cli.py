import argparse
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

from . import config, db, library, priority, scanner, search, watcher


def _positive(value: str) -> float:
    number = float(value)
    if not 0 < number < float("inf"):
        raise argparse.ArgumentTypeError("must be a positive number")
    return number


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="plikownik", description="Index and find your files.")
    parser.add_argument("--db", type=Path, help="database file (or set PLIKOWNIK_DB)")
    commands = parser.add_subparsers(dest="command", required=True)

    commands.add_parser("add", help="add a folder to the index").add_argument("folder")
    commands.add_parser("remove", help="forget a folder and its tags").add_argument("folder")
    commands.add_parser("roots", help="list indexed folders")

    scan = commands.add_parser("scan", help="update the index")
    scan.add_argument("-v", "--verbose", action="store_true", help="print processed files")

    watch = commands.add_parser("watch", help="keep the index up to date until Ctrl+C")
    watch.add_argument("--interval", type=_positive, default=30,
                       help="minutes between full scans (default: %(default)s)")
    watch.add_argument("--delay", type=_positive, default=3,
                       help="quiet seconds after a change (default: %(default)s)")
    watch.add_argument("-v", "--verbose", action="store_true", help="print processed files")

    find = commands.add_parser("search", help="find files")
    find.add_argument("words", nargs="*")
    find.add_argument("-t", "--tag", action="append", default=[], help="require a tag")
    find.add_argument("-n", "--limit", type=int, default=20)

    tag = commands.add_parser("tag", help="show or edit tags of a file")
    tag.add_argument("file")
    tag.add_argument("tags", nargs="*", help="tags to add")
    tag.add_argument("-r", "--remove", action="append", default=[], help="tag to remove")
    return parser


def _log(message: str) -> None:
    print(f"{datetime.now():%H:%M:%S} {message}", flush=True)


def _warn(message: str) -> None:
    print(f"warning: {message}", file=sys.stderr, flush=True)


def _require_folders(con: sqlite3.Connection) -> None:
    if not library.list_roots(con):
        raise library.LibraryError("no folders yet; use: plikownik add FOLDER")


def _run(args: argparse.Namespace, con: sqlite3.Connection, db_path: Path) -> int:
    if args.command == "add":
        print(f"added {library.add_root(con, args.folder)}; now run: plikownik scan")
    elif args.command == "remove":
        library.remove_root(con, args.folder)
        print("removed")
    elif args.command == "roots":
        print("\n".join(library.list_roots(con)) or "no folders yet")
    elif args.command == "scan":
        _require_folders(con)
        progress = (lambda path: print(path)) if args.verbose else (lambda path: None)
        stats = scanner.scan(con, db_path, progress)
        for warning in stats.warnings:
            _warn(warning)
        print(stats.summary())
    elif args.command == "watch":
        _require_folders(con)
        if not priority.lower_priority():
            _warn("could not lower the process priority")
        progress = _log if args.verbose else (lambda path: None)
        _log("watching, press Ctrl+C to stop")
        try:
            watcher.watch(con, db_path, args.interval * 60, args.delay, _log, _warn, progress)
        except KeyboardInterrupt:
            _log("stopped")
    elif args.command == "search":
        if not args.words and not args.tag:
            raise library.LibraryError("give at least one word or --tag")
        hits = search.search(con, " ".join(args.words), args.tag, args.limit)
        for hit in hits:
            tags = " ".join(f"[{t}]" for t in hit.tags)
            print(f"{hit.path}  {tags}".rstrip())
        return 0 if hits else 1
    elif args.command == "tag":
        tags = library.edit_tags(con, args.file, args.tags, args.remove)
        print(", ".join(tags) or "no tags")
    return 0


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        # a console code page may not cover every file name
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    args = _parser().parse_args(argv)
    db_path = args.db or config.default_db_path()
    try:
        con = db.connect(db_path)
        try:
            return _run(args, con, db_path)
        finally:
            con.close()
    except (library.LibraryError, sqlite3.Error, OSError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130
