#!/usr/bin/env python3
"""Install or update Orbit for the current user on Linux or macOS."""
import argparse
import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path

from deploy import FLEA_FILES, check_destinations, deploy, owns_login
from integration import APP, AUTOSTART, COMMAND, CONFIG, MACOS, ROOT, block, hook_edits, hook_paths, installation, remove_block


def check_runtime(overlay):
    for asset in FLEA_FILES:
        if not (ROOT / asset).is_file():
            raise RuntimeError(f'Missing flea marker {asset}. Update your checkout and reinstall Orbit.')
    if overlay and not shutil.which('hyprctl'):
        raise RuntimeError('Missing hyprctl. Install Hyprland and start a session first.')
    # Use the same interpreter and layer-shell preload as the installed launcher.
    env = {**os.environ, 'ORBIT_MODE': 'hyprland' if overlay else 'windowed',
           'PYTHONPATH': str(ROOT / 'src'), 'PYTHONSAFEPATH': '1'}
    if overlay:
        env['LD_PRELOAD'] = 'libgtk4-layer-shell.so.0'
    probe = subprocess.run([sys.executable, '-B', '-c', """
import sys
if sys.version_info < (3, 11):
    sys.exit("Orbit needs Python 3.11 or newer")
import cairo, gi, markdown_it
gi.require_version('Gtk', '4.0')
from gi.repository import Gtk
if Gtk.check_version(4, 14, 0):
    sys.exit('Orbit needs GTK 4.14 or newer')
from orbit import app, settings, settings_window
from pathlib import Path
for pet in settings.bundled_pets():
    for sheet in pet['spriteSheets'].values():
        path = Path(settings.sheet_path(sheet['sheet']))
        if not path.is_file():
            sys.exit(f'Missing sprite sheet {path}')
"""], cwd=ROOT, env=env, capture_output=True, text=True)
    # The loader can ignore a missing preload and still exit successfully.
    preload_failed = 'libgtk4-layer-shell.so.0' in probe.stderr and 'cannot be preloaded' in probe.stderr
    if overlay and (preload_failed or 'Namespace Gtk4LayerShell not available' in probe.stderr):
        raise RuntimeError(
            'GTK4 Layer Shell is missing or could not load. Orbit needs libgtk4-layer-shell.so.0 '
            'and Gtk4LayerShell-1.0.typelib.\n'
            'On Arch Linux, install or reinstall both with sudo pacman -S gtk4-layer-shell\n'
            'Or use python3 install.py --windowed for a standard GTK window.'
        )
    if probe.returncode:
        raise RuntimeError('Check Python, PyGObject, Pycairo, GTK 4.14+ and markdown-it-py.\n'
                           + probe.stderr.strip())
    if not overlay:
        return
    probe = subprocess.run(['hyprctl', 'eval', 'assert(type(hl.window_rule)=="function")'],
                           capture_output=True, text=True, timeout=10)
    if probe.returncode or probe.stdout.strip() != 'ok':
        raise RuntimeError('Start a Hyprland session with the Lua API before installing Orbit.')
    if not all(shutil.which(tool) for tool in ('kitty', 'kitten')):
        print('Optional dependency missing. Install Kitty to use the Terminal button.')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument('--windowed', action='store_const', const='windowed', dest='mode',
                       help='Use a standard GTK window on Linux or macOS')
    modes.add_argument('--hyprland', action='store_const', const='hyprland', dest='mode',
                       help='Enable Hyprland Lua integration and the desktop overlay')
    parser.add_argument('--config', type=Path, help='Hyprland Lua configuration to integrate')
    parser.add_argument('--autostart', action=argparse.BooleanOptionalAction, help='Start Orbit on login')
    parser.add_argument('--no-start', action='store_true', help='Do not launch Orbit now')
    parser.add_argument('--hooks', action='store_true', help='Enable passive Claude Code and AGY hooks')
    parser.add_argument('--check', action='store_true', help='Check requirements without writing files')
    args = parser.parse_args()
    if platform.system() not in ('Linux', 'Darwin'):
        parser.error('Orbit supports Linux and macOS.')
    previous = installation()
    mode = args.mode or previous.get('mode')
    if args.config:
        if args.mode == 'windowed':
            parser.error('--config is only used with Hyprland')
        mode = 'hyprland'
    default_config = CONFIG / 'hypr/hyprland.lua'
    if not mode:
        active = os.environ.get('HYPRLAND_INSTANCE_SIGNATURE') and default_config.is_file() and shutil.which('hyprctl')
        mode = 'hyprland' if not MACOS and (previous.get('config') or active) else 'windowed'
    overlay = mode == 'hyprland'
    if MACOS and overlay:
        parser.error('Hyprland integration requires Linux.')
    try:
        check_runtime(overlay)
    except RuntimeError as error:
        if not overlay or args.mode or args.config or previous:
            raise
        print(f'Hyprland overlay unavailable. {error}\nTrying windowed mode.')
        mode, overlay = 'windowed', False
        check_runtime(False)
    check_destinations()
    autostart = previous.get('autostart', True) if args.autostart is None else args.autostart
    if not overlay and autostart and os.path.lexists(AUTOSTART) and not owns_login():
        raise ValueError(f'Another login entry already exists at {AUTOSTART}. Use --no-autostart.')
    hooks = args.hooks or previous.get('hooks', False)
    record = {'root': str(APP), 'mode': mode, 'python': sys.executable, 'hooks': hooks, 'autostart': autostart}
    edits, configs = {}, set()
    if overlay:
        config = (args.config or Path(previous.get('config', default_config))).expanduser().resolve()
        if not config.is_file():
            raise ValueError(f'Lua configuration not found at {config}. Pass --config or use --windowed.')
        record['config'] = str(config)
        text = remove_block(config.read_text())
        if text and not text.endswith('\n'):
            text += '\n'
        edits[config] = text + block(autostart)
        configs.add(config)
    if previous.get('config'):
        old = Path(previous['config'])
        if old not in edits and old.is_file():
            edits[old] = remove_block(old.read_text())
            if overlay:
                configs.add(old)
    if hooks:
        claude, agy = hook_paths(previous)
        record.update(claude=str(claude), agy=str(agy))
        edits.update(hook_edits(previous, True))
    if args.check:
        print(f'Orbit dependencies available for {mode} mode using {sys.executable}.')
        return
    deploy(record, edits, configs)
    launcher = '~/Applications/Orbit.app' if MACOS else 'Orbit in the application menu'
    print(f'Installed Orbit ({mode}) in {APP}. Open {launcher} or run {COMMAND}.')
    if hooks:
        print('Restart Claude and AGY to load hooks.')
    if not args.no_start:
        if not MACOS and not (os.environ.get('DISPLAY') or os.environ.get('WAYLAND_DISPLAY')):
            print('Launch Orbit when you reach a graphical session.')
            return
        running = shutil.which('pgrep') and subprocess.run(['pgrep', '-u', str(os.getuid()), '-f', r'(^|/)python[0-9.]* -m orbit( |$)'],
                                 capture_output=True).returncode == 0
        if running:
            print('Orbit is running. Quit and reopen it to use the updated copy.')
        else:
            subprocess.Popen([str(COMMAND)], cwd=Path.home(), stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError, TypeError, AttributeError) as error:
        sys.exit(f'Could not install Orbit. {error}')
