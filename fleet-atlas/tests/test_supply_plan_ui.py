"""Supply selection persistence and accounting presentation, with isolated files."""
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


class SupplyPlanUiTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=ROOT / "tests")
        self.directory = Path(self.temp.name)
        self.settings_patch = patch.object(app, "SETTINGS_PATH", self.directory / "settings.json")
        self.settings_patch.start()
        self.data = json.loads((ROOT / "data/dataset.json").read_text(encoding="utf-8"))
        self.window = app.App()
        self.window.withdraw()
        for timer in self.window.tk.call("after", "info"):
            self.window.after_cancel(timer)
        self.errors = []
        self.window.report_callback_exception = lambda _kind, error, _trace: self.errors.append(str(error))
        self.window._accept_dataset(self.data)
        self.fleet = {ship["id"]: 1 for ship in self.data["ships"] if ship.get("playable")}

    def tearDown(self):
        self.window.destroy()
        self.settings_patch.stop()
        self.temp.cleanup()
        self.assertEqual(self.errors, [])

    def test_supply_selection_survives_saved_plan_and_settings_and_legacy_clears_it(self):
        route = self.data["supply_routes"][0]
        resource = next(iter(route["outputs"]))
        self.window.supply_choices = {resource: route["id"]}
        self.window.fleet = self.fleet
        document = self.window._fleet_document()
        self.assertEqual(document["options"]["supply_choices"], self.window.supply_choices)
        self.window._save_settings()
        settings = json.loads((self.directory / "settings.json").read_text(encoding="utf-8"))
        self.assertEqual(settings["supply_choices"], self.window.supply_choices)
        plan_file = self.directory / "fleet.json"
        plan_file.write_text(json.dumps(document), encoding="utf-8")
        self.window.supply_choices.clear()
        with patch.object(app.filedialog, "askopenfilename", return_value=str(plan_file)):
            self.window._load_fleet()
        self.assertEqual(self.window.supply_choices, {resource: route["id"]})
        del document["options"]["supply_choices"]
        plan_file.write_text(json.dumps(document), encoding="utf-8")
        with patch.object(app.filedialog, "askopenfilename", return_value=str(plan_file)):
            self.window._load_fleet()
        self.assertEqual(self.window.supply_choices, {})

    def test_invalid_supply_selection_does_not_partially_replace_the_fleet(self):
        self.window.fleet = dict(self.fleet)
        document = self.window._fleet_document()
        document["fleet"] = {}
        document["options"]["supply_choices"] = {"resource": 123}
        plan_file = self.directory / "invalid.json"
        plan_file.write_text(json.dumps(document), encoding="utf-8")
        with patch.object(app.filedialog, "askopenfilename", return_value=str(plan_file)), patch.object(app.messagebox, "showerror") as error:
            self.window._load_fleet()
        error.assert_called_once()
        self.assertEqual(self.window.fleet, self.fleet)

    def test_confirmed_repeatable_fixture_keeps_total_demand_and_exports_limited_supply(self):
        # A synthetic confirmation exercises the future-data path. It does not
        # assert that the real game's Unique event is repeatable.
        route = copy.deepcopy(next(row for row in self.data["supply_routes"]
            if any(resource.endswith("_Lens") for resource in row["outputs"])))
        route.update(id="test-confirmed-repeatable", repeatable=True, selectable=True,
                     name="测试：已确认重复的手动来源")
        fixture = copy.deepcopy(self.data)
        fixture["supply_routes"].append(route)
        resource = next(iter(route["outputs"]))
        options = {"supply_choices": {resource: route["id"]}}
        result = calculate_fleet(fixture, self.fleet, options)
        self.assertEqual(result["status"], "ok", result.get("warnings"))
        plan = result["supply_routes"][0]
        self.assertAlmostEqual(plan["outputs_per_minute"][resource], 5)
        original = next(row["per_minute"] for row in result["base_resources"] if row["resource_id"] == resource)
        self.assertGreater(original, 5)
        self.window._accept_dataset(fixture)
        self.window.result = result
        self.window._render_result(result, self.fleet, options)
        table = next(rows for title, headers, rows in self.window.export_tables if title == "外部供给")
        row = next(row for row in table if row[0] == self.window.dataset.label(resource))
        self.assertAlmostEqual(row[1], original)
        self.assertIn("剩余缺口", row[3])
        ledger = next(rows for title, headers, rows in self.window.export_tables if title == "手动补给账单")
        self.assertAlmostEqual(ledger[0][3], 1 / 40)
        output = self.directory / "supply.csv"
        with patch.object(app.filedialog, "asksaveasfilename", return_value=str(output)):
            self.window._export_csv()
        with output.open(encoding="utf-8-sig", newline="") as handle:
            rows = list(csv.reader(handle))
        self.assertIn(["手动补给账单"], rows)
        self.assertTrue(any(route["name"] in row for row in rows))
        self.assertTrue(any("剩余外部缺口/分钟" in row for row in rows))


if __name__ == "__main__":
    unittest.main()
