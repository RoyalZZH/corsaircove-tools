"""Read Unreal generated native reflection tables without executing game code.

The schema is rebuilt from the selected installed image, not from fixed RVAs.
Only UE5 Win64 table layouts with internally consistent descriptors are accepted.
"""
from __future__ import annotations

import bisect
import json
import re
import struct
from pathlib import Path


TYPES = {
    0: "Byte", 1: "Int8", 2: "Int16", 3: "Int", 4: "Int64",
    5: "UInt16", 6: "UInt32", 7: "UInt64", 10: "Float", 11: "Double",
    12: "Bool", 13: "SoftClass", 14: "WeakObject", 15: "LazyObject",
    16: "SoftObject", 17: "Class", 18: "Object", 19: "Interface",
    20: "Name", 21: "Str", 22: "Array", 23: "Map", 24: "Set",
    25: "Struct", 26: "Delegate", 27: "InlineMulticastDelegate",
    28: "SparseMulticastDelegate", 29: "Text", 30: "Enum", 31: "FieldPath",
    32: "LargeWorldCoordinatesReal",
}
IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z_0-9]{0,199}$")


class NativeSchema:
    def __init__(self, exe_path):
        self.path = Path(exe_path)
        self.data = self.path.read_bytes()
        if self.data[:2] != b"MZ":
            raise ValueError("游戏主程序不是有效的 Windows PE 文件")
        nt = self.u32raw(0x3c)
        if self.data[nt:nt+4] != b"PE\0\0":
            raise ValueError("无效 PE 头")
        if struct.unpack_from("<H", self.data, nt+24)[0] != 0x20b:
            raise ValueError("只支持 Win64 游戏主程序")
        count = struct.unpack_from("<H", self.data, nt+6)[0]
        opt_size = struct.unpack_from("<H", self.data, nt+20)[0]
        self.base = self.qraw(nt+48)
        self.sections = []
        for i in range(count):
            off = nt+24+opt_size+i*40
            name, vs, va, size, raw = struct.unpack_from("<8sIIII", self.data, off)
            self.sections.append((name.rstrip(b"\0").decode(), va, raw, size, vs))
        exception_rva, exception_size = struct.unpack_from("<II", self.data, nt+24+112+24)
        exoff = self.raw(exception_rva)
        self.functions = list(struct.iter_unpack("<III", self.data[exoff:exoff+exception_size]))
        self.function_starts = [f[0] for f in self.functions]
        self.props = {}
        self.tables = {}
        self.struct_params = {}
        self.class_params = {}
        self.enums = {}
        self.function_names = {}
        self.schemas = {}
        self.empty_classes = {}
        self._scan()

    def u32raw(self, off):
        return struct.unpack_from("<I", self.data, off)[0]

    def qraw(self, off):
        return struct.unpack_from("<Q", self.data, off)[0]

    def raw(self, addr):
        if addr >= self.base:
            addr -= self.base
        for _, va, raw, size, _ in self.sections:
            if va <= addr < va+size:
                return raw+addr-va
        raise ValueError(f"Invalid image pointer {addr:x}")

    def addr(self, raw):
        for _, va, start, size, _ in self.sections:
            if start <= raw < start+size:
                return self.base+va+raw-start
        raise ValueError("Invalid file position")

    def q(self, addr):
        return self.qraw(self.raw(addr))

    def is_code(self, addr):
        if addr >= self.base:
            addr -= self.base
        return any(name == ".text" and va <= addr < va+size
                   for name, va, _, size, _ in self.sections)

    def string(self, addr, wide=False):
        try:
            off = self.raw(addr)
            if wide:
                chunk = self.data[off:off+500]
                for i in range(0, len(chunk)-1, 2):
                    if chunk[i:i+2] == b"\0\0":
                        return chunk[:i].decode("utf-16le")
                return ""
            end = self.data.index(b"\0", off, off+240)
            return self.data[off:end].decode("ascii")
        except (ValueError, UnicodeError):
            return ""

    def lea_targets(self, func):
        if not self.is_code(func):
            return []
        seen = set()
        while func not in seen:
            seen.add(func)
            off = self.raw(func)
            if self.data[off] != 0xe9:
                break
            func = func+5+struct.unpack_from("<i",self.data,off+1)[0]
            if not self.is_code(func):
                return []
        off = self.raw(func)
        rva = func-self.base
        fi = bisect.bisect_right(self.function_starts, rva)-1
        size = 230
        if fi >= 0 and self.functions[fi][0] <= rva < self.functions[fi][1]:
            size = min(500, self.functions[fi][1]-rva)
        else:
            # Generated leaf wrappers end at RET and have no .pdata entry.
            end = self.data.find(b"\xc3", off, off+230)
            if end >= 0:
                size = end-off+1
        code = self.data[off:off+size]
        targets = []
        for m in re.finditer(rb"[\x48\x4c]\x8d[\x05\x0d\x15\x1d\x25\x2d\x35\x3d]", code):
            p = m.start()
            if p+7 <= len(code):
                rel = struct.unpack_from("<i", code, p+3)[0]
                targets.append(func+p+7+rel)
        return targets

    def function_name(self, func, visiting=None):
        if not func:
            return None
        if func in self.function_names:
            return self.function_names[func]
        visiting = set() if visiting is None else visiting
        if func in visiting or len(visiting) > 12:
            return None
        visiting.add(func)
        targets = self.lea_targets(func)
        for t in targets:
            if t in self.struct_params:
                result = self.struct_params[t]["name"]
                self.function_names[func] = result
                return result
            if t in self.class_params:
                result = self.function_name(self.class_params[t]["constructor"], visiting)
                if result:
                    self.function_names[func] = result
                    return result
            if t in self.enums:
                result = self.enums[t]["name"]
                self.function_names[func] = result
                return result
        for t in targets:
            try:
                # Empty base classes/structs have no PropPointers table, and
                # therefore are not found in the initial descriptor scan.
                native_name = self.string(self.q(t+24))
                if IDENTIFIER.fullmatch(native_name) and self.is_code(self.q(t)):
                    self.function_names[func] = native_name
                    return native_name
                first = self.q(t)
                if self.is_code(first) and self.is_code(self.q(self.q(t+24))):
                    result = self.function_name(first, visiting)
                    if result:
                        if not self.q(t+40):
                            self.empty_classes[result] = {
                                "name": result, "kind": "class", "properties": [],
                                "_super_func": self.q(self.q(t+24)),
                            }
                        self.function_names[func] = result
                        return result
                # FEnumParams NameUTF8 resides at +16.
                enum_name = self.string(self.q(t+16))
                if (enum_name.startswith("E") and IDENTIFIER.fullmatch(enum_name)
                        and self.is_code(first)):
                    self.function_names[func] = enum_name
                    return enum_name
            except (ValueError, struct.error):
                continue
        # Generated GetPrivateStaticClass uses the UHT class name as UTF16.
        for t in targets:
            s = self.string(t, True)
            if IDENTIFIER.fullmatch(s):
                self.function_names[func] = s
                return s
        return None

    def _scan(self):
        # Every native property descriptor ends its base header with an
        # EPropertyGenFlags byte followed by RF_Public|Transient|MarkAsNative.
        for m in re.finditer(rb"[\x00-\x20\x40-\x60]\x00\x00\x00\x45\x00\x00\x00", self.data):
            off = m.start()-24
            if off < 0 or off % 8 or off+64 > len(self.data):
                continue
            try:
                name = self.string(self.qraw(off))
                dim, offset = struct.unpack_from("<HH", self.data, off+48)
                typ = self.data[off+24] & 0x3f
                if typ not in TYPES or not IDENTIFIER.fullmatch(name) or not 1 <= dim <= 2048:
                    continue
                addr = self.addr(off)
                self.props[addr] = {
                    "name": name, "type": TYPES[typ], "array_dim": dim,
                    "offset": offset, "rva": addr-self.base,
                    "flags": self.qraw(off+16), "_func": self.qraw(off+56),
                }
            except (ValueError, struct.error):
                continue
        # Collect runs of pointers to native property descriptors.
        references = {}
        for name, va, raw, size, _ in self.sections:
            if name not in (".rdata", ".data"):
                continue
            start = None
            run = []
            for rel in range(0, size-7, 8):
                q = self.qraw(raw+rel)
                addr = self.base+va+rel
                if q in self.props:
                    if start is None:
                        start = addr
                    run.append(q)
                else:
                    if run:
                        self.tables[start] = run
                    start, run = None, []
            if run:
                self.tables[start] = run
        # Compilers may place two PropPointers arrays directly next to one
        # another. A reference can target the middle of a contiguous run.
        for start, values in list(self.tables.items()):
            for i in range(1, len(values)):
                self.tables.setdefault(start+i*8, values[i:])
        # Index only references to the tables we need. Indexing every image
        # pointer would use hundreds of MB on a shipping executable.
        for name, va, raw, size, _ in self.sections:
            if name not in (".rdata", ".data"):
                continue
            for rel in range(0, size-7, 8):
                q = self.qraw(raw+rel)
                if q in self.tables:
                    references.setdefault(q, []).append(self.base+va+rel)
                # Classes with no local fields still matter for inheritance.
                if rel+64 <= size and not self.qraw(raw+rel+40) and self.is_code(q):
                    try:
                        deps = self.qraw(raw+rel+24)
                        super_func = self.q(deps)
                        if not self.is_code(super_func):
                            continue
                        cname = next((self.string(t,True) for t in self.lea_targets(q)
                                      if IDENTIFIER.fullmatch(self.string(t,True))),None)
                        if cname:
                            self.class_params[self.base+va+rel] = {
                                "name":cname, "kind":"class", "table":0,
                                "constructor":q, "super_func":super_func,
                            }
                    except (ValueError,struct.error):
                        pass
        for table, prop_ptrs in self.tables.items():
            for ref in references.get(table, []):
                # FStructParams: outer, super, ops, UTF8 name, property array.
                s = self.string(self.q(ref-8))
                try:
                    count, size, align = struct.unpack_from("<HHH", self.data, self.raw(ref+8))
                except (ValueError, struct.error):
                    continue
                if IDENTIFIER.fullmatch(s) and 0 < count <= len(prop_ptrs) and align in (1,2,4,8,16):
                    addr = ref-32
                    self.struct_params[addr] = {
                        "name": s, "kind": "struct", "table": table,
                        "super_func": self.q(addr+8), "size": size,
                        "property_count": count,
                    }
                    continue
                # FClassParams: no-register, config, type info, dependencies,
                # function links, property pointers, interfaces, packed counts.
                addr = ref-40
                try:
                    constructor = self.q(addr)
                    deps = self.q(addr+24)
                    if not self.is_code(constructor) or not self.is_code(self.q(deps)):
                        continue
                    name_candidate = None
                    for t in self.lea_targets(constructor):
                        v = self.string(t, True)
                        if IDENTIFIER.fullmatch(v):
                            name_candidate = v
                            break
                    if name_candidate:
                        packed = self.u32raw(self.raw(addr+56))
                        property_count = (packed >> 15) & 0x7ff
                        if property_count > len(prop_ptrs):
                            continue
                        self.class_params[addr] = {
                            "name": name_candidate, "kind": "class", "table": table,
                            "constructor": constructor, "super_func": self.q(deps),
                            "property_count": property_count,
                        }
                except (ValueError, struct.error):
                    continue
        # Enums have OuterFunc, optional DisplayNameFn, Name, CppType,
        # enumerator array. Native registration routines point at this table.
        for name, va, raw, size, _ in self.sections:
            if name not in (".rdata", ".data"):
                continue
            for rel in range(16, size-32, 8):
                off = raw+rel
                s = self.string(self.qraw(off))
                if (IDENTIFIER.fullmatch(s) and rel >= 24 and
                        not self.qraw(off+8) and self.is_code(self.qraw(off-8))):
                    count, ssize, align = struct.unpack_from("<HHH",self.data,off+16)
                    if count == 0 and align in (1,2,4,8,16):
                        addr = self.base+va+rel-24
                        self.struct_params[addr] = {
                            "name":s,"kind":"struct","table":0,
                            "super_func":self.qraw(off-16),"size":ssize,
                        }
                if not s.startswith("E") or not IDENTIFIER.fullmatch(s):
                    continue
                if self.qraw(off) != self.qraw(off+8):
                    continue
                addr = self.base+va+rel-16
                if not self.is_code(self.qraw(off-16)):
                    continue
                try:
                    arr = self.qraw(off+16)
                    ar = self.raw(arr)
                    values = []
                    for j in range(4096):
                        ns = self.string(self.qraw(ar+j*16))
                        if not ns.startswith(s+"::"):
                            break
                        values.append({"name": ns.split("::")[-1],
                                       "value": struct.unpack_from("<q",self.data,ar+j*16+8)[0]})
                    if values:
                        self.enums[addr] = {"name":s,"values":values}
                except (ValueError, struct.error):
                    pass
        for params in list(self.struct_params.values())+list(self.class_params.values()):
            items = []
            ptrs = self.tables.get(params["table"], [])
            for ptr in ptrs[:params.get("property_count",len(ptrs))]:
                p = dict(self.props[ptr])
                func = p.pop("_func")
                if p["type"] in ("Struct","Object","Class","SoftObject","SoftClass","WeakObject","Enum","Byte"):
                    target = self.function_name(func)
                    if target:
                        p["target"] = target
                    elif p["type"] == "Struct":
                        p["target"] = f"UnknownStruct_{func-self.base:x}"
                items.append(p)
            # Generated container children immediately precede their parent.
            stack = []
            for p in items:
                typ = p["type"]
                if typ in ("Array", "Set"):
                    if not stack:
                        raise ValueError(f"Missing container child: {params['name']}.{p['name']}")
                    p["inner"] = stack.pop()
                elif typ == "Map":
                    if len(stack) < 2:
                        raise ValueError(f"Missing map children: {params['name']}.{p['name']}")
                    p["key"] = stack.pop()
                    p["value"] = stack.pop()
                elif typ == "Enum" and stack and stack[-1]["name"] == "UnderlyingType":
                    p["underlying"] = stack.pop()
                stack.append(p)
            self.schemas[params["name"]] = {
                "name":params["name"], "kind":params["kind"],
                "super":self.function_name(params["super_func"]),
                "properties":stack,
            }
        for p in self.enums.values():
            self.schemas[p["name"]] = {"name":p["name"],"kind":"enum","values":p["values"]}
        processed = set()
        while set(self.empty_classes) - processed:
            for name in list(set(self.empty_classes)-processed):
                processed.add(name)
                entry = self.empty_classes[name]
                if name not in self.schemas:
                    self.schemas[name] = {
                        "name":name, "kind":"class", "properties":[],
                        "super":self.function_name(entry["_super_func"]),
                    }
        self._constructor_default("CStructureJobsDataConfig", "EmploymentCount")
        self._constructor_default("CPerkIsland", "LevelValue")
        self._constructor_default("CCommunityEventDefinition", "Type")

    @staticmethod
    def _byte_immediate_default(code, displacement):
        """Locate one literal RBX-relative store covering a byte field.

        MSVC may combine neighbouring byte defaults into a 16/32-bit store.
        Keep that full store as evidence and select the reflected byte using
        the little-endian offset. Multiple overlapping stores stay unknown.
        No register values, missing stores or implicit zeroes are guessed.
        """
        candidates = []
        # A word prefix is consumed with C7, so it cannot be mistaken for a
        # second unprefixed dword store. REX-prefixed stores are unsupported.
        pattern = rb"(?<![\x40-\x4f\x66])(?:\x66\xc7|\xc7|\xc6)[\x43\x83]"
        for match in re.finditer(pattern, code):
            at = match.start()
            word = code[at] == 0x66
            opcode_at = at + int(word)
            width = 2 if word else (1 if code[opcode_at] == 0xc6 else 4)
            modrm = code[opcode_at + 1]
            size = 1 if modrm == 0x43 else 4
            offset_at = opcode_at + 2
            literal_at = offset_at + size
            if literal_at + width > len(code):
                continue
            offset = int.from_bytes(code[offset_at:literal_at], "little", signed=True)
            if offset <= displacement < offset + width:
                candidates.append((code[literal_at + displacement - offset], at,
                                   literal_at + width - at, width, offset))
        return candidates[0] if len(candidates) == 1 else None

    def _constructor_default(self, name, field):
        """Recover supported omitted integer/byte defaults from constructors.

        The generated registration wrapper supplies ClassConstructor in its
        -0x30 stack slot. Accept only the recognized object-initializer thunk
        and an unambiguous immediate store to the reflected field offset.
        If a future compiler changes this pattern, leave the value unknown.
        """
        schema = self.schemas.get(name)
        if not schema:
            return
        params = next((v for v in self.class_params.values() if v["name"] == name), None)
        if not params:
            return
        register = params["constructor"]
        start = self.raw(register)
        if self.data[start] == 0xe9:
            register += 5+struct.unpack_from("<i",self.data,start+1)[0]
            start = self.raw(register)
        fi = bisect.bisect_right(self.function_starts, register-self.base)-1
        if fi < 0 or self.functions[fi][0] != register-self.base:
            return
        code = self.data[start:start+self.functions[fi][1]-self.functions[fi][0]]
        matches = list(re.finditer(rb"\x48\x8d\x05....\x49\x89\x43\xd0",code,re.DOTALL))
        if len(matches) != 1:
            return
        at = matches[0].start()
        ctor = register+at+7+struct.unpack_from("<i",code,at+3)[0]
        fi = bisect.bisect_right(self.function_starts,ctor-self.base)-1
        if fi < 0 or self.functions[fi][0] != ctor-self.base:
            return
        off = self.raw(ctor)
        # Windows unwind metadata can split one constructor into adjacent
        # chained regions when nonvolatile saves occur after a null check.
        end = self.functions[fi][1]
        for j in range(fi+1,min(fi+8,len(self.functions))):
            if self.functions[j][0] != end:
                break
            end = self.functions[j][1]
        init = self.data[off:off+end-(ctor-self.base)]
        if b"\x48\x8b\x19" not in init:
            return
        prop = next((p for p in schema["properties"] if p["name"] == field), None)
        if not prop:
            return
        displacement = prop["offset"]
        field_type = prop.get("type")
        if field_type == "Enum":
            field_type = prop.get("underlying", {}).get("type")
        if field_type == "Byte":
            recovered = self._byte_immediate_default(init, displacement)
            if recovered is None:
                return
            value, at, store_size, store_width, store_offset = recovered
            if prop.get("type") == "Enum":
                enum_values = self.schemas.get(prop.get("target"), {}).get("values", [])
                if value not in {entry["value"] for entry in enum_values}:
                    return
        elif field_type == "Int":
            if displacement < 128:
                prefix = b"\xc7\x43"+bytes([displacement])
            else:
                prefix = b"\xc7\x83"+struct.pack("<i",displacement)
            matches = list(re.finditer(re.escape(prefix)+b"....",init,re.DOTALL))
            if len(matches) != 1:
                return
            at = matches[0].start()
            value = struct.unpack_from("<i",init,at+len(prefix))[0]
            if not 0 <= value <= 100000:
                return
            store_size, store_width, store_offset = len(prefix)+4, 4, displacement
        else:
            return
        schema.setdefault("defaults", {})[field] = value
        schema.setdefault("defaults_evidence", {})[field] = {
                "constructor_rva":ctor-self.base, "store_rva":ctor-self.base+at,
                "store_bytes":init[at:at+store_size].hex(), "reflected_offset":displacement,
                "store_width":store_width, "store_offset":store_offset,
        }

    def get(self, name, inherited=True):
        if name not in self.schemas:
            raise KeyError(f"Native reflected type not found: {name}")
        s = self.schemas[name]
        if not inherited or s["kind"] == "enum":
            return s
        out = dict(s)
        # Unreal iterates the derived class fields before inherited fields.
        props = list(s["properties"])
        seen = {name}
        parent = s.get("super")
        while parent and parent not in seen and parent in self.schemas:
            seen.add(parent)
            ps = self.schemas[parent]
            props.extend(ps.get("properties", []))
            parent = ps.get("super")
        out["properties"] = props
        return out

    def export(self):
        return {name:self.get(name) for name in self.schemas}


def extract_schema(exe_path, output=None):
    result = NativeSchema(exe_path).export()
    if output:
        Path(output).write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding="utf-8")
    return result


if __name__ == "__main__":
    import sys
    exe = sys.argv[1]
    output = sys.argv[2] if len(sys.argv)>2 else None
    result = extract_schema(exe, output)
    print(f"Extracted {len(result)} reflected types")
    for name in ("CItemDataAsset","CProductionRuleDataAsset","CPopulationTypeDataAsset","CShipDataAsset","CStructureDataAsset"):
        s = result.get(name)
        print(name, len(s["properties"]) if s else "MISSING")
