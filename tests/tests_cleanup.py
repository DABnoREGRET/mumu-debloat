"""Unit tests for debloat/cleanup.py on throwaway folders; never touches the real AppData."""
import io, os, shutil, sys, tempfile, unittest
from contextlib import redirect_stdout
from unittest import mock

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'debloat'))
import cleanup

GONE = ('root/nx_main/log/server/log/a.log', 'root/nx_main/cef-crash-files/x.json', 'root/nx_device/15.0/shell/cache/cef/c.bin',
        'root/nx_device/15.0/device/graphics_log/g.txt', 'root/vms/V-0/logs/VBox.log', 'root/report_data/r.jsonl',
        'roam/Netease/MuMuPlayerGlobal/logs/api.log', 'roam/Netease/MuMuPlayerGlobal/data/telemetry/d/t.json',
        'roam/Netease/MuMuPlayerGlobal/data/fcount/f.ini', 'local/Netease/MuMu/media-reports/1/m.json')
KEPT = ('root/vms/V-0/data.vdi', 'root/vms/V-0/configs/vm_config.json', 'root/nx_main/keep.txt', 'root/configs/main/customer_config.json',
        'roam/Netease/MuMuPlayerGlobal/data/keymapConfig/k.json', 'roam/Netease/MuMuPlayerGlobal/data/gameScript/s.json',
        'roam/Netease/MuMuPlayerGlobal/data/gamepadConfig/g.json', 'roam/Netease/MuMuPlayerGlobal/data/deviceGlobal/d.ini',
        'roam/Netease/MuMuPlayerGlobal/install_config.json', 'roam/Netease/Other/logs/o.log', 'local/Netease/MuMu/other/o.json')


class CleanupTests(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.t, True)
        for f in GONE + KEPT:
            os.makedirs(os.path.dirname(self.p(f)), exist_ok=True)
            with open(self.p(f), 'w') as h:
                h.write(f)
        os.makedirs(self.p('prog/Netease/MumuPlayerRemote'))
        env = {'APPDATA': self.p('roam'), 'LOCALAPPDATA': self.p('local'), 'PROGRAMDATA': self.p('prog')}
        for m in (mock.patch.dict(os.environ, env), mock.patch.object(cleanup, 'find_root', side_effect=lambda r: r)):
            m.start()
            self.addCleanup(m.stop)

    def p(self, rel):
        return os.path.join(self.t, *rel.split('/'))

    def files(self):
        return {os.path.relpath(os.path.join(d, f), self.t).replace(os.sep, '/') for d, _, fs in os.walk(self.t) for f in fs}

    def run_main(self, *argv, busy=()):
        out = io.StringIO()
        with mock.patch.object(sys, 'argv', ['cleanup.py', *argv, '--root', self.p('root')]), \
                mock.patch.object(cleanup, 'running', return_value=list(busy)), redirect_stdout(out):
            cleanup.main()
        return out.getvalue()

    def test_deletes_only_the_listed_folders(self):
        os.chmod(self.p(GONE[0]), 0o444)
        self.run_main('apply', '--purge', '-y')
        self.assertEqual(self.files(), set(KEPT))
        self.assertTrue(os.path.isdir(self.p('root/vms/V-0/logs')))
        self.assertEqual(os.listdir(self.p('root/nx_main/log')), [])
        self.assertFalse(os.path.exists(self.p('prog/Netease/MumuPlayerRemote')))
        self.assertIn('Freed 0.0 MB', self.run_main('apply'))

    def test_status_changes_nothing(self):
        out = self.run_main('status', busy=['MuMuNxMain.exe'])
        self.assertIn('Would free', out)
        self.assertEqual(self.files(), set(GONE + KEPT))
        self.assertTrue(os.path.isdir(self.p('prog/Netease/MumuPlayerRemote')))

    def test_refuses_while_mumu_runs(self):
        with self.assertRaises(cleanup.Stop):
            self.run_main('apply', busy=['MuMuNxDevice.exe'])
        self.assertEqual(self.files(), set(GONE + KEPT))

    def test_does_not_follow_links(self):
        try:
            os.symlink(self.p('root/vms/V-0/configs'), self.p('root/nx_main/log/link'), target_is_directory=True)
        except OSError:
            self.skipTest('no right to create symlinks')
        self.run_main('apply')
        self.assertTrue(set(KEPT) <= self.files())


if __name__ == '__main__':
    unittest.main(verbosity=1)
