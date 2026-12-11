#!/usr/bin/env python3
"""Convert a picture into a cross-stitch pattern (.oxs) that the editor can open.

Usage:
    python tools/image_to_pattern.py picture.png
    python tools/image_to_pattern.py picture.png --width 80 --colors 15

The picture is reduced to a limited set of DMC threads, one stitch per grid cell.
Requires Python 3.10+ with Pillow and NumPy (`pip install pillow numpy`).
"""

from __future__ import annotations

import argparse
import json
import sys
import xml.etree.ElementTree as ET
from collections import Counter, deque
from pathlib import Path

import numpy as np
from PIL import Image

REPO_ROOT = Path(__file__).resolve().parent.parent
DMC_PALETTE = REPO_ROOT / "app" / "public" / "palettes" / "DMC.embpal"
OUTPUT_DIR = REPO_ROOT / "patterns"

EMPTY = -1  # A grid cell with no stitch (bare fabric).
SYMBOL_FONT = "Ursasoftware"
# Printable characters used as chart symbols, most distinct shapes first.
SYMBOLS = "XO+#@%&*=/\\<>^ABCDEFGHJKLMNPRSTUVWYZ23456789abdeghkmnqrstwxyz?$!~"


def srgb_to_lab(rgb: np.ndarray) -> np.ndarray:
  """Converts an (..., 3) array of 0-255 sRGB values to CIE Lab, where distances track perceived difference."""
  c = rgb.astype(np.float64) / 255.0
  c = np.where(c > 0.04045, ((c + 0.055) / 1.055) ** 2.4, c / 12.92)
  m = np.array([[0.4124564, 0.3575761, 0.1804375], [0.2126729, 0.7151522, 0.0721750], [0.0193339, 0.1191920, 0.9503041]])
  xyz = c @ m.T / np.array([0.95047, 1.0, 1.08883])
  f = np.where(xyz > 0.008856, np.cbrt(xyz), 7.787 * xyz + 16 / 116)
  return np.stack([116 * f[..., 1] - 16, 500 * (f[..., 0] - f[..., 1]), 200 * (f[..., 1] - f[..., 2])], axis=-1)


def load_threads(dedupe: bool = True) -> list[dict]:
  """Loads the DMC thread list bundled with the editor, optionally dropping threads with duplicate colours."""
  threads, seen = [], set()
  # Reversed so that plain "White" wins over the visually identical "B5200".
  for item in reversed(json.loads(DMC_PALETTE.read_text(encoding="utf-8"))):
    if not dedupe or item["color"] not in seen:
      seen.add(item["color"])
      threads.append(item)
  return threads


def nearest(lab: np.ndarray, candidates: np.ndarray) -> np.ndarray:
  """For each Lab colour, returns the index of the closest candidate Lab colour."""
  return np.argmin(((lab[:, None, :] - candidates[None, :, :]) ** 2).sum(axis=2), axis=1)


def build_grid(image: Image.Image, width: int, max_colors: int, threads: list[dict]) -> np.ndarray:
  """Returns a (height, width) grid of thread indices (or EMPTY) for the picture."""
  rgba = image.convert("RGBA")
  height = max(1, round(width * rgba.height / rgba.width))

  # Work at a few pixels per stitch so that each stitch can take the most common colour in its cell.
  # Averaging straight down to stitch size would invent in-between colours along every edge.
  sub = max(1, min(8, rgba.width // width))
  work = rgba.resize((width * sub, height * sub), Image.Resampling.BOX)
  alpha = np.asarray(work.getchannel("A"))
  quantized = work.convert("RGB").quantize(colors=max_colors, method=Image.Quantize.MEDIANCUT, kmeans=3, dither=Image.Dither.NONE)
  palette = np.asarray(quantized.getpalette()[: max_colors * 3], dtype=np.uint8).reshape(-1, 3)

  # Snap each reduced colour to its closest real thread. Several may land on the same thread, which is fine.
  to_thread = nearest(srgb_to_lab(palette), thread_lab(threads))
  cells = to_thread[np.asarray(quantized)]
  cells[alpha < 128] = EMPTY

  grid = np.empty((height, width), dtype=np.int64)
  for y in range(height):
    for x in range(width):
      block = cells[y * sub : (y + 1) * sub, x * sub : (x + 1) * sub].ravel()
      grid[y, x] = Counter(block.tolist()).most_common(1)[0][0]
  return grid


def thread_lab(threads: list[dict]) -> np.ndarray:
  """Returns the Lab colour of every thread."""
  return srgb_to_lab(np.array([[int(t["color"][i : i + 2], 16) for i in (0, 2, 4)] for t in threads]))


def remove_background(grid: np.ndarray, threads: list[dict], tolerance: float = 12.0) -> int:
  """Clears the plain colour surrounding the picture so it is left as bare fabric. Returns the cleared thread or EMPTY."""
  h, w = grid.shape
  border = np.concatenate([grid[0], grid[-1], grid[:, 0], grid[:, -1]])
  color = Counter(border.tolist()).most_common(1)[0][0]
  if color == EMPTY:
    return EMPTY

  # Backgrounds are rarely perfectly even, so every thread close to the main border colour counts as background.
  lab = thread_lab(threads)
  similar = np.sqrt(((lab - lab[color]) ** 2).sum(axis=1)) <= tolerance
  is_background = (grid != EMPTY) & similar[np.where(grid == EMPTY, 0, grid)]
  on_border = np.concatenate([is_background[0], is_background[-1], is_background[:, 0], is_background[:, -1]])
  if on_border.mean() < 0.7:
    return EMPTY

  # Flood from the edges only, so areas of the same colour inside the picture (eyes, highlights) stay stitched.
  queue = deque((y, x) for y in range(h) for x in range(w) if (y in (0, h - 1) or x in (0, w - 1)) and is_background[y, x])
  for y, x in queue:
    is_background[y, x] = False
    grid[y, x] = EMPTY
  while queue:
    y, x = queue.popleft()
    for ny, nx in ((y - 1, x), (y + 1, x), (y, x - 1), (y, x + 1)):
      if 0 <= ny < h and 0 <= nx < w and is_background[ny, nx]:
        is_background[ny, nx] = False
        grid[ny, nx] = EMPTY
        queue.append((ny, nx))
  return color


def merge_similar_threads(grid: np.ndarray, threads: list[dict], tolerance: float = 7.0) -> int:
  """Folds threads that are nearly indistinguishable from a more-used thread into that thread."""
  lab = thread_lab(threads)
  merged = 0
  while True:
    order = [c for c, _ in Counter(grid[grid != EMPTY].tolist()).most_common()]
    pair = next(
      ((minor, major) for i, major in enumerate(order) for minor in order[i + 1 :] if np.sqrt(((lab[minor] - lab[major]) ** 2).sum()) <= tolerance),
      None,
    )
    if pair is None:
      return merged
    grid[grid == pair[0]] = pair[1]
    merged += 1


def remove_confetti(grid: np.ndarray) -> int:
  """Replaces isolated single stitches (no same-colour neighbour on any side) with the surrounding colour."""
  h, w = grid.shape
  changed = 0
  for _ in range(2):
    source = grid.copy()
    for y in range(h):
      for x in range(w):
        color = source[y, x]
        if color == EMPTY:
          continue
        around = [
          int(source[ny, nx])
          for ny in range(y - 1, y + 2)
          for nx in range(x - 1, x + 2)
          if (ny, nx) != (y, x) and 0 <= ny < h and 0 <= nx < w
        ]
        if color not in around:
          grid[y, x] = Counter(around).most_common(1)[0][0]
          changed += 1
  return changed


def merge_rare_threads(grid: np.ndarray, threads: list[dict], min_stitches: int) -> int:
  """Folds threads used for only a handful of stitches into the closest thread that is still in use."""
  lab = thread_lab(threads)
  merged = 0
  while True:
    counts = Counter(grid[grid != EMPTY].tolist())
    rare = [c for c, n in counts.items() if n < min_stitches]
    keep = [c for c in counts if c not in rare]
    if not rare or not keep:
      return merged
    victim = min(rare, key=lambda c: counts[c])
    others = [c for c in counts if c != victim]
    grid[grid == victim] = others[int(nearest(lab[[victim]], lab[others])[0])]
    merged += 1


def write_oxs(grid: np.ndarray, threads: list[dict], title: str, fabric_count: int, path: Path) -> list[tuple[dict, int]]:
  """Writes the grid as an Open Cross Stitch (.oxs) file. Returns the threads used with their stitch counts."""
  h, w = grid.shape
  counts = Counter(grid[grid != EMPTY].tolist())
  used = [c for c, _ in counts.most_common()]
  index_of = {c: i + 1 for i, c in enumerate(used)}  # Index 0 is the fabric.

  chart = ET.Element("chart")
  ET.SubElement(chart, "properties", {
    "oxsversion": "1.0", "software": "cross-stitch image_to_pattern", "software_version": "1.0",
    "chartwidth": str(w), "chartheight": str(h), "charttitle": title, "author": "", "company": "", "copyright": "",
    "instructions": "", "stitchesperinch": str(fabric_count), "stitchesperinch_y": str(fabric_count),
    "palettecount": str(len(used)),
  })
  palette = ET.SubElement(chart, "palette")
  ET.SubElement(palette, "palette_item", {"index": "0", "number": "cloth", "name": "White", "color": "FFFFFF", "kind": "Aida"})
  for c in used:
    t = threads[c]
    attributes = {"index": str(index_of[c]), "number": f"{t['brand']} {t['number']}", "name": t["name"], "color": t["color"], "blendscount": "0"}
    if index_of[c] <= len(SYMBOLS):
      attributes |= {"symbol": str(ord(SYMBOLS[index_of[c] - 1])), "fontname": SYMBOL_FONT}
    ET.SubElement(palette, "palette_item", attributes)

  full = ET.SubElement(chart, "fullstitches")
  for y in range(h):
    for x in range(w):
      if grid[y, x] != EMPTY:
        ET.SubElement(full, "stitch", {"x": str(x), "y": str(y), "palindex": str(index_of[int(grid[y, x])])})
  for name in ("partstitches", "backstitches", "ornaments_inc_knots_and_beads", "special_stitch_models"):
    ET.SubElement(chart, name)

  ET.indent(chart, space="  ")
  path.parent.mkdir(parents=True, exist_ok=True)
  ET.ElementTree(chart).write(path, encoding="UTF-8", xml_declaration=True)
  return [(threads[c], counts[c]) for c in used]


def write_preview(grid: np.ndarray, threads: list[dict], path: Path, scale: int = 8) -> None:
  """Writes an enlarged picture of the finished pattern, with bare fabric shown as off-white."""
  rgb = np.full((*grid.shape, 3), (244, 240, 230), dtype=np.uint8)
  for c in np.unique(grid[grid != EMPTY]):
    rgb[grid == c] = [int(threads[c]["color"][i : i + 2], 16) for i in (0, 2, 4)]
  Image.fromarray(rgb).resize((grid.shape[1] * scale, grid.shape[0] * scale), Image.Resampling.NEAREST).save(path)


def main() -> int:
  parser = argparse.ArgumentParser(description="Convert a picture into a cross-stitch pattern (.oxs).")
  parser.add_argument("image", type=Path, help="picture to convert (PNG, JPEG, WebP, ...)")
  parser.add_argument("-o", "--output", type=Path, help="output .oxs file (default: patterns/<picture name>.oxs)")
  parser.add_argument("--width", type=int, default=100, help="pattern width in stitches (default: 100)")
  parser.add_argument("--colors", type=int, default=20, help="maximum number of thread colours (default: 20)")
  parser.add_argument("--fabric-count", type=int, default=14, help="fabric stitches per inch (default: 14)")
  parser.add_argument("--min-stitches", type=int, default=10, help="merge threads used for fewer stitches than this (default: 10)")
  parser.add_argument("--keep-background", action="store_true", help="stitch the plain background instead of leaving bare fabric")
  parser.add_argument("--keep-confetti", action="store_true", help="keep isolated single stitches")
  args = parser.parse_args()

  if not args.image.is_file():
    parser.error(f"picture not found: {args.image}")
  if not 5 <= args.width <= 500 or not 2 <= args.colors <= 100:
    parser.error("--width must be 5-500 and --colors must be 2-100")

  threads = load_threads()
  with Image.open(args.image) as image:
    grid = build_grid(image, args.width, args.colors, threads)

  if not args.keep_background:
    cleared = remove_background(grid, threads)
    if cleared != EMPTY:
      print(f"Background ({threads[cleared]['name']}) left as bare fabric. Use --keep-background to stitch it.")
  if not args.keep_confetti:
    print(f"Isolated single stitches removed: {remove_confetti(grid)}")
  merged = merge_similar_threads(grid, threads) + merge_rare_threads(grid, threads, args.min_stitches)
  if merged:
    print(f"Near-identical or rarely used threads merged: {merged}")

  if not (grid != EMPTY).any():
    print("Nothing left to stitch; the picture appears to be a single plain colour.", file=sys.stderr)
    return 1

  output = args.output or OUTPUT_DIR / f"{args.image.stem}.oxs"
  used = write_oxs(grid, threads, args.image.stem, args.fabric_count, output)
  preview = output.with_suffix(".preview.png")
  write_preview(grid, threads, preview)

  h, w = grid.shape
  print(f"\nPattern:  {w} x {h} stitches, {sum(n for _, n in used)} stitches, {len(used)} threads")
  print(f"Size:     {w / args.fabric_count:.1f} x {h / args.fabric_count:.1f} in on {args.fabric_count}-count fabric (add a margin for framing)")
  print("\nThreads:")
  for thread, count in used:
    print(f"  DMC {thread['number']:<6} {thread['name']:<28} {count:>6} stitches")
  print(f"\nPattern file: {output.resolve()}")
  print(f"Preview:      {preview.resolve()}")
  return 0


if __name__ == "__main__":
  sys.exit(main())
