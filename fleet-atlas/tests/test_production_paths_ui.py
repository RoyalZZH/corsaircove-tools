"""Real-data UI checks. Never read or overwrite the user's settings file."""
from __future__ import annotations

import json
from pathlib import Path
import sys
import unittest
import uuid

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
import app


@unittest.skipUnless((ROOT / "data" / "dataset.json").is_file(), "Requires the bundled game dataset")
class ProductionPathsUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = json.loads((ROOT / "data" / "dataset.json").read_text(encoding="utf-8"))
        cls.original_settings_path = app.SETTINGS_PATH
        cls.unused_settings_path = ROOT / "tests" / f".unused-ui-settings-{uuid.uuid4().hex}.json"
        app.SETTINGS_PATH = cls.unused_settings_path

    @classmethod
    def tearDownClass(cls):
        app.SETTINGS_PATH = cls.original_settings_path
        if cls.unused_settings_path.exists():
            raise AssertionError("UI checks unexpectedly wrote settings")

    def setUp(self):
        try:
            self.window = app.App()
        except app.tk.TclError as error:
            self.skipTest(f"Tk display unavailable: {error}")
        self.window.withdraw()
        for timer in self.window.tk.call("after", "info"):
            self.window.after_cancel(timer)
        self.callback_errors = []
        self.window.report_callback_exception = lambda _kind, value, _trace: self.callback_errors.append(str(value))
        self.window._accept_dataset(self.data)
        self.stew = next(row["id"] for row in self.data["resources"] if row["id"].endswith("DA_Resource_Crew_Stew"))
        self.dialog = None

    def tearDown(self):
        self.window.destroy()
        self.assertEqual(self.callback_errors, [])

    def open_dialog(self):
        self.dialog = self.window._production_options()
        self.dialog.withdraw()
        self.dialog.update_idletasks()
        return self.dialog

    def select_resource(self, resource):
        dialog = self.dialog
        dialog.resource_table.tree.selection_set(resource)
        dialog._resource_selected()
        dialog.update_idletasks()

    def alternatives(self):
        return [row["id"] for row in self.dialog.candidates[self.stew]
                if row["id"] != self.dialog.default_recipe_id(self.stew)]

    def test_stew_lists_real_buildings_and_the_default(self):
        dialog = self.open_dialog()
        self.select_resource(self.stew)
        names = {dialog.route_name(row) for row in dialog.candidates[self.stew]}
        self.assertTrue({"营火", "猎海者烤架", "炖菜厨房"}.issubset(names), names)
        default = dialog.default_recipe_id(self.stew)
        self.assertEqual(dialog.route_name(dialog.recipes[default]), "营火")
        self.assertIn("营火", dialog.route_notice.get())
        self.assertEqual(sum(variable.get() for variable in dialog.path_vars.values()), 1)

    def test_clicks_are_exclusive_and_survive_switching_and_search(self):
        dialog = self.open_dialog()
        self.select_resource(self.stew)
        alternative = self.alternatives()[0]
        dialog.path_buttons[alternative].invoke()
        self.assertEqual(dialog.working_choices[self.stew], alternative)
        self.assertEqual(self.window.recipe_choices, {})
        dialog.path_buttons[alternative].invoke()
        self.assertEqual(sum(variable.get() for variable in dialog.path_vars.values()), 1)
        other = next(resource for resource in dialog.resource_table.tree.get_children() if resource != self.stew)
        self.select_resource(other)
        dialog.search.set("不存在的物资筛选")
        self.assertEqual(dialog.resource_table.tree.get_children(), ())
        dialog.search.set("炖菜")
        self.select_resource(self.stew)
        self.assertEqual(dialog.chosen_recipe_id(self.stew), alternative)
        self.assertTrue(dialog.path_vars[alternative].get())
        self.assertEqual(sum(variable.get() for variable in dialog.path_vars.values()), 1)

    def test_external_supply_pauses_and_restores_the_selected_path(self):
        dialog = self.open_dialog()
        self.select_resource(self.stew)
        alternative = self.alternatives()[0]
        dialog.path_buttons[alternative].invoke()
        dialog.external_check.invoke()
        self.assertIn(self.stew, dialog.working_external)
        self.assertEqual(dialog.working_choices[self.stew], alternative)
        self.assertTrue(all(button.instate(["disabled"]) for button in dialog.path_buttons.values()))
        self.assertIn("暂停", dialog.external_note.cget("text"))
        dialog.external_check.invoke()
        self.assertNotIn(self.stew, dialog.working_external)
        self.assertTrue(dialog.path_vars[alternative].get())
        self.assertTrue(all(not button.instate(["disabled"]) for button in dialog.path_buttons.values()))

    def test_cancel_discards_all_pending_changes(self):
        dialog = self.open_dialog()
        self.select_resource(self.stew)
        dialog.path_buttons[self.alternatives()[0]].invoke()
        dialog.external_check.invoke()
        dialog.cancel_button.invoke()
        self.assertEqual(self.window.recipe_choices, {})
        self.assertEqual(self.window.external_resources, set())

    def test_save_commits_once_and_keeps_existing_document_format(self):
        dialog = self.open_dialog()
        self.select_resource(self.stew)
        alternative = self.alternatives()[0]
        dialog.path_buttons[alternative].invoke()
        dialog.external_check.invoke()
        dialog.save_button.invoke()
        self.assertEqual(self.window.recipe_choices, {self.stew: alternative})
        self.assertEqual(self.window.external_resources, {self.stew})
        document = self.window._fleet_document()
        self.assertEqual(document["options"]["recipe_choices"], {self.stew: alternative})
        self.assertEqual(document["options"]["external_resources"], [self.stew])

    def test_restore_defaults_stays_pending_until_saved(self):
        dialog = self.open_dialog()
        alternative = self.alternatives()[0]
        dialog.destroy()
        self.window.recipe_choices = {self.stew: alternative}
        self.window.external_resources = {self.stew}
        dialog = self.open_dialog()
        self.select_resource(self.stew)
        dialog.reset_button.invoke()
        self.assertEqual(dialog.working_choices, {})
        self.assertEqual(dialog.working_external, set())
        self.assertEqual(self.window.recipe_choices, {self.stew: alternative})
        self.assertEqual(self.window.external_resources, {self.stew})
        dialog.save_button.invoke()
        self.assertEqual(self.window.recipe_choices, {})
        self.assertEqual(self.window.external_resources, set())

    def test_filter_defaults_to_featured_routes_and_all_resources_is_available(self):
        dialog = self.open_dialog()
        visible = dialog.resource_table.tree.get_children()
        self.assertTrue(visible)
        self.assertTrue(all(dialog._featured_resource(resource) for resource in visible))
        dialog.show_all.set(True)
        dialog.refresh_resources()
        self.assertEqual(len(dialog.resource_table.tree.get_children()), len(self.data["resources"]))
        dialog.search.set("猎海者烤架")
        self.assertIn(self.stew, dialog.resource_table.tree.get_children())

    def test_external_supply_and_result_gaps_are_visible_without_show_all(self):
        resources = self.data["resources"]
        supplied, missing = resources[0]["id"], resources[1]["id"]
        self.window.external_resources = {supplied}
        self.window.result = {"base_resources": [{"resource_id": missing, "per_minute": 1}]}
        dialog = self.open_dialog()
        self.assertFalse(dialog.show_all.get())
        visible = dialog.resource_table.tree.get_children()
        self.assertIn(supplied, visible)
        self.assertIn(missing, visible)
        self.assertIn("外部供给", dialog._row_values(supplied)[2])

    def test_search_can_find_single_route_resources_without_show_all(self):
        dialog = self.open_dialog()
        resource = next(key for key, recipes in dialog.candidates.items() if len(recipes) == 1)
        dialog.search.set(app.named(dialog.resources[resource]))
        self.assertIn(resource, dialog.resource_table.tree.get_children())
        self.assertFalse(dialog.show_all.get())

    def add_supply_route(self, *, repeatable=True, resource=None, cooldown=60):
        resource = resource or next(row["id"] for row in self.data["resources"] if row["name"] == "透镜")
        building = self.data["buildings"][0]["id"]
        route = {
            "id": "manual-test-route", "name": "测试补给途径", "building_id": building,
            "inputs": {}, "outputs": {resource: 10}, "repeatable": repeatable,
            "source_kind": "manual_event", "manual_required": True,
            "cooldown_seconds": cooldown,
            "compass_locations": [{"category_name": "财富", "ring": 2}],
        }
        self.window._accept_dataset(dict(self.data, supply_routes=[route]))
        return resource, route

    def test_manual_supply_source_is_featured_and_shows_unlock_cost_and_rate_limit(self):
        resource, route = self.add_supply_route()
        dialog = self.open_dialog()
        self.assertIn(resource, dialog.resource_table.tree.get_children())
        self.select_resource(resource)
        self.assertIn(route["id"], dialog.supply_buttons)
        details = "\n".join(dialog._supply_details(route))
        for text in ("财富", "第 2 环", "每次投入", "每次获得", "需手动操作", "不视为自动工厂"):
            self.assertIn(text, details)
        self.assertNotIn("/Game/", details)
        dialog.search.set("测试补给途径")
        self.assertIn(resource, dialog.resource_table.tree.get_children())

    def test_manual_supply_is_cancel_safe_and_external_toggle_pauses_and_restores(self):
        resource, route = self.add_supply_route()
        self.window.supply_choices = {}
        dialog = self.open_dialog()
        self.select_resource(resource)
        dialog.supply_buttons[route["id"]].invoke()
        self.assertEqual(dialog.working_supply_choices, {resource: route["id"]})
        self.assertEqual(self.window.supply_choices, {})
        dialog.external_check.invoke()
        self.assertTrue(dialog.supply_buttons[route["id"]].instate(["disabled"]))
        self.assertEqual(dialog.working_supply_choices, {resource: route["id"]})
        dialog.external_check.invoke()
        self.assertTrue(dialog.supply_vars[route["id"]].get())
        self.assertFalse(dialog.supply_buttons[route["id"]].instate(["disabled"]))
        dialog.cancel_button.invoke()
        self.assertEqual(self.window.supply_choices, {})
        dialog = self.open_dialog()
        self.select_resource(resource)
        dialog.supply_buttons[route["id"]].invoke()
        dialog.save_button.invoke()
        self.assertEqual(self.window.supply_choices, {resource: route["id"]})
        self.assertEqual(self.window.external_resources, set())

    def test_one_time_or_unverified_manual_sources_remain_reference_only(self):
        for repeatable in (False, None):
            with self.subTest(repeatable=repeatable):
                resource, route = self.add_supply_route(repeatable=repeatable)
                dialog = self.open_dialog()
                self.select_resource(resource)
                self.assertTrue(dialog.supply_buttons[route["id"]].instate(["disabled"]))
                dialog.supply_buttons[route["id"]].invoke()
                self.assertEqual(dialog.working_supply_choices, {})
                self.assertIn("仅作来源参考", "\n".join(dialog._supply_details(route)))
                dialog.destroy()

    def test_unknown_or_invalid_cooldown_cannot_enable_sustained_supply(self):
        resource, route = self.add_supply_route(cooldown=None)
        dialog = self.open_dialog()
        self.select_resource(resource)
        self.assertTrue(dialog.supply_buttons[route["id"]].instate(["disabled"]))
        dialog.supply_buttons[route["id"]].invoke()
        self.assertEqual(dialog.working_supply_choices, {})
        self.assertIn("冷却：未确认", "\n".join(dialog._supply_details(route)))
        for cooldown in (None, float("nan"), float("inf"), -1, True):
            with self.subTest(cooldown=cooldown):
                self.assertFalse(dialog._supply_selectable(dict(route, cooldown_seconds=cooldown)))
        for cooldown in (0, 60, 2400.0):
            self.assertTrue(dialog._supply_selectable(dict(route, cooldown_seconds=cooldown)))

    def test_manual_and_production_sources_are_exclusive_and_can_return_to_default(self):
        resource, route = self.add_supply_route(resource=self.stew)
        dialog = self.open_dialog()
        self.select_resource(resource)
        dialog.supply_buttons[route["id"]].invoke()
        self.assertTrue(dialog.supply_vars[route["id"]].get())
        self.assertFalse(any(variable.get() for variable in dialog.path_vars.values()))
        default = dialog.default_recipe_id(resource)
        dialog.path_buttons[default].invoke()
        self.assertEqual(dialog.working_supply_choices, {})
        self.assertTrue(dialog.path_vars[default].get())
        self.assertFalse(dialog.supply_vars[route["id"]].get())
        dialog.supply_buttons[route["id"]].invoke()
        dialog.supply_buttons[route["id"]].invoke()
        self.assertEqual(dialog.working_supply_choices, {})
        self.assertTrue(dialog.path_vars[default].get())

    def test_manual_sources_show_shared_event_cooldown(self):
        resource, route = self.add_supply_route()
        route["cooldown_group_id"] = "event-test-group"
        route["cooldown_seconds"] = 2400
        other_resource = next(row["id"] for row in self.data["resources"] if row["name"] == "烟草")
        alternative = dict(route, id="manual-test-alternative", name="测试第二途径", outputs={other_resource: 10})
        self.window._accept_dataset(dict(self.data, supply_routes=[route, alternative]))
        dialog = self.open_dialog()
        self.select_resource(resource)
        details = "\n".join(dialog._supply_details(route))
        self.assertIn("2,400 游戏秒", details)
        self.assertIn("共享冷却", details)
        self.assertIn("透镜", details)
        self.assertIn("烟草", details)
        self.assertIn("每次只能选择一项", details)
        self.assertNotIn("event-test-group", details)

    def test_real_raid_goods_show_compass_exchange_sources_without_assumed_repeatability(self):
        dialog = self.open_dialog()
        for name in ("透镜", "烟草", "葡萄酒"):
            resource = next(row["id"] for row in self.data["resources"] if row["name"] == name)
            with self.subTest(resource=name):
                self.assertIn(resource, dialog.resource_table.tree.get_children())
                self.select_resource(resource)
                self.assertTrue(dialog.supply_candidates[resource])
                for route in dialog.supply_candidates[resource]:
                    self.assertEqual(route["outputs"][resource], 200)
                    self.assertEqual(sum(route["inputs"].values()), 50)
                    details = "\n".join(dialog._supply_details(route))
                    self.assertIn("财富", details)
                    self.assertIn("每次投入", details)
                    self.assertIn("每次获得", details)
                    self.assertIn("不能证明可反复兑换", details)
                    self.assertIn("仅作来源参考", details)
                    self.assertNotIn("/Game/", details)
                    self.assertTrue(dialog.supply_buttons[route["id"]].instate(["disabled"]))
                    dialog.supply_buttons[route["id"]].invoke()
                    self.assertEqual(dialog.working_supply_choices, {})

    def test_cards_show_base_rates_inputs_workers_and_technology_without_asset_ids(self):
        dialog = self.open_dialog()
        self.select_resource(self.stew)
        for recipe in dialog.candidates[self.stew]:
            details = "\n".join(dialog._path_details(recipe, self.stew))
            self.assertIn("基础产出", details)
            self.assertIn("游戏分钟", details)
            self.assertIn("原料", details)
            self.assertIn("工人", details)
            self.assertIn("相关科技", details)
            self.assertNotIn("/Game/", details)
        campfire = dialog.recipes[dialog.default_recipe_id(self.stew)]
        self.assertIn("16 / 游戏分钟", "\n".join(dialog._path_details(campfire, self.stew)))

    def test_small_window_controls_fit_and_paths_remain_scrollable(self):
        # Transparent test windows permit native layout without covering the user.
        self.window.attributes("-alpha", 0.0)
        self.window.geometry("1080x720+0+0")
        self.window.deiconify()
        self.window.update()
        dialog = self.window._production_options()
        self.dialog = dialog
        dialog.attributes("-alpha", 0.0)
        dialog.geometry("900x600+0+0")
        dialog.deiconify()
        dialog.update()
        for button in (dialog.save_button, dialog.cancel_button, dialog.reset_button):
            self.assertGreater(button.master.winfo_width(), 1)
            self.assertGreaterEqual(button.winfo_x(), 0)
            self.assertLessEqual(button.winfo_x() + button.winfo_width(), button.master.winfo_width() + 1)
        self.select_resource(self.stew)
        dialog.update_idletasks()
        self.assertTrue(dialog.canvas.cget("yscrollcommand"))
        self.assertTrue(dialog.canvas.bbox("all"))
        for label in dialog.wrapping_labels:
            self.assertLessEqual(int(label.cget("wraplength")), max(180, dialog.canvas.winfo_width()))


if __name__ == "__main__":
    unittest.main()
