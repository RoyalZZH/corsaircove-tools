"""Build a version-locked patch description and emulate the original dice loop."""
import hashlib
import json
import pathlib
import random
import struct
import sys

import inspect_pe as pe
import speed_patch
import coin_patch
import buff_random_patch
import buff_renew_patch
import sea_renew_patch
import expedition_end_patch
import expedition_refill_patch
import expedition_crew_patch
import expedition_resource_patch
import freeport_oneclick_patch
import principles_production_patch
import principles_combat_work_patch
import principles_range_patch
import autostock_patch
import patch_storage
from unicorn import Uc, UC_ARCH_X86, UC_MODE_64, UC_HOOK_CODE
from unicorn.x86_const import *

OUT = pe.ROOT.parents[1] / "PlayerMaxDice"
OUT.mkdir(exist_ok=True)
EXPECTED = "c8d9fea9f172b79a43b226c9a58ff021dcc5ecbcc410c5dca2155b70f4ad5195"
assert hashlib.sha256(pe.data).hexdigest() == EXPECTED
SITE = 0x5ED4238
CAVE = 0x5ED3D92
patches = [
    {
        "name": "player_only_result_selection",
        "rva": SITE,
        "offset": pe.raw(SITE),
        "before": "3bc10f4cc8",
        "after": (b"\xe8" + struct.pack("<i", CAVE - (SITE + 5))).hex(),
    },
    {
        "name": "player_owner_check",
        "rva": CAVE,
        "offset": pe.raw(CAVE),
        "before": "cc" * 13,
        "after": "41807f200074053bc10f4cc8c3",
    },
]
patches.extend(speed_patch.PATCHES)
patches.extend(coin_patch.PATCHES)
patches.extend(buff_random_patch.PATCHES)
patches.extend(buff_renew_patch.PATCHES)
# The new controller wrapper calls the unchanged Sea Shrine wrapper, then
# restocks resources. Only this one registration entry supersedes 1.6.
patches.extend(p for p in sea_renew_patch.PATCHES if p.get('rva') != sea_renew_patch.SITE)
for feature in (expedition_end_patch, expedition_refill_patch, expedition_crew_patch,
                expedition_resource_patch, freeport_oneclick_patch,
                principles_production_patch, principles_combat_work_patch,
                principles_range_patch, autostock_patch):
    patches.extend(feature.PATCHES)
runtime_functions = (buff_renew_patch.RUNTIME_FUNCTIONS + sea_renew_patch.RUNTIME_FUNCTIONS
                     + expedition_end_patch.RUNTIME_FUNCTIONS + expedition_refill_patch.RUNTIME_FUNCTIONS
                     + expedition_crew_patch.RUNTIME_FUNCTIONS + expedition_resource_patch.RUNTIME_FUNCTIONS
                     + freeport_oneclick_patch.RUNTIME_FUNCTIONS
                     + principles_production_patch.RUNTIME_FUNCTIONS
                     + principles_combat_work_patch.RUNTIME_FUNCTIONS
                     + principles_range_patch.RUNTIME_FUNCTIONS
                     + autostock_patch.RUNTIME_FUNCTIONS)
assert sum(p.get('rva') == sea_renew_patch.SITE for p in patches) == 1
patches.extend(patch_storage.metadata_patches(runtime_functions))
intervals = sorted((p["offset"], p["offset"] + len(bytes.fromhex(p["before"]))) for p in patches)
assert all(left[1] <= right[0] for left, right in zip(intervals, intervals[1:]))
patched = patch_storage.extended_baseline()
for patch in patches:
    start = patch["offset"]
    old, new = bytes.fromhex(patch["before"]), bytes.fromhex(patch["after"])
    assert len(old) == len(new)
    assert patched[start:start + len(old)] == old
    patched[start:start + len(new)] = new
patch_storage.write_exception_table(patched, runtime_functions)
assert pe.containing(CAVE) is None
assert pe.containing(CAVE + 12) is None

BASE = pe.base
REGION = BASE + 0x5ED0000
STACK = 0x100000
CONTEXT = 0x200000
SET = 0x210000
VALUES = 0x220000
CONSTANT = BASE + 0x8439570
assert list(pe.disasm(BASE + 0x5ED41FD, 8))[0].operands[1].mem.disp + BASE + 0x5ED4205 == CONSTANT


class Loop:
    def __init__(self, image):
        self.uc = Uc(UC_ARCH_X86, UC_MODE_64)
        self.uc.mem_map(REGION, 0x10000)
        self.uc.mem_write(REGION, bytes(image[pe.raw(REGION):pe.raw(REGION) + 0x10000]))
        self.uc.mem_map(STACK, 0x10000)
        self.uc.mem_map(CONTEXT, 0x1000)
        self.uc.mem_map(SET, 0x1000)
        self.uc.mem_map(VALUES, 0x1000)
        const_page = CONSTANT & ~0xFFF
        self.uc.mem_map(const_page, 0x1000)
        self.uc.mem_write(CONSTANT, bytes(pe.data[pe.raw(CONSTANT):pe.raw(CONSTANT) + 4]))
        self.uc.hook_add(UC_HOOK_CODE, self.hook)

    def hook(self, uc, address, size, user):
        if address == BASE + 0x5ED4205:
            self.index += 1
            uc.reg_write(UC_X86_REG_EAX, self.faces[self.index])
            uc.reg_write(UC_X86_REG_RIP, BASE + 0x5ED420A)
        elif address == BASE + 0x5ED4210:
            uc.reg_write(UC_X86_REG_EAX, self.randoms[self.index])
            self.rng_calls += 1
            uc.reg_write(UC_X86_REG_RIP, BASE + 0x5ED4216)

    def run(self, owner, faces, randoms):
        uc = self.uc
        self.faces, self.randoms, self.index, self.rng_calls = faces, randoms, -1, 0
        uc.mem_write(CONTEXT + 0x20, bytes([owner]))
        uc.mem_write(SET, b"\0" * 0x80)
        uc.mem_write(SET, struct.pack("<i", len(faces)))
        uc.mem_write(SET + 8, struct.pack("<Q", VALUES))
        uc.mem_write(VALUES, b"\x7f" * 0x400)
        uc.reg_write(UC_X86_REG_RBX, SET)
        uc.reg_write(UC_X86_REG_R15, CONTEXT)
        uc.reg_write(UC_X86_REG_RSP, STACK + 0x8000)
        uc.reg_write(UC_X86_REG_R14D, 0)
        uc.emu_start(BASE + 0x5ED41DF, BASE + 0x5ED426D, count=10000)
        assert uc.reg_read(UC_X86_REG_RIP) == BASE + 0x5ED426D
        values = list(struct.unpack("<" + "i" * len(faces), uc.mem_read(VALUES, len(faces) * 4)))
        total = struct.unpack("<i", uc.mem_read(SET + 0x28, 4))[0]
        assert total == sum(values)
        assert self.rng_calls == sum(f > 0 for f in faces)
        return values, total, self.rng_calls


original_loop, patched_loop = Loop(pe.data), Loop(patched)
cases = []
for f in [0, 1, 2, 4, 5, 6, 8, 10, 12, 20, 100, 32767]:
    for roll in [0, 1, 123, 8192, 16383, 16384, 24576, 32766, 32767]:
        cases.append(([f] * 3, [roll] * 3))
rng = random.Random(1368140)
for _ in range(256):
    count = rng.randrange(1, 16)
    cases.append(([rng.choice([2, 4, 5, 6, 8, 12, 20]) for _ in range(count)],
                  [rng.randrange(32768) for _ in range(count)]))
cases.append(([], []))
for faces, randoms in cases:
    original_player = original_loop.run(0, faces, randoms)
    patched_player = patched_loop.run(0, faces, randoms)
    original_enemy = original_loop.run(1, faces, randoms)
    patched_enemy = patched_loop.run(1, faces, randoms)
    assert patched_player[0] == [max(1, f) for f in faces]
    assert original_enemy == patched_enemy
    assert original_player[2] == patched_player[2]

speed_report = speed_patch.verify(patched)
coin_report = coin_patch.verify(patched)
buff_random_report = buff_random_patch.verify(patched)
legacy_den_view = bytearray(patched)
for patch in principles_production_patch.PATCHES:
    start = patch['offset']
    old = bytes.fromhex(patch['before'])
    legacy_den_view[start:start+len(old)] = old
buff_renew_report = buff_renew_patch.verify(legacy_den_view)
buff_renew_report['validation_scope'] = 'unchanged renewal helper with pre-1.7 local-pool hooks; global pool tested separately'
del legacy_den_view
sea_renew_report = sea_renew_patch.verify(patched, registration_target=autostock_patch.MAIN)
expedition_end_report = expedition_end_patch.verify(patched)
(pe.ROOT / "expedition_end_verification.json").write_text(
    json.dumps({"patch_version": "1.7.0", **expedition_end_report}, indent=2) + "\n",
    encoding="utf-8")
expedition_refill_report = expedition_refill_patch.verify(patched)
expedition_crew_report = expedition_crew_patch.verify(patched)
expedition_resource_report = expedition_resource_patch.verify(patched)
freeport_report = freeport_oneclick_patch.verify(patched)
production_report = principles_production_patch.verify(patched)
combat_work_report = principles_combat_work_patch.verify(patched)
range_report = principles_range_patch.verify(patched)
autostock_report = autostock_patch.verify(patched)
storage_report = patch_storage.verify(patched, runtime_functions)
reverted = bytearray(patched)
for patch in patches:
    start = patch["offset"]
    old = bytes.fromhex(patch["before"])
    reverted[start:start + len(old)] = old
assert reverted[:len(pe.data)] == pe.data
del reverted[len(pe.data):]
assert hashlib.sha256(reverted).hexdigest() == EXPECTED
changed = sum(a != b for a, b in zip(pe.data, patched))
appended_nonzero = sum(value != 0 for value in patched[len(pe.data):])
extension = bytes(patched[len(pe.data):])
extension_name = 'extension-1.7.0.bin'
(OUT / extension_name).write_bytes(extension)
assert hashlib.sha256((OUT / extension_name).read_bytes()).digest() == hashlib.sha256(extension).digest()
manifest = {
    "name": "PlayerMaxDice",
    "version": "1.7.0",
    "features": ["player_combat_event_dice_max", "player_ship_sailing_speed_16x",
                 "coin_income_64x", "ship_endpoint_slowdown_and_heading_guard",
                 "gambling_den_paid_auto_renewal", "gambling_den_buff_dice_max",
                 "sea_shrine_paid_auto_repurchase_after_departure",
                 "expedition_finish_paid_health_crew_supply_refill",
                 "freeport_coin_first_material_fallback", "highest_compatible_crew_tier_first",
                 "freeport_one_click_maximum_paid_refill",
                 "principle_building_effects_all_player_camps",
                 "automatic_paid_basic_resource_restock"],
    "game_version": "1.1.9.247137",
    "steam_build": "25506897",
    "target": "CorsairCove/Binaries/Win64/CorsairCove.exe",
    "original_sha256": EXPECTED,
    "patched_sha256": hashlib.sha256(patched).hexdigest(),
    "length": len(patched),
    "original_length": len(pe.data),
    "extension": {"file": extension_name, "length": len(extension),
                  "sha256": hashlib.sha256(extension).hexdigest()},
    "patches": patches,
}
(OUT / "patch.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
report = {
    "patch_version": "1.7.0",
    "instruction_emulation": "passed",
    "scenarios": len(cases),
    "loop_executions": len(cases) * 4,
    "tested_owners": ["player", "event_enemy"],
    "maximum_tracks_current_faces": True,
    "enemy_results_identical_to_original": True,
    "random_call_count_preserved": True,
    "dice_sum_checked": True,
    "zero_dice_checked": True,
    "invalid_zero_faces_fallback_preserved": True,
    "byte_exact_reversal": True,
    "changed_bytes": changed,
    "appended_bytes": len(extension),
    "appended_nonzero_bytes": appended_nonzero,
    "extension_sha256": manifest['extension']['sha256'],
    "game_started_by_agent": False,
    "runtime_gameplay_verified": False,
    "ship_speed": speed_report,
    "coin_income": coin_report,
    "gambling_den_buff_dice": buff_random_report,
    "gambling_den_auto_renewal": buff_renew_report,
    "sea_shrine_auto_repurchase": sea_renew_report,
    "expedition_finish_trigger": expedition_end_report,
    "expedition_health_supply_refill": expedition_refill_report,
    "expedition_crew_refill": expedition_crew_report,
    "expedition_resource_resolution": expedition_resource_report,
    "freeport_oneclick_ui": freeport_report,
    "principles_global_production": production_report,
    "principles_global_ahod_tower": combat_work_report,
    "principles_global_camp_range": range_report,
    "automatic_paid_restock": autostock_report,
    "native_code_storage": storage_report,
    "note": "Emulates original machine instructions with stubbed face getter and RNG calls; does not run the game.",
}
(OUT / "verification.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
print(json.dumps({"manifest": str(OUT / "patch.json"), **report}, indent=2))
