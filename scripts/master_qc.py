"""Manufacturing checks for the actual exported master files, in millimeters."""
from __future__ import annotations

from hashlib import sha256
from itertools import combinations
from math import ceil

import manifold3d as md
import numpy as np
import trimesh as tm

from assembly_geometry import require, volume

SOCKET_EPS = 1e-4  # mm³, a numerical volume threshold, not a fit tolerance
POSITION_EPS = 1e-4  # mm, allows for single-precision STL coordinates


def readback_floor(mesh, nominal):
    """Match a horizontal seat at exactly the STL representation of its design Z.

    Even one float32 round-off step over a wide sole can exceed SOCKET_EPS.
    Do not snap to a nearby layer, lower the foot, or relax the collision test.
    """
    rounded = float(np.float32(nominal))
    if rounded == nominal:
        return nominal
    z = mesh.triangles[:, :, 2]
    up = mesh.face_normals[:, 2] > 0
    # A1 stores centred coordinates with 13 significant digits. Undoing that
    # translation can move a planar face by ~1e-13 mm. Match one *actual* plane,
    # within the serialization error and strictly below the next float32 step.
    tol = min(1e-10, abs(rounded - nominal) / 4)
    planes = z[up & (np.ptp(z, axis=1) == 0), 0]
    for target in (nominal, rounded):
        matches = np.unique(planes[np.abs(planes - target) <= tol])
        if len(matches) == 1:
            return float(matches[0])
        if len(matches) > 1:
            return nominal
    return nominal


def clipped_feet(figure, depth):
    # Anything higher cannot intersect the base, even in the seated position.
    result = figure.trim_by_plane([0, 0, -1], -(depth + .5))
    require(volume(result) > SOCKET_EPS, "no geometry at the socket")
    return result


def sweep(feet, base, floor, depth):
    """Test the full straight path, including both endpoints and the original 0.1 mm midpoints."""
    n = 2 * ceil(depth / .1)
    offsets = np.linspace(depth, 0., n + 1)
    values = [volume(feet.translate([0, 0, floor + x]) ^ base) for x in offsets]
    hits = sum(v > SOCKET_EPS for v in values)
    return dict(samples=n + 1, step_mm=depth/n, hits=hits, seated_mm3=round(values[-1], 9),
                peak_mm3=round(max(values), 9), peak_offset_mm=round(float(offsets[np.argmax(values)]), 6)
                if hits else None, overlap_mm3=[round(v, 9) for v in values])


def footprint(feet, limit, gap):
    part = feet.trim_by_plane([0, 0, -1], -limit)
    require(volume(part) > 0, "empty socket projection")
    outline = md.CrossSection(part.project().to_polygons(), md.FillRule.Positive)
    return outline.offset(gap, circular_segments=32)


def fitted_radii(feet, center, radii, sides, angle, depth, gap, chamfer, bed):
    """Enclose the real, expanded foot projection within the *inside* edge of the groove.

    A bounding rectangle alone can leave four widely spaced corners off an octagonal deck.
    Each regular polygon edge is a half-space in scaled coordinates. Grow both axes
    proportionally up to the actual machine limit. Never reduce the socket or the figure.
    """
    outline = footprint(feet, depth, gap + .65)
    vertices = np.vstack(outline.to_polygons()) - center
    theta = np.arange(sides) * 2*np.pi/sides + np.radians(angle)
    normals = np.c_[np.cos(theta+np.pi/sides),np.sin(theta+np.pi/sides)]
    from scipy.spatial import ConvexHull
    vertices = vertices[ConvexHull(vertices).vertices]
    initial = np.array(radii, dtype=float)
    extra = np.array([0.,5.2 if sides==8 else 0.])
    limit = (np.array(bed[:2])-extra-6)/(2*np.max(np.abs(np.c_[np.cos(theta),np.sin(theta)]),0))
    def fit(factor):
        r = np.minimum(initial*factor,limit)
        inner = r - (chamfer + 5.4)
        ok = (min(inner)>0 and np.max(np.einsum('ij,kj->ik',vertices/inner,normals)) < np.cos(np.pi/sides)-1e-6)
        return r,ok
    lo,hi = 1.,max(1.,float(np.max(limit/initial)))
    require(fit(hi)[1],'projected sockets exceed available deck inside the groove')
    if fit(1.)[1]:hi=1.
    else:
        for _ in range(22):
            mid=(lo+hi)*.5
            if fit(mid)[1]:hi=mid
            else:lo=mid
    result=fit(hi)[0]
    return result,dict(method='projected_footprint_halfspaces',initial_radii_mm=initial.tolist(),
                radii_mm=result.tolist(),floor_guard_mm=.65,expanded=bool(np.any(result>initial+1e-6)))


def floor_check(feet, base, floor, depth, gap):
    # The whole insertion footprint must have a continuous floor under it.
    column = md.Manifold.extrude(footprint(feet, depth, gap), floor - .02).translate([0, 0, .01])
    require(volume(column) > SOCKET_EPS, "footprint missing")
    missing = volume(column - base)
    require(missing <= SOCKET_EPS, f"foot socket exceeds supported deck by {missing:.5g} mm³")
    return round(missing, 9)


def clear_sockets(feet, base, floor, depth, gap):
    before = sweep(feet, base, floor, depth)
    updated = base
    if before["hits"]:
        # A slab at height z must admit every lower profile that passes through it.
        # Use the upper edge as a conservative bound, at most 0.1 mm ahead.
        cutters = []
        edges = np.linspace(0., depth, ceil(depth / .1) + 1)
        for low, high in zip(edges, edges[1:]):
            section = footprint(feet, high, gap)
            cutters.append(md.Manifold.extrude(section, depth + .05 - low)
                           .translate([0, 0, floor + low]))
        tool = md.Manifold.batch_boolean(cutters, md.OpType.Add)
        require(volume(tool) > SOCKET_EPS, "invalid clearance cutter")
        updated = base - tool
        require(volume(updated) > SOCKET_EPS, "socket cut removed entire base")
    shells=sorted(updated.decompose(),key=lambda p:-p.volume())
    # Coplanar boolean cuts can leave zero-size crumbs on the top face. Discard only
    # sub-coordinate-tolerance components on that plane and record every one.
    crumbs=[]
    for part in shells[1:]:
        b=np.array(part.bounding_box()).reshape(2,3)
        require(max(np.ptp(b,axis=0))<POSITION_EPS and abs(part.volume())<POSITION_EPS**3 and
                max(abs(b[:,2]-(floor+depth)))<POSITION_EPS,'base contains disconnected solids after socket cut')
        crumbs.append(dict(volume_mm3=part.volume(),bounds_mm=b.tolist()))
    if crumbs:updated=shells[0]
    require(len(updated.decompose()) == 1, "base contains disconnected solids after socket cut")
    after = sweep(feet, updated, floor, depth) if before["hits"] else before
    require(not after["hits"], "socket path still blocked after relief")
    missing = floor_check(feet, updated, floor, depth, gap)
    return updated, dict(direction="-Z", depth_mm=depth, floor_z_mm=floor, xy_clearance_mm=gap,
                         tolerance_mm3=SOCKET_EPS, numerical_debris=crumbs, relief_applied=bool(before["hits"]),
                         extra_cut_mm3=round(volume(base)-volume(updated), 6),
                         missing_floor_mm3=missing, before=before, after=after,
                         validation="Discrete rigid insertion only. Physical fit untested.")


def check_artifact(path, expected, bed):
    """Re-read build items with all transforms applied. STL has no absolute XY bed placement."""
    placed = path.suffix == ".3mf"
    if placed:
        scene = tm.load_scene(path)
        meshes = {}
        for node in scene.graph.nodes_geometry:
            transform, name = scene.graph[node]
            require(name not in meshes, f"{path.name}: duplicate build item {name}")
            meshes[name] = scene.geometry[name].copy().apply_transform(transform)
    else:
        meshes = {next(iter(expected)): tm.load_mesh(path)}
    require(set(meshes) == set(expected), f"{path.name}: object list changed after export")
    bed = np.asarray(bed)
    objects = {}
    for name, item in meshes.items():
        original, shift = expected[name]
        label = f"{path.name}/{name}"
        require(item.is_volume and item.body_count == 1,
                f"{label}: expected one closed solid, found {item.body_count} bodies")
        require(len(item.faces) == len(original.faces)
                and np.isclose(item.volume, original.volume, rtol=2e-5, atol=1e-4)
                and np.allclose(item.bounds, original.bounds + shift, atol=POSITION_EPS, rtol=0),
                f"{label}: shape, volume or placement changed in export")
        require(abs(item.bounds[0, 2]) <= POSITION_EPS, f"{label}: not on bed")
        require(np.all(item.extents <= bed - 2. + POSITION_EPS),
                f"{label}: exceeds usable build volume {bed - 2.} mm")
        if placed:
            require(np.all(item.bounds[0, :2] >= 1 - POSITION_EPS)
                    and np.all(item.bounds[1, :2] <= bed[:2] - 1 + POSITION_EPS),
                    f"{label}: plate arrangement exceeds bed")
        objects[name] = dict(size_mm=item.extents.round(6).tolist(), volume_mm3=round(float(item.volume), 6),
                             bounds_mm=item.bounds.round(6).tolist(), is_volume=True, bodies=1,
                             triangles=len(item.faces))
    for a, b in combinations(meshes.values(), 2):
        # Our parts use separate rectangular envelopes. An overlap would be a packing error.
        require(np.any(np.maximum(a.bounds[0, :2], b.bounds[0, :2]) >
                       np.minimum(a.bounds[1, :2], b.bounds[1, :2])), f"{path.name}: overlapping XY envelopes")
    return dict(sha256=sha256(path.read_bytes()).hexdigest(), objects=objects, fits=True,
                placement_checked=placed), meshes


def layout(geometries, bed):
    """Center one model or two independently removable models, preferring a Y shelf."""
    names = list(geometries)
    require(1 <= len(names) <= 2, "expected one or two master models")
    size = np.array([mesh.extents for mesh in geometries.values()])
    for axis in (1, 0):
        extent = size.max(0)
        extent[axis] = size[:, axis].sum() + (len(size)-1)*14
        if np.all(extent <= np.array(bed) - 2 + POSITION_EPS):
            break
    else:
        raise ValueError(f"arrangement of {names} exceeds bed {bed}, reorient or split across plates")
    cursor = (bed[axis]-extent[axis])/2
    result = {}
    for name, mesh in geometries.items():
        center = np.array(bed, dtype=float)/2
        center[axis] = cursor+mesh.extents[axis]/2
        offset = center - mesh.bounds.mean(0)
        offset[2] = -mesh.bounds[0, 2]
        result[name] = (mesh, offset)
        cursor += mesh.extents[axis]+14
    return result


def resolve_deck_voids(fused, deck, max_height):
    """Fill only enclosed negative shells made when the stand seals a concave sole.

    The outer shell is returned verbatim. This never deletes a floating component,
    touches the separate figure/socket, or closes a user-supplied internal cavity.
    """
    require(fused.status()==md.Error.NoError and fused.volume()>0,'invalid fused model')
    shells=fused.decompose()
    record=dict(filled_mm3=0.,cavities=[])
    if len(shells)==1:return fused,record
    outside=[p for p in shells if p.volume()>0]
    require(len(outside)==1,'fused base has disconnected positive solids')
    outer=outside[0]
    for p in shells:
        if p is outer:continue
        b=p.bounding_box()
        require(p.volume()<0 and abs(b[2]-deck)<=POSITION_EPS and b[5]<=deck+max_height+POSITION_EPS,
                'enclosed shell is outside the sole/deck contact zone')
        record['cavities'].append(dict(bounds_mm=list(b),volume_mm3=-p.volume()))
    total=sum(row['volume_mm3'] for row in record['cavities'])
    require(abs(outer.volume()-fused.volume()-total)<=SOCKET_EPS and
            abs((outer-fused).volume()-total)<=SOCKET_EPS and
            abs((fused-outer).volume())<=SOCKET_EPS and
            np.allclose(outer.bounding_box(),fused.bounding_box(),rtol=0,atol=POSITION_EPS),
            'cannot isolate the enclosed deck cavities without altering the exterior')
    record['filled_mm3']=total
    return outer,record
