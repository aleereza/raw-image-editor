#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# dependencies = ["pillow>=11"]
# ///
"""Write a soft copy of each raw file's embedded JPEG, so that a verification run has eyes below the eye cutoff.

  soften.py FOLDER NEF... [--blur PX]

`rie_verify.py up --seed eyes` and `seed --kind eyes` run this with the checkout's Python after hard-linking the NEFs
into FOLDER; run by hand, uv provides Pillow. For each NEF it writes FOLDER/<stem>-soft.JPG: the camera's full-size
JPEG from inside the raw file, blurred with a Gaussian of PX pixels (default 6), carrying the raw file's tags (camera,
capture time, shutter count, orientation, exposure). The app takes it for a camera JPEG of its own, because its name
pairs with no raw file, shot at the same moment as the original, so it usually joins the original's burst.

None of the sample photos scores below the cutoff of 34 by itself (ADR 0034). Blurred by 6 px, the copies of the
first three samples with faces scored 12, 20 and 31 with every face still found; at 4 px one copy kept an eye at 37,
because the score is noisy that close to the cutoff. exiftool only reads the raw files; it writes the new JPEGs alone.
"""

from __future__ import annotations

import argparse
import subprocess
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageFilter


def soften(nef: Path, folder: Path, blur: float) -> Path:
    target = folder / f"{nef.stem}-soft.JPG"
    if target.exists():
        raise SystemExit(f"{target} exists already")
    jpeg = subprocess.run(["exiftool", "-b", "-JpgFromRaw", str(nef)], capture_output=True, check=True).stdout
    if not jpeg:
        raise SystemExit(f"{nef} holds no full-size JPEG")
    with Image.open(BytesIO(jpeg)) as img:
        img.filter(ImageFilter.GaussianBlur(blur)).save(target, quality=92)
    tags = ["-TagsFromFile", str(nef), "-all:all", "--PreviewImage", "--JpgFromRaw", "--ThumbnailImage"]
    subprocess.run(["exiftool", "-q", "-q", "-overwrite_original", *tags, str(target)], check=True)
    return target


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("folder", type=Path, help="the shoot folder to write into (it must exist)")
    parser.add_argument("nefs", type=Path, nargs="+", help="raw files to copy, which stay untouched")
    parser.add_argument("--blur", type=float, default=6.0, help="Gaussian blur in full-size pixels (default 6)")
    args = parser.parse_args()
    if not args.folder.is_dir():
        raise SystemExit(f"{args.folder} is not a folder")
    for nef in args.nefs:
        print(f"{soften(nef, args.folder, args.blur).name}: {nef.name} blurred by {args.blur:g} px")


if __name__ == "__main__":
    main()
