"""Native fleet controls, real dataset and isolated settings; never touch game state."""
from __future__ import annotations

import copy
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import uuid

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
import app
from fleet_ui import CATEGORIES, FleetGroupedTable


class FleetGroupsUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = json.loads((ROOT / "data" / "dataset.json").read_text(encoding="utf-8"))
        cls.settings_path = app.SETTINGS_PATH
        cls.isolated_settings = ROOT / "tests" / f".unused-fleet-settings-{uuid.uuid4().hex}.json"
        app.SETTINGS_PATH = cls.isolated_settings

    @classmethod
    def tearDownClass(cls):
        app.SETTINGS_PATH = cls.settings_path
        if cls.isolated_settings.exists():
            raise AssertionError("UI checks unexpectedly wrote settings")

    def setUp(self):
        self.window = app.App()
        self.window.withdraw()
        for timer in self.window.tk.call("after", "info"):
            self.window.after_cancel(timer)
        self.errors = []
        self.window.report_callback_exception = lambda _kind, error, _trace: self.errors.append(str(error))
        self.window._accept_dataset(self.data)
        self.table = self.window.ship_table

    def tearDown(self):
        self.window.destroy()
        self.assertEqual(self.errors, [])

    def filtered(self, category="全部类别", ring="全部环位", query=""):
        self.table.category_var.set(category)
        self.table.ring_var.set(ring)
        self.table.query_var.set(query)
        self.table.refresh()
        self.window.update_idletasks()

    def expose(self):
        self.window.attributes("-alpha", 0)
        self.window.deiconify()
        self.window.geometry("1080x720")
        self.window.notebook.select(self.window.calculator)
        self.window.update()

    def test_real_ship_rows_once_with_source_locations_and_hidden_capacity_columns(self):
        expected = {ship["id"] for ship in self.data["ships"] if ship.get("playable")}
        self.assertEqual(set(self.table.visible_ids), expected)
        self.assertEqual(len(self.table.visible_ids), len(expected))
        self.assertEqual(tuple(self.table.tree.cget("columns")), ("tier", "count"))
        self.assertEqual(set(self.window.ship_rows), expected)
        root_names = [self.table.tree.item(node, "text") for node in self.table.tree.get_children()]
        self.assertEqual(root_names[:4], [name for _key, name in CATEGORIES])
        for key in self.table.visible_ids:
            record = self.window.ship_rows[key]
            locations = FleetGroupedTable.locations(record)
            category, _name, ring = locations[0] if locations else ("__unclassified__", "未归类", None)
            self.assertEqual(self.table.tree.parent(key), f"ring:{category}:{ring}")
        for category, _name in CATEGORIES:
            self.assertEqual([self.table.tree.item(node, "text").split("（")[0]
                              for node in self.table.tree.get_children(f"category:{category}")][:5],
                             [f"第 {ring} 环" for ring in range(1, 6)])

    def test_synthetic_ring_filters_initial_and_unknown_do_not_duplicate_or_change_fleet(self):
        data = copy.deepcopy(self.data)
        playable = [ship for ship in data["ships"] if ship.get("playable")]
        for index, ship in enumerate(playable):
            ship["compass_locations"] = []
            ship["availability"] = "unlock_path_unresolved"
            if index < 20:
                category, name = CATEGORIES[index // 5]
                ship["compass_locations"] = [{"category_id": category, "category_name": name, "ring": index % 5 + 1}]
            elif index == 20:
                ship["availability"] = "initial_unlock"
            elif index == 21:
                ship["availability"] = "initial_available"
        playable[0]["compass_locations"].append({"category_id": "Empire", "category_name": "帝国", "ring": 3})
        self.window._accept_dataset(data)
        self.window.fleet = {ship["id"]: index + 1 for index, ship in enumerate(playable)}
        self.window._refresh_ships()
        original = dict(self.window.fleet)
        self.assertEqual(len(self.table.visible_ids), len(playable))
        self.filtered("帝国", "第 3 环")
        self.assertEqual(set(self.table.visible_ids), {playable[0]["id"], playable[7]["id"]})
        self.assertTrue(all(self.table.tree.parent(key) == "ring:Empire:3" for key in self.table.visible_ids))
        self.table.tree.selection_set(playable[0]["id"])
        self.table.describe_selection()
        self.assertIn("恶名 · 第 1 环", self.table.location_var.get())
        self.assertIn("帝国 · 第 3 环", self.table.location_var.get())
        self.table.set_expanded(False)
        self.assertEqual(self.window.fleet, original)
        self.filtered("初始解锁", "无环位")
        self.assertEqual(self.table.visible_ids, [playable[20]["id"]])
        self.filtered("初始可见", "无环位")
        self.assertEqual(self.table.visible_ids, [playable[21]["id"]])
        self.table.tree.selection_set(playable[21]["id"])
        self.table.describe_selection()
        self.assertIn("是否已解锁待核实", self.table.location_var.get())
        self.filtered("未归类", "无环位")
        self.assertEqual(len(self.table.visible_ids), len(playable) - 22)
        self.table.reset_filters()
        self.assertEqual(len(self.table.visible_ids), len(playable))
        self.assertEqual(self.window.fleet, original)

    def test_quantity_edit_and_scopes_ignore_group_nodes(self):
        self.expose()
        group = self.table.tree.get_children()[0]
        self.table.tree.selection_set(group)
        self.window.quantity.set("9")
        with patch.object(app.messagebox, "showinfo") as warning:
            self.window._apply_quantity()
        warning.assert_called_once()
        self.window._edit_ship_count()
        self.assertIsNone(self.window.edit_widget)
        self.assertNotIn(group, self.window.fleet)
        key = self.table.visible_ids[0]
        self.table.tree.see(key)
        self.table.tree.selection_set(key)
        self.window._ship_selected()
        self.window.quantity.set("4")
        self.window._apply_quantity()
        self.assertEqual(self.window.fleet[key], 4)
        self.assertEqual(self.table.tree.set(key, "count"), "4")
        self.window.calculation_scope.set("选中船型：单艘")
        self.assertEqual(self.window._calculation_selection()[0], {key: 1})
        self.window.calculation_scope.set("选中船型：全部数量")
        self.assertEqual(self.window._calculation_selection()[0], {key: 4})
        self.table.tree.see(key)
        self.window.update()
        self.window._edit_ship_count()
        self.assertIsNotNone(self.window.edit_widget)
        editor = self.window.edit_widget
        editor.delete(0, "end")
        editor.insert(0, "6")
        editor.focus_force()
        self.window.update()
        editor.event_generate("<Return>")
        self.window.update()
        self.assertEqual(self.window.fleet[key], 6)
        self.assertIsNone(self.window.edit_widget)

    def test_save_load_and_entire_fleet_keep_ships_hidden_by_filters(self):
        keys = self.table.visible_ids[:3]
        self.window.fleet = dict(zip(keys, (2, 4, 6)))
        self.window._refresh_ships()
        self.filtered(query="a search with no matching ships")
        self.assertEqual(self.table.visible_ids, [])
        self.assertEqual(self.window._calculation_selection()[0], dict(zip(keys, (2, 4, 6))))
        with tempfile.TemporaryDirectory(prefix="fleet-group-save-") as directory:
            target = Path(directory) / "fleet.json"
            with patch.object(app.filedialog, "asksaveasfilename", return_value=str(target)):
                self.window._save_fleet()
            self.window._zero_fleet()
            self.assertEqual(self.window.fleet, {})
            with patch.object(app.filedialog, "askopenfilename", return_value=str(target)), \
                    patch.object(app.messagebox, "showwarning") as warning:
                self.window._load_fleet()
            warning.assert_not_called()
        self.assertEqual(self.window.fleet, dict(zip(keys, (2, 4, 6))))
        self.table.reset_filters()
        for key, count in zip(keys, (2, 4, 6)):
            self.assertEqual(self.table.tree.set(key, "count"), str(count))

    def test_horizontal_small_window_keeps_controls_and_all_result_views_accessible(self):
        self.expose()
        self.assertEqual(str(self.window.calculator_paned.cget("orient")), "horizontal")
        inputs = self.table.master
        result = self.window.result_notebook.master
        self.assertLess(inputs.winfo_rootx() + inputs.winfo_width(), result.winfo_rootx() + 1)
        self.assertGreater(self.table.tree.winfo_height(), 90)
        first = self.table.visible_ids[0]
        self.table.tree.see(first)
        self.window.update()
        bounds = self.table.tree.bbox(first)
        self.assertTrue(bounds)
        self.assertLessEqual(bounds[1] + bounds[3], self.table.tree.winfo_height())
        controls = (self.window.quantity_entry, self.window.efficiency_entry,
                    self.window.scope_box, self.window.production_button, self.window.tech_button,
                    self.window.calculate_button, self.table.category_combo, self.table.ring_combo,
                    self.table.search_entry)
        for widget in controls:
            self.assertTrue(widget.winfo_ismapped(), str(widget))
            self.assertGreaterEqual(widget.winfo_rootx(), inputs.winfo_rootx())
            self.assertLessEqual(widget.winfo_rootx() + widget.winfo_width(), inputs.winfo_rootx() + inputs.winfo_width())
            self.assertLessEqual(widget.winfo_rooty() + widget.winfo_height(), inputs.winfo_rooty() + inputs.winfo_height())
        self.assertEqual(len(self.window.result_selector.cget("values")), 10)
        self.assertIn("造船材料", self.window.result_selector.cget("values"))
        for title, page in self.window.result_pages.items():
            self.window.result_view.set(title)
            self.window.result_selector.event_generate("<<ComboboxSelected>>")
            self.window.update()
            self.assertEqual(self.window.result_notebook.select(), str(page))
            self.assertTrue(page.winfo_ismapped())
        self.window.result_notebook.select(self.window.result_tables["production"].master)
        self.window.update()
        self.assertEqual(self.window.result_view.get(), "生产链与配比")
        for widget in (self.window.result_selector, self.window.export_button):
            self.assertLessEqual(widget.winfo_rootx() + widget.winfo_width(), result.winfo_rootx() + result.winfo_width())
        split = self.window.calculator_paned.sashpos(0) + 15
        self.window.calculator_paned.sashpos(0, split)
        self.window._refresh_ships()
        self.window.notebook.select(self.window.overview)
        self.window.update()
        self.window.notebook.select(self.window.calculator)
        self.window.update()
        self.assertEqual(self.window.calculator_paned.sashpos(0), split)


if __name__ == "__main__":
    unittest.main()
