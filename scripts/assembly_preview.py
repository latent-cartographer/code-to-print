"""Exploded orthographic views and true-size relative sections through each joint."""
from __future__ import annotations

import math

import matplotlib
matplotlib.use("Agg")
from matplotlib.figure import Figure
from matplotlib.patches import PathPatch, Rectangle
from matplotlib.path import Path
import numpy as np
from PIL import Image, ImageDraw


PALETTE = ["#829ab1", "#4288c8", "#58b29c", "#bc83c4", "#cf7661", "#879563"]
GOLD = "#e6a039"
INK = "#1a3249"
PAPER = "#eef3f7"


def exploded(assembly, colors, *, assembled=False, view=(0.44, -0.85, 0.29)):
    """Render original triangles back to front. This overview does not affect exports."""
    bounds = np.array([m.bounding_box() for m in assembly.parts.values()])
    span = np.max(bounds[:, 3:].max(0) - bounds[:, :3].min(0))
    shifts = {name: np.zeros(3) for name in assembly.parts}
    for cut in assembly.cuts:
        gap = max(0.14 * span, 3.8 * max(j["depth_mm"] for j in cut["joints"]))
        delta = (0 if assembled else gap) * np.array(cut["normal"])
        parent = shifts[cut["parent"]]
        shifts[cut["child"]] = parent + delta
        for j in cut["joints"]:
            if "pin" in j:
                shifts[j["pin"]] = parent + delta / 2

    view = np.asarray(view, dtype=float)
    view /= np.linalg.norm(view)
    right = np.cross([0, 0, 1], view)
    right /= np.linalg.norm(right)
    up = np.cross(view, right)
    light = 0.56 * view + 0.71 * up - 0.42 * right
    items, shades = [], []
    for name, solid in assembly.parts.items():
        raw = solid.to_mesh()
        pts = raw.vert_properties[:, :3] + shifts[name]
        tri = pts[raw.tri_verts]
        # Split long planar triangles to reduce depth-sort artifacts on flat faces.
        if len(tri) < 10000:
            import trimesh as tm
            refined, faces = tm.remesh.subdivide_to_size(
                pts, raw.tri_verts, max_edge=span / 12, max_iter=6)
            tri = refined[faces]
        n = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
        n /= np.maximum(1e-20, np.linalg.norm(n, axis=1, keepdims=True))
        keep = np.einsum("ij,j->i", n, view) > 0
        n = n[keep]
        basis = np.stack([right, -up, view])
        items.append(np.einsum("ijk,lk->ijl", tri[keep], basis))
        rgb = np.frombuffer(bytes.fromhex(colors[name][1:]), dtype=np.uint8)
        key = np.maximum(0, np.einsum("ij,j->i", n, light))
        rim = (1 - np.einsum("ij,j->i", n, view)) ** 3
        shade = rgb * (0.47 + 0.62 * key[:, None]) + (rim * 35)[:, None]
        shades.append(np.clip(shade, 0, 255).astype(np.uint8))

    triangles = np.concatenate(items)
    shades = np.concatenate(shades)
    xy = triangles[:, :, :2]
    xy -= xy.min(axis=(0, 1))
    size = np.array([2300, 3200])
    xy *= min((size - 90) / np.maximum(xy.max(axis=(0, 1)), 1e-6))
    xy += (size - xy.max(axis=(0, 1))) / 2
    image = Image.new("RGB", tuple(size), PAPER)
    draw = ImageDraw.Draw(image)
    coords = xy.round().astype(int).reshape(-1, 6).tolist()
    rgb = shades.tolist()
    for i in triangles[:, :, 2].mean(axis=1).argsort():
        draw.polygon(coords[i], fill=tuple(rgb[i]))
    return image.resize((1150, 1600), Image.Resampling.LANCZOS)


def draw_section(ax, joint, cut, assembly, colors):
    u, z = np.array(cut["x_axis"]), np.array(cut["normal"])
    axes = np.stack([u, z, np.cross(u, z)])
    trans = np.column_stack([axes, -axes @ joint["center_mm"]])
    names = [cut["parent"], cut["child"]]
    if "pin" in joint:
        names.append(joint["pin"])
    for name in names:
        loops = assembly.parts[name].transform(trans).slice(0).to_polygons()
        if loops:
            paths = [Path(np.vstack([p, p[0]]), closed=True) for p in loops]
            ax.add_patch(PathPatch(Path.make_compound_path(*paths), facecolor=colors[name],
                                   edgecolor=INK, linewidth=0.55))
    if joint["type"] == "magnet":
        d, h = joint["diameter_mm"], joint["depth_mm"]
        for start in [-joint["socket_depth_mm"], joint["socket_depth_mm"] - h]:
            ax.add_patch(Rectangle((-d/2, start), d, h, facecolor=GOLD, edgecolor=INK,
                                   linestyle="--", linewidth=0.7))
    reach = max(joint["socket_depth_mm"] * 1.38, joint["socket_diameter_mm"] * 0.72)
    ax.set(xlim=(-1.28 * reach, 1.28 * reach), ylim=(-reach, reach), aspect="equal")
    ax.axvline(0, color=INK, linestyle=":", linewidth=0.55)
    ax.axis("off")


def render(assembly, out, *, auto=False):
    names = [k for k in assembly.parts if k not in assembly.pin_axes]
    colors = {k: PALETTE[i % len(PALETTE)] for i, k in enumerate(names)}
    colors.update({name: GOLD for name in assembly.pin_axes})
    overview = exploded(assembly, colors)
    rows = [(c, j) for c in reversed(assembly.cuts) for j in c["joints"]]
    pages = math.ceil(len(rows) / 4)
    kinds = {"magnet": "Magnet pair", "d_peg": "D-shaped peg", "peg": "Round peg", "dowel": "Loose pin"}
    for page in range(pages):
        fig = Figure(figsize=(11, 8.5), facecolor="white")
        def label(x, y, text, size=10, color=INK, weight="normal"):
            fig.text(x, y, text, fontsize=size, color=color, weight=weight, va="center")

        label(0.044, 0.949, "CODE TO PRINT    /    ASSEMBLY     " + ("2.0" if auto else "01"), 10, "#437695", "bold")
        label(0.044, 0.892, "Exploded view", 23, weight="bold")
        label(0.503, 0.892, "Joint sections", 23, weight="bold")
        label(0.862, 0.949, f"MM     /     {page+1:02}   OF   {pages:02}", 9, "#537084")
        ax = fig.add_axes([0.041, 0.085, 0.42, 0.755])
        ax.imshow(overview)
        ax.axis("off")
        for i, (cut, j) in enumerate(rows[page * 4:page * 4 + 4]):
            cy = 0.751 - i * 0.192
            draw_section(fig.add_axes([0.492, cy-0.076, 0.153, 0.152]), j, cut, assembly, colors)
            parent, child = cut["parent"], cut["child"]
            title = f"{parent}  /  {child}"
            label(0.669, cy + 0.055, title[:33], 10, "#496780", "bold")
            kind = kinds[j["type"]]
            if "pin" in j:
                kind += " " + j["pin"][4:].replace("_", ".")
            label(0.669, cy + 0.016, kind, 15, weight="bold")
            length = j.get("pin_length_mm", j["depth_mm"])
            label(0.669, cy - 0.021, f'Ø {j["diameter_mm"]:g}  ×  {length:g} mm')
            label(0.669, cy - 0.052, f'Socket   Ø {j["socket_diameter_mm"]:g}  ×  {j["socket_depth_mm"]:g} mm')
        label(0.044, 0.042, f"{len(assembly.parts):02} printed parts    /    Gold denotes separate pins or magnets.    "
              "Sections use independent scales.", 9, "#537084")
        fig.savefig(out / f"assembly_{page + 1:02}.png", dpi=175)
        fig.clear()
