"""Exercise real filesystem events and the download panel in a disposable profile."""
import os
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

profile = tempfile.TemporaryDirectory()
root = Path(profile.name)
folder = root / 'Downloads'
folder.mkdir()
os.environ.update(XDG_STATE_HOME=str(root), ORBIT_MODE='windowed')
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src'))

from orbit.app import GLib, OrbitApp  # noqa: E402
from orbit.downloads import DownloadWatch  # noqa: E402
from orbit.window import PetWindow  # noqa: E402

app = OrbitApp()
app.set_application_id('foundation.orbit.TestDownloads')
part = folder / 'Example.txt.crdownload'
final = folder / 'Example.txt'
deadline = time.monotonic() + 15
step = 0


def check():
    global step
    try:
        assert time.monotonic() < deadline, step
        w = app.window
        if not w or not w.fixed.get_width():
            return True
        panel = w.downloads
        tracker = panel.watch.tracker
        if step == 0:
            assert 'downloads' in w._shown_buttons
            assert not panel.watch.error, panel.watch.error
            part.write_bytes(b'hello')
            step = 1
        elif step == 1 and final in tracker.active:
            assert w.download_notice.get_visible()
            assert w.download_ring.get_visible()
            assert panel.working
            w.toolbar_buttons['downloads'].emit('clicked')
            assert w.panel_view == 'downloads'
            part.rename(final)
            step = 2
        elif step == 2 and tracker.recent:
            assert tracker.recent[0].status == 'Complete'
            assert not w.download_ring.get_visible()
            assert w.download_done
            panel.clear.emit('clicked')
            assert not tracker.recent and final.read_bytes() == b'hello'
            telegram = folder / 'Telegram Desktop'
            telegram.mkdir()
            (telegram / 'message.pdf').write_bytes(b'hello')
            torrent = folder / 'Torrents' / 'Example'
            torrent.mkdir(parents=True)
            (torrent / 'track.mp3.!qB').write_bytes(b'audio')
            step = 3
        elif step == 3 and len(tracker.active) == 2:
            assert {item.origin for item in tracker.active.values()} == {'Torrent', 'Telegram'}
            assert len(panel.watch.monitors) == 4
            w.apply_settings({**w.settings, 'toolbar': ['notes']})
            assert not panel.watch.tracker and not panel.watch.endpoint.exists()
            assert w.panel_view is None
            assert not panel.watch.monitors
            step = 4
            app.quit()
            return False
        return True
    except Exception:
        app.quit()
        raise


GLib.timeout_add(100, check)
with patch.object(PetWindow, 'refresh_usage'), patch('orbit.window.Activity.poll'), \
        patch('orbit.window.Inbox.enable'), patch('orbit.download_panel.DownloadWatch', lambda: DownloadWatch(folder)):
    app.run([])
assert step == 4
