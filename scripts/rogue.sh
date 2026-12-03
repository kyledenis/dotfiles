#!/usr/bin/env bash

################################################################################
# rogue - Quick reference for dotfiles commands and helpers
#
# Bare `rogue` prints a compact 1-screen category directory.
# Run `rogue <category>` for details, `rogue --all` for everything,
# or `rogue -f` to fuzzy-search every command with fzf.
#
# Usage: rogue [category | --all | -f | --help]
################################################################################

set -euo pipefail

# Colors (disabled when piped)
if [ -t 1 ]; then
    BOLD='\033[1m'
    DIM='\033[2m'
    GREEN='\033[0;32m'
    YELLOW='\033[1;33m'
    NC='\033[0m'
else
    BOLD='' DIM='' GREEN='' YELLOW='' NC=''
fi

CMD_WIDTH=26

print_header() {
    local title="$1"
    echo ""
    echo -e "  ${BOLD}${title}${NC}"
    echo -e "  ${DIM}$(printf '─%.0s' $(seq 1 ${#title}))${NC}"
    echo ""
}

print_section() {
    local title="$1"
    echo -e "  ${YELLOW}${BOLD}${title}${NC}"
    echo -e "  ${DIM}$(printf '─%.0s' $(seq 1 ${#title}))${NC}"
}

print_cmd() {
    local cmd="$1"
    local desc="$2"
    printf "    ${GREEN}%-${CMD_WIDTH}s${NC} %s\n" "$cmd" "$desc"
}

print_note() {
    printf "    %-${CMD_WIDTH}s ${DIM}%s${NC}\n" "" "$1"
}

show_overview() {
    print_header "ROGUE — Dotfiles Command Index"

    local rows=(
        "dotfiles|df|dotfiles, dotfiles review, dotfiles adopt, dotfiles unadopt"
        "git|g|gst, gcm, gac, gacp, gnb, gdb, glog"
        "skills|sk|skills, skills sync, skills new, skill-search"
        "ssh|ssh|ssh-create, ssh-list"
        "transfer|arc|arc push, arc pull, arc ls, arc df"
        "media|yt|yt-transcript"
        "network|net|myip, localip, port, killport, flushdns"
        "system|sys|mkalias, rmalias, mkcd, extract, duf, cleanup"
        "nav|nav|p, a, r, ar, s, paras-list, paras-archive"
        "paras|ref|PARAS decision guide (what goes where)"
        "python|py|venv-create, venv-activate, pip-save"
        "prod|prod|timer, countdown, notify"
        "scripts|sc|deploy.sh, bootstrap.sh, sync-apps.sh"
    )

    local row cat alias_name summary
    for row in "${rows[@]}"; do
        IFS='|' read -r cat alias_name summary <<< "$row"
        if [ "$cat" = "$alias_name" ]; then
            printf "    ${GREEN}%-12s${NC} ${DIM}%-6s${NC} %s\n" "$cat" "" "$summary"
        else
            printf "    ${GREEN}%-12s${NC} ${DIM}%-6s${NC} %s\n" "$cat" "($alias_name)" "$summary"
        fi
    done

    echo ""
    echo -e "  ${DIM}Run${NC} ${GREEN}rogue <category>${NC} ${DIM}for details ·${NC} ${GREEN}rogue -f${NC} ${DIM}to search ·${NC} ${GREEN}rogue --all${NC} ${DIM}for everything${NC}"
    echo -e "  ${DIM}Dotfiles: ~/Documents/paras/04-system/dotfiles${NC}"
    echo ""
}

show_dotfiles() {
    print_section "Dotfiles Management"
    echo ""
    echo -e "  ${DIM}Day-to-day${NC}"
    print_cmd "dotfiles" "Read-only dashboard: repo, candidates, packages"
    print_cmd "dotfiles review" "Triage new configs, inspect diffs, commit, push"
    print_note "Flags: --dry-run, --plain, --skip-scan, --pkg NAME, --yes"
    print_cmd "dotfiles push" "Push committed changes to origin"
    print_cmd "dotfiles packages" "List stow packages and deployment status"
    print_cmd "dotfiles update" "Pull latest and re-stow deployed packages (--no-folding)"
    echo ""
    echo -e "  ${DIM}Config detection & adoption${NC}"
    print_cmd "dotfiles scan [--all]" "Content-aware scan for unmanaged configs (read-only)"
    print_cmd "dotfiles adopt <path>" "Move safe config file(s) into stow (--no-folding)"
    print_cmd "dotfiles unadopt <pkg>" "Restore stow/<pkg> back to ~ (--ignore to suppress)"
    print_cmd "dotfiles ignore <path>" "Permanently add path to scripts/patterns/ignore.txt"
    print_cmd "dotfiles snooze <path> [d]" "Hide candidate for N days (default: 30)"
    print_cmd "dotfiles add --create <f>" "Create a new templated dotfile and stow it"
    echo ""
    echo -e "  ${DIM}Brewfile sync${NC}"
    print_cmd "dotfiles audit" "Compare installed apps vs Brewfile"
    print_cmd "dotfiles add-apps" "Interactively add installed apps to Brewfile"
    print_cmd "dotfiles remove-apps" "Remove stale entries from Brewfile"
    print_cmd "dotfiles sync" "Full Brewfile sync: audit, add, commit"
    echo ""
    echo -e "  ${DIM}Manual${NC}"
    print_cmd "dotfiles commit <msg>" "Manual commit with secret scan (prefer review)"
    echo ""
}

show_navigation() {
    print_section "PARAS Navigation"
    print_cmd "p [dir]" "Navigate to Projects"
    print_cmd "a [dir]" "Navigate to Areas"
    print_cmd "r [dir]" "Navigate to Resources"
    print_cmd "ar [dir]" "Navigate to Archive"
    print_cmd "s [dir]" "Navigate to System"
    print_cmd "paras-list" "List all PARAS directories"
    print_cmd "paras-archive <name>" "Archive a project"
    echo ""
}

show_paras_ref() {
    print_section "PARAS Quick Reference"
    echo -e "  ${DIM}What goes where — decision guide${NC}"
    echo ""
    print_cmd "00-projects/" "Active work with a goal + deadline"
    print_note "→ Clear finish line · multiple sessions · archive when done"
    print_note "Review: weekly"
    echo ""
    print_cmd "01-areas/" "Ongoing responsibilities, no end date"
    print_note "→ Standards to maintain (health, finances, career)"
    print_note "Review: monthly"
    echo ""
    print_cmd "02-resources/" "Reference material, not actionable now"
    print_note "→ Organised by topic for future use"
    print_note "Review: quarterly"
    echo ""
    print_cmd "03-archive/" "Inactive items from any category"
    print_note "→ Completed or abandoned · named original-name-YYYYMMDD"
    print_note "Review: annually"
    echo ""
    print_cmd "04-system/" "System config and dotfiles"
    print_note "→ Dotfiles, scripts, bootstrap (not user content)"
    echo ""
}

show_git() {
    print_section "Git Shortcuts"
    print_cmd "gst" "Git status (short format)"
    print_cmd "gcm <msg>" "Git commit with message"
    print_cmd "gac <msg>" "Git add all + commit"
    print_cmd "gacp <msg>" "Git add all + commit + push"
    print_cmd "gnb <branch>" "Create and checkout new branch"
    print_cmd "gdb <branch>" "Delete local and remote branch"
    print_cmd "glog" "Pretty git log graph"
    echo ""
}

show_python() {
    print_section "Python"
    print_cmd "venv-create" "Create and activate venv"
    print_cmd "venv-activate" "Activate existing venv"
    print_cmd "venv-deactivate" "Deactivate current venv"
    print_cmd "pip-save <pkg>" "Install and freeze to requirements"
    echo ""
}

show_network() {
    print_section "Network"
    print_cmd "myip" "Get external IP address"
    print_cmd "localip" "Get local IP address"
    print_cmd "port <num>" "Show processes on port"
    print_cmd "killport <num>" "Kill process on port"
    print_cmd "flushdns" "Flush DNS cache"
    echo ""
}

show_system() {
    print_section "System Utilities"
    echo ""
    echo -e "  ${DIM}Aliases${NC}"
    print_cmd "mkalias [name='cmd']" "List or persist managed zsh aliases"
    print_cmd "rmalias <name>" "Remove a managed zsh alias"
    echo ""
    echo -e "  ${DIM}Files & macOS${NC}"
    print_cmd "mkcd <dir>" "Create directory and cd into it"
    print_cmd "extract <file>" "Extract any archive format"
    print_cmd "backup <file>" "Create timestamped backup"
    print_cmd "duf" "Disk usage of current directory"
    print_cmd "findlarge [size]" "Find files larger than size"
    print_cmd "cleanup [opts]" "Clean system (--dry-run, --all, --force)"
    print_cmd "showhidden / hidehidden" "Toggle hidden files in Finder"
    print_cmd "lock" "Lock screen"
    print_cmd "emptytrash" "Empty trash"
    echo ""
}

show_productivity() {
    print_section "Productivity"
    print_cmd "timer [duration]" "Set a timer (default: 5m)"
    print_cmd "countdown [secs]" "Countdown timer (default: 60)"
    print_cmd "notify <msg> [title]" "Show macOS notification"
    echo ""
}

show_scripts() {
    print_section "Dotfiles Scripts"
    echo -e "  ${DIM}Run from: ~/Documents/paras/04-system/dotfiles/scripts/${NC}"
    echo ""
    print_cmd "dotfiles.sh" "Main dotfiles CLI front door"
    print_cmd "deploy.sh" "Deploy/update stow packages (--no-folding)"
    print_cmd "scan-configs.sh" "Content-aware config scanner (read-only)"
    print_cmd "sync-apps.sh" "Sync Brewfile with installed apps"
    print_cmd "stow-add.sh" "Interactive / templated stow file addition"
    print_cmd "setup-hooks.sh" "Install git pre-commit hook"
    echo ""
}

show_skills() {
    print_section "AI Skills"
    echo ""
    print_cmd "skills" "Status across all three channels (read-only)"
    print_cmd "skills list" "Full registry with versions and targets"
    print_cmd "skills sync" "Distribute ~/.skills to Claude Code and Cursor"
    print_cmd "skills new <name>" "Scaffold a new skill"
    print_cmd "skills import" "Adopt unmanaged skills out of tool dirs"
    echo ""
    echo -e "  ${DIM}Finding one${NC}"
    print_cmd "skill-search" "Browse every installed skill in a picker"
    print_cmd "skill-search find <words>" "Find the skill for a task"
    print_cmd "skill-search status" "What is filed, waiting, or out of date"
    echo ""
    echo -e "  ${DIM}Channels: yours (~/.skills), vendored upstream, Claude plugins.${NC}"
    echo -e "  ${DIM}Run${NC} ${GREEN}skills help${NC} ${DIM}for the full surface.${NC}"
    echo ""
}

show_ssh() {
    print_section "SSH Keys"
    print_cmd "ssh-create <name>" "Create and register a new SSH key"
    print_cmd "ssh-list" "List managed keys with host mappings"
    print_cmd "dotfiles ssh-create" "Same, via dotfiles command"
    print_cmd "dotfiles ssh-list" "Same, via dotfiles command"
    echo ""
}

show_transfer() {
    print_section "File Transfer (arc-reactor)"
    echo ""
    echo -e "  ${DIM}Transfer${NC}"
    print_cmd "arc push <file> [dest]" "Upload to server (shortcut, fuzzy, or path)"
    print_cmd "arc pull [source] [local]" "Download from server"
    echo ""
    echo -e "  ${DIM}Browse${NC}"
    print_cmd "arc ls [path]" "Browse server filesystem interactively"
    print_cmd "arc df" "Server disk usage"
    echo ""
    echo -e "  ${DIM}Shortcuts: movies, tv shows, herald, configs, home${NC}"
    echo -e "  ${DIM}Omit path to browse with fzf. Use fragments for fuzzy match.${NC}"
    echo ""
}

show_media() {
    print_section "Media"
    echo ""
    print_cmd "yt-transcript <url>" "Fetch a YouTube video's transcript as text"
    print_note "Reads YouTube's own captions — no download, about a second"
    echo ""
    echo -e "  ${DIM}Options${NC}"
    print_cmd "-c, --copy" "Copy the transcript to the clipboard"
    print_cmd "-t, --timestamps" "One line per cue, prefixed [m:ss]"
    print_cmd "-j, --json" "Metadata and cue timings as JSON"
    print_cmd "-o, --out FILE" "Write to a file instead of stdout"
    print_cmd "--langs" "List the caption languages a video has"
    echo ""
    echo -e "  ${DIM}Prefers human-written captions, falls back to auto-generated.${NC}"
    echo ""
}

show_all() {
    print_header "ROGUE — Full Quick Reference"

    show_dotfiles
    show_git
    show_skills
    show_ssh
    show_transfer
    show_media
    show_network
    show_system
    show_navigation
    show_python
    show_productivity

    echo -e "  ${DIM}───${NC}"
    echo -e "  ${DIM}Dotfiles: ~/Documents/paras/04-system/dotfiles${NC}"
    echo -e "  ${DIM}Run${NC} ${GREEN}rogue --help${NC} ${DIM}for more options${NC}"
    echo ""
}

run_finder() {
    if ! command -v fzf >/dev/null 2>&1; then
        echo "rogue -f requires fzf (brew install fzf)" >&2
        exit 1
    fi
    # Extract indented command lines from --all output (plain)
    local picked
    picked=$("$0" --all | awk '
        /^  [A-Z]/ && $0 !~ /^  ROGUE/ { cat = $0; sub(/^  /, "", cat); next }
        /^    [^ ]/ {
            line = $0
            sub(/^    /, "", line)
            printf "%-22s %s\n", "[" cat "]", line
        }
    ' | fzf --reverse --height=70% --border=rounded --prompt="  rogue › " --header="Select a command") || true
    [ -n "$picked" ] && echo "$picked"
}

show_help() {
    cat << 'EOF'
Usage: rogue [category | --all | -f]

Compact reference for dotfiles commands and shortcuts.

Options:
  (none)       Compact 1-screen category directory
  --all, all   Show every category in full
  -f, find     Fuzzy-search all commands with fzf
  -h, --help   Show this help

Categories:
  dotfiles (df)   Dotfiles management commands
  git (g)         Git shortcuts
  skills (sk)     AI skill management
  ssh             SSH key management
  transfer (arc)  File transfer (arc-reactor)
  media (yt)      YouTube transcripts and media tools
  network (net)   Network utilities
  system (sys)    System utilities & managed aliases
  nav             PARAS navigation shortcuts
  paras (ref)     PARAS methodology reference (what goes where)
  python (py)     Python virtual environment helpers
  prod            Productivity tools
  scripts (sc)    Dotfiles scripts

Examples:
  rogue            Show category index
  rogue dotfiles   Show dotfiles commands
  rogue -f         Search all commands interactively
  rogue --all      Show complete reference
EOF
}

case "${1:-overview}" in
    overview)
        show_overview
        ;;
    dotfiles|df)
        echo ""
        show_dotfiles
        ;;
    nav|navigation)
        echo ""
        show_navigation
        ;;
    paras|paras-ref|para|ref)
        echo ""
        show_paras_ref
        ;;
    git|g)
        echo ""
        show_git
        ;;
    python|py)
        echo ""
        show_python
        ;;
    network|net)
        echo ""
        show_network
        ;;
    system|sys|alias|aliases)
        echo ""
        show_system
        ;;
    prod|productivity)
        echo ""
        show_productivity
        ;;
    scripts|sc)
        echo ""
        show_scripts
        ;;
    ssh)
        echo ""
        show_ssh
        ;;
    transfer|arc|tr)
        echo ""
        show_transfer
        ;;
    skills|sk)
        echo ""
        show_skills
        ;;
    media|yt)
        echo ""
        show_media
        ;;
    all|--all|-a)
        show_all
        ;;
    find|-f|--find)
        run_finder
        ;;
    --help|-h|help)
        show_help
        ;;
    *)
        echo "Unknown category: $1" >&2
        echo "Run 'rogue --help' for usage" >&2
        exit 1
        ;;
esac
