"""Exercise technology-to-route transactions with real data and isolated settings."""
from __future__ import annotations

import copy
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
import app
import technology_ui
from calculator import calculate_fleet


class AutomaticRoutesUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = json.loads((ROOT / "data/dataset.json").read_text(encoding="utf-8"))
        cls.resource = next(r["id"] for r in cls.data["resources"] if r["name"] == "望远镜")
        cls.recipe = next(r["id"] for r in cls.data["recipes"]
                          if r["id"].endswith("@Building_Production_Carpenter")
                          and cls.resource in r["outputs"])
        cls.unlocked = [b["id"] for b in cls.data["buildings"]]

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=ROOT / "tests", prefix=".auto-ui-")
        self.settings_path = Path(self.temp.name) / "settings.json"
        self.settings_patch = patch.object(app, "SETTINGS_PATH", self.settings_path)
        self.settings_patch.start()
        self.addCleanup(self.settings_patch.stop)
        self.addCleanup(self.temp.cleanup)
        self.window = app.App()
        self.window.withdraw()
        for timer in self.window.tk.call("after", "info"):
            self.window.after_cancel(timer)
        self.errors = []
        self.window.report_callback_exception = lambda _kind, value, _trace: self.errors.append(str(value))
        self.window._accept_dataset(self.data)
        self.window.external_resources = {self.resource}

    def tearDown(self):
        self.window.destroy()
        self.assertEqual(self.errors, [])

    def state(self):
        return copy.deepcopy((self.window.tech_levels, self.window.unlocked_buildings,
                              self.window.recipe_choices, self.window.external_resources,
                              self.window.supply_choices))

    def snapshot(self):
        levels = {t["id"]: 0 for t in self.data["technologies"]}
        levels[next(iter(levels))] = 1
        return {"levels": levels, "unlocked_buildings": list(self.unlocked)}

    def open_technology(self, snapshot=None):
        dialog = technology_ui.show_technology_dialog(self.window)
        dialog.withdraw()
        if snapshot is not None:
            dialog._read_queue.put((True, snapshot))
            dialog._poll_game_read()
        return dialog

    def test_live_snapshot_remains_pending_then_save_selects_local_alternative(self):
        before = self.state()
        snapshot = self.snapshot()
        dialog = self.open_technology(snapshot)
        self.assertEqual(self.state(), before)
        dialog.save_button.invoke()
        self.assertEqual(self.window.recipe_choices[self.resource], self.recipe)
        self.assertNotIn(self.resource, self.window.external_resources)
        self.assertEqual(self.window.unlocked_buildings, set(self.unlocked))
        self.assertEqual(self.window.tech_levels, {k: v for k, v in snapshot["levels"].items() if v})
        self.assertFalse(self.settings_path.exists())

    def test_cancel_read_discards_both_technology_and_auto_route_changes(self):
        before = self.state()
        dialog = self.open_technology(self.snapshot())
        dialog.cancel_button.invoke()
        self.assertEqual(self.state(), before)

    def test_invalid_unlock_snapshot_cannot_partially_replace_technology(self):
        snapshot = self.snapshot()
        snapshot["unlocked_buildings"] = [False]
        dialog = self.open_technology()
        before = dialog.model.chosen()
        with patch.object(technology_ui.messagebox, "showerror") as error:
            dialog._read_queue.put((True, snapshot))
            dialog._poll_game_read()
            error.assert_called_once()
        self.assertEqual(dialog.model.chosen(), before)
        self.assertIsNone(dialog.last_live_snapshot)

    def test_policy_failure_leaves_owner_unchanged_and_dialog_open(self):
        before = self.state()
        dialog = self.open_technology(self.snapshot())
        with patch("production_routes.apply_production_preferences", side_effect=ValueError("invalid")), \
                patch.object(technology_ui.messagebox, "showerror") as error:
            dialog.save_button.invoke()
            error.assert_called_once()
        self.assertEqual(self.state(), before)
        self.assertTrue(dialog.winfo_exists())

    def test_auto_route_button_changes_only_working_copy_until_saved(self):
        self.window.unlocked_buildings = set(self.unlocked)
        before = self.state()
        dialog = self.window._production_options()
        dialog.withdraw()
        dialog.auto_button.invoke()
        self.assertEqual(dialog.working_choices[self.resource], self.recipe)
        self.assertNotIn(self.resource, dialog.working_external)
        self.assertEqual(self.state(), before)
        dialog.cancel_button.invoke()
        self.assertEqual(self.state(), before)

    def test_manual_override_after_auto_survives_open_calculation_and_plan_load(self):
        self.window._apply_technology_configuration({}, self.snapshot())
        dialog = self.window._production_options()
        dialog.withdraw()
        dialog.resource_table.tree.selection_set(self.resource)
        dialog._resource_selected()
        dialog.external_check.invoke()
        dialog.save_button.invoke()
        self.assertIn(self.resource, self.window.external_resources)
        document = self.window._fleet_document()
        dialog = self.window._production_options()
        dialog.withdraw()
        self.assertIn(self.resource, dialog.working_external)
        dialog.cancel_button.invoke()
        fleet = {next(s["id"] for s in self.data["ships"] if s.get("playable")): 1}
        result = calculate_fleet(self.data, fleet, self.window._calculation_options())
        self.assertEqual(result["status"], "ok")
        self.assertIn(self.resource, self.window.external_resources)
        plan = Path(self.temp.name) / "fleet.json"
        plan.write_text(json.dumps(document), encoding="utf-8")
        self.window.external_resources.clear()
        with patch.object(app.filedialog, "askopenfilename", return_value=str(plan)):
            self.window._load_fleet()
        self.assertIn(self.resource, self.window.external_resources)
        self.assertEqual(self.window.unlocked_buildings, set(self.unlocked))

    def test_unknown_unlock_status_preserves_plan_and_explains_how_to_sync(self):
        dialog = self.window._production_options()
        dialog.withdraw()
        dialog.auto_button.invoke()
        self.assertIn(self.resource, dialog.working_external)
        self.assertEqual(dialog.working_choices, {})
        self.assertIn("尚未读取", dialog.auto_message.get())

    def test_offline_settings_roundtrip_keeps_unlocks_and_routes(self):
        self.window._apply_technology_configuration({}, self.snapshot())
        before = self.state()
        self.window._save_settings()
        self.window.settings = json.loads(self.settings_path.read_text(encoding="utf-8"))
        self.window.unlocked_buildings = None
        self.window.recipe_choices = {}
        self.window._load_cache()
        self.assertEqual(self.state(), before)

    def test_malformed_plan_unlocks_rejected_before_any_mutation(self):
        before = self.state()
        document = self.window._fleet_document()
        document["options"]["unlocked_buildings"] = [42]
        document["options"]["external_resources"] = []
        plan = Path(self.temp.name) / "bad.json"
        plan.write_text(json.dumps(document), encoding="utf-8")
        with patch.object(app.filedialog, "askopenfilename", return_value=str(plan)), \
                patch.object(app.messagebox, "showerror") as error:
            self.window._load_fleet()
            error.assert_called_once()
        self.assertEqual(self.state(), before)

    def test_automatic_button_fits_minimum_dialog_width(self):
        self.window.deiconify()
        dialog = self.window._production_options()
        dialog.geometry("900x600")
        dialog.update()
        self.assertTrue(dialog.auto_button.winfo_ismapped())
        self.assertLessEqual(dialog.auto_button.winfo_rootx() + dialog.auto_button.winfo_width(),
                             dialog.winfo_rootx() + dialog.winfo_width())


if __name__ == "__main__":
    unittest.main()
