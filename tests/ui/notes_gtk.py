"""Run with python3 tests/ui/notes_gtk.py on a GTK display."""
import json
import pathlib
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / 'src'))
from orbit.notes import Gdk, GLib, NotesPanel  # noqa: E402
from orbit import note_attachments  # noqa: E402
from orbit.note_images import import_image, thumbnail  # noqa: E402
from orbit.paths import ROOT  # noqa: E402
from gi.repository import Gio, Gtk  # noqa: E402


class QuickNotesTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = pathlib.Path(temp.name) / 'quick-notes.json'

    def panel(self):
        panel = NotesPanel(lambda n: n)
        panel.path = self.path
        panel.open()
        return panel

    def wait_for_import(self, panel):
        loop = GLib.MainLoop()
        timer = GLib.timeout_add(3000, loop.quit)
        handler = panel.buffer.connect('changed', lambda *_: loop.quit())
        loop.run()
        panel.buffer.disconnect(handler)
        self.assertIn('![Image](images/', panel.book['notes'][0]['text'])
        GLib.source_remove(timer)

    def test_image_picker_never_exports_the_overlay_and_can_reopen_after_cancel(self):
        panel = self.panel()
        window = Gtk.Window(child=panel)
        self.addCleanup(window.destroy)
        panel.buffer.set_text('Draft')
        panel.flush()
        with mock.patch.object(Gtk.FileDialog, 'open_multiple') as show:
            panel.attach.emit('clicked')
            panel.attach.emit('clicked')
            show.assert_called_once_with(None, None, mock.ANY)
            picker = mock.Mock()
            picker.open_multiple_finish.side_effect = GLib.Error.new_literal(
                Gtk.DialogError.quark(), 'Dismissed', Gtk.DialogError.DISMISSED)
            show.call_args.args[2](picker, None)
            self.assertEqual(panel.book['notes'][0]['text'], 'Draft')
            self.assertFalse(panel.image_error.get_visible())

            panel.attach.emit('clicked')
            self.assertEqual(show.call_count, 2)
            source = Gio.File.new_for_path(str(ROOT / 'assets/icons/tray.png'))
            picker.open_multiple_finish.side_effect = None
            picker.open_multiple_finish.return_value = [source]
            show.call_args.args[2](picker, None)
            self.wait_for_import(panel)
        panel.close()

    def test_image_picker_filter_matches_by_suffix_on_windows(self):
        # Windows has no MIME database, so 'image/*' alone matched no file in GTK's own chooser.
        def info(name, kind):
            file = Gio.FileInfo()
            file.set_display_name(name)
            file.set_content_type(kind)
            return file
        for windows, expected in ((True, True), (False, False)):
            with self.subTest(windows=windows), mock.patch.object(note_attachments, 'WINDOWS', windows):
                images = note_attachments.image_filter()
                self.assertEqual(images.match(info('Shot.PNG', '.png')), expected)
                self.assertEqual(images.match(info('photo.jpg', '.jpg')), expected)
                self.assertFalse(images.match(info('notes.txt', '.txt')))

    def test_drop_images_and_preview_saved_copies_after_a_task(self):
        panel = self.panel()
        panel.buffer.set_text('- [ ] Check image')
        panel.preview_tab.emit('clicked')
        source = Gio.File.new_for_path(str(ROOT / 'assets/icons/tray.png'))
        files = Gdk.FileList.new_from_list([source, source])
        self.assertTrue(panel.attachments._drop(None, files, 0, 0, panel.preview))
        self.wait_for_import(panel)
        panel.close()
        self.assertEqual(panel.book['notes'][0]['text'].count('![Image](images/'), 2)
        images = list((self.path.parent / 'images').iterdir())
        self.assertEqual(len(images), 1)
        if sys.platform != 'win32':  # Windows has no POSIX modes. The profile's ACL keeps the state folder private.
            self.assertEqual(images[0].stat().st_mode & 0o777, 0o600)
        reopened = self.panel()
        reopened.preview_tab.emit('clicked')
        buf = reopened.preview.get_buffer()
        self.assertEqual(sum(buf.get_iter_at_offset(i).get_paintable() is not None
                             for i in range(buf.get_char_count())), 2)
        self.assertEqual(len(reopened.checks), 1)

    def test_invalid_image_paths_and_pending_import_during_note_switch(self):
        with self.assertRaises(ValueError):
            import_image(self.path.parent, b'invalid image data')
        self.assertIsNone(thumbnail(self.path.parent, '../outside.png', 100, 100))
        panel = self.panel()
        panel.buffer.set_text('Original')
        target = panel.attachments._target()
        panel.new.emit('clicked')
        panel.attachments._insert(target, ['images/' + 'a' * 24 + '.png'], False)
        self.assertEqual([n['text'] for n in panel.book['notes']], ['', 'Original'])

    def test_save_and_reopen(self):
        first = self.panel()
        self.assertFalse(self.path.exists())
        self.assertFalse(first.status.get_visible())
        first.buffer.set_text('old')
        text = '  One\nTwo ⚡\n'
        first.buffer.set_text(text)
        self.assertFalse(first.status.get_visible())
        loop = GLib.MainLoop()
        GLib.timeout_add(500, loop.quit)
        loop.run()
        self.assertFalse(first.status.get_visible())
        if sys.platform != 'win32':
            self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
        second = self.panel()
        self.assertEqual(second.buffer.get_text(*second.buffer.get_bounds(), True), text)
        second.buffer.set_text('')
        second.flush()
        self.assertEqual(json.loads(self.path.read_text())['notes'][0]['text'], '')

    def test_switch_with_pending_edits_and_preview(self):
        panel = self.panel()
        panel.buffer.set_text('# First\nBody')
        panel.new.emit('clicked')
        panel.buffer.set_text('# Second\n**bold**')
        panel.preview_tab.emit('clicked')
        rendered = panel.preview.get_buffer()
        self.assertEqual(rendered.get_text(*rendered.get_bounds(), True), 'Second\n\nbold')
        self.assertEqual(panel.title.get_label(), 'Untitled note 2')
        panel.rename.emit('clicked')
        panel.name_input.set_text('Personal')
        panel.accept_name.emit('clicked')
        panel.picker.emit('clicked')
        panel.items.get_last_child().emit('clicked')
        self.assertEqual(panel.view, 'preview')
        self.assertEqual(panel.title.get_label(), 'Untitled note')
        self.assertFalse(panel.buffer.get_can_undo())
        self.assertEqual(self.panel().book, {'version': 2, 'active': 1, 'notes': [
            {'title': 'Personal', 'text': '# Second\n**bold**'}, {'title': 'Untitled note', 'text': '# First\nBody'}]})
        panel.edit_tab.emit('clicked')
        self.assertEqual(panel.buffer.get_text(*panel.buffer.get_bounds(), True), '# First\nBody')

    def test_rename_does_not_edit_body(self):
        self.path.write_text(json.dumps({'version': 1, 'notes': ['# Old title\nDetails'], 'active': 0}))
        panel = self.panel()
        self.assertEqual(panel.title.get_label(), 'Old title')
        panel.rename.emit('clicked')
        panel.name_input.set_text('Ignore this')
        panel._key(None, Gdk.KEY_Escape, 0, 0)
        self.assertEqual(panel.title.get_label(), 'Old title')
        panel.rename.emit('clicked')
        panel.name_input.set_text('  ')
        self.assertFalse(panel.accept_name.get_sensitive())
        panel.name_input.set_text('  Roadmap 🗓  ')
        panel.name_input.emit('activate')
        self.assertEqual(panel.buffer.get_text(*panel.buffer.get_bounds(), True), '# Old title\nDetails')
        panel.buffer.set_text('New first line')
        panel.close()
        self.assertEqual(self.panel().book['notes'][0], {'title': 'Roadmap 🗓', 'text': 'New first line'})

    def test_checkboxes_edit_only_the_correct_source_markers(self):
        panel = self.panel()
        source = '🐝\n\n- [ ] Same\n  - [ ] **Same**\n- [X] Same\n\n```\n- [ ] Same\n```'
        panel.buffer.set_text(source)
        panel.preview_tab.emit('clicked')
        self.assertEqual([c.get_active() for c in panel.checks], [False, False, True])
        panel.checks[1].activate()
        panel.checks[2].activate()
        panel.edit_tab.emit('clicked')
        expected = source.replace('[ ] **Same**', '[x] **Same**').replace('[X] Same', '[ ] Same')
        self.assertEqual(panel.buffer.get_text(*panel.buffer.get_bounds(), True), expected)
        panel.close()
        reopened = self.panel()
        reopened.preview_tab.emit('clicked')
        self.assertEqual([c.get_active() for c in reopened.checks], [False, True, False])

    def test_delete_cancel_and_empty_book(self):
        legacy = self.path.with_suffix('.txt')
        legacy.write_text('Previous note')
        panel = self.panel()
        self.assertEqual(panel.book['notes'][0]['text'], 'Previous note')
        panel.new.emit('clicked')
        panel.buffer.set_text('New note')
        panel.trash.emit('clicked')
        panel.cancel.emit('clicked')
        self.assertEqual(len(panel.book['notes']), 2)
        panel.trash.emit('clicked')
        panel.delete.emit('clicked')
        self.assertEqual(panel.title.get_label(), 'Previous note')
        panel.trash.emit('clicked')
        self.assertTrue(panel._key(None, Gdk.KEY_Escape, 0, 0))
        self.assertEqual(panel.footer.get_visible_child_name(), 'status')
        panel.trash.emit('clicked')
        panel.delete.emit('clicked')
        self.assertEqual(self.panel().book['notes'], [])
        self.assertFalse(panel.trash.get_sensitive())
        self.assertEqual(legacy.read_text(), 'Previous note')
        panel.buffer.set_text('Fresh start')
        panel.close()
        self.assertEqual(self.panel().book['notes'][0]['text'], 'Fresh start')

    def test_failed_read_and_save_are_retryable(self):
        self.path.mkdir()
        panel = self.panel()
        self.assertFalse(panel.editor.get_editable())
        self.path.rmdir()
        panel.status.emit('clicked')
        self.assertTrue(panel.editor.get_editable())
        self.path.mkdir()
        panel.buffer.set_text('keep this')
        panel.flush()
        self.assertTrue(panel.dirty)
        self.assertTrue(panel.status.get_visible())
        self.assertEqual(panel.status.get_label(), 'Retry saving')
        self.path.rmdir()
        panel.status.emit('clicked')
        self.assertFalse(panel.status.get_visible())
        self.assertEqual(self.panel().book['notes'][0]['text'], 'keep this')

    def test_corrupt_notebook_is_preserved(self):
        self.path.write_text('broken')
        panel = self.panel()
        self.assertFalse(panel.editor.get_editable())
        self.assertFalse(panel.header.get_sensitive())
        panel.close()
        self.assertEqual(self.path.read_text(), 'broken')


if __name__ == '__main__':
    unittest.main()
