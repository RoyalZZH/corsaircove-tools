"""Offline fleet and production calculator.

The input is the normalized, source-labelled dataset returned by extractor.py.
Unknown game values remain unknown: this module does not invent crew, rates,
workers, or technology effects. All flow units are items per in-game minute.
"""
from __future__ import annotations

from collections import defaultdict
import copy
import math

EPS = 1e-8


class CalculationError(ValueError):
    """A missing or inconsistent source value prevents a complete result."""


def _number(value, label, *, nonnegative=True):
    if isinstance(value, bool) or value is None:
        raise CalculationError(f"{label}没有已确认的数值。")
    try:
        value = float(value)
    except (TypeError, ValueError):
        raise CalculationError(f"{label}不是有效数值。") from None
    if not math.isfinite(value) or (nonnegative and value < 0):
        raise CalculationError(f"{label}超出有效范围。")
    return value


def _index(rows):
    if isinstance(rows, dict):
        return {str(k): v for k, v in rows.items()}
    return {str(r["id"]): r for r in (rows or [])}


def _field(obj, lower, upper, default=None):
    return obj.get(lower, obj.get(upper, default))


def evaluate_curve(curve, population):
    """Evaluate UE RichCurve data, including interpolation and extrapolation.

    Supported normalized shape: {keys:[{time,value,interp_mode,...}],
    pre_infinity_extrap:4, post_infinity_extrap:4}. Original UE field names
    are accepted as well. A known linear scalar can use {per_person:...}.
    """
    x = _number(population, "人口")
    if x == 0:
        return 0.0  # The native population helper explicitly short-circuits 0.
    if curve is None:
        raise CalculationError("缺少消费曲线，无法计算人口需求。")
    if isinstance(curve, (int, float)):
        raise CalculationError("消费曲线不能用来源不明的裸数代替。")
    if "per_person" in curve:
        return _number(curve["per_person"], "人均消费") * x
    curve = curve.get("EditorCurveData", curve.get("editor_curve_data", curve))
    keys = curve if isinstance(curve, list) else _field(curve, "keys", "Keys", [])
    if not keys:
        if isinstance(curve, dict) and "default_value" in curve:
            return _number(curve["default_value"], "曲线默认值")
        raise CalculationError("消费曲线没有可用关键帧。")
    keys = sorted(keys, key=lambda k: _number(_field(k, "time", "Time"), "曲线人口"))
    ts = [_number(_field(k, "time", "Time"), "曲线人口") for k in keys]
    vs = [_number(_field(k, "value", "Value"), "曲线消费") for k in keys]
    if len(keys) == 1:
        return vs[0]
    if any(b <= a for a, b in zip(ts, ts[1:])):
        raise CalculationError("消费曲线人口关键帧没有严格递增。")
    offset = 0.0
    if x < ts[0] or x > ts[-1]:
        before = x < ts[0]
        mode = _field(curve, "pre_infinity_extrap" if before else "post_infinity_extrap",
                      "PreInfinityExtrap" if before else "PostInfinityExtrap", 4)
        names = {"RCCE_Cycle": 0, "RCCE_CycleWithOffset": 1, "RCCE_Oscillate": 2,
                 "RCCE_Linear": 3, "RCCE_Constant": 4, "RCCE_None": 5}
        mode = names.get(str(mode).split("::")[-1], mode)
        if mode in (4, 5):
            return vs[0] if before else vs[-1]
        if mode == 3:
            a, b = (0, 1) if before else (-2, -1)
            return max(0.0, vs[a] + (x - ts[a]) * (vs[b] - vs[a]) / (ts[b] - ts[a]))
        if mode not in (0, 1, 2):
            raise CalculationError(f"暂不支持消费曲线外推模式 {mode}。")
        period = ts[-1] - ts[0]
        cycles = math.floor((x - ts[0]) / period)
        x -= cycles * period
        if mode == 1:
            offset = cycles * (vs[-1] - vs[0])
        elif mode == 2 and cycles % 2:
            x = ts[-1] - (x - ts[0])
    if x <= ts[0]:
        return max(0.0, vs[0] + offset)
    if x >= ts[-1]:
        return max(0.0, vs[-1] + offset)
    j = next(j for j in range(1, len(ts)) if x <= ts[j])
    a, b, dt = keys[j - 1], keys[j], ts[j] - ts[j - 1]
    t = (x - ts[j - 1]) / dt
    mode = _field(a, "interp_mode", "InterpMode", 0)
    mode = {"RCIM_Linear": 0, "RCIM_Constant": 1, "RCIM_Cubic": 2,
            "RCIM_None": 3}.get(str(mode).split("::")[-1], mode)
    if mode == 1:
        result = vs[j - 1]
    elif mode in (0, 3):
        result = vs[j - 1] + t * (vs[j] - vs[j - 1])
    elif mode == 2:
        leave = _number(_field(a, "leave_tangent", "LeaveTangent", 0), "离开切线",
                        nonnegative=False)
        arrive = _number(_field(b, "arrive_tangent", "ArriveTangent", 0), "到达切线",
                         nonnegative=False)
        wa = _field(a, "tangent_weight_mode", "TangentWeightMode", 0)
        wb = _field(b, "tangent_weight_mode", "TangentWeightMode", 0)
        weights = {"RCTWM_WeightedNone": 0, "RCTWM_WeightedArrive": 1,
                   "RCTWM_WeightedLeave": 2, "RCTWM_WeightedBoth": 3}
        wa, wb = weights.get(str(wa).split("::")[-1], wa), weights.get(str(wb).split("::")[-1], wb)
        dx1 = (_number(_field(a, "leave_tangent_weight", "LeaveTangentWeight"),
                       "离开切线权重") / math.sqrt(1 + leave * leave)
               if wa in (2, 3) else dt / 3)
        dx2 = (_number(_field(b, "arrive_tangent_weight", "ArriveTangentWeight"),
                       "到达切线权重") / math.sqrt(1 + arrive * arrive)
               if wb in (1, 3) else dt / 3)
        if dx1 > dt or dx2 > dt:
            raise CalculationError("消费曲线存在非单调加权切线，需核对该更新的曲线算法。")
        if wa in (2, 3) or wb in (1, 3):
            lo, hi = 0.0, 1.0
            for _ in range(60):
                t = (lo + hi) / 2
                xt = 3*(1-t)**2*t*dx1 + 3*(1-t)*t*t*(dt-dx2) + t**3*dt
                if xt < x - ts[j - 1]:
                    lo = t
                else:
                    hi = t
            t = (lo + hi) / 2
        result = ((1-t)**3*vs[j-1] + 3*(1-t)**2*t*(vs[j-1]+leave*dx1)
                  + 3*(1-t)*t*t*(vs[j]-arrive*dx2) + t**3*vs[j])
    else:
        raise CalculationError(f"暂不支持消费曲线插值模式 {mode}。")
    return max(0.0, result + offset)


class _LinearProgram:
    """Small two-phase simplex: maximize c*x subject to A*x <= b, x >= 0."""
    def __init__(self, A, b, c):
        self.m, self.n = len(b), len(c)
        m, n = self.m, self.n
        self.basis = [n+i for i in range(m)]
        self.nonbasis = list(range(n)) + [-1]
        self.d = [[0.0]*(n+2) for _ in range(m+2)]
        for i in range(m):
            self.d[i][:n] = A[i][:]
            self.d[i][n] = -1
            self.d[i][n+1] = b[i]
        self.d[m][:n] = [-v for v in c]
        self.d[m+1][n] = 1

    def pivot(self, r, s):
        d, m, n = self.d, self.m, self.n
        pivot = d[r][s]
        for i in range(m+2):
            if i == r:
                continue
            factor = d[i][s] / pivot
            for j in range(n+2):
                if j != s:
                    d[i][j] -= d[r][j] * factor
        for j in range(n+2):
            if j != s:
                d[r][j] /= pivot
        for i in range(m+2):
            if i != r:
                d[i][s] /= -pivot
        d[r][s] = 1 / pivot
        self.basis[r], self.nonbasis[s] = self.nonbasis[s], self.basis[r]

    def simplex(self, phase):
        m, n, d = self.m, self.n, self.d
        row = m+1 if phase == 1 else m
        for _ in range(20000):
            cols = [s for s in range(n+1) if phase == 1 or self.nonbasis[s] != -1]
            s = min(cols, key=lambda s: (d[row][s], self.nonbasis[s]))
            if d[row][s] >= -EPS:
                return True
            rows = [r for r in range(m) if d[r][s] > EPS]
            if not rows:
                return False
            r = min(rows, key=lambda r: (d[r][n+1]/d[r][s], self.basis[r]))
            self.pivot(r, s)
        raise CalculationError("生产网络求解未收敛；请检查配方循环。")

    def solve(self):
        if not self.m:
            return [0.0]*self.n
        r = min(range(self.m), key=lambda i: self.d[i][self.n+1])
        if self.d[r][self.n+1] < -EPS:
            self.pivot(r, self.n)
            if not self.simplex(1) or self.d[self.m+1][self.n+1] < -EPS:
                raise CalculationError("所选配方存在无法自给的循环，需选择替代配方或外部供给。")
            for r, basis in enumerate(self.basis):
                if basis == -1:
                    cols = [s for s in range(self.n+1) if abs(self.d[r][s]) > EPS]
                    if cols:
                        self.pivot(r, min(cols, key=lambda s: self.nonbasis[s]))
        if not self.simplex(2):
            raise CalculationError("生产网络没有有限解。")
        x = [0.0]*self.n
        for r, basis in enumerate(self.basis):
            if 0 <= basis < self.n:
                x[basis] = max(0.0, self.d[r][self.n+1])
        return x


def _amounts(value, label):
    if value is None:
        raise CalculationError(f"{label}尚未解析。")
    if isinstance(value, list):
        value = {x.get("resource_id", x.get("id")): x["amount"] for x in value}
    if not isinstance(value, dict):
        raise CalculationError(f"{label}格式不受支持。")
    return {str(k): _number(v, label) for k, v in value.items() if v != 0}


def _crew(ship, pirates, warnings):
    """Resolve normalized crew slots without inventing eligibility."""
    if ship.get("total_crew_capacity") is not None and "crew_capacity" not in ship:
        ship = dict(ship, crew_capacity=ship["total_crew_capacity"])
    if ship.get("crew_slots") and len(ship["crew_slots"]) == 1:
        slot = ship["crew_slots"][0]
        if slot.get("per_type_capacities") is not None:
            ship = dict(ship, crew_capacity=slot.get("capacity", ship.get("crew_capacity")),
                        crew_capacities=slot["per_type_capacities"])
    if ship.get("playable") is False:
        raise CalculationError(f"{ship.get('name', ship['id'])}是非玩家舰船，未提供可用于满员规划的船员容量。")
    if "crew_capacity" in ship and ship["crew_capacity"] is None:
        raise CalculationError(f"{ship.get('name', ship['id'])}的船员总容量未解析。")
    capacities = ship.get("crew_capacities", ship.get("required_crew"))
    if capacities is None and ship.get("crew_capacity") is not None:
        capacities = ship.get("crew")
    if capacities is not None and ship.get("crew_capacity") is not None:
        capacities = _amounts(capacities, "各类型船员容量")
        total = _number(ship["crew_capacity"], "船舶总容量")
        if total != int(total):
            raise CalculationError("船舶总容量必须为整数。")
        unknown = set(capacities) - set(pirates)
        if unknown:
            raise CalculationError(f"船员容量表引用了未解析的人口：{', '.join(sorted(unknown))}。")
        eligible = [pirates[p] for p, n in capacities.items() if n > 0]
        if any(p.get("tier") is None for p in eligible):
            raise CalculationError("可选船员等级未解析，无法确认最高等级配置。")
        eligible.sort(key=lambda p: (_number(p["tier"], "船员等级"), p["id"]), reverse=True)
        crew = {}
        remaining = total
        for p in eligible:
            n = min(remaining, capacities[p["id"]])
            if n:
                crew[p["id"]] = n
                remaining -= n
        if remaining > EPS:
            raise CalculationError("各船员类型容量不足以填满船舶总容量。")
        return crew
    slots = ship.get("crew", ship.get("crew_slots"))
    if slots is None:
        raise CalculationError(f"{ship.get('name', ship['id'])}的船员容量尚未解析。")
    crew = defaultdict(float)
    if isinstance(slots, dict):
        slots = [{"category": k, "capacity": v} for k, v in slots.items()]
    for slot in slots:
        amount = _number(slot.get("capacity", slot.get("count")), "船员容量")
        if not amount:
            continue
        ids = slot.get("allowed_pirate_ids")
        if ids is None and slot.get("pirate_id"):
            ids = [slot["pirate_id"]]
        if ids is None and slot.get("category") in pirates:
            ids = [slot["category"]]
        if ids is None:
            ids = [p["id"] for p in pirates.values()
                   if p.get("category") == slot.get("category")
                   and p.get("tier") is not None and p.get("is_crew", True)]
        eligible = [pirates[x] for x in ids if x in pirates]
        if not eligible:
            raise CalculationError(f"{ship.get('name', ship['id'])}的可用船员类型尚未确认。")
        if len(eligible) > 1 and any(p.get("tier") is None for p in eligible):
            raise CalculationError("存在未知等级船员，无法确认最高等级。")
        eligible.sort(key=lambda p: (_number(p.get("tier", 0), "船员等级"), p["id"]))
        top = eligible[-1]
        if len(eligible) > 1 and eligible[-2].get("tier") == top.get("tier"):
            warnings.append(f"最高等级有多个船员类型；本次采用{top.get('name', top['id'])}。")
        crew[top["id"]] += amount
    return dict(crew)


def resolve_ship_crew(dataset, ship_id):
    """Public UI helper returning the exact highest-tier fill by pirate ID."""
    ships = _index(dataset.get("ships"))
    if ship_id not in ships:
        raise CalculationError("未找到舰船。")
    return _crew(ships[ship_id], _index(dataset.get("pirates")), [])


def _needs(population, pirates, resources, settings, *, factor=1.0):
    """Native code evaluates one curve per good for each population pool."""
    consumers = defaultdict(float)
    curves = {}
    for pid, amount in population.items():
        if amount <= EPS:
            continue
        if pid not in pirates or pirates[pid].get("needs") is None:
            raise CalculationError(f"缺少 {pirates.get(pid, {}).get('name', pid)} 的完整需求列表。")
        for need in pirates[pid]["needs"]:
            rid = need["resource_id"] if isinstance(need, dict) else need
            resource = resources.get(rid, {})
            if resource.get("is_service") or (isinstance(need, dict) and need.get("is_service")):
                # A service still needs a source recipe; it is not silently removed.
                pass
            curve = (need.get("curve") if isinstance(need, dict) else None)
            if curve is None:
                curve = resource.get("consumption_curve", resource.get("need_curve"))
            if not curve or (isinstance(curve, dict) and not curve.get("keys", curve.get("Keys"))
                             and "per_person" not in curve and "EditorCurveData" not in curve):
                curve = settings.get("default_consumption_curve")
            if rid in curves and curves[rid] != curve:
                raise CalculationError(f"{rid}在不同人口的消费曲线不一致，需核对提取数据。")
            curves[rid] = curve
            consumers[rid] += amount
    return {rid: evaluate_curve(curves[rid], n) * factor for rid, n in consumers.items()}


def _technology_recipes(dataset, options, warnings):
    recipes = copy.deepcopy(_index(dataset.get("recipes")))
    buildings = _index(dataset.get("buildings"))
    for recipe in recipes.values():
        recipe.setdefault("enabled", recipe.get("active", True))
        recipe.setdefault("is_default", recipe.get("default", False))
        if "construction_cost" not in recipe:
            building = buildings.get(recipe.get("building_id"), {})
            recipe["construction_cost"] = building.get("construction")
    technologies = _index(dataset.get("technologies"))
    effects = []
    for tid, level in options.get("tech_levels", {}).items():
        if not level:
            continue
        level = _number(level, "科技等级")
        tech = technologies.get(tid)
        if tech is None:
            raise CalculationError(f"所选科技 {tid} 已不在当前数据中。")
        if level != int(level) or level > _number(tech.get("max_level"), "科技最高等级"):
            raise CalculationError(f"{tech.get('name', tid)}的等级无效。")
        levels = tech.get("levels")
        if levels is None:
            raise CalculationError(f"{tech.get('name', tid)}的科技效果尚未解析。")
        mode = tech.get("level_mode", "cumulative")
        selected = [x for x in levels if x.get("level") <= level] if mode == "cumulative" else [
            x for x in levels if x.get("level") == level]
        if not selected:
            raise CalculationError(f"{tech.get('name', tid)}缺少该等级的科技数据。")
        for entry in selected:
            if entry.get("effects") is None:
                raise CalculationError(f"{tech.get('name', tid)}有未解析效果。")
            for effect in entry["effects"]:
                if effect.get("verified") is False:
                    raise CalculationError(f"{tech.get('name', tid)}的效果算法尚未核实。")
                effects.append((tech.get("name", tid), effect))
    # Effects are explicit normalized operations, never guessed from an enum.
    adds = defaultdict(float)
    multiplies = defaultdict(lambda: 1.0)
    for tech_name, effect in effects:
        kind = effect.get("kind")
        targets = (effect.get("recipe_ids") or effect.get("target_ids")
                   or effect.get("building_ids") or [effect.get("target_id")])
        if kind in ("network_level", "deposit_capacity_percent"):
            warnings.append(f"{tech_name}已选用；其运输/储量效果不改变本表在供应充足条件下的每分钟基础产率。")
            continue
        if kind == "replace_recipe":
            raw = effect.get("raw", {})
            old_ids = effect.get("old_recipe_ids",
                                effect.get("old_rule_ids", raw.get("RuleToReplace", [])))
            new_id = effect.get("new_recipe_id",
                                effect.get("new_rule_id", raw.get("NewProductionRule")))
            if old_ids == [new_id]:
                warnings.append(f"{tech_name}在当前游戏数据中替换前后为同一配方，物料配比不变。")
                continue
            raise CalculationError(f"{tech_name}替换了生产配方，需要提取器先解析新配方的完整建筑关联。")
        if kind not in ("speed_add", "speed_multiplier", "input_multiplier",
                        "output_multiplier", "workers_multiplier", "cycle_multiplier",
                        "construction_multiplier", "output_add", "output_percent",
                        "workers_add", "input_percent", "speed_percent"):
            raise CalculationError(f"{tech_name}的效果 {kind} 尚无已确认的计算规则。")
        value = _number(effect.get("value"), f"{tech_name}效果",
                        nonnegative=not (kind.endswith("_add") or kind.endswith("_percent")))
        for target in targets:
            matched = [r for r in recipes if target in ("*", r, recipes[r].get("building_id"))]
            if not matched:
                raise CalculationError(f"{tech_name}的作用建筑无法匹配。")
            for rid in matched:
                if kind.endswith("_add") or kind.endswith("_percent"):
                    adds[rid, kind] += value
                else:
                    multiplies[rid, kind] *= value
    for rid, recipe in recipes.items():
        speed = (1 + adds[rid, "speed_add"] + adds[rid, "speed_percent"]) * multiplies[rid, "speed_multiplier"]
        if speed <= 0:
            raise CalculationError("科技修正后生产速度不大于零。")
        recipe["_speed"] = speed / multiplies[rid, "cycle_multiplier"]
        for field, kind in (("inputs", "input_multiplier"), ("outputs", "output_multiplier"),
                            ("workers", "workers_multiplier"),
                            ("construction_cost", "construction_multiplier")):
            if recipe.get(field) is not None:
                prefix = {"inputs": "input", "outputs": "output", "workers": "workers",
                          "construction_cost": "construction"}[field]
                recipe[field] = {k: max(0.0, (v*(1+adds[rid, prefix+"_percent"])
                                              + adds[rid, prefix+"_add"])*multiplies[rid, kind])
                                 for k, v in recipe[field].items()}
                if field == "workers":
                    recipe[field] = {k: math.ceil(v-1e-9) for k, v in recipe[field].items()}
    return recipes


def _production(demand, recipes, resources, options):
    """Solve one final product's upstream flows, including shared coproducts."""
    external = set(options.get("external_resources", []))
    efficiency = _number(options.get("efficiency", 1.0), "生产效率")
    if efficiency <= 0:
        raise CalculationError("生产效率必须大于零。")
    choices = options.get("recipe_choices", {})
    candidates = defaultdict(list)
    for rid, recipe in recipes.items():
        if recipe.get("outputs") is not None:
            for product, amount in _amounts(recipe["outputs"], "配方产出").items():
                if amount > EPS and recipe.get("enabled", True):
                    candidates[product].append(rid)
    chosen = {}
    base = set()
    todo = list(demand)
    seen = set()
    while todo:
        product = todo.pop()
        if product in seen:
            continue
        seen.add(product)
        if product in external:
            base.add(product)
            continue
        available = sorted(candidates[product],
                           key=lambda r: (not recipes[r].get("is_default", False), r))
        selected = choices.get(product)
        if selected and selected not in available:
            raise CalculationError(f"{resources.get(product, {}).get('name', product)}的所选配方不可用。")
        if not available:
            base.add(product)
            continue
        selected = selected or available[0]
        if selected not in chosen:
            recipe = recipes[selected]
            inputs = _amounts(recipe.get("inputs"), f"{recipe.get('name', selected)}投入")
            outputs = _amounts(recipe.get("outputs"), f"{recipe.get('name', selected)}产出")
            cycle = _number(recipe.get("cycle_seconds"), f"{recipe.get('name', selected)}生产周期")
            if cycle <= 0:
                raise CalculationError(f"{recipe.get('name', selected)}生产周期不大于零。")
            chosen[selected] = dict(recipe, inputs=inputs, outputs=outputs,
                                    _cycles=60 / cycle * efficiency * recipe.get("_speed", 1))
            todo.extend(inputs)
    ids = list(chosen)
    constrained = sorted(seen - base)
    net = [{k: (r["outputs"].get(k, 0)-r["inputs"].get(k, 0))*r["_cycles"]
            for k in seen} for r in chosen.values()]
    A = [[-n.get(k, 0) for n in net] for k in constrained]
    b = [-demand.get(k, 0) for k in constrained]
    for recipe_id, minimum in options.get("_minimum_recipe_activity", {}).items():
        if recipe_id not in chosen:
            raise CalculationError("造船材料所选配方未进入对应生产链。")
        constraint = [0.0] * len(ids)
        constraint[ids.index(recipe_id)] = -1.0
        A.append(constraint)
        b.append(-_number(minimum, "造船配套生产下限"))
    activity = _LinearProgram(A, b, [-1.0]*len(ids)).solve() if ids else []
    for k in constrained:
        if sum(net[j].get(k, 0)*activity[j] for j in range(len(ids))) + 1e-6 < demand.get(k, 0):
            raise CalculationError("生产网络数值复核失败。")
    buildings, required_workers, costs = [], defaultdict(float), defaultdict(float)
    balance = defaultdict(float, {k: -v for k, v in demand.items()})
    for rid, amount in zip(ids, activity):
        if amount < EPS:
            continue
        recipe = chosen[rid]
        count = int(math.ceil(amount - 1e-9))
        workers = _amounts(recipe.get("workers"), f"{recipe.get('name', rid)}工人人数")
        for pid, n in workers.items():
            required_workers[pid] += n * count
        for k, n in (recipe.get("construction_cost") or {}).items():
            costs[k] += _number(n, "建筑造价") * count
        inputs, outputs = {}, {}
        for k, n in recipe["inputs"].items():
            inputs[k] = n * recipe["_cycles"] * amount
            balance[k] -= inputs[k]
        for k, n in recipe["outputs"].items():
            outputs[k] = n * recipe["_cycles"] * amount
            balance[k] += outputs[k]
        main = recipe.get("primary_output") or next(iter(outputs))
        buildings.append({"recipe_id": rid, "name": recipe.get("name", rid),
                          "building_id": recipe.get("building_id"),
                          "resource_id": main, "theoretical": amount, "count": count,
                          "utilization": amount/count, "cycles_per_minute": recipe["_cycles"],
                          "output_per_minute": outputs.get(main, 0),
                          "inputs": inputs, "outputs": outputs, "workers": workers,
                          "workers_total": sum(workers.values())*count})
    base_needs = {k: max(0.0, -balance[k]) for k in base if balance[k] < -EPS}
    surplus = {k: v for k, v in balance.items() if v > EPS}
    return buildings, dict(required_workers), base_needs, dict(costs), surplus


def _production_chains(demand, recipes, resources, options):
    """Round each final product's chain before adding identical buildings.

    A chain may share intermediate flows and coproducts internally. Other final
    products cannot reuse its buildings or surplus. Workers are added here;
    their consumption is evaluated from the total population by calculate_fleet.
    Inputs keep the actual production load rather than the rounded capacity.
    """
    chains, combined = [], {}
    workers, base, costs, surplus = (defaultdict(float) for _ in range(4))
    for product, needed in sorted(demand.items()):
        if needed <= EPS:
            continue
        chain_options = dict(options, _minimum_recipe_activity=
                             options.get("_ship_recipe_floors", {}).get(product, {}))
        buildings, chain_workers, chain_base, chain_costs, chain_surplus = _production(
            {product: needed}, recipes, resources, chain_options)
        chains.append({"resource_id": product, "per_minute": needed,
                       "buildings": buildings, "workers": chain_workers,
                       "base_resources": chain_base, "construction_costs": chain_costs,
                       "surplus": chain_surplus})
        for target, values in ((workers, chain_workers), (base, chain_base),
                               (costs, chain_costs), (surplus, chain_surplus)):
            for key, value in values.items():
                target[key] += value
        for building in buildings:
            recipe_id = building["recipe_id"]
            if recipe_id not in combined:
                combined[recipe_id] = copy.deepcopy(building)
                continue
            total = combined[recipe_id]
            for field in ("count", "theoretical", "output_per_minute", "workers_total"):
                total[field] += building[field]
            for field in ("inputs", "outputs"):
                for key, value in building[field].items():
                    total[field][key] = total[field].get(key, 0) + value
            total["utilization"] = total["theoretical"] / total["count"]
    return (list(combined.values()), dict(workers), dict(base), dict(costs),
            dict(surplus), chains)


def _manual_supplies(dataset, options, recipes):
    routes = _index(dataset.get("supply_routes"))
    selected = {}
    for product, route_id in options.get("supply_choices",{}).items():
        if product in set(options.get("external_resources",[])):
            continue
        route = routes.get(route_id)
        if not route or _amounts(route.get("outputs"),"手动补给产出").get(product,0) <= EPS:
            raise CalculationError("所选手动补给来源不存在或不能提供该物资。")
        if route.get("repeatable") is not True or route.get("selectable") is False:
            raise CalculationError(f"{route.get('name',route_id)}的重复供给规则未核实，不能作为持续供给来源。")
        cooldown = route.get("cooldown_seconds")
        if not isinstance(cooldown,(int,float)) or not math.isfinite(cooldown) or cooldown < 0:
            raise CalculationError(f"{route.get('name',route_id)}的冷却尚未核实，不能计算持续供给能力。")
        inputs = _amounts(route.get("inputs"),"手动补给投入")
        if any(any(r.get("enabled",True) and r.get("outputs",{}).get(k,0)>EPS
                   for r in recipes.values()) for k in inputs):
            raise CalculationError("所选手动补给消耗可自产物料，尚未完成与生产链的联立计算。")
        selected[product] = route
    return selected


def _supply_ledger(selected, base, warnings):
    """Keep the original external demand; report constrained manual coverage."""
    used = {}
    for product,route in selected.items():
        if base.get(product,0)>EPS:
            entry = used.setdefault(route["id"],{"route":route,"products":[],"required":0})
            entry["products"].append(product)
            entry["required"] = max(entry["required"],base[product]/route["outputs"][product])
    groups = defaultdict(list)
    for entry in used.values():
        r = entry["route"]
        groups[r.get("cooldown_group_id") or r["id"]].append(entry)
    ledger, inputs_total = [], defaultdict(float)
    for gid, entries in groups.items():
        required = sum(e["required"] for e in entries)
        cooldowns = [e["route"].get("cooldown_seconds") for e in entries]
        known = all(isinstance(c,(int,float)) and math.isfinite(c) and c>=0 for c in cooldowns)
        cooldown = max(cooldowns) if known else None
        maximum = 60/cooldown if cooldown else None
        ratio = min(1,maximum/required) if maximum is not None and required else 1
        if not known:
            warnings.append("手动补给的冷却未核实：所列频率仅是满足需求所需的操作量，不能据此保证持续供给。")
        if ratio < 1-EPS:
            warnings.append("所选手动补给超过同事件共享冷却上限，已按需求比例分配额度；剩余缺口仍需其他外部来源。")
        for entry in entries:
            route = entry["route"]
            operations = entry["required"]*ratio
            inputs = {k:v*operations for k,v in route["inputs"].items()}
            outputs = {k:v*operations for k,v in route["outputs"].items()}
            for k,v in inputs.items():
                inputs_total[k] += v
            ledger.append({"route_id":route["id"],"name":route["name"],
                "building_id":route.get("building_id"),"resource_ids":entry["products"],
                "required_operations_per_minute":entry["required"],"operations_per_minute":operations,
                "inputs_per_operation":route["inputs"],"outputs_per_operation":route["outputs"],
                "inputs_per_minute":inputs,"outputs_per_minute":outputs,
                "remaining_external_per_minute":{k:max(0,base[k]-outputs.get(k,0)) for k in entry["products"]},
                "cooldown_seconds":cooldown,"cooldown_group_id":gid,"repeatable":True,
                "capacity_verified":known,"group_required_operations_per_minute":required,
                "group_max_operations_per_minute":maximum,
                "note":"手动操作；同事件额度按所需次数等比例分配；不计作连续生产建筑。" +
                       (" 冷却未知，频率为需求估算，实际供给能力未核实。" if not known else "")})
    return ledger,dict(inputs_total)


def _ship_material_plan(materials, recipes, resources, options, supplies, enabled):
    """One full final-material building establishes capacity, never a build deadline."""
    candidates = defaultdict(list)
    for rid, recipe in recipes.items():
        if recipe.get("enabled", True) and recipe.get("outputs") is not None:
            for product, amount in _amounts(recipe["outputs"], "配方产出").items():
                if amount > EPS:
                    candidates[product].append(rid)
    efficiency = _number(options.get("efficiency", 1.0), "生产效率")
    if efficiency <= 0:
        raise CalculationError("生产效率必须大于零。")
    choices, external = options.get("recipe_choices", {}), set(options.get("external_resources", []))
    targets, gaps, floors, recipe_floors = [], [], {}, {}
    for product, amount in sorted(materials.items()):
        row = {"resource_id": product, "resource_name": resources.get(product, {}).get("name", product),
               "amount": float(amount), "source_kind": "unavailable", "recipe_id": None,
               "building_id": None, "minimum_buildings": 0,
               "production_floor_per_minute": None, "enabled": enabled, "note": ""}
        if product in external:
            row.update(source_kind="external", note="造船时一次性从外部备齐；未换算为每分钟供给。")
        elif product in supplies:
            row.update(source_kind="manual_supply", note="造船时一次性通过所选手动补给备齐；未换算为连续操作频率。")
        else:
            available = sorted(candidates[product], key=lambda rid: (not recipes[rid].get("is_default", False), rid))
            selected = choices.get(product) or (available[0] if available else None)
            if selected not in available:
                row["note"] = "没有可用的所选本地配方；造船时须一次性另行备齐。"
            else:
                recipe = recipes[selected]
                try:
                    inputs = _amounts(recipe.get("inputs"), "造船材料配方投入")
                    outputs = _amounts(recipe.get("outputs"), "造船材料配方产出")
                    _amounts(recipe.get("workers"), "造船材料配方工人")
                    cycle = _number(recipe.get("cycle_seconds"), "造船材料生产周期")
                    if cycle <= 0:
                        raise CalculationError("造船材料生产周期必须大于零。")
                    net_output = outputs.get(product, 0) - inputs.get(product, 0)
                    if net_output <= EPS:
                        raise CalculationError("所选造船材料配方没有正的净产出。")
                    floor = net_output * 60 / cycle * efficiency * recipe.get("_speed", 1)
                    row.update(source_kind="production", recipe_id=selected, building_id=recipe.get("building_id"),
                               minimum_buildings=1 if enabled else 0,
                               production_floor_per_minute=float(floor) if enabled else 0.0,
                               note="至少配一座所选成品建筑满产及其上游供料；与同物资人口消费需求取较大值。" if enabled else "造船材料数量仍计入；本次不增加造船配套产业。")
                    if enabled:
                        floors[product] = floor
                        recipe_floors[product] = {selected: 1.0}
                except CalculationError as exc:
                    row["note"] = f"所选本地配方尚不能确认：{exc} 造船材料只列一次性缺口。"
        targets.append(row)
        if row["source_kind"] != "production":
            gaps.append({key: row[key] for key in ("resource_id", "resource_name", "amount", "source_kind", "note")})
    return targets, gaps, floors, recipe_floors


def _ship_construction_amounts(value):
    if isinstance(value, list):
        converted = {}
        for row in value:
            if not isinstance(row, dict):
                raise CalculationError("舰船建造材料条目格式无效。")
            key = row.get("resource_id", row.get("id"))
            if not isinstance(key, str) or not key or key in converted or "amount" not in row:
                raise CalculationError("舰船建造材料身份或数量无效。")
            converted[key] = row["amount"]
        value = converted
    if not isinstance(value, dict) or any(not isinstance(key, str) or not key for key in value):
        raise CalculationError("舰船建造材料格式无效。")
    parsed = {key: _number(amount, "舰船建造材料") for key, amount in value.items()}
    return {key: amount for key, amount in parsed.items() if amount > EPS}


def calculate_fleet(dataset, fleet, options=None):
    """Return a reviewable plan; status=incomplete preserves missing-data errors."""
    options = options or {}
    ships = _index(dataset.get("ships"))
    pirates = _index(dataset.get("pirates"))
    resources = _index(dataset.get("resources"))
    settings = dataset.get("settings", {})
    warnings = []
    include_ship_production = options.get("include_ship_production", True)
    result = {"status": "ok", "calculation_method": "per_resource_chain_ceiling",
              "ships": [], "total_crew": 0, "crew_by_type": {},
              "demands": [], "crew_demands": [], "worker_demands": [], "buildings": [],
              "production_chains": [],
              "base_resources": [], "construction_costs": [], "workers": [],
              "raw_resources": [],
              "ship_construction_costs": [], "ship_construction_complete": True,
              "include_ship_production": include_ship_production,
              "ship_material_targets": [], "ship_construction_gaps": [], "production_demands": [],
              "support_buildings": [], "supply_routes": [], "supply_input_resources": [],
              "total_workers": 0, "warnings": warnings, "notes": [],
              "iterations": 0, "surplus": []}

    def rows(values):
        return [{"resource_id": k, "resource_name": resources.get(k, {}).get("name", k),
                 "per_minute": float(v)} for k, v in sorted(values.items()) if v > EPS]

    def worker_rows(values):
        return [{"pirate_id": k, "name": pirates.get(k, {}).get("name", k), "count": n}
                for k, n in sorted(values.items())]

    def cost_rows(values):
        return [dict(x, amount=x["per_minute"]) for x in rows(values)]

    def one_time_rows(values):
        return [{"resource_id": key, "resource_name": resources.get(key, {}).get("name", key),
                 "amount": float(amount)} for key, amount in sorted(values.items()) if amount > EPS]

    try:
        if not isinstance(include_ship_production, bool):
            raise CalculationError("是否计入造船配套产业必须为布尔值。")
        crew_pool = defaultdict(float)
        ship_materials = defaultdict(float)
        factor = _number(options.get("consumption_factor", 1), "消费难度倍率")
        crew_factor = _number(options.get("crew_consumption_factor", 1), "船员消费倍率")
        for sid, count in fleet.items():
            count = _number(count, "舰船数量")
            if count != int(count):
                raise CalculationError("舰船数量必须为整数。")
            if count == 0:
                continue
            if sid not in ships:
                raise CalculationError(f"舰船 {sid} 不在当前游戏数据中。")
            ship = ships[sid]
            construction_complete = True
            per_ship_cost = {}
            if ship.get("construction") is None:
                construction_complete = False
                warnings.append(f"{ship.get('name', sid)}的舰船建造材料尚未提取，造船材料合计仅含已确认部分。")
            else:
                try:
                    per_ship_cost = _ship_construction_amounts(ship["construction"])
                except CalculationError as exc:
                    construction_complete = False
                    result["status"] = "incomplete"
                    warnings.append(f"{ship.get('name', sid)}：{exc}")
            result["ship_construction_complete"] &= construction_complete
            group_cost = {key: amount * count for key, amount in per_ship_cost.items()}
            for key, amount in group_cost.items():
                ship_materials[key] += amount
            result["ship_construction_costs"] = one_time_rows(ship_materials)
            try:
                crew = _crew(ship, pirates, warnings)
                crew_complete = True
            except CalculationError as exc:
                result["status"] = "incomplete"
                warnings.append(str(exc))
                crew, crew_complete = {}, False
            for pid, n in crew.items():
                crew_pool[pid] += n * count
            one = _needs(crew, pirates, resources, settings, factor=factor*crew_factor)
            group = _needs({p: n*count for p, n in crew.items()}, pirates, resources, settings,
                           factor=factor*crew_factor)
            result["ships"].append({"id": sid, "name": ship.get("name", sid), "count": int(count),
                                    "crew_per_ship": sum(crew.values()),
                                    "crew_total": sum(crew.values())*count, "crew": crew,
                                    "crew_complete": crew_complete,
                                    "ship_construction_complete": construction_complete,
                                    "per_ship_construction_costs": one_time_rows(per_ship_cost),
                                    "construction_costs": one_time_rows(group_cost),
                                    "demands": rows(group), "per_ship_demands": rows(one)})
        result["crew_by_type"] = dict(crew_pool)
        result["total_crew"] = sum(crew_pool.values())
        fleet_demand = _needs(crew_pool, pirates, resources, settings, factor=factor*crew_factor)
        result["crew_demands"] = rows(fleet_demand)
        result["demands"] = rows(fleet_demand)
        if not result["ships"]:
            return result
        recipes = _technology_recipes(dataset, options, warnings)
        supplies = _manual_supplies(dataset,options,recipes)
        production_options = dict(options,
            external_resources=sorted(set(options.get("external_resources",[])) | set(supplies)))
        targets, construction_gaps, ship_floors, ship_recipe_floors = _ship_material_plan(
            ship_materials, recipes, resources, options, supplies, include_ship_production)
        result["ship_material_targets"] = targets
        result["ship_construction_gaps"] = construction_gaps
        production_options["_ship_recipe_floors"] = ship_recipe_floors
        workers = {}
        signatures = set()
        for iteration in range(1, 257):
            worker_demand = _needs(workers, pirates, resources, settings, factor=factor)
            demand = defaultdict(float, fleet_demand)
            for k, v in worker_demand.items():
                demand[k] += v
            production_demand = dict(demand)
            for key, floor in ship_floors.items():
                production_demand[key] = max(production_demand.get(key, 0), floor)
            buildings, next_workers, base, costs, surplus, chains = _production_chains(
                production_demand, recipes, resources, production_options)
            result["iterations"] = iteration
            if sum(next_workers.values()) > 1e8 or sum(b["count"] for b in buildings) > 1e7:
                raise CalculationError("工人供给循环持续扩大，当前配方与效率无法形成有限规模的自给方案。")
            if all(abs(next_workers.get(k, 0)-workers.get(k, 0)) < EPS
                   for k in set(workers) | set(next_workers)):
                break
            signature = tuple(sorted((k, round(v, 8)) for k, v in next_workers.items()))
            if signature in signatures:
                raise CalculationError("整数建筑与工人需求形成循环振荡；需选择配方或增加外部供给。")
            signatures.add(signature)
            workers = next_workers
        else:
            raise CalculationError("工人供给循环在 256 轮内未收敛，无法给出可靠建筑数量。")
        result.update(demands=rows(demand), production_demands=rows(production_demand), worker_demands=rows(worker_demand),
                      buildings=buildings, base_resources=rows(base),
                      construction_costs=cost_rows(costs),
                      surplus=rows(surplus), total_workers=sum(next_workers.values()),
                      workers=worker_rows(next_workers),
                      production_chains=[{
                          "resource_id": chain["resource_id"],
                          "resource_name": resources.get(chain["resource_id"], {}).get(
                              "name", chain["resource_id"]),
                          "per_minute": float(chain["per_minute"]),
                          "consumption_per_minute": float(demand.get(chain["resource_id"], 0)),
                          "ship_construction_amount": float(ship_materials.get(chain["resource_id"], 0)),
                          "ship_production_floor_per_minute": float(ship_floors.get(chain["resource_id"], 0)),
                          "buildings": chain["buildings"],
                          "workers": worker_rows(chain["workers"]),
                          "total_workers": sum(chain["workers"].values()),
                          "base_resources": rows(chain["base_resources"]),
                          "construction_costs": cost_rows(chain["construction_costs"]),
                          "surplus": rows(chain["surplus"]),
                      } for chain in chains])
        result["supply_routes"], supply_inputs = _supply_ledger(supplies,base,warnings)
        result["supply_input_resources"] = rows(supply_inputs)
        raw_inputs = defaultdict(float, base)
        gathered = set()
        for building in buildings:
            if not building["inputs"]:
                for k, amount in building["outputs"].items():
                    raw_inputs[k] += amount
                    gathered.add(k)
        result["raw_resources"] = [
            dict(row, source_kind="采集/无物料投入生产" if row["resource_id"] in gathered
                 else "需要外部补给") for row in rows(raw_inputs)]
        support = defaultdict(set)
        building_index = _index(dataset.get("buildings"))
        for pid in set(crew_pool) | set(next_workers):
            for need in pirates[pid].get("needs", []):
                if isinstance(need, dict) and need.get("distributor_building_id"):
                    support[need["distributor_building_id"]].add(need["resource_id"])
        result["support_buildings"] = [
            {"building_id": bid, "name": building_index.get(bid, {}).get("name", bid),
             "resource_ids": sorted(goods), "count": None,
             "note": "所需配送设施；数量须结合营地/港区覆盖与实际运输确定"}
            for bid, goods in sorted(support.items())]
        if base:
            warnings.append("基础资源清单是仍需外部取得的持续供给量；已展开可用的采集与加工配方。")
            unresolved_services = [resources.get(k, {}).get("name", k) for k in base
                                   if resources.get(k, {}).get("is_service")
                                   and k not in set(options.get("external_resources", []))]
            if unresolved_services:
                result["status"] = "incomplete"
                warnings.append("以下服务没有已解析的生产来源，不能视为可购买物资：" + "、".join(unresolved_services))
        missing_costs = [b["name"] for b in buildings
                         if recipes[b["recipe_id"]].get("construction_cost") is None]
        if missing_costs:
            warnings.append("部分建筑造价尚未提取，建造成本只显示已确认部分。")
        result["notes"] = [
            "舰船建造材料是所选舰船数量对应的一次性基础用量；其余人口消费与生产流量为每游戏分钟。",
            "造船配套按每种材料一座所选成品建筑满产设置下限，与同物资人口消费取较大值，不按舰船数量或备料时间放大产率。" if include_ship_production else "本次未增加造船配套产业；舰船一次性建造材料仍完整列示。",
            "消费曲线对同一物资的船员人数和工人人数分别求值；造船配套工人也纳入消费反馈。",
            "默认采用正常消费、满员且供应充足的生产状态；距离、搬运、仓储、停工和个别岛屿加成未模拟。",
            "每种最终需求物资独立展开生产链，各链建筑先向上取整，再汇总同类建筑；链间不共用建筑余量和副产物。",
            "工人按各链取整建筑满编汇总，其消费按总工人人口重新计算至稳定；投入资源按实际负荷计算。",
            "配送设施另列种类；住房、海盗营地及运输线路的数量与布局相关，未计入生产建筑数及造价。",
            "同一物资可指定配方；每条链内部共用中间品及联产品，求满足该链需求的最少理论建筑总量。",
            "单舰、同型舰组与全舰队分别代入曲线；非线性消费时分项不必等于舰队总量。"]
    except (CalculationError, KeyError, TypeError, ZeroDivisionError) as exc:
        result["status"] = "incomplete"
        warnings.append(str(exc))
    result["warnings"] = list(dict.fromkeys(warnings))
    return result
