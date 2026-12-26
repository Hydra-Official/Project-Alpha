"""Run a windowed Orbit instance without touching a running pet or its profile."""
import os
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src'))
profile = tempfile.TemporaryDirectory()
os.environ.update(XDG_STATE_HOME=profile.name, XDG_DATA_HOME=profile.name, ORBIT_MODE='windowed')

from orbit.app import GLib, OrbitApp  # noqa: E402
from orbit.window import PetWindow  # noqa: E402

app = OrbitApp()
app.set_application_id('foundation.orbit.TestWindow')
deadline = time.monotonic() + 15
passed = False


def check():
    global passed
    window = app.window
    if (not window or not window.fixed.get_width()) and time.monotonic() < deadline:
        return True
    try:
        assert window and not window.overlay_mode
        assert window.fixed.get_width() > 0
        assert 'terminal' not in window._shown_buttons
        assert 'gi.repository.Gtk4LayerShell' not in sys.modules
        window.open_panel('notes')
        window.move_pet(60, 80)
        window.open_panel(None)
        window.show_settings()
        window.settings_window.close()
        window.save_position()
        assert window.position_file == Path(profile.name) / 'agent-pet/position-window.json'
        assert window.position_file.is_file()
        passed = True
    finally:
        app.quit()
    return False


GLib.timeout_add(250, check)
with patch.object(PetWindow, 'refresh_usage'), patch('orbit.window.Activity.poll'), patch('orbit.window.Inbox.enable'):
    app.run([])
assert passed
