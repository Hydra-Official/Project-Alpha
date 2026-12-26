"""Read local sprite frames without extracting archive paths or running pack code."""
import math
import re
import tempfile
import uuid
from contextlib import nullcontext
from pathlib import Path, PurePosixPath
from zipfile import ZipFile

import gi

gi.require_version('GdkPixbuf', '2.0')
from gi.repository import GdkPixbuf  # noqa: E402

from .paths import STATE_DIR

IMAGES = ('png', 'webp', 'jpg', 'jpeg')
MB = 1024 * 1024
MAX_PIXELS = 16_777_216


def _order(name):
    return [int(s) if s.isascii() and s.isdigit() else s for s in re.split(r'([0-9]+)', Path(name).name.casefold())]


def groups(paths):
    """Return animation folders in a ZIP, or one naturally ordered file selection."""
    if not paths:
        raise ValueError('Choose one or more images.')
    if any(p.suffix.lower() == '.zip' for p in paths):
        if len(paths) != 1 or paths[0].stat().st_size > 128 * MB:
            raise ValueError('Choose one ZIP up to 128 MB at a time.')
        result = {}
        with ZipFile(paths[0]) as archive:
            for entry in archive.infolist():
                path = PurePosixPath(entry.filename)
                if entry.is_dir() or path.suffix.lower()[1:] not in IMAGES:
                    continue
                if any(part.startswith('.') or part == '__MACOSX' for part in path.parts):
                    continue
                result.setdefault(str(path.parent), []).append(entry.filename)
        if not result:
            raise ValueError('No PNG, WebP or JPEG images found in this ZIP.')
        return {k: sorted(v, key=_order) for k, v in sorted(result.items())}
    return {'Selected images': sorted(paths, key=_order)}


def load_sheet(paths, frames):
    """Keep the source canvas and use one shared cell size for a sequence."""
    count = len(frames)
    if not 1 <= count <= 256:
        raise ValueError('Choose between 1 and 256 frames.')
    columns = math.ceil(math.sqrt(count))
    rows = math.ceil(count / columns)
    packed = None
    total = 0
    zipped = paths[0].suffix.lower() == '.zip'
    with (ZipFile(paths[0]) if zipped else nullcontext()) as archive, tempfile.TemporaryDirectory() as tmp:
        for index, item in enumerate(frames):
            size = archive.getinfo(item).file_size if archive else item.stat().st_size
            total += size
            if size > 20 * MB or total > 128 * MB:
                raise ValueError('Limit images to 20 MB each and 128 MB per animation.')
            if archive:
                source = Path(tmp) / ('frame' + PurePosixPath(item).suffix)
                source.write_bytes(archive.read(item))
            else:
                source = item
            fmt, w, h = GdkPixbuf.Pixbuf.get_file_info(str(source))
            if not fmt or fmt.get_name() not in IMAGES or w <= 0 or h <= 0:
                raise ValueError(f'Cannot read {Path(item).name}.')
            if w * h * columns * rows > MAX_PIXELS or max(w * columns, h * rows) > 16384:
                raise ValueError('Animation too large. Use smaller images or fewer frames.')
            if packed is None:
                packed = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, True, 8, w * columns, h * rows)
                packed.fill(0)
            elif (w * columns, h * rows) != (packed.get_width(), packed.get_height()):
                raise ValueError('All frames must have the same canvas size.')
            image = GdkPixbuf.Pixbuf.new_from_file(str(source))
            image.copy_area(0, 0, w, h, packed, index % columns * w, index // columns * h)
    return packed, columns


def save_sheet(image, name, count, columns, fps, facing):
    folder = STATE_DIR / 'sprites'
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f'{uuid.uuid4()}.png'
    try:
        image.savev(str(target), 'png', [], [])
    except Exception:
        target.unlink(missing_ok=True)
        raise
    return {'sheet': target.as_uri(), 'name': name, 'frames': count, 'columns': columns,
            'fps': fps, 'facing': facing, 'clips': {name: list(range(count))}}
