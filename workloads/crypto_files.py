"""Which files of a container have AES or SHA-2 of their own? For the list of vp/count/functions.py (H6b); a file that is not in it counts as 0.

Usage: crypto_files.py NAME ROOT OUT: looks at every ELF file below ROOT for the constants that such code needs, wherever they
are and whatever the functions are called, copies the files to OUT/<hash> and prints "CRYPTO name path hash kinds".
The constants are looked for as data and, for SHA-2, also inside instructions: the compiler may unroll the loop and load each of
them with lui (Python's _sha2). Not found: AES without tables (bit sliced), and code that only uses the instructions (Zvkned), but
that has code for harts without them next to it.
"""
import hashlib
import os
import pathlib
import re
import shutil
import stat
import struct
import sys
import urllib.parse

# kind: ways to have it; each is a list of patterns that must all be there
MARKS = {
    "AES": [[bytes.fromhex("637c777bf26b6fc53001672bfed7ab76")], *([struct.pack(e + "2I", *pair)] for e in "<>" for pair in ((0xc66363a5, 0xf87c7c84), (0xa56363c6, 0x847c7cf8)))],
    "SHA-256": [*([struct.pack(e + "4I", 0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5)] for e in "<>"),
                [re.compile(rb"[\x37\xb7][\x30-\x3f]\x8a\x42"), re.compile(rb"[\x37\xb7][\x40-\x4f]\x37\x71")]],  # lui rd, 0x428a3; lui rd, 0x71374
    "SHA-512": [[struct.pack(e + "Q", x) for x in (0x428a2f98d728ae22, 0x7137449123ef65cd, 0xb5c0fbcfec4d3b2f)] for e in "<>"],
}


def kinds(data):
    return [k for k, ways in MARKS.items() if any(all(m.search(data) if isinstance(m, re.Pattern) else m in data for m in way) for way in ways)]


if __name__ == "__main__":
    name, root, out = sys.argv[1], sys.argv[2], pathlib.Path(sys.argv[3])
    out.mkdir(exist_ok=True)
    looked = 0
    for d, _, files in os.walk(root):
        for f in files:
            p = pathlib.Path(d, f)
            if not stat.S_ISREG(p.lstat().st_mode):
                continue
            with open(p, "rb") as g:
                if g.read(4) != b"\x7fELF":
                    continue
                data = b"\x7fELF" + g.read()
            looked += 1
            found = kinds(data)
            if found:
                h = hashlib.sha256(data).hexdigest()
                shutil.copyfile(p, out / h)
                print("CRYPTO", name, urllib.parse.quote("/" + str(p.relative_to(root))), h, "+".join(found))
    if not looked:
        sys.exit(f"{name}: no ELF file below {root!r}")
    print("LOOKED", name, looked, "ELF files")
