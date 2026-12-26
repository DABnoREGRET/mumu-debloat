"""Build a minimal zero-dependency PE32+ x64 sentry.dll stub exporting all 169 sentry_* symbols.

Usage:
    python3 src/build_sentry_stub.py /mnt/h/MuMuPlayer/nx_main/sentry.dll /mnt/h/MumuSetup/debloat/sentry_stub.dll
"""
import mmap
import os
import struct
import sys

STRING_EXPORTS = {
    'sentry_value_as_string',
    'sentry_sdk_name',
    'sentry_sdk_version',
    'sentry_sdk_user_agent',
    'sentry_options_get_dsn',
    'sentry_options_get_release',
    'sentry_options_get_environment',
    'sentry_options_get_dist',
    'sentry_options_get_http_proxy',
    'sentry_options_get_ca_certs',
}


def read_export_names(dll_path):
    with open(dll_path, 'rb') as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as mm:
        pe, = struct.unpack_from('<I', mm, 60)
        num_sec, = struct.unpack_from('<H', mm, pe + 6)
        opt_sz, = struct.unpack_from('<H', mm, pe + 20)
        opt = pe + 24
        exp_rva, _ = struct.unpack_from('<II', mm, opt + 112)
        secs = []
        so = opt + opt_sz
        for _ in range(num_sec):
            vsz, va, rsz, raw = struct.unpack_from('<IIII', mm, so + 8)
            secs.append((va, vsz, raw, rsz))
            so += 40

        def rva_to_off(rva):
            for va, vsz, raw, rsz in secs:
                if va <= rva < va + max(vsz, rsz):
                    return raw + (rva - va)
            raise ValueError(f'RVA {hex(rva)} not found')

        eo = rva_to_off(exp_rva)
        _, _, _, _, _, _, nnames, _, n_rva, _ = struct.unpack_from('<IIIIIIIIII', mm, eo)
        names = []
        no = rva_to_off(n_rva)
        for i in range(nnames):
            srva, = struct.unpack_from('<I', mm, no + i * 4)
            so2 = rva_to_off(srva)
            names.append(mm[so2:mm.find(b'\x00', so2)].decode('ascii'))
        return sorted(set(names))


def align_up(val, align):
    return (val + align - 1) & ~(align - 1)


def pe_checksum(d):
    pe, = struct.unpack_from('<I', d, 60)
    d[pe + 88:pe + 92] = bytes(4)
    n = len(d) // 4
    s = sum(memoryview(d)[:n * 4].cast('I')) + int.from_bytes(d[n * 4:], 'little')
    s = sum((s >> 16 * i) & 0xffff for i in range(6))
    while s >> 16:
        s = (s & 0xffff) + (s >> 16)
    d[pe + 88:pe + 92] = struct.pack('<I', s + len(d))


def build_stub(export_names, out_path):
    names = sorted(export_names)
    n = len(names)
    dll_name = b'sentry.dll\x00'

    FILE_ALIGN = 0x200
    SECT_ALIGN = 0x1000
    IMAGE_BASE = 0x180000000
    HDR_SIZE = 0x200

    # .text at RVA 0x1000, file offset 0x200
    TEXT_RVA = 0x1000
    text = bytearray(0x40)
    # 0x1000: DllMain -> mov eax, 1; ret
    text[0x00:0x06] = b'\xb8\x01\x00\x00\x00\xc3'
    # 0x1010: stub_zero -> xor eax, eax; ret
    text[0x10:0x13] = b'\x31\xc0\xc3'
    # 0x1020: stub_empty_str -> lea rax, [rip + 0xfd9]; ret (0x1027 + 0xfd9 == 0x2000)
    text[0x20:0x28] = b'\x48\x8d\x05\xd9\x0f\x00\x00\xc3'
    text_vsize = len(text)
    text_raw_size = align_up(text_vsize, FILE_ALIGN)
    text_padded = text + bytes(text_raw_size - text_vsize)

    # .rdata at RVA 0x2000, file offset 0x200 + text_raw_size
    RDATA_RVA = 0x2000
    rdata = bytearray()
    # 0x2000: empty string "" (16-byte aligned slot)
    rdata += b'\x00' * 0x10
    # 0x2010: IMAGE_EXPORT_DIRECTORY (40 bytes)
    exp_dir_off = len(rdata)
    exp_dir_rva = RDATA_RVA + exp_dir_off
    rdata += bytes(40)

    # AddressOfFunctions (n * 4)
    aof_rva = RDATA_RVA + len(rdata)
    for nm in names:
        fn_rva = (TEXT_RVA + 0x20) if nm in STRING_EXPORTS else (TEXT_RVA + 0x10)
        rdata += struct.pack('<I', fn_rva)

    # AddressOfNames (n * 4)
    aon_rva = RDATA_RVA + len(rdata)
    aon_pos = len(rdata)
    rdata += bytes(n * 4)

    # AddressOfNameOrdinals (n * 2)
    aoo_rva = RDATA_RVA + len(rdata)
    for i in range(n):
        rdata += struct.pack('<H', i)

    # DLL Name
    dll_name_rva = RDATA_RVA + len(rdata)
    rdata += dll_name

    # Export name strings
    for i, nm in enumerate(names):
        srva = RDATA_RVA + len(rdata)
        struct.pack_into('<I', rdata, aon_pos + i * 4, srva)
        rdata += nm.encode('ascii') + b'\x00'

    # Fill IMAGE_EXPORT_DIRECTORY
    struct.pack_into(
        '<IIIIIIIIII',
        rdata, exp_dir_off,
        0,              # Characteristics
        0,              # TimeDateStamp
        0,              # MajorVersion / MinorVersion
        dll_name_rva,   # Name
        1,              # Base
        n,              # NumberOfFunctions
        n,              # NumberOfNames
        aof_rva,        # AddressOfFunctions
        aon_rva,        # AddressOfNames
        aoo_rva,        # AddressOfNameOrdinals
    )

    rdata_vsize = len(rdata)
    rdata_raw_size = align_up(rdata_vsize, FILE_ALIGN)
    rdata_padded = rdata + bytes(rdata_raw_size - rdata_vsize)

    SIZE_OF_IMAGE = align_up(RDATA_RVA + rdata_vsize, SECT_ALIGN)

    # Build DOS + PE32+ headers
    hdr = bytearray(HDR_SIZE)
    hdr[0:2] = b'MZ'
    struct.pack_into('<I', hdr, 0x3c, 0x40)

    pe_off = 0x40
    hdr[pe_off:pe_off + 4] = b'PE\x00\x00'
    # COFF File Header (20 bytes)
    struct.pack_into(
        '<HHIIIHH', hdr, pe_off + 4,
        0x8664,         # Machine: AMD64
        2,              # NumberOfSections: .text, .rdata
        0,              # TimeDateStamp
        0,              # PointerToSymbolTable
        0,              # NumberOfSymbols
        0xF0,           # SizeOfOptionalHeader (PE32+ = 240)
        0x2022,         # Characteristics: EXECUTABLE_IMAGE | LARGE_ADDRESS_AWARE | DLL
    )

    # Optional Header PE32+ (240 bytes)
    opt = pe_off + 24
    struct.pack_into(
        '<HBBIIIIIQIIHHHHHHIIIIHHQQQQII', hdr, opt,
        0x20b,          # Magic: PE32+
        14, 0,          # LinkerVersion
        text_raw_size,  # SizeOfCode
        rdata_raw_size, # SizeOfInitializedData
        0,              # SizeOfUninitializedData
        TEXT_RVA,       # AddressOfEntryPoint (DllMain)
        TEXT_RVA,       # BaseOfCode
        IMAGE_BASE,     # ImageBase
        SECT_ALIGN,     # SectionAlignment
        FILE_ALIGN,     # FileAlignment
        6, 0,           # OSVersion
        0, 0,           # ImageVersion
        6, 0,           # SubsystemVersion
        0,              # Win32VersionValue
        SIZE_OF_IMAGE,  # SizeOfImage
        HDR_SIZE,       # SizeOfHeaders
        0,              # CheckSum (filled below)
        2,              # Subsystem: WINDOWS_GUI
        0x0160,         # DllCharacteristics: HIGH_ENTROPY_VA | DYNAMIC_BASE | NX_COMPAT
        0x100000,       # SizeOfStackReserve
        0x1000,         # SizeOfStackCommit
        0x100000,       # SizeOfHeapReserve
        0x1000,         # SizeOfHeapCommit
        0,              # LoaderFlags
        16,             # NumberOfRvaAndSizes
    )
    # DataDirectory[0]: Export Directory
    struct.pack_into('<II', hdr, opt + 112, exp_dir_rva, rdata_vsize - exp_dir_off)

    # Section headers
    sec = opt + 0xF0
    text_raw_off = HDR_SIZE
    rdata_raw_off = HDR_SIZE + text_raw_size
    struct.pack_into(
        '<8sIIIIIIHHI', hdr, sec,
        b'.text\x00\x00\x00',
        text_vsize, TEXT_RVA, text_raw_size, text_raw_off,
        0, 0, 0, 0,
        0x60000020,     # CODE | EXECUTE | READ
    )
    struct.pack_into(
        '<8sIIIIIIHHI', hdr, sec + 40,
        b'.rdata\x00\x00',
        rdata_vsize, RDATA_RVA, rdata_raw_size, rdata_raw_off,
        0, 0, 0, 0,
        0x40000040,     # INITIALIZED_DATA | READ
    )

    out = bytearray(hdr) + text_padded + rdata_padded
    pe_checksum(out)
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    with open(out_path, 'wb') as f:
        f.write(out)
    print(f'Wrote {out_path}: {len(out)} bytes, {n} exports')


if __name__ == '__main__':
    if len(sys.argv) != 3:
        print('Usage: build_sentry_stub.py <stock_sentry.dll> <out_stub.dll>', file=sys.stderr)
        sys.exit(2)
    names = read_export_names(sys.argv[1])
    build_stub(names, sys.argv[2])
