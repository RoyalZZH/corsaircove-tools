"""Construction availability follows menu roots, not production-chain illustrations."""
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from data_import import _construction_menu_buildings, _construction_menu_categories
from iostore import FormatError


class MenuLocalization:
    def text(self, value, english=False):
        return value.get("source","") if isinstance(value,dict) else ""


class ConstructionMenuRouteTests(unittest.TestCase):
    def make_menu(self, roots):
        return {
            "source": "CorsairCove/Content/UI/DA_Menu.uasset",
            "objects": [
                {"id": "menu#0", "name": "DA_Menu",
                 "properties": {"CategoriesInternal": [
                     {"CategoryName":{"source":"First category"},
                      "ConstructionEntries": roots}]}},
                {"id": "menu#1", "name": "root",
                 "properties": {"Structure": "/Game/Buildings/Active",
                                "Input_1": "menu#2"}},
                {"id": "menu#2", "name": "nested_input",
                 "properties": {"Structure": "/Game/Buildings/OldInput"}},
                {"id": "menu#3", "name": "orphan",
                 "properties": {"Structure": "/Game/Buildings/Unused"}},
            ],
        }

    def test_nested_input_and_orphan_are_not_buildable(self):
        self.assertEqual(
            _construction_menu_buildings(self.make_menu(["menu#1"])),
            {"/Game/Buildings/Active"},
        )

    def test_nested_input_becomes_buildable_when_it_has_its_own_root(self):
        self.assertEqual(
            _construction_menu_buildings(self.make_menu(["menu#1", "menu#2"])),
            {"/Game/Buildings/Active", "/Game/Buildings/OldInput"},
        )

    def test_missing_root_object_rejects_incomplete_refresh(self):
        with self.assertRaises(FormatError):
            _construction_menu_buildings(self.make_menu(["menu#missing"]))

    def test_root_without_structure_rejects_unknown_layout(self):
        menu = self.make_menu(["menu#1"])
        del menu["objects"][1]["properties"]["Structure"]
        with self.assertRaises(FormatError):
            _construction_menu_buildings(menu)

    def test_missing_categories_does_not_promote_all_objects(self):
        menu = self.make_menu(["menu#1"])
        menu["objects"][0]["properties"] = {}
        with self.assertRaises(FormatError):
            _construction_menu_buildings(menu)

    def test_category_mapping_has_actual_root_source_and_no_nested_membership(self):
        catalog, members = _construction_menu_categories(
            self.make_menu(["menu#1"]), MenuLocalization())
        self.assertEqual(catalog[0]["name"], "First category")
        self.assertEqual(catalog[0]["building_ids"], ["/Game/Buildings/Active"])
        membership = members["/Game/Buildings/Active"][0]
        self.assertEqual(membership["id"], "menu#CategoriesInternal[0]")
        self.assertEqual(membership["source"], "menu")
        self.assertEqual(membership["category_index"], 0)
        self.assertEqual(members.get("/Game/Buildings/OldInput", []), [])
        self.assertEqual(members.get("/Game/Buildings/Unused", []), [])

    def test_category_order_follows_menu_not_caption_sorting(self):
        menu = self.make_menu(["menu#1"])
        menu["objects"][0]["properties"]["CategoriesInternal"] = [
            {"CategoryName":{"source":"Z first"}, "ConstructionEntries":["menu#1"]},
            {"CategoryName":{"source":"A second"}, "ConstructionEntries":["menu#2"]},
        ]
        catalog, members = _construction_menu_categories(menu, MenuLocalization())
        self.assertEqual([c["name"] for c in catalog], ["Z first", "A second"])
        self.assertEqual([c["order"] for c in catalog], [0, 1])
        # A nested input with its own root belongs only to that root's category.
        self.assertEqual([c["order"] for c in members["/Game/Buildings/OldInput"]], [1])

    def test_multiple_memberships_preserve_menu_order_without_duplicates(self):
        menu = self.make_menu(["menu#1"])
        menu["objects"][0]["properties"]["CategoriesInternal"].append(
            {"CategoryName":{"source":"Second category"},
             "ConstructionEntries":["menu#1", "menu#1"]})
        catalog, members = _construction_menu_categories(menu, MenuLocalization())
        self.assertEqual([c["order"] for c in members["/Game/Buildings/Active"]], [0, 1])
        self.assertEqual(catalog[1]["building_ids"], ["/Game/Buildings/Active"])

    def test_identical_category_captions_do_not_merge_distinct_menu_groups(self):
        menu = self.make_menu(["menu#1"])
        menu["objects"][0]["properties"]["CategoriesInternal"].append(
            {"CategoryName":{"source":"First category"}, "ConstructionEntries":["menu#2"]})
        catalog, _ = _construction_menu_categories(menu, MenuLocalization())
        self.assertEqual(catalog[0]["name"], catalog[1]["name"])
        self.assertNotEqual(catalog[0]["id"], catalog[1]["id"])

    def test_missing_category_name_rejects_incomplete_mapping(self):
        menu = self.make_menu(["menu#1"])
        del menu["objects"][0]["properties"]["CategoriesInternal"][0]["CategoryName"]
        with self.assertRaises(FormatError):
            _construction_menu_categories(menu, MenuLocalization())

    def test_category_mapping_retains_missing_root_guard(self):
        with self.assertRaises(FormatError):
            _construction_menu_categories(self.make_menu(["menu#missing"]), MenuLocalization())


if __name__ == "__main__":
    unittest.main()
