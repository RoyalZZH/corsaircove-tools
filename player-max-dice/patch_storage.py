"""Reversible RX storage with an appended, hash-locked extension for version 1.7.

The original certificate no longer authenticates any modified image. Its file
allocation is reused for a normal executable section, with the security
directory cleared. The extension holds new helpers and a complete copy of
the exception table. Original overwritten bytes remain in the manifest;
disabling restores those bytes and removes only the verified extension.
"""
import struct

import inspect_pe as pe

SECTION_RVA = 0xBA3F000
SECTION_RAW = 0xB66EE00
EXCEPTION_TABLE_RVA = 0xBA50000
MAX_RUNTIME_FUNCTIONS = 64
SECTION_SIZE = ((EXCEPTION_TABLE_RVA - SECTION_RVA + pe.exception_size
                 + MAX_RUNTIME_FUNCTIONS * 12 + 0x1FF) & ~0x1FF)
IMAGE_LENGTH = SECTION_RAW + SECTION_SIZE
SECTION_HEADER = pe.nt + 24 + pe.optional_size + pe.section_count * 40
OPTIONAL = pe.nt + 24

assert pe.section_count == 9
assert pe.data[SECTION_HEADER:SECTION_HEADER + 40] == bytes(40)
assert struct.unpack_from("<II", pe.data, OPTIONAL + 112 + 4 * 8) == (
    SECTION_RAW, len(pe.data) - SECTION_RAW)
assert SECTION_RAW < len(pe.data) < IMAGE_LENGTH
assert max(s[2] + s[3] for s in pe.sections) == SECTION_RAW
assert max((s[1] + max(s[3], s[4]) + 0xFFF) & ~0xFFF
           for s in pe.sections) == SECTION_RVA
assert pe.exception_size == 0x6B45A0


def raw(rva):
    if rva >= pe.base:
        rva -= pe.base
    if SECTION_RVA <= rva < SECTION_RVA + SECTION_SIZE:
        return SECTION_RAW + rva - SECTION_RVA
    return pe.raw(rva)


def at_offset(name, offset, replacement):
    assert replacement and 0 <= offset < IMAGE_LENGTH
    assert offset + len(replacement) <= IMAGE_LENGTH
    before = pe.data[offset:offset + len(replacement)]
    before += bytes(len(replacement) - len(before))
    return {"name": name, "offset": offset,
            "before": before.hex(),
            "after": replacement.hex()}


def make_patch(name, rva, replacement):
    return {"rva": rva, **at_offset(name, raw(rva), replacement)}


def metadata_patches(runtime_functions):
    entries = sorted(runtime_functions)
    assert 0 < len(entries) <= MAX_RUNTIME_FUNCTIONS
    assert all(SECTION_RVA <= start < end <= SECTION_RVA + SECTION_SIZE
               and SECTION_RVA <= unwind < SECTION_RVA + SECTION_SIZE
               and unwind % 4 == 0
               for start, end, unwind in entries)
    assert all(a[1] <= b[0] for a, b in zip(entries, entries[1:]))
    assert pe.functions[-1][1] <= entries[0][0]
    assert all(end <= EXCEPTION_TABLE_RVA and unwind < EXCEPTION_TABLE_RVA
               for _, end, unwind in entries)
    old_code_size = struct.unpack_from("<I", pe.data, OPTIONAL + 4)[0]
    new_image_size = (SECTION_RVA + SECTION_SIZE + 0xFFF) & ~0xFFF
    section = struct.pack("<8sIIIIIIHHI", b".pmd\0\0\0\0", SECTION_SIZE,
                          SECTION_RVA, SECTION_SIZE, SECTION_RAW,
                          0, 0, 0, 0, 0x60000020)
    return [
        at_offset("pmd_section_count", pe.nt + 6,
                  struct.pack("<H", pe.section_count + 1)),
        at_offset("pmd_size_of_code", OPTIONAL + 4,
                  struct.pack("<I", old_code_size + SECTION_SIZE)),
        at_offset("pmd_size_of_image", OPTIONAL + 56,
                  struct.pack("<I", new_image_size)),
        at_offset("pmd_clear_invalid_certificate_directory",
                  OPTIONAL + 112 + 4 * 8, bytes(8)),
        at_offset("pmd_rx_section_header", SECTION_HEADER, section),
        at_offset("pmd_exception_directory", OPTIONAL + 112 + 3 * 8,
                  struct.pack("<II", EXCEPTION_TABLE_RVA,
                              pe.exception_size + len(entries) * 12)),
    ]


def extended_baseline():
    return bytearray(pe.data) + bytearray(IMAGE_LENGTH - len(pe.data))


def write_exception_table(image, runtime_functions):
    entries = pe.functions + sorted(runtime_functions)
    assert len(image) == IMAGE_LENGTH
    table = b"".join(struct.pack("<III", *entry) for entry in entries)
    offset = raw(EXCEPTION_TABLE_RVA)
    assert image[offset:offset + len(table)] == bytes(len(table))
    image[offset:offset + len(table)] = table
    return table


def verify(image, runtime_functions):
    """Parse the candidate as a PE and verify the mapped code/unwind storage."""
    import pefile
    parsed = pefile.PE(data=bytes(image), fast_load=True)
    assert parsed.FILE_HEADER.NumberOfSections == 10
    assert len(image) == IMAGE_LENGTH
    section = parsed.sections[-1]
    assert section.Name.rstrip(b"\0") == b".pmd"
    assert section.VirtualAddress == SECTION_RVA
    assert section.PointerToRawData == SECTION_RAW
    assert section.SizeOfRawData == section.Misc_VirtualSize == SECTION_SIZE
    assert section.Characteristics == 0x60000020  # Read + Execute, not writable.
    assert parsed.OPTIONAL_HEADER.DATA_DIRECTORY[4].VirtualAddress == 0
    assert parsed.OPTIONAL_HEADER.DATA_DIRECTORY[4].Size == 0
    entries = sorted(runtime_functions)
    directory = parsed.OPTIONAL_HEADER.DATA_DIRECTORY[3]
    assert directory.VirtualAddress == EXCEPTION_TABLE_RVA
    table_offset = parsed.get_offset_from_rva(directory.VirtualAddress)
    actual = list(struct.iter_unpack(
        "<III", image[table_offset:table_offset + directory.Size]))
    assert actual == pe.functions + entries
    for start, end, unwind in entries:
        assert parsed.get_offset_from_rva(start) == raw(start)
        assert parsed.get_offset_from_rva(end - 1) == raw(end - 1)
        assert parsed.get_offset_from_rva(unwind) == raw(unwind)
        header = image[raw(unwind):raw(unwind) + 4]
        assert header[0] == 1  # UNWIND_INFO version 1, no handlers/chains.
        count = header[2]
        info_end = unwind + 4 + ((count + 1) & ~1) * 2
        assert info_end <= SECTION_RVA + SECTION_SIZE
        assert header[1] <= end - start
        assert not any(a <= unwind < b for a, b, _ in entries)
    return {
        "pe_parse_and_section_mapping": "passed",
        "new_section": ".pmd",
        "new_section_read_execute_only": True,
        "file_length_unchanged": False,
        "original_length": len(pe.data),
        "extended_length": IMAGE_LENGTH,
        "extension_length": IMAGE_LENGTH - len(pe.data),
        "original_exception_table_preserved": True,
        "complete_exception_table_relocated": True,
        "original_certificate_allocation_reused": True,
        "invalid_signature_directory_cleared": True,
        "original_runtime_functions_preserved": len(pe.functions),
        "new_registered_runtime_functions": len(entries),
        "exception_table_sorted": True,
        "unwind_info_version": 1,
        "windows_loader_runtime_verified": False,
    }
