"""Open Windows Terminal beside the toolbar, the Windows counterpart of terminal.py's Kitty dock."""
import ctypes
import math
import os
import shutil
import subprocess
from pathlib import Path, PureWindowsPath

from . import host

NO_ROOM = 'Not enough room beside the toolbar'
# Estimates at 100% scale for wt's default profile: a Cascadia Mono 12pt cell, and the chrome
# around the grid (8 px padding, the scrollbar, tabs in the title bar).
CELL = (9, 19)
CHROME = (33, 56)


def _scale():
    """The system DPI scale. Orbit's screen pixels and wt's cells both follow it."""
    try:
        # A private DLL object, so these prototypes never leak into other modules.
        user32 = ctypes.WinDLL('user32')
        user32.GetDpiForSystem.argtypes, user32.GetDpiForSystem.restype = (), ctypes.c_uint
        return (user32.GetDpiForSystem() or 96) / 96
    except (AttributeError, OSError):  # not Windows, or older than Windows 10 1607
        return 1


def geometry(bar, work, size, scale=1):
    """Screen (x, y) and (columns, rows) for a Windows Terminal window, by dock_geometry's rules.

    wt sizes its window in whole cells plus chrome, so the cells are fitted to the room first
    and the window is then placed by its real size: centred, one gap from the toolbar.
    """
    left, top, right, bottom = work
    gap = round(8 * scale)
    w = min(size[0], right - left - 2 * gap)
    h = min(size[1], bottom - top - 2 * gap)
    if bar['above']:
        end = min(bottom - gap, round(bar['y']) - gap)
        h = end - max(top + gap, end - h)
    else:
        y = max(top + gap, round(bar['y'] + bar['height']) + gap)
        h = min(h, bottom - gap - y)
    # wt measures cells in whole pixels at the DPI, so round them up to keep the window in the room.
    cells = [math.ceil(cell * scale) for cell in CELL]
    cols, rows = (int((room - chrome * scale) // cell) for room, cell, chrome in zip((w, h), cells, CHROME))
    # wt enlarges a grid smaller than 2x2, which would overflow the room.
    if w < 100 * scale or h < 60 * scale or cols < 2 or rows < 2:
        raise ValueError(NO_ROOM)
    w, h = (round(n * cell + chrome * scale) for n, cell, chrome in zip((cols, rows), cells, CHROME))
    x = max(left + gap, min(round(bar['x'] - w / 2), right - w - gap))
    if bar['above']:
        y = end - h
    return x, y, cols, rows


def wt_command(wt, x, y, cols, rows, home):
    """Later clicks add a tab to the named window; wt applies --pos and --size only when it creates it."""
    # With '=', a negative x (a monitor left of the primary) cannot read as an option.
    # wt splits every argument at a ';' that does not follow '\', then turns '\;' into ';'.
    return [wt, '-w', 'orbit', f'--pos={x},{y}', '--size', f'{cols},{rows}',
            'new-tab', '-d', home.replace(';', r'\;')]


def windows_terminal():
    """wt.exe is an App Execution Alias. An MSYS2 shell, and an Orbit the installer started from one,
    leave its folder off PATH, so look in the alias folder too."""
    alias = Path(os.environ.get('LOCALAPPDATA') or Path.home() / 'AppData/Local', 'Microsoft/WindowsApps/wt.exe')
    return shutil.which('wt') or (str(alias) if alias.is_file() else None)


def powershell():
    # Prefer the system copy: on Windows, which() looks in the current folder first.
    system = str(PureWindowsPath(os.environ.get('SystemRoot') or r'C:\Windows', r'System32\WindowsPowerShell\v1.0\powershell.exe'))
    return system if os.path.isfile(system) else shutil.which('powershell') or system


def launch(bar, work, size):
    """Open Windows Terminal beside the toolbar, or PowerShell without it. Returns (ok, message)."""
    home = str(Path.home())
    wt = windows_terminal()
    if not wt:
        try:
            host.new_console([powershell(), '-NoLogo'], home)
        except OSError:
            return False, 'PowerShell could not open.'
        return True, 'Windows Terminal was not found, so PowerShell opened.'
    try:
        argv = wt_command(wt, *geometry(bar, work, size, _scale()), home)
    except ValueError as error:
        return False, str(error)
    try:
        subprocess.Popen(argv, cwd=home, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, close_fds=True, **host.NO_WINDOW)
    except OSError:
        return False, 'Windows Terminal could not open. Check that it is installed.'
    return True, 'Windows Terminal opened.'
