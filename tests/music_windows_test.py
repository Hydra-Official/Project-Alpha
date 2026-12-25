"""Unit tests for the platform-independent parts of the Windows music panel."""
import contextlib
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

SRC = pathlib.Path(__file__).resolve().parents[1] / 'src'
sys.path.insert(0, str(SRC))

from orbit import music, music_windows  # noqa: E402
from orbit.music_windows import (  # noqa: E402
    HELPER, Player, app_name, command_line, helper_command, parse_message, player_progress, position,
    restart_delay, seek_ticks, toggle_command, track_key)

SPOTIFY = 'SpotifyAB.SpotifyMusic_zpdnekdrzrea0!Spotify'


def session(**fields):
    value = {'app': SPOTIFY, 'index': 0, 'status': 4, 'title': 'Orbit', 'artist': 'A', 'toggle': True,
             'next': True, 'previous': False, 'seek': True, 'rate': 1.0, 'start': 0, 'end': 2_000_000_000,
             'position': 600_000_000, 'minSeek': 0, 'maxSeek': 2_000_000_000, 'updated': 1_000_000}
    value.update(fields)
    return value


def snapshot(*sessions, current=SPOTIFY, previous=None):
    kind, players = parse_message(json.dumps({'current': current, 'sessions': list(sessions)}), previous)
    assert kind == 'snapshot'
    return players


def only(players):
    player, = players.values()
    return player


class AppNameTest(unittest.TestCase):
    def test_known_players_get_stable_names(self):
        for app, name in [('Spotify.exe', 'Spotify'), (SPOTIFY, 'Spotify'),
                          ('Microsoft.ZuneMusic_8wekyb3d8bbwe!Microsoft.ZuneMusic', 'Media Player'),
                          ('Chrome', 'Chrome'), ('chrome.exe', 'Chrome'), ('MSEdge', 'Edge'),
                          ('msedge.exe', 'Edge'), ('firefox.exe', 'Firefox'), ('308046B0AF4A39CB', 'Firefox'),
                          (r'C:\Program Files\VideoLAN\VLC\vlc.exe', 'VLC'),
                          ('AppleInc.AppleMusicWin_nzyj5cx40ttqa!App', 'Apple Music')]:
            with self.subTest(app=app):
                self.assertEqual(app_name(app), name)

    def test_unknown_players_use_their_package_or_program(self):
        self.assertEqual(app_name('Contoso.Player_abcdefghijklm!App'), 'Player')
        self.assertEqual(app_name('Contoso.Tunes_abcdefghijklm!Contoso.Tunes.Desktop'), 'Tunes')
        self.assertEqual(app_name('Contoso.Tunes!'), 'Tunes')
        self.assertEqual(app_name('foobar2000.EXE'), 'foobar2000')

    def test_player_name_handles_both_backends(self):
        proxy = mock.Mock(spec=music.Gio.DBusProxy)
        proxy.get_name.return_value = music.PREFIX + 'spotify.instance42'
        self.assertEqual(music.player_name(proxy), 'spotify')
        self.assertEqual(music.player_name(only(snapshot(session()))), 'Spotify')
        self.assertEqual(music.player_name(None), '')


class SnapshotTest(unittest.TestCase):
    def test_reads_a_session(self):
        player = only(snapshot(session()))
        self.assertEqual((player.name, player.status, player.title, player.artist, player.current),
                         ('Spotify', 'Playing', 'Orbit', 'A', True))
        self.assertEqual(player.controls, {'PlayPause', 'Next', 'Seek'})
        self.assertEqual((player.end, player.position, player.updated), (2_000_000_000, 600_000_000, 1_000_000))

    def test_skips_or_repairs_invalid_fields(self):
        players = snapshot(session(app=''), session(index='0'), session(status=None), 'bad',
                           session(app='Chrome', status=3, title=5, artist=None, rate=True, end=True, seek=1,
                                   updated='now'), current='Chrome')
        player = only(players)
        self.assertEqual((player.name, player.status, player.title, player.artist), ('Chrome', 'Stopped', '', ''))
        self.assertEqual((player.rate, player.end, player.updated), (1.0, 0, 0))
        self.assertNotIn('Seek', player.controls)
        for rate in (None, 0, -1, float('nan'), 'fast'):
            self.assertEqual(only(snapshot(session(rate=rate))).rate, 1.0)

    def test_rejects_malformed_lines(self):
        for line in (b'', b'not json', b'[]', b'{"sessions": []}', b'{"current": "", "sessions": 3}', b'\xff'):
            with self.subTest(line=line):
                self.assertIsNone(parse_message(line))

    def test_accepts_bytes_and_empty_lists(self):
        self.assertEqual(parse_message(b'{"current": "", "sessions": []}\n'), ('snapshot', {}))
        self.assertEqual(parse_message('\ufeff{"current": "", "sessions": []}'.encode()), ('snapshot', {}))

    def test_accepts_lists_mangled_by_windows_powershell(self):
        single = json.dumps({'current': SPOTIFY, 'sessions': session()})
        wrapped = json.dumps({'current': SPOTIFY, 'sessions': {'value': [session()], 'Count': 1}})
        for line in (single, wrapped):
            self.assertEqual(only(parse_message(line)[1]).name, 'Spotify')

    def test_numbers_sessions_of_one_app(self):
        players = snapshot(session(index=0, title='Tab one'), session(app='Chrome', index=1),
                           session(index=2, title='Tab two'))
        self.assertEqual(list(players), [(SPOTIFY, 0), ('Chrome', 0), (SPOTIFY, 1)])
        self.assertEqual(players[SPOTIFY, 1].index, 2)

    def test_changing_keeps_the_previous_status(self):
        paused = snapshot(session(status=5))
        self.assertEqual(only(snapshot(session(status=2), previous=paused)).status, 'Paused')
        self.assertEqual(only(snapshot(session(status=2))).status, 'Stopped')
        self.assertEqual(only(snapshot(session(status=99))).status, 'Stopped')

    def test_reads_errors_and_rejections(self):
        self.assertEqual(parse_message(b'{"error": "Media controls unavailable"}'),
                         ('error', 'Media controls unavailable'))
        self.assertEqual(parse_message(b'{"error": ""}'), ('error', 'Media controls unavailable'))
        self.assertEqual(parse_message(json.dumps({'rejected': 'Next', 'app': SPOTIFY, 'index': 0})),
                         ('rejected', ('Next', SPOTIFY, 0)))


class TimelineTest(unittest.TestCase):
    def test_position_extrapolates_only_while_playing(self):
        player = only(snapshot(session()))
        self.assertEqual(position(player, 1_002_500), 625_000_000)
        self.assertEqual(position(player, 999_000), 600_000_000)
        self.assertEqual(position(player, 9_000_000), 2_000_000_000)
        self.assertEqual(position(only(snapshot(session(status=5))), 1_002_500), 600_000_000)
        self.assertEqual(position(only(snapshot(session(rate=2.0))), 1_002_500), 650_000_000)
        self.assertEqual(position(only(snapshot(session(updated=0))), 1_002_500), 600_000_000)

    def test_progress_needs_a_known_duration(self):
        self.assertAlmostEqual(player_progress(only(snapshot(session())), 1_000_000), .3)
        self.assertAlmostEqual(player_progress(only(snapshot(session(start=500_000_000))), 1_000_000), 1 / 15)
        self.assertIsNone(player_progress(only(snapshot(session(end=0))), 1_000_000))

    def test_track_key_is_stable_across_snapshots(self):
        first, second = only(snapshot(session())), only(snapshot(session(position=900_000_000, status=5)))
        self.assertIsNot(first, second)
        self.assertEqual(track_key(first), track_key(second))
        self.assertNotEqual(track_key(first), track_key(only(snapshot(session(title='Next song')))))
        self.assertIsNone(track_key(only(snapshot(session(status=3)))))
        self.assertIsNone(track_key(only(snapshot(session(end=0)))))
        self.assertIsNone(track_key(None))

    def test_seek_stays_inside_the_track_and_seek_range(self):
        player = only(snapshot(session()))
        self.assertEqual(seek_ticks(player, .5), 1_000_000_000)
        self.assertEqual(seek_ticks(player, 1), 1_999_999_999)
        self.assertEqual(seek_ticks(only(snapshot(session(minSeek=100, maxSeek=500_000_000))), .5), 500_000_000)
        self.assertEqual(seek_ticks(only(snapshot(session(maxSeek=0))), 1), 1_999_999_999)
        self.assertEqual(seek_ticks(only(snapshot(session(start=1_000_000_000))), 0), 1_000_000_000)


class CommandTest(unittest.TestCase):
    def test_toggle_falls_back_to_play_or_pause(self):
        self.assertEqual(toggle_command(only(snapshot(session()))), 'PlayPause')
        self.assertEqual(toggle_command(only(snapshot(session(toggle=False, pause=True)))), 'Pause')
        self.assertEqual(toggle_command(only(snapshot(session(toggle=False, status=5, play=True)))), 'Play')
        self.assertIsNone(toggle_command(only(snapshot(session(toggle=False, play=True)))))

    def test_command_line_is_one_json_line(self):
        player = only(snapshot(session(app='Odd"\napp\u00e9', index=3), current=''))
        line = command_line('Seek', player, 12.0)
        self.assertTrue(line.endswith(b'\n'))
        self.assertEqual(line.count(b'\n'), 1)
        self.assertEqual(json.loads(line), {'cmd': 'Seek', 'app': 'Odd"\napp\u00e9', 'index': 3, 'ticks': 12})
        self.assertEqual(json.loads(command_line('Next', player)), {'cmd': 'Next', 'app': player.app, 'index': 3})

    def test_restart_backs_off_to_thirty_seconds(self):
        self.assertEqual([restart_delay(n) for n in range(8)], [1, 2, 4, 8, 16, 30, 30, 30])

    def test_helper_command_runs_the_script_as_a_file(self):
        with mock.patch.object(music_windows, 'powershell', return_value='ps.exe'):
            self.assertEqual(helper_command(), ['ps.exe', '-NoLogo', '-NoProfile', '-NonInteractive',
                                                '-ExecutionPolicy', 'Bypass', '-File', str(HELPER)])
        with mock.patch.object(music_windows, 'powershell', return_value=None):
            self.assertIsNone(helper_command())

    def test_powershell_prefers_the_system_copy(self):
        with tempfile.TemporaryDirectory() as root:
            system = pathlib.Path(root, 'System32', 'WindowsPowerShell', 'v1.0', 'powershell.exe')
            with mock.patch.dict(os.environ, SystemRoot=root), \
                    mock.patch.object(music_windows.shutil, 'which', return_value='other.exe'):
                self.assertEqual(music_windows.powershell(), 'other.exe')
                system.parent.mkdir(parents=True)
                system.touch()
                self.assertEqual(music_windows.powershell(), str(system))

    def test_powershell_ignores_an_empty_system_root(self):
        planted = pathlib.Path('System32', 'WindowsPowerShell', 'v1.0', 'powershell.exe')
        with tempfile.TemporaryDirectory() as cwd, contextlib.chdir(cwd), mock.patch.dict(os.environ, SystemRoot=''), \
                mock.patch.object(music_windows.shutil, 'which', return_value=None):
            planted.parent.mkdir(parents=True)
            planted.touch()
            self.assertNotEqual(music_windows.powershell(), str(planted))


class HelperScriptTest(unittest.TestCase):
    def test_script_is_ascii_and_knows_every_command(self):
        # Windows PowerShell 5.1 reads a script without a byte order mark in the ANSI code page.
        script = HELPER.read_bytes()
        self.assertTrue(script.isascii())
        for command in ('Play', 'Pause', 'PlayPause', 'Next', 'Previous', 'Seek'):
            self.assertIn(f"'{command}'".encode(), script)


class BackendTest(unittest.TestCase):
    def test_linux_import_keeps_the_mpris_panel(self):
        # Simulate Linux on any host: music reads host.WINDOWS when it is imported.
        code = ('import sys; import orbit.host as h; h.WINDOWS = False; import orbit.music as m; '
                'print(m.MusicPanel is m.MprisPanel, "orbit.music_windows" in sys.modules)')
        result = subprocess.run([sys.executable, '-c', code], cwd=SRC, capture_output=True, text=True, check=True)
        self.assertEqual(result.stdout.split(), ['True', 'False'])

    def test_windows_resolves_the_windows_panel(self):
        self.assertIs(music.__getattr__('MusicPanel'), music_windows.WindowsPanel)
        with self.assertRaises(AttributeError):
            music.__getattr__('Missing')
        self.assertTrue(callable(music.MprisPanel.close) and callable(music_windows.WindowsPanel.close))


if __name__ == '__main__':
    unittest.main()
