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
import sysconfig
import tempfile
import uuid
from contextlib import ExitStack
from datetime import datetime
from pathlib import Path

from deploy import FLEA_FILES, MARKER, stage, write
from integration import APP, LEGACY, MANIFEST, ROOT, hook_edits, hook_paths, installation

if str(ROOT / 'src') not in sys.path:
    sys.path.insert(0, str(ROOT / 'src'))
from orbit import host, terminal_windows  # noqa: E402

MUTEX = 'Local\\foundation.orbit.AgentPet'
PACKAGES = ' '.join('mingw-w64-ucrt-x86_64-' + name for name in (
    'gtk4', 'python-gobject', 'python-cairo', 'python-markdown-it-py', 'librsvg', 'webp-pixbuf-loader'))
FOLDERID_PROGRAMS, FOLDERID_STARTUP = 'a77f5d77-2e2b-44c3-a6a2-aba601054a51', 'b97d20bb-f46a-4c97-ba10-5e3608430854'


def known_folder(folder_id, fallback):
    """Ask the shell, because policy or the registry can move the Start menu folders."""
    if not host.WINDOWS:
        return fallback
    shell32, ole32 = ctypes.WinDLL('shell32'), ctypes.WinDLL('ole32')
    shell32.SHGetKnownFolderPath.argtypes = (ctypes.c_char_p, ctypes.c_uint32, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p))
    shell32.SHGetKnownFolderPath.restype = ctypes.c_long
    ole32.CoTaskMemFree.argtypes, ole32.CoTaskMemFree.restype = (ctypes.c_void_p,), None
    path = ctypes.c_void_p()
    failed = shell32.SHGetKnownFolderPath(uuid.UUID(folder_id).bytes_le, 0, None, ctypes.byref(path))
    try:
        return fallback if failed or not path.value else Path(ctypes.wstring_at(path.value))
    finally:
        ole32.CoTaskMemFree(path)


_programs = Path(os.environ.get('APPDATA') or Path.home() / 'AppData/Roaming') / 'Microsoft/Windows/Start Menu/Programs'
START_MENU = known_folder(FOLDERID_PROGRAMS, _programs) / 'Orbit.lnk'
STARTUP = known_folder(FOLDERID_STARTUP, _programs / 'Startup') / 'Orbit.lnk'
EXPLORER = str(Path(os.environ.get('SystemRoot') or 'C:/Windows') / 'explorer.exe')
_windowed = Path(sys.executable).with_name('pythonw.exe')
PYTHONW = str(_windowed if _windowed.is_file() else Path(sys.executable))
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
# WScript.Shell saves through the ANSI code page and fails on names outside it. The shell's link object keeps Unicode.
SHORTCUT = """$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$folder = (New-Object -ComObject Shell.Application).NameSpace([IO.Path]::GetDirectoryName($env:ORBIT_LINK))
$link = $folder.ParseName([IO.Path]::GetFileName($env:ORBIT_LINK)).GetLink
$link.Path = $env:ORBIT_TARGET
$link.Arguments = $env:ORBIT_ARGUMENTS
$link.WorkingDirectory = $env:ORBIT_DIRECTORY
$link.SetIconLocation($env:ORBIT_ICON, 0)
$link.Description = 'Desktop companion for coding agents'
$link.Save()
"""
# The link object only edits existing files: an empty shell link with SW_SHOWNORMAL and a terminal block.
EMPTY_LINK = struct.pack('<I16s40xI16x', 0x4C, uuid.UUID('00021401-0000-0000-c000-000000000046').bytes_le, 1)


def native(path):
    # An MSYS2 shell sets MSYSTEM, which makes Python join paths with '/'. The shell and explorer.exe want '\'.
    return str(path).replace('/', '\\') if host.WINDOWS else str(path)


def launch_arguments():
    # UTF-8 mode keeps every file Orbit reads or writes independent of the Windows code page.
    return ['-X', 'utf8', native(APP / 'orbit.pyw')]


def powershell():
    # Prefer the system copy: on Windows, which() looks in the current folder first.
    system = Path(os.environ.get('SystemRoot') or 'C:/Windows') / 'System32/WindowsPowerShell/v1.0/powershell.exe'
    return str(system) if system.is_file() else shutil.which('powershell')


def check_runtime():
    # pacman installs GTK for MSYS2's own Python, so python.org and Store builds can never load it.
    if host.WINDOWS and not sysconfig.get_platform().startswith('mingw'):
        raise RuntimeError('Orbit needs MSYS2 UCRT64 Python. In an MSYS2 UCRT64 shell, run:\n'
                           f'pacman -S --needed mingw-w64-ucrt-x86_64-python {PACKAGES}\n'
                           'Then run C:\\msys64\\ucrt64\\bin\\python.exe install.py')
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
    if not terminal_windows.windows_terminal():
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
    # Edit a draft, so a failure leaves any previous shortcut as it was.
    draft = link.with_name(f'{link.stem}.{uuid.uuid4().hex[:8]}.lnk')
    draft.write_bytes(EMPTY_LINK)
    env = {**os.environ, 'ORBIT_LINK': native(draft), 'ORBIT_TARGET': native(PYTHONW),
           'ORBIT_ARGUMENTS': subprocess.list2cmdline(launch_arguments()), 'ORBIT_DIRECTORY': native(Path.home()),
           'ORBIT_ICON': native(APP / 'orbit.ico')}
    encoded = base64.b64encode(SHORTCUT.encode('utf-16-le')).decode('ascii')
    try:
        # Execution policy covers script files only, so the encoded command needs no override.
        result = subprocess.run([shell, '-NoLogo', '-NoProfile', '-NonInteractive', '-EncodedCommand', encoded],
                                env=env, capture_output=True, encoding='utf-8', errors='replace', timeout=60,
                                **host.NO_WINDOW)
        if result.returncode or draft.read_bytes() == EMPTY_LINK:
            raise RuntimeError(f'Could not create {link}. ' + (result.stderr or result.stdout).strip())
        draft.replace(link)
    finally:
        draft.unlink(missing_ok=True)


def owns_shortcut(link, previous):
    # Compare paths, not strings: an MSYS2 shell sets MSYSTEM, which makes Python write '/' instead of '\'.
    if link in {Path(path) for path in previous.get('shortcuts', [])}:
        return True
    script = str(APP / 'orbit.pyw')
    try:
        data = link.read_bytes()
    except OSError:
        return False
    return any(form.encode('utf-16-le') in data for form in (script.replace('/', '\\'), script.replace('\\', '/')))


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
            # Recorded shortcuts can sit in a folder the shell has since moved, so visit those too.
            for link in dict.fromkeys([START_MENU, STARTUP, *map(Path, previous.get('shortcuts', []))]):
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
        # Open the shortcut as the Start menu would. A child of the MSYS2 shell inherits its MSYSTEM
        # and trimmed PATH, which hides the agent CLIs and Windows Terminal from Orbit.
        subprocess.Popen([native(EXPLORER), native(START_MENU)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, close_fds=True)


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
