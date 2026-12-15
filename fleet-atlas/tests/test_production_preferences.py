"""Known building unlocks drive automatic route choices without guessing tech."""
import copy
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from production_routes import apply_production_preferences
from calculator import calculate_fleet


def recipe(identifier, building, output, inputs=None, default=False):
    return {"id": identifier, "building_id": building, "outputs": {output: 2},
            "inputs": inputs or {}, "workers": {}, "construction_cost": {},
            "cycle_seconds": 60, "is_default": default, "enabled": True}


def dataset():
    return {"resources": [{"id": name, "name": name} for name in ("silver-deco", "silver", "steel", "wood", "coin")],
            "buildings": [{"id": "smith", "availability": "initial_available"},
                          {"id": "advanced", "compass_locations": [{"source": "learned-node"}]},
                          {"id": "steelworks"}, {"id": "woodcutter"}, {"id": "market"}],
            "recipes": [recipe("normal", "smith", "silver-deco", {"silver": 14}, True),
                        recipe("substitute", "advanced", "silver-deco", {"steel": 2, "wood": 6}),
                        recipe("steel", "steelworks", "steel"), recipe("wood", "woodcutter", "wood")],
            "technologies": [{"id": "unrelated-booster", "max_level": 5}],
            "supply_routes": [{"id": "exchange", "building_id": "market", "outputs": {"silver-deco": 10},
                               "inputs": {"coin": 20}, "repeatable": True, "selectable": True,
                               "cooldown_seconds": 60, "manual_required": True}]}


ALL = ["smith", "advanced", "steelworks", "woodcutter", "market"]


class ProductionPreferenceTests(unittest.TestCase):
    def test_unknown_unlocks_preserve_choices_even_with_full_booster_levels(self):
        options = {"recipe_choices": {"silver-deco": "normal"}, "external_resources": ["steel"],
                   "supply_choices": {}, "tech_levels": {"unrelated-booster": 5}}
        result = apply_production_preferences(dataset(), options)
        self.assertEqual(result["recipe_choices"], options["recipe_choices"])
        self.assertEqual(result["external_resources"], ["steel"])
        self.assertEqual(result["changes"], [])
        self.assertTrue(result["warnings"])

    def test_visible_static_building_is_not_assumed_unlocked(self):
        result = apply_production_preferences(dataset(), {"unlocked_buildings": []})
        self.assertIn("silver-deco", result["external_resources"])
        self.assertEqual(result["recipe_choices"], {})

    def test_learned_substitute_avoids_external_raw_materials(self):
        result = apply_production_preferences(dataset(), {"unlocked_buildings": ALL})
        self.assertEqual(result["recipe_choices"]["silver-deco"], "substitute")
        change = next(row for row in result["changes"] if row["resource_id"] == "silver-deco")
        self.assertEqual(change["external_dependencies"], [])
        self.assertEqual(change["before"]["route_id"], "normal")

    def test_local_production_removes_lower_priority_external_and_supply_choices(self):
        result = apply_production_preferences(dataset(), {"unlocked_buildings": ALL,
                 "external_resources": ["silver-deco"], "supply_choices": {"silver-deco": "exchange"}})
        self.assertNotIn("silver-deco", result["external_resources"])
        self.assertNotIn("silver-deco", result["supply_choices"])
        self.assertEqual(result["recipe_choices"]["silver-deco"], "substitute")

    def test_local_chain_with_remaining_gap_still_precedes_manual_supply(self):
        result = apply_production_preferences(dataset(), {"unlocked_buildings": ["smith", "market"]})
        self.assertEqual(result["recipe_choices"]["silver-deco"], "normal")
        row = next(row for row in result["recommendations"] if row["resource_id"] == "silver-deco")
        self.assertEqual(row["external_dependencies"], ["silver"])

    def test_confirmed_repeatable_unlocked_manual_supply_precedes_external(self):
        result = apply_production_preferences(dataset(), {"unlocked_buildings": ["market"], "external_resources": ["silver-deco"]})
        self.assertEqual(result["supply_choices"]["silver-deco"], "exchange")
        self.assertNotIn("silver-deco", result["external_resources"])

    def test_unverified_manual_rules_conditions_and_cooldown_are_never_automatic(self):
        for field, value in [("repeatable", None), ("selectable", False), ("cooldown_seconds", None),
                             ("cooldown_seconds", True), ("conditions_present", True)]:
            data = dataset()
            data["supply_routes"][0][field] = value
            with self.subTest(field=field, value=value):
                result = apply_production_preferences(data, {"unlocked_buildings": ["market"]})
                self.assertFalse(result["supply_choices"])
                self.assertIn("silver-deco", result["external_resources"])

    def test_manual_exchange_with_producible_inputs_is_not_selected_until_solver_supports_it(self):
        data = dataset()
        data["supply_routes"][0]["inputs"] = {"steel": 2}
        self.assertFalse(apply_production_preferences(data, {"unlocked_buildings": ["market"]})["supply_choices"])

    def test_protected_manual_choice_survives_and_explicit_reset_reapplies(self):
        options = {"unlocked_buildings": ALL, "external_resources": ["silver-deco"],
                   "manual_route_resources": ["silver-deco"]}
        result = apply_production_preferences(dataset(), options)
        self.assertIn("silver-deco", result["external_resources"])
        self.assertTrue(next(row for row in result["recommendations"] if row["resource_id"] == "silver-deco")["manual"])
        options["manual_route_resources"] = []
        self.assertNotIn("silver-deco", apply_production_preferences(dataset(), options)["external_resources"])

    def test_locked_substitute_is_never_selected(self):
        result = apply_production_preferences(dataset(), {"unlocked_buildings": ["smith", "steelworks", "woodcutter"]})
        self.assertEqual(result["recipe_choices"]["silver-deco"], "normal")

    def test_cycles_are_not_automatically_claimed_self_sufficient(self):
        data = dataset()
        data["recipes"] = [recipe("a", "smith", "a", {"b": 1}), recipe("b", "advanced", "b", {"a": 1})]
        result = apply_production_preferences(data, {"unlocked_buildings": ALL})
        self.assertTrue({"a", "b"} & set(result["external_resources"]))

    def test_inputs_and_previous_settings_are_not_mutated_and_reapplication_is_stable(self):
        data, options = dataset(), {"unlocked_buildings": ALL, "external_resources": ["silver-deco"]}
        originals = copy.deepcopy((data, options))
        result = apply_production_preferences(data, options)
        self.assertEqual((data, options), originals)
        next_options = {**options, **{key: result[key] for key in ("recipe_choices", "supply_choices", "external_resources")}}
        repeated = apply_production_preferences(data, next_options)
        self.assertEqual(repeated["changes"], [])
        self.assertEqual(repeated["recipe_choices"], result["recipe_choices"])


class RealDataPreferenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = json.loads((Path(__file__).resolve().parents[1] / "data/dataset.json").read_text(encoding="utf-8"))

    def test_actual_learned_alternatives_choose_tinkerer_and_master_shipwright(self):
        options = {"unlocked_buildings": [b["id"] for b in self.data["buildings"]]}
        result = apply_production_preferences(self.data, options)
        named_changes = {row["resource_name"]: row for row in result["changes"]}
        self.assertTrue(named_changes["银边"]["route_id"].endswith("@Building_Production_MasterShipwright"))
        self.assertTrue(named_changes["望远镜"]["route_id"].endswith("@Building_Production_Carpenter"))
        self.assertFalse(result["supply_choices"])
        self.assertTrue(all(route.get("repeatable") is not True for route in self.data["supply_routes"]))

    def test_every_playable_ship_still_calculates_with_automatic_local_routes(self):
        options = {"unlocked_buildings": [b["id"] for b in self.data["buildings"]]}
        options.update(apply_production_preferences(self.data, options))
        ships = [ship for ship in self.data["ships"] if ship.get("playable")]
        self.assertTrue(ships)
        for ship in ships:
            with self.subTest(ship=ship["id"]):
                result = calculate_fleet(self.data, {ship["id"]: 1}, options)
                self.assertEqual(result["status"], "ok", result.get("warnings"))


if __name__ == "__main__":
    unittest.main()
