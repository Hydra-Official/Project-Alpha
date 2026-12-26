"""Session-only inbox for supported desktop notifications."""
import html
import re
import time

import gi

gi.require_version('Gtk', '4.0')
from gi.repository import Gio, GLib, Gtk, Pango  # noqa: E402

SERVICES = {
    'Discord': ('discord.com', 'https://discord.com/channels/@me'),
    'WhatsApp': ('web.whatsapp.com', 'https://web.whatsapp.com/'),
    'Gmail': ('mail.google.com', 'https://mail.google.com/mail/'),
}
NOTIFICATIONS = 'org.freedesktop.Notifications'
RULE = ("type='method_call',interface='org.freedesktop.Notifications',"
        "path='/org/freedesktop/Notifications',member='Notify'")


def preview(app, desktop, title, body):
    """Use app identity or browser origin, ignoring service names in message text."""
    title, body = [html.unescape(re.sub(r'<[^>]+>', '', s[:2048])).strip() for s in (title, body)]
    ids = (app.lower(), desktop.lower().removesuffix('.desktop'))
    browser = any(re.search(r'firefox|chrome|chromium|brave|vivaldi|edge|zen-browser|librewolf|opera', i)
                  for i in ids)
    for name in SERVICES:
        if any(i.split('.')[-1] == name.lower() for i in ids):
            return name, ' '.join(title.split())[:120] or name, ' '.join(body.split())[:320]
    for name, (host, _) in SERVICES.items():
        origin = any(re.match(r'^(?:https?://)?' + re.escape(host) + r'(?:[/:\s]|$)', part.strip(), re.I)
                     for part in ((app, title, *body.splitlines()) if browser else (app,)))
        if origin:
            return name, ' '.join(title.split())[:120] or name, ' '.join(body.split())[:320]
    return None


class Listener:
    """Use a dedicated connection so the desktop keeps handling notifications."""
    def __init__(self, receive, unavailable):
        self.receive = receive
        self.unavailable = unavailable
        self.ready = False
        self.connection = None
        self.closed = False
        try:
            address = Gio.dbus_address_get_for_bus_sync(Gio.BusType.SESSION, None)
            flags = Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT | Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION
            Gio.DBusConnection.new_for_address(address, flags, None, None, self._connected)
        except GLib.Error:
            unavailable()

    def _connected(self, source, result):
        try:
            conn = Gio.DBusConnection.new_for_address_finish(result)
            if self.closed:
                conn.close(None, None)
                return
            self.connection = conn
            conn.set_exit_on_close(False)
            conn.add_filter(self._filter)
            conn.connect('closed', self._lost)
            conn.call('org.freedesktop.DBus', '/org/freedesktop/DBus', 'org.freedesktop.DBus.Monitoring',
                      'BecomeMonitor', GLib.Variant('(asu)', ([RULE], 0)), None,
                      Gio.DBusCallFlags.NONE, 3000, None, self._ready)
        except GLib.Error:
            if not self.closed:
                self.unavailable()

    def _ready(self, conn, result):
        try:
            conn.call_finish(result)
            self.ready = True
        except GLib.Error:
            if not self.closed:
                self.unavailable()
                self.close()

    def _lost(self, *_):
        if not self.closed:
            self.unavailable()

    def _filter(self, conn, message, incoming):
        if not incoming or message.get_message_type() != Gio.DBusMessageType.METHOD_CALL:
            return message
        if (not self.closed and message.get_interface() == NOTIFICATIONS and message.get_member() == 'Notify'
                and message.get_signature() == 'susssasa{sv}i'):
            args = message.get_body()
            desktop = args.get_child_value(6).lookup_value('desktop-entry', GLib.VariantType.new('s'))
            item = preview(args.get_child_value(0).get_string(), desktop.get_string() if desktop else '',
                           args.get_child_value(3).get_string(), args.get_child_value(4).get_string())
            if item:
                GLib.idle_add(self._deliver, item)
        # A monitor must never send method replies.
        return None

    def _deliver(self, item):
        if not self.closed:
            self.receive(item)
        return False

    def close(self):
        self.closed = True
        if self.connection and not self.connection.is_closed():
            self.connection.close(None, None)


class Inbox(Gtk.Box):
    def __init__(self, changed):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, css_classes=['messages'])
        self.changed = changed
        self.items = []
        self.listener = None
        self.selected = 'All'
        self.error = False
        header = Gtk.Box()
        header.append(Gtk.Label(label='Inbox', xalign=0, hexpand=True, css_classes=['heading']))
        self.launch = Gtk.Button(label='Open')
        self.launch.connect('clicked', lambda *_: self._open(self.selected))
        header.append(self.launch)
        self.clear = Gtk.Button(label='Clear')
        self.clear.connect('clicked', self._clear)
        header.append(self.clear)
        self.append(header)
        tabs = Gtk.Box(css_classes=['sources'])
        first = None
        for name in ('All', *SERVICES):
            tab = Gtk.ToggleButton(label=name, hexpand=True)
            if first:
                tab.set_group(first)
            else:
                first = tab
                tab.set_active(True)
            tab.connect('toggled', self._select, name)
            tabs.append(tab)
        self.append(tabs)
        self.rows = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.append(self.rows)
        self.connect('map', lambda *_: self.mark_seen())
        self._render()

    def enable(self, enabled):
        if enabled and not self.listener:
            self.error = False
            self._render()
            self.listener = Listener(self._receive, self._unavailable)
        elif not enabled and self.listener:
            self.listener.close()
            self.listener = None
            self.items.clear()
            self._render()

    def _unavailable(self):
        self.error = True
        self._render()

    def _receive(self, item):
        self.items.insert(0, [*item, time.strftime('%H:%M'), True])
        del self.items[50:]
        self._render()

    def _select(self, button, name):
        if button.get_active():
            self.selected = name
            self._render()

    def _matches(self, item):
        return self.selected in ('All', item[0])

    def _clear(self, *_):
        self.items = [item for item in self.items if not self._matches(item)]
        self._render()

    def _open(self, name):
        if name in SERVICES:
            Gtk.UriLauncher.new(SERVICES[name][1]).launch(self.get_root(), None, None)

    def _render(self):
        while child := self.rows.get_first_child():
            self.rows.remove(child)
        self.launch.set_visible(self.selected != 'All')
        visible = [item for item in self.items if self._matches(item)]
        self.clear.set_sensitive(bool(visible))
        if self.error or not visible:
            text = ('Desktop notifications are unavailable.' if self.error else
                    'New desktop notifications will appear here. Enable notifications in the app or browser.')
            self.rows.append(Gtk.Label(label=text, wrap=True, max_width_chars=32, justify=Gtk.Justification.CENTER,
                                       css_classes=['quiet']))
        for item in visible:
            name, title, body, stamp, unread = item
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            box.append(Gtk.Label(label=f'{name}  ·  {stamp}', xalign=0, css_classes=['service']))
            for value, style, lines in ((title, 'subject', 1), (body, 'preview', 2)):
                if value:
                    box.append(Gtk.Label(label=value, xalign=0, wrap=True, lines=lines, max_width_chars=30,
                                         wrap_mode=Pango.WrapMode.WORD_CHAR, ellipsize=Pango.EllipsizeMode.END,
                                         css_classes=[style]))
            row = Gtk.Button(child=box, css_classes=['message'], tooltip_text=f'Open {name}')
            row.connect('clicked', lambda _, service=name: self._open(service))
            self.rows.append(row)
        self.mark_seen()

    def mark_seen(self):
        if self.get_mapped():
            for item in self.items:
                if self._matches(item):
                    item[-1] = False
        self.changed(sum(item[-1] for item in self.items))
