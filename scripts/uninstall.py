#!/usr/bin/env python3
"""Uninstall Orbit without removing personal data, settings or backups."""
import argparse
import subprocess
import sys
from pathlib import Path

from browser import removal_edits
from deploy import deploy
from integration import hook_edits, installation, remove_block


def main():
    argparse.ArgumentParser(description=__doc__).parse_args()
    record = installation()
    if not record:
        print('No Orbit installation found.')
        return
    config = Path(record['config']) if record.get('config') else None
    edits = hook_edits(record, False) if record.get('hooks') else {}
    edits.update(removal_edits())
    if config and config.is_file():
        edits[config] = remove_block(config.read_text())
    deploy(None, edits, {config} if config else set())
    print('Orbit removed. Your settings, notes, sprites, activity and backups are preserved.')


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError, TypeError, AttributeError) as error:
        sys.exit(f'Could not uninstall Orbit. {error}')
