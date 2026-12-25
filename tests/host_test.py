import contextlib
import importlib.machinery
import importlib.util
import io
import os
import pathlib
import sys
import tempfile
import types
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))

from orbit import host  # noqa: E402

NPM_SHIM = r'''@ECHO off
GOTO start
:find_dp0
SET dp0=%~dp0
EXIT /b
:start
SETLOCAL
CALL :find_dp0

IF EXIST "%dp0%\node.exe" (
  SET "_prog=%dp0%\node.exe"
) ELSE (
  SET "_prog=node"
  SET PATHEXT=%PATHEXT:;.JS;=;%
)

endLocal & goto #_undefined_# 2>NUL || title %COMSPEC% & "%_prog%"  "%dp0%\node_modules\@openai\codex\bin\codex.js" %*
'''


class StateHomeTest(unittest.TestCase):
    def test_xdg_state_home_wins_on_every_platform(self):
        for windows in (False, True):
            with (mock.patch.object(host, 'WINDOWS', windows),
                  mock.patch.dict(os.environ, XDG_STATE_HOME='/x/state', LOCALAPPDATA='/x/local')):
                self.assertEqual(host.state_home(), pathlib.Path('/x/state'))

    def test_windows_uses_local_app_data(self):
        with mock.patch.object(host, 'WINDOWS', True), mock.patch.dict(os.environ, LOCALAPPDATA='/x/local'):
            os.environ.pop('XDG_STATE_HOME', None)
            self.assertEqual(host.state_home(), pathlib.Path('/x/local/Orbit/state'))

    def test_empty_xdg_state_home_counts_as_unset(self):
        # An empty value must not resolve to the current directory.
        with mock.patch.dict(os.environ, XDG_STATE_HOME='', LOCALAPPDATA='/x/local'):
            with mock.patch.object(host, 'WINDOWS', True):
                self.assertEqual(host.state_home(), pathlib.Path('/x/local/Orbit/state'))
            with mock.patch.object(host, 'WINDOWS', False):
                self.assertEqual(host.state_home(), pathlib.Path.home() / '.local/state')

    def test_linux_default_is_unchanged(self):
        with mock.patch.object(host, 'WINDOWS', False), mock.patch.dict(os.environ, LOCALAPPDATA='/x/local'):
            os.environ.pop('XDG_STATE_HOME', None)
            self.assertEqual(host.state_home(), pathlib.Path.home() / '.local/state')


class CommandTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.bin = pathlib.Path(tmp.name)

    def shim(self, text, name='codex.cmd'):
        path = self.bin / name
        path.write_text(text)
        return path

    def resolve(self, found):
        with mock.patch.object(host, 'WINDOWS', True), \
             mock.patch.object(host.shutil, 'which', side_effect=lambda n: {'codex': str(found), 'node': '/usr/bin/node'}.get(n)):
            return host.command('codex')

    def test_linux_and_exe_paths_are_used_directly(self):
        with mock.patch.object(host, 'WINDOWS', False), mock.patch.object(host.shutil, 'which', return_value='/bin/codex'):
            self.assertEqual(host.command('codex'), ['/bin/codex'])
        self.assertEqual(self.resolve(self.bin / 'codex.exe'), [str(self.bin / 'codex.exe')])

    def test_missing_command(self):
        with mock.patch.object(host.shutil, 'which', return_value=None):
            self.assertIsNone(host.command('codex'))

    def test_npm_shim_runs_node_script_without_cmd(self):
        script = self.bin / 'node_modules/@openai/codex/bin/codex.js'
        script.parent.mkdir(parents=True)
        script.touch()
        shim = self.shim(NPM_SHIM)
        self.assertEqual(self.resolve(shim), ['/usr/bin/node', str(script)])
        (self.bin / 'node.exe').touch()
        self.assertEqual(self.resolve(shim), [str(self.bin / 'node.exe'), str(script)])

    def test_shim_that_targets_an_executable(self):
        exe = self.bin / 'tools/agy.exe'
        exe.parent.mkdir()
        exe.touch()
        self.assertEqual(self.resolve(self.shim('@"%~dp0\\tools\\agy.exe" %*\r\n')), [str(exe)])

    def test_unreadable_or_unknown_shims_are_unavailable(self):
        self.assertIsNone(self.resolve(self.shim('@echo off\r\nsomething %*\r\n')))
        self.assertIsNone(self.resolve(self.shim('@"%~dp0\\missing.js" %*\r\n')))
        self.assertIsNone(self.resolve(self.bin / 'absent.cmd'))


class LauncherTest(unittest.TestCase):
    @staticmethod
    def launcher():
        loader = importlib.machinery.SourceFileLoader('orbit_launcher', str(ROOT / 'orbit.pyw'))
        launcher = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
        loader.exec_module(launcher)
        return launcher

    def log_after_launch(self, held):
        """orbit.log's size after a launch finds a 2 MiB log, held open by a running copy or not."""
        with tempfile.TemporaryDirectory() as state:
            log = pathlib.Path(state) / 'orbit.log'
            log.write_bytes(b'x' * (2 << 20))
            with open(log, 'ab') if held else contextlib.nullcontext(), \
                    mock.patch('orbit.paths.STATE_DIR', pathlib.Path(state)), mock.patch('faulthandler.enable'), \
                    mock.patch.object(sys, 'stdout', io.StringIO()), mock.patch.object(sys, 'stderr', io.StringIO()):
                self.launcher()._log()
                sys.stdout.close()
            return log.stat().st_size

    def test_large_log_starts_over(self):
        self.assertEqual(self.log_after_launch(held=False), 0)

    @unittest.skipUnless(sys.platform == 'win32', 'Windows refuses to delete an open file')
    def test_toggle_launch_keeps_the_running_copys_log(self):
        self.assertEqual(self.log_after_launch(held=True), 2 << 20)

    def renderer(self, platform, **env):
        """GSK_RENDERER as orbit.pyw leaves it when it imports orbit.app, which initializes GTK."""
        seen = []

        def imported(name):  # module __getattr__, reached by `from orbit.app import main`
            if name != 'main':  # the import system also probes names such as __path__
                raise AttributeError(name)
            seen.append(os.environ.get('GSK_RENDERER'))
            return lambda: 0
        fake = types.ModuleType('orbit.app')
        fake.__getattr__ = imported
        with mock.patch.object(sys, 'platform', platform), mock.patch.dict(os.environ, env), \
                mock.patch.dict(sys.modules, {'orbit.app': fake}), mock.patch.object(sys, 'argv', ['orbit.pyw']), \
                mock.patch.object(sys, 'path', list(sys.path)), mock.patch.object(sys, 'dont_write_bytecode', True):
            if not env:
                os.environ.pop('GSK_RENDERER', None)
            launcher = self.launcher()
            launcher._log = lambda: None  # never send the test run's output into real state
            self.assertEqual(launcher.main(), 0)
        return seen

    def test_windows_renders_with_cairo_unless_overridden(self):
        self.assertEqual(self.renderer('win32'), ['cairo'])  # GL draws the transparent overlay black
        self.assertEqual(self.renderer('win32', GSK_RENDERER='gl'), ['gl'])
        self.assertEqual(self.renderer('linux'), [None])


if __name__ == '__main__':
    unittest.main()
