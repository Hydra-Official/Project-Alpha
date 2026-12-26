"""Application entry point: single instance, actions and the Win+Y summon socket."""
import json
import os
import re
import socket
import sys
import time
from pathlib import Path

import gi

gi.require_version('Gdk', '4.0')
gi.require_version('Gtk', '4.0')
from gi.repository import Gdk, Gio, GLib, Gtk  # noqa: E402

from . import host  # noqa: E402
from .paths import ROOT  # noqa: E402
from .window import PetWindow, set_ui_scale  # noqa: E402

if host.WINDOWS:
    from . import shell_windows  # noqa: E402
else:
    from .tray import Tray  # noqa: E402

# A launch racing this one's startup wants the pet shown, so early toggles do not hide it again.
STARTUP_GRACE = 2


def control_path():
    base = os.environ.get('XDG_RUNTIME_DIR') or os.environ.get('XDG_STATE_HOME') or str(Path.home() / '.local/state')
    return Path(base) / 'orbit-agent-pet-control.sock'


def ui_factor(scales, override=None, dpi=96, overlay=True):
    """The Hyprland overlay undoes the monitor scale to keep the same physical size; a regular window keeps
    GTK's scale. Windows follows display scaling, but GTK scales by whole numbers there (1 at 125 % and 150 %),
    so Orbit adds the remainder."""
    if override:
        return float(override)
    scale = max(scales, default=1)
    if host.WINDOWS:
        return dpi / 96 / scale
    return 1 / scale if overlay else 1


class OrbitApp(Gtk.Application):
    def __init__(self):
        # Windows has no dependable session bus; shell_windows provides the single instance there.
        flags = Gio.ApplicationFlags.NON_UNIQUE if host.WINDOWS else Gio.ApplicationFlags.DEFAULT_FLAGS
        super().__init__(application_id='foundation.orbit.AgentPet', flags=flags)
        self.window = None
        for name, callback in (('hide', lambda *_: self.toggle(False)), ('show', lambda *_: self.toggle(True)),
                               ('reset-position', lambda *_: self.window.reset_position()),
                               ('settings', lambda *_: self.window.show_settings()),
                               ('downloads', self._show_downloads), ('quit', lambda *_: self.quit())):
            action = Gio.SimpleAction.new(name, None)
            action.connect('activate', callback)
            self.add_action(action)

    def _show_downloads(self, *_):
        if not self.window:
            self.do_activate()
        self.window.present()
        if 'downloads' in self.window.settings['toolbar']:
            self.window.open_panel('downloads')

    def do_startup(self):
        Gtk.Application.do_startup(self)
        # Scale the stylesheet with the UI factor (see window.set_ui_scale).
        monitors = Gdk.Display.get_default().get_monitors()
        factor = ui_factor([monitors.get_item(i).get_scale() for i in range(monitors.get_n_items())],
                           os.environ.get('ORBIT_UI_SCALE'), shell_windows.system_dpi() if host.WINDOWS else 96,
                           overlay=os.environ.get('ORBIT_MODE') == 'hyprland')
        set_ui_scale(factor)
        text = (ROOT / 'src/orbit/style.css').read_text(encoding='utf-8')
        text = re.sub(r'(-?\d+(?:\.\d+)?)px', lambda m: '%gpx' % round(float(m[1]) * factor, 2), text)
        css = Gtk.CssProvider()
        css.load_from_string(text)
        Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), css, Gtk.STYLE_PROVIDER_PRIORITY_USER + 1)
        self.hold()
        # Windows needs its control channel so a second launch can toggle the pet.
        if host.WINDOWS or os.environ.get('ORBIT_MODE') == 'hyprland':
            self._listen()

    def do_activate(self):
        # A second launch raises a normal window or toggles the overlay.
        if self.window:
            if self.window.overlay_mode:
                self.toggle(not self.window.get_visible())
            else:
                self.window.present()
            return
        self.window = PetWindow(self)
        self.window.present()
        if not self.window.overlay_mode:
            return
        title = self.window.settings['petName'] + ' · your agent companion'
        items = [('Show companion', lambda: self.toggle(True)), ('Hide companion', lambda: self.toggle(False)),
                 ('Settings', self.window.show_settings), None, ('Quit Orbit', self.quit)]
        activate = lambda: self.toggle(not self.window.get_visible())  # noqa: E731
        if host.WINDOWS:
            self._shown_at = time.monotonic()
            try:
                self.tray = shell_windows.Tray(title, items, activate, self._summon_screen, on_end_session=self.quit)
            except OSError as error:
                self.tray = None
                print(f'Orbit: no tray icon or summon shortcut ({error})', file=sys.stderr)
            return
        try:
            self.tray = Tray(title, items, activate)
        except GLib.Error:
            self.tray = None

    def do_shutdown(self):
        if self.window:
            self.window.downloads.enable(False)
            self.window.close_terminal()
            self.window.notes.flush()
            self.window.save_position()
            self.window.feed.save()
            getattr(self.window.music, 'close', lambda: None)()
        if host.WINDOWS:
            # The tray goes last: closing it lets a held WM_ENDSESSION return, and Windows may then end Orbit.
            for part in (getattr(self, '_channel', None), getattr(self, 'tray', None)):
                if part:
                    part.close()
        elif hasattr(self, '_server'):
            self._server.close()
            try:
                os.unlink(control_path())
            except OSError:
                pass
        Gtk.Application.do_shutdown(self)

    def toggle(self, visible):
        if not visible:
            if self.window.panel_view == 'terminal':
                self.window.open_panel(None)
            self.window.clear_fleas()
        self.window.set_visible(visible)

    def _listen(self):
        if host.WINDOWS:
            try:
                self._channel = shell_windows.ControlServer(self._control)
            except (GLib.Error, OSError) as error:
                self._channel = None
                print(f'Orbit: no control channel; a second launch cannot toggle the pet ({error})', file=sys.stderr)
            return
        path = control_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.is_socket():
            path.unlink()
        server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        server.bind(str(path))
        os.chmod(path, 0o600)
        server.listen(4)
        server.setblocking(False)
        self._server = server
        GLib.io_add_watch(server.fileno(), GLib.IO_IN, self._accept)

    def _accept(self, *_):
        try:
            client, _ = self._server.accept()
        except OSError:
            return True
        with client:
            client.settimeout(1)
            try:
                value = json.loads(client.recv(1024).split(b'\n')[0])
                if value.get('type') != 'summon' or abs(time.time() * 1000 - value['time']) > 5000:
                    raise ValueError
                ok = self.window and self.window.summon(float(value['x']), float(value['y']))
                client.sendall(b'ok\n' if ok else b'error: could not summon pet\n')
            except (OSError, ValueError, KeyError, TypeError):
                try:
                    client.sendall(b'error: could not summon pet\n')
                except OSError:
                    pass
        return True

    def _control(self, request):
        """Windows control channel requests, already validated by shell_windows.parse_request."""
        if not self.window:
            return False
        if request['type'] == 'summon':
            return self._summon_screen(request['x'], request['y'])
        recent = time.monotonic() - getattr(self, '_shown_at', 0) < STARTUP_GRACE
        self.toggle(recent or not self.window.get_visible())
        return True

    def _summon_screen(self, x, y):
        """Drop a flea at Windows screen coordinates (GetCursorPos in this system DPI aware process)."""
        summon = getattr(self.window, 'summon_screen_point', None)
        return bool(summon and summon(x, y))


def main():
    if not host.WINDOWS:
        return OrbitApp().run(sys.argv)
    release = shell_windows.claim_instance()
    if release is None:
        return 0
    try:
        return OrbitApp().run(sys.argv)
    finally:
        release()
