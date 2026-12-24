"""Path and text handling that differs on Windows, checked on Linux."""
import json
import os
import pathlib
import sys
import tempfile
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


if __name__ == '__main__':
    unittest.main()
