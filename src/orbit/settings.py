"""Normalize settings and resolve bundled sprite sheets."""
import json
import math
import os
import re
from urllib.parse import urlparse
from urllib.request import url2pathname

from .paths import ROOT, SETTINGS_FILE, STATE_DIR

STATES = ['idle', 'walking', 'dragging', 'working', 'waiting', 'done', 'error', 'unknown']
MIN_GAIT_SPEED, MAX_GAIT_SPEED = 0.1, 2.0
HARNESSES = ['codex-cli', 'codex-desktop', 'claude', 'antigravity']
TOOLBAR = {
    'music': ('music', 'Music'), 'inbox': ('mail', 'Message inbox'), 'downloads': ('downloads', 'Downloads'),
    'notes': ('notes', 'Quick notes'), 'usage': ('usage', 'Usage remaining'),
    'terminal': ('terminal', 'Terminal'), 'cards': ('inbox', 'Task notifications'), 'chat': ('chat', 'Message'),
}
TERMINAL_DIMENSIONS = {'terminalWidth': (320, 1600, 640), 'terminalHeight': (180, 1000, 350)}
DEFAULTS = {
    'pinPanels': False, **{key: limits[2] for key, limits in TERMINAL_DIMENSIONS.items()},
    'toolbar': ['notes', 'usage', 'music', 'inbox', 'downloads', 'terminal', 'cards'],
    'musicBar': 'music', 'preferredPlayer': '',
    'dance': True, 'animations': True, 'controls': False, 'hoverDelay': 750, 'completionMinutes': 10,
    'harness': 'codex-cli', 'usageBar': None, 'petScale': 1, 'movementSpeed': 700,
    'petName': 'Orbit', 'fleaMinutes': [8, 15], 'activeSpritePet': '', 'spritePets': [],
}


def _num(value, low, high, default=0):
    try:
        number = float(value)
        return max(low, min(high, number)) if math.isfinite(number) else default
    except (TypeError, ValueError, OverflowError):
        return default


def _color(value, default):
    return value if isinstance(value, str) and re.fullmatch(r'#[0-9a-fA-F]{6}', value) else default


def _sheets(value):
    sheets = {}
    for state in STATES:
        entry = (value or {}).get(state)
        if not isinstance(entry, dict) or not isinstance(entry.get('sheet'), str):
            continue
        frames = int(_num(entry.get('frames'), 1, 256, 1))
        sheet = {
            'sheet': entry['sheet'], 'name': str(entry.get('name') or 'Sprite sheet')[:180],
            'frames': frames, 'columns': int(_num(entry.get('columns') or frames, 1, 256, frames)),
            'fps': _num(entry.get('fps'), 1, 60, 10),
            'offsetX': _num(entry.get('offsetX'), -100, 100), 'offsetY': _num(entry.get('offsetY'), -100, 100),
        }
        if entry.get('facing') in ('left', 'right'):
            sheet['facing'] = entry['facing']
        clips = entry.get('clips')
        if isinstance(clips, dict) and clips and all(
            isinstance(seq, list) and seq and all(type(n) is int and 0 <= n < frames for n in seq)
            for seq in clips.values()
        ):
            sheet['clips'] = clips
            if state == 'walking':
                # Keep the user's changes separate from refreshable preset defaults.
                for key in ('speedMultipliers', 'speedOverrides'):
                    speeds = entry.get(key)
                    if isinstance(speeds, dict):
                        factors = {name: factor for name, factor in speeds.items() if name in clips
                                   and type(factor) in (int, float) and MIN_GAIT_SPEED <= factor <= MAX_GAIT_SPEED}
                        if factors:
                            sheet[key] = factors
            enabled = entry.get('enabledClips')
            if isinstance(enabled, list):
                selected = [name for name in clips if name in enabled]
                if 0 < len(selected) < len(clips):
                    sheet['enabledClips'] = selected
        sheets[state] = sheet
    return sheets


def sheet_path(sheet):
    """Resolve a sheet reference (file:// URL or repository-relative path) to a file path."""
    if sheet.startswith('file:'):
        # On Windows, file:///C:/x maps to C:\x rather than /C:/x.
        return url2pathname(urlparse(sheet).path)
    return str(ROOT / sheet)


def bundled_pets():
    with open(ROOT / 'assets/library/pets.json', encoding='utf-8') as handle:
        pets = json.load(handle)
    for pet in pets:
        for sheet in pet['spriteSheets'].values():
            sheet['sheet'] = (ROOT / sheet['sheet']).as_uri()
    return pets


def normalize(value=None):
    value = value or {}
    pets, seen = [], set()
    for entry in (value.get('spritePets') or [])[:64]:
        pid = entry.get('id') if isinstance(entry, dict) else None
        if not isinstance(pid, str) or not pid or len(pid) > 80 or pid in seen:
            continue
        seen.add(pid)
        pets.append({
            'id': pid, 'name': str(entry.get('name') or 'My pet').strip()[:60] or 'My pet',
            'facing': 'left' if entry.get('facing') == 'left' else 'right',
            'offsetX': _num(entry.get('offsetX'), -100, 100), 'offsetY': _num(entry.get('offsetY'), -100, 100),
            'spriteSheets': _sheets(entry.get('spriteSheets')),
        })
    active = next((p for p in pets if p['id'] == value.get('activeSpritePet')), pets[0] if pets else None)
    bar = value.get('usageBar')
    if not (isinstance(bar, dict) and bar.get('provider') in ('codex', 'claude', 'antigravity')
            and isinstance(bar.get('label'), str) and len(bar['label']) <= 120):
        bar = None
    else:
        bar = {'provider': bar['provider'], 'label': bar['label']}
    buttons = value.get('toolbar')
    toolbar = list(dict.fromkeys(k for k in buttons if isinstance(k, str) and k in TOOLBAR)) if isinstance(buttons, list) else []
    if 'dance' not in value and toolbar == ['notes', 'usage', 'terminal', 'cards']:
        toolbar = list(DEFAULTS['toolbar'])
    folders = value.get('downloadFolders')
    folders = folders if isinstance(folders, dict) else {}
    removed = value.get('removedPresets')
    removed = [pid for pid in removed if isinstance(pid, str) and pid not in seen] if isinstance(removed, list) else []
    return {
        'removedPresets': removed,
        'downloadFolders': {key: path for key, path in folders.items() if key in ('telegram', 'torrent')
                            and isinstance(path, str) and os.path.isabs(path) and '\x00' not in path},
        'inboxConfigured': True, 'downloadsConfigured': True,
        'musicBar': value.get('musicBar') if value.get('musicBar') in ('music', 'usage', 'off') else 'music',
        'preferredPlayer': value.get('preferredPlayer', '') if isinstance(value.get('preferredPlayer'), str) else '',
        'dance': value.get('dance') is not False,
        'toolbar': toolbar or list(DEFAULTS['toolbar']),
        'pinPanels': value.get('pinPanels') is True,
        **{key: round(_num(value[key], low, high, default)) if type(value.get(key)) in (int, float) else default
           for key, (low, high, default) in TERMINAL_DIMENSIONS.items()},
        'usageBar': bar, 'spritePets': pets, 'activeSpritePet': active['id'] if active else '',
        'petScale': _num(value.get('petScale'), .6, 2.4, 1) if 'petScale' in value else 1,
        'movementSpeed': _num(value.get('movementSpeed'), 150, 1800, 700) if 'movementSpeed' in value else 700,
        'petName': str(value.get('petName') or '').strip()[:30] or DEFAULTS['petName'],
        'petMode': 'sprite' if value.get('petMode') == 'sprite' or (not value.get('petMode') and active and active['spriteSheets']) else 'custom',
        'bodyColor': _color(value.get('bodyColor'), '#90bbb7'), 'accentColor': _color(value.get('accentColor'), '#8ce8cf'),
        'face': value['face'] if value.get('face') in ('friendly', 'focused', 'sleepy') else 'friendly',
        'animations': value['animations'] if isinstance(value.get('animations'), bool) else True,
        'controls': value['controls'] if isinstance(value.get('controls'), bool) else False,
        'hoverDelay': value['hoverDelay'] if value.get('hoverDelay') in (400, 750, 1200) else 750,
        'completionMinutes': value['completionMinutes'] if value.get('completionMinutes') in (5, 10, 30, 60) else 10,
        'harness': value['harness'] if value.get('harness') in HARNESSES else 'codex-cli',
        'fleaMinutes': _flea_minutes(value.get('fleaMinutes')),
    }


def _flea_minutes(value):
    """Random flea interval as [low, high] minutes, each 1-240."""
    try:
        low, high = sorted(int(_num(v, 1, 240, 0)) for v in value)
    except (TypeError, ValueError):
        return list(DEFAULTS['fleaMinutes'])
    return [low, high] if low else list(DEFAULTS['fleaMinutes'])


def delete_pet(value, pet_id):
    pets = value['spritePets']
    index = next((i for i, pet in enumerate(pets) if pet['id'] == pet_id), None)
    if index is None:
        return
    if any(p['id'] == pet_id for p in bundled_pets()):
        value['removedPresets'].append(pet_id)
    pets.pop(index)
    if not pets:
        value.update(activeSpritePet='', petMode='custom')
    elif value['activeSpritePet'] == pet_id:
        value['activeSpritePet'] = pets[min(index, len(pets) - 1)]['id']


def load():
    try:
        with open(SETTINGS_FILE, encoding='utf-8') as handle:
            raw = json.load(handle) or {}
            loaded = normalize(raw)
            order = loaded['toolbar']
            if not raw.get('inboxConfigured') and 'music' in order and 'inbox' not in order:
                order.insert(order.index('music') + 1, 'inbox')
            if not raw.get('downloadsConfigured') and 'downloads' not in order:
                anchor = next((key for key in ('inbox', 'music') if key in order), None)
                if anchor:
                    order.insert(order.index(anchor) + 1, 'downloads')
    except (OSError, ValueError):
        loaded = None
    presets = bundled_pets()
    removed = (loaded or {}).get('removedPresets', [])
    if loaded is None or not loaded['spritePets']:
        base = loaded or {}
        loaded = normalize({**base, 'spritePets': [p for p in presets if p['id'] not in removed]})
    else:
        # Match by file as well as pet ID. Copies of the preset can use the
        # bundled sheets under another ID, and uploads have their own URLs.
        # Append new presets without replacing saved pets or changing the active one.
        saved_ids = {pet['id'] for pet in loaded['spritePets']}
        missing = [pet for pet in presets if pet['id'] not in saved_ids and pet['id'] not in removed]
        if missing:
            slots = 64 - len(loaded['spritePets'])
            loaded['spritePets'].extend(normalize({'spritePets': missing[:slots]})['spritePets'])
        library = {pet['id']: _sheets(pet['spriteSheets']) for pet in presets}
        old_rates = {clip['sheet']: pet['previousFps'][state] for pet in presets
                     for state, clip in pet['spriteSheets'].items() if state in pet.get('previousFps', {})}
        # Older settings used absolute URLs into the checkout. Rebase only
        # known library assets, leaving user uploads in the state directory.
        assets = {clip['sheet'].rsplit('/assets/', 1)[1]: clip
                  for sheets in library.values() for clip in sheets.values()}
        for pet in loaded['spritePets']:
            sheets = pet['spriteSheets']
            for saved in sheets.values():
                clip = assets.get(saved['sheet'].rpartition('/assets/')[2])
                if not clip:
                    continue
                saved['sheet'] = clip['sheet']
                if clip.get('clips'):
                    if saved.get('clips') != clip['clips'] and saved['fps'] == old_rates.get(saved['sheet']):
                        saved['fps'] = clip['fps']
                    saved.update({key: clip[key] for key in ('name', 'frames', 'columns', 'clips')})
                    if 'speedMultipliers' in clip:
                        saved['speedMultipliers'] = clip['speedMultipliers']
                    if 'speedOverrides' in saved:
                        saved['speedOverrides'] = {name: value for name, value in saved['speedOverrides'].items()
                                                   if name in clip['clips']}
                        if not saved['speedOverrides']:
                            del saved['speedOverrides']
                    if 'enabledClips' in saved:
                        saved['enabledClips'] = [name for name in saved['enabledClips'] if name in clip['clips']]
                        if not saved['enabledClips']:
                            del saved['enabledClips']
            for state, clip in library.get(pet['id'], {}).items():
                sheets.setdefault(state, clip)
    return loaded


def save(value):
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    tmp = SETTINGS_FILE.with_suffix('.tmp')
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, 'w', encoding='utf-8') as handle:
        json.dump(value, handle, indent=2)
    tmp.replace(SETTINGS_FILE)
