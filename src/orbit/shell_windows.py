"""Windows shell: single instance, loopback control channel, notification-area icon and the summon hotkey."""
import ctypes
import functools
import json
import math
import os
import secrets
import socket
import sys
import threading
import time
import traceback
import types
from ctypes import wintypes

from gi.repository import Gio, GLib

from .paths import ROOT, STATE_DIR

MUTEX_NAME = 'Local\\foundation.orbit.AgentPet'  # the installer opens this exact name to detect Orbit
CONTROL_FILE = STATE_DIR / 'control.json'
LINE_LIMIT = 1024
ERROR_ACCESS_DENIED, ERROR_ALREADY_EXISTS = 5, 183

WM_NULL, WM_DESTROY, WM_CLOSE, WM_ENDSESSION, WM_CONTEXTMENU, WM_TIMER, WM_HOTKEY = 0x0, 0x2, 0x10, 0x16, 0x7B, 0x113, 0x312
WM_TRAY, WM_SETTITLE = 0x8001, 0x8002  # WM_APP + n
NIN_SELECT, NIN_KEYSELECT = 0x400, 0x401
NIM_ADD, NIM_MODIFY, NIM_DELETE, NIM_SETVERSION = 0, 1, 2, 4
NIF_MESSAGE, NIF_ICON, NIF_TIP, NIF_SHOWTIP = 0x1, 0x2, 0x4, 0x80
NOTIFYICON_VERSION_4 = 4
MF_STRING, MF_SEPARATOR = 0x0, 0x800
TPM_RIGHTBUTTON, TPM_BOTTOMALIGN, TPM_NONOTIFY, TPM_RETURNCMD = 0x2, 0x20, 0x80, 0x100
IDI_APPLICATION = 32512
MSGFLT_ALLOW = 1
ICON_ID, HOTKEY_ID, RETRY_TIMER = 1, 1, 1
MOD_ALT, MOD_CONTROL, MOD_WIN, MOD_NOREPEAT = 0x1, 0x2, 0x8, 0x4000
VK_Y = 0x59
# Windows reserves many Win+ shortcuts, so Win+Y can be taken.
HOTKEYS = (('Win+Y', MOD_WIN | MOD_NOREPEAT, VK_Y), ('Ctrl+Alt+Y', MOD_CONTROL | MOD_ALT | MOD_NOREPEAT, VK_Y))
# A double click or Enter on a focused icon can report one selection twice; treat it as one toggle.
DOUBLE_FIRE = .5
# Windows ends a process that takes longer than about five seconds to answer WM_ENDSESSION.
END_SESSION_WAIT = 4


def notify_icon_data(wchar=ctypes.c_wchar):
    """NOTIFYICONDATAW as documented for Vista and later. DWORDs are 32-bit on Windows, unlike c_ulong on Linux."""
    class GUID(ctypes.Structure):
        _fields_ = [('Data1', ctypes.c_uint32), ('Data2', ctypes.c_uint16), ('Data3', ctypes.c_uint16),
                    ('Data4', ctypes.c_ubyte * 8)]

    class NOTIFYICONDATAW(ctypes.Structure):
        _fields_ = [('cbSize', ctypes.c_uint32), ('hWnd', wintypes.HWND), ('uID', ctypes.c_uint32),
                    ('uFlags', ctypes.c_uint32), ('uCallbackMessage', ctypes.c_uint32), ('hIcon', wintypes.HICON),
                    ('szTip', wchar * 128), ('dwState', ctypes.c_uint32), ('dwStateMask', ctypes.c_uint32),
                    ('szInfo', wchar * 256), ('uVersion', ctypes.c_uint32),  # union with uTimeout
                    ('szInfoTitle', wchar * 64), ('dwInfoFlags', ctypes.c_uint32), ('guidItem', GUID),
                    ('hBalloonIcon', wintypes.HICON)]
    return NOTIFYICONDATAW


NOTIFYICONDATAW = notify_icon_data()


@functools.cache
def _win32():
    """Private DLL objects with full prototypes, so argtypes never leak into other modules."""
    W = wintypes
    api = types.SimpleNamespace(WNDPROC=ctypes.WINFUNCTYPE(ctypes.c_ssize_t, W.HWND, W.UINT, W.WPARAM, W.LPARAM))

    class WNDCLASSW(ctypes.Structure):
        _fields_ = [('style', W.UINT), ('lpfnWndProc', api.WNDPROC), ('cbClsExtra', ctypes.c_int),
                    ('cbWndExtra', ctypes.c_int), ('hInstance', W.HINSTANCE), ('hIcon', W.HICON),
                    ('hCursor', W.HCURSOR), ('hbrBackground', W.HBRUSH), ('lpszMenuName', W.LPCWSTR),
                    ('lpszClassName', W.LPCWSTR)]
    api.WNDCLASSW = WNDCLASSW
    dlls = {name: ctypes.WinDLL(name, use_last_error=True) for name in ('kernel32', 'user32', 'shell32')}
    msg = ctypes.POINTER(W.MSG)
    for dll, name, restype, *argtypes in (
            ('kernel32', 'GetModuleHandleW', W.HMODULE, W.LPCWSTR),
            ('kernel32', 'CreateMutexW', W.HANDLE, ctypes.c_void_p, W.BOOL, W.LPCWSTR),
            ('kernel32', 'CloseHandle', W.BOOL, W.HANDLE),
            ('user32', 'RegisterClassW', W.ATOM, ctypes.POINTER(WNDCLASSW)),
            ('user32', 'UnregisterClassW', W.BOOL, W.LPCWSTR, W.HINSTANCE),
            ('user32', 'CreateWindowExW', W.HWND, W.DWORD, W.LPCWSTR, W.LPCWSTR, W.DWORD, ctypes.c_int,
             ctypes.c_int, ctypes.c_int, ctypes.c_int, W.HWND, W.HMENU, W.HINSTANCE, W.LPVOID),
            ('user32', 'DefWindowProcW', ctypes.c_ssize_t, W.HWND, W.UINT, W.WPARAM, W.LPARAM),
            ('user32', 'GetMessageW', W.BOOL, msg, W.HWND, W.UINT, W.UINT),
            ('user32', 'TranslateMessage', W.BOOL, msg),
            ('user32', 'DispatchMessageW', ctypes.c_ssize_t, msg),
            ('user32', 'PostMessageW', W.BOOL, W.HWND, W.UINT, W.WPARAM, W.LPARAM),
            ('user32', 'PostQuitMessage', None, ctypes.c_int),
            ('user32', 'RegisterWindowMessageW', W.UINT, W.LPCWSTR),
            ('user32', 'ChangeWindowMessageFilterEx', W.BOOL, W.HWND, W.UINT, W.DWORD, ctypes.c_void_p),
            ('user32', 'SetTimer', ctypes.c_size_t, W.HWND, ctypes.c_size_t, W.UINT, ctypes.c_void_p),
            ('user32', 'KillTimer', W.BOOL, W.HWND, ctypes.c_size_t),
            ('user32', 'CreatePopupMenu', W.HMENU),
            ('user32', 'AppendMenuW', W.BOOL, W.HMENU, W.UINT, ctypes.c_size_t, W.LPCWSTR),
            ('user32', 'DestroyMenu', W.BOOL, W.HMENU),
            ('user32', 'SetForegroundWindow', W.BOOL, W.HWND),
            ('user32', 'TrackPopupMenu', W.BOOL, W.HMENU, W.UINT, ctypes.c_int, ctypes.c_int, ctypes.c_int, W.HWND,
             ctypes.c_void_p),
            ('user32', 'GetCursorPos', W.BOOL, ctypes.POINTER(W.POINT)),
            ('user32', 'RegisterHotKey', W.BOOL, W.HWND, ctypes.c_int, W.UINT, W.UINT),
            ('user32', 'UnregisterHotKey', W.BOOL, W.HWND, ctypes.c_int),
            ('user32', 'CreateIconFromResourceEx', W.HICON, ctypes.c_void_p, W.DWORD, W.BOOL, W.DWORD, ctypes.c_int,
             ctypes.c_int, W.UINT),
            ('user32', 'LoadIconW', W.HICON, W.HINSTANCE, ctypes.c_void_p),
            ('user32', 'DestroyIcon', W.BOOL, W.HICON),
            ('shell32', 'Shell_NotifyIconW', W.BOOL, W.DWORD, ctypes.POINTER(NOTIFYICONDATAW))):
        function = getattr(dlls[dll], name)
        function.restype, function.argtypes = restype, argtypes
        setattr(api, name, function)
    return api


def system_dpi():
    """The display scaling as DPI, read after GTK starts: until GTK makes the process DPI aware, Windows reports 96.
    96 when unknown; GetDpiForSystem needs Windows 10 1607."""
    try:
        return ctypes.WinDLL('user32').GetDpiForSystem() or 96
    except (AttributeError, OSError):
        return 96


def _call(callback, *args):
    """Run callback once on the GTK main loop."""
    def run():
        try:
            callback(*args)
        except Exception:
            traceback.print_exc()
        return False
    GLib.idle_add(run)


# Single instance

def _create_mutex(name):
    api = _win32()
    ctypes.set_last_error(0)
    handle = api.CreateMutexW(None, False, name)
    return handle, ctypes.get_last_error()


def claim_instance():
    """Hold the instance mutex and return its release function, or toggle the running copy and return None.

    A copy that is still starting has not opened its control channel yet. It shows the pet itself,
    so a simultaneous launch exits instead of hiding it again.
    """
    handle, error = _create_mutex(MUTEX_NAME)
    if handle and error != ERROR_ALREADY_EXISTS:
        # Not inheritable, so the mutex ends with this process even while child tools keep running.
        return lambda: _win32().CloseHandle(handle)
    if not handle and error != ERROR_ACCESS_DENIED:
        # Orbit still runs; only duplicate launches go undetected.
        print(f'Orbit: could not create the instance mutex (error {error}).', file=sys.stderr)
        return lambda: None
    # ERROR_ACCESS_DENIED: a copy with a different token (for example elevated) owns the name.
    if handle:
        _win32().CloseHandle(handle)
    if not send({'type': 'toggle'}):
        print('Orbit is already running or still starting.', file=sys.stderr)
    return None


# Control channel

def write_control(path, port, token):
    """Publish the port and token atomically. Readers briefly lock the file on Windows, so retry the rename."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f'{path.name}.{os.getpid()}.tmp')
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, 'w', encoding='utf-8') as handle:
        json.dump({'port': port, 'token': token}, handle)
    for attempt in range(10):
        try:
            return os.replace(tmp, path)
        except PermissionError:
            if attempt == 9:
                tmp.unlink(missing_ok=True)
                raise
            time.sleep(.05)


def remove_control(path, token):
    """Delete control.json only while it still names this process's channel."""
    try:
        if json.loads(path.read_text(encoding='utf-8')).get('token') == token:
            path.unlink()
    except (OSError, ValueError, AttributeError):
        pass


def read_control(path=None):
    """Return (port, token) from control.json, or None."""
    try:
        value = json.loads((path or CONTROL_FILE).read_text(encoding='utf-8'))
        port, token = value['port'], value['token']
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if type(port) is not int or not 0 < port < 65536 or not isinstance(token, str):
        return None
    return port, token


def send(message, path=None, timeout=2):
    """Send one request to the running instance. True when it answers ok."""
    control = read_control(path)
    if not control:
        return False
    try:
        with socket.create_connection(('127.0.0.1', control[0]), timeout=timeout) as client:
            client.sendall((json.dumps({**message, 'token': control[1]}) + '\n').encode())
            return client.recv(128).strip() == b'ok'
    except OSError:
        return False


def parse_request(line, token, now_ms):
    """Return the validated request from one JSON line, or None. Summons keep the five-second freshness check."""
    try:
        value = json.loads(line)
    except ValueError:
        return None
    if not isinstance(value, dict) or not isinstance(value.get('token'), str) or not value['token'].isascii():
        return None
    if not secrets.compare_digest(value['token'], token):
        return None
    if value.get('type') == 'toggle':
        return {'type': 'toggle'}
    if value.get('type') != 'summon':
        return None
    try:
        x, y = float(value['x']), float(value['y'])
        if not abs(now_ms - value['time']) <= 5000 or not (math.isfinite(x) and math.isfinite(y)):
            return None
    except (KeyError, TypeError, ValueError):
        return None
    return {'type': 'summon', 'x': x, 'y': y}


class ControlServer:
    """Loopback replacement for the AF_UNIX summon socket. Gio accepts on the main loop, so no thread blocks."""

    def __init__(self, handle, path=None):
        self.handle, self.path, self.token = handle, path or CONTROL_FILE, secrets.token_hex(16)
        self.service = Gio.SocketService.new()
        _ok, bound = self.service.add_address(Gio.InetSocketAddress.new_from_string('127.0.0.1', 0),
                                              Gio.SocketType.STREAM, Gio.SocketProtocol.TCP, None)
        self.port = bound.get_port()
        self.service.connect('incoming', self._incoming)
        self.service.start()
        try:
            write_control(self.path, self.port, self.token)
        except OSError:
            self.close()
            raise

    def close(self):
        self.service.stop()
        self.service.close()
        remove_control(self.path, self.token)

    def _incoming(self, _service, connection, _source):
        _Request(connection, self.answer)  # pending async calls keep it alive until it answers
        return True

    def answer(self, line):
        request = parse_request(line, self.token, time.time() * 1000)
        if not request:
            return b'error: invalid request\n'
        try:
            ok = self.handle(request)
        except Exception:
            traceback.print_exc()
            ok = False
        return b'ok\n' if ok else b'error: could not %s pet\n' % request['type'].encode()


class _Request:
    """Read one line without blocking the main loop, answer it and close. Gives up after two seconds."""

    def __init__(self, connection, answer):
        self.connection, self.answer, self.data = connection, answer, b''
        self.cancellable = Gio.Cancellable()
        self.timer = GLib.timeout_add_seconds(2, self._expire)
        self._read()

    def _read(self):
        self.connection.get_input_stream().read_bytes_async(LINE_LIMIT, GLib.PRIORITY_DEFAULT, self.cancellable,
                                                            self._received)

    def _expire(self):
        self.timer = None
        self.cancellable.cancel()
        return False

    def _received(self, stream, result, *_):
        try:
            chunk = stream.read_bytes_finish(result).get_data() or b''
        except GLib.Error:
            return self._finish(None)
        self.data += chunk
        if chunk and b'\n' not in self.data and len(self.data) < LINE_LIMIT:
            return self._read()
        self._finish(self.answer(self.data.split(b'\n')[0]) if self.data else None)

    def _finish(self, reply):
        if self.timer:
            GLib.source_remove(self.timer)
            self.timer = None
        try:
            if reply:
                self.connection.get_output_stream().write_all(reply, None)
            self.connection.close(None)
        except GLib.Error:
            pass


# Tray and hotkey

def tray_action(lparam):
    """Map a NOTIFYICON_VERSION_4 callback, whose LOWORD(lParam) is the event, to 'activate', 'menu' or None."""
    event = lparam & 0xFFFF
    return 'activate' if event in (NIN_SELECT, NIN_KEYSELECT) else 'menu' if event == WM_CONTEXTMENU else None


def menu_layout(items):
    """AppendMenuW rows. IDs start at 1 because TrackPopupMenu returns 0 when the menu is dismissed."""
    return [(MF_SEPARATOR, 0, None) if item is None else (MF_STRING, index, item[0].replace('&', '&&'))
            for index, item in enumerate(items, 1)]


def tooltip(title, limit=127):
    """szTip holds 127 UTF-16 units plus the terminator."""
    return title.encode('utf-16-le')[:limit * 2].decode('utf-16-le', 'ignore')


def first_hotkey(register):
    """Register the first available shortcut. register(modifiers, key) returns success; returns its name or None."""
    return next((name for name, modifiers, key in HOTKEYS if register(modifiers, key)), None)


class Tray:
    """Notification-area icon with tray.Tray's interface. on_hotkey(x, y) receives the cursor on Win+Y.
    on_end_session() quits Orbit when Windows signs out or shuts down.

    One daemon thread owns the hidden window, the icon and the hotkey, which RegisterHotKey ties to the
    window's thread. Callbacks run on the GTK main loop.
    """

    def __init__(self, title, items, on_activate, on_hotkey=None, on_end_session=None):
        self.title, self.items, self.on_activate, self.on_hotkey = title, items, on_activate, on_hotkey
        self.on_end_session = on_end_session
        self.hwnd = self.icon = self.hotkey = self._error = None
        self._owns_icon, self._retries, self._activated, self._taskbar_created = False, 0, 0.0, 0
        self._ready, self._closed = threading.Event(), threading.Event()
        self._thread = threading.Thread(target=self._run, name='orbit-shell', daemon=True)
        self._thread.start()
        if not self._ready.wait(5) or not self.hwnd:
            raise OSError(f'Could not create the tray window: {self._error}')

    def set_title(self, title):
        self.title = title
        if self.hwnd:
            self._api.PostMessageW(self.hwnd, WM_SETTITLE, 0, 0)

    def close(self):
        """Remove the icon and the hotkey, then end the message thread."""
        self._closed.set()  # Orbit has saved its state, so a waiting WM_ENDSESSION can return
        hwnd, self.hwnd = self.hwnd, None
        if hwnd:
            self._api.PostMessageW(hwnd, WM_CLOSE, 0, 0)
            self._thread.join(2)

    def _run(self):
        try:
            hwnd = self.hwnd = self._create_window()
        except Exception as error:
            hwnd, self._error = None, error
        # Report readiness before the first Shell_NotifyIcon call, which can stall while Explorer is busy.
        self._ready.set()
        if not hwnd:
            return
        api = self._api
        self._show_icon(hwnd)
        msg = wintypes.MSG()
        while api.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            api.TranslateMessage(ctypes.byref(msg))
            api.DispatchMessageW(ctypes.byref(msg))
        if self._owns_icon:
            api.DestroyIcon(self.icon)
        api.UnregisterClassW(self._class.lpszClassName, self._class.hInstance)

    def _create_window(self):
        api = self._api = _win32()
        instance = api.GetModuleHandleW(None)
        name = 'OrbitShell-%x' % id(self)
        self._proc = api.WNDPROC(self._wndproc)
        self._class = api.WNDCLASSW(lpfnWndProc=self._proc, hInstance=instance, lpszClassName=name)
        if not api.RegisterClassW(ctypes.byref(self._class)):
            raise ctypes.WinError(ctypes.get_last_error())
        self._taskbar_created = api.RegisterWindowMessageW('TaskbarCreated')
        # A hidden top-level window: HWND_MESSAGE windows miss the TaskbarCreated broadcast.
        hwnd = api.CreateWindowExW(0, name, 'Orbit', 0, 0, 0, 0, 0, None, None, instance, None)
        if not hwnd:
            raise ctypes.WinError(ctypes.get_last_error())
        # UIPI drops Explorer's broadcast to an elevated Orbit, which would then lose its icon for good.
        api.ChangeWindowMessageFilterEx(hwnd, self._taskbar_created, MSGFLT_ALLOW, None)
        self.icon, self._owns_icon = self._load_icon(api)
        if self.on_hotkey:
            self.hotkey = first_hotkey(lambda modifiers, key: api.RegisterHotKey(hwnd, HOTKEY_ID, modifiers, key))
            print('Orbit: summon shortcut ' + (self.hotkey or 'unavailable; Win+Y and Ctrl+Alt+Y are taken'),
                  file=sys.stderr, flush=True)
        return hwnd

    @staticmethod
    def _load_icon(api):
        try:
            data = (ROOT / 'assets/icons/tray.png').read_bytes()
        except OSError:
            data = b''
        # Vista and later accept PNG-compressed icon bits. Zero sizes keep the image's own size.
        icon = data and api.CreateIconFromResourceEx(ctypes.create_string_buffer(data, len(data)), len(data), True,
                                                     0x00030000, 0, 0, 0)
        return (icon, True) if icon else (api.LoadIconW(None, IDI_APPLICATION), False)

    def _wndproc(self, hwnd, message, wparam, lparam):
        api = self._api
        try:
            if message == WM_TRAY:
                action = tray_action(lparam)
                if action == 'menu':
                    self._menu(hwnd)
                elif action == 'activate' and time.monotonic() - self._activated >= DOUBLE_FIRE:
                    self._activated = time.monotonic()
                    _call(self.on_activate)
                return 0
            if message == WM_HOTKEY:
                point = wintypes.POINT()
                # GTK's default system DPI awareness applies to this thread too, so this matches GDK's space.
                if self.on_hotkey and api.GetCursorPos(ctypes.byref(point)):
                    _call(self.on_hotkey, point.x, point.y)
                return 0
            if message == WM_SETTITLE:
                self._notify(hwnd, NIM_MODIFY)
                return 0
            if message == WM_TIMER and wparam == RETRY_TIMER:
                self._retries += 1
                self._show_icon(hwnd)
                return 0
            if self._taskbar_created and message == self._taskbar_created:
                # Explorer restarted and dropped every notification icon.
                self._retries = 0
                self._show_icon(hwnd)
                return 0
            if message == WM_ENDSESSION and wparam and self.on_end_session:
                # Windows may end the process once its windows answer, and GTK answers before Orbit saves.
                _call(self.on_end_session)
                self._closed.wait(END_SESSION_WAIT)
                return 0
            if message == WM_DESTROY:
                api.KillTimer(hwnd, RETRY_TIMER)
                if self.hotkey:
                    api.UnregisterHotKey(hwnd, HOTKEY_ID)
                self._notify(hwnd, NIM_DELETE)
                api.PostQuitMessage(0)
                return 0
        except Exception:
            traceback.print_exc()
        return api.DefWindowProcW(hwnd, message, wparam, lparam)

    def _notify(self, hwnd, message):
        data = NOTIFYICONDATAW(cbSize=ctypes.sizeof(NOTIFYICONDATAW), hWnd=hwnd, uID=ICON_ID)
        if message in (NIM_ADD, NIM_MODIFY):
            data.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP | NIF_SHOWTIP
            data.uCallbackMessage, data.hIcon, data.szTip = WM_TRAY, self.icon, tooltip(self.title)
        elif message == NIM_SETVERSION:
            data.uVersion = NOTIFYICON_VERSION_4
        return bool(self._api.Shell_NotifyIconW(message, ctypes.byref(data)))

    def _show_icon(self, hwnd):
        # Shell_NotifyIcon can time out while Explorer starts, so retry for about a minute.
        if self._notify(hwnd, NIM_ADD) or self._notify(hwnd, NIM_MODIFY):
            self._notify(hwnd, NIM_SETVERSION)  # required after every NIM_ADD
            self._api.KillTimer(hwnd, RETRY_TIMER)
        elif self._retries < 30:
            self._api.SetTimer(hwnd, RETRY_TIMER, 2000, None)
        else:
            self._api.KillTimer(hwnd, RETRY_TIMER)

    def _menu(self, hwnd):
        api, command = self._api, 0
        menu = api.CreatePopupMenu()
        try:
            for flags, ident, label in menu_layout(self.items):
                api.AppendMenuW(menu, flags, ident, label)
            point = wintypes.POINT()
            api.GetCursorPos(ctypes.byref(point))
            # Without foreground the menu ignores outside clicks; WM_NULL lets it reopen on the next click.
            api.SetForegroundWindow(hwnd)
            command = api.TrackPopupMenu(menu, TPM_RIGHTBUTTON | TPM_BOTTOMALIGN | TPM_NONOTIFY | TPM_RETURNCMD,
                                         point.x, point.y, 0, hwnd, None)
            api.PostMessageW(hwnd, WM_NULL, 0, 0)
        finally:
            api.DestroyMenu(menu)
        if 0 < command <= len(self.items) and self.items[command - 1]:
            _call(self.items[command - 1][1])
