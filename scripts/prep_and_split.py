#!/usr/bin/env python3
"""
Code-to-Print 2D Pre-Processing, 4-View Turnaround Splitter & Gate-1 Anatomy QA Grid.

Subcommands:
  clean       Remove crumpled-paper noise from a hand-drawn sketch -> pure #FFFFFF 1024x1024 PNG.
  split       Split a 4-view turnaround sheet via 2D connected components with unified scale & baseline.
  anatomy-qa  Generate a 2x2 magnified Anatomy QA inspection sheet (Head / Viewer-Left Hand /
              Viewer-Right & Chest Hand / Feet Ground-Plane Baseline) BEFORE spending 3D credits.

Usage:
  uv run --project ~/.gemini/config/skills/code-to-print python \
    ~/.gemini/config/skills/code-to-print/scripts/prep_and_split.py clean raw.jpg -o clean_1024.png

  uv run --project ~/.gemini/config/skills/code-to-print python \
    ~/.gemini/config/skills/code-to-print/scripts/prep_and_split.py split sheet.png -o turnaround/

  uv run --project ~/.gemini/config/skills/code-to-print python \
    ~/.gemini/config/skills/code-to-print/scripts/prep_and_split.py anatomy-qa hero.png -o anatomy_qa_grid.png
"""

from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont
from scipy import ndimage


def _load_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = [
        "/System/Library/Fonts/SFNSMono.ttf",
        "/System/Library/Fonts/Menlo.ttc",
        "/System/Library/Fonts/Helvetica.ttc",
        "/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    ]
    for path in candidates:
        if Path(path).exists():
            try:
                return ImageFont.truetype(path, size=size)
            except OSError:
                continue
    return ImageFont.load_default()


def clean_sketch(
    input_path: Path,
    output_path: Path,
    canvas_size: int = 1024,
    margin_ratio: float = 0.08,
    ink_cutoff: float = 0.80,
) -> Path:
    """Remove crumpled paper background and normalize line art onto a pure #FFFFFF square."""
    img = Image.open(input_path).convert("L")
    arr = np.asarray(img, dtype=np.float32) / 255.0

    # Estimate low-frequency paper illumination via morphological grey closing
    bg = ndimage.grey_closing(arr, size=(25, 25))
    bg = ndimage.gaussian_filter(bg, sigma=8.0)
    normalized = np.clip(arr / np.maximum(bg, 1e-3), 0.0, 1.0)

    low = 0.25
    high = ink_cutoff
    stretched = np.clip((normalized - low) / max(high - low, 1e-3), 0.0, 1.0)
    stretched = np.power(stretched, 1.25)

    # Remove tiny isolated dust specks (< 12 px)
    ink_mask = stretched < 0.85
    labeled, n_comp = ndimage.label(ink_mask)
    if n_comp > 0:
        sizes = ndimage.sum(ink_mask, labeled, range(1, n_comp + 1))
        small = np.isin(labeled, np.where(sizes < 12)[0] + 1)
        stretched[small] = 1.0
        ink_mask = stretched < 0.85

    ys, xs = np.where(ink_mask)
    if len(xs) == 0 or len(ys) == 0:
        raise ValueError("No dark ink strokes detected in sketch; try raising --ink-cutoff.")

    pad = 12
    x0, x1 = max(0, int(xs.min()) - pad), min(arr.shape[1], int(xs.max()) + pad)
    y0, y1 = max(0, int(ys.min()) - pad), min(arr.shape[0], int(ys.max()) + pad)
    crop = (stretched[y0:y1, x0:x1] * 255.0).round().astype(np.uint8)
    crop_img = Image.fromarray(crop, mode="L").convert("RGB")

    avail = int(canvas_size * (1.0 - 2.0 * margin_ratio))
    scale = min(avail / crop_img.width, avail / crop_img.height)
    new_w = max(1, int(round(crop_img.width * scale)))
    new_h = max(1, int(round(crop_img.height * scale)))
    resized = crop_img.resize((new_w, new_h), Image.Resampling.LANCZOS)

    canvas = Image.new("RGB", (canvas_size, canvas_size), (255, 255, 255))
    ox = (canvas_size - new_w) // 2
    oy = (canvas_size - new_h) // 2
    canvas.paste(resized, (ox, oy))

    output_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(output_path)
    print(f"[clean] Saved clean {canvas_size}x{canvas_size} sketch -> {output_path}")
    return output_path


def split_turnaround(
    sheet_path: Path,
    out_dir: Path,
    layout: str = "auto",
    canvas_size: int = 1024,
    margin_ratio: float = 0.07,
    bg_threshold: int = 235,
) -> list[Path]:
    """
    Split a 4-view turnaround sheet into normalized 1024x1024 PNGs.
    Uses 2D connected components (not naive quarter-width slicing) and applies a UNIFIED
    global scale factor & identical ground-plane baseline across all 4 views.
    """
    img = Image.open(sheet_path).convert("RGB")
    rgb = np.asarray(img)
    h, w = rgb.shape[:2]

    if layout == "auto":
        layout = "row4" if (w / max(h, 1)) >= 1.55 else "grid2x2"

    fg = np.any(rgb < bg_threshold, axis=2)
    fg = ndimage.binary_opening(fg, structure=np.ones((3, 3)))

    raw_crops: list[Image.Image] = []
    if layout == "row4":
        labeled, n_comp = ndimage.label(fg)
        comp_stats = []
        if n_comp > 0:
            areas = ndimage.sum(fg, labeled, range(1, n_comp + 1))
            min_area = max(1500, int(h * w * 0.002))
            for cid, area in enumerate(areas, start=1):
                if area >= min_area:
                    ys, xs = np.where(labeled == cid)
                    comp_stats.append(
                        (float(xs.mean()), cid, int(xs.min()), int(xs.max()), int(ys.min()), int(ys.max()))
                    )
        comp_stats.sort(key=lambda t: t[0])

        if len(comp_stats) == 4:
            for _, cid, x0, x1, y0, y1 in comp_stats:
                pad = 6
                cx0, cx1 = max(0, x0 - pad), min(w, x1 + pad)
                cy0, cy1 = max(0, y0 - pad), min(h, y1 + pad)
                sub_rgb = rgb[cy0:cy1, cx0:cx1].copy()
                sub_mask = ndimage.binary_dilation(labeled[cy0:cy1, cx0:cx1] == cid, iterations=3)
                sub_rgb[~sub_mask] = 255
                raw_crops.append(Image.fromarray(sub_rgb, mode="RGB"))
        else:
            pw = w / 4.0
            for i in range(4):
                x0, x1 = int(i * pw), int((i + 1) * pw)
                sub_fg = fg[:, x0:x1]
                ys, xs = np.where(sub_fg)
                if len(ys) == 0:
                    raw_crops.append(img.crop((x0, 0, x1, h)))
                else:
                    pad = 6
                    raw_crops.append(
                        img.crop((
                            max(0, x0 + int(xs.min()) - pad),
                            max(0, int(ys.min()) - pad),
                            min(w, x0 + int(xs.max()) + pad),
                            min(h, int(ys.max()) + pad),
                        ))
                    )
    elif layout == "grid2x2":
        hw, hh = w // 2, h // 2
        boxes = [(0, 0, hw, hh), (hw, 0, w, hh), (0, hh, hw, h), (hw, hh, w, h)]
        for bx0, by0, bx1, by1 in boxes:
            sub_fg = fg[by0:by1, bx0:bx1]
            ys, xs = np.where(sub_fg)
            if len(ys) == 0:
                raw_crops.append(img.crop((bx0, by0, bx1, by1)))
            else:
                pad = 6
                raw_crops.append(
                    img.crop((
                        max(bx0, bx0 + int(xs.min()) - pad),
                        max(by0, by0 + int(ys.min()) - pad),
                        min(bx1, bx0 + int(xs.max()) + pad),
                        min(by1, by0 + int(ys.max()) + pad),
                    ))
                )
    else:
        raise ValueError(f"Unsupported layout: {layout}")

    max_w = max(c.width for c in raw_crops)
    max_h = max(c.height for c in raw_crops)
    avail = int(canvas_size * (1.0 - 2.0 * margin_ratio))
    global_scale = min(avail / max_w, avail / max_h)
    baseline_y = canvas_size - int(canvas_size * margin_ratio)

    names = ["01_front.png", "02_side_a.png", "03_back.png", "04_side_b.png"]
    labels = ["01 FRONT", "02 SIDE A (CHECK L/R)", "03 BACK", "04 SIDE B (CHECK L/R)"]
    out_dir.mkdir(parents=True, exist_ok=True)
    saved: list[Path] = []
    normalized_imgs: list[Image.Image] = []

    for name, crop in zip(names, raw_crops):
        new_w = max(1, int(round(crop.width * global_scale)))
        new_h = max(1, int(round(crop.height * global_scale)))
        resized = crop.resize((new_w, new_h), Image.Resampling.LANCZOS)
        canvas = Image.new("RGB", (canvas_size, canvas_size), (255, 255, 255))
        ox = (canvas_size - new_w) // 2
        oy = max(0, baseline_y - new_h)
        canvas.paste(resized, (ox, oy))
        out_path = out_dir / name
        canvas.save(out_path)
        saved.append(out_path)
        normalized_imgs.append(canvas)
        print(f"[split] Saved {out_path} (crop={crop.size} -> scaled={resized.size}, baseline={baseline_y})")

    # Build annotated QA preview strip with shared baseline line
    thumb = 360
    header_h = 34
    strip = Image.new("RGB", (thumb * 4, thumb + header_h), (18, 22, 29))
    draw = ImageDraw.Draw(strip)
    font = _load_font(15)
    base_y_thumb = header_h + int(round(baseline_y * thumb / canvas_size))

    for i, (im, label) in enumerate(zip(normalized_imgs, labels)):
        x_off = i * thumb
        strip.paste(im.resize((thumb, thumb), Image.Resampling.LANCZOS), (x_off, header_h))
        draw.text((x_off + 12, 8), label, fill=(230, 237, 243), font=font)
        draw.line([(x_off, header_h), (x_off, thumb + header_h)], fill=(60, 70, 86), width=2)

    # Shared red baseline to visually verify foot height parity across all 4 views
    draw.line([(0, base_y_thumb), (thumb * 4, base_y_thumb)], fill=(230, 52, 60), width=2)

    strip_path = out_dir / "views_preview.png"
    strip.save(strip_path)
    print(f"[split] Saved annotated preview strip -> {strip_path}")
    print("[split] NOTE: Check 02_side_a.png & 04_side_b.png facing directions before uploading to Hunyuan 3D!")
    return saved


def _fit_panel_zoom(
    img: Image.Image,
    box: tuple[int, int, int, int],
    panel_size: int = 600,
    draw_baseline_y: int | None = None,
) -> Image.Image:
    """Crop box from img, fit cleanly into a square dark-framed zoom panel."""
    x0, y0, x1, y1 = box
    crop = img.crop((x0, y0, x1, y1))
    scale = min((panel_size - 24) / max(crop.width, 1), (panel_size - 24) / max(crop.height, 1))
    nw = max(1, int(round(crop.width * scale)))
    nh = max(1, int(round(crop.height * scale)))
    resized = crop.resize((nw, nh), Image.Resampling.LANCZOS)

    panel = Image.new("RGB", (panel_size, panel_size), (242, 244, 248))
    ox = (panel_size - nw) // 2
    oy = (panel_size - nh) // 2
    panel.paste(resized, (ox, oy))

    if draw_baseline_y is not None:
        rel_y = (draw_baseline_y - y0) * scale + oy
        if 0 <= rel_y < panel_size:
            draw = ImageDraw.Draw(panel)
            draw.line([(0, int(round(rel_y))), (panel_size, int(round(rel_y)))], fill=(230, 42, 52), width=2)
    return panel


def generate_anatomy_qa(
    input_path: Path,
    output_path: Path,
    bg_threshold: int = 238,
    panel_size: int = 600,
) -> Path:
    """
    Gate-1 Anatomy Microscope:
    Automatically detects foreground bounds and renders a 2x2 high-magnification QA grid:
      1. HEAD & FACE
      2. VIEWER-LEFT HAND / ARM (CHARACTER RIGHT) — check opposable shorter thumb + 4 fingers!
      3. VIEWER-RIGHT & CHEST HAND (CHARACTER LEFT) — check opposable shorter thumb + 4 fingers!
      4. FEET & GROUND PLANE — check both soles rest evenly on red ground baseline.
    """
    img = Image.open(input_path).convert("RGB")
    rgb = np.asarray(img)
    h, w = rgb.shape[:2]

    fg = np.any(rgb < bg_threshold, axis=2)
    fg = ndimage.binary_opening(fg, structure=np.ones((3, 3)))
    ys, xs = np.where(fg)
    if len(xs) == 0 or len(ys) == 0:
        raise ValueError(f"Could not detect foreground figure in {input_path}.")

    fx0, fx1 = int(xs.min()), int(xs.max())
    fy0, fy1 = int(ys.min()), int(ys.max())
    fw = max(1, fx1 - fx0)
    fh = max(1, fy1 - fy0)

    def _region_box(rx0: float, ry0: float, rx1: float, ry1: float, tighten: bool = True) -> tuple[int, int, int, int]:
        bx0 = max(0, int(round(fx0 + fw * rx0)))
        by0 = max(0, int(round(fy0 + fh * ry0)))
        bx1 = min(w, int(round(fx0 + fw * rx1)))
        by1 = min(h, int(round(fy0 + fh * ry1)))
        if tighten and bx1 > bx0 and by1 > by0:
            sub = fg[by0:by1, bx0:bx1]
            sys_, sxs_ = np.where(sub)
            if len(sxs_) > 40:
                pad = max(14, int(round(0.03 * max(fw, fh))))
                bx0 = max(0, bx0 + int(sxs_.min()) - pad)
                by0 = max(0, by0 + int(sys_.min()) - pad)
                bx1 = min(w, bx0 + int(sxs_.max() - sxs_.min()) + 2 * pad)
                by1 = min(h, by0 + int(sys_.max() - sys_.min()) + 2 * pad)
        return (bx0, by0, max(bx0 + 16, bx1), max(by0 + 16, by1))

    # 4 critical anatomical inspection zones
    head_box = _region_box(0.22, -0.02, 0.78, 0.27, tighten=True)
    left_hand_box = _region_box(-0.04, 0.24, 0.50, 0.70, tighten=True)
    right_hand_box = _region_box(0.30, 0.16, 1.04, 0.62, tighten=True)
    feet_box = _region_box(-0.04, 0.74, 1.04, 1.04, tighten=False)

    panels = [
        ("01 / HEAD & FACE  (CHECK SYMMETRY / EYES / CREST)", _fit_panel_zoom(img, head_box, panel_size)),
        ("02 / VIEWER-LEFT HAND [CHAR RIGHT]  (CHECK SHORTER THUMB!)", _fit_panel_zoom(img, left_hand_box, panel_size)),
        ("03 / VIEWER-RIGHT & CHEST HAND [CHAR LEFT]  (CHECK THUMB!)", _fit_panel_zoom(img, right_hand_box, panel_size)),
        ("04 / FEET & GROUND BASELINE  (RED LINE = LOWEST SOLE)", _fit_panel_zoom(img, feet_box, panel_size, draw_baseline_y=fy1)),
    ]

    pad = 16
    top_banner = 62
    label_h = 34
    grid_w = panel_size * 2 + pad * 3
    grid_h = top_banner + (panel_size + label_h) * 2 + pad * 3

    sheet = Image.new("RGB", (grid_w, grid_h), (14, 17, 23))
    draw = ImageDraw.Draw(sheet)
    title_font = _load_font(20)
    sub_font = _load_font(14)

    draw.text(
        (pad, 12),
        f"GATE-1 ANATOMY QA MICROSCOPE  |  {input_path.name}",
        fill=(242, 246, 252),
        font=title_font,
    )
    draw.text(
        (pad, 38),
        "MANDATORY CHECK BEFORE 3D: 4 fingers + 1 SHORTER opposable thumb on BOTH hands, crisp claws, level feet.",
        fill=(235, 118, 92),
        font=sub_font,
    )

    for idx, (label, pan) in enumerate(panels):
        row, col = divmod(idx, 2)
        px = pad + col * (panel_size + pad)
        py = top_banner + pad + row * (panel_size + label_h + pad)
        draw.rectangle([px, py, px + panel_size, py + label_h], fill=(26, 32, 43))
        draw.text((px + 12, py + 9), label, fill=(232, 238, 246), font=sub_font)
        sheet.paste(pan, (px, py + label_h))
        draw.rectangle([px, py, px + panel_size, py + label_h + panel_size], outline=(58, 69, 88), width=2)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(output_path)
    print(f"[anatomy-qa] Saved Gate-1 2x2 anatomy inspection grid -> {output_path}")
    return output_path


def main() -> None:
    parser = argparse.ArgumentParser(description="Code-to-Print 2D prep, 4-view split & Gate-1 anatomy QA.")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_clean = sub.add_parser("clean", help="Clean paper noise from hand-drawn sketch")
    p_clean.add_argument("input", type=Path)
    p_clean.add_argument("-o", "--output", type=Path, required=True)
    p_clean.add_argument("--size", type=int, default=1024)
    p_clean.add_argument("--ink-cutoff", type=float, default=0.80)

    p_split = sub.add_parser("split", help="Split 4-view turnaround sheet into individual PNGs")
    p_split.add_argument("input", type=Path)
    p_split.add_argument("-o", "--out-dir", type=Path, required=True)
    p_split.add_argument("--layout", choices=["auto", "row4", "grid2x2"], default="auto")
    p_split.add_argument("--size", type=int, default=1024)
    p_split.add_argument("--bg-threshold", type=int, default=235)

    p_qa = sub.add_parser("anatomy-qa", help="Generate Gate-1 2x2 magnified anatomy QA grid")
    p_qa.add_argument("input", type=Path)
    p_qa.add_argument("-o", "--output", type=Path, required=True)
    p_qa.add_argument("--bg-threshold", type=int, default=238)
    p_qa.add_argument("--panel-size", type=int, default=600)

    args = parser.parse_args()
    if args.cmd == "clean":
        clean_sketch(args.input, args.output, canvas_size=args.size, ink_cutoff=args.ink_cutoff)
    elif args.cmd == "split":
        split_turnaround(
            args.input,
            args.out_dir,
            layout=args.layout,
            canvas_size=args.size,
            bg_threshold=args.bg_threshold,
        )
    elif args.cmd == "anatomy-qa":
        generate_anatomy_qa(
            args.input,
            args.output,
            bg_threshold=args.bg_threshold,
            panel_size=args.panel_size,
        )


if __name__ == "__main__":
    main()
