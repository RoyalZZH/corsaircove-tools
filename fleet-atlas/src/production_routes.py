"""Choose known unlocked local production before manual or external supply.

This is an explicit planning action, not a calculator-time override.  Current
building availability is a separate fact from the 48 production boosters.
"""
from __future__ import annotations

import math


EPS = 1e-8


def _index(rows):
    return dict(rows) if isinstance(rows, dict) else {row["id"]: row for row in rows or []}


def _amounts(value):
    if isinstance(value, list):
        value = {row.get("resource_id", row.get("id")): row.get("amount") for row in value}
    if not isinstance(value, dict) or any(type(amount) not in (int, float) or not math.isfinite(amount) or amount < 0 for amount in value.values()):
        return None
    return {key: amount for key, amount in value.items() if amount > EPS}


def apply_production_preferences(dataset, options):
    """Return path fields and explanations without modifying either argument.

    ``unlocked_buildings=None`` means no complete availability snapshot is known;
    an empty list means that no building is currently unlocked.  The caller can
    pass ``manual_route_resources`` to protect choices made after the last sync.
    Clearing that list explicitly reapplies the automatic recommendation.
    """
    recipes = _index(dataset.get("recipes"))
    buildings = _index(dataset.get("buildings"))
    resources = _index(dataset.get("resources"))
    supplies = _index(dataset.get("supply_routes"))
    choices = dict(options.get("recipe_choices", {}))
    external = set(options.get("external_resources", []))
    supply_choices = dict(options.get("supply_choices", {}))
    before_choices, before_external, before_supplies = dict(choices), set(external), dict(supply_choices)
    result = {"recipe_choices": choices, "external_resources": sorted(external),
              "supply_choices": supply_choices, "changes": [], "recommendations": [], "warnings": []}
    unlocked = options.get("unlocked_buildings")
    if unlocked is None:
        result["warnings"].append("尚未读取建筑解锁状态；已保留当前路径，请先读取运行中游戏的科技。")
        return result
    if not isinstance(unlocked, (list, tuple, set)) or any(not isinstance(item, str) for item in unlocked):
        raise ValueError("建筑解锁状态格式不正确。")
    unlocked = set(unlocked)
    protected = set(options.get("manual_route_resources", []))
    all_candidates, local, manual = {}, {}, {}
    for rid, row in recipes.items():
        if not row.get("enabled", row.get("active", True)):
            continue
        outputs, inputs = _amounts(row.get("outputs")), _amounts(row.get("inputs"))
        cycle = row.get("cycle_seconds")
        if outputs is None or inputs is None or type(cycle) not in (int, float) or not math.isfinite(cycle) or cycle <= 0:
            continue
        for product, amount in outputs.items():
            if amount <= inputs.get(product, 0) + EPS:
                continue
            all_candidates.setdefault(product, []).append(rid)
            if row.get("building_id") in unlocked:
                local.setdefault(product, []).append(rid)
    for product in all_candidates:
        all_candidates[product].sort(key=lambda rid: (not recipes[rid].get("is_default", recipes[rid].get("default", False)), rid))
    for route_id, row in supplies.items():
        cooldown, outputs, inputs = row.get("cooldown_seconds"), _amounts(row.get("outputs")), _amounts(row.get("inputs"))
        if row.get("repeatable") is not True or row.get("selectable") is False or row.get("building_id") not in unlocked:
            continue
        if row.get("conditions_present") and row.get("conditions_verified") is not True:
            continue
        if outputs is None or inputs is None or type(cooldown) not in (int, float) or not math.isfinite(cooldown) or cooldown < 0:
            continue
        # The calculator cannot yet couple manual exchange inputs to production.
        if any(product in all_candidates for product in inputs):
            continue
        for product in outputs:
            manual.setdefault(product, []).append(route_id)

    def previous(product):
        if product in before_external:
            return {"type": "external", "route_id": None}
        if product in before_supplies:
            return {"type": "supply", "route_id": before_supplies[product]}
        candidates = all_candidates.get(product, [])
        return {"type": "recipe", "route_id": before_choices.get(product, candidates[0] if candidates else None)} if candidates else {"type": "external", "route_id": None}

    def available_local(product):
        if product in protected:
            old = previous(product)
            return [old["route_id"]] if old["type"] == "recipe" and old["route_id"] in recipes else []
        return local.get(product, [])

    def dependencies(product, visiting=frozenset()):
        if product in visiting:
            return frozenset([product])
        candidates = available_local(product)
        if not candidates:
            return frozenset([product])
        candidates_leaves = []
        for rid in candidates:
            leaves = frozenset().union(*(dependencies(item, visiting | {product}) for item in (_amounts(recipes[rid].get("inputs")) or {})))
            candidates_leaves.append(leaves)
        return min(candidates_leaves, key=lambda leaves: (len(leaves), tuple(sorted(leaves))))

    def recipe_rank(product, rid):
        row = recipes[rid]
        leaves = frozenset().union(*(dependencies(item, frozenset([product])) for item in (_amounts(row.get("inputs")) or {})))
        building = buildings.get(row.get("building_id"), {})
        is_learned_alternative = bool(building.get("compass_locations")) and len(all_candidates.get(product, [])) > 1
        old = previous(product)
        return (len(leaves), not is_learned_alternative,
                not (old["type"] == "recipe" and old["route_id"] == rid),
                not row.get("is_default", row.get("default", False)), rid)

    products = sorted(set(all_candidates) | set(manual) | set(choices) | set(external) | set(supply_choices))
    selected = {}
    for product in products:
        if product in protected:
            selected[product] = previous(product)
        elif local.get(product):
            selected[product] = {"type": "recipe", "route_id": min(local[product], key=lambda rid: recipe_rank(product, rid))}
        elif manual.get(product):
            selected[product] = {"type": "supply", "route_id": min(manual[product], key=lambda rid: (before_supplies.get(product) != rid, rid))}
        else:
            selected[product] = {"type": "external", "route_id": None}

    def cycle_in_selection():
        complete, active, path = set(), set(), []
        def visit(product):
            if product in active:
                return path[path.index(product):]
            if product in complete:
                return None
            choice = selected.get(product, {})
            if choice.get("type") != "recipe":
                complete.add(product)
                return None
            active.add(product)
            path.append(product)
            for item in (_amounts(recipes.get(choice.get("route_id"), {}).get("inputs")) or {}):
                cycle = visit(item)
                if cycle:
                    return cycle
            path.pop()
            active.remove(product)
            complete.add(product)
            return None
        for product in sorted(selected):
            cycle = visit(product)
            if cycle:
                return cycle
        return None

    cycle_fallbacks = set()
    for _ in range(len(products) + 1):
        cycle = cycle_in_selection()
        if not cycle:
            break
        candidates = sorted(set(cycle) - protected)
        if not candidates:
            result["warnings"].append("手动保留的路径存在原料循环；自动选择未覆盖这些手动设置。")
            break
        product = candidates[-1]
        selected[product] = {"type": "external", "route_id": None}
        cycle_fallbacks.add(product)

    def final_dependencies(product, visiting=frozenset()):
        choice = selected.get(product, {})
        if product in visiting or choice.get("type") != "recipe":
            return {product}
        return set().union(*(final_dependencies(item, visiting | {product}) for item in (_amounts(recipes.get(choice.get("route_id"), {}).get("inputs")) or {})))

    for product in products:
        choice = selected[product]
        if product in protected:
            reason = "保留手动选择。"
        elif choice["type"] == "recipe":
            choices[product] = choice["route_id"]
            external.discard(product)
            supply_choices.pop(product, None)
            leaves = final_dependencies(product)
            reason = "已解锁本地生产；原料链无需外部供给。" if not leaves else "优先已解锁本地生产；其余原料缺口继续计入外部供给。"
        elif choice["type"] == "supply":
            supply_choices[product] = choice["route_id"]
            choices.pop(product, None)
            external.discard(product)
            reason = "无已确认可用的本地生产，采用已解锁且重复规则已核实的手动补给。"
        else:
            external.add(product)
            choices.pop(product, None)
            supply_choices.pop(product, None)
            reason = "原料循环无法确认为自给链，保留外部供给。" if product in cycle_fallbacks else "尚无已确认可用的本地生产或重复补给，保留外部供给。"
        row = recipes.get(choice["route_id"], {}) if choice["type"] == "recipe" else supplies.get(choice["route_id"], {})
        entry = {"resource_id": product, "resource_name": resources.get(product, {}).get("name", product),
                 **choice, "building_id": row.get("building_id"), "reason": reason,
                 "external_dependencies": sorted(final_dependencies(product)),
                 "manual": product in protected}
        result["recommendations"].append(entry)
        if product not in protected and previous(product) != choice:
            result["changes"].append({**entry, "before": previous(product)})
    result["external_resources"] = sorted(external)
    return result
