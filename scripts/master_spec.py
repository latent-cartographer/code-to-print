"""Resolve the project's print-spec schema and the adaptive planner handoff exactly once."""
from __future__ import annotations

from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path

from assembly_geometry import number, positive, require
from adaptive_scoring import DENSITIES

STYLES = {"octagonal": "octagonal_chamfer", "circular": "circular_plinth", "none": "none"}


def read_object(path):
    def unique(pairs):
        values = {}
        for k, v in pairs:
            require(k not in values, f"{path}: duplicate field {k}")
            values[k] = v
        return values
    values = json.loads(Path(path).read_text(encoding="utf-8"), object_pairs_hook=unique)
    require(isinstance(values, dict), f"{path}: expected a JSON object")
    return values


def check_schema(value, schema, label="spec"):
    """Check the finite scalar, array and object subset used by print_spec.schema.json."""
    kind = schema["type"]
    if kind == "object":
        require(isinstance(value, dict), f"{label} must be an object")
        for k, v in value.items():
            require(k in schema["properties"], f"unknown field {label}.{k}")
            check_schema(v, schema["properties"][k], label+"."+k)
    elif kind == "array":
        require(isinstance(value, list) and schema.get("minItems", 1) <= len(value)
                <= schema.get("maxItems", len(value)), f"invalid array {label}")
        for item in value:
            check_schema(item, schema["items"], label)
    elif kind == "number":
        number(value, label)
    else:
        require(type(value) is {"string": str, "integer": int, "boolean": bool}[kind], f"invalid {label}")
    if "enum" in schema:
        require(value in schema["enum"], f"invalid {label}, expected one of {schema['enum']}")


def _choose_template(templates, printer, process, material):
    if material != "PLA":
        return None
    machine = f"{printer['model']} {printer['nozzle_mm']:g} nozzle"
    for path in sorted(templates.glob("bambu_*_process.json")):
        profile = read_object(path)
        if machine not in profile["compatible_printers"]:
            continue
        sha = sha256(path.read_bytes()).hexdigest()
        height = float(profile["layer_height"])
        if process.get("profile_sha256", sha) == sha and process.get("layer_height_mm", height) == height:
            process.update(layer_height_mm=height, profile_sha256=sha)
            return path
    return None


def _profile_settings(path):
    if path is None:
        return {}
    p = read_object(path)
    return dict(layer_height_mm=float(p["layer_height"]), wall_loops=int(p["wall_loops"]),
                wall_sequence=p["wall_sequence"], sparse_infill=p["sparse_infill_density"]+" "+p["sparse_infill_pattern"],
                support_type=p["support_type"]+" / "+p["support_style"],
                support_threshold_angle_deg=float(p["support_threshold_angle"]),
                support_on_build_plate_only=p["support_on_build_plate_only"]=="1",
                support_top_z_distance_mm=float(p["support_top_z_distance"]),
                support_interface_top_layers=int(p["support_interface_top_layers"]),
                overhang_speeds_mm_s={"3_4":float(p["overhang_3_4_speed"]), "4_4":float(p["overhang_4_4_speed"])},
                brim_mm=float(p["brim_width"]))


def resolve(defaults, templates, spec_path=None, preferences=None, height=None, style=None):
    """CLI height/style override the file. Contradictory explicit machine values are errors."""
    src = read_object(spec_path) if spec_path is not None else {}
    prefs = read_object(preferences) if preferences is not None else {}
    schema = read_object(templates/"print_spec.schema.json")
    supplied_settings = src.pop("bambu_studio_recommended", None)
    d = src.get("display_base", {})
    if isinstance(d, dict) and isinstance(d.get("style"), str):
        d["style"] = STYLES.get(d["style"], d["style"])
    check_schema(src, schema)
    spec = deepcopy(defaults)
    for key, v in src.items():
        if isinstance(v, dict) and key in spec:
            spec[key].update(v)
        else:
            spec[key] = v
    printer, geom, base = spec["printer"], spec["geometry"], spec["display_base"]
    if height is not None:
        geom["target_height_mm"] = height
    if style is not None:
        base["style"] = style
        base["enabled"] = style != "none"
    if not base["enabled"] or base["style"] == "none":
        base.update(style="none", enabled=False)
    base["style"] = STYLES.get(base["style"], base["style"])
    for field in ("target_height_mm", "voxel_remesh_pitch_mm", "min_wall_warning_mm"):
        positive(geom[field], "geometry."+field)
    require(geom["thin_feature_reinforce_mm"] >= 0 and geom["taubin_smooth_iterations"] >= 0,
            "negative geometry parameter")
    require(0 < geom["estimated_effective_fill_ratio"] <= 1, "invalid estimated_effective_fill_ratio")
    require(0 <= geom["overhang_warn_deg"] <= geom["overhang_critical_deg"] <= 90, "invalid overhang angles")
    if base["enabled"]:
        require(0 < base["chamfer_mm"] < base["height_mm"]-1, "invalid chamfer or base height")
        require(0 <= base["inner_recess_mm"] < base["foot_socket_depth_mm"] < base["height_mm"]-.02,
                "invalid recess, socket depth or base height")
        require(base["margin_xy_mm"] >= 0 and base["foot_socket_clearance_xy_mm"] >= 0,
                "invalid display base margin or clearance")
    if "showcase_video" in spec:
        for key in ("duration_sec", "fps"):
            if key in spec["showcase_video"]:
                positive(spec["showcase_video"][key], "showcase_video."+key)
    process = prefs.setdefault("process", {})
    require(isinstance(process, dict), "process must be an object")
    material = prefs.setdefault("material", "PLA")
    require(isinstance(material, str) and material in (*DENSITIES, "custom"), "invalid material")
    if material != "PLA" and "pla_density_g_per_cm3" not in src.get("geometry", {}):
        geom["pla_density_g_per_cm3"] = DENSITIES.get(material)
    for group, field, target, key in (("printer", "nozzle_mm", prefs, "nozzle_mm"),
                                      ("printer", "model", process, "printer"),
                                      ("geometry", "pla_density_g_per_cm3", prefs, "density_g_cm3")):
        if key in target and field in src.get(group, {}):
            require(target[key] == spec[group][field], f"conflict between spec.{group}.{field} and preferences.{key}")
        spec[group][field] = target.setdefault(key, spec[group][field])
    check_schema(printer, schema["properties"]["printer"], "printer")
    require(min(printer["build_volume_mm"]) > 2 and printer["model"].strip(), "invalid printer dimensions or model")
    require(.1 <= positive(prefs["density_g_cm3"], "density_g_cm3") <= 5, "invalid density_g_cm3")
    profile = _choose_template(templates, printer, process, material)
    spec["bambu_studio_recommended"] = _profile_settings(profile)
    require(supplied_settings is None or supplied_settings == spec["bambu_studio_recommended"],
            "bambu_studio_recommended is derived from the matching template, remove incompatible overrides")
    return spec, prefs, profile
