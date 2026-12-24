"""Follow desktop media players and read the active track position on demand.

On Linux, players are MPRIS services on the session bus. music_windows.py follows Windows media sessions."""
import gi

gi.require_version('Gtk', '4.0')
from gi.repository import Gio, GLib, Gtk, Pango  # noqa: E402

from . import host  # noqa: E402

PREFIX = 'org.mpris.MediaPlayer2.'
PATH = '/org/mpris/MediaPlayer2'
PLAYER = 'org.mpris.MediaPlayer2.Player'
BUS = 'org.freedesktop.DBus'


def property_value(proxy, key, default=None):
    value = proxy.get_cached_property(key) if proxy else None
    return value.unpack() if value is not None else default


def status(proxy):
    return property_value(proxy, 'PlaybackStatus', 'Stopped')


def progress(position, length):
    if not isinstance(position, int) or position < 0 or not isinstance(length, int) or length <= 0:
        return None
    return min(1.0, position / length)


def player_name(player):
    if isinstance(player, Gio.DBusProxy):
        return player.get_name()[len(PREFIX):].split('.')[0]
    return player.name if player else ''


class Panel(Gtk.Box):
    """The music labels, buttons and player selection. Subclasses provide _status, _labels and _controls."""

    def __init__(self, on_playback, preferred=''):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, css_classes=['music'])
        self.on_playback = on_playback
        self.preferred = preferred
        self.players = {}
        self.current = None
        self.playing = False
        self.source, self.title, self.artist = [
            Gtk.Label(ellipsize=Pango.EllipsizeMode.END, single_line_mode=True,
                      max_width_chars=28, css_classes=[style])
            for style in ('source', 'track', 'artist')]
        for label in (self.source, self.title, self.artist):
            self.append(label)
        controls = Gtk.Box(halign=Gtk.Align.CENTER)
        self.append(controls)
        self.buttons = {}
        for command, icon, label in [('Previous', 'skip-backward', 'Previous track'),
                                     ('PlayPause', 'playback-start', 'Play'),
                                     ('Next', 'skip-forward', 'Next track')]:
            button = Gtk.Button(icon_name=f'media-{icon}-symbolic', tooltip_text=label)
            button.update_property([Gtk.AccessibleProperty.LABEL], [label])
            button.connect('clicked', self._command, command)
            controls.append(button)
            self.buttons[command] = button
        self.buttons['PlayPause'].add_css_class('play')

    def close(self):
        """Stop following players before the application exits."""

    def prefer(self, name):
        if name != self.preferred:
            self.preferred = name
            self._refresh()

    def _rank(self, player):
        state = self._status(player)
        return state == 'Playing', state == 'Paused', player_name(player) == self.preferred, player is self.current

    def _refresh(self, *_):
        # Retain the selected player on pause unless another is playing.
        self.current = player = max(self.players.values(), default=None, key=self._rank)
        state = self._status(player)
        playing = state == 'Playing'
        title, artist = self._labels(player)
        name = player_name(player)
        self.source.set_text(f'{state}  ·  {name}' if player else 'Music')
        self.title.set_text(title or name or 'No player connected')
        self.artist.set_text(artist if player else 'Start music in a desktop app or browser')
        play = self.buttons['PlayPause']
        label = 'Pause' if playing else 'Play'
        play.set_icon_name('media-playback-pause-symbolic' if playing else 'media-playback-start-symbolic')
        play.set_tooltip_text(label)
        play.update_property([Gtk.AccessibleProperty.LABEL], [label])
        enabled = self._controls(player, playing) if player else {}
        for command, button in self.buttons.items():
            button.set_sensitive(bool(enabled.get(command)))
        if self.playing != playing:
            self.playing = playing
            self.on_playback()


class MprisPanel(Panel):
    def __init__(self, connection, on_playback, preferred=''):
        super().__init__(on_playback, preferred)
        self.reading = False
        self.pending = {}
        self._refresh()
        if connection:
            connection.signal_subscribe(BUS, BUS, 'NameOwnerChanged', '/org/freedesktop/DBus',
                                        None, Gio.DBusSignalFlags.NONE, self._owner_changed)
            connection.call(BUS, '/org/freedesktop/DBus', BUS, 'ListNames', None, None,
                            Gio.DBusCallFlags.NONE, 3000, None, self._listed)
        else:
            self.artist.set_text('Session bus unavailable')

    def _listed(self, connection, result):
        try:
            names, = connection.call_finish(result).unpack()
        except GLib.Error:
            self.artist.set_text('Could not list media players')
            return
        for name in names:
            if name.startswith(PREFIX) and name not in self.players and name not in self.pending:
                self._watch(connection, name)

    def _owner_changed(self, connection, sender, path, interface, signal, params):
        name, old, new = params.unpack()
        if not name.startswith(PREFIX):
            return
        self.pending.pop(name, None)
        if self.players.pop(name, None):
            self._refresh()
        if new:
            self._watch(connection, name)

    def _watch(self, connection, name):
        token = self.pending[name] = object()

        def ready(source, result):
            if self.pending.get(name) is not token:
                return
            del self.pending[name]
            try:
                proxy = Gio.DBusProxy.new_finish(result)
            except GLib.Error:
                return
            if proxy.get_name_owner():
                self.players[name] = proxy
                proxy.connect('g-properties-changed', self._refresh)
                self._refresh()

        Gio.DBusProxy.new(connection, Gio.DBusProxyFlags.DO_NOT_AUTO_START, None,
                          name, PATH, PLAYER, None, ready)

    def track(self):
        player = self.current
        if status(player) not in ('Playing', 'Paused'):
            return None
        meta = property_value(player, 'Metadata', {})
        length = meta.get('mpris:length')
        if isinstance(length, int) and length > 0:
            return player, meta.get('mpris:trackid'), length

    def can_seek(self, track):
        player, track_id, _ = track
        return bool(track_id and GLib.Variant.is_object_path(track_id)
                    and property_value(player, 'CanSeek', False) and property_value(player, 'CanControl', True))

    def seek(self, track, fraction):
        if track != self.track() or not self.can_seek(track):
            return
        player, track_id, length = track
        target = max(0, min(length - 1, round(length * fraction)))
        player.call('SetPosition', GLib.Variant('(ox)', (track_id, target)),
                    Gio.DBusCallFlags.NO_AUTO_START, 1500, None, None)

    def read_progress(self, show):
        track = self.track()
        if not track:
            show(None, None)
            return
        player, _, length = track
        if self.reading:
            return
        self.reading = True

        def received(proxy, result):
            self.reading = False
            try:
                position, = proxy.call_finish(result).unpack()
            except GLib.Error:
                position = None
            if track == self.track():
                show(track, progress(position, length))

        # Position does not emit regular PropertiesChanged signals.
        player.call('org.freedesktop.DBus.Properties.Get', GLib.Variant('(ss)', (PLAYER, 'Position')),
                    Gio.DBusCallFlags.NO_AUTO_START, 900, None, received)

    def _status(self, player):
        return status(player)

    def _labels(self, player):
        metadata = property_value(player, 'Metadata', {})
        return metadata.get('xesam:title'), ', '.join(metadata.get('xesam:artist') or [])

    def _controls(self, player, playing):
        control = property_value(player, 'CanControl', True)
        return {command: bool(control and property_value(player, capability, True))
                for command, capability in [('Previous', 'CanGoPrevious'), ('Next', 'CanGoNext'),
                                            ('PlayPause', 'CanPause' if playing else 'CanPlay')]}

    def _command(self, button, command):
        def finished(player, result):
            try:
                player.call_finish(result)
            except GLib.Error:
                if player is self.current:
                    self.source.set_text('Player did not accept the command')

        if self.current:
            self.current.call(command, None, Gio.DBusCallFlags.NO_AUTO_START, 3000, None, finished)


if not host.WINDOWS:
    MusicPanel = MprisPanel


def __getattr__(name):
    # music_windows builds on Panel, so the Windows panel is imported only when first used.
    if name == 'MusicPanel':
        from .music_windows import WindowsPanel
        return WindowsPanel
    raise AttributeError(f'module {__name__!r} has no attribute {name!r}')
