"""Explicit user preferences and comparative, dimensionless scores. No strength predictions."""
from __future__ import annotations

import json
from pathlib import Path
import math

import numpy as np

from assembly_geometry import keys, number, positive, require, vector
from joint_acceptance import validate_inputs

METRICS = ("motion", "load", "printability", "seam", "assembly", "fit")
PROFILES = {
    "balanced":     (.41, .19, .12, .10, .08, .10),
    "mobility":     (.71, .10, .05, .04, .04, .06),
    "printability": (.13, .12, .31, .07, .17, .20),
    "display":      (.05, .25, .10, .37, .10, .13),
}
# Illustrative solid densities. The user may substitute a specific filament value.
DENSITIES = {"PLA": 1.24, "PETG": 1.27, "ABS": 1.04}
MOVING = ("ball", "swivel", "hinge")
FIXED = ("peg", "d_peg", "dowel", "magnet")


def settings(profile=None, path=None):
    raw = json.loads(Path(path).read_text(encoding="utf-8")) if path is not None else {}
    keys(raw, [], ["profile", "material", "density_g_cm3", "nozzle_mm", "radial_clearance_mm",
                   "allow_hardware", "required", "targets", "holding_nmm", "weights", "min_hold_ratio",
                   "process", "holding_evidence", "search_budget", "static_supports"])
    validate_inputs(raw)
    require(type(raw.get("static_supports", False)) is bool, "static_supports must be boolean")
    if "search_budget" in raw:
        require(type(raw["search_budget"]) is int and raw["search_budget"] > 0, "invalid search_budget")
    profile = profile if profile is not None else raw.get("profile", "balanced")
    require(isinstance(profile, str) and profile in PROFILES, "invalid profile")
    weights = raw.get("weights", dict(zip(METRICS, PROFILES[profile])))
    keys(weights, METRICS)
    values = [number(weights[k], k) for k in METRICS]
    total = sum(values)
    require(min(values) >= 0 and math.isfinite(total) and total > 0, "invalid weights")
    material = raw.get("material", "PLA")
    require(isinstance(material, str) and material in (*DENSITIES, "custom"), "invalid material")
    density = positive(raw.get("density_g_cm3", DENSITIES.get(material)), "density_g_cm3")
    nozzle = positive(raw.get("nozzle_mm", .4), "nozzle_mm")
    gap = positive(raw.get("radial_clearance_mm", .18), "radial_clearance_mm")
    ratio = positive(raw.get("min_hold_ratio", 1.2), "min_hold_ratio")
    hardware = raw.get("allow_hardware", True)
    require(.1 <= density <= 5 and .2 <= nozzle <= .8 and .10 <= gap <= .35 and 1 <= ratio <= 10,
            "invalid density, nozzle, clearance or minimum holding ratio")
    require(isinstance(hardware, bool), "allow_hardware must be a boolean")
    for k in ("required", "targets", "holding_nmm"):
        require(isinstance(raw.get(k, {}), dict), f"{k} must be an object")
    for name, mode in raw.get("required", {}).items():
        require(mode in (*FIXED, *MOVING, "moving", "fixed"), f"{name}: unknown required type")
    for name, axes in raw.get("targets", {}).items():
        keys(axes, [], "XYZ")
        require(axes, f"{name}: expected at least one target axis")
        for label, bounds in axes.items():
            lo, hi = vector(bounds, 2, "target range")
            require(-180 <= lo <= 0 <= hi <= 180 and lo < hi, f"{name}: invalid target on {label}")
    for name, measurements in raw.get("holding_nmm", {}).items():
        require(isinstance(measurements, dict) and measurements, f"{name}: expected candidate measurements")
        for value in measurements.values():
            require(number(value, "holding_nmm") >= 0, "negative measured torque")
    return dict(profile=profile, weights=dict(zip(METRICS, [v/total for v in values])),
                custom_weights="weights" in raw, density_g_cm3=density, nozzle_mm=nozzle,
                material=material, radial_clearance_mm=gap, min_hold_ratio=ratio,
                allow_hardware=hardware, required=raw.get("required", {}),
                targets=raw.get("targets", {}), holding_nmm=raw.get("holding_nmm", {}),
                process=raw.get("process", {}), holding_evidence=raw.get("holding_evidence", {}),
                **({"static_supports": raw["static_supports"]} if "static_supports" in raw else {}),
                **({"search_budget": raw["search_budget"]} if "search_budget" in raw else {}))


def targets_for(name):
    if name.startswith(("shin_", "forearm_")):
        return {"X": [0, 90]}
    if name.startswith("hand_"):
        return {"Z": [-60, 60]}
    if name in ("lower", "torso"):
        return {"X": [-10, 10], "Y": [-10, 10], "Z": [-35, 35]}
    if name.startswith("upper_arm_"):
        # The automatic shoulder frame uses world +Z as local X on both
        # sides. A forward sweep therefore changes sign under reflection.
        forward = [-45, 15] if name == "upper_arm_pos_x" else [-15, 45]
        return {"X": forward, "Y": [-25, 25], "Z": [-50, 50]}
    return {"X": [-15, 15], "Y": [-15, 15], "Z": [-60, 60]}


def check_policy(cfg, child, kind, joints):
    mode = cfg["required"].get(child)
    if mode is not None:
        permitted = MOVING if mode == "moving" else FIXED if mode == "fixed" else (mode,)
        require(kind in permitted, f"required type: {mode}")
    require(cfg["allow_hardware"] or all(j["type"] not in ("hinge", "magnet") for j in joints),
            "hardware disabled")


def coverage(targets, ranges):
    """Each requested axis counts equally. Extra travel cannot cancel a missing axis."""
    total = 0.
    for label, (lo, hi) in targets.items():
        left, right = ranges.get(label, (0., 0.))
        total += (min(hi, right)-max(lo, left))/(hi-lo)
    return total / len(targets)


def clamp(x):
    return min(1., max(0., float(x)))


def scores(cfg, kind, info, target, ranges, torque, measured, surfaces, removed, section, wall, *,
           provisional=False, defer_motion=False):
    moving = kind in MOVING
    motion = coverage(target, ranges)
    require(defer_motion or not moving or motion > 0, "no useful travel on requested axes")
    # Direct comparisons can assume a finished assembly. During planning the
    # downstream geometry, print orientations and evidence are not final yet.
    if measured is not None:
        require(measured > 0, "measured holding torque below requested margin (zero)")
    if measured is not None and not provisional:
        require(measured >= torque*cfg["min_hold_ratio"], "measured holding torque below requested margin")
        load = 1.
    elif moving:
        # Compare printed necks at a common 3 mm section. The cube is the
        # diameter dependence of the bending section modulus of a round rod.
        # Slotted shafts use the gross diameter. A metal hinge is evaluated
        # from torque alone, without pretending it is a solid printed rod.
        diameter = info.get("stem_diameter_mm", info.get("shaft_diameter_mm", 3.))
        load = .85/(1 + torque/5.*(3./diameter)**3)
    else:
        load = 1.
    contact = np.mean([clamp(x["bed_contact_mm2"]/12) if x["center_supported"] else 0 for x in surfaces])
    steep = np.mean([x["overhang_gt45_pct"]/100 for x in surfaces])
    printable = .45*contact + .55*clamp(1-3*steep)
    # Volume removed per section area is a comparative proxy for loss of
    # sculpt detail. It includes socket voids. It does not measure visible gap.
    recess = clamp(section.get("rim_under_lip_pct", 0)/100)
    seam = .20*recess + .80/(1 + removed/max(.01, section["area_mm2"])/2)
    assembly = {"hinge": .25, "swivel": .70, "ball": .65, "dowel": .75,
                "magnet": .55, "d_peg": 1., "peg": 1.}[kind]
    gap = info.get("radial_clearance_mm", info.get("side_gap_mm", .2))
    slot = info.get("slot_width_mm", 2*wall)
    nozzle = cfg["nozzle_mm"]
    require(slot >= nozzle and wall+1e-9 >= 2*nozzle, "slot or wall too fine for nozzle")
    # Fit score measures relative feature size, not machine tolerance or material elasticity.
    fit = (.4*clamp(wall/(3*nozzle)) + .3*clamp(slot/(2*nozzle))
           + .3*clamp(gap/(.5*nozzle)))
    metrics = dict(zip(METRICS, [round(100*clamp(x), 2)
                   for x in (motion, load, printable, seam, assembly, fit)]))
    score = sum(cfg["weights"][k] * metrics[k] for k in METRICS)
    return round(score, 3), metrics
