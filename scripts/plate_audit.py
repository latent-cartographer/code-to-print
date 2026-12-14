"""Read-only cross-check of Code-to-Print's unsliced kit files before packaging.

Audit the emitted format, not arbitrary third-party 3MF projects. The producer
uses one millimetre mesh per name, STL face order and translation-only builds.
"""
from __future__ import annotations

from functools import lru_cache
from hashlib import sha256
from itertools import combinations
import json
from pathlib import Path
import re
import zipfile

import numpy as np
import trimesh as tm

from adaptive_fit import DEFAULTS, MARGIN, PAIR_GAP, _coupon, _groups
from assembly_geometry import Joint, frame, require, vector

EPS = 1e-4


def _read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def _hash(path):
    with path.open("rb") as f:
        return sha256(f.read()).hexdigest()


def _same(a, b, tol=EPS):
    x, y = np.asarray(a), np.asarray(b)
    return x.shape == y.shape and np.allclose(x, y, rtol=0, atol=tol)


def _plan(kit, assembly):
    parts, cuts = assembly["parts"], assembly["cuts"]
    source = assembly["source_sha256"]
    require(re.fullmatch("[a-f0-9]{64}", source), "invalid source SHA-256")
    require(assembly["assembly_order"] == [c["child"] for c in reversed(cuts)], "assembly order mismatch")
    if not cuts:
        require(set(parts) == {"body"} and _hash(kit/"body.stl") == source, "uncut body differs from source")
        plan = _read(kit/"plan.json") if (kit/"plan.json").exists() else {"version": 1, "cuts": []}
    else:
        plan = _read(kit/"plan.json")
    require(plan["version"] == assembly["version"] and len(plan["cuts"]) == len(cuts), "plan version/cut mismatch")
    require(plan.get("source_sha256", source) == source, "plan source mismatch")
    names, pin_axes = {"body"}, {}
    for spec, cut in zip(plan["cuts"], cuts):
        parent, child = cut["parent"], cut["child"]
        axes = frame(spec)
        require(parent in names and child not in names and parent == spec["parent"] and child == spec["child"]
                and _same(spec["origin_mm"], cut["origin_mm"], 1e-7) and _same(axes, frame(cut), 1e-7)
                and len(spec["joints"]) == len(cut["joints"]) > 0, f"{child}: cut mismatch")
        names.add(child)
        for js, actual in zip(spec["joints"], cut["joints"]):
            kind = js["type"]
            require(kind == actual["type"], f"{child}: connector mismatch")
            wall = plan.get("min_wall_mm", 1.2)
            if kind in DEFAULTS:
                params = {**DEFAULTS[kind], **js.get("options", {})}
                if kind != "hinge":
                    params["min_wall_mm"] = wall
            else:
                joint = Joint.parse(js, np.asarray(spec["origin_mm"]), axes, wall)
                params = dict(center_mm=joint.center, diameter_mm=2*joint.radius, depth_mm=joint.depth,
                              radial_clearance_mm=joint.radial, axial_clearance_mm=joint.axial)
                if kind in ("peg", "d_peg"):
                    require(actual["peg_on"] == joint.peg_on, f"{child}: peg side mismatch")
                if kind == "dowel":
                    pin = actual["pin"]
                    require(pin not in pin_axes, f"{pin}: duplicate dowel")
                    pin_axes[pin] = axes[:, 2]
            for key, value in params.items():
                require(_same(actual[key], value, 1e-7), f"{child}: {key} mismatch")
    rotations = plan.get("print_rotations_deg", {})
    require(set(parts) == names | set(pin_axes) and rotations.keys() <= parts.keys(), "plan part list mismatch")
    for name, part in parts.items():
        matrix = np.asarray(part["model_to_stl"], dtype=float)
        expected = np.eye(4)
        if name in rotations:
            angles = vector(rotations[name], 3, "rotation")
            expected = tm.transformations.euler_matrix(*np.radians(angles), axes="sxyz")
        elif name in pin_axes:
            expected = tm.geometry.align_vectors(pin_axes[name], [0., 0., 1.])
        require(matrix.shape == (4, 4) and np.isfinite(matrix).all() and
                _same(matrix[:, :3], expected[:, :3], 1e-8) and matrix[3, 3] == 1,
                f"{name}: plan rotation differs from model_to_stl")
        if not cuts:
            require(_same(matrix, np.eye(4)), "uncut body must keep its source frame")
    if assembly.get("motion_report"):
        motion = _read(kit/"motion_report.json")
        require(motion["source_sha256"] == source and motion["cuts"] == cuts and
                motion["print_rotations_deg"] == rotations and
                motion["build_volume_mm"] == assembly["build_volume_mm"], "motion report mismatch")
        if "requested_pose" in plan:
            require(motion["pose"]["angles_deg"] == plan["requested_pose"], "requested pose mismatch")
    if (kit/"auto_report.json").is_file():
        auto = _read(kit/"auto_report.json")
        require(auto["source_sha256"] == source and auto["build_volume_mm"] == assembly["build_volume_mm"]
                and auto["reassembly"] == assembly["reassembly"], "automatic assembly report mismatch")
    return plan


@lru_cache(maxsize=64)
def _reference_coupon(kind, options, wall):
    # The generic fit plate has no JSON placement manifest. Recreate the two
    # intended test solids in memory from the selected interfaces, never on disk.
    _, meshes, payloads = _coupon(kind, dict(options), wall)
    return {k: (m.bounds.copy(), sha256(payloads[k]).hexdigest()) for k, m in meshes.items()}


def _fit_manifest(plan, bed):
    expected, groups = {}, []
    for i, key in enumerate(_groups(plan), 1):
        pair = _reference_coupon(*key)
        prefix = f"fit_{i:02d}_{key[0]}"
        base, tip = (np.ptp(pair[side][0], axis=0) for side in ("body", "tip"))
        for axis in (0, 1):
            delta = np.zeros(3)
            delta[axis] = base[axis] + PAIR_GAP
            size = np.maximum(base, tip+delta)
            if np.all(size <= bed-[2*MARGIN, 2*MARGIN, 0]):
                groups.append((prefix, pair, size, delta))
                break
    x = y = MARGIN
    page, row = 1, 0.
    for prefix, pair, size, delta in sorted(groups, key=lambda g: -g[2][1]):
        if x+size[0] > bed[0]-MARGIN:
            x, y, row = MARGIN, y+row+8., 0.
        if y+size[1] > bed[1]-MARGIN:
            page, y = page+1, MARGIN
        for side, (bounds, digest) in pair.items():
            shift = np.array([x, y, 0.])-bounds[0] + (delta if side == "tip" else 0.)
            expected[f"{prefix}_{side}"] = dict(plate=page, stl_to_plate_mm=shift, stl_sha256=digest)
        row = max(row, size[1])
        x += size[0]+8.
    return expected


def _local_manifest(kit, assembly):
    physical = _read(kit/"physical_review.json")
    require(physical["source_sha256"] == assembly["source_sha256"], "physical review source mismatch")
    report = physical["local_fit"]
    moving = [c for c in assembly["cuts"] if c["joints"][0]["type"] in DEFAULTS]
    completed = {p["child"]: p for p in report["pairs"]}
    skipped = {p["child"] for p in report["skipped"]}
    require(len(completed) == len(report["pairs"]) and not completed.keys() & skipped and
            completed.keys() | skipped == {c["child"] for c in moving}, "local fit interface mismatch")
    expected = {}
    for i, cut in enumerate(moving, 1):
        if cut["child"] in skipped:
            continue
        pair = completed[cut["child"]]
        kind = cut["joints"][0]["type"]
        require(pair["type"] == kind and len(pair["parts"]) == 2, "local fit pair mismatch")
        for side in ("parent", "child"):
            key = f"local_{i:02d}_{kind}_{side}"
            sample = expected[key] = pair["parts"][key]
            name = cut[side]
            require(sample["original_part"] == name and sample["source_stl_sha256"] == _hash(kit/f"{name}.stl"),
                    f"{key}: local fit source mismatch")
            matrix = np.asarray(assembly["parts"][name]["model_to_stl"])
            basis = matrix[:3, :3] @ frame(cut)
            axis = basis[:, 0] if kind == "hinge" else basis[:, 2]*(1 if side == "parent" else -1)
            reference = matrix[2] @ np.r_[cut["origin_mm"], 1.]
            require(_same(axis, sample["axis_stl"]) and _same(reference, sample["original_reference_z_mm"]),
                    f"{key}: local fit orientation mismatch")
    plates = sorted(str(p.relative_to(kit)) for p in (kit/"local_fit").glob("plate_*.3mf"))
    require(report["part_count"] == len(expected) and report["plate_count"] == len(plates)
            and sorted(report["plates"]) == plates, "local fit plate inventory mismatch")
    return expected


def _plate(path, expected, bed, model_bounds):
    with zipfile.ZipFile(path) as archive:
        require(archive.namelist().count("3D/3dmodel.model") == 1 and archive.testzip() is None,
                f"{path.name}: invalid 3MF archive")
    scene = tm.load_scene(path, process=False)
    require(scene.units == "millimeter" and len(scene.graph.nodes_geometry) == len(expected) and
            set(scene.geometry) == set(expected), f"{path}: unexpected units or plate inventory")
    bounds, records = {}, {}
    for node in scene.graph.nodes_geometry:
        placement, name = scene.graph[node]
        require(name in expected and name not in records, f"{path}: duplicate or unexpected part")
        part = expected[name]
        stl = path.parent/f"{name}.stl"
        digest = _hash(stl)
        require(digest == part.get("stl_sha256", digest), f"{name}: sample SHA-256 mismatch")
        mesh = tm.load_mesh(stl)
        item = scene.geometry[name]
        require(mesh.is_volume and mesh.body_count == 1 and np.array_equal(mesh.faces, item.faces) and
                np.array_equal(mesh.vertices, item.vertices), f"{name}: 3MF geometry differs from STL")
        require(_same(part.get("size_mm", mesh.extents), mesh.extents) and
                len(mesh.faces) == part.get("triangles", len(mesh.faces)) and
                np.isclose(mesh.volume, part.get("volume_mm3", mesh.volume), atol=EPS, rtol=2e-5),
                f"{name}: STL differs from recorded geometry")
        target = tm.transformations.translation_matrix(part["stl_to_plate_mm"])
        require(_same(placement, target, 1e-7), f"{name}: placement or orientation mismatch")
        box = bounds[name] = mesh.bounds + placement[:3, 3]
        require(abs(mesh.bounds[0, 2]) <= EPS and abs(box[0, 2]) <= EPS and
                np.all(box[0] >= -EPS) and np.all(box[1] <= bed + EPS),
                f"{name}: outside bed or not at Z=0")
        if "model_to_stl" in part:
            back = tm.transform_points(mesh.vertices, np.linalg.inv(part["model_to_stl"]))
            model_bounds.append([back.min(axis=0), back.max(axis=0)])
        records[name] = dict(stl_sha256=digest, triangles=len(mesh.faces),
                             bounds_mm=box.tolist(), stl_to_plate_mm=placement[:3, 3].tolist())
    for a, b in combinations(bounds, 2):
        lo, hi = bounds[a], bounds[b]
        require(np.any(np.maximum(lo[0, :2], hi[0, :2]) >= np.minimum(lo[1, :2], hi[1, :2])-EPS),
                f"{a} / {b}: plate footprints overlap")
    return dict(sha256=_hash(path), part_count=len(records), parts=records)


def _audit(kit):
    assembly = _read(kit/"assembly.json")
    plan = _plan(kit, assembly)
    bed = vector(assembly["build_volume_mm"], 3, "build_volume_mm")
    require(np.all(bed > 0), "invalid bed")
    manifests = {kit: assembly["parts"]}
    if plan["version"] == 4:
        manifests[kit/"fit"] = _fit_manifest(plan, bed)
        manifests[kit/"local_fit"] = _local_manifest(kit, assembly)
    files = {p for p in kit.rglob("*") if p.suffix.lower() in (".3mf", ".stl")
             and p.relative_to(kit).parts[0] != "slicing"}
    inventory = set()
    plates, model_bounds = [], []
    for folder, manifest in manifests.items():
        by_page = {}
        for name, part in manifest.items():
            require(re.fullmatch("[a-z][a-z0-9_-]*", name), "invalid part ID")
            page = part["plate"]
            require(type(page) == int and page > 0, "invalid plate number")
            by_page.setdefault(page, {})[name] = part
            inventory.add(folder/f"{name}.stl")
        require(sorted(by_page) == list(range(1, len(by_page)+1)), "missing plate number")
        for page, parts in sorted(by_page.items()):
            path = folder/f"plate_{page:02d}.3mf"
            inventory.add(path)
            plates.append(dict(path=str(path.relative_to(kit)), **_plate(path, parts, bed, model_bounds)))
    require(files == inventory, f"unexpected or missing print files: {sorted(str(p) for p in files ^ inventory)}")
    boxes = np.asarray(model_bounds)
    size = boxes[:, 1].max(axis=0)-boxes[:, 0].min(axis=0)
    if "expected_size_mm" in plan:
        require(_same(size, plan["expected_size_mm"], .051), "assembled size differs from plan")
    if "reassembly" in assembly:
        require(_same(size, assembly["reassembly"]["size_mm"]), "assembled size differs from reassembly report")
    return dict(status="pass", source_sha256=assembly["source_sha256"], build_volume_mm=bed.tolist(),
                plate_count=len(plates), part_count=sum(p["part_count"] for p in plates),
                assembled_size_mm=size.tolist(), plates=plates)


def audit_kit(kit: Path):
    """Check emitted STL, 3MF and JSON files, never writing to the kit."""
    try:
        return _audit(Path(kit))
    except Exception as exc:
        raise ValueError(f"{kit}: plate audit failed: {exc}") from exc
