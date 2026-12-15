"""Run both renewal paths in one isolated native controller invocation.

The Sea Shrine fixture supplies object/status/grant API boundaries. Gambling
Den expiry, native pricing, synchronization, pending balance and actual Coin
removal execute original or patched x64 instructions. No game process is used.
"""
import hashlib
import json
import pathlib

import inspect_pe as pe
import sea_renew_patch as sea_patch
from sea_renew_verify import Shrine
from buff_renew_verify import (
    Lifecycle, MODEL, RUNTIMES, ASSETS, STORAGE, UC_X86_REG_RCX,
    UC_X86_REG_R8D,
)


class Combined(Shrine):
    def configure_combined(self, gambling=None, shrine=None, **options):
        gambling = [{}] if gambling is None else gambling
        shrine = [{}] if shrine is None else shrine
        # Gambling's group indices must not alias a Shrine district fixture.
        buildings = [dict(x) for x in gambling]
        for index, data in enumerate(shrine, start=len(gambling)):
            buildings.append({
                "active": False, "has_active": False, "group": index, **data
            })
        self.configure_sea(buildings=buildings, **options)
        self.gambling_count = len(gambling)
        for index in range(self.gambling_count):
            runtime = RUNTIMES + index * 0x1000
            self.w64(runtime + 0x100, ASSETS + index * 0x100)
            self.w32(runtime + 8, 1)
        self.events = []
        self.native_original_calls = 0

    def hook(self, uc, address, size, user):
        rva = address - self.base
        if rva == sea_patch.NATIVE["original_controller"]:
            assert uc.reg_read(UC_X86_REG_RCX) == MODEL
            self.native_original_calls += 1
            self.events.append("original_controller")
            # Deliberately execute the native controller, including our
            # Gambling Den hook. Do not use Shrine's prior-payment stub.
            return
        if rva == sea_patch.NATIVE["spend"]:
            kind = "sea" if self.grants else "gambling"
            self.events.append(f"{kind}_spend:{uc.reg_read(UC_X86_REG_R8D)}")
            if kind == "sea":
                assert uc.mem_read(self.history_value, 4) == uc.mem_read(MODEL + 0x4C1C, 4)
            # Lifecycle observes the API contract but executes actual debit.
            return Lifecycle.hook(self, uc, address, size, user)
        if rva == sea_patch.NATIVE["grant"]:
            self.events.append("sea_grant")
        return super().hook(uc, address, size, user)

    def run_combined(self):
        self.execute(sea_patch.CAVE, [(UC_X86_REG_RCX, MODEL)])
        result = self.snapshot()
        result.update({
            "sea_grants": sum(result != 9 for _, result in self.grants),
            "sea_attempts": len(self.grants),
            "sea_timestamp": self.float32(self.history_value),
            "events": self.events.copy(),
            "native_controller_calls": self.native_original_calls,
        })
        return result

    def settle_ledger(self):
        """Model the separate native ledger reconciliation between frames."""
        for index in range(self.entry_count):
            entry = STORAGE + index * 0x78
            self.w32(entry + 0x10, self.int32(entry + 0x28))


def verify():
    cases = []
    test = Combined(sea_patch.CODE)

    def case(name, payments, grants, remaining, **options):
        test.configure_combined(**options)
        result = test.run_combined()
        assert result["payment_requests"] == payments, (name, result)
        assert result["sea_grants"] == grants, (name, result)
        assert [entry["remaining"] for entry in result["entries"]] == remaining, (name, result)
        assert all(entry["remaining"] >= 0 for entry in result["entries"]), (name, result)
        assert result["native_controller_calls"] == 1, (name, result)
        assert result["events"][0] == "original_controller", (name, result)
        if grants:
            assert result["events"][-1] == "sea_spend:300", (name, result)
            assert result["sea_timestamp"] == 1000.0, (name, result)
        else:
            assert test.uc.mem_read(test.history_value, 4) == test.original_timestamp, (name, result)
        cases.append({"name": name, "first_tick": result})
        return result

    for balance in (0, 119, 120, 299, 300, 419, 420, 421, 1000):
        gambling_paid = balance >= 120
        sea_paid = balance >= 420
        payments = ([120] if gambling_paid else []) + ([300] if sea_paid else [])
        case(f"same_tick_balance_{balance}", payments, int(sea_paid),
             [balance - sum(payments)], entries=[(balance, balance, 0)])
        first = test.snapshot()
        again = test.run_combined()
        assert again["payment_requests"] == first["payment_requests"], (balance, again)
        assert again["entries"] == first["entries"], (balance, again)
        cases[-1]["second_tick_no_duplicate_payment"] = True

    case("several_player_ships_one_full_sea_fee", [120, 300], 4, [0],
         entries=[(420, 420, 0)],
         ships=[{"count": 0}, {"count": 1}, {"count": 2},
                {"count": 3}, {"docked": True}, {"player": False}])
    case("all_grants_fail_only_gambling_is_charged", [120], 0, [300],
         entries=[(420, 420, 0)], ships=[{"grant_failed": True}])
    assert test.grants and all(result == 9 for _, result in test.grants)
    case("one_grant_success_still_full_sea_fee", [120, 300], 1, [0],
         entries=[(420, 420, 0)], ships=[{}, {"grant_failed": True}])
    case("sea_not_opted_in_only_gambling", [120], 0, [300],
         entries=[(420, 420, 0)], no_history=True)
    case("all_ships_docked_only_gambling", [120], 0, [300],
         entries=[(420, 420, 0)], ships=[{"docked": True}])
    case("sea_cooldown_only_gambling", [120], 0, [300],
         entries=[(420, 420, 0)], timestamp=500)
    case("sea_unavailable_only_gambling", [120], 0, [300],
         entries=[(420, 420, 0)], unavailable=True)
    case("enemy_shrine_only_gambling", [120], 0, [300],
         entries=[(420, 420, 0)], shrine=[{"player": False}])
    case("paused_shrine_only_gambling", [120], 0, [300],
         entries=[(420, 420, 0)], shrine=[{"paused": True}])
    case("gambling_unaffordable_sea_can_still_buy", [300], 1, [0],
         entries=[(300, 300, 0)], gambling=[{"price": 600}])
    assert not test.snapshot()["effects"][0]["has_active"]
    case("paused_gambling_sea_only", [300], 1, [0],
         entries=[(300, 300, 0)], gambling=[{"paused": True}])
    case("enemy_gambling_sea_only", [300], 1, [0],
         entries=[(300, 300, 0)], gambling=[{"player": False}])
    case("no_gambling_building_sea_only", [300], 1, [0],
         entries=[(300, 300, 0)], gambling=[])
    case("no_shrine_building_gambling_only", [120], 0, [300],
         entries=[(420, 420, 0)], shrine=[], shrine_count=0)
    case("two_regions_balance_539", [120, 120], 0, [299],
         entries=[(539, 539, 0)], gambling=[{}, {}])
    case("two_regions_balance_540", [120, 120, 300], 1, [0],
         entries=[(540, 540, 0)], gambling=[{}, {}])
    case("same_region_group_sync_one_240_payment", [240, 300], 1, [0],
         entries=[(540, 540, 0)], gambling=[{"group": 0}, {"group": 0}])
    case("duplicate_shrines_charge_once", [120, 300], 1, [0],
         entries=[(420, 420, 0)], shrine=[{}, {}])

    case("pending_prefix_419_blocks_sea", [120], 0, [299],
         entries=[(1000, 419, 0)])
    case("pending_prefix_420_accepts_both", [120, 300], 1, [0],
         entries=[(1000, 420, 0)])
    case("reserved_419_blocks_sea", [120], 0, [399],
         entries=[(1000, 519, 100)])
    case("reserved_420_accepts_both", [120, 300], 1, [100],
         entries=[(1000, 520, 100)])
    case("pending_first_entry_cannot_spend_later_entry", [120], 0, [0, 1000],
         entries=[(1000, 120, 0), (1000, 1000, 0)])
    case("clean_split_piles_defer_sea_until_actual_settles", [120], 0, [0, 300],
         entries=[(120, 120, 0), (300, 300, 0)])
    test.settle_ledger()
    settled = test.run_combined()
    assert settled["payment_requests"] == [120, 300], settled
    assert settled["sea_grants"] == 1, settled
    assert [entry["remaining"] for entry in settled["entries"]] == [0, 0], settled
    cases[-1]["after_ledger_settlement"] = settled
    case("insufficient_pending_first_entry_neither_purchase", [], 0, [119, 1000],
         entries=[(1000, 119, 0), (1000, 1000, 0)])

    relocated = Combined(sea_patch.CODE, pe.base + 0x10000000)
    relocated.configure_combined(entries=[(420, 420, 0)])
    result = relocated.run_combined()
    assert result["payment_requests"] == [120, 300], result
    assert result["entries"][0]["remaining"] == 0, result
    assert result["sea_grants"] == 1, result
    cases.append({"name": "ASLR_plus_0x10000000", "first_tick": result})

    return {
        "passed": len(cases),
        "failed": 0,
        "native_original_controller": True,
        "native_coin_debit": True,
        "sea_helper_sha256": hashlib.sha256(sea_patch.CODE).hexdigest(),
        "limitations": [
            "Ship ownership, dock status, Sea Legs count and grant API are controlled fixtures.",
            "Gambling UObject/status/settings/powf/notification APIs use the existing Lifecycle fixtures.",
            "Ledger settlement in the split-pile case is a fixture write; it is not a native reconciliation test.",
            "No live game, save/load, complete GameState scheduler or user-interface validation.",
        ],
        "cases": cases,
    }


if __name__ == "__main__":
    result = verify()
    target = pathlib.Path(__file__).with_name("cross_buff_results.json")
    target.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({key: value for key, value in result.items() if key != "cases"},
                     ensure_ascii=False, indent=2))
