"""Kitty loads this watcher once per Orbit dock, outside the GTK process."""
import os
from pathlib import Path

from kitty.config import atomic_save
from kitty.fast_data_types import get_options, os_window_font_size

# An empty XDG_STATE_HOME counts as unset, as in host.state_home, so the file never lands in Kitty's working folder.
FONT_FILE = Path(os.environ.get('XDG_STATE_HOME') or Path.home() / '.local/state') / 'agent-pet/terminal-font-size'
_last_size = None


def on_resize(boss, window, data):
    global _last_size
    size = os_window_font_size(window.os_window_id)
    if not size or size == _last_size:
        return
    if _last_size is None:
        # The first layout has Kitty's configured size. Restore zoom without
        # changing that default, so Kitty's reset shortcut still works.
        _last_size = size
        try:
            saved = float(FONT_FILE.read_text())
        except (OSError, ValueError):
            return
        if 4 <= saved <= 256 and saved != size:
            boss.change_font_size(True, None, saved)
            _last_size = os_window_font_size(window.os_window_id)
        return

    try:
        if size == get_options().font_size:
            FONT_FILE.unlink(missing_ok=True)
        else:
            FONT_FILE.parent.mkdir(parents=True, exist_ok=True)
            atomic_save(f'{size}\n'.encode(), str(FONT_FILE))
        _last_size = size
    except OSError:
        pass


def on_close(boss, window, data):
    # A small zoom can leave the row and column counts unchanged.
    if _last_size is not None:
        on_resize(boss, window, data)
