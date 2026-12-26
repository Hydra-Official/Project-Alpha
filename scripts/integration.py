"""Per-user locations, Hyprland configuration and optional agent hooks."""
import json
import ntpath
import os
import platform
import re
import shlex
import subprocess
import sys
from pathlib import Path

WINDOWS = sys.platform == 'win32'
ROOT = Path(__file__).resolve().parents[1]
HOME = Path.home()
# An empty variable counts as unset; Path('') would put files in the current directory.
CONFIG = Path(os.environ.get('XDG_CONFIG_HOME') or HOME / '.config')
DATA = Path(os.environ.get('XDG_DATA_HOME') or HOME / '.local/share')
STATE = Path(os.environ.get('XDG_STATE_HOME') or HOME / '.local/state') / 'agent-pet'
APP = DATA / 'orbit/app'
COMMAND = HOME / '.local/bin/orbit'
MACOS = platform.system() == 'Darwin'
DESKTOP = HOME / 'Applications/Orbit.app' if MACOS else DATA / 'applications/foundation.orbit.AgentPet.desktop'
AUTOSTART = (HOME / 'Library/LaunchAgents/foundation.orbit.AgentPet.plist' if MACOS
             else CONFIG / 'autostart/foundation.orbit.AgentPet.desktop')
# Hooks run this interpreter. On Windows python3 is rarely on PATH, so use the installer's own.
PYTHON = 'python3'
if WINDOWS:
    sys.path.insert(0, str(ROOT / 'src'))
    from orbit.host import state_home  # noqa: E402

    APP = Path(os.environ.get('LOCALAPPDATA') or HOME / 'AppData/Local') / 'Orbit/app'
    STATE = state_home() / 'agent-pet'
    _console = Path(sys.executable).with_name('python.exe')
    PYTHON = str(_console if _console.is_file() else Path(sys.executable))
MANIFEST = STATE / 'install.json'
LEGACY = STATE / 'portable-install.json'
START, END = '-- BEGIN Orbit', '-- END Orbit'


def installation():
    for path in (MANIFEST, LEGACY):
        if path.is_file():
            return json.loads(path.read_text(encoding='utf-8'))
    return {}


def remove_block(text):
    # Match complete Orbit blocks, including the previous portable installer.
    return re.sub(r'^-- BEGIN Orbit(?P<suffix>[^\n]*)\n.*?^-- END Orbit(?P=suffix)\n?', '',
                  text, flags=re.MULTILINE | re.DOTALL)


def block(autostart):
    summon = json.dumps('python3 ' + shlex.quote(str(APP / 'scripts/summon.py')), ensure_ascii=False)
    lines = [
        START,
        r'hl.window_rule({ name = "orbit_settings", match = { class = "^foundation\\.orbit\\.AgentPet$", title = "^Orbit Settings$" }, float = true })',
        'hl.bind("SUPER + Y", function() local cursor = hl.get_cursor_pos(); if cursor then hl.exec_cmd('
        + summon + ' .. " " .. cursor.x .. " " .. cursor.y) end end, { description = "[Orbit] Run pet to cursor" })',
    ]
    if autostart:
        run = json.dumps(shlex.quote(str(COMMAND)), ensure_ascii=False)
        lines.append('hl.on("hyprland.start", function() hl.exec_cmd(' + run + ') end)')
    return '\n'.join([*lines, END, ''])


def reload_config():
    for query in ('reload', 'configerrors'):
        result = subprocess.run(['hyprctl', query], capture_output=True, text=True, timeout=10)
        if result.returncode or (query == 'configerrors' and result.stdout.strip()):
            raise RuntimeError('Hyprland rejected the configuration. ' + (result.stderr or result.stdout).strip())


def hook_paths(record):
    claude = Path(os.environ.get('CLAUDE_CONFIG_DIR') or HOME / '.claude') / 'settings.json'
    return (Path(record.get('claude', claude)).resolve(),
            Path(record.get('agy', HOME / '.gemini/config/hooks.json')).resolve())


_PYTHON_NAME = re.compile(r'python(?:w|3(?:\.\d+)?)?(?:\.exe)?', re.I)


def _script_key(path):
    # Windows paths compare without case and with either slash.
    return ntpath.normcase(ntpath.normpath(str(path))) if WINDOWS else str(path)


def hook_edits(record, enable):
    """Replace only commands installed by Orbit, including the previous checkout path."""
    claude, agy = hook_paths(record)
    roots = {ROOT, APP, Path(record.get('root', ROOT))}
    scripts = {_script_key(root / name) for root in roots for name in ('emit.py', 'scripts/emit.py')}

    def owned(hook):
        if WINDOWS and isinstance(hook.get('args'), list):
            return bool(hook['args']) and isinstance(hook['args'][0], str) and _script_key(hook['args'][0]) in scripts
        try:
            args = shlex.split(hook.get('command', ''))
        except ValueError:
            return False
        if WINDOWS:
            return len(args) >= 2 and bool(_PYTHON_NAME.fullmatch(ntpath.basename(args[0]))) and _script_key(args[1]) in scripts
        return len(args) >= 2 and args[0] == 'python3' and args[1] in scripts

    def command(provider, status):
        emit = APP / 'scripts/emit.py'
        if WINDOWS and provider == 'claude':
            # Exec form: Claude Code starts Python itself, so neither Git Bash nor PowerShell parses the paths.
            return {'type': 'command', 'command': PYTHON, 'args': [str(emit), provider, status], 'timeout': 3}
        if WINDOWS:
            # Forward slashes in double quotes read the same in cmd.exe and Git Bash.
            cmd = ' '.join(['"%s"' % Path(PYTHON).as_posix(), '"%s"' % emit.as_posix(), provider, status])
            return {'type': 'command', 'command': cmd, 'timeout': 3}
        cmd = shlex.join([PYTHON, str(emit), provider, status])
        return {'type': 'command', 'command': cmd, 'timeout': 3}

    edits = {}
    if enable or claude.is_file():
        data = json.loads(claude.read_text(encoding='utf-8')) if claude.exists() else {}
        hooks = data.setdefault('hooks', {})
        events = {'UserPromptSubmit': 'working', 'PreToolUse': 'working', 'PostToolUse': 'working',
                  'Notification': 'waiting', 'Stop': 'done', 'SessionEnd': 'idle'}
        for event, status in events.items():
            groups = hooks.get(event, [])
            for group in groups[:]:
                actions = group.get('hooks', [])
                if any(map(owned, actions)):
                    group['hooks'] = [action for action in actions if not owned(action)]
                    if not group['hooks']:
                        groups.remove(group)
            if enable:
                group = {'hooks': [command('claude', status)]}
                if event in ('PreToolUse', 'PostToolUse'):
                    group['matcher'] = '.*'
                if event == 'Notification':
                    group['matcher'] = 'permission_prompt|idle_prompt'
                groups.append(group)
                hooks[event] = groups
            elif not groups:
                hooks.pop(event, None)
        edits[claude] = json.dumps(data, indent=2) + '\n'
    if enable or agy.is_file():
        data = json.loads(agy.read_text(encoding='utf-8')) if agy.exists() else {}
        key = 'orbit-agent-pet'
        if key in data:
            entry = data[key]
            if not any(owned(hook) for event in ('PreInvocation', 'Stop') for hook in entry.get(event, [])):
                if enable:
                    raise ValueError(f'An unrelated {key} entry already exists in {agy}')
                return edits
            data.pop(key)
        if enable:
            data[key] = {'enabled': True, 'PreInvocation': [command('antigravity', 'working')],
                         'Stop': [command('antigravity', 'done')]}
        edits[agy] = json.dumps(data, indent=2) + '\n'
    return edits
