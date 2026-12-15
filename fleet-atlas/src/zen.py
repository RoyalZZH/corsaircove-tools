"""Strict read-only parser for the game's UE5 Zen data assets."""
from __future__ import annotations
import struct
from iostore import Reader, FormatError


def name_batch(r):
    count = r.unpack("i")
    if not 0 <= count <= 2000000:
        raise FormatError(f"Invalid name count {count}")
    if count == 0:
        return []
    size = r.unpack("I")
    r.read(8 + count * 8)
    headers = [r.read(2) for _ in range(count)]
    names = []
    start = r.pos
    for a, b in headers:
        n = ((a & 127) << 8) | b
        names.append(r.read(n * (2 if a & 128 else 1)).decode("utf-16le" if a & 128 else "utf-8"))
    if r.pos - start != size:
        raise FormatError("Name batch size mismatch")
    return names


def mapped_name(names, index, number=0):
    name = names[index & 0x3FFFFFFF]
    return name if not number else name + "_" + str(number - 1)


def global_objects(container):
    candidates = [(i, c) for i, c in enumerate(container.chunk_ids) if c[-1] == 5]
    if len(candidates) != 1:
        raise FormatError("Expected one global ScriptObjects chunk")
    r = Reader(container.extract(candidates[0][0]))
    names = name_batch(r)
    count = r.unpack("i")
    objects = {}
    for _ in range(count):
        name_i, number, global_i, outer_i, cdo_i = r.unpack("IIQQQ")
        objects[global_i] = {"name": mapped_name(names, name_i, number),
                             "outer": outer_i, "cdo_class": cdo_i}
    return objects


class ZenPackage:
    def __init__(self, data, globals=None):
        self.data, self.globals = data, globals or {}
        r = Reader(data)
        (versioned, self.header_size, name_i, name_n, self.flags, self.cooked_header_size,
         public_offset, import_offset, export_offset, bundle_offset,
         dependency_offset, dep_entries, imported_names_offset) = r.unpack("13I")
        if versioned:
            raise FormatError("Versioned Zen packages are not supported by this importer")
        cell_import, cell_export = r.unpack("II")
        self.names = name_batch(r)
        self.name = mapped_name(self.names, name_i, name_n)
        r.pos = imported_names_offset
        self.imported_names = name_batch(r)
        r.pos = public_offset
        self.public_hashes = [r.unpack("Q") for _ in range((import_offset - public_offset) // 8)]
        self.imports = [r.unpack("Q") for _ in range((export_offset - import_offset) // 8)]
        self.exports = []
        if (bundle_offset - export_offset) % 72:
            raise FormatError("Unrecognized Zen export layout")
        r.pos = export_offset
        for i in range((bundle_offset - export_offset) // 72):
            start = r.pos
            offset, size, ni, nn, outer, cls, sup, template, phash, flags = r.unpack("QQIIQQQQQI")
            r.pos = start + 72
            self.exports.append({"index": i, "offset": self.header_size + offset,
                                 "size": size, "name": mapped_name(self.names, ni, nn),
                                 "class_index": cls, "class": self.object_index(cls),
                                 "super_index": sup, "template_index": template,
                                 "outer_index": outer, "public_hash": phash, "flags": flags})

    def object_index(self, index):
        if index == 0xFFFFFFFFFFFFFFFF:
            return None
        kind = index >> 62
        if kind == 1:
            return self.globals.get(index, {}).get("name", f"script:{index:016x}")
        if kind == 2:
            package_index = (index & ((1 << 62) - 1)) >> 32
            if package_index >= len(self.imported_names):
                raise FormatError("Invalid package import index")
            return self.imported_names[package_index]
        if kind == 0:
            return f"export:{index}"
        raise FormatError(f"Invalid object index {index:#x}")

    def package_index(self, value):
        if value == 0:
            return None
        if value < 0:
            return self.object_index(self.imports[-value - 1])
        return self.name + "#" + str(value - 1)

    def summary(self):
        return {"name": self.name, "names": self.names, "imported_names": self.imported_names,
                "exports": self.exports}


def unversioned_header(r):
    fragments = []
    zeros = 0
    while True:
        word = r.unpack("H")
        skip, has_zero, count = word & 127, bool(word & 128), word >> 9
        fragments.append((skip, has_zero, count))
        if has_zero:
            zeros += count
        if word & 256:
            break
        if len(fragments) > 10000:
            raise FormatError("Unversioned header too long")
    zero_size = 1 if zeros <= 8 else 2 if zeros <= 16 else ((zeros + 31) // 32) * 4
    mask = int.from_bytes(r.read(zero_size), "little") if zeros else 0
    props = []
    index, zi = 0, 0
    for skip, has_zero, count in fragments:
        index += skip
        for _ in range(count):
            is_zero = bool(mask & (1 << zi)) if has_zero else False
            props.append((index, is_zero))
            zi += int(has_zero)
            index += 1
    return props


class PropertyDecoder:
    def __init__(self, schema, package):
        self.schema, self.package = schema, package

    def zero(self, prop):
        t = prop["type"]
        if t in ("Array", "Set"):
            return []
        if t in ("Map", "Struct"):
            return {}
        if t in ("Object", "Class", "SoftObject", "SoftClass", "WeakObject", "LazyObject"):
            return None
        if t in ("Text", "Name", "Str"):
            return ""
        if t == "Bool":
            return False
        return 0

    def fields(self, r, cls, trace=False):
        header = unversioned_header(r)
        if cls not in self.schema:
            if not header:
                return ({}, {}) if trace else {}
            raise FormatError(f"Missing reflected schema {cls}")
        props = [(p, ai) for p in self.schema[cls]["properties"] for ai in range(p.get("array_dim", 1))]
        result, evidence = {}, {}
        for index, zero in header:
            if index >= len(props):
                raise FormatError(f"Property index {index} outside {cls} ({len(props)})")
            p, ai = props[index]
            start = r.pos
            try:
                val = self.zero(p) if zero else self.value(r, p)
            except Exception as exc:
                raise FormatError(f"{cls}.{p['name']}[{index}] at {start:#x}: {exc}") from exc
            if p.get("array_dim", 1) > 1:
                result.setdefault(p["name"], {})[str(ai)] = val
            else:
                result[p["name"]] = val
            label = p["name"] + (f"[{ai}]" if p.get("array_dim", 1) > 1 else "")
            evidence[label] = {"property_index": index, "offset": start,
                               "length": r.pos-start, "zero": zero}
        return (result, evidence) if trace else result

    def name(self, r):
        return mapped_name(self.package.names, *r.unpack("II"))

    def text(self, r):
        flags, history = r.unpack("Ib")
        if history == -1:
            # FTextHistory_None has a serialized invariant string if present.
            has = r.unpack("I")
            return {"source": r.string() if has else ""}
        if history == 0:
            return {"namespace": r.string(), "key": r.string(), "source": r.string()}
        if history == 11:
            return {"table": self.name(r), "key": r.string()}
        raise FormatError(f"Unsupported FText history {history}")

    def value(self, r, p, container=False):
        t = p["type"]
        if container and (t == "Enum" or (t == "Byte" and p.get("target"))):
            return self.name(r)
        fmt = {"Byte":"B", "Int8":"b", "Int16":"h", "Int":"i", "Int64":"q",
               "UInt16":"H", "UInt32":"I", "UInt64":"Q", "Float":"f", "Double":"d",
               "LargeWorldCoordinatesReal":"d"}
        if t in fmt:
            return r.unpack(fmt[t])
        if t == "Bool":
            v = r.unpack("B")
            if v not in (0, 1):
                raise FormatError(f"Invalid bool {v}")
            return bool(v)
        if t in ("Object", "Class", "WeakObject", "LazyObject", "Interface"):
            return self.package.package_index(r.unpack("i"))
        if t == "Enum":
            v = self.value(r, p.get("underlying", {"type":"Byte"}))
            return v
        if t == "Name":
            return self.name(r)
        if t == "Str":
            return r.string()
        if t == "Text":
            return self.text(r)
        if t in ("SoftObject", "SoftClass"):
            package, asset = self.name(r), self.name(r)
            sub = r.string()
            return package + ("." + asset if asset != "None" else "") + (":" + sub if sub else "")
        if t in ("Array", "Set"):
            if t == "Set":
                removals = r.unpack("I")
                if removals:
                    raise FormatError("Set removals unsupported")
            n = r.unpack("I")
            if n > 1000000:
                raise FormatError(f"Invalid array length {n}")
            return [self.value(r, p["inner"], True) for _ in range(n)]
        if t == "Map":
            removals, n = r.unpack("II")
            if removals or n > 1000000:
                raise FormatError(f"Invalid map header {removals}/{n}")
            items = []
            for _ in range(n):
                k = self.value(r, p["key"], True)
                v = self.value(r, p["value"], True)
                items.append({"key": k, "value": v})
            return items
        if t == "Struct":
            target = p.get("target")
            if target == "GameplayTagContainer":
                return {"GameplayTags": [self.name(r) for _ in range(r.unpack("I"))]}
            if target == "InstancedStruct":
                cls = self.package.package_index(r.unpack("i"))
                size = r.unpack("I")
                end = r.pos + size
                if end > len(r.data):
                    raise FormatError("InstancedStruct exceeds package")
                value = self.fields(r, cls) if cls else None
                if r.pos != end:
                    raise FormatError(f"InstancedStruct {cls} size mismatch {r.pos}/{end}")
                return {"type": cls, "value": value}
            if target == "Guid":
                return r.read(16).hex()
            if target in ("Vector", "Rotator"):
                return dict(zip(("X","Y","Z"), r.unpack("3d")))
            if target == "Quat":
                return dict(zip(("X","Y","Z","W"), r.unpack("4d")))
            if target in ("Vector2D",):
                return dict(zip(("X","Y"), r.unpack("2d")))
            if target in ("IntPoint",):
                return dict(zip(("X","Y"), r.unpack("2i")))
            if target == "LinearColor":
                return dict(zip(("R","G","B","A"), r.unpack("4f")))
            if target == "Color":
                return dict(zip(("B","G","R","A"), r.unpack("4B")))
            if target == "RichCurveKey":
                return dict(zip(("InterpMode", "TangentMode", "TangentWeightMode", "Time", "Value",
                                 "ArriveTangent", "ArriveTangentWeight", "LeaveTangent", "LeaveTangentWeight"),
                                r.unpack("3B6f")))
            return self.fields(r, target)
        raise FormatError(f"Unsupported property type {t}")

    def export(self, index):
        e = self.package.exports[index]
        r = Reader(self.package.data, e["offset"])
        properties, trace = self.fields(r, e["class"], True)
        end = e["offset"] + e["size"]
        # UObject appends a serialized bool indicating an optional object GUID.
        remainder = self.package.data[r.pos:end]
        if remainder not in (b"", b"\0\0\0\0"):
            raise FormatError(f"{e['name']} {e['class']} has {end-r.pos} unread bytes at {r.pos:#x}")
        return {"id": self.package.name + "#" + str(index),
                "index":index, "name":e["name"], "class":e["class"],
                "properties":properties, "evidence":trace}

    def blueprint_fields(self, index):
        """Read the cooked UStruct child FProperty table, independent of balance data."""
        e = self.package.exports[index]
        r = Reader(self.package.data, e["offset"])
        self.fields(r, e["class"])
        has_guid = r.unpack("I")
        if has_guid not in (0, 1):
            raise FormatError("Invalid Blueprint object GUID flag")
        if has_guid:
            r.read(16)
        super_struct = self.package.package_index(r.unpack("i"))
        children = r.unpack("I")
        if children > 100000:
            raise FormatError("Invalid Blueprint child count")
        r.read(children * 4)
        count = r.unpack("I")
        if count > 100000:
            raise FormatError("Invalid Blueprint property count")

        def field():
            start = r.pos
            type_name = self.name(r)
            if type_name == "None":
                return None
            if not type_name.endswith("Property"):
                raise FormatError(f"Invalid Blueprint property type {type_name}")
            name = self.name(r)
            object_flags, dimension, size, flags, rep_index = r.unpack("IiiQH")
            self.name(r)  # RepNotifyFunc
            r.read(1)    # BlueprintReplicationCondition
            t = type_name.removesuffix("Property")
            if t == "ObjectPtr":
                t = "Object"
            p = {"name":name,"type":t,"array_dim":dimension,"flags":hex(flags),
                 "evidence":{"source":self.package.name,"offset":start}}
            if t in ("Byte","Object","WeakObject","SoftObject","Struct","Interface",
                     "Class","SoftClass","Delegate","MulticastDelegate","MulticastInlineDelegate"):
                p["target"] = self.package.package_index(r.unpack("i"))
                if t in ("Class","SoftClass"):
                    p["meta_class"] = self.package.package_index(r.unpack("i"))
            elif t == "Enum":
                p["target"] = self.package.package_index(r.unpack("i"))
                p["underlying"] = field()
            elif t in ("Array","Set"):
                p["inner"] = field()
            elif t == "Map":
                p["key"], p["value"] = field(), field()
            elif t == "Bool":
                r.read(6)
            elif t == "FieldPath":
                p["target"] = self.name(r)
            elif t not in ("Name","Str","Text","Float","Double","Int","Int8","Int16",
                           "Int64","UInt16","UInt32","UInt64"):
                raise FormatError(f"Unsupported Blueprint property {type_name}")
            if not 1 <= dimension <= 100000:
                raise FormatError("Invalid Blueprint property dimension")
            return p

        props = [field() for _ in range(count)]
        bytecode_size, disk_size = r.unpack("II")
        if r.pos + disk_size > e["offset"] + e["size"]:
            raise FormatError("Blueprint bytecode exceeds export")
        return {"properties":props, "super":super_struct,
                "evidence":{"source":self.package.name,"export":index,
                            "property_table_end":r.pos}}
