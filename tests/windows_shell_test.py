"""Windows application shell (single instance, control channel, tray, hotkey), checked on Linux."""
import contextlib
import ctypes
import importlib.util
import io
import json
import os
import pathlib
import socket
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
if 'orbit.paths' not in sys.modules:
    os.environ['XDG_STATE_HOME'] = tempfile.mkdtemp()  # a standalone run must not touch real state

from gi.repository import GLib  # noqa: E402

from orbit import host, shell_windows as shell  # noqa: E402

try:
    from orbit import app
except (ImportError, ValueError):  # GTK or gtk4-layer-shell typelibs missing
    app = None

TOKEN = 'a' * 32
NOW = 1_800_000_000_000


def immediate(callback, *args):
    callback(*args)


class FakeApi:
    """Records Win32 calls. results maps a function name to a value or to a function of the call's arguments."""

    def __init__(self, **results):
        self.log, self.results = [], results

    def __getattr__(self, name):
        def call(*args):
            self.log.append((name, args))
            result = self.results.get(name, 1)
            return result(*args) if callable(result) else result
        return call

    def names(self):
        return [name for name, _ in self.log]

    def notified(self):
        return [(args[0], args[1]._obj) for name, args in self.log if name == 'Shell_NotifyIconW']


def bare_tray(api, items=(), on_activate=None, on_hotkey=None, on_end_session=None):
    tray = object.__new__(shell.Tray)
    tray.title, tray.items, tray.on_activate, tray.on_hotkey = 'Hornet · your agent companion', list(items), on_activate, on_hotkey
    tray.on_end_session, tray._closed = on_end_session, threading.Event()
    tray.hwnd, tray.icon, tray.hotkey, tray._api = 0x10, 0x20, 'Win+Y', api
    tray._retries, tray._activated, tray._taskbar_created = 0, 0.0, 0xC0DE
    return tray


def cursor_at(x, y):
    def get(ref):
        ref._obj.x, ref._obj.y = x, y
        return 1
    return get


class LayoutTest(unittest.TestCase):
    @unittest.skipUnless(ctypes.sizeof(ctypes.c_void_p) == 8, '64-bit layout')
    def test_notify_icon_data_matches_the_x64_header(self):
        data = shell.notify_icon_data(ctypes.c_uint16)  # WCHAR is 2 bytes on Windows
        self.assertEqual(ctypes.sizeof(data), 976)
        self.assertEqual({name: getattr(data, name).offset for name in ('hIcon', 'szTip', 'uVersion', 'guidItem', 'hBalloonIcon')},
                         {'hIcon': 32, 'szTip': 40, 'uVersion': 816, 'guidItem': 952, 'hBalloonIcon': 968})

    def test_mutex_name_is_the_installer_contract(self):
        self.assertEqual(shell.MUTEX_NAME, 'Local\\foundation.orbit.AgentPet')


class RequestTest(unittest.TestCase):
    def parse(self, value, token=TOKEN, now=NOW):
        return shell.parse_request(json.dumps(value).encode(), token, now)

    def test_toggle_and_fresh_summon(self):
        self.assertEqual(self.parse({'type': 'toggle', 'token': TOKEN}), {'type': 'toggle'})
        self.assertEqual(self.parse({'type': 'summon', 'token': TOKEN, 'x': -1200, 'y': '40.5', 'time': NOW - 4000}),
                         {'type': 'summon', 'x': -1200.0, 'y': 40.5})

    def test_rejects_wrong_or_missing_token(self):
        for token in ('b' * 32, '', None, 7, 'ä' * 32):
            self.assertIsNone(self.parse({'type': 'toggle', 'token': token}), token)
        self.assertIsNone(self.parse({'type': 'toggle'}))

    def test_rejects_stale_or_invalid_summons(self):
        base = {'type': 'summon', 'token': TOKEN, 'x': 1, 'y': 2, 'time': NOW}
        for change in ({'time': NOW - 5001}, {'time': NOW + 5001}, {'time': 'now'}, {'time': float('nan')},
                       {'x': float('inf')}, {'y': float('nan')}, {'x': 'left'}, {'y': None}, {'type': 'quit'}):
            self.assertIsNone(self.parse({**base, **change}), change)
        del base['x']
        self.assertIsNone(self.parse(base))

    def test_rejects_malformed_lines(self):
        for line in (b'', b'not json', b'[1]', b'"toggle"', b'\xff'):
            self.assertIsNone(shell.parse_request(line, TOKEN, NOW), line)


class ControlFileTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = pathlib.Path(self.dir.name) / 'agent-pet/control.json'

    def tearDown(self):
        self.dir.cleanup()

    def test_round_trip_leaves_no_temporary_file(self):
        shell.write_control(self.path, 51234, TOKEN)
        self.assertEqual(json.loads(self.path.read_text()), {'port': 51234, 'token': TOKEN})
        self.assertEqual(shell.read_control(self.path), (51234, TOKEN))
        self.assertEqual([p.name for p in self.path.parent.iterdir()], ['control.json'])

    def test_rename_is_retried_while_a_reader_holds_the_file(self):
        with mock.patch('os.replace', side_effect=[PermissionError(13, 'in use'), None]) as replace, \
                mock.patch.object(shell.time, 'sleep'):
            shell.write_control(self.path, 1, TOKEN)
        self.assertEqual(replace.call_count, 2)

    def test_invalid_files_are_ignored(self):
        self.assertIsNone(shell.read_control(self.path))
        self.path.parent.mkdir(parents=True)
        for text in ('{', '[]', '{"port": 1}', '{"port": "8080", "token": "x"}', '{"port": 0, "token": "x"}',
                     '{"port": 65536, "token": "x"}', '{"port": true, "token": "x"}', '{"port": 80, "token": 1}'):
            self.path.write_text(text)
            self.assertIsNone(shell.read_control(self.path), text)

    def test_removal_only_deletes_this_processes_file(self):
        shell.remove_control(self.path, TOKEN)  # missing file
        shell.write_control(self.path, 1, 'newer instance')
        shell.remove_control(self.path, TOKEN)
        self.assertTrue(self.path.exists())
        shell.remove_control(self.path, 'newer instance')
        self.assertFalse(self.path.exists())

    def test_send_without_a_listener_fails(self):
        with socket.socket() as probe:
            probe.bind(('127.0.0.1', 0))
            port = probe.getsockname()[1]
        shell.write_control(self.path, port, TOKEN)
        self.assertFalse(shell.send({'type': 'toggle'}, self.path))
        self.assertFalse(shell.send({'type': 'toggle'}, self.path.with_name('missing.json')))


class ControlServerTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = pathlib.Path(self.dir.name) / 'control.json'
        self.requests, self.reply = [], True
        self.server = shell.ControlServer(self.handle, self.path)

    def tearDown(self):
        self.server.close()
        self.dir.cleanup()

    def handle(self, request):
        self.requests.append(request)
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply

    def run_client(self, work):
        result = []
        thread = threading.Thread(target=lambda: result.append(work()), daemon=True)
        thread.start()
        context, end = GLib.MainContext.default(), time.monotonic() + 5
        while thread.is_alive() and time.monotonic() < end:
            context.iteration(False)
            time.sleep(.002)
        self.assertFalse(thread.is_alive())
        return result[0]

    def raw(self, line):
        with socket.create_connection(('127.0.0.1', self.server.port), timeout=3) as client:
            client.sendall(line)
            return client.recv(128)

    def test_publishes_a_loopback_port_and_private_token(self):
        port, token = shell.read_control(self.path)
        self.assertEqual(port, self.server.port)
        self.assertEqual(len(token), 32)
        other = shell.ControlServer(self.handle, pathlib.Path(self.dir.name) / 'other.json')
        other.close()
        self.assertNotEqual((other.port, other.token), (port, token))
        self.assertEqual(self.server.service.__class__.__name__, 'SocketService')

    def test_toggle_and_summon_reach_the_handler(self):
        self.assertTrue(self.run_client(lambda: shell.send({'type': 'toggle'}, self.path)))
        message = {'type': 'summon', 'x': 3840, 'y': -20, 'time': time.time() * 1000}
        self.assertTrue(self.run_client(lambda: shell.send(message, self.path)))
        self.assertEqual(self.requests, [{'type': 'toggle'}, {'type': 'summon', 'x': 3840.0, 'y': -20.0}])

    def test_bad_requests_and_failures_answer_with_errors(self):
        self.assertEqual(self.run_client(lambda: self.raw(b'{"type": "toggle", "token": "wrong"}\n')),
                         b'error: invalid request\n')
        self.reply = False
        self.assertEqual(self.run_client(lambda: self.raw(b'{"type": "toggle", "token": "%s"}\n' % self.server.token.encode())),
                         b'error: could not toggle pet\n')
        self.reply = RuntimeError('window gone')
        with mock.patch.object(shell.traceback, 'print_exc'):
            self.assertFalse(self.run_client(lambda: shell.send({'type': 'toggle'}, self.path)))
        self.assertEqual(len(self.requests), 2)

    def test_split_lines_are_joined(self):
        def work():
            with socket.create_connection(('127.0.0.1', self.server.port), timeout=3) as client:
                text = json.dumps({'type': 'toggle', 'token': self.server.token}).encode()
                client.sendall(text[:10])
                time.sleep(.05)
                client.sendall(text[10:] + b'\n')
                return client.recv(128)
        self.assertEqual(self.run_client(work), b'ok\n')

    def test_close_withdraws_the_channel(self):
        self.server.close()
        self.assertFalse(self.path.exists())
        self.assertFalse(shell.send({'type': 'toggle'}, self.path))


class InstanceTest(unittest.TestCase):
    def claim(self, created, sent=True):
        api = FakeApi()
        with mock.patch.object(shell, '_create_mutex', return_value=created), \
                mock.patch.object(shell, '_win32', return_value=api), \
                mock.patch.object(shell, 'send', return_value=sent) as send, \
                contextlib.redirect_stderr(io.StringIO()) as err:
            release = shell.claim_instance()
        return release, api, send, err.getvalue()

    def test_first_instance_holds_the_mutex_until_release(self):
        release, api, send, _ = self.claim((0x44, 0))
        send.assert_not_called()
        self.assertEqual(api.log, [])
        with mock.patch.object(shell, '_win32', return_value=api):
            release()
        self.assertEqual(api.log, [('CloseHandle', (0x44,))])

    def test_second_instance_toggles_and_exits(self):
        release, api, send, err = self.claim((0x44, shell.ERROR_ALREADY_EXISTS))
        self.assertIsNone(release)
        self.assertEqual(api.log, [('CloseHandle', (0x44,))])
        send.assert_called_once_with({'type': 'toggle'})
        self.assertEqual(err, '')

    def test_simultaneous_launch_exits_while_the_first_starts(self):
        release, _, _, err = self.claim((0x44, shell.ERROR_ALREADY_EXISTS), sent=False)
        self.assertIsNone(release)
        self.assertIn('still starting', err)

    def test_mutex_owned_by_another_token_counts_as_running(self):
        release, api, send, _ = self.claim((None, shell.ERROR_ACCESS_DENIED))
        self.assertIsNone(release)
        self.assertEqual(api.log, [])
        send.assert_called_once()

    def test_other_mutex_errors_still_start_orbit(self):
        release, _, send, err = self.claim((None, 1450))
        self.assertIsNone(release())
        send.assert_not_called()
        self.assertIn('error 1450', err)


class TrayLogicTest(unittest.TestCase):
    def test_tray_events(self):
        self.assertEqual(shell.tray_action(shell.NIN_SELECT), 'activate')
        self.assertEqual(shell.tray_action(shell.NIN_KEYSELECT | shell.ICON_ID << 16), 'activate')
        self.assertEqual(shell.tray_action(shell.WM_CONTEXTMENU | shell.ICON_ID << 16), 'menu')
        for event in (0x200, 0x202, 0x406, 0):
            self.assertIsNone(shell.tray_action(event))

    def test_menu_layout_uses_one_based_ids(self):
        rows = shell.menu_layout([('Show', None), None, ('Tom & Jerry', None)])
        self.assertEqual(rows, [(shell.MF_STRING, 1, 'Show'), (shell.MF_SEPARATOR, 0, None), (shell.MF_STRING, 3, 'Tom && Jerry')])

    def test_tooltip_fits_sz_tip_without_splitting_surrogates(self):
        self.assertEqual(shell.tooltip('Hornet · your agent companion'), 'Hornet · your agent companion')
        self.assertEqual(shell.tooltip('x' * 200), 'x' * 127)
        self.assertEqual(shell.tooltip('x' * 126 + '🪳'), 'x' * 126)
        self.assertEqual(len(shell.tooltip('🪳' * 100).encode('utf-16-le')), 126 * 2)

    def test_hotkey_falls_back_to_ctrl_alt_y(self):
        self.assertEqual(shell.first_hotkey(lambda modifiers, key: True), 'Win+Y')
        tried = []
        self.assertEqual(shell.first_hotkey(lambda modifiers, key: tried.append((modifiers, key)) or len(tried) == 2), 'Ctrl+Alt+Y')
        self.assertEqual(tried, [(shell.MOD_WIN | shell.MOD_NOREPEAT, 0x59),
                                 (shell.MOD_CONTROL | shell.MOD_ALT | shell.MOD_NOREPEAT, 0x59)])
        self.assertIsNone(shell.first_hotkey(lambda modifiers, key: False))

    @unittest.skipIf(sys.platform == 'win32', 'Windows has a shell')
    def test_constructor_reports_a_missing_shell(self):
        with self.assertRaises(OSError):
            shell.Tray('Orbit', [], lambda: None)  # Linux has no WinDLL

    @unittest.skipUnless(sys.platform == 'win32', 'needs the Windows shell')
    def test_real_window_starts_and_stops(self):
        # No icon, so Windows records no tray entry for the test interpreter; no hotkey, so Orbit keeps Win+Y.
        with mock.patch.object(shell.Tray, '_show_icon'):
            tray = shell.Tray('Orbit test', [], lambda: None)
            thread = tray._thread
            tray.close()
        self.assertFalse(thread.is_alive())

    def test_window_lets_taskbar_created_through_uipi(self):
        class WindowClass(ctypes.Structure):
            _fields_ = [('style', ctypes.c_uint)]
        api = FakeApi(RegisterWindowMessageW=0xC0DE, CreateWindowExW=0x10, CreateIconFromResourceEx=0x20)
        api.WNDPROC, api.WNDCLASSW = (lambda proc: proc), (lambda **_: WindowClass())
        tray = object.__new__(shell.Tray)
        tray.on_hotkey = None
        with mock.patch.object(shell, '_win32', return_value=api):
            self.assertEqual(tray._create_window(), 0x10)
        self.assertIn(('ChangeWindowMessageFilterEx', (0x10, 0xC0DE, shell.MSGFLT_ALLOW, None)), api.log)

    def test_system_dpi_defaults_to_96(self):
        with mock.patch.object(shell.ctypes, 'WinDLL', side_effect=OSError, create=True):
            self.assertEqual(shell.system_dpi(), 96)


@mock.patch.object(shell.GLib, 'idle_add', immediate)
class WindowProcTest(unittest.TestCase):
    def test_left_click_activates_once_per_selection(self):
        activated = []
        tray = bare_tray(FakeApi(), on_activate=lambda: activated.append(1))
        self.assertEqual(tray._wndproc(0x10, shell.WM_TRAY, 0, shell.NIN_SELECT), 0)
        tray._wndproc(0x10, shell.WM_TRAY, 0, shell.NIN_KEYSELECT)  # Enter reports twice
        self.assertEqual(activated, [1])
        tray._activated -= shell.DOUBLE_FIRE
        tray._wndproc(0x10, shell.WM_TRAY, 0, shell.NIN_SELECT)
        self.assertEqual(activated, [1, 1])

    def test_right_click_menu_runs_the_chosen_item(self):
        chosen = []
        api = FakeApi(CreatePopupMenu=0x77, TrackPopupMenu=3, GetCursorPos=cursor_at(1900, 1060))
        items = [('Show companion', lambda: chosen.append('show')), None, ('Quit Orbit', lambda: chosen.append('quit'))]
        tray = bare_tray(api, items)
        tray._wndproc(0x10, shell.WM_TRAY, 0, shell.WM_CONTEXTMENU)
        self.assertEqual(chosen, ['quit'])
        calls = [(name, args) for name, args in api.log if name != 'GetCursorPos']
        self.assertEqual([name for name, _ in calls], ['CreatePopupMenu', 'AppendMenuW', 'AppendMenuW', 'AppendMenuW',
                                                       'SetForegroundWindow', 'TrackPopupMenu', 'PostMessageW', 'DestroyMenu'])
        self.assertEqual(calls[2][1], (0x77, shell.MF_SEPARATOR, 0, None))
        track = calls[5][1]
        self.assertTrue(track[1] & shell.TPM_RETURNCMD and track[1] & shell.TPM_NONOTIFY)
        self.assertEqual(track[2:6], (1900, 1060, 0, 0x10))
        self.assertEqual(calls[6][1], (0x10, shell.WM_NULL, 0, 0))

    def test_dismissed_menu_runs_nothing(self):
        chosen = []
        tray = bare_tray(FakeApi(TrackPopupMenu=0), [('Show', lambda: chosen.append(1))])
        tray._wndproc(0x10, shell.WM_TRAY, 0, shell.WM_CONTEXTMENU)
        self.assertEqual(chosen, [])

    def test_hotkey_sends_the_cursor_to_gtk(self):
        points = []
        tray = bare_tray(FakeApi(GetCursorPos=cursor_at(-1280, 300)), on_hotkey=lambda x, y: points.append((x, y)))
        self.assertEqual(tray._wndproc(0x10, shell.WM_HOTKEY, shell.HOTKEY_ID, 0), 0)
        self.assertEqual(points, [(-1280, 300)])

    def test_taskbar_created_adds_the_icon_again(self):
        api = FakeApi()
        tray = bare_tray(api)
        tray._wndproc(0x10, 0xC0DE, 0, 0)
        (add, data), (version, data2) = api.notified()
        self.assertEqual((add, version, data2.uVersion), (shell.NIM_ADD, shell.NIM_SETVERSION, shell.NOTIFYICON_VERSION_4))
        self.assertEqual((data.cbSize, data.hWnd, data.uID, data.hIcon), (ctypes.sizeof(shell.NOTIFYICONDATAW), 0x10, 1, 0x20))
        self.assertEqual(data.uFlags, shell.NIF_MESSAGE | shell.NIF_ICON | shell.NIF_TIP | shell.NIF_SHOWTIP)
        self.assertEqual((data.uCallbackMessage, data.szTip), (shell.WM_TRAY, 'Hornet · your agent companion'))
        self.assertIn('KillTimer', api.names())

    def test_existing_icon_is_modified_and_busy_shell_is_retried(self):
        api = FakeApi(Shell_NotifyIconW=lambda message, _data: message != shell.NIM_ADD)
        bare_tray(api)._show_icon(0x10)
        self.assertEqual([m for m, _ in api.notified()], [shell.NIM_ADD, shell.NIM_MODIFY, shell.NIM_SETVERSION])
        api = FakeApi(Shell_NotifyIconW=0)
        tray = bare_tray(api)
        tray._wndproc(0x10, shell.WM_TIMER, shell.RETRY_TIMER, 0)
        self.assertEqual((tray._retries, api.log[-1]), (1, ('SetTimer', (0x10, shell.RETRY_TIMER, 2000, None))))
        tray._retries = 30
        tray._show_icon(0x10)
        self.assertEqual(api.log[-1][0], 'KillTimer')

    def test_set_title_updates_the_tooltip(self):
        api = FakeApi()
        tray = bare_tray(api)
        tray.set_title('Beatrice · your agent companion')
        self.assertEqual(api.log, [('PostMessageW', (0x10, shell.WM_SETTITLE, 0, 0))])
        tray._wndproc(0x10, shell.WM_SETTITLE, 0, 0)
        (message, data), = api.notified()
        self.assertEqual((message, data.szTip), (shell.NIM_MODIFY, 'Beatrice · your agent companion'))

    def test_destroy_removes_icon_and_hotkey(self):
        api = FakeApi()
        bare_tray(api)._wndproc(0x10, shell.WM_DESTROY, 0, 0)
        self.assertEqual(api.names(), ['KillTimer', 'UnregisterHotKey', 'Shell_NotifyIconW', 'PostQuitMessage'])
        self.assertEqual(api.log[1][1], (0x10, shell.HOTKEY_ID))
        self.assertEqual(api.notified()[0][0], shell.NIM_DELETE)

    def test_close_posts_wm_close_once(self):
        api = FakeApi()
        tray = bare_tray(api)
        tray._thread = mock.Mock()
        tray.close()
        tray.close()
        self.assertEqual(api.log, [('PostMessageW', (0x10, shell.WM_CLOSE, 0, 0))])
        tray._thread.join.assert_called_once()
        self.assertTrue(tray._closed.is_set())

    def test_end_session_quits_and_holds_the_reply_until_orbit_saves(self):
        quits, replies = [], []
        tray = bare_tray(FakeApi(), on_end_session=lambda: quits.append(1))
        tray._thread = mock.Mock()
        thread = threading.Thread(target=lambda: replies.append(tray._wndproc(0x10, shell.WM_ENDSESSION, 1, 0)))
        thread.start()
        thread.join(.2)
        self.assertTrue(thread.is_alive())  # Windows could end Orbit once this returns
        self.assertEqual(quits, [1])
        tray.close()  # do_shutdown closes the tray after saving
        thread.join(2)
        self.assertEqual(replies, [0])

    def test_cancelled_end_session_keeps_running(self):
        quits, api = [], FakeApi(DefWindowProcW=0)
        tray = bare_tray(api, on_end_session=lambda: quits.append(1))
        self.assertEqual(tray._wndproc(0x10, shell.WM_ENDSESSION, 0, 0), 0)
        self.assertEqual((quits, api.names()), ([], ['DefWindowProcW']))
        bare_tray(api)._wndproc(0x10, shell.WM_ENDSESSION, 1, 0)  # nothing to save, so no wait
        self.assertEqual(api.names(), ['DefWindowProcW'] * 2)

    def test_other_messages_and_errors_reach_def_window_proc(self):
        api = FakeApi(DefWindowProcW=42)
        tray = bare_tray(api, on_activate=mock.Mock(side_effect=RuntimeError))
        self.assertEqual(tray._wndproc(0x10, 0x0024, 1, 2), 42)
        with mock.patch.object(shell.traceback, 'print_exc') as printed:
            self.assertEqual(tray._wndproc(0x10, shell.WM_TRAY, 0, shell.NIN_SELECT), 0)
        printed.assert_called_once()  # the callback failed on the main loop, not inside the window procedure


@unittest.skipIf(app is None, 'GTK application modules unavailable')
class AppTest(unittest.TestCase):
    def test_ui_scale(self):
        with mock.patch.object(host, 'WINDOWS', False):
            self.assertEqual(app.ui_factor([1, 2]), .5)
            self.assertEqual(app.ui_factor([1, 2], dpi=120), .5)  # DPI is a Windows setting
            self.assertEqual(app.ui_factor([]), 1)
            self.assertEqual(app.ui_factor([2], '1.25'), 1.25)
            self.assertEqual(app.ui_factor([2], overlay=False), 1)  # a regular window keeps GTK's scale
        with mock.patch.object(host, 'WINDOWS', True):
            self.assertEqual(app.ui_factor([1]), 1)
            self.assertEqual(app.ui_factor([1], dpi=120), 1.25)  # 125 %: GTK 4.24 keeps scale 1
            self.assertEqual(app.ui_factor([1], dpi=120, overlay=False), 1.25)  # Windows always has its overlay
            self.assertEqual(app.ui_factor([1.25], dpi=120), 1)  # a GTK that scales by 1.25 itself
            self.assertEqual(app.ui_factor([1], dpi=168), 1.75)
            self.assertEqual(app.ui_factor([2], dpi=144), .75)  # a GTK that rounds 150 % up to 2
            self.assertEqual(app.ui_factor([2], dpi=192), 1)
            self.assertEqual(app.ui_factor([2], '0.8', 120), .8)

    def fake(self, visible=True, shown=-100):
        window = mock.Mock(**{'get_visible.return_value': visible, 'summon_screen_point.return_value': True})
        fake = types.SimpleNamespace(window=window, toggle=mock.Mock(), _shown_at=time.monotonic() + shown)
        fake._summon_screen = lambda x, y: app.OrbitApp._summon_screen(fake, x, y)
        return fake, window

    def test_toggle_request(self):
        fake, _ = self.fake()
        self.assertTrue(app.OrbitApp._control(fake, {'type': 'toggle'}))
        fake.toggle.assert_called_once_with(False)
        fake, _ = self.fake(shown=0)  # launched together with this instance
        app.OrbitApp._control(fake, {'type': 'toggle'})
        fake.toggle.assert_called_once_with(True)
        fake.window = None
        self.assertFalse(app.OrbitApp._control(fake, {'type': 'toggle'}))

    def test_summon_uses_screen_points(self):
        fake, window = self.fake()
        self.assertTrue(app.OrbitApp._control(fake, {'type': 'summon', 'x': -5.0, 'y': 9.0}))
        window.summon_screen_point.assert_called_once_with(-5.0, 9.0)
        fake.window = types.SimpleNamespace()  # PetWindow without the Windows method yet
        self.assertFalse(app.OrbitApp._control(fake, {'type': 'summon', 'x': 1.0, 'y': 2.0}))

    def test_windows_main_claims_the_instance_first(self):
        released = []
        claim = mock.Mock(return_value=lambda: released.append(1))
        with mock.patch.object(host, 'WINDOWS', True), \
                mock.patch.object(app, 'shell_windows', types.SimpleNamespace(claim_instance=claim), create=True), \
                mock.patch.object(app, 'OrbitApp') as orbit:
            orbit.return_value.run.return_value = 3
            self.assertEqual(app.main(), 3)
            self.assertEqual(released, [1])
            orbit.return_value.run.side_effect = RuntimeError
            with self.assertRaises(RuntimeError):
                app.main()
            self.assertEqual(released, [1, 1])
            claim.return_value = None
            orbit.reset_mock()
            self.assertEqual(app.main(), 0)
            orbit.assert_not_called()

    def test_each_build_imports_only_its_own_tray(self):
        code = ('import sys; sys.path.insert(0, sys.argv[1]); import orbit.app; '
                'print("orbit.shell_windows" in sys.modules, "orbit.tray" in sys.modules)')
        with tempfile.TemporaryDirectory() as state:
            result = subprocess.run([sys.executable, '-c', code, str(ROOT / 'src')], capture_output=True, text=True,
                                    env={**os.environ, 'XDG_STATE_HOME': state}, timeout=60)
        self.assertEqual(result.stdout.split(), ['True', 'False'] if sys.platform == 'win32' else ['False', 'True'],
                         result.stderr)


class SummonScriptTest(unittest.TestCase):
    def setUp(self):
        spec = importlib.util.spec_from_file_location('orbit_summon', ROOT / 'scripts/summon.py')
        self.summon = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.summon)
        self.dir = tempfile.TemporaryDirectory()
        self.control = pathlib.Path(self.dir.name) / 'agent-pet/control.json'

    def tearDown(self):
        self.dir.cleanup()

    def run_main(self, *argv):
        with mock.patch.object(sys, 'argv', ['summon.py', *argv]), contextlib.redirect_stderr(io.StringIO()) as err:
            try:
                self.summon.main()
                code = 0
            except SystemExit as exit:
                code = exit.code
        return code, err.getvalue()

    def test_linux_socket_path_is_unchanged(self):
        with mock.patch.dict(os.environ, XDG_RUNTIME_DIR='/run/user/1000'):
            self.assertEqual(self.summon.endpoint(), pathlib.Path('/run/user/1000/orbit-agent-pet-control.sock'))

    def test_empty_xdg_variables_count_as_unset(self):
        with mock.patch.dict(os.environ, XDG_RUNTIME_DIR='', XDG_STATE_HOME=''):
            self.assertEqual(self.summon.endpoint(), pathlib.Path.home() / '.local/state/orbit-agent-pet-control.sock')
            if app:
                self.assertEqual(app.control_path(), self.summon.endpoint())

    def test_windows_reads_control_json_under_state_home(self):
        with mock.patch.dict(os.environ, XDG_STATE_HOME=self.dir.name):
            self.assertEqual(self.summon.control_file(), self.control)

    def test_windows_summon_uses_loopback_with_the_token(self):
        received = []
        with socket.create_server(('127.0.0.1', 0)) as server:
            shell.write_control(self.control, server.getsockname()[1], TOKEN)

            def serve():
                client, _ = server.accept()
                with client:
                    received.append(json.loads(client.makefile('rb').readline()))
                    client.sendall(b'ok\n')
            thread = threading.Thread(target=serve, daemon=True)
            thread.start()
            with mock.patch.object(self.summon, 'WINDOWS', True), \
                    mock.patch.object(self.summon, 'control_file', return_value=self.control):
                self.assertEqual(self.run_main('640', '-20'), (0, ''))
            thread.join(3)
        self.assertEqual({key: received[0][key] for key in ('type', 'x', 'y', 'token')},
                         {'type': 'summon', 'x': 640.0, 'y': -20.0, 'token': TOKEN})
        request = shell.parse_request(json.dumps(received[0]).encode(), TOKEN, time.time() * 1000)
        self.assertEqual(request, {'type': 'summon', 'x': 640.0, 'y': -20.0})

    def test_windows_reports_a_missing_orbit(self):
        with mock.patch.object(self.summon, 'WINDOWS', True), \
                mock.patch.object(self.summon, 'control_file', return_value=self.control):
            code, err = self.run_main('1', '2')
        self.assertEqual(code, 1)
        self.assertIn('Orbit is not running', err)


if __name__ == '__main__':
    unittest.main()
