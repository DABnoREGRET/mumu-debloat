"""Automated unit tests for debloat/vm_debloat.py (uses fake ADB/MuMuManager, never touches live VMs)."""
import io, json, os, sys, tempfile, unittest
from contextlib import redirect_stdout
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
DEBLOAT = os.path.join(os.path.dirname(HERE), 'debloat')
if DEBLOAT not in sys.path:
    sys.path.insert(0, DEBLOAT)

import vm_debloat


class FakeVm:
    def __init__(self, index=0, name='Main', port=16384, root=False, writable_sys=False, has_ksu=True):
        self.info = {
            'index': str(index),
            'name': name,
            'adb_host_ip': '127.0.0.1',
            'adb_port': port,
            'is_android_started': True,
        }
        self.root = root
        self.writable_sys = writable_sys
        self.has_ksu = has_ksu
        self.ksu_mod = False
        self.ksu_hosts_mod = False
        self.hosts_cmd = ''
        self.calls = []
        # pkg -> (apk_path, active, disabled, apex_no_uninstall)
        self.pkgs = {
            'com.mumu.store': ('/system/priv-app/com.mumu.store_overseas/base.apk', True, False, False),
            'com.mumu.acc': ('/system/priv-app/com.mumu.acc_overseas/base.apk', False, False, False),  # already removed
            'com.android.bluetooth': ('/apex/bt/Bluetooth.apk', True, False, True),
            'com.android.camera2': ('/system/product/app/Camera2/Camera2.apk', False, True, False),
            'com.android.federatedcompute.services': ('/apex/fc/FC.apk', True, False, True),
            'com.android.vending': ('/system/product/priv-app/Phonesky/Phonesky.apk', True, False, False),
            'com.android.gms': ('/system/product/priv-app/GmsCore/GmsCore.apk', True, False, False),
            'com.android.gsf': ('/system/system_ext/priv-app/GSF/GSF.apk', True, False, False),
            'com.example.bloat': ('/data/app/bloat/base.apk', True, False, False),
        }

    def shell(self, cmd):
        self.calls.append(cmd)
        if '__ALL__' in cmd:
            all_l = ['__ALL__'] + ['package:%s=%s' % (v[0], k) for k, v in self.pkgs.items()]
            act_l = ['__ACT__'] + ['package:%s' % k for k, v in self.pkgs.items() if v[1] and not v[2]]
            dis_l = ['__DIS__'] + ['package:%s' % k for k, v in self.pkgs.items() if v[2]]
            return 0, '\n'.join(all_l + act_l + dis_l)
        if cmd.startswith('am force-stop '):
            return 0, ''
        if cmd.startswith('pm uninstall --user 0 '):
            pkg = cmd.split()[-1]
            if pkg not in self.pkgs:
                return 0, 'Failure [not installed for 0]'
            path, act, dis, apex = self.pkgs[pkg]
            if apex:
                return 0, 'Failure [DELETE_FAILED_INTERNAL_ERROR]'
            self.pkgs[pkg] = (path, False, False, apex)
            return 0, 'Success'
        if cmd.startswith('pm disable-user --user 0 '):
            pkg = cmd.split()[-1]
            path, act, dis, apex = self.pkgs[pkg]
            self.pkgs[pkg] = (path, False, True, apex)
            return 0, 'Package %s new state: disabled-user' % pkg
        if cmd.startswith('pm install-existing --user 0 '):
            pkg = cmd.split()[-1]
            if pkg not in self.pkgs:
                return 0, 'Failure [not found]'
            path, act, dis, apex = self.pkgs[pkg]
            self.pkgs[pkg] = (path, True, False, apex)
            return 0, 'Package %s installed for user: 0' % pkg
        if cmd.startswith('pm enable --user 0 '):
            pkg = cmd.split()[-1]
            path, act, dis, apex = self.pkgs[pkg]
            self.pkgs[pkg] = (path, True, False, apex)
            return 0, 'Package %s new state: enabled' % pkg
        if cmd.startswith('su -c '):
            if not self.root:
                return 1, 'su: inaccessible or not found'
            if cmd == 'su -c id 2>&1':
                return 0, 'uid=0(root) gid=0(root)'
            if 'mount -o remount,rw /' in cmd:
                return 0, 'RW_OK' if self.writable_sys else 'RW_FAIL'
            if 'mount -o remount,ro /' in cmd:
                return 0, ''
            if 'test -d ' + vm_debloat.KSU_HOSTS_MODULE in cmd:
                return 0, 'YES' if self.ksu_hosts_mod else 'NO'
            if 'test -d ' + vm_debloat.KSU_MODULE in cmd:
                return 0, 'YES' if self.ksu_mod else 'NO'
            if 'test -d /data/adb/modules' in cmd:
                return 0, 'KSU' if self.has_ksu else 'NOKSU'
            if 'rm -rf ' + vm_debloat.KSU_HOSTS_MODULE in cmd and 'system/etc/hosts' in cmd:
                self.ksu_hosts_mod = True
                self.hosts_cmd = cmd
                return 0, ''
            if 'rm -rf ' + vm_debloat.KSU_HOSTS_MODULE in cmd:
                self.ksu_hosts_mod = False
                return 0, ''
            if 'mknod ' in cmd:
                self.ksu_mod = True
                return 0, ''
            if 'rm -rf ' + vm_debloat.KSU_MODULE in cmd:
                self.ksu_mod = False
                return 0, ''
            if 'rm -rf ' in cmd:
                return 0, ''
        return 0, ''


class VmDebloatTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix='mumu-vm-test-')
        os.makedirs(os.path.join(self.tmp, 'nx_main'), exist_ok=True)
        os.makedirs(os.path.join(self.tmp, 'nx_device'), exist_ok=True)
        for fn in ('MuMuNxMain.exe', 'MuMuManager.exe', 'adb.exe'):
            open(os.path.join(self.tmp, 'nx_main', fn), 'wb').close()
        self.vms = [FakeVm(0, 'Main', 16384)]

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _run(self, argv):
        def fake_run_tool(exe, *args, timeout=90):
            if exe.endswith('MuMuManager.exe'):
                return 0, json.dumps({v.info['index']: v.info for v in self.vms})
            if args[:1] == ('connect',):
                return 0, 'connected to %s' % args[1]
            if args[:1] == ('-s',) and len(args) >= 4 and args[2] == 'shell':
                dev = args[1]
                for v in self.vms:
                    if '%s:%s' % (v.info['adb_host_ip'], v.info['adb_port']) == dev:
                        return v.shell(args[3])
            return 0, ''

        buf = io.StringIO()
        with mock.patch.object(vm_debloat, 'run_tool', side_effect=fake_run_tool), \
             mock.patch.object(sys, 'argv', ['vm_debloat.py', *argv, '--root', self.tmp]), \
             redirect_stdout(buf):
            vm_debloat.main()
        return buf.getvalue()

    def test_status_classifies_all_states(self):
        out = self._run(['status', '--system', '--no-gms'])
        self.assertIn('active', out)
        self.assertIn('disabled', out)
        self.assertIn('removed', out)
        self.assertIn('absent', out)
        self.assertIn('com.mumu.store', out)
        self.assertIn('com.android.vending', out)

    def test_default_apply_only_touches_mumu_tier_and_is_idempotent(self):
        out = self._run(['apply'])
        self.assertIn('removed  [mumu]', out)
        self.assertFalse(self.vms[0].pkgs['com.mumu.store'][1])
        self.assertTrue(self.vms[0].pkgs['com.android.bluetooth'][1])
        self.assertTrue(self.vms[0].pkgs['com.android.vending'][1])
        out2 = self._run(['apply'])
        self.assertNotIn('removed  [mumu]', out2)
        self.assertIn('(removed)', out2)

    def test_system_apply_falls_back_to_disable_for_apex(self):
        out = self._run(['apply', '--system'])
        self.assertIn('disabled [system]', out)
        self.assertTrue(self.vms[0].pkgs['com.android.bluetooth'][2])
        self.assertTrue(self.vms[0].pkgs['com.android.federatedcompute.services'][2])
        self.assertTrue(self.vms[0].pkgs['com.android.gms'][1])

    def test_restore_reinstalls_removed_and_enables_disabled(self):
        self._run(['apply', '--system'])
        out = self._run(['restore', '--system'])
        self.assertIn('restored [mumu]', out)
        self.assertIn('restored [system]', out)
        self.assertTrue(self.vms[0].pkgs['com.mumu.store'][1])
        self.assertFalse(self.vms[0].pkgs['com.android.bluetooth'][2])
        self.assertTrue(self.vms[0].pkgs['com.android.camera2'][1])

    def test_custom_pkg_and_protected_refusal(self):
        out = self._run(['apply', '--pkg', 'com.example.bloat'])
        self.assertIn('com.example.bloat', out)
        self.assertFalse(self.vms[0].pkgs['com.example.bloat'][1])
        for prot in ('com.sohu.inputmethod.sogou.chuizi', 'app.lawnchair', 'com.android.webview'):
            with self.assertRaises(vm_debloat.Stop):
                self._run(['apply', '--pkg', prot])

    def test_dry_run_makes_no_mutations(self):
        self.vms[0].root = True
        out = self._run(['apply', '--system', '--system-disk', '--dry-run'])
        self.assertIn('dry-run', out)
        self.assertTrue(self.vms[0].pkgs['com.mumu.store'][1])
        self.assertFalse(any('pm uninstall' in c or 'pm disable' in c or 'mknod' in c for c in self.vms[0].calls))

    def test_system_disk_modes(self):
        # No root -> clean Stop
        with self.assertRaises(vm_debloat.Stop):
            self._run(['apply', '--system-disk'])
        # Read-only /system + KernelSU -> whiteout module created & removed on restore
        self.vms[0].root = True
        self.vms[0].writable_sys = False
        out = self._run(['apply', '--system-disk'])
        self.assertIn('KernelSU whiteout created', out)
        self.assertTrue(self.vms[0].ksu_mod)
        rout = self._run(['restore', '--system-disk'])
        self.assertIn('removed  KernelSU module', rout)
        self.assertFalse(self.vms[0].ksu_mod)
        # Writable /system -> deletes dirs with -y
        self.vms[0].writable_sys = True
        wout = self._run(['apply', '--system-disk', '-y'])
        self.assertIn('deleted  system-disk:', wout)
        self.assertTrue(any('rm -rf ' in c and 'com.mumu.store_overseas' in c for c in self.vms[0].calls))

    def test_render_hosts_format(self):
        text = vm_debloat.render_hosts()
        self.assertIn('127.0.0.1       localhost', text)
        self.assertIn('::1             ip6-localhost', text)
        self.assertNotIn('\r', text)
        for d in vm_debloat.HOSTS_BLOCKLIST:
            self.assertIn('0.0.0.0 %s\n' % d, text)

    def test_hosts_modes(self):
        # No root -> clean Stop
        with self.assertRaises(vm_debloat.Stop):
            self._run(['apply', '--hosts'])
        # Missing /data/adb/modules -> clean Stop
        self.vms[0].root = True
        self.vms[0].has_ksu = False
        with self.assertRaises(vm_debloat.Stop):
            self._run(['apply', '--hosts'])
        # Dry run makes no mutations
        self.vms[0].has_ksu = True
        self.vms[0].calls.clear()
        dout = self._run(['apply', '--hosts', '--dry-run'])
        self.assertIn('dry-run  hosts', dout)
        self.assertFalse(self.vms[0].ksu_hosts_mod)
        # Apply installs mumu_vm_hosts without touching mumu_vm_debloat
        self.vms[0].ksu_mod = True
        out = self._run(['apply', '--hosts'])
        self.assertIn('KernelSU hosts blocklist created', out)
        self.assertTrue(self.vms[0].ksu_hosts_mod)
        self.assertIn('api.mumuglobal.com', self.vms[0].hosts_cmd)
        # Status reports installed
        sout = self._run(['status', '--hosts'])
        self.assertIn('mumu_vm_hosts: installed', sout)
        # Restore removes only mumu_vm_hosts
        rout = self._run(['restore', '--hosts'])
        self.assertIn('removed  KernelSU hosts module', rout)
        self.assertFalse(self.vms[0].ksu_hosts_mod)
        self.assertTrue(self.vms[0].ksu_mod)

    def test_vm_index_filter(self):
        self.vms.append(FakeVm(1, 'Second', 16416))
        out = self._run(['status', '-v', '1'])
        self.assertIn('VM 1 "Second"', out)
        self.assertNotIn('VM 0 "Main"', out)
        with self.assertRaises(vm_debloat.Stop):
            self._run(['status', '-v', '9'])


if __name__ == '__main__':
    res = unittest.main(verbosity=2, exit=False)
    sys.exit(0 if res.result.wasSuccessful() else 1)
