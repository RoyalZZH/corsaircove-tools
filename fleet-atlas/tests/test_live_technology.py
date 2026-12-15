"""Safety/semantic boundaries for the read-only current-game technology adapter."""
import copy
import hashlib
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import live_technology as live


PREFIX = "/Game/Community/Boosters/"
A, B = PREFIX + "DA_Booster_A", PREFIX + "DA_Booster_B"
DATA = {"technologies": [{"id": A, "max_level": 5}, {"id": B, "max_level": 5}],
        "buildings": [{"id": "building-a"}]}


class Memory:
    def __init__(self):
        self.data = {}
        self.base = 0x100000
        self.closed = False

    def put(self, address, data):
        self.data.update({address + i: value for i, value in enumerate(data)})

    def read(self, address, size):
        try:
            return bytes(self.data[address + i] for i in range(size))
        except KeyError:
            raise live.LiveTechnologyError("unreadable test object")

    def u64(self, address):
        return struct.unpack("<Q", self.read(address, 8))[0]

    def i32(self, address):
        return struct.unpack("<i", self.read(address, 4))[0]

    def close(self):
        self.closed = True


class SnapshotFixture:
    def __init__(self, records=None, sparse=False):
        self.memory = m = Memory()
        self.reader = r = live._WorldReader.__new__(live._WorldReader)
        self.state = {"state": 0x18000, "model": 0x20000, "world": 0x28000}
        r.memory, r.base = m, m.base
        r.state_guard = Mock(return_value=("current local world",))
        r.assets = {A: [0x40000], B: [0x41000]}
        r.effects = {0x40000, 0x41000}
        identities = {0x40000: (10, 12), 0x41000: (20, 22)}
        r.object_identity = Mock(side_effect=lambda address: identities.get(address, (30, 32)))
        names = {self.state["world"] + 0x18: "map_Test"}
        r.name = Mock(side_effect=lambda address: names[address])
        self.records = records if records is not None else [(A, 0), (B, 4)]
        self.map_address = self.state["model"] + 0x5858
        self.elements = 0x30000
        total = len(self.records) + (1 if sparse else 0)
        header = bytearray(0x58)
        struct.pack_into("<Qii", header, 0, self.elements if total else 0, total, total)
        allocated = list(range(total))
        if sparse:
            allocated.remove(1)
        header[0x10] = sum(1 << index for index in allocated)
        struct.pack_into("<4i", header, 0x28, total, 128, -1, int(sparse))
        m.put(self.map_address, header)
        m.put(self.elements, bytes(total * 32))
        self.effectors = {}
        self.controls = {}
        for resource, address in [(A, 0x40000), (B, 0x41000)]:
            m.put(address + 0x38, struct.pack("<i", 0))
            m.put(address + 0x80, struct.pack("<i", 5))
        for row, (resource, level) in enumerate(self.records):
            index = allocated[row]
            asset = 0x40000 if resource == A else 0x41000 if resource == B else 0x42000 + row * 0x100
            effector, control, package = 0x50000 + row * 0x100, 0x60000 + row * 0x100, 0x70000 + row * 0x100
            self.effectors[resource], self.controls[resource] = effector, control
            r.effects.add(asset)
            identities.setdefault(asset, (30 + row, 32 + row))
            m.put(self.elements + index * 32, struct.pack("<QQQii", asset, effector, control, -1, 0))
            m.put(control, b"\x01")
            m.put(effector, struct.pack("<iiif", *identities[asset], level, 0))
            m.put(asset + 0x20, struct.pack("<Q", package))
            m.put(package + 0x20, bytes(8))
            m.put(asset + 0x38, struct.pack("<i", 0))
            m.put(asset + 0x80, struct.pack("<i", 5))
            names[asset + 0x18] = resource.rsplit("/", 1)[-1]
            names[package + 0x18] = resource

    def read(self):
        return self.reader.snapshot(self.state, {A: 5, B: 5})


class LiveSnapshotTests(unittest.TestCase):
    def test_zero_based_levels_and_unresearched_default(self):
        f = SnapshotFixture([(A, 0)])
        self.assertEqual(f.read()["levels"], {A: 1, B: 0})
        self.assertEqual(SnapshotFixture().read()["levels"], {A: 1, B: 5})

    def test_valid_empty_policy_map_is_all_zero(self):
        result = SnapshotFixture([]).read()
        self.assertEqual(result["levels"], {A: 0, B: 0})
        self.assertEqual(result["active_entries"], 0)

    def test_sparse_free_slot_is_not_read_as_technology(self):
        f = SnapshotFixture(sparse=True)
        f.memory.put(f.elements + 32, b"\xff" * 32)
        self.assertEqual(f.read()["levels"], {A: 1, B: 5})

    def test_unknown_active_building_technology_is_rejected(self):
        with self.assertRaisesRegex(live.LiveTechnologyError, "尚未收录"):
            SnapshotFixture([(PREFIX + "DA_Booster_New", 1)]).read()

    def test_missing_loaded_asset_does_not_become_unresearched(self):
        f = SnapshotFixture([(A, 0)])
        del f.reader.assets[B]
        with self.assertRaisesRegex(live.LiveTechnologyError, "不完整匹配"):
            f.read()

    def test_duplicate_asset_is_rejected(self):
        f = SnapshotFixture()
        f.reader.assets[A].append(0x42000)
        with self.assertRaises(live.LiveTechnologyError):
            f.read()

    def test_maximum_level_mismatch_is_rejected(self):
        f = SnapshotFixture()
        f.memory.put(0x41000 + 0x80, struct.pack("<i", 6))
        with self.assertRaisesRegex(live.LiveTechnologyError, "等级"):
            f.read()

    def test_negative_and_over_maximum_levels_are_rejected(self):
        for value in (-1, 5):
            with self.subTest(value=value), self.assertRaises(live.LiveTechnologyError):
                SnapshotFixture([(A, value)]).read()

    def test_timed_building_technology_is_rejected(self):
        f = SnapshotFixture()
        f.memory.put(f.effectors[A] + 12, struct.pack("<f", 100))
        with self.assertRaisesRegex(live.LiveTechnologyError, "等级结构"):
            f.read()

    def test_verified_temporary_effect_is_ignored(self):
        effect = PREFIX + "DA_Effect_AlchemistProductionBoost"
        f = SnapshotFixture([(A, 1), (effect, 0)])
        f.memory.put(f.effectors[effect] + 12, struct.pack("<f", 12345))
        f.memory.put(0x42100 + 0x38, struct.pack("<i", 1800))
        result = f.read()
        self.assertEqual(result["levels"], {A: 2, B: 0})
        self.assertEqual(result["ignored_temporary_effects"], 1)

    def test_verified_event_folder_effect_is_also_not_a_building_technology(self):
        effect = "/Game/Scripting/Community/Events/EventAssets/Choice_Modifiers/DA_Effect_Medicine_ProdMalus_50"
        f = SnapshotFixture([(A, 1), (effect, 0)])
        f.memory.put(f.effectors[effect] + 12, struct.pack("<f", 40294.4))
        f.memory.put(0x42100 + 0x38, struct.pack("<i", 1800))
        result = f.read()
        self.assertEqual(result["levels"], {A: 2, B: 0})
        self.assertEqual(result["ignored_temporary_effects"], 1)

    def test_invalid_weak_reference_or_control_rejects_entire_snapshot(self):
        for corrupt in ("serial", "control"):
            f = SnapshotFixture()
            if corrupt == "serial":
                f.memory.put(f.effectors[A] + 4, struct.pack("<i", 999))
            else:
                f.memory.put(f.controls[A], b"\0")
            with self.subTest(corrupt=corrupt), self.assertRaises(live.LiveTechnologyError):
                f.read()

    def test_partial_memory_read_does_not_return_partial_levels(self):
        f = SnapshotFixture()
        del f.memory.data[f.effectors[B]]
        with self.assertRaises(live.LiveTechnologyError):
            f.read()

    def test_changing_map_or_level_rejects_snapshot(self):
        for address_kind in ("map", "level"):
            f = SnapshotFixture()
            target = f.map_address if address_kind == "map" else f.effectors[A]
            original_read = f.memory.read
            times = 0
            def changing(address, size):
                nonlocal times
                data = original_read(address, size)
                if address == target:
                    times += 1
                    if times == 2:
                        return bytes([data[0] ^ 1]) + data[1:]
                return data
            f.memory.read = changing
            with self.subTest(address_kind=address_kind), self.assertRaisesRegex(live.LiveTechnologyError, "变化"):
                f.read()

    def test_changed_current_world_rejects_snapshot(self):
        f = SnapshotFixture()
        f.reader.state_guard.side_effect = [("world one",), ("world two",)]
        with self.assertRaisesRegex(live.LiveTechnologyError, "切换"):
            f.read()


class PublicReaderTests(unittest.TestCase):
    def run_reader(self, snapshots, error=None):
        memory = Memory()
        reader = Mock()
        reader.find_state.return_value = {}
        reader.snapshot.side_effect = error or snapshots
        process = {"pid": 7, "path": "game.exe", "base": memory.base}
        with patch.object(live, "_find_process", return_value=process), patch.object(live, "_Memory", return_value=memory), patch.object(live, "_verify_image", return_value={"game_build": "test"}), patch.object(live, "_WorldReader", return_value=reader), patch.object(live.time, "sleep"):
            try:
                result = live.read_current_technologies(DATA)
            finally:
                self.assertTrue(memory.closed)
        return result

    def test_complete_success_preserves_dataset_and_closes_handle(self):
        source = copy.deepcopy(DATA)
        snapshot = {"levels": {A: 1, B: 0}, "guard": (1,), "active_entries": 1,
                    "map_name": "current map", "ignored_temporary_effects": 0,
                    "building_states": {"building-a": {"unlocked": 1, "available": 1, "flags": 0}},
                    "unlocked_buildings": ["building-a"]}
        result = self.run_reader([snapshot, copy.deepcopy(snapshot)])
        self.assertEqual(DATA, source)
        self.assertEqual(result["technology_count"], 2)
        self.assertEqual(result["selected_count"], 1)
        self.assertEqual(result["source"], "running_game")
        self.assertTrue(result["read_only"])

    def test_disagreeing_double_snapshot_closes_handle_and_fails(self):
        first = {"levels": {A: 1, B: 0}}
        second = {"levels": {A: 2, B: 0}}
        with self.assertRaisesRegex(live.LiveTechnologyError, "变化"):
            self.run_reader([first, second])

    def test_read_error_closes_handle(self):
        with self.assertRaises(live.LiveTechnologyError):
            self.run_reader([], live.LiveTechnologyError("no active local world"))

    def test_missing_or_ambiguous_game_propagates_without_opening_memory(self):
        for message in ("未找到游戏", "检测到多个游戏"):
            with patch.object(live, "_find_process", side_effect=live.LiveTechnologyError(message)), patch.object(live, "_Memory") as memory:
                with self.subTest(message=message), self.assertRaisesRegex(live.LiveTechnologyError, message):
                    live.read_current_technologies(DATA)
                memory.assert_not_called()

    def test_invalid_dataset_never_opens_game(self):
        for dataset in ({}, {"technologies": DATA["technologies"] * 2}, {"technologies": [{"id": A, "max_level": True}]}):
            with patch.object(live, "_find_process") as find:
                with self.subTest(dataset=dataset), self.assertRaises(live.LiveTechnologyError):
                    live.read_current_technologies(dataset)
                find.assert_not_called()


class CurrentWorldGateTests(unittest.TestCase):
    def setUp(self):
        self.m = m = Memory()
        self.r = r = live._WorldReader.__new__(live._WorldReader)
        r.memory, r.base = m, m.base
        r.object_identity = Mock(return_value=(1, 2))
        self.state = {"state": 0x20000, "model": 0x30070, "world": 0x40000}
        m.put(m.base + live._GC_FLAG, b"\0")
        for address, value in [(0x20300, 0x30000), (0x30088, 0x40000),
                               (0x401B0, 0x20000), (0x40228, 0x50000),
                               (0x60000, 0x70000), (0x70078, 0x80000),
                               (0x80078, 0x40000), (0x80080, 0x50000),
                               (0x70030, 0x90000)]:
            m.put(address, struct.pack("<Q", value))
        m.put(0x50038, struct.pack("<Qii", 0x60000, 1, 4))
        m.put(0x30074, bytes(range(16)))

    def test_current_local_player_viewport_owns_world(self):
        self.assertEqual(self.r.state_guard(self.state)[2], 0x40000)

    def test_old_saved_world_with_different_current_viewport_is_rejected(self):
        self.m.put(0x80078, struct.pack("<Q", 0xA0000))
        with self.assertRaisesRegex(live.LiveTechnologyError, "当前玩家"):
            self.r.state_guard(self.state)

    def test_main_menu_without_local_controller_is_rejected(self):
        self.m.put(0x70030, bytes(8))
        with self.assertRaisesRegex(live.LiveTechnologyError, "载入"):
            self.r.state_guard(self.state)

    def test_loading_or_garbage_collection_is_rejected(self):
        self.m.put(self.m.base + live._GC_FLAG, b"\x01")
        with self.assertRaisesRegex(live.LiveTechnologyError, "切换场景"):
            self.r.state_guard(self.state)


class BuildingAvailabilityTests(unittest.TestCase):
    def fixture(self, records=((1, 1), (0, 1), (1, 0)), sparse=False):
        m = Memory()
        r = live._WorldReader.__new__(live._WorldReader)
        r.memory = m
        r.object_identity = Mock(return_value=(1, 2))
        state = {"model": 0x20000}
        address = state["model"] + 0x65E8
        pointer, count = 0x30000, len(records) + int(sparse)
        header = bytearray(0x50)
        struct.pack_into("<Qii", header, 0, pointer, count, count)
        used = [i for i in range(count) if not sparse or i != 1]
        header[0x10] = sum(1 << i for i in used)
        struct.pack_into("<4i", header, 0x28, count, 128, -1, int(sparse))
        m.put(address, header)
        m.put(pointer, b"\xff" * count * 24)
        names, expected = {}, set()
        for i, ((unlocked, available), index) in enumerate(zip(records, used)):
            asset, package = 0x40000 + i * 0x100, 0x50000 + i * 0x100
            identifier = f"/Game/Buildings/Building_{i}"
            expected.add(identifier)
            m.put(pointer + index * 24, struct.pack("<QBBB13x", asset, unlocked, available, 0))
            m.put(asset + 0x20, struct.pack("<Q", package))
            m.put(package + 0x20, bytes(8))
            names[asset + 0x18], names[package + 0x18] = identifier.rsplit("/", 1)[-1], identifier
        r.name = Mock(side_effect=lambda item: names[item])
        return r, m, state, expected, address, pointer

    def test_both_unlock_and_availability_must_equal_one(self):
        r, _, state, expected, _, _ = self.fixture()
        result = r.building_availability(state, expected)
        self.assertEqual([key for key, value in result.items() if value["unlocked"] == value["available"] == 1], ["/Game/Buildings/Building_0"])

    def test_sparse_holes_ignored_and_absent_prototype_remains_locked(self):
        r, _, state, expected, _, _ = self.fixture(sparse=True)
        expected.add("/Game/Buildings/Building_PrototypeWithoutEntry")
        result = r.building_availability(state, expected)
        self.assertEqual(len(result), 3)
        self.assertNotIn("/Game/Buildings/Building_PrototypeWithoutEntry", result)

    def test_empty_building_map_is_not_a_complete_loaded_game(self):
        r, _, state, expected, _, _ = self.fixture(())
        with self.assertRaisesRegex(live.LiveTechnologyError, "尚未完整载入"):
            r.building_availability(state, expected)

    def test_unknown_asset_and_enum_reject_entire_map(self):
        for problem in ("unknown", "enum"):
            r, m, state, expected, _, pointer = self.fixture()
            if problem == "unknown":
                expected.clear()
            else:
                m.put(pointer + 8, b"\x02")
            with self.subTest(problem=problem), self.assertRaises(live.LiveTechnologyError):
                r.building_availability(state, expected)

    def test_changing_building_state_rejects_snapshot(self):
        r, m, state, expected, _, pointer = self.fixture()
        original, times = m.read, 0
        def read(address, size):
            nonlocal times
            data = original(address, size)
            if address == pointer:
                times += 1
                if times == 2:
                    return data[:8] + bytes([1 - data[8]]) + data[9:]
            return data
        m.read = read
        with self.assertRaisesRegex(live.LiveTechnologyError, "发生变化"):
            r.building_availability(state, expected)


class ImageCompatibilityTests(unittest.TestCase):
    def check_image(self, modify_file=False, modify_memory=False, timestamp=None):
        data = bytearray(0x400)
        data[:2] = b"MZ"
        struct.pack_into("<I", data, 0x3C, 0x80)
        data[0x80:0x84] = b"PE\0\0"
        struct.pack_into("<H", data, 0x86, 1)
        struct.pack_into("<I", data, 0x88, live._TIMESTAMP if timestamp is None else timestamp)
        struct.pack_into("<H", data, 0x94, 0xF0)
        struct.pack_into("<H", data, 0x98, 0x20B)
        struct.pack_into("<8sIIII", data, 0x188, b".text", 0x100, 0x1000, 0x100, 0x200)
        data[0x200:0x204] = b"code"
        signature = (0x1000, 4, hashlib.sha256(b"code").hexdigest())
        m = Memory()
        m.put(m.base + 0x80, data[0x80:0x98])
        m.put(m.base + 0x1000, b"fake" if modify_memory else b"code")
        if modify_file:
            data[0x200] ^= 1
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "game.exe"
            path.write_bytes(data)
            with patch.object(live, "_CODE_SIGNATURES", (signature,)), patch.object(live, "_DESCRIPTOR_SIGNATURES", ()):
                return live._verify_image(m, path)

    def test_compatible_native_code_is_accepted(self):
        self.assertEqual(self.check_image()["game_build"], live._BUILD)

    def test_unknown_build_is_rejected(self):
        with self.assertRaisesRegex(live.LiveTechnologyError, "尚未适配"):
            self.check_image(timestamp=1)

    def test_changed_structure_is_rejected(self):
        with self.assertRaisesRegex(live.LiveTechnologyError, "结构"):
            self.check_image(modify_file=True)

    def test_running_image_differs_from_disk_is_rejected(self):
        with self.assertRaisesRegex(live.LiveTechnologyError, "磁盘程序"):
            self.check_image(modify_memory=True)


if __name__ == "__main__":
    unittest.main()
