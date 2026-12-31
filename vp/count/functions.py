#!/usr/bin/env python3
"""functions: the list that makes count.c count the instructions inside some functions of a program or library (H6b in docs/workloads.md).

A page of code is in memory as it is in the file, wherever the kernel puts it. So count.c finds functions by the content of the page,
and needs no address. A line of the list: hash of the page, first and last byte in it, group (1, 2, ...).

Usage: functions.py OUT [GROUP...] -- FILE[=SYMBOLS]...    (GROUP: a regular expression for the whole name of a function, without
any: those of CRYPTO; SYMBOLS: the file with the symbols, if FILE has none)
Prints what is in the list. Fails if an expression (of CRYPTO: of NEEDED) finds nothing in one of the files, or if the symbols are of another build.
Take FILE from the image that runs, and name every file there that has such functions: programs may bring their own OpenSSL, as the riscv64
binary of Node.js does. What another version or a file that is not named does counts as 0, without an error.

A function reaches to the next one, whatever its size in the symbol table: assembly in OpenSSL has functions of size 0 (AES_encrypt)
and functions that go on at a label behind their end (rv64i_zvkned_encrypt).
"""
import pathlib
import re
import struct
import subprocess
import sys

# H6b: the functions that do the arithmetic, in OpenSSL 3.5 and Nettle 3.10; not the layers above them (EVP, providers, TLS)
CRYPTO = [
    # AES, the block cipher in the direction that GCM uses, and its key. Other modes and the random generator of OpenSSL use it too.
    r"AES_encrypt|AES_set_encrypt_key|rv64i_zkne_(encrypt|set_encrypt_key)|rv64i_zvkned_(encrypt|set_encrypt_key)"
    r"|_nettle_aes_(encrypt|set_key)|nettle_aes(128|192|256)?_(encrypt|set_encrypt_key)",
    # The rest of GCM: counter mode and GHASH, and the assembly that does all of AES-GCM at once
    r"CRYPTO_gcm128_\w+|(ossl_)?gcm_(init|gmult|ghash)_(4bit|rv64i_\w+)|rv64i_zvkb_zvkned_ctr32_encrypt_blocks|ctr32_encrypt_blocks_\d+"
    r"|rv64i_zvkb_zvkg_zvkned_aes_gcm_(en|de)crypt|aes_gcm_(enc|dec)_blocks_\d+|_nettle_ctr_crypt16|nettle_ctr_crypt|ctr_fill(16)?"
    r"|_nettle_ghash_\w+|nettle_gcm_(aes(128|192|256)?_)?(set_key|set_iv|update|encrypt|decrypt|digest)|gcm_(fill|hash)|(nettle_)?memxor\w*",
    # SHA-2: the compression functions
    r"sha(256|512)_block_data_order\w*|_nettle_sha(256|512)_compress(_n)?",
]
# What runs at the level `server`. If a file has not all four, its functions have other names, and CRYPTO must be looked at again.
NEEDED = [r"AES_encrypt|_nettle_aes_encrypt", r"gcm_ghash_4bit|_nettle_ghash_update",
          r"sha256_block_data_order(_c)?|_nettle_sha256_compress_n", r"sha512_block_data_order(_c)?|_nettle_sha512_compress"]
READELF = next(p for p in pathlib.Path(__file__).resolve().parents if (p / ".tools").is_dir()) / ".tools/riscv64-elf-gcc/bin/riscv64-elf-readelf"  # neg_count.py runs copies in build/
PAGE = 4096


def fnv(page):
    h = 0xcbf29ce484222325
    for word in struct.unpack("<512Q", page):
        h = (h ^ word) * 0x100000001b3 % (1 << 64)
    return h


def code(elf):
    """[(address, offset in the file, size)] of the segments that can be executed"""
    if elf[:6] != b"\x7fELF\2\1":
        raise ValueError("not a 64 bit little endian ELF file")
    at, size, n = struct.unpack_from("<Q", elf, 32)[0], *struct.unpack_from("<2H", elf, 54)
    parts = [struct.unpack_from("<2I6Q", elf, at + i * size) for i in range(n)]
    return [(vaddr, offset, filesz) for kind, flags, offset, vaddr, _, filesz, *_ in parts if kind == 1 and flags & 1]


def build(file):
    return re.findall(r"Build ID: (\w+)", subprocess.run([READELF, "-n", file], capture_output=True, text=True, check=True).stdout)


def listed(groups, needed, files):
    """(lines of the list, [(file, group, name, bytes)])"""
    lines, found = set(), []
    for file, symbols in files:
        if file != symbols and (not build(file) or build(file) != build(symbols)):
            raise ValueError(f"{symbols} is not of the build of {file}")
        elf = pathlib.Path(file).read_bytes()
        table = subprocess.run([READELF, "-sW", symbols], capture_output=True, text=True, check=True).stdout
        names = {(int(a, 16), name) for a, name in re.findall(r"^ *\d+: (\w+) +\w+ FUNC +\w+ +\w+ +\d+ ([^\s@]+)", table, re.M)}
        starts = sorted({a for a, _ in names})
        after = dict(zip(starts, starts[1:]))
        for start, name in sorted(names):
            for g, expression in enumerate(groups, 1):
                if not re.fullmatch(expression, name):
                    continue
                offset, end = next((o + start - v, min(after.get(start, v + n), v + n)) for v, o, n in code(elf) if v <= start < v + n)
                found.append((file, g, name, end - start))
                for page in range(offset // PAGE, (offset + end - start - 1) // PAGE + 1):
                    content = elf[page * PAGE:(page + 1) * PAGE].ljust(PAGE, b"\0")
                    first, last = max(offset - page * PAGE, 0), min(offset + end - start - page * PAGE, PAGE) - 1
                    lines.add((fnv(content), first, last, g))
    missing = [(f, e) for f, _ in files for e in needed if not any(x[0] == f and re.fullmatch(e, x[2]) for x in found)]
    if missing:
        raise ValueError(f"no function for {missing}")
    return [f"{h:#x} {a} {b} {g}\n" for h, a, b, g in sorted(lines)], found


if __name__ == "__main__":
    split = sys.argv.index("--")
    try:
        groups = sys.argv[2:split]
        lines, found = listed(groups or CRYPTO, groups or NEEDED, [(f.split("=")[0], f.split("=")[-1]) for f in sys.argv[split + 1:]])
    except (ValueError, StopIteration, OSError) as e:
        sys.exit(f"functions: {e or 'a function is outside the code of the file'}")
    pathlib.Path(sys.argv[1]).write_text("".join(lines))
    for x in found:
        print(*x)
