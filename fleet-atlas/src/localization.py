"""Chinese and original string tables read from the installed game's PAK."""
import csv
import io
import struct
from pathlib import Path
from iostore import Reader, FormatError
from pak import Pak


def read_locres(data):
    r = Reader(data)
    if r.read(16) != struct.pack("<4I", 0x7574140E, 0xFC034A67, 0x9D90154A, 0x1B7F37C3):
        raise FormatError("Unknown localization magic")
    version = r.unpack("B")
    if version not in (2, 3):
        raise FormatError(f"Unknown localization version {version}")
    string_offset = r.unpack("Q")
    s = Reader(data, string_offset)
    strings = []
    for _ in range(s.unpack("I")):
        strings.append(s.string())
        s.read(4)
    entry_count = r.unpack("I")
    result = {}
    for _ in range(r.unpack("I")):
        r.read(4)
        namespace = r.string()
        for _ in range(r.unpack("I")):
            r.read(4)
            key = r.string()
            source_hash, index = r.unpack("II")
            if index >= len(strings):
                raise FormatError("Localization string index invalid")
            result[(namespace, key)] = strings[index]
    if len(result) != entry_count:
        raise FormatError("Localization entry count mismatch")
    return result


class Localization:
    def __init__(self, game_dir):
        self.chinese = {}
        self.english = {}
        self.sources = []
        for path in sorted((Path(game_dir) / "CorsairCove/Content/Paks").glob("*.pak")):
            if path.stat().st_size < 1000:
                continue
            pak = Pak(path)
            for name, entry in pak.files.items():
                if name.endswith("/zh-Hans/CoveGame.locres"):
                    self.chinese.update(read_locres(pak.extract(entry)))
                    self.sources.append({"container": path.name, "path": name})
                elif "/StringTables/" in name and name.endswith(".csv"):
                    table = Path(name).stem
                    data = pak.extract(entry).decode("utf-8-sig")
                    for row in csv.DictReader(io.StringIO(data)):
                        if "Key" in row and "SourceString" in row:
                            self.english[(table, row["Key"])] = row["SourceString"]

    def text(self, value, english=False):
        if isinstance(value, str):
            return value
        if not isinstance(value, dict):
            return ""
        key = (value.get("table", value.get("namespace", "")), value.get("key", ""))
        return (self.english if english else self.chinese).get(
            key, self.english.get(key, value.get("source", value.get("key", ""))))
