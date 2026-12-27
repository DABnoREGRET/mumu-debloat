"""Optional ADB helper to debloat running MuMuPlayer Android 15 VMs. Python 3.8+, stdlib only.

  vm_debloat.py status  [--root DIR] [-v IDX] [--system] [--no-gms] [--system-disk] [--hosts]
  vm_debloat.py apply   [--root DIR] [-v IDX] [--system] [--no-gms] [--system-disk] [--hosts] [--dry-run] [-y]
  vm_debloat.py restore [--root DIR] [-v IDX] [--system] [--no-gms] [--system-disk] [--hosts] [--dry-run]

Tiers:
  default     MuMu/NetEase bloat only (store, acc, shared SDK, cloner, OAID, NLP, Chromium)
  --system    Complete system VM debloat (default + AOSP/Google/telemetry bloat; alias: --full)
  --no-gms    Opt-in removal of Play Store, Play Services, and Google Services Framework
  --pkg PKG   Add extra package name(s) (repeatable; protected core packages are refused)

System partition mode (optional, requires root granted to Shell in KernelSU Manager):
  --system-disk   Also remove system APK dirs. On a writable system disk (remount,rw succeeds),
                  deletes validated APK dirs permanently (requires confirmation or -y). On a
                  read-only shared system.vdi with KernelSU, creates a reversible whiteout
                  module at /data/adb/modules/mumu_vm_debloat. Alias: --root-purge.
  --hosts         Install a reversible KernelSU systemless /system/etc/hosts overlay at
                  /data/adb/modules/mumu_vm_hosts blocking MuMu/NetEase telemetry & ad domains.
"""
import argparse, json, os, re, shutil, subprocess, sys

from debloat import Stop, confirm_purge, find_root

KSU_MODULE = '/data/adb/modules/mumu_vm_debloat'
KSU_HOSTS_MODULE = '/data/adb/modules/mumu_vm_hosts'
HOSTS_BLOCKLIST = (
    # MuMu Global / NetEase telemetry & ads
    'api.mumuglobal.com',
    'pro-api.mumuplayer.com',
    'api.mumu.netease.com',
    'api-pro.mumu.163.com',
    'api.mumu.nie.netease.com',
    'active.mumu.163.com',
    'mumu-apk.fp.ps.netease.com',
    'nemu.fp.ps.netease.com',
    'sentry.netease.com',
    'crash.nie.netease.com',
    'stat.nie.netease.com',
    'adl.netease.com',
    'gvod.nie.netease.com',
    'sensorsdata.analytics.netease.com',
    'fcount-api.webapp.easebar.com',
    'sigma-agentlog-a11xxna.proxima.nie.easebar.com',
    'zsos-api.ntes53.netease.com',
    'event.sc.gearupportal.com',
    # Bundled third-party CN tracking SDKs
    'oaid.wps.cn',
    'log.immomo.com',
    'track.tenjin.io',
    'adash.man.aliyuncs.com',
)
ALLOWED_SYS_PARENTS = (
    'system/app',
    'system/priv-app',
    'system/product/app',
    'system/product/priv-app',
    'system/system_ext/app',
    'system/system_ext/priv-app',
)

# (package, system_rel_dir_or_None, description)
TIER_MUMU = (
    ('com.mumu.store', 'system/priv-app/com.mumu.store_overseas', 'MuMu Game Center / App Store'),
    ('com.mumu.acc', 'system/priv-app/com.mumu.acc_overseas', 'MuMu Game Accelerator / UU Booster'),
    ('com.mumu.shared.sdk', 'system/priv-app/com.mumu.shared.sdk', 'MuMu Shared SDK'),
    ('com.netease.mumu.cloner', 'system/priv-app/com.netease.mumu.cloner', 'MuMu App Cloner'),
    ('com.nemu.oaidmanager', 'system/priv-app/com.nemu.oaidmanager', 'NetEase OAID ad-tracking service'),
    ('com.nemu.nlp', 'system/priv-app/com.nemu.nlp', 'NetEase Network Location Provider'),
    ('com.android.chromium', 'system/product/app/TrichromeChrome_overseas', 'Preinstalled MuMu Chromium'),
)

TIER_SYSTEM = (
    ('com.android.bluetooth', None, 'Bluetooth stack (APEX, no VM hardware)'),
    ('com.android.camera2', 'system/product/app/Camera2', 'AOSP Camera'),
    ('com.android.gallery3d', 'system/product/app/Gallery2', 'AOSP Gallery'),
    ('com.google.android.contacts', 'system/product/priv-app/GoogleContacts', 'Google Contacts UI'),
    ('com.google.android.syncadapters.calendar', 'system/product/app/GoogleCalendarSyncAdapter', 'Google Calendar Sync'),
    ('com.google.android.syncadapters.contacts', 'system/product/app/GoogleContactsSyncAdapter', 'Google Contacts Sync'),
    ('com.google.android.play.games', 'system/product/app/PlayGames', 'Google Play Games'),
    ('com.android.wallpaper', 'system/system_ext/priv-app/WallpaperPicker2', 'Wallpaper Picker'),
    ('com.android.htmlviewer', 'system/app/HTMLViewer', 'HTMLViewer'),
    ('com.android.cts.ctsshim', None, 'CTS Shim (APEX)'),
    ('com.android.cts.priv.ctsshim', None, 'CTS Priv Shim (APEX)'),
    ('com.android.federatedcompute.services', None, 'Federated Compute telemetry (APEX)'),
    ('com.android.ondevicepersonalization.services', None, 'On-Device Personalization telemetry (APEX)'),
    ('com.google.android.safetycore', None, 'Google SafetyCore (/data/app)'),
    ('com.google.android.contactkeys', None, 'Google Contact Keys (/data/app)'),
    ('com.google.android.verifier', None, 'Google Key Verifier (/data/app)'),
)

TIER_NO_GMS = (
    ('com.android.vending', 'system/product/priv-app/Phonesky', 'Google Play Store'),
    ('com.android.gms', 'system/product/priv-app/GmsCore', 'Google Play Services'),
    ('com.android.gsf', 'system/system_ext/priv-app/GoogleServicesFramework', 'Google Services Framework'),
)

PROTECTED = frozenset((
    'android',
    'com.android.systemui',
    'com.android.settings',
    'com.android.packageinstaller',
    'com.android.shell',
    'com.android.webview',
    'app.lawnchair',
    'com.sohu.inputmethod.sogou.chuizi',
    'com.android.providers.settings',
    'com.android.providers.media.module',
    'com.android.networkstack',
    'com.android.permissioncontroller',
    'com.android.location.fused',
    'me.weishu.kernelsu',
))


def safe_rel_dir(rel):
    """Validate that a system APK dir is strictly one child under an allowed system dir."""
    if not rel or '\\' in rel or '..' in rel or rel.startswith('/'):
        raise Stop('refusing unsafe system path: %r' % (rel,))
    parts = rel.split('/')
    if len(parts) < 3 or not parts[-1] or not re.match(r'^[A-Za-z0-9._-]+$', parts[-1]):
        raise Stop('refusing unexpected system path: %r' % (rel,))
    parent = '/'.join(parts[:-1])
    if parent not in ALLOWED_SYS_PARENTS:
        raise Stop('refusing path outside allowed system dirs: %r' % (rel,))
    return rel


def build_targets(include_system=False, no_gms=False, extra_pkgs=()):
    """Return ordered list of (pkg, system_rel_dir_or_None, tier, desc)."""
    out, seen = [], set()
    groups = [('mumu', TIER_MUMU)]
    if include_system:
        groups.append(('system', TIER_SYSTEM))
    if no_gms:
        groups.append(('no-gms', TIER_NO_GMS))
    for tier, items in groups:
        for pkg, rel_dir, desc in items:
            if pkg not in seen:
                seen.add(pkg)
                out.append((pkg, safe_rel_dir(rel_dir) if rel_dir else None, tier, desc))
    for raw in extra_pkgs:
        pkg = raw.strip()
        if not pkg:
            continue
        if not re.match(r'^[A-Za-z0-9_]+(\.[A-Za-z0-9_]+)+$', pkg):
            raise Stop('invalid package name: %r' % (pkg,))
        if pkg in PROTECTED:
            raise Stop('refusing protected system package: %s' % pkg)
        if pkg not in seen:
            seen.add(pkg)
            out.append((pkg, None, 'custom', 'custom package'))
    return out


def find_adb(root):
    for p in (
        os.path.join(root, 'nx_main', 'adb.exe'),
        os.path.join(root, 'nx_device', '15.0', 'shell', 'adb.exe'),
    ):
        if os.path.isfile(p):
            return p
    return shutil.which('adb') or shutil.which('adb.exe')


def run_tool(exe, *args, timeout=90):
    r = subprocess.run([exe, *args], cwd=os.path.dirname(exe) or None, capture_output=True, timeout=timeout)
    return r.returncode, (r.stdout + r.stderr).decode('utf-8', 'replace').replace('\r', '').strip()


def list_running_vms(root, wanted=None):
    mgr = os.path.join(root, 'nx_main', 'MuMuManager.exe')
    if not os.path.isfile(mgr):
        raise Stop('MuMuManager.exe not found in %s' % os.path.dirname(mgr))
    rc, out = run_tool(mgr, 'info', '-v', 'all')
    try:
        data = json.loads(out)
    except ValueError:
        raise Stop('MuMuManager gave no VM list: %s' % out[:200])
    vms = [data] if isinstance(data, dict) and 'index' in data else list(data.values()) if isinstance(data, dict) else []
    up = [v for v in vms if isinstance(v, dict) and v.get('is_android_started') and v.get('adb_port')]
    if wanted:
        want = {str(w) for w in wanted}
        up = [v for v in up if str(v.get('index')) in want]
    if not up:
        if wanted:
            raise Stop('no running VM matches -v %s. Start it first, then try again.' % ', '.join(sorted(want)))
        raise Stop('no VM is running. Start the VM you want to debloat, then run this again.')
    return up


def parse_pkg_list(text):
    """Parse `pm list packages` or `pm list packages -u -f` lines into {pkg: apk_path_or_None}."""
    res = {}
    for line in text.splitlines():
        line = line.strip()
        if not line.startswith('package:'):
            continue
        body = line[8:]
        if '=' in body:
            path, pkg = body.rsplit('=', 1)
            res[pkg.strip()] = path.strip()
        elif body:
            res[body.strip()] = None
    return res


def query_vm_state(adb, dev):
    """Query all/active/disabled packages in one shell round-trip."""
    cmd = (
        'echo __ALL__; pm list packages -u -f; '
        'echo __ACT__; pm list packages; '
        'echo __DIS__; pm list packages -d'
    )
    _, out = run_tool(adb, '-s', dev, 'shell', cmd)
    sections = {'ALL': [], 'ACT': [], 'DIS': []}
    cur = None
    for line in out.splitlines():
        s = line.strip()
        if s == '__ALL__':
            cur = 'ALL'
        elif s == '__ACT__':
            cur = 'ACT'
        elif s == '__DIS__':
            cur = 'DIS'
        elif cur:
            sections[cur].append(s)
    all_pkgs = parse_pkg_list('\n'.join(sections['ALL']))
    act_pkgs = set(parse_pkg_list('\n'.join(sections['ACT'])))
    dis_pkgs = set(parse_pkg_list('\n'.join(sections['DIS'])))
    return all_pkgs, act_pkgs, dis_pkgs


def classify(pkg, all_pkgs, act_pkgs, dis_pkgs):
    if pkg in dis_pkgs:
        return 'disabled'
    if pkg in act_pkgs:
        return 'active'
    if pkg in all_pkgs:
        return 'removed'
    return 'absent'


def sh_quote(s):
    return "'" + s.replace("'", "'\"'\"'") + "'"


def check_root(adb, dev):
    _, out = run_tool(adb, '-s', dev, 'shell', 'su -c id 2>&1')
    return 'uid=0(' in out


def render_hosts(domains=HOSTS_BLOCKLIST):
    lines = [
        '127.0.0.1       localhost',
        '::1             ip6-localhost',
        '',
        '# MuMu / NetEase telemetry & ad blocking (managed by mumu-debloat)',
    ]
    lines.extend('0.0.0.0 %s' % d for d in domains)
    return '\n'.join(lines) + '\n'


def check_ksu_module(adb, dev, mod_path=KSU_MODULE):
    _, out = run_tool(adb, '-s', dev, 'shell', 'su -c "test -d %s && echo YES || echo NO"' % mod_path)
    return 'YES' in out.splitlines()[-1:] if out else False


def apply_hosts(adb, dev, dry_run=False):
    if not check_root(adb, dev):
        raise Stop(
            '--hosts needs root access for Shell. '
            'Open KernelSU Manager in the VM, grant superuser to Shell, and try again.'
        )
    _, ksu_out = run_tool(adb, '-s', dev, 'shell', 'su -c "test -d /data/adb/modules && echo KSU || echo NOKSU"')
    if ksu_out.splitlines()[-1:] != ['KSU']:
        raise Stop(
            '/data/adb/modules was not found. '
            'Enable KernelSU in VM settings and restart the VM first.'
        )
    if dry_run:
        print('dry-run  hosts (%s): %d blocked domains' % (KSU_HOSTS_MODULE, len(HOSTS_BLOCKLIST)))
        return
    prop = (
        'id=mumu_vm_hosts\n'
        'name=MuMu VM Hosts Blocklist\n'
        'version=1.0\n'
        'versionCode=1\n'
        'author=mumu-debloat\n'
        'description=Systemless hosts blocklist for MuMu/NetEase telemetry and ads\n'
    )
    hosts_text = render_hosts()
    script = [
        'set -e',
        'rm -rf %s' % KSU_HOSTS_MODULE,
        'mkdir -p %s/system/etc' % KSU_HOSTS_MODULE,
        "printf '%%s' %s > %s/module.prop" % (sh_quote(prop), KSU_HOSTS_MODULE),
        "printf '%%s' %s > %s/system/etc/hosts" % (sh_quote(hosts_text), KSU_HOSTS_MODULE),
        'chmod 0644 %s/module.prop %s/system/etc/hosts' % (KSU_HOSTS_MODULE, KSU_HOSTS_MODULE),
        'chcon u:object_r:system_file:s0 %s/system/etc/hosts 2>/dev/null || true' % KSU_HOSTS_MODULE,
    ]
    _, out = run_tool(adb, '-s', dev, 'shell', 'su -c %s' % sh_quote('; '.join(script)))
    if not check_ksu_module(adb, dev, KSU_HOSTS_MODULE):
        raise Stop('failed to create KernelSU hosts module %s: %s' % (KSU_HOSTS_MODULE, out[:200]))
    print('module   KernelSU hosts blocklist created at %s (%d domains; reboot VM to apply)' % (
        KSU_HOSTS_MODULE, len(HOSTS_BLOCKLIST)))


def restore_hosts(adb, dev, dry_run=False):
    if not check_root(adb, dev):
        raise Stop(
            '--hosts restore needs root access for Shell. '
            'Grant superuser to Shell in KernelSU Manager, then try again.'
        )
    if dry_run:
        print('dry-run  remove KernelSU hosts module %s (if present)' % KSU_HOSTS_MODULE)
        return
    if check_ksu_module(adb, dev, KSU_HOSTS_MODULE):
        run_tool(adb, '-s', dev, 'shell', 'su -c "rm -rf %s"' % KSU_HOSTS_MODULE)
        print('removed  KernelSU hosts module %s (reboot VM to restore stock hosts)' % KSU_HOSTS_MODULE)
    else:
        print('ok       KernelSU hosts module %s: not installed' % KSU_HOSTS_MODULE)


def apply_system_disk(adb, dev, targets, dry_run=False, yes=False):
    dirs = [rel for _, rel, _, _ in targets if rel]
    if not dirs:
        print('ok       system-disk: no target system APK directories')
        return
    if not check_root(adb, dev):
        raise Stop(
            '--system-disk needs root access for Shell. '
            'Open KernelSU Manager in the VM, grant superuser to Shell, and try again '
            '(or omit --system-disk for standard rootless ADB debloat).'
        )
    # Try writable remount first; fall back to KernelSU systemless whiteout module on read-only shared VDI.
    if dry_run:
        _, ksu = run_tool(adb, '-s', dev, 'shell', 'su -c "test -d /data/adb/modules && echo KSU || echo NOKSU"')
        mode = 'KernelSU module %s' % KSU_MODULE if 'KSU' in ksu else 'writable /system remount'
        print('dry-run  system-disk (%s): %d APK dirs' % (mode, len(dirs)))
        for d in dirs:
            print('         /%s' % d)
        return

    _, rm_out = run_tool(adb, '-s', dev, 'shell', 'su -c "mount -o remount,rw / 2>&1 && echo RW_OK || echo RW_FAIL"')
    if 'RW_OK' in rm_out:
        lines = ['delete   /%s (permanent)' % d for d in dirs]
        confirm_purge(yes, lines)
        try:
            cmds = ['rm -rf %s' % sh_quote('/' + safe_rel_dir(d)) for d in dirs]
            run_tool(adb, '-s', dev, 'shell', 'su -c %s' % sh_quote('; '.join(cmds)))
        finally:
            run_tool(adb, '-s', dev, 'shell', 'su -c "mount -o remount,ro / 2>/dev/null || true"')
        print('deleted  system-disk: %d APK dirs removed (reboot VM to finish)' % len(dirs))
        return

    _, ksu_out = run_tool(adb, '-s', dev, 'shell', 'su -c "test -d /data/adb/modules && echo KSU || echo NOKSU"')
    if ksu_out.splitlines()[-1:] != ['KSU']:
        raise Stop(
            'system partition is read-only and /data/adb/modules was not found. '
            'Install/enable KernelSU or switch the VM system disk to writable.'
        )
    parents = sorted({'/' + d.rsplit('/', 1)[0] for d in dirs})
    prop = (
        'id=mumu_vm_debloat\\n'
        'name=MuMu VM Debloat\\n'
        'version=1.0\\n'
        'versionCode=1\\n'
        'author=mumu-debloat\\n'
        'description=Systemless whiteout removal of MuMu/system bloat APKs\\n'
    )
    script = [
        'set -e',
        'rm -rf %s' % KSU_MODULE,
        'mkdir -p %s' % ' '.join(sh_quote(KSU_MODULE + p) for p in parents),
        'printf %s > %s/module.prop' % (sh_quote(prop), KSU_MODULE),
    ]
    for d in dirs:
        script.append('mknod %s c 0 0' % sh_quote(KSU_MODULE + '/' + safe_rel_dir(d)))
    _, out = run_tool(adb, '-s', dev, 'shell', 'su -c %s' % sh_quote('; '.join(script)))
    if not check_ksu_module(adb, dev):
        raise Stop('failed to create KernelSU module %s: %s' % (KSU_MODULE, out[:200]))
    print('module   KernelSU whiteout created at %s (%d dirs; reboot VM to apply)' % (KSU_MODULE, len(dirs)))


def restore_system_disk(adb, dev, dry_run=False):
    if not check_root(adb, dev):
        raise Stop(
            '--system-disk restore needs root access for Shell. '
            'Grant superuser to Shell in KernelSU Manager, then try again.'
        )
    if dry_run:
        print('dry-run  remove KernelSU module %s (if present)' % KSU_MODULE)
        return
    if check_ksu_module(adb, dev):
        run_tool(adb, '-s', dev, 'shell', 'su -c "rm -rf %s"' % KSU_MODULE)
        print('removed  KernelSU module %s (reboot VM to restore APKs)' % KSU_MODULE)
    else:
        print('ok       KernelSU module %s: not installed' % KSU_MODULE)


def process_vm(adb, vm, mode, targets, system_disk=False, hosts=False, dry_run=False, yes=False):
    idx = vm.get('index', '?')
    name = vm.get('name') or ('VM %s' % idx)
    dev = '%s:%s' % (vm.get('adb_host_ip') or '127.0.0.1', vm['adb_port'])
    run_tool(adb, 'connect', dev)
    all_pkgs, act_pkgs, dis_pkgs = query_vm_state(adb, dev)
    print('=== VM %s "%s" (%s) ===' % (idx, name, dev))

    counts = {'active': 0, 'disabled': 0, 'removed': 0, 'absent': 0}
    for pkg, _, tier, desc in targets:
        state = classify(pkg, all_pkgs, act_pkgs, dis_pkgs)
        counts[state] += 1
        tag = '[%s]' % tier
        if mode == 'status':
            print('%-9s %-8s %-45s %s' % (state, tag, pkg, desc))
        elif mode == 'apply':
            if state in ('removed', 'absent'):
                print('ok       %-8s %-45s (%s)' % (tag, pkg, state))
                continue
            if state == 'disabled':
                print('ok       %-8s %-45s (already disabled)' % (tag, pkg))
                continue
            if dry_run:
                print('dry-run  %-8s %-45s (uninstall/disable)' % (tag, pkg))
                continue
            run_tool(adb, '-s', dev, 'shell', 'am force-stop %s' % pkg)
            _, out = run_tool(adb, '-s', dev, 'shell', 'pm uninstall --user 0 %s' % pkg)
            if 'Success' in out:
                print('removed  %-8s %-45s %s' % (tag, pkg, desc))
            else:
                _, dout = run_tool(adb, '-s', dev, 'shell', 'pm disable-user --user 0 %s' % pkg)
                if 'disabled' in dout.lower() or 'new state' in dout.lower():
                    print('disabled %-8s %-45s %s' % (tag, pkg, desc))
                else:
                    print('FAILED   %-8s %-45s %s' % (tag, pkg, (dout or out)[:120]))
        elif mode == 'restore':
            if state == 'active':
                print('ok       %-8s %-45s (already active)' % (tag, pkg))
                continue
            if state == 'absent':
                print('absent   %-8s %-45s (not on system image)' % (tag, pkg))
                continue
            if dry_run:
                print('dry-run  %-8s %-45s (restore from %s)' % (tag, pkg, state))
                continue
            if state == 'removed':
                _, out = run_tool(adb, '-s', dev, 'shell', 'pm install-existing --user 0 %s' % pkg)
                if 'installed' not in out.lower() and 'success' not in out.lower():
                    print('FAILED   %-8s %-45s %s' % (tag, pkg, out[:120]))
                    continue
            _, eout = run_tool(adb, '-s', dev, 'shell', 'pm enable --user 0 %s' % pkg)
            if 'enabled' in eout.lower() or 'new state' in eout.lower() or state == 'removed':
                print('restored %-8s %-45s %s' % (tag, pkg, desc))
            else:
                print('FAILED   %-8s %-45s %s' % (tag, pkg, eout[:120]))

    if mode == 'status':
        print('summary: %d active, %d disabled, %d removed, %d absent' % (
            counts['active'], counts['disabled'], counts['removed'], counts['absent']))
        if system_disk or hosts:
            if check_root(adb, dev):
                if system_disk:
                    has_mod = check_ksu_module(adb, dev, KSU_MODULE)
                    print('root:    granted (KernelSU module %s: %s)' % (KSU_MODULE, 'installed' if has_mod else 'not installed'))
                if hosts:
                    has_hosts = check_ksu_module(adb, dev, KSU_HOSTS_MODULE)
                    print('hosts:   KernelSU module %s: %s' % (KSU_HOSTS_MODULE, 'installed' if has_hosts else 'not installed'))
            else:
                print('root:    not granted to Shell (omit --system-disk/--hosts for rootless ADB mode)')
    else:
        if system_disk:
            if mode == 'apply':
                apply_system_disk(adb, dev, targets, dry_run=dry_run, yes=yes)
            elif mode == 'restore':
                restore_system_disk(adb, dev, dry_run=dry_run)
        if hosts:
            if mode == 'apply':
                apply_hosts(adb, dev, dry_run=dry_run)
            elif mode == 'restore':
                restore_hosts(adb, dev, dry_run=dry_run)
    print()


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('mode', nargs='?', default='status', choices=('status', 'apply', 'restore'))
    ap.add_argument('--root', help='MuMuPlayer folder (default: found from the registry)')
    ap.add_argument('-v', '--vm', action='append', dest='vms', help='target VM index (repeatable; default: all running)')
    ap.add_argument('--system', '--full', dest='system', action='store_true',
                    help='include complete system VM debloat tier (AOSP/Google/telemetry)')
    ap.add_argument('--no-gms', action='store_true',
                    help='also remove Google Play Store, Play Services, and GSF')
    ap.add_argument('--pkg', action='append', default=[], help='extra package name to include (repeatable)')
    ap.add_argument('--system-disk', '--root-purge', dest='system_disk', action='store_true',
                    help='also remove system APK dirs via root/KernelSU (requires su granted to Shell)')
    ap.add_argument('--hosts', action='store_true',
                    help='install/remove reversible KernelSU systemless /system/etc/hosts blocklist')
    ap.add_argument('--dry-run', action='store_true', help='show what would change without modifying the VM')
    ap.add_argument('-y', '--yes', action='store_true', help='confirm permanent deletion without prompting')
    a = ap.parse_args()

    targets = build_targets(include_system=a.system, no_gms=a.no_gms, extra_pkgs=a.pkg)
    root = find_root(a.root)
    adb = find_adb(root)
    if not adb:
        raise Stop('adb.exe not found in %s or PATH.' % root)
    vms = list_running_vms(root, a.vms)
    print('MuMuPlayer in %s (%d target package%s)\n' % (root, len(targets), '' if len(targets) == 1 else 's'))
    for vm in vms:
        process_vm(adb, vm, a.mode, targets, system_disk=a.system_disk, hosts=a.hosts, dry_run=a.dry_run, yes=a.yes)
    if a.mode != 'status':
        print('Done.')


if __name__ == '__main__':
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(errors='replace')
    try:
        main()
        sys.exit(0)
    except Stop as e:
        print('\nSTOPPED: %s' % e, file=sys.stderr)
    except KeyboardInterrupt:
        print('\nCancelled.', file=sys.stderr)
    sys.exit(1)
