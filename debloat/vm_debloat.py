"""Optional ADB helper to debloat running MuMuPlayer Android 15 VMs. Python 3.8+, stdlib only.

  vm_debloat.py status  [--root DIR] [-v IDX] [--system] [--no-gms] [--system-disk] [--hosts] [--keyboard] [--ksu-modules] [--sw-avc] [--all] [--base]
  vm_debloat.py apply   [--root DIR] [-v IDX] [--system] [--no-gms] [--system-disk] [--hosts] [--keyboard] [--ksu-modules] [--sw-avc] [--all] [--base] [--dry-run] [-y]
  vm_debloat.py restore [--root DIR] [-v IDX] [--system] [--no-gms] [--system-disk] [--hosts] [--keyboard] [--ksu-modules] [--sw-avc] [--all] [--base] [--dry-run]
  vm_debloat.py fixboot [--root DIR] [-v IDX] [--dry-run]  rescue new VMs that hang on first boot

Tiers:
  default     MuMu/NetEase bloat only (store, acc, shared SDK, cloner, OAID, NLP, Chromium)
  --system    Complete system VM debloat (default + AOSP/Google/telemetry bloat; alias: --full)
  --no-gms    Opt-in removal of Play Store, Play Services, and Google Services Framework
  --pkg PKG   Add extra package name(s) (repeatable; protected core packages are refused)

Optional replacements & root features (root flags require su granted to Shell in KernelSU):
  --system-disk   Also remove system APK dirs. On a writable system disk (remount,rw succeeds),
                  deletes validated APK dirs permanently (requires confirmation or -y). On a
                  read-only shared system.vdi with KernelSU, creates a reversible whiteout
                  module at /data/adb/modules/mumu_vm_debloat. Alias: --root-purge.
  --keyboard      Install the Plektra 26.12 physical-keyboard IME, load the settings backup
                  debloat/plektra.zip (--keyboard-config PATH for another one; a Plektra that already
                  has settings keeps them), install debloat/mumu_ime_bridge.apk (LSPosed bridge that
                  forwards Plektra IME events to MuMu nemuinit so game keybinds suspend during text
                  input), then disable com.sohu.inputmethod.sogou.chuizi. --keyboard-apk PATH: local APK.
  --browser       Install Cromite (Chromium with ad blocking, x86_64) and make it the default browser.
                  --browser-apk PATH: local APK.
  --ksu-modules   Install/manage the KernelSU module stack from debloat/ksu_modules.json
                  (override with --ksu-template PATH; add --force to reinstall existing).
  --hosts         Block 22 MuMu/NetEase telemetry & ad domains. If bindhosts is installed,
                  manages a marked block inside /data/adb/bindhosts/blacklist.txt; otherwise
                  creates a reversible KernelSU overlay at /data/adb/modules/mumu_vm_hosts.
  --sw-avc        Opt-in KernelSU module (mumu_sw_avc) setting ro.vendor.nemu.hwcodec.avcdec=0
                  to disable MuMu's buggy c2.qti.avc.decoder and use Android's c2.android.avc.decoder
                  software H.264 decoder (fixes in-game video err 0xe/14 and C2BqBuffer stalls;
                  keeps Vulkan and HEVC/VP9 hardware decoders untouched).
  --all           Preset: --system --keyboard --browser --ksu-modules --hosts (--no-gms, --sw-avc stay opt-in).
  --base          Write/inspect/clear the provisioning payload inside base system.vdi (partition 8)
                  so newly created VMs default to the selected features (requires debloat\\kernelsu.bat
                  applied and MuMuPlayer closed; no ADB or running VM needed).
  fixboot         Fix new VMs that hang on first boot. They inherit a low-fps limit of -1 from a bad
                  configs/main/customer_config.json, eat all RAM and swap, and reset in a loop. fixboot
                  repairs that file, so later VMs are fine, then repairs the VMs that already have the
                  bad values through MuMuManager and restarts those stuck in boot. Valid settings are kept.
"""
import argparse, base64, glob, hashlib, io, json, os, re, shutil, subprocess, sys, tarfile, tempfile, time, urllib.request, zipfile
from xml.sax.saxutils import escape, quoteattr

from debloat import HERE, Stop, add_toolbar, confirm_purge, find_root, fix_vm_defaults, running, writable
from kernelsu import HELPERS, Patch, Vdi, find_base_partition, kind as ksu_kind

BASE_MAGIC = 'MUMUBASE1'
BASE_HDR_SIZE = 4096
BASE_TAR_BLOCK = 4096

KSU_MODULE = '/data/adb/modules/mumu_vm_debloat'
KSU_HOSTS_MODULE = '/data/adb/modules/mumu_vm_hosts'
KSU_SW_AVC_MODULE = '/data/adb/modules/mumu_sw_avc'
BINDHOSTS_DIR = '/data/adb/bindhosts'
BINDHOSTS_BLACKLIST = '/data/adb/bindhosts/blacklist.txt'
HOSTS_MARK_BEGIN = '# BEGIN mumu-debloat'
HOSTS_MARK_END = '# END mumu-debloat'

SOGOU_PKG = 'com.sohu.inputmethod.sogou.chuizi'
KBD_PKG = 'rocks.pkb.plektra'
KBD_IME = 'rocks.pkb.plektra/.inputmethod.PhysicalKeyboardInputMethodService'
KBD_APK_NAME = 'Plektra-26.12-no-accessibility.apk'
KBD_URL = 'https://github.com/pkb-rocks/plektra/releases/download/v26.12/Plektra-26.12-no-accessibility.apk'
KBD_SHA256 = '3178f41a7b35ad4db7db2b52db810de3d4e56252c33dd6f7dbd96436eb19c0e2'
KBD_CONFIG = os.path.join(HERE, 'plektra.zip')
IME_BRIDGE_PKG = 'com.mumu.imebridge'
IME_BRIDGE_APK = os.path.join(HERE, 'mumu_ime_bridge.apk')
BROWSER_PKG = 'org.cromite.cromite'
LAUNCHER_EDITS = os.path.join(HERE, 'launcher.json')
# apps in the base payload are mounted over the folder of a removed app, so the first desktop already has them
BASE_APPS = (('browser.apk', 'system/product/app/TrichromeChrome_overseas'),
             ('plektra.apk', 'system/product/app/Camera2'))
BROWSER_APK_NAME = 'Cromite-153.0.8010.37-x64.apk'
BROWSER_URL = ('https://github.com/uazo/cromite/releases/download/'
               'v153.0.8010.37-11507ac1061b5ea227806f5e84db5a57df6ccf6a/x64_ChromePublic.apk')
BROWSER_SHA256 = 'f63e0c8e97a1796a82d1d2c18ae13115e5a88184e3911b43f903884fe358306a'

DEFAULT_KSU_TEMPLATE = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'ksu_modules.json')
SAFE_ID_RE = re.compile(r'^[A-Za-z0-9._-]+$')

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


def default_cache_dir():
    if os.name == 'nt':
        base = os.environ.get('LOCALAPPDATA') or os.path.expanduser('~')
        return os.path.join(base, 'mumu-debloat', 'cache')
    base = os.environ.get('XDG_CACHE_HOME') or os.path.expanduser('~/.cache')
    return os.path.join(base, 'mumu-debloat')


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def http_get_bytes(url, timeout=60):
    req = urllib.request.Request(url, headers={'User-Agent': 'mumu-debloat/1.0'})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def download_cached(url, cache_dir, filename, expected_sha256=None, timeout=120):
    os.makedirs(cache_dir, exist_ok=True)
    dest = os.path.join(cache_dir, filename)
    if os.path.isfile(dest) and os.path.getsize(dest) > 0:
        if not expected_sha256 or sha256_file(dest) == expected_sha256:
            return dest
    tmp = dest + '.part'
    try:
        data = http_get_bytes(url, timeout=timeout)
        with open(tmp, 'wb') as f:
            f.write(data)
        if expected_sha256 and sha256_file(tmp) != expected_sha256:
            raise Stop('checksum mismatch downloading %s' % filename)
        os.replace(tmp, dest)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)
    return dest


def find_adb(root):
    for p in (
        os.path.join(root, 'nx_main', 'adb.exe'),
        os.path.join(root, 'nx_device', '15.0', 'shell', 'adb.exe'),
        os.path.join(root, 'nx_device', '12.0', 'shell', 'adb.exe'),
    ):
        if os.path.isfile(p):
            return p
    return shutil.which('adb') or shutil.which('adb.exe')


def run_tool(exe, *args, timeout=90):
    r = subprocess.run([exe, *args], cwd=os.path.dirname(exe) or None, capture_output=True, timeout=timeout)
    return r.returncode, (r.stdout + r.stderr).decode('utf-8', 'replace').replace('\r', '').strip()


def find_manager(root):
    mgr = os.path.join(root, 'nx_main', 'MuMuManager.exe')
    if not os.path.isfile(mgr):
        raise Stop('MuMuManager.exe not found in %s' % os.path.dirname(mgr))
    return mgr


def list_vms(root):
    rc, out = run_tool(find_manager(root), 'info', '-v', 'all')
    try:
        data = json.loads(out)
    except ValueError:
        raise Stop('MuMuManager gave no VM list: %s' % out[:200])
    vms = [data] if isinstance(data, dict) and 'index' in data else list(data.values()) if isinstance(data, dict) else []
    return [v for v in vms if isinstance(v, dict)]


def list_running_vms(root, wanted=None):
    up = [v for v in list_vms(root) if v.get('is_android_started') and v.get('adb_port')]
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


def check_ksu_dir(adb, dev, path='/data/adb/modules'):
    _, out = run_tool(adb, '-s', dev, 'shell', 'su -c "test -d %s && echo YES || echo NO"' % path)
    return out.splitlines()[-1:] == ['YES']


def check_ksu_module(adb, dev, mod_path=KSU_MODULE):
    return check_ksu_dir(adb, dev, mod_path)


def render_hosts(domains=HOSTS_BLOCKLIST):
    lines = [
        '127.0.0.1       localhost',
        '::1             ip6-localhost',
        '',
        '# MuMu / NetEase telemetry & ad blocking (managed by mumu-debloat)',
    ]
    lines.extend('0.0.0.0 %s' % d for d in domains)
    return '\n'.join(lines) + '\n'


def strip_marked_block(text, begin=HOSTS_MARK_BEGIN, end=HOSTS_MARK_END):
    out, inside = [], False
    for line in text.replace('\r', '').splitlines():
        s = line.strip()
        if s == begin:
            inside = True
            continue
        if s == end and inside:
            inside = False
            continue
        if not inside:
            out.append(line)
    return '\n'.join(out).rstrip('\n') + ('\n' if out else '')


def merge_marked_block(text, domains=HOSTS_BLOCKLIST, begin=HOSTS_MARK_BEGIN, end=HOSTS_MARK_END):
    base = strip_marked_block(text, begin, end)
    block = [begin] + list(domains) + [end]
    sep = '\n' if base and not base.endswith('\n\n') else ''
    return base + sep + '\n'.join(block) + '\n'


def merge_hosts_file(text, domains=HOSTS_BLOCKLIST, begin=HOSTS_MARK_BEGIN, end=HOSTS_MARK_END):
    entries = ['0.0.0.0 ' + d for d in domains]
    return merge_marked_block(text, entries, begin, end)


def has_bindhosts(adb, dev):
    _, out = run_tool(adb, '-s', dev, 'shell',
                      'su -c "test -d %s -o -d /data/adb/modules/bindhosts && echo BH || echo NOBH"' % BINDHOSTS_DIR)
    return out.splitlines()[-1:] == ['BH']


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
    if dry_run:
        _, ksu = run_tool(adb, '-s', dev, 'shell', 'su -c "test -d /data/adb/modules && echo KSU || echo NOKSU"')
        mode = 'KernelSU module %s' % KSU_MODULE if ksu.splitlines()[-1:] == ['KSU'] else 'writable /system remount'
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
    if not check_ksu_module(adb, dev, KSU_MODULE):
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
    if check_ksu_module(adb, dev, KSU_MODULE):
        run_tool(adb, '-s', dev, 'shell', 'su -c "rm -rf %s"' % KSU_MODULE)
        print('removed  KernelSU module %s (reboot VM to restore APKs)' % KSU_MODULE)
    else:
        print('ok       KernelSU module %s: not installed' % KSU_MODULE)


def apply_hosts(adb, dev, dry_run=False):
    if not check_root(adb, dev):
        raise Stop(
            '--hosts needs root access for Shell. '
            'Open KernelSU Manager in the VM, grant superuser to Shell, and try again.'
        )
    if has_bindhosts(adb, dev):
        if dry_run:
            print('dry-run  hosts (bindhosts %s): %d blocked domains' % (BINDHOSTS_BLACKLIST, len(HOSTS_BLOCKLIST)))
            return
        _, cur = run_tool(adb, '-s', dev, 'shell', 'su -c "cat %s 2>/dev/null || true"' % BINDHOSTS_BLACKLIST)
        merged = merge_marked_block(cur)
        script = [
            'set -e',
            'mkdir -p %s' % BINDHOSTS_DIR,
            "printf '%%s' %s > %s" % (sh_quote(merged), BINDHOSTS_BLACKLIST),
            'rm -rf %s' % KSU_HOSTS_MODULE,
        ]
        rc, out = run_tool(adb, '-s', dev, 'shell', 'su -c %s' % sh_quote('; '.join(script)))
        if rc != 0:
            raise Stop('failed to update %s: %s' % (BINDHOSTS_BLACKLIST, out[:200]))
        print('hosts    updated bindhosts blacklist %s (%d domains; run bindhosts action or reboot)' % (
            BINDHOSTS_BLACKLIST, len(HOSTS_BLOCKLIST)))
        return

    _, ksu_out = run_tool(adb, '-s', dev, 'shell', 'su -c "test -d /data/adb/modules && echo KSU || echo NOKSU"')
    if ksu_out.splitlines()[-1:] != ['KSU']:
        if dry_run:
            print('dry-run  hosts (/system/etc/hosts on writable system disk): %d blocked domains' % len(HOSTS_BLOCKLIST))
            return
        _, rm_out = run_tool(adb, '-s', dev, 'shell',
                             'su -c "(mount -o remount,rw / 2>/dev/null || mount -o remount,rw /system 2>/dev/null) && echo RW_OK || echo RW_FAIL"')
        if 'RW_OK' not in rm_out:
            raise Stop(
                '/data/adb/modules was not found and /system is read-only. '
                'Enable KernelSU (Android 15) or switch the VM system disk to writable in VM settings (Android 12).'
            )
        try:
            _, cur = run_tool(adb, '-s', dev, 'shell', 'su -c "cat /system/etc/hosts 2>/dev/null || true"')
            merged = merge_hosts_file(cur)
            script = [
                'set -e',
                "printf '%%s' %s > /system/etc/hosts" % sh_quote(merged),
                'chmod 0644 /system/etc/hosts',
                'chcon u:object_r:system_file:s0 /system/etc/hosts 2>/dev/null || true',
            ]
            rc, out = run_tool(adb, '-s', dev, 'shell', 'su -c %s' % sh_quote('; '.join(script)))
            if rc != 0:
                raise Stop('failed to update /system/etc/hosts: %s' % out[:200])
        finally:
            run_tool(adb, '-s', dev, 'shell', 'su -c "mount -o remount,ro / 2>/dev/null || mount -o remount,ro /system 2>/dev/null || true"')
        print('hosts    updated /system/etc/hosts (%d domains)' % len(HOSTS_BLOCKLIST))
        return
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
        print('dry-run  remove mumu-debloat block from bindhosts (if present) and %s' % KSU_HOSTS_MODULE)
        return
    did_any = False
    if has_bindhosts(adb, dev):
        _, cur = run_tool(adb, '-s', dev, 'shell', 'su -c "cat %s 2>/dev/null || true"' % BINDHOSTS_BLACKLIST)
        if HOSTS_MARK_BEGIN in cur:
            cleaned = strip_marked_block(cur)
            run_tool(adb, '-s', dev, 'shell',
                     'su -c %s' % sh_quote("printf '%%s' %s > %s" % (sh_quote(cleaned), BINDHOSTS_BLACKLIST)))
            print('removed  mumu-debloat block from %s' % BINDHOSTS_BLACKLIST)
            did_any = True
    if check_ksu_module(adb, dev, KSU_HOSTS_MODULE):
        run_tool(adb, '-s', dev, 'shell', 'su -c "rm -rf %s"' % KSU_HOSTS_MODULE)
        print('removed  KernelSU hosts module %s (reboot VM to restore stock hosts)' % KSU_HOSTS_MODULE)
        did_any = True
    _, sys_hosts = run_tool(adb, '-s', dev, 'shell', 'su -c "cat /system/etc/hosts 2>/dev/null || true"')
    if HOSTS_MARK_BEGIN in sys_hosts:
        _, rm_out = run_tool(adb, '-s', dev, 'shell',
                             'su -c "(mount -o remount,rw / 2>/dev/null || mount -o remount,rw /system 2>/dev/null) && echo RW_OK || echo RW_FAIL"')
        if 'RW_OK' not in rm_out:
            raise Stop('/system/etc/hosts has a mumu-debloat block but /system is read-only.')
        try:
            cleaned = strip_marked_block(sys_hosts)
            run_tool(adb, '-s', dev, 'shell',
                     'su -c %s' % sh_quote("printf '%%s' %s > /system/etc/hosts" % sh_quote(cleaned)))
        finally:
            run_tool(adb, '-s', dev, 'shell', 'su -c "mount -o remount,ro / 2>/dev/null || mount -o remount,ro /system 2>/dev/null || true"')
        print('removed  mumu-debloat block from /system/etc/hosts')
        did_any = True
    if not did_any:
        print('ok       hosts blocklist: not installed')


def render_kbd_config(path):
    """Root shell lines that load a Plektra settings backup, unless Plektra already has settings."""
    with zipfile.ZipFile(path) as z:
        entries = json.loads(z.read('prefs/plektra_prefs.json').decode('utf-8'))['entries']
        files = {'files/' + n: z.read('files/' + n) for n in ('ctrl_key_mappings.json', 'user_defaults.json')
                 if 'files/' + n in z.namelist()}
    # not part of a backup: without it the tutorial opens instead of the configured keyboard
    entries.setdefault('tutorial_completed', {'type': 'boolean', 'value': True})
    xml = ["<?xml version='1.0' encoding='utf-8' standalone='yes' ?>", '<map>']
    for name, e in entries.items():
        kind, val = e['type'], e['value']
        if kind == 'string':
            xml.append('<string name=%s>%s</string>' % (quoteattr(name), escape(val)))
        elif kind in ('boolean', 'int', 'long', 'float'):
            xml.append('<%s name=%s value="%s" />' % (kind, quoteattr(name), str(val).lower()))
        else:
            raise Stop('%s: setting %s has unknown type %s' % (path, name, kind))
    files['shared_prefs/plektra_prefs.xml'] = '\n'.join(xml + ['</map>', '']).encode('utf-8')
    out = ['D=/data/user/0/%s' % KBD_PKG,
           'if [ -d "$D" ] && [ ! -f "$D/shared_prefs/plektra_prefs.xml" ]; then',
           '  am force-stop %s' % KBD_PKG,
           '  mkdir -p "$D/files" "$D/shared_prefs"']
    for rel, data in files.items():
        out.append('  echo %s | base64 -d > "$D/%s"' % (base64.b64encode(data).decode('ascii'), rel))
    own = '"$D/files" "$D/shared_prefs" ' + ' '.join('"$D/%s"' % r for r in files)
    return out + [
        '  chown "$(/system/bin/stat -c %%u:%%g "$D")" %s' % own,
        '  chmod 0771 "$D/files" "$D/shared_prefs"',
        '  /system/bin/chcon "$(/system/bin/stat -c %%C "$D")" %s 2>/dev/null || true' % own,
        'fi',
        '[ -s "$D/shared_prefs/plektra_prefs.xml" ] && echo kbd-config-ok']


def desktop_cleanup_sql():
    """Dissolve the launcher's "Gadget" folder: its one real app takes its place, the placeholders go.

    The launcher adds the placeholders again on every start, but only while that folder exists. A folder
    holding more than one real app was arranged by the user and is left alone.
    """
    grey = "restored != 0 AND intent LIKE '%mumu_item_download_url%' AND container > 0"
    folder = 'SELECT container FROM favorites WHERE %s' % grey
    return [
        "CREATE TEMP TABLE f AS SELECT _id, container, screen, cellX, cellY FROM favorites WHERE _id IN (%s) "
        "AND (SELECT count(*) FROM favorites c WHERE c.container = favorites._id AND NOT "
        "(c.restored != 0 AND c.intent LIKE '%%mumu_item_download_url%%')) < 2" % folder,
        'DELETE FROM favorites WHERE %s AND container IN (SELECT _id FROM f)' % grey,
        'UPDATE favorites SET (container, screen, cellX, cellY) = (SELECT f.container, f.screen, f.cellX, f.cellY '
        'FROM f WHERE f._id = favorites.container) WHERE container IN (SELECT _id FROM f)',
        'DELETE FROM favorites WHERE _id IN (SELECT _id FROM f)',
        'SELECT count(*) FROM f']


def render_desktop_cleanup(tries):
    """Root shell lines that remove MuMu's grey Chrome/Amaze download icons, waiting for the launcher's first start."""
    return [
        'i=0',
        'while [ "$i" -lt %d ]; do' % tries,
        '  for DB in /data/data/app.lawnchair/databases/launcher*.db; do',
        '    [ -f "$DB" ] || continue',
        '    N="$(/system/bin/sqlite3 "$DB" "BEGIN; %s; COMMIT;" 2>/dev/null)"' % '; '.join(desktop_cleanup_sql()),
        '    if [ "${N:-0}" -gt 0 ]; then',
        '      am force-stop app.lawnchair',
        '      am start -a android.intent.action.MAIN -c android.intent.category.HOME >/dev/null 2>&1',
        '      echo desktop-icons-removed',
        '      i=%d' % tries,
        '    fi',
        '  done',
        '  i=$((i + 1))',
        '  [ "$i" -lt %d ] && sleep 1' % tries,
        'done']


def run_as_root(mgr, idx, lines):
    """Run shell lines as root through MuMu's own console; it needs no su grant."""
    b64 = base64.b64encode('\n'.join(lines).encode('utf-8')).decode('ascii')
    return run_tool(mgr, 'sh', '-v', str(idx), '-c', 'echo %s | base64 -d | sh' % b64)[1]


def apply_browser(adb, dev, cache_dir, apk_path=None, dry_run=False):
    if dry_run:
        print('dry-run  browser: install %s and make it the default' % (apk_path or BROWSER_URL))
        return
    _, have = run_tool(adb, '-s', dev, 'shell', 'pm list packages %s' % BROWSER_PKG)
    if 'package:' + BROWSER_PKG not in have.split():
        apk = os.path.abspath(apk_path) if apk_path else download_cached(
            BROWSER_URL, cache_dir, BROWSER_APK_NAME, expected_sha256=BROWSER_SHA256, timeout=900)
        if not os.path.isfile(apk):
            raise Stop('browser APK not found: %s' % apk)
        _, out = run_tool(adb, '-s', dev, 'install', '-r', apk, timeout=600)
        if 'Success' not in out:
            raise Stop('browser install failed: %s' % out[:200])
        print('install  %s' % os.path.basename(apk))
    run_tool(adb, '-s', dev, 'shell', 'cmd role add-role-holder android.app.role.BROWSER %s' % BROWSER_PKG)
    _, role = run_tool(adb, '-s', dev, 'shell', 'cmd role get-role-holders android.app.role.BROWSER')
    print('browser  Cromite is the default browser' if BROWSER_PKG in role else
          'WARNING  Cromite is installed, but could not be made the default browser')


def restore_browser(adb, dev, dry_run=False):
    if dry_run:
        print('dry-run  browser: uninstall %s' % BROWSER_PKG)
        return
    _, out = run_tool(adb, '-s', dev, 'shell', 'pm uninstall %s' % BROWSER_PKG)
    print('removed  Cromite' if 'Success' in out else 'ok       Cromite: not installed')


def render_lspd_enable_bridge():
    """Root shell lines that enable com.mumu.imebridge for Plektra in LSPosed's DB (if installed)."""
    db = '/data/adb/lspd/config/modules_config.db'
    return [
        'DB=%s' % db,
        'APK="$(pm path %s 2>/dev/null | head -n1 | cut -d: -f2)"' % IME_BRIDGE_PKG,
        'if [ -f "$DB" ] && [ -n "$APK" ] && [ -x /system/bin/sqlite3 ]; then',
        '  /system/bin/sqlite3 "$DB" "INSERT OR REPLACE INTO modules (module_pkg_name, apk_path) VALUES (\'%s\', \'$APK\');'
        ' INSERT OR REPLACE INTO modules_state (module_pkg_name, user_id, enabled, scope_request_blocked) VALUES (\'%s\', 0, 1, 0);'
        ' INSERT OR REPLACE INTO scope (module_pkg_name, app_pkg_name, user_id) VALUES (\'%s\', \'%s\', 0);" && echo lspd-bridge-ok'
        % (IME_BRIDGE_PKG, IME_BRIDGE_PKG, IME_BRIDGE_PKG, KBD_PKG),
        '  am force-stop %s >/dev/null 2>&1 || true' % KBD_PKG,
        'fi',
    ]


def status_keyboard(adb, dev, all_pkgs, act_pkgs, dis_pkgs):
    _, cur = run_tool(adb, '-s', dev, 'shell', 'settings get secure default_input_method')
    _, soft_hw = run_tool(adb, '-s', dev, 'shell', 'settings get secure show_ime_with_hard_keyboard')
    fx = classify(KBD_PKG, all_pkgs, act_pkgs, dis_pkgs)
    sg = classify(SOGOU_PKG, all_pkgs, act_pkgs, dis_pkgs)
    br = classify(IME_BRIDGE_PKG, all_pkgs, act_pkgs, dis_pkgs)
    print('ime:     default=%s | Plektra=%s | bridge=%s | Sogou=%s | show_soft_with_hw=%s' % (
        cur or '(none)', fx, br, sg, soft_hw or '(default)'))


def apply_keyboard(adb, dev, cache_dir, apk_path=None, dry_run=False, mgr=None, idx=None, config=KBD_CONFIG):
    _, installed = run_tool(adb, '-s', dev, 'shell', 'ime list -a -s')
    has_fx = KBD_IME in installed.split()
    if dry_run:
        if has_fx:
            print('dry-run  keyboard: enable/select %s, set show_ime_with_hard_keyboard=0, and disable %s' % (
                KBD_IME, SOGOU_PKG))
        else:
            src = apk_path or KBD_URL
            print('dry-run  keyboard: install Plektra (%s), select %s, set show_ime_with_hard_keyboard=0, disable %s' % (
                src, KBD_IME, SOGOU_PKG))
        return
    if not has_fx:
        local_apk = os.path.abspath(apk_path) if apk_path else download_cached(
            KBD_URL, cache_dir, KBD_APK_NAME, expected_sha256=KBD_SHA256)
        if not os.path.isfile(local_apk):
            raise Stop('Plektra APK not found: %s' % local_apk)
        _, out = run_tool(adb, '-s', dev, 'install', '-r', local_apk, timeout=180)
        if 'Success' not in out:
            raise Stop('Plektra install failed: %s' % out[:200])
        print('install  Plektra (%s)' % os.path.basename(local_apk))
    if 'kbd-config-ok' not in run_as_root(mgr, idx, render_kbd_config(config)):
        print('WARNING  could not load the Plektra settings; import %s from its backup screen' % config)
    bridge_msg = ''
    if os.path.isfile(IME_BRIDGE_APK):
        _, bout = run_tool(adb, '-s', dev, 'install', '-r', IME_BRIDGE_APK, timeout=60)
        if 'INSTALL_FAILED_UPDATE_INCOMPATIBLE' in bout:
            run_tool(adb, '-s', dev, 'uninstall', IME_BRIDGE_PKG, timeout=30)
            _, bout = run_tool(adb, '-s', dev, 'install', '-r', IME_BRIDGE_APK, timeout=60)
        if 'Success' in bout:
            lspd_out = run_as_root(mgr, idx, render_lspd_enable_bridge()) if mgr and idx is not None else ''
            if 'lspd-bridge-ok' in lspd_out:
                bridge_msg = ' + LSPosed bridge enabled (reboot VM to activate hook)'
            else:
                bridge_msg = ' + bridge APK installed (enable in LSPosed for %s)' % KBD_PKG
        else:
            print('WARNING  IME bridge install failed: %s' % bout[:200])
    run_tool(adb, '-s', dev, 'shell', 'ime enable %s' % KBD_IME)
    run_tool(adb, '-s', dev, 'shell', 'ime set %s' % KBD_IME)
    _, selected = run_tool(adb, '-s', dev, 'shell', 'settings get secure default_input_method')
    _, enabled = run_tool(adb, '-s', dev, 'shell', 'ime list -s')
    if selected.strip() != KBD_IME or KBD_IME not in enabled.split():
        raise Stop('Plektra activation could not be verified; Sogou left enabled.')
    run_tool(adb, '-s', dev, 'shell', 'settings put secure show_ime_with_hard_keyboard 0')
    run_tool(adb, '-s', dev, 'shell', 'am force-stop %s' % SOGOU_PKG)
    _, dout = run_tool(adb, '-s', dev, 'shell', 'pm disable-user --user 0 %s' % SOGOU_PKG)
    if 'disabled' in dout.lower() or 'new state' in dout.lower():
        print('keyboard Plektra active%s (show_ime_with_hard_keyboard=0); disabled %s' % (bridge_msg, SOGOU_PKG))
    else:
        print('WARNING  Plektra active%s (show_ime_with_hard_keyboard=0), but disabling %s returned: %s' % (
            bridge_msg, SOGOU_PKG, dout[:120]))


def restore_keyboard(adb, dev, dry_run=False):
    if dry_run:
        print('dry-run  keyboard: delete show_ime_with_hard_keyboard, re-enable %s and set as default IME' % SOGOU_PKG)
        return
    run_tool(adb, '-s', dev, 'shell', 'pm uninstall %s >/dev/null 2>&1 || true' % IME_BRIDGE_PKG)
    run_tool(adb, '-s', dev, 'shell', 'settings delete secure show_ime_with_hard_keyboard')
    run_tool(adb, '-s', dev, 'shell', 'pm enable --user 0 %s' % SOGOU_PKG)
    _, imes = run_tool(adb, '-s', dev, 'shell', 'ime list -a -s')
    sogou_ime = next((x for x in imes.split() if x.startswith(SOGOU_PKG + '/')), None)
    if sogou_ime:
        run_tool(adb, '-s', dev, 'shell', 'ime enable %s' % sogou_ime)
        run_tool(adb, '-s', dev, 'shell', 'ime set %s' % sogou_ime)
        print('restored keyboard: %s active' % sogou_ime)
    else:
        print('restored keyboard: %s enabled (IME id not found)' % SOGOU_PKG)


def load_ksu_template(path):
    if not os.path.isfile(path):
        raise Stop('KernelSU module template not found: %s' % path)
    try:
        with open(path, encoding='utf-8') as f:
            data = json.load(f)
    except ValueError as e:
        raise Stop('invalid KernelSU template JSON (%s): %s' % (path, e))
    mods = data.get('modules') if isinstance(data, dict) else None
    if not isinstance(mods, list) or not mods:
        raise Stop('KernelSU template must contain a non-empty "modules" list: %s' % path)
    for m in mods:
        mid = m.get('id', '') if isinstance(m, dict) else ''
        if not SAFE_ID_RE.match(mid):
            raise Stop('invalid module id in template: %r' % (mid,))
        if m.get('source') not in ('update_json', 'github_release', 'direct'):
            raise Stop('unsupported module source for %s: %r' % (mid, m.get('source')))
    return mods


def resolve_module_url(entry):
    src = entry['source']
    if src == 'direct':
        return entry.get('version', ''), entry['url']
    if src == 'update_json':
        data = json.loads(http_get_bytes(entry['url']).decode('utf-8'))
        zip_url = data.get('zipUrl')
        if not zip_url:
            raise Stop('update.json for %s has no zipUrl' % entry['id'])
        return str(data.get('version') or ''), zip_url
    if src == 'github_release':
        api = 'https://api.github.com/repos/%s/releases/latest' % entry['repo']
        data = json.loads(http_get_bytes(api).decode('utf-8'))
        rx = re.compile(entry['asset_regex'])
        for asset in data.get('assets') or ():
            if rx.match(asset.get('name', '')):
                return str(data.get('tag_name') or ''), asset['browser_download_url']
        raise Stop('no release asset matching %s for %s' % (entry['asset_regex'], entry['id']))
    raise Stop('unsupported source: %r' % (src,))


def read_installed_module_ver(adb, dev, mod_id):
    prop_path = '/data/adb/modules/%s/module.prop' % mod_id
    _, out = run_tool(adb, '-s', dev, 'shell', 'su -c "cat %s 2>/dev/null || true"' % prop_path)
    if not out:
        return None
    for line in out.splitlines():
        if line.startswith('version='):
            return line.split('=', 1)[1].strip()
    return 'installed'


def status_ksu_modules(adb, dev, template):
    if not check_root(adb, dev):
        print('ksu-mod: root not granted to Shell (cannot inspect /data/adb/modules)')
        return
    for m in template:
        ver = read_installed_module_ver(adb, dev, m['id'])
        state = 'installed' if ver else 'missing'
        print('ksu-mod  %-9s %-20s %s' % (state, m['id'], ver or m['name']))


def apply_ksu_modules(adb, dev, template, cache_dir, force=False, dry_run=False):
    if not check_root(adb, dev):
        raise Stop(
            '--ksu-modules needs root access for Shell. '
            'Open KernelSU Manager in the VM, grant superuser to Shell, and try again.'
        )
    _, has_ksud = run_tool(adb, '-s', dev, 'shell', 'su -c "test -x /data/adb/ksud && echo KSUD || echo NOKSUD"')
    if has_ksud.splitlines()[-1:] != ['KSUD']:
        raise Stop('/data/adb/ksud not found. Enable KernelSU in VM settings and restart the VM first.')
    changed = 0
    for m in template:
        mid = m['id']
        ver = read_installed_module_ver(adb, dev, mid)
        if ver and not force:
            print('ok       ksu-mod  %-20s (already installed: %s)' % (mid, ver))
            continue
        if dry_run:
            print('dry-run  ksu-mod  %-20s (%s)' % (mid, m['name']))
            continue
        rver, zip_url = resolve_module_url(m)
        fname = 'ksu_%s_%s.zip' % (mid, re.sub(r'[^A-Za-z0-9._-]', '_', rver or 'latest'))
        local_zip = download_cached(zip_url, cache_dir, fname, timeout=180)
        remote_zip = '/data/local/tmp/ksu_%s.zip' % mid
        try:
            rc, out = run_tool(adb, '-s', dev, 'push', local_zip, remote_zip, timeout=180)
            if rc != 0:
                print('FAILED   ksu-mod  %-20s push failed: %s' % (mid, out[:120]))
                continue
            rc, out = run_tool(adb, '-s', dev, 'shell',
                               'su -c "/data/adb/ksud module install %s"' % sh_quote(remote_zip), timeout=180)
            if rc == 0:
                print('installed ksu-mod %-20s %s' % (mid, rver or m['name']))
                changed += 1
            else:
                print('FAILED   ksu-mod  %-20s %s' % (mid, out[:150]))
        finally:
            run_tool(adb, '-s', dev, 'shell', 'rm -f %s' % sh_quote(remote_zip))
    if changed:
        print('note:    reboot VM to activate %d newly installed KernelSU module(s)' % changed)


def restore_ksu_modules(adb, dev, template, dry_run=False):
    if not check_root(adb, dev):
        raise Stop(
            '--ksu-modules restore needs root access for Shell. '
            'Grant superuser to Shell in KernelSU Manager, then try again.'
        )
    for m in template:
        mid = m['id']
        ver = read_installed_module_ver(adb, dev, mid)
        if not ver:
            print('ok       ksu-mod  %-20s (not installed)' % mid)
            continue
        if dry_run:
            print('dry-run  ksu-mod  %-20s (uninstall)' % mid)
            continue
        rc, out = run_tool(adb, '-s', dev, 'shell',
                           'su -c "/data/adb/ksud module uninstall %s 2>/dev/null || touch /data/adb/modules/%s/remove"' % (mid, mid))
        if rc == 0:
            print('removed  ksu-mod  %-20s (reboot VM to finish)' % mid)
        else:
            print('FAILED   ksu-mod  %-20s %s' % (mid, out[:120]))


def render_sw_avc_install():
    """Root shell lines that install the mumu_sw_avc KernelSU system.prop module."""
    return [
        'mkdir -p %s' % KSU_SW_AVC_MODULE,
        'cat > %s/module.prop <<\'EOF\'' % KSU_SW_AVC_MODULE,
        'id=mumu_sw_avc',
        'name=MuMu Software H.264 Decoder',
        'version=1.0',
        'versionCode=1',
        'author=mumu-debloat',
        'description=Disables c2.qti.avc.decoder via ro.vendor.nemu.hwcodec.avcdec=0 so Android uses c2.android.avc.decoder',
        'EOF',
        'printf "ro.vendor.nemu.hwcodec.avcdec=0\\n" > %s/system.prop' % KSU_SW_AVC_MODULE,
        'chmod 0755 %s' % KSU_SW_AVC_MODULE,
        'chmod 0644 %s/module.prop %s/system.prop' % (KSU_SW_AVC_MODULE, KSU_SW_AVC_MODULE),
        'echo sw-avc-ok',
    ]


def _sw_avc_exec(adb, dev, mgr, idx, lines):
    if mgr and idx is not None:
        out = run_as_root(mgr, idx, lines)
        if out:
            return out
    if check_root(adb, dev):
        cmd = ' ; '.join(lines)
        _, out = run_tool(adb, '-s', dev, 'shell', 'su -c %s' % json.dumps(cmd))
        return out
    return None


def status_sw_avc(adb, dev, mgr=None, idx=None):
    out = _sw_avc_exec(adb, dev, mgr, idx, [
        'if [ -d %s ] && [ ! -f %s/remove ]; then echo mod=installed; else echo mod=absent; fi' % (KSU_SW_AVC_MODULE, KSU_SW_AVC_MODULE),
        'echo prop=$(getprop ro.vendor.nemu.hwcodec.avcdec)',
    ])
    if out is None:
        print('sw-avc:  root not granted to Shell')
        return
    mod = 'installed' if 'mod=installed' in out else 'not installed'
    m = re.search(r'prop=(\S*)', out)
    pval = m.group(1) if m and m.group(1) else 'unset'
    print('sw-avc:  KernelSU module %s: %s (ro.vendor.nemu.hwcodec.avcdec=%s)' % (
        os.path.basename(KSU_SW_AVC_MODULE), mod, pval))


def apply_sw_avc(adb, dev, dry_run=False, mgr=None, idx=None):
    if dry_run:
        print('dry-run  KernelSU module %s (ro.vendor.nemu.hwcodec.avcdec=0)' % os.path.basename(KSU_SW_AVC_MODULE))
        return
    out = _sw_avc_exec(adb, dev, mgr, idx, render_sw_avc_install())
    if out is None:
        raise Stop(
            '--sw-avc needs root access for Shell. '
            'Grant superuser to Shell in KernelSU Manager, then try again.'
        )
    if 'sw-avc-ok' not in out:
        raise Stop('failed to install %s: %s' % (os.path.basename(KSU_SW_AVC_MODULE), out[:200]))
    print('installed KernelSU module %s (reboot VM to use c2.android.avc.decoder)' % os.path.basename(KSU_SW_AVC_MODULE))


def restore_sw_avc(adb, dev, dry_run=False, mgr=None, idx=None):
    if dry_run:
        print('dry-run  remove KernelSU module %s' % os.path.basename(KSU_SW_AVC_MODULE))
        return
    out = _sw_avc_exec(adb, dev, mgr, idx, [
        'if [ -d %s ]; then rm -rf %s && echo sw-avc-removed; else echo sw-avc-absent; fi' % (KSU_SW_AVC_MODULE, KSU_SW_AVC_MODULE),
    ])
    if out is None:
        raise Stop(
            '--sw-avc restore needs root access for Shell. '
            'Grant superuser to Shell in KernelSU Manager, then try again.'
        )
    if 'sw-avc-removed' in out:
        print('removed  KernelSU module %s (reboot VM to re-enable c2.qti.avc.decoder)' % os.path.basename(KSU_SW_AVC_MODULE))
    else:
        print('ok       sw-avc: not installed')


def process_vm(adb, vm, mode, targets, system_disk=False, hosts=False,
               keyboard=False, keyboard_apk=None, keyboard_config=KBD_CONFIG,
               browser=False, browser_apk=None, mgr=None,
               ksu_modules=False, ksu_template=None, sw_avc=False, force=False, cache_dir=None,
               dry_run=False, yes=False):
    idx = vm.get('index', '?')
    name = vm.get('name') or ('VM %s' % idx)
    dev = '%s:%s' % (vm.get('adb_host_ip') or '127.0.0.1', vm['adb_port'])
    cache_dir = cache_dir or default_cache_dir()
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
        if keyboard:
            status_keyboard(adb, dev, all_pkgs, act_pkgs, dis_pkgs)
        if ksu_modules:
            status_ksu_modules(adb, dev, ksu_template)
        if sw_avc:
            status_sw_avc(adb, dev, mgr=mgr, idx=idx)
        if system_disk or hosts:
            if check_root(adb, dev):
                if system_disk:
                    has_mod = check_ksu_module(adb, dev, KSU_MODULE)
                    print('root:    granted (KernelSU module %s: %s)' % (KSU_MODULE, 'installed' if has_mod else 'not installed'))
                if hosts:
                    if has_bindhosts(adb, dev):
                        _, cur = run_tool(adb, '-s', dev, 'shell', 'su -c "cat %s 2>/dev/null || true"' % BINDHOSTS_BLACKLIST)
                        st = 'active' if HOSTS_MARK_BEGIN in cur else 'not configured'
                        print('hosts:   bindhosts %s: %s' % (BINDHOSTS_BLACKLIST, st))
                    else:
                        has_hosts = check_ksu_module(adb, dev, KSU_HOSTS_MODULE)
                        if has_hosts:
                            print('hosts:   KernelSU module %s: installed' % KSU_HOSTS_MODULE)
                        else:
                            _, sys_hosts = run_tool(adb, '-s', dev, 'shell', 'su -c "cat /system/etc/hosts 2>/dev/null || true"')
                            if HOSTS_MARK_BEGIN in sys_hosts:
                                print('hosts:   /system/etc/hosts: active')
                            else:
                                print('hosts:   KernelSU module %s: not installed' % KSU_HOSTS_MODULE)
            else:
                print('root:    not granted to Shell (omit --system-disk/--hosts for rootless ADB mode)')
    else:
        # Order matters: --hosts after --ksu-modules (so bindhosts is detected).
        if system_disk:
            if mode == 'apply':
                apply_system_disk(adb, dev, targets, dry_run=dry_run, yes=yes)
            else:
                restore_system_disk(adb, dev, dry_run=dry_run)
        if keyboard:
            if mode == 'apply':
                apply_keyboard(adb, dev, cache_dir, apk_path=keyboard_apk, dry_run=dry_run,
                               mgr=mgr, idx=idx, config=keyboard_config)
            else:
                restore_keyboard(adb, dev, dry_run=dry_run)
        if browser:
            if mode == 'apply':
                apply_browser(adb, dev, cache_dir, apk_path=browser_apk, dry_run=dry_run)
            else:
                restore_browser(adb, dev, dry_run=dry_run)
        if mode == 'apply' and not dry_run:
            if 'desktop-icons-removed' in run_as_root(mgr, idx, render_desktop_cleanup(1)):
                print('removed  grey Chrome/Amaze download icons from the desktop')
        if ksu_modules:
            if mode == 'apply':
                apply_ksu_modules(adb, dev, ksu_template, cache_dir, force=force, dry_run=dry_run)
            else:
                restore_ksu_modules(adb, dev, ksu_template, dry_run=dry_run)
        if hosts:
            if mode == 'apply':
                apply_hosts(adb, dev, dry_run=dry_run)
            else:
                restore_hosts(adb, dev, dry_run=dry_run)
        if sw_avc:
            if mode == 'apply':
                apply_sw_avc(adb, dev, dry_run=dry_run, mgr=mgr, idx=idx)
            else:
                restore_sw_avc(adb, dev, dry_run=dry_run, mgr=mgr, idx=idx)
    print()


def find_base_images(root):
    return sorted(glob.glob(os.path.join(glob.escape(root), 'nx_device', '*', 'vms', '*-base', 'system.vdi')))


def load_ksu_patches():
    return [Patch(p) for p in sorted(glob.glob(os.path.join(HERE, 'kernelsu', '*.xz')))]


def read_base_header(vdi):
    """Return (p8_off, p8_size, meta_dict_or_None) for system.vdi partition 8."""
    part = find_base_partition(vdi)
    if not part:
        return None, 0, None
    off, sz = part
    raw = vdi.read(off, BASE_HDR_SIZE).split(b'\x00', 1)[0].decode('utf-8', 'replace').strip()
    if not raw.startswith(BASE_MAGIC + ' '):
        return off, sz, None
    parts = raw.split(' ', 4)
    if len(parts) < 4:
        return off, sz, None
    try:
        blocks = int(parts[2])
    except ValueError:
        return off, sz, None
    meta = {
        'id': parts[1],
        'blocks': blocks,
        'sha256': parts[3],
        'manifest': {},
    }
    if len(parts) == 5:
        try:
            meta['manifest'] = json.loads(parts[4])
        except ValueError:
            pass
    return off, sz, meta


def render_launcher_patch(path=LAUNCHER_EDITS):
    """Shell lines that mount a patched copy of MuMu's launcher: 5 dock places holding all apps, no Gadget folder.

    The copy is made once per payload. A result with the wrong checksum (another MuMu version) is not used.
    """
    with open(path, encoding='utf-8') as f:
        files = json.load(f)
    out = ['L="$MB/launcher"',
           'if [ "$(cat "$L/id" 2>/dev/null)" != "$ID" ]; then',
           '  rm -rf "$L"',
           '  mkdir -p "$L"']
    names = []
    for e in files:
        name = os.path.basename(e['path'])
        names.append((name, e['path']))
        out.append('  cp "%s" "$L/%s"' % (e['path'], name))
        for x in e['edits']:
            octal = ''.join('\\%03o' % b for b in bytes.fromhex(x['new']))
            out.append("  printf '%s' | dd of=\"$L/%s\" bs=1 seek=%d conv=notrunc 2>/dev/null" % (octal, name, x['offset']))
    out += ['  if ' + ' && '.join('[ "$(sha256sum "$L/%s" | cut -c1-64)" = %s ]' % (n, e['sha256'])
                                  for (n, _), e in zip(names, files)) + '; then',
            '    chmod 0755 "$L"',
            '    chmod 0644 "$L"/*',
            '    chcon -R u:object_r:system_file:s0 "$L" 2>/dev/null || true',
            '    echo "$ID" > "$L/id"',
            '  else',
            '    rm -rf "$L"',
            '  fi',
            'fi',
            'if [ -f "$L/id" ]; then']
    return out + ['  mount -o bind "$L/%s" "%s"' % n for n in names] + ['fi']


def render_base_post_mount():
    return '\n'.join([
        '#!/system/bin/sh',
        'MB=/data/adb/mumu_base',
        '[ -d "$MB" ] || exit 0',
        'ID="$(cat "$MB/.id" 2>/dev/null || true)"',
        'EMPTY="$MB/empty"',
        'mkdir -p "$EMPTY"',
        'chmod 0755 "$EMPTY"',
        'chcon u:object_r:system_file:s0 "$EMPTY" 2>/dev/null || true',
        # apps first: the masks below share one directory, so a mount on top of one would show up in all
        'for a in %s; do' % ' '.join('%s:%s' % x for x in BASE_APPS),
        '  f="${a%%:*}"',
        '  d="${a#*:}"',
        '  [ -f "$MB/apps/$f/$f" ] && [ -d "/$d" ] && grep -qxF "$d" "$MB/bloat_dirs.txt" || continue',
        '  chcon -R u:object_r:system_file:s0 "$MB/apps/$f" 2>/dev/null || true',
        '  chmod 0755 "$MB/apps/$f"',
        '  chmod 0644 "$MB/apps/$f/$f"',
        '  mount -o bind "$MB/apps/$f" "/$d" 2>/dev/null || true',
        'done',
        'if [ -f "$MB/bloat_dirs.txt" ]; then',
        '  while IFS= read -r d || [ -n "$d" ]; do',
        '    [ -n "$d" ] || continue',
        '    if [ -d "/$d" ] && ! grep -q " /$d " /proc/mounts; then',
        '      mount -o bind "$EMPTY" "/$d" 2>/dev/null || true',
        '    fi',
        '  done < "$MB/bloat_dirs.txt"',
        'fi',
        '[ -f "$MB/launcher.sh" ] && . "$MB/launcher.sh"',
        'if [ -n "$ID" ] && [ "$(cat "$MB/.cache_cleared_id" 2>/dev/null)" != "$ID" ]; then',
        '  rm -rf /data/system/package_cache/* /data/dalvik-cache/*/*Lawnchair* 2>/dev/null || true',
        '  echo "$ID" > "$MB/.cache_cleared_id"',
        'fi',
        'if [ -f "$MB/hosts" ] && [ ! -d /data/adb/modules/bindhosts ]; then',
        '  chcon u:object_r:system_file:s0 "$MB/hosts" 2>/dev/null || true',
        '  chmod 0644 "$MB/hosts"',
        '  mount -o bind "$MB/hosts" /system/etc/hosts 2>/dev/null || true',
        'fi',
    ]) + '\n'


def render_base_boot_completed():
    return '\n'.join([
        '#!/system/bin/sh',
        'MB=/data/adb/mumu_base',
        'LOG="$MB/provision.log"',
        '[ -d "$MB" ] || exit 0',
        'ID="$(cat "$MB/.id" 2>/dev/null || true)"',
        '[ -n "$ID" ] || exit 0',
        '[ "$(cat "$MB/.provisioned_id" 2>/dev/null)" = "$ID" ] && exit 0',
        'exec >>"$LOG" 2>&1',
        'echo "=== mumu_base provision $ID ==="',
        'i=0',
        'while [ "$i" -lt 90 ]; do',
        '  [ "$(getprop sys.user_unlocked)" = "1" ] && pm path android >/dev/null 2>&1 && break',
        '  sleep 1',
        '  i=$((i + 1))',
        'done',
        'if [ -f "$MB/bloat_pkgs.txt" ]; then',
        '  while IFS= read -r pkg || [ -n "$pkg" ]; do',
        '    [ -n "$pkg" ] || continue',
        '    pm uninstall --user 0 "$pkg" >/dev/null 2>&1 || pm disable-user --user 0 "$pkg" >/dev/null 2>&1 || true',
        '  done < "$MB/bloat_pkgs.txt"',
        'fi',
        'if [ ! -f "$MB/launcher/id" ]; then',
        *render_desktop_cleanup(30),
        'fi',
        'if [ -f "$MB/apps/plektra.apk/plektra.apk" ]; then',
        '  if pm path %s >/dev/null 2>&1 || pm install -r "$MB/apps/plektra.apk/plektra.apk"; then' % KBD_PKG,
        '    sh "$MB/kbd_config.sh"',
        '    if [ -f "$MB/mumu_ime_bridge.apk" ]; then',
        '      pm path %s >/dev/null 2>&1 || pm install -r "$MB/mumu_ime_bridge.apk" >/dev/null 2>&1 || true' % IME_BRIDGE_PKG,
        '      [ -f "$MB/lspd_bridge.sh" ] && sh "$MB/lspd_bridge.sh" || true',
        '    fi',
        '    j=0',
        '    while [ "$j" -lt 20 ]; do',
        '      ime list -a -s 2>/dev/null | grep -qx "%s" && break' % KBD_IME,
        '      sleep 1',
        '      j=$((j + 1))',
        '    done',
        '    ime enable "%s" >/dev/null 2>&1 || true' % KBD_IME,
        '    ime set "%s" >/dev/null 2>&1 || true' % KBD_IME,
        '    CUR="$(settings get secure default_input_method 2>/dev/null || true)"',
        '    if [ "$CUR" = "%s" ]; then' % KBD_IME,
        '      settings put secure show_ime_with_hard_keyboard 0 >/dev/null 2>&1 || true',
        '      am force-stop "%s" >/dev/null 2>&1 || true' % SOGOU_PKG,
        '      pm disable-user --user 0 "%s" >/dev/null 2>&1 || true' % SOGOU_PKG,
        '    fi',
        '  fi',
        'fi',
        'if [ -f "$MB/apps/browser.apk/browser.apk" ]; then',
        '  if pm path %s >/dev/null 2>&1 || pm install -r "$MB/apps/browser.apk/browser.apk"; then' % BROWSER_PKG,
        '    cmd role add-role-holder android.app.role.BROWSER %s' % BROWSER_PKG,
        '  fi',
        'fi',
        'if [ -d "$MB/ksu" ] && [ -x /data/adb/ksud ]; then',
        '  for z in "$MB"/ksu/*.zip; do',
        '    [ -f "$z" ] || continue',
        '    mid="$(basename "$z" .zip)"',
        '    if [ ! -d "/data/adb/modules/$mid" ] && [ ! -d "/data/adb/modules_update/$mid" ]; then',
        '      /data/adb/ksud module install "$z" || echo "WARN: ksud install failed for $mid"',
        '    fi',
        '  done',
        'fi',
        'if [ -f "$MB/hosts_domains.txt" ] && [ -d /data/adb/modules/bindhosts -o -d /data/adb/modules_update/bindhosts ]; then',
        '  mkdir -p %s' % BINDHOSTS_DIR,
        '  BL=%s' % BINDHOSTS_BLACKLIST,
        '  touch "$BL"',
        '  TMP="$BL.mumu_tmp"',
        '  awk \'/%s/{s=1;next}/%s/{s=0;next}!s\' "$BL" > "$TMP"' % (HOSTS_MARK_BEGIN, HOSTS_MARK_END),
        '  { echo "%s"; cat "$MB/hosts_domains.txt"; echo "%s"; } >> "$TMP"' % (HOSTS_MARK_BEGIN, HOSTS_MARK_END),
        '  mv -f "$TMP" "$BL"',
        'fi',
        '[ -f "$MB/sw_avc.sh" ] && sh "$MB/sw_avc.sh" || true',
        'echo "$ID" > "$MB/.provisioned_id"',
        'echo "=== mumu_base provision done $ID ==="',
    ]) + '\n'


def _tar_add_bytes(tf, name, data, mode=0o644):
    ti = tarfile.TarInfo(name=name)
    ti.size = len(data)
    ti.mode = mode
    ti.uid = 0
    ti.gid = 0
    ti.mtime = 1798329600  # 2026-12-27 00:00:00 UTC (newer than stock build mtime)
    tf.addfile(ti, io.BytesIO(data))


def build_base_tar(targets, cache_dir, keyboard=False, keyboard_apk=None, keyboard_config=KBD_CONFIG,
                   browser=False, browser_apk=None,
                   hosts=False, ksu_modules=False, ksu_template=None, sw_avc=False):
    """Build deterministic USTAR tar + 4096B MUMUBASE1 header for system.vdi partition 8."""
    bloat_pkgs = [pkg for pkg, _, _, _ in targets]
    bloat_dirs = [rel for _, rel, _, _ in targets if rel]
    features = ['debloat']
    ksu_ids = []
    manifest = {
        'version': 1,
        'features': features,
        'bloat_pkgs': len(bloat_pkgs),
        'bloat_dirs': len(bloat_dirs),
        'ksu_modules': ksu_ids,
    }
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode='w', format=tarfile.USTAR_FORMAT) as tf:
        _tar_add_bytes(tf, 'post_mount.sh', render_base_post_mount().encode('utf-8'), 0o755)
        _tar_add_bytes(tf, 'boot_completed.sh', render_base_boot_completed().encode('utf-8'), 0o755)
        _tar_add_bytes(tf, 'bloat_pkgs.txt', ('\n'.join(bloat_pkgs) + ('\n' if bloat_pkgs else '')).encode('utf-8'))
        _tar_add_bytes(tf, 'launcher.sh', ('\n'.join(render_launcher_patch()) + '\n').encode('utf-8'))
        _tar_add_bytes(tf, 'bloat_dirs.txt', ('\n'.join(bloat_dirs) + ('\n' if bloat_dirs else '')).encode('utf-8'))
        if keyboard:
            local_apk = os.path.abspath(keyboard_apk) if keyboard_apk else download_cached(
                KBD_URL, cache_dir, KBD_APK_NAME, expected_sha256=KBD_SHA256)
            if not os.path.isfile(local_apk):
                raise Stop('Plektra APK not found: %s' % local_apk)
            with open(local_apk, 'rb') as f:
                _tar_add_bytes(tf, 'apps/plektra.apk/plektra.apk', f.read())
            _tar_add_bytes(tf, 'kbd_config.sh', ('\n'.join(render_kbd_config(keyboard_config)) + '\n').encode('utf-8'))
            if os.path.isfile(IME_BRIDGE_APK):
                with open(IME_BRIDGE_APK, 'rb') as f:
                    _tar_add_bytes(tf, 'mumu_ime_bridge.apk', f.read())
                _tar_add_bytes(tf, 'lspd_bridge.sh', ('\n'.join(render_lspd_enable_bridge()) + '\n').encode('utf-8'), 0o755)
            features.append('keyboard:plektra')
        if browser:
            apk = os.path.abspath(browser_apk) if browser_apk else download_cached(
                BROWSER_URL, cache_dir, BROWSER_APK_NAME, expected_sha256=BROWSER_SHA256, timeout=900)
            if not os.path.isfile(apk):
                raise Stop('browser APK not found: %s' % apk)
            with open(apk, 'rb') as f:
                _tar_add_bytes(tf, 'apps/browser.apk/browser.apk', f.read())
            features.append('browser:cromite')
        if hosts:
            _tar_add_bytes(tf, 'hosts', render_hosts().encode('utf-8'))
            _tar_add_bytes(tf, 'hosts_domains.txt', ('\n'.join(HOSTS_BLOCKLIST) + '\n').encode('utf-8'))
            features.append('hosts')
        if ksu_modules:
            for m in ksu_template:
                mid = m['id']
                rver, zip_url = resolve_module_url(m)
                fname = 'ksu_%s_%s.zip' % (mid, re.sub(r'[^A-Za-z0-9._-]', '_', rver or 'latest'))
                local_zip = download_cached(zip_url, cache_dir, fname, timeout=180)
                with open(local_zip, 'rb') as f:
                    _tar_add_bytes(tf, 'ksu/%s.zip' % mid, f.read())
                ksu_ids.append(mid)
            features.append('ksu-modules')
        if sw_avc:
            _tar_add_bytes(tf, 'sw_avc.sh', ('\n'.join(render_sw_avc_install()) + '\n').encode('utf-8'), 0o755)
            features.append('sw-avc')
        manifest['features'] = features
        manifest['ksu_modules'] = ksu_ids
        _tar_add_bytes(tf, 'manifest.json', json.dumps(manifest, separators=(',', ':')).encode('utf-8'))
    raw_tar = buf.getvalue()
    rem = len(raw_tar) % BASE_TAR_BLOCK
    if rem:
        raw_tar += bytes(BASE_TAR_BLOCK - rem)
    blocks = len(raw_tar) // BASE_TAR_BLOCK
    sha = hashlib.sha256(raw_tar).hexdigest()
    pid = sha[:12]
    hdr_line = ('%s %s %d %s %s\n' % (BASE_MAGIC, pid, blocks, sha, json.dumps(manifest, separators=(',', ':')))).encode('utf-8')
    if len(hdr_line) > BASE_HDR_SIZE:
        raise Stop('base header exceeded %d bytes' % BASE_HDR_SIZE)
    hdr = hdr_line + bytes(BASE_HDR_SIZE - len(hdr_line))
    return raw_tar, hdr, manifest


def status_base(root):
    images = find_base_images(root)
    if not images:
        raise Stop('no MuMu 15 base system.vdi found under %s' % root)
    patches = load_ksu_patches()
    for cur in images:
        name = os.path.basename(os.path.dirname(cur))
        patch, state = ksu_kind(cur, patches)
        hook_ok = bool(patch and state == 'patched' and patch.info.get('base_hook'))
        print('=== Base image: %s ===' % name)
        if hook_ok:
            print('hook:    ready (KernelSU %s with MUMUBASE1 extractor)' % patch.info['kernelsu'])
        elif not patch:
            print('hook:    unsupported (no KernelSU base-image hook for this Android version; use live ADB mode)')
        else:
            print('hook:    NOT READY (state=%s; close MuMu and run debloat\\kernelsu.bat first)' % (state or 'unknown'))
        with Vdi(cur) as v:
            p8_off, p8_sz, meta = read_base_header(v)
        if p8_off is None:
            print('payload: partition 8 not found')
        elif not meta:
            print('payload: none (p8 size: %d MB)' % (p8_sz >> 20))
        else:
            m = meta.get('manifest') or {}
            sz_mb = (meta['blocks'] * BASE_TAR_BLOCK) / (1024 * 1024)
            print('payload: id=%s size=%.1f MB / %d MB' % (meta['id'], sz_mb, p8_sz >> 20))
            print('         features=%s | bloat_pkgs=%s bloat_dirs=%s | ksu=%s' % (
                ','.join(m.get('features') or ()), m.get('bloat_pkgs', '?'), m.get('bloat_dirs', '?'),
                ','.join(m.get('ksu_modules') or ()) or 'none'))


def apply_base(root, targets, cache_dir, keyboard=False, keyboard_apk=None, keyboard_config=KBD_CONFIG,
               browser=False, browser_apk=None,
               hosts=False, ksu_modules=False, ksu_template=None, sw_avc=False, dry_run=False):
    if not dry_run:
        busy = running(root, HELPERS)
        if busy:
            raise Stop('MuMuPlayer is running (%s). Close the VM, exit MuMu from the tray, then run this again.' % ', '.join(busy))
    images = find_base_images(root)
    if not images:
        raise Stop('no MuMu 15 base system.vdi found under %s' % root)
    patches = load_ksu_patches()
    feats = ['debloat']
    if keyboard:
        feats.append('keyboard:plektra')
    if browser:
        feats.append('browser:cromite')
    if hosts:
        feats.append('hosts')
    if ksu_modules:
        feats.append('ksu-modules(%d)' % len(ksu_template or ()))
    if sw_avc:
        feats.append('sw-avc')
    if dry_run:
        for cur in images:
            name = os.path.basename(os.path.dirname(cur))
            patch, state = ksu_kind(cur, patches)
            if not patch:
                print('dry-run  base %s: skipped (unsupported base image)' % name)
                continue
            hook_ok = bool(state == 'patched' and patch.info.get('base_hook'))
            print('dry-run  base %s: hook=%s | features=%s | pkgs=%d dirs=%d' % (
                name, 'ready' if hook_ok else 'NOT READY', ','.join(feats),
                len(targets), sum(1 for _, r, _, _ in targets if r)))
        return
    # Validate all target images before downloading/building payload
    ready = []
    for cur in images:
        name = os.path.basename(os.path.dirname(cur))
        patch, state = ksu_kind(cur, patches)
        if not patch:
            print('skipped  %s: unsupported base image (no KernelSU base-image hook), left alone' % name)
            continue
        if state != 'patched' or not patch.info.get('base_hook'):
            raise Stop(
                '%s does not have the latest KernelSU base-image hook (state=%s). '
                'Close MuMuPlayer and run debloat\\kernelsu.bat first.' % (name, state or 'unknown')
            )
        with Vdi(cur) as v:
            part = find_base_partition(v)
        if not part:
            raise Stop('%s has no usable partition 8 for base payload.' % name)
        p8_off, p8_sz = part
        for at, n in patch.info['ranges']:
            if max(at, p8_off) < min(at + n, p8_off + p8_sz):
                raise Stop('%s partition 8 overlaps KernelSU patch ranges.' % name)
        ready.append((cur, name, p8_off, p8_sz))
    if not ready:
        raise Stop('no supported base image found under %s (only Android 15 base images with the KernelSU hook are supported).' % root)
    tar_bytes, hdr_bytes, manifest = build_base_tar(
        targets, cache_dir,
        keyboard=keyboard, keyboard_apk=keyboard_apk, keyboard_config=keyboard_config,
        browser=browser, browser_apk=browser_apk,
        hosts=hosts, ksu_modules=ksu_modules, ksu_template=ksu_template,
        sw_avc=sw_avc,
    )
    need = BASE_HDR_SIZE + len(tar_bytes)
    for cur, name, p8_off, p8_sz in ready:
        if need > p8_sz:
            raise Stop('base payload (%.1f MB) exceeds %s partition 8 (%d MB).' % (
                need / (1024 * 1024), name, p8_sz >> 20))
        writable(cur)
        with Vdi(cur, 'r+b') as v:
            v.write(p8_off, bytes(BASE_HDR_SIZE))
            v.write(p8_off + BASE_HDR_SIZE, tar_bytes)
            v.finish()
            v.write(p8_off, hdr_bytes)
            v.finish()
        with Vdi(cur) as v:
            _, _, meta = read_base_header(v)
            if not meta or meta['sha256'] != hashlib.sha256(tar_bytes).hexdigest():
                raise Stop('verification failed reading back base header from %s' % name)
            got = v.read(p8_off + BASE_HDR_SIZE, len(tar_bytes))
            if hashlib.sha256(got).hexdigest() != meta['sha256']:
                raise Stop('verification failed reading back base payload from %s' % name)
        print('patched  %s: id=%s (%.1f MB) features=%s' % (
            name, meta['id'], len(tar_bytes) / (1024 * 1024), ','.join(manifest['features'])))
    print('\n'.join(add_toolbar(root, True)))
    print('note:    new VMs apply this on first boot; KernelSU modules activate on second boot.')


def restore_base(root, dry_run=False):
    if not dry_run:
        busy = running(root, HELPERS)
        if busy:
            raise Stop('MuMuPlayer is running (%s). Close the VM, exit MuMu from the tray, then run this again.' % ', '.join(busy))
    images = find_base_images(root)
    if not images:
        raise Stop('no MuMu 15 base system.vdi found under %s' % root)
    for cur in images:
        name = os.path.basename(os.path.dirname(cur))
        with Vdi(cur) as v:
            p8_off, _, meta = read_base_header(v)
        if p8_off is None or not meta:
            print('ok       %s: no base payload present' % name)
            continue
        if dry_run:
            print('dry-run  base %s: clear MUMUBASE1 header (id=%s)' % (name, meta['id']))
            continue
        writable(cur)
        with Vdi(cur, 'r+b') as v:
            v.write(p8_off, bytes(BASE_HDR_SIZE))
            v.finish()
        print('cleared  %s: removed base payload header (id=%s)' % (name, meta['id']))


# --- fixboot: rescue new VMs that hang on first boot --------------------------
# Source of the bad values: see debloat.fix_vm_defaults. With dynamic_low_frame_rate_limit
# (renderer.fps_limit_low) at -1 the guest fills RAM and the 8 GB swap in ota.vdi and resets in a loop.
# VMs launched before that repair keep their own bad copy. It is fixed through MuMuManager, because a
# running MuMu keeps VM settings in memory and overwrites edits made to the VM config files.
FIXBOOT_HUNG_MS = 90000


def fixboot_wants(cfg):
    def bad(key):
        try:
            return float(cfg.get(key)) <= 0
        except (TypeError, ValueError):
            return True
    want = {}
    if bad('dynamic_low_frame_rate_limit'):
        want['dynamic_low_frame_rate_limit'] = '50'
    if bad('max_frame_rate'):
        want['max_frame_rate'] = '60'
    if cfg.get('resolution_mode') == 'custom' and bad('resolution_width.custom'):
        want['resolution_mode'] = 'tablet.2'
    return want


def fixboot(root, indexes=None, dry_run=False):
    mgr = find_manager(root)

    def call(*args):
        out = run_tool(mgr, *args)[1]
        try:
            return json.loads(out)
        except ValueError:
            raise Stop('MuMuManager %s failed: %s' % (' '.join(args), out[:200]))

    def wait(todo, done, secs):
        """Poll until done(info) holds for every index in todo; returns the ones that never got there."""
        end = time.monotonic() + secs
        while todo:
            cur = {str(v.get('index')): v for v in list_vms(root)}
            todo = [i for i in todo if not done(cur.get(i, {}))]
            if not todo or time.monotonic() > end:
                break
            time.sleep(2)
        return todo

    lines = fix_vm_defaults(root, not dry_run)
    print('\n'.join(lines))
    if any(l.startswith('edit') for l in lines) and any('nxmain' in p.lower() for p in running(root, set())):
        print('note:    exit MuMu from the tray and start it again, or it may save its old copy over this.')
    vms = {str(v['index']): v for v in list_vms(root) if str(v.get('android_version', '')).startswith('15')}
    if indexes:
        miss = [str(i) for i in indexes if str(i) not in vms]
        if miss:
            raise Stop('no Android 15 VM with index %s' % ', '.join(miss))
        vms = {str(i): vms[str(i)] for i in indexes}
    hung = []
    for i, vm in vms.items():
        want = fixboot_wants(call('setting', '-v', i, '-a'))
        stuck = vm.get('is_process_started') and not vm.get('is_android_started') and (
            want or vm.get('launch_time', 0) > FIXBOOT_HUNG_MS)
        text = ', '.join('%s=%s' % kv for kv in want.items()) or 'settings already valid'
        if dry_run:
            print('dry-run  VM %s: %s%s' % (i, text, ' + restart (stuck in boot)' if stuck else ''))
            continue
        if want:
            call('setting', '-v', i, *[x for k, v in want.items() for x in ('-k', k, '-val', v)])
            left = fixboot_wants(call('setting', '-v', i, '-a'))
            if left:
                raise Stop('VM %s did not keep %s' % (i, ', '.join(left)))
        print('%s VM %s: %s' % ('fixed   ' if want else 'ok      ', i, text))
        if stuck:
            hung.append(i)
    for i in hung:
        call('control', '-v', i, 'shutdown')
    # a launch sent while the VM is still closing is silently ignored
    alive = wait(hung, lambda v: not v.get('is_process_started'), 40)
    hung = [i for i in hung if i not in alive]
    for i in hung:
        call('control', '-v', i, 'launch')
        print('restart  VM %s: waiting for Android' % i)
    dead = wait(hung, lambda v: v.get('is_android_started'), 120)
    for i in hung:
        print('%s VM %s' % ('STUCK   ' if i in dead else 'booted  ', i))
    if alive or dead:
        raise Stop('VM %s still not running normally.' % ', '.join(alive + dead))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('mode', nargs='?', default='status', choices=('status', 'apply', 'restore', 'fixboot'))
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
                    help='install/remove telemetry & ad hosts blocklist (auto-integrates with bindhosts)')
    ap.add_argument('--sw-avc', action='store_true',
                    help='install/remove KernelSU module mumu_sw_avc (ro.vendor.nemu.hwcodec.avcdec=0 for software H.264 decode)')
    ap.add_argument('--keyboard', action='store_true',
                    help='replace stock host IME with Plektra 26.12 + LSPosed nemuinit bridge (mumu_ime_bridge.apk)')
    ap.add_argument('--keyboard-apk', help='local Plektra APK path (default: download 26.12)')
    ap.add_argument('--keyboard-config', default=KBD_CONFIG, help='Plektra settings backup zip (default: debloat/plektra.zip)')
    ap.add_argument('--browser', action='store_true', help='install Cromite (x86_64) as the default browser')
    ap.add_argument('--browser-apk', help='local browser APK path (default: download Cromite)')
    ap.add_argument('--ksu-modules', action='store_true',
                    help='install/manage KernelSU module stack from template')
    ap.add_argument('--ksu-template', default=DEFAULT_KSU_TEMPLATE,
                    help='KernelSU module template JSON (default: debloat/ksu_modules.json)')
    ap.add_argument('--all', action='store_true',
                    help='preset: enable --system --keyboard --browser --ksu-modules --hosts (--no-gms, --sw-avc stay opt-in)')
    ap.add_argument('--base', action='store_true',
                    help='patch/inspect/clear the base system.vdi provisioning payload (no running VM needed)')
    ap.add_argument('--force', action='store_true', help='reinstall already-installed KernelSU modules')
    ap.add_argument('--cache-dir', help='override local download cache directory')
    ap.add_argument('--dry-run', action='store_true', help='show what would change without modifying the VM')
    ap.add_argument('-y', '--yes', action='store_true', help='confirm permanent deletion without prompting')
    a = ap.parse_args()
    if a.mode == 'fixboot':
        if a.base:
            raise Stop('--base cannot be combined with fixboot (fixboot changes VM settings, not the base image).')
        root = find_root(a.root)
        print('MuMuPlayer in %s (fixboot: rescue VMs that hang on first boot)\n' % root)
        fixboot(root, indexes=a.vms, dry_run=a.dry_run)
        print('\nDone.')
        return

    if a.all:
        a.system = True
        a.keyboard = True
        a.browser = True
        a.ksu_modules = True
        a.hosts = True

    targets = build_targets(include_system=a.system, no_gms=a.no_gms, extra_pkgs=a.pkg)
    ksu_tpl = load_ksu_template(a.ksu_template) if a.ksu_modules else None
    root = find_root(a.root)
    if a.base:
        if a.vms:
            raise Stop('-v/--vm cannot be combined with --base.')
        if a.system_disk:
            raise Stop('--system-disk is not needed with --base (system APK dirs are bind-masked automatically).')
        cache_dir = a.cache_dir or default_cache_dir()
        print('MuMuPlayer in %s (base image mode)\n' % root)
        if a.mode == 'status':
            status_base(root)
        elif a.mode == 'apply':
            apply_base(
                root, targets, cache_dir,
                keyboard=a.keyboard, keyboard_apk=a.keyboard_apk, keyboard_config=a.keyboard_config,
                browser=a.browser, browser_apk=a.browser_apk,
                hosts=a.hosts, ksu_modules=a.ksu_modules, ksu_template=ksu_tpl,
                sw_avc=a.sw_avc, dry_run=a.dry_run,
            )
            print('\nDone.')
        else:
            restore_base(root, dry_run=a.dry_run)
            print('\nDone.')
        return

    adb = find_adb(root)
    if not adb:
        raise Stop('adb.exe not found in %s or PATH.' % root)
    vms = list_running_vms(root, a.vms)
    print('MuMuPlayer in %s (%d target package%s)\n' % (root, len(targets), '' if len(targets) == 1 else 's'))
    for vm in vms:
        process_vm(
            adb, vm, a.mode, targets,
            system_disk=a.system_disk, hosts=a.hosts,
            keyboard=a.keyboard, keyboard_apk=a.keyboard_apk, keyboard_config=a.keyboard_config,
            browser=a.browser, browser_apk=a.browser_apk, mgr=find_manager(root),
            ksu_modules=a.ksu_modules, ksu_template=ksu_tpl, sw_avc=a.sw_avc,
            force=a.force, cache_dir=a.cache_dir,
            dry_run=a.dry_run, yes=a.yes,
        )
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
