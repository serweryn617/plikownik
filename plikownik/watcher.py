"""Keep the index up to date while running.

File system events only say that *something* changed. After a quiet period the
normal scan runs, so change and move detection lives in one place. A periodic
scan catches whatever the events missed (overflows, network drives).
"""

import os
import sqlite3
import time
from collections.abc import Callable
from pathlib import Path
from threading import Event, Lock

from watchdog.events import FileSystemEvent, FileSystemEventHandler
from watchdog.observers import Observer

from . import config, library, scanner

# Reading a file also produces events ("opened"); reacting to those would make
# every scan trigger the next one.
_CHANGES = {"created", "modified", "deleted", "moved", "closed"}
_TICK = 0.25
_MAX_WAIT = 60.0     # scan even if changes never stop
_FIRST_RETRY = 60.0  # for files that could not be read
_LOAD_FACTOR = 10    # rest this many times the duration of a scan,
_MAX_REST = 60.0     # but never longer than this


class Schedule:
    """Decides when the next scan should run. Thread safe."""

    def __init__(self, delay: float, interval: float, now: float):
        self.delay, self.interval = delay, interval
        self._lock = Lock()
        self._first = self._last = None  # times of pending changes
        self._not_before = now
        self._timer = now                # periodic or retry scan; first one now
        self._retry = _FIRST_RETRY

    def changed(self, now: float) -> None:
        with self._lock:
            if self._first is None:
                self._first = now
            self._last = now

    def due(self, now: float) -> bool:
        with self._lock:
            if now < self._not_before:
                return False
            if now >= self._timer:
                return True
            return (self._first is not None
                    and now >= min(self._last + self.delay, self._first + _MAX_WAIT))

    def started(self) -> None:
        """Changes reported from now on need another scan."""
        with self._lock:
            self._first = self._last = None

    def finished(self, now: float, duration: float, failed: bool) -> None:
        with self._lock:
            self._not_before = now + min(duration * _LOAD_FACTOR, _MAX_REST)
            if failed:
                self._timer = now + min(self._retry, self.interval)
                self._retry *= 2
            else:
                self._timer = now + self.interval
                self._retry = _FIRST_RETRY


class ChangeHandler(FileSystemEventHandler):
    """Report events that concern indexed files of one folder."""

    def __init__(self, root: str, skip: set[str], schedule: Schedule):
        self.root, self.skip, self.schedule = root, skip, schedule
        self.ignore_file = os.path.join(root, config.IGNORE_FILE)
        self.ignore_mtime = None
        self.reload_patterns()

    def _ignore_file_mtime(self) -> int | None:
        try:
            return os.stat(self.ignore_file).st_mtime_ns
        except OSError:
            return None

    def reload_patterns(self) -> None:
        self.ignore_mtime = self._ignore_file_mtime()
        try:
            self.patterns = config.load_ignore_patterns(Path(self.root))
        except (OSError, UnicodeError):
            self.patterns = []  # the scan reports this

    def _relevant(self, path: str, is_directory: bool) -> bool:
        if not path or os.path.normcase(path) in self.skip:
            return False
        parts = os.path.relpath(path, self.root).split(os.sep)
        return not any(
            config.is_excluded("/".join(parts[:i + 1]),
                               is_directory or i < len(parts) - 1, self.patterns)
            for i in range(len(parts)))

    def on_any_event(self, event: FileSystemEvent) -> None:
        if event.event_type not in _CHANGES:
            return
        if event.is_directory and event.event_type == "modified":
            return  # the change inside has its own event
        # Windows also reports reads as "modified", and every scan reads this file.
        if (event.event_type == "modified"
                and os.path.normcase(os.fsdecode(event.src_path))
                == os.path.normcase(self.ignore_file)
                and self._ignore_file_mtime() == self.ignore_mtime):
            return
        paths = (event.src_path, getattr(event, "dest_path", ""))
        if any(self._relevant(os.fsdecode(p), event.is_directory) for p in paths):
            self.schedule.changed(time.monotonic())


class Watches:
    """Match the observed folders to the indexed ones."""

    def __init__(self, observer, skip: set[str], schedule: Schedule,
                 warn: Callable[[str], None]):
        self.observer, self.skip, self.schedule, self.warn = observer, skip, schedule, warn
        self.active: dict[str, tuple] = {}  # root -> (identity, watch, handler)
        self.failed: set[str] = set()

    def sync(self, roots: list[str]) -> None:
        identities = {}
        for root in roots:
            try:
                info = os.stat(root)
                identities[root] = (info.st_dev, info.st_ino)
            except OSError:
                pass  # unplugged; the scan reports it
        for root, (identity, watch, handler) in list(self.active.items()):
            if identities.get(root) == identity:
                handler.reload_patterns()
                continue
            # removed from the index, or deleted or replaced on disk
            del self.active[root]
            try:
                self.observer.unschedule(watch)
            except (OSError, KeyError):
                pass
        for root, identity in identities.items():
            if root in self.active:
                continue
            handler = ChangeHandler(root, self.skip, self.schedule)
            try:
                watch = self.observer.schedule(handler, root, recursive=True)
            except OSError as error:
                if root not in self.failed:
                    self.warn(f"cannot watch {root}, using periodic scans only: {error}")
                    self.failed.add(root)
                continue
            self.failed.discard(root)
            self.active[root] = (identity, watch, handler)


def watch(con: sqlite3.Connection, db_path: Path, interval: float, delay: float,
          log: Callable[[str], None], warn: Callable[[str], None],
          progress: Callable[[str], None] = lambda path: None,
          stop: Event | None = None) -> None:
    """Scan now, then after changes and every `interval` seconds, until stopped."""
    stop = stop or Event()
    schedule = Schedule(delay, interval, time.monotonic())
    observer = Observer()
    observer.start()
    try:
        watches = Watches(observer, scanner.database_files(db_path), schedule, warn)
        # watch before the first scan, so that nothing slips in between
        watches.sync(library.list_roots(con))
        seen_warnings: set[str] = set()
        while not stop.is_set():
            if not schedule.due(time.monotonic()):
                time.sleep(_TICK)  # unlike Event.wait, interruptible on Windows
                continue
            schedule.started()
            start = time.monotonic()
            try:
                watches.sync(library.list_roots(con))
                stats = scanner.scan(con, db_path, progress)
            except (sqlite3.Error, OSError) as error:
                con.rollback()
                warn(f"scan failed, will retry: {error}")
                failed = True
            else:
                for message in stats.warnings:
                    if message not in seen_warnings:
                        warn(message)
                seen_warnings = set(stats.warnings)
                if stats.added or stats.updated or stats.moved or stats.missing:
                    log(stats.summary())
                failed = stats.unread > 0
            end = time.monotonic()
            schedule.finished(end, end - start, failed)
    finally:
        observer.stop()
        observer.join()
