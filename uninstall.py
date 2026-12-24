#!/usr/bin/env python3
"""Remove Orbit for the current user."""
import runpy
import sys
from pathlib import Path

if __name__ == '__main__':
    sys.dont_write_bytecode = True
    if sys.platform in ('cygwin', 'msys'):
        sys.exit('Use MSYS2 UCRT64 Python, for example C:\\msys64\\ucrt64\\bin\\python.exe uninstall.py')
    scripts = Path(__file__).resolve().parent / 'scripts'
    sys.path.insert(0, str(scripts))
    name = 'uninstall_windows.py' if sys.platform == 'win32' else 'uninstall.py'
    runpy.run_path(str(scripts / name), run_name='__main__')
