"""Literal constructor defaults must retain width and reflected-byte evidence."""
from pathlib import Path
import struct
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from native_schema import NativeSchema


class NativeByteDefaultTests(unittest.TestCase):
    def schema_fixture(self, store, *, field_type="Enum", offset=56):
        schema = NativeSchema.__new__(NativeSchema)
        schema.base = 0x140000000
        register, ctor = 32, 128
        registration = b"\x48\x8d\x05" + struct.pack("<i", ctor-register-7) + b"\x49\x89\x43\xd0\xc3"
        constructor = b"\x48\x8b\x19" + store + b"\xc3"
        image = bytearray(512)
        image[register:register+len(registration)] = registration
        image[ctor:ctor+len(constructor)] = constructor
        schema.data = bytes(image)
        schema.raw = lambda address: address - schema.base
        schema.function_starts = [register, ctor]
        schema.functions = [(register, register+len(registration), 0), (ctor, ctor+len(constructor), 0)]
        schema.class_params = {1: {"name": "Example", "constructor": schema.base+register}}
        schema.schemas = {
            "Example": {"properties": [{"name": "Type", "offset": offset, "type": field_type,
                                         "underlying": {"type": "Byte"}, "target": "ExampleEnum"}]},
            "ExampleEnum": {"values": [{"name": "Repeatable", "value": 0}, {"name": "Unique", "value": 1}]},
        }
        return schema

    def test_real_combined_event_type_store_extracts_unique_and_keeps_full_evidence(self):
        # Exact six bytes read at CCommunityEventDefinition ctor RVA 0x58f4b09.
        store = bytes.fromhex("66 c7 43 38 01 01")
        schema = self.schema_fixture(store)
        schema._constructor_default("Example", "Type")
        result = schema.schemas["Example"]
        self.assertEqual(result["defaults"]["Type"], 1)
        evidence = result["defaults_evidence"]["Type"]
        self.assertEqual(evidence["store_bytes"], store.hex())
        self.assertEqual((evidence["store_width"], evidence["store_offset"], evidence["reflected_offset"]), (2, 56, 56))
        self.assertEqual(evidence["store_rva"], 131)

    def test_covering_store_byte_order_and_displacements(self):
        cases = [
            ("c6 43 38 00", 56, 0),
            ("66 c7 43 38 01 00", 57, 0),
            ("c7 43 38 00 01 02 03", 59, 3),
            ("66 c7 83 08 01 00 00 00 01", 265, 1),
            ("c6 83 08 01 00 00 01", 264, 1),
        ]
        for raw, offset, expected in cases:
            with self.subTest(raw=raw, offset=offset):
                recovered = NativeSchema._byte_immediate_default(bytes.fromhex(raw), offset)
                self.assertIsNotNone(recovered)
                self.assertEqual(recovered[0], expected)

    def test_missing_ambiguous_outside_truncated_and_unsupported_stores_stay_unknown(self):
        cases = ["", "66 c7 43 39 01 01", "66 c7 43 38 01", "48 c7 43 38 01 00 00 00",
                 "c6 43 38 01 c6 43 38 00", "66 c7 43 38 01 01 c6 43 38 01"]
        for raw in cases:
            with self.subTest(raw=raw):
                self.assertIsNone(NativeSchema._byte_immediate_default(bytes.fromhex(raw), 56))
        schema = self.schema_fixture(bytes.fromhex("c6 43 38 02"))
        schema._constructor_default("Example", "Type")
        self.assertNotIn("defaults", schema.schemas["Example"], "Unknown enum values are not accepted")

    def test_existing_integer_defaults_and_non_integer_type_gate(self):
        schema = self.schema_fixture(bytes.fromhex("c7 43 38 05 00 00 00"), field_type="Int")
        schema._constructor_default("Example", "Type")
        self.assertEqual(schema.schemas["Example"]["defaults"]["Type"], 5)
        schema = self.schema_fixture(bytes.fromhex("c7 43 38 05 00 00 00"), field_type="Float")
        schema._constructor_default("Example", "Type")
        self.assertNotIn("defaults", schema.schemas["Example"])


if __name__ == "__main__":
    unittest.main()
