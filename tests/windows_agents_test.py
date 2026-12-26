"""Windows branches of message dispatch, usage readers and the process scan, simulated on Linux."""
import hashlib
import importlib.util
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / 'src'))
if 'orbit.paths' not in sys.modules:
    os.environ['XDG_STATE_HOME'] = tempfile.mkdtemp()  # a standalone run must not touch real state

from orbit import activity, desktop_ipc, host, paths, tasks, usage  # noqa: E402
from orbit.store import Store  # noqa: E402

NO_WINDOW = {'creationflags': 0x08000000}
NODE = ['C:\\npm\\node.exe', 'C:\\npm\\node_modules\\@openai\\codex\\bin\\codex.js']
# cmd.exe would treat & | % as syntax and Windows Terminal would split on ;
PROMPT = 'Fix "auth" & run calc.exe; echo %PATH% | more'
TASKLIST = '\r\n'.join([
    '"System Idle Process","0","Services","0","8 K"',
    '"claude.exe","4120","Console","1","120,404 K"',
    '"Codex.EXE","5528","Console","1","48,100 K"',
    '"ChatGPT.exe","812","Console","1","1,200 K"',
    '"node.exe","77","Console","1","50,000 K"',
]) + '\r\n'


class WindowsCase(unittest.TestCase):
    def setUp(self):
        self.enterContext(mock.patch.object(host, 'WINDOWS', True))
        self.enterContext(mock.patch.object(host, 'NO_WINDOW', NO_WINDOW))

    def assertHidden(self, call):
        self.assertEqual(call.kwargs['creationflags'], NO_WINDOW['creationflags'])
        self.assertEqual(call.kwargs['encoding'], 'utf-8')


class TasksTest(WindowsCase):
    def setUp(self):
        super().setUp()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cwd, self.store = tmp.name, Store()
        self.command = self.enterContext(mock.patch.object(host, 'command', return_value=NODE))
        self.run = self.enterContext(mock.patch.object(tasks.subprocess, 'run'))
        self.popen = self.enterContext(mock.patch.object(tasks.subprocess, 'Popen'))
        self.console = self.enterContext(mock.patch.object(host, 'new_console'))

    def threads(self, **extra):
        thread = {'id': 'thread-1', 'name': 'Login fix', 'path': self.cwd, **extra}
        return mock.patch.object(tasks, 'open_threads', return_value=[thread])

    def test_thread_discovery_uses_this_interpreter_without_a_console(self):
        self.run.return_value.stdout = json.dumps([{'id': 'a', 'name': 'Task', 'path': 'C:\\work'}])
        self.assertEqual(tasks.open_threads('claude', self.store), [{'id': 'a', 'name': 'Task', 'path': 'C:\\work'}])
        self.assertEqual(self.run.call_args.args[0], [sys.executable, str(tasks.ROOT / 'scripts/threads.py'), 'claude'])
        self.assertHidden(self.run.call_args)

    def test_missing_cli_is_unavailable(self):
        self.command.return_value = None
        with self.threads():
            self.assertEqual(tasks.start_task('claude', PROMPT, 'thread-1', self.store, None),
                             (False, 'claude is not installed or is missing from PATH'))
        self.command.assert_called_once_with('claude')
        self.popen.assert_not_called()

    def test_print_runs_pass_the_prompt_as_one_argument(self):
        self.popen.return_value.communicate.return_value = ('Done.', '')
        self.popen.return_value.returncode = 0
        cases = (('claude', ['--resume', 'thread-1', '--print', PROMPT]),
                 ('antigravity', ['--conversation', 'thread-1', '--project', 'p1', '--print', PROMPT]))
        for provider, args in cases:
            with self.subTest(provider), self.threads(project='p1'):
                finished, events = threading.Event(), []
                ok = tasks.start_task(provider, PROMPT, 'thread-1', self.store, lambda e: (events.append(e), finished.set()))
                self.assertEqual(ok, (True, 'Continuing Login fix'))
                self.assertTrue(finished.wait(5))
                self.assertEqual(self.popen.call_args.args[0], [*NODE, *args])
                self.assertEqual(self.popen.call_args.kwargs['cwd'], self.cwd)
                self.assertHidden(self.popen.call_args)
                self.assertEqual((events[0]['status'], events[0]['activity']), ('done', 'Done.'))

    def test_proc_is_never_read(self):
        with mock.patch.object(tasks.os, 'listdir', side_effect=FileNotFoundError('/proc')):
            self.assertFalse(tasks._codex_thread_in_terminal({'id': 'thread-1'}))

    def test_codex_resume_opens_a_console_with_argv(self):
        with self.threads():
            self.assertEqual(tasks.start_task('codex-cli', PROMPT, 'thread-1', self.store, None),
                             (True, 'Opened Login fix in a terminal'))
        self.console.assert_called_once_with([*NODE, 'resume', 'thread-1', PROMPT], self.cwd)
        self.command.assert_called_once_with('codex')
        self.run.assert_not_called()
        self.popen.assert_not_called()

    def test_codex_resume_failure(self):
        self.console.side_effect = OSError
        with self.threads():
            self.assertEqual(tasks.start_task('codex-cli', PROMPT, 'thread-1', self.store, None), (False, 'Could not reopen Login fix'))

    def test_codex_desktop_is_refused_before_anything_starts(self):
        with mock.patch.object(tasks, 'open_threads') as threads:
            self.assertEqual(tasks.start_task('codex-desktop', PROMPT, 'thread-1', self.store, None), (False, desktop_ipc.UNSUPPORTED))
        threads.assert_not_called()
        self.command.assert_not_called()
        self.popen.assert_not_called()
        self.assertIn('Windows', desktop_ipc.UNSUPPORTED)

    def test_desktop_bridge_raises_runtime_error(self):
        with mock.patch.object(desktop_ipc.socket, 'socket') as sock:
            with self.assertRaisesRegex(RuntimeError, 'Windows'):
                desktop_ipc.send_desktop_message('00000000-0000-0000-0000-000000000000', PROMPT)
        sock.assert_not_called()


class LinuxTasksTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cwd = tmp.name
        self.enterContext(mock.patch.object(host, 'WINDOWS', False))
        self.enterContext(mock.patch.object(host, 'NO_WINDOW', {}))
        self.enterContext(mock.patch.object(host, 'command', return_value=['/usr/bin/codex']))
        self.enterContext(mock.patch.object(tasks, 'open_threads', return_value=[{'id': 'thread-1', 'name': 'Login fix', 'path': self.cwd}]))
        self.which = self.enterContext(mock.patch.object(tasks.shutil, 'which', return_value='/usr/bin/kitty'))
        self.popen = self.enterContext(mock.patch.object(tasks.subprocess, 'Popen'))
        self.console = self.enterContext(mock.patch.object(host, 'new_console'))

    def test_codex_resume_still_opens_kitty(self):
        with mock.patch.object(tasks, '_codex_thread_in_terminal', return_value=False):
            self.assertEqual(tasks.start_task('codex-cli', PROMPT, 'thread-1', Store(), None), (True, 'Opened Login fix in a terminal'))
            self.which.return_value = None
            self.assertEqual(tasks.start_task('codex-cli', PROMPT, 'thread-1', Store(), None),
                             (False, 'Install kitty to reopen this conversation'))
        self.popen.assert_called_once_with(
            ['/usr/bin/kitty', '--directory', self.cwd, '--title', 'Login fix', '/usr/bin/codex', 'resume', 'thread-1', PROMPT],
            cwd=self.cwd, start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.console.assert_not_called()

    def test_running_codex_thread_is_queued(self):
        with mock.patch.object(tasks, '_codex_thread_in_terminal', return_value=True), \
             mock.patch.object(tasks.subprocess, 'run') as run:
            run.return_value.returncode = 0
            self.assertEqual(tasks.start_task('codex-cli', PROMPT, 'thread-1', Store(), None), (True, 'Message queued for Login fix'))
        self.assertEqual(run.call_args.args[0], ['/usr/bin/codex', 'queue', '--thread', 'thread-1', '--message', PROMPT])
        self.assertNotIn('creationflags', run.call_args.kwargs)


class UsageTest(WindowsCase):
    def test_agy_usage_runs_the_resolved_cli(self):
        payload = {'status': 'SUCCESS', 'command': {'data': {'groups': [
            {'name': 'Gemini', 'buckets': [{'name': 'Pro', 'remaining_fraction': .4, 'reset_in_seconds': 3600}]}]}}}
        with mock.patch.object(host, 'command', return_value=['C:\\agy\\agy.exe']), \
             mock.patch.object(usage.subprocess, 'run') as run:
            run.side_effect = lambda *_, stdout, **__: stdout.write(json.dumps(payload).encode())
            result = usage.agy_usage()
        self.assertEqual([(w['label'], w['remaining']) for w in result['windows']], [('Gemini · Pro', 40)])
        self.assertEqual(run.call_args.args[0], ['C:\\agy\\agy.exe', '-p', '/usage', '--output-format', 'json'])
        self.assertEqual(run.call_args.kwargs['creationflags'], NO_WINDOW['creationflags'])

    def test_codex_app_server_runs_the_resolved_cli(self):
        child = mock.Mock()
        limits = {'primary': {'usedPercent': 30, 'resetsAt': 1900000000, 'windowDurationMins': 300}}
        child.stdout = iter([json.dumps({'id': 1, 'result': {}}) + '\n', json.dumps({'id': 2, 'result': {'rateLimits': limits}}) + '\n'])
        with mock.patch.object(host, 'command', return_value=NODE), \
             mock.patch.object(usage.subprocess, 'Popen', return_value=child) as popen:
            result = usage.codex_usage()
        self.assertEqual(result['windows'], [{'label': 'Session', 'remaining': 70, 'reset': 1900000000000, 'minutes': 300}])
        self.assertEqual(popen.call_args.args[0], [*NODE, 'app-server', '--stdio'])
        self.assertHidden(popen.call_args)
        sent = [json.loads(call.args[0]).get('method') for call in child.stdin.write.call_args_list]
        self.assertEqual(sent, ['initialize', 'initialized', 'account/rateLimits/read'])
        child.kill.assert_called()

    def test_codex_deadline_does_not_wait_for_end_of_file(self):
        # The app-server's git helpers inherit its stdout, so the pipe can stay open after the server exits.
        child, release = mock.Mock(), threading.Event()
        self.addCleanup(release.set)

        def held():
            release.wait()
            yield from ()
        child.stdout = held()
        with mock.patch.object(host, 'command', return_value=NODE), \
             mock.patch.object(usage.subprocess, 'Popen', return_value=child):
            start = time.monotonic()
            with self.assertRaisesRegex(RuntimeError, '^Codex quota refresh failed$'):
                usage.codex_usage(timeout=.2)
        self.assertLess(time.monotonic() - start, 2)
        child.stdin.close.assert_called_once_with()
        child.kill.assert_called_once_with()

    def test_codex_write_failure_still_stops_the_server(self):
        child = mock.Mock()
        child.stdout = iter([])
        child.stdin.write.side_effect = BrokenPipeError
        child.stdin.close.side_effect = ValueError
        with mock.patch.object(host, 'command', return_value=NODE), \
             mock.patch.object(usage.subprocess, 'Popen', return_value=child):
            with self.assertRaisesRegex(RuntimeError, '^Codex quota refresh failed$'):
                usage.codex_usage()
        child.kill.assert_called_once_with()

    def test_agy_timeout_is_a_failed_refresh(self):
        with mock.patch.object(host, 'command', return_value=['C:\\agy\\agy.exe']), \
             mock.patch.object(usage.subprocess, 'run', side_effect=subprocess.TimeoutExpired('agy', 30)):
            with self.assertRaisesRegex(RuntimeError, '^AGY quota refresh failed$'):
                usage.agy_usage()

    def test_missing_clis_keep_todays_messages(self):
        with mock.patch.object(host, 'command', return_value=None), \
             mock.patch.object(usage.subprocess, 'run') as run, mock.patch.object(usage.subprocess, 'Popen') as popen:
            with self.assertRaisesRegex(RuntimeError, '^AGY quota refresh failed$'):
                usage.agy_usage()
            with self.assertRaisesRegex(RuntimeError, '^Codex could not start$'):
                usage.codex_usage()
        run.assert_not_called()
        popen.assert_not_called()

    def test_claude_state_and_credentials(self):
        self.assertEqual(usage.claude_usage.state_file, paths.STATE_DIR / 'claude-usage.json')
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(os.environ, CLAUDE_CONFIG_DIR=tmp):
                self.assertEqual(usage.ClaudeUsage().credentials, pathlib.Path(tmp) / '.credentials.json')
            with mock.patch.dict(os.environ, HOME=tmp, USERPROFILE=tmp):
                os.environ.pop('CLAUDE_CONFIG_DIR', None)
                self.assertEqual(usage.ClaudeUsage().credentials, pathlib.Path(tmp) / '.claude/.credentials.json')


class ActivityTest(WindowsCase):
    def setUp(self):
        super().setUp()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Store()
        self.activity = activity.Activity(self.store, pathlib.Path(tmp.name) / 'state', pathlib.Path(tmp.name) / 'sessions')

    def test_tasklist_image_names(self):
        with mock.patch.dict(os.environ, SystemRoot='C:\\Windows'), mock.patch.object(activity.subprocess, 'run') as run:
            run.return_value.stdout = TASKLIST
            self.activity._scan_processes()
        self.assertEqual(run.call_args.args[0], [os.path.join('C:\\Windows', 'System32', 'tasklist.exe'), '/fo', 'csv', '/nh'])
        self.assertHidden(run.call_args)
        self.assertEqual(self.store.online, {'claude': True, 'codex-cli': True, 'codex-desktop': True, 'antigravity': False})

    def test_scan_runs_off_the_main_loop(self):
        with mock.patch.object(activity.threading, 'Thread') as thread:
            self.activity._processes()
        thread.assert_called_once_with(target=self.activity._scan_processes, daemon=True)
        thread.return_value.start.assert_called_once_with()

    def test_failed_scan_keeps_the_last_state(self):
        self.store.online = {'claude': True}
        for error in (OSError, subprocess.TimeoutExpired('tasklist', 5)):
            with mock.patch.object(activity.subprocess, 'run', side_effect=error):
                self.activity._scan_processes()
        self.assertEqual(self.store.online, {'claude': True})

    def test_linux_scan_is_unchanged(self):
        with mock.patch.object(host, 'WINDOWS', False), mock.patch.object(activity.subprocess, 'run') as run:
            run.return_value.stdout = 'systemd\nclaude\nagy\n'
            self.activity._processes()
        run.assert_called_once_with(['ps', '-eo', 'comm='], capture_output=True, text=True, timeout=2)
        self.assertEqual(self.store.online, {'claude': True, 'codex-cli': False, 'codex-desktop': False, 'antigravity': True})


ROOT = pathlib.Path(__file__).resolve().parents[1]


def _script(path, cwd, env, payload, *args):
    return subprocess.run([sys.executable, str(path), *args], cwd=cwd, input=json.dumps(payload).encode(), env=env,
                          capture_output=True, timeout=30)


class HookScriptTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = pathlib.Path(tmp.name)
        self.env = {**os.environ, 'HOME': tmp.name, 'USERPROFILE': tmp.name, 'LOCALAPPDATA': str(self.tmp / 'AppData/Local'),
                    'XDG_STATE_HOME': str(self.tmp / 'state')}

    def test_empty_codex_home_means_the_default(self):
        # ROOT is set at import, so check it in a fresh interpreter.
        out = subprocess.run([sys.executable, '-c', 'from orbit import activity; print(activity.ROOT)'], cwd=self.tmp,
                             env={**self.env, 'CODEX_HOME': '', 'PYTHONPATH': str(ROOT / 'src')},
                             capture_output=True, text=True, timeout=30)
        self.assertEqual(pathlib.Path(out.stdout.strip()), self.tmp / '.codex/sessions', out.stderr)

    def test_event_lands_while_orbit_is_reading_the_previous_one(self):
        events = self.tmp / 'state/agent-pet/events'
        events.mkdir(parents=True)
        target = events / (hashlib.sha256(b'claudes1').hexdigest() + '.json')
        target.write_text('{}')
        # Windows refuses to replace a file that is open. Linux replaces it at once, so this only checks the result there.
        with open(target, encoding='utf-8'):
            child = subprocess.Popen([sys.executable, str(ROOT / 'scripts/emit.py'), 'claude', 'done', '--session', 's1'],
                                     cwd=self.tmp, env=self.env, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL)
            child.stdin.write(json.dumps({'cwd': str(self.tmp)}).encode())
            child.stdin.close()
            deadline = time.monotonic() + 20
            while not list(events.glob('*.tmp')) and child.poll() is None and time.monotonic() < deadline:
                time.sleep(.01)
            time.sleep(.1)
        child.wait(20)
        self.assertEqual(json.loads(target.read_text(encoding='utf-8'))['status'], 'done')
        self.assertEqual(list(events.glob('*.tmp')), [])

    def test_agy_quota_lands_after_a_busy_retry(self):
        spec = importlib.util.spec_from_file_location('orbit_agy_usage', ROOT / 'scripts/agy-usage.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        real, calls = os.replace, []

        def busy(*args):
            calls.append(args)
            if len(calls) < 3:
                raise PermissionError(13, 'in use')
            return real(*args)
        with mock.patch.object(module.os, 'replace', busy):
            module.capture({'quota': {'Pro': {'remaining_fraction': .5}}}, self.tmp / 'pet')
        self.assertEqual(len(calls), 3)
        self.assertEqual(json.loads((self.tmp / 'pet/agy-usage.json').read_text())['quota'], {'Pro': {'remaining_fraction': .5}})
        self.assertEqual([p.name for p in (self.tmp / 'pet').iterdir()], ['agy-usage.json'])

    def test_standalone_scripts_ignore_an_empty_state_home(self):
        # Without Orbit's src beside them the scripts use their own fallback, which must not write to the cwd.
        alone, cwd = self.tmp / 'alone', self.tmp / 'cwd'
        alone.mkdir()
        cwd.mkdir()
        for name in ('emit.py', 'agy-usage.py'):
            shutil.copy(ROOT / 'scripts' / name, alone / name)
        env = {**self.env, 'XDG_STATE_HOME': ''}
        _script(alone / 'emit.py', cwd, env, {'cwd': str(cwd)}, 'claude', 'done', '--session', 's1')
        _script(alone / 'agy-usage.py', cwd, env, {'quota': {'Pro': {'remaining_fraction': .5}}})
        state = self.tmp / '.local/state/agent-pet'
        self.assertEqual(len(list((state / 'events').glob('*.json'))), 1)
        self.assertTrue((state / 'agy-usage.json').is_file())
        self.assertEqual(list(cwd.iterdir()), [])


class IntegrationPathsTest(unittest.TestCase):
    def test_empty_variables_count_as_unset(self):
        names = ('XDG_CONFIG_HOME', 'XDG_DATA_HOME', 'XDG_STATE_HOME', 'CLAUDE_CONFIG_DIR')
        with mock.patch.dict(os.environ, dict.fromkeys(names, '')):
            spec = importlib.util.spec_from_file_location('orbit_integration_empty', ROOT / 'scripts/integration.py')
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            claude, _ = module.hook_paths({})
        for path in (module.CONFIG, module.DATA, module.STATE, claude):
            self.assertTrue(path.is_absolute(), path)
        self.assertEqual(claude, (module.HOME / '.claude/settings.json').resolve())


if __name__ == '__main__':
    unittest.main()
