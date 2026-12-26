"""Optional, per-user native messaging bridge for Orbit download progress."""
import argparse
import json
import re
import shlex
import socket
import struct
import sys
from pathlib import Path

from integration import APP, CONFIG, HOME, MACOS, STATE

HOST = 'foundation.orbit.downloads'
FIREFOX_ID = 'downloads@orbit.foundation'
HOST_PATH = APP / 'browser/host'
FOLDERS = {
    'chrome': ('google-chrome', 'Google/Chrome'),
    'chromium': ('chromium', 'Chromium'),
    'brave': ('BraveSoftware/Brave-Browser', 'BraveSoftware/Brave-Browser'),
    'edge': ('microsoft-edge', 'Microsoft Edge'),
}


def manifest_path(browser):
    support = HOME / 'Library/Application Support'
    if browser == 'firefox':
        root = support / 'Mozilla/NativeMessagingHosts' if MACOS else HOME / '.mozilla/native-messaging-hosts'
    else:
        linux, mac = FOLDERS[browser]
        root = (support / mac if MACOS else CONFIG / linux) / 'NativeMessagingHosts'
    return root / f'{HOST}.json'


def owned(path):
    if path.is_symlink() or not path.is_file():
        return False
    try:
        data = json.loads(path.read_text())
        return isinstance(data, dict) and data.get('name') == HOST and data.get('path') == str(HOST_PATH)
    except (OSError, ValueError):
        return False


def removal_edits():
    return {path: None for key in (*FOLDERS, 'firefox') if owned(path := manifest_path(key))}


def stage_browser(root, python):
    browser = root / 'browser'
    manifest = json.loads((browser / 'manifest.json').read_text())
    manifest['background'] = {'scripts': ['progress.js']}
    manifest['browser_specific_settings'] = {'gecko': {'id': FIREFOX_ID}}
    firefox = browser / 'firefox'
    firefox.mkdir()
    (firefox / 'manifest.json').write_text(json.dumps(manifest, indent=2))
    (firefox / 'progress.js').write_bytes((browser / 'progress.js').read_bytes())
    host = browser / 'host'
    cmd = shlex.join([python, str(APP / 'scripts/browser.py'), '--host', str(STATE / 'downloads.sock')])
    host.write_text('#!/bin/sh\nexec ' + cmd + '\n')
    host.chmod(0o700)


def relay(endpoint, stream):
    with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as channel:
        channel.settimeout(.2)
        while len(header := stream.read(4)) == 4:
            length, = struct.unpack('=I', header)
            if not 0 < length <= 8192:
                return
            data = stream.read(length)
            if len(data) != length:
                return
            try:
                channel.sendto(data, endpoint)
            except OSError:
                pass  # Orbit is closed or the user has disabled tracking.


def main():
    if len(sys.argv) == 3 and sys.argv[1] == '--host':
        relay(sys.argv[2], sys.stdin.buffer)
        return
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('browser', choices=[*FOLDERS, 'firefox'])
    parser.add_argument('extension_id', nargs='?')
    parser.add_argument('--remove', action='store_true')
    args = parser.parse_args()
    path = manifest_path(args.browser)
    if (path.exists() or path.is_symlink()) and not owned(path):
        parser.error(f'Unrelated file at {path}')
    if args.remove:
        path.unlink(missing_ok=True)
        return
    if not HOST_PATH.is_file():
        parser.error('Install Orbit first.')
    entry = {'name': HOST, 'description': 'Orbit download progress', 'path': str(HOST_PATH), 'type': 'stdio'}
    if args.browser == 'firefox':
        entry['allowed_extensions'] = [FIREFOX_ID]
    else:
        if not re.fullmatch('[a-p]{32}', args.extension_id or ''):
            parser.error('Provide the 32-letter ID of the unpacked Orbit extension.')
        entry['allowed_origins'] = [f'chrome-extension://{args.extension_id}/']
    from deploy import write
    write(path, json.dumps(entry, indent=2) + '\n', 0o600)
    print(f'Registered {path}. Reload the extension to connect.')


if __name__ == '__main__':
    main()
