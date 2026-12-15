"""Construction-menu annotations must preserve the production accounting.

Only normalized source-backed menu fields are inspected here. UI grouping must
continue to count canonical recipe rows once, irrespective of memberships.
"""
from collections import defaultdict
import copy
import json
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from calculator import calculate_fleet

MENU_SOURCE = "/Game/UI/GameHUD/Placement/DA_ConstructionMenu"
STEW = "/Game/Economy/Resources/DataAssets/DA_Resource_Crew_Stew"
MEMBERSHIP_FIELDS = ("id", "name", "order", "source", "category_index")


class ProductionGroupDataTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = json.loads((ROOT / "data/dataset.json").read_text(encoding="utf-8"))
        cls.catalog = cls.data.get("menu_categories", [])
        cls.buildings = {row["id"]: row for row in cls.data["buildings"]}
        cls.recipes = {row["id"]: row for row in cls.data["recipes"]}
        cls.enabled = {
            identifier: recipe for identifier, recipe in cls.recipes.items()
            if recipe.get("enabled", recipe.get("active", True))
            and any(amount > 0 for amount in (recipe.get("outputs") or {}).values())
        }
        cls.catalog_by_id = {entry["id"]: entry for entry in cls.catalog}
        cls.expected_memberships = defaultdict(list)
        for entry in cls.catalog:
            for building_id in entry["building_ids"]:
                cls.expected_memberships[building_id].append({
                    field: entry[field] for field in MEMBERSHIP_FIELDS})
        cls.stripped = copy.deepcopy(cls.data)
        cls.stripped.pop("menu_categories", None)
        for field in ("buildings", "recipes"):
            for record in cls.stripped[field]:
                record.pop("menu_categories", None)
        cls.fleet = {s["id"]: 1 for s in cls.data["ships"] if s.get("playable")}
        cls.maximum = {t["id"]: t["max_level"] for t in cls.data["technologies"]}
        cls.stew_routes = [r["id"] for r in cls.enabled.values() if STEW in r["outputs"]]

    def require_catalog(self):
        self.assertTrue(self.catalog, "The snapshot lacks source construction-menu categories")

    def check_result_equal(self, options):
        actual = calculate_fleet(self.data, self.fleet, options)
        unclassified = calculate_fleet(self.stripped, self.fleet, options)
        self.assertEqual(actual["status"], "ok", actual["warnings"])
        self.assertEqual(actual, unclassified,
                         "Classification metadata changed a calculation value or selected route")
        recipe_ids = [row["recipe_id"] for row in actual["buildings"]]
        self.assertEqual(len(recipe_ids), len(set(recipe_ids)))
        self.assertAlmostEqual(actual["total_workers"],
                               sum(row["workers_total"] for row in actual["buildings"]))
        return actual

    def test_catalog_has_source_order_and_distinct_direct_buildings(self):
        self.require_catalog()
        self.assertEqual(len(self.catalog_by_id), len(self.catalog))
        self.assertEqual(len(self.recipes), len(self.data["recipes"]),
                         "Category expansion must not duplicate recipe records")
        self.assertEqual(len(self.buildings), len(self.data["buildings"]),
                         "Category expansion must not duplicate building records")
        self.assertEqual([entry["order"] for entry in self.catalog],
                         list(range(len(self.catalog))))
        for entry in self.catalog:
            with self.subTest(category=entry["id"]):
                self.assertEqual(entry["source"], MENU_SOURCE)
                self.assertIsInstance(entry["category_index"], int)
                self.assertEqual(
                    entry["id"], f"{MENU_SOURCE}#CategoriesInternal[{entry['category_index']}]")
                self.assertTrue(entry["name"].strip())
                self.assertTrue(entry["name_raw"], "A category must retain its source text reference")
                self.assertEqual(len(entry["building_ids"]), len(set(entry["building_ids"])))
                self.assertTrue(set(entry["building_ids"]).issubset(self.buildings),
                                "A menu building is missing from the encyclopedia")

    def test_building_memberships_match_menu_catalog_without_name_inference(self):
        self.require_catalog()
        for building_id, building in self.buildings.items():
            with self.subTest(building=building_id):
                expected = self.expected_memberships[building_id]
                actual = building.get("menu_categories")
                self.assertIsInstance(actual, list)
                self.assertEqual(actual, expected)
                self.assertEqual(bool(actual), bool(building.get("buildable")))
                self.assertEqual(len(actual), len({entry["id"] for entry in actual}))

    def test_every_enabled_production_recipe_has_its_real_building_categories(self):
        self.require_catalog()
        self.assertGreater(len(self.enabled), 0)
        covered = set()
        for recipe_id, recipe in self.enabled.items():
            with self.subTest(recipe=recipe_id):
                building_id = recipe["building_id"]
                self.assertIn(building_id, self.buildings)
                expected = self.expected_memberships[building_id]
                self.assertTrue(expected, "Enabled production has no direct construction-menu source")
                self.assertEqual(recipe.get("menu_categories"), expected)
                self.assertEqual(recipe["menu_categories"],
                                 self.buildings[building_id]["menu_categories"])
                covered.add(recipe_id)
        self.assertEqual(covered, set(self.enabled))

    def test_nested_deleted_building_does_not_gain_a_category_or_route(self):
        self.require_catalog()
        deleted = [b for b in self.buildings.values() if b["id"].endswith("/Building_DELETEME")]
        self.assertTrue(deleted, "The original asset remains available for inspection")
        for building in deleted:
            self.assertEqual(building.get("menu_categories"), [])
            self.assertFalse(building.get("buildable"))
            for recipe in self.recipes.values():
                if recipe.get("building_id") == building["id"]:
                    self.assertEqual(recipe.get("menu_categories"), [])
                    self.assertFalse(recipe.get("enabled", recipe.get("active", True)))

    def test_annotations_preserve_baseline_and_maximum_technology_results(self):
        self.require_catalog()
        base = self.check_result_equal({})
        maximum = self.check_result_equal({"tech_levels": self.maximum})
        self.assertEqual(base["crew_by_type"], maximum["crew_by_type"])
        self.assertLess(sum(row["theoretical"] for row in maximum["buildings"]),
                        sum(row["theoretical"] for row in base["buildings"]))

    def test_annotations_preserve_each_stew_choice_and_external_supply(self):
        self.require_catalog()
        self.assertEqual(len(self.stew_routes), 3)
        for recipe_id in self.stew_routes:
            for levels in ({}, self.maximum):
                with self.subTest(route=recipe_id, technology=bool(levels)):
                    result = self.check_result_equal({
                        "recipe_choices": {STEW: recipe_id}, "tech_levels": levels})
                    used = [row["recipe_id"] for row in result["buildings"]
                            if row["outputs"].get(STEW, 0) > 0]
                    self.assertEqual(used, [recipe_id])
        result = self.check_result_equal({
            "recipe_choices": {STEW: self.stew_routes[-1]},
            "external_resources": [STEW], "tech_levels": self.maximum})
        self.assertFalse(any(row["outputs"].get(STEW, 0) for row in result["buildings"]))
        self.assertTrue(any(row["resource_id"] == STEW for row in result["base_resources"]))

    def test_multiple_memberships_are_annotations_and_never_extra_industries(self):
        self.require_catalog()
        multiple = [r for r in self.enabled.values() if len(r["menu_categories"]) > 1]
        # Real shared memberships are kept in source order, without duplicating
        # recipe records or making a second building for another category.
        for recipe in multiple:
            self.assertEqual([x["order"] for x in recipe["menu_categories"]],
                             sorted(x["order"] for x in recipe["menu_categories"]))
            self.assertEqual(sum(r["id"] == recipe["id"] for r in self.data["recipes"]), 1)
        reference = calculate_fleet(self.data, self.fleet, {"tech_levels": self.maximum})
        annotated = copy.deepcopy(self.data)
        # Also stress the future case: extra category memberships must not be
        # interpreted as extra production rules or workers by the calculator.
        extra = [{field: category[field] for field in MEMBERSHIP_FIELDS}
                 for category in self.catalog[:2]]
        for collection in ("recipes", "buildings"):
            for record in annotated[collection]:
                record["menu_categories"] = copy.deepcopy(extra)
        actual = calculate_fleet(annotated, self.fleet, {"tech_levels": self.maximum})
        self.assertEqual(reference["status"], "ok", reference["warnings"])
        self.assertEqual(actual, reference)
        identifiers = [row["recipe_id"] for row in actual["buildings"]]
        self.assertEqual(len(identifiers), len(set(identifiers)))


if __name__ == "__main__":
    unittest.main()
