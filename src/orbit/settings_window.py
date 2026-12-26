"""Settings window: general preferences and pet customization (port of settings.html)."""
import math
import re
import shutil
from concurrent.futures import ThreadPoolExecutor
import uuid
from pathlib import Path

import gi

gi.require_version('Gdk', '4.0')
gi.require_version('GdkPixbuf', '2.0')
gi.require_version('Gtk', '4.0')
from gi.repository import Gdk, GdkPixbuf, Gio, GLib, Gtk  # noqa: E402

from . import assets, settings as prefs  # noqa: E402
from .host import WINDOWS  # noqa: E402
from .music import player_name  # noqa: E402
from .paths import STATE_DIR  # noqa: E402
from .sprite import SpriteView, gait_speed  # noqa: E402

ANIMATIONS = [('idle', 'Idle'), ('walking', 'Running'), ('dragging', 'Dragging'), ('working', 'Working'),
              ('waiting', 'Waiting'), ('done', 'Done'), ('error', 'Error'), ('unknown', 'Stale')]
HARNESSES = [('codex-cli', 'Codex CLI'), ('codex-desktop', 'Codex Desktop'), ('claude', 'Claude Code'), ('antigravity', 'AGY CLI')]


def _box(spacing=0, **kwargs):
    return Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=spacing, **kwargs)


def _label(text, style='', **kwargs):
    return Gtk.Label(label=text, xalign=0, css_classes=[style] if style else [], **kwargs)


def _row(label, widget, hint=None):
    row = Gtk.Box(spacing=14, css_classes=['setting-row'])
    caption = _box(2, hexpand=True, valign=Gtk.Align.CENTER)
    caption.append(_label(label))
    if hint:
        caption.append(_label(hint, 'muted', wrap=True))
    row.append(caption)
    widget.set_valign(Gtk.Align.CENTER)
    widget.update_property([Gtk.AccessibleProperty.LABEL], [label])
    row.append(widget)
    return row


def _choice(options, current, on_change):
    dropdown = Gtk.DropDown.new_from_strings([name for _, name in options])
    values = [value for value, _ in options]
    dropdown.set_selected(values.index(current) if current in values else 0)
    dropdown.connect('notify::selected', lambda d, _p: on_change(values[d.get_selected()]))
    return dropdown


def _button(label, callback, style=''):
    button = Gtk.Button(label=label, css_classes=[style] if style else [])
    button.connect('clicked', lambda *_: callback())
    return button


def _stage(view, caption):
    stage = Gtk.Overlay(css_classes=['stage'], height_request=178, overflow=Gtk.Overflow.HIDDEN)
    view.resize(1.67)
    view.set_halign(Gtk.Align.CENTER)
    view.set_valign(Gtk.Align.CENTER)
    stage.add_overlay(view)
    caption.set_halign(Gtk.Align.START)
    caption.set_valign(Gtk.Align.END)
    caption.add_css_class('stage-caption')
    stage.add_overlay(caption)
    return stage


def _stylesheet(factor):
    """settings.css with its px values scaled like style.css. A string has no folder, so url() paths become absolute."""
    text = Path(__file__).with_name('settings.css').read_text(encoding='utf-8')
    text = re.sub(r'(-?\d+(?:\.\d+)?)px', lambda m: '%gpx' % round(float(m[1]) * factor, 2), text)
    return text.replace('url("../../', f'url("{prefs.ROOT.as_uri()}/')


def _ui_scale():
    # GTK scales Windows by whole numbers (1 at 125 %), so match the factor app.py gave the pet. Linux stays unscaled.
    if not WINDOWS:
        return 1
    from .window import UI
    return UI


class SettingsWindow(Gtk.Window):
    _css = None

    def __init__(self, pet):
        scale = _ui_scale()
        super().__init__(title='Orbit Settings', default_width=round(854 * scale), default_height=round(732 * scale))
        if SettingsWindow._css is None:
            css = Gtk.CssProvider()
            if WINDOWS:
                css.load_from_string(_stylesheet(scale))
            else:
                css.load_from_path(str(Path(__file__).with_name('settings.css')))
            Gtk.StyleContext.add_provider_for_display(self.get_display(), css, Gtk.STYLE_PROVIDER_PRIORITY_USER + 1)
            SettingsWindow._css = css
        self.add_css_class('orbit-settings')
        self.pet, self.settings = pet, pet.settings
        self.save_timer = None
        self._refreshing = False
        self.preview_name = None
        self.preview_event = 0
        self.stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE, transition_duration=140)
        header = Gtk.HeaderBar()
        logo = Gtk.Image.new_from_file(str(prefs.ROOT / 'assets/icons/ui/orbit.svg'))
        logo.set_pixel_size(26)
        header.pack_start(logo)
        header.pack_start(_label('Orbit', 'brand'))
        self.saved = _label('Saved', 'save-status')
        header.pack_end(_button('Done', self.close))
        header.pack_end(self.saved)
        self.set_titlebar(header)
        self.tabs = {}
        tabs = Gtk.Box(spacing=4, css_classes=['tabs'])
        for name, title, build in (('general', 'General', self._general), ('toolbar', 'Toolbar', self._toolbar),
                                   ('appearance', 'Appearance', self._appearance),
                                   ('animations', 'Animations', self._animations)):
            page = build()
            page.add_css_class('page')
            scroller = Gtk.ScrolledWindow(child=page, hscrollbar_policy=Gtk.PolicyType.NEVER)
            self.stack.add_named(scroller, name)
            tab = Gtk.ToggleButton(label=title)
            if self.tabs:
                tab.set_group(self.tabs['general'])
            self.tabs[name] = tab
            tab.connect('toggled', lambda b, key=name: self._show(key) if b.get_active() else None)
            tabs.append(tab)
        header.set_title_widget(tabs)
        self.set_child(self.stack)
        self._refresh_pets()
        self._mode(self.settings['petMode'], save=False)
        self.tabs['animations' if self.settings['petMode'] == 'sprite' else 'general'].set_active(True)
        self.connect('close-request', self._close)

    def _show(self, name):
        self.stack.set_visible_child_name(name)
        if name == 'appearance':
            self._appearance_preview()
        elif name == 'animations':
            self._render_animation()

    def _close(self, *_):
        if self.save_timer or self.saved.get_text() == 'Could not save':
            self._flush()
        if self.saved.get_text() == 'Could not save':
            return True
        self.pet.settings_window = None
        return False

    def changed(self, key=None, value=None, immediate=False):
        if key:
            self.settings = {**self.settings, key: value}
        self.pet.apply_settings(self.settings)
        if self.save_timer:
            GLib.source_remove(self.save_timer)
        self.saved.set_text('Saving…')
        self.save_timer = GLib.timeout_add(0 if immediate else 180, self._flush)
        if key in ('animations', 'face', 'accentColor', 'bodyColor', 'petName'):
            self._appearance_preview()
            self._play_preview()

    def _flush(self):
        if self.save_timer:
            GLib.source_remove(self.save_timer)
            self.save_timer = None
        self.settings = prefs.normalize(self.settings)
        try:
            prefs.save(self.settings)
        except OSError:
            self.saved.set_text('Could not save')
            return False
        self.saved.set_text('Saved')
        self.pet.apply_settings(self.settings)
        return False

    def _page(self, title, hint, action=None):
        page = _box(16)
        line = Gtk.Box(spacing=10)
        intro = _box(4, hexpand=True)
        intro.append(_label(title, 'title'))
        intro.append(_label(hint, 'subtitle', wrap=True))
        line.append(intro)
        if action:
            action.set_valign(Gtk.Align.CENTER)
            line.append(action)
        page.append(line)
        return page

    def _general(self):
        page = self._page('General', 'Adjust how your companion behaves on the desktop.',
                          _button('Reset position', self.pet.reset_position))
        group = _box(css_classes=['panel'])
        page.append(group)
        for key, label, low, high, step, factor, suffix in (
                ('petScale', 'Pet size', 60, 240, 5, 100, '%'),
                ('movementSpeed', 'Movement speed', 150, 1800, 50, 1, ' px/s')):
            scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, low, high, step)
            scale.set_value(self.settings[key] * factor)
            scale.set_size_request(270, -1)
            scale.set_format_value_func(lambda _, v, unit=suffix: f'{round(v)}{unit}')
            scale.set_value_pos(Gtk.PositionType.RIGHT)
            scale.set_draw_value(True)
            scale.connect('value-changed', lambda s, k=key, f=factor: self.changed(k, round(s.get_value()) / f))
            group.append(_row(label, scale))
        for key, label in (('animations', 'Play animations'), ('dance', 'Dance to music'),
                           ('controls', 'Always show controls')):
            if key == 'dance' and 'music' in self.pet.unavailable_buttons:
                continue
            switch = Gtk.Switch(active=self.settings[key])
            switch.connect('notify::active', lambda s, _p, k=key: self.changed(k, s.get_active(), True))
            group.append(_row(label, switch))
        group = _box(css_classes=['panel'])
        page.append(group)
        preferred = self.settings['preferredPlayer']
        players = {player_name(p) for p in self.pet.music.players.values()}
        if preferred:
            players.add(preferred)
        for key, label, options in (
                ('musicBar', 'Music seek bar', [('music', 'Music first'), ('usage', 'Usage first'), ('off', 'Off')]),
                ('preferredPlayer', 'Preferred music player', [('', 'Automatic')] + [(p, p) for p in sorted(players)]),
                ('hoverDelay', 'Hover delay', [(400, 'Short'), (750, 'Medium'), (1200, 'Long')]),
                ('completionMinutes', 'Keep recent tasks for', [(5, '5 minutes'), (10, '10 minutes'), (30, '30 minutes'), (60, '1 hour')]),
                ('harness', 'Default agent', HARNESSES)):
            if key in ('musicBar', 'preferredPlayer') and 'music' in self.pet.unavailable_buttons:
                continue
            group.append(_row(label, _choice(options, self.settings[key], lambda v, k=key: self.changed(k, v, True))))
        flea = Gtk.Box(spacing=8)
        spins = [Gtk.SpinButton.new_with_range(1, 240, 1) for _ in range(2)]
        for spin, value in zip(spins, self.settings['fleaMinutes']):
            spin.set_value(value)
            spin.connect('value-changed', lambda *_: self.changed('fleaMinutes', sorted(round(s.get_value()) for s in spins)))
        for item in (spins[0], _label('to'), spins[1], _label('min')):
            flea.append(item)
        hint = 'Press Win + Y to drop a flea at your cursor.' if self.pet.overlay_mode else None
        group.append(_row('Random flea interval', flea, hint))
        return page

    def _toolbar(self):
        page = self._page('Toolbar', 'Choose buttons and arrange them from left to right.',
                          _button('Restore defaults', lambda: self._set_toolbar(list(prefs.DEFAULTS['toolbar']))))
        self.toolbar_preview = Gtk.Box(halign=Gtk.Align.CENTER, css_classes=['toolbar-preview'])
        page.append(self.toolbar_preview)
        self.toolbar_rows = _box(css_classes=['panel', 'toolbar-rows'])
        page.append(self.toolbar_rows)
        page.append(_label('Keep at least one button enabled. Usage shows only providers with recent limits.',
                           'muted', wrap=True))
        self._render_toolbar()
        if 'downloads' not in self.pet.unavailable_buttons:
            page.append(_label('Download folders', 'section-label'))
            folders = _box(css_classes=['panel'])
            page.append(folders)
            self.download_labels = {}
            for key, title in [('telegram', 'Telegram'), ('torrent', 'Torrent')]:
                actions = Gtk.Box(spacing=6)
                label = _label('', 'muted', max_width_chars=22, ellipsize=3)
                self.download_labels[key] = label
                actions.append(label)
                actions.append(_button('Choose folder', lambda k=key: self._choose_download_folder(k)))
                actions.append(_button('Reset', lambda k=key: self._download_folder(k, '')))
                folders.append(_row(title, actions))
                self._folder_label(key)
            page.append(_label('Choose extra save locations. Reset keeps automatic detection. Turn off Downloads to stop monitoring.',
                               'muted', wrap=True))
        if not self.pet.overlay_mode:
            return page
        title = Gtk.Box(spacing=8)
        title.append(_label('Terminal size', 'section-label', hexpand=True))
        title.append(_button('Reset size', self._reset_terminal_size, 'link-button'))
        page.append(title)
        sizes = _box(css_classes=['panel', 'terminal-size'])
        self.terminal_scales = {}
        for key, label in (('terminalWidth', 'Width'), ('terminalHeight', 'Height')):
            low, high, _ = prefs.TERMINAL_DIMENSIONS[key]
            scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, low, high, 10)
            scale.set_size_request(310, -1)
            scale.set_value(self.settings[key])
            scale.set_format_value_func(lambda _, value: f'{round(value)} px')
            scale.set_value_pos(Gtk.PositionType.RIGHT)
            scale.set_draw_value(True)
            scale.connect('value-changed', lambda s, k=key: self.changed(k, round(s.get_value())))
            sizes.append(_row(label, scale))
            self.terminal_scales[key] = scale
        page.append(sizes)
        page.append(_label('Windows Terminal opens at this size next to the toolbar.' if WINDOWS else
                           'Kitty fits the space above or below the toolbar.', 'muted'))
        return page

    def _folder_label(self, key):
        path = self.settings['downloadFolders'].get(key, 'Automatic')
        self.download_labels[key].set_text(path)
        self.download_labels[key].set_tooltip_text(path)

    def _choose_download_folder(self, key):
        def selected(dialog, result):
            try:
                path = dialog.select_folder_finish(result).get_path()
            except GLib.Error:
                return
            if not path or Path(path).resolve() in (Path.home(), Path('/')) or Path(path).is_symlink():
                Gtk.AlertDialog(message='Choose a dedicated local download folder.').show(self)
                return
            self._download_folder(key, path)

        Gtk.FileDialog(title=f'Choose {key} download folder').select_folder(self, None, selected)

    def _download_folder(self, key, path):
        folders = dict(self.settings['downloadFolders'])
        if path:
            folders[key] = path
        else:
            folders.pop(key, None)
        self.changed('downloadFolders', folders, True)
        self._folder_label(key)

    def _reset_terminal_size(self):
        for key, scale in self.terminal_scales.items():
            scale.set_value(prefs.DEFAULTS[key])

    def _set_toolbar(self, keys):
        # Keep desktop-specific preferences when editing in another mode.
        for index, key in enumerate(self.settings['toolbar']):
            if key in self.pet.unavailable_buttons and key not in keys:
                keys.insert(index, key)
        self.changed('toolbar', keys, True)
        self._render_toolbar()

    def _render_toolbar(self):
        for parent in (self.toolbar_preview, self.toolbar_rows):
            while child := parent.get_first_child():
                parent.remove(child)
        unavailable = self.pet.unavailable_buttons
        enabled = [k for k in self.settings['toolbar'] if k not in unavailable] or ['notes']
        order = enabled + [k for k in prefs.TOOLBAR if k not in enabled and k not in unavailable]
        for index, key in enumerate(order):
            icon, title = prefs.TOOLBAR[key]
            path = str(prefs.ROOT / f'assets/icons/ui/{icon}.svg')
            active = key in enabled
            if active:
                self.toolbar_preview.append(Gtk.Image.new_from_file(path))
            row = Gtk.Box(spacing=12, css_classes=['setting-row'])
            row.append(Gtk.Image.new_from_file(path))
            row.append(_label(title, hexpand=True))
            for direction, arrow, side in ((-1, '↑', 'left'), (1, '↓', 'right')):
                button = _button(arrow, lambda i=index, d=direction: self._move_button(i, d))
                button.set_sensitive(active and 0 <= index + direction < len(enabled))
                button.set_tooltip_text(f'Move {title} {side}')
                row.append(button)
            switch = Gtk.Switch(active=active, valign=Gtk.Align.CENTER)
            switch.update_property([Gtk.AccessibleProperty.LABEL], [title])
            switch.set_sensitive(not active or len(enabled) > 1)
            switch.connect('notify::active', lambda b, _p, k=key: self._set_toolbar(
                enabled + [k] if b.get_active() else [v for v in enabled if v != k]))
            row.append(switch)
            self.toolbar_rows.append(row)

    def _move_button(self, index, direction):
        keys = [k for k in self.settings['toolbar'] if k not in self.pet.unavailable_buttons]
        target = index + direction
        keys[index], keys[target] = keys[target], keys[index]
        self._set_toolbar(keys)

    def _appearance(self):
        self.pet_mode = _choice([('custom', 'Robot'), ('sprite', 'Sprite pet')], self.settings['petMode'], self._mode)
        actions = Gtk.Box(spacing=8)
        actions.append(_button('Add assets', self._pick_assets))
        actions.append(self.pet_mode)
        page = self._page('Appearance', 'Choose a pet or personalize the built-in robot.', actions)
        self.portrait = SpriteView()
        self.portrait_label = _label('', ellipsize=3, max_width_chars=26)
        page.append(_stage(self.portrait, self.portrait_label))
        self.custom_box = _box(css_classes=['panel'])
        name = Gtk.Entry(text=self.settings['petName'], max_length=30, placeholder_text='Orbit')
        name.connect('changed', lambda e: self.changed('petName', e.get_text()))
        self.custom_box.append(_row('Name', name))
        for key, label in (('bodyColor', 'Body color'), ('accentColor', 'Accent color')):
            color = Gtk.ColorDialogButton(dialog=Gtk.ColorDialog(with_alpha=False))
            rgba = color.get_rgba().copy()
            rgba.parse(self.settings[key])
            color.set_rgba(rgba)
            color.connect('notify::rgba', lambda b, _p, k=key: self.changed(k, '#%02x%02x%02x' % tuple(
                round(c * 255) for c in (b.get_rgba().red, b.get_rgba().green, b.get_rgba().blue))))
            self.custom_box.append(_row(label, color))
        self.custom_box.append(_row('Expression', _choice([('friendly', 'Friendly'), ('focused', 'Focused'), ('sleepy', 'Sleepy')],
                                                          self.settings['face'], lambda v: self.changed('face', v, True))))
        page.append(self.custom_box)
        self.sprite_box = _box(css_classes=['panel'])
        pets = Gtk.Box(spacing=8)
        self.pet_list = Gtk.StringList()
        self.pet_choice = Gtk.DropDown(model=self.pet_list, hexpand=True)
        self.pet_choice.connect('notify::selected', self._choose_pet)
        pets.append(self.pet_choice)
        pets.append(_button('+ Add pet', self._add_pet))
        self.delete_button = _button('Delete pet', self._confirm_delete, 'destructive-action')
        pets.append(self.delete_button)
        self.sprite_box.append(_row('Active pet', pets))
        self.pet_name = Gtk.Entry(max_length=60)
        self.pet_name.connect('changed', self._rename_pet)
        self.sprite_box.append(_row('Name', self.pet_name))
        self.offsets = {}
        for key, label in (('offsetX', 'Horizontal offset'), ('offsetY', 'Toolbar gap')):
            scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, -100, 100, 1)
            scale.set_size_request(262, -1)
            scale.set_format_value_func(lambda _, v: f'{round(v)} px')
            scale.set_draw_value(True)
            scale.set_value_pos(Gtk.PositionType.RIGHT)
            scale.connect('value-changed', lambda s, k=key: self._pet_field(k, round(s.get_value())))
            self.offsets[key] = scale
            self.sprite_box.append(_row(label, scale))
        self.restore_button = _button('Restore built-in pets', self._restore_presets)
        self.restore_button.set_halign(Gtk.Align.END)
        self.sprite_box.append(self.restore_button)
        page.append(self.sprite_box)
        return page

    def _appearance_preview(self):
        pet = self._selected_pet() or {}
        if self.settings['petMode'] == 'sprite':
            self.portrait_label.set_text(pet.get('name', 'Add a pet'))
            sheets = pet.get('spriteSheets', {})
            config = sheets.get('idle') or next(iter(sheets.values()), None)
            self.portrait.set_sprite({**config, 'offsetX': pet.get('offsetX', 0)} if config else None, self.settings['animations'])
        else:
            self.portrait_label.set_text(self.settings['petName'] or 'Orbit')
            self.portrait.set_robot({'body': self.settings['bodyColor'], 'accent': self.settings['accentColor'],
                                     'face': self.settings['face'], 'state': 'idle'}, self.settings['animations'])

    def _animations(self):
        self.pet_link = _button('Choose pet', lambda: self.tabs['appearance'].set_active(True))
        page = self._page('Animations', 'Orbit picks one checked clip per state. Done plays once.', self.pet_link)
        self.robot_note = _label('Choose a sprite pet in Appearance to edit its animations.', 'subtitle', wrap=True)
        page.append(self.robot_note)
        self.editor = Gtk.Box(spacing=18)
        page.append(self.editor)
        states = _box(3, width_request=190, hexpand=False, valign=Gtk.Align.START, css_classes=['panel', 'states'])
        states.append(_label('STATE', 'section-label'))
        self.state_buttons, self.counts = {}, {}
        self.state = 'idle'
        for key, title in ANIMATIONS:
            button = Gtk.ToggleButton(css_classes=['state-button'])
            if self.state_buttons:
                button.set_group(self.state_buttons['idle'])
            line = Gtk.Box(spacing=16)
            line.append(_label(title, hexpand=True))
            self.counts[key] = _label('', 'count')
            line.append(self.counts[key])
            button.set_child(line)
            button.connect('toggled', lambda b, k=key: self._switch_state(k) if b.get_active() else None)
            states.append(button)
            self.state_buttons[key] = button
        self.editor.append(states)
        details = _box(12, hexpand=True)
        self.editor.append(details)
        self.preview, self.caption = SpriteView(), _label('', ellipsize=3, max_width_chars=32)
        details.append(_stage(self.preview, self.caption))
        self.clips_box = _box(css_classes=['panel'])
        details.append(self.clips_box)
        self.clip_rows = _box()
        line = Gtk.Box(spacing=8, css_classes=['clip-title'])
        self.clip_title = _label('', 'section-label', hexpand=True)
        self.select_all = _button('Select all', self._select_all, 'link-button')
        line.append(self.clip_title)
        line.append(self.select_all)
        self.clips_box.append(line)
        self.clips_box.append(self.clip_rows)
        self.speed_footer = Gtk.Box(spacing=8, css_classes=['clip-title', 'speed-footer'])
        self.speed_hint = _label('', 'muted', hexpand=True, wrap=True)
        self.reset_speeds = _button('Reset speeds', self._reset_speeds, 'link-button')
        self.speed_footer.append(self.speed_hint)
        self.speed_footer.append(self.reset_speeds)
        self.clips_box.append(self.speed_footer)
        self.fps = Gtk.SpinButton.new_with_range(1, 60, 1)
        self.fps.connect('value-changed', lambda s: self._sheet_field('fps', int(s.get_value())))
        self.frames = Gtk.SpinButton.new_with_range(1, 256, 1)
        self.frames.connect('value-changed', lambda s: self._sheet_field('frames', int(s.get_value())))
        self.facing = Gtk.DropDown.new_from_strings(['Right', 'Left'])
        self.facing.connect('notify::selected', self._set_facing)
        options = _box(css_classes=['panel'])
        details.append(options)
        options.append(_row('Playback speed (FPS)', self.fps))
        advanced = _box()
        upload = Gtk.Box(spacing=6, css_classes=['setting-row'])
        self.sheet_name = _label('', 'muted', hexpand=True, ellipsize=3, max_width_chars=32)
        upload.append(self.sheet_name)
        upload.append(_button('Upload sheet', self._pick_sheet))
        advanced.append(upload)
        advanced.append(_row('Sheet faces', self.facing))
        advanced.append(_row('Frame count', self.frames))
        self.more = Gtk.Expander(label='Sprite sheet', child=advanced, css_classes=['advanced'])
        options.append(self.more)
        self.error = _label('', 'error', wrap=True, visible=False)
        details.append(self.error)
        self.state_buttons['idle'].set_active(True)
        return page

    def _mode(self, mode, save=True):
        self.custom_box.set_visible(mode != 'sprite')
        self.sprite_box.set_visible(mode == 'sprite')
        self.editor.set_visible(mode == 'sprite')
        self.robot_note.set_visible(mode != 'sprite')
        if save:
            self.changed('petMode', mode, True)
        self._appearance_preview()
        self._render_animation()

    def _selected_pet(self):
        return next((p for p in self.settings['spritePets'] if p['id'] == self.settings['activeSpritePet']), None)

    def _refresh_pets(self):
        self._refreshing = True
        names = [p['name'] for p in self.settings['spritePets']] or ['Add your first pet']
        self.pet_list.splice(0, self.pet_list.get_n_items(), names)
        ids = [p['id'] for p in self.settings['spritePets']]
        if self.settings['activeSpritePet'] in ids:
            self.pet_choice.set_selected(ids.index(self.settings['activeSpritePet']))
        pet = self._selected_pet()
        self.pet_name.set_text(pet['name'] if pet else '')
        self.pet_name.set_sensitive(bool(pet))
        self.delete_button.set_sensitive(bool(pet))
        self.restore_button.set_visible(bool(self.settings['removedPresets']))
        for key, scale in self.offsets.items():
            scale.set_value((pet or {}).get(key) or 0)
            scale.set_sensitive(bool(pet))
        self._refreshing = False
        self.preview_name = None
        self._appearance_preview()
        self._render_animation()

    def _state(self):
        return self.state

    def _switch_state(self, state):
        self.state = state
        self.preview_name = None
        self._render_animation()

    def _config(self):
        return (self._selected_pet() or {}).get('spriteSheets', {}).get(self.state)

    def _render_animation(self):
        pet = self._selected_pet() or {}
        self.pet_link.set_label((pet.get('name', '')[:22] + '  ›') if pet and self.settings['petMode'] == 'sprite' else 'Choose pet')
        config = self._config()
        self._refreshing = True
        self.sheet_name.set_text(config['name'] if config else 'No sheet selected')
        self.sheet_name.set_tooltip_text(self.sheet_name.get_text())
        self.frames.set_value(config['frames'] if config else 1)
        self.fps.set_value(config['fps'] if config else 10)
        self.frames.set_sensitive(bool(config) and not config.get('clips'))
        self.fps.set_sensitive(bool(config))
        self.facing.set_selected(1 if ((config or {}).get('facing') or pet.get('facing')) == 'left' else 0)
        self.more.set_expanded(not config or not config.get('clips'))
        self._refreshing = False
        self.error.set_visible(False)
        while child := self.clip_rows.get_first_child():
            self.clip_rows.remove(child)
        self.checks, self.plays = {}, {}
        clips = (config or {}).get('clips', {})
        running = self.state == 'walking' and bool(clips)
        self.speed_footer.set_visible(running)
        if running:
            names = Gtk.SizeGroup(mode=Gtk.SizeGroupMode.HORIZONTAL)
            self.speed_hint.set_text(f"Travel speed · 1× = {round(self.settings['movementSpeed'])} px/s in General")
            self.reset_speeds.set_sensitive(bool(config.get('speedOverrides')))
        self.clips_box.set_visible(bool(clips))
        if self.preview_name not in clips:
            self.preview_name = next(iter((config or {}).get('enabledClips', clips)), None)
        for name in clips:
            row = Gtk.Box(spacing=10, css_classes=['clip-row'])
            check = Gtk.CheckButton(label=name, hexpand=not running, active=name in config.get('enabledClips', clips))
            check.connect('toggled', self._toggle_clip, name)
            play = Gtk.Button(icon_name='media-playback-start-symbolic', css_classes=['play'])
            play.set_tooltip_text('Preview ' + name)
            play.connect('clicked', lambda _, n=name: self._play_preview(n))
            row.append(check)
            if running:
                names.add_widget(check)
                factor = gait_speed(config, name)
                slider = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, prefs.MIN_GAIT_SPEED, prefs.MAX_GAIT_SPEED, .01)
                slider.set_hexpand(True)
                slider.set_value(factor)
                slider.set_tooltip_text(f'{name} travel speed')
                slider.update_property([Gtk.AccessibleProperty.LABEL], [f'{name} travel speed'])
                readout = _label(self._speed_text(factor), 'speed-value')
                readout.set_xalign(1)
                slider.connect('value-changed', self._change_speed, name, readout)
                row.append(slider)
                row.append(readout)
            row.append(play)
            self.clip_rows.append(row)
            self.checks[name], self.plays[name] = check, play
        self._counts()
        self._play_preview()

    def _speed_text(self, factor):
        speed = int(self.settings['movementSpeed'] * factor + .5)
        return f'{factor:.2f}×  ·  {speed} px/s'

    def _change_speed(self, slider, name, readout):
        config = self._config()
        factor = round(slider.get_value(), 2)
        overrides = config.setdefault('speedOverrides', {})
        if factor == config.get('speedMultipliers', {}).get(name, 1):
            overrides.pop(name, None)
        else:
            overrides[name] = factor
        if not overrides:
            config.pop('speedOverrides')
        readout.set_text(self._speed_text(factor))
        self.reset_speeds.set_sensitive(bool(overrides))
        self.changed()

    def _reset_speeds(self):
        self._config().pop('speedOverrides', None)
        self._render_animation()
        self.changed()

    def _counts(self):
        sheets = (self._selected_pet() or {}).get('spriteSheets', {})
        for key, label in self.counts.items():
            config = sheets.get(key, {})
            clips = config.get('clips', {})
            total = len(clips)
            selected = len(config.get('enabledClips', clips))
            label.set_text(f'{selected}/{total}' if total else ('1' if config else '—'))
        enabled = [name for name, check in self.checks.items() if check.get_active()]
        self.clip_title.set_text(dict(ANIMATIONS)[self.state].upper() + '  ·  ' + str(len(enabled)) + ' ENABLED')
        self.select_all.set_sensitive(len(enabled) < len(self.checks))
        for name, check in self.checks.items():
            last = enabled == [name]
            check.set_sensitive(not last)
            check.set_tooltip_text('Keep one animation selected' if last else None)

    def _toggle_clip(self, check, name):
        config = self._config()
        enabled = [n for n, box in self.checks.items() if box.get_active()]
        if not enabled:
            check.set_active(True)
            return
        if len(enabled) == len(self.checks):
            config.pop('enabledClips', None)
        else:
            config['enabledClips'] = enabled
        self._counts()
        if check.get_active() or self.preview_name == name:
            self._play_preview(name if check.get_active() else enabled[0])
        self.changed()

    def _select_all(self):
        self._config().pop('enabledClips', None)
        self._render_animation()
        self.changed()

    def _play_preview(self, name=None):
        config = self._config()
        if name:
            self.preview_name = name
            self.preview_event += 1
        for key, button in self.plays.items():
            if key == self.preview_name:
                button.add_css_class('playing')
            else:
                button.remove_css_class('playing')
        if config:
            config = {**config, 'offsetX': self._selected_pet().get('offsetX', 0)}
            if self.preview_name:
                config['enabledClips'] = [self.preview_name]
                config['event'] = self.preview_event
        self.caption.set_text(self.preview_name or (config or {}).get('name', 'Upload a sprite sheet'))
        self.preview.set_sprite(config if self.settings['petMode'] == 'sprite' else None, self.settings['animations'],
                                once=self.state == 'done')

    def _choose_pet(self, *_):
        if getattr(self, '_refreshing', False):
            return
        index = self.pet_choice.get_selected()
        if 0 <= index < len(self.settings['spritePets']):
            self.settings['activeSpritePet'] = self.settings['spritePets'][index]['id']
            self._refresh_pets()
            self.changed(immediate=True)

    def _add_pet(self, *_):
        pet = {'id': str(uuid.uuid4()), 'name': 'My pet %d' % (len(self.settings['spritePets']) + 1), 'facing': 'right',
               'offsetX': 0, 'offsetY': 0, 'spriteSheets': {}}
        self.settings['spritePets'].append(pet)
        self.settings['activeSpritePet'] = pet['id']
        self._refresh_pets()
        self.changed(immediate=True)
        self.pet_name.grab_focus()

    def _confirm_delete(self):
        pet = self._selected_pet()
        if not pet:
            return
        dialog = Gtk.AlertDialog(message=f"Delete “{pet['name']}”?",
                                 detail='This removes the pet and its settings. Image files will be kept.',
                                 buttons=['Cancel', 'Delete pet'], cancel_button=0, default_button=0)
        dialog.choose(self, None, self._delete_response, pet['id'])

    def _delete_response(self, dialog, result, pet_id):
        try:
            if dialog.choose_finish(result) != 1:
                return
        except GLib.Error:
            return
        prefs.delete_pet(self.settings, pet_id)
        self._refresh_pets()
        if not self.settings['spritePets']:
            self.pet_mode.set_selected(0)
        else:
            self.changed(immediate=True)

    def _restore_presets(self):
        removed = self.settings['removedPresets']
        restored = [p for p in prefs.bundled_pets() if p['id'] in removed]
        self.settings['spritePets'].extend(restored)
        self.settings = prefs.normalize(self.settings)
        self._refresh_pets()
        self.changed(immediate=True)

    def _rename_pet(self, entry):
        pet = self._selected_pet()
        if pet and not getattr(self, '_refreshing', False):
            pet['name'] = entry.get_text().strip() or 'My pet'
            self._refreshing = True
            self.pet_list.splice(self.pet_choice.get_selected(), 1, [pet['name']])
            self.portrait_label.set_text(pet["name"])
            self._refreshing = False
            self.changed()

    def _pet_field(self, key, value):
        pet = self._selected_pet()
        if pet and not getattr(self, '_refreshing', False):
            pet[key] = value
            self._appearance_preview()
            self._play_preview()
            self.changed()

    def _sheet_field(self, key, value):
        pet = self._selected_pet()
        config = (pet or {}).get('spriteSheets', {}).get(self._state())
        if config and not getattr(self, '_refreshing', False):
            config[key] = value
            if key == 'frames':
                config['columns'] = value
            self._play_preview()
            self.changed()

    def _set_facing(self, dropdown, _param):
        if getattr(self, '_refreshing', False):
            return
        pet = self._selected_pet()
        if not pet:
            return
        facing = 'left' if dropdown.get_selected() else 'right'
        config = pet['spriteSheets'].get(self._state())
        if config:
            config['facing'] = facing
        else:
            pet['facing'] = facing
        self.changed(immediate=True)

    def _pick_assets(self):
        images = Gtk.FileFilter(name='Images or one ZIP archive')
        for suffix in (*assets.IMAGES, 'zip'):
            images.add_suffix(suffix)
        filters = Gio.ListStore.new(Gtk.FileFilter)
        filters.append(images)
        dialog = Gtk.FileDialog(title='Choose a sprite sheet, animation frames or a ZIP', filters=filters)
        dialog.open_multiple(self, None, self._assets_chosen)

    def _assets_chosen(self, dialog, result):
        try:
            files = dialog.open_multiple_finish(result)
        except GLib.Error:
            return
        paths = [file.get_path() for file in files]
        if not all(paths):
            Gtk.AlertDialog(message='Choose files stored on this computer.').show(self)
            return
        AssetWindow(self, [Path(path) for path in paths]).present()

    def _apply_asset(self, pet, name, state, sheet):
        if pet is None:
            pet = {'id': str(uuid.uuid4()), 'name': name, 'facing': sheet['facing'], 'spriteSheets': {}}
            self.settings['spritePets'].append(pet)
        else:
            # A pending settings save may have normalized the list during the preview.
            pet = next(p for p in self.settings['spritePets'] if p['id'] == pet['id'])
        pet['spriteSheets'][state] = sheet
        self.settings['activeSpritePet'] = pet['id']
        self.pet_mode.set_selected(1)
        self.state_buttons[state].set_active(True)
        self._refresh_pets()
        self.changed(immediate=True)

    def _pick_sheet(self, *_):
        if not self._selected_pet():
            self._add_pet()
        images = Gtk.FileFilter(name='Images')
        for suffix in ('png', 'webp', 'jpg', 'jpeg'):
            images.add_suffix(suffix)
        filters = Gio.ListStore.new(Gtk.FileFilter)
        filters.append(images)
        dialog = Gtk.FileDialog(title='Choose a sprite sheet', filters=filters)
        pet_id, state = self.settings['activeSpritePet'], self._state()
        dialog.open(self, None, lambda d, result: self._sheet_chosen(d, result, pet_id, state))

    def _sheet_chosen(self, dialog, result, pet_id, state):
        try:
            source = Path(dialog.open_finish(result).get_path())
        except GLib.Error:
            return
        self.error.set_label('')
        try:
            if source.stat().st_size > 20 * 1024 * 1024:
                raise ValueError('Choose an image smaller than 20 MB')
            if GdkPixbuf.Pixbuf.get_file_info(str(source))[0] is None:
                raise ValueError('Could not read this image')
            folder = STATE_DIR / 'sprites'
            folder.mkdir(parents=True, exist_ok=True)
            destination = folder / (str(uuid.uuid4()) + source.suffix)
            shutil.copyfile(source, destination)
        except (OSError, ValueError) as error:
            self.error.set_visible(True)
            self.error.set_label(str(error) or 'Could not read image')
            return
        pet = next((p for p in self.settings['spritePets'] if p['id'] == pet_id), None)
        if not pet:
            return
        old = pet['spriteSheets'].get(state) or {}
        pet['spriteSheets'][state] = {'sheet': destination.as_uri(), 'name': source.name, 'frames': 1, 'columns': 1,
                                      'fps': old.get('fps', 10), 'facing': old.get('facing') or pet.get('facing') or 'right'}
        self._render_animation()
        self.changed(immediate=True)


class AssetWindow(Gtk.Window):
    """Preview an import without touching the active pet until the user applies it."""

    _decoder = ThreadPoolExecutor(max_workers=1, thread_name_prefix='asset-import')

    def __init__(self, parent, paths):
        super().__init__(title='Add assets', transient_for=parent, modal=True, destroy_with_parent=True,
                         default_width=500, default_height=620, css_classes=['orbit-settings'])
        self.owner, self.paths = parent, paths
        self.pets = parent.settings['spritePets']
        self.image = None
        self.pending = None
        self.last_frame = None
        page = _box(10, css_classes=['page'])
        self.set_child(Gtk.ScrolledWindow(child=page, hscrollbar_policy=Gtk.PolicyType.NEVER))
        self.picture = Gtk.Picture(height_request=142, can_shrink=True, css_classes=['stage'])
        self.picture.add_tick_callback(self._tick)
        page.append(self.picture)
        self.status = _label('Reading assets…', 'muted', wrap=True, max_width_chars=54)
        page.append(self.status)
        self.folder = Gtk.DropDown(enable_search=True)
        self.folder_row = _row('Animation folder', self.folder)
        self.folder_row.set_visible(False)
        page.append(self.folder_row)
        self.target = Gtk.DropDown.new_from_strings(['New pet'] + [p['name'] for p in self.pets])
        page.append(_row('Add to', self.target))
        self.name = Gtk.Entry(max_length=60, text=paths[0].stem[:60])
        self.name_row = _row('Pet name', self.name)
        page.append(self.name_row)
        self.state = Gtk.DropDown.new_from_strings([name for _, name in ANIMATIONS])
        self.state_row = _row('Animation', self.state)
        page.append(self.state_row)
        self.count = Gtk.SpinButton.new_with_range(1, 256, 1)
        self.columns = Gtk.SpinButton.new_with_range(1, 256, 1)
        self.fps = Gtk.SpinButton.new_with_range(1, 60, 1)
        self.fps.set_value(10)
        self.facing = Gtk.DropDown.new_from_strings(['Right', 'Left'])
        grid = Gtk.Box(spacing=12, homogeneous=True)
        for label, widget in [('Frames', self.count), ('Columns', self.columns), ('FPS', self.fps), ('Faces', self.facing)]:
            box = _box(4)
            box.append(_label(label, 'muted'))
            widget.update_property([Gtk.AccessibleProperty.LABEL], [label])
            box.append(widget)
            grid.append(box)
        page.append(grid)
        self.error = _label('', 'error', wrap=True, max_width_chars=50)
        page.append(self.error)
        buttons = Gtk.Box(spacing=8, halign=Gtk.Align.END)
        buttons.append(_button('Cancel', self.close))
        self.apply = _button('Create pet', self._save)
        buttons.append(self.apply)
        page.append(buttons)
        self.target.connect('notify::selected', self._target_changed)
        self.state.connect('notify::selected', self._validate)
        self.name.connect('changed', self._validate)
        self.count.connect('value-changed', self._count_changed)
        self.columns.connect('value-changed', self._validate)
        self._target_changed()
        self._read(lambda: assets.groups(paths), self._show_groups)

    def _read(self, job, done):
        # A large sequence may take several seconds to decode. Ignore stale results.
        if self.pending:
            self.pending.cancel()
        self.image = self.last_frame = None
        self.picture.set_paintable(None)
        self.status.set_text('Reading assets…')
        self._validate()

        def finish(future):
            if self.pending is future and self.get_visible():
                self.pending = None
                try:
                    value = future.result()
                except Exception as exc:
                    self.status.set_text('Unable to import assets')
                    self.error.set_text(str(exc) or 'Cannot read these files.')
                else:
                    done(value)
            return False

        self.pending = self._decoder.submit(job)
        self.pending.add_done_callback(lambda future: GLib.idle_add(finish, future))

    def _show_groups(self, groups):
        self.groups = groups
        names = list(groups)
        self.folder.set_model(Gtk.StringList.new(names))
        default = next((i for i, key in enumerate(names) if Path(key).name in ('idle', 'idle_still')), 0)
        self.folder.set_selected(default)
        self.folder_row.set_visible(len(names) > 1)
        self.folder.connect('notify::selected', self._load_group)
        self._load_group()

    def _load_group(self, *_):
        key = self.folder.get_selected_item().get_string()
        frames = self.groups[key]
        self.clip_name = (Path(frames[0]).stem if len(frames) == 1 or key in ('.', 'Selected images')
                          else Path(key).name)[:48]
        self._read(lambda: assets.load_sheet(self.paths, frames),
                   lambda result: self._loaded(*result, len(frames)))

    def _loaded(self, image, columns, count):
        self.count.set_value(count)
        self.columns.set_value(columns)
        self.count.set_sensitive(count == 1)
        self.columns.set_sensitive(count == 1)
        self.image = image
        size = f'{image.get_width()} × {image.get_height()} px'
        self.status.set_text(f'{self.clip_name}  ·  {size}' + ('  ·  Set frames and columns for a sheet.' if count == 1 else ''))
        self._validate()

    def _count_changed(self, *_):
        self.columns.set_value(self.count.get_value())
        self._validate()

    def _target_changed(self, *_):
        index = self.target.get_selected()
        self.pet = self.pets[index - 1] if index else None
        self.name_row.set_visible(not index)
        self.state_row.set_visible(bool(index))
        self.state.set_selected(prefs.STATES.index(self.owner.state) if index else 0)
        if self.pet:
            self.facing.set_selected(int(self.pet['facing'] == 'left'))
        self._validate()

    def _validate(self, *_):
        state, label = ANIMATIONS[self.state.get_selected()]
        replacing = self.pet and state in self.pet['spriteSheets']
        self.apply.set_label('Create pet' if not self.pet else ('Replace ' if replacing else 'Add ') + label)
        count, cols = self.count.get_value_as_int(), self.columns.get_value_as_int()
        message = ''
        if not self.pet and len(self.pets) >= 64:
            message = 'The pet list is full. Choose an existing pet or delete one first.'
        elif not self.pet and not self.name.get_text().strip():
            message = 'Enter a pet name.'
        elif self.image and (cols > count or self.image.get_width() % cols
                             or self.image.get_height() % math.ceil(count / cols)):
            message = 'The frame grid must divide the sheet evenly.'
        self.error.set_text(message)
        self.apply.set_sensitive(self.image is not None and not message)
        self.last_frame = None
        if message:
            self.picture.set_paintable(None)

    def _tick(self, widget, clock):
        if self.apply.get_sensitive():
            count, cols = self.count.get_value_as_int(), self.columns.get_value_as_int()
            index = clock.get_frame_time() * self.fps.get_value_as_int() // 1_000_000 % count
            if index != self.last_frame:
                self.last_frame = index
                w, h = self.image.get_width() // cols, self.image.get_height() // math.ceil(count / cols)
                frame = self.image.new_subpixbuf(index % cols * w, index // cols * h, w, h)
                widget.set_paintable(Gdk.Texture.new_for_pixbuf(frame))
        return True

    def _save(self):
        try:
            sheet = assets.save_sheet(self.image, self.clip_name, self.count.get_value_as_int(),
                                      self.columns.get_value_as_int(), self.fps.get_value_as_int(),
                                      'left' if self.facing.get_selected() else 'right')
        except (OSError, GLib.Error) as exc:
            self.error.set_text(str(exc))
            return
        state = ANIMATIONS[self.state.get_selected()][0]
        self.owner._apply_asset(self.pet, self.name.get_text().strip(), state, sheet)
        self.close()
