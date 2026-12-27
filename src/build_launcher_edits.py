"""Build debloat/launcher.json: in-place edits that change the default desktop of MuMu's launcher.

  build_launcher_edits.py <Lawnchair_overseas.apk> <Lawnchair_overseas.odex> <out.json>

Both files come from /system/priv-app/Lawnchair_overseas in system.vdi (the odex is in oat/x86_64).

1. res/mJ.xml (mumu_default_workspace_oversea): the dock holds every app; no "Gadget" folder, so the launcher
   never adds its grey Chrome/Amaze download icons.
2. classes5.dex and its compiled copy in the odex, r6.d.n(Context): the default dock size is 5 instead of 4.
The classes5.dex checksum in the APK is left alone, because the odex is only used while it matches. The app is on the system partition, where Android does not check file digests.
"""
import hashlib, io, json, random, struct, sys, zipfile, zlib

LAYOUT = 'res/mJ.xml'
NS = 'http://schemas.android.com/apk/res-auto/com.android.launcher3'
DOCK = (('com.android.vending', 'com.android.vending.AssetBrowserActivity'),
        ('org.cromite.cromite', 'com.google.android.apps.chrome.Main'),
        ('com.android.documentsui', 'com.android.documentsui.LauncherActivity'),
        ('rocks.pkb.plektra', 'rocks.pkb.plektra.OrangeLauncherAlias'),
        ('com.android.settings', 'com.android.settings.Settings'))


def axml(filler):
    """Binary XML: <favorites> with one <favorite> per dock app, all attributes as strings, plus an unused string."""
    strs = []

    def s(x):
        if x not in strs:
            strs.append(x)
        return strs.index(x)

    def node(kind, body):
        return struct.pack('<HHIII', kind, 16, 16 + len(body), 1, 0xffffffff) + body

    def start(name, attrs):
        b = struct.pack('<IIHHHHHH', 0xffffffff, s(name), 20, 20, len(attrs), 0, 0, 0)
        for k, v in attrs:
            b += struct.pack('<IIIHBBI', s(NS), s(k), s(v), 8, 0, 3, s(v))
        return node(0x102, b)

    def end(name):
        return node(0x103, struct.pack('<II', 0xffffffff, s(name)))
    ns = struct.pack('<II', s('launcher'), s(NS))
    body = node(0x100, ns) + start('favorites', [])
    for i, (pkg, cls) in enumerate(DOCK):
        body += start('favorite', [('className', cls), ('container', '-101'), ('packageName', pkg),
                                   ('screen', str(i)), ('x', str(i)), ('y', '0')]) + end('favorite')
    body += end('favorites') + node(0x101, ns)
    s(filler)
    off, data = [], b''
    for x in strs:
        off.append(len(data))
        data += struct.pack('<H', len(x)) + x.encode('utf-16le') + b'\0\0'
    data += bytes(-len(data) % 4)
    pool = struct.pack('<HHIIIIII', 1, 28, 28 + 4 * len(off) + len(data), len(off), 0, 0, 28 + 4 * len(off), 0)
    pool += struct.pack('<%dI' % len(off), *off) + data
    return struct.pack('<HHI', 3, 8, 8 + len(pool) + len(body)) + pool + body


def odex_edits(raw):
    """mov r, 4 in r6.d.n(Context) and in r6.d.c(), where it is inlined (addresses from the OAT class table)."""
    edits = []
    for at, reg in ((0x46f2c32, 0xbc), (0x46f2c9a, 0xbc), (0x46f33f9, 0xbf), (0x46f3463, 0xbf)):
        assert raw[at:at + 6] == bytes((0x41, reg, 4, 0, 0, 0)), 'unexpected machine code'
        edits.append((at + 2, b'\x05'))
    return edits


def entry(path, raw, edits):
    new = bytearray(raw)
    for at, b in edits:
        new[at:at + len(b)] = b
    return {'path': path, 'sha256': hashlib.sha256(new).hexdigest(),
            'edits': [{'offset': at, 'new': b.hex()} for at, b in edits]}, bytes(new)


def main(apk, odex, out):
    raw = open(apk, 'rb').read()
    z = zipfile.ZipFile(apk)
    edits = []

    def edit(at, b):
        edits.append((at, b))

    def data_at(i):
        n, e = struct.unpack_from('<HH', raw, i.header_offset + 26)
        return i.header_offset + 30 + n + e
    i = z.getinfo(LAYOUT)
    assert i.compress_type == 8 and i.flag_bits & 8
    # the packed size must stay the same: a data descriptor follows the entry
    rnd = random.Random(1)
    for n in range(20000):
        xml = axml(''.join(rnd.choice('0123456789abcdefghijklmnopqrstuv') for _ in range(n % 900)))
        c = zlib.compressobj(9, zlib.DEFLATED, -15)
        packed = c.compress(xml) + c.flush()
        if len(packed) == i.compress_size:
            break
    else:
        raise SystemExit('layout does not fit')
    sizes = struct.pack('<III', zlib.crc32(xml), len(packed), len(xml))
    name = LAYOUT.encode()
    cen = raw.index(name, z.start_dir) - 46
    assert raw[cen:cen + 4] == b'PK\1\2' and struct.unpack_from('<I', raw, cen + 42)[0] == i.header_offset
    edit(data_at(i), packed)
    desc = data_at(i) + len(packed)
    desc += 4 * (raw[desc:desc + 4] == b'PK\7\x08')
    assert struct.unpack_from('<III', raw, desc) == (i.CRC, i.compress_size, i.file_size)
    edit(desc, sizes)
    edit(cen + 16, sizes)
    d = z.getinfo('classes5.dex')
    assert d.compress_type == 0, 'classes5.dex is compressed'
    # const/4 v0, 4 between the two known branches of r6.d.n(Context)
    code = data_at(d) + 0x3537b4 + 16 + 0x12
    assert raw[code:code + 2] == b'\x12\x40' and raw[code + 0x18:code + 0x1a] == b'\x12\x62', 'unexpected code'
    edit(code, b'\x12\x50')
    d = '/system/priv-app/Lawnchair_overseas/'
    e1, new = entry(d + 'Lawnchair_overseas.apk', raw, edits)
    assert zipfile.ZipFile(io.BytesIO(new)).read(LAYOUT) == xml
    raw = open(odex, 'rb').read()
    e2, _ = entry(d + 'oat/x86_64/Lawnchair_overseas.odex', raw, odex_edits(raw))
    with open(out, 'w', newline='\n') as f:
        json.dump([e1, e2], f, indent=1)
        f.write('\n')


if __name__ == '__main__':
    main(*sys.argv[1:])
