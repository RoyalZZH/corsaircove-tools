"""Execute Sea Shrine wrapper, pending balance and native removal in isolation.

The native controller is observed as a call and can apply a prior payment.
Ship ownership/status/count, UObject getters and native grant queuing are
controlled fixtures. The complete new wrapper and shared balance helper,
native structure availability, and native Coin removal execute x64 instructions.
"""
import struct

import inspect_pe as pe
import sea_renew_patch as patch
import buff_renew_patch as gambling
from buff_renew_verify import (
    Lifecycle, MODEL, STACK, BUILDINGS, RUNTIMES, ASSETS, LIST, WEAK,
    SETTINGS, COIN, STORAGE, WORLD, STOP, OWNERS,
)
from unicorn.x86_const import *

SEA = 0x800000
SEA_CLASS, FLOW_CLASS, SEA_SETTINGS = SEA, SEA + 0x100, SEA + 0x200
SEA_EFFECT, FLOW_EFFECT, ACTION = SEA + 0x1000, SEA + 0x1100, SEA + 0x1200
COST_DATA, HISTORY_DATA, SHIP_DATA = SEA + 0x2000, SEA + 0x3000, SEA + 0x4000
COST_BITS, HISTORY_BITS, SHIP_BITS = SEA + 0x5000, SEA + 0x5100, SEA + 0x5200
SHIPS, SHIP_WEAK = SEA + 0x6000, SEA + 0xF000
TAG = 0x0000000100012345


class Shrine(Lifecycle):
    def __init__(self, code, base=pe.base):
        image = bytearray(pe.data)
        for item in gambling.PATCHES:
            replacement = bytes.fromhex(item["after"])
            image[item["offset"]:item["offset"] + len(replacement)] = replacement
        super().__init__(image, base)
        del image
        self.uc.mem_map(SEA, 0x20000)
        self.uc.mem_map(base + patch.CAVE, 0x2000)
        self.uc.mem_write(base + patch.CAVE, code)
        existing = {begin for begin, _, _ in self.uc.mem_regions()}
        for rva in set(patch.NATIVE.values()):
            page = base + (rva & ~0xFFF)
            if page not in existing:
                self.uc.mem_map(page, 0x1000)
                self.uc.mem_write(page, b"\xC3" * 0x1000)
                existing.add(page)

    def configure_sea(self, ships=None, now=1000.0, timestamp=0.0,
                      entries=None, buildings=None, **options):
        super().configure(entries=entries, now=now, buildings=buildings,
                          settings_present=options.get("coin_settings", True),
                          coin_present=options.get("coin", True),
                          central=options.get("central", True))
        u = self.uc
        u.mem_write(SEA, bytes(0x20000))
        self.options = options
        self.grants = []
        self.original_calls = 0
        self.native_order = []
        self.weak_counts = {}
        self.ship_options = {}
        self.w32(MODEL + 0x60FC, options.get("shrine_count", 1))
        self.w64(SEA_SETTINGS + 0x2D0, SEA_EFFECT)
        self.w32(SEA_SETTINGS + 0x2C8, options.get("max_sea_legs", 3))
        self.w32(SEA_SETTINGS + 0x2E0, options.get("category_count", 6))
        self.w64(SEA_EFFECT + 0x10, SEA_CLASS)
        self.w64(FLOW_EFFECT + 0x10, FLOW_CLASS)
        self.w64(FLOW_EFFECT + 0x28, ACTION)
        self.w32(FLOW_EFFECT + 0x30, options.get("action_count", 1))
        u.mem_write(ACTION, bytes([options.get("per_structure", False)]))
        u.mem_write(ACTION + 4, struct.pack("<f", options.get("cooldown", 600.0)))
        u.mem_write(ACTION + 0x58, bytes([options.get("auto_cooldown", True)]))
        self.w64(ACTION + 0x5C, options.get("tag", TAG))
        self.w64(ACTION + 0x88, 0 if options.get("missing_flow") else SEA + 0x1600)
        for index in range(self.building_count):
            runtime = RUNTIMES + index * 0x1000
            self.w64(runtime + 0x100, SEA_EFFECT if not options.get("wrong_building") else SEA + 0x1700)
            self.w64(runtime + 0x108, FLOW_EFFECT)
            self.w32(runtime + 8, 2)
        cost_index = options.get("cost_index", 1)
        self.map_setup(ACTION + 8, COST_DATA, COST_BITS, cost_index + 1, [cost_index],
                       heap=options.get("cost_heap", False))
        self.w64(COST_DATA + 24 * cost_index, COIN if not options.get("wrong_resource") else COIN + 0x200)
        self.w32(COST_DATA + 24 * cost_index + 8, options.get("cost", 300))
        if options.get("multiple_costs"):
            self.w32(ACTION + 8 + 0x34, cost_index - 1)
        history_index = options.get("history_index", 33)
        history_slots = [] if options.get("no_history") else [history_index]
        self.map_setup(MODEL + 0x72F8, HISTORY_DATA, HISTORY_BITS, history_index + 1,
                       history_slots, heap=True)
        self.history_value = HISTORY_DATA + 20 * history_index + 8
        self.w64(self.history_value - 8, TAG)
        u.mem_write(self.history_value, struct.pack("<f", timestamp))
        self.original_timestamp = u.mem_read(self.history_value, 4)
        ships = ships if ships is not None else [{"index": 2}]
        indices = [ship.get("index", number * 2) for number, ship in enumerate(ships)]
        size = max(indices, default=-1) + 1
        self.map_setup(MODEL + 0x3CC8, SHIP_DATA, SHIP_BITS, size, indices,
                       heap=options.get("ship_heap", size > 32))
        for number, (ship, index) in enumerate(zip(ships, indices)):
            address, weak = SHIPS + number * 0x1000, SHIP_WEAK + number * 8
            self.ship_options[address] = ship
            self.w64(SHIP_DATA + index * 24, 0 if ship.get("null") else address)
            self.w64(SHIP_DATA + index * 24 + 8, weak)
            count = ship.get("refcount", 0x800A)
            u.mem_write(weak, struct.pack("<BBH", ship.get("valid", True), 0, count))
            self.weak_counts[weak] = count

    def map_setup(self, address, data, bitdata, slots, active, heap):
        self.w64(address, data)
        self.w32(address + 8, slots)
        self.w32(address + 0x28, slots)
        self.w32(address + 0x34, slots - len(active))
        self.w64(address + 0x20, bitdata if heap else 0)
        bits = bytearray(max(4, ((slots + 31) // 32) * 4))
        for index in active:
            bits[index // 8] |= 1 << (index % 8)
        self.uc.mem_write(bitdata if heap else address + 0x10, bytes(bits))

    def w32(self, address, value):
        self.uc.mem_write(address, struct.pack("<I", value & 0xFFFFFFFF))

    def w64(self, address, value):
        self.uc.mem_write(address, struct.pack("<Q", value))

    def hook(self, uc, address, size, user):
        rva = address - self.base
        controlled = True
        rcx = uc.reg_read(UC_X86_REG_RCX)
        rdx = uc.reg_read(UC_X86_REG_RDX)
        result = 0
        if rva == patch.NATIVE["original_controller"]:
            assert rcx == MODEL
            self.original_calls += 1
            self.native_order.append("original_controller")
            prior = self.options.get("previous_payment", 0)
            self.w32(STORAGE + 0x28, self.int32(STORAGE + 0x28) - prior)
        elif rva == patch.NATIVE["available"]:
            assert rcx == MODEL
            result = not self.options.get("unavailable", False)
        elif rva == patch.NATIVE["attacked"]:
            assert rcx == MODEL
            result = self.options.get("attacked", False)
        elif rva == patch.NATIVE["sea_settings"]:
            assert rcx == WORLD
            result = SEA_SETTINGS if self.options.get("sea_settings", True) else 0
        elif rva == patch.NATIVE["sea_class"]:
            result = SEA_CLASS
        elif rva == patch.NATIVE["flow_class"]:
            result = FLOW_CLASS
        elif rva == patch.NATIVE["player_ship"]:
            result = self.ship_options[rcx].get("player", True)
        elif rva == patch.NATIVE["docked"]:
            result = self.ship_options[rcx].get("docked", False)
        elif rva == patch.NATIVE["sea_count"]:
            assert rcx == MODEL
            result = self.ship_options[rdx].get("count", 0)
        elif rva == patch.NATIVE["grant"]:
            assert rcx == MODEL
            ship, weak = struct.unpack("<QQ", uc.mem_read(rdx, 16))
            config = self.ship_options[ship]
            assert config.get("player", True)
            old = self.weak_counts[weak]
            actual = struct.unpack("<H", uc.mem_read(weak + 2, 2))[0]
            assert actual == ((old & 0x8000) | ((old + 1) & 0x7FFF))
            result = 9 if config.get("grant_failed") or config.get("count", 0) >= 3 else 2
            new = old + int(result != 9)
            uc.mem_write(weak + 2, struct.pack("<H", new))
            self.weak_counts[weak] = new
            self.grants.append((ship, result))
            self.native_order.append("grant")
        else:
            controlled = False
        if rva == patch.NATIVE["spend"]:
            assert uc.mem_read(self.history_value, 4) == uc.mem_read(MODEL + 0x4C1C, 4)
            self.native_order.append("spend")
        if controlled:
            assert uc.reg_read(UC_X86_REG_RSP) % 16 == 8
            # Deliberately destroy all caller-saved values at API boundaries.
            for reg in (UC_X86_REG_RAX, UC_X86_REG_RCX, UC_X86_REG_RDX,
                        UC_X86_REG_R8, UC_X86_REG_R9, UC_X86_REG_R10, UC_X86_REG_R11):
                uc.reg_write(reg, 0xDEADBEEF)
            for reg in range(UC_X86_REG_XMM0, UC_X86_REG_XMM5 + 1):
                uc.reg_write(reg, (1 << 127) + 0xBAD)
            uc.reg_write(UC_X86_REG_RAX, int(result))
            self.return_from_fixture()
        else:
            super().hook(uc, address, size, user)

    def run(self):
        uc = self.uc
        registers = [
            UC_X86_REG_RBX,
            UC_X86_REG_RSI, UC_X86_REG_RDI, UC_X86_REG_RBP,
            UC_X86_REG_R12, UC_X86_REG_R13, UC_X86_REG_R14, UC_X86_REG_R15,
            *range(UC_X86_REG_XMM6, UC_X86_REG_XMM15 + 1),
        ]
        expected = {}
        for index, register in enumerate(registers):
            value = MODEL if register == UC_X86_REG_RCX else 0x12345600 + index
            expected[register] = value
            uc.reg_write(register, value)
        uc.reg_write(UC_X86_REG_RCX, MODEL)
        uc.reg_write(UC_X86_REG_EFLAGS, 0x246)
        rsp = STACK + 0x8008
        self.w64(rsp, STOP)
        uc.reg_write(UC_X86_REG_RSP, rsp)
        uc.emu_start(self.base + patch.CAVE, STOP, count=1000000)
        assert uc.reg_read(UC_X86_REG_RIP) == STOP
        assert uc.reg_read(UC_X86_REG_RSP) == rsp + 8
        for register, value in expected.items():
            assert uc.reg_read(register) == value, (register, hex(uc.reg_read(register)), hex(value))
        return {
            "payments": self.payment_requests.copy(),
            "grants": len([x for x in self.grants if x[1] != 9]),
            "attempts": len(self.grants),
            "remaining": self.int32(STORAGE + 0x28),
            "timestamp": self.float32(self.history_value),
        }


def verify_helper(code):
    test = Shrine(code)
    cases = []

    def case(name, expected_payments=0, expected_grants=None, expected_attempts=None, **options):
        test.configure_sea(**options)
        result = test.run()
        assert test.original_calls == 1
        assert len(result["payments"]) == expected_payments, (name, result)
        if expected_grants is not None:
            assert result["grants"] == expected_grants, (name, result)
        if expected_attempts is not None:
            assert result["attempts"] == expected_attempts, (name, result)
        if expected_payments:
            assert result["payments"] == [options.get("cost", 300)], (name, result)
            assert result["timestamp"] == options.get("now", 1000.0), (name, result)
            assert test.native_order[0] == "original_controller"
            assert test.native_order[-1] == "spend"
            assert result["remaining"] >= 0, (name, result)
        else:
            assert test.uc.mem_read(test.history_value, 4) == test.original_timestamp, (name, result)
        cases.append(name)
        return result

    case("fresh_world_does_not_opt_in", no_history=True)
    case("saved_history_timestamp_zero_is_opt_in", 1, 1)
    case("cooldown_not_elapsed", timestamp=500)
    case("cooldown_exact_boundary", 1, 1, timestamp=400)
    case("time_went_backwards", timestamp=1200)
    for field in ("now", "timestamp", "cooldown"):
        for value, name in [(float("nan"), "nan"), (float("inf"), "inf"), (-1.0, "negative")]:
            case(f"{field}_{name}_rejected", **{field: value})
    case("zero_cooldown_rejected", cooldown=0)
    case("all_ships_buffed_no_purchase", ships=[{"count": 1}, {"count": 2}, {"count": 3}])
    case("only_docked_missing_ship_no_purchase", ships=[{"docked": True}])
    case("one_missing_at_sea_grants_whole_player_fleet", 1, 4, 5,
         ships=[{"index": 0, "count": 0}, {"index": 2, "count": 1},
                {"index": 35, "count": 2}, {"index": 40, "count": 3},
                {"index": 41, "docked": True}, {"index": 45, "player": False}])
    case("no_ships", ships=[])
    case("enemy_ship_only", ships=[{"player": False}])
    case("invalid_weak_ship", ships=[{"valid": False}])
    case("null_ship", ships=[{"null": True}])
    case("insufficient_coins", entries=[(299, 299, 0)])
    case("exact_coins", 1, 1, entries=[(300, 300, 0)])
    case("reserved_coins_block_payment", entries=[(500, 500, 201)])
    case("prior_pending_removal_block_payment", entries=[(1000, 299, 0)])
    case("pending_earlier_pile_cannot_use_later_pile", entries=[(500, 100, 0), (500, 500, 0)])
    case("two_clean_piles_native_spends_both", 1, 1, entries=[(200, 200, 0), (200, 200, 0)])
    case("original_controller_payment_observed", entries=[(500, 500, 0)], previous_payment=250)
    case("original_controller_plus_shrine_safe", 1, 1, entries=[(600, 600, 0)], previous_payment=250)
    case("failed_grants_do_not_charge_or_advance_history", expected_attempts=1,
         ships=[{"grant_failed": True}])
    case("one_success_charges_full_price", 1, 1, 2,
         ships=[{}, {"grant_failed": True}])
    case("duplicate_shrines_one_purchase", 1, 1, buildings=[{}, {}])
    case("nonplayer_shrine_rejected", buildings=[{"player": False}])
    case("unconstructed_shrine_rejected", buildings=[{"constructed": False}])
    case("paused_shrine_rejected", buildings=[{"paused": True}])
    case("demolished_shrine_rejected", buildings=[{"demolished": True}])
    case("deleting_shrine_rejected", buildings=[{"deleting": True}])
    case("missing_runtime_rejected", buildings=[{"has_runtime": False}])
    case("invalid_shrine_weak_rejected", buildings=[{"valid": False}])
    case("later_operational_player_shrine_found", 1, 1,
         buildings=[{"player": False}, {"paused": True}, {}])
    for field in ("wrong_resource", "wrong_building", "multiple_costs", "per_structure",
                  "missing_flow", "unavailable", "attacked"):
        case(field, **{field: True})
    for field in ("coin_settings", "coin", "central", "sea_settings", "auto_cooldown"):
        case(f"missing_{field}", **{field: False})
    for field in ("shrine_count", "max_sea_legs", "category_count", "action_count", "tag"):
        case(f"zero_{field}", **{field: 0})
    case("negative_price_rejected", cost=-1)
    case("zero_price_rejected", cost=0)
    case("runtime_dynamic_price_respected", 1, 1, cost=777)
    case("runtime_dynamic_cooldown_respected", 1, 1, cooldown=900, timestamp=100)
    case("sparse_cost_heap_index_35", 1, 1, cost_index=35, cost_heap=True)
    case("inline_history_and_ship_sparse_flags", 1, 1, history_index=0, ship_heap=False)
    case("weak_refcount_two_spare_slots_required", ships=[{"refcount": 0xFFFE}])
    case("weak_refcount_max_rejected", ships=[{"refcount": 0xFFFF}])
    case("weak_refcount_last_safe_slot", 1, 1, ships=[{"refcount": 0xFFFD}])
    test.configure_sea(entries=[(1000, 1000, 0)])
    first = test.run()
    second = test.run()
    assert first["payments"] == second["payments"] == [300]
    assert second["remaining"] == 700 and len(test.grants) == 1
    cases.append("same_frame_second_tick_not_charged")
    relocated = Shrine(code, pe.base + 0x20000000)
    relocated.configure_sea()
    assert relocated.run()["payments"] == [300]
    cases.append("aslr_relocated_wrapper_and_native_calls")
    return {
        "sea_shrine_auto_repurchase": "passed",
        "native_instruction_cases": len(cases),
        "cases": cases,
        "new_wrapper_executed": True,
        "shared_pending_balance_helper_executed": True,
        "native_coin_removal_executed": True,
        "native_building_availability_executed": True,
        "native_grant_queuing": "controlled API fixture; call and ownership audited separately",
        "all_nonvolatile_gp_and_xmm_registers_preserved": True,
        "native_call_stack_alignment_checked": True,
        "gameplay_verified": False,
    }
