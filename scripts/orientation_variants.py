"""Explore print directions on exported parts, without changing the kit or its joint design."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
import trimesh as tm

from articulated_motion import LIMITS
from assembly_geometry import require, vector
from local_fit import as_solid
from physical_review import support_margin


def _directions(mesh):
    hull = mesh.convex_hull
    up = -hull.face_normals[np.argsort(-hull.area_faces)]
    directions = np.vstack(([0., 0., 1.], up[:180], up[up[:, 2] > .90][:100]))
    _, ids = np.unique(directions.round(6), axis=0, return_index=True)
    return directions[np.sort(ids)]


def _qualified(row):
    sections = row["sections"]
    return (all(s["margin_mm"] is not None and s["margin_mm"] > 0 for s in sections)
            and sections[1]["area_mm2"] >= 5 and sections[0]["margin_mm"] >= 1)


def _probe(mesh, rotation, usable):
    """A broad geometric prefilter, then exact sections. Print axes refer to the model frame."""
    directions = _directions(mesh)
    base = tm.transformations.euler_matrix(*np.radians(rotation), axes="sxyz")
    solid = as_solid(mesh)
    original, options = None, []
    for i, up in enumerate(directions):
        change = tm.geometry.align_vectors(up, [0., 0., 1.])
        z = np.einsum("ij,j->i", mesh.vertices, up)
        z -= z.min()
        if i:
            close = mesh.vertices[z <= .16]
            margin = support_margin(np.einsum("ij,kj->ik",close,change[:2,:3]),
                                np.einsum("ij,j->i",change[:2,:3],mesh.center_mass))
            if margin is None or margin <= 0:
                continue
            size = np.ptp(np.einsum("ij,kj->ik", mesh.vertices, change[:3, :3]), axis=0)
            if np.any(size > usable):
                if np.any(size[[1, 0, 2]] > usable):
                    continue
                change = tm.transformations.rotation_matrix(np.pi/2, [0., 0., 1.]) @ change
        change[2, 3] = -np.min(np.einsum("ij,j->i", mesh.vertices, up))
        placed = solid.transform(change[:3])
        center = change[:2, :3] @ mesh.center_mass
        sections = []
        for depth in (.06, .10, .15, .20):
            sec = placed.slice(depth)
            paths = sec.to_polygons()
            margin = support_margin(np.vstack(paths), center) if paths else None
            sections.append(dict(z_mm=depth, area_mm2=round(sec.area(), 5),
                                 islands=len(sec.decompose()), margin_mm=margin))
        if i and not _qualified({"sections": sections}):
            continue
        flat = (z < .001)[mesh.faces].all(axis=1)
        overhang = ((np.einsum("ij,j->i", mesh.face_normals, up) < -np.sqrt(.5)) &
                    (z[mesh.faces].mean(axis=1) > .8))
        # Apply an incremental rotation in the current STL frame after the old one.
        euler = tm.transformations.euler_from_matrix(change @ base, axes="sxyz")
        steep = mesh.area_faces[overhang].sum()
        row = dict(tilt_deg=round(float(np.degrees(np.arccos(np.clip(up[2], -1, 1)))), 3),
                   rotation_deg=np.degrees(euler).round(9).tolist(),
                   overhang_gt45_mm2=round(float(steep), 5),
                   overhang_pct=round(float(steep/mesh.area*100), 3),
                   flat_mm2=round(float(mesh.area_faces[flat].sum()), 5),
                   height_mm=round(float(z.max()), 4), sections=sections)
        if not i:
            original = row
        elif not _qualified(original) or row["flat_mm2"] >= 1:
            options.append(row)
    low = [o for o in options if o["tilt_deg"] <= 26]
    metric = lambda o: (o["overhang_pct"], -o["sections"][1]["area_mm2"])
    selected = min(low or options, key=metric, default=None)
    return dict(sampled=len(directions), passed=len(options), original=original, selected=selected)


def alternative(kit: Path):
    """Return a V4 replay plan and diagnostic data, leaving the input kit untouched."""
    kit = Path(kit)

    def read(name):
        return json.loads((kit/name).read_text(encoding="utf-8"))

    plan, assembly, review = read("plan.json"), read("assembly.json"), read("physical_review.json")
    require(plan["version"] == 4, "orientation variant needs a V4 replay plan")
    source = plan["source_sha256"]
    require(source and source == assembly["source_sha256"] == review["source_sha256"],
            "plan, review and assembly must match")
    usable = vector(assembly["build_volume_mm"], 3, "build_volume_mm") - [16, 16, 0]
    require(np.all(usable > 0), "bed too small for XY margins")
    screen = review["printability"]
    flagged = sorted(set(screen["com_outside_at_z_010"]) | set(screen.get("unknown_at_z_010", []))
                     | set(screen["flat_lt_1"]))
    parts, changed = {}, []
    rotations = plan["print_rotations_deg"]
    for name in flagged:
        require(name in assembly["parts"] and Path(name).name == name, "unknown flagged print part")
        part = assembly["parts"][name]
        rotation = vector(rotations.get(name, [0., 0., 0.]), 3, "print rotation")
        base = tm.transformations.euler_matrix(*np.radians(rotation), axes="sxyz")
        require(np.allclose(base[:3, :3], np.array(part["model_to_stl"])[:3, :3], atol=1e-7, rtol=0),
                f"{name}: stale print rotation")
        mesh = tm.load_mesh(kit/(name+".stl"))
        require(mesh.is_volume and mesh.body_count == 1 and len(mesh.faces) == part["triangles"] and
                abs(mesh.bounds[0, 2]) <= .001 and
                np.isclose(mesh.volume, part["volume_mm3"], rtol=2e-5, atol=1e-4) and
                np.allclose(mesh.extents, part["size_mm"], atol=1e-4, rtol=0),
                f"{name}: STL differs from assembly")
        row = parts[name] = _probe(mesh, rotation, usable)
        if row["selected"]:
            rotations[name] = row["selected"]["rotation_deg"]
            changed.append(name)
    invalidated, discarded = [], {}
    for cut in plan["cuts"]:
        if (cut["joints"][0]["type"] in LIMITS and
                (cut["parent"] in changed or cut["child"] in changed)):
            child = cut["child"]
            invalidated.append(child)
            # The fingerprint check during replay will reject mismatched bound
            # samples. Remove legacy readings because they have no fingerprint.
            if child in plan.get("holding_nmm", {}):
                discarded[child] = plan["holding_nmm"].pop(child)
    diagnostics = dict(version="4.6", source_sha256=source, flagged=flagged, changed=changed,
                       unresolved=sorted(set(flagged)-set(changed)), invalidated_joints=invalidated,
                       removed_legacy_nmm=discarded, parts=parts, requires_replay=True,
                       criteria=dict(min_margin_at_006_mm=1, min_area_at_010_mm2=5,
                                     all_section_margins_positive=True, prefer_tilt_at_most_deg=26))
    return plan, diagnostics


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--kit", required=True, type=Path)
    cli.add_argument("--plan-out", required=True, type=Path)
    cli.add_argument("-o", "--diagnostics", required=True, type=Path)
    args = cli.parse_args()
    variant, details = alternative(args.kit)
    for path, data in ((args.plan_out, variant), (args.diagnostics, details)):
        with path.open("x", encoding="utf-8") as out:
            json.dump(data, out, ensure_ascii=False, allow_nan=False, indent=2)
            out.write("\n")
