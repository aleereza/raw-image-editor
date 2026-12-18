#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# dependencies = ["numpy>=2", "pillow>=11"]
# ///
"""Write a made-up shoot of camera-like JPEGs for verification runs: drawn charts, so the evidence shows no one.

  make_shoot.py FOLDER [--count N]

`rie_verify.py up` and `seed` run this with the checkout's Python for `--seed synthetic`; run by hand, uv provides
Pillow and NumPy. Each frame is a drawn chart with a large label (A1, B1, B2, ...) and Nikon D7100 EXIF (capture time
with hundredths, focal length, aperture, shutter speed, ISO, flash off), so the app's real scan, previews, focus
analysis, grouping and sorting run on it. A JPEG without a raw file is a photo of its own (plan §4.1). The default 12
frames make two scenes:

- scene 1: A1 alone; B1-B4, a burst 0.2 s apart with B3 blurred; C1 very dark (a flash that did not fire);
- scene 2 (ten minutes later): D1-D3, a burst 0.3 s apart; E1, F1 (blurred) and G1, 20 s apart.

More frames add singles to scene 2; fewer take the first N. Faces and RawTherapee edits need real raw files: seed
the sample NEFs instead (`--seed samples`), or for eye focus the NEFs with soft copies (`--seed eyes`).
"""

from __future__ import annotations

import argparse
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont
from PIL.TiffImagePlugin import IFDRational

SIZE = (2400, 1600)
START = datetime(2026, 5, 1, 10, 0, 0)
# label, seconds after START, look (one per subject), blur radius, brightness
PLAN = [
    ("A1", 0.0, 0, 0, 1.0),
    ("B1", 30.0, 1, 0, 1.0),
    ("B2", 30.2, 1, 0, 1.0),
    ("B3", 30.4, 1, 14, 1.0),
    ("B4", 30.6, 1, 0, 1.0),
    ("C1", 45.0, 2, 0, 0.05),
    ("D1", 600.0, 3, 0, 1.0),
    ("D2", 600.3, 3, 0, 1.0),
    ("D3", 600.6, 3, 0, 1.0),
    ("E1", 620.0, 4, 0, 1.0),
    ("F1", 640.0, 5, 18, 1.0),
    ("G1", 660.0, 6, 0, 1.0),
]
# scene settings: focal length (mm), f-number, exposure time (s), ISO
SETTINGS = {1: (35, 2.0, 1 / 250, 400), 2: (50, 4.0, 1 / 500, 200)}


def plan(count: int) -> list[tuple[str, float, int, int, float]]:
    frames = PLAN[:count]
    for n in range(len(PLAN), count):
        frames.append((f"H{n - len(PLAN) + 1}", 680.0 + 20 * (n - len(PLAN)), 7 + n, 0, 1.0))
    return frames


def chart(look: int, label: str, shift: int) -> Image.Image:
    rng = np.random.default_rng(look)
    top, bottom = rng.integers(40, 215, 3), rng.integers(40, 215, 3)
    ramp = np.linspace(0.0, 1.0, SIZE[1])[:, None, None]
    pixels = (top * (1 - ramp) + bottom * ramp) * np.ones((1, SIZE[0], 1))
    image = Image.fromarray(pixels.astype(np.uint8), "RGB")
    draw = ImageDraw.Draw(image)
    for _ in range(9):
        x, y = int(rng.integers(0, SIZE[0] - 500)) + shift, int(rng.integers(0, SIZE[1] - 400))
        w, h = int(rng.integers(160, 500)), int(rng.integers(120, 400))
        color = tuple(int(c) for c in rng.integers(0, 256, 3))
        (draw.ellipse if rng.random() < 0.5 else draw.rectangle)((x, y, x + w, y + h), fill=color)
    # fine detail for the focus analysis: a checkerboard and a fan of thin lines
    cx, cy = int(rng.integers(200, SIZE[0] - 700)) + shift, int(rng.integers(200, SIZE[1] - 600))
    for i in range(24):
        for j in range(16):
            if (i + j) % 2 == 0:
                draw.rectangle((cx + 16 * i, cy + 16 * j, cx + 16 * i + 15, cy + 16 * j + 15), fill=(20, 20, 20))
    for k in range(40):
        draw.line((cx + 200, cy + 450, cx + 10 * k, cy + 300), fill=(240, 240, 240), width=2)
    try:
        font: ImageFont.FreeTypeFont | ImageFont.ImageFont = ImageFont.load_default(size=260)
    except (OSError, ImportError):
        font = ImageFont.load_default()
    draw.text(
        (SIZE[0] // 2 + shift, SIZE[1] // 2),
        label,
        font=font,
        anchor="mm",
        fill="white",
        stroke_width=12,
        stroke_fill="black",
    )
    return image


def exif_for(when: datetime, scene: int) -> Image.Exif:
    focal, fnumber, exposure, iso = SETTINGS[scene]
    exif = Image.Exif()
    exif[0x010F] = "NIKON CORPORATION"  # Make
    exif[0x0110] = "NIKON D7100"  # Model
    exif[0x0112] = 1  # Orientation
    exif[0x0131] = "rie verify make_shoot.py"  # Software
    sub = exif.get_ifd(0x8769)
    sub[0x9003] = when.strftime("%Y:%m:%d %H:%M:%S")  # DateTimeOriginal
    sub[0x9291] = f"{when.microsecond // 10000:02d}"  # SubSecTimeOriginal
    sub[0x829A] = IFDRational(1, round(1 / exposure))  # ExposureTime
    sub[0x829D] = IFDRational(round(fnumber * 10), 10)  # FNumber
    sub[0x8827] = iso  # ISOSpeedRatings
    sub[0x920A] = IFDRational(focal, 1)  # FocalLength
    sub[0x9209] = 16  # Flash: off, did not fire
    return exif


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("folder", type=Path, help="the shoot folder to create (must not exist)")
    parser.add_argument("--count", type=int, default=len(PLAN), help=f"frames (default {len(PLAN)})")
    args = parser.parse_args()
    args.folder.mkdir(parents=True)
    noise = np.random.default_rng(99)
    for n, (label, seconds, look, blur, brightness) in enumerate(plan(args.count), start=1):
        when = START + timedelta(seconds=seconds)
        image = chart(look, label, shift=6 * int(label[1:]))
        if blur:
            image = image.filter(ImageFilter.GaussianBlur(blur))
        pixels = np.asarray(image, dtype=np.float32) * brightness + noise.normal(0, 3, (SIZE[1], SIZE[0], 3))
        image = Image.fromarray(np.clip(pixels, 0, 255).astype(np.uint8), "RGB")
        path = args.folder / f"DSC_{n:04d}.JPG"
        image.save(path, "JPEG", quality=90, exif=exif_for(when, 1 if seconds < 300 else 2))
        path.chmod(0o444)  # like the read-only samples: nothing may write a photo
    print(f"wrote {args.count} made-up frames to {args.folder}")


if __name__ == "__main__":
    main()
