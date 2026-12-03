#!/usr/bin/env bash

################################################################################
# dotfiles - Front door for managing stow-linked dotfiles
#
# Bare `dotfiles` is read-only (dashboard). Every mutation takes an explicit
# verb, scans for secrets before moving or committing, and links files with
# `stow --no-folding` so runtime state never lands inside this repository.
#
# Usage: dotfiles [command] [options]
################################################################################

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
export DOTFILES_DIR="${DOTFILES_DIR:-$(dirname "$SCRIPT_DIR")}"
CORE="$SCRIPT_DIR/lib/dotfiles-core.py"

RED='\033[0;31m'
GREEN='\033[0;32m'
DIM='\033[2m'
NC='\033[0m'

if [ ! -t 1 ]; then
    RED='' GREEN='' DIM='' NC=''
fi

show_help() {
    cat << 'EOF'
Usage: dotfiles [command] [options]

Manage stow-linked dotfiles safely. Bare `dotfiles` is read-only.

Commands:
    (none), status, st     Read-only dashboard: repo, candidates, packages
    review [opts]          Triage new configs, inspect diffs, and commit
    scan [opts]            Content-aware scan for unmanaged configs (read-only)
    adopt <path> [opts]    Move safe config file(s) into stow (--no-folding)
    unadopt <pkg> [opts]   Restore files from stow/<pkg> back to ~
    ignore <path>          Permanently ignore a path in ignore.txt
    snooze <path> [days]   Hide a candidate for N days (default: 30)
    packages, pkg          List stow packages and deployment status
    push                   Push committed changes to origin
    update                 Pull latest and re-stow deployed packages
    commit <msg>           Manual commit (runs secret check first)
    add <path> [pkg]       Adopt a file or create one with --create

Brewfile & helpers:
    audit                  Compare installed apps vs Brewfile
    add-apps               Interactively add installed apps to Brewfile
    remove-apps            Remove stale entries from Brewfile
    brew-update            Upgrade Homebrew packages
    export                 Export current installation state
    sync                   Full Brewfile sync: audit, add, commit
    ssh-create | ssh-list  SSH key helpers
    skills                 AI skills front door
    help                   This message

Run `dotfiles <command> --help` for options and examples.

Examples:
    dotfiles
    dotfiles review
    dotfiles review --dry-run
    dotfiles adopt ~/.config/rex/init.lua
    dotfiles unadopt cloudflare --ignore
EOF
}

show_review_help() {
    cat << 'EOF'
Usage: dotfiles review [options]

Triage actionable config candidates (default: skip), then open a stateful
review loop for pending repository changes.

Options:
    --dry-run        Preview candidates, planned commits, and secret blocks
    --plain          Use inline prompt menu instead of fzf split-pane UI
    --skip-scan      Skip new-config triage; review pending repo changes only
    --pkg NAME       Review only the named package (repeatable)
    -y, --yes        Commit safe pending stow packages without prompting
    --no-push        Skip the post-commit push prompt
    -h, --help       Show this help

Interactive keys (unified TUI):
    space / tab      Toggle selection (multi-select)
    ↑ / ↓  or  j / k Move cursor
    a / n            Select all / select none
    d                Open full paged diff/file view (returns to TUI)
    e                Edit commit message in-place
    g                Preview/regenerate on-device Apple FM commit message
    i / s            Ignore or snooze (30d) a new config in-place
    u                Unadopt a newly adopted package back to ~
    x                Clean untracked noise/backup files in package
    enter            Auto-draft Conventional Commits via Apple FM & commit
    q / esc          Quit without committing

Environment:
    DOTFILES_AI_PROVIDER   auto (Apple FM on-device, default), fm, claude, off

Examples:
    dotfiles review
    dotfiles review --dry-run
    dotfiles review --plain --skip-scan
    dotfiles review --pkg ssh --yes --no-push
EOF
}

show_adopt_help() {
    cat << 'EOF'
Usage: dotfiles adopt <path> [options]

Adopt a config file or directory into stow/<pkg> using file-level symlinks
(--no-folding). Refuses secrets and leaves noise/runtime files in ~.

Options:
    -p, --package NAME   Override auto-detected stow package name
        --all-files      Include non-config files (still refuses secrets)
        --dry-run        Show what would be moved without changing files
        --force          Overwrite an existing target in stow/
    -h, --help           Show this help

Examples:
    dotfiles adopt ~/.config/rex
    dotfiles adopt ~/.config/myapp/config.toml --package myapp
    dotfiles adopt ~/.config/engram --dry-run
EOF
}

show_unadopt_help() {
    cat << 'EOF'
Usage: dotfiles unadopt <package> [options]

Restore files from stow/<package> back to ~ and remove the stow package.
Refuses git-tracked packages unless --force is given.

Options:
    --ignore      Also append the restored path to scripts/patterns/ignore.txt
    --dry-run     Preview files that would be restored
    --force       Untrack from git and overwrite conflicts in ~
    -h, --help    Show this help

Examples:
    dotfiles unadopt cloudflare --ignore
    dotfiles unadopt ghidra --dry-run
EOF
}

has_help_flag() {
    local arg
    for arg in "$@"; do
        case "$arg" in
            -h|--help) return 0 ;;
        esac
    done
    return 1
}

cmd_update() {
    if has_help_flag "$@"; then
        cat << 'EOF'
Usage: dotfiles update [--dry-run]

Pull latest commits from origin and re-stow deployed packages with --no-folding.
EOF
        exit 0
    fi

    echo "Updating dotfiles..."
    git -C "$DOTFILES_DIR" pull

    local -a deployed=()
    while IFS= read -r pkg; do
        [ -n "$pkg" ] && deployed+=("$pkg")
    done < <(python3 "$CORE" packages --json | python3 -c '
import json, sys
for p in json.load(sys.stdin):
    if p["deployed"]:
        print(p["name"])
')

    if [ "${#deployed[@]}" -eq 0 ]; then
        echo -e "${DIM}No deployed packages to re-stow.${NC}"
        return 0
    fi

    "$SCRIPT_DIR/deploy.sh" --restow "$@" "${deployed[@]}"
}

cmd_sync_apps() {
    local flag="$1"
    shift
    "$SCRIPT_DIR/sync-apps.sh" "$flag" "$@"
}

cmd_full_sync() {
    echo "Running Brewfile sync workflow..."
    "$SCRIPT_DIR/sync-apps.sh" --audit
    echo ""
    read -r -n 1 -p "Add new apps to Brewfile? [y/N] " reply
    echo ""
    if [[ "$reply" =~ ^[Yy]$ ]]; then
        "$SCRIPT_DIR/sync-apps.sh" --add
        if [[ -n "$(git -C "$DOTFILES_DIR" status --porcelain -- bootstrap/brewfile bootstrap/MANUAL_APPS.md)" ]]; then
            echo ""
            read -r -n 1 -p "Commit Brewfile changes? [y/N] " reply2
            echo ""
            if [[ "$reply2" =~ ^[Yy]$ ]]; then
                git -C "$DOTFILES_DIR" add bootstrap/brewfile bootstrap/MANUAL_APPS.md
                git -C "$DOTFILES_DIR" commit -m "chore(brewfile): sync installed applications"
                echo -e "${GREEN}✓${NC} Committed Brewfile changes"
            fi
        fi
    fi
}

COMMAND="${1:-status}"
[ $# -gt 0 ] && shift

case "$COMMAND" in
    status|st)
        if has_help_flag "$@"; then
            echo "Usage: dotfiles [status|st] [--json]"
            echo ""
            echo "Show a read-only dashboard of repository state, scan candidates, and packages."
            exit 0
        fi
        exec python3 "$CORE" status "$@"
        ;;
    nudge)
        exec python3 "$CORE" nudge "$@"
        ;;
    review)
        has_help_flag "$@" && { show_review_help; exit 0; }
        exec python3 "$CORE" review "$@"
        ;;
    scan)
        exec "$SCRIPT_DIR/scan-configs.sh" "$@"
        ;;
    adopt)
        if [ $# -eq 0 ] || has_help_flag "$@"; then
            show_adopt_help
            [ $# -eq 0 ] && exit 1 || exit 0
        fi
        exec python3 "$CORE" adopt "$@"
        ;;
    unadopt)
        if [ $# -eq 0 ] || has_help_flag "$@"; then
            show_unadopt_help
            [ $# -eq 0 ] && exit 1 || exit 0
        fi
        exec python3 "$CORE" unadopt "$@"
        ;;
    ignore)
        if [ $# -eq 0 ] || has_help_flag "$@"; then
            echo "Usage: dotfiles ignore <rel-path>"
            echo ""
            echo "Examples:"
            echo "  dotfiles ignore .config/ccusage"
            [ $# -eq 0 ] && exit 1 || exit 0
        fi
        exec python3 "$CORE" ignore "$@"
        ;;
    snooze)
        if [ $# -eq 0 ] || has_help_flag "$@"; then
            echo "Usage: dotfiles snooze <rel-path> [days]"
            echo ""
            echo "Examples:"
            echo "  dotfiles snooze .config/engram"
            echo "  dotfiles snooze .config/engram 7"
            [ $# -eq 0 ] && exit 1 || exit 0
        fi
        exec python3 "$CORE" snooze "$@"
        ;;
    add)
        if [ $# -eq 0 ] || has_help_flag "$@"; then
            show_adopt_help
            echo ""
            echo "To create a new templated dotfile: dotfiles add --create ~/.newrc"
            [ $# -eq 0 ] && exit 1 || exit 0
        fi
        for arg in "$@"; do
            if [ "$arg" = "--create" ]; then
                exec "$SCRIPT_DIR/stow-add.sh" "$@"
            fi
        done
        # Support legacy positional `dotfiles add <path> [package]`
        if [ $# -eq 2 ] && [[ "$2" != -* ]]; then
            exec python3 "$CORE" adopt "$1" --package "$2"
        fi
        exec python3 "$CORE" adopt "$@"
        ;;
    packages|pkg)
        if has_help_flag "$@"; then
            echo "Usage: dotfiles packages [--json]"
            exit 0
        fi
        exec python3 "$CORE" packages "$@"
        ;;
    push)
        if has_help_flag "$@"; then
            echo "Usage: dotfiles push"
            exit 0
        fi
        exec python3 "$CORE" push "$@"
        ;;
    update)
        cmd_update "$@"
        ;;
    commit)
        if [ $# -eq 0 ] || has_help_flag "$@"; then
            echo "Usage: dotfiles commit <message> [--yes]"
            echo ""
            echo "Examples:"
            echo "  dotfiles commit 'chore(zsh): tweak prompt'"
            [ $# -eq 0 ] && exit 1 || exit 0
        fi
        exec python3 "$CORE" commit "$@"
        ;;
    audit)        cmd_sync_apps --audit "$@" ;;
    add-apps)     cmd_sync_apps --add "$@" ;;
    remove-apps)  cmd_sync_apps --remove "$@" ;;
    brew-update)  cmd_sync_apps --update "$@" ;;
    export)       cmd_sync_apps --export "$@" ;;
    sync)         cmd_full_sync "$@" ;;
    ssh-create)   exec "$SCRIPT_DIR/ssh-create.sh" "$@" ;;
    ssh-list)
        if [ -d "$HOME/.ssh/keys" ]; then
            ssh_configs=("$HOME/.ssh/config")
            [ -f "$HOME/.ssh/config.local" ] && ssh_configs+=("$HOME/.ssh/config.local")
            for pub in "$HOME/.ssh/keys"/*.pub; do
                [ -f "$pub" ] || continue
                name=$(basename "$pub" .pub)
                hostname=$(awk "/^Host ${name}\$/{found=1} found && /HostName/{print \$2; exit}" "${ssh_configs[@]}" 2>/dev/null || true)
                printf "  %-25s → %s\n" "$name" "${hostname:-<no config entry>}"
            done
        else
            echo "No keys directory found at $HOME/.ssh/keys"
            exit 1
        fi
        ;;
    skills)       exec "$SCRIPT_DIR/skills.sh" "$@" ;;
    skills-create) exec "$SCRIPT_DIR/skills-create.sh" "$@" ;;
    skills-sync)  exec "$SCRIPT_DIR/skills-compat.sh" "$@" ;;
    help|--help|-h)
        show_help
        ;;
    *)
        echo -e "${RED}✗${NC} Unknown command: $COMMAND" >&2
        echo "  Run 'dotfiles help' for available commands." >&2
        exit 1
        ;;
esac
