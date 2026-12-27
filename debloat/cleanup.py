"""Delete MuMuPlayer logs, crash reports, telemetry, ad caches and empty leftover folders.

  cleanup.py          delete them (debloat.bat does this at the end; safe to run again)
  cleanup.py status   only show what would be deleted

Keeps VM disks and settings, keymaps, gamepad profiles, game scripts, and the account and device folders.
Everything deleted here is made again by MuMu when it needs it.
"""
import argparse, glob, os, stat, sys

from debloat import Stop, find_root, running, writable
from kernelsu import HELPERS

INSTALL = (     # below the MuMuPlayer folder
    ('nx_main/log', 'manager and remote service logs'),
    ('nx_main/cef-crash-files', 'browser crash reports'),
    ('nx_device/*/shell/log', 'VM window logs'),
    ('nx_device/*/shell/cache', 'browser cache of ad and web pages'),
    ('nx_device/*/device/graphics_log', 'renderer logs'),
    ('vms/*/logs', 'VM logs'),
    ('report_data', 'telemetry waiting to be sent'),
)
PROFILE = (     # below %APPDATA%\Netease\MuMuPlayerGlobal
    ('logs', 'manager and API logs'),
    ('data/telemetry', 'telemetry'),
    ('data/fcount', 'usage counters'),
    ('data/RunningData', 'record of running apps'),
    ('data/msgCenter', 'message center (ads)'),
    ('data/startupImage', 'startup ads'),
    ('data/toolboxConfigCache', 'game toolbox downloads'),
)
LOCAL = (('Netease/MuMu/media-reports', 'video decoder telemetry'),)    # below %LOCALAPPDATA%
EMPTY = (       # removed only when nothing is inside
    ('APPDATA', 'Netease/MuMuNx'),
    ('PROGRAMDATA', 'Netease/MuMuPlayerGlobal'),
    ('PROGRAMDATA', 'Netease/MumuPlayerRemote'),
)


def is_link(p):
    """Symlinks and junctions: what they point to is not ours to delete."""
    st = os.lstat(p)
    return stat.S_ISLNK(st.st_mode) or bool(getattr(st, 'st_file_attributes', 0) & 0x400)


def targets(root):
    out = []
    for base, items in ((root, INSTALL),
                        (os.environ.get('APPDATA') and os.path.join(os.environ['APPDATA'], 'Netease', 'MuMuPlayerGlobal'), PROFILE),
                        (os.environ.get('LOCALAPPDATA'), LOCAL)):
        for rel, what in items if base else ():
            for p in sorted(glob.glob(os.path.join(glob.escape(base), *rel.split('/')))):
                if os.path.isdir(p) and not is_link(p):
                    out.append((p, what))
    return out


def empty_folder(folder, go):
    """Delete what is inside the folder but keep the folder. Returns (files, bytes, paths that would not go)."""
    files = size = 0
    stuck = []
    for e in sorted(os.scandir(folder), key=lambda e: e.name):
        if is_link(e.path):
            continue
        try:
            if e.is_dir():
                f, s, bad = empty_folder(e.path, go)
                files, size, stuck = files + f, size + s, stuck + bad
                if go and not os.listdir(e.path):
                    writable(e.path)
                    os.rmdir(e.path)
            else:
                n = e.stat().st_size
                if go:
                    writable(e.path)
                    os.remove(e.path)
                files, size = files + 1, size + n
        except OSError:
            stuck.append(e.path)
    return files, size, stuck


def cleanup(root, go):
    total, stuck = 0, []
    for p, what in targets(root):
        if not os.listdir(p):
            continue
        files, size, bad = empty_folder(p, go)
        total, stuck = total + size, stuck + bad
        print('%s %s: %d file%s, %.1f MB (%s)' % (
            'deleted ' if go else 'delete  ', p, files, '' if files == 1 else 's', size / 1048576, what))
    for var, rel in EMPTY:
        p = os.path.join(os.environ.get(var) or os.devnull, *rel.split('/'))
        if os.path.isdir(p) and not is_link(p) and not os.listdir(p):
            if go:
                os.rmdir(p)
            print('%s %s: empty folder' % ('deleted ' if go else 'delete  ', p))
    for p in stuck:
        print('WARNING  %s is in use or protected, left alone' % p)
    print('\n%s %.1f MB. Keymaps, gamepad profiles, scripts, VM disks and settings are kept.' % (
        'Freed' if go else 'Would free', total / 1048576))
    return stuck


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('mode', nargs='?', default='apply', choices=('status', 'apply'))
    ap.add_argument('--root', help='MuMuPlayer folder (default: found from the registry)')
    for flag in (('--untested',), ('--purge', '--perma-delete'), ('-y', '--yes')):  # debloat.bat passes its own flags on
        ap.add_argument(*flag, action='store_true', help=argparse.SUPPRESS)
    a = ap.parse_args()
    root = find_root(a.root)
    if a.mode == 'apply':
        busy = running(root, HELPERS)
        if busy:
            raise Stop('MuMuPlayer is running (%s). Close the VM, exit MuMu from the tray, then run this again.' % ', '.join(busy))
    print('MuMuPlayer in %s (cleanup)\n' % root)
    cleanup(root, a.mode == 'apply')
    return 0


if __name__ == '__main__':
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(errors='replace')
    try:
        sys.exit(main())
    except Stop as e:
        print('\nSTOPPED: %s' % e, file=sys.stderr)
    sys.exit(1)
