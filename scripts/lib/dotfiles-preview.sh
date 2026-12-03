#!/usr/bin/env bash
# Preview helper for `dotfiles review` unified fzf TUI right pane.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
exec python3 "$SCRIPT_DIR/dotfiles-core.py" _tui-preview "$1" "$2"
