"""Exercise the same image decoder and sprite grid Orbit uses at runtime."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
# Orbit resolves state paths at import time, before the other test modules run.
_state = tempfile.TemporaryDirectory()
os.environ['XDG_STATE_HOME'] = _state.name
from orbit import assets, settings  # noqa: E402
from orbit.sprite import _frames  # noqa: E402


class AssetsTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def frame(self, name, color, size=8):
        image = assets.GdkPixbuf.Pixbuf.new(assets.GdkPixbuf.Colorspace.RGB, True, 8, size, size)
        image.fill(color)
        path = self.root / name
        image.savev(str(path), 'png', [], [])
        return path

    def test_numbered_zip_round_trip(self):
        path = self.root / 'pet.zip'
        with ZipFile(path, 'w') as archive:
            for n in (10, 2, 1):
                archive.write(self.frame(f'run{n}.png', n << 24 | 255), f'pet/run/run{n}.png')
            archive.writestr('../escape.png', b'ignored')
            archive.writestr('readme.txt', b'ignored')
        groups = assets.groups([path])
        self.assertEqual(list(groups), ['pet/run'])
        image, columns = assets.load_sheet([path], groups['pet/run'])
        self.assertEqual(columns, 2)
        self.assertEqual([image.get_pixels()[i] for i in (0, 32, 8 * image.get_rowstride())], [1, 2, 10])
        with patch.object(assets, 'STATE_DIR', self.root):
            sheet = assets.save_sheet(image, 'Sprint', 3, columns, 12, 'left')
        path.unlink()
        config = settings._sheets({'walking': sheet})['walking']
        self.assertEqual(config['clips'], {'Sprint': [0, 1, 2]})
        self.assertEqual(_frames(config)[1:3], (8, 8))

    def test_mismatched_and_oversized_sequences(self):
        paths = [self.frame('10.png', 255), self.frame('2.png', 255, 12)]
        frames = assets.groups(paths)['Selected images']
        self.assertEqual(frames, paths[::-1])
        with self.assertRaisesRegex(ValueError, 'same canvas'):
            assets.load_sheet(paths, frames)
        with self.assertRaisesRegex(ValueError, '256'):
            assets.load_sheet(paths, [paths[0]] * 257)

    def test_no_images_or_mixed_zip_selection(self):
        path = self.root / 'empty.zip'
        with ZipFile(path, 'w') as archive:
            archive.writestr('notes.txt', b'hello')
        with self.assertRaisesRegex(ValueError, 'No PNG'):
            assets.groups([path])
        with self.assertRaisesRegex(ValueError, 'one ZIP'):
            assets.groups([path, path])
