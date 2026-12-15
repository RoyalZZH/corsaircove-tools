"""Amplify accepted Coin income, preserving the original resource remainder."""
import itertools
import struct

import inspect_pe as pe
from keystone import Ks, KS_ARCH_X86, KS_MODE_64
from unicorn import Uc, UC_ARCH_X86, UC_MODE_64, UC_HOOK_CODE
from unicorn.x86_const import *

SITE = 0x5CC9FC5
CAVE = 0xD30BB1
GLOBAL_RETURNS = (0x5B45240, 0x5B4539F)
WRAPPER_RETURN = 0x5B48479
STARTING_RETURN = 0x5B467BF
MAX_INT = 0x7FFFFFFF

# RAX is the originally accepted amount; R8D is raw balance (not available
# balance minus reservations). EDI remains the original unaccepted remainder.
# This leaf touches only volatile registers; no stack allocation or calls.
ASM = f"""
lea r9d, [r8 + rax]
test eax, eax
jle done
lea r10, [rip + caller_existing]
cmp qword ptr [rsp + 0x30], r10
je global_credit
lea r10, [rip + caller_new]
cmp qword ptr [rsp + 0x30], r10
jne done
global_credit:
test rbp, rbp
jz done
mov r10, qword ptr [rbp + 0x18]
test r10, r10
jz done
mov r10, qword ptr [r10 + 0x1b0]
test r10, r10
jz done
mov r10, qword ptr [r10 + 0x360]
test r10, r10
jz done
mov r10, qword ptr [r10 + 0x158]
test r10, r10
jz done
mov r11d, dword ptr [r10 + 0xc]
cmp dword ptr [rsi + 8], r11d
jne done
lea r10, [rip + wrapper_return]
cmp qword ptr [rsp + 0x100], r10
jne income
lea r10, [rip + starting_return]
cmp qword ptr [rsp + 0x180], r10
je done
income:
mov r10d, eax
shl r10, 6
mov r11d, 0x7fffffff
movsxd rdx, r8d
sub r11, rdx
cmp byte ptr [rsi + 0x18], 0
je limit_ready
movsxd rdx, dword ptr [rsi + 0x14]
movsxd rcx, dword ptr [rsi + 0x30]
sub rdx, rcx
movsxd rcx, r8d
sub rdx, rcx
cmp r11, rdx
cmovg r11, rdx
limit_ready:
cmp r10, r11
cmovg r10, r11
cmp r10, rax
jle done
sub r10, rax
movsxd rdx, dword ptr [rsi + 0x28]
mov ecx, 0x7fffffff
sub rcx, rdx
sub rcx, rax
test rcx, rcx
jle done
cmp r10, rcx
cmovg r10, rcx
add r9d, r10d
add dword ptr [rsi + 0x28], r10d
done:
mov rdx, rbp
ret
caller_existing = {pe.base + GLOBAL_RETURNS[0]}
caller_new = {pe.base + GLOBAL_RETURNS[1]}
wrapper_return = {pe.base + WRAPPER_RETURN}
starting_return = {pe.base + STARTING_RETURN}
"""
stub = bytes(Ks(KS_ARCH_X86, KS_MODE_64).asm(ASM, addr=pe.base + CAVE)[0])
assert len(stub) < 1103
assert pe.data[pe.raw(CAVE):pe.raw(CAVE) + 1103] == b"\xcc" * 1103
assert all(pe.containing(CAVE + i) is None for i in range(len(stub)))
PATCHES = [
    {
        "name": "accepted_global_coin_credit",
        "rva": SITE,
        "offset": pe.raw(SITE),
        "before": "458d0c00488bd5",
        "after": (b"\xe8" + struct.pack("<i", CAVE - SITE - 5) + b"\x90\x90").hex(),
    },
    {
        "name": "coin_income_64x_with_capacity_and_startup_checks",
        "rva": CAVE,
        "offset": pe.raw(CAVE),
        "before": (b"\xcc" * len(stub)).hex(),
        "after": stub.hex(),
    },
]

STACK, MODEL, WORLD, GI, SETTINGS, COIN, ENTRY, STOP = (
    0x100000, 0x200000, 0x210000, 0x220000,
    0x230000, 0x240000, 0x250000, 0x300000,
)


def signed(value):
    return struct.unpack("<i", struct.pack("<I", value & 0xFFFFFFFF))[0]


class Credit:
    """Run the complete original low-level resource credit/debit function.

    Only the UObject weak-reference validity helper and notification dispatch
    are stubbed. Capacity, reservation, balance, remainder and patched machine
    instructions execute in Unicorn.
    """
    def __init__(self, image, base=pe.base):
        self.base = base
        uc = self.uc = Uc(UC_ARCH_X86, UC_MODE_64)
        for rva, length in [(0x5CC9000, 0x2000), (CAVE & ~0xFFF, 0x2000)]:
            uc.mem_map(base + rva, length)
            uc.mem_write(base + rva, bytes(image[pe.raw(rva):pe.raw(rva) + length]))
        uc.mem_map(STACK, 0x10000)
        for address in [MODEL, WORLD, GI, SETTINGS, COIN, ENTRY, STOP]:
            uc.mem_map(address, 0x1000)
        uc.hook_add(UC_HOOK_CODE, self.hook)

    def hook(self, uc, address, size, user):
        if address == self.base + 0x5CC9F6E:
            uc.reg_write(UC_X86_REG_EAX, self.valid)
            uc.reg_write(UC_X86_REG_RIP, self.base + 0x5CC9F73)
        elif address in [self.base + x for x in (0x5CC9FBE, 0x5CC9FD3, 0x5CC9FFF)]:
            self.notifications.append(tuple(uc.reg_read(reg) for reg in
                (UC_X86_REG_RCX, UC_X86_REG_RDX, UC_X86_REG_R8D, UC_X86_REG_R9D)))
            uc.reg_write(UC_X86_REG_RIP, address + 5)

    def run(self, amount, current=1000, capacity=999999, incoming=0,
            reserved=0, coin=True, valid=True, caller=GLOBAL_RETURNS[0],
            startup=False, chain="normal", ledger=0, expand=False,
            wrapper=False, decoy_start=False):
        uc = self.uc
        self.valid = int(valid)
        self.notifications = []
        uc.mem_write(STACK, b"\xA5" * 0x10000)
        uc.mem_write(ENTRY, b"\0" * 0x78)
        for address in [MODEL, WORLD, GI, SETTINGS, COIN]:
            uc.mem_write(address, b"\0" * 0x1000)
        for address, value in [
            (MODEL + 0x18, 0 if chain == "world" else WORLD),
            (WORLD + 0x1B0, 0 if chain == "gi" else GI),
            (GI + 0x360, 0 if chain == "settings" else SETTINGS),
            (SETTINGS + 0x158, 0 if chain == "coin" else COIN),
        ]:
            uc.mem_write(address, struct.pack("<Q", value))
        uc.mem_write(COIN + 0xC, struct.pack("<i", 12345))
        uc.mem_write(ENTRY + 8, struct.pack("<ii", 12345 if coin else 67890, 1))
        uc.mem_write(ENTRY + 0x10, struct.pack("<ii", current, capacity or 0))
        uc.mem_write(ENTRY + 0x18, bytes([capacity is not None]))
        uc.mem_write(ENTRY + 0x28, struct.pack("<iii", ledger, reserved, incoming))
        entry_sp = STACK + 0x8000
        return_address = self.base + caller if caller else STOP
        # A real RET stops before caller code, which need not be mapped.
        uc.mem_write(entry_sp, struct.pack("<Q", return_address))
        uc.mem_write(entry_sp + 0xD0, struct.pack("<Q",
            self.base + WRAPPER_RETURN if startup or wrapper else STOP))
        uc.mem_write(entry_sp + 0x150, struct.pack("<Q",
            self.base + STARTING_RETURN if startup or decoy_start else STOP))
        preserved = {}
        for n, reg in enumerate((UC_X86_REG_RBX, UC_X86_REG_RBP, UC_X86_REG_RSI,
                                UC_X86_REG_RDI, UC_X86_REG_R12, UC_X86_REG_R13,
                                UC_X86_REG_R14, UC_X86_REG_R15)):
            preserved[reg] = 0x12340000 + n * 0x1111
            uc.reg_write(reg, preserved[reg])
        for n in range(6, 16):
            reg = globals()[f"UC_X86_REG_XMM{n}"]
            preserved[reg] = 0xABCD12340000 + n
            uc.reg_write(reg, preserved[reg])
        uc.reg_write(UC_X86_REG_RSP, entry_sp)
        uc.reg_write(UC_X86_REG_RCX, ENTRY)
        uc.reg_write(UC_X86_REG_RDX, 0 if chain == "model" else MODEL)
        uc.reg_write(UC_X86_REG_R8D, amount & 0xFFFFFFFF)
        uc.reg_write(UC_X86_REG_R9D, int(expand))
        uc.emu_start(self.base + 0x5CC9F40, return_address, count=1000)
        assert uc.reg_read(UC_X86_REG_RIP) == return_address
        assert uc.reg_read(UC_X86_REG_RSP) == entry_sp + 8
        assert all(uc.reg_read(reg) == value for reg, value in preserved.items())
        return {
            "balance": struct.unpack("<i", uc.mem_read(ENTRY + 0x10, 4))[0],
            "capacity": struct.unpack("<i", uc.mem_read(ENTRY + 0x14, 4))[0],
            "ledger": struct.unpack("<i", uc.mem_read(ENTRY + 0x28, 4))[0],
            "remainder": signed(uc.reg_read(UC_X86_REG_EAX)),
            "notifications": self.notifications,
        }


def verify(image):
    original, patched = Credit(pe.data), Credit(image)
    cases = 0

    def compare(**kwargs):
        nonlocal cases
        before, after = original.run(**kwargs), patched.run(**kwargs)
        cases += 1
        # The native caller owns remainder accounting; never multiply it.
        assert after["remainder"] == before["remainder"], (kwargs, before, after)
        eligible = (
            kwargs.get("amount", 0) > 0 and kwargs.get("coin", True)
            and kwargs.get("valid", True) and not kwargs.get("startup", False)
            and kwargs.get("chain", "normal") == "normal"
            and kwargs.get("caller", GLOBAL_RETURNS[0]) in GLOBAL_RETURNS
        )
        current = kwargs.get("current", 1000)
        base_delta = before["balance"] - current
        cap = kwargs.get("capacity", 999999)
        incoming = kwargs.get("incoming", 0)
        # Force-expansion branch is deliberately outside the patch.
        forced_expansion = kwargs.get("expand", False) and before["capacity"] != (cap or 0)
        if eligible and base_delta > 0 and not forced_expansion:
            ceiling = MAX_INT if cap is None else min(MAX_INT, cap - incoming)
            extra = max(0, min(
                base_delta * 63, ceiling - current - base_delta,
                MAX_INT - kwargs.get("ledger", 0) - base_delta,
            ))
            expected = current + base_delta + extra
            assert after["balance"] == expected, (kwargs, before, after, expected)
            assert after["ledger"] == kwargs.get("ledger", 0) + extra, (kwargs, before, after)
        else:
            assert after == before, (kwargs, before, after)
        if after["notifications"]:
            old_value = after["notifications"][-1][2]
            new_value = after["notifications"][-1][3]
            assert old_value == current & 0xFFFFFFFF
            assert signed(new_value) == after["balance"]
        return before, after

    for current, amount, caller in itertools.product(
        [0, 1, 1234, 990000, 999998, 999999],
        [0, 1, 2, 15, 64, 100, 20000, 999999, 1000000, MAX_INT, -1, -100, -1000000],
        GLOBAL_RETURNS,
    ):
        compare(current=current, amount=amount, caller=caller)
    for coin, valid, caller, startup, chain in itertools.product(
        [True, False], [True, False], [*GLOBAL_RETURNS, 0],
        [False, True], ["normal", "model", "world", "gi", "settings", "coin"],
    ):
        compare(amount=25, coin=coin, valid=valid, caller=caller,
                startup=startup, chain=chain)
    for current, reserved, incoming, amount in itertools.product(
        [0, 1000, 998000], [0, 100], [0, 50, 1000], [1, 30, 5000],
    ):
        if reserved <= current:
            compare(current=current, reserved=reserved, incoming=incoming, amount=amount)
            compare(current=current, reserved=reserved, incoming=incoming, amount=-amount)
    for current, amount, cap in itertools.product(
        [0, MAX_INT // 2, MAX_INT - 100, MAX_INT - 1, MAX_INT],
        [1, 2, 100, 100000, MAX_INT // 64, MAX_INT // 64 + 1],
        [None, MAX_INT],
    ):
        # Avoid pre-existing native unbounded overflow; exercise our 64-bit
        # multiplication and saturation while baseline addition is valid.
        if cap is None and current + amount > MAX_INT:
            continue
        compare(current=current, amount=amount, capacity=cap)
    compare(amount=1, ledger=MAX_INT - 1)
    compare(amount=1000, current=999990, expand=True)
    compare(amount=10, wrapper=True)
    compare(amount=10, decoy_start=True)

    # Repeat the exact upstream remainder pattern at a nearly full treasury:
    # original 100 is credited, the bonus fills only 50 free slots, then the
    # next original request's remainder stays 100 on every retry.
    _, first = compare(amount=100, current=999849)
    assert first["balance"] == 999999 and first["remainder"] == 0
    for _ in range(5):
        _, full = compare(amount=100, current=first["balance"])
        assert full["balance"] == 999999 and full["remainder"] == 100

    # Every address in the patch is relative; run at a second ASLR image base.
    relocated = Credit(image, base=pe.base + 0x60000000)
    relocation = relocated.run(amount=123, current=321)
    assert relocation["balance"] == 321 + 123 * 64
    assert relocated.run(amount=123, startup=True)["balance"] == 1123
    return {
        "native_instruction_scenarios": cases,
        "executions_original_plus_patched": cases * 2 + 2,
        "coin_gain_multiplier": 64,
        "coin_asset_identity": "native-valid weak index equals settings Coin UObject index",
        "actual_asset_is_central_storage": True,
        "asset_default_maximum": 999999,
        "capacity_and_incoming_reservations_preserved": True,
        "original_unaccepted_remainder_preserved": True,
        "non_coin_and_private_storage_unchanged": True,
        "negative_and_zero_changes_unchanged": True,
        "starting_coin_chain_excluded": True,
        "load_balance_not_a_credit_hook": True,
        "balance_int32_overflow_prevented_for_amplification": True,
        "native_notifications_use_actual_new_balance": True,
        "extra_income_added_to_storage_remaining_amount": True,
        "nonvolatile_registers_and_stack_preserved": True,
        "aslr_relocation_checked": True,
        "runtime_gameplay_verified": False,
        "note": "Executes original low-level credit/debit machine code with validity and notification calls stubbed; not a game session.",
    }
