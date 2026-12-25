"""Dock one real Kitty Quick Access Terminal per output while Orbit holds stdin open."""
import json
import os
import select
import socket
import subprocess
import sys
import time
from pathlib import Path

# Kitty scales the transparent PNG to the dock, including its 12px corners.
# Export terminal-panel.svg at 2× with rsvg-convert -z 2.
PANEL = Path(__file__).resolve().parents[2] / 'assets/icons/ui/terminal-panel.png'
KITTY_THEME = {
    'background': '#242022', 'foreground': '#e4dfe2',
    'cursor': '#a4dfc6', 'cursor_text_color': '#242022', 'cursor_trail': '0',
    'selection_background': '#a4dfc6', 'selection_foreground': '#242022',
    'active_tab_background': '#a4dfc6', 'active_tab_foreground': '#242022',
    'inactive_tab_background': '#383234', 'inactive_tab_foreground': '#e4dfe2',
    'tab_bar_background': '#242022', 'url_color': '#a4dfc6',
    'window_padding_width': '9', 'single_window_padding_width': '9',
    'background_image_layout': 'scaled', 'background_image_linear': 'yes',
    'background_tint': '0', 'background_blur': '0',
}
ANSI_COLORS = (
    '#403b3f', '#ff9196', '#8bdba4', '#ffbb80', '#a9c7f5', '#d6aff2', '#91ddd5', '#e4dfe2',
    '#979095', '#ffb2b5', '#a7edbe', '#ffd3a6', '#c4dbff', '#ebccff', '#b7f3e7', '#faf8f9',
)


def kitty_command(namespace, output, margins, endpoint=None):
    overrides = {**KITTY_THEME, **{f'color{i}': color for i, color in enumerate(ANSI_COLORS)}}
    overrides['watcher'] = Path(__file__).resolve().with_name('kitty_font.py')
    if PANEL.is_file():
        overrides['background_image'] = str(PANEL)
    options = {'app_id': namespace, 'output_name': output, 'edge': 'center',
               'layer': 'overlay', 'focus_policy': 'on-demand', 'hide_on_focus_loss': 'no',
               'background_opacity': '0' if 'background_image' in overrides else '1', **margins}
    command = ['kitten', 'quick-access-terminal', '--detach', '--instance-group', namespace, '--config', 'NONE']
    if endpoint:
        command.extend(['--listen-on', 'unix:' + str(endpoint)])
        overrides['allow_remote_control'] = 'password'
        overrides['remote_control_password'] = '"" resize-os-window'
    for name, value in options.items():
        command.extend(['-o', f'{name}={value}'])
    # Keep Orbit's theme and zoom preferences local to its quick-access instance.
    for name, value in overrides.items():
        command.extend(['-o', f'kitty_override={name} {value}'])
    return command


def _hyprctl(query):
    return json.loads(subprocess.check_output(['hyprctl', query, '-j'], timeout=2))


def _bounds(monitor):
    width, height = monitor['width'], monitor['height']
    if monitor.get('transform', 0) % 2:
        width, height = height, width
    return round(width / monitor['scale']), round(height / monitor['scale'])


def dock_geometry(bar, monitor):
    """Kitty center anchors use margins relative to the monitor's usable area."""
    width, height = _bounds(monitor)
    left, top, right, bottom = monitor.get('reserved', [0, 0, 0, 0])
    width -= left + right
    height -= top + bottom
    x, y = bar['x'] - monitor['x'] - left, bar['y'] - monitor['y'] - top
    scale = bar.get('scale', 1)
    gap = round(8 * scale)
    w = min(round(bar.get('terminalWidth', 640) * scale), width - 2 * gap)
    h = min(round(bar.get('terminalHeight', 350) * scale), height - 2 * gap)
    x = max(gap, min(round(x - w / 2), width - w - gap))
    if bar['above']:
        end = min(height - gap, round(y) - gap)
        y = max(gap, end - h)
        h = end - y
    else:
        y = max(gap, round(y + bar['height']) + gap)
        h = min(h, height - gap - y)
    if w < 100 or h < 60:
        raise ValueError('Not enough room beside toolbar')
    return {'margin_left': x, 'margin_top': y, 'margin_right': width - x - w, 'margin_bottom': height - y - h}


def _visible(namespace):
    return any(layer.get('namespace') == namespace
               for monitor in _hyprctl('layers').values()
               for level in monitor['levels'].values() for layer in level)


def _wait_visible(namespace, expected):
    for _ in range(60):
        if _visible(namespace) == expected:
            return True
        time.sleep(.05)
    return False


def _resize(endpoint, margins):
    """Send only panel margins over Kitty's local protocol, without a process per frame."""
    options = [f"{key.replace('_', '-')}={value}" for key, value in margins.items()]
    message = {'cmd': 'resize-os-window', 'version': [0, 50, 0],
               'payload': {'action': 'os-panel', 'incremental': True, 'os_panel': options}}
    prefix = b'\x1bP@kitty-cmd'
    with socket.socket(socket.AF_UNIX) as client:
        client.settimeout(.35)
        client.connect(str(endpoint))
        client.sendall(prefix + json.dumps(message).encode() + b'\x1b\\')
        client.shutdown(socket.SHUT_WR)
        response = b''
        while not response.endswith(b'\x1b\\'):
            part = client.recv(4096)
            if not part or len(response) > 65536:
                return False
            response += part
        return json.loads(response.removeprefix(prefix).removesuffix(b'\x1b\\')).get('ok')


def _updates(stream):
    """Yield the latest complete toolbar position, or None for a visibility check."""
    pending = b''
    delay = 1
    while True:
        if not select.select([stream], [], [], delay)[0]:
            delay = 1
            yield None
            continue
        chunk = os.read(stream.fileno(), 65536)
        if not chunk:
            return
        lines = (pending + chunk).split(b'\n')
        pending = lines.pop()
        if lines:
            # Detect the end of a drag quickly, then poll only once per second.
            delay = .18
            yield json.loads(lines[-1])


def _contains(monitor, bar):
    width, height = _bounds(monitor)
    return (monitor['x'] <= bar['x'] < monitor['x'] + width
            and monitor['y'] <= bar['y'] < monitor['y'] + height)


def _follow(bar, monitor, runtime, env):
    output = monitor['name']
    namespace = 'orbit-kitty-' + output
    endpoint = runtime / (namespace + '.sock')
    margins = dock_geometry(bar, monitor)

    def toggle():
        command = kitty_command(namespace, output, margins, endpoint)
        subprocess.run(command, cwd=Path.home(), env=env, stdin=subprocess.DEVNULL, timeout=5, check=True)

    def resize():
        # A new Kitty layer can appear before its socket is ready.
        try:
            return endpoint.is_socket() and _resize(endpoint, margins)
        except (OSError, ValueError):
            return False

    if not _visible(namespace):
        toggle()
        if not _wait_visible(namespace, True):
            raise RuntimeError('Kitty did not open')
    # Sessions started before live resizing have no socket. Reposition those
    # once movement settles, retaining the running shell.
    pending = False
    try:
        for update in _updates(sys.stdin):
            if update is None:
                if not _visible(namespace):
                    return None
                if pending and not resize():
                    toggle()
                    if _wait_visible(namespace, False):
                        toggle()
                        _wait_visible(namespace, True)
                pending = False
                continue
            if not _contains(monitor, update):
                return update
            try:
                target = dock_geometry(update, monitor)
            except ValueError:
                continue
            if margins == target:
                continue
            margins = target
            if not pending:
                pending = not resize()
    finally:
        if _visible(namespace):
            toggle()
            _wait_visible(namespace, False)


def dock(bar):
    import fcntl  # Linux only. Importing it here keeps the module's helpers importable on Windows.
    env = os.environ.copy()
    for key in ('LD_PRELOAD', 'GDK_BACKEND', 'PYTHONPATH'):
        env.pop(key, None)

    # Serialize rapid close/reopen requests. A toggle hides the layer, preserving
    # Kitty's running shell. Never target the user's default quick-access group.
    runtime = Path(os.environ['XDG_RUNTIME_DIR'])
    lock = runtime / 'orbit-terminal.lock'
    with lock.open('w') as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        closed = select.poll()
        closed.register(sys.stdin, select.POLLHUP)
        while bar and not closed.poll(0):
            monitor = next((m for m in _hyprctl('monitors') if _contains(m, bar)), None)
            if not monitor:
                raise ValueError('Monitor unavailable')
            bar = _follow(bar, monitor, runtime, env)


if __name__ == '__main__':
    try:
        dock(json.loads(sys.argv[1]))
    except (OSError, ValueError, KeyError, RuntimeError, subprocess.SubprocessError) as error:
        print(error, file=sys.stderr)
        sys.exit(1)
