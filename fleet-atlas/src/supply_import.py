"""Read manual building exchanges separately from continuous production.

The event/flow prefix reader stops before unsupported state-tree and UI pin
payloads. Evidence names every decoded property; it never claims full decoding.
"""
from __future__ import annotations
import collections
import copy
import math
from pathlib import Path
from iostore import Reader, FormatError
from zen import PropertyDecoder, unversioned_header


def _prefix(reader, path, class_name, last_field):
    package = reader.package(path)
    records = []
    schema = reader.schema[class_name]
    stop_index = next(i for i,p in enumerate(schema["properties"]) if p["name"] == last_field)
    for export in package.exports:
        if export["class"] != class_name:
            continue
        binary = Reader(package.data,export["offset"])
        decoder = PropertyDecoder(reader.schema,package)
        fields = copy.deepcopy(schema.get("defaults",{}))
        evidence = {k:{"native_constructor":v} for k,v in schema.get("defaults_evidence",{}).items()}
        remaining = []
        for index,zero in unversioned_header(binary):
            prop = schema["properties"][index]
            if index > stop_index:
                remaining.append(prop["name"])
                continue
            start = binary.pos
            fields[prop["name"]] = decoder.zero(prop) if zero else decoder.value(binary,prop)
            evidence[prop["name"]] = {"property_index":index,"offset":start,
                                      "length":binary.pos-start,"zero":zero}
        records.append({"source":path,"export":export["name"],"class":class_name,
                        "properties":fields,"evidence":evidence,
                        "partial":True,"not_decoded":remaining})
    return records


def extract_supply_routes(reader, data, loc):
    """Extract fixed item exchanges reachable from building event imports.

    A unique event import and a verified choice reference establish discovery,
    but not repeatability of its surrounding trigger flow. Such routes remain
    browseable and cannot replace sustained production in the calculator.
    """
    resources = {r["id"] for r in data["resources"]}
    objects = {o["id"]:o for a in reader.decoded.values() for o in a["objects"]}
    routes, inspected, skipped = [], [], []

    def read_main(path):
        asset = reader.read(path)
        return next((o for o in asset["objects"] if o["name"] == Path(asset["source"]).stem),None)

    def item_actions(value, seen=None):
        seen = set() if seen is None else seen
        changes = collections.Counter()
        actions = value.get("Actions",[])
        for action in actions:
            kind, props = action.get("type"), action.get("value",{})
            if kind == "CActionActionListAsset":
                ref = props.get("ActionListAsset")
                if not ref or ref in seen:
                    raise FormatError("手动补给动作存在无法确认的递归引用")
                seen.add(ref)
                obj = read_main(ref)
                if not obj:
                    raise FormatError("手动补给动作缺失")
                changes.update(item_actions(obj["properties"].get("ActionList",{}),seen))
            elif kind == "CActionChangeItems":
                amount, rid = props.get("ChangeAmount"),props.get("ItemAsset")
                provider = props.get("ChangeAmountProvider",{})
                if (props.get("Operator") != 0 or provider.get("type") is not None or
                    rid not in resources or not isinstance(amount,(int,float)) or not math.isfinite(amount)):
                    raise FormatError("手动补给包含动态数值或未支持的物品运算")
                changes[rid] += amount
            else:
                raise FormatError(f"手动补给包含未核实动作：{kind}")
        return changes

    for building in data["buildings"]:
        if not building.get("buildable") or building.get("variant_of"):
            continue
        for config in building.get("configs",[]):
            for effect_id in config.get("properties",{}).get("DecorationEffects",[]):
                effect = objects.get(effect_id,{})
                if effect.get("class") != "CDecorationTriggerFlow":
                    continue
                for trigger in effect["properties"].get("FlowActions",[]):
                    flow_id = trigger.get("FlowAssetTemplate")
                    if not flow_id:
                        continue
                    try:
                        flow = reader.package(flow_id)
                        events = []
                        for ref in flow.imported_names:
                            if not ref.startswith("/Game/Scripting/Community/Events/EventAssets/"):
                                continue
                            package = reader.package(ref)
                            if any(e["class"] == "CCommunityEventDefinition" for e in package.exports):
                                events.append(ref)
                        if len(events) != 1:
                            skipped.append({"flow":flow_id,"reason":"未找到唯一社区事件引用"})
                            continue
                        event_id = events[0]
                        event_rows = _prefix(reader,event_id,"CCommunityEventDefinition","FlowGraph")
                        if len(event_rows) != 1:
                            raise FormatError("社区事件前缀不是唯一记录")
                        event = event_rows[0]
                        props = event["properties"]
                        graph_id = props.get("FlowGraph")
                        if not graph_id or props.get("RuntimeType") != 2:
                            skipped.append({"flow":flow_id,"reason":"不是已确认的FlowGraph事件"})
                            continue
                        scenes = _prefix(reader,graph_id,"CCENodeShowChoiceScene","PlayerChoices")
                        inspected.append(event)
                        inspected.extend(scenes)
                        for scene in scenes:
                            for choice_id in scene["properties"].get("PlayerChoices",{}).get("ChoiceAssets",[]):
                                choice = read_main(choice_id)
                                if not choice:
                                    raise FormatError("补给选项未完整解析")
                                choice_data = choice["properties"].get("ChoiceData",{})
                                changes = item_actions({"Actions":choice_data.get("Actions",[])})
                                action_sources = []
                                for action_id in choice_data.get("ActionListAssets",[]):
                                    action = read_main(action_id)
                                    if not action:
                                        raise FormatError("补给选项动作未完整解析")
                                    changes.update(item_actions(action["properties"].get("ActionList",{})))
                                    action_sources.append(action_id)
                                outputs = {k:v for k,v in changes.items() if v>0}
                                if not outputs:
                                    continue
                                inputs = {k:-v for k,v in changes.items() if v<0}
                                if not inputs:
                                    skipped.append({"choice":choice_id,
                                        "reason":"只含发放动作，未核实后续债务/事件成本；不作为完整兑换来源"})
                                    continue
                                conditions = [choice_data.get(k) for k in ("VisibilityCondition","UsabilityConditions")]
                                conditional = any(v and v.get("type") for v in conditions)
                                rid = choice_id + "@" + building["id"].rsplit("/",1)[-1]
                                routes.append({"id":rid,
                                    "name":building["name"]+" · "+(loc.text(choice_data.get("Title")) or "手动兑换"),
                                    "building_id":building["id"],"outputs":outputs,"inputs":inputs,
                                    "source_kind":"manual_event","manual_required":True,
                                    "cooldown_seconds":props.get("CooldownSeconds"),
                                    "cooldown_group_id":event_id,"repeatable":None,"selectable":False,
                                    "event_type":props.get("Type"),
                                    "event_type_name":next((x["name"] for x in reader.schema["ECCommunityEventType"]["values"] if x["value"]==props.get("Type")),"unknown"),
                                    "compass_locations":copy.deepcopy(building.get("compass_locations",[])),
                                    "source":choice_id,"action_sources":action_sources,
                                    "trigger_flow":flow_id,"event_source":event_id,
                                    "flow_link_evidence":"唯一事件包引用；未完整解析建筑触发流的所有执行连线",
                                    "trigger_cooldown_seconds":trigger.get("Cooldown"),
                                    "cooldown_per_building":trigger.get("bUseCooldownPerStructureInstance"),
                                    "conditions_present":conditional,
                                    "note":"手动事件兑换；重复触发及冷却实际作用范围尚未核实，仅展示每次兑换，不计入持续产能。",
                                    "evidence":{"event":event,"scene":scene,
                                                "choice_fields":choice.get("evidence",{}),
                                                "trigger_raw":trigger}})
                    except (FormatError,KeyError,ValueError) as exc:
                        skipped.append({"flow":flow_id,"reason":str(exc)})
    unique = {r["id"]:r for r in routes}
    data["supply_routes"] = sorted(unique.values(),key=lambda r:(r["name"],r["id"]))
    data["meta"]["supply_route_audit"] = {
        "route_count":len(unique),"selectable_count":sum(r["selectable"] for r in unique.values()),
        "partial_prefix_records":len(inspected),"skipped":skipped,
        "limits":"社区事件和选项节点只读取已列明的前缀字段；未解码StateTree和UI连线，不据此推断重复性。"}
    return data["supply_routes"]
