"""Run with dbus-run-session -- python3 tests/ui/inbox_gtk.py on a GTK display."""
import pathlib
import sys
import time
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / 'src'))
from orbit.inbox import Gio, GLib, Inbox, NOTIFICATIONS  # noqa: E402


class InboxTest(unittest.TestCase):
    def wait_for(self, condition):
        end = time.monotonic() + 3
        while not condition():
            self.assertLess(time.monotonic(), end)
            GLib.MainContext.default().iteration(False)
            time.sleep(.005)

    def test_notifications(self):
        counts = []
        inbox = Inbox(counts.append)
        inbox.enable(True)
        self.addCleanup(inbox.enable, False)
        self.wait_for(lambda: inbox.listener.ready)
        bus = Gio.bus_get_sync(Gio.BusType.SESSION)
        def notify(app, body):
            args = GLib.Variant('(susssasa{sv}i)', (app, 0, '', 'Sender', body, [], {}, 3000))
            bus.call('org.example.TestInbox', '/org/freedesktop/Notifications', NOTIFICATIONS,
                     'Notify', args, None, Gio.DBusCallFlags.NO_AUTO_START, 500, None, None)
        notify('Other', 'Discord update')
        notify('Discord', '<b>Hello</b>')
        notify('Chromium', 'web.whatsapp.com\nMessage')
        notify('Firefox', 'mail.google.com\nEmail')
        self.wait_for(lambda: len(inbox.items) >= 3)
        self.assertEqual(counts[-1], 3)
        self.assertEqual(inbox.items[-1][2], 'Hello')
        inbox.selected = 'Gmail'
        inbox._clear()
        self.assertEqual([i[0] for i in inbox.items], ['WhatsApp', 'Discord'])
        inbox.enable(False)
        self.assertEqual(counts[-1], 0)


if __name__ == '__main__':
    unittest.main()
