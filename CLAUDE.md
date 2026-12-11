# cross-stitch

Personal project repository (GitHub: `Rathji/cross-stitch`). A modified fork of
[Embroiderly](https://github.com/embroidery-space/embroiderly) (GPL-3.0-or-later), hosted on GitHub Pages.
See `AGENTS.md`, `ARCHITECTURE.md`, and `DEVELOPMENT.md` for upstream's own guidance.

## Conventions

- Default branch is `main`; pushing to it builds and deploys via `.github/workflows/pages.yml`.
- Commits use the personal identity configured for everything under `rathji-repos`; do not use the work account.
- The repository was imported as a snapshot. Never push upstream's git history: it contains demo patterns that are
  "All rights reserved" and must not be redistributed. The `upstream` remote is for reference and diffing only.
- Do not add third-party patterns without a licence that permits redistribution.
- Keep telemetry (Sentry, PostHog) disabled: do not set `VITE_EMBROIDERLY_*` keys.

## Commands

- `pnpm install`, then `pnpm app:build` (needs Rust, the `wasm32-unknown-unknown` target, and `wasm-pack`).
- Pages build options: `EMBROIDERLY_STATIC_HOST=true`, `EMBROIDERLY_BASE=/cross-stitch/`, `EMBROIDERLY_PWA=false`.
