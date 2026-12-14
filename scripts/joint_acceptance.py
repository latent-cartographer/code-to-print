"""V4.1 holding-torque gate, shared by adaptive search and replay.

A process-bound measurement can qualify only the named, fully resolved interface.
Legacy torque hints can rule out a weak design, never qualify it for production.
"""
from __future__ import annotations

import hashlib
import json
import re

import numpy as np
import trimesh as tm

from assembly_geometry import keys, number, positive, require, vector

PROCESS_FIELDS = ("printer", "layer_height_mm", "profile_sha256", "postprocess", "material_lot")
PLAN_FIELDS = ("material", "nozzle_mm", "density_g_cm3", "min_hold_ratio", "process", "holding_evidence",
               "requested_pose")
SHA = re.compile("[0-9a-f]{64}")


def validate_inputs(config):
    process = config.get("process", {})
    keys(process, [], PROCESS_FIELDS)
    for key, value in process.items():
        if key == "layer_height_mm":
            positive(value, key)
        else:
            require(isinstance(value, str) and value.strip(), f"invalid process.{key}")
            if key == "profile_sha256":
                require(SHA.fullmatch(value), "invalid process.profile_sha256")
    ratio = positive(config.get("min_hold_ratio", 1.2), "min_hold_ratio")
    require(1 <= ratio <= 10, "invalid min_hold_ratio")
    if "material" in config:
        require(config["material"] in ("PLA", "ABS", "PETG", "custom"), "invalid material")
    if "nozzle_mm" in config:
        require(.2 <= positive(config["nozzle_mm"], "nozzle_mm") <= .8, "invalid nozzle_mm")
    evidence = config.get("holding_evidence", {})
    require(isinstance(evidence, dict), "holding_evidence must be an object")
    for name, candidates in evidence.items():
        require(isinstance(candidates, dict) and candidates, f"{name}: expected holding evidence by candidate")
        for key, record in candidates.items():
            keys(record, ["fingerprint", "measured_nmm", "sample_id", "cycles"])
            sig = record["fingerprint"]
            require(isinstance(sig, str) and SHA.fullmatch(sig), f"{name}/{key}: invalid fingerprint")
            require(number(record["measured_nmm"], "measured_nmm") >= 0., "negative measured torque")
            require(isinstance(record["sample_id"], str) and record["sample_id"].strip(), "invalid sample_id")
            require(type(record["cycles"]) is int and record["cycles"] >= 0, "invalid cycles")


def _signature(plan, assembly, cut, context):
    """Bind geometry to the source, dimensions, adjacent cuts and actual Z orientation/height."""
    joint = cut["joints"][0]
    dimension = {k: v for k, v in joint.items() if k.endswith(("_mm", "_deg", "_count"))}
    adjacent = {cut["parent"], cut["child"]}
    interfaces = [c for c in plan["cuts"] if c["parent"] in adjacent or c["child"] in adjacent]
    printing = {}
    for part in sorted(adjacent):
        rotation = plan["print_rotations_deg"].get(part, [0., 0., 0.])
        angles = vector(rotation, 3, "print rotation")
        up = tm.transformations.euler_matrix(*np.radians(angles), axes="sxyz")[2, :3]
        verts = assembly.parts[part].to_mesh().vert_properties[:, :3]
        lowest = np.min(np.einsum("ij,j->i", verts, up))
        printing[part] = dict(rotation_deg=angles.tolist(),
                              origin_z_mm=round(float(up @ cut["origin_mm"] - lowest), 6))
    info = dict(schema=1, source=plan.get("source_sha256"), child=cut["child"],
                dimensions=dimension, wall_mm=plan.get("min_wall_mm", 1.2),
                interfaces=interfaces, printing=printing, context=context)
    payload = json.dumps(info, sort_keys=True, allow_nan=False, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest(), printing


def holding_gate(assembly, plan, report):
    """Annotate a completed assembly. Failed replay remains available for research."""
    validate_inputs(plan)
    process, evidence = plan.get("process", {}), plan.get("holding_evidence", {})
    context = {k: plan.get(k) for k in ("material", "density_g_cm3", "nozzle_mm", "process")}
    missing = [k for k, v in context.items() if v is None and k != "process"]
    missing.extend(f"process.{k}" for k in PROCESS_FIELDS if k not in process)
    if not SHA.fullmatch(plan.get("source_sha256") or ""):
        missing.append("source_sha256")
    ratio = plan.get("min_hold_ratio", 1.2)
    cuts = {c["child"]: c for c in assembly.cuts}
    joints = {}
    for m in report["motion"]:
        name, kind, h = m["child"], m["type"], m["holding"]
        cut = cuts[name]
        diameter = cut["joints"][0]["diameter_mm"]
        candidate = "hinge" if kind == "hinge" else f"{kind}-{diameter:g}"
        sig, printing = _signature(plan, assembly, cut, context)
        sample = evidence.get(name, {}).get(candidate)
        required = ratio * h["gravity_bound_nmm"]
        value = h["measured_nmm"]
        status, reason = "pending", "unmeasured"
        if value is not None:
            require(sample is None, f"{name}: supply holding_evidence or a legacy holding_nmm, not both")
            reason = "unbound_legacy_value"
        elif sample:
            if sample["fingerprint"] != sig:
                reason = "stale_fingerprint"
            elif missing:
                reason = "missing_process_metadata"
            else:
                value = sample["measured_nmm"]
                h.update(measured_nmm=value, ratio=round(value/h["gravity_bound_nmm"], 4)
                         if h["gravity_bound_nmm"] > 0 else None)
                status, reason = "pass", "matched_measurement"
        if value is not None and (value <= 0 or value < required):
            status, reason = "fail", "below_minimum"
        joints[name] = dict(candidate=candidate, fingerprint=sig, printing=printing,
                            required_nmm=required, measured_nmm=value, status=status, reason=reason,
                            submitted_record=sample)
    states = {j["status"] for j in joints.values()}
    overall = next((s for s in ("fail", "pending", "pass") if s in states), "not_applicable")
    return dict(status=overall, min_hold_ratio=ratio, process_context=context, missing_metadata=missing,
                source_sha256=plan.get("source_sha256"), joints=joints)


def measurement_template(gate):
    return {"holding_evidence": {
        name: {entry["candidate"]: dict(fingerprint=entry["fingerprint"], measured_nmm=None,
                                        sample_id="", cycles=None)}
        for name, entry in gate["joints"].items()}}
