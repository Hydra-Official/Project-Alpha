"""Test the public installer entry points against a private home and simulated compositor."""
import json
import os
import plistlib
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def has_layer_shell():
    if not sys.platform.startswith('linux'):
        return False
    import gi
    try:
        gi.require_version('Gtk4LayerShell', '1.0')
    except ValueError:
        return False
    return True


overlay_test = unittest.skipUnless(has_layer_shell(), 'requires GTK4 Layer Shell')


@unittest.skipIf(sys.platform == 'win32', 'runs the Hyprland installer with POSIX shell stubs')
class InstallTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix='orbit user ')
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.config = self.home / 'config/hypr/hyprland.lua'
        self.config.parent.mkdir(parents=True)
        self.config.write_text('-- existing config\n')
        self.data = self.home / 'data'
        self.app = self.data / 'orbit/app'
        self.state = self.home / 'state/agent-pet'
        self.command = self.home / '.local/bin/orbit'
        self.desktop = self.data / 'applications/foundation.orbit.AgentPet.desktop'
        self.claude = self.home / '.claude/settings.json'
        self.agy = self.home / '.gemini/config/hooks.json'
        fake = self.home / 'hyprctl'
        fake.write_text("""#!/bin/sh
case "$1" in
    eval) echo ok ;;
    reload) echo reload >> "$HOME/reloads" ;;
    configerrors) if [ -f "$HOME/reject" ]; then echo 'bad config'; fi ;;
    *) exit 1 ;;
esac
""")
        fake.chmod(0o755)
        self.env = dict(os.environ, HOME=str(self.home), PATH=str(self.home) + ':' + os.environ['PATH'],
                        XDG_CONFIG_HOME=str(self.home / 'config'), XDG_DATA_HOME=str(self.data),
                        XDG_STATE_HOME=str(self.state.parent), CLAUDE_CONFIG_DIR=str(self.claude.parent))
        self.env['HYPRLAND_INSTANCE_SIGNATURE'] = 'test-session'
        for key in ('LD_PRELOAD', 'PYTHONPATH'):
            self.env.pop(key, None)

    def run_command(self, *args, fail=False):
        result = subprocess.run(args, env=self.env, cwd=self.home, text=True, capture_output=True, timeout=20)
        self.assertEqual(result.returncode != 0, fail, result.stdout + result.stderr)
        return result.stdout + result.stderr

    def install(self, *args, fail=False):
        return self.run_command(sys.executable, ROOT / 'install.py', '--no-start', *args, fail=fail)

    @unittest.skipUnless(sys.platform.startswith('linux'), 'Linux dynamic loader')
    def test_layer_shell_errors_name_the_arch_package_before_writing_files(self):
        # Simulate failure in the selected Python interpreter without changing host libraries.
        python = self.home / 'python3'
        for message, code in [
            ("ERROR: ld.so: object 'libgtk4-layer-shell.so.0' from LD_PRELOAD cannot be preloaded", 0),
            ('ValueError: Namespace Gtk4LayerShell not available', 1),
        ]:
            with self.subTest(message=message):
                python.write_text(f'#!/bin/sh\necho {shlex.quote(message)} >&2\nexit {code}\n')
                python.chmod(0o755)
                result = self.run_command(sys.executable, '-c',
                    'import sys,runpy; sys.executable=sys.argv.pop(1); sys.argv.pop(0); '
                    'runpy.run_path(sys.argv[0], run_name="__main__")',
                    python, ROOT / 'install.py', '--hyprland', '--no-start', fail=True)
                self.assertIn('sudo pacman -S gtk4-layer-shell', result)
                self.assertNotIn('Traceback', result)
                self.assertEqual(self.config.read_text(), '-- existing config\n')
                self.assertFalse(self.app.exists())

    @unittest.skipUnless(sys.platform.startswith('linux'), 'Linux desktop entry')
    def test_linux_windowed_lifecycle(self):
        self.env.pop('HYPRLAND_INSTANCE_SIGNATURE')
        self.config.unlink()
        (self.home / 'hyprctl').unlink()
        login = self.home / 'config/autostart' / self.desktop.name
        self.assertIn('windowed', self.install('--check'))
        self.assertFalse(self.app.exists())
        self.install()
        self.assertEqual(login.read_text(), self.desktop.read_text())
        self.assertEqual((self.app / '.orbit-runtime').read_text().splitlines(), [sys.executable, 'windowed'])
        self.assertIn('windowed', self.run_command(self.command, '--check'))
        self.install('--no-autostart')
        self.assertFalse(login.exists())
        self.install('--autostart')
        self.run_command(self.command, '--uninstall')
        self.assertFalse(login.exists())
        self.assertFalse(self.app.exists())
        self.assertFalse(self.config.exists())

    @overlay_test
    def test_switch_modes_and_protect_unrelated_login_entry(self):
        login = self.home / 'config/autostart' / self.desktop.name
        login.parent.mkdir()
        login.write_text('private')
        self.assertIn('Another login entry', self.install('--windowed', fail=True))
        self.assertEqual(login.read_text(), 'private')
        login.unlink()
        self.install('--hyprland')
        self.install('--windowed')
        self.assertTrue(login.exists())
        self.assertEqual(self.config.read_text(), '-- existing config\n')
        self.install('--hyprland')
        self.assertFalse(login.exists())
        self.assertEqual(self.config.read_text().count('SUPER + Y'), 1)

    @unittest.skipUnless(sys.platform.startswith('linux'), 'Linux native messaging paths')
    def test_browser_registration_is_optional_and_removable(self):
        self.install('--windowed')
        manifest = self.home / 'config/google-chrome/NativeMessagingHosts/foundation.orbit.downloads.json'
        self.assertFalse(manifest.exists())
        self.run_command(self.command, '--browser', 'chrome', 'invalid', fail=True)
        self.run_command(self.command, '--browser', 'chrome', 'a' * 32)
        host = json.loads(manifest.read_text())
        self.assertEqual(host['allowed_origins'], ['chrome-extension://' + 'a' * 32 + '/'])
        self.assertTrue(os.access(host['path'], os.X_OK))
        self.assertTrue((self.app / 'browser/firefox/manifest.json').is_file())
        self.run_command(self.command, '--browser', 'chrome', '--remove')
        self.assertFalse(manifest.exists())
        self.run_command(self.command, '--browser', 'chrome', 'a' * 32)
        self.run_command(self.command, '--uninstall')
        self.assertFalse(manifest.exists())

    def test_macos_bundle_and_login_files(self):
        def mac(script, *flags):
            return self.run_command(sys.executable, '-c',
                'import platform,runpy,sys; platform.system=lambda: "Darwin"; sys.argv.pop(0); '
                'runpy.run_path(sys.argv[0], run_name="__main__")', ROOT / script, *flags)

        mac('install.py', '--no-start')
        bundle = self.home / 'Applications/Orbit.app'
        login = self.home / 'Library/LaunchAgents/foundation.orbit.AgentPet.plist'
        info = plistlib.loads((bundle / 'Contents/Info.plist').read_bytes())
        launcher = bundle / 'Contents/MacOS' / info['CFBundleExecutable']
        self.assertTrue(os.access(launcher, os.X_OK))
        self.assertEqual(shlex.split(launcher.read_text().splitlines()[1]), ['exec', str(self.command)])
        self.assertEqual(plistlib.loads(login.read_bytes())['ProgramArguments'], [str(self.command)])
        self.assertFalse(self.desktop.exists())
        mac('install.py', '--no-start', '--no-autostart')
        self.assertFalse(login.exists())
        mac('uninstall.py')
        self.assertFalse(bundle.is_symlink())
        self.assertFalse(self.app.exists())
        self.assertEqual(self.config.read_text(), '-- existing config\n')

    @overlay_test
    def test_reinstall_and_uninstall_without_checkout(self):
        self.install('--check')
        self.assertFalse(self.data.exists())
        self.assertFalse(self.state.exists())
        self.assertFalse((self.home / 'reloads').exists())
        self.state.mkdir(parents=True)
        notes = self.state / 'quick-notes.json'
        notes.write_text('my notes')
        self.install()
        self.assertTrue(self.command.samefile(self.app / 'start.sh'))
        self.assertIn('Exec="' + str(self.command) + '"', self.desktop.read_text())
        if shutil.which('desktop-file-validate'):
            self.run_command('desktop-file-validate', self.desktop)
        self.assertIn('hyprland.start', self.config.read_text())
        self.assertNotIn(str(ROOT), self.config.read_text())
        self.assertIn(str(self.app / 'scripts/summon.py'), self.config.read_text())
        self.assertFalse((self.app / 'assets/hornet/original').exists())
        for name in ('flea-animated.webp', 'Flea.png'):
            relative = Path('assets/flea') / name
            self.assertEqual((self.app / relative).read_bytes(), (ROOT / relative).read_bytes())
        self.assertFalse((self.state / 'sprites/flea').exists())
        self.assertTrue((self.app / 'assets/icons/tray.png').is_file())
        self.assertTrue((self.app / 'assets/icons/ui/terminal-panel.png').is_file())
        self.assertTrue((self.app / 'src/orbit/kitty_font.py').is_file())
        self.assertTrue((self.app / 'src/orbit/settings.css').is_file())
        self.assertFalse(list(self.app.rglob('*.pyc')))
        self.assertFalse(list(self.app.rglob('*.cjs')))
        self.run_command(self.command, '--check')
        (self.app / 'assets/flea/flea-animated.webp').unlink()
        self.assertIn('Missing flea marker', self.run_command(self.command, '--check', fail=True))
        self.install()
        self.assertTrue((self.app / 'assets/flea/flea-animated.webp').is_file())
        self.assertEqual((self.home / 'reloads').read_text(), 'reload\n')
        self.assertEqual(self.config.read_text().count('SUPER + Y'), 1)
        self.install('--no-autostart')
        self.install()
        self.assertNotIn('hyprland.start', self.config.read_text())
        self.install('--autostart')
        self.assertIn('hyprland.start', self.config.read_text())
        self.run_command(self.command, '--uninstall')
        self.assertEqual(self.config.read_text(), '-- existing config\n')
        self.assertEqual(notes.read_text(), 'my notes')
        self.assertFalse(self.command.is_symlink())
        self.assertFalse(self.desktop.exists())
        self.assertFalse(self.app.exists())
        self.assertFalse((self.state / 'install.json').exists())
        self.run_command(sys.executable, ROOT / 'uninstall.py')

    @overlay_test
    def test_previous_portable_install_and_agent_hooks_migrate_once(self):
        old = self.home / 'old checkout'
        self.state.mkdir(parents=True)
        legacy = self.state / 'portable-install.json'
        legacy.write_text(json.dumps(dict(root=str(old), config=str(self.config), hooks=True)))
        self.config.write_text('-- existing config\n-- BEGIN Orbit portable\nold()\n-- END Orbit portable\n')
        self.claude.parent.mkdir()
        other = {'type': 'command', 'command': 'other-command'}
        previous = {'type': 'command', 'command': shlex.join(['python3', str(old / 'scripts/emit.py'), 'claude', 'done'])}
        self.claude.write_text(json.dumps({'model': 'keep', 'hooks': {'Stop': [{'hooks': [previous, other]}]}}))
        self.agy.parent.mkdir(parents=True)
        self.agy.write_text('{"keep": true}')
        self.install()
        self.install('--hooks')
        self.assertFalse(legacy.exists())
        self.assertEqual(self.config.read_text().count('-- BEGIN Orbit'), 1)
        self.assertNotIn('old()', self.config.read_text())
        self.assertNotIn(str(old), self.claude.read_text())
        stop = json.loads(self.claude.read_text())['hooks']['Stop']
        self.assertEqual(len(stop), 2)
        self.assertEqual(shlex.split(stop[1]['hooks'][0]['command'])[1], str(self.app / 'scripts/emit.py'))
        self.assertEqual(self.agy.read_text().count('orbit-agent-pet'), 1)
        self.assertTrue(list(self.config.parent.glob('*.before-orbit-*')))
        self.run_command(sys.executable, ROOT / 'uninstall.py')
        self.assertEqual(json.loads(self.claude.read_text()), {'model': 'keep', 'hooks': {'Stop': [{'hooks': [other]}]}})
        self.assertEqual(json.loads(self.agy.read_text()), {'keep': True})

    @overlay_test
    def test_rejected_update_restores_config_hooks_and_running_copy(self):
        self.install()
        previous = self.config.read_text()
        sentinel = self.app / 'previous-release'
        sentinel.touch()
        (self.home / 'reject').touch()
        self.assertIn('bad config', self.install('--no-autostart', '--hooks', fail=True))
        self.assertEqual(self.config.read_text(), previous)
        self.assertTrue(sentinel.is_file())
        self.assertTrue(self.command.is_file())
        self.assertTrue(json.loads((self.state / 'install.json').read_text())['autostart'])
        self.assertFalse(self.claude.exists())
        self.assertFalse(self.agy.exists())

    def test_unrelated_command_is_preserved(self):
        self.command.parent.mkdir(parents=True)
        self.command.write_text('existing command')
        self.assertIn('already exists', self.install('--windowed', fail=True))
        self.assertEqual(self.command.read_text(), 'existing command')
        self.assertFalse(self.app.exists())
        self.assertEqual(self.config.read_text(), '-- existing config\n')


if __name__ == '__main__':
    unittest.main()
