"""Isolated execution of the actual Gambling Den lifecycle and payment code.

UObject class/weak-handle resolution, operational-status getters, settings lookup,
powf and notifications use controlled fixtures.  Expiry, price decay, price and
dice-count queries, coin-ledger mutation, same-region propagation, and both new
helpers execute actual x64 instructions.  No running game is accessed.
"""
import ctypes
import itertools
import json
import math
import struct
import sys

import inspect_pe as pe
import buff_renew_patch as patch
from patch_storage import raw
from unicorn import Uc, UC_ARCH_X86, UC_MODE_64, UC_HOOK_CODE
from unicorn.x86_const import *


STACK, MODEL, BUILDINGS, RUNTIMES, DISTRICTS, ASSETS, MISC = (
    0x100000, 0x200000, 0x300000, 0x400000, 0x500000, 0x600000, 0x700000
)
LIST, WEAK, CLASS, SETTINGS, COIN, STORAGE, JOURNAL, WORLD, STOP, OWNERS = (
    MISC, MISC + 0x1000, MISC + 0x2000, MISC + 0x3000, MISC + 0x4000,
    MISC + 0x5000, MISC + 0x6000, MISC + 0x7000, MISC + 0x8000, MISC + 0x9000,
)
REGISTERS = [
    UC_X86_REG_RBX, UC_X86_REG_RBP, UC_X86_REG_RSI, UC_X86_REG_RDI,
    UC_X86_REG_R12, UC_X86_REG_R13, UC_X86_REG_R14, UC_X86_REG_R15,
    *range(UC_X86_REG_XMM6, UC_X86_REG_XMM15 + 1),
]


def f32(value):
    try:
        return struct.unpack("<f", struct.pack("<f", value))[0]
    except OverflowError:
        return math.copysign(math.inf, value)


def float_register(uc, register, value):
    uc.reg_write(register, int.from_bytes(struct.pack("<f", f32(value)), "little"))


class Lifecycle:
    def __init__(self, image, base=pe.base):
        self.uc = Uc(UC_ARCH_X86, UC_MODE_64)
        self.base = base
        uc = self.uc
        for address in (STACK, MODEL, BUILDINGS, RUNTIMES, DISTRICTS, ASSETS, MISC):
            uc.mem_map(address, 0x10000)
        native_pages = (
            0x5B57000, 0x5B50000, 0x5B51000, 0x5B48000, 0x5B46000,
            0x5B62000, 0x5B4E000, 0x593A000, 0x169D000, 0x169A000,
            0x5C7B000, 0x5B40000, 0x5B1E000, 0x5B55000, 0x1695000,
            0x5E88000, 0x8244000, 0xAD29000,
        )
        for rva in native_pages:
            uc.mem_map(base + rva, 0x1000)
            if rva != 0xAD29000:
                off = pe.raw(rva)
                uc.mem_write(base + rva, bytes(image[off:off + 0x1000]))
        uc.mem_map(base + patch.CAVE, 0x1000)
        uc.mem_write(base + patch.CAVE, bytes(image[raw(patch.CAVE):raw(patch.CAVE) + 0x1000]))
        # A separate Sea Legs periodic hook may share the controller entry.
        # Isolate this test to the Gambling Den lifecycle; both features share
        # the actual pending-coin helper tested here.
        entry = 0x5B5768A
        uc.mem_write(base + entry, pe.data[pe.raw(entry):pe.raw(entry) + 7])
        uc.hook_add(UC_HOOK_CODE, self.hook)
        self.call_counts = {}
        self.payment_requests = []
        self.building_options = {}

    def qword(self, address):
        return struct.unpack("<Q", self.uc.mem_read(address, 8))[0]

    def int32(self, address):
        return struct.unpack("<i", self.uc.mem_read(address, 4))[0]

    def float32(self, address):
        return struct.unpack("<f", self.uc.mem_read(address, 4))[0]

    def return_from_fixture(self):
        uc = self.uc
        rsp = uc.reg_read(UC_X86_REG_RSP)
        assert rsp % 16 == 8, hex(rsp)
        uc.reg_write(UC_X86_REG_RIP, self.qword(rsp))
        uc.reg_write(UC_X86_REG_RSP, rsp + 8)

    def hook(self, uc, address, size, user):
        rva = address - self.base
        controlled = False
        if rva in (
            0x5B48300, 0x5B57180, 0x5B50870, 0x5B511B0, 0x5B500A0,
            0x5B50170, 0x5B46810, 0x5B62350, patch.PENDING_COIN_AVAILABLE,
        ):
            assert uc.reg_read(UC_X86_REG_RSP) % 16 == 8
            self.call_counts[rva] = self.call_counts.get(rva, 0) + 1
            if rva == 0x5B62350:
                assert uc.reg_read(UC_X86_REG_RCX) == MODEL
                assert uc.reg_read(UC_X86_REG_RDX) == COIN
                assert uc.reg_read(UC_X86_REG_R9D) == 0
                assert uc.mem_read(uc.reg_read(UC_X86_REG_RSP) + 0x28, 1) == b"\1"
                self.payment_requests.append(uc.reg_read(UC_X86_REG_R8D))
        if rva == 0x593A090:
            uc.reg_write(UC_X86_REG_RAX, CLASS)
            controlled = True
        elif rva in (0x5C7B420, 0x5C7B620, 0x5C7B3B0):
            options = self.building_options[uc.reg_read(UC_X86_REG_RCX)]
            key, default = {
                0x5C7B420: ("constructed", True),
                0x5C7B620: ("paused", False),
                0x5C7B3B0: ("demolished", False),
            }[rva]
            uc.reg_write(UC_X86_REG_EAX, int(options.get(key, default)))
            controlled = True
        elif rva == 0x5E880F0:
            uc.reg_write(UC_X86_REG_RAX, SETTINGS if self.settings_present else 0)
            controlled = True
        elif rva == 0x169D2A0:
            address = uc.reg_read(UC_X86_REG_RCX)
            valid = self.qword(address) != 0 and uc.mem_read(address + 0x6C, 1)[0]
            uc.reg_write(UC_X86_REG_EAX, int(bool(valid)))
            controlled = True
        elif rva == 0x169A7A0:
            uc.reg_write(UC_X86_REG_RAX, self.qword(uc.reg_read(UC_X86_REG_RCX)))
            controlled = True
        elif rva == 0x5B1E940:
            uc.reg_write(UC_X86_REG_EAX, 1)  # Actual Coin asset Category = 1.
            controlled = True
        elif rva == 0x1695FE0:
            uc.mem_write(
                uc.reg_read(UC_X86_REG_RCX),
                uc.mem_read(uc.reg_read(UC_X86_REG_RDX), 8),
            )
            controlled = True
        elif rva == 0x8244F58:
            x = struct.unpack("<f", (uc.reg_read(UC_X86_REG_XMM0) & 0xFFFFFFFF).to_bytes(4, "little"))[0]
            y = struct.unpack("<f", (uc.reg_read(UC_X86_REG_XMM1) & 0xFFFFFFFF).to_bytes(4, "little"))[0]
            try:
                result = math.pow(x, y)
            except OverflowError:
                result = math.inf
            float_register(uc, UC_X86_REG_XMM0, result)
            controlled = True
        elif rva in (0x5B401C0, 0x5B55A50):
            controlled = True
        if controlled:
            self.return_from_fixture()

    def configure(self, buildings=None, entries=None, now=1000.0,
                  settings_present=True, coin_present=True, central=True):
        buildings = buildings or [{}]
        entries = entries if entries is not None else [(10000, 10000, 0)]
        self.building_options = {}
        self.settings_present = settings_present
        self.call_counts = {}
        self.payment_requests = []
        self.now = now
        self.entry_count = len(entries)
        self.building_count = len(buildings)
        uc = self.uc
        for region in (MODEL, BUILDINGS, RUNTIMES, DISTRICTS, ASSETS, MISC):
            uc.mem_write(region, b"\0" * 0x10000)
        uc.mem_write(MODEL + 0x18, struct.pack("<Q", WORLD))
        uc.mem_write(MODEL + 0x1928, struct.pack("<Qii", LIST, len(buildings), len(buildings)))
        uc.mem_write(MODEL + 0x2BD8, struct.pack("<Qii", STORAGE, len(entries), len(entries)))
        uc.mem_write(MODEL + 0x2D18, struct.pack("<Qii", JOURNAL, 0, 128))
        uc.mem_write(MODEL + 0x4C1C, struct.pack("<f", now))
        uc.mem_write(MODEL + 0x4F60, struct.pack("<Q", MISC + 0xF000))
        uc.mem_write(SETTINGS + 0x158, struct.pack("<Q", COIN if coin_present else 0))
        uc.mem_write(COIN + 0xB2, bytes([central]))
        uc.mem_write(CLASS + 0x30, struct.pack("<Qi", CLASS + 0x100, 0))
        uc.mem_write(CLASS + 0x100, struct.pack("<Q", CLASS + 0x30))
        self.buildings = buildings
        groups = {}
        for index, options in enumerate(buildings):
            building = BUILDINGS + index * 0x1000
            runtime = RUNTIMES + index * 0x1000
            asset = ASSETS + index * 0x100
            group = options.get("group", index)
            groups.setdefault(group, []).append(index)
            district = DISTRICTS + group * 0x1000
            self.building_options[building] = options
            uc.mem_write(LIST + index * 16, struct.pack("<QQ", building, WEAK + index * 4))
            uc.mem_write(WEAK + index * 4, bytes([options.get("valid", True), 0, 10, 0]))
            uc.mem_write(building + 0x10, bytes([options.get("deleting", False)]))
            if options.get("owner_component", True):
                owner = OWNERS + index * 0x100
                uc.mem_write(building + 0x2A8, struct.pack("<Q", owner))
                uc.mem_write(owner + 0x59, bytes([options.get("player", True)]))
            uc.mem_write(building + 0x328, struct.pack("<Q", runtime if options.get("has_runtime", True) else 0))
            uc.mem_write(building + 0x2F8, struct.pack("<Q", building + 0x800))
            uc.mem_write(building + 0x810, struct.pack("<QQ", district, WEAK + 0x200 + group * 4))
            uc.mem_write(WEAK + 0x200 + group * 4, bytes([1, 0, 10, 0]))
            uc.mem_write(district + 0x2E8, struct.pack("<Q", district + 0x400))
            uc.mem_write(runtime, struct.pack("<Qii", runtime + 0x100, 1, 1))
            uc.mem_write(runtime + 0x100, struct.pack("<Q", asset))
            uc.mem_write(runtime + 0x18, struct.pack(
                "<fBB2xii f", options.get("expiry", now - 1),
                options.get("active", True), options.get("has_active", True),
                options.get("sum", 3), options.get("counter", 1),
                options.get("price_expiry", now + 100),
            ))
            uc.mem_write(asset + 0x10, struct.pack("<Q", CLASS))
            uc.mem_write(asset + 0x28, struct.pack("<f", options.get("duration", 3600)))
            uc.mem_write(asset + 0x38, struct.pack(
                "<iiif", options.get("dice", 1), options.get("price", 120),
                options.get("factor", 2), options.get("price_period", 600),
            ))
        for group, indices in groups.items():
            district_data = DISTRICTS + group * 0x1000 + 0x400
            array = MISC + 0xA000 + group * 0x100
            uc.mem_write(district_data + 0x240, struct.pack("<Qii", array, len(indices), len(indices)))
            for slot, index in enumerate(indices):
                uc.mem_write(array + slot * 16, struct.pack("<QQ", BUILDINGS + index * 0x1000, WEAK + index * 4))
        for index, values in enumerate(entries):
            actual, remaining, reserved, *extras = values
            coin, valid = (extras + [True, True])[:2] if extras else (True, True)
            entry = STORAGE + index * 0x78
            uc.mem_write(entry + 8, struct.pack("<Q", COIN if coin else COIN + 0x200))
            uc.mem_write(entry + 0x10, struct.pack("<i", actual))
            uc.mem_write(entry + 0x28, struct.pack("<ii", remaining, reserved))
            uc.mem_write(entry + 0x74, bytes([valid]))
        uc.mem_write(STOP, b"\xcc")

    def execute(self, rva, args):
        uc = self.uc
        initial = [0x123400 + index for index in range(len(REGISTERS))]
        for register, value in zip(REGISTERS, initial):
            uc.reg_write(register, value)
        rsp = STACK + 0x8008
        uc.mem_write(rsp, struct.pack("<Q", STOP))
        uc.reg_write(UC_X86_REG_RSP, rsp)
        for register, value in args:
            uc.reg_write(register, value)
        uc.emu_start(self.base + rva, STOP, count=100000)
        assert uc.reg_read(UC_X86_REG_RIP) == STOP
        assert uc.reg_read(UC_X86_REG_RSP) == rsp + 8
        assert [uc.reg_read(register) for register in REGISTERS] == initial
        return uc.reg_read(UC_X86_REG_EAX)

    def tick(self):
        self.execute(0x5B57680, [(UC_X86_REG_RCX, MODEL)])
        return self.snapshot()

    def available(self):
        return self.execute(patch.PENDING_COIN_AVAILABLE, [
            (UC_X86_REG_RCX, MODEL), (UC_X86_REG_RDX, COIN)
        ])

    def snapshot(self):
        return {
            "payment_requests": self.payment_requests.copy(),
            "entries": [
                {
                    "actual": self.int32(STORAGE + index * 0x78 + 0x10),
                    "remaining": self.int32(STORAGE + index * 0x78 + 0x28),
                    "reserved": self.int32(STORAGE + index * 0x78 + 0x2C),
                }
                for index in range(self.entry_count)
            ],
            "effects": [
                {
                    "active": bool(self.uc.mem_read(RUNTIMES + index * 0x1000 + 0x1C, 1)[0]),
                    "has_active": bool(self.uc.mem_read(RUNTIMES + index * 0x1000 + 0x1D, 1)[0]),
                    "expiry": self.float32(RUNTIMES + index * 0x1000 + 0x18),
                    "sum": self.int32(RUNTIMES + index * 0x1000 + 0x20),
                    "counter": self.int32(RUNTIMES + index * 0x1000 + 0x24),
                    "price_expiry": self.float32(RUNTIMES + index * 0x1000 + 0x28),
                }
                for index in range(self.building_count)
            ],
        }


def windows_unwind_checks():
    """Ask Windows itself to unwind synthetic contexts for both new functions."""
    if sys.platform != "win32":
        return {"executed": False, "reason": "RtlVirtualUnwind requires Windows"}
    class RuntimeFunction(ctypes.Structure):
        _fields_ = [("BeginAddress", ctypes.c_uint32), ("EndAddress", ctypes.c_uint32),
                    ("UnwindData", ctypes.c_uint32)]
    api = ctypes.WinDLL("ntdll").RtlVirtualUnwind
    api.argtypes = [
        ctypes.c_uint32, ctypes.c_uint64, ctypes.c_uint64,
        ctypes.POINTER(RuntimeFunction), ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_uint64), ctypes.c_void_p,
    ]
    api.restype = ctypes.c_void_p
    image = ctypes.create_string_buffer(0x4000)
    address = ctypes.addressof(image)
    base = address - patch.CAVE
    for rva, data in (
        (patch.CAVE, patch.stub), (patch.UNWIND, patch.unwind),
        (patch.PENDING_COIN_AVAILABLE, patch.pending_stub),
        (patch.PENDING_UNWIND, patch.pending_unwind),
    ):
        ctypes.memmove(base + rva, data, len(data))
    cases = 0
    register_offsets = {"rbx": 144, "rbp": 160, "rsi": 168, "rdi": 176}
    for runtime, pushes, allocation, prologue in (
        (patch.RUNTIME_FUNCTIONS[0], ("rbx", "rsi", "rdi"), 0x40, 7),
        (patch.RUNTIME_FUNCTIONS[1], ("rbx", "rbp", "rsi", "rdi"), 0x28, 8),
    ):
        function = RuntimeFunction(*runtime)
        for offset in [*range(len(pushes) + 1), prologue, prologue + 3]:
            stack = ctypes.create_string_buffer(0x1000)
            caller_rsp = ((ctypes.addressof(stack) + 0x800) & ~15) + 8
            context = ctypes.create_string_buffer(1232)
            return_address = 0x123456789ABC
            struct.pack_into("<Q", stack, caller_rsp - ctypes.addressof(stack), return_address)
            expected = {name: 0xABC000 + i for i, name in enumerate(register_offsets)}
            for name, field in register_offsets.items():
                struct.pack_into("<Q", context, field, expected[name])
            completed_pushes = min(offset, len(pushes))
            for index, name in enumerate(pushes[:completed_pushes]):
                ctypes.c_uint64.from_address(caller_rsp - 8 * (index + 1)).value = expected[name]
            rsp = caller_rsp - 8 * completed_pushes
            if offset >= prologue:
                rsp -= allocation
                for name in pushes:
                    struct.pack_into("<Q", context, register_offsets[name], 0xFED123)
            pc = base + runtime[0] + offset
            struct.pack_into("<I", context, 48, 0x10000B)
            struct.pack_into("<Q", context, 152, rsp)
            struct.pack_into("<Q", context, 248, pc)
            handler_data = ctypes.c_void_p()
            frame = ctypes.c_uint64()
            api(0, base, pc, ctypes.byref(function), context,
                ctypes.byref(handler_data), ctypes.byref(frame), None)
            assert struct.unpack_from("<Q", context, 152)[0] == caller_rsp + 8
            assert struct.unpack_from("<Q", context, 248)[0] == return_address
            for name, field in register_offsets.items():
                assert struct.unpack_from("<Q", context, field)[0] == expected[name], (name, offset)
            cases += 1
    return {"executed": True, "actual_windows_RtlVirtualUnwind_cases": cases, "passed": cases}


def verify(image):
    life = Lifecycle(image)
    lifecycle_cases = 0
    pending_cases = 0
    for dice, counter, price_expired, balance in itertools.product(
        (1, 2, 4), (0, 1, 2, 4), (False, True), (0, 60, 120, 500, 10000)
    ):
        options = {
            "dice": dice, "counter": counter,
            "price_expiry": 999 if price_expired else 1100,
        }
        effective_counter = max(0, counter - int(price_expired and counter > 0))
        cost = int(f32(f32(math.pow(2, effective_counter - 1)) * 120)) * dice
        life.configure([options], [(balance, balance, 0)])
        result = life.tick()
        expected_paid = balance >= cost
        assert result["payment_requests"] == ([cost] if expected_paid else []), (options, balance, result)
        assert result["entries"][0]["remaining"] == balance - (cost if expected_paid else 0)
        effect = result["effects"][0]
        assert effect["has_active"] == expected_paid
        if expected_paid:
            assert effect["sum"] == dice * 6
            assert effect["expiry"] == 4600
            assert effect["counter"] == effective_counter + 1
            assert effect["price_expiry"] == 1600
        # A second controller pass at the same time must charge nothing again.
        again = life.tick()
        assert again["payment_requests"] == result["payment_requests"]
        assert again["entries"] == result["entries"]
        lifecycle_cases += 1
    for options in (
        {"player": False}, {"constructed": False}, {"paused": True},
        {"demolished": True}, {"deleting": True}, {"valid": False},
        {"has_runtime": False}, {"active": False}, {"has_active": False},
        {"expiry": 1000}, {"expiry": 1001}, {"dice": 0}, {"dice": -1},
        {"dice": 0x15555556}, {"counter": -1}, {"counter": 0x7FFFFFFF},
        {"duration": 0}, {"duration": -1}, {"duration": float("nan")},
        {"duration": float("inf")}, {"price": 0}, {"price": -1},
        {"price": 0x7FFFFFFF, "dice": 2}, {"counter": 64},
    ):
        life.configure([options])
        result = life.tick()
        assert not result["payment_requests"], (options, result)
        assert result["entries"][0]["remaining"] == 10000
        lifecycle_cases += 1
    for kwargs in (
        {"settings_present": False}, {"coin_present": False}, {"central": False}
    ):
        life.configure(**kwargs)
        assert not life.tick()["payment_requests"], kwargs
        lifecycle_cases += 1
    # Missing ownership component is explicitly Player in the original tag code.
    life.configure([{"owner_component": False}])
    assert life.tick()["payment_requests"] == [120]
    lifecycle_cases += 1
    pending_scenarios = [
        ([], 0),
        ([(1000, 1000, 0)], 1000),
        ([(1000, 700, 100)], 600),
        ([(1000, 1200, 100)], 900),
        ([(1000, -1, 0)], 0),
        ([(1000, 1000, -1)], 0),
        ([(100, 60, 20), (100, 100, 0)], 40),
        ([(100, 100, 20), (100, 60, 20), (100, 100, 0)], 120),
        ([(0, 0, 0), (100, 100, 0)], 100),
        ([(100, 100, 0, False), (200, 200, 0)], 200),
        ([(100, 100, 0, True, False), (200, 200, 0)], 200),
        ([(0x7FFFFFFF, 0x7FFFFFFF, 0), (100, 100, 0)], 0x7FFFFFFF),
    ]
    for entries, expected in pending_scenarios:
        life.configure(entries=entries)
        assert life.available() == expected, (entries, expected, life.available())
        pending_cases += 1
    # Same district: native propagation shares one payment and one expiry.
    for count in (2, 3, 4):
        life.configure([{"group": 0, "dice": 2} for _ in range(count)])
        result = life.tick()
        assert result["payment_requests"] == [count * 2 * 120]
        assert all(effect["sum"] == count * 2 * 6 for effect in result["effects"])
        assert all(effect["expiry"] == 4600 for effect in result["effects"])
        lifecycle_cases += 1
    # Separate districts: ActualAmount has not caught up yet, but pending
    # RemainingAmount prevents the second automatic purchase from overspending.
    for entries, expected_payments in (
        ([(200, 200, 0)], [120]),
        ([(240, 240, 0)], [120, 120]),
        ([(500, 200, 0)], [120]),
        ([(500, 240, 0)], [120, 120]),
        ([(500, 240, 10)], [120]),
        ([(100, 60, 0), (500, 500, 0)], []),
        ([(100, 100, 0), (500, 500, 0)], [120]),
    ):
        life.configure([{"group": 0}, {"group": 1}], entries)
        result = life.tick()
        assert result["payment_requests"] == expected_payments, (entries, result)
        assert all(entry["remaining"] >= entry["reserved"] for entry in result["entries"])
        lifecycle_cases += 1
    # Only one original price decay per strict deadline, even when several
    # expiring regions cause the original cost controller to be consulted.
    life.configure([
        {"group": 0, "counter": 3, "price_expiry": 999},
        {"group": 1, "counter": 3, "price_expiry": 999},
    ])
    result = life.tick()
    assert result["payment_requests"] == [240, 240]
    assert [effect["counter"] for effect in result["effects"]] == [3, 3]
    life.configure([{"counter": 3, "price_expiry": 1000}])
    assert life.tick()["payment_requests"] == [480]
    lifecycle_cases += 2
    # RIP-relative call destinations retain their meaning after ASLR.
    relocated = Lifecycle(image, base=pe.base + 0x10000000)
    relocated.configure([{"group": 0}, {"group": 0}])
    assert relocated.tick()["payment_requests"] == [240]
    lifecycle_cases += 1
    return {
        "native_lifecycle_scenarios": lifecycle_cases,
        "native_pending_coin_query_scenarios": pending_cases,
        "native_expiry_price_decay_cost_dice_count_and_propagation_executed": True,
        "actual_native_coin_removal_instructions_executed": True,
        "same_region_multiple_buildings_charge_once": True,
        "same_tick_multiple_regions_consider_pending_coin_debits": True,
        "native_entry_order_prevents_pending_entry_overdraft": True,
        "insufficient_funds_follow_original_expiry_without_automatic_later_reactivation": True,
        "player_owner_and_operational_state_checked": True,
        "only_already_active_expired_effects_attempt_renewal": True,
        "price_decay_strict_deadline_and_no_duplicate_decay_checked": True,
        "zero_dice_and_integer_overflow_rejected": True,
        "nonvolatile_registers_stack_alignment_and_aslr_checked": True,
        "windows_unwind": windows_unwind_checks(),
        "runtime_gameplay_verified": False,
        "controlled_environment_boundaries": [
            "UObject class and weak-handle resolution.",
            "Building construction, pause and demolition status getters.",
            "Settings lookup, CRT powf and notifications.",
            "The independent Sea Legs controller entry hook is excluded here.",
        ],
    }


if __name__ == "__main__":
    image = bytearray(pe.data)
    for entry in patch.PATCHES:
        start = entry["offset"]
        before, after = bytes.fromhex(entry["before"]), bytes.fromhex(entry["after"])
        assert image[start:start + len(before)] == before
        image[start:start + len(after)] = after
    result = verify(image)
    (pe.ROOT / "buff_renew_results.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
