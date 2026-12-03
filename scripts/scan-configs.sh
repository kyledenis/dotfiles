#!/usr/bin/env bash

################################################################################
# scan-configs.sh - Content-aware detection of new config candidates (read-only)
#
# Inspects ~ and ~/.config for unmanaged configs, classifies contents with
# secret-scan.py, auto-suppresses noise/empty/secret-only directories, and
# writes structured state to ~/.local/state/dotfiles/candidates.json.
# Never moves, copies, or symlinks anything.
#
# Usage:
#   ./scan-configs.sh            # Scan and print actionable candidates
#   ./scan-configs.sh --all      # Also show suppressed and snoozed items
#   ./scan-configs.sh --json     # Output structured JSON
#   ./scan-configs.sh --quiet    # Update state silently (for background use)
################################################################################

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
export DOTFILES_DIR="${DOTFILES_DIR:-$(dirname "$SCRIPT_DIR")}"

for arg in "$@"; do
    case "$arg" in
        -h|--help)
            cat << 'EOF'
Usage: dotfiles scan [options]

Scan ~ and ~/.config for unmanaged config files (read-only). Pure noise,
empty files, and secret-only directories are auto-suppressed.

Options:
  -q, --quiet    Update state silently
      --all      Also list auto-suppressed and snoozed items
      --json     Print machine-readable JSON
  -h, --help     Show this help

Examples:
  dotfiles scan
  dotfiles scan --all
  dotfiles scan --json | jq '.candidates[].rel_path'
EOF
            exit 0
            ;;
    esac
done

exec python3 "$SCRIPT_DIR/lib/dotfiles-scan.py" "$@"
