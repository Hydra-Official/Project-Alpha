"""Path and text handling that differs on Windows, checked on Linux."""
import json
import os
import pathlib
import re
import sys
import tempfile
import types
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / 'src'))
if 'orbit.paths' not in sys.modules:
    os.environ['XDG_STATE_HOME'] = tempfile.mkdtemp()  # a standalone run must not touch real state

from orbit import settings  # noqa: E402


def windows_url2pathname(path):
    """The Windows rule urllib applies: /C:/a%20b/x -> C:\\a b\\x."""
    from urllib.parse import unquote
    drive, rest = path.lstrip('/').split(':', 1)
    return drive + ':' + unquote(rest).replace('/', '\\')


class SheetPathTest(unittest.TestCase):
    @unittest.skipIf(sys.platform == 'win32', 'POSIX file URLs')
    def test_linux_file_urls_keep_their_path(self):
        self.assertEqual(settings.sheet_path('file:///home/a%20b/idle.png'), '/home/a b/idle.png')
        self.assertEqual(settings.sheet_path('assets/hornet/idle.png'), str(settings.ROOT / 'assets/hornet/idle.png'))

    def test_windows_drive_urls_lose_the_leading_slash(self):
        # What Path.as_uri() returns for this path on Windows.
        uri = 'file:///C:/Users/Kim%20Lee/AppData/Local/Orbit/app/assets/hornet/idle.png'
        with mock.patch.object(settings, 'url2pathname', windows_url2pathname):
            self.assertEqual(settings.sheet_path(uri), r'C:\Users\Kim Lee\AppData\Local\Orbit\app\assets\hornet\idle.png')

    def test_bundled_pet_names_decode_as_utf8(self):
        # Windows defaults to a legacy code page; pets.json contains U+00B7.
        raw = (settings.ROOT / 'assets/library/pets.json').read_bytes().decode('utf-8')
        expected = [pet['name'] for pet in json.loads(raw)]
        real_open = open
        with mock.patch('builtins.open', lambda *a, **k: real_open(*a, **{'encoding': 'cp1252', **k})):
            self.assertEqual([pet['name'] for pet in settings.bundled_pets()], expected)


try:
    import gi
    gi.require_version('Gtk', '4.0')  # PyGObject alone is not enough; the GTK 4 typelib must be installed too
except (ImportError, ValueError):
    gi = None


@unittest.skipIf(gi is None, 'needs PyGObject and GTK 4')
class SettingsStylesheetTest(unittest.TestCase):
    def test_windows_scales_settings_css_like_style_css(self):
        # At 125 % GTK still scales by 1, so app.py scales style.css by 1.25. Settings text has to follow.
        from orbit import settings_window  # selects the GTK version
        from gi.repository import Gio, Gtk
        original = (settings.ROOT / 'src/orbit/settings.css').read_text(encoding='utf-8')
        self.assertEqual(settings_window._stylesheet(1).replace(settings.ROOT.as_uri() + '/', '../../'), original)
        text = settings_window._stylesheet(1.25)
        self.assertIn('font-size: 17.5px;', text)
        self.assertIn('letter-spacing: -0.75px;', text)
        # A stylesheet loaded from a string has no folder, so the stage background needs an absolute URL.
        url = re.search(r'url\("([^"]+)"\)', text)[1]
        self.assertTrue(Gio.File.new_for_uri(url).query_exists(None), url)
        errors, css = [], Gtk.CssProvider()
        css.connect('parsing-error', lambda _css, _section, error: errors.append(error.message))
        css.load_from_string(text)
        self.assertEqual(errors, [])
        window = types.ModuleType('orbit.window')
        window.UI = 1.25
        with mock.patch.dict(sys.modules, {'orbit.window': window}):
            for windows, scale in ((True, 1.25), (False, 1)):
                with mock.patch.object(settings_window, 'WINDOWS', windows):
                    self.assertEqual(settings_window._ui_scale(), scale)


if __name__ == '__main__':
    unittest.main()
