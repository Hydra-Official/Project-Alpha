import os
import pathlib
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / 'src'))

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


if __name__ == '__main__':
    unittest.main()
