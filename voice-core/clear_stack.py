import struct
import glob

so_files = glob.glob("/usr/local/lib/python3.12/site-packages/ctranslate2*/**/*.so*", recursive=True)
for p in so_files:
    try:
        with open(p, "r+b") as f:
            data = f.read()
            if not data.startswith(b"\x7fELF"):
                continue
            e_phoff, = struct.unpack_from("<Q", data, 32)
            e_phentsize, = struct.unpack_from("<H", data, 54)
            e_phnum, = struct.unpack_from("<H", data, 56)
            for i in range(e_phnum):
                off = e_phoff + i * e_phentsize
                p_type, p_flags = struct.unpack_from("<II", data, off)
                if p_type == 0x6474e551:  # PT_GNU_STACK
                    p_flags &= ~1  # remove PF_X (executable stack bit)
                    f.seek(off + 4)
                    f.write(struct.pack("<I", p_flags))
                    print(f"Cleared PT_GNU_STACK executable bit on: {p}")
    except Exception as e:
        print(f"Skipping {p}: {e}")

