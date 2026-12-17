# track

A Claude Code plugin that keeps six short project tracking docs current, and lets you pick which skills, plugins and hooks stay on in the folders you track.

## What it does

- `/track init [dir]` creates `STATE.md`, `ROADMAP.md`, `ARCHITECTURE.md`, `RESEARCH.md`, `CHANGELOG.md` and `DECISIONS.md` from templates, adds a short block to `CLAUDE.md`, and writes a quiet `.claude/settings.local.json` for that folder: your skills and plugins off except what you picked. The skills that come with Claude Code stay on.
- The first `/track init` opens a picker in your browser (on 127.0.0.1, for this machine only) that lists your skills, plugins and hooks. Pick what stays on and press Save. `/track pick` opens it again later.
- `/track update` refreshes the docs from the current session.
- `/track` alone shows where the project stands and warns when `STATE.md` is older than the last session.

Your picks live in `~/.claude/track/picks.json`, outside the plugin, so updates never replace them.

## Install

```
claude plugin marketplace add Ars-Paulina/Track
claude plugin install track@track
```

Start a new session afterwards. To update later:

```
claude plugin marketplace update track
claude plugin update track@track
```

## Requirements

- Linux or macOS (Windows is not supported)
- Python 3.9 or newer
- Node.js (the plugin's two hooks are small Node scripts)
- `claude` (Claude Code) on your PATH

## Limits

Claude Code cannot turn off a single hook. Hooks that come with a plugin follow that plugin; everything else can only be turned off all at once, and that also hides the statusline.

## Tests

```
python3 scripts/test_track.py
python3 scripts/test_privacy.py
```

## Privacy gate (maintainers)

`scripts/privacy_check.py scan --commit <sha>` checks a commit and its whole history for personal data before it goes public. `scripts/install-hooks.sh` installs it as a `pre-push` hook, and `scripts/push.sh` runs it again before pushing.

The gate needs a local list of private words: `$PRIVACY_PATTERNS`, or `privacy-patterns.txt` in track's data folder (build one with `privacy_check.py build-patterns`). Ordinary words that should not count go in `privacy-stoplist.txt` next to it, one per line, added with `build-patterns --approve-stop WORD`; nothing else removes a word. That list is never committed. It also reads the owner's `picks.json` (or `$PRIVACY_PICKS`) to catch a copied keep list, and needs `gitleaks` on `PATH`. Without them the gate fails on purpose, so a fresh clone cannot push through the hook until its owner builds their own list.

## License

MIT
