"""Development diagnostic runner; no game writes."""
import collections
import json
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from iostore import index_game
from zen import global_objects, ZenPackage, PropertyDecoder

root = Path(__file__).resolve().parents[2]
files, containers = index_game(root)
globals = global_objects(next(x for x in containers if x.path.name == "global.utoc"))
schema = json.loads((Path(__file__).parent / "native_schema.json").read_text("utf-8"))
selected = [p for p in files if p.endswith(".uasset") and any(
    x in p for x in ["/Economy/", "/Population/DataAssets/", "/Ships/ShipsDAs/",
                    "/Ships/ShipTiers/", "/Ships/ShipRoles/", "/Ships/ShipLists/",
                    "/Structures/DataAssets/", "/Globals/", "/Community/Boosters/",
                    "/Community/Compass/", "/Community/Principles/"])]
out, errors = {}, []
packages = {}


def get_package(path):
    if path.startswith("/Game/"):
        path = "CorsairCove/Content/" + path[6:] + ".uasset"
    if path not in packages:
        c, i = files[path]
        packages[path] = ZenPackage(c.extract(i), globals)
    return packages[path]


def resolve_schema(cls, z):
    if cls.startswith("export:"):
        b = z.exports[int(cls[7:])]
        native = resolve_schema(z.object_index(b["super_index"]), z)
        return native
    if cls in schema:
        return cls
    if cls.startswith("/Game/"):
        parent = get_package(cls)
        b = next(x for x in parent.exports if x["class"] == "BlueprintGeneratedClass")
        native = resolve_schema(parent.object_index(b["super_index"]), parent)
        # Only native properties are currently supported for data-only blueprint classes.
        schema[cls] = schema[native]
        return cls
    return cls


for p in selected:
    z = get_package(p)
    objs = []
    for e in z.exports:
        if e["class"] in ("BlueprintGeneratedClass", "MaterialInstanceConstant", "DecalComponent"):
            continue
        try:
            cls = resolve_schema(e["class"], z)
            original = e["class"]
            e["class"] = cls
            obj = PropertyDecoder(schema, z).export(e["index"])
            e["class"] = original
            objs.append(obj)
        except Exception as exc:
            errors.append({"path": p, "export": e["name"], "class": e["class"], "error": str(exc)})
    out[z.name] = {"objects": objs, "source": p}
folder = Path(__file__).parent
(folder / "decoded_assets.json").write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
(folder / "decode_errors.json").write_text(json.dumps(errors, indent=2))
print("packages", len(out), "ok", sum(len(x["objects"]) for x in out.values()), "errors", len(errors))
print(collections.Counter(e["class"] for e in errors).most_common())
print(json.dumps(errors[:12], indent=2))
