"""Reproducible MuMuPlayer debloat. Python 3.8+, standard library only.

  debloat.py status  [--root DIR]     show what is stock / debloated, change nothing
  debloat.py apply   [--root DIR]     debloat (safe to run again)
  debloat.py restore [--root DIR]     put the stock files back

The MuMu version is recognised by its files. Every edit is checked against the exact stock
bytes first; if something does not fit, nothing is changed. Originals are kept in
<root>\\debloat_backup\\<version>.
"""
import argparse, ctypes, glob, hashlib, json, os, re, stat, struct, subprocess, sys

HERE = os.path.dirname(os.path.abspath(__file__))
WIN = os.name == 'nt'
LEGACY = '6.8.9.0'     # the first debloat kept this version's originals directly in debloat_backup


class Stop(Exception):
    pass


def sha(b):
    return hashlib.sha256(b).hexdigest()


def read(p):
    with open(p, 'rb') as f:
        return f.read()


def writable(p):
    """Clear the read-only flag; return whether it was set."""
    ro = not os.stat(p).st_mode & stat.S_IWRITE
    if ro:
        os.chmod(p, stat.S_IREAD | stat.S_IWRITE)
    return ro


def write(p, data, readonly=None):
    """Replace p atomically: a crash leaves either the old or the new file, never half of one."""
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = p + '.debloat-tmp'
    if os.path.exists(tmp):
        writable(tmp)
    with open(tmp, 'wb') as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    if read(tmp) != data:
        os.remove(tmp)
        raise Stop('write check failed for %s (disk full?)' % p)
    was = os.path.exists(p) and writable(p)
    try:
        os.replace(tmp, p)
    except OSError as e:
        os.remove(tmp)
        if was:
            os.chmod(p, stat.S_IREAD)
        raise Stop('cannot replace %s: %s' % (p, e.strerror))
    if was if readonly is None else readonly:
        os.chmod(p, stat.S_IREAD)


def move(src, dst):
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    ro = writable(src)
    if os.path.exists(dst):     # same contents, checked by the caller
        writable(dst)
    try:
        os.replace(src, dst)
    except OSError as e:
        raise Stop('cannot move %s: %s' % (src, e.strerror))
    finally:
        if ro:
            os.chmod(dst if os.path.exists(dst) else src, stat.S_IREAD)


def remove_file(p):
    writable(p)
    try:
        os.remove(p)
    except OSError as e:
        raise Stop('cannot delete %s: %s' % (p, e.strerror))


def rmtree(path):
    if not os.path.exists(path):
        return
    for d, dirs, fs in os.walk(path, topdown=False):
        for fn in fs:
            remove_file(os.path.join(d, fn))
        for dn in dirs:
            p = os.path.join(d, dn)
            writable(p)
            try:
                os.rmdir(p)
            except OSError as e:
                raise Stop('cannot remove folder %s: %s' % (p, e.strerror))
    writable(path)
    try:
        os.rmdir(path)
    except OSError as e:
        raise Stop('cannot remove folder %s: %s' % (path, e.strerror))


def confirm_purge(yes, lines):
    for l in lines:
        print(l)
    print('WARNING: permanent deletion cannot be undone. Only reinstalling/repairing MuMuPlayer restores deleted files.')
    if yes:
        return
    if sys.stdin.isatty():
        try:
            ans = input('Permanently delete these files? [y/N]: ').strip().lower()
        except EOFError:
            ans = ''
        if ans not in ('y', 'yes'):
            raise Stop('cancelled; nothing was deleted.')
        return
    raise Stop('permanent deletion is non-restorable; re-run with --yes to confirm. Nothing was deleted.')


def pe_checksum(d):
    pe, = struct.unpack_from('<I', d, 60)
    d[pe + 88:pe + 92] = bytes(4)
    n = len(d) // 4
    s = sum(memoryview(d)[:n * 4].cast('I')) + int.from_bytes(d[n * 4:], 'little')
    s = sum((s >> 16 * i) & 0xffff for i in range(6))
    while s >> 16:
        s = (s & 0xffff) + (s >> 16)
    d[pe + 88:pe + 92] = struct.pack('<I', s + len(d))


class File:
    """One edited file: works out which edits are applied and what stock looks like."""

    def __init__(self, root, bks, spec):
        self.spec, rel = spec, spec['path'].split('/')
        self.path = os.path.join(root, *rel)
        self.name = rel[-1]
        self.backups = [os.path.join(b, *rel) for b in bks] + [os.path.join(b, self.name) for b in bks[1:]]
        self.edits = [(e['offset'], bytes.fromhex(e['old']), bytes.fromhex(e['new']), e) for e in spec['edits']]
        self.todo, self.done, self.bad = [], [], []
        self.old = False    # has edits from an earlier profile that are no longer wanted
        if not os.path.isfile(self.path):
            self.data = None
            return
        self.data = read(self.path)
        if len(self.data) != spec['size']:
            self.bad = self.edits
            return
        for e in spec.get('undo', ()):
            o, a, b = e['offset'], bytes.fromhex(e['old']), bytes.fromhex(e['new'])
            if self.data[o:o + len(b)] == b:
                self.data = self.data[:o] + a + self.data[o + len(b):]
                self.old = True
        for e in self.edits:
            cur = self.data[e[0]:e[0] + len(e[1])]
            (self.done if cur == e[2] else self.todo if cur == e[1] else self.bad).append(e)

    def build(self, new):
        d = bytearray(self.data)
        for o, a, b, _ in self.edits:
            d[o:o + len(a)] = b if new else a
        if self.spec['pe']:
            pe_checksum(d)
        return bytes(d)

    def saved(self):
        """Stock bytes from a backup, if there is an exact one."""
        for b in self.backups:
            if os.path.isfile(b):
                d = read(b)
                if sha(d) == self.spec['stock_sha256']:
                    return d

    def stock(self):
        """Stock bytes from a backup, or rebuilt by reversing our edits. None if neither is exact."""
        d = self.saved()
        if d:
            return d
        if self.data is not None and not self.bad:
            d = self.build(False)
            if sha(d) == self.spec['stock_sha256']:
                return d

    def extra(self):
        """True when the file has changes that are not ours."""
        return not self.bad and sha(self.build(False)) != self.spec['stock_sha256']


def features(edits):
    out = {}
    for e in edits:
        out[e[3]['feature']] = out.get(e[3]['feature'], 0) + 1
    return ', '.join('%s %d' % kv for kv in sorted(out.items()))


def find_root(arg):
    c = [arg] if arg else []
    if not arg and WIN:
        import winreg
        for view in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
            for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
                try:
                    with winreg.OpenKey(hive, r'SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\MuMuPlayerGlobal',
                                        0, winreg.KEY_READ | view) as k:
                        for name in ('InstallLocation', 'UninstallString', 'DisplayIcon'):
                            try:
                                v = winreg.QueryValueEx(k, name)[0].strip('" ')
                            except OSError:
                                continue
                            while v and not os.path.isdir(os.path.join(v, 'nx_main')) and os.path.dirname(v) != v:
                                v = os.path.dirname(v)
                            c.append(v)
                except OSError:
                    pass
    if not arg:
        c += [r'C:\Program Files\Netease\MuMuPlayer', r'C:\Program Files\Netease\MuMuPlayerGlobal']
    for r in c:
        if r and os.path.isdir(os.path.join(r, 'nx_main')) and os.path.isdir(os.path.join(r, 'nx_device')):
            return os.path.abspath(r)
    raise Stop('MuMuPlayer not found%s. Pass its folder with --root.' % (' in ' + arg if arg else ''))


def load_profile(root, mode):
    """Pick the profile whose files are the ones installed. The version in the config can be stale."""
    have = [json.loads(read(p).decode('utf-8')) for p in sorted(glob.glob(os.path.join(HERE, 'profiles', '*.json')))]
    for prof in have:
        files = [File(root, [], f) for f in prof['files']]
        programs = [f for f in files if f.spec['pe'] and not f.spec.get('optional')]
        known = [f for f in programs if f.data is not None and not f.bad]
        # restore also works when a program is missing, but never when one is from another version
        if known and all(f in known or (mode == 'restore' and f.data is None) for f in programs):
            for f in files:
                if f.spec.get('optional'):
                    if f.data is not None and f.bad:
                        raise Stop('%s is not the stock file. Nothing was changed.' % f.path)
                    continue
                if mode != 'restore' and (f.data is None or f.bad):
                    raise Stop('%s is %s. Nothing was changed.' % (f.path, 'missing' if f.data is None else 'not the stock file'))
            return prof
    raise Stop('the MuMuPlayer programs here are not a version this script knows (%s). Nothing was changed.'
               % ', '.join(p['version'] for p in have))


def running(root, ignore):
    """Programs running from this folder. A MuMu program whose location Windows hides counts as well."""
    if not WIN:
        return []
    r = subprocess.run(['tasklist', '/fo', 'csv', '/nh'], capture_output=True)
    rows = re.findall(r'^"([^"]+)","(\d+)"', r.stdout.decode('ascii', 'replace'), re.M)
    if not rows:
        raise Stop('could not list the running programs, so it is not safe to continue')
    k = ctypes.WinDLL('kernel32')
    k.OpenProcess.restype = ctypes.c_void_p
    k.OpenProcess.argtypes = (ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32)
    k.QueryFullProcessImageNameW.argtypes = (ctypes.c_void_p, ctypes.c_uint32, ctypes.c_wchar_p, ctypes.c_void_p)
    k.CloseHandle.argtypes = (ctypes.c_void_p,)
    pre, out = os.path.normcase(os.path.realpath(root)) + os.sep, set()
    for name, pid in rows:
        if name.lower() in ignore:
            continue
        path, n = ctypes.create_unicode_buffer(32768), ctypes.c_uint32(32768)
        h = k.OpenProcess(0x1000, 0, int(pid))      # PROCESS_QUERY_LIMITED_INFORMATION
        ok = h and k.QueryFullProcessImageNameW(h, 0, path, ctypes.byref(n))
        if h:
            k.CloseHandle(h)
        if os.path.normcase(path.value).startswith(pre) if ok else name.lower().startswith(('mumu', 'nemu')):
            out.add(name)
    return sorted(out)


# --- steps: each returns a list of lines to show, and changes things only when go is true.
# bks lists the backup folders; the first is the one written to.

def step_files(root, bks, prof, mode, go, purge=False):
    out = []
    for spec in prof['files']:
        f = File(root, bks, spec)
        if spec.get('optional') and f.data is None:
            out.append('ok       %s: not installed (optional)' % spec['path'])
            continue
        if mode == 'restore':
            d = f.stock()
            if d and f.data == d and not f.old:
                out.append('ok       %s is stock' % f.name)
            elif f.bad:
                out.append('WARNING  %s is from another version or damaged, left alone' % f.name)
            elif d:
                if go:
                    write(f.path, d)
                out.append('restore  %s' % f.name)
            elif f.data is None:
                out.append('WARNING  %s is missing and there is no backup of it' % f.name)
            elif not f.done and not f.old:
                out.append('ok       %s: none of our edits (other changes in it were kept)' % f.name)
            else:
                if go:
                    write(f.path, f.build(False))
                out.append('restore  %s (our edits only; other changes in it were kept)' % f.name)
            continue
        extra = ' + changes made by something else, kept' if f.extra() else ''
        if not f.todo and not f.old:
            out.append('ok       %s: all %d edits in place%s' % (f.name, len(f.edits), extra))
            continue
        if go:
            if not purge and not f.saved():
                d = f.stock()
                keep = f.backups[0] + ('' if d else '.before-debloat')
                if d or not os.path.exists(keep):
                    write(keep, d or f.data, False)
            write(f.path, f.build(True))
        out.append('edit     %s: %s%s' % (f.name, features(f.todo) or 'removed an outdated edit', extra))
    return out


def walk(p):
    if os.path.isdir(p):
        for d, _, fs in os.walk(p):
            for f in fs:
                yield os.path.join(d, f)
    elif os.path.isfile(p):
        yield p


def step_remove(root, bks, prof, mode, go, purge=False):
    out = []
    for g in prof['remove']:
        if purge and mode != 'restore':
            n = size = 0
            dirs = []
            for rel in g['paths']:
                target = os.path.join(root, *rel.split('/'))
                if os.path.isdir(target):
                    dirs.append(target)
                for src in walk(target):
                    n, size = n + 1, size + os.path.getsize(src)
                    if go:
                        remove_file(src)
            if go:
                for target in dirs:
                    if os.path.isdir(target):
                        rmtree(target)
            if n:
                out.append('delete   %s: %d files, %d MB (permanent)' % (g['feature'], n, size >> 20))
            elif dirs:
                out.append('delete   %s: empty folder(s) (permanent)' % g['feature'])
            else:
                out.append('ok       %s: already gone' % g['feature'])
            continue
        n = size = 0
        for a, b in [(k, root) for k in bks] if mode == 'restore' else [(root, bks[0])]:
            for src in [p for rel in g['paths'] for p in walk(os.path.join(a, *rel.split('/')))]:
                dst = os.path.join(b, os.path.relpath(src, a))
                if os.path.exists(dst) and read(dst) != read(src):
                    if mode != 'restore':
                        raise Stop('%s and its backup %s are different files. Move one of them away first. Nothing was changed.' % (src, dst))
                    out.append('WARNING  %s is already there and differs from the backup, left alone' % dst)
                    continue
                n, size = n + 1, size + os.path.getsize(src)
                if go:
                    move(src, dst)
        verb = 'restore' if mode == 'restore' else 'remove '
        out.append('%s  %s: %d files, %d MB' % (verb, g['feature'], n, size >> 20) if n else
                   'ok       %s: %s' % (g['feature'], 'nothing to put back' if mode == 'restore' else 'already gone'))
    return out


def step_config(root, bks, prof, mode, go, purge=False):
    """Blank the helper program names; remember only those values, so restore never rolls back the rest."""
    out, state = [], os.path.join(bks[0], 'config.json')
    kept = json.loads(read(state).decode('utf-8')) if os.path.isfile(state) else {}
    for rel in prof['config']['paths']:
        p = os.path.join(root, *rel.split('/'))
        if not os.path.isfile(p):
            continue
        cur = read(p)
        text = cur.decode('utf-8')
        m = re.search(r'"exe_name"\s*:\s*\{[^{}]*\}', text)
        if not m:
            out.append('WARNING  %s: no exe_name section, left alone' % rel)
            continue
        old = kept.get(rel, {'values': {}, 'readonly': not os.stat(p).st_mode & stat.S_IWRITE})
        block, now = m[0], json.loads('{%s}' % m[0])['exe_name']
        for k in prof['config']['blank']:
            if k not in now:
                continue
            if mode != 'restore' and now[k]:
                old['values'][k] = now[k]
            value = '' if mode != 'restore' else now[k] or old['values'].get(k, '')
            block = re.sub(r'("%s"\s*:\s*)"[^"]*"' % k, lambda x: x[1] + json.dumps(value), block)
        new = (text[:m.start()] + block + text[m.end():]).encode('utf-8')
        json.loads(new.decode('utf-8-sig'))
        if new == cur:
            if mode != 'restore' and not os.stat(p).st_mode & stat.S_IWRITE:
                if go:
                    writable(p)
                out.append('edit     %s: clear read-only flag (allows installing additional Android engines)' % rel)
                continue
            out.append('ok       %s: %s' % (rel, 'nothing to put back' if mode == 'restore' else 'helper programs already switched off'))
            continue
        if go and mode == 'restore':
            write(p, new, old['readonly'])
        elif go:
            if not purge:
                kept[rel] = old
                write(state, json.dumps(kept, indent=1).encode('utf-8'), False)
            write(p, new, False)    # keep writable so MuMu can register additional engines (e.g. Android 12)
        out.append('restore  %s' % rel if mode == 'restore' else 'edit     %s: switch off updater, telemetry and remote helpers' % rel)
    if go and mode == 'restore' and os.path.isfile(state):
        os.remove(state)
    mgr = os.path.join(root, 'nx_main', 'MuMuManager.exe')
    if WIN and os.path.isfile(mgr):
        if go:
            act = 'on' if mode == 'restore' else 'off'
            try:
                r = subprocess.run([mgr, 'log', act], cwd=os.path.dirname(mgr), capture_output=True, timeout=15)
                if r.returncode:
                    out.append('WARNING  MuMuManager log %s exited %d' % (act, r.returncode))
                else:
                    out.append('ok       MuMuManager log: %s' % act)
            except (OSError, subprocess.SubprocessError) as e:
                out.append('WARNING  MuMuManager log %s failed: %s' % (act, e))
        elif go is None and mode == 'status':
            out.append('ok       MuMuManager log: switched off on apply, on on restore')
    return out


def fix_vm_defaults(root, go):
    """Drop invalid display defaults from the manager's own config.

    A VM takes every setting it lacks from configs/main/customer_config.json, and only then MuMu's built-in
    default. Settings Center in 6.8.9 could save unset values there (fps_limit_low -1, resolution 0:0:0). Every
    new VM then inherited them: the guest filled RAM and swap and reset in a loop. Without the bad group the
    built-in defaults apply.
    """
    rel = 'configs/main/customer_config.json'
    p = os.path.join(root, *rel.split('/'))
    if not os.path.isfile(p):
        return []
    try:
        cfg = json.loads(read(p).decode('utf-8-sig'))
        s = cfg.get('setting', {})
        frame, res = s.get('frame_setting', {}), s.get('resolution', {})
        bad = []
        if any(float(frame.get(k, 1)) <= 0 for k in ('fps_limit_low', 'desired_framerate')):
            bad.append('frame_setting')
        if any(float(x) <= 0 for x in res.get('current', '1').split(':')):
            bad.append('resolution')
    except (ValueError, AttributeError) as e:
        return ['WARNING  %s: cannot check the new-VM defaults (%s)' % (rel, e)]
    if not bad:
        return ['ok       %s: new-VM defaults are valid' % rel]
    if go:
        for k in bad:
            del s[k]
        write(p, json.dumps(cfg, indent=2, ensure_ascii=False).encode('utf-8'))
    return ['edit     %s: drop invalid %s (new VMs inherit it and hang)' % (rel, ', '.join(bad))]

# toolbar buttons of a new VM: mini mode, volume, recents, home, back
TOOLBAR = {'shown_item': 'kMuMuRemote', 'topmost_items': 'kUnknown,kMiniMode,kVolume,kMultiTask,kHome,kBack'}


def add_toolbar(root, go):
    """Add the toolbar template to the settings new VMs inherit, unless a toolbar is already set there."""
    rel = 'configs/main/customer_config.json'
    p = os.path.join(root, *rel.split('/'))
    if not os.path.isfile(p):
        return []
    try:
        cfg = json.loads(read(p).decode('utf-8-sig'))
        if cfg.setdefault('setting', {}).get('toolbar'):
            return ['ok       %s: toolbar buttons for new VMs are set' % rel]
        cfg['setting']['toolbar'] = TOOLBAR
    except (ValueError, AttributeError) as e:
        return ['WARNING  %s: cannot add the toolbar buttons (%s)' % (rel, e)]
    if go:
        write(p, json.dumps(cfg, indent=2, ensure_ascii=False).encode('utf-8'))
    return ['edit     %s: add toolbar buttons for new VMs' % rel]


def step_vm_defaults(root, bks, prof, mode, go, purge=False):
    return [] if mode == 'restore' else fix_vm_defaults(root, go) + add_toolbar(root, go)

def step_location(root, bks, prof, mode, go, purge=False):
    v, out = prof['vm_location'], []
    if mode == 'restore':
        return ['ok       VM default location: correction kept (the stock value is a typo)']
    for p in glob.glob(os.path.join(glob.escape(root), *v['glob'].split('/'))):
        t = read(p).decode('utf-8')
        if not re.search(r'"default_location_longtitute"\s*:\s*"%s"' % re.escape(v['lon']), t):
            continue
        new, n = re.subn(r'("default_location_latitute"\s*:\s*)"%s"' % re.escape(v['old']), r'\g<1>"%s"' % v['new'], t)
        if n:
            if go:
                write(p, new.encode('utf-8'))
            out.append('edit     %s: default location coordinate fix' % os.path.relpath(p, root))
    return out


def _iter_procs():
    """Fast stdlib process enumeration via Toolhelp32; falls back to tasklist."""
    if not WIN:
        return []
    k = ctypes.WinDLL('kernel32')

    class PE32W(ctypes.Structure):
        _fields_ = [
            ('dwSize', ctypes.c_uint32),
            ('cntUsage', ctypes.c_uint32),
            ('th32ProcessID', ctypes.c_uint32),
            ('th32DefaultHeapID', ctypes.c_size_t),
            ('th32ModuleID', ctypes.c_uint32),
            ('cntThreads', ctypes.c_uint32),
            ('th32ParentProcessID', ctypes.c_uint32),
            ('pcPriClassBase', ctypes.c_int32),
            ('dwFlags', ctypes.c_uint32),
            ('szExeFile', ctypes.c_wchar * 260),
        ]

    k.CreateToolhelp32Snapshot.restype = ctypes.c_void_p
    k.CreateToolhelp32Snapshot.argtypes = (ctypes.c_uint32, ctypes.c_uint32)
    k.Process32FirstW.argtypes = (ctypes.c_void_p, ctypes.POINTER(PE32W))
    k.Process32NextW.argtypes = (ctypes.c_void_p, ctypes.POINTER(PE32W))
    k.CloseHandle.argtypes = (ctypes.c_void_p,)
    snap = k.CreateToolhelp32Snapshot(0x2, 0)
    if snap and snap != ctypes.c_void_p(-1).value:
        out, e = [], PE32W()
        e.dwSize = ctypes.sizeof(PE32W)
        try:
            ok = k.Process32FirstW(snap, ctypes.byref(e))
            while ok:
                out.append((e.szExeFile, str(e.th32ProcessID)))
                ok = k.Process32NextW(snap, ctypes.byref(e))
        finally:
            k.CloseHandle(snap)
        return out
    r = subprocess.run(['tasklist', '/fo', 'csv', '/nh'], capture_output=True)
    return re.findall(r'^"([^"]+)","(\d+)"', r.stdout.decode('ascii', 'replace'), re.M)


def step_service(root, bks, prof, mode, go, purge=False):
    if not WIN:
        return []
    import winreg
    out = []
    primary = list(prof.get('services') or ([prof['service']] if prof.get('service') else []))
    names = list(primary)
    for opt in ('MuMuPlayerRemoteHealthd',):
        if opt not in names:
            names.append(opt)
    state = os.path.join(bks[0], 'service.json')
    words = {2: 'auto', 3: 'demand', 4: 'disabled'}
    kept = json.loads(read(state).decode('utf-8')) if os.path.isfile(state) else {}
    if 'start' in kept and isinstance(kept['start'], int) and primary:
        kept = {primary[0]: {'start': kept['start']}}

    if mode != 'restore':
        remote_names = {n.lower() for n in prof.get('remote_procs', (
            'MuMuPlayerRemoteService.exe',
            'MuMuPlayerRemoteBackend.exe',
            'MuMuPlayerRemoteHealthd.exe',
            'StreamerCodecDetector.exe',
        ))}
        k = ctypes.WinDLL('kernel32')
        k.OpenProcess.restype = ctypes.c_void_p
        k.OpenProcess.argtypes = (ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32)
        k.QueryFullProcessImageNameW.argtypes = (ctypes.c_void_p, ctypes.c_uint32, ctypes.c_wchar_p, ctypes.c_void_p)
        k.CloseHandle.argtypes = (ctypes.c_void_p,)
        pre = os.path.normcase(os.path.realpath(root)) + os.sep
        found, foreign, need_admin = {}, set(), set()
        for pname, pid in _iter_procs():
            if pname.lower() not in remote_names:
                continue
            path, n = ctypes.create_unicode_buffer(32768), ctypes.c_uint32(32768)
            h = k.OpenProcess(0x1000, 0, int(pid))
            ok = h and k.QueryFullProcessImageNameW(h, 0, path, ctypes.byref(n))
            if h:
                k.CloseHandle(h)
            if ok and not os.path.normcase(path.value).startswith(pre):
                foreign.add(pname)
                continue
            if not ok:
                need_admin.add(pname)
            found.setdefault(pname, []).append(pid)
        if not found:
            out.append('ok       remote processes: none running')
        else:
            if need_admin and go is not None and not ctypes.windll.shell32.IsUserAnAdmin():
                raise Stop('remote processes (%s) are running as administrator/system. Run this as administrator. Nothing was changed.'
                           % ', '.join(sorted(need_admin)))
            if go:
                for name in names:
                    subprocess.run(['sc.exe', 'stop', name], capture_output=True)
            for pname in sorted(found):
                pids = found[pname]
                if go:
                    if pname not in foreign:
                        subprocess.run(['taskkill.exe', '/F', '/T', '/IM', pname], capture_output=True)
                    else:
                        for i in range(0, len(pids), 50):
                            args = ['taskkill.exe', '/F', '/T']
                            for pid in pids[i:i + 50]:
                                args += ['/PID', pid]
                            subprocess.run(args, capture_output=True)
                out.append('kill     %s: %d running process(es)' % (pname, len(pids)))

        for name in names:
            try:
                with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r'SYSTEM\CurrentControlSet\Services' + '\\' + name) as rk:
                    start = winreg.QueryValueEx(rk, 'Start')[0]
                    raw_image = winreg.QueryValueEx(rk, 'ImagePath')[0]
                    image = os.path.expandvars(raw_image)
                    try:
                        display = winreg.QueryValueEx(rk, 'DisplayName')[0]
                    except OSError:
                        display = ''
                    try:
                        del_flag = winreg.QueryValueEx(rk, 'DeleteFlag')[0]
                    except OSError:
                        del_flag = 0
            except OSError:
                if name in primary:
                    out.append('ok       Windows service %s: not installed' % name)
                continue
            if os.path.normcase(root) + os.sep not in os.path.normcase(image):
                out.append('ok       Windows service %s belongs to another MuMu folder, left alone' % name)
                continue
            if del_flag == 1:
                out.append('WARNING  Windows service %s: marked for deletion (completes after reboot or closing handles)' % name)
                continue
            if go is not None and not ctypes.windll.shell32.IsUserAnAdmin():
                raise Stop('the Windows service %s has to be deleted too. Run this as administrator. Nothing was changed.' % name)
            if go:
                if not purge:
                    kept[name] = {'start': start, 'image': raw_image, 'display': display}
                    write(state, json.dumps(kept, indent=1).encode('utf-8'), False)
                subprocess.run(['sc.exe', 'stop', name], capture_output=True)
                r = subprocess.run(['sc.exe', 'delete', name], capture_output=True, text=True)
                if r.returncode == 1072:
                    out.append('WARNING  Windows service %s: marked for deletion (completes after reboot)' % name)
                    continue
                if r.returncode:
                    out.append('WARNING  could not delete service %s: %s' % (name, (r.stdout + r.stderr).strip()))
                    continue
            out.append('service  %s: delete' % name)
        return out

    # restore mode
    for name in list(kept):
        info = kept[name] if isinstance(kept[name], dict) else {'start': kept[name]}
        want = info.get('start', 3)
        raw_image = info.get('image', '')
        display = info.get('display', '')
        exists = False
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r'SYSTEM\CurrentControlSet\Services' + '\\' + name) as rk:
                start = winreg.QueryValueEx(rk, 'Start')[0]
                image = os.path.expandvars(winreg.QueryValueEx(rk, 'ImagePath')[0])
                exists = True
        except OSError:
            pass
        if exists:
            if os.path.normcase(root) + os.sep not in os.path.normcase(image):
                out.append('ok       Windows service %s belongs to another MuMu folder, left alone' % name)
                continue
            if start == want:
                out.append('ok       Windows service %s: %s' % (name, words.get(start, start)))
                continue
            if go is not None and not ctypes.windll.shell32.IsUserAnAdmin():
                raise Stop('the Windows service %s has to be changed too. Run this as administrator. Nothing was changed.' % name)
            if go:
                r = subprocess.run(['sc.exe', 'config', name, 'start=', words.get(want, 'demand')], capture_output=True, text=True)
                if r.returncode:
                    out.append('WARNING  could not change service %s: %s' % (name, (r.stdout + r.stderr).strip()))
                    continue
            out.append('service  %s: %s -> %s' % (name, words.get(start, start), words.get(want, want)))
        elif raw_image:
            if go is not None and not ctypes.windll.shell32.IsUserAnAdmin():
                raise Stop('the Windows service %s has to be restored too. Run this as administrator. Nothing was changed.' % name)
            if go:
                cmd = ['sc.exe', 'create', name, 'binPath=', raw_image, 'start=', words.get(want, 'demand')]
                if display:
                    cmd += ['DisplayName=', display]
                r = subprocess.run(cmd, capture_output=True, text=True)
                if r.returncode:
                    out.append('WARNING  could not restore service %s: %s' % (name, (r.stdout + r.stderr).strip()))
                    continue
            out.append('service  %s: restore' % name)
    if go and os.path.isfile(state):
        os.remove(state)
    return out


def step_deploy(root, bks, prof, mode, go, purge=False):
    items = prof.get('deploy', [])
    if not items:
        return []
    out = []
    for it in items:
        src = os.path.join(HERE, *it['src'].split('/'))
        dst = os.path.join(root, *it['dst'].split('/'))
        if it.get('backup'):
            bk_paths = [os.path.join(b, *it['dst'].split('/')) for b in bks]
            if it.get('optional') and not os.path.isfile(dst) and not (mode == 'restore' and any(os.path.isfile(b) for b in bk_paths)):
                out.append('ok       %s: not installed (optional)' % it['dst'])
                continue
            if mode == 'restore':
                bk = next((b for b in bk_paths if os.path.isfile(b)), None)
                if bk:
                    orig = read(bk)
                    if os.path.isfile(dst) and read(dst) == orig:
                        out.append('ok       %s is stock' % it['dst'])
                    else:
                        if go:
                            write(dst, orig)
                        out.append('restore  %s' % it['dst'])
                elif os.path.isfile(dst) and os.path.isfile(src) and read(dst) == read(src):
                    out.append('WARNING  %s has no backup, left as stub' % it['dst'])
                else:
                    out.append('ok       %s: already stock' % it['dst'])
                continue
            if not os.path.isfile(src):
                raise Stop('deploy source missing: %s' % src)
            want = read(src)
            if os.path.isfile(dst) and read(dst) == want:
                out.append('ok       %s: up to date' % it['dst'])
                continue
            if go:
                if not purge and os.path.isfile(dst) and not any(os.path.isfile(b) for b in bk_paths):
                    write(bk_paths[0], read(dst), False)
                write(dst, want, False)
            out.append('replace  %s (stub)' % it['dst'])
            continue
        if it.get('optional') and not os.path.isdir(os.path.dirname(dst)):
            out.append('ok       %s: not installed (optional)' % it['dst'])
            continue
        if mode == 'restore':
            if os.path.isfile(dst):
                if go:
                    writable(dst)
                    os.remove(dst)
                out.append('remove   %s' % it['dst'])
            else:
                out.append('ok       %s: already removed' % it['dst'])
            continue
        if not os.path.isfile(src):
            raise Stop('deploy source missing: %s' % src)
        want = read(src)
        if os.path.isfile(dst) and read(dst) == want:
            out.append('ok       %s: up to date' % it['dst'])
            continue
        if go:
            write(dst, want, False)
        out.append('deploy   %s' % it['dst'])
    return out


def step_backup(root, bks, prof, mode, go, purge=False):
    if mode == 'restore':
        return []
    top = os.path.join(root, 'debloat_backup')
    n = size = 0
    if os.path.isdir(top):
        for p in walk(top):
            n, size = n + 1, size + os.path.getsize(p)
    if mode == 'status':
        if n or os.path.isdir(top):
            return ['ok       debloat_backup: %d files, %d MB (run purge to permanently delete)' % (n, size >> 20)]
        return []
    if purge:
        if not os.path.exists(top):
            return ['ok       debloat_backup: none']
        if go:
            rmtree(top)
        return ['delete   debloat_backup: %d files, %d MB (permanent)' % (n, size >> 20)]
    return []


STEPS = (step_service, step_files, step_remove, step_config, step_vm_defaults, step_location, step_deploy, step_backup)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('mode', nargs='?', default='status', choices=('status', 'apply', 'restore', 'purge'))
    ap.add_argument('--root', help='MuMuPlayer folder (default: found from the registry)')
    ap.add_argument('--untested', action='store_true', help='allow a version whose edits were checked but never run')
    ap.add_argument('--purge', '--perma-delete', dest='purge', action='store_true',
                    help='permanently delete removed bloat and debloat_backup (non-restorable)')
    ap.add_argument('-y', '--yes', action='store_true', help='confirm permanent deletion without prompting')
    a = ap.parse_args()
    if a.purge and a.mode not in ('apply', 'purge'):
        raise Stop('--purge only applies to apply or purge mode.')
    root = find_root(a.root)
    top = os.path.join(root, 'debloat_backup')
    if a.mode == 'purge':
        try:
            prof = load_profile(root, 'restore')
            ver = prof['version']
            bks = [os.path.join(top, ver)] + ([top] if ver == LEGACY else [])
            print('MuMuPlayer %s in %s\n' % (ver, root))
        except Stop:
            prof = None
            bks = [top]
            print('MuMuPlayer in %s\n' % root)
        rem_preview = step_remove(root, bks, prof, 'purge', False, purge=True) if prof else []
        bak_preview = step_backup(root, bks, prof, 'purge', False, purge=True)
        actionable = [l for l in rem_preview + bak_preview if not l.startswith('ok')]
        if not actionable:
            print('ok       nothing to purge')
            return 0
        rem_actionable = [l for l in rem_preview if not l.startswith('ok')]
        if prof and rem_actionable:
            ignore = {os.path.basename(p).lower() for g in prof['remove'] for p in g['paths']} | {'adb.exe'}
            busy = running(root, ignore)
            if busy:
                raise Stop('MuMuPlayer is running (%s). Close the VM, exit MuMu from the tray, then run this again.' % ', '.join(busy))
        confirm_purge(a.yes, actionable)
        out = (step_remove(root, bks, prof, 'purge', True, purge=True) if prof else []) + step_backup(root, bks, prof, 'purge', True, purge=True)
        for l in out:
            print(l)
        print('\nDone.')
        return 0
    prof = load_profile(root, a.mode)
    ver = prof['version']
    bks = [os.path.join(top, ver)] + ([top] if ver == LEGACY else [])
    print('MuMuPlayer %s in %s\n' % (ver, root))
    if a.mode == 'status':
        print('\n'.join(l for s in STEPS for l in s(root, bks, prof, 'status', None)))
        if not prof['tested']:
            print('\nThe %s edits were checked against its files but never run. apply needs --untested.' % ver)
        return 0
    if a.mode == 'apply' and not prof['tested'] and not a.untested:
        raise Stop('the %s edits were checked against its files but never run. Add --untested to use them anyway.' % ver)
    # helpers that get moved may keep running: Windows allows moving a running program
    ignore = {os.path.basename(p).lower() for g in prof['remove'] for p in g['paths']} | {'adb.exe'}
    busy = running(root, ignore)
    if busy:
        raise Stop('MuMuPlayer is running (%s). Close the VM, exit MuMu from the tray, then run this again.' % ', '.join(busy))
    preview = []
    for s in STEPS:     # dry run of every step, so a problem in a late one stops us before the first change
        preview.extend(s(root, bks, prof, a.mode, False, purge=a.purge))
    if a.mode == 'apply' and a.purge:
        del_lines = [l for l in preview if l.startswith('delete')]
        if not del_lines:
            del_lines = ['apply with --purge: no stock backups will be saved (non-restorable)']
        confirm_purge(a.yes, del_lines)
    warn = False
    for s in STEPS:
        for l in s(root, bks, prof, a.mode, True, purge=a.purge):
            print(l)
            warn |= l.startswith('WARNING')
    left = [l for s in STEPS for l in s(root, bks, prof, a.mode, None, purge=a.purge) if not l.startswith(('ok', 'WARNING'))]
    if left and not warn:
        raise Stop('these are still not done:\n  ' + '\n  '.join(left))
    print('\nDone%s.' % (', with the warnings above' if warn else ''))
    return 0


if __name__ == '__main__':
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(errors='replace')
    try:
        sys.exit(main())
    except Stop as e:
        print('\nSTOPPED: %s' % e, file=sys.stderr)
    except PermissionError as e:
        print('\nSTOPPED: no access to %s. Run this as administrator; what was already done is kept, '
              'and running it again continues.' % e.filename, file=sys.stderr)
    sys.exit(1)
