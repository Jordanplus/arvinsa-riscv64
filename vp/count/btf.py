"""Where the kernel of an Image keeps the fields of its structures, from the BTF type data that it carries.
Format: Documentation/bpf/btf.rst of Linux."""
import struct

HEADER = struct.pack("<HBBI", 0xEB9F, 1, 0, 24)
# size of what follows the 12 bytes of a type: (fixed, for each of the vlen members)
EXTRA = {1: (4, 0), 3: (12, 0), 4: (0, 12), 5: (0, 12), 6: (0, 8), 13: (0, 8), 14: (4, 0), 15: (0, 12), 17: (4, 0), 19: (0, 12)}
STRUCT = 4


def offsets(image, fields):
    """{"struct.field": offset in bytes}; ValueError unless each is there exactly once"""
    found = {f: set() for f in fields}
    structs = {f.split(".")[0] for f in fields}
    start = -1
    while (start := image.find(HEADER, start + 1)) >= 0:
        type_off, type_len, str_off, str_len = struct.unpack_from("<4I", image, start + 8)
        types, strings = start + 24 + type_off, start + 24 + str_off
        if type_len < 1 << 20 or strings + str_len > len(image):  # that of a module or a chance match, not that of the kernel
            continue

        def name(at):
            return image[strings + at:image.index(b"\0", strings + at)].decode()
        at = types
        while at < types + type_len:
            n, info, _ = struct.unpack_from("<3I", image, at)
            kind, vlen, flag = info >> 24 & 31, info & 0xFFFF, info >> 31
            at += 12
            if kind == STRUCT and n and (s := name(n)) in structs:
                for i in range(vlen):
                    m, _, bits = struct.unpack_from("<3I", image, at + 12 * i)
                    if (f := f"{s}.{name(m)}") in found:
                        found[f].add((bits & 0xFFFFFF if flag else bits) / 8)
            fixed, each = EXTRA.get(kind, (0, 0))
            at += fixed + each * vlen
    bad = {f: sorted(v) for f, v in found.items() if len(v) != 1 or min(v) % 1}
    if bad:
        raise ValueError(f"offsets in the BTF of the kernel, not one whole number of bytes for each: {bad}")
    return {f: int(min(v)) for f, v in found.items()}
