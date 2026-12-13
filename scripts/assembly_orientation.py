"""Rank orientations using measured first-layer contact, support proxy, stability and bed fit."""
from __future__ import annotations

from itertools import product

import numpy as np
import trimesh as tm
from scipy.spatial import ConvexHull, QhullError

from assembly_geometry import require, vector


def candidates(assembly, name, mesh):
    """Build directions in model coordinates. Include true oblique cut faces."""
    if name in assembly.pin_axes:
        yield assembly.pin_axes[name]
        return
    yield from np.eye(3)[::-1]
    yield from -np.eye(3)[::-1]
    for cut in assembly.cuts:
        if name in (cut["child"], cut["parent"]):
            yield np.array(cut["normal"]) * (1 if name == cut["child"] else -1)
            if cut["joints"][0]["type"] == "hinge":
                yield np.array(cut["x_axis"])
                yield -np.array(cut["x_axis"])
    # Large pre-existing flats and diagonal support alternatives.
    for i in np.argsort(-mesh.area_faces)[:6]:
        if mesh.area_faces[i] > .002 * mesh.area:
            yield -mesh.face_normals[i]
    for v in product([-1, 0, 1], repeat=3):
        if sum(abs(x) for x in v) == 2:
            yield np.array(v)/np.sqrt(2)


def footprint(points, center):
    if len(points) < 3:
        return False
    try:
        hull = ConvexHull(points)
    except QhullError:
        return False
    return bool(np.max(hull.equations[:, :2] @ center + hull.equations[:, 2]) <= .001)


def rank(assembly, name, bed):
    raw = assembly.parts[name].to_mesh()
    mesh = tm.Trimesh(raw.vert_properties[:, :3], raw.tri_verts, process=False)
    points = np.asarray(mesh.vertices)
    faces = np.asarray(mesh.faces)
    areas = mesh.area_faces
    normals = mesh.face_normals
    center = mesh.center_mass
    seen, options = set(), []
    for up in candidates(assembly, name, mesh):
        key = tuple(np.round(up, 7))
        if key in seen:
            continue
        seen.add(key)
        transform = tm.geometry.align_vectors(up, [0, 0, 1])
        rot = transform[:3, :3]
        xyz = np.einsum("ij,kj->ik", points, rot)
        size = np.ptp(xyz, axis=0)
        # Yaw has no effect on contact or overhang. Try it only for bed fit.
        if np.any(size > bed):
            for angle in [90, 45, -45, 30, -30, 60, -60]:
                yaw = tm.transformations.rotation_matrix(np.radians(angle), [0, 0, 1])
                if np.all(np.ptp(xyz @ yaw[:3, :3].T, axis=0) <= bed):
                    transform = yaw @ transform
                    break
            else:
                continue
        z = xyz[:, 2]-xyz[:, 2].min()
        bottom = z < .001
        flat = bottom[faces].all(1)
        contact = float(areas[flat].sum())
        stable = contact > 0 and footprint(xyz[np.unique(faces[flat]), :2], (rot @ center)[:2])
        down = np.einsum("ij,j->i", normals, up)
        steep = (down < -np.sqrt(.5)) & (z[faces].mean(axis=1) > .8)
        overhang = float(areas[steep].sum()/mesh.area)
        # A large contact fraction saturates. This keeps the penalty for
        # overhang meaningful on several equally stable flat cut faces.
        base = min(1., contact / (.06*mesh.volume**(2/3)))
        cost = 100*overhang + 16*(1-base) + 16*(not stable) + 3*size[2]/np.linalg.norm(size)
        angles = np.degrees(tm.transformations.euler_from_matrix(transform, axes="sxyz"))
        options.append(dict(rotation_deg=angles.round(9).tolist(), bed_contact_mm2=round(contact, 3),
                            overhang_gt45_pct=round(100*overhang, 3), center_supported=bool(stable),
                            cost=round(float(cost), 4)))
    require(options, f"{name} exceeds the bed in all tested orientations, split again")
    best = min(options, key=lambda item: item["cost"])
    return dict(selected=best, tested=len(options), alternatives=sorted(options, key=lambda x: x["cost"])[1:4])


def recommend(assembly, bed):
    usable = vector(bed, 3, "build_volume_mm") - [16, 16, 0]
    require(np.all(usable > 0), "bed too small for XY margins")
    reports = {name: rank(assembly, name, usable) for name in assembly.parts}
    return {k: v["selected"]["rotation_deg"] for k, v in reports.items()}, reports
