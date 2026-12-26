"""Platform facts and process helpers shared by the Linux and Windows builds."""
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

WINDOWS = sys.platform == 'win32'
# A windowed Orbit has no console. Keep its helpers from flashing one.
NO_WINDOW = {'creationflags': subprocess.CREATE_NO_WINDOW} if WINDOWS else {}

# npm, pnpm and Yarn shims end with: "%dp0%\path\to\cli.js" %*  (or %~dp0)
_SHIM_TARGET = re.compile(r'"%~?dp0%?[\\/]([^"%]+)"\s+%\*')


def state_home():
    """Return the directory that holds agent-pet/. XDG_STATE_HOME wins on every platform."""
    if os.environ.get('XDG_STATE_HOME'):
        return Path(os.environ['XDG_STATE_HOME'])
    if WINDOWS and os.environ.get('LOCALAPPDATA'):
        return Path(os.environ['LOCALAPPDATA']) / 'Orbit' / 'state'
    return Path.home() / '.local/state'


def command(name):
    """Return the argv prefix that runs an installed CLI, or None when it is unavailable.

    On Windows, npm installs .cmd shims. Running one sends every argument through
    cmd.exe, which can parse prompt text as commands, so Orbit runs the shim's
    target directly. Shims it cannot read count as unavailable.
    """
    path = shutil.which(name)
    if not path:
        return None
    if not WINDOWS or Path(path).suffix.lower() not in ('.cmd', '.bat'):
        return [path]
    return _shim_command(Path(path))


def _shim_command(shim):
    try:
        text = shim.read_text(errors='replace')
    except OSError:
        return None
    match = _SHIM_TARGET.search(text)
    if not match:
        return None
    target = shim.parent.joinpath(*re.split(r'[\\/]+', match[1]))
    if not target.is_file():
        return None
    if target.suffix.lower() == '.exe':
        return [str(target)]
    node = shim.parent / 'node.exe'
    node = str(node) if node.is_file() else shutil.which('node')
    return [node, str(target)] if node else None


def new_console(argv, cwd):
    """Windows only: run argv in a new console, which opens in the user's default terminal."""
    return subprocess.Popen(argv, cwd=cwd, creationflags=subprocess.CREATE_NEW_CONSOLE)
