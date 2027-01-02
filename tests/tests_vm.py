"""Automated unit tests for debloat/vm_debloat.py (uses fake ADB/MuMuManager/HTTP, never touches live VMs)."""
import base64, hashlib, io, json, os, re, shutil, sqlite3, struct, subprocess, sys, tarfile, tempfile, unittest, zipfile
import xml.etree.ElementTree as ET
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
        self.has_bindhosts = False
        self.bindhosts_blacklist = '# user header\nexample.com\n'
        self.sys_hosts = '127.0.0.1       localhost\n::1             ip6-localhost\n'
        self.installed_ksu_mods = {}
        self.hosts_cmd = ''
        self.sys_server_pid = 100
        self.home_role = 'app.lawnchair'
        self.ime_installed = ['com.sohu.inputmethod.sogou.chuizi/.SogouIME']
        self.ime_enabled = ['com.sohu.inputmethod.sogou.chuizi/.SogouIME']
        self.ime_default = 'com.sohu.inputmethod.sogou.chuizi/.SogouIME'
        self.show_ime_with_hard_keyboard = None
        self.fail_ime_set = False
        self.calls = []
        # pkg -> (apk_path, active, disabled, apex_no_uninstall)
        self.pkgs = {
            'com.mumu.store': ('/system/priv-app/com.mumu.store_overseas/base.apk', True, False, False),
            'com.mumu.acc': ('/system/priv-app/com.mumu.acc_overseas/base.apk', False, False, False),
            'com.android.bluetooth': ('/apex/bt/Bluetooth.apk', True, False, True),
            'com.android.camera2': ('/system/product/app/Camera2/Camera2.apk', False, True, False),
            'com.android.federatedcompute.services': ('/apex/fc/FC.apk', True, False, True),
            'com.android.vending': ('/system/product/priv-app/Phonesky/Phonesky.apk', True, False, False),
            'com.android.gms': ('/system/product/priv-app/GmsCore/GmsCore.apk', True, False, False),
            'com.android.gsf': ('/system/system_ext/priv-app/GSF/GSF.apk', True, False, False),
            'com.example.bloat': ('/data/app/bloat/base.apk', True, False, False),
            vm_debloat.SOGOU_PKG: ('/system/priv-app/Sogou/Sogou.apk', True, False, False),
            'app.lawnchair': ('/system/priv-app/Lawnchair_overseas/Lawnchair.apk', True, False, False),
        }

    def shell(self, cmd):
        self.calls.append(cmd)
        if '__ALL__' in cmd:
            all_l = ['__ALL__'] + ['package:%s=%s' % (v[0], k) for k, v in self.pkgs.items()]
            act_l = ['__ACT__'] + ['package:%s' % k for k, v in self.pkgs.items() if v[1] and not v[2]]
            dis_l = ['__DIS__'] + ['package:%s' % k for k, v in self.pkgs.items() if v[2]]
            return 0, '\n'.join(all_l + act_l + dis_l)
        if cmd == 'ime list -a -s':
            return 0, '\n'.join(self.ime_installed)
        if cmd == 'ime list -s':
            return 0, '\n'.join(self.ime_enabled)
        if cmd == 'settings get secure default_input_method':
            return 0, self.ime_default
        if cmd == 'settings get secure show_ime_with_hard_keyboard':
            return 0, '' if self.show_ime_with_hard_keyboard is None else self.show_ime_with_hard_keyboard
        if cmd.startswith('settings put secure show_ime_with_hard_keyboard '):
            self.show_ime_with_hard_keyboard = cmd.split()[-1]
            return 0, ''
        if cmd == 'settings delete secure show_ime_with_hard_keyboard':
            self.show_ime_with_hard_keyboard = None
            return 0, ''
        if cmd.startswith('ime enable '):
            ime = cmd.split()[-1]
            if ime not in self.ime_enabled:
                self.ime_enabled.append(ime)
            return 0, 'Input method %s: now enabled' % ime
        if cmd.startswith('ime set '):
            ime = cmd.split()[-1]
            if not self.fail_ime_set:
                self.ime_default = ime
            return 0, 'Input method %s selected' % ime
        if cmd.startswith('cmd role get-role-holders '):
            return 0, self.home_role
        if cmd.startswith('cmd role add-role-holder '):
            self.home_role = cmd.split()[-1]
            return 0, ''
        if cmd.startswith('cmd package resolve-activity '):
            return 0, self.home_role + '/.LawnchairLauncher'
        if cmd.startswith('cmd package install-existing ') or cmd.startswith('am start '):
            return 0, ''
        if cmd.startswith('am force-stop ') or cmd.startswith('rm -f /data/local/tmp/'):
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
            if 'test -d ' + vm_debloat.BINDHOSTS_DIR in cmd:
                return 0, 'BH' if self.has_bindhosts else 'NOBH'
            if 'test -x /data/adb/ksud' in cmd:
                return 0, 'KSUD' if self.has_ksu else 'NOKSUD'
            if 'cat ' + vm_debloat.BINDHOSTS_BLACKLIST in cmd:
                return 0, self.bindhosts_blacklist
            if 'cat /system/etc/hosts' in cmd:
                return 0, self.sys_hosts
            if '> /system/etc/hosts' in cmd and 'printf ' in cmd:
                unq = cmd[len("su -c '"):-1].replace("'\"'\"'", "'") if cmd.startswith("su -c '") else cmd
                inner = unq.split("printf '%s' '", 1)[1].rsplit("' >", 1)[0].replace("'\"'\"'", "'")
                self.sys_hosts = inner
                return 0, ''
            if vm_debloat.BINDHOSTS_BLACKLIST in cmd and 'printf ' in cmd:
                # Unquote the outer su -c '...' shell quoting before parsing printf '%s' '...'
                unq = cmd[len("su -c '"):-1].replace("'\"'\"'", "'") if cmd.startswith("su -c '") else cmd
                inner = unq.split("printf '%s' '", 1)[1].rsplit("' >", 1)[0].replace("'\"'\"'", "'")
                self.bindhosts_blacklist = inner
                if 'rm -rf ' + vm_debloat.KSU_HOSTS_MODULE in cmd:
                    self.ksu_hosts_mod = False
                return 0, ''
            if 'module.prop' in cmd and 'cat /data/adb/modules/' in cmd:
                mid = cmd.split('/data/adb/modules/')[1].split('/')[0]
                if mid in self.installed_ksu_mods:
                    return 0, 'id=%s\nversion=%s\n' % (mid, self.installed_ksu_mods[mid])
                return 0, ''
            if '/data/adb/ksud module install ' in cmd:
                z = cmd.split('ksu_')[1].split('.zip')[0]
                self.installed_ksu_mods[z] = '1.0'
                return 0, 'Success'
            if '/data/adb/ksud module uninstall ' in cmd:
                mid = cmd.split('/data/adb/ksud module uninstall ')[1].split()[0]
                self.installed_ksu_mods.pop(mid, None)
                return 0, ''
            if 'setprop ctl.restart zygote' in cmd:
                self.sys_server_pid += 1
                return 0, ''
            if 'test -d ' + vm_debloat.KSU_HOSTS_MODULE in cmd:
                return 0, 'YES' if self.ksu_hosts_mod else 'NO'
            if 'test -d ' + vm_debloat.KSU_MODULE in cmd:
                return 0, 'YES' if self.ksu_mod else 'NO'
            if 'test -d /data/adb/modules && echo YES' in cmd:
                return 0, 'YES' if self.has_ksu else 'NO'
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
        self.cache = os.path.join(self.tmp, 'cache')
        os.makedirs(os.path.join(self.tmp, 'nx_main'), exist_ok=True)
        os.makedirs(os.path.join(self.tmp, 'nx_device'), exist_ok=True)
        for fn in ('MuMuNxMain.exe', 'MuMuManager.exe', 'adb.exe'):
            open(os.path.join(self.tmp, 'nx_main', fn), 'wb').close()
        self.vms = [FakeVm(0, 'Main', 16384)]

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _run(self, argv):
        self.root_sh = []
        def fake_run_tool(exe, *args, timeout=90):
            if exe.endswith('MuMuManager.exe') and args[0] == 'sh':
                self.root_sh.append(base64.b64decode(args[4].split()[1]).decode())
                return 0, 'kbd-config-ok desktop-icons-removed 2'
            if 'get-role-holders' in args[-1]:
                return 0, vm_debloat.BROWSER_PKG
            if exe.endswith('MuMuManager.exe'):
                return 0, json.dumps({v.info['index']: v.info for v in self.vms})
            if args[:1] == ('connect',):
                return 0, 'connected to %s' % args[1]
            if args[:1] == ('install',):
                self.vms[0].ime_installed.append(vm_debloat.KBD_IME)
                return 0, 'Success'
            if args[:1] == ('push',):
                return 0, '1 file pushed'
            if args[:1] == ('-s',) and len(args) >= 4 and args[2] == 'shell':
                dev = args[1]
                for v in self.vms:
                    if '%s:%s' % (v.info['adb_host_ip'], v.info['adb_port']) == dev:
                        return v.shell(args[3])
            if args[:1] == ('-s',) and len(args) >= 3 and args[2] == 'install':
                self.vms[0].ime_installed.append(vm_debloat.KBD_IME)
                return 0, 'Success'
            if args[:1] == ('-s',) and len(args) >= 3 and args[2] == 'push':
                return 0, '1 file pushed'
            return 0, ''

        buf = io.StringIO()
        with mock.patch.object(vm_debloat, 'run_tool', side_effect=fake_run_tool), \
             mock.patch.object(sys, 'argv', ['vm_debloat.py', *argv, '--root', self.tmp, '--cache-dir', self.cache]), \
             redirect_stdout(buf):
            vm_debloat.main()
        return buf.getvalue()

    def test_status_classifies_all_states(self):
        out = self._run(['status', '--system', '--no-gms'])
        for kw in ('active', 'disabled', 'removed', 'absent', 'com.mumu.store', 'com.android.vending'):
            self.assertIn(kw, out)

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
        with self.assertRaises(vm_debloat.Stop):
            self._run(['apply', '--system-disk'])
        self.vms[0].root = True
        self.vms[0].writable_sys = False
        out = self._run(['apply', '--system-disk'])
        self.assertIn('KernelSU whiteout created', out)
        self.assertTrue(self.vms[0].ksu_mod)
        rout = self._run(['restore', '--system-disk'])
        self.assertIn('removed  KernelSU module', rout)
        self.assertFalse(self.vms[0].ksu_mod)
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
        with self.assertRaises(vm_debloat.Stop):
            self._run(['apply', '--hosts'])
        self.vms[0].root = True
        self.vms[0].has_ksu = False
        with self.assertRaises(vm_debloat.Stop):
            self._run(['apply', '--hosts'])
        self.vms[0].has_ksu = True
        dout = self._run(['apply', '--hosts', '--dry-run'])
        self.assertIn('dry-run  hosts', dout)
        self.assertFalse(self.vms[0].ksu_hosts_mod)
        self.vms[0].ksu_mod = True
        out = self._run(['apply', '--hosts'])
        self.assertIn('KernelSU hosts blocklist created', out)
        self.assertTrue(self.vms[0].ksu_hosts_mod)
        self.assertIn('api.mumuglobal.com', self.vms[0].hosts_cmd)
        sout = self._run(['status', '--hosts'])
        self.assertIn('mumu_vm_hosts: installed', sout)
        rout = self._run(['restore', '--hosts'])
        self.assertIn('removed  KernelSU hosts module', rout)
        self.assertFalse(self.vms[0].ksu_hosts_mod)
        self.assertTrue(self.vms[0].ksu_mod)

    def test_hosts_bindhosts_integration(self):
        self.vms[0].root = True
        self.vms[0].has_bindhosts = True
        self.vms[0].ksu_hosts_mod = True
        out = self._run(['apply', '--hosts'])
        self.assertIn('updated bindhosts blacklist', out)
        self.assertFalse(self.vms[0].ksu_hosts_mod)
        self.assertIn('example.com', self.vms[0].bindhosts_blacklist)
        self.assertIn(vm_debloat.HOSTS_MARK_BEGIN, self.vms[0].bindhosts_blacklist)
        self.assertIn('api.mumuglobal.com', self.vms[0].bindhosts_blacklist)
        sout = self._run(['status', '--hosts'])
        self.assertIn('bindhosts', sout)
        self.assertIn('active', sout)
        rout = self._run(['restore', '--hosts'])
        self.assertIn('removed  mumu-debloat block', rout)
        self.assertIn('example.com', self.vms[0].bindhosts_blacklist)
        self.assertNotIn(vm_debloat.HOSTS_MARK_BEGIN, self.vms[0].bindhosts_blacklist)

    def test_hosts_writable_system_fallback(self):
        self.vms[0].root = True
        self.vms[0].has_ksu = False
        self.vms[0].writable_sys = False
        with self.assertRaises(vm_debloat.Stop) as ctx:
            self._run(['apply', '--hosts'])
        self.assertIn('writable', str(ctx.exception))
        self.vms[0].writable_sys = True
        dout = self._run(['apply', '--hosts', '--dry-run'])
        self.assertIn('writable system disk', dout)
        self.assertNotIn(vm_debloat.HOSTS_MARK_BEGIN, self.vms[0].sys_hosts)
        out = self._run(['apply', '--hosts'])
        self.assertIn('updated /system/etc/hosts', out)
        self.assertIn('127.0.0.1       localhost', self.vms[0].sys_hosts)
        self.assertIn('0.0.0.0 api.mumuglobal.com', self.vms[0].sys_hosts)
        sout = self._run(['status', '--hosts'])
        self.assertIn('/system/etc/hosts: active', sout)
        first = self.vms[0].sys_hosts
        self._run(['apply', '--hosts'])
        self.assertEqual(self.vms[0].sys_hosts, first)
        rout = self._run(['restore', '--hosts'])
        self.assertIn('removed  mumu-debloat block from /system/etc/hosts', rout)
        self.assertIn('127.0.0.1       localhost', self.vms[0].sys_hosts)
        self.assertNotIn(vm_debloat.HOSTS_MARK_BEGIN, self.vms[0].sys_hosts)

    def test_keyboard_replace_and_restore(self):
        fake_apk = os.path.join(self.tmp, 'plektra.apk')
        with open(fake_apk, 'wb') as f:
            f.write(b'fake-plektra')
        # Failure to activate leaves Sogou enabled
        self.vms[0].fail_ime_set = True
        with self.assertRaises(vm_debloat.Stop):
            self._run(['apply', '--keyboard', '--keyboard-apk', fake_apk])
        self.assertFalse(self.vms[0].pkgs[vm_debloat.SOGOU_PKG][2])
        self.assertIsNone(self.vms[0].show_ime_with_hard_keyboard)
        # Success enables Plektra, sets show_ime_with_hard_keyboard=0, and disables Sogou
        self.vms[0].fail_ime_set = False
        out = self._run(['apply', '--keyboard', '--keyboard-apk', fake_apk])
        self.assertIn('Plektra active', out)
        self.assertNotIn('WARNING', out)
        self.assertIn('plektra_prefs.xml', self.root_sh[0])
        self.assertIn('grey Chrome/Amaze', out)
        out = self._run(['apply', '--browser', '--browser-apk', fake_apk])
        self.assertIn('Cromite is the default browser', out)
        self.assertEqual(self.vms[0].ime_default, vm_debloat.KBD_IME)
        self.assertEqual(self.vms[0].show_ime_with_hard_keyboard, '0')
        self.assertTrue(self.vms[0].pkgs[vm_debloat.SOGOU_PKG][2])
        sout = self._run(['status', '--keyboard'])
        self.assertIn('Plektra=', sout)
        self.assertIn('show_soft_with_hw=0', sout)
        # Restore switches back to Sogou and deletes show_ime_with_hard_keyboard
        rout = self._run(['restore', '--keyboard'])
        self.assertIn('restored keyboard', rout)
        self.assertFalse(self.vms[0].pkgs[vm_debloat.SOGOU_PKG][2])
        self.assertTrue(self.vms[0].ime_default.startswith(vm_debloat.SOGOU_PKG + '/'))
        self.assertIsNone(self.vms[0].show_ime_with_hard_keyboard)

    def test_ksu_modules_template_and_install(self):
        tpl = vm_debloat.load_ksu_template(vm_debloat.DEFAULT_KSU_TEMPLATE)
        ids = [m['id'] for m in tpl]
        for expected in ('zygisksu', 'zygisk_lsposed', 'playintegrityfix', 'tricky_store', 'bindhosts'):
            self.assertIn(expected, ids)

        def fake_http(url, timeout=60):
            if 'releases/latest' in url:
                return json.dumps({
                    'tag_name': '2.0.0',
                    'assets': [{'name': 'LSPosed-v2.0.0-release.zip', 'browser_download_url': 'https://x/lsposed.zip'}],
                }).encode()
            if url.endswith('update.json'):
                return json.dumps({'version': 'v1.0', 'zipUrl': 'https://x/mod.zip'}).encode()
            return b'zipdata'

        self.vms[0].root = True
        self.vms[0].installed_ksu_mods['zygisksu'] = 'v1.5.2'
        with mock.patch.object(vm_debloat, 'http_get_bytes', side_effect=fake_http):
            dout = self._run(['apply', '--ksu-modules', '--dry-run'])
            self.assertIn('already installed', dout)
            self.assertIn('dry-run  ksu-mod', dout)
            out = self._run(['apply', '--ksu-modules'])
            self.assertIn('installed ksu-mod', out)
            for mid in ids:
                self.assertIn(mid, self.vms[0].installed_ksu_mods)
            sout = self._run(['status', '--ksu-modules'])
            self.assertIn('installed', sout)
            rout = self._run(['restore', '--ksu-modules'])
            self.assertIn('removed  ksu-mod', rout)
            self.assertEqual(self.vms[0].installed_ksu_mods, {})

    def test_vm_index_filter(self):
        self.vms.append(FakeVm(1, 'Second', 16416))
        out = self._run(['status', '-v', '1'])
        self.assertIn('VM 1 "Second"', out)
        self.assertNotIn('VM 0 "Main"', out)
        with self.assertRaises(vm_debloat.Stop):
            self._run(['status', '-v', '9'])

    def test_sw_avc_apply_restore_and_base(self):
        script = '\n'.join(vm_debloat.render_sw_avc_install())
        self.assertIn('mumu_sw_avc', script)
        self.assertIn('ro.vendor.nemu.hwcodec.avcdec=0', script)
        self.assertIn('sw-avc-ok', script)

        self.vms[0].root = True
        def fake_root(mgr, idx, lines):
            joined = '\n'.join(lines)
            if 'sw-avc-ok' in joined:
                self.vms[0].installed_ksu_mods['mumu_sw_avc'] = '1.0'
                return 'sw-avc-ok'
            if 'mod=installed' in joined:
                st = 'installed' if 'mumu_sw_avc' in self.vms[0].installed_ksu_mods else 'absent'
                pval = '0' if st == 'installed' else '2'
                return 'mod=%s\nprop=%s' % (st, pval)
            if 'sw-avc-removed' in joined:
                if self.vms[0].installed_ksu_mods.pop('mumu_sw_avc', None):
                    return 'sw-avc-removed'
                return 'sw-avc-absent'
            return ''

        with mock.patch.object(vm_debloat, 'run_as_root', side_effect=fake_root):
            dout = self._run(['apply', '--sw-avc', '--dry-run'])
            self.assertIn('dry-run  KernelSU module mumu_sw_avc', dout)
            out = self._run(['apply', '--sw-avc'])
            self.assertIn('installed KernelSU module mumu_sw_avc', out)
            sout = self._run(['status', '--sw-avc'])
            self.assertIn('installed', sout)
            self.assertIn('avcdec=0', sout)
            rout = self._run(['restore', '--sw-avc'])
            self.assertIn('removed  KernelSU module mumu_sw_avc', rout)
            rout2 = self._run(['restore', '--sw-avc'])
            self.assertIn('not installed', rout2)

        raw_tar, _, manifest = vm_debloat.build_base_tar([], self.tmp, sw_avc=True)
        self.assertIn('sw-avc', manifest['features'])
        with tarfile.open(fileobj=io.BytesIO(raw_tar), mode='r:') as tf:
            names = tf.getnames()
            self.assertIn('sw_avc.sh', names)
            self.assertIn(b'ro.vendor.nemu.hwcodec.avcdec=0', tf.extractfile('sw_avc.sh').read())
            self.assertIn(b'sw_avc.sh', tf.extractfile('boot_completed.sh').read())

    def _make_fake_base_vdi(self):
        mb = 1 << 20
        n = 72
        base_dir = os.path.join(self.tmp, 'nx_device', '15.0', 'vms', 'Fake-15.0-base')
        os.makedirs(base_dir, exist_ok=True)
        path = os.path.join(base_dir, 'system.vdi')
        hdr = bytearray(mb * 2)
        hdr[0x40:0x44] = b'\x7f\x10\xda\xbe'
        struct.pack_into('<II', hdr, 0x154, mb, 2 * mb)
        struct.pack_into('<QI', hdr, 0x170, n * mb, mb)
        struct.pack_into('<II', hdr, 0x180, n, 1)
        bmap = [0xffffffff] * n
        bmap[0] = 0
        struct.pack_into('<%dI' % n, hdr, mb, *bmap)
        # Logical block 0: MBR with extended partition at LBA 10, containing p5..p8 EBR chain
        # p8 at LBA 16 (offset 8192) .. size 64 MB (131072 sectors)
        blk0 = bytearray(mb)
        # Primary partition 4: extended type 0x05 at LBA 10
        struct.pack_into('<BBBBBBBBII', blk0, 446 + 3 * 16, 0, 0, 0, 0, 0x05, 0, 0, 0, 10, 140000)
        blk0[510:512] = b'\x55\xaa'
        for idx, cur_lba in enumerate((10, 12, 14, 16)):
            off = cur_lba * 512
            if idx < 3:
                struct.pack_into('<BBBBBBBBII', blk0, off + 446, 0, 0, 0, 0, 0x83, 0, 0, 0, 1, 1)
                next_rel = (cur_lba + 2) - 10
                struct.pack_into('<BBBBBBBBII', blk0, off + 446 + 16, 0, 0, 0, 0, 0x05, 0, 0, 0, next_rel, 2)
            else:
                # p8: offset 16+16=32 (16384B), 131072 sectors = 64 MB
                struct.pack_into('<BBBBBBBBII', blk0, off + 446, 0, 0, 0, 0, 0x83, 0, 0, 0, 16, 131072)
            blk0[off + 510:off + 512] = b'\x55\xaa'
        with open(path, 'wb') as f:
            f.write(hdr)
            f.write(blk0)
        return path

    def test_base_image_apply_status_restore(self):
        vdi_path = self._make_fake_base_vdi()
        fake_kb = os.path.join(self.tmp, 'plektra.apk')
        with open(fake_kb, 'wb') as f:
            f.write(b'fake-plektra-apk')

        class FakePatch:
            def __init__(self, base_hook):
                self.info = {'kernelsu': '3.3.2', 'base_hook': base_hook, 'ranges': [(0, 512)]}

        def fake_http(url, timeout=60):
            if 'releases/latest' in url:
                return json.dumps({
                    'tag_name': '2.0.0',
                    'assets': [{'name': 'LSPosed-v2.0.0-release.zip', 'browser_download_url': 'https://x/lsposed.zip'}],
                }).encode()
            if url.endswith('update.json'):
                return json.dumps({'version': 'v1.0', 'zipUrl': 'https://x/mod.zip'}).encode()
            return b'fake-ksu-zip'

        with mock.patch.object(vm_debloat, 'running', return_value=[]), \
             mock.patch.object(vm_debloat, 'load_ksu_patches', return_value=[FakePatch(False)]), \
             mock.patch.object(vm_debloat, 'ksu_kind', return_value=(FakePatch(False), 'outdated')):
            sout = self._run(['status', '--base'])
            self.assertIn('NOT READY', sout)
            with self.assertRaises(vm_debloat.Stop):
                self._run(['apply', '--base', '--all', '--keyboard-apk', fake_kb, '--browser-apk', fake_kb])

        with mock.patch.object(vm_debloat, 'running', return_value=['MuMuNxMain.exe']), \
             mock.patch.object(vm_debloat, 'load_ksu_patches', return_value=[FakePatch(True)]), \
             mock.patch.object(vm_debloat, 'ksu_kind', return_value=(FakePatch(True), 'patched')):
            with self.assertRaises(vm_debloat.Stop):
                self._run(['apply', '--base', '--all', '--keyboard-apk', fake_kb, '--browser-apk', fake_kb])

        with mock.patch.object(vm_debloat, 'running', return_value=[]), \
             mock.patch.object(vm_debloat, 'load_ksu_patches', return_value=[FakePatch(True)]), \
             mock.patch.object(vm_debloat, 'ksu_kind', return_value=(FakePatch(True), 'patched')), \
             mock.patch.object(vm_debloat, 'http_get_bytes', side_effect=fake_http):
            dout = self._run(['apply', '--base', '--all', '--dry-run'])
            self.assertIn('dry-run  base', dout)
            self.assertIn('hook=ready', dout)
            out = self._run(['apply', '--base', '--all', '--keyboard-apk', fake_kb, '--browser-apk', fake_kb])
            self.assertIn('patched  Fake-15.0-base', out)
            self.assertIn('keyboard:plektra', out)
            self.assertNotIn('launcher:', out)
            self.assertIn('ksu-modules', out)
            sout = self._run(['status', '--base'])
            self.assertIn('hook:    ready', sout)
            self.assertIn('payload: id=', sout)
            # Verify USTAR tar contents stored in p8
            with vm_debloat.Vdi(vdi_path) as v:
                p8_off, _, meta = vm_debloat.read_base_header(v)
                self.assertIsNotNone(meta)
                tar_data = v.read(p8_off + vm_debloat.BASE_HDR_SIZE, meta['blocks'] * vm_debloat.BASE_TAR_BLOCK)
                self.assertEqual(hashlib.sha256(tar_data).hexdigest(), meta['sha256'])
                with tarfile.open(fileobj=io.BytesIO(tar_data), mode='r:') as tf:
                    names = tf.getnames()
                    for req in ('post_mount.sh', 'boot_completed.sh', 'manifest.json', 'bloat_dirs.txt',
                                'bloat_pkgs.txt', 'apps/plektra.apk/plektra.apk', 'mumu_ime_bridge.apk', 'lspd_bridge.sh',
                                'hosts', 'hosts_domains.txt', 'kbd_config.sh', 'launcher.sh', 'apps/browser.apk/browser.apk'):
                        self.assertIn(req, names)
                    self.assertNotIn('lawnchair16.apk', names)
                    pm_sh = tf.extractfile('post_mount.sh').read()
                    bc_sh = tf.extractfile('boot_completed.sh').read()
                    self.assertNotIn(b'\r', pm_sh)
                    self.assertIn(b'rm -rf /data/system/package_cache/*', pm_sh)
                    self.assertNotIn(b'/system/priv-app/Lawnchair', pm_sh)
                    self.assertNotIn(b'\r', bc_sh)
                    self.assertNotIn(b'lawnchair16.apk', bc_sh)
                    self.assertTrue(any(n.startswith('ksu/') and n.endswith('.zip') for n in names))
            # Restore clears header cleanly
            rout = self._run(['restore', '--base'])
            self.assertIn('cleared  Fake-15.0-base', rout)
            with vm_debloat.Vdi(vdi_path) as v:
                _, _, meta2 = vm_debloat.read_base_header(v)
                self.assertIsNone(meta2)

        # Incompatible flags rejected cleanly
        with self.assertRaises(vm_debloat.Stop):
            self._run(['apply', '--base', '-v', '0'])
        with self.assertRaises(vm_debloat.Stop):
            self._run(['apply', '--base', '--system-disk'])

    def test_android12_coexistence(self):
        # find_adb falls back to nx_device/12.0/shell/adb.exe when nx_main and 15.0 have none
        adb_tmp = tempfile.mkdtemp(prefix='mumu-adb12-')
        self.addCleanup(shutil.rmtree, adb_tmp, True)
        adb12 = os.path.join(adb_tmp, 'nx_device', '12.0', 'shell', 'adb.exe')
        os.makedirs(os.path.dirname(adb12), exist_ok=True)
        with open(adb12, 'wb') as f:
            f.write(b'fake-adb')
        self.assertEqual(vm_debloat.find_adb(adb_tmp), adb12)

        # Create unsupported Android 12 base image only
        base12_dir = os.path.join(self.tmp, 'nx_device', '12.0', 'vms', 'Fake-12.0-base')
        os.makedirs(base12_dir, exist_ok=True)
        vdi12 = os.path.join(base12_dir, 'system.vdi')
        hdr = bytearray(1 << 20)
        hdr[0x40:0x44] = b'\x7f\x10\xda\xbe'
        struct.pack_into('<II', hdr, 0x154, 512, 1024)
        struct.pack_into('<QI', hdr, 0x170, 1 << 20, 1 << 20)
        struct.pack_into('<II', hdr, 0x180, 1, 0)
        with open(vdi12, 'wb') as f:
            f.write(hdr)

        class FakePatch:
            def __init__(self):
                self.info = {'kernelsu': '3.3.2', 'base_hook': True, 'ranges': [(0, 512)]}

        fake_kb = os.path.join(self.tmp, 'plektra.apk')
        with open(fake_kb, 'wb') as f:
            f.write(b'fake-plektra-apk')

        def fake_kind(path, patches):
            if '12.0' in path:
                return None, None
            return patches[0], 'patched'

        # Only Android 12 present: status reports unsupported, dry-run skips, apply raises Stop
        with mock.patch.object(vm_debloat, 'running', return_value=[]), \
             mock.patch.object(vm_debloat, 'load_ksu_patches', return_value=[FakePatch()]), \
             mock.patch.object(vm_debloat, 'ksu_kind', side_effect=fake_kind):
            sout = self._run(['status', '--base'])
            self.assertIn('unsupported', sout)
            self.assertNotIn('kernelsu.bat', sout)
            dout = self._run(['apply', '--base', '--dry-run'])
            self.assertIn('skipped (unsupported base image)', dout)
            with self.assertRaises(vm_debloat.Stop):
                self._run(['apply', '--base'])

        # Android 12 + Android 15 both present: Android 12 skipped, Android 15 patched
        vdi15 = self._make_fake_base_vdi()
        with mock.patch.object(vm_debloat, 'running', return_value=[]), \
             mock.patch.object(vm_debloat, 'load_ksu_patches', return_value=[FakePatch()]), \
             mock.patch.object(vm_debloat, 'ksu_kind', side_effect=fake_kind):
            dout = self._run(['apply', '--base', '--dry-run'])
            self.assertIn('Fake-12.0-base: skipped', dout)
            self.assertIn('Fake-15.0-base: hook=ready', dout)
            out = self._run(['apply', '--base'])
            self.assertIn('skipped  Fake-12.0-base', out)
            self.assertIn('patched  Fake-15.0-base', out)
            with vm_debloat.Vdi(vdi15) as v:
                _, _, meta = vm_debloat.read_base_header(v)
                self.assertIsNotNone(meta)


class TestProvisionScripts(unittest.TestCase):
    def test_plektra_config(self):
        sh = '\n'.join(vm_debloat.render_kbd_config(vm_debloat.KBD_CONFIG))
        xml = next(base64.b64decode(l.split()[1]).decode() for l in sh.split('\n') if 'plektra_prefs.xml"' in l and 'echo ' in l and 'base64' in l)
        got = {e.get('name'): e.get('value') or e.text or '' for e in ET.fromstring(xml)}
        with zipfile.ZipFile(vm_debloat.KBD_CONFIG) as z:
            want = json.loads(z.read('prefs/plektra_prefs.json'))['entries']
        for k, e in want.items():
            self.assertEqual(got[k], str(e['value']).lower() if e['type'] == 'boolean' else e['value'])
        self.assertEqual(got['tutorial_completed'], 'true')

    def test_base_boot_script(self):
        sh = vm_debloat.render_base_post_mount()
        # mounting an app after the masks would show it in every masked folder
        self.assertLess(sh.index('"$MB/apps/$f" "/$d"'), sh.index('"$EMPTY" "/$d"'))
        masked = {rel for _, rel, _, _ in vm_debloat.build_targets(include_system=True)}
        for _, slot in vm_debloat.BASE_APPS:
            self.assertIn(slot, masked)

    @unittest.skipUnless(shutil.which('sh') and os.name == 'posix', 'needs a POSIX shell')
    def test_launcher_patch(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        src, spec = os.path.join(tmp, 'app.apk'), os.path.join(tmp, 'e.json')
        with open(src, 'wb') as f:
            f.write(b'0123456789')
        for sha, used in ((hashlib.sha256(b'01\x05\xff456789').hexdigest(), True), ('0' * 64, False)):
            with open(spec, 'w') as f:
                json.dump([{'path': src, 'sha256': sha, 'edits': [{'offset': 2, 'new': '05ff'}]}], f)
            sh = 'mount() { echo "mount $*"; }; MB=%s; ID=%s; %s' % (tmp, sha[:4], '\n'.join(vm_debloat.render_launcher_patch(spec)))
            out = subprocess.run(['sh', '-c', sh], capture_output=True, text=True).stdout
            self.assertEqual('mount -o bind' in out, used)
        with open(src, 'rb') as f:
            self.assertEqual(f.read(), b'0123456789')

    def test_desktop_cleanup(self):
        def clean(extra=()):
            db = sqlite3.connect(':memory:')
            self.addCleanup(db.close)
            db.execute('CREATE TABLE favorites (_id, title, container, screen, cellX, cellY, intent, restored)')
            url = '#Intent;package=x;S.mumu_item_download_url=https;end'
            db.executemany('INSERT INTO favorites VALUES (?,?,?,?,?,?,?,?)', [
                (1, 'Gadget', -100, 0, 2, 0, None, 0), (2, 'Play', 1, 0, 0, 0, '#Intent;end', 0), (3, 'Settings', -101, 0, 0, 0, '#Intent;end', 0),
                (4, 'Chrome', 1, 0, 1, 0, url, 7), (5, 'Amaze', 1, 0, 0, 1, url, 7), *extra])
            for q in vm_debloat.desktop_cleanup_sql():
                last = db.execute(q).fetchall()
            return last[0][0], db.execute('SELECT title, container, cellX FROM favorites ORDER BY _id').fetchall()
        self.assertEqual(clean(), (1, [('Play', -100, 2), ('Settings', -101, 0)]))
        n, rows = clean([(6, 'Game', 1, 0, 1, 1, '#Intent;end', 0)])
        self.assertEqual((n, len(rows)), (0, 6))


class TestFixboot(unittest.TestCase):
    OK = {'dynamic_low_frame_rate_limit': '50', 'max_frame_rate': '60', 'resolution_mode': 'tablet.2'}
    BAD = {'dynamic_low_frame_rate_limit': '-1', 'max_frame_rate': '0', 'resolution_mode': 'custom',
           'resolution_width.custom': '0.000000'}

    def setUp(self):
        def vm(i, proc, android, ms=0):
            return {'index': str(i), 'android_version': '15.0', 'is_process_started': proc,
                    'is_android_started': android, 'launch_time': ms}
        self.vms = {'0': vm(0, True, True), '1': vm(1, False, False), '2': vm(2, True, False, 5000),
                    '3': vm(3, True, False, 5000), '4': vm(4, True, False, 200000)}
        self.cfg = {'0': dict(self.OK), '1': dict(self.BAD), '2': dict(self.BAD), '3': dict(self.OK), '4': dict(self.OK)}
        self.calls, self.closing, self.boots = [], {}, True

    def tool(self, exe, *a, timeout=90):
        if a[0] == 'info':
            for i in [i for i, n in self.closing.items() if n == 0]:
                self.vms[i]['is_process_started'] = False
            self.closing = {i: n - 1 for i, n in self.closing.items() if n}
            return 0, json.dumps(self.vms)
        i = a[2]
        if a[0] == 'setting' and '-a' in a:
            return 0, json.dumps(self.cfg[i])
        self.calls.append(a)
        if a[0] == 'setting':
            self.cfg[i].update(zip(a[4::4], a[6::4]))
        elif a[3] == 'shutdown':
            self.closing[i] = 2
        elif a[3] == 'launch' and not self.vms[i]['is_process_started']:
            self.vms[i].update(is_process_started=True, is_android_started=self.boots)
        return 0, '{"errcode": 0}'

    def run_fix(self, root='root', **kw):
        out, clock = io.StringIO(), iter(range(0, 100000, 5))
        with mock.patch.object(vm_debloat, 'run_tool', side_effect=self.tool), \
                mock.patch.object(vm_debloat, 'find_manager', return_value='mgr'), \
                mock.patch.object(vm_debloat.time, 'sleep'), \
                mock.patch.object(vm_debloat.time, 'monotonic', side_effect=lambda: next(clock)), redirect_stdout(out):
            vm_debloat.fixboot(root, **kw)
        return out.getvalue()

    def test_fixes_bad_settings_and_restarts_only_stuck_vms(self):
        self.run_fix()
        self.assertEqual({c[2] for c in self.calls if c[0] == 'setting'}, {'1', '2'})
        self.assertEqual({c[2] for c in self.calls if c[0] == 'control'}, {'2', '4'})
        self.assertEqual(vm_debloat.fixboot_wants(self.cfg['2']), {})
        self.assertTrue(self.vms['2']['is_android_started'])

    def test_low_fps_alone_is_repaired_and_valid_values_kept(self):
        self.assertEqual(vm_debloat.fixboot_wants(dict(self.OK, dynamic_low_frame_rate_limit='-1')),
                         {'dynamic_low_frame_rate_limit': '50'})
        self.assertEqual(vm_debloat.fixboot_wants({'dynamic_low_frame_rate_limit': '15', 'max_frame_rate': '120',
                                                   'resolution_mode': 'custom', 'resolution_width.custom': '800.0'}), {})

    def test_repairs_manager_defaults(self):
        root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, root, True)
        path = os.path.join(root, 'configs', 'main', 'customer_config.json')
        os.makedirs(os.path.dirname(path))
        bad = {'setting': {'frame_setting': {'fps_limit_low': '-1'}, 'render': {'a': '1'}}}
        with open(path, 'w') as f:
            json.dump(bad, f)
        with mock.patch.object(vm_debloat, 'running', return_value=['MuMuNxMain.exe']):
            self.run_fix(root=root, dry_run=True)
            with open(path) as f:
                self.assertEqual(json.load(f), bad)
            self.assertIn('exit MuMu from the tray', self.run_fix(root=root))
            with open(path) as f:
                self.assertEqual(json.load(f), {'setting': {'render': {'a': '1'}}})
            self.assertNotIn('exit MuMu', self.run_fix(root=root))

    def test_dry_run_filter_and_failure(self):
        self.assertIn('restart', self.run_fix(indexes=['2'], dry_run=True))
        self.assertEqual(self.calls, [])
        with self.assertRaises(vm_debloat.Stop):
            self.run_fix(indexes=['9'])
        self.boots = False
        with self.assertRaises(vm_debloat.Stop):
            self.run_fix(indexes=['2'])
        self.assertEqual({c[2] for c in self.calls}, {'2'})


if __name__ == '__main__':
    res = unittest.main(verbosity=2, exit=False)
    sys.exit(0 if res.result.wasSuccessful() else 1)
