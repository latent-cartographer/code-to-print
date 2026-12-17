"""V4.4. Compare actual geometry on the same cut, then verify the complete assembly."""
from __future__ import annotations

from dataclasses import replace
import json
from pathlib import Path

import numpy as np

from adaptive_scoring import MOVING, check_policy, coverage, scores, settings, targets_for
from articulated_build import moving_cut, pivot_choices, pivot_cut
from articulated_motion import LIMITS, analyze, analyze_joint, check_pose, neutral_check, scene_parts
from joint_acceptance import holding_gate
from assembly_geometry import Assembly, build, check_part, frame, number, positive, require, vector
from assembly_orientation import rank, recommend
from assembly_planner import propose


def initial(source, bed, regions, wall, magnetic, baseline, _scan=None):
    if baseline is not None:
        fixed = json.loads(Path(baseline).read_text(encoding="utf-8"))
        build(source, fixed)
        return fixed, [], []
    check_part(source, "source")
    regions = tuple(regions)
    regular = [r for r in regions if r != "shoulders"]
    if regular:
        # The fixed landmark skeleton may still be split at the shoulders or
        # have long pegs replaced by shorter pivots. Check the real bed at finish.
        lo, hi = np.array(source.bounding_box()).reshape(2, 3)
        provisional_bed = np.maximum(bed, np.linalg.norm(hi-lo)+32).tolist()
        _, fixed, report = propose(source, provisional_bed, regions=regular, wall=wall, magnetic=magnetic,
                                   allow_empty="shoulders" in regions, _scan=_scan)
    else:
        require("shoulders" in regions and not magnetic, "invalid regions")
        fixed = dict(version=1, cuts=[], min_wall_mm=wall)
        report = dict(decisions=[], skipped=[])
    if "shoulders" in regions:
        from adaptive_shoulder import propose_shoulders
        fixed, additions, skipped = propose_shoulders(source, fixed)
        report["decisions"].extend(additions)
        report["skipped"].extend(skipped)
        if "wrists" in regions:
            from adaptive_shoulder import recover_gloves
            recover_gloves(source, fixed, report, magnetic)
    require(fixed["cuts"], "no feasible cut, try a manual --baseline")
    return fixed, report["decisions"], report["skipped"]


def clone(assembly):
    # Solids are immutable. A failed candidate may only mutate its own containers.
    return replace(assembly, parts=assembly.parts.copy(), cuts=assembly.cuts.copy(),
                   guards={k: v.copy() for k, v in assembly.guards.items()}, pin_axes=assembly.pin_axes.copy())


def proposals(cut):
    name = cut["child"]
    waist = name in ("torso", "lower")
    hand = name.startswith("hand_")
    yield "fixed", cut["joints"][0]["type"], None
    if waist:
        diameters = (10, 8)
    elif hand:
        diameters = (5,)
    elif name.startswith("upper_arm_"):
        diameters = (8, 6, 5.5)
    elif name.startswith("shin_"):
        diameters = (8, 6)
    else:
        diameters = (6, 5.5)
    for d in diameters:
        yield f"ball-{d:g}", "ball", d
    d = 8 if waist else 4 if hand else 5 if name == "head" else 6
    yield f"swivel-{d}", "swivel", d
    yield "hinge", "hinge", None


def variants(a, cut, kind, diameter, wall, cfg):
    if kind not in MOVING:
        yield cut
        return
    if kind == "hinge":
        # For the knees +X is lateral. Else preserve the user's local X.
        hinge = pivot_cut(cut, kind)
        if not cut["child"].startswith("shin_"):
            hinge["x_axis"] = frame(cut)[:, 0].tolist()
        yield hinge
        return
    opts = dict(diameter_mm=diameter, radial_clearance_mm=cfg["radial_clearance_mm"])
    trial = pivot_cut(cut, kind, opts)
    if kind == "swivel" and len(cut["joints"]) == 1:
        trial["origin_mm"] = (np.array(cut["origin_mm"]) + frame(cut)[:, :2] @
                              cut["joints"][0].get("offset_mm", [0., 0.])).tolist()
    yield trial
    if kind == "swivel" and cut["child"].startswith("hand_"):
        from adaptive_wrist import wrist_variants
        yield from wrist_variants(a.parts[cut["parent"]], cut, opts, wall)
    if kind == "ball" and cut["child"] == "head":
        more = pivot_choices(a, cut, kind, opts, wall)
        next(more)
        for trial in more:
            params = trial["joints"][0]["options"]
            if params["diameter_mm"] == diameter:
                params.update(opts)
                yield trial


def construct(a, cut, kind, diameter, wall, cfg):
    last = None
    for proposed in variants(a, cut, kind, diameter, wall, cfg):
        trial = clone(a)
        try:
            if kind in MOVING:
                moving_cut(trial, proposed, wall)
            else:
                trial.split(proposed, wall)
            neutral_check(scene_parts(trial)[0])
            return trial, proposed
        except ValueError as err:
            last = err
    raise ValueError(str(last))


def compare(a, cut, cfg, section, wall, usable, step, *, pose=None, provisional=False, later_cuts=False):
    """A standalone comparison can use the current mass as final. A search must defer it."""
    child, parent = cut["child"], cut["parent"]
    target = cfg["targets"].get(child, targets_for(child))
    measured = cfg["holding_nmm"].get(child, {})
    rows, options = [], []
    choices = list(proposals(cut))
    if child=="head" and cfg["required"].get(child)=="swivel":
        # Broad-bearing swivels retain the same reach/radius limit as a small pivot.
        # A larger hollow crown is considered only for a sufficiently wide measured neck.
        from math import pi
        diameter=2*np.sqrt(section.get('area_mm2',0)/pi)
        for d in (8,10,12,14):
            if diameter>=2*d:choices.append((f"swivel-{d}","swivel",d))
    evidence = cfg["holding_evidence"].get(child, {})
    known = {id_ for id_, kind, d in choices if kind in MOVING}
    require(measured.keys() <= known, f"{child}: unknown candidate in holding_nmm")
    require(evidence.keys() <= known, f"{child}: unknown candidate in holding_evidence")
    require(not measured.keys() & evidence.keys(), f"{child}: duplicate holding records")
    requested = (pose or {}).get(child, {})
    for id_, kind, diameter in choices:
        row = dict(id=id_, type=kind, status="rejected", reason="")
        rows.append(row)
        try:
            check_policy(cfg, child, kind, cut["joints"] if kind not in MOVING else [{"type": kind}])
            axes = LIMITS.get(kind, {})
            for axis, angle in requested.items():
                require(axis in axes, f"{child}: requested pose needs axis {axis}")
                lo, hi = axes[axis]
                require(lo <= angle <= hi, f"{child}: requested angle exceeds {axis} scan horizon")
            if kind in MOVING:
                require(axes.keys() & target.keys(), "no useful travel on requested axes")
            trial, proposed = construct(a, cut, kind, diameter, wall, cfg)
            info = trial.cuts[-1]["joints"][0]
            torque, ranges = 0., {}
            if kind in MOVING:
                result = analyze_joint(trial, child, step, cfg["density_g_cm3"], provisional=later_cuts)
                ranges = {axis["label"]: [axis["min_deg"], axis["max_deg"]] for axis in result["axes"]}
                torque = result["holding"]["gravity_bound_nmm"]
            row.update(diameter_mm=info["diameter_mm"], ranges_deg=ranges, gravity_nmm=torque,
                       measured_nmm=measured.get(id_), cut=proposed,
                       offset_from_baseline_mm=round(float(np.linalg.norm(
                           np.array(proposed["origin_mm"])-cut["origin_mm"])), 3))
            # Recompute geometry when the wrist had to move to a different plane.
            local_section = section
            if "area_mm2" not in section or not np.allclose(cut["normal"], proposed["normal"]):
                local_section = dict(area_mm2=section_area(a.parts[parent], proposed))
            removed = max(0., a.parts[parent].volume() - trial.parts[parent].volume()
                          - trial.parts[child].volume())
            surfaces = []
            for part in (parent, child):
                try:
                    surfaces.append(rank(trial, part, usable)["selected"])
                except ValueError:
                    if not later_cuts:
                        raise
                    # A later cut can turn oversized stock into bed-sized parts.
                    surfaces.append(rank(trial, part, np.full(3, np.inf))["selected"])
                    row.setdefault("deferred_bed_fit", []).append(part)
            score, metrics = scores(cfg, kind, info, target, ranges, torque, measured.get(id_),
                                    surfaces, removed, local_section, wall,
                                    provisional=provisional, defer_motion=later_cuts)
            row.update(status="ok", score=score, metrics=metrics, removed_mm3=round(removed, 4),
                       section_mm2=local_section["area_mm2"], print_estimates=surfaces)
            options.append((row, proposed, trial))
        except ValueError as err:
            row.update(reason=str(err))
    # Stable ordering breaks ties in favour of the original, simpler connector.
    options.sort(key=lambda opt: -opt[0]["score"])
    return dict(child=child, target_deg=target, candidates=rows), options


def section_area(solid, cut):
    axes, point = frame(cut).T, np.array(cut["origin_mm"])
    local = solid.transform(np.column_stack([axes, -axes @ point]))
    pieces = local.slice(0).decompose()
    require(pieces, "empty section")
    return float(min(pieces, key=lambda s: np.linalg.norm(np.mean(
        np.array(s.bounds()).reshape(2, 2), axis=0))).area())


class SearchExhausted(RuntimeError):
    """The bounded planner does not know whether a feasible combination exists."""


def support_constraints(cfg, names, pose):
    """Only supporting links that actually exist may receive inferred constraints."""
    explicit = set(pose or {})
    for field in ("required", "targets", "holding_evidence", "holding_nmm"):
        explicit.update(cfg.get(field, {}))
    if not cfg.get("static_supports"):
        return {}
    supports = {n for n in names if n in ("torso", "lower") or n.startswith("shin_")}
    # With no upper-chain candidate, leave support motion available to the planner.
    return {n: "fixed" for n in sorted(supports - explicit)} if names - supports else {}


def plan_adaptive(source,bed,*,regions,wall,magnetic,step,profile=None,preferences=None,baseline=None,
                  pose=None,source_hash=None,validate_export=None):
    """Retry other anatomical sections if a valid fixed cut fails its rotating interface."""
    args=dict(regions=regions,wall=wall,magnetic=magnetic,step=step,profile=profile,
              preferences=preferences,baseline=baseline,pose=pose,source_hash=source_hash,
              validate_export=validate_export)
    if baseline is not None or tuple(regions)!=("neck",):
        return _adaptive(source,bed,**args)
    from assembly_landmarks import scan
    choices=scan(source,regions).get("neck",[])
    require(choices,"no distinct, supported neck valley")
    log=[]
    for hit in choices[:16]:
        if hit.score<.50:continue
        try:
            result=_adaptive(source,bed,**args,_scan={"neck":[hit]})
        except ValueError as exc:
            log.append(dict(section=hit.summary(),reason=str(exc)[:900]))
            continue
        result[2]["selection"]["earlier_sections"]=log
        return result
    raise ValueError(f"no valid pivot on {len(log)} distinct head sections: {log[-1:]}")


def _adaptive(source, bed, *, regions, wall, magnetic, step, profile=None,
                  preferences=None, baseline=None, pose=None, source_hash=None,
                  validate_export=None, _scan=None):
    cfg = settings(profile, preferences)
    require(1 <= number(step, "step_deg") <= 5, "step_deg must be between 1 and 5")
    usable = vector(bed, 3, "build_volume_mm") - [16, 16, 0]
    require(np.all(usable > 0), "bed too small")
    wall = positive(wall, "min_wall_mm")
    fixed, landmarks, skipped = initial(source, bed, regions, wall, magnetic, baseline, _scan)
    wall = positive(fixed.get("min_wall_mm", 1.2), "min_wall_mm")
    cuts = fixed["cuts"]
    names = {cut["child"] for cut in cuts}
    if pose is not None:
        require(isinstance(pose, dict) and pose.keys() <= names, "unknown pose target")
        for angles in pose.values():
            require(isinstance(angles, dict) and angles.keys() <= set("XYZ"), "unknown rotation axis")
            for angle in angles.values():
                number(angle, "pose angle")
        pose = {part: {k: v for k, v in angles.items() if v}
                for part, angles in pose.items() if any(angles.values())}
    for key in ("targets", "required", "holding_nmm", "holding_evidence"):
        require(cfg[key].keys() <= names, f"{key} names absent parts: {sorted(cfg[key].keys()-names)}")
    inferred = support_constraints(cfg, names, pose)
    if inferred:
        cfg["required"] = {**inferred, **cfg["required"]}
    if magnetic:
        for child in names:
            if child.startswith("hand_"):
                require(cfg["required"].get(child, "magnet") in ("magnet", "fixed"),
                        "magnet hands conflict with required type")
                cfg["required"][child] = "magnet"
    by_name = {item["child"]: item for item in landmarks}
    # Score one interface at a time with previous choices present. If a winner
    # prevents a downstream cut or final motion, try its next ranked alternative.
    visits = 0
    budget = cfg.get("search_budget", max(24, 3*len(cuts)))
    history = []
    lo, hi = np.array(source.bounding_box()).reshape(2, 3)

    def finish(a, selected, decisions, holding):
        # All downstream cuts can change mass, clearance and print orientation.
        # Every final check is inside the search so a failed combination backtracks.
        analysis = analyze(a, step, holding, density=cfg["density_g_cm3"], allow_fixed=True)
        for motion in analysis["motion"]:
            child = motion["child"]
            target = cfg["targets"].get(child, targets_for(child))
            ranges = {x["label"]: [x["min_deg"], x["max_deg"]] for x in motion["axes"]}
            require(coverage(target, ranges) > 0, f"{child}: no useful travel on requested axes")
        if pose is not None:
            analysis["pose"] = check_pose(a, analysis, pose)
        rotations, orientations = recommend(a, bed)
        plan = dict(version=4, expected_size_mm=(hi-lo).round(5).tolist(), min_wall_mm=wall, cuts=selected,
                    print_rotations_deg=rotations, holding_nmm=holding, step_deg=step,
                    **{k: cfg[k] for k in ("material", "density_g_cm3", "nozzle_mm", "min_hold_ratio",
                                         "process", "holding_evidence")})
        if source_hash is not None:
            plan["source_sha256"] = source_hash
        if pose is not None:
            plan["requested_pose"] = pose
        gate = holding_gate(a, plan, analysis)
        for child, entry in gate["joints"].items():
            require(entry["status"] != "fail", f"{child}: measured torque below margin in final assembly")
        analysis["holding_gate"] = gate
        if validate_export is not None:
            validate_export(a, plan)
        return a, plan, decisions, orientations, analysis

    def choose(a, index, selected, decisions, holding):
        nonlocal visits
        if index == len(cuts):
            return finish(a, selected, decisions, holding)
        if visits >= budget:
            reason = history[-1]["reason"] if history else "not all cuts visited"
            raise SearchExhausted(f"combination search limit reached ({budget} nodes), feasibility unknown. "
                                  f"Increase search_budget or narrow --regions. Last issue: {reason}")
        visits += 1
        cut = cuts[index]
        name = cut["child"]
        decision, options = compare(a, cut, cfg, by_name.get(name, {}), wall, usable, step,
                                    pose=pose, provisional=True, later_cuts=index+1 < len(cuts))
        for row, resolved, trial in options:
            readings = holding.copy()
            if row["measured_nmm"] is not None:
                readings[name] = row["measured_nmm"]
            try:
                return choose(trial, index+1, selected+[resolved],
                              decisions+[dict(decision, selected=row["id"])], readings)
            except ValueError as err:
                history.append(dict(child=name, candidate=row["id"], reason=str(err)[:500]))
                row.update(status="rejected", reason="incompatible downstream: " + str(err)[:200])
        reasons = " | ".join(f'{r["id"]}: {r["reason"]}' for r in decision["candidates"])
        raise ValueError(f"{name}: no feasible candidate ({reasons})")

    assembly, plan, decisions, orientations, analysis = choose(Assembly({"body": source}), 0, [], [], {})
    selection = dict(version=4, **cfg, inferred_supports=inferred, step_deg=step, min_wall_mm=wall, decisions=decisions,
                     skipped=skipped, nodes_visited=visits, backtracks=history, search_limit=budget)
    return assembly, plan, dict(selection=selection, orientations=orientations,
                                 landmarks=landmarks, skipped=skipped), analysis
