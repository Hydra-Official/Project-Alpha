"""Track new files in Downloads. Browser reports take precedence over filesystem guesses."""
import json
import socket
import sqlite3
import stat
import time
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from gi.repository import Gio, GLib

from .paths import STATE_DIR

TORRENT_PARTS = ('.!qb', '.!ut', '.!bt', '.bc!', '.bt!', '.fdmdownload')
PARTIAL = ('.crdownload', '.part', '.download', '.tdl', *TORRENT_PARTS)
ACTIVE = ('Downloading', 'Paused', 'Waiting')
HISTORY = 20


def destination(path):
    return path.with_suffix('') if path.suffix.lower() in PARTIAL else path


def size_of(path):
    try:
        info = path.lstat()
        if stat.S_ISREG(info.st_mode):
            return info.st_size
    except (OSError, ValueError):
        pass
    return None


@dataclass
class Transfer:
    path: Path
    source: Path
    updated: float
    size: int = 0
    total: int = 0
    rate: float = 0
    status: str = 'Downloading'
    reported: float | None = None
    announced: bool = False
    origin: str = ''
    modified: int = 0

    def sample(self, size, now):
        if size != self.size:
            elapsed = now - self.updated
            self.rate = (size - self.size) / elapsed if elapsed >= .25 and size > self.size else 0
            self.size, self.updated = size, now
        elif now - self.updated >= 3:
            self.rate = 0

    @property
    def fraction(self):
        return min(1, self.size / self.total) if self.total else None


class Tracker:
    def __init__(self, folder, folders=None):
        self.folder = folder
        self.folders = folders if folders is not None else {folder: ''}
        self.managed = set()
        self.active = {}
        self.recent = []
        self.events = []
        self.pending = set()
        self.moves = {}

    def origin(self, path):
        if path.suffix.lower() == '.tdl':
            return 'Telegram'
        if path in self.managed or path.suffix.lower() in TORRENT_PARTS:
            return 'Torrent'
        return self.folders.get(path.parent, '')

    def changed(self, path, other=None):
        if path.parent not in self.folders:
            return
        if path.name.startswith('.'):
            if other and other.parent in self.folders and not other.name.startswith('.'):
                self.pending.add(other)
            return
        if other and other.parent in self.folders and not other.name.startswith('.'):
            if path.suffix.lower() in PARTIAL or self.origin(path) == 'Telegram':
                self.moves[path] = other
            self.pending.add(other)
        self.pending.add(path)

    def _finish(self, item, status, now):
        self.active.pop(item.path, None)
        item.status, item.updated, item.rate = status, now, 0
        item.origin = item.origin or self.origin(item.source) or self.origin(item.path)
        self.recent = [item] + [r for r in self.recent if r.path != item.path][:HISTORY - 1]
        self.events.append((status, item.path))

    def report(self, data, now):
        if not isinstance(data, dict) or not isinstance(data.get('filename'), str):
            return
        path = Path(data['filename'])
        status = data.get('status')
        if (path.parent != self.folder or path.name.startswith('.') or '\x00' in str(path)
                or status not in ('Downloading', 'Paused', 'Complete', 'Cancelled', 'Failed')):
            return
        size, total = data.get('received'), data.get('total')
        if any(type(n) is not int or not 0 <= n < 2**63 for n in (size, total)):
            return
        item = self.active.get(path)
        if not item:
            if status not in ACTIVE and any(r.path == path and r.status == status for r in self.recent):
                return
            item = self.active[path] = Transfer(path, path, now, size)
        item.sample(size, now)
        item.reported, item.total, item.status = now, total, status
        if status not in ACTIVE:
            self._finish(item, status, now)

    def tick(self, now):
        # Coalesce bursts of writes. A browser can create a placeholder, write
        # a partial file and rename it all within a single interval.
        for source, target in self.moves.items():
            item = self.active.get(destination(source))
            if target in self.managed or (item and item.reported is not None):
                continue
            if item and item.source == source:
                del self.active[item.path]
            # Firefox can use a random temporary name and a final placeholder.
            if target.suffix.lower() not in PARTIAL and size_of(target) is not None:
                current = self.active.get(target)
                if current and current.reported is not None:
                    continue
                if any(r.path == target and now - r.updated < 2 for r in self.recent):
                    continue
                item = item or current or Transfer(target, source, now)
                item.path, item.size = target, size_of(target) or 0
                self._finish(item, 'Complete', now)
                self.pending.discard(target)
        for source in sorted(self.pending, key=lambda p: p.suffix.lower() not in PARTIAL):
            path = destination(source)
            if path in self.managed or source in self.moves or source.suffix.lower() in ('.swp', '.aria2'):
                continue
            if source.suffix.lower() == '.tmp' and self.origin(source) != 'Telegram':
                continue
            size = size_of(source)
            if size is None:
                continue
            if any(r.path == path and now - r.updated < 2 and r.reported is not None for r in self.recent):
                continue
            item = self.active.get(path)
            if not item:
                self.active[path] = Transfer(path, source, now, size, origin=self.origin(source))
            elif source != path:
                item.source = source
        self.pending.clear()
        self.moves.clear()
        for item in list(self.active.values()):
            if item.path in self.managed:
                continue
            if item.reported is not None and now - item.reported < 10:
                if item.status == 'Paused':
                    item.rate = 0
            else:
                partial = item.path != item.source
                size = size_of(item.source)
                if size is None:
                    final = size_of(item.path)
                    if partial and final is not None and (final or not item.size):
                        item.size = final
                        self._finish(item, 'Complete', now)
                    elif item.announced:
                        self._finish(item, 'Interrupted', now)
                    else:
                        self.active.pop(item.path)
                    continue
                item.sample(size, now)
                if item.origin:
                    # Preallocated files can change without growing.
                    try:
                        modified = item.source.lstat().st_mtime_ns
                    except OSError:
                        continue
                    if item.modified and modified != item.modified:
                        item.updated = now
                    item.modified = modified
                age = now - item.updated
                settle = 15 if item.origin == 'Torrent' else 4
                if not partial and age >= settle and item.source.suffix.lower() != '.tmp':
                    if size:
                        self._finish(item, 'Saved', now)
                    else:
                        self.active.pop(item.path)
                    continue
                if age >= 300:
                    self._finish(item, 'Interrupted', now)
                    continue
                item.status = 'Waiting' if age >= 15 else 'Downloading'
            if not item.announced and (item.origin or item.source != item.path or item.reported is not None or item.rate):
                item.announced = True
                self.events.append(('Started', item.path))
        events, self.events = self.events, []
        return events

    @property
    def progress(self):
        items = list(self.active.values())
        if items and all(i.total for i in items):
            return min(1, sum(i.size for i in items) / sum(i.total for i in items))
        return None


class FdmTorrents:
    """Follow FDM's local BitTorrent jobs without reading URLs or resume blobs."""

    def __init__(self, database):
        self.database = database
        self.since = int(time.time())
        self.previous = {}
        self.finished = set()
        self.checked = None

    def poll(self, tracker, now):
        if not self.database:
            return
        try:
            stamp = self.database.stat().st_mtime_ns
            wal = Path(str(self.database) + '-wal')
            if wal.is_file():
                stamp = (stamp, wal.stat().st_mtime_ns)
            if stamp != self.checked:
                uri = self.database.as_uri() + '?mode=ro'
                with closing(sqlite3.connect(uri, uri=True, timeout=0)) as db:
                    rows = db.execute("""
                        SELECT id, destinationPath, title, finishedTime FROM downloads
                        WHERE moduleUid='downloadsbt' AND (finishedTime=0 OR finishedTime>=?)
                        ORDER BY id DESC LIMIT 256
                    """, (self.since,)).fetchall()
                self.jobs = {}
                for key, folder, title, finished in rows:
                    if not folder or not title or Path(title).name != title or title in ('.', '..'):
                        continue
                    path = Path(folder) / title
                    if path.is_absolute():
                        self.jobs.setdefault(path, (key, finished))
                self.checked = stamp
        except (OSError, sqlite3.Error, ValueError, TypeError):
            return
        for path in tracker.managed - self.jobs.keys():
            if path in tracker.active:
                tracker._finish(tracker.active[path], 'Interrupted', now)
            self.previous.pop(path, None)
        tracker.managed = {p for p, (_, finished) in self.jobs.items() if not finished}
        for path, (key, finished) in self.jobs.items():
            if finished and (key, finished) in self.finished:
                continue
            item = tracker.active.get(path)
            try:
                source = path
                if not finished and not path.exists():
                    source = path.with_name(path.name + '.fdmdownload')
                info = source.lstat()
                if not (stat.S_ISREG(info.st_mode) or stat.S_ISDIR(info.st_mode)):
                    continue
                size = info.st_size if stat.S_ISREG(info.st_mode) else 0
                stamp = (size, info.st_mtime_ns, info.st_blocks)
            except (OSError, ValueError):
                if item and now - item.updated >= 10:
                    tracker._finish(item, 'Interrupted', now)
                continue
            previous = self.previous.get(path)
            self.previous[path] = stamp
            if finished:
                self.finished.add((key, finished))
                tracker.pending.discard(path)
                for temporary, final in list(tracker.moves.items()):
                    if final == path:
                        del tracker.moves[temporary]
                item = item or Transfer(path, path, now)
                item.origin, item.size = 'Torrent', size
                tracker._finish(item, 'Complete', now)
                continue
            # Ignore old paused jobs until the file actually changes.
            if not item and (previous == stamp or (previous is None and info.st_mtime < self.since - 2)):
                continue
            if not item:
                item = tracker.active[path] = Transfer(path, path, now, size)
            item.origin = 'Torrent'
            if not item.announced:
                tracker.events.append(('Started', path))
                item.announced = True
            item.sample(size, now)
            if previous != stamp:
                item.updated = now
            item.status = 'Waiting' if now - item.updated >= 15 else 'Downloading'


class DownloadWatch:
    def __init__(self, folder=None, state=STATE_DIR):
        configured = GLib.get_user_special_dir(GLib.UserDirectory.DIRECTORY_DOWNLOAD)
        self.folder = folder or (Path(configured) if configured else Path.home() / 'Downloads')
        self.endpoint = state / 'downloads.sock'
        self.monitors = {}
        self.channel = self.tracker = self.fdm = None
        self.error = ''
        self.options = {}
        self.database = None if folder else Path(GLib.get_user_data_dir()) / 'Softdeluxe/Free Download Manager/db.sqlite'

    def _watch(self, folder, origin, new=False):
        if folder in self.monitors or len(self.monitors) >= 128 or folder.is_symlink():
            return
        if folder in (Path.home(), Path('/')) or not folder.is_dir():
            return
        try:
            directory = Gio.File.new_for_path(str(folder))
            monitor = directory.monitor_directory(Gio.FileMonitorFlags.WATCH_MOVES, None)
            self.monitors[folder] = monitor
            self.tracker.folders[folder] = origin
            monitor.connect('changed', self._changed)
            # Register subdirectories for multi-file torrents. Catch files the
            # client created before the directory monitor was attached.
            if origin == 'Torrent' or new:
                for entry in folder.iterdir():
                    if entry.name.startswith('.') or entry.is_symlink():
                        continue
                    if entry.is_dir() and origin == 'Torrent':
                        self._watch(entry, origin, new)
                    elif new and entry.is_file():
                        self.tracker.changed(entry)
        except (GLib.Error, OSError):
            self.error = f'Cannot monitor {folder.name}. Check folder permissions.'

    def enable(self, enabled, options=None):
        options = options or {}
        if enabled and self.tracker and self.options != options:
            self.enable(False)
        if enabled == (self.tracker is not None):
            return
        if not enabled:
            for monitor in self.monitors.values():
                monitor.cancel()
            self.monitors.clear()
            if self.channel:
                self.channel.close()
                self.endpoint.unlink(missing_ok=True)
            self.channel = self.tracker = self.fdm = None
            return
        self.options = dict(options)
        self.tracker = Tracker(self.folder, {})
        self.error = ''
        self.fdm = FdmTorrents(self.database)
        self.roots = {self.folder / 'Telegram Desktop': 'Telegram', self.folder / 'Telegram': 'Telegram',
                      self.folder / 'Torrents': 'Torrent', self.folder / 'torrents': 'Torrent',
                      self.folder / 'Torrent': 'Torrent'}
        for key, origin in [('telegram', 'Telegram'), ('torrent', 'Torrent')]:
            if options.get(key):
                self.roots[Path(options[key])] = origin
        self._watch(self.folder, '')
        for folder, origin in self.roots.items():
            if folder == self.folder:
                self.tracker.folders[folder] = origin
            else:
                self._watch(folder, origin)
        if self.database:
            self._watch(Path.home() / 'Torrents', 'Torrent')
        if not self.monitors:
            self.error = 'Choose an available download folder in Settings → Toolbar.'
        channel = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
        try:
            self.endpoint.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            if self.endpoint.is_socket():
                self.endpoint.unlink()
            channel.bind(str(self.endpoint))
            self.endpoint.chmod(0o600)
            channel.setblocking(False)
            self.channel = channel
        except OSError:
            channel.close()
            self.error = self.error or 'Browser reports unavailable. Using folder events.'

    def _changed(self, monitor, file, other, event):
        if not file.get_path() or not self.tracker:
            return
        path = Path(file.get_path())
        if self.monitors.get(path.parent) != monitor:
            return
        kind = Gio.FileMonitorEvent
        if event in (kind.CREATED, kind.MOVED_IN, kind.RENAMED):
            target = Path(other.get_path()) if event == kind.RENAMED and other and other.get_path() else None
            created = target or path
            if created.is_dir():
                origin = self.roots.get(created, self.tracker.folders.get(created.parent))
                if origin:
                    self._watch(created, origin, new=True)
                return
            self.tracker.changed(path, target)
        elif event == kind.CHANGED and (path.suffix.lower() in PARTIAL or self.tracker.origin(path)):
            self.tracker.changed(path)

    def poll(self):
        if not self.tracker:
            return []
        now = time.monotonic()
        if self.channel:
            for _ in range(128):
                try:
                    packet = self.channel.recv(8192)
                except BlockingIOError:
                    break
                try:
                    self.tracker.report(json.loads(packet), now)
                except (UnicodeError, ValueError, RecursionError):
                    continue
        self.fdm.poll(self.tracker, now)
        return self.tracker.tick(now)
