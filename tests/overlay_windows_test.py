"""The Windows overlay's geometry, click-through and focus rules, checked on Linux with a fake user32."""
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import types
import unittest
from unittest import mock

SRC = pathlib.Path(__file__).resolve().parents[1] / 'src'
sys.path.insert(0, str(SRC))
if 'orbit.paths' not in sys.modules:
    # Not setdefault: an empty XDG_STATE_HOME would leave state in %LOCALAPPDATA%\Orbit.
    os.environ['XDG_STATE_HOME'] = tempfile.mkdtemp()

from orbit import overlay_windows as ow, window  # noqa: E402
from orbit.overlay_windows import (  # noqa: E402
    GWL_EXSTYLE, GWL_STYLE, GWLP_HWNDPARENT, HWND_TOPMOST, LWA_ALPHA, SWP_NOACTIVATE, WS_EX_LAYERED,
    WS_EX_NOACTIVATE, WS_EX_TOPMOST, WS_EX_TRANSPARENT, WS_MINIMIZEBOX, click_through, exstyle, handle, hit, inside,
    monitor_key, placement, same_window, screen_rects, work_area)

HWND, OTHER, OWNER = 0x1A2B, 0x5C, 0x77
# Screen (left, top, right, bottom) of each monitor and its work area, by HMONITOR. The primary
# monitor runs at 200 %, the one on its left at 100 %.
SCREENS = {1: ((0, 0, 3840, 2160), (0, 0, 3840, 2088)), 2: ((-1920, 0, 0, 1080), (-1920, 0, 0, 1040))}


class Monitors:
    def __init__(self, *items):
        self.items = items

    def get_n_items(self):
        return len(self.items)

    def get_item(self, index):
        return self.items[index]


def monitor(x, y, width, height, scale=1, model='DELL U2720Q', connector=None):
    return mock.Mock(**{'get_geometry.return_value': types.SimpleNamespace(x=x, y=y, width=width, height=height),
                        'get_scale.return_value': scale, 'get_model.return_value': model,
                        'get_connector.return_value': connector, 'is_valid.return_value': True})


PRIMARY = monitor(0, 0, 1920, 1080, scale=2, model='LG HDR 4K')
LEFT = monitor(-1920, 0, 1920, 1080)


class Fake:
    """Just enough of user32 for the overlay: two monitors, one GTK window and the cursor."""

    def __init__(self):
        self.cursor, self.held, self.foreground, self.origin = (0, 0), False, OTHER, (0, 0)
        self.screens = dict(SCREENS)
        self.longs = {GWLP_HWNDPARENT: 0, GWL_STYLE: WS_MINIMIZEBOX | 0x10000000, GWL_EXSTYLE: 0}
        u = self.user32 = mock.Mock()
        u.GetWindowLongPtrW.side_effect = lambda hwnd, index: self.longs[index]
        u.SetWindowLongPtrW.side_effect = lambda hwnd, index, value: self.longs.__setitem__(index, value)
        u.GetCursorPos.side_effect = lambda ref: self._point(ref, self.cursor)
        u.ClientToScreen.side_effect = lambda hwnd, ref: self._point(ref, self.origin)
        u.GetAsyncKeyState.side_effect = lambda key: -32768 if self.held and key == 1 else 0
        u.MonitorFromPoint.side_effect = lambda point, flags: 2 if point.x < 0 else 1
        u.GetMonitorInfoW.side_effect = self._info
        u.GetForegroundWindow.side_effect = lambda: self.foreground
        u.GetWindowThreadProcessId.side_effect = self._pid
        u.SetWindowPos.side_effect = self._position
        u.CreateWindowExW.return_value = OWNER
        u.IsWindow.return_value, u.IsIconic.return_value = 1, 0
        self.api = ow._bind(u)

    def _position(self, hwnd, after, *_args):
        if after == HWND_TOPMOST:
            self.longs[GWL_EXSTYLE] |= WS_EX_TOPMOST
        return 1

    def _point(self, ref, value):
        ref._obj.x, ref._obj.y = value
        return 1

    def _info(self, hmonitor, ref):
        info = ref._obj
        for rect, edges in zip((info.rcMonitor, info.rcWork), self.screens[hmonitor]):
            rect.left, rect.top, rect.right, rect.bottom = edges
        return 1

    def _pid(self, hwnd, ref):
        ref._obj.value = os.getpid() if same_window(hwnd, HWND) else 4242
        return 1


class PureTest(unittest.TestCase):
    def test_exstyle_layers_and_toggles_click_through_and_activation(self):
        self.assertEqual(exstyle(0, True, False), WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_NOACTIVATE)
        every = WS_EX_TOPMOST | WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_NOACTIVATE
        self.assertEqual(exstyle(every, False, True), WS_EX_TOPMOST | WS_EX_LAYERED)

    def test_click_through_keeps_a_drag_and_accepts_drops_from_elsewhere(self):
        self.assertEqual(click_through(True, True, False, None), (False, None))
        self.assertEqual(click_through(False, False, False, None), (True, None))
        # A press on the pet keeps input while the drag leaves its rectangle.
        state = click_through(False, True, True, None)
        self.assertEqual(state, (False, True))
        self.assertEqual(click_through(*state[:1], False, True, state[1]), (False, True))
        # A press in another app passes through, until it drags a file over a panel.
        state = click_through(True, False, True, None)
        self.assertEqual(state, (True, False))
        self.assertEqual(click_through(state[0], True, True, state[1]), (False, False))
        self.assertEqual(click_through(False, False, False, False), (True, None))

    def test_rectangles_convert_to_the_screen_with_exclusive_edges(self):
        edges = screen_rects([(10, 20, 30, 40), (0.5, 0, 1, 1)], (100, 200), 2)
        self.assertEqual(edges, [(120, 240, 180, 320), (101, 200, 103, 202)])
        self.assertTrue(hit(edges, (120, 240)))
        self.assertFalse(hit(edges, (180, 240)))
        self.assertFalse(hit([], (0, 0)))

    def test_auto_hide_taskbars_keep_a_one_pixel_gap(self):
        self.assertEqual(work_area((0, 0, 1920, 1080), (0, 0, 1920, 1040)), (0, 0, 1920, 1040))
        self.assertEqual(work_area((0, 0, 1920, 1080), (0, 0, 1920, 1080)), (0, 0, 1920, 1079))

    def test_placement_rounds_down_to_whole_logical_pixels(self):
        self.assertEqual(placement(*SCREENS[1], 2), ((0, 0, 3840, 2088), (1920, 1044)))
        self.assertEqual(placement((0, 0, 3840, 2160), (0, 0, 3840, 2160), 2), ((0, 0, 3840, 2158), (1920, 1079)))
        self.assertEqual(placement(*SCREENS[2], 1), ((-1920, 0, 1920, 1040), (1920, 1040)))

    def test_points_stay_on_the_overlay(self):
        self.assertEqual(inside((-3, 2000), (1920, 1044)), (0, 1043))
        self.assertEqual(inside((12.5, 40), (1920, 1044)), (12.5, 40))

    def test_handles_from_the_typelib_match_ctypes(self):
        self.assertIsNone(handle(0))
        self.assertEqual(handle(0x1234), 0x1234)
        self.assertEqual(handle(0xFFFFFFF0), -16)
        self.assertTrue(same_window(-16, 0xFFFFFFFFFFFFFFF0))
        self.assertFalse(same_window(None, 5))
        self.assertFalse(same_window(5, 6))

    def test_monitor_key_falls_back_to_model_and_origin(self):
        self.assertEqual(monitor_key(monitor(0, 0, 1, 1, connector='DP-1')), 'DP-1')
        self.assertEqual(monitor_key(LEFT), 'DELL U2720Q@-1920,0')
        self.assertEqual(monitor_key(monitor(5, 6, 1, 1, model=None)), 'monitor@5,6')


class OverlayTest(unittest.TestCase):
    def setUp(self):
        self.fake = Fake()
        patcher = mock.patch.object(ow, '_api', self.fake.api)
        patcher.start()
        self.addCleanup(patcher.stop)
        surface = mock.Mock(**{'get_scale.return_value': 2})
        self.gtk = mock.Mock(**{'get_surface.return_value': surface, 'get_mapped.return_value': True,
                                'get_title.return_value': 'Orbit Agent Pet',
                                'get_display.return_value.get_monitors.return_value': Monitors(PRIMARY, LEFT)})
        self.resized = mock.Mock()
        self.ov = ow.Overlay(self.gtk, self.resized)
        self.ov.surface, self.ov.hwnd, self.ov.monitor = surface, HWND, PRIMARY

    def test_window_is_undecorated_and_follows_realize_and_map(self):
        self.gtk.set_decorated.assert_called_once_with(False)
        self.gtk.set_resizable.assert_called_once_with(True)
        self.assertEqual([c.args[0] for c in self.gtk.connect.call_args_list], ['realize', 'map', 'unmap'])

    def test_styles_hide_the_taskbar_button_without_activation(self):
        user32 = self.fake.user32
        self.ov._apply()
        self.assertEqual(self.fake.longs[GWLP_HWNDPARENT], OWNER)
        self.assertEqual(self.fake.longs[GWL_STYLE], 0x10000000)
        self.assertEqual(self.fake.longs[GWL_EXSTYLE],
                         WS_EX_TOPMOST | WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_NOACTIVATE)
        # Invisible until the first frame is painted in place.
        user32.SetLayeredWindowAttributes.assert_called_once_with(HWND, 0, 0, LWA_ALPHA)
        self.assertEqual(user32.SetWindowPos.call_args.args[:2], (HWND, HWND_TOPMOST))
        user32.reset_mock()
        self.ov._apply()
        user32.SetWindowLongPtrW.assert_not_called()
        user32.SetWindowPos.assert_not_called()

    def test_poll_takes_input_only_over_controls(self):
        self.ov.rects = [(10, 20, 30, 40)]  # (20, 40)-(80, 120) on screen at 200 %
        # Over the pet, away, back; a drag from the pet keeps input; a press in another app passes
        # through until it drags a file over a control.
        for cursor, held, transparent in (((50, 60), False, False), ((500, 500), False, True),
                                          ((50, 60), False, False), ((500, 500), True, False),
                                          ((500, 500), False, True), ((500, 500), True, True),
                                          ((50, 60), True, False)):
            self.fake.cursor, self.fake.held = cursor, held
            self.ov._poll()
            self.assertEqual(self.ov.transparent, transparent, (cursor, held))
            self.assertEqual(bool(self.fake.longs[GWL_EXSTYLE] & WS_EX_TRANSPARENT), transparent)

    def test_a_failing_tick_leaves_the_overlay_click_through(self):
        self.ov.transparent = False
        with mock.patch.object(self.ov, '_poll', side_effect=OSError):
            self.assertTrue(self.ov._tick())
        self.assertTrue(self.ov.transparent)
        self.assertTrue(self.fake.longs[GWL_EXSTYLE] & WS_EX_TRANSPARENT)

    def test_focus_returns_to_the_previous_app_unless_a_panel_needs_typing(self):
        user32 = self.fake.user32
        self.ov.remember_foreground()
        self.assertEqual(self.ov.foreground, OTHER)
        self.fake.foreground = HWND
        self.ov._guard_focus()
        user32.SetForegroundWindow.assert_called_once_with(OTHER)
        self.assertEqual(self.ov.foreground, OTHER)  # Orbit's own windows are never remembered
        user32.reset_mock()
        self.fake.held = True
        self.ov._guard_focus()
        self.ov.focusable, self.fake.held = True, False
        self.ov._guard_focus()
        user32.SetForegroundWindow.assert_not_called()

    def test_typing_panels_activate_the_overlay(self):
        user32 = self.fake.user32
        self.ov.foreground = OTHER
        self.ov.set_focusable(True, activate=True)
        self.assertFalse(self.fake.longs[GWL_EXSTYLE] & WS_EX_NOACTIVATE)
        user32.SetForegroundWindow.assert_called_once_with(HWND)
        user32.reset_mock()
        self.fake.foreground = HWND
        self.ov.set_focusable(False)
        self.assertTrue(self.fake.longs[GWL_EXSTYLE] & WS_EX_NOACTIVATE)
        user32.SetForegroundWindow.assert_called_once_with(OTHER)

    def test_geometry_across_monitors_with_different_scales(self):
        self.assertEqual(self.ov.area(), ((0, 0, 3840, 2088), (1920, 1044), 2))
        self.assertEqual(self.ov.work(), (0, 0, 3840, 2088))
        self.assertEqual(self.ov.logical_bounds(LEFT), (-1920, 0, 1920, 1040))
        self.assertIs(self.ov.monitor_at(-5, 10), LEFT)
        self.assertIs(self.ov.monitor_at(3000, 100), PRIMARY)
        self.assertEqual(self.ov.window_point(100, 50), (50, 25))
        self.assertEqual(self.ov.to_screen(50, 25), (100, 50))
        self.assertEqual(self.ov.window_point(-960, 500, LEFT), (960, 500))

    def test_place_covers_the_work_area_and_follows_changes(self):
        user32 = self.fake.user32
        self.ov.place(LEFT)
        self.gtk.set_default_size.assert_called_with(1920, 1040)
        user32.SetWindowPos.assert_called_once_with(HWND, HWND_TOPMOST, -1920, 0, 1920, 1040, SWP_NOACTIVATE)
        user32.reset_mock()
        self.ov.ticks = 31
        self.ov._poll()
        user32.SetWindowPos.assert_not_called()
        self.fake.screens[2] = ((-1920, 0, 0, 1080), (-1920, 0, 0, 1000))  # the taskbar grew
        with mock.patch.object(ow, 'GLib', mock.Mock(**{'timeout_add.side_effect': lambda _ms, fn: fn()})):
            self.ov.ticks = 31
            self.ov._poll()
        user32.SetWindowPos.assert_called_once_with(HWND, HWND_TOPMOST, -1920, 0, 1920, 1000, SWP_NOACTIVATE)
        self.resized.assert_called_once_with()

    def test_a_work_area_change_while_hidden_lays_out_on_show(self):
        user32 = self.fake.user32
        with mock.patch.object(ow, 'GLib') as glib:
            self.ov._mapped(self.gtk)
            self.ov._unmapped(self.gtk)
            self.fake.screens[1] = ((0, 0, 3840, 2160), (0, 96, 3840, 2160))  # the taskbar moved to the top
            user32.reset_mock()
            self.ov._mapped(self.gtk)
        user32.SetWindowPos.assert_called_once_with(HWND, HWND_TOPMOST, 0, 96, 3840, 2064, SWP_NOACTIVATE)
        self.gtk.set_default_size.assert_called_with(1920, 1032)
        layouts = [c.args[1] for c in glib.timeout_add.call_args_list if c.args[0] == 100]
        self.assertEqual(len(layouts), 1)  # not on the first show
        layouts[0]()
        self.resized.assert_called_once_with()

    def test_window_lookup_prefers_the_typelib_then_this_process_titles(self):
        user32, titles = self.fake.user32, {10: 'Orbit Agent Pet', 20: 'Orbit Agent Pet', HWND: 'Orbit Agent Pet'}
        user32.GetClassNameW.side_effect = lambda hwnd, buffer, size: setattr(buffer, 'value', 'gdkSurfaceToplevel')
        user32.GetWindowTextW.side_effect = lambda hwnd, buffer, size: setattr(buffer, 'value', titles[hwnd])

        def enum(callback, param):
            for hwnd in titles:
                if not callback(hwnd, param):
                    break
            return 1
        user32.EnumWindows.side_effect = enum
        self.assertEqual(ow._find_window('Orbit Agent Pet'), HWND)  # 10 and 20 belong to another process
        self.assertIsNone(ow.surface_handle(object()))
        typelib = types.SimpleNamespace(Win32Surface=types.SimpleNamespace(get_handle=lambda surface: 0xFFFFFFF0))
        with mock.patch.object(ow, 'GdkWin32', typelib):
            self.assertEqual(ow.surface_handle(object()), -16)


def bind(fake, *names):
    for name in names:
        setattr(fake, name, types.MethodType(getattr(window.PetWindow, name), fake))
    return fake


class PetWindowTest(unittest.TestCase):
    def test_linux_summon_keeps_the_layer_shell_path(self):
        here, right = monitor(0, 0, 1920, 1080), monitor(1920, 0, 2560, 1440)
        fake = bind(types.SimpleNamespace(get_display=lambda: mock.Mock(**{'get_monitors.return_value': Monitors(here, right)}),
                                          _monitor=lambda: here, add_flea=mock.Mock(), _move_to_monitor=mock.Mock(),
                                          overlay_mode=True),
                    '_bounds')
        with mock.patch.object(window, 'WINDOWS', False):
            window.PetWindow.summon(fake, 100, 200)
            fake.add_flea.assert_called_once_with(100, 200)
            window.PetWindow.summon(fake, 2000, 50)
        fake._move_to_monitor.assert_called_once_with(right, 80, 50)

    def mover(self, panel='terminal'):
        return bind(types.SimpleNamespace(clear_fleas=mock.Mock(), panel_view=panel, settings={'pinPanels': False},
                                          open_panel=mock.Mock(), pet_size=lambda: (100, 80), save_position=mock.Mock(),
                                          overlay=mock.Mock(**{'logical_bounds.return_value': (-1920, 0, 1920, 1040)})),
                    '_bounds')

    def test_linux_monitor_moves_set_the_layer_monitor(self):
        right, fake = monitor(1920, 0, 2560, 1440), self.mover()
        # LayerShell is imported only on Linux.
        with mock.patch.object(window, 'WINDOWS', False), mock.patch.object(window, 'LayerShell', create=True) as shell, \
                mock.patch.object(window, 'GLib'):
            self.assertTrue(window.PetWindow._move_to_monitor(fake, right, 2500, 50))
        shell.set_monitor.assert_called_once_with(fake, right)
        fake.open_panel.assert_called_once_with(None)
        self.assertEqual((fake.pet_x, fake.pet_y, fake._pinned_monitor), (2460, 50, right))
        fake.save_position.assert_called_once_with()

    def test_windows_monitor_moves_cover_the_work_area(self):
        fake = self.mover(panel=None)
        with mock.patch.object(window, 'WINDOWS', True), mock.patch.object(window, 'LayerShell', create=True) as shell, \
                mock.patch.object(window, 'GLib'):
            self.assertTrue(window.PetWindow._move_to_monitor(fake, LEFT, 1900, 1030))
        fake.overlay.place.assert_called_once_with(LEFT)
        shell.set_monitor.assert_not_called()
        self.assertEqual((fake.pet_x, fake.pet_y), (1820, 960))

    def test_summon_screen_point_drops_a_flea_or_moves_monitors(self):
        overlay = mock.Mock(**{'monitor_at.return_value': PRIMARY, 'window_point.return_value': (-3, 2000)})
        fake = types.SimpleNamespace(overlay=overlay, _monitor=lambda: PRIMARY, _area=lambda: (1920, 1044),
                                     add_flea=mock.Mock(return_value=True), _move_to_monitor=mock.Mock(return_value=True))
        with mock.patch.object(window, 'inside', inside, create=True):  # imported only on Windows
            self.assertTrue(window.PetWindow.summon_screen_point(fake, -1, 9000))
            fake.add_flea.assert_called_once_with(0, 1043)
            overlay.monitor_at.return_value, overlay.window_point.return_value = LEFT, (960, 500)
            self.assertTrue(window.PetWindow.summon_screen_point(fake, -960, 500))
        overlay.window_point.assert_called_with(-960, 500, LEFT)
        fake._move_to_monitor.assert_called_once_with(LEFT, 960, 500)

    def terminal(self):
        overlay = mock.Mock(**{'scale.return_value': 2, 'work.return_value': (0, 0, 3840, 2088),
                               'to_screen.side_effect': lambda x, y: (1000 + round(x * 2), round(y * 2))})
        toolbar = object()
        return types.SimpleNamespace(panel_view='notes', open_panel=mock.Mock(), update_controls=mock.Mock(),
                                     places={toolbar: (100, 500)}, toolbar=toolbar, pin_width=0, above=False,
                                     mini_usage=mock.Mock(**{'get_size_request.return_value': (200, 40)}),
                                     overlay=overlay, settings={'terminalWidth': 640, 'terminalHeight': 350},
                                     terminal_error=mock.Mock())

    def test_terminal_button_opens_windows_terminal_beside_the_toolbar(self):
        fake = self.terminal()
        with mock.patch.object(window, 'WINDOWS', True), mock.patch.object(window, 'UI', 1.0), \
                mock.patch('orbit.terminal_windows.launch', return_value=(True, 'Windows Terminal opened.')) as launch:
            self.assertFalse(window.PetWindow.open_panel(bind(fake, '_launch_terminal'), 'terminal'))
        launch.assert_called_once_with({'x': 1400, 'y': 1000, 'height': 80, 'above': False},
                                       (0, 0, 3840, 2088), (1280, 700))
        fake.overlay.allow_foreground.assert_called_once_with()
        fake.open_panel.assert_called_once_with(None)  # the notes panel closes; no terminal panel state
        self.assertEqual(fake.panel_view, 'notes')
        self.assertTrue(fake.toolbar_pinned)

    def test_terminal_failures_show_the_reason(self):
        for result, label in (({'return_value': (False, 'Not enough room beside the toolbar')},
                               'Not enough room beside the toolbar'),
                              ({'side_effect': OSError}, window.TERMINAL_ERROR)):
            fake = self.terminal()
            with mock.patch.object(window, 'WINDOWS', True), mock.patch('orbit.terminal_windows.launch', **result):
                window.PetWindow._launch_terminal(fake)
            fake.terminal_error.set_label.assert_called_once_with(label)
            self.assertEqual(fake.open_panel.call_args_list, [mock.call(None), mock.call('terminal-error')])

    def test_windows_position_round_trip_without_connector_names(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = pathlib.Path(tmp)
            overlay = types.SimpleNamespace(monitor=None, place=mock.Mock())
            fake = bind(types.SimpleNamespace(get_display=lambda: mock.Mock(**{'get_monitors.return_value': Monitors(PRIMARY, LEFT)}),
                                              get_surface=lambda: None, overlay=overlay, pet_x=12.4, pet_y=30,
                                              overlay_mode=True, position_file=state / 'position-gtk.json'),
                        '_monitor')
            with mock.patch.object(window, 'WINDOWS', True), mock.patch.object(window, 'STATE_DIR', state), \
                    mock.patch.object(window, 'POSITION_FILE', state / 'position.json'), \
                    mock.patch.object(window, 'monitor_key', monitor_key, create=True), \
                    mock.patch.object(window, 'LayerShell', create=True) as shell:
                fake._pinned_monitor = LEFT
                window.PetWindow.save_position(fake)
                saved = json.loads((state / 'position-gtk.json').read_text())
                self.assertEqual(saved, {'monitor': 'DELL U2720Q@-1920,0', 'x': 12, 'y': 30})
                del fake._pinned_monitor
                window.PetWindow._restore_position(fake)
            overlay.place.assert_called_once_with(LEFT)
            shell.set_monitor.assert_not_called()
            self.assertEqual((fake.pet_x, fake.pet_y), (12, 30))


def has_layer_shell():
    import gi
    return bool(gi.Repository.get_default().enumerate_versions('Gtk4LayerShell'))


class ImportTest(unittest.TestCase):
    def run_code(self, code):
        with tempfile.TemporaryDirectory() as tmp:
            result = subprocess.run([sys.executable, '-c', code], cwd=SRC, capture_output=True, text=True, check=True,
                                    env={**os.environ, 'XDG_STATE_HOME': tmp})
        return result.stdout.split()

    @unittest.skipUnless(has_layer_shell(), 'requires GTK4 Layer Shell')
    def test_linux_import_skips_the_windows_overlay(self):
        self.assertEqual(self.run_code(
            'import os; os.environ["ORBIT_MODE"] = "hyprland"; import sys, gi; import orbit.window as w; '
            'print("orbit.overlay_windows" in sys.modules, gi.get_required_version("Gtk4LayerShell"), '
            '"present" in vars(w.PetWindow))'), ['False', '1.0', 'False'])

    def test_windows_import_skips_layer_shell(self):
        self.assertEqual(self.run_code(
            'import os; os.environ["ORBIT_MODE"] = "hyprland"; '
            'import sys, gi; from orbit import host; host.WINDOWS = True; import orbit.window as w; '
            'print(gi.get_required_version("Gtk4LayerShell"), "gi.repository.Gtk4LayerShell" in sys.modules, '
            'w.LayerShell is not None, "present" in vars(w.PetWindow), callable(w.PetWindow.summon_screen_point))'),
            ['None', 'False', 'False', 'True', 'True'])


if __name__ == '__main__':
    unittest.main()
