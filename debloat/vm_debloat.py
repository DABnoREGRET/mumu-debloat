"""Optional ADB helper to debloat running MuMuPlayer Android 15 VMs. Python 3.8+, stdlib only.

  vm_debloat.py status  [--root DIR] [-v IDX] [--system] [--no-gms] [--system-disk] [--hosts] [--keyboard] [--launcher] [--ksu-modules] [--all] [--base]
  vm_debloat.py apply   [--root DIR] [-v IDX] [--system] [--no-gms] [--system-disk] [--hosts] [--keyboard] [--launcher] [--ksu-modules] [--all] [--base] [--dry-run] [-y]
  vm_debloat.py restore [--root DIR] [-v IDX] [--system] [--no-gms] [--system-disk] [--hosts] [--keyboard] [--launcher] [--ksu-modules] [--all] [--base] [--dry-run]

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
  --keyboard      Install Fcitx5-android 0.1.3 (x86_64), verify it active, set
                  show_ime_with_hard_keyboard=0, then disable Sogou keyboard.
                  Use --keyboard-apk PATH to supply a local APK.
  --launcher      Install Lawnchair 15 Beta 3 (v15.0.0-beta3.0), platform-signed in a temp dir
                  and bind-mounted over the factory Lawnchair APK via KernelSU (requires java
                  and openssl). Restarts zygote and verifies HOME role & shortcut binding.
                  Use --launcher-apk PATH to supply a local unsigned APK.
  --ksu-modules   Install/manage the KernelSU module stack from debloat/ksu_modules.json
                  (override with --ksu-template PATH; add --force to reinstall existing).
  --hosts         Block 22 MuMu/NetEase telemetry & ad domains. If bindhosts is installed,
                  manages a marked block inside /data/adb/bindhosts/blacklist.txt; otherwise
                  creates a reversible KernelSU overlay at /data/adb/modules/mumu_vm_hosts.
  --all           Preset: --system --keyboard --launcher --ksu-modules --hosts (--no-gms stays opt-in).
  --base          Write/inspect/clear the provisioning payload inside base system.vdi (partition 8)
                  so newly created VMs default to the selected features (requires debloat\\kernelsu.bat
                  applied and MuMuPlayer closed; no ADB or running VM needed).
"""
import argparse, glob, hashlib, io, json, os, re, shutil, subprocess, sys, tarfile, tempfile, time, urllib.request

from debloat import HERE, Stop, confirm_purge, find_root, running, writable
from kernelsu import HELPERS, Patch, Vdi, find_base_partition, kind as ksu_kind

BASE_MAGIC = 'MUMUBASE1'
BASE_HDR_SIZE = 4096
BASE_TAR_BLOCK = 4096

KSU_MODULE = '/data/adb/modules/mumu_vm_debloat'
KSU_HOSTS_MODULE = '/data/adb/modules/mumu_vm_hosts'
KSU_LAUNCHER_MODULE = '/data/adb/modules/mumu_vm_launcher'
KSU_LAUNCHER_HOOK = '/data/adb/post-fs-data.d/00_mumu_launcher.sh'
BINDHOSTS_DIR = '/data/adb/bindhosts'
BINDHOSTS_BLACKLIST = '/data/adb/bindhosts/blacklist.txt'
HOSTS_MARK_BEGIN = '# BEGIN mumu-debloat'
HOSTS_MARK_END = '# END mumu-debloat'

SOGOU_PKG = 'com.sohu.inputmethod.sogou.chuizi'
FCITX5_PKG = 'org.fcitx.fcitx5.android'
FCITX5_IME = 'org.fcitx.fcitx5.android/.input.FcitxInputMethodService'
FCITX5_APK_NAME = 'org.fcitx.fcitx5.android-0.1.3-0-g048f581c-x86_64-release.apk'
FCITX5_URL = 'https://github.com/fcitx5-android/fcitx5-android/releases/download/0.1.3/org.fcitx.fcitx5.android-0.1.3-0-g048f581c-x86_64-release.apk'
FCITX5_SHA256 = 'aaeb569fc3e9e8ec532b0ea33be39ce77b143c8add824d172f17356ddc3b9ed2'

LAWNCHAIR_PKG = 'app.lawnchair'
LAWNCHAIR_APK_NAME = 'Lawnchair.15.0.0.Beta.3.0.apk'
LAWNCHAIR_SIGNED_NAME = 'Lawnchair.15.0.0.Beta.3.0-platform-signed.apk'
LAWNCHAIR_URL = 'https://github.com/LawnchairLauncher/lawnchair/releases/download/v15.0.0-beta3.0/Lawnchair.15.0.0.Beta.3.0.apk'
LAWNCHAIR_SHA256 = 'd4200d0985169fd79ba1bd225d653f2a2fe7b50aa07cb0d05ca64c7623f86059'
UBER_SIGNER_URL = 'https://github.com/patrickfav/uber-apk-signer/releases/download/v1.3.0/uber-apk-signer-1.3.0.jar'
AOSP_PLATFORM_PK8_URL = 'https://raw.githubusercontent.com/aosp-mirror/platform_build/master/target/product/security/platform.pk8'
AOSP_PLATFORM_PK8_SHA256 = '1ad8ef556870edb70f69a9d3c112544c07de5162ba440d84d33f8bb0c5962875'
AOSP_PLATFORM_PEM_URL = 'https://raw.githubusercontent.com/aosp-mirror/platform_build/master/target/product/security/platform.x509.pem'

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
    ):
        if os.path.isfile(p):
            return p
    return shutil.which('adb') or shutil.which('adb.exe')


def find_openssl():
    p = shutil.which('openssl') or shutil.which('openssl.exe')
    if p:
        return p
    if os.name == 'nt':
        for cand in (
            r'C:\Program Files\Git\usr\bin\openssl.exe',
            r'C:\Program Files\Git\mingw64\bin\openssl.exe',
            r'C:\Program Files (x86)\Git\usr\bin\openssl.exe',
        ):
            if os.path.isfile(cand):
                return cand
    return None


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
    if not did_any:
        print('ok       hosts blocklist: not installed')


def status_keyboard(adb, dev, all_pkgs, act_pkgs, dis_pkgs):
    _, cur = run_tool(adb, '-s', dev, 'shell', 'settings get secure default_input_method')
    _, soft_hw = run_tool(adb, '-s', dev, 'shell', 'settings get secure show_ime_with_hard_keyboard')
    fx = classify(FCITX5_PKG, all_pkgs, act_pkgs, dis_pkgs)
    sg = classify(SOGOU_PKG, all_pkgs, act_pkgs, dis_pkgs)
    print('ime:     default=%s | Fcitx5=%s | Sogou=%s | show_soft_with_hw=%s' % (
        cur or '(none)', fx, sg, soft_hw or '(default)'))


def apply_keyboard(adb, dev, cache_dir, apk_path=None, dry_run=False):
    _, installed = run_tool(adb, '-s', dev, 'shell', 'ime list -a -s')
    has_fx = FCITX5_IME in installed.split()
    if dry_run:
        if has_fx:
            print('dry-run  keyboard: enable/select %s, set show_ime_with_hard_keyboard=0, and disable %s' % (
                FCITX5_IME, SOGOU_PKG))
        else:
            src = apk_path or FCITX5_URL
            print('dry-run  keyboard: install Fcitx5-android (%s), select %s, set show_ime_with_hard_keyboard=0, disable %s' % (
                src, FCITX5_IME, SOGOU_PKG))
        return
    if not has_fx:
        local_apk = os.path.abspath(apk_path) if apk_path else download_cached(
            FCITX5_URL, cache_dir, FCITX5_APK_NAME, expected_sha256=FCITX5_SHA256)
        if not os.path.isfile(local_apk):
            raise Stop('Fcitx5-android APK not found: %s' % local_apk)
        _, out = run_tool(adb, '-s', dev, 'install', '-r', local_apk, timeout=180)
        if 'Success' not in out:
            raise Stop('Fcitx5-android install failed: %s' % out[:200])
        print('install  Fcitx5-android (%s)' % os.path.basename(local_apk))
    run_tool(adb, '-s', dev, 'shell', 'ime enable %s' % FCITX5_IME)
    run_tool(adb, '-s', dev, 'shell', 'ime set %s' % FCITX5_IME)
    _, selected = run_tool(adb, '-s', dev, 'shell', 'settings get secure default_input_method')
    _, enabled = run_tool(adb, '-s', dev, 'shell', 'ime list -s')
    if selected.strip() != FCITX5_IME or FCITX5_IME not in enabled.split():
        raise Stop('Fcitx5-android activation could not be verified; Sogou left enabled.')
    run_tool(adb, '-s', dev, 'shell', 'settings put secure show_ime_with_hard_keyboard 0')
    run_tool(adb, '-s', dev, 'shell', 'am force-stop %s' % SOGOU_PKG)
    _, dout = run_tool(adb, '-s', dev, 'shell', 'pm disable-user --user 0 %s' % SOGOU_PKG)
    if 'disabled' in dout.lower() or 'new state' in dout.lower():
        print('keyboard Fcitx5-android active (show_ime_with_hard_keyboard=0); disabled %s' % SOGOU_PKG)
    else:
        print('WARNING  Fcitx5-android active (show_ime_with_hard_keyboard=0), but disabling %s returned: %s' % (
            SOGOU_PKG, dout[:120]))


def restore_keyboard(adb, dev, dry_run=False):
    if dry_run:
        print('dry-run  keyboard: delete show_ime_with_hard_keyboard, re-enable %s and set as default IME' % SOGOU_PKG)
        return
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


def detect_launcher_apk(adb, dev):
    _, out = run_tool(adb, '-s', dev, 'shell', 'pm path %s' % LAWNCHAIR_PKG)
    for line in out.splitlines():
        line = line.strip()
        if line.startswith('package:/system/priv-app/') and line.endswith('.apk'):
            return line[8:]
    raise Stop('could not locate factory Lawnchair APK under /system/priv-app/.')


def sign_platform_apk(unsigned_apk, signed_apk, cache_dir):
    java = shutil.which('java') or shutil.which('java.exe')
    if not java:
        raise Stop('--launcher requires java in PATH to platform-sign Lawnchair.')
    openssl = find_openssl()
    if not openssl:
        raise Stop('--launcher requires openssl in PATH to pack the AOSP test platform key.')
    jar = download_cached(UBER_SIGNER_URL, cache_dir, 'uber-apk-signer-1.3.0.jar')
    cert = download_cached(AOSP_PLATFORM_PEM_URL, cache_dir, 'platform.x509.pem')
    with tempfile.TemporaryDirectory(prefix='mumu-sign-') as work:
        pk8 = os.path.join(work, 'platform.pk8')
        pem_key = os.path.join(work, 'platform.key.pem')
        p12 = os.path.join(work, 'platform.p12')
        out_dir = os.path.join(work, 'out')
        os.makedirs(out_dir, exist_ok=True)
        pk8_bytes = http_get_bytes(AOSP_PLATFORM_PK8_URL)
        if hashlib.sha256(pk8_bytes).hexdigest() != AOSP_PLATFORM_PK8_SHA256:
            raise Stop('downloaded AOSP platform.pk8 failed SHA-256 verification.')
        with open(pk8, 'wb') as f:
            f.write(pk8_bytes)
        rc, out = run_tool(openssl, 'pkcs8', '-inform', 'DER', '-nocrypt', '-in', pk8, '-out', pem_key)
        if rc != 0:
            raise Stop('openssl pkcs8 failed: %s' % out[:200])
        rc, out = run_tool(openssl, 'pkcs12', '-export', '-in', cert, '-inkey', pem_key,
                           '-out', p12, '-name', 'platform', '-passout', 'pass:android')
        if rc != 0:
            rc, out = run_tool(openssl, 'pkcs12', '-legacy', '-export', '-in', cert, '-inkey', pem_key,
                               '-out', p12, '-name', 'platform', '-passout', 'pass:android')
            if rc != 0:
                raise Stop('openssl pkcs12 failed: %s' % out[:200])
        rc, out = run_tool(java, '-jar', jar, '-a', unsigned_apk, '--ks', p12,
                           '--ksAlias', 'platform', '--ksPass', 'android', '--ksKeyPass', 'android',
                           '--allowResign', '-o', out_dir, timeout=300)
        if rc != 0:
            raise Stop('uber-apk-signer failed: %s' % out[:250])
        produced = [os.path.join(out_dir, n) for n in os.listdir(out_dir) if n.endswith('.apk')]
        if not produced:
            raise Stop('uber-apk-signer did not produce a signed APK.')
        os.makedirs(os.path.dirname(signed_apk), exist_ok=True)
        shutil.copy2(produced[0], signed_apk)
    return signed_apk


def restart_and_verify_launcher(adb, dev, timeout_ready=90, timeout_home=30):
    _, prev = run_tool(adb, '-s', dev, 'shell', 'pidof system_server')
    prev_pid = prev.strip()
    run_tool(adb, '-s', dev, 'shell', 'su -c "rm -rf /data/system/package_cache/* /data/dalvik-cache/*/*Lawnchair*; setprop ctl.restart zygote"')
    deadline = time.time() + timeout_ready
    ready = False
    while time.time() < deadline:
        run_tool(adb, 'connect', dev, timeout=5)
        rc_s, spid = run_tool(adb, '-s', dev, 'shell', 'pidof system_server', timeout=5)
        rc_b, boot = run_tool(adb, '-s', dev, 'shell', 'getprop sys.boot_completed', timeout=5)
        rc_p, ppath = run_tool(adb, '-s', dev, 'shell', 'cmd package path %s' % LAWNCHAIR_PKG, timeout=5)
        if (rc_s == 0 and spid.strip().isdigit() and spid.strip() != prev_pid
                and rc_b == 0 and boot.strip() == '1'
                and rc_p == 0 and ppath.strip().startswith('package:')):
            ready = True
            break
        time.sleep(1)
    if not ready:
        raise Stop('Android did not finish restarting zygote within %ds.' % timeout_ready)
    run_tool(adb, '-s', dev, 'shell', 'cmd package install-existing --user 0 %s' % LAWNCHAIR_PKG)
    run_tool(adb, '-s', dev, 'shell', 'pm enable --user 0 %s' % LAWNCHAIR_PKG)
    run_tool(adb, '-s', dev, 'shell', 'cmd role add-role-holder --user 0 android.app.role.HOME %s' % LAWNCHAIR_PKG)
    run_tool(adb, '-s', dev, 'shell', 'am start -a android.intent.action.MAIN -c android.intent.category.HOME')
    home_deadline = time.time() + timeout_home
    while time.time() < home_deadline:
        _, role = run_tool(adb, '-s', dev, 'shell', 'cmd role get-role-holders --user 0 android.app.role.HOME', timeout=5)
        _, lpid = run_tool(adb, '-s', dev, 'shell', 'pidof %s' % LAWNCHAIR_PKG, timeout=5)
        if LAWNCHAIR_PKG in role.split() and lpid.strip():
            _, res = run_tool(adb, '-s', dev, 'shell',
                              'cmd package resolve-activity --brief -a android.intent.action.MAIN -c android.intent.category.HOME',
                              timeout=5)
            if LAWNCHAIR_PKG in res:
                return
        time.sleep(1)
    raise Stop('Lawnchair did not acquire HOME role and start within %ds.' % timeout_home)


def status_launcher(adb, dev):
    _, role = run_tool(adb, '-s', dev, 'shell', 'cmd role get-role-holders --user 0 android.app.role.HOME')
    has_mod = check_ksu_module(adb, dev, KSU_LAUNCHER_MODULE) if check_root(adb, dev) else None
    mod_txt = 'unknown (no root)' if has_mod is None else ('installed' if has_mod else 'stock')
    print('launcher: HOME=%s | KernelSU overlay=%s' % (role.strip() or '(none)', mod_txt))


def apply_launcher(adb, dev, cache_dir, apk_path=None, dry_run=False):
    if not check_root(adb, dev):
        raise Stop(
            '--launcher needs root access for Shell. '
            'Open KernelSU Manager in the VM, grant superuser to Shell, and try again.'
        )
    if not check_ksu_dir(adb, dev, '/data/adb/modules'):
        raise Stop('/data/adb/modules was not found. Enable KernelSU in VM settings and restart the VM first.')
    target = detect_launcher_apk(adb, dev)
    rel_target = target[len('/system/priv-app/'):]
    mod_apk = '%s/system/priv-app/%s' % (KSU_LAUNCHER_MODULE, rel_target)
    if dry_run:
        src = apk_path or LAWNCHAIR_URL
        print('dry-run  launcher: sign %s and bind-mount over %s via %s' % (src, target, KSU_LAUNCHER_MODULE))
        return
    unsigned = os.path.abspath(apk_path) if apk_path else download_cached(
        LAWNCHAIR_URL, cache_dir, LAWNCHAIR_APK_NAME, expected_sha256=LAWNCHAIR_SHA256)
    if not os.path.isfile(unsigned):
        raise Stop('Lawnchair APK not found: %s' % unsigned)
    signed = os.path.join(cache_dir, LAWNCHAIR_SIGNED_NAME)
    if not os.path.isfile(signed) or os.path.getsize(signed) == 0:
        sign_platform_apk(unsigned, signed, cache_dir)
    expected_sha = sha256_file(signed)
    staging = '/data/local/tmp/mumu_lawnchair.apk'
    try:
        rc, out = run_tool(adb, '-s', dev, 'push', signed, staging, timeout=180)
        if rc != 0:
            raise Stop('failed to push signed Lawnchair APK: %s' % out[:200])
        prop = (
            'id=mumu_vm_launcher\n'
            'name=Lawnchair 15 (mumu-debloat)\n'
            'version=15.0.0-beta3.0\n'
            'versionCode=1500020300\n'
            'author=Lawnchair\n'
            'description=Platform-signed Lawnchair bind-mounted over factory launcher\n'
        )
        target_oat = target.rsplit('/', 1)[0] + '/oat'
        empty_dir = '%s/empty' % KSU_LAUNCHER_MODULE
        hook = (
            "#!/system/bin/sh\n"
            "[ -f %s ] && mount -o bind %s %s\n"
            "[ -d %s ] && [ -d %s ] && mount -o bind %s %s\n"
        ) % (
            sh_quote(mod_apk), sh_quote(mod_apk), sh_quote(target),
            sh_quote(target_oat), sh_quote(empty_dir), sh_quote(empty_dir), sh_quote(target_oat),
        )
        mod_dir = mod_apk.rsplit('/', 1)[0]
        script = [
            'set -e',
            'mkdir -p %s %s /data/adb/post-fs-data.d' % (sh_quote(mod_dir), sh_quote(empty_dir)),
            'chmod 0755 %s' % sh_quote(empty_dir),
            'chcon u:object_r:system_file:s0 %s 2>/dev/null || true' % sh_quote(empty_dir),
            'touch %s/skip_mount' % KSU_LAUNCHER_MODULE,
            "printf '%%s' %s > %s/module.prop" % (sh_quote(prop), KSU_LAUNCHER_MODULE),
            'cp %s %s.new' % (sh_quote(staging), sh_quote(mod_apk)),
            'chmod 0644 %s.new' % sh_quote(mod_apk),
            'chcon u:object_r:system_file:s0 %s.new 2>/dev/null || true' % sh_quote(mod_apk),
            'umount %s 2>/dev/null || true' % sh_quote(target),
            'umount %s 2>/dev/null || true' % sh_quote(target_oat),
            'mv -f %s.new %s' % (sh_quote(mod_apk), sh_quote(mod_apk)),
            'mount -o bind %s %s' % (sh_quote(mod_apk), sh_quote(target)),
            '[ -d %s ] && mount -o bind %s %s || true' % (sh_quote(target_oat), sh_quote(empty_dir), sh_quote(target_oat)),
            "printf '%%s' %s > %s" % (sh_quote(hook), KSU_LAUNCHER_HOOK),
            'chmod 0755 %s' % KSU_LAUNCHER_HOOK,
        ]
        rc, out = run_tool(adb, '-s', dev, 'shell', 'su -c %s' % sh_quote('; '.join(script)))
        if rc != 0:
            raise Stop('failed to install Lawnchair overlay: %s' % out[:250])
        _, h_out = run_tool(adb, '-s', dev, 'shell', 'su -c "sha256sum %s"' % sh_quote(target))
        actual_sha = (h_out.split() or [''])[0]
        if actual_sha != expected_sha:
            raise Stop('mounted Lawnchair checksum mismatch (%s != %s)' % (actual_sha[:12], expected_sha[:12]))
    finally:
        run_tool(adb, '-s', dev, 'shell', 'rm -f %s' % sh_quote(staging))
    restart_and_verify_launcher(adb, dev)
    print('launcher Lawnchair 15 Beta 3 active and HOME role verified')


def restore_launcher(adb, dev, dry_run=False):
    if not check_root(adb, dev):
        raise Stop(
            '--launcher restore needs root access for Shell. '
            'Grant superuser to Shell in KernelSU Manager, then try again.'
        )
    if dry_run:
        print('dry-run  launcher: unmount overlay, remove %s and %s, restart zygote' % (
            KSU_LAUNCHER_MODULE, KSU_LAUNCHER_HOOK))
        return
    target = detect_launcher_apk(adb, dev)
    target_oat = target.rsplit('/', 1)[0] + '/oat'
    script = [
        'umount %s 2>/dev/null || true' % sh_quote(target),
        'umount %s 2>/dev/null || true' % sh_quote(target_oat),
        'rm -f %s' % KSU_LAUNCHER_HOOK,
        'rm -rf %s' % KSU_LAUNCHER_MODULE,
    ]
    run_tool(adb, '-s', dev, 'shell', 'su -c %s' % sh_quote('; '.join(script)))
    restart_and_verify_launcher(adb, dev)
    print('restored launcher: factory Lawnchair active and HOME role verified')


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


def process_vm(adb, vm, mode, targets, system_disk=False, hosts=False,
               keyboard=False, keyboard_apk=None, launcher=False, launcher_apk=None,
               ksu_modules=False, ksu_template=None, force=False, cache_dir=None,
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
        if launcher:
            status_launcher(adb, dev)
        if ksu_modules:
            status_ksu_modules(adb, dev, ksu_template)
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
                        print('hosts:   KernelSU module %s: %s' % (KSU_HOSTS_MODULE, 'installed' if has_hosts else 'not installed'))
            else:
                print('root:    not granted to Shell (omit --system-disk/--hosts for rootless ADB mode)')
    else:
        # Order matters: --hosts after --ksu-modules (so bindhosts is detected), --launcher last (restarts zygote).
        if system_disk:
            if mode == 'apply':
                apply_system_disk(adb, dev, targets, dry_run=dry_run, yes=yes)
            else:
                restore_system_disk(adb, dev, dry_run=dry_run)
        if keyboard:
            if mode == 'apply':
                apply_keyboard(adb, dev, cache_dir, apk_path=keyboard_apk, dry_run=dry_run)
            else:
                restore_keyboard(adb, dev, dry_run=dry_run)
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
        if launcher:
            if mode == 'apply':
                apply_launcher(adb, dev, cache_dir, apk_path=launcher_apk, dry_run=dry_run)
            else:
                restore_launcher(adb, dev, dry_run=dry_run)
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
        'if [ -f "$MB/bloat_dirs.txt" ]; then',
        '  while IFS= read -r d || [ -n "$d" ]; do',
        '    [ -n "$d" ] || continue',
        '    if [ -d "/$d" ]; then',
        '      mount -o bind "$EMPTY" "/$d" 2>/dev/null || true',
        '    fi',
        '  done < "$MB/bloat_dirs.txt"',
        'fi',
        'if [ -f "$MB/Lawnchair.apk" ]; then',
        '  if [ -n "$ID" ] && [ "$(cat "$MB/.lc_cache_id" 2>/dev/null)" != "$ID" ]; then',
        '    touch "$MB/Lawnchair.apk" 2>/dev/null || true',
        '    rm -rf /data/system/package_cache/* /data/dalvik-cache/*/*Lawnchair* 2>/dev/null || true',
        '    echo "$ID" > "$MB/.lc_cache_id"',
        '  fi',
        '  for apk in /system/priv-app/Lawnchair*/*.apk; do',
        '    [ -f "$apk" ] || continue',
        '    chcon u:object_r:system_file:s0 "$MB/Lawnchair.apk" 2>/dev/null || true',
        '    chmod 0644 "$MB/Lawnchair.apk"',
        '    mount -o bind "$MB/Lawnchair.apk" "$apk" 2>/dev/null || true',
        '    LDIR="$(dirname "$apk")"',
        '    if [ -d "$LDIR/oat" ]; then',
        '      mount -o bind "$EMPTY" "$LDIR/oat" 2>/dev/null || true',
        '    fi',
        '  done',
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
        'if [ -f "$MB/fcitx5.apk" ]; then',
        '  if pm install -r "$MB/fcitx5.apk"; then',
        '    j=0',
        '    while [ "$j" -lt 20 ]; do',
        '      ime list -a -s 2>/dev/null | grep -qx "%s" && break' % FCITX5_IME,
        '      sleep 1',
        '      j=$((j + 1))',
        '    done',
        '    ime enable "%s" >/dev/null 2>&1 || true' % FCITX5_IME,
        '    ime set "%s" >/dev/null 2>&1 || true' % FCITX5_IME,
        '    CUR="$(settings get secure default_input_method 2>/dev/null || true)"',
        '    if [ "$CUR" = "%s" ]; then' % FCITX5_IME,
        '      settings put secure show_ime_with_hard_keyboard 0 >/dev/null 2>&1 || true',
        '      am force-stop "%s" >/dev/null 2>&1 || true' % SOGOU_PKG,
        '      pm disable-user --user 0 "%s" >/dev/null 2>&1 || true' % SOGOU_PKG,
        '    fi',
        '  fi',
        'fi',
        'if [ -f "$MB/Lawnchair.apk" ]; then',
        '  cmd package install-existing --user 0 "%s" >/dev/null 2>&1 || true' % LAWNCHAIR_PKG,
        '  pm enable --user 0 "%s" >/dev/null 2>&1 || true' % LAWNCHAIR_PKG,
        '  cmd role add-role-holder --user 0 android.app.role.HOME "%s" >/dev/null 2>&1 || true' % LAWNCHAIR_PKG,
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


def build_base_tar(targets, cache_dir, keyboard=False, keyboard_apk=None,
                   launcher=False, launcher_apk=None, hosts=False,
                   ksu_modules=False, ksu_template=None):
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
        _tar_add_bytes(tf, 'bloat_dirs.txt', ('\n'.join(bloat_dirs) + ('\n' if bloat_dirs else '')).encode('utf-8'))
        if keyboard:
            local_apk = os.path.abspath(keyboard_apk) if keyboard_apk else download_cached(
                FCITX5_URL, cache_dir, FCITX5_APK_NAME, expected_sha256=FCITX5_SHA256)
            if not os.path.isfile(local_apk):
                raise Stop('Fcitx5-android APK not found: %s' % local_apk)
            with open(local_apk, 'rb') as f:
                _tar_add_bytes(tf, 'fcitx5.apk', f.read())
            features.append('keyboard:fcitx5')
        if launcher:
            unsigned = os.path.abspath(launcher_apk) if launcher_apk else download_cached(
                LAWNCHAIR_URL, cache_dir, LAWNCHAIR_APK_NAME, expected_sha256=LAWNCHAIR_SHA256)
            if not os.path.isfile(unsigned):
                raise Stop('Lawnchair APK not found: %s' % unsigned)
            signed = os.path.join(cache_dir, LAWNCHAIR_SIGNED_NAME)
            if not os.path.isfile(signed) or os.path.getsize(signed) == 0:
                sign_platform_apk(unsigned, signed, cache_dir)
            with open(signed, 'rb') as f:
                _tar_add_bytes(tf, 'Lawnchair.apk', f.read())
            features.append('launcher:lawnchair15')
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


def apply_base(root, targets, cache_dir, keyboard=False, keyboard_apk=None,
               launcher=False, launcher_apk=None, hosts=False,
               ksu_modules=False, ksu_template=None, dry_run=False):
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
        feats.append('keyboard:fcitx5')
    if launcher:
        feats.append('launcher:lawnchair15')
    if hosts:
        feats.append('hosts')
    if ksu_modules:
        feats.append('ksu-modules(%d)' % len(ksu_template or ()))
    if dry_run:
        for cur in images:
            name = os.path.basename(os.path.dirname(cur))
            patch, state = ksu_kind(cur, patches)
            hook_ok = bool(patch and state == 'patched' and patch.info.get('base_hook'))
            print('dry-run  base %s: hook=%s | features=%s | pkgs=%d dirs=%d' % (
                name, 'ready' if hook_ok else 'NOT READY', ','.join(feats),
                len(targets), sum(1 for _, r, _, _ in targets if r)))
        return
    # Validate all target images before downloading/building payload
    ready = []
    for cur in images:
        name = os.path.basename(os.path.dirname(cur))
        patch, state = ksu_kind(cur, patches)
        if not patch or state != 'patched' or not patch.info.get('base_hook'):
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
    tar_bytes, hdr_bytes, manifest = build_base_tar(
        targets, cache_dir,
        keyboard=keyboard, keyboard_apk=keyboard_apk,
        launcher=launcher, launcher_apk=launcher_apk,
        hosts=hosts, ksu_modules=ksu_modules, ksu_template=ksu_template,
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
                    help='install/remove telemetry & ad hosts blocklist (auto-integrates with bindhosts)')
    ap.add_argument('--keyboard', action='store_true',
                    help='replace Sogou keyboard with Fcitx5-android 0.1.3 (x86_64) and set show_ime_with_hard_keyboard=0')
    ap.add_argument('--keyboard-apk', help='local Fcitx5-android APK path (default: download 0.1.3 x86_64)')
    ap.add_argument('--launcher', action='store_true',
                    help='replace factory Lawnchair with platform-signed Lawnchair 15 Beta 3')
    ap.add_argument('--launcher-apk', help='local unsigned Lawnchair APK path (default: download 15 Beta 3)')
    ap.add_argument('--ksu-modules', action='store_true',
                    help='install/manage KernelSU module stack from template')
    ap.add_argument('--ksu-template', default=DEFAULT_KSU_TEMPLATE,
                    help='KernelSU module template JSON (default: debloat/ksu_modules.json)')
    ap.add_argument('--all', action='store_true',
                    help='preset: enable --system --keyboard --launcher --ksu-modules --hosts (--no-gms stays opt-in)')
    ap.add_argument('--base', action='store_true',
                    help='patch/inspect/clear the base system.vdi provisioning payload (no running VM needed)')
    ap.add_argument('--force', action='store_true', help='reinstall already-installed KernelSU modules')
    ap.add_argument('--cache-dir', help='override local download cache directory')
    ap.add_argument('--dry-run', action='store_true', help='show what would change without modifying the VM')
    ap.add_argument('-y', '--yes', action='store_true', help='confirm permanent deletion without prompting')
    a = ap.parse_args()

    if a.all:
        a.system = True
        a.keyboard = True
        a.launcher = True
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
                keyboard=a.keyboard, keyboard_apk=a.keyboard_apk,
                launcher=a.launcher, launcher_apk=a.launcher_apk,
                hosts=a.hosts, ksu_modules=a.ksu_modules, ksu_template=ksu_tpl,
                dry_run=a.dry_run,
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
            keyboard=a.keyboard, keyboard_apk=a.keyboard_apk,
            launcher=a.launcher, launcher_apk=a.launcher_apk,
            ksu_modules=a.ksu_modules, ksu_template=ksu_tpl,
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
