"""Real-data Tk checks for one-time ship costs and optional supporting industries."""
from __future__ import annotations

import copy
import csv
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
import app
from calculator import calculate_fleet


@unittest.skipUnless((ROOT / "data" / "dataset.json").is_file(), "Requires the bundled game dataset")
class ShipConstructionUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = json.loads((ROOT / "data" / "dataset.json").read_text(encoding="utf-8"))
        cls.loki = next(ship for ship in cls.data["ships"] if ship["name"] == "洛基号")
        cls.other = next(ship for ship in cls.data["ships"] if ship.get("playable") and ship["id"] != cls.loki["id"])
        cls.fleet = {cls.loki["id"]: 1}
        cls.result = calculate_fleet(cls.data, cls.fleet, {})
        cls.many_fleet = {cls.loki["id"]: 3, cls.other["id"]: 2}
        cls.many_result = calculate_fleet(cls.data, cls.many_fleet, {})
        cls.triple_result = calculate_fleet(cls.data, {cls.loki["id"]: 3}, {})
        cls.off_result = calculate_fleet(cls.data, cls.fleet, {"include_ship_production": False})
        cls.lamp = next(row["resource_id"] for row in cls.result["ship_construction_costs"] if row["resource_name"] == "铜灯")
        cls.external_result = calculate_fleet(cls.data, cls.fleet, {"external_resources": [cls.lamp]})
        cls.directory = tempfile.TemporaryDirectory(prefix="fleet-ship-ui-")
        cls.settings_path = Path(cls.directory.name) / "settings.json"
        cls.settings_patch = patch.object(app, "SETTINGS_PATH", cls.settings_path)
        cls.settings_patch.start()

    @classmethod
    def tearDownClass(cls):
        cls.settings_patch.stop()
        cls.directory.cleanup()

    def setUp(self):
        self.settings_path.unlink(missing_ok=True)
        try:
            self.window = app.App()
        except app.tk.TclError as error:
            self.skipTest(f"Tk display unavailable: {error}")
        self.window.withdraw()
        self.cancel_timers()
        self.callback_errors = []
        self.window.report_callback_exception = lambda _kind, error, _trace: self.callback_errors.append(str(error))
        self.window._accept_dataset(self.data)
        self.render(self.result, self.fleet, {"include_ship_production": True})

    def tearDown(self):
        self.window.destroy()
        self.assertEqual(self.callback_errors, [])

    def cancel_timers(self):
        for timer in self.window.tk.call("after", "info"):
            self.window.after_cancel(timer)

    def render(self, result, fleet, options):
        self.window.fleet = dict(fleet)
        self.window.result = result
        self.window._render_result(result, fleet, options)

    def export(self, title):
        return next((headers, rows) for section, headers, rows in self.window.export_tables if section == title)

    def load_document(self, document):
        path = Path(self.directory.name) / "fleet.json"
        path.write_text(json.dumps(document, ensure_ascii=False), encoding="utf-8")
        with patch.object(app.filedialog, "askopenfilename", return_value=str(path)), patch.object(app.messagebox, "showerror") as errors:
            self.window._load_fleet()
        return errors

    def test_loki_all_six_one_time_materials_and_fleet_totals(self):
        expected = {"木板": 175, "绳索": 175, "船帆": 150, "零件": 150, "钢炼": 75, "铜灯": 75}
        headers, rows = self.export("造船材料")
        details = [row for row in rows if row[0] == "洛基号"]
        totals = [row for row in rows if row[0] == "舰队合计"]
        self.assertEqual(len(details), 6)
        self.assertEqual(len(totals), 6)
        self.assertEqual({row[2]: row[3] for row in details}, expected)
        self.assertEqual({row[2]: row[4] for row in details}, expected)
        self.assertEqual({row[2]: row[4] for row in totals}, expected)
        self.assertTrue(all(row[1] == 1 for row in rows))
        self.assertTrue(all("分钟" not in header and "小时" not in header for header in headers))
        self.assertTrue(self.window.include_ship_production.get())
        self.assertTrue(self.window._calculation_options()["include_ship_production"])

    def test_multiple_ship_types_counts_and_aggregate_materials(self):
        self.render(self.many_result, self.many_fleet, {})
        _, rows = self.export("造船材料")
        details = [row for row in rows if row[0] != "舰队合计"]
        totals = {row[2]: row[4] for row in rows if row[0] == "舰队合计"}
        self.assertEqual({row[0] for row in details}, {self.loki["name"], self.other["name"]})
        summed = {}
        for row in details:
            self.assertEqual(row[4], row[1] * row[3])
            summed[row[2]] = summed.get(row[2], 0) + row[4]
        self.assertEqual(totals, summed)
        self.assertTrue(all(row[1] == 5 for row in rows if row[0] == "舰队合计"))

    def test_production_roots_and_export_preserve_single_full_producer_floor(self):
        table = self.window.result_tables["production"]
        table.view_mode.set("按生产链")
        table.refresh()
        targets = {row["resource_id"]: row for row in self.result["ship_material_targets"]}
        roots = {chain["resource_id"]: node for node, chain in table.chain_nodes.items()}
        for resource, target in targets.items():
            self.assertIn("造船配套", table.tree.set(roots[resource], "building"))
            chain = table.chain_nodes[roots[resource]]
            producer = next(row for row in chain["buildings"] if row["recipe_id"] == target["recipe_id"])
            self.assertEqual(producer["count"], 1)
            table.tree.selection_set(roots[resource])
            table._selection_changed()
            self.assertIn("一次性造船用量", table.detail_note.get())
        self.assertEqual(len(table.entry_nodes), sum(len(chain["buildings"]) for chain in self.result["production_chains"]))
        self.assertEqual(sum(entry["record"]["count"] for entry in table.entry_nodes.values()), sum(row["count"] for row in self.result["buildings"]))
        triple = {row["resource_id"]: row for row in self.triple_result["ship_material_targets"]}
        for resource, row in targets.items():
            self.assertEqual(triple[resource]["amount"], row["amount"] * 3)
            self.assertEqual(triple[resource]["production_floor_per_minute"], row["production_floor_per_minute"])
            self.assertEqual(triple[resource]["minimum_buildings"], 1)
        self.assertTrue(all(row[-1].startswith("造船配套") for row in table.export_chain_summaries() if row[0] in {target["resource_name"] for target in targets.values()}))
        self.assertFalse({"rate", "theory", "workers"} & set(table.tree.cget("displaycolumns")))

    def test_population_demand_is_not_ship_material_quantity(self):
        _, rows = self.export("物资需求")
        expected = {row["resource_name"]: row["per_minute"] for row in self.result["demands"]}
        self.assertEqual({row[0]: row[3] for row in rows}, expected)
        self.assertTrue({"钢炼", "铜灯", "零件"}.isdisjoint(expected))
        note = self.window.result_notes.get("1.0", "end")
        self.assertIn("物资需求页只列人口真实持续消费", note)
        self.assertIn("基础造船材料，未计造船建筑减免", note)

    def test_cost_page_separates_industry_ship_and_combined_once_only(self):
        headers, rows = self.export("建造成本")
        self.assertEqual(headers[1:4], ["产业建造", "舰船建造", "合计"])
        industry = {row["resource_name"]: row["amount"] for row in self.result["construction_costs"]}
        ships = {row["resource_name"]: row["amount"] for row in self.result["ship_construction_costs"]}
        for name, industrial, ship, total, note in rows:
            self.assertEqual(industrial, industry.get(name, 0))
            self.assertEqual(ship, ships.get(name, 0))
            self.assertEqual(total, industrial + ship)
            self.assertIn("未计造船建筑减免", note)
        self.assertEqual({row[0] for row in rows}, set(industry) | set(ships))

    def test_checkbox_disables_only_support_and_marks_previous_result_stale(self):
        self.window.ship_production_check.invoke()
        self.assertFalse(self.window._calculation_options()["include_ship_production"])
        self.assertTrue(self.window.result_is_stale)
        self.render(self.off_result, self.fleet, {"include_ship_production": False})
        self.assertEqual(self.off_result["ship_construction_costs"], self.result["ship_construction_costs"])
        _, rows = self.export("造船材料")
        self.assertEqual(len(rows), 12)
        self.assertTrue(all("产业配套未计入" in row[-1] for row in rows))
        self.assertTrue(all(row["minimum_buildings"] == 0 for row in self.off_result["ship_material_targets"]))
        self.assertIn("本次不计造船配套产业", self.window.result_notes.get("1.0", "end"))

    def test_external_material_stays_one_time_and_has_clear_source(self):
        self.render(self.external_result, self.fleet, {"external_resources": [self.lamp]})
        _, rows = self.export("造船材料")
        lamp_rows = [row for row in rows if row[2] == "铜灯"]
        self.assertEqual(len(lamp_rows), 2)
        self.assertTrue(all(row[4] == 75 and "外部供给" in row[-1] for row in lamp_rows))
        self.assertNotIn(self.lamp, {row["resource_id"] for row in self.external_result["demands"]})
        self.assertNotIn(self.lamp, {row["resource_id"] for row in self.external_result["base_resources"]})
        self.assertNotIn(self.lamp, {row["resource_id"] for row in self.external_result["production_chains"]})
        _, targets = self.export("造船配套目标")
        target = next(row for row in targets if row[0] == "铜灯")
        self.assertEqual(target[1:6], (75, "外部供给", "—", 0, None))

    def test_unknown_construction_is_shown_as_unknown_instead_of_free(self):
        result = copy.deepcopy(self.result)
        result["ships"][0].update(construction_costs=[], per_ship_construction_costs=[], ship_construction_complete=False)
        result.update(ship_construction_costs=[], ship_construction_complete=False, ship_material_targets=[])
        self.render(result, self.fleet, {})
        _, rows = self.export("造船材料")
        self.assertEqual(len(rows), 1)
        self.assertIn("待确认", rows[0][2])
        self.assertIsNone(rows[0][3])
        self.assertIsNone(rows[0][4])
        self.assertTrue(all("舰船造价未全部确认" in row[-1] for row in self.export("建造成本")[1]))

    def test_settings_save_restore_false_and_old_settings_default_true(self):
        self.window.include_ship_production.set(False)
        self.window._save_settings()
        saved = json.loads(self.settings_path.read_text(encoding="utf-8"))
        self.assertIs(saved["include_ship_production"], False)
        self.window.settings = saved
        self.window.include_ship_production.set(True)
        self.window._load_cache()
        self.cancel_timers()
        self.assertFalse(self.window.include_ship_production.get())
        del saved["include_ship_production"]
        self.window._load_cache()
        self.cancel_timers()
        self.assertTrue(self.window.include_ship_production.get())

    def test_plan_roundtrip_and_invalid_bool_load_is_atomic(self):
        self.window.include_ship_production.set(False)
        document = self.window._fleet_document()
        self.assertIs(document["options"]["include_ship_production"], False)
        self.window.include_ship_production.set(True)
        self.assertFalse(self.load_document(document).called)
        self.assertFalse(self.window.include_ship_production.get())
        before = copy.deepcopy(self.window._fleet_document())
        for value in ("false", 0, 1, None, [], {}):
            invalid = copy.deepcopy(document)
            invalid["fleet"] = {self.other["id"]: 97}
            invalid["options"].update(include_ship_production=value, efficiency=3)
            self.assertTrue(self.load_document(invalid).called)
            self.assertEqual(self.window._fleet_document(), before)
        del document["options"]["include_ship_production"]
        self.assertFalse(self.load_document(document).called)
        self.assertTrue(self.window.include_ship_production.get())

    def test_csv_exports_snapshot_costs_and_complete_hidden_production(self):
        table = self.window.result_tables["production"]
        table.view_mode.set("按生产链")
        table.refresh()
        table.set_expanded(False)
        self.window.include_ship_production.set(False)
        target = Path(self.directory.name) / "export.csv"
        with patch.object(app.filedialog, "asksaveasfilename", return_value=str(target)):
            self.window._export_csv()
        with target.open(encoding="utf-8-sig", newline="") as handle:
            rows = list(csv.reader(handle))
        self.assertIn(["造船配套产业", "计入：每种成品至少 1 座满产及上游供料"], rows)
        self.assertIn(["程序版本", "1.7.0"], rows)
        self.assertIn(["造船配套目标"], rows)
        index = rows.index(["造船材料"])
        details = []
        for row in rows[index + 2:]:
            if not row:
                break
            details.append(row)
        self.assertEqual(len(details), 12)
        self.assertEqual(next(row[4] for row in details if row[0] == "舰队合计" and row[2] == "钢炼"), "75.0")
        self.assertEqual(len(table.export_chain_rows()), sum(len(chain["buildings"]) for chain in self.result["production_chains"]))
        self.assertTrue(any(row and row[0] == "提示" and "上次完成计算" in row[1] for row in rows))

    def test_minimum_window_keeps_checkbox_and_material_rows_usable(self):
        self.window.attributes("-alpha", 0)
        self.window.deiconify()
        self.window.geometry("1080x720")
        self.window.notebook.select(self.window.calculator)
        self.window._refresh_ships()
        for key in ("ship_costs", "costs", "demand", "production"):
            table = self.window.result_tables[key]
            self.window.result_notebook.select(table.master)
            self.window.update()
            self.assertGreater(table.tree.winfo_height(), 80)
            first = table.tree.get_children()[0]
            bbox = table.tree.bbox(first)
            self.assertTrue(bbox)
            self.assertLessEqual(bbox[1] + bbox[3], table.tree.winfo_height())
        control = self.window.ship_production_check
        self.assertTrue(control.winfo_ismapped())
        self.assertLessEqual(control.winfo_rootx() + control.winfo_reqwidth(), self.window.winfo_rootx() + self.window.winfo_width())
        self.assertLessEqual(control.winfo_rooty() + control.winfo_reqheight(), self.window.calculate_button.winfo_rooty())
        self.assertTrue(self.window.calculate_button.winfo_ismapped())


if __name__ == "__main__":
    unittest.main()
