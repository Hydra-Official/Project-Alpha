"""Orbit companion in a regular GTK window or a transparent overlay.

On Hyprland the overlay is a gtk4-layer-shell surface covering a monitor. On Windows,
overlay_windows provides a topmost window over the work area. Only the visible controls
accept input; the rest of the overlay has an empty input region, so clicks fall through
to the windows underneath.
"""
import json
import os
import math
import random
import subprocess
import sys
import threading
import time

import cairo
import gi

from .host import WINDOWS

gi.require_version('Gdk', '4.0')
gi.require_version('Gtk', '4.0')
gi.require_version('Gsk', '4.0')
gi.require_version('GdkPixbuf', '2.0')
gi.require_version('Graphene', '1.0')
from gi.repository import Gdk, Gio, GLib, Graphene, Gsk, Gtk, Pango  # noqa: E402

if WINDOWS:
    from .overlay_windows import Overlay, inside, monitor_key  # noqa: E402

from . import settings as prefs  # noqa: E402
from .activity import Activity  # noqa: E402
from .notifications import NotificationFeed, task_key  # noqa: E402
from .download_panel import Downloads, Ring  # noqa: E402
from .inbox import Inbox  # noqa: E402
from .music import MusicPanel  # noqa: E402
from .notes import NotesPanel  # noqa: E402
from .paths import POSITION_FILE, ROOT, STATE_DIR  # noqa: E402
from .sprite import BOX_H, BOX_W, DragDirection, SpriteView, load_flea, pet_state, travel_duration  # noqa: E402
from .store import Store, now_ms  # noqa: E402
from .tasks import open_threads, start_task  # noqa: E402
from .usage import agy_usage, available_usage, claude_usage, codex_usage, recent_usage  # noqa: E402
from .usage_panel import USAGE_COLORS, UsagePanel  # noqa: E402

LayerShell = None
if not WINDOWS and os.environ.get('ORBIT_MODE') == 'hyprland':
    gi.require_version('Gtk4LayerShell', '1.0')
    from gi.repository import Gtk4LayerShell as LayerShell

NAMES = {'claude': 'Claude Code', 'codex-cli': 'Codex CLI', 'codex-desktop': 'Codex Desktop', 'antigravity': 'AGY CLI'}
# Convert pixel sizes to logical units on fractionally scaled monitors.
UI = 1.0
BASE = {'PANEL_W': 358, 'PANEL_H': 430, 'TOOLBAR_W': 132, 'TOOLBAR_H': 40, 'GAP': 8, 'MINI_W': 32, 'MINI_H': 6}
PANEL_W, PANEL_H, TOOLBAR_W, TOOLBAR_H, GAP = 358, 430, 132, 40, 8
ICONS = ROOT / 'assets/icons/ui'
MINI_W, MINI_H = 32, 6
TERMINAL_ERROR = ('Windows Terminal and PowerShell could not open.' if WINDOWS else
                  'Kitty could not open. Check that kitty and kitten are installed.')
EASE = lambda t: 1 - (1 - t) ** 3  # noqa: E731  close to cubic-bezier(.22,.75,.25,1)
EASE_IN_OUT = lambda t: (1 - math.cos(math.pi * t)) / 2  # noqa: E731  sine in-out


def set_ui_scale(factor):
    global UI
    UI = factor
    globals().update({name: round(value * factor) for name, value in BASE.items()})


def px(value):
    return round(value * UI)


def _age(t):
    sec = max(0, (now_ms() - t) // 1000)
    return 'just now' if sec < 60 else f'{sec // 60}m ago' if sec < 3600 else f'{sec // 3600}h ago'


class FleaView(Gtk.Picture):
    """A flea marker that plays animated WebP/GIF files frame by frame."""

    def __init__(self, animation):
        super().__init__(content_fit=Gtk.ContentFit.CONTAIN)
        self.animation = animation
        self.iter = self.animation.get_iter(None)
        self._show()

    def _show(self):
        self.set_paintable(Gdk.Texture.new_for_pixbuf(self.iter.get_pixbuf()))
        delay = self.iter.get_delay_time()
        if delay > 0 and not self.animation.is_static_image():
            GLib.timeout_add(delay, self._advance)

    def _advance(self):
        if self.get_parent() is None:
            return False
        self.iter.advance(None)
        self._show()
        return False


def _card_css(task):
    return {'claude': 'claude', 'antigravity': 'agy', 'codex-desktop': 'codex-desktop'}.get(task['provider'], 'codex-cli')


def _monitor_key(monitor):
    return monitor_key(monitor) if WINDOWS else monitor.get_connector()


class PetWindow(Gtk.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, title='Orbit Agent Pet')
        self.add_css_class('orbit')
        self.remove_css_class('background')
        self.settings = prefs.load()
        self.store, self.feed = Store(), NotificationFeed()
        self.activity = Activity(self.store, STATE_DIR)
        self.pet_x = self.pet_y = 0.0
        self.direction, self.walking, self.dragging = 1, False, False
        self.toolbar_pinned = self.settings['controls']
        self.panel_view = None
        self.toolbar_shown, self.morph = False, 0.0
        self.fleas, self.run = [], None
        self.last_completion, self.celebrating = None, False
        self.selected_thread, self.threads = '', []

        # Windows always has its overlay. Elsewhere the layer surface needs Hyprland mode and layer-shell support.
        self.overlay_mode = WINDOWS or bool(LayerShell and LayerShell.is_supported())
        if WINDOWS:
            self.overlay = Overlay(self, self.layout)
            # Alt+F4 reaches the overlay while a panel has focus. Hide the pet as the menu's Hide does.
            self.connect('close-request', lambda *_: self.get_application().activate_action('hide', None) or True)
        elif self.overlay_mode:
            LayerShell.init_for_window(self)
            LayerShell.set_namespace(self, 'orbit')
            LayerShell.set_layer(self, LayerShell.Layer.OVERLAY)
            for edge in (LayerShell.Edge.TOP, LayerShell.Edge.BOTTOM, LayerShell.Edge.LEFT, LayerShell.Edge.RIGHT):
                LayerShell.set_anchor(self, edge, True)
            LayerShell.set_exclusive_zone(self, -1)
            # No keyboard focus by default, only panels with text input ask for it.
            LayerShell.set_keyboard_mode(self, LayerShell.KeyboardMode.NONE)
        else:
            self.set_default_size(560, 680)
            self.set_size_request(400, 460)
            self.add_css_class('windowed')
            header = Gtk.HeaderBar()
            header.pack_end(Gtk.Button(label='Settings', action_name='app.settings'))
            self.set_titlebar(header)
            self.connect('close-request', lambda *_: app.quit() or True)
        self.unavailable_buttons = set() if self.overlay_mode else {'terminal'}
        if sys.platform == 'darwin':
            self.unavailable_buttons.update(('music', 'inbox'))
        elif WINDOWS:
            # Neither has a Windows version yet: the inbox reads freedesktop notifications over D-Bus,
            # and download tracking listens on a Unix datagram socket.
            self.unavailable_buttons.update(('inbox', 'downloads'))
        self.position_file = POSITION_FILE.with_name('position-gtk.json' if self.overlay_mode else 'position-window.json')
        self._restore_position()

        self.fixed = Gtk.Fixed()
        self.places, self.motion, self.tweens = {}, {}, {}
        if WINDOWS:
            # The window must keep the work area's size. Overlay children don't count towards
            # a Gtk.Overlay's size, so content past an edge cannot grow it over the taskbar.
            root = Gtk.Overlay()
            root.add_overlay(self.fixed)
            self.set_child(root)
        elif self.overlay_mode:
            self.set_child(self.fixed)
        else:
            # Keep moving children out of the window's minimum size calculation.
            canvas = Gtk.DrawingArea()
            canvas.connect('resize', lambda *_: GLib.idle_add(self.layout))
            stage = Gtk.Overlay(child=canvas)
            stage.add_overlay(self.fixed)
            stage.set_clip_overlay(self.fixed, True)
            self.set_child(stage)
        self._build_pet()
        self._build_toolbar()
        self._build_panel()

        controller = Gtk.EventControllerKey()
        controller.connect('key-pressed', lambda _c, key, *_: key == Gdk.KEY_Escape and self.panel_view != 'terminal' and self.open_panel(None))
        self.add_controller(controller)

        self._region_key = None
        self.connect('realize', self._realized)
        try:
            cached = json.loads((STATE_DIR / 'usage-cache.json').read_text())
            self.store.usage.update(recent_usage(cached, now_ms()))
            self.store.usage_status = dict.fromkeys(self.store.usage, 'cached')
        except (OSError, ValueError):
            pass
        self.activity.poll()
        self.refresh_state()
        GLib.timeout_add(1000, self._poll)
        self.refresh_usage()
        GLib.timeout_add_seconds(300, lambda: self.refresh_usage() or True)
        self._arm_random_flea()
        self.update_controls()

    # ---- construction -------------------------------------------------
    def _build_pet(self):
        self.sprite = SpriteView()
        self.sprite.resize(self.settings['petScale'] * UI)
        self.fixed.put(self.sprite, 0, 0)
        # Track the drag on the fixed surface, whose coordinates don't move with the pet.
        drag = Gtk.GestureDrag(button=1)
        drag.connect('drag-begin', self._drag_begin)
        drag.connect('drag-update', self._drag_update)
        drag.connect('drag-end', self._drag_end)
        self.fixed.add_controller(drag)
        self.drag_origin = None
        menu = Gtk.GestureClick(button=3)
        menu.connect('pressed', self._context_menu)
        self.sprite.add_controller(menu)

    def _build_toolbar(self):
        self.toolbar = Gtk.Box(css_classes=['toolbar'], halign=Gtk.Align.CENTER, overflow=Gtk.Overflow.VISIBLE)
        self.toolbar.set_size_request(-1, TOOLBAR_H)
        self.pin = Gtk.ToggleButton(visible=False, focus_on_click=False, css_classes=['panel-pin'],
                                    active=self.settings['pinPanels'], valign=Gtk.Align.CENTER)
        self._pin_style()
        self.pin.connect('toggled', self._toggle_pin)
        self.toolbar.append(self.pin)
        self.pin_divider = Gtk.Separator(visible=False, orientation=Gtk.Orientation.VERTICAL, valign=Gtk.Align.CENTER)
        self.toolbar.append(self.pin_divider)
        self.toolbar_actions = Gtk.Box(homogeneous=True, hexpand=True, overflow=Gtk.Overflow.VISIBLE)
        self.toolbar.append(self.toolbar_actions)
        self.toolbar_buttons = {}
        self.toolbar_items = {}
        self._shown_buttons = None
        for view, (icon, tip) in prefs.TOOLBAR.items():
            button = Gtk.Button(child=Gtk.Image.new_from_file(str(ICONS / f'{icon}.svg')), tooltip_text=tip)
            button.update_property([Gtk.AccessibleProperty.LABEL], [tip])
            self.toolbar_buttons[view] = button
            button.connect('clicked', lambda _b, v=view: self._toggle_view(v))
            if view == 'downloads':
                overlay = Gtk.Overlay(child=button)
                self.download_ring = Ring()
                overlay.add_overlay(self.download_ring)
                self.toolbar_items[view] = overlay
            elif view in ('cards', 'inbox'):
                overlay = Gtk.Overlay(child=button, overflow=Gtk.Overflow.VISIBLE)
                badge = Gtk.Label(css_classes=['badge'], halign=Gtk.Align.END, valign=Gtk.Align.START, visible=False, can_target=False)
                if view == 'cards':
                    self.badge = badge
                else:
                    self.inbox_badge = badge
                overlay.add_overlay(badge)
                overlay.set_clip_overlay(badge, False)
                overlay.connect('get-child-position', self._badge_position)
                self.toolbar_items[view] = overlay
            else:
                self.toolbar_items[view] = button
            self.toolbar_actions.append(self.toolbar_items[view])
        # Always laid out (so its real size is known); invisible and unclickable while collapsed.
        self.toolbar.set_opacity(0)
        self.toolbar.set_can_target(False)
        self.fixed.put(self.toolbar, 0, 0)
        # The toolbar rests as a small bar that shows the selected quota; it opens on click.
        # Drawn rather than resized, so the morph never triggers a relayout.
        self.mini_usage = Gtk.DrawingArea(can_target=False, css_classes=['toolbar-surface'])
        self.mini_usage.set_size_request(TOOLBAR_W, TOOLBAR_H)
        self.mini_usage.set_draw_func(self._draw_bar)
        self.quota_fill = (0, None)
        self.fixed.put(self.mini_usage, 0, 0)
        self.seek_bar = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, 1, .001)
        self.seek_bar.set_draw_value(False)
        self.seek_bar.add_css_class('seek-bar')
        self.seek_bar.set_size_request(MINI_W, MINI_H + 2 * px(4))
        self.seek_bar.set_visible(False)
        self.seek_bar.update_property([Gtk.AccessibleProperty.LABEL], ['Seek in track'])
        self.seek_bar.connect('change-value', self._seek_changed)
        self.seek_track = self.seek_timer = None
        self.fixed.put(self.seek_bar, 0, 0)
        self.mini_usage.insert_before(self.fixed, self.toolbar)

    def _pin_style(self):
        pinned = self.pin.get_active()
        label = 'Unpin panels' if pinned else 'Pin panels to follow the pet'
        self.pin.set_child(Gtk.Image.new_from_file(str(ICONS / ('pin-on.svg' if pinned else 'pin.svg'))))
        self.pin.set_tooltip_text(label)
        self.pin.update_property([Gtk.AccessibleProperty.LABEL], [label])

    def _toggle_pin(self, button):
        self._pin_style()
        self.settings['pinPanels'] = button.get_active()
        prefs.save(self.settings)

    def _sync_toolbar(self):
        order = [key for key in self.settings['toolbar'] if key not in self.unavailable_buttons]
        if not order:
            order = ['notes']
        if order == self._shown_buttons:
            return
        self._shown_buttons = order.copy()
        for key, item in self.toolbar_items.items():
            item.set_visible(key in order)
        previous = None
        for key in order:
            item = self.toolbar_items[key]
            self.toolbar_actions.reorder_child_after(item, previous)
            previous = item
        self.toolbar_actions.set_size_request(px(4 + 40 * len(order)), -1)
        self.layout()

    def _badge_position(self, overlay, widget, rect):
        """Sit the badge on the button's top-right corner, overhanging the toolbar edge like the original."""
        width, height = widget.measure(Gtk.Orientation.HORIZONTAL, -1)[1], widget.measure(Gtk.Orientation.VERTICAL, -1)[1]
        rect.x, rect.y, rect.width, rect.height = overlay.get_width() - width + px(1), -px(7), width, height
        return True

    def _inbox_changed(self, count):
        self.inbox_badge.set_label(str(count))
        self.inbox_badge.set_visible(bool(count))
        if self.panel_view == 'inbox':
            self.layout()

    def _build_panel(self):
        self.panel = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, css_classes=['panel'], visible=False)
        self.panel.set_size_request(PANEL_W, -1)
        self.panel.set_overflow(Gtk.Overflow.HIDDEN)
        # No stack transition: the crossfade drew two views at once and the panel was measured mid-fade.
        self.stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.NONE, vhomogeneous=False, hhomogeneous=True)
        self.cards = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.stack_expanded, self.front_key, self.last_cycle = False, None, 0
        wheel = Gtk.EventControllerScroll(flags=Gtk.EventControllerScrollFlags.VERTICAL)
        wheel.connect('scroll', self._cycle_cards)
        self.cards.add_controller(wheel)
        self.cards_scroll = Gtk.ScrolledWindow(child=self.cards, hscrollbar_policy=Gtk.PolicyType.NEVER)
        self.stack.add_named(self.cards_scroll, 'cards')
        self.usage_box = UsagePanel(self.select_usage_bar, self.refresh_usage)
        self.usage_scroll = Gtk.ScrolledWindow(child=self.usage_box, hscrollbar_policy=Gtk.PolicyType.NEVER)
        self.stack.add_named(self.usage_scroll, 'usage')
        self.music = MusicPanel(self.get_application().get_dbus_connection(), self._playback_changed, self.settings['preferredPlayer'])
        self.stack.add_named(self.music, 'music')
        self.inbox = Inbox(self._inbox_changed)
        self.inbox_scroll = Gtk.ScrolledWindow(child=self.inbox, hscrollbar_policy=Gtk.PolicyType.NEVER)
        self.stack.add_named(self.inbox_scroll, 'inbox')
        self.inbox.enable('inbox' in self.settings['toolbar'] and 'inbox' not in self.unavailable_buttons)
        self.download_notice = Gtk.Label(visible=False, can_target=False, max_width_chars=34,
                                         ellipsize=Pango.EllipsizeMode.MIDDLE, css_classes=['download-notice'])
        self.fixed.put(self.download_notice, 0, 0)
        self.download_timeout = self.download_done = None
        self.downloads = Downloads(self.download_ring, self._downloads_changed)
        self.download_scroll = Gtk.ScrolledWindow(child=self.downloads, hscrollbar_policy=Gtk.PolicyType.NEVER)
        self.stack.add_named(self.download_scroll, 'downloads')
        self.downloads.enable('downloads' in self.settings['toolbar'] and 'downloads' not in self.unavailable_buttons,
                              self.settings['downloadFolders'])
        self.notes = NotesPanel(px)
        self.stack.add_named(self.notes, 'notes')
        self.terminal = None
        self.terminal_timer = None
        self.terminal_error = Gtk.Label(label=TERMINAL_ERROR, wrap=True, css_classes=['empty'])
        self.stack.add_named(self.terminal_error, 'terminal-error')
        self.stack.add_named(self._build_composer(), 'chat')
        self.toast = Gtk.Label(css_classes=['toast'], wrap=True, visible=False, margin_top=6)
        self.panel.append(self.stack)
        self.panel.append(self.toast)
        self.fixed.put(self.panel, 0, 0)

    def _build_composer(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10, css_classes=['composer'])
        self.prompt = Gtk.TextView(wrap_mode=Gtk.WrapMode.WORD_CHAR, accepts_tab=False)
        keys = Gtk.EventControllerKey()
        keys.connect('key-pressed', self._prompt_key)
        self.prompt.add_controller(keys)
        placeholder = Gtk.Label(label='Write a message…', css_classes=['placeholder'], xalign=0, yalign=0,
                                halign=Gtk.Align.START, valign=Gtk.Align.START, can_target=False)
        self.prompt.get_buffer().connect('changed', lambda b: placeholder.set_visible(b.get_char_count() == 0))
        scroll = Gtk.ScrolledWindow(child=self.prompt, hscrollbar_policy=Gtk.PolicyType.NEVER, min_content_height=px(86), max_content_height=px(120))
        field = Gtk.Overlay(child=scroll)
        field.add_overlay(placeholder)
        box.append(field)
        row = Gtk.Box(spacing=6)
        self.harness_ids = list(NAMES)
        self.harness_index = self.harness_ids.index(self.settings['harness'])
        self.harness = self._pill(False)
        self.thread = self._pill(True)
        self.send = Gtk.Button(child=Gtk.Image.new_from_file(str(ICONS / 'send.svg')), css_classes=['send'],
                               tooltip_text='Send message (Enter; Shift+Enter for a new line)', valign=Gtk.Align.CENTER)
        self.send.connect('clicked', lambda *_: self.submit())
        for widget in (self.harness, self.thread, self.send):
            row.append(widget)
        box.append(row)
        self._set_harness_label()
        return box

    def _pill(self, expand):
        """A rounded picker with a popover listing the choices."""
        label = Gtk.Label(xalign=0, ellipsize=Pango.EllipsizeMode.END, hexpand=True, max_width_chars=1 if expand else -1)
        button = Gtk.MenuButton(css_classes=['pill'], hexpand=expand, always_show_arrow=False)
        inner = Gtk.Box(spacing=4)
        inner.append(label)
        inner.append(Gtk.Label(label='▾'))
        button.set_child(inner)
        button.label = label
        button.list = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, css_classes=['pill-menu'])
        popover = Gtk.Popover(child=Gtk.ScrolledWindow(child=button.list, hscrollbar_policy=Gtk.PolicyType.NEVER,
                                                       propagate_natural_height=True, max_content_height=px(170)),
                              has_arrow=False, css_classes=['pill-popover'])
        popover.set_size_request(px(300 if expand else 170), -1)
        button.set_popover(popover)
        return button

    def _fill_pill(self, pill, names, on_pick, selected=None, css=None):
        while child := pill.list.get_first_child():
            pill.list.remove(child)
        for index, name in enumerate(names):
            item = Gtk.Button(label=name, css_classes=['pill-item'] + (['selected'] if index == selected else []) + ([css[index]] if css else []))
            item.get_child().set_xalign(0)
            item.get_child().set_ellipsize(Pango.EllipsizeMode.END)
            item.connect('clicked', lambda _b, i=index: (pill.popdown(), on_pick(i)))
            pill.list.append(item)

    def _set_harness_label(self):
        provider = self._provider()
        self.harness.label.set_label(NAMES[provider])
        self._fill_pill(self.harness, [NAMES[h] for h in self.harness_ids], self._pick_harness, self.harness_index,
                        css=['h-' + h for h in self.harness_ids])

    def _pick_harness(self, index):
        self.harness_index = index
        self._set_harness_label()
        self.load_threads()

    # ---- geometry ------------------------------------------------------
    def _monitor(self):
        if WINDOWS and self.overlay.monitor:
            # The overlay follows a monitor that is removed or reconfigured.
            return self.overlay.monitor
        if getattr(self, '_pinned_monitor', None):
            return self._pinned_monitor
        surface = self.get_surface()
        monitor = surface and self.get_display().get_monitor_at_surface(surface)
        return monitor or self.get_display().get_monitors().get_item(0)

    def _area(self):
        if not self.overlay_mode:
            return self.fixed.get_width() or 560, self.fixed.get_height() or 620
        width, height = self.get_width(), self.get_height()
        if not width:
            if WINDOWS:
                return self.overlay.size
            geometry = self._monitor().get_geometry()
            width, height = geometry.width, geometry.height
        return width, height

    def _bounds(self, monitor):
        """The overlay's global logical x, y, width and height on monitor. The layer surface
        covers the monitor; the Windows overlay covers its work area."""
        if WINDOWS:
            return self.overlay.logical_bounds(monitor)
        g = monitor.get_geometry()
        return g.x, g.y, g.width, g.height

    def _restore_position(self):
        try:
            saved = json.loads(self.position_file.read_text())
        except (OSError, ValueError):
            saved = {}
        monitors = self.get_display().get_monitors()
        for i in range(monitors.get_n_items()):
            monitor = monitors.get_item(i)
            if self.overlay_mode and _monitor_key(monitor) == saved.get('monitor'):
                if not WINDOWS:
                    LayerShell.set_monitor(self, monitor)
                self._pinned_monitor = monitor
        if WINDOWS:
            self.overlay.place(self._monitor())
        self.pet_x, self.pet_y = saved.get('x'), saved.get('y')

    def save_position(self):
        try:
            STATE_DIR.mkdir(parents=True, exist_ok=True)
            self.position_file.write_text(json.dumps(
                {'monitor': _monitor_key(self._monitor()), 'x': round(self.pet_x), 'y': round(self.pet_y)}))
        except OSError:
            pass

    def pet_size(self):
        scale = self.settings['petScale'] * UI
        return BOX_W * scale, BOX_H * scale

    def move_pet(self, x, y):
        width, height = self._area()
        pw, ph = self.pet_size()
        self.pet_x, self.pet_y = self._clamp(x, y)
        self.layout()

    def _clamp(self, x, y):
        """Keep the drawn pet on screen; its sheet's transparent margin may go past the edges."""
        width, height = self._area()
        pw, ph = self.pet_size()
        vx, vy, vw, vh = self.sprite.visible_rect()
        sx, sy = pw / max(1, self.sprite.get_width() or pw), ph / max(1, self.sprite.get_height() or ph)
        vx, vy, vw, vh = vx * sx, vy * sy, vw * sx, vh * sy
        return max(-vx, min(x, width - vx - vw)), max(-vy, min(y, height - vy - vh))

    def layout(self):
        width, height = self._area()
        pw, ph = self.pet_size()
        if self.pet_x is None or self.pet_y is None:
            self.pet_x, self.pet_y = width - pw - 60, height - ph - 120
        self.pet_x, self.pet_y = self._clamp(self.pet_x, self.pet_y)
        self._place(self.sprite, self.pet_x, self.pet_y)
        top, bottom = self.sprite.visible_bounds()
        above = self.pet_y > height - self.pet_y - ph
        if above != getattr(self, 'above', None):
            # The resting bar is drawn on the side facing the pet; redraw it when that side flips.
            self.mini_usage.queue_draw()
        self.above = above
        offset = float(self._active_pet().get('offsetY') or 0)
        # Use the toolbar's real size so the drawn background and the icons line up exactly.
        tw = self.toolbar.measure(Gtk.Orientation.HORIZONTAL, -1)[1]
        th = max(TOOLBAR_H, self.toolbar.measure(Gtk.Orientation.VERTICAL, tw)[1])
        if self.mini_usage.get_size_request() != (tw, th):
            self.mini_usage.set_size_request(tw, th)
            GLib.idle_add(self.layout)
        bar_y = round(self.pet_y + top - offset - th if above else self.pet_y + bottom + offset)
        center = self.pet_x + pw / 2
        # Grow the left edge for the pin without moving the action under the pointer.
        self.pin_width = sum(w.measure(Gtk.Orientation.HORIZONTAL, -1)[1]
                             for w in (self.pin, self.pin_divider) if w.get_visible())
        actions_x = round(center - (tw - self.pin_width) / 2)
        bar_x = max(0, min(actions_x - self.pin_width, width - tw))
        # Near a screen edge the toolbar is pushed inward; the resting bar still sits under the pet.
        shift = max(MINI_W / 2 - tw / 2, min(center - bar_x - tw / 2, tw / 2 - MINI_W / 2))
        if shift != getattr(self, 'bar_shift', 0):
            self.bar_shift = shift
            self.mini_usage.queue_draw()
        self._place(self.toolbar, bar_x, bar_y)
        if self.download_notice.get_visible():
            notice_w = self.download_notice.measure(Gtk.Orientation.HORIZONTAL, -1)[1]
            notice_h = self.download_notice.measure(Gtk.Orientation.VERTICAL, notice_w)[1]
            y = bar_y - notice_h - GAP if above else bar_y + th + GAP
            self._place(self.download_notice, max(0, min(center - notice_w / 2, width - notice_w)), y)
        if self.terminal and not self.terminal_timer and self._terminal_rect() != self.terminal_rect:
            self.terminal_timer = GLib.timeout_add(16, self._move_terminal)
        # The resting bar morphs into the toolbar: morph 0 is the 32x6 bar, 1 the full toolbar.
        self._place(self.mini_usage, bar_x, bar_y)
        if self.seek_bar.get_visible():
            sw = self.seek_bar.measure(Gtk.Orientation.HORIZONTAL, -1)[1]
            sh = self.seek_bar.measure(Gtk.Orientation.VERTICAL, sw)[1]
            sx = max(0, min(bar_x + tw / 2 + shift - sw / 2, width - sw))
            self._place(self.seek_bar, round(sx), bar_y + (th - sh if above else 0))
        if self.panel.get_visible():
            # Size the scrolled views to their content, capped at the room on that side of the pet.
            room = (bar_y - GAP - 8) if above else (height - bar_y - th - GAP - 8)
            for scroll in (self.cards_scroll, self.usage_scroll, self.inbox_scroll, self.download_scroll):
                content = scroll.get_child().measure(Gtk.Orientation.VERTICAL, PANEL_W - px(24))[1]
                # Limits are shown in full; they scroll only when the screen has no room.
                cap = room - px(10) if scroll is self.usage_scroll else min(PANEL_H, room - 40)
                scroll.set_min_content_height(max(40, min(content, cap)))
            panel_h = self.panel.measure(Gtk.Orientation.VERTICAL, PANEL_W)[1]
            panel_x = max(8, min(center - PANEL_W / 2, width - PANEL_W - 8))
            panel_y = bar_y - GAP - panel_h if above else bar_y + th + GAP
            self.panel_height = panel_h
            self._place(self.panel, panel_x, max(0, panel_y))
        for flea in self.fleas:
            self._place(flea['widget'], flea['x'] - px(22), flea['y'] - px(32))
        GLib.idle_add(self.update_input_region)

    # ---- animation -------------------------------------------------------
    def _place(self, widget, x, y):
        """Position a Fixed child, composing any running animation (offset and scale)."""
        self.places[widget] = (x, y)
        dy, scale, (ox, oy) = self.motion.get(widget, (0, 1, (0, 0)))
        transform = Gsk.Transform.new().translate(Graphene.Point().init(x, y + dy))
        if scale != 1:
            transform = transform.translate(Graphene.Point().init(ox, oy)).scale(scale, scale).translate(Graphene.Point().init(-ox, -oy))
        self.fixed.set_child_transform(widget, transform)

    def _tween(self, key, duration, step, done=None, ease=None):
        """Run step(eased progress) on each frame for duration seconds; a new tween for key replaces the old.

        Frames come from the frame clock for vsync-smooth motion. A watchdog timer finishes the
        tween if the clock pauses (it does during screencopy).
        """
        if key in self.tweens:
            tick, watchdog = self.tweens.pop(key)
            self.remove_tick_callback(tick)
            GLib.source_remove(watchdog)
        if not self.settings['animations']:
            step(1)
            return done and done()
        start = time.monotonic()

        def advance(*_):
            t = min(1, (time.monotonic() - start) / duration)
            step((ease or EASE)(t))
            if t < 1:
                return True
            tick, watchdog = self.tweens.pop(key)
            GLib.source_remove(watchdog)
            if done:
                done()
            return False

        def stalled():
            if key in self.tweens and time.monotonic() - start >= duration:
                self.remove_tick_callback(self.tweens[key][0])
                advance()
                return False
            return key in self.tweens
        self.tweens[key] = (self.add_tick_callback(advance), GLib.timeout_add(100, stalled))

    def _motion(self, widget, opacity, dy, scale, origin):
        widget.set_opacity(opacity)
        self.motion[widget] = (dy, scale, origin)
        if widget in self.places:
            self._place(widget, *self.places[widget])

    def _reveal(self, widget, visible, offset, scale_from, origin_bottom=False, duration=None):
        """Fade and slide a widget in or out."""
        width = widget.get_width() or widget.measure(Gtk.Orientation.HORIZONTAL, -1)[1]
        height = widget.get_height() or widget.measure(Gtk.Orientation.VERTICAL, width)[1]
        origin = (width / 2, height if origin_bottom else 0)
        if visible:
            if not widget.get_visible():
                self._motion(widget, 0, offset, scale_from, origin)
                widget.set_visible(True)
            self._tween(widget, duration or .23, lambda t: self._motion(widget, t, offset * (1 - t), scale_from + (1 - scale_from) * t, origin),
                        lambda: self.motion.pop(widget, None))
        elif widget.get_visible():
            def finish():
                widget.set_visible(False)
                self._motion(widget, 1, 0, 1, origin)
                self.motion.pop(widget, None)
                self.update_input_region(force=True)
            self._tween(widget, duration or .16, lambda t: self._motion(widget, 1 - t, offset * .65 * t, 1 - (1 - scale_from) * .75 * t, origin), finish)

    def _realized(self, *_):
        # GTK may reset the input region on resize, so reapply it after every frame.
        if not self.overlay_mode:
            return
        self.get_surface().set_input_region(cairo.Region())
        self.get_frame_clock().connect('after-paint', lambda *_: self.update_input_region(force=True))
        GLib.idle_add(self.layout)

    def update_input_region(self, force=False):
        if not self.overlay_mode:
            return False
        surface = self.get_surface()
        if not surface:
            return False
        region = cairo.Region()
        for widget in (self.sprite, self.toolbar, self.panel, self.seek_bar):
            if widget is self.seek_bar and not widget.get_sensitive():
                continue
            if not widget.get_visible() or not widget.get_mapped() or widget.get_opacity() == 0:
                continue
            ok, bounds = widget.compute_bounds(self)
            if ok and widget is self.sprite:
                # Only the drawn pet takes clicks, not the transparent margin of its sheet.
                x, y, w, h = self.sprite.visible_rect()
                sx, sy = bounds.get_width() / max(1, self.sprite.get_width()), bounds.get_height() / max(1, self.sprite.get_height())
                bounds = Graphene.Rect().init(bounds.get_x() + x * sx, bounds.get_y() + y * sy, w * sx, h * sy)
            if ok:
                region.union(cairo.RectangleInt(int(bounds.get_x()), int(bounds.get_y()),
                                                math.ceil(bounds.get_width()), math.ceil(bounds.get_height())))
        key = [(r.x, r.y, r.width, r.height) for r in map(region.get_rectangle, range(region.num_rectangles()))]
        if WINDOWS:
            # Other processes ignore GTK's Win32 input region; the overlay applies these rectangles itself.
            self.overlay.rects = key
        if os.environ.get('ORBIT_DEBUG') and key != self._region_key:
            print('input region', key, flush=True)
        if force or key != self._region_key:
            self._region_key = key
            surface.set_input_region(region)
        return False

    # ---- pet interaction ------------------------------------------------
    def _drag_begin(self, gesture, x, y):
        # Only start on the sprite itself; the toolbar can overlap the sprite's transparent margin.
        if self.fixed.pick(x, y, Gtk.PickFlags.DEFAULT) is not self.sprite:
            gesture.set_state(Gtk.EventSequenceState.DENIED)
            self.drag_origin = None
            return
        gesture.set_state(Gtk.EventSequenceState.CLAIMED)
        self.clear_fleas()
        self.drag_origin, self.drag_moved = (self.pet_x, self.pet_y), False
        self.drag_direction = DragDirection(0, self.direction)

    def _drag_update(self, _gesture, dx, dy):
        if self.drag_origin is None:
            return
        if not self.drag_moved and math.hypot(dx, dy) <= 4:
            return
        if not self.drag_moved:
            self.drag_moved, self.walking, self.dragging = True, True, True
            if self.panel_view and not self.settings['pinPanels']:
                self.open_panel(None)
        direction = self.drag_direction.update(dx, time.monotonic(), dy)
        self.direction = direction
        self.move_pet(self.drag_origin[0] + dx, self.drag_origin[1] + dy)
        self.update_sprite()

    def _drag_end(self, _gesture, _dx, _dy):
        if self.drag_origin is None:
            return
        self.drag_origin = None
        if self.drag_moved:
            self.walking = self.dragging = False
            self.save_position()
            self.update_sprite()
        else:
            self.toolbar_pinned = not self.toolbar_pinned
            if not self.toolbar_pinned:
                self.open_panel(None)
        self.update_controls()

    def _context_menu(self, gesture, _n, x, y):
        menu = Gio.Menu()
        for label, action in (('Hide', 'app.hide'), ('Settings', 'app.settings'), ('Quit Orbit', 'app.quit')):
            if self.overlay_mode or action != 'app.hide':
                menu.append(label, action)
        popover = Gtk.PopoverMenu.new_from_model(menu)
        # Orbit's light text needs its own dark menu; the GTK theme's menu is light on Windows.
        popover.set_has_arrow(False)
        popover.add_css_class('orbit-menu')
        popover.set_parent(self.sprite)
        rect = Gdk.Rectangle()
        rect.x, rect.y, rect.width, rect.height = int(x), int(y), 1, 1
        popover.set_pointing_to(rect)
        popover.popup()

    def update_controls(self):
        show = bool(self.panel_view or self.toolbar_pinned)
        self.layout()
        if show == self.toolbar_shown:
            return
        self.toolbar_shown = show
        self._read_progress()
        # One continuous motion: the drawn bar (the toolbar's only background) changes shape
        # while the icons fade in over the last 40% when opening, or out over the first 35% when closing.
        start = self.morph
        target = 1.0 if show else 0.0
        self.toolbar.set_can_target(show)

        def step(t):
            self.morph = start + (target - start) * t
            self.toolbar.set_opacity(max(0, (self.morph - .6) / .4))
            self.mini_usage.queue_draw()

        def done():
            self.update_input_region(True)
        self._tween('morph', .3 if show else .28, step, done, ease=EASE_IN_OUT)

    def apply_settings(self, value):
        """Apply settings edited elsewhere, keeping the pet's centre fixed when it is resized."""
        old_w, old_h = self.pet_size()
        if value['controls'] != self.settings['controls']:
            self.toolbar_pinned = value['controls']
        self.settings = value
        self.inbox.enable('inbox' in value['toolbar'] and 'inbox' not in self.unavailable_buttons)
        self.downloads.enable('downloads' in value['toolbar'] and 'downloads' not in self.unavailable_buttons,
                              value['downloadFolders'])
        if 'downloads' not in value['toolbar']:
            self._hide_download_notice()
        self.music.prefer(value['preferredPlayer'])
        self._read_progress()
        if self.panel_view in ('notes', 'usage', 'music', 'inbox', 'downloads', 'cards', 'terminal') and self.panel_view not in value['toolbar']:
            self.open_panel(None)
        if list(value['fleaMinutes']) != getattr(self, '_flea_range', None):
            self._arm_random_flea()
        new_w, new_h = self.pet_size()
        self.sprite.resize(value['petScale'] * UI)
        self.pet_x += (old_w - new_w) / 2
        self.pet_y += (old_h - new_h) / 2
        self.update_sprite()
        self.update_controls()
        self.paint()

    if WINDOWS:
        def present(self):
            # Gtk.Window.present() also activates the window, taking focus from the user's app.
            self.set_visible(True)

        def set_visible(self, visible):
            if visible and not self.get_visible():
                # GTK activates a window it shows; note which window to give the focus back to.
                self.overlay.remember_foreground()
            super().set_visible(visible)

    def show_settings(self):
        from .settings_window import SettingsWindow
        if not getattr(self, 'settings_window', None):
            self.settings_window = SettingsWindow(self)
        self.settings_window.present()

    def _active_pet(self):
        return next((p for p in self.settings['spritePets'] if p['id'] == self.settings['activeSpritePet']), {})

    def _finish_celebration(self):
        self.celebrating = False
        self.update_sprite()

    def _downloads_changed(self):
        if self.panel_view == 'downloads':
            self.layout()

    def _hide_download_notice(self):
        self.download_notice.set_visible(False)
        self.download_done = None
        if self.download_timeout:
            GLib.source_remove(self.download_timeout)
            self.download_timeout = None
        return False

    def _download_events(self):
        events = self.downloads.poll()
        if not events:
            return
        self._hide_download_notice()
        status, path = events[-1]
        tracker = self.downloads.watch.tracker
        item = tracker.active.get(path) or next((i for i in tracker.recent if i.path == path), None)
        origin = f'{item.origin} · ' if item and item.origin else ''
        text = f'{origin}{status} · {path.name}' if len(events) == 1 else f'Downloads · {len(events)} updates'
        if any(event in ('Complete', 'Saved') for event, _ in events):
            self.download_done = ('download', time.monotonic())
        if not self.get_visible() or (not self.overlay_mode and not self.is_active()):
            app = self.get_application()
            if app.get_dbus_connection() and sys.platform != 'darwin':
                notification = Gio.Notification.new('Orbit · Downloads')
                notification.set_body(text)
                notification.set_default_action('app.downloads')
                app.send_notification('downloads', notification)
        if not self.panel_view:
            self.download_notice.set_text(text)
            self.download_notice.set_visible(True)
            self.layout()
        elif self.panel_view != 'downloads':
            self.show_toast(text)
        self.download_timeout = GLib.timeout_add(3500, self._hide_download_notice)

    def update_sprite(self):
        state = self.state
        if state == 'idle':
            if self.download_done:
                state = 'done'
            elif self.downloads.working:
                state = 'working'
        self.sprite.dancing = (self.music.playing and self.settings['dance'] and self.settings['animations']
                               and state == 'idle' and not self.walking and not self.dragging)
        if self.settings['petMode'] != 'sprite':
            self.celebrating = False
            self.sprite.set_robot({'body': self.settings['bodyColor'], 'accent': self.settings['accentColor'],
                                   'face': self.settings['face'], 'state': state}, self.settings['animations'] and not self.dragging)
            return
        pet = self._active_pet()
        sheets = pet.get('spriteSheets') or {}
        config = None
        if self.walking:
            config = (sheets.get('dragging') if self.dragging else None) or sheets.get('walking')
            # Checkbox edits apply to the next trip. Keep the visible gait
            # paired with the speed already chosen for this destination.
            if (self.run and config and config.get('clips') and self.sprite.config
                    and self.sprite.config['sheet'] == config['sheet']):
                config = self.sprite.config
        # The notification remains recent for 30 seconds. Celebrate its event
        # once, even if another activity interrupts it or the store polls again.
        if (not config and state == 'done' and self.settings['animations']
                and sheets.get('done', {}).get('clips') and sheets.get('idle')):
            event = (self.download_done if self.state == 'idle' else
                     max(s['time'] for s in self.sessions if s['status'] == 'done'))
            if event != self.last_completion:
                self.last_completion, self.celebrating = event, True
            config = {**sheets['done'], 'event': event} if self.celebrating else sheets['idle']
        else:
            self.celebrating = False
        config = config or sheets.get(state) or sheets.get('idle')
        original = -1 if (config or {}).get('facing', pet.get('facing')) == 'left' else 1
        self.sprite.set_sprite(config, self.settings['animations'], self.direction * original < 0,
                               once=self.celebrating,
                               on_finished=self._finish_celebration if self.celebrating else None)
        # A new sheet has different bounds; re-anchor the toolbar now rather than on the next click.
        if self.sprite.visible_rect() != getattr(self, '_anchored_bounds', None):
            self._anchored_bounds = self.sprite.visible_rect()
            self.layout()

    # ---- panels ------------------------------------------------------------
    def _toggle_view(self, view):
        # The notification button opens a collapsed stack; other entry points expand it.
        self.stack_expanded = view != 'cards'
        self._cards_signature = None
        self.open_panel(None if self.panel_view == view else view)

    def _cycle_cards(self, _controller, _dx, dy):
        if self.stack_expanded or not dy or time.monotonic() - self.last_cycle < .18:
            return not self.stack_expanded
        tasks = self.feed.update(self.sessions, self.settings['completionMinutes'])
        if len(tasks) < 2:
            return True
        self.last_cycle = time.monotonic()
        keys = [task_key(t) for t in tasks]
        index = keys.index(self.front_key) if self.front_key in keys else 0
        step = 1 if dy > 0 else -1
        self.front_key = keys[(index + step) % len(keys)]
        self._force_paint()
        front = self.cards.get_first_child()
        if front:
            # The new front card rises from the stack.
            def frame(t):
                front.set_opacity(.3 + .7 * t)
                front.set_margin_top(round(px(16) * (1 - t)) if step > 0 else 0)
                front.set_margin_bottom(round(px(16) * (1 - t)) if step < 0 else 0)
            self._tween('cycle', .36, frame)
        return True

    def _terminal_rect(self):
        x, y = self.places[self.toolbar]
        geometry = self._monitor().get_geometry()
        width, height = self.mini_usage.get_size_request()
        return {'x': geometry.x + x + (width + self.pin_width) / 2, 'y': geometry.y + y, 'height': height,
                'above': self.above, 'scale': UI, 'terminalWidth': self.settings['terminalWidth'],
                'terminalHeight': self.settings['terminalHeight']}

    def _move_terminal(self):
        rect = self._terminal_rect()
        if self.terminal and self.terminal_rect != rect:
            try:
                if self.terminal.stdin.write((json.dumps(rect) + '\n').encode()) is None:
                    return True  # Retry the latest position without blocking the GTK thread.
                self.terminal_rect = rect
            except BrokenPipeError:
                pass
        self.terminal_timer = None
        return False

    def _open_terminal(self):
        self.terminal_rect = self._terminal_rect()
        self.terminal = child = subprocess.Popen(
            [sys.executable, str(ROOT / 'src/orbit/terminal.py'), json.dumps(self.terminal_rect)],
            stdin=subprocess.PIPE, bufsize=0)
        os.set_blocking(child.stdin.fileno(), False)

        def finished(code):
            if self.terminal is child:
                self.close_terminal()
                self.open_panel('terminal-error' if code else None)
            return False

        threading.Thread(target=lambda: GLib.idle_add(finished, child.wait()), daemon=True).start()

    def close_terminal(self):
        if self.terminal_timer:
            GLib.source_remove(self.terminal_timer)
            self.terminal_timer = None
        if self.terminal:
            self.terminal.stdin.close()
            self.terminal = None

    def _launch_terminal(self):
        """Windows: open Windows Terminal in its own window beside the toolbar. Orbit keeps no
        terminal state; later clicks add a tab to the same window."""
        if self.panel_view:
            # Switching to the terminal closes other panels, as on Linux.
            self.open_panel(None)
        self.toolbar_pinned = True
        self.update_controls()
        x, y = self.places[self.toolbar]
        width, height = self.mini_usage.get_size_request()
        scale = self.overlay.scale()
        center, top = self.overlay.to_screen(x + (width + self.pin_width) / 2, y)
        bar = {'x': center, 'y': top, 'height': round(height * scale), 'above': self.above}
        size = tuple(round(self.settings[key] * UI * scale) for key in ('terminalWidth', 'terminalHeight'))
        try:
            from .terminal_windows import launch
            self.overlay.allow_foreground()
            ok, message = launch(bar, self.overlay.work(), size)
        except Exception:  # A failed launch must not leave the button without feedback.
            ok, message = False, None
        if not ok:
            self.terminal_error.set_label(message or TERMINAL_ERROR)
            self.open_panel('terminal-error')
        return False

    def open_panel(self, view):
        if WINDOWS and view == 'terminal':
            return self._launch_terminal()
        was = self.panel_view
        if was == 'terminal':
            self.close_terminal()
            was = None
        if was == 'notes' and view != 'notes':
            self.notes.close()
        for name, button in self.toolbar_buttons.items():
            if view == name:
                button.add_css_class('active')
            else:
                button.remove_css_class('active')
        self.panel_view = view
        if view:
            self.download_notice.set_visible(False)
        self.pin.set_visible(view is not None)
        self.pin_divider.set_visible(view is not None)
        if view == 'terminal':
            self.toolbar_pinned = True
            self.layout()
            self._open_terminal()
            view = None  # Kitty provides its own Wayland surface.
        typing = view in ('chat', 'notes', 'usage', 'music', 'inbox')
        if WINDOWS:
            # The click that opened the panel lets Orbit take the foreground for the fields it focuses.
            self.overlay.set_focusable(typing, activate=view in ('chat', 'notes'))
        elif self.overlay_mode:
            keyboard = LayerShell.KeyboardMode.ON_DEMAND if typing else LayerShell.KeyboardMode.NONE
            LayerShell.set_keyboard_mode(self, keyboard)
        if view:
            self.panel.set_visible(True)
            self.layout()
        if bool(view) != bool(was) or (view and self.panel.get_opacity() < 1):
            up = getattr(self, 'above', False)
            self._reveal(self.panel, bool(view), -px(10) if up else px(10), .96, origin_bottom=up)
        if view:
            if was and was != view:
                self._tween('switch', .14, self.stack.set_opacity)
            self.stack.set_visible_child_name(view)
            self.toolbar_pinned = True
            if view == 'chat':
                side = Gtk.PositionType.TOP if getattr(self, 'above', False) else Gtk.PositionType.BOTTOM
                for pill in (self.harness, self.thread):
                    pill.get_popover().set_position(side)
                self.load_threads()
                self.prompt.grab_focus()
            elif view == 'notes':
                self.notes.open()
            elif view == 'usage':
                self.refresh_usage()
            self.paint()
        self.update_controls()
        return bool(view)

    def show_toast(self, message):
        self.toast.set_label(message)
        self.toast.set_visible(True)
        GLib.timeout_add(3500, lambda: self.toast.set_visible(False) or self.layout() or False)
        self.layout()

    def _playback_changed(self):
        self.update_sprite()
        self._read_progress()

    def _seek_changed(self, scale, scroll, value):
        if self.seek_timer:
            GLib.source_remove(self.seek_timer)
        track = self.seek_track

        def commit():
            self.seek_timer = None
            self.music.seek(track, scale.get_value())
            return False

        self.seek_timer = GLib.timeout_add(100, commit)
        return False

    def _want_progress(self):
        priority = self.settings['musicBar']
        return (self.get_visible() and not self.toolbar_shown and priority != 'off'
                and (priority == 'music' or not self.quota_fill[1]))

    def _show_progress(self, track, fraction):
        visible = fraction is not None and self._want_progress()
        self.seek_track = track if visible else None
        if visible:
            self.seek_bar.set_sensitive(self.music.can_seek(track))
            if not self.seek_timer:
                self.seek_bar.set_value(fraction)
        if visible != self.seek_bar.get_visible():
            self.seek_bar.set_visible(visible)
            self.mini_usage.queue_draw()
            self.layout()

    def _read_progress(self):
        if self._want_progress():
            self.music.read_progress(self._show_progress)
        else:
            self._show_progress(None, None)

    def _poll(self):
        self._download_events()
        self._read_progress()
        self.activity.poll()
        self.refresh_state()
        return True

    def refresh_state(self):
        snapshot = self.store.snapshot()
        self.sessions = snapshot['sessions']
        self.state = pet_state(self.sessions, snapshot['time'])
        if not self.dragging:
            self.update_sprite()
        self.paint()

    def paint(self):
        tasks = self.feed.update(self.sessions, self.settings['completionMinutes'])
        self.badge.set_label(str(len(tasks)))
        self.badge.set_visible(bool(tasks))
        self._sync_toolbar()
        self._paint_usage()
        keys = [task_key(t) for t in tasks]
        if self.front_key in keys:
            front = keys.index(self.front_key)
            tasks = tasks[front:] + tasks[:front]
        signature = json.dumps([[t['session'], t['status'], t['title'], t['activity'], _age(t['time'])] for t in tasks] + [self.stack_expanded])
        if self.panel_view == 'cards' and signature != getattr(self, '_cards_signature', None):
            self._cards_signature = signature
            self.feed.save()
            self._paint_cards(tasks)
        if self.panel.get_visible():
            self.layout()

    def _paint_cards(self, tasks):
        # The collapsed stack never scrolls (its rise animation briefly overflows); the full list may.
        self.cards_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC if self.stack_expanded else Gtk.PolicyType.NEVER)
        while child := self.cards.get_first_child():
            self.cards.remove(child)
        if not tasks:
            self.cards.append(Gtk.Label(label='No tasks yet', css_classes=['empty']))
            return
        shown = tasks if self.stack_expanded else tasks[:1]
        for task in shown:
            self.cards.append(self._card(task))
        behind = [] if self.stack_expanded else [_card_css(task) for task in tasks[1:3]]
        if behind:
            # Cards behind the front one peek out underneath it as inset layers, in their provider colours.
            self.cards.get_first_child().add_css_class(f'under{len(behind)}')
            self.cards.get_first_child().add_css_class('under-' + '-'.join(behind))

    def _card(self, task):
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, css_classes=['card', _card_css(task)], spacing=2)
        top = Gtk.Box(spacing=8, halign=Gtk.Align.END)
        top.append(Gtk.Label(label='STATUS STALE' if task['status'] == 'unknown' else task['status'].upper(), css_classes=['state']))
        dismiss = Gtk.Button(label='×', css_classes=['dismiss'], tooltip_text='Dismiss ' + task['title'])
        dismiss.connect('clicked', lambda _b, t=task: (self.feed.dismiss(t), self._force_paint()))
        top.append(dismiss)
        card.append(top)
        card.append(Gtk.Label(label=task['title'], css_classes=['card-title'], wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, xalign=0))
        card.append(Gtk.Label(label=task['activity'] or 'Working on task', css_classes=['task-activity'], wrap=True,
                              wrap_mode=Pango.WrapMode.WORD_CHAR, xalign=0, lines=4, ellipsize=Pango.EllipsizeMode.END))
        card.set_tooltip_text(task['workspace'] or None)
        click = Gtk.GestureClick(button=0)
        click.connect('released', lambda g, *_a, t=task: self._card_clicked(g.get_current_button(), t))
        card.add_controller(click)
        return card

    def _card_clicked(self, button, task):
        # Left click opens up a collapsed stack; right click, or left click on the open list, goes to the chat.
        if button == Gdk.BUTTON_PRIMARY and not self.stack_expanded:
            self.stack_expanded = True
            self._force_paint()
            self.layout()
        elif button in (Gdk.BUTTON_PRIMARY, Gdk.BUTTON_SECONDARY):
            self.open_task_chat(task)

    def _force_paint(self):
        self._cards_signature = None
        self.paint()

    def _draw_bar(self, area, ctx, width, height):
        """The resting quota bar, interpolated towards the toolbar's shape by self.morph."""
        t = self.morph
        w, h = MINI_W + (width - MINI_W) * t, MINI_H + (height - MINI_H) * t
        if self.seek_bar.get_visible() and t == 0:
            return
        rest = height - MINI_H - px(4) if getattr(self, 'above', False) else px(4)
        x, y = (width - w) / 2 + getattr(self, 'bar_shift', 0) * (1 - t), rest * (1 - t)
        radius = min(h / 2, px(12))

        def rounded(rx, rw):
            ctx.new_sub_path()
            ctx.arc(rx + rw - radius, y + radius, radius, -math.pi / 2, 0)
            ctx.arc(rx + rw - radius, y + h - radius, radius, 0, math.pi / 2)
            ctx.arc(rx + radius, y + h - radius, radius, math.pi / 2, math.pi)
            ctx.arc(rx + radius, y + radius, radius, math.pi, 3 * math.pi / 2)
            ctx.close_path()
        Gdk.cairo_set_source_rgba(ctx, area.get_color())
        rounded(x, w)
        ctx.fill()
        value, provider = self.quota_fill
        if provider and value and t < 1:
            color = USAGE_COLORS[provider]
            ctx.set_source_rgba(*(int(color[i:i + 2], 16) / 255 for i in (1, 3, 5)), 1 - t)
            rounded(x, max(2 * radius, w * value / 100))
            ctx.fill()

    def _paint_usage(self):
        now = now_ms()
        groups = available_usage(self.store.usage, self.store.usage_status, now)
        bar = self.settings['usageBar']
        quota = bar and next((w for w in groups.get(bar['provider'], []) if w['label'] == bar['label']), None)
        fill = (quota['remaining'], bar['provider']) if quota else (0, None)
        if fill != self.quota_fill:
            self.quota_fill = fill
            self._read_progress()
            self.mini_usage.queue_draw()
        if self.panel_view == 'usage':
            self.usage_box.update_limits(groups, bar, now, getattr(self, '_usage_refreshing', False))

    def select_usage_bar(self, provider, label, active):
        self.settings['usageBar'] = {'provider': provider, 'label': label} if active else None
        prefs.save(self.settings)
        self.paint()

    def refresh_usage(self):
        if getattr(self, '_usage_refreshing', False):
            return
        self._usage_refreshing = True
        readers = {'codex': codex_usage, 'antigravity': agy_usage, 'claude': claude_usage}
        remaining = [len(readers)]

        def done(provider, usage):
            # A failed request must not erase a good reading from the API or local logs.
            valid = recent_usage({provider: usage}, now_ms())
            self.store.usage.update(valid)
            self.store.usage_status[provider] = 'live' if valid else 'failed'
            remaining[0] -= 1
            if not remaining[0]:
                self._usage_refreshing = False
                try:
                    cache = json.dumps(recent_usage(self.store.usage, now_ms())).encode()
                    GLib.file_set_contents_full(str(STATE_DIR / 'usage-cache.json'), cache,
                                                GLib.FileSetContentsFlags.CONSISTENT, 0o600)
                except GLib.Error:
                    pass
            self.paint()
            return False

        def work(provider, read):
            try:
                usage = read()
            except Exception:
                usage = None
            GLib.idle_add(done, provider, usage)
        if self.panel_view == 'usage':
            self._paint_usage()
        for provider, read in readers.items():
            threading.Thread(target=work, args=(provider, read), daemon=True).start()

    # ---- composer ------------------------------------------------------------
    def _provider(self):
        return self.harness_ids[self.harness_index]

    def load_threads(self, preferred=None):
        provider = self._provider()
        self.thread_request = request = object()
        self.send.set_sensitive(False)
        self.thread.label.set_label('Loading…')
        self.thread.set_sensitive(False)

        def work():
            threads = open_threads(provider, self.store)
            GLib.idle_add(apply, threads)

        def apply(threads):
            if request is not self.thread_request:
                return False
            self.threads = threads
            index = next((i for i, t in enumerate(threads) if t['id'] == preferred), 0 if not preferred else -1)
            if preferred and index < 0:
                self.show_toast('This session is no longer available. Choose another conversation.')
                index = 0
            self.thread.set_sensitive(bool(threads))
            self._thread_selected(index if threads else -1)
            return False
        threading.Thread(target=work, daemon=True).start()

    def _thread_selected(self, index):
        valid = 0 <= index < len(self.threads)
        self.selected_thread = self.threads[index]['id'] if valid else ''
        self.thread.label.set_label(self.threads[index]['name'] if valid else 'No conversations detected for ' + NAMES[self._provider()])
        self.thread.set_tooltip_text(self.threads[index]['name'] if valid else None)
        self._fill_pill(self.thread, [t['name'] for t in self.threads], self._thread_selected, index)
        self.send.set_sensitive(bool(self.selected_thread))

    def _prompt_key(self, _controller, key, _code, state):
        if key in (Gdk.KEY_Return, Gdk.KEY_KP_Enter) and not state & Gdk.ModifierType.SHIFT_MASK:
            self.submit()
            return True
        return False

    def submit(self):
        buffer = self.prompt.get_buffer()
        text = buffer.get_text(buffer.get_start_iter(), buffer.get_end_iter(), False).strip()
        if not text or not self.selected_thread or not self.send.get_sensitive():
            return
        provider, thread = self._provider(), self.selected_thread
        self.send.set_sensitive(False)

        def finished(event):
            GLib.idle_add(lambda: self.store.update(event) and self.refresh_state() and False)

        def work():
            try:
                ok, message = start_task(provider, text, thread, self.store, finished)
            except Exception:
                ok, message = False, 'Could not send message'
            GLib.idle_add(after, ok, message)

        def after(ok, message):
            if ok:
                buffer.set_text('')
            self.send.set_sensitive(bool(self.selected_thread))
            self.show_toast(message)
            self.refresh_state()
            return False
        threading.Thread(target=work, daemon=True).start()

    def open_task_chat(self, task):
        self.harness_index = self.harness_ids.index(task['provider'])
        self._set_harness_label()
        self.open_panel('chat')
        self.load_threads(task['session'])
        if task['status'] in ('done', 'error'):
            self.feed.dismiss(task)

    # ---- fleas -----------------------------------------------------------
    def add_flea(self, x, y):
        """Queue a flea at surface coordinates; the pet runs to collect them in order."""
        if len(self.fleas) >= 32 or self.dragging:
            return False
        animation = load_flea()
        widget = FleaView(animation) if animation else Gtk.Label(label='🪳')
        widget.set_size_request(px(44), px(64))
        widget.set_can_target(False)
        self.fixed.put(widget, 0, 0)
        self._place(widget, x - px(22), y - px(32))
        self.fleas.append({'x': x, 'y': y, 'widget': widget})
        self.set_visible(True)
        if not self.run:
            self._next_flea()
        return True

    def _next_flea(self):
        if not self.fleas:
            return
        flea = self.fleas[0]
        pw, ph = self.pet_size()
        self.run_to(flea['x'] - pw / 2, flea['y'] - ph / 2)

    def _collect_flea(self):
        if not self.fleas:
            return
        widget = self.fleas.pop(0)['widget']
        self.places.pop(widget, None)
        self.fixed.remove(widget)
        if self.fleas:
            return self._next_flea()
        self.update_sprite()

    def clear_fleas(self):
        for flea in self.fleas:
            self.places.pop(flea['widget'], None)
            self.fixed.remove(flea['widget'])
        self.fleas.clear()
        self.stop_run()

    def run_to(self, x, y):
        self.stop_run()
        start = (self.pet_x, self.pet_y)
        dx, dy = x - start[0], y - start[1]
        distance = math.hypot(dx, dy)
        if distance < 1:
            return self._collect_flea()
        if abs(dx) > max(1, abs(dy) * .1):
            self.direction = 1 if dx > 0 else -1
        self.walking = True
        if not self.settings['pinPanels']:
            self.open_panel(None)
        self.update_sprite()
        # Let the player choose the enabled clip and decode its sheet before
        # starting the movement clock. Queued destinations keep the same gait.
        sheet = self.sprite.config if self.settings['animations'] else None
        duration = travel_duration(distance, self.settings['movementSpeed'], sheet, self.sprite.player.name)
        began = time.monotonic()

        def frame():
            progress = min(1, (time.monotonic() - began) / duration)
            eased = progress * progress * (3 - 2 * progress)
            self.move_pet(start[0] + dx * eased, start[1] + dy * eased)
            if progress < 1:
                return True
            self.run, self.walking = None, False
            self.save_position()
            self._collect_flea()
            return False
        self.run = GLib.timeout_add(16, frame)

    def stop_run(self):
        if self.run:
            GLib.source_remove(self.run)
            self.run, self.walking = None, False
            self.update_sprite()

    def _arm_random_flea(self):
        if getattr(self, '_flea_timer', None):
            GLib.source_remove(self._flea_timer)
        low, high = self._flea_range = list(self.settings['fleaMinutes'])
        self._flea_timer = GLib.timeout_add_seconds(random.randint(low * 60, high * 60), self._random_flea)

    def _random_flea(self):
        if self.get_visible() and not self.dragging and not self.panel_view and not self.fleas:
            width, height = self._area()
            pw, ph = self.pet_size()
            mx, my = min(max(40, pw / 2), width / 2), min(max(40, ph / 2), height / 2)
            self.add_flea(mx + random.random() * max(0, width - 2 * mx), my + random.random() * max(0, height - 2 * my))
        self._flea_timer = None
        self._arm_random_flea()
        return False

    def summon(self, x, y):
        """Drop a flea at global logical coordinates (from hyprctl cursorpos)."""
        if not self.overlay_mode:
            return False
        monitors = self.get_display().get_monitors()
        for i in range(monitors.get_n_items()):
            monitor = monitors.get_item(i)
            g = monitor.get_geometry()
            if g.x <= x < g.x + g.width and g.y <= y < g.y + g.height and monitor != self._monitor():
                left, top, _width, _height = self._bounds(monitor)
                return self._move_to_monitor(monitor, x - left, y - top)
        left, top, _width, _height = self._bounds(self._monitor())
        return self.add_flea(x - left, y - top)

    def summon_screen_point(self, x, y):
        """Windows: summon() for a screen point from GetCursorPos, in this system DPI aware process."""
        monitor = self.overlay.monitor_at(x, y)
        if monitor is None or monitor == self._monitor():
            return self.add_flea(*inside(self.overlay.window_point(x, y), self._area()))
        return self._move_to_monitor(monitor, *self.overlay.window_point(x, y, monitor))

    def _move_to_monitor(self, monitor, x, y):
        """The overlay covers one monitor; move it and the pet to (x, y) on another one."""
        self.clear_fleas()
        if self.panel_view == 'terminal' and not self.settings['pinPanels']:
            self.open_panel(None)
        if WINDOWS:
            self.overlay.place(monitor)
        else:
            LayerShell.set_monitor(self, monitor)
        self._pinned_monitor = monitor
        _left, _top, width, height = self._bounds(monitor)
        pw, ph = self.pet_size()
        self.pet_x, self.pet_y = min(x, width - pw), min(y, height - ph)
        self.save_position()
        GLib.timeout_add(100, lambda: self.layout() or False)
        return True

    def reset_position(self):
        self.clear_fleas()
        if self.panel_view == 'terminal' and not self.settings['pinPanels']:
            self.open_panel(None)
        width, height = self._area()
        self.move_pet(width - 210, height - 250)
        self.save_position()

