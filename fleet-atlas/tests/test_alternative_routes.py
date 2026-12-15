"""Real extracted alternative routes, including fleet workforce feedback.

The direct-demand tests cover goods which a fleet does not consume, such as
building materials. Demand sizes are test inputs, not claimed game constants.
Only existing enabled recipes and their extracted values are used.
"""
from collections import defaultdict
import json
import math
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from calculator import (
    CalculationError, _production, _technology_recipes, calculate_fleet,
)

STEW = "/Game/Economy/Resources/DataAssets/DA_Resource_Crew_Stew"


class AlternativeRouteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = json.loads((ROOT / "data/dataset.json").read_text(encoding="utf-8"))
        cls.resources = {r["id"]: r for r in cls.data["resources"]}
        cls.base_recipes = _technology_recipes(cls.data, {}, [])
        cls.maximum = {t["id"]: t["max_level"] for t in cls.data["technologies"]}
        cls.max_recipes = _technology_recipes(
            cls.data, {"tech_levels": cls.maximum}, [])
        candidates = defaultdict(list)
        for rid, recipe in cls.base_recipes.items():
            if recipe.get("enabled", True):
                for product, amount in (recipe.get("outputs") or {}).items():
                    if amount > 0:
                        candidates[product].append(rid)
        cls.routes = {
            product: sorted(ids, key=lambda r: (
                not cls.base_recipes[r].get("is_default", False), r))
            for product, ids in candidates.items()
        }
        cls.alternatives = {p: ids for p, ids in cls.routes.items() if len(ids) > 1}
        cls.fleet = {s["id"]: 1 for s in cls.data["ships"] if s.get("playable")}
        cls.fleet_results = {}

    def direct_plan(self, product, selected=None, *, boosted=False, external=False):
        options = {"recipe_choices": {product: selected} if selected else {}}
        if external:
            options["external_resources"] = [product]
        recipes = self.max_recipes if boosted else self.base_recipes
        return _production({product: 120}, recipes, self.resources, options)

    def check_balance(self, demand, buildings, base, surplus, *, aggregated=False):
        net = defaultdict(float)
        for product, amount in base.items():
            net[product] += amount
        for building in buildings:
            if aggregated:
                self.assertGreaterEqual(building["count"], math.ceil(building["theoretical"] - 1e-9))
            else:
                self.assertEqual(building["count"], math.ceil(building["theoretical"] - 1e-9))
            self.assertGreater(building["utilization"], 0)
            self.assertLessEqual(building["utilization"], 1 + 1e-7)
            for product, amount in building["outputs"].items():
                net[product] += amount
            for product, amount in building["inputs"].items():
                net[product] -= amount
        for product, amount in demand.items():
            net[product] -= amount
        for product, amount in surplus.items():
            net[product] -= amount
        self.assertTrue(all(abs(value) < 1e-5 for value in net.values()), dict(net))

    def check_selected(self, buildings, product, selected, recipes):
        producers = [b for b in buildings if b["outputs"].get(product, 0) > 1e-8]
        self.assertEqual([b["recipe_id"] for b in producers], [selected])
        row = producers[0]
        recipe = recipes[selected]
        # A route's material ratio must survive technology, solver and display.
        conversion = row["outputs"][product] / recipe["outputs"][product]
        self.assertEqual(set(row["inputs"]), set(recipe["inputs"]))
        for ingredient, amount in recipe["inputs"].items():
            self.assertAlmostEqual(row["inputs"][ingredient], amount * conversion, places=6)
        return row

    def expected_direct_expansion(self, product, amount, selected, recipes):
        """Independent recursive ledger for this snapshot's one-output DAGs."""
        activity, external = defaultdict(float), defaultdict(float)

        def expand(item, needed, path):
            self.assertNotIn(item, path, "This test's independent reference needs a DAG")
            available = self.routes.get(item, [])
            if not available:
                external[item] += needed
                return
            rid = selected if item == product else available[0]
            recipe = recipes[rid]
            self.assertEqual(len(recipe["outputs"]), 1)
            per_minute = recipe["outputs"][item] * 60 / recipe["cycle_seconds"]
            per_minute *= recipe.get("_speed", 1)
            activity[rid] += needed / per_minute
            for ingredient, quantity in recipe["inputs"].items():
                expand(ingredient, needed * quantity / recipe["outputs"][item],
                       path | {item})

        expand(product, amount, set())
        return activity, external

    def test_every_alternative_route_and_upstream_at_base_and_max_technology(self):
        self.assertGreaterEqual(len(self.alternatives), 7)
        for product, routes in self.alternatives.items():
            for selected in routes:
                for boosted in (False, True):
                    with self.subTest(product=product, recipe=selected, maximum=boosted):
                        recipes = self.max_recipes if boosted else self.base_recipes
                        buildings, workers, base, costs, surplus = self.direct_plan(
                            product, selected, boosted=boosted)
                        self.check_selected(buildings, product, selected, recipes)
                        self.check_balance({product: 120}, buildings, base, surplus)
                        expected, expected_external = self.expected_direct_expansion(
                            product, 120, selected, recipes)
                        actual = {b["recipe_id"]: b["theoretical"] for b in buildings}
                        self.assertEqual(set(actual), set(expected))
                        for rid, activity in expected.items():
                            self.assertAlmostEqual(actual[rid], activity, places=6)
                        self.assertEqual(set(base), set(expected_external))
                        for rid, amount in expected_external.items():
                            self.assertAlmostEqual(base[rid], amount, places=6)
                        expected_workers = defaultdict(float)
                        for building in buildings:
                            for pid, amount in recipes[building["recipe_id"]]["workers"].items():
                                expected_workers[pid] += amount * building["count"]
                        self.assertEqual(dict(expected_workers), workers)

    def test_default_selection_is_explicit_default_then_stable_identifier(self):
        # Several game assets share the default flag; their identifier breaks ties.
        for product, routes in self.alternatives.items():
            with self.subTest(product=product):
                buildings, workers, base, costs, surplus = self.direct_plan(product)
                self.check_selected(buildings, product, routes[0], self.base_recipes)
                self.check_balance({product: 120}, buildings, base, surplus)

    def test_external_supply_takes_precedence_over_route_selection(self):
        for product, routes in self.alternatives.items():
            for selected in (routes[-1], "/test/stale-route-no-longer-present"):
                with self.subTest(product=product, selected=selected):
                    buildings, workers, base, costs, surplus = self.direct_plan(
                        product, selected, external=True)
                    self.assertEqual(buildings, [])
                    self.assertEqual(workers, {})
                    self.assertEqual(costs, {})
                    self.assertEqual(surplus, {})
                    self.assertEqual(base, {product: 120})

    def test_invalid_selected_recipe_does_not_silently_revert_to_default(self):
        with self.assertRaises(CalculationError):
            self.direct_plan(STEW, "/test/stale-route-no-longer-present")

    def test_black_powder_uses_buildable_mill_and_keeps_deleted_asset_readonly(self):
        product = "/Game/Economy/Resources/DataAssets/DA_Resource_Intermediate_BlackPowder"
        deleted = [r for r in self.data["recipes"]
                   if r["building_id"].endswith("/Building_DELETEME") and product in r["outputs"]]
        self.assertTrue(deleted, "The encyclopedia must retain the source asset")
        self.assertTrue(all(not r.get("enabled", r.get("active", True)) for r in deleted))
        available = self.routes[product]
        self.assertEqual(len(available), 1)
        selected = available[0]
        self.assertTrue(selected.endswith("@Building_Production_PowderMill"))
        self.assertEqual(sum(self.base_recipes[selected]["workers"].values()), 2)
        buildings, workers, base, costs, surplus = self.direct_plan(product)
        self.check_selected(buildings, product, selected, self.base_recipes)
        for removed in deleted:
            with self.assertRaises(CalculationError):
                self.direct_plan(product, removed["id"])

    def stew_plan(self, selected, mode):
        key = selected, mode
        if key not in self.fleet_results:
            levels = {}
            recipe = self.base_recipes[selected]
            if mode == "maximum":
                levels = self.maximum
            elif mode == "related_only":
                relevant = []
                for tech in self.data["technologies"]:
                    if any(recipe["building_id"] in (
                        effect.get("building_ids") or effect.get("target_ids") or [])
                           for level in tech["levels"] for effect in level["effects"]):
                        relevant.append(tech)
                self.assertTrue(relevant, f"No extracted technology for {selected}")
                levels = {t["id"]: t["max_level"] for t in relevant}
            options = {"recipe_choices": {STEW: selected}, "tech_levels": levels}
            self.fleet_results[key] = (
                calculate_fleet(self.data, self.fleet, options),
                _technology_recipes(self.data, options, []))
        return self.fleet_results[key]

    def test_three_stew_routes_in_real_fleet_with_worker_feedback_and_technologies(self):
        self.assertEqual(len(self.alternatives[STEW]), 3)
        for selected in self.alternatives[STEW]:
            for mode in ("base", "maximum", "related_only"):
                with self.subTest(recipe=selected, technology=mode):
                    result, recipes = self.stew_plan(selected, mode)
                    self.assertEqual(result["status"], "ok", result["warnings"])
                    selected_row = self.check_selected(
                        result["buildings"], STEW, selected, recipes)
                    amounts = lambda rows: {
                        row["resource_id"]: row["per_minute"] for row in rows}
                    demand = amounts(result["demands"])
                    base = amounts(result["base_resources"])
                    self.check_balance(amounts(result["production_demands"]), result["buildings"], base,
                                       amounts(result["surplus"]), aggregated=True)
                    counts = defaultdict(int)
                    for chain in result["production_chains"]:
                        self.check_balance({chain["resource_id"]: chain["per_minute"]},
                                           chain["buildings"], amounts(chain["base_resources"]),
                                           amounts(chain["surplus"]))
                        for building in chain["buildings"]:
                            counts[building["recipe_id"]] += building["count"]
                    self.assertEqual(dict(counts), {
                        building["recipe_id"]: building["count"] for building in result["buildings"]})
                    self.assertGreater(result["iterations"], 1)
                    self.assertGreater(result["total_workers"], 0)
                    self.assertAlmostEqual(
                        result["total_workers"],
                        sum(b["workers_total"] for b in result["buildings"]))
                    self.assertEqual(
                        result["total_workers"], sum(w["count"] for w in result["workers"]))
                    crew, workers = amounts(result["crew_demands"]), amounts(result["worker_demands"])
                    self.assertTrue(workers)
                    for item in set(crew) | set(workers):
                        self.assertAlmostEqual(demand[item], crew.get(item, 0) + workers.get(item, 0))
                    # Every direct ingredient of the chosen kitchen has a real upstream
                    # producer or an explicitly displayed external source.
                    for ingredient, amount in selected_row["inputs"].items():
                        supply = base.get(ingredient, 0) + sum(
                            b["outputs"].get(ingredient, 0) for b in result["buildings"])
                        self.assertGreaterEqual(supply + 1e-6, amount)

    def test_changing_stew_route_changes_industry_and_raw_inputs(self):
        counts, raw_signatures = set(), set()
        for selected in self.alternatives[STEW]:
            result, recipes = self.stew_plan(selected, "base")
            self.assertEqual(result["status"], "ok", result["warnings"])
            counts.add(sum(b["count"] for b in result["buildings"]))
            raw_signatures.add(tuple(sorted(
                (r["resource_id"], round(r["per_minute"], 6)) for r in result["raw_resources"])))
            upgraded, upgraded_recipes = self.stew_plan(selected, "related_only")
            self.assertEqual(upgraded["status"], "ok", upgraded["warnings"])
            basic_row = self.check_selected(result["buildings"], STEW, selected, recipes)
            upgraded_row = self.check_selected(
                upgraded["buildings"], STEW, selected, upgraded_recipes)
            self.assertLess(upgraded_row["theoretical"], basic_row["theoretical"])
            self.assertGreater(upgraded_recipes[selected]["outputs"][STEW],
                               recipes[selected]["outputs"][STEW])
        self.assertEqual(len(counts), 3)
        self.assertEqual(len(raw_signatures), 3)


if __name__ == "__main__":
    unittest.main()
