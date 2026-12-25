"""Sprite-sheet pet widget drawn with Cairo."""
import math
import random
import time

import cairo
import gi

gi.require_version('Gdk', '4.0')
gi.require_version('Gtk', '4.0')
from gi.repository import Gdk, GdkPixbuf, GLib, Gtk  # noqa: E402

from .paths import ROOT, STATE_DIR  # noqa: E402
from .settings import sheet_path  # noqa: E402

BOX_W, BOX_H = 150, 129
_frames_cache = {}
_ALPHA_MASK = bytes(int(a > 8) for a in range(256))


def load_flea():
    """Prefer personal markers, then use the installed animation or its PNG fallback."""
    for folder in (STATE_DIR / 'sprites/flea', ROOT / 'assets/flea'):
        for name in ('flea-animated.webp', 'Flea.png'):
            path = folder / name
            if path.is_file():
                try:
                    return GdkPixbuf.PixbufAnimation.new_from_file(str(path))
                except GLib.Error:
                    # Some GdkPixbuf installations cannot decode animated WebP.
                    continue
    return None


def _frames(config):
    """Split a sheet into frames; returns (surfaces, frame width, frame height, alpha top, alpha bottom, alpha left, alpha right)."""
    key = (config['sheet'], config['frames'], config['columns'])
    if key in _frames_cache:
        return _frames_cache[key]
    pixbuf = GdkPixbuf.Pixbuf.new_from_file(sheet_path(config['sheet']))
    cols = config['columns']
    rows = -(-config['frames'] // cols)
    fw, fh = pixbuf.get_width() // cols, pixbuf.get_height() // rows
    surfaces, top, bottom, left, right = [], fh, 0, fw, 0
    for f in range(config['frames']):
        sub = pixbuf.new_subpixbuf((f % cols) * fw, (f // cols) * fh, fw, fh)
        surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, fw, fh)
        ctx = cairo.Context(surface)
        Gdk.cairo_set_source_pixbuf(ctx, sub, 0, 0)
        ctx.paint()
        surface.flush()
        data, stride = bytes(surface.get_data()), surface.get_stride()
        for y in range(fh):
            mask = data[y * stride + 3:y * stride + fw * 4:4].translate(_ALPHA_MASK)
            first = mask.find(b'\x01')
            if first >= 0:
                top, bottom = min(top, y), max(bottom, y + 1)
                left, right = min(left, first), max(right, mask.rfind(b'\x01') + 1)
        surfaces.append(surface)
    result = (surfaces, fw, fh, 0 if top == fh else top, bottom or fh, 0 if left == fw else left, right or fw)
    _frames_cache[key] = result
    return result


class ClipPlayer:
    """Shuffle complete clips, keeping each sheet's place across state changes."""

    def __init__(self):
        self.bags = {}
        self.name = None

    def start(self, config, keep=False):
        clips = config['clips']
        choices = [name for name in clips if name in config.get('enabledClips', clips)] or list(clips)
        if keep and self.name in choices:
            self.sequence = clips[self.name]
            return
        key = (config['sheet'], tuple(choices))
        bag, last = self.bags.get(key, ([], None))
        if not bag:
            bag = choices
            random.shuffle(bag)
            if len(bag) > 1 and bag[-1] == last:
                bag[0], bag[-1] = bag[-1], bag[0]
        self.name = bag.pop()
        self.bags[key] = bag, self.name
        self.sequence = clips[self.name]

    def frame(self, tick, once=False):
        index = min(tick, len(self.sequence) - 1) if once else tick % len(self.sequence)
        return self.sequence[index]


def gait_speed(sheet, clip_name):
    return sheet.get('speedOverrides', {}).get(clip_name, sheet.get('speedMultipliers', {}).get(clip_name, 1))


def travel_duration(distance, base_speed, sheet=None, clip_name=None):
    """Travel time in seconds for the selected gait, including short trips."""
    factor = gait_speed(sheet or {}, clip_name)
    return min(15, max(.18, distance / base_speed) / factor)


class SpriteView(Gtk.DrawingArea):
    def __init__(self):
        super().__init__()
        self.config, self.animate, self.flip, self.scale = None, True, False, 1.0
        self.robot = None
        self.dancing = False
        self.player = ClipPlayer()
        self.started = time.monotonic()
        self.loaded = None
        self._tick = self.drawn = None
        self.set_draw_func(self._draw)
        self.resize(1.0)

    def resize(self, scale):
        self.scale = scale
        self.set_size_request(round(BOX_W * scale), round(BOX_H * scale))

    def set_robot(self, robot, animate=True):
        """Draw the built-in robot; robot is {'body', 'accent', 'face', 'state'}."""
        self.robot = robot
        self.set_sprite(None, animate)

    def set_sprite(self, config, animate=True, flip=False, once=False, on_finished=None):
        if config:
            self.robot = None
        if config != self.config or animate != self.animate:
            keep = bool(self.config and config and self.config.get('clips') and
                        self.config['sheet'] == config['sheet'] and self.config.get('event') == config.get('event'))
            self.config = config.copy() if config else None
            try:
                self.loaded = _frames(config) if config else None
            except GLib.Error:
                self.loaded = None
            if config and config.get('clips'):
                self.player.start(config, keep)
            self.started = time.monotonic()
        self.animate, self.flip, self.once = animate, flip, once
        self.on_finished = on_finished
        if self.animate and (self.loaded or self.robot) and not self._tick:
            self._tick = self.add_tick_callback(self._advance)
        elif not self.animate and self._tick:
            self.remove_tick_callback(self._tick)
            self._tick = None
        self.queue_draw()

    def _advance(self, *_):
        elapsed = time.monotonic() - self.started
        # Start counting after the sheet has loaded. Only the chosen clip
        # determines the duration, even if the sheet contains other variants.
        if self.once and self.on_finished and self.loaded:
            ticks = len(self.player.sequence) if self.config.get('clips') else len(self.loaded[0])
            if elapsed * self.config['fps'] >= ticks:
                finish, self.on_finished = self.on_finished, None
                finish()
        # A sheet changes only at its own fps; the robot and the dance move every frame. On Windows
        # each redraw repaints the whole work-area overlay, which at 60 Hz costs a fifth of a core.
        frame = None if self.dancing or not self.loaded else int(elapsed * self.config['fps'])
        if frame is None or frame != self.drawn:
            self.drawn = frame
            self.queue_draw()
        return True

    def visible_bounds(self):
        """Opaque vertical extent of the sprite inside the widget, in widget pixels."""
        h = self.get_height() or BOX_H * self.scale
        if not self.loaded:
            return 0, h
        _, fw, fh, top, bottom, _, _ = self.loaded
        ratio = min((self.get_width() or BOX_W * self.scale) / fw, h / fh)
        pad = (h - fh * ratio) / 2
        return pad + top * ratio, pad + bottom * ratio

    def visible_rect(self):
        """Opaque area of the current sheet as (x, y, w, h) in widget pixels; the whole widget for the robot."""
        w, h = self.get_width() or BOX_W * self.scale, self.get_height() or BOX_H * self.scale
        if not self.loaded:
            return 0, 0, w, h
        _, fw, fh, top, bottom, left, right = self.loaded
        ratio = min(w / fw, h / fh)
        x0 = (w - fw * ratio) / 2 + float(self.config.get('offsetX') or 0) * ratio
        if self.flip:
            left, right = fw - right, fw - left
        y0 = (h - fh * ratio) / 2
        return x0 + left * ratio, y0 + top * ratio, (right - left) * ratio, (bottom - top) * ratio

    def _draw(self, _area, ctx, width, height):
        elapsed = time.monotonic() - self.started if self.animate else 0
        swing = 0
        if self.dancing and self.animate:
            ctx.save()
            ctx.scale(width / BOX_W, height / BOX_H)
            swing = dance(ctx, elapsed)
            ctx.scale(BOX_W / width, BOX_H / height)
        if self.robot and not self.loaded:
            ctx.scale(width / BOX_W, height / BOX_H)
            draw_robot(ctx, self.robot, elapsed, swing)
        elif self.loaded:
            self._draw_frame(ctx, width, height, elapsed)
        if self.dancing and self.animate:
            ctx.restore()

    def _draw_frame(self, ctx, width, height, elapsed):
        surfaces, fw, fh = self.loaded[:3]
        tick = int(elapsed * self.config['fps'])
        frame = self.player.frame(tick, self.once) if self.config.get('clips') else tick % len(surfaces)
        ratio = min(width / fw, height / fh)
        dw, dh = fw * ratio, fh * ratio
        ctx.translate((width - dw) / 2 + float(self.config.get('offsetX') or 0) * ratio, (height - dh) / 2)
        if self.flip:
            ctx.translate(dw, 0)
            ctx.scale(-1, 1)
        ctx.scale(ratio, ratio)
        ctx.set_source_surface(surfaces[frame], 0, 0)
        ctx.get_source().set_filter(cairo.FILTER_GOOD)
        ctx.paint()


def _rgb(color):
    return tuple(int(color[i:i + 2], 16) / 255 for i in (1, 3, 5))


def _rounded(ctx, x, y, w, h, r):
    ctx.new_sub_path()
    for cx, cy, a in ((x + w - r, y + r, -math.pi / 2), (x + w - r, y + h - r, 0), (x + r, y + h - r, math.pi / 2), (x + r, y + r, math.pi)):
        ctx.arc(cx, cy, r, a, a + math.pi / 2)
    ctx.close_path()


def dance(ctx, t):
    """Alternate side steps and hops, with rising notes in the outer margins."""
    phase = math.tau * t
    swing = math.sin(phase)
    hop = abs(swing) * (6 + 4 * math.cos(phase / 4))
    ctx.set_line_width(2.3)
    ctx.set_line_cap(cairo.LINE_CAP_ROUND)
    for side, color in ((-1, (.64, .91, .81)), (1, (1, .75, .48))):
        rise = (t + side * .25) % 1
        x = 75 + side * (53 + 6 * rise)
        y = 62 - 42 * rise
        ctx.set_source_rgba(*color, math.sin(math.pi * rise))
        ctx.arc(x, y, 3.4, 0, math.tau)
        ctx.fill()
        ctx.move_to(x + 3, y)
        ctx.rel_line_to(0, -12)
        ctx.rel_line_to(5, 3)
        ctx.stroke()
    ctx.translate(75 + 6 * swing, 65 - hop)
    ctx.rotate(.11 * swing)
    ctx.scale(.86, .86)
    ctx.translate(-75, -65)
    return swing


def draw_robot(ctx, robot, t, swing=0):
    """Cairo port of the SVG robot, with simplified state animations."""
    state, body, accent = robot['state'], _rgb(robot['body']), _rgb(robot['accent'])
    light = tuple(c * .4 + .6 for c in body)
    core = {'waiting': (.94, .64, .42), 'done': (.49, .89, .73), 'error': (.95, .55, .58)}.get(state, (.96, .74, .42))
    ctx.set_source_rgba(.02, .12, .16, .2)
    ctx.save(); ctx.translate(75, 133); ctx.scale(30, 5); ctx.arc(0, 0, 1, 0, 2 * math.pi); ctx.restore(); ctx.fill()
    bob = {'working': math.sin(t * 9.7) * 2, 'done': -abs(math.sin(t * 5.2)) * 8, 'unknown': math.sin(t * 1.3) * 3}.get(state, math.sin(t * 1.6) * 2)
    ctx.translate(75, 105 + bob)
    if state == 'waiting':
        ctx.rotate(math.sin(t * 2.6) * .12)
    elif state == 'error':
        ctx.translate(math.sin(t * 40) * 4 if t % 1.6 < .55 else 0, 0)
    ctx.translate(-75, -105)
    ctx.set_line_cap(cairo.LINE_CAP_ROUND)
    ctx.set_source_rgb(.42, .69, .67); ctx.set_line_width(5); ctx.move_to(74, 34); ctx.line_to(74, 21); ctx.stroke()
    ctx.arc(74, 17, 7, 0, 2 * math.pi); ctx.set_source_rgb(*(core if state != 'idle' else (.96, .74, .42)))
    ctx.fill_preserve(); ctx.set_source_rgb(.07, .22, .28); ctx.set_line_width(3); ctx.stroke()
    lift = -abs(math.sin(t * 10)) * 7 if state == 'done' else (math.sin(t * 19) * 3 if state == 'working' else 0)
    ctx.set_source_rgb(.65, .80, .77); ctx.set_line_width(9)
    for side in (-1, 1):
        hand = 94 + lift - 47 * max(0, side * swing)
        ctx.set_source_rgb(.65, .80, .77)
        ctx.move_to(75 + side * 43, 76)
        ctx.line_to(75 + side * 56, hand)
        ctx.stroke()
        ctx.set_source_rgb(.96, .74, .42)
        ctx.arc(75 + side * 56, hand, 6, 0, math.tau)
        ctx.fill()
    gradient = cairo.LinearGradient(32, 34, 100, 103)
    gradient.add_color_stop_rgb(0, *light); gradient.add_color_stop_rgb(1, *body)
    _rounded(ctx, 32, 34, 86, 69, 26); ctx.set_source(gradient); ctx.fill_preserve()
    ctx.set_source_rgb(.09, .25, .29); ctx.set_line_width(3); ctx.stroke()
    _rounded(ctx, 42, 46, 66, 44, 17); ctx.set_source_rgb(.06, .17, .21); ctx.fill()
    ctx.set_source_rgb(*accent)
    eye_h = 13 * (.13 if t % 7 > 6.85 or state == 'unknown' else 1)
    shift = math.sin(t * 2.6) * 4 if state == 'waiting' else 0
    for x in (56, 85):
        _rounded(ctx, x + shift, 64.5 - eye_h / 2, 9, eye_h, min(4, eye_h / 2)); ctx.fill()
    ctx.set_line_width(2.5)
    face = robot.get('face')
    if face == 'focused':
        ctx.move_to(68, 79); ctx.line_to(82, 79)
    elif face == 'sleepy':
        ctx.move_to(71, 79); ctx.line_to(79, 79)
    else:
        ctx.move_to(67, 77); ctx.curve_to(72, 81, 78, 81, 83, 77)
    ctx.stroke()
    ctx.move_to(56, 103); ctx.line_to(53, 116); ctx.curve_to(68, 126, 82, 126, 97, 116); ctx.line_to(94, 103)
    ctx.set_source_rgb(.89, .93, .88); ctx.fill_preserve(); ctx.set_source_rgb(.09, .25, .29); ctx.set_line_width(3); ctx.stroke()
    ctx.arc(75, 112, 5, 0, 2 * math.pi); ctx.set_source_rgb(*core); ctx.fill()
    ctx.set_source_rgb(.09, .25, .29); ctx.set_line_width(6)
    ctx.move_to(55, 122); ctx.line_to(49, 128); ctx.move_to(95, 122); ctx.line_to(101, 128); ctx.stroke()
    if state in ('working', 'done'):
        ctx.set_source_rgba(.96, .74, .42, .65 + .35 * math.sin(t * 6))
        ctx.move_to(123, 24)
        for px, py in ((125, 29), (130, 31), (125, 33), (123, 38), (121, 33), (116, 31), (121, 29)):
            ctx.line_to(px, py)
        ctx.close_path(); ctx.fill()
        ctx.arc(28, 35, 3, 0, 2 * math.pi); ctx.fill()


class DragDirection:
    """Confirm a horizontal turn before mirroring; vertical drags often wobble sideways."""

    def __init__(self, x, direction=1):
        self.extreme, self.extreme_y, self.direction, self.turn = x, 0, direction, None

    def update(self, x, t, y=0):
        advance = (x - self.extreme) * self.direction
        if advance >= 0:
            self.extreme, self.extreme_y, self.turn = x, y, None
            return self.direction
        retreat, vertical = -advance, abs(y - self.extreme_y)
        if vertical >= max(24, retreat * 1.5):
            self.extreme, self.extreme_y, self.turn = x, y, None
            return self.direction
        if retreat < 4:
            self.turn = None
            return self.direction
        if self.turn and (x - self.turn['farthest']) * self.direction >= 4:
            self.turn = None
        if not self.turn:
            self.turn = {'since': t, 'farthest': x}
        if (x - self.turn['farthest']) * self.direction < 0:
            self.turn['farthest'] = x
        if retreat >= 18 and retreat >= vertical * 1.25 and t - self.turn['since'] >= .07:
            self.direction *= -1
            self.extreme, self.extreme_y, self.turn = x, y, None
        return self.direction


def pet_state(sessions, now_ms):
    statuses = {s['status'] for s in sessions}
    for state in ('waiting', 'working'):
        if state in statuses:
            return state
    recent = {s['status'] for s in sessions if 0 <= now_ms - s['time'] < 30000}
    for state in ('error', 'done', 'unknown'):
        if state in recent:
            return state
    return 'idle'
