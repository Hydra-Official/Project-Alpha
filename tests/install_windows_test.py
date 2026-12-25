"""The Windows installer, run on Linux with its Windows locations and tools simulated."""
import base64
import contextlib
import io
import json
import os
import pathlib
import shlex
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
sys.path.insert(0, str(ROOT / 'src'))

import install_windows as iw  # noqa: E402
import integration  # noqa: E402
from orbit import host  # noqa: E402


class InstallWindowsTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix='orbit user ')
        self.addCleanup(tmp.cleanup)
        self.home = pathlib.Path(tmp.name)
        self.app = self.home / 'AppData/Local/Orbit/app'
        self.state = self.home / 'AppData/Local/Orbit/state/agent-pet'
        self.programs = self.home / 'AppData/Roaming/Microsoft/Windows/Start Menu/Programs'
        self.start_menu, self.startup = self.programs / 'Orbit.lnk', self.programs / 'Startup/Orbit.lnk'
        self.claude = self.home / '.claude/settings.json'
        manifest = self.state / 'install.json'
        for module in (iw, integration):
            self.enterContext(mock.patch.object(module, 'APP', self.app))
            self.enterContext(mock.patch.object(module, 'MANIFEST', manifest))
            self.enterContext(mock.patch.object(module, 'LEGACY', self.state / 'portable-install.json'))
        self.enterContext(mock.patch.object(integration, 'HOME', self.home))
        self.enterContext(mock.patch.object(iw, 'START_MENU', self.start_menu))
        self.enterContext(mock.patch.object(iw, 'STARTUP', self.startup))
        self.enterContext(mock.patch.object(iw, 'PYTHONW', 'C:/msys64/ucrt64/bin/pythonw.exe'))
        self.enterContext(mock.patch.object(iw, 'check_runtime'))
        self.enterContext(mock.patch.object(iw, 'make_shortcut', side_effect=self.shortcut))
        self.popen = self.enterContext(mock.patch.object(iw.subprocess, 'Popen'))
        self.enterContext(mock.patch.dict(os.environ, CLAUDE_CONFIG_DIR=str(self.claude.parent)))
        self.manifest = manifest
        self.enterContext(contextlib.redirect_stdout(io.StringIO()))

    def shortcut(self, link):
        link.parent.mkdir(parents=True, exist_ok=True)
        link.write_bytes(b'L\0\0\0' + str(iw.APP / 'orbit.pyw').encode('utf-16-le'))

    def record(self):
        return json.loads(self.manifest.read_text(encoding='utf-8'))

    def test_install_update_and_uninstall_keep_user_state(self):
        self.state.mkdir(parents=True)
        notes = self.state / 'quick-notes.json'
        notes.write_text('my notes')
        iw.main(['--no-start'])
        self.assertTrue((self.app / '.orbit-installed').is_file())
        for name in ('orbit.pyw', 'src/orbit/host.py', 'scripts/emit.py', 'scripts/install_windows.py', 'assets/icons/tray.png'):
            self.assertTrue((self.app / name).is_file(), name)
        self.assertEqual(struct.unpack('<HHH', (self.app / 'orbit.ico').read_bytes()[:6])[:2], (0, 1))
        self.assertFalse(list(self.app.rglob('*.pyc')))
        self.assertTrue(self.start_menu.is_file() and self.startup.is_file())
        self.assertEqual(self.record()['shortcuts'], [str(self.start_menu), str(self.startup)])
        self.assertTrue(self.record()['autostart'])
        self.popen.assert_not_called()

        sentinel = self.app / 'previous-release'
        sentinel.touch()
        iw.main([])
        self.assertFalse(sentinel.exists())
        # Explorer starts Orbit from its shortcut, so Orbit never inherits the MSYS2 shell's environment.
        self.assertEqual(self.popen.call_args.args[0], [iw.native(iw.EXPLORER), iw.native(self.start_menu)])
        self.assertNotIn('env', self.popen.call_args.kwargs)
        self.assertEqual(self.popen.call_args.kwargs['stdout'], subprocess.DEVNULL)

        iw.main(['--no-start', '--no-autostart'])
        self.assertFalse(self.startup.exists())
        self.assertTrue(self.start_menu.is_file())
        iw.main(['--no-start'])
        self.assertFalse(self.startup.exists(), 'autostart choice is remembered')
        iw.main(['--no-start', '--autostart'])
        self.assertTrue(self.startup.is_file())

        iw.uninstall_main([])
        self.assertFalse(self.app.exists())
        self.assertFalse(self.start_menu.exists() or self.startup.exists())
        self.assertFalse(self.manifest.exists())
        self.assertEqual(notes.read_text(), 'my notes')
        self.assertFalse(list(self.app.parent.glob('.install-*')))
        iw.uninstall_main([])

    def test_shortcuts_recorded_in_an_older_folder_are_removed(self):
        # The reverted port hardcoded %APPDATA%. A redirected Start menu leaves that copy behind.
        old = self.home / 'Old Start Menu/Programs/Orbit.lnk'
        iw.main(['--no-start'])
        self.shortcut(old)
        self.manifest.write_text(json.dumps({**self.record(), 'shortcuts': [str(old)]}), encoding='utf-8')
        iw.main(['--no-start'])
        self.assertFalse(old.exists())
        self.assertTrue(self.start_menu.is_file())
        self.shortcut(old)
        self.manifest.write_text(json.dumps({**self.record(), 'shortcuts': [str(old)]}), encoding='utf-8')
        iw.uninstall_main([])
        self.assertFalse(old.exists() or self.start_menu.exists() or self.startup.exists())

    def test_check_writes_nothing(self):
        iw.main(['--check'])
        self.assertFalse(self.app.parent.exists())
        self.assertFalse(self.state.exists())
        self.assertFalse(self.start_menu.exists())

    def test_running_orbit_blocks_install_and_uninstall(self):
        iw.main(['--no-start'])
        with mock.patch.object(iw, 'running', return_value=True):
            with self.assertRaisesRegex(RuntimeError, 'Quit it from the tray'):
                iw.main(['--no-start'])
            with self.assertRaisesRegex(RuntimeError, 'Quit it from the tray'):
                iw.uninstall_main([])
        self.assertTrue(self.app.is_dir())
        self.assertTrue(self.manifest.is_file())

    def test_foreign_folder_and_shortcut_are_left_alone(self):
        self.app.mkdir(parents=True)
        (self.app / 'mine.txt').write_text('keep')
        with self.assertRaisesRegex(ValueError, 'is not an Orbit installation'):
            iw.main(['--no-start'])
        self.assertEqual((self.app / 'mine.txt').read_text(), 'keep')
        (self.app / 'mine.txt').unlink()
        self.app.rmdir()
        self.start_menu.parent.mkdir(parents=True)
        self.start_menu.write_bytes(b'someone else')
        with self.assertRaisesRegex(ValueError, 'Another shortcut'):
            iw.main(['--no-start'])
        self.assertEqual(self.start_menu.read_bytes(), b'someone else')
        self.assertFalse(self.app.exists())

    def test_failed_shortcut_restores_the_previous_installation(self):
        iw.main(['--no-start', '--no-autostart'])
        sentinel = self.app / 'previous-release'
        sentinel.touch()
        before, record = self.start_menu.read_bytes(), self.record()

        def fail(link):
            if link == self.startup:
                raise RuntimeError('COM failed')
            self.shortcut(link)
        iw.make_shortcut.side_effect = fail
        with self.assertRaisesRegex(RuntimeError, 'COM failed'):
            iw.main(['--no-start', '--autostart', '--hooks'])
        self.assertTrue(sentinel.is_file())
        self.assertEqual(self.start_menu.read_bytes(), before)
        self.assertFalse(self.startup.exists())
        self.assertEqual(self.record(), record)
        self.assertFalse(self.claude.exists())

    def test_windows_hooks_run_python_directly_and_replace_older_forms(self):
        python = 'C:/msys64/ucrt64/bin/python.exe'
        emit = self.app / 'scripts/emit.py'
        old_root = self.home / 'Old Checkout'
        other = {'type': 'command', 'command': 'other-command'}
        older = [{'type': 'command', 'command': shlex.join(['python3', str(old_root / 'scripts/emit.py'), 'claude', 'done'])},
                 {'type': 'command', 'command': '"%s" "%s" claude done' % (python, str(emit).upper())},
                 {'type': 'command', 'command': python, 'args': [str(emit), 'claude', 'done']}]
        self.claude.parent.mkdir(parents=True)
        self.claude.write_text(json.dumps({'hooks': {'Stop': [{'hooks': [*older, other]}]}}))
        with mock.patch.object(integration, 'WINDOWS', True), mock.patch.object(integration, 'PYTHON', python):
            edits = integration.hook_edits({'root': str(old_root)}, True)
            settings = json.loads(edits[self.claude.resolve()])
            stop = settings['hooks']['Stop']
            self.assertEqual(stop[0]['hooks'], [other])
            self.assertEqual(stop[1]['hooks'], [{'type': 'command', 'command': python, 'args': [str(emit), 'claude', 'done'], 'timeout': 3}])
            agy = json.loads(edits[(self.home / '.gemini/config/hooks.json').resolve()])['orbit-agent-pet']
            self.assertEqual(agy['Stop'][0]['command'], '"%s" "%s" antigravity done' % (python, emit.as_posix()))
            self.claude.write_text(json.dumps(settings))
            removed = json.loads(integration.hook_edits({'root': str(self.app)}, False)[self.claude.resolve()])
            self.assertEqual(removed, {'hooks': {'Stop': [{'hooks': [other]}]}})

    def test_linux_hook_command_is_unchanged(self):
        with mock.patch.object(integration, 'WINDOWS', False), mock.patch.object(integration, 'PYTHON', 'python3'):
            command = integration.hook_edits({}, True)[integration.hook_paths({})[0]]
        stop = json.loads(command)['hooks']['Stop'][-1]['hooks'][0]['command']
        self.assertEqual(stop, shlex.join(['python3', str(self.app / 'scripts/emit.py'), 'claude', 'done']))


class HelpersTest(unittest.TestCase):
    def test_ico_embeds_png_frames(self):
        data = iw.ico([(16, b'png-a'), (256, b'png-bb')])
        self.assertEqual(struct.unpack('<HHH', data[:6]), (0, 1, 2))
        first = struct.unpack('<BBBBHHII', data[6:22])
        second = struct.unpack('<BBBBHHII', data[22:38])
        self.assertEqual((first[0], first[6], data[first[7]:first[7] + first[6]]), (16, 5, b'png-a'))
        self.assertEqual((second[0], data[second[7]:]), (0, b'png-bb'))

    def make(self, link, app, result=0, write=b'L link'):
        def run(argv, **kwargs):
            if write:
                pathlib.Path(kwargs['env']['ORBIT_LINK']).write_bytes(write)
            return subprocess.CompletedProcess(argv, result, '', 'COM failed')
        with mock.patch.object(iw, 'APP', app), mock.patch.object(iw, 'powershell', return_value='powershell.exe'), \
             mock.patch.object(iw.subprocess, 'run', side_effect=run) as call, \
             mock.patch.object(iw, 'PYTHONW', 'C:/Py/pythonw.exe'), mock.patch.object(iw.host, 'WINDOWS', False):
            iw.make_shortcut(link)
        return call.call_args.args[0], call.call_args.kwargs['env']

    def test_shortcut_paths_reach_powershell_only_through_the_environment(self):
        with tempfile.TemporaryDirectory() as tmp:
            link = pathlib.Path(tmp) / "O'Brien; $(calc)/Orbit.lnk"
            app = pathlib.Path(tmp) / 'App Data/Orbit/app'
            argv, env = self.make(link, app)
            self.assertEqual(link.read_bytes(), b'L link')
            self.assertEqual([path.name for path in link.parent.iterdir()], ['Orbit.lnk'], 'the draft is renamed')
        script = base64.b64decode(argv[argv.index('-EncodedCommand') + 1]).decode('utf-16-le')
        self.assertEqual(script, iw.SHORTCUT)
        self.assertNotIn(tmp, ' '.join(argv))
        self.assertNotIn('-ExecutionPolicy', argv)
        draft = pathlib.Path(env['ORBIT_LINK'])
        self.assertEqual((draft.parent, draft.suffix), (link.parent, '.lnk'))
        self.assertEqual(env['ORBIT_TARGET'], 'C:/Py/pythonw.exe')
        self.assertEqual(env['ORBIT_ARGUMENTS'], subprocess.list2cmdline(['-X', 'utf8', str(app / 'orbit.pyw')]))
        self.assertEqual(env['ORBIT_ICON'], str(app / 'orbit.ico'))

    def test_failed_shortcut_keeps_the_previous_one(self):
        with tempfile.TemporaryDirectory() as tmp:
            link = pathlib.Path(tmp) / 'Orbit.lnk'
            link.write_bytes(b'previous')
            for result, write in ((1, b'half written'), (0, None)):
                with self.subTest(result=result), self.assertRaisesRegex(RuntimeError, 'Could not create'):
                    self.make(link, pathlib.Path(tmp) / 'app', result, write)
                self.assertEqual(link.read_bytes(), b'previous')
                self.assertEqual([path.name for path in link.parent.iterdir()], ['Orbit.lnk'])

    def test_empty_link_is_a_shell_link_header(self):
        self.assertEqual(len(iw.EMPTY_LINK), 80)
        self.assertEqual(struct.unpack('<I', iw.EMPTY_LINK[:4])[0], 0x4C)
        self.assertEqual(iw.EMPTY_LINK[4:20].hex(), '0114020000000000c000000000000046')
        self.assertEqual(struct.unpack('<I', iw.EMPTY_LINK[60:64])[0], 1)  # SW_SHOWNORMAL

    @unittest.skipUnless(sys.platform == 'win32', 'needs the Windows shell')
    def test_real_shortcut_keeps_names_outside_the_code_page(self):
        # WScript.Shell failed here: it saves through the ANSI code page, so 李 and Ł became '?' or 'L'.
        with tempfile.TemporaryDirectory() as tmp:
            link = pathlib.Path(tmp) / 'Start Menu 李Ł/Orbit.lnk'
            app = pathlib.Path(tmp) / "Kim Lée 李 O'Brien/Orbit/app"
            with mock.patch.object(iw, 'APP', app):
                iw.make_shortcut(link)
                self.assertTrue(iw.owns_shortcut(link, {}))
            data = link.read_bytes()
            self.assertIn(pathlib.Path(iw.PYTHONW).name.encode('utf-16-le'), data)
            self.assertEqual([path.name for path in link.parent.iterdir()], ['Orbit.lnk'])

    def test_owned_shortcuts_match_either_slash(self):
        with tempfile.TemporaryDirectory() as tmp:
            app, link = pathlib.PureWindowsPath('C:/Users/Kim Lee/AppData/Local/Orbit/app'), pathlib.Path(tmp, 'Orbit.lnk')
            for written in ('C:\\Users\\Kim Lee\\AppData\\Local\\Orbit\\app\\orbit.pyw',
                            'C:/Users/Kim Lee/AppData/Local/Orbit/app/orbit.pyw'):
                link.write_bytes(b'L\0' + written.encode('utf-16-le'))
                for windows in (True, False):
                    with self.subTest(written=written, windows=windows), mock.patch.object(iw, 'APP', app), \
                         mock.patch.object(iw.host, 'WINDOWS', windows):
                        self.assertTrue(iw.owns_shortcut(link, {}))
            link.write_bytes(b'someone else')
            self.assertFalse(iw.owns_shortcut(link, {}))
            self.assertTrue(iw.owns_shortcut(link, {'shortcuts': [str(link)]}))

    def test_native_paths_use_backslashes_only_on_windows(self):
        with mock.patch.object(iw.host, 'WINDOWS', True):
            self.assertEqual(iw.native('C:/Users/Kim Lee/Orbit.lnk'), 'C:\\Users\\Kim Lee\\Orbit.lnk')
        with mock.patch.object(iw.host, 'WINDOWS', False):
            self.assertEqual(iw.native('/home/kim/Orbit.lnk'), '/home/kim/Orbit.lnk')

    def test_start_menu_folders_come_from_the_shell(self):
        self.assertEqual(iw.START_MENU.name, 'Orbit.lnk')
        self.assertEqual(iw.STARTUP.name, 'Orbit.lnk')
        with mock.patch.object(iw.host, 'WINDOWS', False):
            self.assertEqual(iw.known_folder(iw.FOLDERID_PROGRAMS, 'fallback'), 'fallback')
        if sys.platform == 'win32':
            self.assertEqual(iw.known_folder('12345678-1234-1234-1234-123456789abc', 'fallback'), 'fallback')
            self.assertTrue(iw.known_folder(iw.FOLDERID_STARTUP, None).is_dir())
            self.assertEqual(iw.STARTUP.parent, iw.known_folder(iw.FOLDERID_STARTUP, None))

    def test_python_org_python_points_to_msys2(self):
        with mock.patch.object(iw.host, 'WINDOWS', True), mock.patch.object(iw.sysconfig, 'get_platform', return_value='win-amd64'), \
             mock.patch.object(iw.subprocess, 'run') as run:
            with self.assertRaises(RuntimeError) as error:
                iw.check_runtime()
        message = str(error.exception)
        self.assertIn('MSYS2 UCRT64 Python', message)
        self.assertIn('pacman -S --needed mingw-w64-ucrt-x86_64-python mingw-w64-ucrt-x86_64-gtk4', message)
        self.assertIn('C:\\msys64\\ucrt64\\bin\\python.exe install.py', message)
        run.assert_not_called()

    def test_windows_terminal_alias_counts_outside_path(self):
        # The MSYS2 shell leaves WindowsApps off PATH, so which() misses wt's App Execution Alias.
        ok = subprocess.CompletedProcess([], 0, '', '')
        with tempfile.TemporaryDirectory() as tmp:
            alias = pathlib.Path(tmp, 'Microsoft/WindowsApps/wt.exe')
            alias.parent.mkdir(parents=True)
            alias.write_bytes(b'')
            with mock.patch.dict(os.environ, LOCALAPPDATA=tmp), mock.patch.object(iw.subprocess, 'run', return_value=ok), \
                 mock.patch.object(iw.sysconfig, 'get_platform', return_value='mingw_x86_64_ucrt_gnu'), \
                 mock.patch.object(iw.terminal_windows.shutil, 'which', return_value=None), \
                 contextlib.redirect_stdout(io.StringIO()) as out:
                iw.check_runtime()
                self.assertNotIn('Windows Terminal', out.getvalue())
                alias.unlink()
                iw.check_runtime()
                self.assertIn('Install Windows Terminal', out.getvalue())

    def test_missing_gtk_names_the_msys2_packages(self):
        failed = subprocess.CompletedProcess([], 1, '', "ValueError: Namespace Gtk not available")
        with mock.patch.object(iw.subprocess, 'run', return_value=failed) as run, \
             mock.patch.object(iw.sysconfig, 'get_platform', return_value='mingw_x86_64_ucrt_gnu'), \
             mock.patch.object(host, 'NO_WINDOW', {'creationflags': 0x08000000}), \
             mock.patch.object(iw.host, 'NO_WINDOW', {'creationflags': 0x08000000}):
            with self.assertRaises(RuntimeError) as error:
                iw.check_runtime()
        self.assertIn('pacman -S --needed mingw-w64-ucrt-x86_64-gtk4 mingw-w64-ucrt-x86_64-python-gobject', str(error.exception))
        self.assertIn('Namespace Gtk not available', str(error.exception))
        self.assertEqual(run.call_args.args[0][:4], [sys.executable, '-X', 'utf8', '-B'])
        self.assertEqual(run.call_args.kwargs['creationflags'], 0x08000000)

    def test_running_is_false_off_windows(self):
        self.assertFalse(iw.running())


class LauncherTest(unittest.TestCase):
    def test_help_runs_without_gtk(self):
        result = subprocess.run([sys.executable, str(ROOT / 'orbit.pyw'), '--help'], capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('Usage: orbit.pyw', result.stdout)

    def test_hook_writes_utf8_events_to_the_state_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            payload = json.dumps({'session_id': 's1', 'cwd': '/w/proj', 'prompt': 'Fix café ✓'}, ensure_ascii=False).encode()
            result = subprocess.run([sys.executable, '-I', str(ROOT / 'scripts/emit.py'), 'claude', 'working'], input=payload,
                                    capture_output=True, env=dict(os.environ, XDG_STATE_HOME=tmp), timeout=20)
            self.assertEqual(result.stdout.strip(), b'{}')
            event = json.loads(next(pathlib.Path(tmp, 'agent-pet/events').glob('*.json')).read_text(encoding='utf-8'))
        self.assertEqual(event['title'], 'Fix café ✓')


if __name__ == '__main__':
    unittest.main()
