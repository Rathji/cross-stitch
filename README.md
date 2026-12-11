# cross-stitch

A cross-stitch pattern editor that runs in the browser, built for hosting on GitHub Pages.

This repository is a modified fork of [Embroiderly](https://github.com/embroidery-space/embroiderly) by the Embroiderly
authors, imported from upstream release 0.8.0 (commit `12aff970bbd3744faceb68ee11d02252d51de808`) on 2026-12-10.

## Changes from upstream

- Removed the bundled demo patterns and the "Open demo pattern" menu, because the patterns are "All rights reserved" by
  their original authors and carry no licence to redistribute.
- Removed other copies of those patterns: the `piggies` test fixtures (and the PDF export test that used them) and the
  documentation site content.
- Added `EMBROIDERLY_BASE` and `EMBROIDERLY_STATIC_HOST` build options so the app can be served from a sub-path on a
  static host.
- Replaced upstream's Cloudflare, release, and CI workflows with a single GitHub Pages workflow. No telemetry keys are
  configured, so the Sentry and PostHog clients are disabled.

## Pattern tools

Two standalone scripts in `tools/` create `.oxs` patterns that the editor opens with File > Open. They are not part of
upstream and need Python 3.10+ with Pillow and NumPy (`pip install pillow numpy`). Output goes to `patterns/`.

- `python tools/image_to_pattern.py picture.png [--width 100] [--colors 20]` converts any picture into a pattern using
  the bundled DMC palette. A plain background is left unstitched, isolated single stitches are removed, and
  near-identical or rarely used threads are merged.
- `python tools/chart_photo_to_pattern.py scans/page.json` reads a photographed chart (coloured cells with symbols and
  a thread key). The JSON file gives the grid corners, the chart size, and the key's position and thread numbers; its
  format is described at the top of the script. Next to the pattern it writes a `.check.png` showing the photo above the
  reading, with doubtful cells outlined.

`scans/` and `patterns/` are ignored by git. Charts from books are copyrighted: keep the photos and the patterns read
from them out of the repository.

### Next steps

- Open a generated `.oxs` in the deployed editor and confirm the stitches, thread list and symbols display and export
  to PDF correctly. So far the files have only been validated by the Rust parser and by structural checks.
- `chart_photo_to_pattern.py` has been run on one photographed page only; its thresholds were tuned on that page. Try
  more pages, especially ones with glare or a stronger page curl.
- Each page's JSON file is written by hand from the photo. Detecting the grid and key corners automatically, and
  reading the key's thread numbers, would remove that step.
- The reader assumes the first row and column of the chart are mostly blank (`blank_row` / `blank_column` override it).

## Building

Requires Node.js, pnpm, Rust with the `wasm32-unknown-unknown` target, and `wasm-pack`. See
[DEVELOPMENT.md](./DEVELOPMENT.md) for upstream's full guide.

```sh
pnpm install
pnpm app:build   # output in app/dist/
```

Pushing to `main` runs [.github/workflows/pages.yml](./.github/workflows/pages.yml), which builds the app and deploys
it to GitHub Pages.

## License

- **Source code**: `GPL-3.0-or-later`, the same as upstream (see [LICENSE](./LICENSE)). Modifications in this fork are
  released under the same licence.
- **Libertinus Serif** font (bundled in `packages/pdf-export/src-wasm/assets/fonts/`): © The Libertinus Serif Project
  Authors. Licensed under the
  [SIL Open Font License 1.1](./packages/pdf-export/src-wasm/assets/fonts/OFL.txt).
