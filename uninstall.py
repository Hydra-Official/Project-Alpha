#!/usr/bin/env python3
"""Remove Orbit for the current user."""
import runpy
import sys
from pathlib import Path

if __name__ == '__main__':
    sys.dont_write_bytecode = True
    scripts = Path(__file__).resolve().parent / 'scripts'
    sys.path.insert(0, str(scripts))
    runpy.run_path(str(scripts / 'uninstall.py'), run_name='__main__')
