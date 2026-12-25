"""Stage an installed copy and roll back file changes if activation fails."""
import json
import os
import shutil
import subprocess
import tempfile
from contextlib import ExitStack
from datetime import datetime
from pathlib import Path

from integration import APP, COMMAND, DESKTOP, LEGACY, MANIFEST, ROOT, reload_config

MARKER = '.orbit-installed'
ENTRY_TAG = 'X-Orbit-Managed=true'
FLEA_FILES = ('assets/flea/flea-animated.webp', 'assets/flea/Flea.png')


def stage(destination):
    """Copy the runtime only, excluding source atlases, tests and caches."""
    files = [Path(name) for name in (
        'start.sh', 'orbit.pyw', 'install.py', 'uninstall.py', 'scripts/install.py', 'scripts/uninstall.py',
        'scripts/install_windows.py', 'scripts/uninstall_windows.py',
        'scripts/integration.py', 'scripts/deploy.py', 'scripts/emit.py', 'scripts/summon.py',
        'scripts/threads.py', 'scripts/agy-usage.py', 'assets/beatrice-legeling/original/LICENSE',
        'assets/library/pets.json', 'assets/library/SOURCES.md',
        *FLEA_FILES,
    )]
    for pattern in ('src/orbit/*.py', 'src/orbit/*.css', 'src/orbit/*.ps1', 'assets/icons/**/*.svg', 'assets/icons/**/*.png'):
        files.extend(path.relative_to(ROOT) for path in ROOT.glob(pattern))
    for pet in json.loads((ROOT / 'assets/library/pets.json').read_text(encoding='utf-8')):
        for clip in pet['spriteSheets'].values():
            path = Path(clip['sheet'])
            if path.parts[0] != 'assets' or '..' in path.parts:
                raise ValueError(f'Invalid bundled asset path {path}')
            files.append(path)
    for path in set(files):
        target = destination / path
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / path, target)
    (destination / 'start.sh').chmod(0o755)
    (destination / MARKER).touch()


def desktop_entry():
    # Exec uses Desktop Entry quoting, not shell quoting.
    command = str(COMMAND).replace('%', '%%')
    for char in ('\\', '"', '$', chr(96)):
        command = command.replace(char, '\\' + char)
    command = command.replace('\\', '\\\\')
    icon = str(APP / 'assets/icons/ui/orbit.svg').replace('\\', '\\\\')
    return f"""[Desktop Entry]
Type=Application
Name=Orbit
Comment=Desktop companion for coding agents
Exec="{command}"
Icon={icon}
Terminal=false
Categories=Development;
{ENTRY_TAG}
"""


def check_destinations():
    if APP.is_symlink() or (APP.exists() and not (APP / MARKER).is_file()):
        raise ValueError(f'{APP} is not an Orbit installation. Choose a different XDG_DATA_HOME.')
    if os.path.lexists(COMMAND) and not owns_command():
        raise ValueError(f'Another command already exists at {COMMAND}. Move it before installing Orbit.')
    if DESKTOP.is_symlink() or (DESKTOP.exists() and not owns_desktop()):
        raise ValueError(f'Another desktop entry already exists at {DESKTOP}.')


def owns_command():
    return COMMAND.is_symlink() and COMMAND.readlink() == APP / 'start.sh'


def owns_desktop():
    return DESKTOP.is_file() and ENTRY_TAG in DESKTOP.read_text(encoding='utf-8').splitlines()


def write(path, text, mode):
    if text is None:
        path.unlink(missing_ok=True)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False, mode='w', encoding='utf-8', newline='') as tmp:
        temp = Path(tmp.name)
        try:
            tmp.write(text)
            tmp.close()
            temp.chmod(mode)
            temp.replace(path)
        finally:
            temp.unlink(missing_ok=True)


def deploy(record, edits, configs):
    """A missing record removes the installation. Keep the old copy until reload succeeds."""
    uninstall = record is None
    APP.parent.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime('%Y%m%d-%H%M%S-%f')
    needs_reload = False
    with tempfile.TemporaryDirectory(prefix='.install-', dir=APP.parent) as tmp:
        old, new = Path(tmp) / 'old', Path(tmp) / 'new'
        if not uninstall:
            stage(new)
        try:
            with ExitStack() as undo:
                if APP.is_dir() and not APP.is_symlink() and (APP / MARKER).is_file():
                    APP.rename(old)
                    undo.callback(old.rename, APP)
                if not uninstall:
                    new.rename(APP)
                    undo.callback(APP.rename, new)
                    if not owns_command():
                        COMMAND.parent.mkdir(parents=True, exist_ok=True)
                        COMMAND.symlink_to(APP / 'start.sh')
                        undo.callback(COMMAND.unlink)
                elif owns_command():
                    COMMAND.unlink()
                    undo.callback(COMMAND.symlink_to, APP / 'start.sh')

                changes = dict(edits)
                if not uninstall or (not DESKTOP.is_symlink() and owns_desktop()):
                    changes[DESKTOP] = None if uninstall else desktop_entry()
                changes[MANIFEST] = None if uninstall else json.dumps(record, indent=2) + '\n'
                changes[LEGACY] = None
                for path, text in changes.items():
                    previous = path.read_text(encoding='utf-8') if path.exists() else None
                    if previous == text:
                        continue
                    mode = path.stat().st_mode & 0o777 if previous is not None else (0o644 if path == DESKTOP else 0o600)
                    if path in edits and previous is not None:
                        shutil.copy2(path, str(path) + '.before-orbit-' + stamp)
                    write(path, text, mode)
                    undo.callback(write, path, previous, mode)
                    needs_reload |= path in configs
                if needs_reload:
                    reload_config()
                undo.pop_all()
        except Exception:
            if needs_reload:
                subprocess.run(['hyprctl', 'reload'], capture_output=True, timeout=10)
            raise
