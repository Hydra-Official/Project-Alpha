"""Downloads list and toolbar progress ring."""
import math

import gi

gi.require_version('Gtk', '4.0')
from gi.repository import Gio, GLib, Gtk, Pango  # noqa: E402

from .downloads import DownloadWatch, size_of


def details(item):
    text = [item.status, GLib.format_size(item.size)]
    if item.origin:
        text[0] = f'{item.origin} · {item.status}'
    if item.total:
        text[1] += ' / ' + GLib.format_size(item.total)
        text.append(f'{int(item.fraction * 100)}%')
    if item.rate and item.status == 'Downloading':
        text.append(f'{GLib.format_size(int(item.rate))}/s')
        if item.total > item.size:
            seconds = math.ceil((item.total - item.size) / item.rate)
            text.append(f'{seconds // 60}m {seconds % 60}s left' if seconds >= 60 else f'{seconds}s left')
    return '  ·  '.join(text)


class Ring(Gtk.DrawingArea):
    def __init__(self):
        super().__init__(can_target=False, visible=False)
        self.fraction = self.tick = None
        self.set_draw_func(self._draw)

    def update(self, tracker):
        active = bool(tracker and tracker.active)
        self.set_visible(active)
        self.fraction = tracker.progress if active else None
        if active and self.fraction is None and not self.tick:
            self.tick = self.add_tick_callback(lambda *_: self.queue_draw() or True)
        elif self.tick and (not active or self.fraction is not None):
            self.remove_tick_callback(self.tick)
            self.tick = None
        self.queue_draw()

    def _draw(self, widget, ctx, width, height):
        radius = min(width, height) * .46
        ctx.set_line_width(max(1, radius * .13))
        ctx.set_source_rgba(.58, .92, .81, .18)
        ctx.arc(width / 2, height / 2, radius, 0, math.tau)
        ctx.stroke()
        start, fraction = -math.pi / 2, self.fraction
        if fraction is None:
            start += GLib.get_monotonic_time() / 250000
            fraction = .28
        ctx.set_source_rgb(.58, .92, .81)
        ctx.arc(width / 2, height / 2, radius, start, start + fraction * math.tau)
        ctx.stroke()


class Downloads(Gtk.Box):
    def __init__(self, ring, changed):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8, css_classes=['downloads'])
        self.watch = DownloadWatch()
        self.ring, self.changed = ring, changed
        self.signature = None
        header = Gtk.Box(spacing=6)
        self.heading = Gtk.Label(label='Downloads', xalign=0, hexpand=True, css_classes=['heading'])
        header.append(self.heading)
        folder = Gtk.Button(label='Folder', tooltip_text=str(self.watch.folder))
        folder.connect('clicked', self._open, self.watch.folder)
        header.append(folder)
        self.clear = Gtk.Button(label='Clear', tooltip_text='Clear recent entries and keep the files')
        self.clear.connect('clicked', self._clear)
        header.append(self.clear)
        self.append(header)
        self.rows = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.append(self.rows)
        self.message = Gtk.Label(wrap=True, xalign=0, max_width_chars=36, css_classes=['detail'])
        self.append(self.message)

    @property
    def working(self):
        return self.watch.tracker and any(i.status == 'Downloading' and i.announced
                                          for i in self.watch.tracker.active.values())

    def enable(self, enabled, folders=None):
        if enabled != bool(self.watch.tracker) or (enabled and self.watch.options != folders):
            self.watch.enable(enabled, folders)
            self.render()

    def poll(self):
        events = self.watch.poll()
        if self.watch.tracker:
            self.render()
        return events

    def _clear(self, *_):
        self.watch.tracker.recent.clear()
        self.render()

    def _open(self, button, path):
        if size_of(path) is None and (path.is_symlink() or not path.is_dir()):
            self.message.set_text('This file is no longer available.')
            self.message.set_visible(True)
            return
        launcher = Gtk.FileLauncher.new(Gio.File.new_for_path(str(path)))
        launcher.launch(None, None, self._opened)

    def _opened(self, launcher, result):
        try:
            launcher.launch_finish(result)
        except GLib.Error:
            self.message.set_text('Could not open this item.')
            self.message.set_visible(True)

    def render(self):
        tracker = self.watch.tracker
        active = list(tracker.active.values()) if tracker else []
        items = active + (tracker.recent if tracker else [])
        signature = [(i.path, details(i)) for i in items]
        if self.signature == (signature, self.watch.error, bool(tracker)):
            return
        self.signature = (signature, self.watch.error, bool(tracker))
        self.ring.update(tracker)
        self.heading.set_text(f'Downloads · {len(active)}' if active else 'Downloads')
        self.clear.set_sensitive(bool(tracker and tracker.recent))
        while child := self.rows.get_first_child():
            self.rows.remove(child)
        for item, (_, text) in zip(items, signature):
            row = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4, css_classes=['transfer'])
            line = Gtk.Box(spacing=4)
            line.append(Gtk.Label(label=item.path.name, xalign=0, hexpand=True, max_width_chars=24,
                                  ellipsize=Pango.EllipsizeMode.MIDDLE, tooltip_text=item.path.name))
            if item.status in ('Complete', 'Saved'):
                if item.path.parent != self.watch.folder:
                    local = Gtk.Button(label='Folder', tooltip_text=str(item.path.parent))
                    local.connect('clicked', self._open, item.path.parent)
                    line.append(local)
                button = Gtk.Button(label='Open')
                button.connect('clicked', self._open, item.path)
                line.append(button)
            row.append(line)
            if item.total and item.status == 'Downloading':
                row.append(Gtk.ProgressBar(fraction=item.fraction))
            row.append(Gtk.Label(label=text, xalign=0, wrap=True, max_width_chars=38, css_classes=['detail']))
            self.rows.append(row)
        self.message.set_text(self.watch.error or ('' if items else 'New downloads, Telegram files and torrents will appear here.'))
        self.message.set_visible(bool(self.message.get_text()))
        self.changed()
