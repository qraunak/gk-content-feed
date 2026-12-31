# GK Content Feed

Public GitHub Pages feed serving validated, gzipped daily Current Affairs delta packs (`manifest.json` + `packs/YYYY-MM-DD.json.gz`) for offline-first Android learning.

## Publish a New Day
1. Copy `content-feed/inbox/TEMPLATE.md` to `content-feed/inbox/YYYY-MM-DD.md`.
2. Add verified MCQs (and optional articles).
3. Commit and push to `main`. GitHub Actions validates, compresses, updates `manifest.json` with SHA-256 checksums, and deploys to GitHub Pages automatically.

## Live Feed URL
- `https://qraunak.github.io/gk-content-feed/manifest.json`
