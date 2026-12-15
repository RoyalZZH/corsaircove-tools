"""Read-only PE helpers for the local Corsair Cove build."""
import bisect
import hashlib
import pathlib
import re
import struct
import sys

ROOT = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "tools"))
import capstone

GAME_ROOT = ROOT.parents[1]
ORIGINAL_SHA256 = "c8d9fea9f172b79a43b226c9a58ff021dcc5ecbcc410c5dca2155b70f4ad5195"
INSTALLED_GAME = GAME_ROOT / "CorsairCove/Binaries/Win64/CorsairCove.exe"
ORIGINAL_BACKUP = GAME_ROOT / "PlayerMaxDice/state" / f"original-{ORIGINAL_SHA256}.exe"
# A rebuild must use the original image even when a previous mod is installed.
# Do not fall back to another image if an existing backup fails verification.
GAME = ORIGINAL_BACKUP if ORIGINAL_BACKUP.exists() else INSTALLED_GAME
data = GAME.read_bytes()
if hashlib.sha256(data).hexdigest() != ORIGINAL_SHA256:
    raise RuntimeError(f"Original game image SHA-256 mismatch: {GAME}")
nt = struct.unpack_from("<I", data, 0x3C)[0]
section_count = struct.unpack_from("<H", data, nt + 6)[0]
optional_size = struct.unpack_from("<H", data, nt + 20)[0]
base = struct.unpack_from("<Q", data, nt + 24 + 24)[0]
sections = []
for i in range(section_count):
    off = nt + 24 + optional_size + i * 40
    name, vs, va, size, raw = struct.unpack_from("<8sIIII", data, off)
    sections.append((name.rstrip(b"\0").decode(), va, raw, size, vs))


def rva(raw):
    for _, va, start, size, _ in sections:
        if start <= raw < start + size:
            return va + raw - start
    raise ValueError(hex(raw))


def raw(va):
    if va >= base:
        va -= base
    for _, start, off, size, _ in sections:
        if start <= va < start + size:
            return off + va - start
    raise ValueError(hex(va))


exception_rva, exception_size = struct.unpack_from("<II", data, nt + 24 + 112 + 3 * 8)
functions = list(struct.iter_unpack("<III", data[raw(exception_rva):raw(exception_rva) + exception_size]))
starts = [f[0] for f in functions]
md = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_64)
md.detail = True


def containing(va):
    if va >= base:
        va -= base
    i = bisect.bisect_right(starts, va) - 1
    if i >= 0 and functions[i][0] <= va < functions[i][1]:
        return functions[i]
    return None


def disasm(va, size=None):
    if va < base:
        va += base
    if size is None:
        f = containing(va)
        if f is None:
            raise ValueError("No function at " + hex(va))
        va = base + f[0]
        size = f[1] - f[0]
    off = raw(va)
    return list(md.disasm(data[off:off + size], va))


def show(va, size=None):
    for i in disasm(va, size):
        print(f"{i.address-base:08x}  {i.bytes.hex(' '):28} {i.mnemonic:8} {i.op_str}")


def pointers(va):
    if va < base:
        va += base
    needle = struct.pack("<Q", va)
    return [base + rva(m.start()) for m in re.finditer(re.escape(needle), data)]


def refs(va):
    """Find rel32 operands; disassemble surrounding bytes to exclude false matches."""
    if va >= base:
        va -= base
    result = []
    for name, sec_va, sec_raw, size, _ in sections:
        if name != ".text":
            continue
        chunk = data[sec_raw:sec_raw + size]
        # Restrict search by the high byte of target - next-RIP.
        for high in range(256):
            min_pos = va - sec_va - 4 - ((high + 1) << 24)
            max_pos = va - sec_va - 4 - (high << 24)
            for shift in (0, 1 << 32, -(1 << 32)):
                lo, hi = max(0, min_pos + shift), min(size - 3, max_pos + shift + 1)
                if lo >= hi:
                    continue
                for m in re.finditer(bytes([high]), chunk[lo + 3:hi + 3]):
                    pos = lo + m.start()
                    rel = struct.unpack_from("<i", chunk, pos)[0]
                    if sec_va + pos + 4 + rel == va:
                        result.append(base + sec_va + pos)
    return sorted(set(result))


if __name__ == "__main__":
    print("image base", hex(base), "functions", len(functions))
    if len(sys.argv) == 1:
        for s in sections:
            print(s)
    elif sys.argv[1] == "disasm":
        show(int(sys.argv[2], 0), int(sys.argv[3], 0) if len(sys.argv) > 3 else None)
    elif sys.argv[1] in ("refs", "pointers"):
        target = int(sys.argv[2], 0)
        for p in (refs(target) if sys.argv[1] == "refs" else pointers(target)):
            print(hex(p - base), "function", containing(p))
