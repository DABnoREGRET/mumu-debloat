"""Reproducible KernelSU update for MuMuPlayer 15 (Android 15 base image). Python 3.8+, standard library only.

  kernelsu.py status  [--root DIR]   show which KernelSU the base image has, change nothing
  kernelsu.py apply   [--root DIR]   replace the built-in KernelSU 3.2.5 with 3.3.2 (safe to run again)
  kernelsu.py restore [--root DIR]   put the stock image back
  kernelsu.py app     [--root DIR]   update the KernelSU app in the VMs that are running now

All VMs share one base image, so apply covers existing and future VMs. The new image is built next to
the old one and swapped in only if its checksum is exactly the expected one. The stock image stays
beside it as system.vdi.ksu325.bak.
"""
import argparse, glob, hashlib, json, lzma, os, re, shutil, struct, subprocess, sys

from debloat import HERE, Stop, confirm_purge, find_root, remove_file, running, writable

BACKUP = '.ksu325.bak'
IMAGE_ID = slice(0x188, 0x198)      # MuMu writes a fresh id here on every install; it is kept and not compared
HELPERS = {'adb.exe', 'mumuplayerremoteservice.exe', 'mumuplayerremotebackend.exe', 'mumuplayerremotehealthd.exe'}
STEP = 1 << 22


class Patch:
    def __init__(self, path):
        with lzma.open(path) as f:
            self.info = json.loads(f.readline().decode('utf-8'))
            self.data = f.read()
        if hashlib.sha256(self.data).hexdigest() != self.info['patched']:
            raise Stop('%s is damaged' % path)


class Vdi:
    """A dynamic VDI disk image."""

    def __init__(self, path, mode='rb'):
        self.f = open(path, mode)
        h = self.f.read(512)
        if h[0x40:0x44] != b'\x7f\x10\xda\xbe':
            raise Stop('%s is not a VDI image' % path)
        self.id = h[IMAGE_ID]
        self.map_at, self.data_at = struct.unpack_from('<II', h, 0x154)
        self.size, self.block = struct.unpack_from('<QI', h, 0x170)
        self.count, self.used = struct.unpack_from('<II', h, 0x180)
        self.f.seek(self.map_at)
        self.map = list(struct.unpack('<%dI' % self.count, self.f.read(4 * self.count)))

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.f.close()

    def spans(self, at, n):
        while n:
            i, r = divmod(at, self.block)
            c = min(n, self.block - r)
            yield i, r, c
            at, n = at + c, n - c

    def read(self, at, n):
        out = []
        for i, r, c in self.spans(at, n):
            if self.map[i] >= 0xfffffffe:
                out.append(bytes(c))
            else:
                self.f.seek(self.data_at + self.map[i] * self.block + r)
                out.append(self.f.read(c))
        return b''.join(out)

    def write(self, at, data):
        k = 0
        for i, r, c in self.spans(at, len(data)):
            if self.map[i] >= 0xfffffffe:
                self.f.seek(self.data_at + self.used * self.block)
                self.f.write(bytes(self.block))
                self.map[i] = self.used
                self.used += 1
            self.f.seek(self.data_at + self.map[i] * self.block + r)
            self.f.write(data[k:k + c])
            k += c

    def finish(self):
        self.f.seek(self.map_at)
        self.f.write(struct.pack('<%dI' % self.count, *self.map))
        self.f.seek(0x184)
        self.f.write(struct.pack('<I', self.used))
        self.f.flush()
        os.fsync(self.f.fileno())


def file_sum(path, copy_to=None):
    """sha256 of a whole image with the image id blanked, optionally copying it on the way."""
    h, total, done, shown = hashlib.sha256(), os.path.getsize(path), 0, -1
    out = open(copy_to, 'wb') if copy_to else None
    try:
        with open(path, 'rb') as f:
            while True:
                b = f.read(STEP)
                if not b:
                    break
                if out:
                    out.write(b)
                if not done:
                    b = bytearray(b)
                    b[IMAGE_ID] = bytes(16)
                h.update(b)
                done += len(b)
                pct = done * 100 // total
                if sys.stdout.isatty() and pct != shown:
                    shown = pct
                    print('\r  %s %d%%' % ('copying ' if out else 'checking', pct), end='', flush=True)
        if out:
            out.flush()
            os.fsync(out.fileno())
    finally:
        if out:
            out.close()
        if shown >= 0:
            print('\r' + ' ' * 20 + '\r', end='')
    return h.hexdigest()


def parse_mbr_ebr(vdi):
    """Parse MBR primary partitions and EBR logical chain into [(part_num, ptype, lba, cnt), ...]."""
    mbr = vdi.read(0, 512)
    parts, ext_base = [], None
    for i in range(4):
        ptype = mbr[446 + i * 16 + 4]
        lba, cnt = struct.unpack_from('<II', mbr, 446 + i * 16 + 8)
        if not ptype:
            continue
        if ptype in (0x05, 0x0f):
            ext_base = lba
        else:
            parts.append((i + 1, ptype, lba, cnt))
    if ext_base is not None:
        cur, idx = ext_base, 5
        while cur:
            ebr = vdi.read(cur * 512, 512)
            if ebr[510:512] != b'\x55\xaa':
                break
            p1_t = ebr[446 + 4]
            p1_lba, p1_cnt = struct.unpack_from('<II', ebr, 446 + 8)
            if p1_t:
                parts.append((idx, p1_t, cur + p1_lba, p1_cnt))
                idx += 1
            p2_t = ebr[446 + 16 + 4]
            p2_lba, _ = struct.unpack_from('<II', ebr, 446 + 16 + 8)
            if p2_t and p2_lba:
                cur = ext_base + p2_lba
            else:
                break
    return parts


def find_base_partition(vdi):
    """Return (offset_bytes, size_bytes) of partition 8 (unused 512 MB slot) or None."""
    for pnum, ptype, lba, cnt in parse_mbr_ebr(vdi):
        if pnum == 8 and ptype == 0x83 and cnt * 512 >= (64 << 20):
            return lba * 512, cnt * 512
    return None


def has_base_payload(path):
    """Return True when system.vdi partition 8 begins with a MUMUBASE1 header."""
    with Vdi(path) as v:
        part = find_base_partition(v)
        if not part:
            return False
        off, _ = part
        return v.read(off, 10) == b'MUMUBASE1 '


def kind(path, patches):
    """(patch, 'stock' | 'outdated' | 'patched') judged by the places the patch touches, or (None, None)."""
    with Vdi(path) as v:
        for p in patches:
            if v.size == p.info['disk']:
                h = hashlib.sha256()
                for at, n in p.info['ranges']:
                    h.update(v.read(at, n))
                dig = h.hexdigest()
                for state in ('stock', 'patched'):
                    if dig == p.info[state]:
                        return p, state
                if dig in p.info.get('prev_patched', ()):
                    return p, 'outdated'
    return None, None


def swap(new, cur, old):
    """cur becomes old and new becomes cur."""
    for p in (old, cur):
        if os.path.exists(p):
            writable(p)
    try:
        os.replace(cur, old)
    except OSError as e:
        raise Stop('cannot replace %s: %s. Is a VM still running?' % (cur, e.strerror))
    os.replace(new, cur)


def overlays(root, patch):
    """VMs with a writable system disk whose own changes sit on blocks this patch replaces."""
    touched = {i for at, n in patch.info['ranges'] for i in range(at >> 20, (at + n - 1 >> 20) + 1)}
    out = []
    for p in glob.glob(os.path.join(glob.escape(root), 'vms', '*', 'system-diff.vdi')):
        with Vdi(p) as v:
            if v.size == patch.info['disk'] and touched & {i for i, b in enumerate(v.map) if b < 0xfffffffe}:
                out.append(os.path.basename(os.path.dirname(p)))
    return out


def image_job(root, mode, untested, purge=False, yes=False):
    patches = [Patch(p) for p in sorted(glob.glob(os.path.join(HERE, 'kernelsu', '*.xz')))]
    images = glob.glob(os.path.join(glob.escape(root), 'nx_device', '*', 'vms', '*-base'))
    if mode == 'purge':
        targets = []
        for folder in sorted(images):
            cur = os.path.join(folder, 'system.vdi')
            bak = cur + BACKUP
            if os.path.exists(cur) and os.path.exists(bak):
                targets.append((bak, 'delete   %s: %d MB (permanent)' % (os.path.relpath(bak, root), os.path.getsize(bak) >> 20)))
        if not targets:
            print('ok       no stock VDI backups to purge')
            return
        confirm_purge(yes, [l for _, l in targets])
        for bak, l in targets:
            remove_file(bak)
            print(l)
        return
    if mode == 'apply' and purge:
        confirm_purge(yes, ['delete   stock system.vdi backup(s) after verified patch (permanent)'])
    done = 0
    for folder in sorted(images):
        cur = os.path.join(folder, 'system.vdi')
        bak, new = cur + BACKUP, cur + '.new'
        if not os.path.exists(cur) and os.path.exists(bak):     # an earlier run was cut off mid-swap
            if mode == 'status':
                print('BROKEN   %s is missing, run apply or restore to repair it' % cur)
                continue
            os.replace(bak, cur)
        if not os.path.exists(cur):
            continue
        name = os.path.basename(folder)
        patch, state = kind(cur, patches)
        if not patch:
            print('unknown  %s: not an image this script knows (%s), left alone'
                  % (name, ', '.join(p.info['name'] for p in patches)))
            continue
        done += 1
        info = patch.info
        if state == 'patched':
            label = 'KernelSU %s, loadable module' % info['kernelsu']
        elif state == 'outdated':
            label = 'KernelSU %s (older patch; run apply to update with UID 1000 APK installer & base-image hook)' % info['kernelsu']
        else:
            label = 'stock, KernelSU 3.2.5 built in'
        if mode == 'status':
            print('%s  %s (MuMu %s): %s' % (state.ljust(8), name, info['name'], label))
            print('         stock copy: %s' % ('present (%d MB, run purge to delete permanently)' % (os.path.getsize(bak) >> 20) if os.path.exists(bak) else 'none'))
            if state == 'stock' and not info['tested']:
                print('         the %s patch was only started in QEMU, never in MuMu; apply needs --untested' % info['name'])
            continue
        if state == ('patched' if mode == 'apply' else 'stock'):
            print('ok       %s: already %s' % (name, label))
            if mode == 'apply' and purge and os.path.exists(bak):
                sz = os.path.getsize(bak) >> 20
                remove_file(bak)
                print('delete   %s: %d MB (permanent)' % (os.path.relpath(bak, root), sz))
            continue
        clash = overlays(root, patch)
        if clash:
            raise Stop('%s changed the same places on its own system disk (system-diff.vdi). Nothing was changed.' % ', '.join(clash))
        if mode == 'apply':
            if not info['tested'] and not untested:
                raise Stop('the %s patch was started in QEMU but never in MuMu. Add --untested to use it anyway.' % info['name'])
            if state == 'stock' and os.path.exists(bak) and not kind(bak, patches)[0]:
                raise Stop('%s is not a known image. Move it away first. Nothing was changed.' % bak)
            need = os.path.getsize(cur) + (64 << 20)
            if shutil.disk_usage(folder).free < need:
                raise Stop('%d MB of free space is needed on this drive. Nothing was changed.' % (need >> 20))
            if state == 'stock':
                expected_in = info['stock_file']
            elif has_base_payload(cur):
                expected_in = None
            else:
                with Vdi(cur) as v:
                    rh = hashlib.sha256()
                    for at, n in info['ranges']:
                        rh.update(v.read(at, n))
                    cur_range_hash = rh.hexdigest()
                expected_in = (info.get('prev_patched_file') or {}).get(cur_range_hash)
            try:
                cur_sum = file_sum(cur, new)
                if expected_in and cur_sum != expected_in:
                    raise Stop('%s has other changes, so it is not the expected %s image. Nothing was changed.' % (cur, state))
                with Vdi(new, 'r+b') as v:
                    k = 0
                    for at, n in info['ranges']:
                        v.write(at, patch.data[k:k + n])
                        k += n
                    v.finish()
                if info.get('patched_file'):
                    if file_sum(new) != info['patched_file']:
                        raise Stop('the new image did not come out as expected. Nothing was changed.')
                elif kind(new, [patch])[1] != 'patched':
                    raise Stop('the new image did not come out as expected. Nothing was changed.')
                if state == 'stock':
                    swap(new, cur, bak)
                    if purge and os.path.exists(cur) and os.path.exists(bak):
                        remove_file(bak)
                        print('delete   %s (permanent)' % os.path.relpath(bak, root))
                else:
                    writable(cur)
                    try:
                        os.replace(new, cur)
                    except OSError as e:
                        raise Stop('cannot replace %s: %s. Is a VM still running?' % (cur, e.strerror))
                    if purge and os.path.exists(bak):
                        remove_file(bak)
                        print('delete   %s (permanent)' % os.path.relpath(bak, root))
            finally:
                if os.path.exists(new) and os.path.exists(cur):
                    os.remove(new)
            verb = 'updated ' if state == 'outdated' else 'patched '
            print('%s %s: KernelSU %s' % (verb, name, info['kernelsu']))
        else:
            if not os.path.exists(bak) or file_sum(bak) != info['stock_file']:
                raise Stop('there is no intact stock copy (%s). Reinstall MuMu to get the stock image back. Nothing was changed.' % bak)
            with Vdi(cur) as a, Vdi(bak) as b:
                same = a.id == b.id
                keep = a.id
            if not same:        # stock copy from an earlier install: the VMs expect the current id
                writable(bak)
                with open(bak, 'r+b') as f:
                    f.seek(IMAGE_ID.start)
                    f.write(keep)
                    f.flush()
                    os.fsync(f.fileno())
            writable(cur)
            try:
                os.replace(bak, cur)
            except OSError as e:
                raise Stop('cannot replace %s: %s. Is a VM still running?' % (cur, e.strerror))
            print('restored %s: stock image' % name)
    if not done and mode != 'status':
        raise Stop('no MuMu 15 base image that this script knows. Nothing was changed.')


def app_job(root):
    """The base image installs the app only in VMs that have none, so older VMs need this once."""
    tools = os.path.join(root, 'nx_main')

    def run(exe, *a):
        r = subprocess.run([os.path.join(tools, exe), *a], cwd=tools, capture_output=True, timeout=90)
        return (r.stdout + r.stderr).decode('utf-8', 'replace').replace('\r', '').strip()

    out = run('MuMuManager.exe', 'info', '-v', 'all')
    try:
        vms = json.loads(out)
    except ValueError:
        raise Stop('MuMuManager gave no VM list: %s' % out[:200])
    vms = [vms] if 'index' in vms else list(vms.values())
    up = [v for v in vms if isinstance(v, dict) and v.get('is_android_started') and v.get('adb_port')]
    if not up:
        raise Stop('no VM is running. Start the VM you want to update, then run this again.')
    for v in up:
        dev = '%s:%s' % (v.get('adb_host_ip') or '127.0.0.1', v['adb_port'])
        run('adb.exe', 'connect', dev)

        def sh(cmd):
            return run('adb.exe', '-s', dev, 'shell', cmd)

        ver = lambda: (re.findall(r'versionName=(\S+)', sh('dumpsys package me.weishu.kernelsu')) or [None])[0]
        have, apk = ver(), '/system/etc/user_app/KernelSU.apk'
        if have is None:
            print('skipped  %s: no KernelSU app. Turn on root permission in this VM\'s settings and restart it.' % v.get('name', dev))
            continue
        result = sh('pm install -r ' + apk)
        print('%s  %s: KernelSU app %s -> %s' % ('ok      ' if 'Success' in result else 'FAILED  ', v.get('name', dev), have, ver()))
        if 'Success' not in result:
            raise Stop(result[:300])


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('mode', nargs='?', default='status', choices=('status', 'apply', 'restore', 'app', 'purge'))
    ap.add_argument('--root', help='MuMuPlayer folder (default: found from the registry)')
    ap.add_argument('--untested', action='store_true', help='allow a version that was never started in MuMu itself')
    ap.add_argument('--purge', '--perma-delete', dest='purge', action='store_true',
                    help='delete stock system.vdi backup after applying (non-restorable)')
    ap.add_argument('-y', '--yes', action='store_true', help='confirm permanent deletion without prompting')
    a = ap.parse_args()
    if a.purge and a.mode not in ('apply', 'purge'):
        raise Stop('--purge only applies to apply or purge mode.')
    root = find_root(a.root)
    print('MuMuPlayer in %s\n' % root)
    if a.mode == 'app':
        app_job(root)
        return
    if a.mode in ('apply', 'restore'):
        busy = running(root, HELPERS)
        if busy:
            raise Stop('MuMuPlayer is running (%s). Close the VM, exit MuMu from the tray, then run this again.' % ', '.join(busy))
    image_job(root, a.mode, a.untested, purge=a.purge, yes=a.yes)
    if a.mode != 'status':
        print('\nDone.')


if __name__ == '__main__':
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(errors='replace')
    try:
        main()
        sys.exit(0)
    except Stop as e:
        print('\nSTOPPED: %s' % e, file=sys.stderr)
    except PermissionError as e:
        print('\nSTOPPED: no access to %s. Close MuMu, or run this as administrator.' % e.filename, file=sys.stderr)
    sys.exit(1)
