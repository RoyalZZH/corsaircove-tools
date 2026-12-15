"""Game evidence checks and explicitly synthetic repeatable-exchange accounting."""
import copy
import json
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT / "src"))
from calculator import calculate_fleet
from test_calculator import fixture, quantities


class SupplyEvidenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = json.loads((ROOT / "data/dataset.json").read_text(encoding="utf-8"))

    def test_actual_ship_milestones_and_cross_principles(self):
        ships = [s for s in self.data["ships"] if s["playable"]]
        self.assertEqual(len(ships),30)
        self.assertEqual(sum(bool(s["compass_locations"]) for s in ships),28)
        self.assertEqual(sum(len(s["compass_locations"])>1 for s in ships),8)
        single = [s for s in ships if len(s["compass_locations"])==1]
        for cat in self.data["settings"]["compass_categories"]:
            self.assertEqual(sorted(s["compass_locations"][0]["ring"] for s in single
                if s["compass_locations"][0]["category_id"]==cat["id"]),[1,2,3,4,5])
        for ship in ships:
            if not ship["compass_locations"]:
                self.assertEqual(ship["availability"],"initial_available")
                self.assertTrue(all(v["UnlockState"]==0 for v in ship["initial_availability"]))

    def test_real_external_sources_have_verified_amounts_but_unknown_repeatability(self):
        routes = self.data["supply_routes"]
        self.assertEqual(len(routes),15)
        self.assertEqual(self.data["meta"]["decode_errors"],[])
        targets = [r for r in routes if any(k.endswith(("_Lens","_Tobacco","_Wine")) for k in r["outputs"])]
        self.assertEqual(len(targets),4)
        for r in targets:
            self.assertEqual(list(r["inputs"].values()),[50])
            self.assertEqual(list(r["outputs"].values()),[200])
            self.assertEqual(r["cooldown_seconds"],2400)
            self.assertEqual(r["event_type"],1)
            self.assertEqual(r["event_type_name"],"Unique")
            self.assertIsNone(r["repeatable"])
            self.assertFalse(r["selectable"])
            self.assertTrue(r["evidence"]["event"]["partial"])
            self.assertIn("StateTree",r["evidence"]["event"]["not_decoded"])
            self.assertNotIn("StateTree",r["evidence"]["event"]["properties"])
        bounty = [r for r in targets if "Bountyhunter" in r["building_id"]]
        self.assertEqual(len({r["cooldown_group_id"] for r in bounty}),1)

    def test_loans_and_deprecated_buildings_are_not_supply_routes(self):
        self.assertFalse(any("LoanShark" in r["building_id"] or "DELETEME" in r["building_id"]
                             for r in self.data["supply_routes"]))
        self.assertTrue(any("债务" in x["reason"] for x in self.data["meta"]["supply_route_audit"]["skipped"]))


class SyntheticSupplyAccountingTests(unittest.TestCase):
    def data(self):
        data = fixture()
        data["resources"].append({"id":"coin","name":"测试金币"})
        data["supply_routes"] = [{"id":"exchange","name":"合成可重复兑换","building_id":"market",
            "inputs":{"coin":50},"outputs":{"food":200},"cooldown_seconds":2400,
            "cooldown_group_id":"event","repeatable":True,"selectable":True}]
        return data

    def test_capacity_limited_manual_supply_preserves_full_external_need(self):
        result = calculate_fleet(self.data(),{"ship":1},{"supply_choices":{"food":"exchange"}})
        self.assertEqual(result["status"],"ok",result["warnings"])
        self.assertEqual(result["buildings"],[])
        self.assertEqual(quantities(result["base_resources"]),{"food":10})
        route = result["supply_routes"][0]
        self.assertAlmostEqual(route["required_operations_per_minute"],.05)
        self.assertAlmostEqual(route["operations_per_minute"],.025)
        self.assertEqual(route["remaining_external_per_minute"],{"food":5})
        self.assertEqual(quantities(result["supply_input_resources"]),{"coin":1.25})

    def test_shared_event_capacity_is_not_duplicated_per_resource(self):
        data = self.data()
        data["pirates"][1]["needs"].append({"resource_id":"wood","curve":{"per_person":1}})
        second = copy.deepcopy(data["supply_routes"][0])
        second.update(id="second",outputs={"wood":200})
        data["supply_routes"].append(second)
        result = calculate_fleet(data,{"ship":1},{"supply_choices":{"food":"exchange","wood":"second"}})
        self.assertEqual(result["status"],"ok",result["warnings"])
        self.assertAlmostEqual(sum(r["operations_per_minute"] for r in result["supply_routes"]),.025)
        self.assertEqual(quantities(result["supply_input_resources"]),{"coin":1.25})
        self.assertTrue(all(list(r["remaining_external_per_minute"].values())==[7.5] for r in result["supply_routes"]))

    def test_unknown_and_unique_sources_cannot_silently_supply_demand(self):
        for repeated in (None,False):
            data = self.data()
            data["supply_routes"][0]["repeatable"] = repeated
            result = calculate_fleet(data,{"ship":1},{"supply_choices":{"food":"exchange"}})
            self.assertEqual(result["status"],"incomplete")
            self.assertEqual(result["supply_routes"],[])
            self.assertIn("重复供给规则未核实"," ".join(result["warnings"]))

    def test_explicit_external_source_suspends_a_saved_exchange(self):
        result = calculate_fleet(self.data(),{"ship":1},{"supply_choices":{"food":"exchange"},"external_resources":["food"]})
        self.assertEqual(result["status"],"ok")
        self.assertEqual(result["supply_routes"],[])
        self.assertEqual(quantities(result["base_resources"]),{"food":10})

    def test_unknown_invalid_cooldown_cannot_claim_complete_supply(self):
        for cooldown in (None,float("nan"),float("inf"),-1):
            data = self.data()
            data["supply_routes"][0]["cooldown_seconds"] = cooldown
            result = calculate_fleet(data,{"ship":1},{"supply_choices":{"food":"exchange"}})
            self.assertEqual(result["status"],"incomplete")
            self.assertEqual(result["supply_routes"],[])
            self.assertIn("冷却尚未核实"," ".join(result["warnings"]))

    def test_non_currency_input_is_not_silently_omitted_from_chain(self):
        data = self.data()
        data["supply_routes"][0]["inputs"] = {"grain":50}
        result = calculate_fleet(data,{"ship":1},{"supply_choices":{"food":"exchange"}})
        self.assertEqual(result["status"],"incomplete")
        self.assertIn("联立计算"," ".join(result["warnings"]))


if __name__ == "__main__":
    unittest.main()
