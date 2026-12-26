"""Unit tests for the GTK build's non-UI modules."""
import json
import os
import pathlib
import runpy
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / 'src'))
os.environ['XDG_STATE_HOME'] = tempfile.mkdtemp()

from orbit import settings, sprite  # noqa: E402
from orbit.desktop_ipc import desktop_url  # noqa: E402
from orbit.inbox import preview as inbox_preview  # noqa: E402
from orbit.music import progress  # noqa: E402
from orbit.note_markdown import preview  # noqa: E402
from orbit.note_store import new_note, read_book  # noqa: E402
from orbit.notifications import NotificationFeed, task_key  # noqa: E402
from orbit.sprite import ClipPlayer, DragDirection, _frames, pet_state, travel_duration  # noqa: E402
from orbit.store import Store, codex_event  # noqa: E402
from orbit.usage import available_usage, normalize_agy, normalize_claude, normalize_codex, recent_usage  # noqa: E402

NOW = 1_800_000_000_000
# The Kitty dock needs fcntl and Wayland; Windows opens Windows Terminal instead.
KITTY = sys.platform != 'win32'
if KITTY:
    from orbit import terminal
    from orbit.terminal import PANEL, _updates, dock_geometry, kitty_command


class FleaTest(unittest.TestCase):
    def test_empty_state_uses_bundled_flea(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(sprite, 'STATE_DIR', pathlib.Path(tmp)):
            marker = sprite.load_flea()
            self.assertIsNotNone(marker)
            self.assertIsNotNone(marker.get_iter(None).get_pixbuf())

    def test_personal_flea_then_bundled_png_if_webp_fails(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(sprite, 'STATE_DIR', pathlib.Path(tmp)):
            folder = sprite.STATE_DIR / 'sprites/flea'
            folder.mkdir(parents=True)
            custom = folder / 'Flea.png'
            custom.write_bytes((sprite.ROOT / 'assets/icons/tray.png').read_bytes())
            with mock.patch.object(sprite.GdkPixbuf.PixbufAnimation, 'new_from_file') as decode:
                self.assertIs(sprite.load_flea(), decode.return_value)
                decode.assert_called_once_with(str(custom))
                custom.unlink()
                decode.reset_mock()
                decode.side_effect = [sprite.GLib.Error('WebP unavailable'), mock.sentinel.png]
                self.assertIs(sprite.load_flea(), mock.sentinel.png)
                self.assertEqual([pathlib.Path(c.args[0]).name for c in decode.call_args_list],
                                 ['flea-animated.webp', 'Flea.png'])


class NotesTest(unittest.TestCase):
    def test_render_only_managed_images_including_after_a_checklist(self):
        name = 'images/' + 'f' * 24 + '.png'
        runs = preview(f'- [ ] Check\n![Screenshot]({name})\n\n![local](../{name})')
        item = runs[0][0]
        self.assertIn(({'src': name, 'alt': 'Screenshot'}, ['image']), item['runs'])
        self.assertIn(('local', ['italic']), runs)

    def test_legacy_notebook_import_and_independent_titles(self):
        with tempfile.TemporaryDirectory() as tmp:
            file = pathlib.Path(tmp) / 'quick-notes.json'
            old = [' \n  ## Release plan \nBody', '#12 fixed', '  ']
            file.write_text(json.dumps({'version': 1, 'notes': old, 'active': 1}))
            book = read_book(file)
            self.assertEqual(book['active'], 1)
            self.assertEqual([n['title'] for n in book['notes']], ['Release plan', '#12 fixed', 'Untitled note'])
            self.assertEqual([n['text'] for n in book['notes']], old)
            self.assertEqual(new_note(book['notes'])['title'], 'Untitled note 2')

    def test_only_real_task_items_have_source_locations(self):
        source = '🐝\r\n\r\n- [ ] Repeat\r\n  - [X] Repeat\r\n\r\n> 1. [x] Repeat\r\n\r\n- \\[ ] escaped\n\n```\n- [x] example\n```'
        tasks = [value for value, tags in preview(source) if 'task' in tags]
        self.assertEqual([t['line'] for t in tasks], [2, 3, 5])
        self.assertEqual([source.splitlines()[t['line']][t['column']] for t in tasks], [' ', 'X', 'x'])

    def test_markdown_styles_and_literal_code(self):
        runs = preview('# Plan\n\n- [x] **Done**\n- [ ] *Review* `npm test`\n\n> ~~Later~~\n\n```py\n**literal**\n```')
        tasks = [value for value, tags in runs if 'task' in tags]
        self.assertEqual([t['checked'] for t in tasks], [True, False])
        for task in tasks:
            runs.extend(task['runs'])
        for text, style in [('Plan', 'title'), ('Done', 'bold'),
                            ('Review', 'italic'), ('npm test', 'code'), ('Later', 'strike'),
                            ('Later', 'quote'), ('**literal**', 'code')]:
            self.assertTrue(any(t == text and style in tags for t, tags in runs), (text, style))

    def test_preview_shows_links_and_preserves_literal_markup_without_loading_images(self):
        runs = preview('[site](https://example.org) ![alt](https://example.org/image.png) <script>text</script>')
        content = ''.join(text for text, _ in runs)
        self.assertIn('site (https://example.org)', content)
        self.assertIn('alt', content)
        self.assertNotIn('image.png', content)
        self.assertIn('<script>text</script>', content)

    def test_rejects_invalid_notebooks_instead_of_loading_the_backup(self):
        with tempfile.TemporaryDirectory() as tmp:
            file = pathlib.Path(tmp) / 'quick-notes.json'
            file.with_suffix('.txt').write_text('legacy')
            for invalid in ('[]', '{}', '{"version":1,"active":-1,"notes":[]}',
                            '{"version":1,"active":0,"notes":[null]}',
                            '{"version":2,"active":0,"notes":[{"title":"ok","text":5}]}'):
                file.write_text(invalid)
                with self.assertRaises(ValueError):
                    read_book(file)


class StoreTest(unittest.TestCase):
    def test_rejects_invalid_and_older_events(self):
        store = Store()
        self.assertFalse(store.update({'provider': 'nope', 'status': 'working', 'session': 'a', 'time': 1}))
        self.assertTrue(store.update({'provider': 'claude', 'status': 'working', 'session': 'a', 'time': 10, 'workspace': '/x/proj'}))
        self.assertFalse(store.update({'provider': 'claude', 'status': 'done', 'session': 'a', 'time': 5}))
        self.assertEqual(store.sessions['claude:a']['title'], 'proj')

    def test_snapshot_marks_stale_and_sorts(self):
        store = Store()
        store.update({'provider': 'claude', 'status': 'working', 'session': 'old', 'time': NOW - 1_000_000})
        store.update({'provider': 'claude', 'status': 'waiting', 'session': 'new', 'time': NOW})
        sessions = store.snapshot(NOW)['sessions']
        self.assertEqual([s['status'] for s in sessions], ['waiting', 'unknown'])

    def test_codex_event(self):
        meta = {'id': 's1', 'cwd': '/w', 'originator': 'codex_cli'}
        event = codex_event({'type': 'event_msg', 'timestamp': '2027-01-01T00:00:00Z', 'payload': {'type': 'user_message', 'message': ' fix  bug '}}, meta, 0)
        self.assertEqual((event['provider'], event['status'], event['title']), ('codex-cli', 'working', 'fix bug'))
        self.assertIn('taskStartedAt', event)
        self.assertIsNone(codex_event({'type': 'event_msg', 'payload': {'type': 'task_started'}}, {**meta, 'parent_thread_id': 'p'}, 0))
        self.assertIsNone(codex_event({'type': 'event_msg', 'payload': {'type': 'task_started'}}, {**meta, 'source': {'subagent': True}}, 0))


class NotificationTest(unittest.TestCase):
    def session(self, **extra):
        return {'provider': 'claude', 'session': 's', 'status': 'working', 'time': NOW, 'title': 'Task', **extra}

    def test_completed_tasks_expire(self):
        feed = NotificationFeed()
        self.assertEqual(len(feed.update([self.session(status='done')], 10, NOW)), 1)
        self.assertEqual(feed.update([self.session(status='done')], 10, NOW + 11 * 60000), [])

    def test_dismiss_until_new_run(self):
        feed = NotificationFeed()
        feed.dismiss(self.session(), NOW)
        self.assertEqual(feed.update([self.session()], 10, NOW), [])
        self.assertEqual(len(feed.update([self.session(time=NOW + 1000, title='Another')], 10, NOW + 1000)), 1)

    def test_codex_providers_share_key(self):
        self.assertEqual(task_key({'provider': 'codex-cli', 'session': 'x'}), task_key({'provider': 'codex-desktop', 'session': 'x'}))


class UsageTest(unittest.TestCase):
    def test_cached_limits_survive_failure_until_reset_or_thirty_minutes(self):
        session = {'label': 'Session', 'remaining': 48, 'reset': NOW + 60000}
        weekly = {'label': 'Weekly', 'remaining': 0}
        usage = {'codex': {'time': NOW, 'windows': [session, weekly]}}
        status = {'codex': 'failed'}
        self.assertEqual(available_usage(usage, status, NOW), {'codex': [session, weekly]})
        self.assertEqual(recent_usage(usage, NOW + 60000), {'codex': {'time': NOW, 'windows': [weekly]}})
        self.assertEqual(available_usage(usage, status, NOW + 1800000), {})
        self.assertEqual(recent_usage(usage, NOW - 1), {})
        self.assertEqual(recent_usage({'codex': {'windows': [weekly]}}, NOW), {})

    def test_only_current_reported_limits_are_visible(self):
        zero = {'label': 'Session', 'remaining': 0, 'reset': NOW + 1000}
        full = {'label': 'Weekly', 'remaining': 100}
        usage = {'codex': {'windows': [zero, full, None, {'remaining': 42}, {'label': 'Missing'},
                                      {'label': 'Expired', 'remaining': 65, 'reset': NOW},
                                      {'label': 'Bad', 'remaining': False}]},
                 'claude': {'windows': [full]}, 'antigravity': {'windows': []}}
        statuses = {'codex': 'refreshing', 'claude': 'failed'}
        self.assertEqual(available_usage(usage, statuses, NOW), {'codex': [zero, full]})
        self.assertEqual(available_usage(usage, statuses, NOW + 1000), {'codex': [full]})
        self.assertEqual(available_usage({'codex': {'windows': None}}, {}, NOW), {})

    def test_normalizers(self):
        self.assertEqual(normalize_codex({'primary': {'used_percent': 30, 'resets_at': 10}}, 1)['windows'][0]['remaining'], 70)
        self.assertEqual(normalize_agy({'time': 1, 'quota': {'q': {'remaining_fraction': .25}}})['windows'][0]['remaining'], 25)
        self.assertIsNone(normalize_agy({'time': 1, 'quota': {'q': {'remaining_fraction': 2}}}))
        claude = normalize_claude({'five_hour': {'utilization': 12.4, 'resets_at': '2027-01-01T00:00:00Z'}}, 1)
        self.assertEqual(claude['windows'][0], {'label': 'Session', 'remaining': 88, 'reset': 1798761600000})


@unittest.skipUnless(KITTY, 'the Kitty dock is Linux only')
class TerminalFontTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.enterContext(mock.patch.dict(os.environ, XDG_STATE_HOME=tmp.name))
        self.font = pathlib.Path(tmp.name) / 'agent-pet/terminal-font-size'
        self.window = mock.Mock(os_window_id=1)

    def start_dock(self, default=12.5):
        # Kitty executes each watcher as a standalone script once per process.
        cmd = kitty_command('orbit-kitty-test', 'test', {})
        path = next(arg.split(' ', 1)[1] for arg in cmd if arg.startswith('kitty_override=watcher '))
        self.size = default
        api = mock.Mock()
        api.os_window_font_size.side_effect = lambda window_id: self.size
        api.get_options.return_value.font_size = default
        config = mock.Mock()
        config.atomic_save.side_effect = lambda data, path: pathlib.Path(path).write_bytes(data)
        self.boss = mock.Mock()
        self.boss.change_font_size.side_effect = lambda all_windows, op, size: setattr(self, 'size', size)
        with mock.patch.dict(sys.modules, {'kitty.fast_data_types': api, 'kitty.config': config}):
            self.watcher = runpy.run_path(path)
        self.watcher['on_resize'](self.boss, self.window, {})

    def test_zoom_survives_new_shell_and_reset_returns_to_kitty_default(self):
        self.start_dock()
        self.assertFalse(self.font.exists())
        self.size = 14.5
        self.watcher['on_resize'](self.boss, self.window, {})
        self.start_dock()
        self.assertEqual(self.size, 14.5)
        self.size = 12.5
        self.watcher['on_resize'](self.boss, self.window, {})
        self.assertFalse(self.font.exists())
        self.start_dock(default=11)
        self.assertEqual(self.size, 11)

    def test_close_catches_small_zoom_and_unchanged_dock_preserves_another_monitors_choice(self):
        self.start_dock()
        self.size = 12.51
        self.watcher['on_close'](self.boss, self.window, {})
        self.start_dock()
        self.assertEqual(self.size, 12.51)
        self.font.write_text('10')
        self.watcher['on_resize'](self.boss, self.window, {})
        self.watcher['on_close'](self.boss, self.window, {})
        self.assertEqual(self.font.read_text(), '10')

    def test_invalid_zoom_keeps_kitty_default(self):
        self.font.parent.mkdir()
        for invalid in ('', 'broken', 'NaN', 'inf', '-1', '999999'):
            with self.subTest(invalid=invalid):
                self.font.write_text(invalid)
                self.start_dock()
                self.boss.change_font_size.assert_not_called()


@unittest.skipUnless(KITTY, 'the Kitty dock is Linux only')
class TerminalTest(unittest.TestCase):
    def test_late_kitty_socket_retries_latest_drag_position_without_reopening(self):
        monitor = dict(name='test', x=0, y=0, width=1200, height=900, scale=1)
        bar = dict(x=400, y=100, height=40, above=False)
        latest = dict(bar, x=550, terminalWidth=820)
        with (mock.patch.object(terminal, '_updates', return_value=[dict(bar, x=450), latest, None]),
              mock.patch.object(terminal, '_visible', return_value=True),
              mock.patch.object(terminal, '_wait_visible', return_value=True),
              mock.patch.object(pathlib.Path, 'is_socket', side_effect=[False, True]),
              mock.patch.object(terminal, '_resize', return_value=True) as resize,
              mock.patch.object(terminal.subprocess, 'run') as toggle):
            terminal._follow(bar, monitor, pathlib.Path('/run/test'), {})
        resize.assert_called_once_with(pathlib.Path('/run/test/orbit-kitty-test.sock'), dock_geometry(latest, monitor))
        toggle.assert_called_once()  # Hide only when the input stream ends.

    def test_dock_uses_preferred_size_and_clips_height_when_room_is_limited(self):
        monitor = dict(x=0, y=0, width=1200, height=900, scale=1)
        bar = dict(x=600, y=100, height=40, above=False, scale=.8, terminalWidth=800, terminalHeight=450)
        self.assertEqual(dock_geometry(bar, monitor),
                         dict(margin_left=280, margin_top=146, margin_right=280, margin_bottom=394))
        bar.update(y=200, above=True)
        self.assertEqual(dock_geometry(bar, monitor),
                         dict(margin_left=280, margin_top=6, margin_right=280, margin_bottom=706))

    def test_drag_updates_use_latest_complete_position_and_stop_at_eof(self):
        reader, writer = os.pipe()
        with os.fdopen(reader, 'rb') as stream:
            with os.fdopen(writer, 'wb') as pipe:
                pipe.write(b'{"x":100}\n{"x":200}\n{"x":3')
            self.assertEqual(list(_updates(stream)), [{'x': 200}])

    def test_kitty_socket_only_grants_resize_access(self):
        cmd = kitty_command('orbit-kitty-test', 'test', {}, pathlib.Path('/tmp/example.sock'))
        self.assertEqual(cmd[cmd.index('--listen-on') + 1], 'unix:/tmp/example.sock')
        self.assertIn('kitty_override=allow_remote_control password', cmd)
        self.assertIn('kitty_override=remote_control_password "" resize-os-window', cmd)

    def test_terminal_theme_is_scoped_to_the_orbit_instance(self):
        cmd = kitty_command('orbit-kitty-test', 'test', {'margin_top': 42})
        self.assertEqual(cmd[cmd.index('--instance-group') + 1], 'orbit-kitty-test')
        self.assertIn('margin_top=42', cmd)
        self.assertIn('kitty_override=background #242022', cmd)
        self.assertIn('kitty_override=background_image ' + str(PANEL), cmd)
        self.assertIn('kitty_override=background_image_layout scaled', cmd)
        self.assertIn('background_opacity=0', cmd)
        self.assertTrue(PANEL.is_file())

    def test_dock_uses_scaled_logical_coordinates_and_respects_reserved_space(self):
        monitor = dict(x=1600, y=0, width=1920, height=1200, scale=1.2, reserved=[0, 38, 0, 0])
        bar = dict(x=2400, y=145, height=40, above=False)
        self.assertEqual(dock_geometry(bar, monitor),
                         dict(margin_left=480, margin_top=155, margin_right=480, margin_bottom=457))
        bar.update(x=1610, y=753, above=True)
        self.assertEqual(dock_geometry(bar, monitor),
                         dict(margin_left=8, margin_top=357, margin_right=952, margin_bottom=255))

    def test_dock_fits_small_rotated_output(self):
        monitor = dict(x=0, y=0, width=800, height=600, scale=1, transform=1)
        bar = dict(x=580, y=200, height=40, above=True)
        self.assertEqual(dock_geometry(bar, monitor),
                         dict(margin_left=8, margin_top=8, margin_right=8, margin_bottom=608))


class SettingsTest(unittest.TestCase):
    def test_panel_pin_and_terminal_size_persist_and_use_safe_bounds(self):
        settings.save({'pinPanels': True, 'terminalWidth': 820, 'terminalHeight': 430})
        saved = settings.load()
        self.assertTrue(saved['pinPanels'])
        self.assertEqual((saved['terminalWidth'], saved['terminalHeight']), (820, 430))
        clamped = settings.normalize({'terminalWidth': 12, 'terminalHeight': 5000})
        self.assertEqual((clamped['terminalWidth'], clamped['terminalHeight']), (320, 1000))
        bad = settings.normalize({'pinPanels': 'yes', 'terminalWidth': True, 'terminalHeight': float('nan')})
        self.assertFalse(bad['pinPanels'])
        self.assertEqual((bad['terminalWidth'], bad['terminalHeight']), (640, 350))

    def test_inbox_migration_and_opt_out(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(settings, 'SETTINGS_FILE', pathlib.Path(folder) / 'settings.json'):
            order = ['terminal', 'music', 'notes']
            settings.SETTINGS_FILE.write_text(json.dumps({'toolbar': order}))
            saved = settings.load()
            self.assertEqual(saved['toolbar'], ['terminal', 'music', 'inbox', 'downloads', 'notes'])
            saved['toolbar'] = order
            settings.save(saved)
            self.assertEqual(settings.load()['toolbar'], order)

    def test_inbox_source_detection(self):
        self.assertIsNone(inbox_preview('Editor', '', 'Discord', 'mail.google.com'))
        self.assertIsNone(inbox_preview('Firefox', '', 'Other', 'mail.google.com.example.org'))
        self.assertEqual(inbox_preview('App', 'com.discordapp.Discord', 'A', 'Hi &amp; bye'),
                         ('Discord', 'A', 'Hi & bye'))
        self.assertEqual(inbox_preview('Chrome', '', 'A', 'https://mail.google.com/')[0], 'Gmail')

    def test_music_progress(self):
        self.assertEqual(progress(250000, 1000000), .25)
        self.assertEqual(progress(5000000, 4000000), 1)
        self.assertIsNone(progress(100, None))
        self.assertIsNone(progress(None, 5000000))
        self.assertIsNone(progress(-1, 5000000))
        self.assertEqual(settings.normalize({'musicTime': 'off'})['musicBar'], 'music')
        self.assertEqual(settings.normalize({'musicBar': 'bad'})['musicBar'], 'music')
        saved = settings.normalize({'musicBar': 'usage', 'preferredPlayer': 'spotify'})
        self.assertEqual((saved['musicBar'], saved['preferredPlayer']), ('usage', 'spotify'))

    def test_music_upgrades_only_the_old_default_toolbar(self):
        old = ['notes', 'usage', 'terminal', 'cards']
        self.assertIn('music', settings.normalize({'toolbar': old})['toolbar'])
        self.assertEqual(settings.normalize({'toolbar': ['music']})['toolbar'], ['music'])
        saved = settings.normalize({'toolbar': old, 'dance': False})
        self.assertEqual(saved['toolbar'], old)
        self.assertFalse(settings.normalize(saved)['dance'])

    def test_toolbar_accepts_usage_alone_and_requires_at_least_one_button(self):
        self.assertEqual(settings.normalize({'toolbar': ['usage']})['toolbar'], ['usage'])
        for buttons in (None, [], 'chat', ['other', 1, {}]):
            self.assertEqual(settings.normalize({'toolbar': buttons})['toolbar'], settings.DEFAULTS['toolbar'])
        selected = ['chat', 'terminal', 'chat', 'other', 'usage']
        self.assertEqual(settings.normalize({'toolbar': selected})['toolbar'], ['chat', 'terminal', 'usage'])

    def test_normalize_clamps_and_defaults(self):
        value = settings.normalize({'petScale': 9, 'hoverDelay': 3, 'bodyColor': 'red', 'face': 'sleepy',
                                    'spritePets': [{'id': 'a', 'spriteSheets': {'idle': {'sheet': 'file:///x.png', 'frames': 999}}}]})
        self.assertEqual((value['petScale'], value['hoverDelay'], value['bodyColor'], value['face']), (2.4, 750, '#90bbb7', 'sleepy'))
        self.assertEqual(value['spritePets'][0]['spriteSheets']['idle']['frames'], 256)
        self.assertEqual(value['petMode'], 'sprite')

    def test_bundled_pets_use_file_urls(self):
        sheet = settings.bundled_pets()[0]['spriteSheets']['idle']['sheet']
        self.assertTrue(sheet.startswith('file:///'))
        self.assertTrue(pathlib.Path(settings.sheet_path(sheet)).exists())

    def test_installed_copy_rebases_builtin_sheets_and_keeps_uploads(self):
        pets = settings.bundled_pets()
        expected = [pet['spriteSheets']['idle']['sheet'] for pet in pets]
        for pet in pets:
            idle = pet['spriteSheets']['idle']
            idle['sheet'] = 'file:///old%20checkout/assets/' + idle['sheet'].rsplit('/assets/', 1)[1]
            pet['spriteSheets']['working']['sheet'] = 'file:///custom/working.png'
        settings.save({'spritePets': pets})
        sheets = [pet['spriteSheets'] for pet in settings.load()['spritePets']]
        self.assertEqual([pet['idle']['sheet'] for pet in sheets], expected)
        self.assertTrue(all(pet['working']['sheet'] == 'file:///custom/working.png' for pet in sheets))

    def test_hornet_refreshes_old_grids_but_keeps_uploads_and_custom_speed(self):
        pet = next(p for p in settings.bundled_pets() if p['id'] == 'hornet')
        sheets = pet['spriteSheets']
        expected = sheets['idle'].copy()
        sheets['idle'].update(name='Old idle', frames=125, columns=16)
        sheets['walking']['fps'] = 23
        sheets['working'] = {'name': 'My craft', 'sheet': 'file:///custom.png', 'frames': 7}
        del sheets['dragging']
        self.assertNotIn('collect', sheets)
        sheets['collect'] = {'sheet': 'file:///old-collect.png', 'frames': 15}
        settings.save({'spritePets': [pet]})
        loaded = settings.load()['spritePets'][0]['spriteSheets']
        self.assertNotIn('collect', loaded)
        self.assertEqual(set(loaded), set(settings.STATES))
        self.assertEqual(loaded['idle'], {**expected, 'offsetX': 0, 'offsetY': 0})
        self.assertEqual(loaded['walking']['fps'], 23)
        self.assertEqual(loaded['working']['sheet'], 'file:///custom.png')

    def test_new_presets_preserve_the_active_pet_and_customizations(self):
        hornet = next(p for p in settings.bundled_pets() if p['id'] == 'hornet')
        hornet['name'] = 'Shaw'
        settings.save({'spritePets': [hornet], 'activeSpritePet': 'hornet'})
        value = settings.load()
        self.assertEqual(value['activeSpritePet'], 'hornet')
        self.assertEqual(value['spritePets'][0]['name'], 'Shaw')
        settings.save(value)
        self.assertEqual([p['id'] for p in settings.load()['spritePets']].count('knight'), 1)

    def test_delete_preset_persists_and_keeps_custom_pet(self):
        value = settings.normalize({'spritePets': [*settings.bundled_pets(), {'id': 'mine'}],
                                    'activeSpritePet': 'knight'})
        settings.delete_pet(value, 'knight')
        self.assertEqual(value['activeSpritePet'], 'mine')
        settings.save(value)
        loaded = settings.load()
        self.assertNotIn('knight', [pet['id'] for pet in loaded['spritePets']])
        settings.delete_pet(loaded, 'mine')
        self.assertEqual(loaded['removedPresets'], ['knight'])
        self.assertEqual(loaded['activeSpritePet'], loaded['spritePets'][-1]['id'])

    def test_delete_last_pet_keeps_robot_after_reload(self):
        value = settings.normalize({'spritePets': settings.bundled_pets()})
        for pet in list(value['spritePets']):
            settings.delete_pet(value, pet['id'])
        settings.save(value)
        loaded = settings.load()
        self.assertEqual(loaded['spritePets'], [])
        self.assertEqual(loaded['activeSpritePet'], '')
        self.assertEqual(loaded['petMode'], 'custom')
        loaded['spritePets'] = settings.bundled_pets()
        self.assertEqual(settings.normalize(loaded)['removedPresets'], [])

    def test_knight_sheets_and_clip_timing(self):
        pet = next(p for p in settings.bundled_pets() if p['id'] == 'knight')
        self.assertEqual(set(pet['spriteSheets']), set(settings.STATES))
        for state, sheet in pet['spriteSheets'].items():
            with self.subTest(state=state):
                frames, w, h, top, bottom, left, right = _frames(sheet)
                self.assertTrue(0 < top < bottom < h and 0 < left < right < w)
                clips = sheet['clips']
                self.assertGreaterEqual(len(clips), 3)
                self.assertEqual(set().union(*clips.values()), set(range(len(frames))))
                if state == 'done':
                    self.assertEqual({len(seq) / sheet['fps'] for seq in clips.values()}, {1.5})
                if state == 'walking':
                    self.assertEqual(set(clips), set(sheet['speedMultipliers']))

    def test_hornet_frames_fit_and_sequences_cover_the_sheet(self):
        pet = next(p for p in settings.bundled_pets() if p['id'] == 'hornet')
        for state, clip in pet['spriteSheets'].items():
            with self.subTest(state=state):
                frames, w, h, top, bottom, left, right = _frames(clip)
                self.assertEqual((len(frames), w, h), (clip['frames'], 512, 280))
                self.assertTrue(0 < top < bottom < h and 0 < left < right < w)
                sequences = list(clip['clips'].values())
                self.assertGreaterEqual(len(sequences), 3)
                self.assertEqual(set().union(*sequences), set(range(len(frames))))
                if state == 'done':
                    self.assertEqual({len(seq) / clip['fps'] for seq in sequences}, {1.5})
                if state == 'working':
                    self.assertTrue(all('Needolin' in name for name in clip['clips']))
                if state == 'idle':
                    self.assertTrue(all('Needolin' not in name for name in clip['clips']))

    def test_old_default_speeds_migrate_once_and_keep_custom_values(self):
        pet = next(p for p in settings.bundled_pets() if p['id'] == 'hornet')
        pet['id'] = 'copy'
        pet['spriteSheets']['working'].update(fps=10, clips={'Old': [0, 1]}, enabledClips=['Old'])
        pet['spriteSheets']['waiting'].update(fps=17, clips={'Old': [0, 1]})
        settings.save({'spritePets': [pet]})
        value = settings.load()
        sheets = value['spritePets'][0]['spriteSheets']
        self.assertEqual(sheets['working']['fps'], 9)
        self.assertNotIn('enabledClips', sheets['working'])
        self.assertEqual(sheets['waiting']['fps'], 17)
        sheets['working']['fps'] = 10
        settings.save(value)
        self.assertEqual(settings.load()['spritePets'][0]['spriteSheets']['working']['fps'], 10)

    def test_copied_preset_gets_timelines_by_file_url(self):
        pet = next(p for p in settings.bundled_pets() if p['id'] == 'hornet')
        pet['id'] = 'copy'
        clip = pet['spriteSheets']['walking']
        timelines = clip.pop('clips')
        factors = clip.pop('speedMultipliers')
        clip.update(frames=8, columns=8, fps=17)
        settings.save({'spritePets': [pet]})
        loaded = settings.load()['spritePets'][0]['spriteSheets']['walking']
        self.assertEqual(loaded['clips'], timelines)
        self.assertEqual(loaded['fps'], 17)
        self.assertEqual(loaded['speedMultipliers'], factors)

    def test_running_overrides_survive_refresh_and_only_change_one_gait(self):
        pet = next(p for p in settings.bundled_pets() if p['id'] == 'hornet')
        pet['id'] = 'copy'
        sheet = pet['spriteSheets']['walking']
        sheet['speedOverrides'] = {'Sprint': .75, 'Quick run': -1, 'Measured stride': 30, 'removed': 1}
        sheet['enabledClips'] = ['Sprint', 'Quick run']
        settings.save({'spritePets': [pet]})
        value = settings.load()
        loaded = value['spritePets'][0]['spriteSheets']['walking']
        self.assertEqual(loaded['speedOverrides'], {'Sprint': .75})
        self.assertEqual(loaded['enabledClips'], ['Sprint', 'Quick run'])
        self.assertEqual(travel_duration(1050, 700, loaded, 'Sprint'), 2)
        self.assertEqual(travel_duration(1050, 700, loaded, 'Quick run'), 1.875)
        del loaded['speedOverrides']
        settings.save(value)
        reset = settings.load()['spritePets'][0]['spriteSheets']['walking']
        self.assertEqual(travel_duration(1050, 700, reset, 'Sprint'), 1.25)


class MotionTest(unittest.TestCase):
    def test_running_speed_tracks_the_selected_gait(self):
        pet = next(p for p in settings.bundled_pets() if p['id'] == 'hornet')
        sheet = settings.normalize({'spritePets': [pet]})['spritePets'][0]['spriteSheets']['walking']
        player = ClipPlayer()
        for name, seconds in [('Sprint', 1.25), ('Quick run', 1.875), ('Measured stride', 3.75)]:
            player.start({**sheet, 'enabledClips': [name]})
            self.assertEqual(travel_duration(1050, 700, sheet, player.name), seconds)
            self.assertEqual(travel_duration(1050, 350, sheet, player.name), seconds * 2)
        self.assertEqual(travel_duration(1050, 700), 1.5)
        self.assertEqual(travel_duration(1050, 700, sheet, 'Other'), 1.5)

    def test_one_clip_loops_until_reentry(self):
        player = ClipPlayer()
        config = {'sheet': 'idle', 'clips': {'a': [0, 1], 'b': [2, 3], 'c': [4, 5]}, 'enabledClips': ['b', 'c']}
        played = []
        for _ in range(8):
            player.start(config)
            first = player.frame(0)
            self.assertIn(first, (2, 4))
            self.assertEqual([player.frame(i) for i in range(24)], [first, first + 1] * 12)
            player.start(config, keep=True)
            self.assertEqual(player.frame(0), first)
            if played:
                self.assertNotEqual(played[-1], first)
            played.append(first)
        player.start({**config, 'enabledClips': ['a']}, keep=True)
        self.assertEqual(player.frame(0), 0)

    def test_clip_selection_persists_per_sheet(self):
        pet = next(p for p in settings.bundled_pets() if p['id'] == 'hornet')
        idle = pet['spriteSheets']['idle']
        name = next(iter(idle['clips']))
        idle['enabledClips'] = [name, name, 'missing']
        pet['spriteSheets']['working']['enabledClips'] = []
        settings.save({'spritePets': [pet]})
        sheets = settings.load()['spritePets'][0]['spriteSheets']
        self.assertEqual(sheets['idle']['enabledClips'], [name])
        self.assertNotIn('enabledClips', sheets['working'])

    def test_done_bag_survives_switching_sheets(self):
        player = ClipPlayer()
        played = []
        for _ in range(3):
            player.start({'sheet': 'done', 'clips': {'a': [0], 'b': [1], 'c': [2]}})
            played.append(player.frame(0))
            self.assertEqual(player.frame(10, once=True), played[-1])
            player.start({'sheet': 'idle', 'clips': {'rest': [0]}})
        self.assertEqual(sorted(played), [0, 1, 2])

    def test_sheets_redraw_only_when_their_frame_changes(self):
        view = mock.Mock(started=0, once=False, on_finished=None, loaded=([None] * 4,), config={'fps': 8},
                         dancing=False, drawn=None)
        times = [0, .05, .1, .13, .2, .26]
        with mock.patch.object(sprite.time, 'monotonic', side_effect=times):
            for _ in times[:5]:
                self.assertTrue(sprite.SpriteView._advance(view))
            self.assertEqual(view.queue_draw.call_count, 2)  # frames 0 and 1 at 8 fps
            # The dance moves every frame.
            view.dancing = True
            sprite.SpriteView._advance(view)
        self.assertEqual(view.queue_draw.call_count, 3)

    def test_drag_direction_needs_a_confirmed_turn(self):
        direction = DragDirection(0, 1)
        self.assertEqual(direction.update(50, 0), 1)
        self.assertEqual(direction.update(40, .01), 1)
        self.assertEqual(direction.update(20, .2), -1)

    def test_pet_state(self):
        self.assertEqual(pet_state([{'status': 'done', 'time': NOW}, {'status': 'working', 'time': 0}], NOW), 'working')
        self.assertEqual(pet_state([{'status': 'error', 'time': NOW - 60000}], NOW), 'idle')

    def test_desktop_url(self):
        self.assertEqual(desktop_url('0' * 8 + '-0000-0000-0000-' + '0' * 12), 'codex://threads/00000000-0000-0000-0000-000000000000')
        with self.assertRaises(ValueError):
            desktop_url('../x')


if __name__ == '__main__':
    unittest.main()
