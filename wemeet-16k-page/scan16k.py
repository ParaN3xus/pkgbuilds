import struct, os, sys

PAGE = 16384

def check(path):
    try:
        with open(path, 'rb') as f:
            data = f.read(64)
            if data[:4] != b'\x7fELF': return None
            is64 = data[4] == 2
            if not is64: return None
            f.seek(0)
            all_data = f.read()
    except Exception:
        return None
    e_phoff, = struct.unpack_from('<Q', all_data, 0x20)
    e_phentsize, = struct.unpack_from('<H', all_data, 0x36)
    e_phnum, = struct.unpack_from('<H', all_data, 0x38)
    bad = []
    for i in range(e_phnum):
        off = e_phoff + i * e_phentsize
        p_type, p_flags, p_offset, p_vaddr, p_paddr, p_filesz, p_memsz, p_align = struct.unpack_from('<IIQQQQQQ', all_data, off)
        if p_type == 1 and p_filesz > 0:  # PT_LOAD
            if (p_vaddr - p_offset) % PAGE != 0:
                bad.append((i, hex(p_offset), hex(p_vaddr), hex((p_vaddr-p_offset) % PAGE), hex(p_align)))
    return bad if bad else None

roots = sys.argv[1:] or ['/opt/wemeet', '/usr/lib/wemeet']
bad_files = []
for root in roots:
    for dirpath, _, files in os.walk(root):
        for fn in files:
            p = os.path.join(dirpath, fn)
            if os.path.islink(p) or not os.path.isfile(p): continue
            r = check(p)
            if r:
                bad_files.append((p, r))
for p, r in bad_files:
    print('BAD:', p)
    for seg in r: print('   phdr', seg[0], 'off', seg[1], 'vaddr', seg[2], 'delta%16K', seg[3], 'align', seg[4])
print(f'total bad: {len(bad_files)}')
