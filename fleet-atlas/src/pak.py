"""Read-only unencrypted Unreal PAK index reader for text/config resources."""
from pathlib import Path
import hashlib
import struct
import zlib
from iostore import Reader, FormatError


class Pak:
    def __init__(self, path):
        self.path = Path(path)
        with self.path.open("rb") as f:
            f.seek(-min(512, self.path.stat().st_size), 2)
            tail = f.read()
        magic = tail.rfind(b"\xe1\x12\x6f\x5a")
        if magic < 17:
            raise FormatError("Missing PAK footer")
        if tail[magic - 1]:
            raise FormatError("Encrypted PAK index is unsupported")
        r = Reader(tail, magic + 4)
        self.version, offset, size = r.unpack("IQQ")
        index_hash = r.read(20)
        if self.version not in (10, 11, 12):
            raise FormatError(f"Unsupported PAK version {self.version}")
        self.methods = ["None"] + [r.read(32).split(b"\0")[0].decode() for _ in range(5)]
        primary = self._read(offset, size)
        if hashlib.sha1(primary).digest() != index_hash:
            raise FormatError("PAK index SHA1 mismatch")
        r = Reader(primary)
        self.mount = r.string().removeprefix("../../../")
        self.count = r.unpack("I")
        r.read(8)
        if r.unpack("I"):
            r.read(36)
        if not r.unpack("I"):
            raise FormatError("PAK directory index missing")
        dir_offset, dir_size = r.unpack("QQ")
        dir_hash = r.read(20)
        encoded = r.read(r.unpack("I"))
        self.encoded = encoded
        n = r.unpack("I")
        if n:
            raise FormatError("Nonencoded PAK entries unsupported")
        directory = self._read(dir_offset, dir_size)
        if hashlib.sha1(directory).digest() != dir_hash:
            raise FormatError("PAK directory SHA1 mismatch")
        d = Reader(directory)
        self.files = {}
        for _ in range(d.unpack("I")):
            folder = d.string()
            for _ in range(d.unpack("I")):
                name, entry = d.string(), d.unpack("i")
                if entry >= 0:
                    self.files[self.mount.rstrip("/") + "/" + (folder + name).lstrip("/")] = entry
                elif entry != -2147483648:
                    raise FormatError("Nonencoded PAK entry reference")

    def _read(self, offset, length):
        with self.path.open("rb") as f:
            f.seek(offset)
            b = f.read(length)
        if len(b) != length:
            raise FormatError("PAK truncated")
        return b

    def extract(self, entry):
        r = Reader(self.encoded, entry)
        bits = r.unpack("I")
        block_size = r.unpack("I") if bits & 63 == 63 else (bits & 63) << 11
        method = (bits >> 23) & 63
        offset = r.unpack("I" if bits & (1 << 31) else "Q")
        size = r.unpack("I" if bits & (1 << 30) else "Q")
        compressed = r.unpack("I" if bits & (1 << 29) else "Q") if method else size
        if bits & (1 << 22):
            raise FormatError("Encrypted PAK entry unsupported")
        nblocks = (bits >> 6) & 65535
        header_size = 53 + (4 + nblocks * 16 if method else 0)
        pos = offset + header_size
        if not method:
            return self._read(pos, size)
        sizes = [compressed] if nblocks == 1 else [r.unpack("I") for _ in range(nblocks)]
        out = []
        for n in sizes:
            b = self._read(pos, n)
            if self.methods[method] == "Zlib":
                b = zlib.decompress(b)
            else:
                raise FormatError(f"Unsupported PAK compression {self.methods[method]}")
            out.append(b)
            pos += n
        b = b"".join(out)
        if len(b) != size:
            raise FormatError("PAK decompression length mismatch")
        return b
