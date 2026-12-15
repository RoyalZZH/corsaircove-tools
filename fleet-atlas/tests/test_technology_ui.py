"""Independent selection tests and native Tk widget checks; no user settings."""
from __future__ import annotations

import copy
import json
from pathlib import Path
import sys
import threading
import time
import tkinter as tk
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
import app
import technology_ui
from technology_ui import TechnologySelection, show_technology_dialog, UNCLASSIFIED


def fixture():
    records = []
    for identifier, category, category_name, ring, maximum, kind in [
        ("fire", "Notoriety", "恶名", 1, 5, "output_add"),
        ("road", "Empire", "帝国", 3, 3, "network_level"),
        ("glass", "Sea", "航海", 5, 2, "output_add"),
        ("mine", "Wealth", "财富", 2, 4, "deposit_capacity_percent"),
    ]:
        records.append({
            "id": identifier, "name": "测试" + identifier, "max_level": maximum,
            "compass_locations": [{
                "category_id": category, "category_name": category_name,
                "ring": ring, "source": "synthetic-test"}],
            "levels": [{"level": level, "effects": [{
                "kind": kind, "target_ids": ["building"], "value": level,
            }]} for level in range(1, maximum + 1)],
        })
    records.append({"id": "unknown", "name": "恶名一环字样不代表来源",
                    "max_level": 1, "levels": [{"level": 1, "effects": []}],
                    "compass_locations": []})
    records.append({
        "id": "shared", "name": "测试共用科技", "max_level": 2,
        "compass_locations": [
            {"category_id": "Notoriety", "category_name": "恶名", "ring": 2},
            {"category_id": "Sea", "category_name": "航海", "ring": 4}],
        "levels": [{"level": 1, "effects": []}, {"level": 2, "effects": []}],
    })
    return {"technologies": records, "buildings": [{"id": "building", "name": "测试营火"}]}


class TechnologySelectionTests(unittest.TestCase):
    def setUp(self):
        self.data = fixture()
        self.original = {"fire": 2}
        self.model = TechnologySelection(
            self.data["technologies"], self.original, app.App._technology_max,
            lambda record, level: f"测试营火每分钟产出 {level}")

    def test_real_category_order_multiple_locations_and_unknown_stays_unknown(self):
        self.assertEqual(self.model.categories(), [
            ("Notoriety", "恶名"), ("Empire", "帝国"), ("Sea", "航海"),
            ("Wealth", "财富"), (UNCLASSIFIED, "未归类")])
        self.assertIn("shared", self.model.visible(category="Notoriety", ring=2))
        self.assertIn("shared", self.model.visible(category="Sea", ring=4))
        self.assertEqual(self.model.visible(category=UNCLASSIFIED), ["unknown"])
        self.assertNotIn("unknown", self.model.visible(category="Notoriety", ring=1))

    def test_compound_filters_keep_ring_independent_of_bonus_level(self):
        self.model.set_level("fire", 5)
        self.assertEqual(self.model.visible(
            category="Notoriety", ring=1, selection="selected",
            query="测试营火", rate_only=True), ["fire"])
        self.assertNotIn("fire", self.model.visible(category="Notoriety", ring=5))
        self.assertNotIn("road", self.model.visible(rate_only=True))
        self.assertNotIn("mine", self.model.visible(rate_only=True))
        self.assertEqual(self.model.visible(query="没有这个名字"), [])
        self.assertEqual(self.model.chosen(), {"fire": 5})

    def test_global_operations_keep_working_copy_separate(self):
        before = copy.deepcopy(self.data)
        self.model.visible(category="Empire", selection="unselected")
        self.model.set_all(True)
        self.assertEqual(len(self.model.chosen()), 6)
        self.assertEqual(self.model.chosen()["fire"], 5)
        self.assertEqual(self.model.chosen()["glass"], 2)
        self.model.set_all(False)
        self.assertEqual(self.model.chosen(), {})
        self.assertEqual(self.original, {"fire": 2})
        self.assertEqual(self.data, before)

    def test_live_snapshot_replaces_all_levels_atomically_and_rejects_mismatch(self):
        snapshot = {key: 0 for key in self.model.records}
        snapshot["glass"] = 2
        for invalid in ({"glass": 2}, {**snapshot, "extra": 1},
                        {**snapshot, "glass": 3}, {**snapshot, "glass": -1},
                        {**snapshot, "glass": True}, {**snapshot, "glass": 1.0}):
            with self.assertRaises(ValueError):
                self.model.replace_from_snapshot(invalid)
            self.assertEqual(self.model.chosen(), {"fire": 2})
        self.model.replace_from_snapshot(snapshot)
        self.assertEqual(self.model.chosen(), {"glass": 2})
        self.assertEqual(self.original, {"fire": 2})


class TechnologyNativeUiTests(unittest.TestCase):
    def setUp(self):
        try:
            self.owner = tk.Tk()
        except tk.TclError as error:
            self.skipTest(f"Native Tk display unavailable: {error}")
        self.owner.withdraw()
        self.callback_errors = []
        self.owner.report_callback_exception = lambda _kind, error, _trace: (
            self.callback_errors.append(str(error)))
        self.owner.dataset = app.Dataset(fixture())
        self.owner.tech_levels = {"fire": 2}
        self.owner._technology_max = app.App._technology_max
        self.owner._technology_effect = lambda record, level: app.App._technology_effect(
            self.owner, record, level)
        self.calls = {"refresh": 0, "stale": 0}
        self.owner._refresh_tech_button = lambda: self.calls.__setitem__(
            "refresh", self.calls["refresh"] + 1)
        self.owner._mark_result_stale = lambda: self.calls.__setitem__(
            "stale", self.calls["stale"] + 1)

    def tearDown(self):
        self.owner.destroy()
        self.assertEqual(self.callback_errors, [])

    def open_dialog(self):
        dialog = show_technology_dialog(self.owner)
        dialog.withdraw()
        dialog.update_idletasks()
        return dialog

    def finish_read(self, dialog):
        deadline = time.monotonic() + 3
        while dialog._read_pending and time.monotonic() < deadline:
            self.owner.update()
            time.sleep(0.005)
        self.assertFalse(dialog._read_pending, "Read callback did not finish")

    def snapshot(self, **chosen):
        return {"levels": {record["id"]: chosen.get(record["id"], 0)
                           for record in self.owner.dataset.records["technologies"]},
                "read_at": "2026-10-22T11:00:00+00:00", "pid": 123,
                "source": "running_game"}

    def test_live_read_in_background_replaces_hidden_levels_only_on_save(self):
        dialog = self.open_dialog()
        dialog.category_var.set("航海")
        dialog.ring_var.set("第 5 环")
        dialog.apply_filter()
        original_data = copy.deepcopy(self.owner.dataset.raw)
        thread_ids = []

        def reader(data, game_dir=None):
            thread_ids.append(threading.get_ident())
            self.assertEqual(data, original_data)
            return self.snapshot(road=3, glass=2)

        with patch.object(technology_ui, "read_current_technologies", side_effect=reader):
            dialog.read_game_button.invoke()
            self.finish_read(dialog)
        self.assertNotEqual(thread_ids, [threading.get_ident()])
        self.assertEqual(len(thread_ids), 1)
        self.assertEqual(dialog.visible_ids, ["glass"])
        self.assertEqual(dialog.model.chosen(), {"road": 3, "glass": 2})
        self.assertIn("2 / 6", dialog.live_status_var.get())
        self.assertEqual(self.owner.tech_levels, {"fire": 2})
        self.assertEqual(self.owner.dataset.raw, original_data)
        dialog.save_button.invoke()
        self.assertEqual(self.owner.tech_levels, {"road": 3, "glass": 2})
        self.assertEqual(self.calls, {"refresh": 1, "stale": 1})

    def test_live_read_busy_blocks_edits_and_failure_preserves_working_selection(self):
        dialog = self.open_dialog()
        dialog._toggle("glass", True)
        before = dialog.model.chosen()
        release = threading.Event()

        def reader(*_args, **_kwargs):
            release.wait(3)
            raise RuntimeError("尚未进入游戏存档")

        with patch.object(technology_ui, "read_current_technologies", side_effect=reader) as read, \
                patch.object(technology_ui.messagebox, "showerror") as error:
            try:
                dialog.read_game()
                dialog.read_game()
                for button in (dialog.read_game_button, dialog.clear_button,
                               dialog.max_button, dialog.save_button):
                    self.assertIn("disabled", button.state())
                dialog.set_all(False)
                dialog._toggle("fire", False)
                dialog._level("fire", 4)
                dialog.save()
                dialog.query_var.set("测试")
                dialog.apply_filter()
                self.assertTrue(all("disabled" in row["check"].state() for row in dialog.controls.values()))
                self.assertEqual(dialog.model.chosen(), before)
                self.assertEqual(self.calls, {"refresh": 0, "stale": 0})
            finally:
                release.set()
            self.finish_read(dialog)
            self.assertEqual(read.call_count, 1)
            error.assert_called_once()
            self.assertIn("尚未进入", error.call_args.args[1])
        self.assertEqual(dialog.model.chosen(), before)
        self.assertEqual(self.owner.tech_levels, {"fire": 2})
        self.assertNotIn("disabled", dialog.read_game_button.state())
        dialog.cancel()

    def test_live_read_incomplete_snapshot_is_not_partially_applied(self):
        dialog = self.open_dialog()
        with patch.object(technology_ui, "read_current_technologies", return_value={"levels": {"glass": 2}}), \
                patch.object(technology_ui.messagebox, "showerror") as error:
            dialog.read_game()
            self.finish_read(dialog)
            error.assert_called_once()
        self.assertEqual(dialog.model.chosen(), {"fire": 2})
        self.assertIsNone(dialog.last_live_snapshot)
        dialog.cancel()

    def test_cancel_during_live_read_ignores_late_result_without_tk_callback(self):
        dialog = self.open_dialog()
        release, finished = threading.Event(), threading.Event()
        result = self.snapshot(glass=2)

        def reader(*_args, **_kwargs):
            release.wait(3)
            finished.set()
            return result

        with patch.object(technology_ui, "read_current_technologies", side_effect=reader), \
                patch.object(technology_ui.messagebox, "showerror") as error:
            dialog.read_game()
            dialog.cancel_button.invoke()
            self.assertIsNone(dialog._read_poll_id)
            release.set()
            self.assertTrue(finished.wait(2))
            self.owner.update()
            error.assert_not_called()
        self.assertEqual(self.owner.tech_levels, {"fire": 2})
        self.assertEqual(self.calls, {"refresh": 0, "stale": 0})

    def test_second_live_read_with_all_zero_clears_previous_snapshot(self):
        dialog = self.open_dialog()
        with patch.object(technology_ui, "read_current_technologies", side_effect=[
                self.snapshot(glass=2, fire=5), self.snapshot()]):
            dialog.read_game()
            self.finish_read(dialog)
            self.assertEqual(dialog.model.chosen(), {"fire": 5, "glass": 2})
            dialog.read_game()
            self.finish_read(dialog)
        self.assertEqual(dialog.model.chosen(), {})
        self.assertIn("0 / 6", dialog.live_status_var.get())
        dialog.cancel()
        self.assertEqual(self.owner.tech_levels, {"fire": 2})

    def test_native_grouping_filter_hidden_selection_full_clear_and_cancel(self):
        dialog = self.open_dialog()
        self.assertEqual([name for name in dialog.group_labels
                          if name in ("恶名", "帝国", "航海", "财富", "未归类")],
                         ["恶名", "帝国", "航海", "财富", "未归类"])
        dialog.category_var.set("航海")
        dialog.ring_var.set("第 5 环")
        dialog.apply_filter()
        self.assertEqual(dialog.visible_ids, ["glass"])
        dialog.controls["glass"]["check"].invoke()
        dialog.controls["glass"]["level"].set("2")
        dialog.controls["glass"]["combo"].event_generate("<<ComboboxSelected>>")
        self.owner.update()
        dialog.query_var.set("筛选无结果")
        dialog.apply_filter()
        self.assertEqual(dialog.visible_ids, [])
        self.assertEqual(dialog.model.chosen(), {"fire": 2, "glass": 2})
        dialog.max_button.invoke()
        self.assertEqual(len(dialog.model.chosen()), 6)
        self.assertEqual(dialog.model.chosen()["fire"], 5)
        dialog.clear_button.invoke()
        self.assertEqual(dialog.model.chosen(), {})
        dialog.cancel_button.invoke()
        self.assertEqual(self.owner.tech_levels, {"fire": 2})
        self.assertEqual(self.calls, {"refresh": 0, "stale": 0})

    def test_native_save_applies_only_working_copy_and_marks_result_stale(self):
        dialog = self.open_dialog()
        dialog.controls["fire"]["check"].invoke()
        dialog.controls["glass"]["check"].invoke()
        dialog.controls["glass"]["level"].set("2")
        dialog.controls["glass"]["combo"].event_generate("<<ComboboxSelected>>")
        self.owner.update()
        dialog.selection_var.set("已选")
        dialog.apply_filter()
        self.assertEqual(dialog.visible_ids, ["glass"])
        self.assertEqual(self.owner.tech_levels, {"fire": 2})
        dialog.save_button.invoke()
        self.assertEqual(self.owner.tech_levels, {"glass": 2})
        self.assertEqual(self.calls, {"refresh": 1, "stale": 1})

    def test_real_snapshot_grouping_and_building_effect_search(self):
        data = json.loads((ROOT / "data/dataset.json").read_text(encoding="utf-8"))
        self.assertTrue(any(t.get("compass_locations") for t in data["technologies"]),
                        "The bundled snapshot must include source compass classification")
        self.owner.dataset = app.Dataset(data)
        self.owner.tech_levels = {}
        dialog = self.open_dialog()
        self.assertEqual([name for key, name in dialog.model.categories() if key != UNCLASSIFIED],
                         ["恶名", "帝国", "航海", "财富"])
        actual_locations = {(key, category, ring)
                            for key, record in dialog.model.records.items()
                            for category, name, ring in dialog.model.locations(record)}
        for category_id, category_name in dialog.model.categories():
            for ring in (1, 2, 3, 4, 5):
                dialog.category_var.set(category_name)
                dialog.ring_var.set(f"第 {ring} 环")
                dialog.apply_filter()
                expected = {key for key, category, position in actual_locations
                            if category == category_id and position == ring}
                self.assertEqual(set(dialog.visible_ids), expected)
        dialog.category_var.set("全部类别")
        dialog.ring_var.set("全部环位")
        dialog.query_var.set("营火")
        dialog.apply_filter()
        self.assertTrue(dialog.visible_ids)
        self.assertTrue(any("Campfire" in key for key in dialog.visible_ids))
        dialog.cancel()

    def test_native_minimum_window_keeps_controls_inside_and_edits_keep_scroll(self):
        data = json.loads((ROOT / "data/dataset.json").read_text(encoding="utf-8"))
        self.owner.dataset = app.Dataset(data)
        self.owner.tech_levels = {}
        self.owner.geometry("1x1+10+10")
        self.owner.deiconify()
        self.owner.update()
        dialog = self.open_dialog()
        dialog.geometry("900x560")
        dialog.deiconify()
        dialog.update()
        self.assertEqual((dialog.winfo_width(), dialog.winfo_height()), (900, 560))
        left = dialog.canvas.winfo_rootx()
        right = left + dialog.canvas.winfo_width()
        for control in dialog.controls.values():
            for name in ("check", "combo", "effect"):
                widget = control[name]
                self.assertGreaterEqual(widget.winfo_rootx(), left)
                self.assertLessEqual(widget.winfo_rootx() + widget.winfo_width(), right)
        bottom = dialog.winfo_rooty() + dialog.winfo_height()
        for button in (dialog.clear_button, dialog.max_button, dialog.read_game_button,
                       dialog.save_button, dialog.cancel_button):
            self.assertLessEqual(button.winfo_rooty() + button.winfo_height(), bottom)
            self.assertLessEqual(button.winfo_rootx() + button.winfo_width(),
                                 dialog.winfo_rootx() + dialog.winfo_width())
        self.assertLessEqual(dialog.live_status_label.winfo_rooty() + dialog.live_status_label.winfo_height(), bottom)
        key = next(key for key in dialog.visible_ids if dialog.model.maximum[key] >= 2)
        dialog.canvas.yview_moveto(0.65)
        dialog.update_idletasks()
        previous = dialog.canvas.yview()[0]
        self.assertGreater(previous, 0.5)
        dialog.controls[key]["check"].invoke()
        self.assertAlmostEqual(dialog.canvas.yview()[0], previous, delta=0.01)
        dialog.controls[key]["level"].set("2")
        dialog.controls[key]["combo"].event_generate("<<ComboboxSelected>>")
        dialog.update()
        self.assertAlmostEqual(dialog.canvas.yview()[0], previous, delta=0.01)
        dialog.max_button.invoke()
        self.assertAlmostEqual(dialog.canvas.yview()[0], previous, delta=0.01)
        dialog.clear_button.invoke()
        self.assertAlmostEqual(dialog.canvas.yview()[0], previous, delta=0.01)
        dialog.query_var.set("营火")
        dialog.apply_filter()
        self.assertAlmostEqual(dialog.canvas.yview()[0], 0, delta=0.01)
        dialog.cancel()


if __name__ == "__main__":
    unittest.main()
