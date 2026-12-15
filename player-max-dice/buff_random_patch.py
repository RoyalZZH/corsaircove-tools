"""Gambling Den's own positive production-buff dice, without changing global RNG."""
import itertools
import random
import struct

import inspect_pe as pe
from unicorn import Uc, UC_ARCH_X86, UC_MODE_64, UC_HOOK_CODE
from unicorn.x86_const import *

SITE = 0x5FCFFF5
PATCHES = [{
    "name": "gambling_den_each_production_buff_die_max",
    "rva": SITE,
    "offset": pe.raw(SITE),
    "before": "3bc10f4cc8",
    "after": "9090909090",
}]
assert pe.data[pe.raw(SITE):pe.raw(SITE) + 5].hex() == PATCHES[0]["before"]

BASE = pe.base
START, END = 0x5FCFFBB, 0x5FD0016
IAT_RAND, SCALE = 0x83C9158, 0x97B5F88
STACK, MODEL, ARRAY, RAND = 0x100000, 0x200000, 0x210000, 0x220000


def f32(value):
    return struct.unpack("<f", struct.pack("<f", value))[0]


class GamblingDice:
    """Execute the original whole dice loop, substituting only the rand export."""

    def __init__(self, image, base=BASE):
        self.base = base
        self.uc = Uc(UC_ARCH_X86, UC_MODE_64)
        uc = self.uc
        for address, size in [(STACK, 0x10000), (MODEL, 0x1000),
                              (ARRAY, 0x1000), (RAND, 0x1000)]:
            uc.mem_map(address, size)
        for rva, size in [(START & ~0xFFF, 0x2000),
                          (IAT_RAND & ~0xFFF, 0x1000),
                          (SCALE & ~0xFFF, 0x1000)]:
            uc.mem_map(base + rva, size)
            off = pe.raw(rva)
            uc.mem_write(base + rva, bytes(image[off:off + size]))
        uc.mem_write(base + IAT_RAND, struct.pack("<Q", RAND))
        uc.mem_write(RAND, b"\xc3")
        uc.hook_add(UC_HOOK_CODE, self.random_export, begin=RAND, end=RAND)
        self.random_values = []
        self.random_index = 0

    def random_export(self, uc, address, size, user):
        assert self.random_index < len(self.random_values), "Unexpected RNG call"
        uc.reg_write(UC_X86_REG_EAX, self.random_values[self.random_index] & 0xFFFFFFFF)
        self.random_index += 1

    def run(self, values, initial_sum=0):
        uc = self.uc
        self.random_values = list(values)
        self.random_index = 0
        count = len(values)
        assert count <= 64
        uc.mem_write(ARRAY, b"\xa5" * 0x1000)
        uc.mem_write(MODEL, b"\x6b" * 0x1000)
        uc.mem_write(MODEL + 0x20, struct.pack("<i", initial_sum))
        uc.reg_write(UC_X86_REG_RSP, STACK + 0x7800)
        uc.reg_write(UC_X86_REG_RBP, STACK + 0x8000)
        uc.reg_write(UC_X86_REG_RDI, count)
        uc.reg_write(UC_X86_REG_R12, 0)
        uc.reg_write(UC_X86_REG_R15, MODEL)
        uc.reg_write(UC_X86_REG_RBX, 0x1122334455667788)
        uc.reg_write(UC_X86_REG_RSI, 0x2233445566778899)
        uc.reg_write(UC_X86_REG_R13, 0x33445566778899AA)
        saved_xmm6 = 0x123456789ABCDEF01122334455667788
        uc.reg_write(UC_X86_REG_XMM6, saved_xmm6)
        uc.mem_write(STACK + 0x8000 - 0x11, struct.pack("<i", count))
        uc.mem_write(STACK + 0x8000 - 9, struct.pack("<Q", ARRAY))
        uc.emu_start(self.base + START, self.base + END, count=10000)
        assert uc.reg_read(UC_X86_REG_RIP) == self.base + END
        assert self.random_index == count
        assert uc.reg_read(UC_X86_REG_RSP) == STACK + 0x7800
        assert uc.reg_read(UC_X86_REG_RBP) == STACK + 0x8000
        assert uc.reg_read(UC_X86_REG_R15) == MODEL
        assert uc.reg_read(UC_X86_REG_RBX) == 0x1122334455667788
        assert uc.reg_read(UC_X86_REG_RSI) == 0x2233445566778899
        assert uc.reg_read(UC_X86_REG_R13) == 0x33445566778899AA
        assert uc.reg_read(UC_X86_REG_XMM6) == saved_xmm6
        model = bytes(uc.mem_read(MODEL, 0x1000))
        assert model[:0x20] == b"\x6b" * 0x20
        assert model[0x24:] == b"\x6b" * (0x1000 - 0x24)
        array = bytes(uc.mem_read(ARRAY, 0x1000))
        assert array[count * 4:] == b"\xa5" * (0x1000 - count * 4)
        results = list(struct.unpack("<" + "i" * count, array[:count * 4]))
        return results, struct.unpack_from("<i", model, 0x20)[0]


def verify(image=None):
    if image is None:
        image = bytearray(pe.data)
        for patch in PATCHES:
            replacement = bytes.fromhex(patch["after"])
            image[patch["offset"]:patch["offset"] + len(replacement)] = replacement
    assert bytes(image[pe.raw(SITE):pe.raw(SITE) + 5]).hex() == PATCHES[0]["after"]
    original, patched = GamblingDice(pe.data), GamblingDice(image)
    scale = struct.unpack_from("<f", pe.data, pe.raw(SCALE))[0]
    cases, dice = 0, 0
    # Cover each original six-sided outcome transition, both sides of the RNG
    # mask, varied batch sizes, and the displayed dice/sum consistency.
    seeds = [0, 1, 5460, 5461, 10921, 10922, 16383, 16384,
             21844, 21845, 27305, 27306, 32766, 32767,
             32768, 65535, 0x7FFFFFFF, 0xFFFFFFFF]
    for count, seed, initial in itertools.product([0, 1, 2, 4, 8, 16, 64], seeds, [0, 37]):
        values = [seed] * count
        expected_original = [min(int(f32((v & 0x7FFF) * scale)), 5) + 1 for v in values]
        actual_original, original_sum = original.run(values, initial)
        actual_patched, patched_sum = patched.run(values, initial)
        assert actual_original == expected_original
        assert original_sum == initial + sum(expected_original)
        assert actual_patched == [6] * count
        assert patched_sum == initial + 6 * count
        cases += 1
        dice += count
    rng = random.Random(20261020)
    for _ in range(128):
        values = [rng.getrandbits(32) for _ in range(rng.randrange(65))]
        old, old_sum = original.run(values)
        new, new_sum = patched.run(values)
        assert all(1 <= result <= 6 for result in old)
        assert old_sum == sum(old)
        assert new == [6] * len(values) and new_sum == 6 * len(values)
        cases += 1
        dice += len(values)
    for base in [0x180000000, 0x7FF600000000]:
        relocated = GamblingDice(image, base)
        assert relocated.run(seeds) == ([6] * len(seeds), 6 * len(seeds))
    return {
        "gambling_den_native_loop_cases": cases,
        "gambling_den_native_dice_checked": dice,
        "gambling_den_each_die": 6,
        "gambling_den_rng_calls_and_dice_count_preserved": True,
        "gambling_den_display_array_and_production_sum_match": True,
        "gambling_den_no_cave_or_new_call": True,
        "gambling_den_payment_and_duration_code_unchanged": True,
        "global_rng_not_modified": True,
        "gambling_den_alternate_image_bases_checked": 2,
        "gambling_den_runtime_gameplay_verified": False,
    }


if __name__ == "__main__":
    import json
    print(json.dumps(verify(), indent=2))
