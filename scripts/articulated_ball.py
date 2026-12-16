"""Captive ball stud and a four-petal socket, in the cut's local coordinates (mm)."""
from __future__ import annotations

import math

import manifold3d as md
import numpy as np

from assembly_geometry import EPS, Solid, check_part, insertion, keys, positive, require, volume

SEGMENTS = 96


def _cylinder(r, bottom, top):
    return Solid.cylinder(top-bottom, r, circular_segments=SEGMENTS).translate((0, 0, bottom))


def _lathe(profile):
    return md.CrossSection([np.array(profile, dtype=float)]).revolve(SEGMENTS)


def _cut_radius(child, pose, ball_radius):
    # Only relieve the local joint. A remote hand can cross the very same plane.
    aligned = child.transform(np.linalg.inv(pose)[:3])
    seed = md.CrossSection.circle(.05, 12)
    patches = [p for p in aligned.slice(.001).decompose() if (p ^ seed).area() > 0]
    require(len(patches) == 1, "ball: no cut surface at mounting centre")
    reach = max(np.linalg.norm(p, axis=1).max() for p in patches[0].to_polygons())
    require(reach <= ball_radius*4.6, "ball: cut too broad for local joint relief")
    return float(reach + max(1., .45*ball_radius))


def _flat_residue(fragment):
    """A Boolean can return a detached coplanar tetrahedron at a rejoined cut.

    Only an isolated simple four-face sliver with no resolvable thickness
    qualifies. Never use the general interference tolerance to delete shells.
    """
    if fragment.num_tri()!=4 or abs(fragment.volume())>1.e-12:
        return False
    xyz=np.asarray(fragment.to_mesh64().vert_properties[:, :3])
    if xyz.shape!=(4,3) or not np.isfinite(xyz).all():
        return False
    scales=np.linalg.svd(xyz-xyz.mean(axis=0),compute_uv=False)
    ulp=np.spacing(max(1.,float(np.abs(xyz).max())))
    return bool(scales[0]<1. and scales[-1]<=min(1.e-11,64*ulp))


def _stud_shell(base):
    """Keep the original outer boundary byte-for-byte or fail on a real split."""
    pieces=base.decompose()
    if len(pieces)==1:
        return base,None
    require(len(pieces)==2,'ball stud: multiple shells, adjust the cut or repair input')
    main,fragment=sorted(pieces,key=lambda x:abs(x.volume()),reverse=True)
    require(_flat_residue(fragment) and main.volume()>EPS and
            abs(base.volume()-main.volume())<=1.e-9,
            'ball stud: multiple shells, adjust the cut or repair input')
    return main,dict(faces=fragment.num_tri(),signed_mm3=fragment.volume(),
                     bounds_mm=list(fragment.bounding_box()))


def make_ball(parent, child, frame, options):
    """Return two world-space solids and the actual pivot, socket and snap-fit data.

    A non-interfering printed ball leaves space for removable friction shims.
    The narrow socket mouth, not the shims, provides geometric capture.
    """
    keys(options, [], ["diameter_mm", "min_wall_mm", "radial_clearance_mm",
                       "retention_mm", "relief_deg"])
    pose = np.asarray(frame, float)
    require(pose.shape == (4, 4) and np.all(np.isfinite(pose))
            and np.allclose(pose[3], [0, 0, 0, 1])
            and np.allclose(pose[:3, :3].T @ pose[:3, :3], np.eye(3), atol=1e-7)
            and abs(np.linalg.det(pose[:3, :3])-1) < 1e-7, "ball: invalid rigid frame")
    axis = pose[:3, 2]
    r = positive(options.get("diameter_mm", 6), "diameter_mm")/2
    wall = positive(options.get("min_wall_mm", 1.2), "min_wall_mm")
    gap = positive(options.get("radial_clearance_mm", .18), "radial_clearance_mm")
    capture = positive(options.get("retention_mm", .12), "retention_mm")
    tilt = positive(options.get("relief_deg", 17), "relief_deg")
    require(2.5 <= r <= 8 and .8 <= wall <= 3, "ball: diameter or wall outside design limits")
    require(.10 <= gap <= .35 and .05 <= capture <= .22, "ball: clearance or retention out of range")
    require(5 <= tilt <= 25, "ball: relief_deg outside [5, 25]")

    def world(solid):
        return solid.transform(pose[:3])

    bore = r + gap
    mouth = r - capture
    bevel = .30
    h = bevel + math.sqrt(bore**2 - mouth**2)
    stem = max(1.5, .53*r)
    flex_gap = .65
    sleeve = bore + max(1.2, wall)
    outer = sleeve + flex_gap
    slit = .75
    root = h + .85*bore
    floor = max(1.85, r-h+.75)
    size = _cut_radius(child, pose, r)
    # Include both the back of the spherical pocket and the entire flex moat.
    secant = 1/math.cos(math.pi/SEGMENTS)
    guards = [(_cylinder((stem+wall)*secant, -floor-wall, 0), parent),
              (_cylinder((outer+wall)*secant, 0, h+bore+wall), child)]
    for guard, part in guards:
        require(volume(world(guard) - part) <= EPS, "ball: insufficient socket wall or stem stock")

    # Keep the ball centre above the original cut. Relieve the neck under the
    # rim without lifting the head or changing the original assembled pose.
    slope = math.tan(math.radians(tilt))
    land = (floor-.35)/slope
    rim = [(land, -floor)] if land < size else []
    relief = _lathe([(0, -floor)] + rim + [(size, -max(floor, .35+size*slope)),
                                           (size, .01), (0, .01)])
    stud = _cylinder(stem, -floor-.35, h) + Solid.sphere(r, SEGMENTS).translate((0, 0, h))
    trimmed, retained = parent.split(world(relief))
    marker = world(Solid.sphere(.4, 12).translate((0, 0, -.5)))
    patches = trimmed.decompose()
    local = [i for i, patch in enumerate(patches) if volume(patch ^ marker) > EPS]
    require(len(local) == 1, "ball: ambiguous relief under socket")
    patches.pop(local[0])
    # A different, disconnected surface can clip the outer edge of this
    # relief cylinder. Rejoin it instead of notching an unrelated limb.
    for patch in patches:
        retained += patch
    base = retained + world(stud)

    # An explicit spherical profile fixes the lip diameter even at coarse
    # tessellation. Bevel, slots and an annular moat let each petal flex out.
    polar = np.linspace(math.acos((bevel-h)/bore), 0., SEGMENTS//2)
    bowl = _lathe([(0, -.1), (mouth+bevel+.1, -.1)] +
                  [(bore*math.sin(a), h+bore*math.cos(a)) for a in polar])
    moat = _cylinder(outer, -.1, root) - _cylinder(sleeve, -.2, root+.1)
    slot = Solid.cube((2*sleeve+flex_gap, slit, root+.1), center=True).translate((0, 0, (root-.1)/2))
    cap = child - world(bowl + moat + slot + slot.rotate((0, 0, 90)))
    base,residue=_stud_shell(base)
    require(volume(base)>EPS, "ball stud: empty part")
    check_part(cap, "ball socket")
    require(volume(base ^ cap) <= EPS, "ball: interference at rest")

    # A snap fit needs flex. Exempt only the inward-projecting tips
    # along the insertion corridor, then test all remaining surfaces.
    relief_path = world(_cylinder(r+.025, -.1, h))
    path = insertion([base], cap - relief_path, axis)
    lip_overlap = volume(base ^ (cap ^ relief_path).translate(axis*(h-bevel)))
    require(lip_overlap > EPS and capture < flex_gap, "ball: lost snap retention")
    path.update(mode="snap_fit", rigid_check_excludes="socket lip only",
                lip_overlap_at_equator_mm3=lip_overlap, required_radial_flex_mm=capture,
                available_radial_relief_mm=flex_gap, physical_flex_verified=False)
    info = dict(type="ball", center_mm=(pose[:3, 3]+axis*h).tolist(), axis=axis.tolist(),
                diameter_mm=2*r, depth_mm=h+bore, stem_diameter_mm=2*stem,
                radial_clearance_mm=gap, socket_diameter_mm=2*bore,
                socket_depth_mm=h+bore, mouth_diameter_mm=2*mouth,
                center_offset_mm=h, min_wall_mm=wall, petal_count=4,
                slot_width_mm=slit, relief_deg=tilt, relief_radius_mm=size,
                retention_mm=capture, insertion=path, shim_thickness_mm=round(gap+.02, 3),
                shim_preload_mm=.02, holding_method="opposed compliant shims, physical test required",
                hardware=f"可选两片约 {gap+.02:.2f} mm 厚的可压缩弹性衬垫，含胶层",
                assembly_note="先用试件试装。清除球窝、十字槽与环槽残料，沿轴线轻压入四瓣卡口。"
                              "若发白或明显卡滞，立即停止。若松，在球窝赤道相对两瓣内侧各贴一小片弹性衬垫，"
                              "避开卡口与槽口，再验证持姿和拔出阻力。")
    if residue is not None:
        info['coplanar_residue']=residue
    return base, cap, info
