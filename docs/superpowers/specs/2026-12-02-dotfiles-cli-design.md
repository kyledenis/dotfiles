# `dotfiles` — safe, review-first config management

## Overview

`dotfiles` manages symlinks in `stow/` and tracks changes in a **public** Git repository. The previous workflow combined three hazards:

1. **Blind auto-discovery.** `scripts/patterns/adopt.txt` treated `.config/*` as a blanket match and `scan-configs.sh` never looked inside directories. Runtime caches, logs, telemetry, 0-byte files, `.DS_Store`, and live OAuth tokens (`cloudflare`, `engram/.env`) were all proposed as candidates.
2. **Default-Yes, directory-folded adoption.** `dotfiles review` prompted `[Y/n/i(gnore)]` without listing files, immediately ran `mv` + `ln -s` on the whole directory, and had no `unadopt`. Folding `~/.config/<app>` into `stow/` meant every future log, cache, backup, or token written by the app landed inside the public repo.
3. **One-shot, all-or-nothing review.** Pressing `d` dumped gitignored and binary files raw to stdout and exited (`Run 'dotfiles review' again to commit.`). Untracked files inside existing packages were silently dropped, nested untracked directories were misparsed as new packages, and neither `dotfiles review` nor `scripts/pre-commit` caught JSON OAuth tokens or unquoted `.env` API keys.

**Design principles:**

- **Inspect before moving.** Show exact files and warnings before touching `$HOME`, and default to `N`.
- **Link files, not runtime folders.** Adopt and deploy with `stow --no-folding` so apps write runtime state to `$HOME`, never into `stow/`.
- **Reversible by default.** Every `adopt` has an `unadopt`; snoozing is distinct from permanent ignore.
- **One shared secret gate.** Detection, adoption, review, and `pre-commit` run the same scanner.
- **Review-first loop.** Stay in the review until you commit or quit; support both an `fzf` + `bat` split-pane UI and a clean `--plain` / non-interactive CLI.
- **Bare noun = read-only dashboard.** Mirror `skills`: bare `dotfiles` shows repo, candidate, and package state without mutating anything.

## Architecture

| File | Role |
|------|------|
| `scripts/lib/secret-scan.py` | Shared secret + hygiene classifier (stdlib Python 3) |
| `scripts/lib/dotfiles-scan.py` | Content-aware config scanner + snooze/ignore state |
| `scripts/lib/dotfiles-core.py` | Git status collector, commit message generator, adopt/unadopt engine, dashboard & nudge |
| `scripts/lib/dotfiles-preview.sh` | Preview helper invoked by `fzf` (uses `bat` / `git diff`, skips binaries and gitignored files) |
| `scripts/dotfiles.sh` | Main CLI entry point (replaces the 650-line inline zsh functions) |
| `scripts/scan-configs.sh` | Thin CLI wrapper over `dotfiles-scan.py` |
| `scripts/pre-commit` | Calls `secret-scan.py staged` alongside shell syntax and hygiene checks |
| `scripts/rogue.sh` | Compact 1-screen index by default, `<category>` detail, `--all`, and `-f` fuzzy command finder |

## Content Classification & Secret Gate

Every file inside a candidate directory or git diff is classified into one of:

- `secret` — matches `scripts/patterns/sensitive.txt` OR contains private keys, known token prefixes (`cfoat_`, `cfort_`, `apikey_`, `sk-`, `ghp_`, `github_pat_`, `AKIA`, `xox*`, `npm_`, `pypi-`, `AIza`, JWTs), or JSON/YAML/TOML/env credential assignments (`oauth_token`, `refresh_token`, `access_token`, `api_key`, `client_secret`, `password`, `_authToken`). Placeholders (`op://...`, `$VAR`, `${VAR}`, `<...>`, `changeme`, `example`) are ignored.
- `noise` — sockets/FIFOs, `.DS_Store`, `.log`, `.lock`, `.tmp`, `.bak`, `.backup`, `.orig`, `.swp`, telemetry/cache/metrics/device-id/stamp/update-check files, or files inside noise dirs (`logs`, `cache`, `felixcache`, `compiled-bundles`, `telemetry`, `outbox`, `node_modules`, `__pycache__`, `buildx`, `contexts`).
- `binary` — null byte in first 8KB or binary extension (`.class`, `.gz`, `.zip`, `.db`, `.sqlite`, `.pyc`, images, fonts, archives).
- `empty` — 0-byte files.
- `large` — text files > 512KB (flagged for review, not auto-adopted).
- `config` — non-empty, non-secret, non-noise text files.

A candidate directory with **zero `config` files** is auto-suppressed by `scan-configs.sh` (still inspectable via `dotfiles scan --all`).

## CLI Interface

### Subcommands

| Command | Description |
|---------|-------------|
| `dotfiles` / `dotfiles status` / `dotfiles st` | Read-only dashboard (repo status, scan candidates, package count) |
| `dotfiles review [--dry-run] [--plain] [--yes] [--skip-scan] [--no-push] [--pkg NAME]` | Triage new configs, then review & commit pending changes |
| `dotfiles scan [--quiet] [--json] [--all]` | Read-only content-aware scan |
| `dotfiles adopt <path> [--package NAME] [--all-files] [--dry-run] [--yes]` | Move safe config file(s) into `stow/<pkg>` and link with `--no-folding` |
| `dotfiles unadopt <pkg> [--ignore] [--dry-run] [--yes]` | Restore files from `stow/<pkg>` back to `$HOME` and remove package |
| `dotfiles ignore <rel-path>` | Permanently add path to `scripts/patterns/ignore.txt` |
| `dotfiles snooze <rel-path> [days]` | Hide candidate for N days (default: 30) in `$STATE_DIR/snoozed.tsv` |
| `dotfiles packages` | List stow packages and deployment status |
| `dotfiles push` | Push commits to origin |
| `dotfiles update` | Pull latest and re-stow with `--no-folding` |
| `dotfiles commit <msg>` | Manual commit (runs secret check first) |
| `dotfiles audit \| add-apps \| remove-apps \| brew-update \| export \| sync` | Brewfile management |
| `dotfiles ssh-create \| ssh-list \| skills` | Delegated helpers |
| `dotfiles help` | Concise help with examples |

### Dashboard (`dotfiles`)

```text
  REPO       ~/Documents/paras/04-system/dotfiles
             4 packages modified · 3 new · 1 other · ↑0 unpushed

  CANDIDATES last scan 5m ago · 1 actionable
             .config/rex          1 config (1.7KB)

  PACKAGES   30 in stow · 28 deployed · 2 not deployed

  dotfiles review · scan · adopt · unadopt · push · help
```

### Interactive Review (`dotfiles review`)

One unified zero-flicker `fzf --multi` split-pane workspace handles **both** new config candidates and pending repo changes together:

- **Left pane:** strictly aligned rows (`new`, `~`, `+`, `·`, `✗`), package/config name, concise subject, and compact status indicators (`⚠ N`, `secret`).
- **Right pane (`border-left`):** live syntax-highlighted preview (`bat` + `git diff`) shown immediately on cursor focus—including new config file contents and single-word `secret` tags (never printing secret values).
- **Navigation & multi-select (`--no-input`, `--gutter=" "`):** `space` / `tab` toggle selection with a green `✓` and live selection count in the top border (`dotfiles review · 3 selected`); `↑`/`↓` or `j`/`k` move; `a`/`n` select all/none; `q`/`esc` quit.
- **Dynamic footer (`focus:transform-footer`):** pure-shell context-aware bar kept short so it never clips (`space select · d diff · e edit · g ai · ⏎ commit`, plus `i`/`s` for new configs, `u` for newly adopted, `x` for noise warnings).
- **Automatic on-device commit messages (Apple FM):** Pressing `⏎` automatically drafts Conventional Commits v1.0.0 messages (imperative subject ≤ 72 chars + optional 72-char wrapped body for multi-file changes) for every selected item using macOS's on-device Apple Foundation Model (`/usr/bin/fm --model system --schema scripts/lib/commit-schema.json` — AFM 3 Core Advanced, free, private, offline). Manually edited messages (`e`) are preserved. The commit sheet lets you commit **separately (`⏎`)**, **combine into 1 commit (`c`)**, **regenerate (`g`)**, or **edit (`e`)**. Override provider with `DOTFILES_AI_PROVIDER=auto|fm|claude|off` (default `auto`: Apple FM → diff heuristics).
- **`--plain` / non-`fzf` fallback:** clean 2-space-aligned inline card that auto-peeks small single-file configs (≤ 6 lines) under a quiet `│` gutter, clears resolved prompts cleanly, and loops without exiting after `d` (diff).
- **`--dry-run`:** prints actionable candidates, planned commits, and any secret blocks with zero prompts or writes.

### `rogue`

- Bare `rogue` renders a 1-screen category directory with key commands.
- `rogue <category>` renders the full category reference (aligned to a 26-char command column).
- `rogue --all` prints the complete reference.
- `rogue -f` / `rogue find` opens an `fzf` command finder across all entries.

## Testing

All logic runs against isolated temporary `$HOME`, `$DOTFILES_DIR`, and `$DOTFILES_STATE_DIR` fixtures via BATS (`scripts/tests/`), with a load-time fuse preventing tests from ever touching the real `$HOME` or dotfiles repo.
