"""Run with dbus-run-session -- python3 tests/ui/music_gtk.py on a GTK display."""
import pathlib
import sys
import time
import unittest
from unittest.mock import Mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / 'src'))
from orbit.music import Gio, GLib, MusicPanel, PATH, PLAYER, PREFIX  # noqa: E402


class MusicTest(unittest.TestCase):
    def wait_for(self, condition):
        end = time.monotonic() + 4
        while not condition():
            self.assertLess(time.monotonic(), end)
            GLib.MainContext.default().iteration(False)
            time.sleep(.005)

    def test_player_lifecycle(self):
        connection = Gio.bus_get_sync(Gio.BusType.SESSION)
        changed = Mock()
        panel = MusicPanel(connection, changed)
        self.assertFalse(panel.buttons['PlayPause'].get_sensitive())
        info = Gio.DBusNodeInfo.new_for_xml(f'''<node><interface name="{PLAYER}">
          <property name="PlaybackStatus" type="s" access="read"/>
          <property name="Position" type="x" access="read"/>
          <property name="Metadata" type="a{{sv}}" access="read"/>
          <property name="CanGoPrevious" type="b" access="read"/>
          <property name="CanSeek" type="b" access="read"/>
          <method name="SetPosition"><arg type="o" direction="in"/><arg type="x" direction="in"/></method>
          <method name="PlayPause"/><method name="Next"/>
        </interface></node>''')
        values = {'PlaybackStatus': GLib.Variant('s', 'Playing'),
                  'CanSeek': GLib.Variant('b', True),
                  'Position': GLib.Variant('x', 65_000_000),
                  'CanGoPrevious': GLib.Variant('b', False),
                  'Metadata': GLib.Variant('a{sv}', {'mpris:trackid': GLib.Variant('o', '/track/1'),
                                                    'mpris:length': GLib.Variant('x', 204_000_000),
                                                    'xesam:title': GLib.Variant('s', 'Orbit'),
                                                    'xesam:artist': GLib.Variant('as', ['A', 'B'])})}
        commands = []

        def command(bus, sender, path, interface, method, args, invocation):
            commands.append(args.unpack() if method == 'SetPosition' else method)
            invocation.return_value(None)

        registration = connection.register_object(PATH, info.interfaces[0], command,
                                                  lambda *args: values[args[-1]], None)
        self.addCleanup(connection.unregister_object, registration)
        owner = Gio.bus_own_name_on_connection(connection, PREFIX + 'Test', Gio.BusNameOwnerFlags.NONE, None, None)
        try:
            self.wait_for(lambda: panel.playing)
            readings = []
            panel.read_progress(lambda *args: readings.append(args))
            self.wait_for(lambda: readings)
            track, fraction = readings[0]
            self.assertAlmostEqual(fraction, 65 / 204)
            panel.seek(track, .5)
            self.wait_for(lambda: commands)
            self.assertEqual(commands.pop(), ('/track/1', 102_000_000))
            self.assertEqual(panel.title.get_text(), 'Orbit')
            self.assertEqual(panel.artist.get_text(), 'A, B')
            self.assertFalse(panel.buttons['Previous'].get_sensitive())
            panel.buttons['Next'].emit('clicked')
            panel.buttons['PlayPause'].emit('clicked')
            self.wait_for(lambda: len(commands) == 2)
            self.assertEqual(commands, ['Next', 'PlayPause'])
            connection.emit_signal(None, PATH, 'org.freedesktop.DBus.Properties', 'PropertiesChanged',
                                   GLib.Variant('(sa{sv}as)', (PLAYER, {'PlaybackStatus': GLib.Variant('s', 'Paused')}, [])))
            self.wait_for(lambda: not panel.playing)
            panel.read_progress(lambda *args: readings.append(args))
            self.wait_for(lambda: len(readings) == 2)
            self.assertEqual(readings[0], readings[1])
            self.assertEqual(changed.call_count, 2)
            self.assertEqual(panel.buttons['PlayPause'].get_tooltip_text(), 'Play')
        finally:
            Gio.bus_unown_name(owner)
        self.wait_for(lambda: panel.current is None)
        self.assertFalse(panel.buttons['Next'].get_sensitive())


if __name__ == '__main__':
    unittest.main()
