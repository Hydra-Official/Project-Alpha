#!/usr/bin/env python3
"""Uninstall Orbit on Windows without removing personal data, settings or backups."""
from install_windows import run, uninstall_main

if __name__ == '__main__':
    run(uninstall_main, 'uninstall')
