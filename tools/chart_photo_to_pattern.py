#!/usr/bin/env python3
"""Read a photographed cross-stitch chart (coloured cells with symbols and a thread key) into an .oxs pattern.

Usage:
    python tools/chart_photo_to_pattern.py scans/gems.json

The JSON file describes one photographed page:

    {
      "image": "gems.jpg",                      // photo, relative to the JSON file
      "columns": 58, "rows": 30,                // chart size in stitches
      "grid_corners": [[x, y], ...],            // outer grid corners in the photo: TL, TR, BR, BL
      "key_corners": [[x, y], ...],             // centres of the corner key swatches: TL, TR, BR, BL
      "key_swatch_size": 66,                    // width of one key swatch in photo pixels
      "key": [["208", "311"], ["554", "666"]]   // DMC numbers, one list per key column, top to bottom
    }

The key needs at least two columns and two rows. If the last column is shorter, `key_corners` still marks the corners
of the full grid, as if every column were as long as the longest one.

Each cell is matched to a key entry by its symbol first and its colour second. The result is written to
`patterns/` together with a `.check.png` that shows the photo beside what was read, with doubtful cells outlined.
Requires Python 3.10+ with Pillow and NumPy.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parent))
from image_to_pattern import EMPTY, OUTPUT_DIR, load_threads, srgb_to_lab, write_oxs  # noqa: E402

CELL = 40  # Size of one chart cell in the straightened photo, in pixels.
MARGIN = 80  # Border kept around the straightened grid so that bent edges stay in view.
PATCH = 32  # Each cell is resampled to PATCH x PATCH pixels...
TRIM = 6  # ...and this many pixels are dropped on each side to stay clear of the grid lines.
PAPER = np.array([237.0, 237.0, 237.0])  # Colour that blank paper is normalised to.
SYMBOL_PEAK = 0.12  # Minimum local contrast for a cell to count as carrying a symbol.
GROUP_REACH = 1.3  # How alike two cells must be to be treated as the same thread. Lower is stricter.


def homography(src: list, dst: list) -> np.ndarray:
  """Returns the 3x3 projective transform that maps the four `src` points onto the four `dst` points."""
  rows = []
  for (x, y), (u, v) in zip(src, dst):
    rows += [[x, y, 1, 0, 0, 0, -u * x, -u * y, -u], [0, 0, 0, x, y, 1, -v * x, -v * y, -v]]
  return np.linalg.svd(np.array(rows, float))[2][-1].reshape(3, 3)


def extract(image: Image.Image, quad: list, size: tuple[int, int]) -> Image.Image:
  """Cuts the quadrilateral `quad` (TL, TR, BR, BL) out of the image and straightens it to `size`."""
  w, h = size
  matrix = homography([(0, 0), (w, 0), (w, h), (0, h)], quad)
  return image.transform(size, Image.Transform.PERSPECTIVE, tuple((matrix / matrix[2, 2]).ravel()[:8]), Image.Resampling.BICUBIC)


def track_lines(gray: np.ndarray, n_lines: int, n_bands: int, start_band: int) -> tuple[list[np.ndarray], float]:
  """Follows `n_lines` roughly vertical grid lines down the picture, band by band.

  A curled page bends the grid, so each line is tracked on its own wherever it is visible against blank paper
  and described by a cubic x(y). Returns the cubics and the fraction of line segments that were actually seen.
  """

  def profile(band: int) -> np.ndarray:
    y = MARGIN + (band + 0.5) * CELL
    return np.convolve(gray[int(y - 11) : int(y + 11)].mean(axis=0), np.ones(3) / 3, "same")

  def find(p: np.ndarray, expected: float, search: int) -> tuple[int, bool]:
    lo = max(15, int(round(expected)) - search)
    segment = p[lo : lo + 2 * search + 1]
    x = lo + int(np.argmin(segment))
    sides = np.r_[p[x - 14 : x - 5], p[x + 6 : x + 15]]
    # A grid line is a dark stroke with light paper on both sides. Lines between coloured cells are skipped.
    return x, bool(sides.size and p[x] < sides.mean() - 22 and sides.min() > 120)

  position = np.zeros((n_bands, n_lines))
  seen = np.zeros((n_bands, n_lines), bool)

  # Walk across the starting band, which must be mostly blank, to find every line once.
  p = profile(start_band)
  xs, step = [find(p, MARGIN, 30)[0]], float(CELL)
  for _ in range(1, n_lines):
    x, ok = find(p, xs[-1] + step, 10)
    if ok:
      step = 0.7 * step + 0.3 * (x - xs[-1])
    xs.append(x if ok else xs[-1] + step)
  position[start_band], seen[start_band] = xs, True

  for band in [*range(start_band + 1, n_bands), *range(start_band - 1, -1, -1)]:
    previous = band - 1 if band > start_band else band + 1
    p = profile(band)
    for k in range(n_lines):
      x, ok = find(p, position[previous, k], 9)
      position[band, k], seen[band, k] = (x if ok else position[previous, k]), ok
    # Lines hidden by coloured cells move the same way their visible neighbours did.
    if seen[band].sum() >= 5:
      k = np.arange(n_lines)
      shift = np.polyfit(k[seen[band]], (position[band] - position[previous])[seen[band]], 2)
      position[band, ~seen[band]] = position[previous, ~seen[band]] + np.polyval(shift, k[~seen[band]])

  ys = MARGIN + (np.arange(n_bands) + 0.5) * CELL
  fits = []
  for k in range(n_lines):
    use = seen[:, k] if seen[:, k].sum() >= 6 else np.ones(n_bands, bool)
    fits.append(np.polyfit(ys[use], position[use, k], 3))
  return fits, float(seen.mean())


def read_cells(photo: Image.Image, config: dict) -> tuple[np.ndarray, Image.Image, float]:
  """Returns every chart cell as a (rows, cols, PATCH, PATCH, 3) array, plus the straightened chart for review."""
  cols, rows = config["columns"], config["rows"]
  size = (cols * CELL + 2 * MARGIN, rows * CELL + 2 * MARGIN)
  m = MARGIN
  outer = [(m, m), (size[0] - m, m), (size[0] - m, size[1] - m), (m, size[1] - m)]
  to_photo = homography(outer, config["grid_corners"])
  flat = photo.transform(size, Image.Transform.PERSPECTIVE, tuple((to_photo / to_photo[2, 2]).ravel()[:8]), Image.Resampling.BICUBIC)
  gray = np.asarray(flat.convert("L")).astype(float)

  vertical, seen_v = track_lines(gray, cols + 1, rows, config.get("blank_row", 0))
  horizontal, seen_h = track_lines(gray.T, rows + 1, cols, config.get("blank_column", 0))

  def crossing(c: int, r: int) -> tuple[float, float]:
    x, y = MARGIN + c * CELL, MARGIN + r * CELL
    for _ in range(3):
      x = np.polyval(vertical[c], y)
      y = np.polyval(horizontal[r], x)
    return float(x), float(y)

  points = [[crossing(c, r) for c in range(cols + 1)] for r in range(rows + 1)]
  cells = np.zeros((rows, cols, PATCH, PATCH, 3))
  for r in range(rows):
    for c in range(cols):
      quad = [points[r][c], points[r][c + 1], points[r + 1][c + 1], points[r + 1][c]]
      cells[r, c] = np.asarray(extract(flat, quad, (PATCH, PATCH)))

  # The review picture is rebuilt from the cells, so it shows exactly what the reader saw.
  review = Image.fromarray(cells.transpose(0, 2, 1, 3, 4).reshape(rows * PATCH, cols * PATCH, 3).astype(np.uint8))
  return cells, review, min(seen_v, seen_h)


def read_key(photo: Image.Image, config: dict, scale: float = 1.0) -> tuple[list[str], np.ndarray, np.ndarray]:
  """Returns the key's thread numbers with each swatch's picture and the paper colour beside it.

  `scale` is the part of each swatch to cut out. Keys usually print the symbol at chart size inside a larger box,
  so a cut-out smaller than the swatch is what lines up with a chart cell.
  """
  key = config["key"]
  # The key is treated as a full grid of swatches: as many rows as its longest column. A shorter column simply
  # leaves its last positions unused, so `key_corners` always refers to the corners of that full grid.
  across_count, down_count = len(key), max(len(column) for column in key)
  if across_count < 2 or down_count < 2:
    raise SystemExit("The key needs at least two columns and two rows so that its four corners can locate it.")
  lattice = homography([(0, 0), (across_count - 1, 0), (across_count - 1, down_count - 1), (0, down_count - 1)], config["key_corners"])
  half = config["key_swatch_size"] / 2

  def at(i: float, j: float) -> np.ndarray:
    v = lattice @ np.array([i, j, 1.0])
    return v[:2] / v[2]

  def cut(centre: np.ndarray, across: np.ndarray, down: np.ndarray, part: float) -> np.ndarray:
    quad = [tuple(centre + part * (sx * across + sy * down)) for sx, sy in ((-1, -1), (1, -1), (1, 1), (-1, 1))]
    return np.asarray(extract(photo, quad, (PATCH, PATCH))).astype(float)

  numbers, swatches, whites = [], [], []
  for i, column in enumerate(key):
    for j, number in enumerate(column):
      centre = at(i, j)
      # The key is seen at an angle too, so each swatch is cut out along the key's own row and column directions.
      across, down = at(i + 0.01, j) - centre, at(i, j + 0.01) - centre
      across, down = half * across / np.linalg.norm(across), half * down / np.linalg.norm(down)
      x, y = centre
      beside = np.asarray(photo.crop((int(x - half - 28), int(y - half), int(x - half - 10), int(y + half)))).reshape(-1, 3)
      white = np.percentile(beside, 70, axis=0)

      # Centre the cut-out on the symbol itself, since the marked swatch centres are only approximate.
      whole = cut(centre, across, down, 0.8)
      _, symbol, peak = describe(whole[None], white[None])
      if peak[0] >= SYMBOL_PEAK:
        weight = np.abs(symbol[0]) * (np.abs(symbol[0]) > 0.5 * np.abs(symbol[0]).max())
        ys, xs = np.mgrid[0 : weight.shape[0], 0 : weight.shape[1]]
        middle = (weight.shape[0] - 1) / 2
        offset = np.array([(weight * xs).sum(), (weight * ys).sum()]) / weight.sum() - middle
        centre = centre + 0.8 * (offset[0] * across + offset[1] * down) / (PATCH / 2)

      swatches.append(cut(centre, across, down, scale))
      whites.append(white)
      numbers.append(str(number))
  return numbers, np.array(swatches), np.array(whites)


def describe(patches: np.ndarray, white: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
  """Splits (n, PATCH, PATCH, 3) patches into a background colour (Lab), a symbol map and a symbol strength.

  `white` is the paper colour at each patch, used to cancel uneven lighting across the page.
  """
  inner = patches[:, TRIM:-TRIM, TRIM:-TRIM]
  luminance = inner.mean(axis=3)
  median = np.median(luminance, axis=(1, 2), keepdims=True)
  background = np.zeros((len(inner), 3))
  for i in range(len(inner)):
    near = np.abs(luminance[i] - median[i]) <= max(12.0, 0.08 * float(median[i].item()))
    background[i] = np.median(inner[i][near], axis=0)
  lab = srgb_to_lab(np.clip(background / white * PAPER, 0, 255))
  symbol = (luminance - median) / white.mean(axis=1)[:, None, None]
  # Symbol strength: the strongest 3x3 patch of contrast, so that a single small dot still registers.
  a = np.abs(symbol)
  smooth = sum(a[:, dy : a.shape[1] - 2 + dy, dx : a.shape[2] - 2 + dx] for dy in range(3) for dx in range(3)) / 9
  return lab, symbol, smooth[:, 1:-1, 1:-1].max(axis=(1, 2))


def paper_white(cells: np.ndarray) -> np.ndarray:
  """Estimates the paper colour under every cell by fitting a smooth surface through the blank cells."""
  rows, cols = cells.shape[:2]
  colour = np.median(cells[:, :, TRIM:-TRIM, TRIM:-TRIM].reshape(rows, cols, -1, 3), axis=2)
  blank = np.abs(colour / np.median(colour.reshape(-1, 3), axis=0) - 1).max(axis=2) < 0.12
  r, c = np.mgrid[0:rows, 0:cols].astype(float)
  terms = np.stack([np.ones_like(r), r, c, r * c, r * r, c * c], axis=-1)
  white = np.zeros((rows, cols, 3))
  for channel in range(3):
    coefficients = np.linalg.lstsq(terms[blank], colour[..., channel][blank], rcond=None)[0]
    white[..., channel] = terms @ coefficients
  return white.reshape(-1, 3)


def symbol_distance(maps: np.ndarray, template: np.ndarray, reach: int = 2) -> np.ndarray:
  """Compares symbol maps with a template, allowing for a small shift. 0 is identical, about 0.5 is unrelated."""
  t = template[3:-3, 3:-3]
  best = np.full(len(maps), np.inf)
  for dy in range(-reach, reach + 1):
    for dx in range(-reach, reach + 1):
      shifted = maps[:, 3 + dy : maps.shape[1] - 3 + dy, 3 + dx : maps.shape[2] - 3 + dx]
      best = np.minimum(best, np.abs(shifted - t).mean(axis=(1, 2)))
  return best / (np.abs(maps[:, 3:-3, 3:-3]).mean(axis=(1, 2)) + np.abs(t).mean() + 0.03)


def match_cost(lab: np.ndarray, maps: np.ndarray, to_lab: np.ndarray, to_map: np.ndarray, reach: int = 2) -> np.ndarray:
  """Symbol-first similarity: the symbol decides, colour separates look-alike symbols."""
  return symbol_distance(maps, to_map, reach) / 0.2 + np.linalg.norm(lab - to_lab, axis=1) / 30


def assign(cost: np.ndarray) -> list[int]:
  """Hungarian algorithm. For a (rows <= cols) cost matrix, gives each row its own column at least total cost."""
  n, m = cost.shape
  u, v = np.zeros(n + 1), np.zeros(m + 1)
  owner, way = np.zeros(m + 1, int), np.zeros(m + 1, int)
  for i in range(1, n + 1):
    owner[0], j0 = i, 0
    least, used = np.full(m + 1, np.inf), np.zeros(m + 1, bool)
    while True:
      used[j0] = True
      i0, delta, j1 = owner[j0], np.inf, 0
      for j in range(1, m + 1):
        if not used[j]:
          current = cost[i0 - 1, j - 1] - u[i0] - v[j]
          if current < least[j]:
            least[j], way[j] = current, j0
          if least[j] < delta:
            delta, j1 = least[j], j
      for j in range(m + 1):
        if used[j]:
          u[owner[j]] += delta
          v[j] -= delta
        else:
          least[j] -= delta
      j0 = j1
      if owner[j0] == 0:
        break
    while j0:
      owner[j0] = owner[way[j0]]
      j0 = way[j0]
  result = [0] * n
  for j in range(1, m + 1):
    if owner[j]:
      result[owner[j] - 1] = j - 1
  return result


def group_symbol_cells(lab: np.ndarray, maps: np.ndarray, peak: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
  """Groups cells that look alike (same symbol on the same colour). Returns each cell's group, the cell-to-group
  distances, and each group's typical colour and symbol map."""
  group = np.full(len(lab), -1)
  leaders: list[int] = []
  for i in np.argsort(-peak):
    if leaders:
      d = [match_cost(lab[[i]], maps[[i]], lab[j], maps[j])[0] for j in leaders]
      if min(d) < GROUP_REACH:
        group[i] = int(np.argmin(d))
        continue
    leaders.append(i)
    group[i] = len(leaders) - 1
  for _ in range(4):
    keep = [g for g in range(group.max() + 1) if (group == g).any()]
    centre_lab = np.array([np.median(lab[group == g], axis=0) for g in keep])
    centre_map = np.array([np.median(maps[group == g], axis=0) for g in keep])
    distance = np.stack([match_cost(lab, maps, centre_lab[g], centre_map[g]) for g in range(len(keep))], axis=1)
    group = distance.argmin(axis=1)
  return group, distance, centre_lab, centre_map


def match_groups(centre_lab, centre_map, sizes, key_lab, key_map) -> tuple[np.ndarray, np.ndarray]:
  """Gives every group of cells a key entry. Returns the key position per group and the cost of that match."""
  cost = np.stack([match_cost(centre_lab, centre_map, key_lab[k], key_map[k], reach=3) for k in range(len(key_lab))], axis=1)
  cost[sizes == 0] = 1e6
  choice = cost.argmin(axis=1)
  if len(key_lab) <= len(centre_lab):
    # Every key entry first claims one distinct group as its anchor, so that two similar entries cannot both
    # lose to the same group. Small groups count for less, so anchors tend to be well-populated groups.
    anchors = assign((cost / np.sqrt(np.minimum(sizes, 8) / 8 + 1e-9)[:, None]).T)
    # The printed key never looks exactly like the chart (different size, light and glyph weight), but cells look
    # like each other. So every other group takes the thread of the anchor group it resembles most.
    between = np.stack([match_cost(centre_lab, centre_map, centre_lab[g], centre_map[g]) for g in anchors], axis=1)
    choice = between.argmin(axis=1)
    for key_position, g in enumerate(anchors):
      choice[g] = key_position
  return choice, cost[np.arange(len(choice)), choice]


def refine(lab: np.ndarray, maps: np.ndarray, label: np.ndarray, n_labels: int) -> tuple[np.ndarray, np.ndarray]:
  """Re-reads every cell against the typical cell of each thread. Returns the labels and a doubt flag per cell."""
  for _ in range(3):
    distance = np.full((len(lab), n_labels), np.inf)
    for k in range(n_labels):
      if (label == k).sum() >= 2:
        distance[:, k] = match_cost(lab, maps, np.median(lab[label == k], axis=0), np.median(maps[label == k], axis=0))
    settled = np.isfinite(distance).any(axis=1)
    label = np.where(settled, distance.argmin(axis=1), label)
  ordered = np.sort(distance, axis=1)
  if n_labels < 2:
    return label, ordered[:, 0] > 1.6
  return label, (ordered[:, 1] - ordered[:, 0] < 0.3) | (ordered[:, 0] > 1.6)


def classify_plain(cell_lab: np.ndarray, key_lab: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
  """Cells without a symbol are blank paper or one of the key's symbol-free threads, told apart by colour alone.
  Returns 0 for blank or 1 + the position in `key_lab`, and whether each reading is doubtful."""
  centres = np.vstack([srgb_to_lab(PAPER)[None], key_lab])
  for _ in range(6):
    # Shadows change lightness far more than hue, so lightness counts for much less than the colour cast.
    distance = np.linalg.norm((cell_lab[:, None] - centres[None]) * np.array([0.3, 1.0, 1.0]), axis=2)
    nearest = distance.argmin(axis=1)
    for k in range(1, len(centres)):
      if (nearest == k).sum() >= 3:
        centres[k] = np.median(cell_lab[nearest == k], axis=0)
  if len(centres) == 1:
    return nearest, np.zeros(len(cell_lab), bool)
  ordered = np.sort(distance, axis=1)
  return nearest, (ordered[:, 1] - ordered[:, 0]) < 1.5


def write_check(review: Image.Image, result: np.ndarray, doubtful: np.ndarray, swatches: np.ndarray, path: Path) -> None:
  """Writes the photo of the chart above the reading of it, with doubtful cells outlined in magenta."""
  rows, cols = result.shape
  reading = Image.new("RGB", review.size, tuple(int(v) for v in PAPER))
  draw = ImageDraw.Draw(reading)
  tiles = [Image.fromarray(s.astype(np.uint8)).resize((PATCH - 2, PATCH - 2)) for s in swatches]
  for r in range(rows):
    for c in range(cols):
      if result[r, c] != EMPTY:
        reading.paste(tiles[result[r, c]], (c * PATCH + 1, r * PATCH + 1))
      if doubtful[r, c]:
        draw.rectangle((c * PATCH, r * PATCH, (c + 1) * PATCH - 1, (r + 1) * PATCH - 1), outline=(255, 0, 255), width=2)
  sheet = Image.new("RGB", (review.width, review.height * 2 + 8), (0, 0, 0))
  sheet.paste(review, (0, 0))
  sheet.paste(reading, (0, review.height + 8))
  sheet.save(path)


def main() -> int:
  parser = argparse.ArgumentParser(description="Read a photographed cross-stitch chart into an .oxs pattern.")
  parser.add_argument("config", type=Path, help="JSON file describing the photographed page")
  parser.add_argument("-o", "--output", type=Path, help="output .oxs file (default: patterns/<config name>.oxs)")
  parser.add_argument("--fabric-count", type=int, default=14, help="fabric stitches per inch (default: 14)")
  args = parser.parse_args()

  config = json.loads(args.config.read_text(encoding="utf-8"))
  photo = Image.open(args.config.parent / config["image"]).convert("RGB")
  rows, cols = config["rows"], config["columns"]

  threads = load_threads(dedupe=False)
  by_number = {t["number"].lstrip("0").upper(): i for i, t in enumerate(threads)}
  aliases = {"5200": "B5200", "BLANC": "WHITE"}

  def thread_index(number: str) -> int:
    name = number.strip().lstrip("0").upper()
    name = aliases.get(name, name)
    if name not in by_number:
      raise SystemExit(f"Key entry {number!r} is not a DMC thread number known to the editor.")
    return by_number[name]

  cells, review, seen = read_cells(photo, config)
  cell_lab, cell_map, cell_peak = describe(cells.reshape(-1, PATCH, PATCH, 3), paper_white(cells))
  marked = np.where(cell_peak >= SYMBOL_PEAK)[0]
  plain = np.where(cell_peak < SYMBOL_PEAK)[0]
  result = np.full(rows * cols, EMPTY)
  doubtful = np.zeros(rows * cols, bool)
  notes: list[str] = []

  # Try several cut-out sizes for the key swatches and keep the one whose symbols line up best with the chart.
  best = None
  if len(marked):
    group, distance, centre_lab, centre_map = group_symbol_cells(cell_lab[marked], cell_map[marked], cell_peak[marked])
    sizes = np.bincount(group, minlength=len(centre_lab))
    for scale in (0.5, 0.55, 0.6, 0.65, 0.7, 0.75, 0.8, 0.9, 1.0):
      numbers, swatches, key_white = read_key(photo, config, scale)
      key_lab, key_map, key_peak = describe(swatches, key_white)
      symbol_keys = np.where(key_peak >= SYMBOL_PEAK)[0]
      if not len(symbol_keys):
        continue
      choice, cost = match_groups(centre_lab, centre_map, sizes, key_lab[symbol_keys], key_map[symbol_keys])
      total = float((cost * sizes).sum() / sizes.sum())
      if best is None or total < best[0]:
        best = (total, scale, numbers, swatches, key_lab, symbol_keys, choice, cost)

  if best is None:
    # Either the chart or the key has no symbols at all, so every cell is read by colour alone.
    total, scale = 0.0, 1.0
    numbers, swatches, key_white = read_key(photo, config, scale)
    key_lab, _, key_peak = describe(swatches, key_white)
    symbol_keys = np.where(key_peak >= SYMBOL_PEAK)[0] if not len(marked) else np.array([], dtype=int)
    marked, plain = np.array([], dtype=int), np.arange(rows * cols)
  else:
    total, scale, numbers, swatches, key_lab, symbol_keys, choice, cost = best
    label, unsure = refine(cell_lab[marked], cell_map[marked], choice[group], len(symbol_keys))
    result[marked] = symbol_keys[label]
    doubtful[marked] = unsure
    weak = np.bincount(choice, weights=cost * sizes, minlength=len(symbol_keys)) / np.maximum(np.bincount(choice, weights=sizes, minlength=len(symbol_keys)), 1)
    for k in np.where(weak > 2.4)[0]:
      notes.append(f"DMC {numbers[symbol_keys[k]]}: the chart symbol and the key symbol differ noticeably; confirm this thread in the check picture.")
  key_threads = [thread_index(n) for n in numbers]
  plain_keys = np.array([k for k in range(len(numbers)) if k not in set(symbol_keys.tolist())], dtype=int)

  nearest, unsure = classify_plain(cell_lab[plain], key_lab[plain_keys])
  result[plain] = np.where(nearest == 0, EMPTY, plain_keys[np.maximum(nearest - 1, 0)] if len(plain_keys) else EMPTY)
  doubtful[plain] = unsure

  # A symbol can be too faint to register (a pale dot on a bright colour). Such a cell then matches no symbol-free
  # thread well, so it is given to the symbol thread whose cells have its colour, and outlined for checking.
  home = np.vstack([srgb_to_lab(PAPER)[None]] + [np.median(cell_lab[plain][nearest == k + 1], axis=0)[None] if (nearest == k + 1).any() else np.full((1, 3), 1e3) for k in range(len(plain_keys))])
  misfit = np.linalg.norm(cell_lab[plain] - home[nearest], axis=1)
  used_keys = [k for k in symbol_keys if (result[marked] == k).sum() >= 2]
  if used_keys:
    colour = np.array([np.median(cell_lab[marked][result[marked] == k], axis=0) for k in used_keys])
    to_symbol = np.linalg.norm(cell_lab[plain][:, None] - colour[None], axis=2)
    move = (misfit > 10) & (to_symbol.min(axis=1) < 0.5 * misfit)
    result[plain[move]] = np.array(used_keys)[to_symbol.argmin(axis=1)[move]]
    doubtful[plain[move]] = True
  result, doubtful = result.reshape(rows, cols), doubtful.reshape(rows, cols)

  # A doubtful symbol-free stitch surrounded mostly by blank paper is almost always a faint shadow, not a stitch.
  stitched = np.pad(result != EMPTY, 1)
  neighbours = sum(stitched[1 + dy : 1 + dy + rows, 1 + dx : 1 + dx + cols] for dy in (-1, 0, 1) for dx in (-1, 0, 1) if (dy, dx) != (0, 0))
  is_plain = np.isin(result, plain_keys) if len(plain_keys) else np.zeros_like(doubtful)
  result[is_plain & doubtful & (neighbours <= 3)] = EMPTY

  grid = np.where(result == EMPTY, EMPTY, np.array(key_threads)[np.maximum(result, 0)])
  output = args.output or OUTPUT_DIR / f"{args.config.stem}.oxs"
  used = write_oxs(grid, threads, config.get("title", args.config.stem), args.fabric_count, output)
  check = output.with_suffix(".check.png")
  write_check(review, result, doubtful, swatches, check)

  counts = np.bincount(result[result != EMPTY], minlength=len(numbers))
  print(f"Chart:    {cols} x {rows} stitches, {int((result != EMPTY).sum())} stitched cells, {len(used)} of {len(numbers)} key threads used")
  print(f"Grid:     {seen:.0%} of grid line segments were visible and tracked")
  print(f"Key:      symbols line up at {scale:.0%} of the swatch size (match quality {total:.2f}; below 1.5 is good)")
  print(f"Doubtful: {int(doubtful.sum())} cells outlined in the check picture")
  unused = [numbers[k] for k in range(len(numbers)) if counts[k] == 0]
  if unused:
    print(f"WARNING:  key threads never found in the chart: {', '.join(unused)}")
  for note in notes:
    print(f"WARNING:  {note}")
  print("\nThreads:")
  for k in np.argsort(-counts):
    if counts[k]:
      print(f"  DMC {numbers[k]:<6} {threads[key_threads[k]]['name']:<28} {counts[k]:>5} stitches")
  print(f"\nPattern file:  {output.resolve()}")
  print(f"Check picture: {check.resolve()}")
  return 0


if __name__ == "__main__":
  sys.exit(main())
