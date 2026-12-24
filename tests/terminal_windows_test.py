"""Windows Terminal placement and launch, checked on Linux."""
import math
import os
import pathlib
import re
import subprocess
import sys
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / 'src'))

from orbit import host, terminal_windows as tw  # noqa: E402

WORK = (0, 0, 1920, 1040)
SIZE = (640, 350)
WT = r'C:\Users\ada\AppData\Local\Microsoft\WindowsApps\wt.exe'
PS = r'C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe'


def bar(x=960, y=500, height=40, above=False):
    return {'x': x, 'y': y, 'height': height, 'above': above}


def extent(cols, rows, scale=1):
    """The screen size wt gives a window of cols x rows, by the module's estimates."""
    return tuple(round(n * math.ceil(cell * scale) + chrome * scale)
                 for n, cell, chrome in zip((cols, rows), tw.CELL, tw.CHROME))


def wt_reads(arg):
    """How wt reads one argument: split at each ';' not after '\\', then turn '\\;' into ';'."""
    return [part.replace('\\;', ';') for part in re.split(r'(?<!\\);', arg)]


class GeometryTest(unittest.TestCase):
    def test_below_toolbar(self):
        x, y, cols, rows = tw.geometry(bar(y=100), WORK, SIZE)
        w, h = extent(cols, rows)
        self.assertEqual((cols, rows), (67, 15))
        self.assertEqual(y, 100 + 40 + 8)
        self.assertTrue(w <= SIZE[0] and h <= SIZE[1], (w, h))
        self.assertLessEqual(abs(x + w / 2 - 960), 1)

    def test_above_toolbar(self):
        x, y, cols, rows = tw.geometry(bar(y=990, above=True), WORK, SIZE)
        w, h = extent(cols, rows)
        self.assertEqual((cols, rows), (67, 15))
        self.assertEqual(y + h, 990 - 8)
        self.assertLessEqual(abs(x + w / 2 - 960), 1)

    def test_clamps_inside_work_area(self):
        x, _y, cols, rows = tw.geometry(bar(x=20), WORK, SIZE)
        self.assertEqual(x, 8)
        # A monitor left of the primary has negative coordinates.
        x, _y, cols, rows = tw.geometry(bar(x=-10), (-1920, 0, 0, 1040), SIZE)
        self.assertEqual(x + extent(cols, rows)[0], -8)

    def test_shrinks_to_room(self):
        _x, y, cols, rows = tw.geometry(bar(y=300, above=True), WORK, SIZE)
        self.assertEqual((y, y + extent(cols, rows)[1]), (8, 292))
        x, y, cols, rows = tw.geometry(bar(x=300, y=100), (0, 0, 600, 300), SIZE)
        w, h = extent(cols, rows)
        self.assertTrue(x >= 8 and x + w <= 592 and y + h <= 292, (x, y, w, h))

    def test_scales_gap_and_cells_with_dpi(self):
        x, y, cols, rows = tw.geometry(bar(y=150, height=60), WORK, (960, 525), scale=1.5)
        self.assertEqual((y, cols, rows), (150 + 60 + 12, 65, 15))  # 14x29 px cells
        self.assertLessEqual(abs(x + extent(cols, rows, 1.5)[0] / 2 - 960), 1)

    def test_too_little_room(self):
        for args in ((bar(y=980), WORK, SIZE),             # below, at the bottom edge
                     (bar(y=60, above=True), WORK, SIZE),  # above, at the top edge
                     (bar(x=55), (0, 0, 110, 1040), SIZE),  # narrow work area
                     (bar(y=100), WORK, (640, 90))):       # a terminal shorter than wt's 2 rows
            with self.subTest(args=args), self.assertRaisesRegex(ValueError, tw.NO_ROOM):
                tw.geometry(*args)


class CommandTest(unittest.TestCase):
    def test_argv_shape(self):
        self.assertEqual(tw.wt_command(WT, -1500, 40, 80, 24, r'C:\Users\ada'),
                         [WT, '-w', 'orbit', '--pos=-1500,40', '--size', '80,24', 'new-tab', '-d', r'C:\Users\ada'])

    def test_semicolons_are_escaped(self):
        for home in (r'C:\Users\a;b', r'C:\Users\x;;y', r'C:\Users\back\;slash', r'C:\Users\end;'):
            with self.subTest(home=home):
                self.assertEqual(wt_reads(tw.wt_command(WT, 0, 0, 80, 24, home)[-1]), [home])

    def test_powershell_path(self):
        with mock.patch('shutil.which', return_value=None), mock.patch.dict(os.environ, {'SystemRoot': r'D:\Win'}):
            self.assertEqual(tw.powershell(), r'D:\Win\System32\WindowsPowerShell\v1.0\powershell.exe')
        with mock.patch('shutil.which', return_value=PS):
            self.assertEqual(tw.powershell(), PS)

    @unittest.skipIf(host.WINDOWS, 'reads the real system DPI')
    def test_scale_is_one_off_windows(self):
        self.assertEqual(tw._scale(), 1)


class LaunchTest(unittest.TestCase):
    def setUp(self):
        self.home = pathlib.Path('/home/ada')
        for patch in (mock.patch.object(pathlib.Path, 'home', return_value=self.home),
                      mock.patch.object(tw, '_scale', return_value=1),
                      mock.patch.object(host, 'NO_WINDOW', {'creationflags': 0x08000000})):
            patch.start()
            self.addCleanup(patch.stop)
        self.popen = self.patch('subprocess.Popen')
        self.console = self.patch('orbit.host.new_console')

    def patch(self, target, **kwargs):
        patcher = mock.patch(target, **kwargs)
        self.addCleanup(patcher.stop)
        return patcher.start()

    def which(self, **found):
        self.patch('shutil.which', side_effect=lambda name: found.get(name))

    def test_opens_windows_terminal(self):
        self.which(wt=WT)
        self.assertEqual(tw.launch(bar(y=100), WORK, SIZE), (True, 'Windows Terminal opened.'))
        argv = self.popen.call_args.args[0]
        self.assertEqual(argv, tw.wt_command(WT, *tw.geometry(bar(y=100), WORK, SIZE), str(self.home)))
        self.assertEqual(self.popen.call_args.kwargs, {
            'cwd': str(self.home), 'stdin': subprocess.DEVNULL, 'stdout': subprocess.DEVNULL,
            'stderr': subprocess.DEVNULL, 'close_fds': True, 'creationflags': 0x08000000})
        self.console.assert_not_called()

    def test_no_room_opens_nothing(self):
        self.which(wt=WT)
        self.assertEqual(tw.launch(bar(y=980), WORK, SIZE), (False, tw.NO_ROOM))
        self.popen.assert_not_called()

    def test_falls_back_to_powershell(self):
        self.which(powershell=PS)
        ok, message = tw.launch(bar(), WORK, SIZE)
        self.assertTrue(ok)
        self.assertIn('PowerShell opened', message)
        self.console.assert_called_once_with([PS, '-NoLogo'], str(self.home))
        self.popen.assert_not_called()

    def test_reports_os_errors(self):
        self.which(wt=WT)
        self.popen.side_effect = OSError('missing')
        self.assertEqual(tw.launch(bar(), WORK, SIZE),
                         (False, 'Windows Terminal could not open. Check that it is installed.'))
        self.which(powershell=PS)
        self.console.side_effect = OSError('missing')
        self.assertEqual(tw.launch(bar(), WORK, SIZE), (False, 'PowerShell could not open.'))


if __name__ == '__main__':
    unittest.main()
