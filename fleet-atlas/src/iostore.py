"""Read-only Unreal IoStore index and uncompressed package reader.

Binary layout reference: FabianFG/CUE4Parse, UE4/IO/Objects.  No game writes.
Unknown versions/compression fail explicitly instead of returning guessed data.
"""
from __future__ import annotations
import hashlib
import struct
import zlib
from pathlib import Path


class FormatError(ValueError):
    pass


class Reader:
    def __init__(self, data: bytes, pos: int = 0):
        self.data, self.pos = data, pos

    def read(self, n):
        if n < 0 or self.pos + n > len(self.data):
            raise FormatError(f"Read past end at {self.pos:#x}: {n}")
        value = self.data[self.pos:self.pos + n]
        self.pos += n
        return value

    def unpack(self, fmt):
        fmt = "<" + fmt
        value = struct.unpack(fmt, self.read(struct.calcsize(fmt)))
        return value[0] if len(value) == 1 else value

    def string(self):
        n = self.unpack("i")
        if abs(n) > 10_000_000:
            raise FormatError(f"Invalid string length {n}")
        if n == 0:
            return ""
        return self.read(n).rstrip(b"\0").decode("utf-8") if n > 0 else self.read(-n * 2).decode("utf-16le").rstrip("\0")


class IoStore:
    def __init__(self, path):
        self.path = Path(path)
        self.data = self.path.read_bytes()
        r = Reader(self.data)
        if r.read(16) != b"-==--==--==--==-":
            raise FormatError(f"Invalid IoStore header: {path}")
        self.version = r.unpack("B")
        r.read(3)
        (header_size, entry_count, block_count, block_size, methods_count,
         methods_length, self.compression_block_size, directory_size,
         self.partition_count) = r.unpack("9I")
        self.container_id = r.unpack("Q")
        self.encryption_guid = r.read(16).hex()
        self.flags = r.unpack("B")
        r.read(3)
        seeds_count = r.unpack("I")
        self.partition_size = r.unpack("Q")
        overflow_count = r.unpack("I")
        if self.version not in range(3, 9):
            raise FormatError(f"Unsupported IoStore version {self.version}")
        if self.flags & 2:
            raise FormatError("Encrypted game containers are not supported")
        r.pos = header_size
        self.chunk_ids = [r.read(12) for _ in range(entry_count)]
        self.offset_lengths = [(int.from_bytes(r.read(5), "big"), int.from_bytes(r.read(5), "big"))
                               for _ in range(entry_count)]
        r.read(seeds_count * 4 + overflow_count * 4)
        if block_size != 12:
            raise FormatError(f"Unsupported block record size {block_size}")
        self.blocks = [(int.from_bytes(r.read(5), "little"),
                        int.from_bytes(r.read(3), "little"),
                        int.from_bytes(r.read(3), "little"), r.unpack("B"))
                       for _ in range(block_count)]
        self.methods = ["None"] + [r.read(methods_length).split(b"\0")[0].decode("ascii")
                                  for _ in range(methods_count)]
        if self.flags & 4:
            n = r.unpack("I")
            r.read(n * 2 + block_count * 20)
        self.files = {}
        if directory_size:
            self._directory(r.read(directory_size))

    def _directory(self, data):
        r = Reader(data)
        self.mount_point = r.string()
        directories = [r.unpack("4I") for _ in range(r.unpack("I"))]
        files = [r.unpack("3I") for _ in range(r.unpack("I"))]
        strings = [r.string() for _ in range(r.unpack("I"))]
        nil = 0xFFFFFFFF

        def walk(index, base):
            name, child, sibling, first = directories[index]
            current = base + (strings[name] + "/" if name != nil else "")
            f = first
            while f != nil:
                name_id, f_next, chunk = files[f]
                self.files[(current + strings[name_id]).removeprefix("../../../")] = chunk
                f = f_next
            c = child
            while c != nil:
                walk(c, current)
                c = directories[c][2]
        if directories:
            walk(0, self.mount_point)

    def extract(self, chunk_index):
        offset, length = self.offset_lengths[chunk_index]
        first = offset // self.compression_block_size
        last = (offset + length - 1) // self.compression_block_size
        pieces = []
        for b in range(first, last + 1):
            physical, size, uncompressed, method = self.blocks[b]
            partition = physical // self.partition_size
            path = self.path.with_suffix(".ucas") if partition == 0 else self.path.with_name(self.path.stem + f"_s{partition}.ucas")
            with path.open("rb") as stream:
                stream.seek(physical % self.partition_size)
                block = stream.read(size)
            if len(block) != size:
                raise FormatError(f"Truncated container {path.name}")
            name = self.methods[method]
            if name == "Zlib":
                block = zlib.decompress(block)
            elif name != "None":
                raise FormatError(f"Unsupported compression {name} in {path.name}")
            if len(block) != uncompressed:
                raise FormatError("Decompressed block length mismatch")
            pieces.append(block)
        joined = b"".join(pieces)
        start = offset % self.compression_block_size
        return joined[start:start + length]

    def evidence(self, chunk_index):
        return {"container": self.path.name, "container_sha256": hashlib.sha256(self.data).hexdigest(),
                "chunk_index": chunk_index, "chunk_id": self.chunk_ids[chunk_index].hex(),
                "logical_offset": self.offset_lengths[chunk_index][0],
                "length": self.offset_lengths[chunk_index][1]}


def index_game(game_dir):
    folder = Path(game_dir) / "CorsairCove" / "Content" / "Paks"
    containers = [IoStore(p) for p in sorted(folder.glob("*.utoc"))]
    result = {}
    for c in containers:
        for path, index in c.files.items():
            # Fail closed on ambiguous duplicate assets; do not pick an arbitrary patch.
            if path in result:
                old_c, old_i = result[path]
                if old_c.extract(old_i) != c.extract(index):
                    raise FormatError(f"Conflicting asset versions: {path}")
            result[path] = (c, index)
    return result, containers


if __name__ == "__main__":
    import json
    import sys
    files, containers = index_game(sys.argv[1])
    output = Path(sys.argv[2])
    output.write_text(json.dumps({"files": sorted(files), "containers": [
        {"name": c.path.name, "version": c.version, "methods": c.methods, "files": len(c.files)}
        for c in containers]}, indent=2), encoding="utf-8")
    print(f"Indexed {len(files)} assets in {len(containers)} containers -> {output}")
