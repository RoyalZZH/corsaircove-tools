"""Integration checks against the extracted local game snapshot.

These are offline accounting checks, not game-runtime acceptance tests.
"""
from collections import defaultdict
import hashlib
import json
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from calculator import calculate_fleet, resolve_ship_crew


class ExtractedDatasetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.path = ROOT / "data/dataset.json"
        cls.dataset = json.loads(cls.path.read_text(encoding="utf-8"))
        cls.playable = [s for s in cls.dataset["ships"] if s.get("playable")]
        cls.report = {"dataset_sha256": hashlib.sha256(cls.path.read_bytes()).hexdigest(),
                      "verification": "offline accounting; game runtime not tested", "scenarios": []}

    @classmethod
    def tearDownClass(cls):
        (ROOT / "calculator_verification.json").write_text(
            json.dumps(cls.report, ensure_ascii=False, indent=2), encoding="utf-8")

    def check_balance(self, result):
        self.assertEqual(result["status"], "ok", result["warnings"])
        balance = defaultdict(float)
        for row in result["base_resources"]:
            balance[row["resource_id"]] += row["per_minute"]
        for building in result["buildings"]:
            self.assertGreaterEqual(building["count"]+1e-8, building["theoretical"])
            self.assertGreater(building["utilization"], 0)
            self.assertLessEqual(building["utilization"], 1+1e-7)
            for rid, amount in building["outputs"].items():
                balance[rid] += amount
            for rid, amount in building["inputs"].items():
                balance[rid] -= amount
        for row in result["production_demands"]:
            balance[row["resource_id"]] -= row["per_minute"]
        for row in result["surplus"]:
            balance[row["resource_id"]] -= row["per_minute"]
        self.assertTrue(all(abs(v) < 1e-5 for v in balance.values()), dict(balance))

    def record(self, name, result):
        self.report["scenarios"].append({
            "scenario": name, "status": result["status"], "crew": result["total_crew"],
            "workers": result["total_workers"], "building_types": len(result["buildings"]),
            "building_count": sum(b["count"] for b in result["buildings"]),
            "external_resources": result["base_resources"], "iterations": result["iterations"],
            "warnings": result["warnings"],
        })

    def test_each_player_ship_individually(self):
        self.assertGreater(len(self.playable), 0)
        for ship in self.playable:
            with self.subTest(ship=ship["id"]):
                result = calculate_fleet(self.dataset, {ship["id"]: 1})
                self.record(ship["id"], result)
                self.check_balance(result)
                self.assertEqual(result["total_crew"], ship["total_crew_capacity"])
                for pid, count in result["crew_by_type"].items():
                    self.assertLessEqual(count, ship["crew"][pid])

    def test_actual_reaver_capacity_20_not_sum_30(self):
        sid = "/Game/Ships/ShipsDAs/Ship_Reaver_LVL_02"
        if sid not in {s["id"] for s in self.playable}:
            self.skipTest("This build no longer includes the reference ship")
        self.assertEqual(resolve_ship_crew(self.dataset, sid),
                         {"/Game/Population/DataAssets/DA_Plunderers": 20})

    def test_all_ships_base_and_maximum_technology(self):
        fleet = {s["id"]: 1 for s in self.playable}
        base = calculate_fleet(self.dataset, fleet)
        self.record("all_player_ships/no_technology", base)
        self.check_balance(base)
        levels = {t["id"]: t["max_level"] for t in self.dataset["technologies"]}
        boosted = calculate_fleet(self.dataset, fleet, {"tech_levels": levels})
        self.record("all_player_ships/all_technology_max", boosted)
        self.check_balance(boosted)
        self.assertEqual(base["total_crew"], boosted["total_crew"])
        self.assertLess(sum(b["theoretical"] for b in boosted["buildings"]),
                        sum(b["theoretical"] for b in base["buildings"]))


if __name__ == "__main__":
    unittest.main()
