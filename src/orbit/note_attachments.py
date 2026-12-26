"""Drag, paste and file-picker input for GTK Quick Notes."""
import threading
from pathlib import Path

from gi.repository import Gdk, GdkPixbuf, Gio, GLib, Gtk

from .host import WINDOWS
from .note_images import import_image


def image_filter():
    images = Gtk.FileFilter()
    images.set_name('Images')
    images.add_mime_type('image/*')
    if WINDOWS:
        # Windows has no MIME database: 'image/*' matches no file in GTK's chooser and every file in the native one.
        for info in GdkPixbuf.Pixbuf.get_formats():
            for suffix in info.get_extensions():
                images.add_suffix(suffix)
    return images


class NoteAttachments:
    def __init__(self, panel):
        self.panel = panel
        self.error_timer = None
        self.choosing = False
        for view in (panel.editor, panel.preview):
            drop = Gtk.DropTarget(actions=Gdk.DragAction.COPY)
            drop.set_gtypes([Gdk.FileList, Gdk.Texture, Gio.File])
            drop.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
            drop.connect('drop', self._drop, view)
            drop.connect('enter', self._enter)
            drop.connect('leave', lambda *_: panel.pages.remove_css_class('image-drop'))
            view.add_controller(drop)
            view.connect('paste-clipboard', self._paste)
        keys = Gtk.EventControllerKey()
        keys.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        keys.connect('key-pressed', self._key)
        panel.add_controller(keys)

    def _allowed(self):
        p = self.panel
        return (p.book is not None and p.pages.is_sensitive() and p.editor.get_editable()
                and p.pages.get_visible_child_name() in ('edit', 'preview'))

    def _enter(self, *_):
        if not self._allowed():
            return Gdk.DragAction(0)
        self.panel.pages.add_css_class('image-drop')
        return Gdk.DragAction.COPY

    def _target(self, position=None):
        p = self.panel
        if position is None:
            position = (p.buffer.get_end_iter() if p.view == 'preview'
                        else p.buffer.get_iter_at_mark(p.buffer.get_insert()))
        return p.document_id, p.buffer.create_mark(None, position, False)

    def _drop(self, _drop, value, x, y, view):
        self.panel.pages.remove_css_class('image-drop')
        if not self._allowed():
            return False
        position = None
        if view is self.panel.editor:
            bx, by = view.window_to_buffer_coords(Gtk.TextWindowType.WIDGET, int(x), int(y))
            _, position = view.get_iter_at_location(bx, by)
        self._receive(value, self._target(position))
        return True

    def _key(self, _keys, key, _code, state):
        if (key in (Gdk.KEY_v, Gdk.KEY_V) and state & Gdk.ModifierType.CONTROL_MASK
                and not state & Gdk.ModifierType.ALT_MASK):
            return self._paste_image()
        return False

    def _paste(self, view):
        if self._paste_image():
            view.stop_emission_by_name('paste-clipboard')

    def _paste_image(self):
        if not self._allowed():
            return False
        clipboard = self.panel.get_clipboard()
        formats = clipboard.get_formats()
        texture = next((t for t in formats.get_gtypes() if t.is_a(Gdk.Texture)), None)
        if texture or any(m.startswith('image/') for m in formats.get_mime_types()):
            kind = texture or Gdk.Texture
        elif formats.contain_gtype(Gdk.FileList) or formats.contain_mime_type('text/uri-list'):
            kind = Gdk.FileList
        else:
            return False
        target = self._target()

        def received(clip, result):
            try:
                self._receive(clip.read_value_finish(result), target)
            except GLib.Error:
                self._insert(target, [], True)
        clipboard.read_value_async(kind, GLib.PRIORITY_DEFAULT, None, received)
        return True

    def choose(self):
        if self.choosing or not self._allowed():
            return
        target = self._target()
        dialog = Gtk.FileDialog(title='Add images')
        filters = Gio.ListStore.new(Gtk.FileFilter)
        filters.append(image_filter())
        dialog.set_filters(filters)

        def selected(picker, result):
            self.choosing = False
            try:
                files = list(picker.open_multiple_finish(result))
            except GLib.Error as error:
                self._insert(target, [], error.matches(Gtk.DialogError.quark(), Gtk.DialogError.FAILED))
                return
            self._receive(files, target)

        # The portal can only export a regular Wayland toplevel as a parent.
        # Exporting Orbit's layer surface disconnects the app on Hyprland.
        self.choosing = True
        dialog.open_multiple(None, None, selected)

    def _receive(self, value, target):
        if isinstance(value, Gdk.FileList):
            value = value.get_files()
        values = value if isinstance(value, list) else [value]
        inputs = []
        for item in values:
            if isinstance(item, Gdk.Texture):
                inputs.append(item)
            elif isinstance(item, Gio.File) and item.get_path():
                inputs.append(Path(item.get_path()))
        root = self.panel.path.parent

        def work():
            names = []
            for item in inputs:
                try:
                    names.append(import_image(root, item))
                except (GLib.Error, OSError, ValueError):
                    continue
            GLib.idle_add(self._insert, target, names, len(names) < len(values))
        threading.Thread(target=work, daemon=True).start()

    def _insert(self, target, names, failed):
        p = self.panel
        document_id, mark = target
        position = p.buffer.get_iter_at_mark(mark)
        p.buffer.delete_mark(mark)
        if document_id is not p.document_id:
            return False
        if names:
            text = '\n'.join(f'![Image]({name})' for name in names)
            if not position.starts_line():
                text = '\n' + text
            if not position.ends_line() or position.is_end():
                text += '\n'
            p.buffer.begin_user_action()
            p.buffer.insert(position, text)
            p.buffer.place_cursor(position)
            p.buffer.end_user_action()
            if p.pages.get_visible_child_name() == 'preview':
                p._view('preview')
                b = p.preview.get_buffer()
                p.preview.scroll_to_iter(b.get_end_iter(), 0, True, 0, 1)
            else:
                p.editor.scroll_mark_onscreen(p.buffer.get_insert())
        if failed:
            p.image_error.set_visible(True)
            if self.error_timer:
                GLib.source_remove(self.error_timer)
            self.error_timer = GLib.timeout_add(3500, self._clear_error)
        return False

    def _clear_error(self):
        self.panel.image_error.set_visible(False)
        self.error_timer = None
        return False
