"""The pet overlay on Windows: a topmost, non-activating window over one monitor's work area.

Win32 has no input region that other processes respect (GTK's WM_NCHITTEST region
only reaches windows of its own thread), so a timer makes the whole window
click-through with WS_EX_TRANSPARENT while the cursor is away from Orbit's controls.

GTK makes the process system DPI aware. GetCursorPos, GetMonitorInfoW and SetWindowPos
then share one screen space, which GTK converts with one scale: logical = screen / scale.
"""
import contextlib
import ctypes
import math
import os
import sys
import traceback
from types import SimpleNamespace

from gi.repository import GLib

GdkWin32 = None
if sys.platform == 'win32':
    import gi
    try:
        # Load before any surface is wrapped, so PyGObject wraps GTK's surfaces as Win32Surface.
        gi.require_version('GdkWin32', '4.0')
        from gi.repository import GdkWin32
    except (ImportError, ValueError):
        pass

GWL_EXSTYLE, GWL_STYLE, GWLP_HWNDPARENT = -20, -16, -8
WS_EX_TOPMOST, WS_EX_TRANSPARENT, WS_EX_TOOLWINDOW = 0x8, 0x20, 0x80
WS_EX_LAYERED, WS_EX_NOACTIVATE, WS_POPUP, WS_MINIMIZEBOX = 0x80000, 0x8000000, 0x80000000, 0x20000
HWND_TOPMOST = -1
SWP_NOSIZE, SWP_NOMOVE, SWP_NOACTIVATE = 0x1, 0x2, 0x10
SW_SHOWNOACTIVATE = 4
ASFW_ANY = 0xFFFFFFFF
LWA_ALPHA = 0x2
MONITOR_DEFAULTTOPRIMARY, MONITOR_DEFAULTTONEAREST = 1, 2
MOUSE_BUTTONS = (0x01, 0x02, 0x04, 0x05, 0x06)  # VK_LBUTTON, VK_RBUTTON, VK_MBUTTON, VK_XBUTTON1, VK_XBUTTON2
POLL_MS = 30


def exstyle(style, transparent, focusable):
    """The overlay's extended style: layered, click-through while transparent, and
    non-activating unless an open panel needs typing. GTK clears WS_EX_TOOLWINDOW whenever
    it updates the style bits, so an owner window hides the taskbar button instead."""
    style |= WS_EX_LAYERED
    style = style | WS_EX_TRANSPARENT if transparent else style & ~WS_EX_TRANSPARENT
    return style & ~WS_EX_NOACTIVATE if focusable else style | WS_EX_NOACTIVATE


def click_through(transparent, over, held, grabbed):
    """Return the next (transparent, grabbed) state.

    A press that reached Orbit keeps it taking input until release, since a drag may be
    in progress. A press elsewhere does not, so files dragged in from Explorer can still
    be dropped on a panel. grabbed is None while no button is held.
    """
    if not held:
        return not over, None
    if grabbed is None:
        grabbed = not transparent
    return (False if grabbed else not over), grabbed


def screen_rects(rects, origin, scale):
    """Window-relative logical (x, y, width, height) rectangles to screen (left, top, right, bottom)."""
    ox, oy = origin
    return [(ox + math.floor(x * scale), oy + math.floor(y * scale),
             ox + math.ceil((x + w) * scale), oy + math.ceil((y + h) * scale)) for x, y, w, h in rects]


def hit(edges, point):
    px, py = point
    return any(left <= px < right and top <= py < bottom for left, top, right, bottom in edges)


def work_area(monitor, work):
    """Leave a 1 px gap when the work area fills the monitor (auto-hide taskbar). The shell
    treats a focused topmost window covering a monitor as fullscreen, hiding the taskbar
    and holding back notifications."""
    left, top, right, bottom = work
    return (left, top, right, bottom - 1) if tuple(work) == tuple(monitor) else (left, top, right, bottom)


def placement(monitor, work, scale):
    """The overlay's screen (left, top, width, height) and logical (width, height) on a monitor.

    GTK sizes the window in whole logical pixels, so the screen size is rounded down to a
    multiple of the scale; rounding up could cover the taskbar or close the 1 px gap.
    """
    left, top, right, bottom = work_area(monitor, work)
    width, height = int((right - left) // scale), int((bottom - top) // scale)
    return (left, top, round(width * scale), round(height * scale)), (width, height)


def inside(point, size):
    """Keep a window-relative point on the overlay; the taskbar and any 1 px gap lie outside it."""
    (x, y), (width, height) = point, size
    return min(max(0, x), width - 1), min(max(0, y), height - 1)


def same_window(a, b):
    """Compare HWNDs from ctypes and from GdkWin32, whose typelib declares them as 32-bit
    (64-bit Windows keeps window handles within 32 bits)."""
    return bool(a and b) and (a & 0xFFFFFFFF) == (b & 0xFFFFFFFF)


def monitor_center(geometry, scale):
    """A screen point inside a GdkMonitor, whose geometry GTK divides by its scale."""
    return int((geometry.x + geometry.width / 2) * scale), int((geometry.y + geometry.height / 2) * scale)


def monitor_key(monitor):
    """GTK on Windows reports no connector names, so the model and position identify a monitor."""
    connector = monitor.get_connector()
    if connector:
        return connector
    g = monitor.get_geometry()
    return f'{monitor.get_model() or "monitor"}@{g.x},{g.y}'


_api = None


def _win():
    """Bind user32 once with private prototypes; ctypes.windll is shared between modules."""
    global _api
    if not _api:
        _api = _bind(ctypes.WinDLL('user32', use_last_error=True))
    return _api


def _bind(user32):
    from ctypes import wintypes

    class MONITORINFO(ctypes.Structure):
        _fields_ = [('cbSize', wintypes.DWORD), ('rcMonitor', wintypes.RECT),
                    ('rcWork', wintypes.RECT), ('dwFlags', wintypes.DWORD)]

    HWND, LONG_PTR, INT = wintypes.HWND, ctypes.c_ssize_t, ctypes.c_int
    # Callbacks use the platform's calling convention, which ctypes names WINFUNCTYPE on Windows.
    WNDENUMPROC = getattr(ctypes, 'WINFUNCTYPE', ctypes.CFUNCTYPE)(wintypes.BOOL, HWND, wintypes.LPARAM)
    prototypes = {
        'GetWindowLongPtrW': (LONG_PTR, [HWND, INT]),
        'SetWindowLongPtrW': (LONG_PTR, [HWND, INT, LONG_PTR]),
        'SetWindowPos': (wintypes.BOOL, [HWND, HWND, INT, INT, INT, INT, wintypes.UINT]),
        'SetLayeredWindowAttributes': (wintypes.BOOL, [HWND, wintypes.COLORREF, ctypes.c_ubyte, wintypes.DWORD]),
        'GetCursorPos': (wintypes.BOOL, [ctypes.POINTER(wintypes.POINT)]),
        'ClientToScreen': (wintypes.BOOL, [HWND, ctypes.POINTER(wintypes.POINT)]),
        'GetAsyncKeyState': (wintypes.SHORT, [INT]),
        'MonitorFromPoint': (wintypes.HMONITOR, [wintypes.POINT, wintypes.DWORD]),
        'GetMonitorInfoW': (wintypes.BOOL, [wintypes.HMONITOR, ctypes.POINTER(MONITORINFO)]),
        'GetForegroundWindow': (HWND, []),
        'IsIconic': (wintypes.BOOL, [HWND]),
        'ShowWindow': (wintypes.BOOL, [HWND, INT]),
        'SetForegroundWindow': (wintypes.BOOL, [HWND]),
        'AllowSetForegroundWindow': (wintypes.BOOL, [wintypes.DWORD]),
        'IsWindow': (wintypes.BOOL, [HWND]),
        'EnumWindows': (wintypes.BOOL, [WNDENUMPROC, wintypes.LPARAM]),
        'GetWindowThreadProcessId': (wintypes.DWORD, [HWND, ctypes.POINTER(wintypes.DWORD)]),
        'GetWindowTextW': (INT, [HWND, wintypes.LPWSTR, INT]),
        'GetClassNameW': (INT, [HWND, wintypes.LPWSTR, INT]),
        'CreateWindowExW': (HWND, [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD, INT, INT, INT, INT,
                                   HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID]),
    }
    for name, (restype, argtypes) in prototypes.items():
        try:
            function = getattr(user32, name)
        except AttributeError:
            continue
        function.restype, function.argtypes = restype, argtypes
    return SimpleNamespace(user32=user32, POINT=wintypes.POINT, DWORD=wintypes.DWORD, MONITORINFO=MONITORINFO,
                           WNDENUMPROC=WNDENUMPROC, owner=None, callback=None)


def _text(read, hwnd):
    buffer = ctypes.create_unicode_buffer(256)
    read(hwnd, buffer, len(buffer))
    return buffer.value


def _process(hwnd):
    api = _win()
    pid = api.DWORD()
    api.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value


def _find_window(title):
    """Fallback HWND lookup: this process's GTK toplevel with the given title."""
    api, found = _win(), []

    def visit(hwnd, _param):
        if (_process(hwnd) == os.getpid() and _text(api.user32.GetClassNameW, hwnd) == 'gdkSurfaceToplevel'
                and _text(api.user32.GetWindowTextW, hwnd) == title):
            found.append(hwnd)
            return False
        return True
    # Keep the callback referenced while EnumWindows can call it.
    api.callback = api.WNDENUMPROC(visit)
    api.user32.EnumWindows(api.callback, 0)
    return found[0] if found else None


def handle(value):
    """Sign-extend a window handle that the GdkWin32 typelib returns as a 32-bit unsigned integer.
    64-bit Windows keeps HWNDs within 32 bits and documents sign extension as safe."""
    value = int(value) & 0xFFFFFFFF
    return (value - (1 << 32) if value & 0x80000000 else value) or None


def surface_handle(surface):
    """The HWND behind a GdkSurface, from the GdkWin32 typelib when it is installed."""
    try:
        return handle(GdkWin32.Win32Surface.get_handle(surface))
    except (AttributeError, TypeError, ValueError):
        return None


def _owner():
    """A hidden window to own the overlay. Owned windows get no taskbar button, and unlike
    WS_EX_TOOLWINDOW the owner survives GTK's style updates."""
    api = _win()
    if not api.owner:
        api.owner = api.user32.CreateWindowExW(WS_EX_TOOLWINDOW, 'STATIC', 'Orbit', WS_POPUP,
                                               0, 0, 0, 0, None, None, None, None)
    return api.owner


class Overlay:
    """Keep a GTK window topmost over one monitor's work area, passing clicks through empty space."""

    def __init__(self, window, resized):
        """resized() runs after the window follows a change of its monitor's work area."""
        self.window, self.resized = window, resized
        self.monitor = self.hwnd = self.surface = self.timer = self.foreground = self.placed = self.size = None
        self.rects, self.transparent, self.grabbed, self.focusable, self.ticks, self.alpha = [], True, None, False, 0, 0
        window.set_decorated(False)
        window.set_resizable(True)
        # Realize runs before GTK first shows the window, so the styles apply before it appears.
        window.connect('realize', self._realized)
        window.connect('map', self._mapped)
        window.connect('unmap', self._unmapped)

    def _attach(self):
        """Return the HWND, looking it up again whenever GTK has created a new one."""
        surface = self.window.get_surface()
        if not surface:
            self.hwnd = self.surface = None
            return None
        if surface is not self.surface or not self.hwnd or not _win().user32.IsWindow(self.hwnd):
            self.surface = surface
            self.hwnd = surface_handle(surface) or _find_window(self.window.get_title())
        return self.hwnd

    def _apply(self):
        """Reassert the owner and styles. GTK's show clears topmost; the timer restores the rest."""
        user32, hwnd, owner = _win().user32, self.hwnd, _owner()
        if owner and not same_window(user32.GetWindowLongPtrW(hwnd, GWLP_HWNDPARENT), owner):
            user32.SetWindowLongPtrW(hwnd, GWLP_HWNDPARENT, owner)
        # The layer surface on Linux cannot be minimized; without a taskbar button it could not be restored.
        frame = user32.GetWindowLongPtrW(hwnd, GWL_STYLE)
        if frame & WS_MINIMIZEBOX:
            user32.SetWindowLongPtrW(hwnd, GWL_STYLE, frame & ~WS_MINIMIZEBOX)
        style = user32.GetWindowLongPtrW(hwnd, GWL_EXSTYLE) & 0xFFFFFFFF
        wanted = exstyle(style, self.transparent, self.focusable)
        if wanted != style:
            user32.SetWindowLongPtrW(hwnd, GWL_EXSTYLE, wanted)
            if not style & WS_EX_LAYERED:
                # As GTK does for its layered drag icons: a newly layered window stays invisible
                # until it has attributes. Constant alpha keeps the per-pixel alpha GTK renders.
                user32.SetLayeredWindowAttributes(hwnd, 0, self.alpha, LWA_ALPHA)
        if not style & WS_EX_TOPMOST:
            user32.SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE)

    def _realized(self, _window):
        self.remember_foreground()
        if self._attach():
            self._apply()

    def _mapped(self, _window):
        if not self._attach():
            return
        self._apply()
        placed = self.placed
        # GTK moves a newly shown window to its default position, on the primary monitor.
        self._move()
        if placed and placed != self.placed:
            # The work area changed while hidden. _refresh compares with the new place, so lay out now.
            self.window.set_default_size(*self.size)
            GLib.timeout_add(100, lambda: self.resized() or False)
        # GTK's show activates the window; Linux keeps the overlay from taking keyboard focus.
        self._guard_focus()
        self._reveal()
        if not self.timer:
            self.timer = GLib.timeout_add(POLL_MS, self._tick)

    def _unmapped(self, _window):
        if self.timer:
            GLib.source_remove(self.timer)
            self.timer = None
        # Stay invisible on the next show until the window has painted at its place.
        self._set_alpha(0)

    def _set_alpha(self, alpha):
        self.alpha = alpha
        if self.hwnd:
            _win().user32.SetLayeredWindowAttributes(self.hwnd, 0, alpha, LWA_ALPHA)

    def _reveal(self):
        """Become visible after the first frame. GTK shows the window before it paints, at its
        default place, which would flash a work area of unpainted pixels."""
        clock, handler = self.window.get_frame_clock(), []

        def show(*_):
            if handler:
                clock.disconnect(handler.pop())
                if self.window.get_mapped():
                    self._set_alpha(255)
            return False
        handler.append(clock.connect('after-paint', show))
        # In case the frame clock is paused.
        GLib.timeout_add(300, show)

    def _tick(self):
        try:
            self._poll()
        except Exception:
            # An overlay left taking input would block clicks on the whole work area.
            if os.environ.get('ORBIT_DEBUG'):
                traceback.print_exc()
            self.transparent = True
            with contextlib.suppress(Exception):
                self._apply()
        return True

    def _poll(self):
        if not self._attach():
            return
        user32 = _win().user32
        self._guard_focus()
        if user32.IsIconic(self.hwnd):
            user32.ShowWindow(self.hwnd, SW_SHOWNOACTIVATE)
        over = hit(screen_rects(self.rects, self.origin(), self.scale()), self.cursor())
        self.transparent, self.grabbed = click_through(self.transparent, over, self._held(), self.grabbed)
        self._apply()
        self.ticks += 1
        if not self.ticks % 32:
            self._refresh()

    def _refresh(self):
        """About once a second, follow monitor removal and taskbar, resolution or DPI changes."""
        monitor = self.monitor
        if monitor is None or not monitor.is_valid():
            monitor = self.monitor_at(*self.origin()) or self.window.get_display().get_monitors().get_item(0)
        if monitor and (monitor != self.monitor or self.area(monitor)[0] != self.placed):
            self.place(monitor)
            # GTK applies the new size on a later frame.
            GLib.timeout_add(100, lambda: self.resized() or False)

    def remember_foreground(self):
        """Note another application's foreground window, to return focus to it later."""
        foreground = _win().user32.GetForegroundWindow()
        if foreground and _process(foreground) != os.getpid():
            self.foreground = foreground
        return foreground

    def _held(self):
        user32 = _win().user32
        return any(user32.GetAsyncKeyState(button) & 0x8000 for button in MOUSE_BUTTONS)

    def _guard_focus(self):
        """Hand the foreground back when the overlay has it without a panel that needs typing,
        as Linux keeps it from taking keyboard focus. GTK's show and closing a popover can
        activate it despite WS_EX_NOACTIVATE. An open popover has its own window, so it keeps focus.
        Not while a button is held: deactivating could end the drag that closed a panel."""
        user32 = _win().user32
        if (same_window(self.remember_foreground(), self.hwnd) and not self.focusable and not self._held()
                and self.foreground and user32.IsWindow(self.foreground)):
            user32.SetForegroundWindow(self.foreground)

    def set_focusable(self, focusable, activate=False):
        """Let clicks activate the window (for panels with text input) or keep it non-activating.
        The user's click on Orbit allows this process to take the foreground."""
        self.focusable = focusable
        if not self.window.get_mapped() or not self._attach():
            return
        self._apply()
        if focusable and activate:
            _win().user32.SetForegroundWindow(self.hwnd)
        else:
            self._guard_focus()

    def allow_foreground(self):
        """Let a program Orbit starts come to the front. The user's click on Orbit permits this
        process, but the program would otherwise only flash on the taskbar."""
        _win().user32.AllowSetForegroundWindow(ASFW_ANY)

    def place(self, monitor):
        """Cover monitor's work area, now or when the window is next shown."""
        self.monitor = monitor
        _screen, self.size, _scale = self.area(monitor)
        self.window.set_default_size(*self.size)
        if self.window.get_mapped() and self._attach():
            self._move()

    def _move(self):
        self.placed, self.size, _scale = self.area()
        left, top, width, height = self.placed
        _win().user32.SetWindowPos(self.hwnd, HWND_TOPMOST, left, top, width, height, SWP_NOACTIVATE)

    def _edges(self, monitor):
        """Screen (left, top, right, bottom) of monitor and of its work area; the primary monitor for None."""
        api = _win()
        if monitor:
            point = api.POINT(*monitor_center(monitor.get_geometry(), monitor.get_scale()))
            handle = api.user32.MonitorFromPoint(point, MONITOR_DEFAULTTONEAREST)
        else:
            handle = api.user32.MonitorFromPoint(api.POINT(0, 0), MONITOR_DEFAULTTOPRIMARY)
        info = api.MONITORINFO(cbSize=ctypes.sizeof(api.MONITORINFO))
        api.user32.GetMonitorInfoW(handle, ctypes.byref(info))
        rcm, rcw = info.rcMonitor, info.rcWork
        return (rcm.left, rcm.top, rcm.right, rcm.bottom), (rcw.left, rcw.top, rcw.right, rcw.bottom)

    def area(self, monitor=None):
        """Where the overlay sits on monitor (by default its own): screen (left, top, width, height),
        logical (width, height) and the scale between them."""
        monitor = monitor or self.monitor
        scale = monitor.get_scale() if monitor else self.scale()
        return (*placement(*self._edges(monitor), scale), scale)

    def work(self, monitor=None):
        """Screen (left, top, right, bottom) of monitor's work area, by default the overlay's."""
        return self._edges(monitor or self.monitor)[1]

    def logical_bounds(self, monitor):
        """The overlay's global logical (x, y, width, height) on monitor, as GTK converts positions."""
        (left, top, _w, _h), (width, height), scale = self.area(monitor)
        return int(left / scale), int(top / scale), width, height

    def monitor_at(self, sx, sy):
        """The GdkMonitor containing screen point (sx, sy), as GetCursorPos reports it."""
        api = _win()
        target = api.user32.MonitorFromPoint(api.POINT(round(sx), round(sy)), MONITOR_DEFAULTTONEAREST)
        monitors = self.window.get_display().get_monitors()
        for i in range(monitors.get_n_items()):
            monitor = monitors.get_item(i)
            point = api.POINT(*monitor_center(monitor.get_geometry(), monitor.get_scale()))
            if api.user32.MonitorFromPoint(point, MONITOR_DEFAULTTONEAREST) == target:
                return monitor
        return None

    def scale(self):
        surface = self.window.get_surface()
        return surface.get_scale() if surface else (self.monitor.get_scale() if self.monitor else 1)

    def cursor(self):
        api = _win()
        point = api.POINT()
        api.user32.GetCursorPos(ctypes.byref(point))
        return point.x, point.y

    def origin(self):
        """The screen position of the window's client area."""
        api = _win()
        if not self.hwnd or not self.window.get_mapped():
            return self.area()[0][:2]
        point = api.POINT(0, 0)
        api.user32.ClientToScreen(self.hwnd, ctypes.byref(point))
        return point.x, point.y

    def to_screen(self, x, y):
        """Window-relative logical units to screen pixels."""
        ox, oy = self.origin()
        scale = self.scale()
        return ox + round(x * scale), oy + round(y * scale)

    def window_point(self, sx, sy, monitor=None):
        """Screen pixels to logical units relative to the overlay, or to where it would sit on monitor."""
        if monitor is None or monitor == self.monitor:
            (ox, oy), scale = self.origin(), self.scale()
        else:
            (ox, oy, _w, _h), _size, scale = self.area(monitor)
        return (sx - ox) / scale, (sy - oy) / scale
