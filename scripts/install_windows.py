#!/usr/bin/env python3
"""Install or update Orbit for the current user on Windows."""
import argparse
import base64
import ctypes
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
from contextlib import ExitStack
from datetime import datetime
from pathlib import Path

from deploy import FLEA_FILES, MARKER, stage, write
from integration import APP, LEGACY, MANIFEST, ROOT, hook_edits, hook_paths, installation

if str(ROOT / 'src') not in sys.path:
    sys.path.insert(0, str(ROOT / 'src'))
from orbit import host  # noqa: E402

MUTEX = 'Local\\foundation.orbit.AgentPet'
PACKAGES = ' '.join('mingw-w64-ucrt-x86_64-' + name for name in (
    'gtk4', 'python-gobject', 'python-cairo', 'python-markdown-it-py', 'librsvg', 'webp-pixbuf-loader'))
PROGRAMS = Path(os.environ.get('APPDATA') or Path.home() / 'AppData/Roaming') / 'Microsoft/Windows/Start Menu/Programs'
START_MENU, STARTUP = PROGRAMS / 'Orbit.lnk', PROGRAMS / 'Startup/Orbit.lnk'
_windowed = Path(sys.executable).with_name('pythonw.exe')
PYTHONW = str(_windowed if _windowed.is_file() else Path(sys.executable))
DETACHED = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
QUIT = 'Orbit is running. Quit it from the tray icon, then run this again.'
PROBE = """
import sys
if sys.version_info < (3, 11):
    sys.exit("Orbit needs Python 3.11 or newer")
import cairo, gi, markdown_it
gi.require_version('Gtk', '4.0')
from gi.repository import Gtk
from orbit import app, settings, settings_window
from pathlib import Path
for pet in settings.bundled_pets():
    for sheet in pet['spriteSheets'].values():
        path = Path(settings.sheet_path(sheet['sheet']))
        if not path.is_file():
            sys.exit(f'Missing sprite sheet {path}')
"""
# Paths arrive through the environment, so PowerShell never parses them as code.
SHORTCUT = """$ErrorActionPreference = 'Stop'
$link = (New-Object -ComObject WScript.Shell).CreateShortcut($env:ORBIT_LINK)
$link.TargetPath = $env:ORBIT_TARGET
$link.Arguments = $env:ORBIT_ARGUMENTS
$link.WorkingDirectory = $env:ORBIT_DIRECTORY
$link.IconLocation = $env:ORBIT_ICON
$link.Description = 'Desktop companion for coding agents'
$link.Save()
"""


def launch_arguments():
    # UTF-8 mode keeps every file Orbit reads or writes independent of the Windows code page.
    return ['-X', 'utf8', str(APP / 'orbit.pyw')]


def powershell():
    # Prefer the system copy: on Windows, which() looks in the current folder first.
    system = Path(os.environ.get('SystemRoot') or 'C:/Windows') / 'System32/WindowsPowerShell/v1.0/powershell.exe'
    return str(system) if system.is_file() else shutil.which('powershell')


def check_runtime():
    if sys.version_info < (3, 11):
        raise RuntimeError('Orbit needs Python 3.11 or newer. Run the installer with C:\\msys64\\ucrt64\\bin\\python.exe.')
    for asset in FLEA_FILES:
        if not (ROOT / asset).is_file():
            raise RuntimeError(f'Missing flea marker {asset}. Update your checkout and reinstall Orbit.')
    env = {**os.environ, 'PYTHONPATH': str(ROOT / 'src'), 'PYTHONSAFEPATH': '1'}
    probe = subprocess.run([sys.executable, '-X', 'utf8', '-B', '-c', PROBE], cwd=ROOT, env=env, capture_output=True,
                           encoding='utf-8', errors='replace', timeout=120, **host.NO_WINDOW)
    if probe.returncode:
        raise RuntimeError('Check Python, PyGObject, Pycairo, GTK 4 and markdown-it-py. In an MSYS2 UCRT64 shell, run:\n'
                           f'pacman -S --needed {PACKAGES}\n' + probe.stderr.strip())
    if not shutil.which('wt'):
        print('Optional dependency missing. Install Windows Terminal to use the Terminal button.')
    if not powershell():
        print('Optional dependency missing. The Music panel needs Windows PowerShell.')


def running():
    """True while Orbit holds its single-instance mutex. Windows can't replace a folder that is in use."""
    if not host.WINDOWS:
        return False
    from ctypes import wintypes
    kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel32.OpenMutexW.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR)
    kernel32.OpenMutexW.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
    kernel32.CloseHandle.restype = wintypes.BOOL
    handle = kernel32.OpenMutexW(0x00100000, False, MUTEX)  # SYNCHRONIZE
    if handle:
        kernel32.CloseHandle(handle)
        return True
    return ctypes.get_last_error() == 5  # ERROR_ACCESS_DENIED also means it exists


def ico(frames):
    """Pack (size, PNG bytes) frames into an .ico. Windows reads PNG frames since Vista."""
    offset = 6 + 16 * len(frames)
    entries, body = b'', b''
    for size, data in frames:
        entries += struct.pack('<BBBBHHII', size % 256, size % 256, 0, 0, 1, 32, len(data), offset + len(body))
        body += data
    return struct.pack('<HHH', 0, 1, len(frames)) + entries + body


def icon():
    try:
        import gi
        gi.require_version('GdkPixbuf', '2.0')
        from gi.repository import GdkPixbuf
        source = str(ROOT / 'assets/icons/ui/orbit.svg')
        return ico([(size, GdkPixbuf.Pixbuf.new_from_file_at_size(source, size, size).save_to_bufferv('png', [], [])[1])
                    for size in (16, 24, 32, 48, 256)])
    except Exception:  # The icon is cosmetic, and SVG support depends on librsvg.
        return ico([(24, (ROOT / 'assets/icons/tray.png').read_bytes())])


def make_shortcut(link):
    shell = powershell()
    if not shell:
        raise RuntimeError('Windows PowerShell is needed to create Orbit shortcuts.')
    link.parent.mkdir(parents=True, exist_ok=True)
    env = {**os.environ, 'ORBIT_LINK': str(link), 'ORBIT_TARGET': PYTHONW,
           'ORBIT_ARGUMENTS': subprocess.list2cmdline(launch_arguments()), 'ORBIT_DIRECTORY': str(Path.home()),
           'ORBIT_ICON': f"{APP / 'orbit.ico'},0"}
    encoded = base64.b64encode(SHORTCUT.encode('utf-16-le')).decode('ascii')
    result = subprocess.run([shell, '-NoLogo', '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass',
                             '-EncodedCommand', encoded], env=env, capture_output=True, encoding='utf-8',
                            errors='replace', timeout=60, **host.NO_WINDOW)
    if result.returncode or not link.is_file():
        raise RuntimeError(f'Could not create {link}. ' + (result.stderr or result.stdout).strip())


def owns_shortcut(link, previous):
    if str(link) in previous.get('shortcuts', []):
        return True
    try:
        return str(APP / 'orbit.pyw').encode('utf-16-le') in link.read_bytes()
    except OSError:
        return False


def restore(path, data):
    if data is None:
        path.unlink(missing_ok=True)
    else:
        path.write_bytes(data)


def check_destinations(previous, links):
    if APP.is_symlink() or (APP.exists() and not (APP / MARKER).is_file()):
        raise ValueError(f'{APP} is not an Orbit installation. Move it before installing Orbit.')
    for link in links:
        if link.exists() and not owns_shortcut(link, previous):
            raise ValueError(f'Another shortcut already exists at {link}. Move it before installing Orbit.')


def activate(record, edits, previous):
    """A missing record removes the installation. A failed step undoes every earlier one."""
    uninstall = record is None
    stamp = datetime.now().strftime('%Y%m%d-%H%M%S-%f')
    APP.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.install-', dir=APP.parent, ignore_cleanup_errors=True) as tmp:
        old, new = Path(tmp) / 'old', Path(tmp) / 'new'
        if not uninstall:
            stage(new)
            (new / 'orbit.ico').write_bytes(icon())
        with ExitStack() as undo:
            if APP.is_dir() and not APP.is_symlink() and (APP / MARKER).is_file():
                APP.rename(old)
                undo.callback(old.rename, APP)
            if not uninstall:
                new.rename(APP)
                undo.callback(APP.rename, new)
            wanted = set() if uninstall else {Path(link) for link in record['shortcuts']}
            for link in (START_MENU, STARTUP):
                before = link.read_bytes() if link.is_file() else None
                if link in wanted:
                    make_shortcut(link)
                elif before is not None and owns_shortcut(link, previous):
                    link.unlink()
                else:
                    continue
                undo.callback(restore, link, before)
            changes = {**edits, MANIFEST: None if uninstall else json.dumps(record, indent=2) + '\n', LEGACY: None}
            for path, text in changes.items():
                current = path.read_text(encoding='utf-8') if path.exists() else None
                if current == text:
                    continue
                mode = path.stat().st_mode & 0o777 if current is not None else 0o600
                if path in edits and current is not None:
                    shutil.copy2(path, str(path) + '.before-orbit-' + stamp)
                write(path, text, mode)
                undo.callback(write, path, current, mode)
            undo.pop_all()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--autostart', action=argparse.BooleanOptionalAction, help='Start Orbit when you sign in')
    parser.add_argument('--no-start', action='store_true', help='Do not launch Orbit now')
    parser.add_argument('--hooks', action='store_true', help='Enable passive Claude Code and AGY hooks')
    parser.add_argument('--check', action='store_true', help='Check requirements without writing files')
    args = parser.parse_args(argv)
    previous = installation()
    check_runtime()
    autostart = previous.get('autostart', True) if args.autostart is None else args.autostart
    hooks = args.hooks or previous.get('hooks', False)
    links = [START_MENU, *([STARTUP] if autostart else [])]
    check_destinations(previous, links)
    if args.check:
        print(f'Orbit dependencies available. Orbit installs in {APP}.')
        return
    if running():
        raise RuntimeError(QUIT)
    record = {'platform': 'windows', 'root': str(APP), 'python': PYTHONW, 'hooks': hooks, 'autostart': autostart,
              'shortcuts': [str(link) for link in links]}
    edits = {}
    if hooks:
        claude, agy = hook_paths(previous)
        record.update(claude=str(claude), agy=str(agy))
        edits.update(hook_edits(previous, True))
    activate(record, edits, previous)
    print(f'Installed Orbit in {APP}. Open Orbit from the Start menu.')
    if hooks:
        print('Restart Claude and AGY to load hooks.')
    if not args.no_start:
        subprocess.Popen([PYTHONW, *launch_arguments()], cwd=Path.home(), stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True,
                         creationflags=DETACHED if host.WINDOWS else 0)


def uninstall_main(argv=None):
    argparse.ArgumentParser(description='Uninstall Orbit without removing personal data, settings or backups.').parse_args(argv)
    record = installation()
    if not record:
        print('No Orbit installation found.')
        return
    if running():
        raise RuntimeError(QUIT)
    edits = hook_edits(record, False) if record.get('hooks') else {}
    activate(None, edits, record)
    print('Orbit removed. Your settings, notes, sprites, activity and backups are preserved.')


def run(entry, verb):
    try:
        entry()
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError, TypeError, AttributeError) as error:
        sys.exit(f'Could not {verb} Orbit. {error}')


if __name__ == '__main__':
    run(main, 'install')
