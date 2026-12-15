"""Independent accounting checks for per-final-product integer chains.

Small numeric examples are synthetic and do not describe game balance.
"""
from collections import defaultdict
import copy
import json
import math
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from calculator import calculate_fleet, evaluate_curve


def amounts(rows, value="per_minute", key="resource_id"):
    return {row[key]: row[value] for row in rows}


def fixture():
    return {
        "ships": [{"id": "ship", "crew": {"crew": 1}}],
        "pirates": [
            {"id": "crew", "category": "crew", "tier": 1, "needs": [
                {"resource_id": "A", "curve": {"per_person": 4}},
                {"resource_id": "B", "curve": {"per_person": 4}}]},
            {"id": "worker", "category": "worker", "tier": 1, "needs": []}],
        "resources": [{"id": k, "name": k} for k in ("A", "B", "M", "ore", "wood", "food")],
        "recipes": [
            {"id": "make-A", "inputs": {"M": 10}, "outputs": {"A": 10},
             "cycle_seconds": 60, "workers": {"worker": 1}, "construction_cost": {"wood": 3}},
            {"id": "make-B", "inputs": {"M": 10}, "outputs": {"B": 10},
             "cycle_seconds": 60, "workers": {"worker": 1}, "construction_cost": {"wood": 5}},
            {"id": "make-M", "inputs": {"ore": 2}, "outputs": {"M": 10},
             "cycle_seconds": 60, "workers": {"worker": 1}, "construction_cost": {"wood": 7}},
        ],
        "settings": {}, "technologies": [],
    }


class ChainAssertions(unittest.TestCase):
    def assert_chain_ledger(self, result):
        self.assertEqual(result["status"], "ok", result["warnings"])
        self.assertEqual(result["calculation_method"], "per_resource_chain_ceiling")
        chains = result["production_chains"]
        self.assertEqual(len(chains), len({c["resource_id"] for c in chains}))
        self.assertEqual(amounts(chains), amounts(result["production_demands"]))
        expected = {}
        worker_totals = defaultdict(float)
        resource_totals = {k: defaultdict(float) for k in (
            "base_resources", "construction_costs", "surplus")}
        for chain in chains:
            balance = defaultdict(float, amounts(chain["base_resources"]))
            balance[chain["resource_id"]] -= chain["per_minute"]
            for row in chain["surplus"]:
                balance[row["resource_id"]] -= row["per_minute"]
            local_workers = defaultdict(float)
            for building in chain["buildings"]:
                self.assertEqual(building["count"], math.ceil(building["theoretical"] - 1e-9))
                total = expected.setdefault(building["recipe_id"], {
                    "count": 0, "theoretical": 0, "workers_total": 0,
                    "output_per_minute": 0, "inputs": defaultdict(float), "outputs": defaultdict(float)})
                for key in ("count", "theoretical", "workers_total", "output_per_minute"):
                    total[key] += building[key]
                for key, direction in (("inputs", -1), ("outputs", 1)):
                    for rid, value in building[key].items():
                        total[key][rid] += value
                        balance[rid] += value * direction
                for pid, workers in building["workers"].items():
                    local_workers[pid] += workers * building["count"]
            self.assertTrue(all(abs(v) < 1e-5 for v in balance.values()), dict(balance))
            self.assertEqual(dict(local_workers), amounts(chain["workers"], "count", "pirate_id"))
            self.assertEqual(chain["total_workers"], sum(local_workers.values()))
            for pid, value in local_workers.items():
                worker_totals[pid] += value
            for key in resource_totals:
                for row in chain[key]:
                    resource_totals[key][row["resource_id"]] += row["per_minute"]
        self.assertEqual(set(expected), {b["recipe_id"] for b in result["buildings"]})
        for building in result["buildings"]:
            total = expected[building["recipe_id"]]
            for key in ("count", "theoretical", "workers_total", "output_per_minute"):
                self.assertAlmostEqual(building[key], total[key], places=6)
            for key in ("inputs", "outputs"):
                self.assertEqual(set(building[key]), set(total[key]))
                for rid, value in total[key].items():
                    self.assertAlmostEqual(building[key][rid], value, places=6)
            self.assertAlmostEqual(building["utilization"], total["theoretical"] / total["count"])
        self.assertEqual(dict(worker_totals), amounts(result["workers"], "count", "pirate_id"))
        self.assertEqual(result["total_workers"], sum(worker_totals.values()))
        for key, total in resource_totals.items():
            actual = amounts(result[key])
            self.assertEqual(set(actual), set(total))
            for rid, value in total.items():
                self.assertAlmostEqual(actual[rid], value, places=6)


class PerChainCalculationTests(ChainAssertions):
    def test_shared_intermediate_rounds_per_root_before_summing(self):
        result = calculate_fleet(fixture(), {"ship": 1})
        self.assert_chain_ledger(result)
        buildings = {b["recipe_id"]: b for b in result["buildings"]}
        intermediate = buildings["make-M"]
        self.assertEqual(intermediate["count"], 2)
        self.assertAlmostEqual(intermediate["theoretical"], .8)
        self.assertAlmostEqual(intermediate["utilization"], .4)
        self.assertAlmostEqual(intermediate["inputs"]["ore"], 1.6)
        self.assertEqual(amounts(result["construction_costs"]), {"wood": 22})
        self.assertEqual(result["total_workers"], 4)
        self.assertAlmostEqual(amounts(result["base_resources"])["ore"], 1.6)
        # Chain details cannot alias the aggregated ledger or another chain.
        before = copy.deepcopy(result["buildings"])
        result["production_chains"][0]["buildings"][0]["count"] = 999
        self.assertEqual(result["buildings"], before)

    def test_worker_curve_evaluated_on_total_population_and_feeds_back(self):
        data = fixture()
        curve = {"keys": [{"time": 0, "value": 0}, {"time": 2, "value": 2},
                          {"time": 4, "value": 3}], "post_infinity_extrap": 3}
        data["pirates"][1]["needs"] = [{"resource_id": "food", "curve": curve}]
        data["recipes"].append({"id": "make-food", "inputs": {}, "outputs": {"food": 10},
            "cycle_seconds": 60, "workers": {"worker": 1}, "construction_cost": {"wood": 11}})
        result = calculate_fleet(data, {"ship": 1})
        self.assert_chain_ledger(result)
        self.assertEqual(result["total_workers"], 5)
        self.assertEqual(amounts(result["worker_demands"]), {"food": 3.5})
        self.assertEqual(amounts(result["construction_costs"]), {"wood": 33})
        self.assertGreater(result["iterations"], 1)
        separate = sum(evaluate_curve(curve, c["total_workers"]) for c in result["production_chains"])
        self.assertNotEqual(separate, amounts(result["worker_demands"])["food"])

    def test_same_goods_for_crew_and_workers_form_one_root(self):
        data = fixture()
        data["pirates"][1]["needs"] = [{"resource_id": "A", "curve": {"per_person": .1}}]
        result = calculate_fleet(data, {"ship": 1})
        self.assert_chain_ledger(result)
        self.assertEqual(len(result["production_chains"]), 2)
        self.assertEqual(result["total_workers"], 4)
        self.assertAlmostEqual(amounts(result["production_chains"])["A"], 4.4)

    def test_external_root_retained_without_production_and_external_intermediate(self):
        result = calculate_fleet(fixture(), {"ship": 1}, {"external_resources": ["B", "M"]})
        self.assert_chain_ledger(result)
        self.assertEqual({b["recipe_id"] for b in result["buildings"]}, {"make-A"})
        roots = {c["resource_id"]: c for c in result["production_chains"]}
        self.assertEqual(roots["B"]["buildings"], [])
        self.assertEqual(amounts(roots["B"]["base_resources"]), {"B": 4})
        self.assertEqual(amounts(roots["A"]["base_resources"]), {"M": 4})

    def test_coproducts_and_shared_branches_remain_shared_inside_one_chain(self):
        data = fixture()
        data["pirates"][0]["needs"] = [{"resource_id": "food", "curve": {"per_person": 4}}]
        data["recipes"] = [
            {"id": "meal", "inputs": {"A": 1, "B": 1}, "outputs": {"food": 1},
             "cycle_seconds": 60, "workers": {}, "construction_cost": {}},
            {"id": "joint", "inputs": {"ore": 2}, "outputs": {"A": 10, "B": 10},
             "cycle_seconds": 60, "workers": {}, "construction_cost": {}}]
        result = calculate_fleet(data, {"ship": 1})
        self.assert_chain_ledger(result)
        joint = next(b for b in result["buildings"] if b["recipe_id"] == "joint")
        self.assertAlmostEqual(joint["theoretical"], .4)
        self.assertEqual(joint["count"], 1)
        self.assertAlmostEqual(amounts(result["base_resources"])["ore"], .8)
        # Replace joint recipe with two branches sharing one input source.
        data["recipes"] = [data["recipes"][0], *fixture()["recipes"]]
        result = calculate_fleet(data, {"ship": 1})
        self.assert_chain_ledger(result)
        intermediate = next(b for b in result["buildings"] if b["recipe_id"] == "make-M")
        self.assertAlmostEqual(intermediate["theoretical"], .8)
        self.assertEqual(intermediate["count"], 1)

    def test_coproduct_surplus_is_not_shared_across_roots(self):
        data = fixture()
        data["recipes"] = [{"id": "joint", "inputs": {"ore": 2},
            "outputs": {"A": 10, "B": 10}, "cycle_seconds": 60,
            "workers": {}, "construction_cost": {}}]
        result = calculate_fleet(data, {"ship": 1})
        self.assert_chain_ledger(result)
        self.assertEqual(result["buildings"][0]["count"], 2)
        self.assertAlmostEqual(result["buildings"][0]["theoretical"], .8)
        self.assertEqual(amounts(result["surplus"]), {"A": 4, "B": 4})
        self.assertAlmostEqual(amounts(result["base_resources"])["ore"], 1.6)

    def test_feasible_cycle_balanced_and_rounded_for_each_root(self):
        data = fixture()
        data["pirates"][0]["needs"] = [
            {"resource_id": k, "curve": {"per_person": 1}} for k in ("A", "B")]
        data["recipes"] = [
            {"id": "cycle-A", "inputs": {"B": 1}, "outputs": {"A": 2},
             "cycle_seconds": 60, "workers": {}, "construction_cost": {}},
            {"id": "cycle-B", "inputs": {"A": 1}, "outputs": {"B": 2},
             "cycle_seconds": 60, "workers": {}, "construction_cost": {}}]
        result = calculate_fleet(data, {"ship": 1})
        self.assert_chain_ledger(result)
        self.assertTrue(all(b["count"] == 2 for b in result["buildings"]))
        self.assertTrue(all(abs(b["theoretical"] - 1) < 1e-6 for b in result["buildings"]))
        data["recipes"][0]["outputs"]["A"] = 1
        data["recipes"][1]["outputs"]["B"] = 1
        self.assertEqual(calculate_fleet(data, {"ship": 1})["status"], "incomplete")

    def test_empty_fleet_keeps_empty_chain_schema(self):
        result = calculate_fleet(fixture(), {})
        self.assert_chain_ledger(result)
        self.assertEqual(result["production_chains"], [])


class RealChainCalculationTests(ChainAssertions):
    @classmethod
    def setUpClass(cls):
        cls.data = json.loads((ROOT / "data/dataset.json").read_text(encoding="utf-8"))
        cls.playable = [s for s in cls.data["ships"] if s.get("playable")]
        cls.maximum = {t["id"]: t["max_level"] for t in cls.data["technologies"]}

    def test_every_player_ship_without_and_with_maximum_technology(self):
        self.assertGreater(len(self.playable), 0)
        for ship in self.playable:
            for levels in ({}, self.maximum):
                with self.subTest(ship=ship["id"], maximum=bool(levels)):
                    self.assert_chain_ledger(calculate_fleet(
                        self.data, {ship["id"]: 1}, {"tech_levels": levels}))

    def test_full_fleet_base_maximum_and_external_supply(self):
        fleet = {s["id"]: 1 for s in self.playable}
        stew = "/Game/Economy/Resources/DataAssets/DA_Resource_Crew_Stew"
        for options in ({}, {"tech_levels": self.maximum}, {"external_resources": [stew]}):
            with self.subTest(options=options):
                self.assert_chain_ledger(calculate_fleet(self.data, fleet, options))


if __name__ == "__main__":
    unittest.main()
