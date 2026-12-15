"""Read the active local game's building technologies with read-only Windows APIs.

The adapter accepts only the native layout verified for 1.1.9.247137.  Static
code/descriptor signatures and live object ownership are checked before reading
the active policy map.  It never opens save files or requests write permissions.
"""
from __future__ import annotations

import ctypes
from ctypes import wintypes
import datetime
import hashlib
import math
import os
from pathlib import Path
import struct
import time


class LiveTechnologyError(RuntimeError):
    """A complete, current and compatible live snapshot could not be obtained."""


_BUILD = "1.1.9.247137"
_TIMESTAMP = 0xA9C09210
_NAMES = 0xAC59780
_OBJECTS = 0xAD3D430
_GAME_STATE_CLASS = 0xAF24808
_EFFECT_CLASS = 0xAF22910
_GC_FLAG = 0xAD29438
_CODE_SIGNATURES = (
    (0x5E3BA60, 140, "576da9c56592c2b59bd00f95829227c4dd56a4687ac0b7077dff36179a2bd9d4"),
    (0x5C0FE40, 400, "a3fcf57c2b7427a88b98aefa4b024875b24858e6b8ac021c8f5ef551cee5fff1"),
    (0x5941DA0, 14, "aa0c8538c8fbe12f51dac5790498fba3731c240221e04960f4ae81f85af8fc12"),
    (0x144279B, 31, "ecf948615ec111dabf1fcd691b2bd2c47cb489e9600f255e970433f7e2010ec5"),
    (0x5B27B70, 265, "57ada387bbe416b8d2121703cff83d5b56452fc07fdaab473267a07ce2004895"),
    (0x5CD6050, 16, "f5de64c78d97fe0edddb828ea0c9c682ffb5afaf9fed407f04854c9cb6876b35"),
)
_DESCRIPTOR_SIGNATURES = (
    (0x958B1F0, 56, "654843c502a4bb0ee2e9b76e87d4e136138c8168f552c1b866ccceeda9e49d72"),
    (0x972EB50, 56, "4e55493d61513672ef066b482a2163160ed889fca010acc5325d3c369e867329"),
    (0x9605380, 56, "d2bc0726e8d3b72aaecaea62fec6b70bce0da95538bdea2f21bb2e77473e997f"),
    (0x9605780, 56, "737a070c5801e57ed15dddec03f1d87c0984997526de4a441936748ebf2ca6e7"),
    (0x95D5270, 56, "bfdda314127f0a11cff45a3822f536d9c92d64f51a3e2dc31305151adacc514d"),
    (0x8F8DAF0, 56, "799fb6730a69ca86b8f372cd0dc570a1a51ad314f53720e3815ebc1fff642653"),
    (0x8F8DCB0, 56, "a0d774179b6cdf0daf2c3372b3f56d62b7c889ac6da6c39dff5823a7fe504bd8"),
    (0x8DAE1C0, 56, "cb8c305067b6f0bf3283336d81d1431873d0f884bcaa16667ee1093d6264e2c5"),
    (0x8E64080, 56, "32d2a6795fce4d3defc2bfcfe89c15e98ac7d99f0fca0b7a064dfe197dac9961"),
    (0x8DBB220, 56, "0f1b71105a3e5d87e00d559975cba40d3f0939c48d37abb61aa09593c6903837"),
    (0x8DBB260, 56, "3b7de8433881bc497420071ac4eb9d933ff79d5e32ef648eaf1b0bc10c52642d"),
    (0x95D5370, 56, "3c9afd6078a7986234eab233ec5c72d96188e825ee8cdd0e7178a795b31b176e"),
    (0x9530D30, 56, "2a4543b6883746b0310f38bfdaec0d4c635f35f36d2bca98a0a3b79c33baa9a2"),
    (0x952BFA0, 56, "ccdb0610bddf9e17285f904cacce0952b5195cf7bed35d2fefff1e22707c37f5"),
    (0x952C020, 56, "559abb274e524b12afb8c7379248f58bedbad151220d83fdd52291ebff66e710"),
    (0x952C060, 56, "b72e0d2c31c536a77d35406522763d6a2219b0861f5c26d2dedef4588d33fb81"),
)


def _fail(message):
    raise LiveTechnologyError(message)


def _windows():
    if os.name != "nt" or struct.calcsize("P") != 8:
        _fail("读取运行中游戏需要 64 位 Windows。")
    dll = ctypes.WinDLL("kernel32", use_last_error=True)
    specs = {
        "OpenProcess": ([wintypes.DWORD, wintypes.BOOL, wintypes.DWORD], wintypes.HANDLE),
        "CloseHandle": ([wintypes.HANDLE], wintypes.BOOL),
        "ReadProcessMemory": ([wintypes.HANDLE, ctypes.c_void_p, ctypes.c_void_p,
                               ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t)], wintypes.BOOL),
        "QueryFullProcessImageNameW": ([wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                       ctypes.POINTER(wintypes.DWORD)], wintypes.BOOL),
        "CreateToolhelp32Snapshot": ([wintypes.DWORD, wintypes.DWORD], wintypes.HANDLE),
        "Process32FirstW": ([wintypes.HANDLE, ctypes.c_void_p], wintypes.BOOL),
        "Process32NextW": ([wintypes.HANDLE, ctypes.c_void_p], wintypes.BOOL),
        "K32EnumProcessModulesEx": ([wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD,
                                     ctypes.POINTER(wintypes.DWORD), wintypes.DWORD], wintypes.BOOL),
        "K32GetModuleFileNameExW": ([wintypes.HANDLE, wintypes.HMODULE, wintypes.LPWSTR,
                                    wintypes.DWORD], wintypes.DWORD),
    }
    for name, (args, result) in specs.items():
        getattr(dll, name).argtypes = args
        getattr(dll, name).restype = result
    return dll


class _ProcessEntry(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("usage", wintypes.DWORD),
                ("pid", wintypes.DWORD), ("heap", ctypes.c_size_t),
                ("module", wintypes.DWORD), ("threads", wintypes.DWORD),
                ("parent", wintypes.DWORD), ("priority", wintypes.LONG),
                ("flags", wintypes.DWORD), ("name", wintypes.WCHAR * 260)]


def _find_process(game_dir=None):
    api = _windows()
    snapshot = api.CreateToolhelp32Snapshot(2, 0)
    if snapshot == ctypes.c_void_p(-1).value:
        _fail("无法枚举正在运行的游戏进程，请稍后重试。")
    candidates, denied = [], False
    expected = (Path(game_dir).resolve() / "CorsairCove/Binaries/Win64/CorsairCove.exe"
                if game_dir else None)
    try:
        entry = _ProcessEntry()
        entry.size = ctypes.sizeof(entry)
        more = api.Process32FirstW(snapshot, ctypes.byref(entry))
        while more:
            if entry.name.casefold() == "corsaircove.exe":
                handle = api.OpenProcess(0x1000, False, entry.pid)
                if not handle:
                    denied = True
                else:
                    try:
                        path = ctypes.create_unicode_buffer(32768)
                        length = wintypes.DWORD(len(path))
                        if api.QueryFullProcessImageNameW(handle, 0, path, ctypes.byref(length)):
                            full = Path(path.value).resolve()
                            suffix = "/".join(full.parts[-4:]).casefold()
                            if suffix == "corsaircove/binaries/win64/corsaircove.exe":
                                if expected is None or str(full).casefold() == str(expected).casefold():
                                    candidates.append({"pid": int(entry.pid), "path": str(full)})
                    finally:
                        api.CloseHandle(handle)
            more = api.Process32NextW(snapshot, ctypes.byref(entry))
    finally:
        api.CloseHandle(snapshot)
    if not candidates:
        if denied:
            _fail("无法读取游戏进程。请让游戏与图鉴以相同权限运行，再试一次。")
        _fail("未找到所选安装目录中正在运行的《纵横密湾》。请先启动游戏并进入当前存档。")
    if len(candidates) != 1:
        _fail("检测到多个正在运行的游戏，无法确定当前存档。请只保留一个游戏实例后重试。")
    result = candidates[0]
    handle = api.OpenProcess(0x410, False, result["pid"])
    if not handle:
        _fail("无法读取游戏模块，游戏可能正在启动或退出，请稍后重试。")
    try:
        modules = (wintypes.HMODULE * 2048)()
        length = wintypes.DWORD()
        if not api.K32EnumProcessModulesEx(handle, modules, ctypes.sizeof(modules), ctypes.byref(length), 3) or not length.value or length.value > ctypes.sizeof(modules):
            _fail("无法定位游戏主模块，请稍后重试。")
        path = ctypes.create_unicode_buffer(32768)
        if not api.K32GetModuleFileNameExW(handle, modules[0], path, len(path)) or str(Path(path.value).resolve()).casefold() != result["path"].casefold():
            _fail("游戏模块身份不一致，未导入科技。")
        result["base"] = int(modules[0])
    finally:
        api.CloseHandle(handle)
    return result


class _Memory:
    def __init__(self, process):
        self.api = _windows()
        self.base = process["base"]
        # PROCESS_VM_READ | PROCESS_QUERY_INFORMATION, no write/operation rights.
        self.handle = self.api.OpenProcess(0x410, False, process["pid"])
        if not self.handle:
            _fail("无法读取游戏内存。请让游戏与图鉴以相同权限运行，再试一次。")

    def close(self):
        if self.handle:
            self.api.CloseHandle(self.handle)
            self.handle = None

    def read(self, address, size):
        if not 0x10000 <= address < 0x7FFFFFFFFFFF or not 0 < size <= 0x400000:
            _fail("游戏对象地址或长度异常，未导入科技。")
        buffer = ctypes.create_string_buffer(size)
        done = ctypes.c_size_t()
        if not self.api.ReadProcessMemory(self.handle, address, buffer, size, ctypes.byref(done)) or done.value != size:
            _fail("游戏状态正在切换或对象已失效，请进入存档后重试。")
        return buffer.raw

    def u64(self, address):
        return struct.unpack("<Q", self.read(address, 8))[0]

    def i32(self, address):
        return struct.unpack("<i", self.read(address, 4))[0]


def _verify_image(memory, path):
    data = Path(path).read_bytes()
    if data[:2] != b"MZ":
        _fail("游戏主程序格式不受支持。")
    nt = struct.unpack_from("<I", data, 0x3C)[0]
    if data[nt:nt + 4] != b"PE\0\0" or struct.unpack_from("<H", data, nt + 24)[0] != 0x20B:
        _fail("只支持已验证的 Win64 游戏版本。")
    if struct.unpack_from("<I", data, nt + 8)[0] != _TIMESTAMP:
        _fail("当前游戏版本的实时读取尚未适配；请手动选择科技，或更新图鉴程序后重试。")
    count, optional_size = struct.unpack_from("<H", data, nt + 6)[0], struct.unpack_from("<H", data, nt + 20)[0]
    sections = [struct.unpack_from("<8sIIII", data, nt + 24 + optional_size + i * 40) for i in range(count)]
    for rva, size, digest in _CODE_SIGNATURES + _DESCRIPTOR_SIGNATURES:
        offsets = [raw + rva - start for _, _, start, length, raw in sections if start <= rva and rva + size <= start + length]
        if len(offsets) != 1 or hashlib.sha256(data[offsets[0]:offsets[0] + size]).hexdigest() != digest:
            _fail("当前游戏的科技读取结构与已验证版本不一致，未导入科技。")
        if (rva, size, digest) in _CODE_SIGNATURES and memory.read(memory.base + rva, size) != data[offsets[0]:offsets[0] + size]:
            _fail("运行中的游戏与磁盘程序不一致，请重新启动游戏后再读取。")
    if memory.read(memory.base + nt, 24) != data[nt:nt + 24]:
        _fail("运行中的游戏版本与磁盘程序不一致，请重新启动游戏后再读取。")
    return {"game_build": _BUILD, "exe_sha256": hashlib.sha256(data).hexdigest()}


class _WorldReader:
    def __init__(self, memory):
        self.memory = memory
        self.base = memory.base
        self.names = {}
        self.assets = {}
        self.effects = set()
        self.chunk_table = memory.u64(self.base + _OBJECTS)
        self.object_count = memory.i32(self.base + _OBJECTS + 0x14)
        if not 0 < self.object_count < 2_000_000:
            _fail("游戏对象表尚未就绪，请进入当前存档后重试。")

    def object_entry(self, index):
        if not 0 <= index < self.object_count:
            _fail("科技对象索引已失效，请重试。")
        chunk = self.memory.u64(self.chunk_table + (index // 65536) * 8)
        return self.memory.read(chunk + (index % 65536) * 24, 24)

    def name(self, address):
        index, number = struct.unpack("<II", self.memory.read(address, 8))
        if index not in self.names:
            if index >> 16 >= 8192:
                _fail("游戏名称表不受支持。")
            block = self.memory.u64(self.base + _NAMES + 0x10 + (index >> 16) * 8)
            entry = block + (index & 65535) * 2
            header = struct.unpack("<H", self.memory.read(entry, 2))[0]
            length, wide = header >> 6, header & 1
            if not 0 < length <= 1024:
                _fail("游戏名称表不完整，未导入科技。")
            self.names[index] = self.memory.read(entry + 2, length * (2 if wide else 1)).decode("utf-16le" if wide else "utf-8")
        return self.names[index] + ("_" + str(number - 1) if number else "")

    def object_identity(self, obj):
        header = self.memory.read(obj, 0x28)
        flags, index = struct.unpack_from("<Ii", header, 8)
        item = self.object_entry(index)
        if flags & 0x10 or struct.unpack_from("<Q", item)[0] != obj or struct.unpack_from("<I", item, 8)[0] & 0x10200000:
            _fail("游戏对象已过期或尚未加载，未导入科技。")
        return index, struct.unpack_from("<i", item, 16)[0]

    def state_guard(self, state):
        m = self.memory
        self.object_identity(state["state"])
        if m.read(self.base + _GC_FLAG, 1) != b"\0":
            _fail("游戏正在整理或切换场景，请稍后重试。")
        holder = m.u64(state["state"] + 0x300)
        if holder + 0x70 != state["model"]:
            _fail("游戏存档已发生切换，请重试。")
        world = m.u64(state["model"] + 0x18)
        self.object_identity(world)
        if world != state["world"] or m.u64(world + 0x1B0) != state["state"]:
            _fail("当前游戏场景已发生切换，请重试。")
        instance = m.u64(world + 0x228)
        self.object_identity(instance)
        players, count, capacity = struct.unpack("<Qii", m.read(instance + 0x38, 16))
        if not 1 <= count <= 4 or not count <= capacity <= 16:
            _fail("未找到当前本地玩家，请先进入游戏存档。")
        player = m.u64(players)
        self.object_identity(player)
        viewport = m.u64(player + 0x78)
        self.object_identity(viewport)
        if m.u64(viewport + 0x78) != world or m.u64(viewport + 0x80) != instance:
            _fail("找到的科技不属于当前玩家场景，未导入科技。")
        if not m.u64(player + 0x30):
            _fail("当前存档仍在载入，请稍后重试。")
        return (state["state"], holder, world, instance, player, viewport,
                m.read(state["model"] + 4, 16))

    def find_state(self):
        m = self.memory
        target = m.u64(self.base + _GAME_STATE_CLASS)
        depth = m.i32(target + 0x38)
        effect_class = m.u64(self.base + _EFFECT_CLASS)
        effect_depth = m.i32(effect_class + 0x38)
        if not 0 <= depth < 64 or not 0 <= effect_depth < 64:
            _fail("游戏状态类型尚未就绪，请进入当前存档后重试。")
        classes, candidates = {}, []
        for block in range((self.object_count + 65535) // 65536):
            chunk = m.u64(self.chunk_table + block * 8)
            count = min(65536, self.object_count - block * 65536)
            entries = m.read(chunk, count * 24)
            for i in range(count):
                obj, flags = struct.unpack_from("<QI", entries, i * 24)
                if not obj or flags & 0x10200000:
                    continue
                try:
                    header = m.read(obj, 0x28)
                    if struct.unpack_from("<I", header, 8)[0] & 0x10:
                        continue
                    cls = struct.unpack_from("<Q", header, 0x10)[0]
                    if cls not in classes:
                        chain, cls_depth = struct.unpack("<Qi", m.read(cls + 0x30, 12))
                        classes[cls] = (
                            bool(depth <= cls_depth < 64 and m.u64(chain + depth * 8) == target + 0x30),
                            bool(effect_depth <= cls_depth < 64 and m.u64(chain + effect_depth * 8) == effect_class + 0x30),
                        )
                    if classes[cls][1]:
                        self.effects.add(obj)
                        name = self.name(obj + 0x18)
                        if name.startswith("DA_Booster_"):
                            package = self.name(m.u64(obj + 0x20) + 0x18)
                            self.assets.setdefault(package, []).append(obj)
                    if not classes[cls][0]:
                        continue
                    holder = m.u64(obj + 0x300)
                    state = {"state": obj, "model": holder + 0x70,
                             "world": m.u64(holder + 0x88)}
                    self.state_guard(state)
                    candidates.append(state)
                except LiveTechnologyError:
                    continue
        if len(candidates) != 1:
            _fail("未能唯一确认当前玩家存档。请等待载入完成、进入游戏后再读取科技。")
        return candidates[0]

    def building_availability(self, state, known_buildings):
        """Read the entire Buildings map (content kind 4), never infer from UI visibility."""
        m = self.memory
        address = state["model"] + 0x64A8 + 4 * 0x50
        header = m.read(address, 0x50)
        pointer, slots, capacity = struct.unpack_from("<Qii", header)
        num_bits, max_bits, _, free = struct.unpack_from("<4i", header, 0x28)
        if not (0 < slots <= capacity <= 4096 and num_bits == slots and slots <= max_bits <= 4096 and 0 <= free < slots):
            _fail("游戏建筑解锁状态尚未完整载入，请进入当前存档后重试。")
        bit_address = struct.unpack_from("<Q", header, 0x20)[0] or address + 0x10
        bits = m.read(bit_address, (slots + 7) // 8)
        data = m.read(pointer, slots * 24)
        used = [i for i in range(slots) if bits[i // 8] & (1 << (i % 8))]
        if len(used) != slots - free:
            _fail("游戏建筑解锁状态正在变化，请稍后重试。")
        states = {}
        for index in used:
            asset, unlocked, available, flags = struct.unpack_from("<QBBB", data, index * 24)
            self.object_identity(asset)
            package = m.u64(asset + 0x20)
            self.object_identity(package)
            identifier = self.name(package + 0x18)
            if m.u64(package + 0x20) or self.name(asset + 0x18) != identifier.rsplit("/", 1)[-1]:
                _fail("无法确认建筑解锁资产的完整身份，未导入科技。")
            if identifier not in known_buildings:
                _fail("游戏出现图鉴尚未收录的建筑，请先更新游戏数据后重试。")
            if identifier in states or unlocked not in (0, 1) or available not in (0, 1) or flags not in (0, 1, 2, 3):
                _fail("游戏建筑解锁状态格式发生变化，未导入科技。")
            states[identifier] = {"unlocked": unlocked, "available": available, "flags": flags}
        if m.read(address, 0x50) != header or m.read(bit_address, len(bits)) != bits or m.read(pointer, len(data)) != data:
            _fail("读取期间建筑解锁状态发生变化，请重试。")
        # Native lookup returns false for an absent key. Prototype buildings and
        # several special structures legitimately have no entry in this map.
        return states

    def snapshot(self, state, expected, expected_buildings=None):
        m = self.memory
        guard = self.state_guard(state)
        if set(self.assets) != set(expected) or any(len(items) != 1 for items in self.assets.values()):
            _fail("运行中的游戏科技资产与图鉴不完整匹配，请先更新游戏数据并等待存档载入完成。")
        for resource, items in self.assets.items():
            asset = items[0]
            self.object_identity(asset)
            if m.i32(asset + 0x80) != expected[resource] or m.i32(asset + 0x38) != 0:
                _fail("游戏科技等级与图鉴数据不一致，请先更新游戏数据。")
        address = state["model"] + 0x5858
        header = m.read(address, 0x58)
        pointer, slots, capacity = struct.unpack_from("<Qii", header)
        num_bits, max_bits, _, free = struct.unpack_from("<4i", header, 0x28)
        if not (0 <= slots <= capacity <= 4096 and num_bits == slots and slots <= max_bits <= 4096 and 0 <= free <= slots):
            _fail("当前科技表不完整，未导入科技。")
        bit_address = struct.unpack_from("<Q", header, 0x20)[0] or address + 0x10
        bits = m.read(bit_address, (slots + 7) // 8) if slots else b""
        data = m.read(pointer, slots * 32) if slots else b""
        used = [i for i in range(slots) if bits[i // 8] & (1 << (i % 8))]
        if len(used) != slots - free:
            _fail("游戏科技表正在变化，请稍后重试。")
        levels = {key: 0 for key in expected}
        seen, raw_rows, ignored_effects = set(), [], 0
        for i in used:
            asset, effector, control = struct.unpack_from("<QQQ", data, i * 32)
            asset_id = self.object_identity(asset)
            if asset not in self.effects:
                _fail("当前效果类型不受支持，未导入科技。")
            if not control or not (m.read(control, 1)[0] & 1):
                _fail("游戏科技对象已失效，请重试。")
            effect = m.read(effector, 16)
            object_index, serial, upgrade, end_time = struct.unpack("<iiif", effect)
            if (object_index, serial) != asset_id:
                _fail("科技对象引用不一致，未导入科技。")
            name = self.name(asset + 0x18)
            package = m.u64(asset + 0x20)
            self.object_identity(package)
            resource = self.name(package + 0x18)
            if m.u64(package + 0x20) or resource.rsplit("/", 1)[-1] != name:
                _fail("无法确认科技资产的完整身份，未导入科技。")
            raw_rows.append((effector, control, effect))
            if resource.startswith("/Game/") and name.startswith("DA_Effect_"):
                # This same native policy map also holds time-limited event
                # effects. They are not researched building technologies.
                duration = m.i32(asset + 0x38)
                maximum = m.i32(asset + 0x80)
                if not 0 <= upgrade < maximum <= 100 or duration < 0 or not math.isfinite(end_time) or end_time < 0:
                    _fail("游戏临时效果尚未完整载入，请稍后重试。")
                ignored_effects += 1
                continue
            if not resource.startswith("/Game/Community/Boosters/DA_Booster_"):
                _fail("当前科技表包含未识别的效果，请更新图鉴程序后再读取。")
            if resource not in expected:
                _fail("游戏中存在图鉴尚未收录的建筑科技，请先更新游戏数据后重试。")
            if resource in seen:
                _fail("同一科技出现重复状态，未导入科技。")
            seen.add(resource)
            if self.assets[resource] != [asset]:
                _fail("当前科技与加载的资产不一致，未导入科技。")
            if m.i32(asset + 0x80) != expected[resource] or not 0 <= upgrade < expected[resource] or end_time != 0:
                _fail("游戏科技等级结构与图鉴数据不一致，请更新游戏数据后重试。")
            levels[resource] = upgrade + 1
        if m.read(address, 0x58) != header or (slots and (m.read(bit_address, len(bits)) != bits or m.read(pointer, len(data)) != data)):
            _fail("读取期间游戏科技发生变化，请重试。")
        for effector, control, effect in raw_rows:
            if m.read(effector, 16) != effect or not (m.read(control, 1)[0] & 1):
                _fail("读取期间游戏科技发生变化，请重试。")
        building_states = self.building_availability(state, expected_buildings) if expected_buildings is not None else {}
        if self.state_guard(state) != guard:
            _fail("读取期间切换了游戏存档，未导入科技。")
        return {"levels": levels, "guard": guard, "active_entries": len(used),
                "ignored_temporary_effects": ignored_effects,
                "building_states": building_states,
                "unlocked_buildings": sorted(identifier for identifier, item in building_states.items()
                                             if item["unlocked"] == 1 and item["available"] == 1),
                "map_name": self.name(state["world"] + 0x18)}


def _expected_technologies(dataset):
    rows = dataset.get("technologies", [])
    result = {}
    for row in rows:
        key, maximum = row.get("id"), row.get("max_level")
        if not isinstance(key, str) or not key.startswith("/Game/Community/Boosters/DA_Booster_") or key in result or type(maximum) is not int or not 1 <= maximum <= 100:
            _fail("图鉴科技数据不完整，请先更新游戏数据。")
        result[key] = maximum
    if not result:
        _fail("图鉴尚未载入建筑科技，请先更新游戏数据。")
    return result


def read_current_technologies(dataset, game_dir=None):
    """Return all dataset technology levels (including zero) or raise atomically.

    The caller must replace its selection only after this function succeeds.
    Two complete snapshots must agree; neither the dataset nor game is modified.
    """
    expected = _expected_technologies(dataset)
    building_rows = dataset.get("buildings", [])
    expected_buildings = {row["id"] for row in building_rows if isinstance(row, dict) and isinstance(row.get("id"), str)}
    if not expected_buildings or len(expected_buildings) != len(building_rows):
        _fail("图鉴建筑数据不完整，请先更新游戏数据。")
    memory = None
    try:
        process = _find_process(game_dir)
        memory = _Memory(process)
        version = _verify_image(memory, process["path"])
        reader = _WorldReader(memory)
        state = reader.find_state()
        first = reader.snapshot(state, expected, expected_buildings)
        time.sleep(0.05)
        second = reader.snapshot(state, expected, expected_buildings)
        if first != second:
            _fail("读取期间游戏科技或存档发生变化，请重试。")
        return {"levels": second["levels"], "pid": process["pid"],
                "process_path": process["path"], "source": "running_game",
                "read_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
                "technology_count": len(expected),
                "selected_count": sum(level > 0 for level in second["levels"].values()),
                "unlocked_buildings": second["unlocked_buildings"],
                "building_states": second["building_states"],
                "building_state_count": len(second["building_states"]),
                "map_name": second["map_name"], "read_only": True,
                "evidence": {**version, "active_entries": second["active_entries"],
                             "ignored_temporary_effects": second["ignored_temporary_effects"],
                             "consistent_snapshots": 2, "local_viewport_verified": True}}
    except LiveTechnologyError:
        raise
    except (OSError, ValueError, struct.error, UnicodeError) as error:
        raise LiveTechnologyError("无法完整读取当前游戏科技，原有设置未改变。请等待游戏载入完成后重试。") from error
    finally:
        if memory is not None:
            memory.close()
