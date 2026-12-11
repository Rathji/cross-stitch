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
