"""Synthetic accounting tests; fixtures are not claimed as game balance data."""
import copy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from calculator import calculate_fleet, evaluate_curve, CalculationError


def fixture():
    return {
        "ships": [{"id": "ship", "name": "测试船", "crew": {"sailor": 10}}],
        "pirates": [
            {"id": "junior", "name": "低阶", "category": "sailor", "tier": 1, "needs": []},
            {"id": "senior", "name": "高阶", "category": "sailor", "tier": 3,
             "needs": [{"resource_id": "food", "curve": {"per_person": 1}}]},
            {"id": "worker", "name": "工人", "category": "worker", "tier": 1,
             "needs": [{"resource_id": "food", "curve": {"per_person": 1}}]},
        ],
        "resources": [{"id": "food", "name": "食物"}, {"id": "grain", "name": "谷物"},
                      {"id": "wood", "name": "木材"}],
        "recipes": [
            {"id": "bakery", "name": "面包房", "inputs": {"grain": 10}, "outputs": {"food": 20},
             "cycle_seconds": 60, "workers": {"worker": 2}, "construction_cost": {"wood": 5}},
            {"id": "farm", "name": "农场", "inputs": {}, "outputs": {"grain": 10},
             "cycle_seconds": 60, "workers": {"worker": 1}, "construction_cost": {"wood": 3}},
        ],
        "technologies": [],
        "settings": {},
    }


def quantities(rows):
    return {x["resource_id"]: x["per_minute"] for x in rows}


class CurveTests(unittest.TestCase):
    def test_native_linear_curve_and_extrapolation(self):
        curve = {"Keys": [{"Time": 0, "Value": 0}, {"Time": 30, "Value": 30}],
                 "PostInfinityExtrap": 3}
        self.assertEqual(evaluate_curve(curve, 150), 150)

    def test_nonlinear_and_constant_interpolation(self):
        curve = {"keys": [{"time": 0, "value": 0}, {"time": 10, "value": 10, "interp_mode": 1},
                          {"time": 20, "value": 15}], "post_infinity_extrap": 3}
        self.assertEqual(evaluate_curve(curve, 12), 10)
        self.assertEqual(evaluate_curve(curve, 30), 20)

    def test_cubic_and_weighted(self):
        curve = {"keys": [{"time": 0, "value": 0, "interp_mode": 2, "leave_tangent": 0},
                          {"time": 10, "value": 10, "arrive_tangent": 0}]}
        self.assertAlmostEqual(evaluate_curve(curve, 5), 5)
        curve["keys"][0].update(tangent_weight_mode=2, leave_tangent_weight=2)
        curve["keys"][1].update(tangent_weight_mode=1, arrive_tangent_weight=2)
        self.assertAlmostEqual(evaluate_curve(curve, 5), 5)

    def test_empty_curve_rejected(self):
        with self.assertRaises(CalculationError):
            evaluate_curve({"keys": []}, 100)
        self.assertEqual(evaluate_curve(None, 0), 0)


class FleetTests(unittest.TestCase):
    def test_highest_crew_worker_closure_and_actual_load(self):
        result = calculate_fleet(fixture(), {"ship": 1})
        self.assertEqual(result["status"], "ok", result["warnings"])
        self.assertEqual(result["crew_by_type"], {"senior": 10})
        self.assertEqual(result["total_workers"], 3)
        self.assertEqual(quantities(result["crew_demands"]), {"food": 10})
        self.assertEqual(quantities(result["worker_demands"]), {"food": 3})
        buildings = {b["recipe_id"]: b for b in result["buildings"]}
        self.assertAlmostEqual(buildings["bakery"]["theoretical"], .65)
        self.assertAlmostEqual(buildings["farm"]["theoretical"], .65)
        self.assertEqual(buildings["bakery"]["count"], 1)
        self.assertAlmostEqual(buildings["bakery"]["inputs"]["grain"], 6.5)
        self.assertEqual(result["base_resources"], [])
        self.assertEqual(quantities(result["construction_costs"]), {"wood": 8})

    def test_integer_workers_are_not_fractional(self):
        data = fixture()
        data["ships"][0]["crew"]["sailor"] = 39
        result = calculate_fleet(data, {"ship": 1})
        self.assertEqual(result["status"], "ok", result["warnings"])
        self.assertEqual(result["total_workers"], 9)
        self.assertEqual(quantities(result["demands"]), {"food": 48})
        self.assertTrue(all(b["count"] == 3 for b in result["buildings"]))
        self.assertTrue(all(abs(b["theoretical"]-2.4) < 1e-7 for b in result["buildings"]))

    def test_nonadditive_fleet_consumption(self):
        data = fixture()
        data["pirates"][1]["needs"][0]["curve"] = {
            "keys": [{"time": 0, "value": 0}, {"time": 10, "value": 10},
                     {"time": 20, "value": 15}], "post_infinity_extrap": 3}
        data["pirates"][2]["needs"] = []
        result = calculate_fleet(data, {"ship": 2})
        self.assertEqual(result["status"], "ok", result["warnings"])
        self.assertEqual(quantities(result["crew_demands"]), {"food": 15})
        self.assertEqual(quantities(result["ships"][0]["per_ship_demands"]), {"food": 10})

    def test_native_per_type_caps_do_not_sum_past_total_capacity(self):
        data = fixture()
        data["ships"][0].update(total_crew_capacity=20, crew={"junior": 10, "senior": 20})
        result = calculate_fleet(data, {"ship": 1})
        self.assertEqual(result["status"], "ok", result["warnings"])
        self.assertEqual(result["total_crew"], 20)
        self.assertEqual(result["crew_by_type"], {"senior": 20})
        data["ships"][0].update(crew={"junior": 10, "senior": 15})
        result = calculate_fleet(data, {"ship": 1})
        self.assertEqual(result["crew_by_type"], {"senior": 15, "junior": 5})

    def test_missing_enemy_ship_capacity_is_not_zero(self):
        data = fixture()
        data["ships"][0].update(playable=False, total_crew_capacity=None, crew={})
        self.assertEqual(calculate_fleet(data, {"ship": 1})["status"], "incomplete")

    def test_coproducts_do_not_cross_final_product_chains(self):
        data = fixture()
        data["pirates"][1]["needs"].append({"resource_id": "grain", "curve": {"per_person": .5}})
        data["pirates"][2]["needs"] = []
        data["recipes"] = [{"id": "joint", "name": "联合工厂", "inputs": {"wood": 2},
                            "outputs": {"food": 10, "grain": 5}, "workers": {},
                            "cycle_seconds": 60, "construction_cost": {}}]
        result = calculate_fleet(data, {"ship": 1})
        self.assertEqual(result["status"], "ok", result["warnings"])
        self.assertEqual(len(result["buildings"]), 1)
        self.assertAlmostEqual(result["buildings"][0]["theoretical"], 2)
        self.assertEqual(result["buildings"][0]["count"], 2)
        self.assertEqual(quantities(result["base_resources"]), {"wood": 4})
        self.assertEqual(quantities(result["surplus"]), {"food": 10, "grain": 5})
        self.assertEqual(len(result["production_chains"]), 2)

    def test_technology_changes_buildings_and_upstream_inputs(self):
        data = fixture()
        data["pirates"][2]["needs"] = []
        data["technologies"] = [{"id": "tech", "name": "试验科技", "max_level": 2,
                                 "levels": [{"level": 1, "effects": [
                                     {"kind": "speed_add", "target_id": "bakery", "value": .5}]},
                                     {"level": 2, "effects": [
                                         {"kind": "speed_add", "target_id": "bakery", "value": .5},
                                         {"kind": "input_multiplier", "target_id": "bakery", "value": .5}]}]}]
        result = calculate_fleet(data, {"ship": 4}, {"tech_levels": {"tech": 2}})
        self.assertEqual(result["status"], "ok", result["warnings"])
        b = {x["recipe_id"]: x for x in result["buildings"]}
        self.assertAlmostEqual(b["bakery"]["theoretical"], 1)
        self.assertAlmostEqual(b["farm"]["theoretical"], 1)
        self.assertEqual(b["bakery"]["inputs"], {"grain": 10})

    def test_unknown_tech_does_not_silently_apply(self):
        data = fixture()
        data["technologies"] = [{"id": "tech", "max_level": 1, "levels": [
            {"level": 1, "effects": [{"kind": "unknown_native_enum", "value": 5}]}]}]
        result = calculate_fleet(data, {"ship": 1}, {"tech_levels": {"tech": 1}})
        self.assertEqual(result["status"], "incomplete")
        self.assertTrue(result["warnings"])

    def test_replacement_technology_level_adds_only_selected_level(self):
        data = fixture()
        data["pirates"][2]["needs"] = []
        data["technologies"] = [{"id": "tech", "name": "测试产出科技", "max_level": 3,
                                 "level_mode": "replace", "levels": [
                                     {"level": level, "effects": [
                                         {"kind": "output_add", "target_ids": ["bakery"],
                                          "value": 10*level}]} for level in (1, 2, 3)]}]
        result = calculate_fleet(data, {"ship": 5}, {"tech_levels": {"tech": 3}})
        self.assertEqual(result["status"], "ok", result["warnings"])
        b = {x["recipe_id"]: x for x in result["buildings"]}
        self.assertAlmostEqual(b["bakery"]["theoretical"], 1)
        self.assertAlmostEqual(b["farm"]["theoretical"], 1)

    def test_unknown_needs_and_workers_do_not_become_zero(self):
        data = fixture()
        data["pirates"][1]["needs"] = None
        self.assertEqual(calculate_fleet(data, {"ship": 1})["status"], "incomplete")
        data = fixture()
        data["recipes"][0]["workers"] = None
        self.assertEqual(calculate_fleet(data, {"ship": 1})["status"], "incomplete")

    def test_extracted_active_routes_and_building_costs(self):
        data = fixture()
        data["pirates"][2]["needs"] = []
        data["buildings"] = [{"id": "bake-building", "construction": {"wood": 7}}]
        bakery = data["recipes"][0]
        bakery.pop("construction_cost")
        bakery.update(building_id="bake-building", default=True)
        unusable = dict(bakery, id="a-deleted-route", active=False, outputs={"food": 999})
        alternative = dict(bakery, id="a-alternative-route", default=False,
                           outputs={"food": 40})
        data["recipes"].extend([unusable, alternative])
        result = calculate_fleet(data, {"ship": 1})
        self.assertEqual(result["status"], "ok", result["warnings"])
        self.assertEqual({b["recipe_id"] for b in result["buildings"]}, {"bakery", "farm"})
        self.assertEqual(quantities(result["construction_costs"]), {"wood": 10})

    def test_unresolved_service_is_not_assumed_buyable(self):
        data = fixture()
        data["resources"][0]["is_service"] = True
        data["recipes"] = []
        result = calculate_fleet(data, {"ship": 1})
        self.assertEqual(result["status"], "incomplete")
        self.assertEqual(quantities(result["base_resources"]), {"food": 10})
        supplied = calculate_fleet(data, {"ship": 1}, {"external_resources": ["food"]})
        self.assertEqual(supplied["status"], "ok", supplied["warnings"])

    def test_impossible_recipe_cycle_rejected_and_external_source_resolves(self):
        data = fixture()
        data["pirates"][2]["needs"] = []
        data["recipes"][0]["inputs"] = {"grain": 20}
        data["recipes"][1]["inputs"] = {"food": 10}
        bad = calculate_fleet(data, {"ship": 1})
        self.assertEqual(bad["status"], "incomplete")
        good = calculate_fleet(data, {"ship": 1}, {"external_resources": ["grain"]})
        self.assertEqual(good["status"], "ok", good["warnings"])
        self.assertEqual(quantities(good["base_resources"]), {"grain": 10})

    def test_nonfinite_negative_and_fractional_inputs(self):
        for count in [-1, float("nan"), float("inf"), .5]:
            self.assertEqual(calculate_fleet(fixture(), {"ship": count})["status"], "incomplete")
        for efficiency in [0, -1, float("nan")]:
            self.assertEqual(calculate_fleet(fixture(), {"ship": 1},
                                           {"efficiency": efficiency})["status"], "incomplete")

    def test_empty_fleet_and_dataset_immutable(self):
        data = fixture()
        before = copy.deepcopy(data)
        self.assertEqual(calculate_fleet(data, {})["total_crew"], 0)
        calculate_fleet(data, {"ship": 2}, {"efficiency": .5})
        self.assertEqual(data, before)


if __name__ == "__main__":
    unittest.main()
