"""One-time vessel material totals and one-full-building production capacity."""
from collections import defaultdict
import copy
import json
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from calculator import calculate_fleet


def amounts(rows, field="amount"):
    return {row["resource_id"]: row[field] for row in rows}


def fixture():
    return {
        "ships": [{"id": "ship", "name": "ship", "crew": {}, "construction": {"A": 100}}],
        "pirates": [{"id": "crew", "tier": 1, "category": "crew", "needs": [
                        {"resource_id": "A", "curve": {"per_person": 3}}]},
                    {"id": "worker", "tier": 1, "category": "worker", "needs": [
                        {"resource_id": "food", "curve": {"per_person": .1}}]}],
        "resources": [{"id": key, "name": key} for key in ("A", "ore", "food", "brick", "coin")],
        "recipes": [
            {"id": "make-A", "building_id": "factory", "inputs": {"ore": 4}, "outputs": {"A": 10},
             "cycle_seconds": 60, "workers": {"worker": 1}, "construction_cost": {"brick": 7}, "is_default": True},
            {"id": "make-ore", "building_id": "mine", "inputs": {}, "outputs": {"ore": 2},
             "cycle_seconds": 60, "workers": {}, "construction_cost": {"brick": 2}},
            {"id": "make-food", "building_id": "farm", "inputs": {}, "outputs": {"food": 5},
             "cycle_seconds": 60, "workers": {}, "construction_cost": {"brick": 3}},
        ],
        "technologies": [], "settings": {},
    }


class ShipConstructionTests(unittest.TestCase):
    def check_balance(self, result):
        self.assertEqual(result["status"], "ok", result["warnings"])
        balance = defaultdict(float, amounts(result["base_resources"], "per_minute"))
        for building in result["buildings"]:
            for key, value in building["outputs"].items():
                balance[key] += value
            for key, value in building["inputs"].items():
                balance[key] -= value
        for row in result["production_demands"] + result["surplus"]:
            balance[row["resource_id"]] -= row["per_minute"]
        self.assertTrue(all(abs(value) < 1e-5 for value in balance.values()), dict(balance))

    def test_uncrewed_ship_adds_one_full_final_building_and_its_upstream_and_workers(self):
        result = calculate_fleet(fixture(), {"ship": 1})
        self.check_balance(result)
        self.assertEqual(amounts(result["ship_construction_costs"]), {"A": 100})
        self.assertEqual(amounts(result["demands"], "per_minute"), {"food": .1})
        self.assertEqual(amounts(result["production_demands"], "per_minute"), {"A": 10, "food": .1})
        buildings = {row["recipe_id"]: row for row in result["buildings"]}
        self.assertEqual(buildings["make-A"]["count"], 1)
        self.assertAlmostEqual(buildings["make-A"]["theoretical"], 1)
        self.assertEqual(buildings["make-ore"]["count"], 2)
        self.assertEqual(result["total_workers"], 1)
        self.assertEqual(amounts(result["construction_costs"]), {"brick": 14})
        self.assertNotIn("per_minute", result["ship_construction_costs"][0])
        chain = next(row for row in result["production_chains"] if row["resource_id"] == "A")
        self.assertEqual(chain["ship_construction_amount"], 100)
        self.assertEqual(chain["consumption_per_minute"], 0)
        self.assertEqual(chain["ship_production_floor_per_minute"], 10)

    def test_more_ships_multiply_one_time_cost_not_minimum_capacity(self):
        one = calculate_fleet(fixture(), {"ship": 1})
        many = calculate_fleet(fixture(), {"ship": 7})
        self.check_balance(many)
        self.assertEqual(amounts(many["ship_construction_costs"]), {"A": 700})
        self.assertEqual(many["buildings"], one["buildings"])
        self.assertEqual(amounts(many["ships"][0]["per_ship_construction_costs"]), {"A": 100})
        self.assertEqual(amounts(many["ships"][0]["construction_costs"]), {"A": 700})

    def test_crew_consumption_and_ship_capacity_use_maximum_not_sum(self):
        data = fixture()
        data["ships"][0]["crew"] = {"crew": 1}
        small = calculate_fleet(data, {"ship": 1})
        self.check_balance(small)
        self.assertEqual(amounts(small["demands"], "per_minute")["A"], 3)
        self.assertEqual(amounts(small["production_demands"], "per_minute")["A"], 10)
        large = calculate_fleet(data, {"ship": 10})
        self.check_balance(large)
        self.assertEqual(amounts(large["production_demands"], "per_minute")["A"], 30)
        self.assertEqual(len([row for row in large["production_chains"] if row["resource_id"] == "A"]), 1)

    def test_toggle_off_preserves_costs_and_removes_only_material_capacity(self):
        result = calculate_fleet(fixture(), {"ship": 3}, {"include_ship_production": False})
        self.check_balance(result)
        self.assertEqual(amounts(result["ship_construction_costs"]), {"A": 300})
        self.assertEqual(result["buildings"], [])
        self.assertEqual(result["total_workers"], 0)
        self.assertEqual(result["ship_material_targets"][0]["minimum_buildings"], 0)

    def test_production_boosters_and_efficiency_do_not_change_ship_construction_cost(self):
        data = fixture()
        data["technologies"] = [{"id": "speed", "name": "speed", "max_level": 1,
            "levels": [{"level": 1, "effects": [{"kind": "speed_multiplier", "value": 2, "target_ids": ["factory"]}]}]}]
        result = calculate_fleet(data, {"ship": 2}, {"tech_levels": {"speed": 1}, "efficiency": 1.5})
        self.check_balance(result)
        self.assertEqual(amounts(result["ship_construction_costs"]), {"A": 200})
        self.assertEqual(result["ship_material_targets"][0]["production_floor_per_minute"], 30)
        buildings = {row["recipe_id"]: row for row in result["buildings"]}
        self.assertEqual(buildings["make-A"]["count"], 1)
        self.assertEqual(buildings["make-ore"]["count"], 4)

    def test_selected_alternative_defines_capacity_and_upstream(self):
        data = fixture()
        data["recipes"].append({"id": "alternative", "building_id": "alt", "inputs": {"ore": 1},
            "outputs": {"A": 4}, "cycle_seconds": 30, "workers": {}, "construction_cost": {}})
        result = calculate_fleet(data, {"ship": 1}, {"recipe_choices": {"A": "alternative"}})
        self.check_balance(result)
        self.assertEqual(result["ship_material_targets"][0]["recipe_id"], "alternative")
        self.assertEqual(amounts(result["production_demands"], "per_minute")["A"], 8)
        self.assertNotIn("make-A", {row["recipe_id"] for row in result["buildings"]})

    def test_external_one_time_gap_does_not_become_continuous_consumption(self):
        data = fixture()
        result = calculate_fleet(data, {"ship": 2}, {"external_resources": ["A"]})
        self.check_balance(result)
        self.assertEqual(amounts(result["ship_construction_gaps"]), {"A": 200})
        self.assertEqual(result["base_resources"], [])
        self.assertEqual(result["production_demands"], [])
        self.assertNotIn("per_minute", result["ship_construction_gaps"][0])
        data["ships"][0]["crew"] = {"crew": 1}
        result = calculate_fleet(data, {"ship": 2}, {"external_resources": ["A"]})
        self.assertEqual(amounts(result["base_resources"], "per_minute"), {"A": 6})
        self.assertEqual(amounts(result["ship_construction_gaps"]), {"A": 200})

    def test_manual_supply_is_one_time_gap_without_fake_operation_rate(self):
        data = fixture()
        data["supply_routes"] = [{"id": "buy-A", "outputs": {"A": 20}, "inputs": {"coin": 10},
                                  "repeatable": True, "selectable": True, "cooldown_seconds": 60}]
        result = calculate_fleet(data, {"ship": 1}, {"supply_choices": {"A": "buy-A"}})
        self.check_balance(result)
        self.assertEqual(result["ship_construction_gaps"][0]["source_kind"], "manual_supply")
        self.assertEqual(result["supply_routes"], [])
        self.assertEqual(result["base_resources"], [])

    def test_missing_or_unusable_recipe_keeps_one_time_gap(self):
        for options in ({"recipe_choices": {"A": "missing"}}, {}):
            data = fixture()
            if not options:
                data["recipes"] = []
            result = calculate_fleet(data, {"ship": 1}, options)
            self.check_balance(result)
            self.assertEqual(result["ship_construction_gaps"][0]["source_kind"], "unavailable")
            self.assertEqual(result["production_demands"], [])

    def test_shared_recipe_each_material_chain_still_has_one_full_building(self):
        data = fixture()
        data["ships"][0]["construction"] = {"A": 100, "ore": 50}
        data["recipes"] = [{"id": "joint", "inputs": {}, "outputs": {"A": 10, "ore": 4},
            "cycle_seconds": 60, "workers": {}, "construction_cost": {}}]
        result = calculate_fleet(data, {"ship": 1})
        self.check_balance(result)
        self.assertEqual(result["buildings"][0]["count"], 2)
        self.assertTrue(all(chain["buildings"][0]["theoretical"] == 1 for chain in result["production_chains"]))

    def test_unknown_cost_is_explicitly_incomplete_metadata_not_free(self):
        data = fixture()
        del data["ships"][0]["construction"]
        data["ships"][0]["crew"] = {"crew": 1}
        result = calculate_fleet(data, {"ship": 1})
        self.check_balance(result)
        self.assertFalse(result["ship_construction_complete"])
        self.assertTrue(any("尚未提取" in message for message in result["warnings"]))
        self.assertGreater(len(result["buildings"]), 0)

    def test_invalid_present_cost_is_incomplete(self):
        for value in ({"A": -1}, {"A": float("nan")}, {"A": float("inf")}, {"A": False},
                      {"A": None}, {None: 3}, "100"):
            data = fixture()
            data["ships"][0]["construction"] = value
            with self.subTest(value=value):
                result = calculate_fleet(data, {"ship": 1})
                self.assertEqual(result["status"], "incomplete")
                self.assertFalse(result["ship_construction_complete"])

    def test_unknown_crew_does_not_discard_known_construction_or_capacity(self):
        data = fixture()
        del data["ships"][0]["crew"]
        result = calculate_fleet(data, {"ship": 1})
        self.assertEqual(result["status"], "incomplete")
        self.assertEqual(amounts(result["ship_construction_costs"]), {"A": 100})
        self.assertTrue(result["buildings"])

    def test_empty_fleet_zero_count_and_invalid_toggle(self):
        for fleet in ({}, {"ship": 0}):
            result = calculate_fleet(fixture(), fleet)
            self.assertEqual(result["ship_construction_costs"], [])
            self.assertEqual(result["ship_material_targets"], [])
            self.assertEqual(result["production_demands"], [])
        self.assertEqual(calculate_fleet(fixture(), {"ship": 1}, {"include_ship_production": "false"})["status"], "incomplete")


class RealShipConstructionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = json.loads((ROOT / "data/dataset.json").read_text(encoding="utf-8"))
        cls.ships = [ship for ship in cls.data["ships"] if ship.get("playable")]
        cls.loki = next(ship for ship in cls.ships if ship["name_en"] == "Loki")

    def test_loki_one_and_multiple_ship_exact_six_materials(self):
        expected_by_name = {"木板": 175, "绳索": 175, "船帆": 150, "零件": 150, "钢炼": 75, "铜灯": 75}
        for count in (1, 3):
            result = calculate_fleet(self.data, {self.loki["id"]: count})
            self.assertEqual(result["status"], "ok", result["warnings"])
            self.assertEqual({row["resource_name"]: row["amount"] for row in result["ship_construction_costs"]},
                             {key: value * count for key, value in expected_by_name.items()})
            self.assertEqual(len(result["ship_material_targets"]), 6)
            for target in result["ship_material_targets"]:
                chain = next(row for row in result["production_chains"] if row["resource_id"] == target["resource_id"])
                building = next(row for row in chain["buildings"] if row["recipe_id"] == target["recipe_id"])
                self.assertGreaterEqual(building["theoretical"], 1 - 1e-8)

    def test_every_playable_ship_matches_source_costs_at_base_and_max_technology(self):
        self.assertEqual(len(self.ships), 30)
        maximum = {row["id"]: row["max_level"] for row in self.data["technologies"]}
        for ship in self.ships:
            for levels in ({}, maximum):
                with self.subTest(ship=ship["name"], maximum=bool(levels)):
                    result = calculate_fleet(self.data, {ship["id"]: 2}, {"tech_levels": levels})
                    self.assertEqual(result["status"], "ok", result["warnings"])
                    self.assertTrue(result["ship_construction_complete"])
                    self.assertEqual(amounts(result["ship_construction_costs"]), {key: value * 2 for key, value in ship["construction"].items() if value})
                    self.assertEqual(amounts(result["ships"][0]["per_ship_construction_costs"]), ship["construction"])

    def test_whole_fleet_cost_is_sum_of_all_ships_and_can_disable_capacity(self):
        fleet = {ship["id"]: 1 for ship in self.ships}
        expected = defaultdict(float)
        for ship in self.ships:
            for key, amount in ship["construction"].items():
                expected[key] += amount
        for enabled in (True, False):
            result = calculate_fleet(self.data, fleet, {"include_ship_production": enabled})
            self.assertEqual(result["status"], "ok", result["warnings"])
            self.assertEqual(amounts(result["ship_construction_costs"]), dict(expected))
            self.assertEqual(len(result["ship_material_targets"]), 11)


if __name__ == "__main__":
    unittest.main()
