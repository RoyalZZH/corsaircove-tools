"""Portable desktop entry point and optional offline command-line operations."""
from __future__ import annotations

import argparse
import json
import math
import os
from pathlib import Path
import sys
import traceback


def app_root():
    return Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parents[1]


def save_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".pending")
    try:
        with temp.open("w", encoding="utf-8") as handle:
            json.dump(value, handle, ensure_ascii=False, indent=2, allow_nan=False)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp, path)
    finally:
        if temp.exists():
            temp.unlink()


def chain_totals_match(result):
    """Check integer building totals against the independent chain ledgers."""
    totals = {row["recipe_id"]: row["count"] for row in result.get("buildings", [])}
    by_chain = {}
    for chain in result.get("production_chains", []):
        for row in chain["buildings"]:
            by_chain[row["recipe_id"]] = by_chain.get(row["recipe_id"], 0) + row["count"]
    return bool(result.get("production_chains")) and totals == by_chain


def ship_construction_matches(dataset, fleet, result):
    """Independently add phase-aggregated source costs, never production rates."""
    sources = {ship["id"]: ship for ship in dataset["ships"]}
    total = {}
    expected_ships = {}
    for sid, count in fleet.items():
        if not count:
            continue
        source = sources[sid].get("construction")
        if not isinstance(source, dict):
            return False
        each = {rid: float(amount) for rid, amount in source.items() if amount > 1e-8}
        group = {rid: amount * count for rid, amount in each.items()}
        expected_ships[sid] = (each, group)
        for rid, amount in group.items():
            total[rid] = total.get(rid, 0) + amount

    def costs(rows):
        if any("per_minute" in row for row in rows):
            return None
        return {row["resource_id"]: row["amount"] for row in rows}

    if costs(result.get("ship_construction_costs", [])) != total:
        return False
    actual_ships = {row["id"]: row for row in result["ships"]}
    if set(expected_ships) != set(actual_ships):
        return False
    return all(costs(actual_ships[sid].get("per_ship_construction_costs", [])) == each
               and costs(actual_ships[sid].get("construction_costs", [])) == group
               for sid, (each, group) in expected_ships.items())


def production_balance_matches(result):
    """Include shipyard production targets while keeping population demand separate."""
    balance = {}
    for row in result.get("base_resources", []):
        balance[row["resource_id"]] = balance.get(row["resource_id"], 0) + row["per_minute"]
    for building in result.get("buildings", []):
        for field, sign in (("outputs", 1), ("inputs", -1)):
            for rid, amount in building[field].items():
                balance[rid] = balance.get(rid, 0) + sign * amount
    for rows in (result.get("production_demands", result.get("demands", [])), result.get("surplus", [])):
        for row in rows:
            balance[row["resource_id"]] = balance.get(row["resource_id"], 0) - row["per_minute"]
    return all(abs(amount) < 1e-5 for amount in balance.values())


def ship_material_floors_match(result):
    chains = {row["resource_id"]: row for row in result.get("production_chains", [])}
    all_targets = result.get("ship_material_targets", [])
    cost_ids = {row["resource_id"] for row in result.get("ship_construction_costs", [])}
    if {row["resource_id"] for row in all_targets} != cost_ids or len(all_targets) != len(cost_ids):
        return False
    targets = [row for row in all_targets
               if row.get("enabled") and row.get("source_kind") == "production"]
    for target in targets:
        chain = chains.get(target["resource_id"])
        if not chain or chain["per_minute"] + 1e-7 < target["production_floor_per_minute"]:
            return False
        building = next((row for row in chain["buildings"] if row["recipe_id"] == target["recipe_id"]), None)
        if not building or building["theoretical"] + 1e-7 < 1 or building["count"] < 1:
            return False
    return True


def check_production_highlights(window, table, result, *, chain_view):
    """Exercise native selection events against independently derived flow edges."""
    def positive(row, field):
        return {key for key, value in row.get(field, {}).items()
                if isinstance(value, (int, float)) and math.isfinite(value) and value > 1e-8}

    edges_by_chain = {}
    aggregate_edges = set()
    for chain in result["production_chains"]:
        edges = set()
        for source in chain["buildings"]:
            for target in chain["buildings"]:
                if (source["recipe_id"] != target["recipe_id"]
                        and positive(source, "outputs") & positive(target, "inputs")):
                    edges.add((source["recipe_id"], target["recipe_id"]))
        edges_by_chain[chain["resource_id"]] = edges
        aggregate_edges.update(edges)
    checks = {"selections": 0, "upstream_marks": 0, "downstream_marks": 0,
              "both_marks": 0, "all_passed": True}
    relation_tags = {"relation_upstream", "relation_downstream", "relation_both"}
    for node, entry in table.entry_nodes.items():
        table.tree.selection_set(node)
        window.update()
        recipe = entry["record"]["recipe_id"]
        chain_id = (entry.get("chain") or {}).get("resource_id")
        edges = edges_by_chain.get(chain_id, set()) if chain_view else aggregate_edges
        for other_node, other in table.entry_nodes.items():
            other_recipe = other["record"]["recipe_id"]
            same_scope = not chain_view or (other.get("chain") or {}).get("resource_id") == chain_id
            upstream = other_node != node and same_scope and (other_recipe, recipe) in edges
            downstream = other_node != node and same_scope and (recipe, other_recipe) in edges
            expected = ({"relation_both"} if upstream and downstream else
                        {"relation_upstream"} if upstream else
                        {"relation_downstream"} if downstream else set())
            actual = relation_tags.intersection(table.tree.item(other_node, "tags"))
            if actual != expected:
                raise RuntimeError(f"Production relation highlight mismatch: {node} -> {other_node}: {actual} != {expected}")
            checks["upstream_marks"] += int(upstream)
            checks["downstream_marks"] += int(downstream)
            checks["both_marks"] += int(upstream and downstream)
        checks["selections"] += 1
    group = next(iter(table.group_nodes.values()))
    table.tree.selection_set(group)
    window.update()
    checks["group_selection_clears_colors"] = all(
        not relation_tags.intersection(table.tree.item(node, "tags")) for node in table.entry_nodes)
    checks["all_passed"] = bool(checks["selections"] and checks["upstream_marks"]
                                and checks["downstream_marks"] and checks["group_selection_clears_colors"])
    return checks


def main():
    parser = argparse.ArgumentParser(description="纵横密湾离线图鉴与舰队产业计算器")
    parser.add_argument("--refresh", metavar="GAME_DIR", help="从本机游戏目录重新提取数据")
    parser.add_argument("--verify", action="store_true", help="核对离线数据并计算每种可用船")
    parser.add_argument("--gui-check", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--read-technology", action="store_true", help="只读获取运行中游戏的当前建筑科技并输出 JSON")
    parser.add_argument("--live-tech-gui-check", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--data", help="读取指定数据快照")
    parser.add_argument("--output", help="JSON 输出文件")
    args = parser.parse_args()
    if args.live_tech_gui_check:
        import time
        from app import App
        import technology_ui
        window = App()
        window.withdraw()
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline and not window.ship_rows:
            window.update()
            time.sleep(0.02)
        before = dict(window.tech_levels)
        before_options = window._calculation_options()
        errors = []
        showerror = technology_ui.messagebox.showerror
        technology_ui.messagebox.showerror = lambda title, detail, **_kwargs: errors.append(str(detail))
        try:
            dialog = technology_ui.show_technology_dialog(window)
            dialog.withdraw()
            dialog.read_game_button.invoke()
            deadline = time.monotonic() + 60
            while dialog._read_pending and time.monotonic() < deadline:
                window.update()
                time.sleep(0.02)
            snapshot = dialog.last_live_snapshot
            pending_preserved = window.tech_levels == before and window._calculation_options() == before_options
            applied = dict(dialog.model.chosen())
            complete = bool(snapshot and set(snapshot["levels"]) == set(dialog.model.records))
            success = bool(complete and not errors and not dialog._read_pending and pending_preserved)
            if success:
                dialog.save_button.invoke()
                success = (window.tech_levels == applied and
                           window.unlocked_buildings == set(snapshot.get("unlocked_buildings", [])))
                recommendations = window.route_recommendations
                local_choices = [row for row in recommendations if row["type"] == "recipe"]
                routes_applied = bool(local_choices) and all(
                    row["building_id"] in window.unlocked_buildings
                    and window.recipe_choices.get(row["resource_id"]) == row["route_id"]
                    and row["resource_id"] not in window.external_resources
                    and row["resource_id"] not in window.supply_choices
                    for row in local_choices)
                from calculator import calculate_fleet
                fleet = {ship["id"]: 1 for ship in window.dataset.records["ships"] if ship.get("playable")}
                calculation = calculate_fleet(window.dataset.raw, fleet, window._calculation_options())
                automatic = {"routes_applied": routes_applied, "local_routes": len(local_choices),
                             "unlocked_building_count": len(window.unlocked_buildings),
                             "calculation_status": calculation["status"],
                             "building_totals_match_chains": chain_totals_match(calculation),
                             "ship_construction_matches_source": ship_construction_matches(window.dataset.raw, fleet, calculation),
                             "production_balance_matches": production_balance_matches(calculation),
                             "ship_material_floors_match": ship_material_floors_match(calculation),
                             "recipe_choices": window.recipe_choices,
                             "external_resources": sorted(window.external_resources)}
                success = (success and routes_applied and calculation["status"] == "ok"
                           and automatic["building_totals_match_chains"]
                           and automatic["ship_construction_matches_source"]
                           and automatic["production_balance_matches"]
                           and automatic["ship_material_floors_match"])
            else:
                automatic = None
                dialog.cancel()
            report = {"passed": success, "title": window.title(), "read_via_button": True,
                      "source": "running_game", "settings_written": False,
                      "working_copy_preserved_until_save": pending_preserved,
                      "full_snapshot": complete, "applied_levels": applied,
                      "automatic_production": automatic,
                      "snapshot": snapshot, "errors": errors}
        finally:
            technology_ui.messagebox.showerror = showerror
            window.destroy()
        save_json(args.output or app_root()/"verification-live-technology-gui.json", report)
        return 0 if report["passed"] else 1
    if args.read_technology:
        from live_technology import read_current_technologies
        path = Path(args.data) if args.data else app_root()/"data"/"dataset.json"
        if not path.exists() and getattr(sys, "frozen", False):
            path = Path(sys._MEIPASS)/"data"/"dataset.json"
        dataset = json.loads(path.read_text(encoding="utf-8-sig"))
        snapshot = read_current_technologies(dataset)
        save_json(args.output or app_root()/"current-technology.json", snapshot)
        return 0
    if args.gui_check:
        from app import App
        import time
        window = App()
        window.withdraw()
        deadline = time.monotonic()+10
        while time.monotonic() < deadline:
            window.update()
            if window.ship_rows:
                break
            time.sleep(0.02)
        report = {"window_created":bool(window.winfo_exists()),
                  "title":window.title(), "default_ships":len(window.ship_rows),
                  "categories":{k:len(v) for k,v in window.dataset.records.items()},
                  "cache_path":str(window.loaded_cache_path)}
        report["calculator_layout"] = str(window.calculator_paned.cget("orient"))
        report["fleet_columns"] = list(window.ship_table.tree.cget("columns"))
        report["fleet_rows_complete"] = len(window.ship_table.visible_ids) == len(window.ship_rows)
        report["ship_production_default_enabled"] = bool(window.include_ship_production.get())
        report["fleet_groups"] = [
            {"category": window.ship_table.tree.item(node, "text"),
             "rings": [window.ship_table.tree.item(child, "text")
                       for child in window.ship_table.tree.get_children(node)]}
            for node in window.ship_table.tree.get_children("")]
        report["result_views"] = list(window.result_selector.cget("values"))
        report["supply_route_count"] = len(window.dataset.raw.get("supply_routes", []))
        window._production_options()
        window.update()
        dialogs = [child for child in window.winfo_children()
                   if child.winfo_class() == "Toplevel"]
        report["production_routes_dialogs"] = [child.title() for child in dialogs]
        report["production_routes_dialog_created"] = bool(dialogs)
        report["automatic_production_button"] = any(hasattr(child, "auto_button") for child in dialogs)
        supply_cards = set()
        disabled_supply_cards = set()
        for dialog in dialogs:
            for resource in dialog.supply_candidates:
                if not dialog.resource_table.tree.exists(resource):
                    raise RuntimeError("A manual supply resource is hidden from the default route list.")
                dialog.resource_table.tree.selection_set(resource)
                dialog._resource_selected()
                window.update()
                supply_cards.update(dialog.supply_buttons)
                disabled_supply_cards.update(identifier for identifier, button in dialog.supply_buttons.items()
                                             if "disabled" in button.state())
        report["manual_supply_cards_visible"] = len(supply_cards)
        report["manual_supply_cards_disabled"] = len(disabled_supply_cards)
        report["manual_supply_cards_complete"] = len(supply_cards) == report["supply_route_count"]
        for dialog in dialogs:
            dialog.destroy()
        window._technology_options()
        window.update()
        dialogs = [child for child in window.winfo_children()
                   if child.winfo_class() == "Toplevel"]
        report["technology_dialogs"] = [child.title() for child in dialogs]
        report["technology_dialog_created"] = bool(dialogs)
        report["technology_live_read_button"] = any(hasattr(child, "read_game_button") for child in dialogs)
        report["technology_categories"] = sorted({
            location["category_name"]
            for technology in window.dataset.records["technologies"]
            for location in technology.get("compass_locations", [])
        })
        for dialog in dialogs:
            dialog.destroy()
        from calculator import calculate_fleet
        fleet = {ship["id"]: 1 for ship in window.dataset.records["ships"]
                 if ship.get("playable")}
        result = calculate_fleet(window.dataset.raw, fleet, {})
        if result["status"] != "ok":
            raise RuntimeError("GUI verification fleet calculation failed.")
        window.result = result
        window._render_result(result, fleet, {})
        window.update()
        production_tree = window.result_tables["production"].tree
        groups = production_tree.get_children("")
        report["production_groups"] = [
            {"title": production_tree.item(group, "text"),
             "rows": len(production_tree.get_children(group))}
            for group in groups
        ]
        report["production_rows"] = sum(group["rows"] for group in report["production_groups"])
        report["production_rows_complete"] = report["production_rows"] == len(result["buildings"])
        report["production_category_options"] = list(
            window.result_tables["production"].category_combo.cget("values"))
        table = window.result_tables["production"]
        report["production_display_columns"] = list(table.tree.cget("displaycolumns"))
        report["production_view_options"] = list(table.view_combo.cget("values"))
        report["highlights_totals"] = check_production_highlights(window, table, result, chain_view=False)
        table.view_mode.set("按生产链")
        table.refresh()
        window.update()
        report["production_chain_count"] = len(table.chain_nodes)
        report["production_chain_leaf_rows"] = len(table.entry_nodes)
        report["production_intermediate_nodes"] = len(table.resource_nodes)
        report["production_reference_nodes"] = len(table.reference_nodes)
        report["production_chain_category_filter_hidden"] = not bool(table.category_combo.winfo_manager())
        report["production_chain_heading"] = str(table.tree.heading("#0", "text"))
        report["production_upstream_color"] = str(table.tree.tag_configure("relation_upstream", "background"))
        report["production_downstream_color"] = str(table.tree.tag_configure("relation_downstream", "background"))
        report["production_chains_complete"] = (
            len(table.chain_nodes) == len(result["production_chains"])
            and len(table.entry_nodes) == sum(len(chain["buildings"]) for chain in result["production_chains"]))
        report["chain_csv_complete"] = len(table.export_chain_rows()) == report["production_chain_leaf_rows"]
        report["building_totals_match_chains"] = chain_totals_match(result)
        report["ship_construction_matches_source"] = ship_construction_matches(window.dataset.raw, fleet, result)
        report["production_balance_matches"] = production_balance_matches(result)
        report["ship_material_floors_match"] = ship_material_floors_match(result)
        report["ship_material_target_count"] = len(result.get("ship_material_targets", []))
        material_tree = window.result_tables["ship_costs"].tree
        material_rows = [material_tree.item(node, "values") for node in material_tree.get_children()]
        loki = {row[2]: float(str(row[3]).replace(",", "")) for row in material_rows if row[0] == "洛基号"}
        report["loki_single_ship_materials"] = loki
        report["loki_materials_complete"] = loki == {"木板": 175, "绳索": 175, "船帆": 150,
                                                   "零件": 150, "钢炼": 75, "铜灯": 75}
        actual_totals = {row[2]: float(str(row[4]).replace(",", ""))
                         for row in material_rows if row[0] == "舰队合计"}
        expected_totals = {row["resource_name"]: row["amount"] for row in result["ship_construction_costs"]}
        report["ship_material_totals_displayed"] = actual_totals == expected_totals
        report["ship_material_rows"] = len(material_rows)
        report["ship_materials_exported"] = any(title == "造船材料" for title, _columns, _rows in window.export_tables)
        cost_tree = window.result_tables["costs"].tree
        report["construction_cost_columns"] = list(cost_tree.cget("columns"))
        report["construction_cost_display_sums_match"] = all(
            abs(float(str(values[1]).replace(",", "")) + float(str(values[2]).replace(",", ""))
                - float(str(values[3]).replace(",", ""))) < 1e-5
            for values in (cost_tree.item(node, "values") for node in cost_tree.get_children()))
        report["calculation_method"] = result.get("calculation_method")
        report["highlights_chains"] = check_production_highlights(window, table, result, chain_view=True)
        table.view_mode.set("按总数")
        table.refresh()
        report["totals_view_restored"] = len(table.entry_nodes) == len(result["buildings"])
        window.destroy()
        save_json(args.output or app_root()/"verification-gui.json",report)
        return 0 if (report["window_created"] and report["default_ships"]
                     and report["production_routes_dialog_created"]
                     and report["automatic_production_button"]
                     and report["technology_dialog_created"]
                     and report["technology_live_read_button"]
                     and report["calculator_layout"] == "horizontal"
                     and report["fleet_rows_complete"]
                     and report["ship_production_default_enabled"]
                     and report["manual_supply_cards_complete"]
                     and "crew" not in report["fleet_columns"]
                     and "total" not in report["fleet_columns"]
                     and not {"rate", "theory", "workers"}.intersection(report["production_display_columns"])
                     and report["production_chains_complete"]
                     and report["production_intermediate_nodes"] > 0
                     and report["production_chain_category_filter_hidden"]
                     and report["production_chain_heading"] == "最终物品 / 中间品"
                     and report["production_upstream_color"] == "#dceeff"
                     and report["production_downstream_color"] == "#eee2fa"
                     and report["chain_csv_complete"]
                     and report["building_totals_match_chains"]
                     and report["ship_construction_matches_source"]
                     and report["production_balance_matches"]
                     and report["ship_material_floors_match"]
                     and report["loki_materials_complete"]
                     and report["ship_material_totals_displayed"]
                     and report["ship_materials_exported"]
                     and report["construction_cost_display_sums_match"]
                     and {"industry", "ships", "amount"}.issubset(report["construction_cost_columns"])
                     and report["totals_view_restored"]
                     and report["highlights_totals"]["all_passed"]
                     and report["highlights_chains"]["all_passed"]
                     and report["production_rows_complete"]) else 1
    if args.refresh:
        from data_import import import_game_data
        dataset = import_game_data(args.refresh)
        path = args.output or app_root() / "data" / "dataset.json"
        save_json(path, dataset)
        return 0
    if args.verify:
        from calculator import calculate_fleet
        path = Path(args.data) if args.data else app_root() / "data" / "dataset.json"
        if not path.exists() and getattr(sys, "frozen", False):
            path = Path(sys._MEIPASS) / "data" / "dataset.json"
        dataset = json.loads(path.read_text(encoding="utf-8-sig"))
        checks = []
        all_max = {t["id"]: t.get("max_level", 1) for t in dataset.get("technologies", [])
                   if t.get("supported", True)}
        for ship in dataset.get("ships", []):
            if (ship.get("playable") is False or ship.get("is_player_ship") is False
                    or ship.get("calculable") is False):
                continue
            for technology in ({}, all_max):
                result = calculate_fleet(dataset, {ship["id"]: 1}, {"tech_levels": technology})
                checks.append({"ship": ship.get("name", ship["id"]),
                               "technology": "full" if technology else "none",
                               "status": result["status"],
                               "crew": result.get("total_crew"),
                               "workers": result.get("total_workers"),
                               "buildings": sum(b["count"] for b in result.get("buildings", [])),
                               "chain_count": len(result.get("production_chains", [])),
                               "building_totals_match_chains": chain_totals_match(result),
                               "ship_construction_matches_source": ship_construction_matches(dataset, {ship["id"]: 1}, result),
                               "production_balance_matches": production_balance_matches(result),
                               "ship_material_floors_match": ship_material_floors_match(result),
                               "warnings": result.get("warnings", [])})
        report = {"counts": {k: len(dataset.get(k, [])) for k in
                            ("resources", "recipes", "buildings", "pirates", "ships", "technologies")},
                  "checks": checks, "all_passed": bool(checks) and all(
                      c["status"] == "ok" and c["building_totals_match_chains"]
                      and c["ship_construction_matches_source"] and c["production_balance_matches"]
                      and c["ship_material_floors_match"] for c in checks)}
        save_json(args.output or app_root() / "verification-runtime.json", report)
        return 0 if report["all_passed"] else 1
    from app import main as gui_main
    gui_main()
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception:
        detail = traceback.format_exc()
        path = app_root() / "startup-error.log"
        try:
            path.write_text(detail, encoding="utf-8")
        except OSError:
            pass
        if sys.stderr:
            sys.stderr.write(detail)
        if getattr(sys, "frozen", False) and not any(
                flag in sys.argv for flag in ("--verify", "--refresh", "--gui-check", "--read-technology", "--live-tech-gui-check")):
            import ctypes
            ctypes.windll.user32.MessageBoxW(
                None, f"程序遇到错误。详细信息已记录在：\n{path}\n\n{detail[-900:]}",
                "纵横密湾 · 舰队与产业图鉴", 0x10)
        raise SystemExit(1)
