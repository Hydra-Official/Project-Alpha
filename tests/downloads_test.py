"""Downloads state transitions and the optional native messaging protocol."""
import io
import os
import sqlite3
import json
import struct
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'src'), str(ROOT / 'scripts')]
from browser import relay  # noqa: E402
from orbit.downloads import Tracker, DownloadWatch, FdmTorrents  # noqa: E402
from orbit.download_panel import details  # noqa: E402


class DownloadsTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.tracker = Tracker(self.folder)
        self.file = self.folder / 'test.bin'
        self.part = self.folder / 'test.bin.crdownload'

    def test_partial_rename_and_speed(self):
        self.part.write_bytes(b'a')
        self.tracker.changed(self.part)
        self.assertEqual(self.tracker.tick(1), [('Started', self.file)])
        self.part.write_bytes(b'abc')
        self.assertFalse(self.tracker.tick(2))
        self.assertEqual(self.tracker.active[self.file].rate, 2)
        self.assertIsNone(self.tracker.progress)
        self.part.rename(self.file)
        self.tracker.changed(self.part, self.file)
        self.assertEqual(self.tracker.tick(3), [('Complete', self.file)])
        self.assertFalse(self.tracker.tick(10))
        self.assertFalse(self.tracker.active)

    def test_fast_firefox_rename_skips_placeholder(self):
        partial = self.folder / 'test.random.bin.part'
        self.file.write_bytes(b'finished')
        self.tracker.changed(self.file)
        self.tracker.changed(partial, self.file)
        self.assertEqual(self.tracker.tick(1), [('Complete', self.file)])
        self.assertFalse(self.tracker.active)
        self.assertFalse(self.tracker.tick(10))

    def test_temporary_removal_is_not_success(self):
        self.part.touch()
        self.tracker.changed(self.part)
        self.tracker.tick(0)
        self.part.unlink()
        self.assertEqual(self.tracker.tick(2), [('Interrupted', self.file)])

    def test_direct_file_settles_and_does_not_alert_for_old_files(self):
        self.file.touch()
        self.assertFalse(self.tracker.tick(1))
        self.tracker.changed(self.file)
        self.assertFalse(self.tracker.tick(2))
        self.file.write_bytes(b'abc')
        self.assertEqual(self.tracker.tick(3), [('Started', self.file)])
        self.assertFalse(self.tracker.tick(6))
        self.assertEqual(self.tracker.tick(7), [('Saved', self.file)])

    def test_browser_totals_and_metadata_only(self):
        def report(path, size, total, status, now):
            self.tracker.report(dict(filename=str(path), received=size, total=total, status=status), now)

        report(self.folder.parent / 'outside', 12, 20, 'Downloading', 0)
        self.assertFalse(self.tracker.active)
        report(self.file, 10, 100, 'Downloading', 0)
        report(self.file, 30, 100, 'Downloading', 1)
        report(self.folder / 'b', 20, 100, 'Paused', 1)
        self.assertEqual(self.tracker.progress, .25)
        self.assertIn('4s left', details(self.tracker.active[self.file]))
        self.tracker.tick(1)
        report(self.file, 30, 100, 'Failed', 2)
        report(self.folder / 'b', 20, 100, 'Cancelled', 2)
        self.assertEqual([e for e, _ in self.tracker.tick(2)], ['Failed', 'Cancelled'])
        self.assertFalse(self.tracker.active)

    def test_browser_and_file_events_coalesce(self):
        self.file.write_bytes(b'abc')
        self.tracker.changed(self.file)
        self.tracker.report(dict(filename=str(self.file), received=3, total=3, status='Complete'), 1)
        self.assertEqual(self.tracker.tick(1), [('Complete', self.file)])
        self.assertFalse(self.tracker.tick(9))

    def test_torrent_suffix_is_preserved_until_rename(self):
        temp = self.folder / 'music.flac.!qB'
        temp.write_bytes(b'a')
        self.tracker.changed(temp)
        self.assertEqual(self.tracker.tick(0), [('Started', temp.with_suffix(''))])
        self.assertFalse(self.tracker.tick(9))
        temp.rename(self.file)
        self.tracker.changed(temp, self.file)
        self.assertEqual(self.tracker.tick(10), [('Complete', self.file)])
        self.assertEqual(self.tracker.recent[0].origin, 'Torrent')

    def test_telegram_temporary_name_and_final_save(self):
        folder = self.folder / 'Telegram Desktop'
        folder.mkdir()
        self.tracker.folders[folder] = 'Telegram'
        temp, final = folder / 'tmp.tmp', folder / 'report.pdf'
        temp.write_bytes(b'data')
        self.tracker.changed(temp)
        self.assertEqual(self.tracker.tick(0), [('Started', temp)])
        self.assertFalse(self.tracker.tick(5))
        temp.rename(final)
        self.tracker.changed(temp, final)
        self.assertEqual(self.tracker.tick(6), [('Complete', final)])
        self.assertIn('Telegram', details(self.tracker.recent[0]))
        self.assertFalse(self.tracker.active)

    def test_fdm_ignores_old_jobs_and_waits_for_confirmed_finish(self):
        database = self.folder / 'fdm.sqlite'
        feed = FdmTorrents(database)
        db = sqlite3.connect(database)
        self.addCleanup(db.close)
        db.execute('CREATE TABLE downloads(id, moduleUid, destinationPath, title, finishedTime)')
        db.execute('INSERT INTO downloads VALUES(1, "downloadsbt", ?, ?, 0)', (str(self.folder), self.file.name))
        db.commit()
        self.file.write_bytes(b'old')
        os.utime(self.file, (1, 1))
        feed.poll(self.tracker, 1)
        self.assertFalse(self.tracker.tick(1))
        self.file.write_bytes(b'new data')
        feed.poll(self.tracker, 2)
        self.assertEqual(self.tracker.tick(2), [('Started', self.file)])
        feed.poll(self.tracker, 30)
        self.assertFalse(self.tracker.tick(30))
        self.assertEqual(self.tracker.active[self.file].status, 'Waiting')
        db.execute('UPDATE downloads SET finishedTime=?', (feed.since + 5,))
        db.commit()
        feed.poll(self.tracker, 31)
        self.assertEqual(self.tracker.tick(31), [('Complete', self.file)])
        self.assertEqual(self.tracker.recent[0].origin, 'Torrent')
        feed.poll(self.tracker, 32)
        self.assertFalse(self.tracker.tick(32))

    def test_local_relay_and_disable(self):
        watch = DownloadWatch(self.folder, self.folder / 'state')
        watch.enable(True)
        self.addCleanup(watch.enable, False)
        message = json.dumps(dict(filename=str(self.file), received=2, total=10, status='Downloading')).encode()
        relay(str(watch.endpoint), io.BytesIO(struct.pack('=I', len(message)) + message))
        self.assertEqual(watch.poll(), [('Started', self.file)])
        self.assertEqual(watch.tracker.progress, .2)
        watch.enable(False)
        self.assertFalse(watch.endpoint.exists())
        self.assertIsNone(watch.tracker)
