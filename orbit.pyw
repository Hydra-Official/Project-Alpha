"""Start Orbit on Windows, or toggle a running copy. pythonw.exe runs this without a console."""
import contextlib
import faulthandler
import os
import runpy
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
USAGE = """Usage: orbit.pyw [--check | --uninstall | --help]
Launch Orbit or toggle its visibility. Use --check to verify dependencies."""
# PyGObject initializes GTK when Orbit first imports it, so GTK settings must be in the environment before that.
# GTK's GL renderer draws the transparent overlay opaque black on Windows; Cairo keeps it transparent.
DEFAULTS = {'GSK_RENDERER': 'cairo'} if sys.platform == 'win32' else {}


def _log():
    """pythonw.exe has no console. Send output and crash reports to a small log in the state folder."""
    from orbit.paths import STATE_DIR
    path = STATE_DIR / 'orbit.log'
    try:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        if path.is_file() and path.stat().st_size > 1 << 20:
            # Windows refuses while the running copy holds the log, so a launch that only toggles it keeps the log whole.
            with contextlib.suppress(OSError):
                path.unlink()
        stream = open(path, 'a', encoding='utf-8', errors='replace', buffering=1)
    except OSError:
        return
    sys.stdout = sys.stderr = stream
    faulthandler.enable(stream)


def main():
    sys.dont_write_bytecode = True
    # Only src holds Orbit's modules. Keep the launcher's own folder off the import path.
    sys.path[:] = [entry for entry in sys.path if Path(entry or os.curdir).resolve() != HERE]
    sys.path.insert(0, str(HERE / 'src'))
    for key, value in DEFAULTS.items():
        os.environ.setdefault(key, value)
    command, args = (sys.argv[1], sys.argv[2:]) if len(sys.argv) > 1 else ('', [])
    # Under pythonw.exe the standard streams are missing or point at NUL, which Windows reports as a terminal.
    if sys.stdout is None or sys.stderr is None or (not command and Path(sys.executable).stem.lower().endswith('w')):
        _log()
    if command in ('--help', '-h'):
        print(USAGE)
        return 0
    if command in ('--check', '--uninstall'):
        script = HERE / ('install.py' if command == '--check' else 'uninstall.py')
        sys.argv = [str(script), *(['--check'] if command == '--check' else []), *args]
        runpy.run_path(str(script), run_name='__main__')
        return 0
    from orbit.app import main as run
    return run()


if __name__ == '__main__':
    sys.exit(main())
