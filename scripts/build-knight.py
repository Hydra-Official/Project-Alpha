"""Rebuild The Knight's Orbit sheets from the supplied Ghost ZIP with Pillow."""
import json
import math
import re
import sys
from pathlib import Path
from zipfile import ZipFile

from PIL import Image

ASSETS = Path(__file__).resolve().parents[1] / 'assets'
LIBRARY = ASSETS / 'library/pets.json'
# Keep the common pivot of the 349 x 186 source frames, including air motion.
WIDTH, HEIGHT = 300, 164
SPEEDS = {'Sprint': 1.2, 'Lantern run': 0.9, 'Stroll': 0.45, 'Read on the move': 0.35}


def sway(frames):
    return frames + frames[-2:0:-1]


def animations(archive):
    def clip(folder):
        prefix = f'the_knight/{folder}/'
        return sorted(f for f in archive.namelist() if f.startswith(prefix) and f.endswith('.png'))

    idle = clip('idle_still')
    up, down = clip('look_up'), clip('look_down')
    lantern = clip('lantern_idle')
    sit, lean = clip('sit'), clip('sit_lean')
    study, write = clip('sit_map_look'), clip('sit_map_write')
    focus, chart = clip('focus_v2'), clip('idle_map')
    fall, jump = clip('fall'), clip('jump')
    hurt, stun = clip('idle_low_health'), clip('stun')
    rest = clip('wake_up_ground')[:4]
    return {
        'idle': (8, {
            'Cloak flutter': idle * 6,
            'Watch the sky': idle * 3 + up[:2] + up[2:] * 4 + up[1::-1] + idle * 2,
            'Peer over the edge': idle * 3 + down[:2] + down[2:] * 4 + down[1::-1] + idle * 2,
            'Lantern glow': lantern + lantern[3:] * 4 + lantern[2::-1],
        }),
        'walking': (14, {
            'Sprint': clip('run'), 'Lantern run': clip('lantern_run'),
            'Stroll': clip('walk'), 'Read on the move': clip('walk_map'),
        }),
        'dragging': (10, {
            'Float': sway(fall), 'Leap': sway(jump), 'Monarch Wings': sway(clip('double_jump_v2')),
        }),
        'working': (9, {
            'Chart the caverns': write * 6 + sway(study) + write * 3,
            'Focus': focus[:2] + focus[2:7] * 4 + focus[7:] + idle,
            'Update the map': sway(study) * 2 + write * 4,
        }),
        'waiting': (7, {
            'Consult the map': chart + chart[3:] * 5 + chart[2::-1],
            'Look for a sign': up[2:] * 8,
            'Hold the lantern': lantern[3:] * 4,
        }),
        'done': (16, {
            'Great Slash': idle[:5] + clip('charge_slash') + idle + idle[:2],
            'Cyclone Slash': idle[:5] + clip('cyclone_slash') + idle,
            'Soul surge': clip('collect_magical') + idle[:6],
        }),
        'error': (8, {
            'Low health': hurt * 4,
            'Stagger': stun + hurt * 3,
            'Hard landing': clip('hard_land') + hurt * 2,
        }),
        'unknown': (6, {
            'Rest': sit * 8,
            'Nod off': sit * 3 + sway(lean) + sit * 3,
            'Deep sleep': sway(rest) * 6,
        }),
    }


def pack(archive, state, fps, variants):
    indices = {}
    clips = {name: [indices.setdefault(f, len(indices)) for f in sequence]
             for name, sequence in variants.items()}
    columns = math.ceil(math.sqrt(len(indices)))
    sheet = Image.new('RGBA', (columns * WIDTH, math.ceil(len(indices) / columns) * HEIGHT))
    for path, index in indices.items():
        with archive.open(path) as source:
            frame = Image.open(source).convert('RGBA')
        left, top, right, bottom = frame.getbbox()
        if not (25 < left < right < 25 + WIDTH and 28 < top < bottom < 28 + HEIGHT):
            raise ValueError(f'Clipped frame: {path}')
        pose = frame.crop((left, top, right, bottom))
        sheet.paste(pose, (index % columns * WIDTH + left - 25, index // columns * HEIGHT + top - 28))
    target = ASSETS / 'knight' / f'{state}.png'
    sheet.save(target)
    # Forward slashes: pets.json is shared, and a Windows build would otherwise write backslashes into it.
    config = {'sheet': target.relative_to(ASSETS.parent).as_posix(), 'name': 'The Knight · ' + ' / '.join(clips),
              'frames': len(indices), 'columns': columns, 'fps': fps, 'clips': clips}
    if state == 'walking':
        config['speedMultipliers'] = SPEEDS
    return config


def main(path):
    (ASSETS / 'knight').mkdir(exist_ok=True)
    with ZipFile(path) as archive:
        sheets = {state: pack(archive, state, fps, variants)
                  for state, (fps, variants) in animations(archive).items()}
    # Windows defaults to its ANSI code page, which would write the '·' in sheet names as one invalid byte.
    pets = [pet for pet in json.loads(LIBRARY.read_text(encoding='utf-8')) if pet['id'] != 'knight']
    pets.append({'id': 'knight', 'name': 'The Knight', 'facing': 'left', 'offsetY': 2, 'spriteSheets': sheets})
    # Match build-hornet.cjs's compact timelines.
    data = json.dumps(pets, indent=2, ensure_ascii=False)
    LIBRARY.write_text(re.sub(r'\[\s*\d+(?:,\s*\d+)*\s*\]', lambda m: ''.join(m[0].split()), data) + '\n',
                       encoding='utf-8', newline='\n')


if __name__ == '__main__':
    main(sys.argv[1])
