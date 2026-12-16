"""Rigid motion checks in the shared millimetre model frame, including bought-in hardware."""
from __future__ import annotations

from itertools import combinations
import math

import numpy as np
import trimesh as tm

from assembly_geometry import EPS, frame, number, positive, require, volume

# Each bound is a test horizon, not a guaranteed mechanical stop.
LIMITS = {"hinge": {"X": (-105., 105.)},
          "ball": {"X": (-36., 36.), "Y": (-36., 36.), "Z": (-90., 90.)},
          "swivel": {"Z": (-90., 90.)}}
DENSITY_G_CM3 = 1.24  # illustrative solid polymer, change for actual material/infill


def joint_transform(cut):
    mat = np.eye(4)
    mat[:3, :3] = frame(cut)
    mat[:3, 3] = cut["origin_mm"]
    return mat


def scene_parts(assembly):
    """Map each physical shape to its rigid owner. Hardware is never part of the print plate."""
    shapes = dict(assembly.parts)
    owners = {name: name for name in shapes}
    for cut in assembly.cuts:
        for j in cut["joints"]:
            if "pin" in j:
                owners[j["pin"]] = cut["parent"]
            if j["type"] == "hinge":
                from articulated_hinge import hardware_solids
                for name, shape in hardware_solids(joint_transform(cut), j).items():
                    key = cut["child"] + "/" + name
                    shapes[key] = shape
                    owners[key] = cut["parent"]
    return shapes, owners


def collision(a, b):
    """AABB broad phase followed by an exact mesh intersection at this pose."""
    p, q = a.bounding_box(), b.bounding_box()
    if any(p[i] >= q[i+3] or q[i] >= p[i+3] for i in range(3)):
        return 0.
    return volume(a ^ b)


def neutral_check(shapes):
    worst = 0.
    for a, b in combinations(shapes, 2):
        value = collision(shapes[a], shapes[b])
        require(value <= EPS, f"neutral overlap: {a} / {b} ({value:.5g} mm³)")
        worst = max(worst, value)
    return dict(objects=len(shapes), pairs=math.comb(len(shapes), 2), max_overlap_mm3=worst)


def descendants(cuts, root):
    names = {root}
    # A parent must already exist when its cut is applied.
    for cut in cuts:
        if cut["parent"] in names:
            names.add(cut["child"])
    return names


def mass_center(parts, density=DENSITY_G_CM3):
    total, moment = 0., np.zeros(3)
    for solid in parts:
        buf = solid.to_mesh64()
        mesh = tm.Trimesh(buf.vert_properties[:, :3], buf.tri_verts, process=False)
        total += mesh.volume
        moment += mesh.volume * mesh.center_mass
    return total * density / 1000, moment / total


def turn(center, axis, deg):
    return tm.transformations.rotation_matrix(math.radians(deg), axis, point=center)


def first_interference(shapes, moving, matrix):
    for name in moving:
        placed = shapes[name].transform(matrix[:3])
        for other, fixed in shapes.items():
            if other in moving:
                continue
            overlap = collision(placed, fixed)
            if overlap > EPS:
                return dict(moving=name, fixed=other, overlap_mm3=overlap)


def sweep(shapes, moving, kind, center, label, axis, step):
    lo, hi = LIMITS[kind][label]
    samples = 1
    stops, free = [], []
    for end in (lo, hi):
        safe = 0.
        for i in range(1, math.ceil(abs(end)/step)+1):
            deg = math.copysign(min(i*step, abs(end)), end)
            hit = first_interference(shapes, moving, turn(center, axis, deg))
            samples += 1
            if hit:
                stops.append(dict(deg=deg, **hit))
                break
            safe = deg
        free.append(safe)
    return dict(label=label, axis=axis.tolist(), min_deg=free[0], max_deg=free[1],
                test_horizon_deg=[lo, hi], samples=samples, first_blocked=stops)


def _validate_sweep(step, density):
    require(1 <= number(step, "step_deg") <= 5, "step_deg must be between 1 and 5")
    positive(density, "density_g_cm3")


def _analyze_joint(assembly, cut, shapes, owners, step, density, holding, *, provisional=False):
    joint = cut["joints"][0]
    kind, child = joint["type"], cut["child"]
    names = descendants(assembly.cuts, child)
    moving = [name for name, owner in owners.items() if owner in names]
    basis = frame(cut)
    axes = {label: basis[:, "XYZ".index(label)] for label in LIMITS[kind]}
    center = np.array(joint["center_mm"])
    mass, com = mass_center([assembly.parts[n] for n in moving if n in assembly.parts], density)
    lever = com - center
    weight = float(mass) * .00980665
    # A ball supports the full gravity moment. A one-axis pivot resists
    # only its component along the free axis. Exclude purchased hardware.
    neutral = np.cross(lever, [0., 0., -weight])
    if len(axes) == 1:
        axis = next(iter(axes.values()))
        neutral_gravity = abs(float(neutral @ axis))
        lever = np.cross(axis, lever)
    else:
        neutral_gravity = float(np.linalg.norm(neutral))
    gravity = weight * float(np.linalg.norm(lever))
    torque = dict(density_g_cm3=density, solid_mass_g=round(float(mass), 4),
                  gravity_bound_nmm=round(gravity, 5), neutral_gravity_nmm=round(neutral_gravity, 5),
                  measured_nmm=None, ratio=None)
    if child in holding:
        measured = number(holding[child], "holding_nmm")
        require(measured >= 0, "negative holding torque")
        torque.update(measured_nmm=measured, ratio=round(measured/gravity, 4) if gravity > 1e-9 else None)
    ranges = [sweep(shapes, moving, kind, center, label, axis, step) for label, axis in axes.items()]
    if not provisional:
        require(any(a["max_deg"] > a["min_deg"] for a in ranges), f"{child} blocked at first motion step")
    return dict(parent=cut["parent"], child=child, type=kind, moving=moving,
                center_mm=center.tolist(), axes=ranges, holding=torque)


def analyze_joint(assembly, child, step=3., density=DENSITY_G_CM3, *, provisional=False):
    """Sweep one pivot. The caller must already have checked neutral overlaps."""
    _validate_sweep(step, density)
    cut = next((c for c in assembly.cuts if c["child"] == child), None)
    require(cut is not None and cut["joints"][0]["type"] in LIMITS, f"{child}: unknown movable joint")
    shapes, owners = scene_parts(assembly)
    return _analyze_joint(assembly, cut, shapes, owners, step, density, {}, provisional=provisional)


def analyze(assembly, step=3., holding=None, *, density=DENSITY_G_CM3, allow_fixed=False):
    """Sweep all descendants of each pivot against everything else at rest."""
    _validate_sweep(step, density)
    require(isinstance(allow_fixed, bool), "allow_fixed must be a boolean")
    shapes, owners = scene_parts(assembly)
    neutral = neutral_check(shapes)
    motion = []
    holding = {} if holding is None else holding
    require(isinstance(holding, dict), "holding_nmm must be a mapping from child to measured N mm")
    for cut in assembly.cuts:
        if cut["joints"][0]["type"] in LIMITS:
            motion.append(_analyze_joint(assembly, cut, shapes, owners, step, density, holding))
    require(motion or allow_fixed, "no movable joint was built")
    require(holding.keys() <= {m["child"] for m in motion}, "unknown measured joint")
    return dict(motion=motion, neutral=neutral, step_deg=step,
                samples=sum(a["samples"] for m in motion for a in m["axes"]))


def pose_matrices(assembly, motion, angles, fraction=1.):
    """Absolute matrices for a simultaneous pose. XYZ are successive local rotations."""
    by_child = {m["child"]: m for m in motion}
    require(isinstance(angles, dict) and angles.keys() <= by_child.keys(), "unknown pose target")
    transforms = {"body": np.eye(4)}
    for cut in assembly.cuts:
        name = cut["child"]
        matrix = transforms[cut["parent"]]
        if name in angles:
            spec = by_child[name]
            values = angles[name]
            require(isinstance(values, dict) and values.keys() <= {a["label"] for a in spec["axes"]},
                    f"{name}: unknown rotation axis")
            for a in spec["axes"]:
                deg = number(values.get(a["label"], 0), "pose angle")
                require(a["min_deg"] <= deg <= a["max_deg"], f"{name}: pose outside sampled range")
                matrix = matrix @ turn(spec["center_mm"], a["axis"], deg*fraction)
        transforms[name] = matrix
    return transforms


def check_pose(assembly, report, angles):
    """Check the synchronized path, not just the requested end orientation."""
    shapes, owners = scene_parts(assembly)
    pose_matrices(assembly, report["motion"], angles)  # validate even empty/zero poses
    largest = max((abs(v) for group in angles.values() for v in group.values()), default=0.)
    steps = max(1, math.ceil(largest/report["step_deg"]))
    for i in range(1, steps+1):
        mats = pose_matrices(assembly, report["motion"], angles, i/steps)
        moved = {n: part.transform(mats[owners[n]][:3]) for n, part in shapes.items()}
        for a, b in combinations(shapes, 2):
            if np.array_equal(mats[owners[a]], mats[owners[b]]):
                continue
            v = collision(moved[a], moved[b])
            require(v <= EPS, f"pose collision {a} / {b} at step {i}/{steps} ({v:.5g} mm³)")
    return dict(angles_deg=angles, samples=steps+1,
                transforms={n: mats[owners[n]].tolist() for n in shapes})


def preview_pose(assembly, report):
    """Produce a moderate, checked demonstration pose, reducing its size if required."""
    angles = {}
    active = {row["child"] for row in report["motion"]}
    # For tied ranges mirror the viewing pose with the active arm. Explicit
    # poses are processed by check_pose directly, never by this heuristic.
    mirror = {"upper_arm_pos_x", "hand_pos_x"} if "upper_arm_pos_x" in active else set()
    if mirror and "upper_arm_neg_x" not in active:
        mirror.add("head")
    for joint in report["motion"]:
        name = joint["child"]
        axis = max(joint["axes"], key=lambda a: max(a["max_deg"], -a["min_deg"]))
        lo, hi = axis["min_deg"], axis["max_deg"]
        limit = hi if hi >= -lo else lo
        if axis["label"] == "Z" and name in mirror and hi == -lo:
            limit = lo
        if name == "torso" and lo < -15:
            limit = lo
        target = {"head": 32, "torso": 15, "shin_neg_x": 50, "shin_pos_x": 18}.get(name, 36)
        angles[name] = {axis["label"]: math.copysign(min(target, abs(limit)*.65), limit)}
        if (name == "head" and axis["label"] == "Z"
                and any(a["label"] == "X" and a["max_deg"] >= 10 for a in joint["axes"])):
            angles[name]["X"] = 8
    for _ in range(5):
        try:
            return check_pose(assembly, report, angles)
        except ValueError as e:
            if not str(e).startswith("pose collision"):
                raise
        angles = {k: {a: deg*.5 for a, deg in values.items()} for k, values in angles.items()}
    return check_pose(assembly, report, {})


def save_pose(assembly, pose, path):
    """Static, non-printable inspection GLB, Z-up mm to Y-up metres."""
    from assembly_preview import PALETTE, GOLD
    from matplotlib.colors import to_rgba
    scene = tm.Scene()
    world = tm.transformations.rotation_matrix(-np.pi/2, [1, 0, 0])
    world[:3] *= .001
    index = 0
    for name, solid in scene_parts(assembly)[0].items():
        if "/" in name or name in assembly.pin_axes:
            color = GOLD
        else:
            color = PALETTE[index % len(PALETTE)]
            index += 1
        raw = solid.to_mesh()
        mesh = tm.Trimesh(raw.vert_properties[:, :3], raw.tri_verts, process=False)
        mesh.visual.face_colors = (np.array(to_rgba(color))*255).round().astype(np.uint8)
        scene.add_geometry(mesh, node_name=name, geom_name=name, transform=world @ pose["transforms"][name])
    scene.export(path)
    require(len(tm.load_scene(path).graph.nodes_geometry) == len(pose["transforms"]), "lost pose geometry")
