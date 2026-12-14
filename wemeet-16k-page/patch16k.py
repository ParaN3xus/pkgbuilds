import struct, sys

# Rewrite a 4K-page-layout ELF shared object so every PT_LOAD's file data
# sits at an offset congruent to its vaddr modulo 64K, for 16K-page kernels.
# Only PT_LOAD segments are moved; everything mapped at runtime is inside them.

src, dst = sys.argv[1], sys.argv[2]
data = bytearray(open(src, 'rb').read())

e_phoff, = struct.unpack_from('<Q', data, 0x20)
e_phentsize, = struct.unpack_from('<H', data, 0x36)
e_phnum, = struct.unpack_from('<H', data, 0x38)

phdrs = []
for i in range(e_phnum):
    o = e_phoff + i * e_phentsize
    t, fl, off, vaddr, paddr, filesz, memsz, align = struct.unpack_from('<IIQQQQQQ', data, o)
    phdrs.append([o, t, fl, off, vaddr, paddr, filesz, memsz, align])

ALIGN = 0x10000  # use 64K congruence to satisfy any loader check variant

# sanity: first PT_LOAD must contain the ELF header at offset 0
loads = [p for p in phdrs if p[1] == 1]
assert loads[0][3] == 0, "first PT_LOAD not at file offset 0"

out = bytearray(len(data))
plans = []
prev_end = 0
for p in loads:
    o, t, fl, off, vaddr, paddr, filesz, memsz, align = p
    if filesz == 0:
        continue
    # smallest new offset >= prev_end with new_off % ALIGN == vaddr % ALIGN
    r = vaddr % ALIGN
    k = -((r - prev_end) // ALIGN)  # ceil((prev_end - r) / ALIGN)
    new_off = r + k * ALIGN
    assert new_off >= prev_end and new_off % ALIGN == vaddr % ALIGN, (hex(new_off), hex(vaddr))
    assert new_off + filesz <= len(data), f"segment {hex(off)} does not fit"
    plans.append((off, new_off, filesz, o))
    prev_end = new_off + filesz

# copy segments into new buffer (read from original snapshot first —
# ranges may overlap after shifting, so copy from a frozen copy)
orig = bytes(data)
for off, new_off, filesz, _ in plans:
    out[new_off:new_off+filesz] = orig[off:off+filesz]
# copy leading region before first moved segment (contains ehdr+phdrs+first LOAD)
first_moved = min((p[0] for p in plans), default=len(data))
out[0:first_moved] = orig[0:first_moved]

# update phdrs: p_offset and p_align for PT_LOAD
for off, new_off, filesz, phoff in plans:
    struct.pack_into('<Q', out, phoff + 8, new_off)      # p_offset
    struct.pack_into('<Q', out, phoff + 48, ALIGN)       # p_align
# also raise p_align of unmoved-but-congruent LOADs (phdr #1)
for p in loads:
    if p[6] == 0:  # filesz == 0
        continue
    o, t, fl, off, vaddr, paddr, filesz, memsz, align = p
    cur_align, = struct.unpack_from('<Q', out, o + 48)
    cur_off, = struct.unpack_from('<Q', out, o + 8)
    if cur_align < ALIGN and (vaddr - cur_off) % ALIGN == 0:
        struct.pack_into('<Q', out, o + 48, ALIGN)

# neutralize stale section headers (loader ignores them; tools would be confused)
struct.pack_into('<Q', out, 0x28, 0)  # e_shoff
struct.pack_into('<H', out, 0x3c, 0)  # e_shnum
struct.pack_into('<H', out, 0x3e, 0)  # e_shstrndx

open(dst, 'wb').write(bytes(out))
for off, new_off, filesz, _ in plans:
    print(f'LOAD off {off:#x} -> {new_off:#x} (size {filesz:#x}, shift {new_off-off:+#x})')
print(f'file size: {len(out):#x} (original {len(orig):#x})')
