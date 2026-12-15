"""Read current installed Corsair Cove data without modifying the game.

The importer discovers container indexes, rebuilds native UE property schemas
from the current EXE and joins assets by their actual references.  It does not
carry a hard-coded balance table.
"""
from __future__ import annotations
import collections
import copy
import datetime
import hashlib
import json
import math
import re
from pathlib import Path
from iostore import index_game, Reader, FormatError
from zen import ZenPackage, PropertyDecoder, global_objects
from native_schema import extract_schema
from localization import Localization

SCHEMA_VERSION = 1


def fingerprint_game(game_dir):
    root = Path(game_dir).resolve()
    paths = [root / "CorsairCove/Binaries/Win64/CorsairCove.exe"]
    paths += list((root / "CorsairCove/Content/Paks").glob("*"))
    files = {}
    for p in sorted(paths):
        if p.is_file() and p.suffix.lower() in (".exe", ".pak", ".utoc", ".ucas"):
            st = p.stat()
            files[p.relative_to(root).as_posix()] = {"size":st.st_size, "mtime_ns":st.st_mtime_ns}
    if not files or not paths[0].exists():
        raise ValueError("未找到游戏主程序和 Content/Paks，请选择 CorsairCove 游戏安装目录。")
    return {"files":files, "digest":hashlib.sha256(json.dumps(files,sort_keys=True).encode()).hexdigest()}


def map_values(raw):
    return {v["key"]: v["value"] for v in raw or []}


def game_path(file):
    return "/" + file.removeprefix("CorsairCove/Content/").removesuffix(".uasset") if file.startswith("/Game/") else "/Game/" + file.removeprefix("CorsairCove/Content/").removesuffix(".uasset")


class AssetReader:
    def __init__(self, game_dir, schema, progress=None):
        self.root = Path(game_dir)
        self.schema = schema
        self.files, self.containers = index_game(game_dir)
        self.globals = global_objects(next(c for c in self.containers if c.path.name == "global.utoc"))
        self.packages, self.decoded, self.errors = {}, {}, []
        self.progress = progress or (lambda message: None)

    def package(self, path):
        if path.startswith("/Game/"):
            path = "CorsairCove/Content/" + path[6:] + ".uasset"
        if path not in self.packages:
            c, i = self.files[path]
            self.packages[path] = ZenPackage(c.extract(i), self.globals)
        return self.packages[path]

    def native_class(self, cls, package):
        if cls.startswith("export:"):
            exp = package.exports[int(cls[7:])]
            parent = self.native_class(package.object_index(exp["super_index"]), package)
            key = package.name
            if key not in self.schema:
                own = PropertyDecoder(self.schema, package).blueprint_fields(exp["index"])
                self.schema[key] = {**own, "name":key, "kind":"class",
                                    "native_root":self.schema[parent].get("native_root", parent),
                                    "properties":own["properties"] + self.schema[parent]["properties"]}
            return key
        if cls in self.schema:
            return cls
        if cls.startswith("/Game/"):
            bp = self.package(cls)
            exp = next(e for e in bp.exports if e["class"] == "BlueprintGeneratedClass")
            self.native_class("export:" + str(exp["index"]), bp)
        return cls

    def exact_object(self, package, index):
        if index == 0xFFFFFFFFFFFFFFFF:
            return None
        if index >> 62 == 0:
            return package.name + "#" + str(index)
        if index >> 62 == 2:
            target = self.package(package.object_index(index))
            export_hash = package.public_hashes[index & 0xFFFFFFFF]
            matches = [e for e in target.exports if e["public_hash"] == export_hash]
            if len(matches) != 1:
                raise FormatError("Imported export hash is not unique")
            return target.name + "#" + str(matches[0]["index"])
        return package.object_index(index)

    def read(self, path):
        z = self.package(path)
        if z.name in self.decoded:
            return self.decoded[z.name]
        source = "CorsairCove/Content/" + z.name[6:] + ".uasset"
        c, i = self.files[source]
        objects, errors = [], []
        for exp in z.exports:
            if exp["class"] in ("BlueprintGeneratedClass", "MaterialInstanceConstant", "DecalComponent"):
                continue
            original_cls = exp["class"]
            try:
                cls = self.native_class(original_cls, z)
                exp["class"] = cls
                obj = PropertyDecoder(self.schema, z).export(exp["index"])
                obj["class"] = original_cls if original_cls.startswith("/Game/") else cls
                obj["native_class"] = self.schema.get(cls,{}).get("native_root",cls)
                obj["template"] = self.exact_object(z, exp["template_index"])
                objects.append(obj)
            except Exception as exc:
                errors.append({"export":exp["name"], "class":original_cls, "error":str(exc)})
            finally:
                exp["class"] = original_cls
        entry = {"objects":objects, "source":source, "evidence":c.evidence(i), "errors":errors}
        entry["evidence"]["asset_sha256"] = hashlib.sha256(z.data).hexdigest()
        self.decoded[z.name] = entry
        self.errors.extend({"source":source, **e} for e in errors)
        return entry

    def resolve_defaults(self):
        """Apply serialized Blueprint templates and verified native constructor defaults."""
        by_id = {o["id"]:o for a in self.decoded.values() for o in a["objects"]}
        complete, pending = set(), set()

        def resolve(obj):
            oid = obj["id"]
            if oid in complete:
                return
            if oid in pending:
                raise FormatError(f"循环的对象模板：{oid}")
            pending.add(oid)
            explicit = copy.deepcopy(obj["properties"])
            obj["serialized_properties"] = explicit
            template = obj.get("template")
            inherited, evidence = {}, {}
            if template and template.startswith("/Game/"):
                if template not in by_id:
                    entry = self.read(template.rsplit("#",1)[0])
                    by_id.update((o["id"],o) for o in entry["objects"])
                parent = by_id.get(template)
                if not parent:
                    raise FormatError(f"无法完整读取对象模板：{template}")
                resolve(parent)
                inherited = copy.deepcopy(parent["properties"])
                evidence = {k:{"inherited_from":template,"definition":v}
                            for k,v in parent["evidence"].items()}
            else:
                definition = self.schema.get(obj.get("native_class",obj["class"]),{})
                inherited = copy.deepcopy(definition.get("defaults",{}))
                evidence = {k:{"native_constructor":definition.get("defaults_evidence",{}).get(k)}
                            for k in inherited}
            inherited.update(explicit)
            evidence.update(obj["evidence"])
            obj["properties"], obj["evidence"] = inherited, evidence
            pending.remove(oid)
            complete.add(oid)
        for obj in list(by_id.values()):
            resolve(obj)

    def selected(self):
        includes = ["/Economy/Resources/DataAssets/", "/Economy/ProductionRules/",
                    "/Economy/ConsumptionCurves/", "/Population/DataAssets/",
                    "/Ships/ShipsDAs/", "/Ships/ShipTiers/", "/Ships/ShipRoles/",
                    "/Ships/ShipLists/", "/Structures/DataAssets/",
                    "/Community/Boosters/", "/Community/Compass/", "/Community/Principles/",
                    "/Captains/DataAssets/"]
        globals_needed = {"DA_PopulationGlobals.uasset", "DA_EconomyGlobals.uasset",
                          "DA_StructuresGlobals.uasset", "DA_ItemsGlobals.uasset",
                          "DA_ContentGlobals.uasset"}
        return sorted(p for p in self.files if p.endswith(".uasset") and (
            any(x in p for x in includes) or
            ("/Globals/" in p and Path(p).name in globals_needed) or
            ("/Scripting/UnlockEvents/" in p) or
            p == "CorsairCove/Content/UI/GameHUD/Placement/DA_ConstructionMenu.uasset"))


def _main(asset):
    objects = asset["objects"]
    stem = Path(asset["source"]).stem
    return next((o for o in objects if o["name"] == stem), None)


def _asset_kind(cls, schema):
    """Recognize future native subclasses through the EXE's reflected inheritance."""
    known = {"CItemDataAsset","CProductionRuleDataAsset","CPopulationTypeDataAsset",
             "CShipDataAsset","CBuildingDataAsset","CStructureDataAsset","CCaptainDataAsset"}
    seen = set()
    current = cls
    while current:
        if current in known:
            return current
        if current in seen:
            raise FormatError(f"循环的原生类型继承：{cls}")
        seen.add(current)
        current = schema.get(current,{}).get("super")
    return cls


def _construction_menu_buildings(asset):
    """Return structures exposed by menu roots, excluding nested input illustrations."""
    main = _main(asset)
    categories = main["properties"].get("CategoriesInternal") if main else None
    if not isinstance(categories,list) or not categories:
        raise FormatError("未能读取建造菜单的顶层分类")
    objects = {o["id"]:o for o in asset["objects"]}
    structures = set()
    for category in categories:
        entries = category.get("ConstructionEntries")
        if not isinstance(entries,list):
            raise FormatError("建造菜单分类缺少顶层入口列表")
        for ref in entries:
            entry = objects.get(ref)
            if not entry:
                raise FormatError(f"无法读取建造菜单顶层入口：{ref}")
            structure = entry["properties"].get("Structure")
            if not isinstance(structure,str) or not structure.startswith("/Game/"):
                raise FormatError(f"建造菜单顶层入口缺少建筑引用：{ref}")
            structures.add(structure)
            # Input_1/Input_2 describe a production-chain illustration. They
            # can retain obsolete assets and do not grant a construction entry.
    if not structures:
        raise FormatError("实际建造菜单没有可读取的建筑入口")
    return structures


def _construction_menu_categories(asset, loc):
    """Read category names, order and direct memberships from the actual menu."""
    available = _construction_menu_buildings(asset)
    main = _main(asset)
    source = main["id"].rsplit("#",1)[0]
    objects = {o["id"]:o for o in asset["objects"]}
    catalog, memberships = [], collections.defaultdict(list)
    for order,category in enumerate(main["properties"]["CategoriesInternal"]):
        name_raw = category.get("CategoryName")
        name = loc.text(name_raw)
        if not name:
            raise FormatError(f"建造菜单分类名称未完整读取：{source} CategoriesInternal[{order}]")
        row = {"id":f"{source}#CategoriesInternal[{order}]",
               "name":name,"name_en":loc.text(name_raw,True) or name,
               "order":order,"source":source,"category_index":order,
               "name_raw":name_raw,"building_ids":[]}
        membership = {key:row[key] for key in ("id","name","order","source","category_index")}
        for ref in category["ConstructionEntries"]:
            structure = objects[ref]["properties"]["Structure"]
            if structure not in row["building_ids"]:
                row["building_ids"].append(structure)
                memberships[structure].append(dict(membership))
        catalog.append(row)
    if set(memberships) != available:
        raise FormatError("建筑分类与顶层可建入口不一致")
    return catalog, dict(memberships)


def _curve(raw, assets):
    if not raw:
        return None
    if raw.get("EditorCurveData", {}).get("Keys"):
        data = raw["EditorCurveData"]
        source = "inline"
    elif raw.get("ExternalCurve"):
        source = raw["ExternalCurve"]
        entry = assets.get(source)
        if not entry or not _main(entry):
            raise FormatError(f"无法读取需求曲线 {source}")
        data = _main(entry)["properties"]["FloatCurve"]
    else:
        return None
    return {"keys":[{"time":k["Time"], "value":k["Value"], "interp_mode":k["InterpMode"],
                     "arrive_tangent":k["ArriveTangent"], "leave_tangent":k["LeaveTangent"],
                     "tangent_weight_mode":k["TangentWeightMode"],
                     "arrive_tangent_weight":k["ArriveTangentWeight"],
                     "leave_tangent_weight":k["LeaveTangentWeight"]} for k in data.get("Keys",[])],
            "pre_infinity_extrap":data.get("PreInfinityExtrap",4),
            "post_infinity_extrap":data.get("PostInfinityExtrap",4),
            "default_value":data.get("DefaultValue",0), "source":source,
            "unit":"items_per_game_minute", "raw":data}


def normalize(assets, schema, loc, game_dir, source_fingerprint):
    data = {k:[] for k in ("resources","buildings","recipes","pirates","ships","technologies","captains")}
    warnings = []
    population_asset = assets["/Game/Globals/DA_PopulationGlobals"]
    population = _main(population_asset)["properties"]
    economy_asset = assets["/Game/Globals/DA_EconomyGlobals"]
    economy = _main(economy_asset)["properties"]
    needs = map_values(population.get("PopulationNeeds"))
    hiring = map_values(population.get("CrewHiringCost"))
    need_distributors = map_values(population.get("NeedDistributorBuilding"))
    enum_names = {name:{v["value"]:v["name"] for v in s.get("values",[])}
                  for name,s in schema.items() if s.get("kind") == "enum"}
    default_curve = _curve(population.get("DefaultConsumptionRate"), assets)
    data["settings"] = {"default_consumption_curve":default_curve,
                        "consumption_unit":"items_per_game_minute",
                        "production_unit":"items_per_game_minute",
                        "global_batch_seconds":economy.get("GlobalBatchConsumptionTimeInSeconds"),
                        "population_raw":population, "economy_raw":economy,
                        "source":population_asset["source"]}
    object_by_id = {o["id"]:o for a in assets.values() for o in a["objects"]}
    ship_lists = {p:_main(a)["properties"].get("Ships",[]) for p,a in assets.items()
                  if "/Ships/ShipLists/" in p and _main(a)}
    available_ships = {s for ships in ship_lists.values() for s in ships}
    construction_menu_id = "/Game/UI/GameHUD/Placement/DA_ConstructionMenu"
    construction_menu = assets.get(construction_menu_id)
    if not construction_menu or not _main(construction_menu):
        raise FormatError("未能读取游戏实际建筑菜单")
    menu_categories, building_categories = _construction_menu_categories(construction_menu,loc)
    data["menu_categories"] = menu_categories
    available_buildings = set(building_categories)

    def base(path, asset, obj, name_key=None, desc_key=None):
        props = obj["properties"]
        value = props.get(name_key) if name_key else None
        return {"id":path, "name":loc.text(value) or obj["name"],
                "name_en":loc.text(value,True) or obj["name"],
                "description":loc.text(props.get(desc_key)) if desc_key else "",
                "source":asset["source"], "evidence":{**asset["evidence"],"fields":obj["evidence"]},
                "raw":props, "serialized_raw":obj.get("serialized_properties",props)}

    resource_by_id, recipe_rules, buildings_by_id = {}, {}, {}
    for path, asset in assets.items():
        obj = _main(asset)
        if not obj:
            continue
        props = obj["properties"]
        cls = _asset_kind(obj.get("native_class",obj["class"]),schema)
        if cls == "CItemDataAsset":
            row = base(path,asset,obj,"ItemName","ItemDescription")
            row.update({"category":enum_names.get("ECItemCategory",{}).get(props.get("Category"),props.get("Category")),
                        "resource_category":props.get("ResourceCategory"),
                        "raid_good":props.get("bIsRaidGood",False),
                        "is_need":props.get("bIsNeed",False),
                        "is_service":props.get("bIsService",False),
                        "weight":props.get("ItemWeight"), "maximum_amount":props.get("MaximumAmount"),
                        "consumption_curve":_curve(props.get("NeedData",{}).get("ConsumptionRate"),assets),
                        "distributor_building_id":need_distributors.get(path)})
            data["resources"].append(row)
            resource_by_id[path] = row
        elif cls == "CProductionRuleDataAsset":
            recipe_rules[path] = (asset,obj)
        elif cls == "CPopulationTypeDataAsset":
            row = base(path,asset,obj,"PopulationName","PopulationDesc")
            row.update({"category":enum_names.get("EPopulationCategory",{}).get(props.get("Category",0),str(props.get("Category"))),
                        "tier":hiring.get(path,{}).get("Tier",0),
                        "hiring_cost":map_values(hiring.get(path,{}).get("Costs")),
                        "required_building_ids":hiring.get(path,{}).get("RequiredBuildings",[]),
                        "needs":[{"resource_id":r, "curve":None} for r in needs.get(path,{}).get("Needs",[])],
                        "needs_explicit":path in needs})
            data["pirates"].append(row)
        elif cls == "CShipDataAsset":
            row = base(path,asset,obj,"ShipName","ShipDescription")
            crew = map_values(props.get("RequiredCrew"))
            capacity = props.get("TotalRequiredCrewAmount")
            construction = collections.Counter()
            for phase in props.get("ConstructionConfig",{}).get("ConstructionPhases",[]):
                construction.update(map_values(phase.get("Cost")))
            row.update({"playable":path in available_ships,
                        "ship_list_sources":[p for p,ships in ship_lists.items() if path in ships],
                        "category":("player" if path in available_ships else "preview" if "/Visuals/" in path
                                    else "deprecated" if "/Deprecated/" in path else "npc"),
                        "total_crew_capacity":capacity, "crew":crew,
                        "crew_slots":[{"capacity":capacity,"allowed_pirate_ids":list(crew),"per_type_capacities":crew}],
                        "tier_id":props.get("ShipTier"),"role_id":props.get("ShipRole"),
                        "stats":props.get("ShipStats",{}), "construction":dict(construction)})
            data["ships"].append(row)
        elif cls in ("CBuildingDataAsset","CStructureDataAsset"):
            row = base(path,asset,obj,"StructureName","StructureDescription")
            configs = [object_by_id[r] for r in props.get("StructureDataConfigs",[]) if r in object_by_id]
            jobs = next((c["properties"] for c in configs if c["class"] == "CStructureJobsDataConfig"),None)
            worker_count = jobs.get("EmploymentCount") if jobs else None
            workers = {jobs["WorkerType"]:worker_count} if jobs and jobs.get("WorkerType") and worker_count is not None else ({} if jobs is None else None)
            production = [c["properties"] for c in configs if c["class"] == "CStructureProductionDataConfig"]
            row.update({"recipe_ids":[], "production_rule_ids":[p["ProductionRule"] for p in production if p.get("ProductionRule")],
                        "construction":map_values(props.get("ConstructionCost")), "workers":workers,
                        "category":"production" if production else "other",
                        "configs":configs, "related_building_ids":props.get("RelatedBuildings",[]),
                        "variant_of":props.get("NonVariantAsset"), "buildable":path in available_buildings,
                        "menu_categories":copy.deepcopy(building_categories.get(path,[])),
                        "availability_source":construction_menu_id})
            data["buildings"].append(row)
            buildings_by_id[path] = row
        elif cls == "CCaptainDataAsset":
            row = base(path,asset,obj,"CaptainName","CaptainBio")
            row["category"] = "enemy" if "/Ennemies/" in path else "captain"
            data["captains"].append(row)

    missing_ships = available_ships - {s["id"] for s in data["ships"]}
    missing_buildings = available_buildings - set(buildings_by_id)
    if missing_ships:
        raise FormatError("实际造船清单存在未完整读取的舰船：" + ", ".join(sorted(missing_ships)))
    if missing_buildings:
        raise FormatError("实际建造菜单存在未完整读取的建筑：" + ", ".join(sorted(missing_buildings)))

    for pirate in data["pirates"]:
        for need in pirate["needs"]:
            resource = resource_by_id.get(need["resource_id"])
            if resource is None:
                raise FormatError(f"船员需求资源缺失：{need['resource_id']}")
            need["curve"] = resource["consumption_curve"]
            need["distributor_building_id"] = resource["distributor_building_id"]

    for rule_id,(asset,obj) in recipe_rules.items():
        props = obj["properties"]
        associated = [b for b in data["buildings"] if rule_id in b["production_rule_ids"]]
        # Keep every cooked production rule searchable, including unused rules.
        for building in associated or [None]:
            row = base(rule_id,asset,obj)
            output = props.get("OutputGood",{})
            output_id = output.get("Item")
            inputs = {i["Item"]:i.get("AmountPerConversion") for i in props.get("InputGoods",[]) if i.get("Item")}
            row.update({"id":rule_id + ("@" + building["id"].rsplit("/",1)[-1] if building else ""),
                        "rule_id":rule_id, "building_id":building["id"] if building else None,
                        "name":building["name"] if building else resource_by_id.get(output_id,{}).get("name",obj["name"]),
                        "name_en":building["name_en"] if building else obj["name"],
                        "cycle_seconds":60, "inputs":inputs,
                        "outputs":{output_id:output.get("AmountPerConversion")} if output_id else {},
                        "workers":building["workers"] if building else None,
                        "construction_cost":building["construction"] if building else {},
                        "menu_categories":copy.deepcopy(building["menu_categories"]) if building else [],
                        "active":building is not None and building["buildable"] and not building.get("variant_of") and output_id is not None,
                        "category":"production" if output_id else "distribution_without_output_item",
                        "default":props.get("bIsDefaultProductionChain",True),
                        "rate_evidence":"AmountPerConversion is displayed by native GetDisplayedProductionAmountPerMinute_Base"})
            row["enabled"], row["is_default"] = row["active"], row["default"]
            data["recipes"].append(row)
            if building:
                building["recipe_ids"].append(row["id"])

    def action_technologies(value, seen=None):
        seen = set() if seen is None else seen
        found = set()
        if isinstance(value,dict):
            for key,v in value.items():
                if key == "DataAsset" and isinstance(v,str) and "/Community/Boosters/" in v:
                    found.add(v)
                if key == "ActionListAsset" and v not in seen:
                    seen.add(v)
                    action_asset = assets.get(v)
                    if action_asset and _main(action_asset):
                        found.update(action_technologies(_main(action_asset)["properties"],seen))
                elif isinstance(v,(list,dict)):
                    found.update(action_technologies(v,seen))
        elif isinstance(value,list):
            for v in value:
                found.update(action_technologies(v,seen))
        return found

    tech_unlocks = collections.defaultdict(list)
    for path,asset in assets.items():
        if "/Community/Compass/" not in path or not _main(asset):
            continue
        node = _main(asset)["properties"].get("Data",{})
        for tid in action_technologies(node):
            tech_unlocks[tid].append({"source":path, "point_types":node.get("PointTypes",[]),
                                     "points_to_unlock":node.get("PointsToUnlock"),
                                     "thresholds":node.get("UnlockThresholds",[]), "raw":node})
    compass_locations = collections.defaultdict(list)
    compass_categories = []
    for path,asset in assets.items():
        obj = _main(asset)
        if not obj or obj.get("native_class") != "CPrincipleDataAsset":
            continue
        props = obj["properties"]
        layout = props.get("CompassNodeDataV2",{}).get("Nodes",[])
        if not layout:
            continue
        point_type = props.get("PointType")
        category_id = enum_names.get("ECPrinciplePointType",{}).get(point_type)
        if not category_id:
            raise FormatError(f"无法读取指南针类别：{path}")
        category_id = category_id.rsplit("::",1)[-1]
        category_name = loc.text(props.get("Name"))
        if not category_name:
            raise FormatError(f"指南针类别名称缺失：{path}")
        ring = 0
        for slot,group in enumerate(layout):
            subnodes = group.get("SubNodes",[])
            if not subnodes:
                continue
            # The layout alternates unlock groups and progress-only slots.
            # Count the actual ordered groups, never a booster's effect level.
            ring += 1
            for ref in subnodes:
                node_asset = assets.get(ref)
                node = _main(node_asset) if node_asset else None
                if not node:
                    raise FormatError(f"指南针布局节点未完整读取：{ref}")
                for tech_id in action_technologies(node["properties"]):
                    location = {"category_id":category_id,"category_name":category_name,
                                "ring":ring,"layout_slot":slot,"source":ref,
                                "principle_source":path,
                                "layout_field":"CompassNodeDataV2.Nodes"}
                    if location not in compass_locations[tech_id]:
                        compass_locations[tech_id].append(location)
        compass_categories.append({"id":category_id,"name":category_name,
                                   "point_type":point_type,"ring_count":ring,"source":path})
    data["settings"]["compass_categories"] = sorted(compass_categories,key=lambda c:c["point_type"])
    # Ship milestone actions use the ordered threshold nodes, including cross
    # principle unlocks. They are not named after the ship's population tier.
    def unlocked_assets(value, seen=None):
        seen = set() if seen is None else seen
        found = set()
        if isinstance(value,dict):
            kind, payload = value.get("type"), value.get("value",{})
            if isinstance(payload,dict) and kind in (
                    "CActionSetShipUnlockState", "CActionSetBuildingUnlockState",
                    "CActionSetBuildingAvailabilityState", "CActionSetContentUnlockStateRecursive"):
                if payload.get("NewState") == 1 and payload.get("DataAsset"):
                    found.add(payload["DataAsset"])
            for key,v in value.items():
                if key == "ActionListAsset" and isinstance(v,str) and v not in seen:
                    seen.add(v)
                    action = assets.get(v)
                    if not action or not _main(action):
                        raise FormatError(f"指南针动作列表未完整读取：{v}")
                    found.update(unlocked_assets(_main(action)["properties"],seen))
                elif isinstance(v,(dict,list)):
                    found.update(unlocked_assets(v,seen))
        elif isinstance(value,list):
            for v in value:
                found.update(unlocked_assets(v,seen))
        return found

    category_by_point = {c["point_type"]:c for c in compass_categories}
    ship_ids = {s["id"] for s in data["ships"]}
    unlock_nodes = []
    ship_milestones = collections.defaultdict(set)
    building_milestones = collections.defaultdict(set)
    for path,asset in assets.items():
        if "/Community/Compass/" not in path or not _main(asset):
            continue
        node = _main(asset)["properties"].get("Data",{})
        targets = unlocked_assets(node.get("UnlockAction",{}))
        thresholds = node.get("UnlockThresholds",[])
        if not targets or not thresholds:
            continue
        unlock_nodes.append((path,targets,thresholds))
        if len(thresholds) == 1:
            t = thresholds[0]
            if targets & ship_ids:
                ship_milestones[t["PointType"]].add(t["PointValue"])
            if targets & set(buildings_by_id) and node.get("PointsToUnlock"):
                building_milestones[t["PointType"]].add(t["PointValue"])
    for path,targets,thresholds in unlock_nodes:
        for aid in sorted(targets):
            for t in thresholds:
                cat = category_by_point.get(t.get("PointType"))
                milestones = ship_milestones if aid in ship_ids else building_milestones
                ordered = sorted(milestones.get(t.get("PointType"),[]))
                if not cat or t.get("PointValue") not in ordered:
                    continue
                # Building subnodes have their authoritative layout locations
                # already; only annotate a missing target once from milestones.
                if aid not in ship_ids and aid in compass_locations:
                    continue
                location = {"category_id":cat["id"],"category_name":cat["name"],
                            "point_type":cat["point_type"],
                            "ring":ordered.index(t["PointValue"])+1,
                            "threshold":t["PointValue"],"source":path,
                            "principle_source":cat["source"],
                            "layout_field":"Data.UnlockThresholds (ordered milestones)",
                            "cross_principle":len(thresholds)>1}
                if location not in compass_locations[aid]:
                    compass_locations[aid].append(location)
    initial_availability = collections.defaultdict(list)
    content_source = "/Game/Globals/DA_ContentGlobals"
    content_asset = assets.get(content_source)
    if not content_asset or not _main(content_asset):
        raise FormatError("内容初始状态数据缺失")
    for group in _main(content_asset)["properties"].get("InitialContentAvailability",{}).values():
        for config in group.get("AvailabilityDataArray",[]):
            for aid in config.get("AssetPool",[]):
                initial_availability[aid].append({"source":content_source,
                                                  "game_type":config.get("GameTypeTag"),
                                                  **config.get("AvailabilityData",{})})

    for row in data["ships"] + data["buildings"]:
        locations = sorted(compass_locations[row["id"]],
                           key=lambda x:(x.get("point_type",99),x["ring"],x["source"]))
        initial = initial_availability[row["id"]]
        row.update(compass_locations=locations, initial_availability=initial,
                   availability="compass_unlock" if locations else
                   "initial_unlock" if any(x.get("UnlockState") == 1 for x in initial) else
                   "initial_available" if any(x.get("AvailabilityState") == 1 for x in initial) else
                   "unlock_path_unresolved")

    for path,asset in assets.items():
        if "/Community/Boosters/DA_Booster_" not in path:
            continue
        obj = _main(asset)
        if not obj:
            continue
        props = obj["properties"]
        row = base(path,asset,obj,"BoosterName","BoosterDescription")
        levels = []
        for i,upgrade in enumerate(props.get("BoosterUpgrades",[]),1):
            effects = []
            for ref in upgrade.get("Perks",[]):
                perk = object_by_id.get(ref)
                if not perk:
                    raise FormatError(f"科技效果对象无法解析：{ref}")
                pp = perk["properties"]
                for mref in pp.get("StructurePropertyModifiers",[]):
                    modifier = object_by_id[mref]
                    mp = modifier["properties"]
                    prop_name = enum_names.get("ECStructureNumberProperty",{}).get(mp.get("StructureProperty"))
                    kind = "unsupported"
                    if modifier["class"] == "CStructurePropertyAddValueModifier":
                        kind = {"ProductionOutput":"output_add","ProductionMultiplier":"speed_add_percent"}.get(prop_name,"unsupported")
                    elif modifier["class"] == "CStructurePropertyAddPercentageModifier":
                        kind = {"DepositAdditionalResources":"deposit_capacity_percent",
                                "ProductionOutput":"output_percent","ProductionInput":"input_percent"}.get(prop_name,"unsupported")
                    elif modifier["class"] == "CStructurePropertyChangeProductionRule":
                        kind = "replace_recipe"
                    effect = {"building_ids":pp.get("AffectedStructures",[]),
                                    "target_ids":pp.get("AffectedStructures",[]),
                                    "property":prop_name, "property_enum":mp.get("StructureProperty"),
                                    "modifier_class":modifier["class"],
                                    "kind":kind,
                                    "value":mp.get("ModificationValue",mp.get("ModificationPercent")),
                                    "source":modifier["id"], "raw":mp}
                    if kind == "replace_recipe":
                        effect.update({"old_rule_ids":mp.get("RuleToReplace",[]),
                                       "new_rule_id":mp.get("NewProductionRule"),
                                       "no_change":mp.get("RuleToReplace") == [mp.get("NewProductionRule")]})
                        if effect["no_change"]:
                            warnings.append(f"{row['name']}：当前游戏资产把生产规则替换为同一规则；按资产计算无产率变化，说明文字可能未同步。")
                    effects.append(effect)
                if not pp.get("StructurePropertyModifiers"):
                    kind = "network_level" if perk["class"] == "CPerkIsland" and pp.get("IslandEffectType") == 6 else "unsupported"
                    effects.append({"kind":kind, "modifier_class":perk["class"], "source":ref,
                                    "value":pp.get("LevelValue"),"network_connectors":pp.get("NetworkConnectors",[]), "raw":pp})
            levels.append({"level":i,"effects":effects})
        row.update({"max_level":len(levels), "levels":levels, "level_mode":"replace",
                    "unlock_sources":tech_unlocks[path],
                    "initial_availability":initial_availability[path],
                    "availability":"compass_unlock" if tech_unlocks[path] else "unlock_path_unresolved",
                    "applicable":any(e["kind"] != "unsupported" for lv in levels for e in lv["effects"])})
        locations = compass_locations[path]
        distinct_positions = {(v["category_id"],v["category_name"],v["ring"]) for v in locations}
        if tech_unlocks[path] and not locations:
            raise FormatError(f"科技存在指南针解锁动作，但未能定位其真实类别和环位：{path}")
        single = next(iter(distinct_positions)) if len(distinct_positions) == 1 else (None,None,None)
        row.update({"compass_locations":locations,"compass_category_id":single[0],
                    "compass_category_name":single[1],"compass_ring":single[2]})
        data["technologies"].append(row)

    for key in ("resources","pirates","captains","buildings","ships","recipes","technologies"):
        data[key].sort(key=lambda r:(r.get("name",""),r["id"]))
    data["meta"] = {"schema_version":SCHEMA_VERSION,"game_dir":str(Path(game_dir).resolve()),
                    "imported_at":datetime.datetime.now(datetime.timezone.utc).isoformat(),
                    "source_fingerprint":source_fingerprint,"warnings":warnings,
                    "counts":{k:len(data[k]) for k in ("resources","pirates","captains","buildings","ships","recipes","technologies")},
                    "source_mode":"live_read_only","calculation_status":"base_game_data",
                    "gameplay_verified":False}
    return data


def validate_dataset(data):
    for key in ("resources","pirates","ships","buildings","recipes","technologies"):
        rows = data.get(key)
        if not isinstance(rows,list) or not rows:
            raise FormatError(f"数据库关键类别为空：{key}")
        if len({r["id"] for r in rows}) != len(rows):
            raise FormatError(f"数据库包含重复标识：{key}")
    resources = {r["id"] for r in data["resources"]}
    pirates = {r["id"] for r in data["pirates"]}
    if data.get("meta",{}).get("decode_errors"):
        first = data["meta"]["decode_errors"][0]
        raise FormatError(f"游戏数据未完整解码，保留旧数据库：{first['source']} {first['export']}：{first['error']}")
    for recipe in data["recipes"]:
        for rid, value in {**recipe["inputs"],**recipe["outputs"]}.items():
            if rid not in resources or value is None or not isinstance(value,(int,float)) or not math.isfinite(value) or value < 0:
                raise FormatError(f"生产配方资源/数量未完整读取：{recipe['id']} -> {rid}")
        if recipe["active"]:
            workers = recipe["workers"]
            if not isinstance(workers,dict) or not set(workers).issubset(pirates) or any(
                    not isinstance(n,int) or n < 0 for n in workers.values()):
                raise FormatError(f"生产建筑岗位数未完整读取：{recipe['id']}")
            if not recipe["outputs"]:
                raise FormatError(f"有效生产配方无产出：{recipe['id']}")
    for ship in data["ships"]:
        if ship["playable"]:
            cap = ship["total_crew_capacity"]
            if not isinstance(cap,int) or cap < 0 or not set(ship["crew"]).issubset(pirates):
                raise FormatError(f"舰船船员配置未完整读取：{ship['id']}")
            if any(not isinstance(n,int) or n < 0 for n in ship["crew"].values()) or sum(ship["crew"].values()) < cap:
                raise FormatError(f"舰船无法按可用岗位满员：{ship['id']}")
    if not data["settings"]["default_consumption_curve"]:
        raise FormatError("默认消费曲线缺失")
    if "\ufffd" in json.dumps(data,ensure_ascii=False):
        raise FormatError("数据库出现无效字符替换符，未覆盖旧数据库")
    return True


def import_game_data(game_dir, progress=None):
    notify = progress or (lambda message:None)
    root = Path(game_dir).resolve()
    before = fingerprint_game(root)
    notify("正在从当前游戏主程序读取属性定义……")
    schema = extract_schema(root / "CorsairCove/Binaries/Win64/CorsairCove.exe")
    notify("正在读取游戏资源包目录……")
    reader = AssetReader(root,schema,notify)
    paths = reader.selected()
    for i,path in enumerate(paths):
        if i % 40 == 0:
            notify(f"读取资源数据 {i}/{len(paths)}")
        reader.read(path)
    notify("正在读取蓝图模板的继承默认值……")
    reader.resolve_defaults()
    notify("正在读取游戏简体中文名称和说明……")
    loc = Localization(root)
    notify("正在连接船员需求、生产链和科技效果……")
    data = normalize(reader.decoded,schema,loc,root,before)
    from supply_import import extract_supply_routes
    notify("正在读取科技建筑的手动补给来源……")
    extract_supply_routes(reader,data,loc)
    data["meta"]["decode_errors"] = reader.errors
    data["meta"]["containers"] = [{"name":c.path.name,"sha256":hashlib.sha256(c.data).hexdigest()} for c in reader.containers]
    data["meta"]["exe_sha256"] = hashlib.sha256((root / "CorsairCove/Binaries/Win64/CorsairCove.exe").read_bytes()).hexdigest()
    data["meta"]["localization_sources"] = loc.sources
    if fingerprint_game(root) != before:
        raise FormatError("读取期间游戏文件发生变化，请等待游戏更新完成后重试。")
    validate_dataset(data)
    return data


if __name__ == "__main__":
    import sys
    game = Path(sys.argv[1] if len(sys.argv)>1 else Path(__file__).resolve().parents[2])
    output = Path(sys.argv[2] if len(sys.argv)>2 else Path(__file__).resolve().parents[1]/"data/dataset.json")
    data = import_game_data(game, print)
    output.parent.mkdir(parents=True,exist_ok=True)
    temporary = output.with_suffix(".tmp")
    temporary.write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding="utf-8")
    temporary.replace(output)
    print(data["meta"]["counts"])
