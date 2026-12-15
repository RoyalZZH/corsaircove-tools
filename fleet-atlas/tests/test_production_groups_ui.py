"""Native Tk checks for grouped production results, isolated from user settings."""
from __future__ import annotations

import copy
import csv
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
from calculator import calculate_fleet


@unittest.skipUnless((ROOT / "data" / "dataset.json").is_file(), "Requires the bundled game dataset")
class ProductionGroupsUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = json.loads((ROOT / "data" / "dataset.json").read_text(encoding="utf-8"))
        cls.catalogue = cls.data["menu_categories"]
        cls.fleet = {ship["id"]: 1 for ship in cls.data["ships"] if ship.get("playable")}
        # One complete fleet solve, including independent final-demand chains.
        cls.result = calculate_fleet(cls.data, cls.fleet, {})
        cls.original_settings_path = app.SETTINGS_PATH
        cls.unused_settings_path = ROOT / "tests" / f".unused-groups-settings-{uuid.uuid4().hex}.json"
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
        self.window.result = self.result
        self.window._render_result(self.result, self.fleet, {}, "整个舰队")
        self.table = self.window.result_tables["production"]

    def tearDown(self):
        self.window.destroy()  # Deliberately bypass App._close() and settings writes.
        self.assertEqual(self.callback_errors, [])

    def leaves(self):
        return [child for group in self.table.tree.get_children()
                for child in self.table.tree.get_children(group)]

    def filter_to(self, name):
        self.table.category_filter.set(name)
        self.table.category_combo.event_generate("<<ComboboxSelected>>")
        self.window.update_idletasks()

    def production_export(self):
        return next((headers, rows) for title, headers, rows in self.window.export_tables
                    if title == "生产链与配比")

    def synthetic_entries(self):
        community = next(row for row in self.catalogue if row["name"] == "社区")
        materials = next(row for row in self.catalogue if row["name"] == "材料")
        food = next(row for row in self.catalogue if row["name"] == "食物")

        def entry(name, count, workers, categories, rate=3):
            return {
                "values": (name, name + "物资", rate, count - 0.25, count, workers, "原料 × 1"),
                "record": {"recipe_id": name},
                "categories": categories,
            }

        return [
            entry("食物建筑乙", 7, 14, [food]),
            entry("跨类建筑", 3, 6, [materials, community, materials]),
            entry("食物建筑甲", 2, 4, [food], rate=11),
            entry("未知归属建筑", 4, 8, []),
        ]

    def test_real_fleet_ledger_is_preserved_and_groups_follow_game_order(self):
        before = copy.deepcopy(self.result)
        self.assertEqual(len(self.fleet), 30)
        self.assertEqual(self.result["status"], "ok", self.result.get("warnings"))
        expected = {row["recipe_id"]: row for row in self.result["buildings"]}
        actual = {self.table.entry_nodes[node]["record"]["recipe_id"]:
                  self.table.entry_nodes[node]["record"] for node in self.leaves()}
        self.assertEqual(actual, expected)
        self.assertEqual(len(self.leaves()), len(expected))
        group_names = [self.table.tree.item(node, "text") for node in self.table.tree.get_children()]
        expected_names = [category["name"] for category in self.catalogue if any(
            entry["category_id"] == category["id"] for entry in self.table.entries)]
        self.assertEqual(group_names, expected_names)
        self.assertTrue(all(self.table.tree.item(node, "open") for node in self.table.tree.get_children()))
        self.assertEqual(
            sum(float(self.table.tree.set(node, "rounded")) for node in self.table.tree.get_children()),
            sum(row["count"] for row in self.result["buildings"]),
        )
        self.assertEqual(
            sum(float(self.table.tree.set(node, "workers")) for node in self.table.tree.get_children()),
            self.result["total_workers"],
        )
        self.assertIn(f"{app.display(sum(row['count'] for row in self.result['buildings']))} 座生产建筑",
                      self.window.result_summary.get())
        self.window._render_result(self.result, self.fleet, {})
        self.assertEqual(self.result, before)
        for key in ("demand", "ships", "raw", "base", "costs", "workers", "support"):
            self.assertIs(type(self.window.result_tables[key]), app.Table)

    def test_category_filter_and_collapse_keep_the_complete_export(self):
        headers, exported = copy.deepcopy(self.production_export())
        chosen = next(category for category in self.catalogue
                      if category["id"] in self.table.group_nodes)
        self.filter_to(chosen["name"])
        visible = self.leaves()
        self.assertGreater(len(visible), 0)
        self.assertLess(len(visible), len(self.result["buildings"]))
        self.assertEqual(len(self.table.tree.get_children()), 1)
        self.table.set_expanded(False)
        self.assertFalse(self.table.tree.item(self.table.tree.get_children()[0], "open"))
        self.assertEqual(self.production_export(), (headers, exported))
        self.assertEqual(len(self.table.export_rows()), len(self.result["buildings"]))
        self.filter_to("全部")
        self.assertEqual(len(self.leaves()), len(self.result["buildings"]))
        self.table.set_expanded(True)
        self.assertTrue(all(self.table.tree.item(node, "open") for node in self.table.tree.get_children()))

    def test_csv_exports_all_categories_while_one_category_is_visible(self):
        first_group = next(iter(self.table.group_nodes))
        self.filter_to(self.table.categories[first_group]["name"])
        self.table.set_expanded(False)
        with tempfile.TemporaryDirectory(prefix="fleet-groups-") as directory:
            target = Path(directory) / "fleet.csv"
            with patch.object(app.filedialog, "asksaveasfilename", return_value=str(target)):
                self.window._export_csv()
            with target.open(encoding="utf-8-sig", newline="") as stream:
                rows = list(csv.reader(stream))
        offset = rows.index(["生产链与配比"])
        self.assertEqual(rows[offset + 1][0], "类别")
        production_rows = []
        for row in rows[offset + 2:]:
            if not row:
                break
            production_rows.append(row)
        self.assertEqual(len(production_rows), len(self.result["buildings"]))
        self.assertEqual(sum(float(row[5]) for row in production_rows),
                         sum(row["count"] for row in self.result["buildings"]))
        self.assertEqual({row[0] for row in production_rows},
                         {self.table.categories[entry["category_id"]]["name"] for entry in self.table.entries})
        self.assertGreater(len(production_rows), len(self.leaves()))

    def test_multiple_memberships_use_first_menu_order_once_and_unknown_is_explicit(self):
        self.table.populate_production(self.synthetic_entries(), list(reversed(self.catalogue)))
        cross = next(entry for entry in self.table.entries if entry["record"]["recipe_id"] == "跨类建筑")
        self.assertEqual([category["name"] for category in cross["categories"]], ["社区", "材料"])
        self.assertEqual(len(self.leaves()), 4)
        self.assertEqual([self.table.tree.item(node, "text") for node in self.table.tree.get_children()],
                         ["社区", "食物", "未归类"])
        self.assertEqual(len(self.table.export_rows()), 4)
        self.table.tree.selection_set(f"entry:{cross['index']}")
        self.table._selection_changed()
        self.assertIn("其他菜单归属：材料", self.table.detail_note.get())
        self.assertIn("仅在主类别计一次", self.table.detail_note.get())
        self.assertEqual(self.window._production_memberships({"category": "食物", "name": "厨房"}), [])
        self.assertEqual(self.table.export_rows()[-1][0], "未归类")

    def test_group_subtotals_only_add_buildings_and_workers(self):
        self.table.populate_production(self.synthetic_entries(), self.catalogue)
        food_id = next(row["id"] for row in self.catalogue if row["name"] == "食物")
        group = self.table.group_nodes[food_id]
        self.assertEqual(self.table.tree.set(group, "rounded"), "9")
        self.assertEqual(self.table.tree.set(group, "workers"), "18")
        for field in ("resource", "rate", "theory", "inputs"):
            self.assertEqual(self.table.tree.set(group, field), "")
        child_values = [self.table.tree.set(node, "rate") for node in self.table.tree.get_children(group)]
        self.assertEqual(child_values, ["3", "11"])

    def test_sort_changes_only_children_and_preserves_missing_values(self):
        entries = self.synthetic_entries()
        missing = copy.deepcopy(entries[0])
        missing["record"]["recipe_id"] = "数量待确认"
        missing["values"] = ("数量待确认", "物资", 1, None, None, None, "")
        entries.append(missing)
        self.table.populate_production(entries, self.catalogue)
        root_order = self.table.tree.get_children()
        food_id = next(row["id"] for row in self.catalogue if row["name"] == "食物")
        self.table.sort_by("rounded")
        self.assertEqual(self.table.tree.get_children(), root_order)
        group = self.table.group_nodes[food_id]
        self.assertEqual([self.table.tree.set(node, "rounded") for node in self.table.tree.get_children(group)],
                         ["2", "7", app.display(None)])
        self.table.sort_by("rounded")
        self.assertEqual([self.table.tree.set(node, "rounded") for node in self.table.tree.get_children(group)],
                         ["7", "2", app.display(None)])
        self.assertEqual(self.table.tree.get_children(), root_order)
        self.assertEqual(len(self.table.export_rows()), 5)
        self.assertIn("部分未知", self.table.tree.set(group, "rounded"))

    def test_empty_real_category_filter_and_new_result_reset(self):
        self.table.populate_production(self.synthetic_entries(), self.catalogue)
        self.assertTrue(all(row["name"] in self.table.category_combo.cget("values") for row in self.catalogue))
        self.filter_to("船只")
        self.assertEqual(self.table.tree.get_children(), ())
        self.assertIn("显示 0 / 4", self.table.visible_summary.get())
        self.assertEqual(len(self.table.export_rows()), 4)
        self.filter_to("全部")
        self.table.set_expanded(False)
        self.table.populate_production(self.synthetic_entries(), self.catalogue)
        self.assertTrue(all(self.table.tree.item(node, "open") for node in self.table.tree.get_children()))

    def test_detail_shows_secondary_categories_and_full_original_values(self):
        self.table.populate_production(self.synthetic_entries(), self.catalogue)
        entry = next(entry for entry in self.table.entries if entry["record"]["recipe_id"] == "跨类建筑")
        with patch.object(self.window, "_text_window") as detail:
            self.window._show_production_detail(entry)
        title, text = detail.call_args.args
        self.assertIn("跨类建筑", title)
        self.assertIn("主类别：社区", text)
        self.assertIn("其他菜单归属：材料", text)
        self.assertIn("建筑数\n3", text)
        self.assertIn("投入 / 分钟\n原料 × 1", text)

    def test_group_controls_fit_the_minimum_window(self):
        self.window.attributes("-alpha", 0)
        self.window.deiconify()
        self.window.geometry("1080x720")
        self.window.notebook.select(self.window.calculator)
        self.window.result_notebook.select(self.table.master)
        self.window.update()
        self.assertGreater(self.table.tree.winfo_width(), 500)
        first_group = self.table.tree.get_children()[0]
        first_leaf = self.table.tree.get_children(first_group)[0]
        leaf_box = self.table.tree.bbox(first_leaf)
        self.assertTrue(leaf_box, "At least one complete production row must be visible")
        self.assertLessEqual(leaf_box[1] + leaf_box[3], self.table.tree.winfo_height())
        ship_box = self.window.ship_table.tree.bbox(self.window.ship_table.tree.get_children()[0])
        self.assertTrue(ship_box, "At least one complete ship row must remain visible")
        self.assertLessEqual(ship_box[1] + ship_box[3], self.window.ship_table.tree.winfo_height())
        inputs = self.window.ship_table.master
        for frame in inputs.winfo_children():
            if frame is self.window.ship_table:
                continue
            for widget in frame.winfo_children():
                self.assertTrue(widget.winfo_ismapped(), str(widget))
                self.assertGreaterEqual(widget.winfo_rootx(), inputs.winfo_rootx())
                self.assertLessEqual(widget.winfo_rootx() + widget.winfo_width(),
                                     inputs.winfo_rootx() + inputs.winfo_width())
                self.assertLessEqual(widget.winfo_rooty() + widget.winfo_height(),
                                     inputs.winfo_rooty() + inputs.winfo_height())
        self.assertTrue(self.window.export_button.winfo_ismapped())
        self.assertLessEqual(self.window.export_button.winfo_rooty() + self.window.export_button.winfo_height(),
                             self.window.winfo_rooty() + self.window.winfo_height())
        toolbar = self.table.category_combo.master
        for widget in toolbar.winfo_children():
            self.assertGreater(widget.winfo_width(), 1)
            self.assertGreaterEqual(widget.winfo_x(), 0)
            self.assertLessEqual(widget.winfo_x() + widget.winfo_width(), toolbar.winfo_width())
        self.assertLessEqual(self.table.winfo_rooty() + self.table.winfo_height(),
                             self.window.winfo_rooty() + self.window.winfo_height())
        # Subsequent rendering, filtering and tab switches must not reset a
        # user's chosen split; the automatic adjustment only runs once.
        chosen_split = self.window.calculator_paned.sashpos(0) + 25
        self.window.calculator_paned.sashpos(0, chosen_split)
        self.window._render_result(self.result, self.fleet, {})
        self.filter_to("全部")
        self.window.notebook.select(self.window.overview)
        self.window.update()
        self.window.notebook.select(self.window.calculator)
        self.window.update()
        self.assertEqual(self.window.calculator_paned.sashpos(0), chosen_split)

    def chain_view(self):
        self.table.view_mode.set("按生产链")
        self.table.view_combo.event_generate("<<ComboboxSelected>>")
        self.window.update_idletasks()

    def test_visible_columns_omit_rate_theory_and_workers_but_details_retain_them(self):
        self.assertEqual(tuple(self.table.tree.cget("displaycolumns")), ("building", "resource", "rounded", "inputs"))
        entry = self.table.entries[0]
        with patch.object(self.window, "_text_window") as detail:
            self.window._show_production_detail(entry)
        text = detail.call_args.args[1]
        for label in ("目标产量 / 分钟", "理论建筑数", "满编工人"):
            self.assertIn(label, text)
        headers, _rows = self.production_export()
        self.assertIn("理论建筑数", headers)

    def test_real_chain_view_is_complete_and_switching_never_recalculates(self):
        self.assertGreater(len(self.result["production_chains"]), 1)
        before = copy.deepcopy(self.result)
        exports = copy.deepcopy(self.window.export_tables)
        expected_rows = sum(len(chain["buildings"]) for chain in self.result["production_chains"])
        with patch.object(app, "compute_fleet", side_effect=AssertionError("View switch must not calculate")):
            self.chain_view()
            self.assertEqual(len(self.table.chain_nodes), len(self.result["production_chains"]))
            self.assertEqual(len(self.table.entry_nodes), expected_rows)
            total_by_recipe = {}
            for entry in self.table.entry_nodes.values():
                record = entry["record"]
                total_by_recipe[record["recipe_id"]] = total_by_recipe.get(record["recipe_id"], 0) + record["count"]
            self.assertEqual(total_by_recipe, {item["recipe_id"]: item["count"] for item in self.result["buildings"]})
            first_leaf = next(iter(self.table.entry_nodes))
            entry = self.table.entry_nodes[first_leaf]
            with patch.object(self.window, "_text_window") as detail:
                self.window._show_production_detail(entry)
            self.assertIn("所属生产链：" + entry["chain"]["resource_name"], detail.call_args.args[1])
            self.table.view_mode.set("按总数")
            self.table.refresh()
        self.assertEqual(len(self.table.entry_nodes), len(self.result["buildings"]))
        self.assertEqual(self.result, before)
        self.assertEqual(self.window.export_tables, exports)

    def test_chain_ignores_hidden_category_filter_and_preserves_full_csv(self):
        category = self.table.chain_entries[0]["categories"][0]["name"]
        self.filter_to(category)
        self.chain_view()
        initial_exports = copy.deepcopy(self.window.export_tables)
        initial_chain_rows = self.table.export_chain_rows()
        self.assertTrue(self.table.entry_nodes)
        self.assertEqual(len(self.table.entry_nodes), len(self.table.chain_entries))
        self.assertEqual(self.table.category_filter.get(), category)
        self.assertFalse(self.table.category_combo.winfo_ismapped())
        self.assertFalse(self.table.category_label.winfo_ismapped())
        roots = self.table.tree.get_children()
        self.table.sort_by("rounded")
        self.assertEqual(self.table.tree.get_children(), roots)
        self.table.set_expanded(False)
        self.assertFalse(any(self.table.tree.item(node, "open") for node in self.table.group_nodes.values()))
        self.assertEqual(self.window.export_tables, initial_exports)
        self.assertEqual(len(self.table.export_chain_rows()), len(initial_chain_rows))
        with tempfile.TemporaryDirectory(prefix="fleet-chain-export-") as directory:
            target = Path(directory) / "chains.csv"
            with patch.object(app.filedialog, "asksaveasfilename", return_value=str(target)):
                self.window._export_csv()
            with target.open(encoding="utf-8-sig", newline="") as stream:
                rows = list(csv.reader(stream))
        offset = rows.index(["生产链建筑明细"])
        actual = []
        for row in rows[offset + 2:]:
            if not row:
                break
            actual.append(row)
        self.assertEqual(len(actual), len(initial_chain_rows))
        self.assertEqual(sum(float(row[7]) for row in actual), sum(row["count"] for row in self.result["buildings"]))
        self.assertIn(["生产链概览"], rows)
        self.table.view_mode.set("按总数")
        self.table.refresh()
        self.assertEqual(self.table.category_filter.get(), category)
        self.assertTrue(all(entry["categories"][0]["name"] == category for entry in self.table.entry_nodes.values()))

    def test_external_only_chain_retains_root_without_fictitious_buildings(self):
        empty_chain = {"resource_id": "external-item", "resource_name": "外部试验物资", "per_minute": 12.5,
                       "buildings": [], "base_resources": [{"resource_id": "external-item", "per_minute": 12.5}],
                       "workers": [], "total_workers": 0, "entries": [], "external_text": "外部试验物资 × 12.5"}
        self.table.populate_production([], self.catalogue, [empty_chain])
        self.chain_view()
        self.assertEqual(len(self.table.chain_nodes), 1)
        self.assertFalse(self.table.entry_nodes)
        self.assertFalse(self.table.chain_entries)
        root = self.table.tree.get_children()[0]
        self.assertEqual(self.table.tree.item(root, "text"), "外部试验物资")
        self.assertIn("无本地生产建筑", self.table.tree.set(root, "building"))
        self.assertEqual(self.table.tree.set(root, "rounded"), "0")
        self.table.tree.selection_set(root)
        self.table._selection_changed()
        self.assertIn("12.5", self.table.detail_note.get())
        self.assertEqual(self.table.export_chain_rows(), [])
        summary = self.table.export_chain_summaries()[0]
        self.assertEqual(summary[:3], ("外部试验物资", 12.5, 0))
        self.assertIn("外部试验物资 × 12.5", summary)
        self.filter_to("材料")
        self.assertEqual(len(self.table.chain_nodes), 1, "Hidden total-view filters must not remove external chains")
        self.assertEqual(len(self.table.export_chain_summaries()), 1)
        self.filter_to("全部")
        self.assertEqual(len(self.table.chain_nodes), 1)

    def test_chain_mode_controls_and_first_leaf_fit_minimum_window(self):
        self.window.attributes("-alpha", 0)
        self.window.deiconify()
        self.window.geometry("1080x720")
        self.window.notebook.select(self.window.calculator)
        self.window.result_notebook.select(self.table.master)
        self.chain_view()
        self.window.update()
        first_leaf = next(iter(self.table.entry_nodes))
        self.table.tree.see(first_leaf)
        self.window.update()
        leaf_box = self.table.tree.bbox(first_leaf)
        self.assertTrue(leaf_box)
        self.assertLessEqual(leaf_box[1] + leaf_box[3], self.table.tree.winfo_height())
        self.assertFalse(self.table.category_combo.winfo_ismapped())
        for widget in (self.table.view_combo, self.table.relation_legend, self.window.export_button):
            self.assertTrue(widget.winfo_ismapped())
            self.assertLessEqual(widget.winfo_rootx() + widget.winfo_width(), self.window.winfo_rootx() + self.window.winfo_width())

    def relation_entry(self, name, inputs, outputs):
        category = next(row for row in self.catalogue if row["name"] == "材料")
        return {"values": (name, name + "产物", 1, 1, 1, 2, "投入"), "categories": [category],
                "record": {"recipe_id": name, "building_id": name, "count": 1, "inputs": inputs, "outputs": outputs}}

    def select_production(self, node):
        self.table.tree.selection_set(node)
        self.table._selection_changed()

    def node_by_recipe(self, recipe, chain=None):
        return next(node for node, entry in self.table.entry_nodes.items()
                    if entry["record"]["recipe_id"] == recipe and (chain is None or entry.get("chain_id") == chain))

    def test_direct_highlights_include_coproducts_but_not_transitive_or_zero_flows(self):
        entries = [self.relation_entry("原料厂", {}, {"raw": 1}),
                   self.relation_entry("加工厂", {"raw": 1}, {"part": 1, "coproduct": 2}),
                   self.relation_entry("装配厂", {"part": 1}, {"finished": 1}),
                   self.relation_entry("包装厂", {"finished": 1}, {"packed": 1}),
                   self.relation_entry("副产利用厂", {"coproduct": 1}, {"recycled": 1}),
                   self.relation_entry("停产厂", {"part": 0, "coproduct": -2}, {"raw": 0}),
                   self.relation_entry("无流量厂", {"part": None}, {"raw": 1e-10})]
        self.table.populate_production(entries, self.catalogue)
        selected = self.node_by_recipe("加工厂")
        self.select_production(selected)
        expected_up = {self.node_by_recipe("原料厂")}
        expected_down = {self.node_by_recipe("装配厂"), self.node_by_recipe("副产利用厂")}
        self.assertEqual(self.table.related_nodes, {"upstream": expected_up, "downstream": expected_down, "both": set()})
        for node in expected_up:
            self.assertEqual(tuple(self.table.tree.item(node, "tags")), ("relation_upstream",))
        for node in expected_down:
            self.assertEqual(tuple(self.table.tree.item(node, "tags")), ("relation_downstream",))
        self.assertNotIn(selected, self.table.relation_base_tags)
        self.assertFalse(any(tag.startswith("relation_") for tag in self.table.tree.item(self.node_by_recipe("包装厂"), "tags")))
        self.select_production(self.node_by_recipe("原料厂"))
        self.assertEqual(self.table.related_nodes["downstream"], {selected})
        self.assertEqual(self.table.related_nodes["upstream"], set())

    def test_cycle_highlight_is_explicit_and_group_selection_restores_original_tags(self):
        self.table.populate_production([self.relation_entry("甲", {"b": 1}, {"a": 1}),
                                        self.relation_entry("乙", {"a": 1}, {"b": 1})], self.catalogue)
        original = {node: tuple(self.table.tree.item(node, "tags")) for node in self.table.entry_nodes}
        node_a, node_b = self.node_by_recipe("甲"), self.node_by_recipe("乙")
        self.select_production(node_a)
        self.assertEqual(self.table.related_nodes["both"], {node_b})
        self.assertEqual(tuple(self.table.tree.item(node_b, "tags")), ("relation_both",))
        self.assertIn("互相供料，以浅蓝显示", self.table.detail_note.get())
        self.assertEqual(str(self.table.tree.tag_configure("relation_both", "background")), self.table.RELATION_COLORS["upstream"])
        self.select_production(self.table.tree.get_children()[0])
        self.assertFalse(any(self.table.related_nodes.values()))
        self.assertEqual({node: tuple(self.table.tree.item(node, "tags")) for node in self.table.entry_nodes}, original)
        self.assertIn("group", self.table.tree.item(self.table.tree.get_children()[0], "tags"))

    def test_chain_scope_and_total_edges_do_not_share_coproducts_between_chains(self):
        source = self.relation_entry("原料厂", {}, {"raw": 1, "spare": 1})
        main = self.relation_entry("主加工", {"raw": 1}, {"main": 1})
        alternate = self.relation_entry("替代原料厂", {}, {"spare": 1})
        other = self.relation_entry("另一加工", {"spare": 1}, {"other": 1})
        chains = [{"resource_id": "main", "resource_name": "主产品", "per_minute": 1, "entries": [source, main]},
                  {"resource_id": "other", "resource_name": "另一产品", "per_minute": 1, "entries": [alternate, other]},
                  {"resource_id": "second-main", "resource_name": "第二主产品", "per_minute": 1, "entries": [source, main]}]
        self.table.populate_production([source, main, alternate, other], self.catalogue, chains)
        self.select_production(self.node_by_recipe("原料厂"))
        self.assertEqual(self.table.related_nodes["downstream"], {self.node_by_recipe("主加工")})
        self.select_production(self.node_by_recipe("另一加工"))
        self.assertEqual(self.table.related_nodes["upstream"], {self.node_by_recipe("替代原料厂")})
        self.chain_view()
        self.select_production(self.node_by_recipe("主加工", "main"))
        self.assertEqual(self.table.related_nodes["upstream"], {self.node_by_recipe("原料厂", "main")})
        self.assertFalse(self.table.related_nodes["downstream"])
        self.assertNotIn(self.node_by_recipe("原料厂", "second-main"), self.table.relation_base_tags)
        self.select_production(self.table.tree.get_children()[0])
        self.assertFalse(any(self.table.related_nodes.values()))

    def test_filter_sort_clear_selection_and_new_result_remove_old_highlights(self):
        entries = [self.relation_entry("原料厂", {}, {"raw": 1}), self.relation_entry("加工厂", {"raw": 1}, {"part": 1})]
        self.table.populate_production(entries, self.catalogue)
        exported = self.table.export_rows()
        self.select_production(self.node_by_recipe("加工厂"))
        self.assertTrue(self.table.relation_base_tags)
        self.table.tree.selection_remove(*self.table.tree.selection())
        self.table._selection_changed()
        self.assertFalse(self.table.relation_base_tags)
        self.select_production(self.node_by_recipe("加工厂"))
        self.table.sort_by("building")
        self.assertFalse(any(self.table.related_nodes.values()))
        self.select_production(self.node_by_recipe("加工厂"))
        self.filter_to("食物")
        self.assertFalse(self.table.relation_base_tags)
        self.filter_to("全部")
        self.select_production(self.node_by_recipe("加工厂"))
        self.table.populate_production(entries, self.catalogue)
        self.assertFalse(self.table.relation_base_tags)
        self.assertFalse(any(tag.startswith("relation_") for node in self.table.entry_nodes for tag in self.table.tree.item(node, "tags")))
        self.assertEqual(sorted(self.table.export_rows()), sorted(exported))

    def test_relation_amounts_reject_invalid_rates_and_use_all_actual_outputs(self):
        record = {"outputs": {"real": 2, "zero": 0, "negative": -1, "missing": None,
                              "nan": float("nan"), "infinity": float("inf"), "bool": True, "tiny": 1e-10}}
        self.assertEqual(self.table._positive_resources(record, "outputs"), {"real"})
        self.assertEqual(self.table._positive_resources({"outputs": [{"resource_id": "co", "amount": 2}, {"resource_id": "zero", "amount": 0}]}, "outputs"), {"co"})
        self.assertEqual(self.table._positive_resources({}, "inputs"), set())
        self.assertNotEqual(app.ttk.Style(self.window).lookup("Production.Treeview", "background", ("selected",)), self.table.RELATION_COLORS["upstream"])

    def single_chain(self, entries, product="finished"):
        chain = {"resource_id": product, "resource_name": "最终产品", "per_minute": 1,
                 "entries": entries, "buildings": [entry["record"] for entry in entries]}
        self.table.populate_production(entries, self.catalogue, [chain])
        self.chain_view()
        return self.table.tree.get_children()[0]

    def resource_node(self, resource):
        return next(node for node, data in self.table.resource_nodes.items() if data["resource_id"] == resource)

    def test_chain_resource_dependencies_replace_game_menu_subgroups(self):
        self.chain_view()
        root = next(node for node, chain in self.table.chain_nodes.items() if "FancyClothing" in chain["resource_id"])
        child_labels = [self.table.tree.item(node, "text") for node in self.table.tree.get_children(root)]
        fabric_id = next(item["resource_id"] for item in self.table.chain_nodes[root]["buildings"]
                         if item["resource_id"].endswith("_Fabric"))
        fabric_label = self.window.dataset.label(fabric_id)
        self.assertIn(fabric_label, child_labels)
        self.assertIn("珍珠", child_labels)
        self.assertFalse(set(child_labels) & {category["name"] for category in self.catalogue})
        fabric = next(node for node in self.table.tree.get_children(root) if self.table.tree.item(node, "text") == fabric_label)
        self.assertTrue(any("WoodenAwl" in self.table.resource_nodes.get(node, {}).get("resource_id", "")
                            for node in self.table.tree.get_children(fabric)))
        self.assertTrue(all(not self.table.tree.get_children(node) for node in self.table.entry_nodes))
        self.assertEqual(self.table.tree.heading("#0", "text"), "最终物品 / 中间品")
        self.assertNotIn("游戏分类排列", self.table.detail_note.get())

    def test_branching_shared_material_has_one_building_leaf_and_reference(self):
        entries = [self.relation_entry("成品厂", {"left": 1, "right": 1}, {"finished": 1}),
                   self.relation_entry("左加工厂", {"common": 1}, {"left": 1}),
                   self.relation_entry("右加工厂", {"common": 1}, {"right": 1}),
                   self.relation_entry("共同原料厂", {}, {"common": 2})]
        root = self.single_chain(entries)
        left, right, common = (self.resource_node(resource) for resource in ("left", "right", "common"))
        self.assertEqual(self.table.tree.parent(left), root)
        self.assertEqual(self.table.tree.parent(right), root)
        self.assertEqual(self.table.tree.parent(common), left)
        reference = next(node for node, item in self.table.reference_nodes.items() if item["resource_id"] == "common")
        self.assertEqual(self.table.tree.parent(reference), right)
        self.assertEqual(self.table.reference_nodes[reference]["target"], common)
        self.assertEqual(self.table.tree.set(reference, "rounded"), "")
        self.assertEqual(len(self.table.entry_nodes), 4)
        self.assertEqual(self.table.tree.set(root, "rounded"), "4")
        self.assertEqual(len(self.table.export_chain_rows()), 4)
        self.table.set_expanded(False)
        with patch.object(self.table.tree, "identify_row", return_value=reference):
            self.table._open_detail(type("Event", (), {"y": 0})())
        self.assertEqual(self.table.tree.selection(), (common,))
        self.assertTrue(self.table.tree.item(root, "open"))
        self.assertTrue(self.table.tree.item(left, "open"))

    def test_coproduct_producer_is_only_counted_and_exported_once(self):
        entries = [self.relation_entry("装配厂", {"part": 1, "spare": 1}, {"finished": 1}),
                   self.relation_entry("联合工厂", {"raw": 1}, {"part": 1, "spare": 1}),
                   self.relation_entry("原料厂", {}, {"raw": 1})]
        self.single_chain(entries)
        joint = self.node_by_recipe("联合工厂")
        reference = next(node for node, item in self.table.reference_nodes.items() if item["target"] == joint)
        self.assertIn("建筑引用", self.table.tree.item(reference, "text"))
        self.assertEqual(len(self.table.entry_nodes), 3)
        self.assertEqual(len(self.table.export_chain_rows()), 3)
        self.assertEqual(sum(entry["record"]["count"] for entry in self.table.entry_nodes.values()), 3)
        self.select_production(joint)
        self.assertEqual(self.table.related_nodes["downstream"], {self.node_by_recipe("装配厂")})
        self.assertEqual(self.table.related_nodes["upstream"], {self.node_by_recipe("原料厂")})
        with patch.object(self.table.tree, "identify_row", return_value=reference):
            self.table._open_detail(type("Event", (), {"y": 0})())
        self.assertEqual(self.table.tree.selection(), (joint,))

    def test_cycle_and_external_material_are_finite_without_extra_buildings(self):
        entries = [self.relation_entry("甲厂", {"b": 1, "imported": 1}, {"a": 2}),
                   self.relation_entry("乙厂", {"a": 1}, {"b": 2})]
        root = self.single_chain(entries, "a")
        self.assertEqual(len(self.table.entry_nodes), 2)
        self.assertEqual(len(self.table.reference_nodes), 1)
        ref = next(iter(self.table.reference_nodes))
        self.assertTrue(self.table.reference_nodes[ref]["cycle"])
        self.assertEqual(self.table.reference_nodes[ref]["target"], root)
        imported = self.resource_node("imported")
        self.assertTrue(self.table.resource_nodes[imported]["external"])
        self.assertIn("外部供给", self.table.tree.set(imported, "building"))
        self.assertEqual(self.table.tree.get_children(imported), ())
        self.assertEqual(self.table.tree.set(imported, "rounded"), "0")
        self.table.tree.item(self.resource_node("b"), open=False)
        self.table.sort_by("building")
        self.assertFalse(self.table.tree.item(self.resource_node("b"), "open"))
        self.assertEqual(len(self.table.export_chain_rows()), 2)

    def test_disconnected_legacy_rows_remain_visible_once(self):
        connected = self.relation_entry("主厂", {}, {"finished": 1})
        unrelated = self.relation_entry("独立产物厂", {"outside": 1}, {"other": 1})
        missing = self.relation_entry("旧数据厂", {}, {})
        self.single_chain([connected, unrelated, missing])
        self.assertEqual({entry["record"]["recipe_id"] for entry in self.table.entry_nodes.values()},
                         {"主厂", "独立产物厂", "旧数据厂"})
        self.assertEqual(len(self.table.export_chain_rows()), 3)
        self.assertTrue(all(not self.table.tree.get_children(node) for node in self.table.entry_nodes))

    def test_downstream_fill_and_legend_are_light_purple_in_both_views(self):
        entries = [self.relation_entry("上游厂", {}, {"part": 1}),
                   self.relation_entry("下游厂", {"part": 1}, {"finished": 1})]
        self.single_chain(entries)
        for mode in ("按生产链", "按总数"):
            self.table.view_mode.set(mode)
            self.table.refresh()
            self.select_production(self.node_by_recipe("上游厂"))
            downstream = self.node_by_recipe("下游厂")
            self.assertIn("relation_downstream", self.table.tree.item(downstream, "tags"))
            self.assertEqual(str(self.table.tree.tag_configure("relation_downstream", "background")), "#eee2fa")
            self.assertEqual(str(self.table.tree.tag_configure("relation_upstream", "background")), "#dceeff")
        labels = [str(child.cget("text")) for child in self.table.relation_legend.winfo_children()]
        self.assertTrue(any("产品去向（浅紫）" in label for label in labels))


if __name__ == "__main__":
    unittest.main()
