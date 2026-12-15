"""Player-owned ship speed patch and isolated native-instruction checks."""
import itertools
import math
import struct

import inspect_pe as pe
from keystone import Ks, KS_ARCH_X86, KS_MODE_64
from unicorn import Uc, UC_ARCH_X86, UC_MODE_64, UC_HOOK_CODE
from unicorn.x86_const import *

SITE = 0x5D5EAB3
CAVE = 0xD30CC0
ASM = """
movaps xmm0, xmm6
addss xmm0, dword ptr [rax]
mov r10, qword ptr [rdi + 0x60]
test r10, r10
jz done
mov r11, qword ptr [rdi + 0x68]
test r11, r11
jz done
test byte ptr [r11], 1
jz done
mov r11, qword ptr [r10 + 0x38]
test r11, r11
jz done
mov rax, qword ptr [r10 + 0x40]
test rax, rax
jz done
test byte ptr [rax], 1
jz done
cmp byte ptr [r10 + 0x6c0], 2
jne done
cmp qword ptr [r10 + 0x28], 0
je fallback
mov rax, qword ptr [r10 + 0x30]
test rax, rax
jz fallback
test byte ptr [rax], 1
jnz scale
fallback:
mov rax, qword ptr [r10 + 0x40]
test byte ptr [rax], 1
jz done
cmp qword ptr [r11 + 0x88], 0
je done
mov rax, qword ptr [r11 + 0x90]
test rax, rax
jz done
test byte ptr [rax], 1
jz done
scale:
movd eax, xmm0
and eax, 0x7f800000
cmp eax, 0x7d800000
jae done
xorps xmm1, xmm1
ucomiss xmm0, xmm1
jbe done
mov r10, qword ptr [rdi + 0x730]
test r10, r10
jz done
cmp byte ptr [r10 + 0x32], 0
je done
cmp byte ptr [rdi + 0x84c], 0
jne done
mov r10, qword ptr [rdi + 0x680]
test r10, r10
jz direct_target
mov r11, qword ptr [rdi + 0x688]
test r11, r11
jz direct_target
test byte ptr [r11], 1
jz direct_target
cmp byte ptr [r10 + 0x78], 0
jne done
mov r11d, dword ptr [r10 + 0x70]
test r11d, r11d
jle done
cmp r11d, dword ptr [r10 + 0x74]
jg done
dec r11d
cmp byte ptr [rdi + 0x778], 0
je endpoint
xor r11d, r11d
endpoint:
lea r11, [r11 + r11*2]
mov r10, qword ptr [r10 + 0x68]
test r10, r10
jz done
lea r10, [r10 + r11*8]
xorps xmm5, xmm5
movsd xmm1, qword ptr [r10]
movsd xmm2, qword ptr [r10 + 8]
jmp distance
direct_target:
lea r10, [rdi + 0x6b0]
mov r11, qword ptr [rdi + 0x640]
test r11, r11
jz direct_coordinates
mov rax, qword ptr [rdi + 0x648]
test rax, rax
jz direct_coordinates
test byte ptr [rax], 1
jz direct_coordinates
lea r10, [r11 + 0x210]
direct_coordinates:
movsd xmm1, qword ptr [r10 + 0x20]
movsd xmm2, qword ptr [r10 + 0x28]
movsd xmm3, qword ptr [rdi + 0x758]
movsd xmm5, qword ptr [rdi + 0x760]
mulsd xmm3, xmm3
mulsd xmm5, xmm5
addsd xmm5, xmm3
sqrtsd xmm5, xmm5
xorps xmm4, xmm4
cvtss2sd xmm3, dword ptr [r10 + 0x78]
maxsd xmm4, xmm3
addsd xmm5, xmm4
xorps xmm4, xmm4
cvtss2sd xmm3, dword ptr [rdi + 0x288]
maxsd xmm4, xmm3
addsd xmm5, xmm4
distance:
subsd xmm1, qword ptr [rdi + 0x230]
subsd xmm2, qword ptr [rdi + 0x238]
movsd xmm3, qword ptr [rdi + 0x270]
movsd xmm4, qword ptr [rdi + 0x278]
mulsd xmm3, xmm1
mulsd xmm4, xmm2
addsd xmm3, xmm4
xorpd xmm4, xmm4
ucomisd xmm3, xmm4
jbe done
mulsd xmm3, xmm3
ucomisd xmm3, qword ptr [rip + max_double]
jp done
jae done
mulsd xmm1, xmm1
mulsd xmm2, xmm2
addsd xmm1, xmm2
movsd xmm4, qword ptr [rdi + 0x270]
movsd xmm2, qword ptr [rdi + 0x278]
mulsd xmm4, xmm4
mulsd xmm2, xmm2
addsd xmm4, xmm2
mulsd xmm4, xmm1
mulsd xmm4, qword ptr [rip + quarter]
ucomisd xmm3, xmm4
jp done
jb done
sqrtsd xmm1, xmm1
subsd xmm1, xmm5
cvtss2sd xmm3, xmm0
mulsd xmm3, qword ptr [rip + eight]
cvtss2sd xmm4, dword ptr [rdi + 0x2d8]
mulsd xmm4, qword ptr [rip + four]
maxsd xmm3, xmm4
mov eax, dword ptr [rdi + 0x294]
and eax, 0x7f800000
cmp eax, 0x7f800000
je done
cvtss2sd xmm2, dword ptr [rdi + 0x294]
xorpd xmm4, xmm4
ucomisd xmm2, xmm4
jbe done
movsd xmm4, qword ptr [rip + turning_margin]
divsd xmm4, xmm2
cvtss2sd xmm2, xmm0
mulsd xmm4, xmm2
maxsd xmm4, xmm3
subsd xmm1, xmm4
mulsd xmm1, qword ptr [rip + quarter]
ucomisd xmm1, qword ptr [rip + max_double]
jp done
jae done
cvtss2sd xmm3, xmm0
ucomisd xmm1, xmm3
jbe done
mulsd xmm3, qword ptr [rip + sixteen]
minsd xmm1, xmm3
cvtsd2ss xmm0, xmm1
done:
ret
eight:
.double 8.0
four:
.double 4.0
quarter:
.double 0.25
sixteen:
.double 16.0
max_double:
.quad 0x7fefffffffffffff
turning_margin:
.double 114.59155902616465
"""
stub = bytes(Ks(KS_ARCH_X86, KS_MODE_64).asm(ASM, addr=pe.base + CAVE)[0])
assert len(stub) <= 832
assert pe.data[pe.raw(CAVE):pe.raw(CAVE) + 832] == b"\xcc" * 832
assert all(pe.containing(CAVE + i) is None for i in range(len(stub)))
PATCHES = [
    {
        "name": "player_ship_speed_return",
        "rva": SITE,
        "offset": pe.raw(SITE),
        "before": "f30f58300f28c6",
        "after": (b"\xe8" + struct.pack("<i", CAVE - SITE - 5) + b"\x90\x90").hex(),
    },
    {
        "name": "player_ship_16x_with_endpoint_slowdown",
        "rva": CAVE,
        "offset": pe.raw(CAVE),
        "before": (b"\xcc" * len(stub)).hex(),
        "after": stub.hex(),
    },
]

BASE = pe.base
STACK, SHIP, CONTEXT, OBJECT, WEAK, SPEED, STOP = (
    0x100000, 0x200000, 0x210000, 0x220000, 0x230000, 0x240000, 0x300000
)
TARGET, PATH, POINTS, DEFINITION = 0x250000, 0x260000, 0x270000, 0x280000


def f32(value):
    return struct.unpack("<f", struct.pack("<f", value))[0]


def set_float(uc, reg, value):
    uc.reg_write(reg, struct.unpack("<I", struct.pack("<f", value))[0])


def read_float(uc, reg):
    return struct.unpack("<f", (uc.reg_read(reg) & 0xFFFFFFFF).to_bytes(4, "little"))[0]


class Speed:
    def __init__(self, image):
        self.uc = Uc(UC_ARCH_X86, UC_MODE_64)
        uc = self.uc
        for start, size in [(STACK, 0x10000), (SHIP, 0x1000), (CONTEXT, 0x1000),
                            (OBJECT, 0x1000), (WEAK, 0x1000), (SPEED, 0x1000),
                            (STOP, 0x1000), (TARGET, 0x1000), (PATH, 0x1000),
                            (POINTS, 0x1000), (DEFINITION, 0x1000)]:
            uc.mem_map(start, size)
        for rv in [0x5D5E000, CAVE & ~0xFFF, 0x5C1E000, 0xAF3B000]:
            uc.mem_map(BASE + rv, 0x1000)
            try:
                off = pe.raw(rv)
                uc.mem_write(BASE + rv, bytes(image[off:off + 0x1000]))
            except ValueError:
                pass  # The global pointer is in the zero-filled part of .data.
        uc.mem_write(BASE + 0xAF3B0F0, struct.pack("<Q", SPEED))
        uc.mem_write(STOP, b"\xcc")
        self.leaf_registers = [
            UC_X86_REG_RSP, UC_X86_REG_RBX, UC_X86_REG_RBP, UC_X86_REG_RSI,
            UC_X86_REG_RDI, UC_X86_REG_R12, UC_X86_REG_R13, UC_X86_REG_R14,
            UC_X86_REG_R15, *range(UC_X86_REG_XMM6, UC_X86_REG_XMM15 + 1),
        ]
        if bytes(image[pe.raw(SITE):pe.raw(SITE) + 1]) == b"\xe8":
            uc.hook_add(UC_HOOK_CODE, self.check_leaf_registers)

    def check_leaf_registers(self, uc, address, size, user):
        if address == BASE + SITE:
            self.before_leaf = [uc.reg_read(reg) for reg in self.leaf_registers]
        elif address == BASE + SITE + 5:
            assert self.before_leaf == [uc.reg_read(reg) for reg in self.leaf_registers]

    def configure(self, mode=2, ship_present=True, ship_valid=True,
                  context_present=True, context_valid=True,
                  direct_present=True, direct_valid=True,
                  fallback_present=False, fallback_valid=True):
        uc = self.uc
        for region in [SHIP, CONTEXT, OBJECT, WEAK]:
            uc.mem_write(region, b"\0" * 0x1000)
        uc.mem_write(SHIP + 0x60, struct.pack("<QQ", CONTEXT if ship_present else 0, WEAK))
        uc.mem_write(CONTEXT + 0x38, struct.pack("<QQ", OBJECT if context_present else 0, WEAK + 8))
        uc.mem_write(CONTEXT + 0x28, struct.pack("<QQ", OBJECT + 0x200 if direct_present else 0, WEAK + 16))
        uc.mem_write(OBJECT + 0x88, struct.pack("<QQ", OBJECT + 0x300 if fallback_present else 0, WEAK + 24))
        for index, valid in enumerate([ship_valid, context_valid, direct_valid, fallback_valid]):
            uc.mem_write(WEAK + index * 8, bytes([int(valid), 0, 2, 0]))
        uc.mem_write(CONTEXT + 0x6C0, bytes([mode]))
        self.navigation()

    def navigation(self, distance=10000000, kind="point", active=True,
                   arrived=False, reverse=False, loop=False, path_valid=True,
                   target_valid=True, count=2, offset=(0, 0), radius=0,
                   arrival=300, ship_radius=0, position=(0, 0), angle=0,
                   turning=30, heading_error=0, velocity=500):
        """Configure the same native fields used by the arrival controller."""
        uc = self.uc
        for region in [TARGET, PATH, POINTS, DEFINITION]:
            uc.mem_write(region, b"\0" * 0x1000)
        uc.mem_write(SHIP + 0x640, b"\0" * 0xA0)
        uc.mem_write(SHIP + 0x730, struct.pack("<Q", DEFINITION if active else 0))
        uc.mem_write(DEFINITION + 0x32, b"\1")
        uc.mem_write(SHIP + 0x84C, bytes([arrived]))
        uc.mem_write(SHIP + 0x230, struct.pack("<dd", *position))
        uc.mem_write(SHIP + 0x288, struct.pack("<f", ship_radius))
        uc.mem_write(SHIP + 0x2D8, struct.pack("<f", arrival))
        uc.mem_write(SHIP + 0x294, struct.pack("<f", turning))
        uc.mem_write(SHIP + 0x270, struct.pack("<dd",
            math.cos(angle + heading_error) * velocity,
            math.sin(angle + heading_error) * velocity))
        uc.mem_write(SHIP + 0x758, struct.pack("<dd", *offset))
        uc.mem_write(SHIP + 0x778, bytes([reverse]))
        target = (position[0] + math.cos(angle) * distance,
                  position[1] + math.sin(angle) * distance)
        uc.mem_write(SHIP + 0x6D0, struct.pack("<dd", *target))
        if kind == "object":
            uc.mem_write(SHIP + 0x640, struct.pack("<QQ", TARGET, WEAK + 32))
            uc.mem_write(WEAK + 32, bytes([target_valid]))
            uc.mem_write(TARGET + 0x230, struct.pack("<dd", *target))
            uc.mem_write(TARGET + 0x288, struct.pack("<f", radius))
        elif kind == "path":
            uc.mem_write(SHIP + 0x680, struct.pack("<QQ", PATH, WEAK + 40))
            uc.mem_write(WEAK + 40, bytes([path_valid]))
            uc.mem_write(PATH + 0x68, struct.pack("<QiiB", POINTS, count, max(count, 0), loop))
            endpoint = 0 if reverse else max(count - 1, 0)
            for index in range(max(count, 0)):
                point = target if index == endpoint else (position[0] + 10000000, position[1])
                uc.mem_write(POINTS + index * 24, struct.pack("<ddd", *point, 0))

    def native_owner_predicate(self):
        uc = self.uc
        uc.reg_write(UC_X86_REG_RCX, CONTEXT)
        uc.reg_write(UC_X86_REG_RSP, STACK + 0x8000)
        uc.mem_write(STACK + 0x8000, struct.pack("<Q", STOP))
        uc.emu_start(BASE + 0x5C1EC90, STOP, count=1000)
        assert uc.reg_read(UC_X86_REG_RIP) == STOP
        return bool(uc.reg_read(UC_X86_REG_AL))

    def run(self, speed, captain=1.0, modifier=1.0, additive=0.0, use_modifier=True):
        uc = self.uc
        uc.mem_write(SHIP + 0xA70, struct.pack("<f", modifier))
        uc.mem_write(SPEED, struct.pack("<f", additive))
        uc.reg_write(UC_X86_REG_RDI, SHIP)
        uc.reg_write(UC_X86_REG_RSI, int(use_modifier))
        uc.reg_write(UC_X86_REG_RSP, STACK + 0x8000)
        uc.reg_write(UC_X86_REG_RBX, 0x98765432)
        uc.reg_write(UC_X86_REG_RBP, 0x98765433)
        for register in [UC_X86_REG_R12, UC_X86_REG_R13, UC_X86_REG_R14, UC_X86_REG_R15]:
            uc.reg_write(register, 0x98765434)
        uc.mem_write(STACK + 0x8098, struct.pack("<Q", 0x87654321))
        set_float(uc, UC_X86_REG_XMM6, speed)
        set_float(uc, UC_X86_REG_XMM7, 1.0)
        set_float(uc, UC_X86_REG_XMM8, captain)
        uc.emu_start(BASE + 0x5D5EA8E, BASE + 0x5D5EABA, count=1000)
        assert uc.reg_read(UC_X86_REG_RIP) == BASE + 0x5D5EABA
        assert uc.reg_read(UC_X86_REG_RSP) == STACK + 0x8000
        assert uc.reg_read(UC_X86_REG_RDI) == SHIP
        assert uc.reg_read(UC_X86_REG_RSI) == 0x87654321
        assert uc.reg_read(UC_X86_REG_RBX) == 0x98765432
        assert uc.reg_read(UC_X86_REG_RBP) == 0x98765433
        for register in [UC_X86_REG_R12, UC_X86_REG_R13, UC_X86_REG_R14, UC_X86_REG_R15]:
            assert uc.reg_read(register) == 0x98765434
        return read_float(uc, UC_X86_REG_XMM0)


def verify(image):
    original, patched = Speed(pe.data), Speed(image)
    owner_cases = 0
    native_predicate_cases = 0
    speed_cases = 0
    approach_cases = 0
    for mode in [0, 1, 2, 3]:
        for values in itertools.product([False, True], repeat=8):
            names = ["ship_present", "ship_valid", "context_present", "context_valid",
                     "direct_present", "direct_valid", "fallback_present", "fallback_valid"]
            options = dict(zip(names, values), mode=mode)
            original.configure(**options)
            patched.configure(**options)
            expected_owner = original.native_owner_predicate()
            native_predicate_cases += 1
            expected_player = values[0] and values[1] and expected_owner
            baseline = original.run(500.0)
            actual = patched.run(500.0)
            assert actual == baseline * (16.0 if expected_player else 1.0), options
            owner_cases += 1
    for mode in [1, 2]:
        for values in itertools.product([0.0, 0.125, 30.0, 500.0, 1200.0],
                                        [0.5, 1.0, 1.25], [0.0, 0.25, 1.0, 2.0],
                                        [0.0, 50.0], [False, True]):
            original.configure(mode=mode)
            patched.configure(mode=mode)
            baseline = original.run(*values)
            actual = patched.run(*values)
            assert actual == f32(baseline * (16.0 if mode == 2 else 1.0)), (mode, values, baseline, actual)
            assert patched.run(*values) == actual  # A second getter call must not accumulate 16x.
            speed_cases += 1
    for mode, kind, reverse, distance, speed in itertools.product(
        [1, 2], ["point", "object", "path"], [False, True],
        [0, 100, 2000, 5999, 6000, 6001, 10000, 20000, 36000, 100000],
        [125, 500, 1200],
    ):
        patched.configure(mode=mode)
        patched.navigation(distance=distance, kind=kind, reverse=reverse)
        actual = patched.run(speed)
        expected = speed if mode != 2 else max(
            speed, min(speed * 16, (distance - max(8 * speed, 4 * 300)) / 4))
        assert actual == f32(expected), (mode, kind, reverse, distance, speed, actual, expected)
        approach_cases += 1
    for kwargs in [
        {"active": False}, {"arrived": True}, {"kind": "path", "loop": True},
        {"kind": "path", "count": 0}, {"kind": "path", "count": -1},
        {"distance": float("nan")}, {"distance": float("inf")},
    ]:
        patched.configure()
        patched.navigation(**kwargs)
        assert patched.run(500) == 500, kwargs
        approach_cases += 1
    for kind in ["object", "point"]:
        patched.configure()
        patched.navigation(distance=18000, kind=kind, offset=(3000, 4000),
                           radius=1000, ship_radius=500)
        extra = 5500 + (1000 if kind == "object" else 0)
        assert patched.run(500) == (18000 - extra - 4000) / 4
        approach_cases += 1
    # Moving both endpoints or rotating the geometry must not change slowdown.
    for kind, angle in itertools.product(["point", "object", "path"], [0, .3, 1.7, 3.14]):
        patched.configure()
        patched.navigation(kind=kind, distance=12000, position=(750000, -160000),
                           angle=angle)
        assert math.isclose(patched.run(500), 2000, abs_tol=.01)
        approach_cases += 1
    for turning, heading, distance in itertools.product(
        [.5, 1, 2, 5, 10, 15, 30, 60, 90],
        [0, 30, 59, 61, 90, 120, 180], [1000, 12000, 60000, 500000],
    ):
        patched.configure()
        patched.navigation(distance=distance, turning=turning,
                           heading_error=math.radians(heading))
        margin = max(4000, 1200, 1000 / math.radians(turning))
        expected = max(500, min(8000, (distance - margin) / 4)) if heading < 60 else 500
        assert math.isclose(patched.run(500), expected, abs_tol=.001), (turning, heading, distance)
        approach_cases += 1
    for kwargs in [
        {"turning": 0}, {"turning": -1}, {"turning": float("nan")},
        {"turning": float("inf")}, {"velocity": 0},
        {"velocity": float("nan")}, {"velocity": float("inf")},
        {"arrival": float("nan")}, {"arrival": float("inf")},
        {"kind": "object", "radius": float("nan")},
        {"kind": "object", "radius": float("inf")},
        {"ship_radius": float("nan")}, {"ship_radius": float("inf")},
    ]:
        patched.configure()
        patched.navigation(**kwargs)
        assert patched.run(500) == 500, kwargs
        approach_cases += 1
    patched.configure()
    patched.navigation(distance=1e100)
    assert patched.run(1e38) == f32(1e38)  # 16x must not overflow a float result.
    approach_cases += 1
    return {
        "native_owner_predicate_differential_cases": native_predicate_cases,
        "owner_branch_cases": owner_cases,
        "speed_parameter_cases": speed_cases,
        "player_cruise_speed_max_multiplier": 16,
        "approach_speed_cases": approach_cases,
        "endpoint_slowdown": "max(base, min(16*base, (safe_distance-max(8*base,4*arrival_range,2*base/angular_speed))/4))",
        "boost_requires_velocity_heading_within_60_degrees": True,
        "slow_turning_ships_receive_larger_approach_margin": True,
        "near_endpoint_returns_original_speed": True,
        "forward_reverse_object_and_point_targets_checked": True,
        "inactive_arrived_loop_and_invalid_path_use_original_speed": True,
        "enemy_speed_identical": True,
        "zero_speed_preserved": True,
        "no_multiplier_accumulation": True,
        "nonvolatile_registers_and_stack_preserved": True,
        "native_navigation_and_velocity_limit_share_getter": True,
        "acceleration_turning_and_script_limits_preserved": True,
        "runtime_sailing_verified": False,
    }
