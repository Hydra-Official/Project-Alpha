"""Follow Windows media sessions through media.ps1, which reads the Windows.Media.Control API."""
import contextlib
import json
import math
import os
import queue
import re
import shutil
import subprocess
import threading
import time
import weakref
from dataclasses import dataclass, replace
from pathlib import Path

from . import host
from .music import GLib, Panel, progress

HELPER = Path(__file__).with_name('media.ps1')
# GlobalSystemMediaTransportControlsSessionPlaybackStatus. Changing (2) lasts only while a track
# loads, so a player keeps its previous status through it.
STATUS = {2: None, 4: 'Playing', 5: 'Paused'}
CONTROLS = (('Play', 'play'), ('Pause', 'pause'), ('PlayPause', 'toggle'), ('Next', 'next'),
            ('Previous', 'previous'), ('Seek', 'seek'))
TIMELINE = ('start', 'end', 'position', 'minSeek', 'maxSeek', 'updated')
NAMES = {'zunemusic': 'Media Player', 'zunevideo': 'Films & TV', 'chrome': 'Chrome', 'msedge': 'Edge',
         'firefox': 'Firefox', 'spotify': 'Spotify', 'spotifymusic': 'Spotify', 'applemusicwin': 'Apple Music',
         'vlc': 'VLC'}
# A package family name ends with an underscore and a 13-character publisher hash.
FAMILY = re.compile(r'_[0-9a-z]{13}$')
# Firefox identifies itself with a 16-digit hash of its install folder.
FIREFOX = re.compile(r'[0-9A-F]{16}')
TICKS_PER_MS = 10_000
# A helper that ran this many seconds was healthy, so the next restart waits only one second.
HEALTHY = 30


@dataclass(frozen=True)
class Player:
    """One media session from a helper snapshot. Every snapshot builds new objects, so compare them by key."""
    key: tuple
    app: str
    index: int
    name: str
    status: str
    title: str = ''
    artist: str = ''
    controls: frozenset = frozenset()
    rate: float = 1.0
    start: int = 0
    end: int = 0
    position: int = 0
    min_seek: int = 0
    max_seek: int = 0
    updated: int = 0
    current: bool = False


def now_ms():
    return time.time() * 1000


def app_name(app):
    """Return a short, stable name for a SourceAppUserModelId such as Spotify.exe or Publisher.App_hash!Entry."""
    app = re.split(r'[\\/]', app.strip())[-1]
    if app[-4:].lower() == '.exe':
        app = app[:-4]
    if FIREFOX.fullmatch(app):
        return 'Firefox'
    family, _, entry = app.partition('!')
    family = FAMILY.sub('', family)
    for part in f'{entry}.{family}'.split('.'):
        if part.lower() in NAMES:
            return NAMES[part.lower()]
    # A packaged app's entry point is often just "App", so unknown apps use their package name.
    return family.split('.')[-1] or app


def _integer(value, default=None):
    return value if isinstance(value, int) and not isinstance(value, bool) else default


def _text(value):
    return value if isinstance(value, str) else ''


def _player(session, current, seen, previous):
    if not isinstance(session, dict):
        return None
    app, index, code = session.get('app'), _integer(session.get('index')), _integer(session.get('status'))
    if not isinstance(app, str) or not app or index is None or index < 0 or code is None:
        return None
    # One app can own several sessions, so number them in the order Windows lists them.
    seen[app] = seen.get(app, -1) + 1
    key = app, seen[app]
    status = STATUS.get(code, 'Stopped') or getattr(previous.get(key), 'status', 'Stopped')
    rate = session.get('rate')
    if isinstance(rate, bool) or not isinstance(rate, (int, float)) or not math.isfinite(rate) or rate <= 0:
        rate = 1
    start, end, position, min_seek, max_seek, updated = (_integer(session.get(field), 0) for field in TIMELINE)
    return Player(key, app, index, app_name(app), status, _text(session.get('title')), _text(session.get('artist')),
                  frozenset(command for command, field in CONTROLS if session.get(field) is True), float(rate),
                  start, end, position, min_seek, max_seek, updated, app == current)


def parse_message(line, previous=None):
    """Read one helper line. Return ('snapshot', players by key), ('error', text),
    ('rejected', (command, app, index)) or None when the line is malformed."""
    try:
        message = json.loads(line)
    except ValueError:
        return None
    if not isinstance(message, dict):
        return None
    if isinstance(message.get('error'), str):
        return 'error', message['error'][:80] or 'Media controls unavailable'
    if isinstance(message.get('rejected'), str):
        return 'rejected', (message['rejected'], message.get('app'), message.get('index'))
    sessions, current = message.get('sessions'), message.get('current')
    # Windows PowerShell 5.1 can collapse a one-item list or wrap a list as {"value": [...], "Count": n}.
    if isinstance(sessions, dict):
        sessions = sessions['value'] if isinstance(sessions.get('value'), list) else [sessions]
    if not isinstance(sessions, list) or not isinstance(current, str):
        return None
    players, seen = {}, {}
    for session in sessions:
        player = _player(session, current, seen, previous or {})
        if player:
            players[player.key] = player
    return 'snapshot', players


def position(player, now):
    """Return the position in ticks. Windows reports it as of the last update, so extrapolate while playing."""
    ticks = player.position
    if player.status == 'Playing' and player.updated > 0:
        ticks += max(0, now - player.updated) * TICKS_PER_MS * player.rate
    return min(max(ticks, player.start), player.end)


def player_progress(player, now):
    if player.end <= player.start:
        return None
    return progress(round(position(player, now)) - player.start, player.end - player.start)


def track_key(player):
    """Identify the current track so a delayed seek can tell whether it is stale. It stays equal across snapshots."""
    if player and player.status in ('Playing', 'Paused') and player.end > player.start:
        return player.key, player.title, player.artist, player.start, player.end
    return None


def seek_ticks(player, fraction):
    low, high = player.start, player.end - 1
    # Some apps leave the seek range at zero, so it only narrows the target when it is set.
    if player.max_seek > player.min_seek:
        low, high = max(low, player.min_seek), min(high, player.max_seek)
    return max(low, min(high, player.start + round((player.end - player.start) * fraction)))


def toggle_command(player):
    """Return the command for the play/pause button. Some apps enable Play and Pause but not the toggle."""
    if 'PlayPause' in player.controls:
        return 'PlayPause'
    command = 'Pause' if player.status == 'Playing' else 'Play'
    return command if command in player.controls else None


def command_line(command, player, ticks=None):
    """Format one helper command. JSON escapes the app id, so it cannot end the line early."""
    message = {'cmd': command, 'app': player.app, 'index': player.index}
    if ticks is not None:
        message['ticks'] = int(ticks)
    return json.dumps(message).encode() + b'\n'


def restart_delay(failures):
    """Return the seconds to wait before the next helper start: 1, 2, 4, 8, 16, then 30."""
    return min(30, 2 ** min(failures, 5))


def powershell():
    # Prefer the system copy, so a powershell.exe earlier on PATH or in the working folder is never run.
    # An empty SystemRoot would make this path relative to the working folder.
    path = Path(os.environ.get('SystemRoot') or r'C:\Windows', 'System32', 'WindowsPowerShell', 'v1.0', 'powershell.exe')
    return str(path) if path.is_file() else shutil.which('powershell')


def helper_command():
    shell = powershell()
    return [shell, '-NoLogo', '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass',
            '-File', str(HELPER)] if shell else None


def _terminate(child):
    with contextlib.suppress(OSError):
        child.terminate()


def _write(child, lines):
    # A helper that stops reading must not block the GTK thread, so this thread owns its stdin.
    with contextlib.suppress(OSError, ValueError), child.stdin:
        for line in iter(lines.get, None):
            child.stdin.write(line)
            child.stdin.flush()


class WindowsPanel(Panel):
    """Show the Windows media session that media.ps1 reports and send it commands."""

    def __init__(self, connection, on_playback, preferred=''):
        # Windows players are not on a session bus, so the connection is unused.
        super().__init__(on_playback, preferred)
        self.problem = ''
        self.snapshot = {}
        self._child = self._lines = self._token = self._timer = self._finalizer = None
        self._failures = 0
        self._closed = False
        self._refresh()
        self._start()

    def close(self):
        self._closed = True
        self._token = None
        if self._timer:
            GLib.source_remove(self._timer)
            self._timer = None
        if self._child:
            self._child = None
            # The writer closes stdin, which ends the helper even if terminating it fails.
            self._lines.put(None)
            self._finalizer()

    def track(self):
        return track_key(self.current)

    def can_seek(self, track):
        return bool(track) and track == self.track() and 'Seek' in self.current.controls

    def seek(self, track, fraction):
        if not self.can_seek(track):
            return
        player = self.current
        ticks = seek_ticks(player, fraction)
        self._send(command_line('Seek', player, ticks))
        # Show the new position until a snapshot arrives. Some apps report it only when the state changes.
        self.current = self.players[player.key] = replace(player, position=ticks, updated=now_ms())

    def read_progress(self, show):
        track = self.track()
        show(track, player_progress(self.current, now_ms()) if track else None)

    def _status(self, player):
        return player.status if player else 'Stopped'

    def _labels(self, player):
        return (player.title, player.artist) if player else ('', '')

    def _controls(self, player, playing):
        return {'Previous': 'Previous' in player.controls, 'Next': 'Next' in player.controls,
                'PlayPause': bool(toggle_command(player))}

    def _rank(self, player):
        # Snapshots rebuild players, so the selected one is matched by key. Windows' current session breaks ties.
        playing, paused, preferred, _ = super()._rank(player)
        return playing, paused, preferred, bool(self.current) and player.key == self.current.key, player.current

    def _refresh(self, *_):
        super()._refresh()
        if self.problem and not self.current:
            self.artist.set_text(self.problem)

    def _command(self, button, command):
        player = self.current
        command = toggle_command(player) if player and command == 'PlayPause' else command
        if player and command:
            self._send(command_line(command, player))

    def _send(self, line):
        if self._child:
            self._lines.put(line)

    def _start(self):
        self._timer = None
        if self._closed:
            return False
        argv = helper_command()
        try:
            child = argv and subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                              stderr=subprocess.DEVNULL, **host.NO_WINDOW)
        except OSError:
            child = None
        if not child:
            self._stopped('Could not start media controls' if argv else 'PowerShell not found')
            return False
        self._child, self._lines, self._token = child, queue.SimpleQueue(), object()
        self._finalizer = weakref.finalize(self, _terminate, child)
        threading.Thread(target=self._read, args=(child, self._token), daemon=True).start()
        threading.Thread(target=_write, args=(child, self._lines), daemon=True).start()
        return False

    def _read(self, child, token):
        started = time.monotonic()
        with contextlib.suppress(OSError, ValueError), child.stdout:
            for line in child.stdout:
                GLib.idle_add(self._received, token, line)
        child.wait()
        GLib.idle_add(self._exited, token, time.monotonic() - started)

    def _received(self, token, line):
        message = parse_message(line, self.snapshot) if token is self._token else None
        if message and message[0] == 'snapshot':
            self.problem = ''
            self.snapshot = message[1]
            self.players = dict(self.snapshot)
            self._refresh()
        elif message and message[0] == 'error':
            self.problem = message[1]
        elif message and self.current and message[1][1:] == (self.current.app, self.current.index):
            if message[1][0] == 'Seek':
                # Drop the position the app did not accept.
                self.players = dict(self.snapshot)
                self._refresh()
            self.source.set_text('Player did not accept the command')
        return False

    def _exited(self, token, ran):
        if token is self._token:
            self._child = self._token = None
            self._lines.put(None)
            self._finalizer.detach()
            if ran >= HEALTHY:
                self._failures = 0
            self._stopped(self.problem or 'Media controls stopped')
        return False

    def _stopped(self, problem):
        self.problem = problem
        self.snapshot, self.players = {}, {}
        self._refresh()
        if not self._closed:
            self._timer = GLib.timeout_add_seconds(restart_delay(self._failures), self._start)
            self._failures += 1
