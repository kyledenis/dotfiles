# ============================================================================
# ZSH Functions - Helpful shell functions
# ============================================================================

# PARAS Navigation Functions
# ============================================================================

# Quick navigate to PARAS directories
p() {
    cd "$PROJECTS_DIR/$1" || return
}

a() {
    cd "$AREAS_DIR/$1" || return
}

r() {
    cd "$RESOURCES_DIR/$1" || return
}

ar() {
    cd "$ARCHIVE_DIR/$1" || return
}

s() {
    cd "$SYSTEM_DIR/$1" || return
}

# List PARAS directories
paras-list() {
    echo "Projects:"
    ls -1 "$PROJECTS_DIR"
    echo "\nAreas:"
    ls -1 "$AREAS_DIR"
    echo "\nResources:"
    ls -1 "$RESOURCES_DIR"
    echo "\nArchive:"
    ls -1 "$ARCHIVE_DIR"
}

# Archive a project
paras-archive() {
    if [ -z "$1" ]; then
        echo "Usage: paras-archive <project-name>"
        return 1
    fi

    local project_path="$PROJECTS_DIR/$1"
    local archive_path="$ARCHIVE_DIR/$1-$(date +%Y%m%d)"

    if [ ! -d "$project_path" ]; then
        echo "Project '$1' not found in $PROJECTS_DIR"
        return 1
    fi

    echo "Archiving $project_path to $archive_path"
    mv "$project_path" "$archive_path"
    echo "Project archived successfully!"
}

# Development Functions
# ============================================================================

# Create and navigate to a new directory
mkcd() {
    mkdir -p "$1" && cd "$1" || return
}

# Extract any archive
extract() {
    if [ -z "$1" ]; then
        echo "Usage: extract <file>"
        return 1
    fi

    if [ ! -f "$1" ]; then
        echo "Error: '$1' is not a valid file"
        return 1
    fi

    case "$1" in
        *.tar.bz2)   tar xjf "$1"     ;;
        *.tar.gz)    tar xzf "$1"     ;;
        *.tar.xz)    tar xJf "$1"     ;;
        *.bz2)       bunzip2 "$1"     ;;
        *.rar)       unrar x "$1"     ;;
        *.gz)        gunzip "$1"      ;;
        *.tar)       tar xf "$1"      ;;
        *.tbz2)      tar xjf "$1"     ;;
        *.tgz)       tar xzf "$1"     ;;
        *.zip)       unzip "$1"       ;;
        *.Z)         uncompress "$1"  ;;
        *.7z)        7z x "$1"        ;;
        *)           echo "Error: '$1' cannot be extracted via extract()" ;;
    esac
}

# Git Functions
# ============================================================================

# Quick git commit with message
gcm() {
    git commit -m "$*"
}

# Git add all and commit
gac() {
    git add . && git commit -m "$*"
}

# Git add all, commit, and push
gacp() {
    git add . && git commit -m "$*" && git push
}

# Git status with short format
gst() {
    git status -sb
}

# Create a new git branch and check it out
gnb() {
    if [ -z "$1" ]; then
        echo "Usage: gnb <branch-name>"
        return 1
    fi
    git checkout -b "$1"
}

# Delete local and remote branch
gdb() {
    if [ -z "$1" ]; then
        echo "Usage: gdb <branch-name>"
        return 1
    fi
    git branch -d "$1"
    git push origin --delete "$1"
}

# Show git log in a pretty format
glog() {
    git log --graph --pretty=format:'%Cred%h%Creset -%C(yellow)%d%Creset %s %Cgreen(%cr) %C(bold blue)<%an>%Creset' --abbrev-commit
}

# Python Functions
# ============================================================================

# Create and activate Python virtual environment
venv-create() {
    python3 -m venv venv
    source venv/bin/activate
}

# Activate virtual environment
venv-activate() {
    if [ -f "venv/bin/activate" ]; then
        source venv/bin/activate
    elif [ -f ".venv/bin/activate" ]; then
        source .venv/bin/activate
    else
        echo "No virtual environment found in current directory"
        return 1
    fi
}

# Deactivate virtual environment
venv-deactivate() {
    if [ -n "$VIRTUAL_ENV" ]; then
        deactivate
    else
        echo "No active virtual environment"
    fi
}

# Install requirements and freeze
pip-save() {
    pip install "$@" && pip freeze > requirements.txt
}

# Network Functions
# ============================================================================

# Get external IP address
myip() {
    local v4 v6
    v4=$(curl -4 -s --max-time 3 https://ifconfig.me 2>/dev/null)
    v6=$(curl -6 -s --max-time 3 https://ifconfig.me 2>/dev/null)
    [ -n "$v4" ] && echo "IPv4: $v4"
    [ -n "$v6" ] && echo "IPv6: $v6"
}

# Get local IP address
localip() {
    ipconfig getifaddr en0 || ipconfig getifaddr en1
}

# Port scanning
port() {
    if [ -z "$1" ]; then
        echo "Usage: port <port-number>"
        return 1
    fi
    lsof -i :"$1"
}

# Kill process on port
killport() {
    if [ -z "$1" ]; then
        echo "Usage: killport <port-number>"
        return 1
    fi
    local pids
    pids=$(lsof -ti :"$1" 2>/dev/null)
    if [[ -z "$pids" ]]; then
        echo "No process found on port $1"
        return 1
    fi
    echo "$pids" | xargs kill -9
    echo "Killed process(es) on port $1"
}

# System Functions
# ============================================================================

# Show disk usage of current directory
duf() {
    du -sh * | sort -hr
}

# Find large files
findlarge() {
    local size="${1:-100M}"
    find . -type f -size "+$size" -exec ls -lh {} \; | awk '{ print $9 ": " $5 }'
}

# Clean up system safely
# Usage: cleanup [--dry-run] [--all] [--force]
#   --dry-run  Show what would be deleted without deleting
#   --all      Include aggressive cleanup (Docker images, all caches)
#   --force    Skip confirmation prompts
cleanup() {
    local dry_run=false
    local aggressive=false
    local force=false

    # Parse arguments
    for arg in "$@"; do
        case "$arg" in
            --dry-run) dry_run=true ;;
            --all) aggressive=true ;;
            --force) force=true ;;
            --help|-h)
                echo "Usage: cleanup [--dry-run] [--all] [--force]"
                echo "  --dry-run  Show what would be deleted without deleting"
                echo "  --all      Include aggressive cleanup (all Docker images, all caches)"
                echo "  --force    Skip confirmation prompts"
                return 0
                ;;
            *)
                echo "Unknown option: $arg"
                echo "Run 'cleanup --help' for usage"
                return 1
                ;;
        esac
    done

    local BOLD='\033[1m' DIM='\033[2m' GREEN='\033[0;32m' YELLOW='\033[1;33m' NC='\033[0m'

    if $dry_run; then
        echo -e "${YELLOW}⚠${NC} Dry run — no files will be deleted"
        echo ""
    fi

    # Homebrew cleanup (always safe)
    if command -v brew >/dev/null; then
        echo -e "${BOLD}Homebrew${NC} cleanup..."
        if $dry_run; then
            brew cleanup --dry-run 2>/dev/null | head -20
            echo "  (showing first 20 items)"
        else
            brew cleanup
            brew autoremove
        fi
        echo ""
    fi

    # Python cache - only in current directory, with safety checks
    local cwd="$PWD"
    local dangerous_paths=("$HOME" "/" "/Users" "/System" "/Library" "/Applications" "/var" "/etc" "/usr" "/bin" "/sbin" "/tmp")

    local is_dangerous=false
    for dangerous in "${dangerous_paths[@]}"; do
        if [[ "$cwd" == "$dangerous" ]]; then
            is_dangerous=true
            break
        fi
    done

    if $is_dangerous; then
        echo -e "${YELLOW}⚠${NC} Skipping Python cache cleanup (system directory: $cwd)"
        echo -e "  ${DIM}Run from a project directory to clean Python caches${NC}"
    else
        # Check if this looks like a Python project
        if [[ -f "setup.py" ]] || [[ -f "pyproject.toml" ]] || [[ -f "requirements.txt" ]] || [[ -d "venv" ]] || [[ -d ".venv" ]]; then
            echo -e "${BOLD}Python${NC} cache cleanup (current directory)..."
            local pycache_count=$(find . -maxdepth 5 -type d -name "__pycache__" 2>/dev/null | wc -l | tr -d ' ')
            local pyc_count=$(find . -maxdepth 5 -type f -name "*.pyc" 2>/dev/null | wc -l | tr -d ' ')

            if [[ "$pycache_count" -gt 0 ]] || [[ "$pyc_count" -gt 0 ]]; then
                echo "   Found: $pycache_count __pycache__ dirs, $pyc_count .pyc files"
                if $dry_run; then
                    find . -maxdepth 5 -type d -name "__pycache__" 2>/dev/null | head -10
                    [[ "$pycache_count" -gt 10 ]] && echo "   ... and $((pycache_count - 10)) more"
                else
                    find . -maxdepth 5 -type d -name "__pycache__" -exec rm -rf {} + 2>/dev/null
                    find . -maxdepth 5 -type f -name "*.pyc" -delete 2>/dev/null
                    echo "   ✓ Cleaned"
                fi
            else
                echo "   Nothing to clean"
            fi
        else
            echo -e "${DIM}Python — not a project directory, skipping${NC}"
        fi
    fi
    echo ""

    # macOS caches - only with --all flag due to side effects
    if $aggressive; then
        echo -e "${BOLD}macOS${NC} cache cleanup..."
        local cache_size=$(du -sh ~/Library/Caches 2>/dev/null | cut -f1)
        echo "   Cache size: $cache_size"

        if $dry_run; then
            echo "   Would delete: ~/Library/Caches/*"
            ls ~/Library/Caches 2>/dev/null | head -10
            echo "   ..."
        else
            if $force; then
                rm -rf ~/Library/Caches/* 2>/dev/null
                echo "   ✓ Cleaned"
            else
                echo -n "   Delete all application caches? This may log you out of some apps. (y/N) "
                read -r response
                if [[ "$response" =~ ^[Yy]$ ]]; then
                    rm -rf ~/Library/Caches/* 2>/dev/null
                    echo "   ✓ Cleaned"
                else
                    echo "   Skipped"
                fi
            fi
        fi
        echo ""
    fi

    # Docker cleanup - conservative by default
    if command -v docker >/dev/null; then
        # Check if Docker daemon is running
        if docker info >/dev/null 2>&1; then
            echo -e "${BOLD}Docker${NC} cleanup..."

            if $aggressive; then
                # Aggressive: remove ALL unused images
                if $dry_run; then
                    echo "   Would remove all unused containers, networks, and images"
                    docker system df
                else
                    if $force; then
                        docker system prune -af
                        echo "   ✓ Cleaned (all unused images removed)"
                    else
                        echo -n "   Remove ALL unused images (not just dangling)? (y/N) "
                        read -r response
                        if [[ "$response" =~ ^[Yy]$ ]]; then
                            docker system prune -af
                            echo "   ✓ Cleaned"
                        else
                            # Fall back to conservative cleanup
                            docker system prune -f
                            echo "   ✓ Cleaned (dangling images only)"
                        fi
                    fi
                fi
            else
                # Conservative: only dangling images and stopped containers
                if $dry_run; then
                    echo "   Would remove stopped containers and dangling images"
                    docker system df
                else
                    docker system prune -f
                    echo "   ✓ Cleaned (dangling images only)"
                fi
            fi
        else
            echo -e "${DIM}Docker — daemon not running, skipping${NC}"
        fi
        echo ""
    fi

    if $dry_run; then
        echo -e "${DIM}Dry run complete — run without --dry-run to execute${NC}"
    else
        echo -e "${GREEN}✓${NC} Cleanup complete"
    fi
}

# File Operations
# ============================================================================

# Backup a file
backup() {
    if [ -z "$1" ]; then
        echo "Usage: backup <file>"
        return 1
    fi
    cp "$1" "$1.backup-$(date +%Y%m%d-%H%M%S)"
}

# Find and replace in files
findreplace() {
    if [ $# -ne 2 ]; then
        echo "Usage: findreplace <search> <replace>"
        return 1
    fi
    find . -type f -exec sed -i '' "s/$1/$2/g" {} +
}

# Productivity Functions
# ============================================================================

# Quick timer
timer() {
    local duration="${1:-5m}"
    echo "Timer set for $duration"
    sleep "$duration" && afplay /System/Library/Sounds/Glass.aiff
}

# Countdown
countdown() {
    local seconds="${1:-60}"
    local end=$((SECONDS + seconds))
    while [ $SECONDS -lt $end ]; do
        printf "\r%02d:%02d" $(((end-SECONDS)/60)) $(((end-SECONDS)%60))
        sleep 0.5
    done
    echo -e "\nTime's up!"
    afplay /System/Library/Sounds/Glass.aiff
}

# Show a notification (macOS)
notify() {
    if [ -z "$1" ]; then
        echo "Usage: notify <message> [title]"
        return 1
    fi
    local message="$1"
    local title="${2:-Notification}"
    osascript -e "display notification \"$message\" with title \"$title\""
}

# Dotfiles Functions
# ============================================================================

# Unified dotfiles CLI (bare `dotfiles` is read-only; see scripts/dotfiles.sh)
dotfiles() {
    "${SYSTEM_DIR:-$HOME/Documents/paras/04-system}/dotfiles/scripts/dotfiles.sh" "$@"
}

# Backwards-compatible aliases for direct function calls
dotfiles-review()      { dotfiles review "$@"; }
dotfiles-status()      { dotfiles status "$@"; }
dotfiles-scan-status() { dotfiles status "$@"; }
dotfiles-add()         { dotfiles add "$@"; }
dotfiles-update()      { dotfiles update "$@"; }
dotfiles-push()        { dotfiles push "$@"; }
dotfiles-commit()      { dotfiles commit "$@"; }
dotfiles-packages()    { dotfiles packages "$@"; }
dotfiles-audit()       { dotfiles audit "$@"; }
dotfiles-add-apps()    { dotfiles add-apps "$@"; }
dotfiles-remove-apps() { dotfiles remove-apps "$@"; }
dotfiles-brew-update() { dotfiles brew-update "$@"; }
dotfiles-export()      { dotfiles export "$@"; }
dotfiles-sync()        { dotfiles sync "$@"; }

# Quick Reference
# ============================================================================

# Show dotfiles quick reference
rogue() {
    "$SYSTEM_DIR/dotfiles/scripts/rogue.sh" "$@"
}

# SSH Key Management
# ============================================================================

# Create a new SSH key and register it in the dotfiles system
ssh-create() {
    "$SYSTEM_DIR/dotfiles/scripts/ssh-create.sh" "$@"
}

# List all managed SSH keys with their host mappings
ssh-list() {
    local keys_dir="$HOME/.ssh/keys"
    local config_file="$HOME/.ssh/config"

    if [[ ! -d "$keys_dir" ]]; then
        echo "No keys directory found at $keys_dir"
        return 1
    fi

    echo "Managed SSH keys:"
    echo ""
    for pub in "$keys_dir"/*.pub; do
        [[ -f "$pub" ]] || continue
        local name=$(basename "$pub" .pub)
        local hostname=""
        if [[ -f "$config_file" ]]; then
            hostname=$(awk "/^Host ${name}\$/{found=1} found && /HostName/{print \$2; exit}" "$config_file")
        fi
        printf "  %-25s → %s\n" "$name" "${hostname:-<no config entry>}"
    done
    echo ""
}

# Media
# ============================================================================

# Pull a YouTube video's transcript as clean text
yt-transcript() {
    "$SYSTEM_DIR/dotfiles/scripts/yt-transcript.sh" "$@"
}

# AI Skills Management
# ============================================================================

# One front door for AI agent skills — yours, vendored, and plugins
skills() {
    "$SYSTEM_DIR/dotfiles/scripts/skills.sh" "$@"
}

# Deprecated — use `skills new`
skills-create() {
    print -u2 -P "%F{yellow}⚠%f skills-create is now \`skills new\`."
    "$SYSTEM_DIR/dotfiles/scripts/skills-create.sh" "$@"
}

# Deprecated — use `skills`
skills-sync() {
    "$SYSTEM_DIR/dotfiles/scripts/skills-compat.sh" "$@"
}

# File Transfer (arc-reactor)
# ============================================================================

declare -A ARC_SHORTCUTS=(
    [movies]="/media/myfiles/movies"
    ["tv shows"]="/media/myfiles/tv shows"
    [herald]="/home/herald"
    [configs]="/home/kyledenis/configs"
    [home]="/home/kyledenis"
)
ARC_DEFAULT="/media/myfiles"
ARC_HOST="arc-reactor"

# Resolve a user-provided string to a full remote path.
# Resolution order: raw path → shortcut/subpath → exact shortcut → fuzzy search
_arc_resolve_path() {
    local input="$1"

    [[ -z "$input" ]] && return 1

    # Raw absolute path
    if [[ "$input" == /* ]]; then
        echo "$input"
        return 0
    fi

    # Shortcut (with optional sub-path)
    local prefix="${input%%/*}"
    if (( ${+ARC_SHORTCUTS[$prefix]} )); then
        local base="${ARC_SHORTCUTS[$prefix]}"
        if [[ "$input" == */* ]]; then
            echo "${base}/${input#*/}"
        else
            echo "$base"
        fi
        return 0
    fi

    # Fuzzy search remote directories
    local matches
    matches=$(ssh "$ARC_HOST" "find '$ARC_DEFAULT' -maxdepth 4 -type d -iname '*${input}*' 2>/dev/null" 2>/dev/null)

    [[ -z "$matches" ]] && return 1

    local count
    count=$(echo "$matches" | wc -l | tr -d ' ')

    if (( count == 1 )); then
        echo "$matches"
        return 0
    fi

    # Multiple matches — quick fzf picker
    local pick
    pick=$(echo "$matches" | fzf --height=40% --reverse \
        --prompt="Multiple matches > " \
        --header="$count matches for '$input'")
    [[ -n "$pick" ]] && echo "$pick" || return 1
}

# Interactive fzf browser for remote directories/files.
# $1 = starting directory  $2 = mode: "dir" (push) or "file" (pull)
# Navigation: enter = open dir / select file, tab = select highlighted item, esc = cancel
_arc_browse_remote() {
    local start_dir="${1:-$ARC_DEFAULT}"
    local mode="${2:-dir}"
    local _arc_tmp_files=()
    typeset -g _arc_selected=""   # return channel — read by callers, never captured via $()

    # Clean up temp files on exit or interrupt
    _arc_cleanup() { rm -f "${_arc_tmp_files[@]}" 2>/dev/null; }
    trap '_arc_cleanup' INT TERM

    if ! ssh -o ConnectTimeout=3 "$ARC_HOST" true 2>/dev/null; then
        echo "arc: cannot connect to $ARC_HOST" >&2
        return 1
    fi

    # Listing script — called by the fzf loop to populate entries
    local list_script
    list_script=$(mktemp)
    _arc_tmp_files+=("$list_script")
    cat > "$list_script" << 'LISTEOF'
#!/usr/bin/env bash
host="$1"; dir="$2"; mode="$3"; shortcuts_file="$4"

# Pinned shortcuts
[[ -f "$shortcuts_file" ]] && cat "$shortcuts_file"
echo "  ──────────────────────────────────"

# Parent directory
[[ "$dir" != "/" ]] && echo "  ../"

# Remote listing: directories first, then files
listing=$(ssh "$host" "ls -1p '$dir' 2>/dev/null")

# Directories
echo "$listing" | grep '/$' | while IFS= read -r d; do
    echo "  $d"
done

# Files (only in file/pull mode)
if [[ "$mode" == "file" ]]; then
    echo "$listing" | grep -v '/$' | while IFS= read -r f; do
        [[ -n "$f" ]] && echo "  $f"
    done
fi

# Select-current-dir entry (only in dir/push mode)
[[ "$mode" == "dir" ]] && echo "  > select: $dir"
LISTEOF
    chmod +x "$list_script"

    # Pinned shortcuts file
    local shortcuts_file
    shortcuts_file=$(mktemp)
    _arc_tmp_files+=("$shortcuts_file")
    for key in ${(@ko)ARC_SHORTCUTS}; do
        printf "  %-12s %s\n" "[$key]" "${ARC_SHORTCUTS[$key]}"
    done > "$shortcuts_file"

    # Preview script — shows directory contents or file info
    local preview_script
    preview_script=$(mktemp)
    _arc_tmp_files+=("$preview_script")
    cat > "$preview_script" << 'PREVEOF'
#!/usr/bin/env bash
host="$1"; cdir="$2"; line="$3"
entry="${line#  }"

case "$entry" in
    \[*\]*)
        dir="/${entry#*/}"
        count=$(ssh "$host" "ls -1 '$dir' 2>/dev/null | wc -l" 2>/dev/null)
        echo "$dir"
        echo "$count items"
        echo ""
        ssh "$host" "ls -1p '$dir' 2>/dev/null | head -30"
        ;;
    "../")
        parent="${cdir%/*}"; parent="${parent:-/}"
        ssh "$host" "ls -1p '$parent' 2>/dev/null | head -30"
        ;;
    "> select:"*)
        echo "Use this directory as destination"
        ;;
    "──"*) ;;
    */)
        name="${entry%/}"
        full="${cdir%/}/$name"
        count=$(ssh "$host" "ls -1 '$full' 2>/dev/null | wc -l" 2>/dev/null)
        echo "$full"
        echo "$count items"
        echo ""
        ssh "$host" "ls -1p '$full' 2>/dev/null | head -30"
        ;;
    *)
        ssh "$host" "ls -lh '${cdir%/}/$entry' 2>/dev/null"
        ;;
esac
PREVEOF
    chmod +x "$preview_script"

    local current="$start_dir"

    while true; do
        local result
        result=$("$list_script" "$ARC_HOST" "$current" "$mode" "$shortcuts_file" | \
            fzf --reverse \
                --height=70% \
                --header="  $current" \
                --preview="bash '$preview_script' '$ARC_HOST' '$current' {}" \
                --preview-window=right:40%:wrap \
                --prompt="  arc > " \
                --expect=tab \
                --info=hidden)

        local key line entry
        # zsh-native line splitting — no external head/tail, immune to PATH issues
        key=${result%%$'\n'*}
        line=${result##*$'\n'}

        # Cancelled (esc or empty)
        if [[ -z "$line" && -z "$key" ]]; then
            _arc_cleanup; trap - INT TERM
            return 1
        fi

        # Strip leading indent — zsh-native, no sed
        entry=${line#  }

        # Tab = select whatever is highlighted and return it.
        # Return value goes through the global _arc_selected, NOT stdout, so it
        # can't be contaminated by anything writing to this function's stdout.
        if [[ "$key" == "tab" ]]; then
            _arc_cleanup; trap - INT TERM
            case "$entry" in
                \[*\]*) _arc_selected="/${entry#*/}" ;;
                "../")  _arc_selected="${current:h}" ;;
                */)     _arc_selected="${current%/}/${entry%/}" ;;
                "> select:"*) _arc_selected="$current" ;;
                "──"*)  continue ;;
                *)      _arc_selected="${current%/}/${entry}" ;;
            esac
            return 0
        fi

        # Enter = navigate into dirs, select files
        case "$entry" in
            \[*\]*)
                # Pin — jump to that directory
                current="/${entry#*/}"
                ;;
            "──"*) ;;
            "../")
                [[ "$current" != "/" ]] && current="${current:h}"
                ;;
            "> select:"*)
                _arc_cleanup; trap - INT TERM
                _arc_selected="$current"
                return 0
                ;;
            */)
                # Directory — enter it
                current="${current%/}/${entry%/}"
                ;;
            *)
                # File — select it
                _arc_cleanup; trap - INT TERM
                _arc_selected="${current%/}/${entry}"
                return 0
                ;;
        esac
    done
}

# Interactive local file/directory picker
_arc_browse_local() {
    local start_dir="${1:-.}"
    local selection
    selection=$(find "$start_dir" -maxdepth 3 \( -type f -o -type d \) 2>/dev/null | \
        fzf --height=50% --reverse \
            --header="Select local file or directory" \
            --preview='[[ -d {} ]] && ls -lh {} | head -20 || ls -lh {}' \
            --preview-window=right:40%:wrap \
            --prompt="local > ")
    [[ -n "$selection" ]] && echo "$selection" || return 1
}

# Guard a resolved remote path before handing it to rsync. A valid remote path
# is a single, non-empty, absolute line. Embedded newlines mean the value was not
# reduced to a single path upstream (stray stdout captured, or line-parsing that
# relies on external tools failed) — refuse it rather than let rsync run wild.
# Uses only zsh builtins so it works even when coreutils are unavailable on PATH.
_arc_validate_remote() {
    local path="$1"
    if [[ -z "$path" ]]; then
        echo "arc: no remote path resolved" >&2
        return 1
    fi
    if [[ "$path" == *$'\n'* ]]; then
        echo "arc: remote path contains newlines — refusing to continue." >&2
        echo "     The path was not reduced to a single line upstream." >&2
        echo "     Captured value:" >&2
        print -r -- "       | ${path//$'\n'/$'\n'       | }" >&2
        return 1
    fi
    if [[ "$path" != /* ]]; then
        echo "arc: remote path is not absolute: '$path'" >&2
        return 1
    fi
    return 0
}

_arc_push() {
    local local_path="$1"
    local remote_dest="$2"

    if [[ -z "$local_path" ]]; then
        local_path=$(_arc_browse_local) || return 1
    fi

    if [[ ! -e "$local_path" ]]; then
        echo "arc push: '$local_path' not found" >&2
        return 1
    fi

    local remote
    if [[ -n "$remote_dest" ]]; then
        remote=$(_arc_resolve_path "$remote_dest")
        if [[ -z "$remote" ]]; then
            echo "No match for '$remote_dest'. Opening browser..." >&2
            _arc_browse_remote "$ARC_DEFAULT" dir >/dev/null || return 1; remote=$_arc_selected
        fi
    else
        _arc_browse_remote "$ARC_DEFAULT" dir >/dev/null || return 1; remote=$_arc_selected
    fi

    _arc_validate_remote "$remote" || return 1

    echo "Pushing ${local_path:t} → ${ARC_HOST}:${remote}/"
    rsync -ah --progress --partial "$local_path" "${ARC_HOST}:${remote}/"
}

_arc_pull() {
    local remote_source="$1"
    local local_dest="${2:-.}"

    local remote
    if [[ -n "$remote_source" ]]; then
        remote=$(_arc_resolve_path "$remote_source")
        if [[ -z "$remote" ]]; then
            echo "No match for '$remote_source'. Opening browser..." >&2
            _arc_browse_remote "$ARC_DEFAULT" file >/dev/null || return 1; remote=$_arc_selected
        else
            local is_dir
            is_dir=$(ssh "$ARC_HOST" "[[ -d '$remote' ]] && echo yes || echo no" 2>/dev/null)
            if [[ "$is_dir" == "yes" ]]; then
                _arc_browse_remote "$remote" file >/dev/null || return 1; remote=$_arc_selected
            fi
        fi
    else
        _arc_browse_remote "$ARC_DEFAULT" file >/dev/null || return 1; remote=$_arc_selected
    fi

    _arc_validate_remote "$remote" || return 1

    echo "Pulling ${remote:t} → ${local_dest}/"
    rsync -ah --progress --partial "${ARC_HOST}:${remote}" "${local_dest}/"
}

_arc_ls() {
    local target="$1"
    local start_dir

    if [[ -n "$target" ]]; then
        start_dir=$(_arc_resolve_path "$target")
        if [[ -z "$start_dir" ]]; then
            echo "No match for '$target'. Opening browser..." >&2
            start_dir="$ARC_DEFAULT"
        fi
    else
        start_dir="$ARC_DEFAULT"
    fi

    _arc_browse_remote "$start_dir" file >/dev/null
    [[ -n "$_arc_selected" ]] && echo "$_arc_selected"
}

arc() {
    local cmd="${1:-help}"
    shift 2>/dev/null || true

    case "$cmd" in
        push)  _arc_push "$@" ;;
        pull)  _arc_pull "$@" ;;
        ls)    _arc_ls "$@" ;;
        df)    ssh "$ARC_HOST" "df -h / | tail -1" ;;
        help|--help|-h)
            echo "Usage: arc <command> [args]"
            echo ""
            echo "Commands:"
            echo "  push <file> [dest]    Upload to server"
            echo "  pull [source] [local] Download from server"
            echo "  ls [path]             Browse server filesystem"
            echo "  df                    Server disk usage"
            echo ""
            echo "Shortcuts: ${(kj:, :)ARC_SHORTCUTS}"
            echo "Omit path args to browse with fzf. Use fragments for fuzzy match."
            ;;
        *)
            echo "arc: unknown command '$cmd'"
            echo "Run 'arc help' for usage"
            return 1
            ;;
    esac
}

# macOS Specific Functions
# ============================================================================

# Flush DNS cache
flushdns() {
    sudo dscacheutil -flushcache
    sudo killall -HUP mDNSResponder
    echo "DNS cache flushed"
}

# Show/hide hidden files in Finder
showhidden() {
    defaults write com.apple.finder AppleShowAllFiles -bool true
    killall Finder
}

hidehidden() {
    defaults write com.apple.finder AppleShowAllFiles -bool false
    killall Finder
}

# Lock screen
lock() {
    /System/Library/CoreServices/Menu\ Extras/User.menu/Contents/Resources/CGSession -suspend
}

# Empty trash
emptytrash() {
    echo "Emptying trash..."
    rm -rf ~/.Trash/*
    echo "Trash emptied!"
}

# Startup Checks
# ============================================================================

# Nudge for new config candidates and uncommitted changes (once per session)
_dotfiles_pending_check() {
    # Skip if already checked this session
    [[ -n "$_DOTFILES_CHECKED" ]] && return
    export _DOTFILES_CHECKED=1

    local dotfiles_dir="${SYSTEM_DIR:-$HOME/Documents/paras/04-system}/dotfiles"
    [[ -d "$dotfiles_dir/.git" ]] || return

    local state_dir="${DOTFILES_STATE_DIR:-$HOME/.local/state/dotfiles}"
    local stamp="$state_dir/last-scan"

    # Throttled background rescan (daily, silent, read-only)
    local now_ts last_ts=0
    now_ts=$(date +%s)
    [[ -f "$stamp" ]] && last_ts=$(<"$stamp")
    if (( now_ts - last_ts > 86400 )); then
        ( nice "$dotfiles_dir/scripts/scan-configs.sh" --quiet >/dev/null 2>&1 & ) 2>/dev/null
    fi

    local msg
    msg=$(DOTFILES_DIR="$dotfiles_dir" "$dotfiles_dir/scripts/dotfiles.sh" nudge 2>/dev/null)
    [[ -z "$msg" ]] && return

    # Highlight the command while keeping the rest dim
    local styled="${msg/Run dotfiles review./Run \033[0mdotfiles review\033[2m.}"

    # Defer output to a precmd after P10k instant prompt has released stdout.
    # P10k forces _p9k_precmd to run LAST in precmd_functions, and it's there
    # that _p9k_clear_instant_prompt restores fd 1/2 and unsets the flag.
    # So: first precmd → flag still set → skip; second precmd → flag gone → echo.
    _dotfiles_pending_msg="\033[2m${styled}\033[0m"
    autoload -Uz add-zsh-hook
    _dotfiles_show_pending() {
        (( ${+__p9k_instant_prompt_active} )) && return
        echo -e "$_dotfiles_pending_msg"
        unset _dotfiles_pending_msg
        add-zsh-hook -d precmd _dotfiles_show_pending
    }
    add-zsh-hook precmd _dotfiles_show_pending
}
_dotfiles_pending_check

# ============================================================================
# Alias Management
# ============================================================================

# Palette, matching scripts/rogue.sh. Empty when not writing to a terminal.
_mkalias_colours() {
    if [ -t 1 ] && [ -t 2 ]; then
        _MK_G=$'\033[0;32m'; _MK_Y=$'\033[1;33m'; _MK_C=$'\033[0;36m'
        _MK_R=$'\033[0;31m'; _MK_D=$'\033[2m';    _MK_B=$'\033[1m'
        _MK_N=$'\033[0m'
    else
        _MK_G=; _MK_Y=; _MK_C=; _MK_R=; _MK_D=; _MK_B=; _MK_N=
    fi
}

# Decide whether an alias name is safe to take.
# Return 0 to proceed, 1 to abort.
#
# Shadowing an external command is normal and often deliberate (cat='bat'),
# so that only earns a note. Shadowing a keyword or a builtin can stop this
# config from parsing, which means new shells fail to start — refuse those.
_mkalias_check_collision() {
    local name="$1" kind target
    _mkalias_colours

    kind="$(whence -w "$name" 2>/dev/null)"
    kind="${kind##*: }"

    case "$kind" in
        reserved)
            print -u2 -r -- "${_MK_R}⚠${_MK_N}  ${_MK_B}${name}${_MK_N} is a shell keyword ${_MK_D}— aliasing it can stop your config parsing${_MK_N}"
            return 1
            ;;
        builtin)
            print -u2 -r -- "${_MK_R}⚠${_MK_N}  ${_MK_B}${name}${_MK_N} is a zsh builtin ${_MK_D}— define a function instead if you mean it${_MK_N}"
            return 1
            ;;
        command|hashed)
            target="$(command -v "$name" 2>/dev/null)"
            print -u2 -r -- "${_MK_Y}⚠${_MK_N}  ${_MK_B}${name}${_MK_N} shadows ${_MK_D}${target}${_MK_N}"
            return 0
            ;;
    esac
    return 0
}

# Persist an alias to your zsh config and define it in this shell.
# Managed lines live between the MKALIAS markers, so hand-written aliases
# elsewhere in the file are never touched.
#
# Usage: mkalias                    list every alias, managed ones first
#        mkalias --managed          list only what mkalias can edit
#        mkalias name='command'     add, or update in place (no-op if identical)
#        mkalias --remove name      remove (also -d, or `rmalias name`)
mkalias() {
    local file="${MKALIAS_FILE:-${XDG_CONFIG_HOME:-$HOME/.config}/zsh/zshrc}"
    local begin='# MKALIAS:START' end='# MKALIAS:END'
    local name value new tmp existed oldvalue
    _mkalias_colours

    if [ ! -w "$file" ]; then
        print -u2 -r -- "${_MK_R}⚠${_MK_N}  cannot write to ${_MK_D}${file/#$HOME/~}${_MK_N}"
        return 1
    fi

    # Create the managed block on first use
    if ! grep -qxF "$begin" "$file"; then
        printf '\n%s\n%s\n' "$begin" "$end" >> "$file"
    fi

    # No arguments: list what we manage
    # Listing. Managed rows are read from the file, which is the source of
    # truth even in a shell that has not sourced it yet; unmanaged rows come
    # from zsh's own alias table.
    local title="Add aliases"
    if [ "$1" = "--title" ]; then
        title="$2"
        shift 2
    fi

    if [ $# -eq 0 ] || [ "$1" = "--managed" ]; then
        local -a mrows mnames others
        local n v row rule
        mrows=("${(@f)$(awk -v b="$begin" -v e="$end" '
            $0 == b { inb = 1; next }
            $0 == e { inb = 0 }
            inb && /^alias / {
                sub(/^alias /, "")
                eq = index($0, "=")
                printf "%s\t%s\n", substr($0, 1, eq - 1), substr($0, eq + 2, length($0) - eq - 2)
            }
        ' "$file")}")

        mrows=("${(@o)mrows}")

        if [ "$1" != "--managed" ]; then
            print -r -- ""
            rule="$(printf '─%.0s' {1..${#title}})"
            print -r -- "  ${_MK_Y}${_MK_B}${title}${_MK_N}"
            print -r -- "  ${_MK_D}${rule}${_MK_N}"
        fi
        print -r -- ""
        print -r -- "  ${_MK_D}managed${_MK_N}"
        if [ -z "${mrows[1]}" ]; then
            print -r -- "    ${_MK_D}(none yet)${_MK_N}"
        else
            for row in "${mrows[@]}"; do
                n="${row%%$'\t'*}"
                v="${row#*$'\t'}"
                v=${v//"'\\''"/"'"}
                mnames+=("$n")
                printf "    ${_MK_G}%-20s${_MK_N} %s\n" "$n" "$v"
            done
        fi
        print -r -- ""

        [ "$1" = "--managed" ] && return 0

        for n in ${(ko)aliases}; do
            [[ " ${mnames[*]} " == *" $n "* ]] || others+=("$n")
        done
        if (( ${#others} )); then
            print -r -- "  ${_MK_D}unmanaged (${#others})${_MK_N}"
            for n in "${others[@]}"; do
                printf "    ${_MK_G}%-20s${_MK_N} %s\n" "$n" "${aliases[$n]}"
            done
            print -r -- ""
            print -r -- "  ${_MK_D}Only managed aliases can be edited — they live in${_MK_N} ${file/#$HOME/~}"
            print -r -- ""
        fi
        print -r -- "  ${_MK_D}Add with${_MK_N} ${_MK_G}mkalias <name>='<command>'${_MK_N}${_MK_D}, remove with${_MK_N} ${_MK_G}rmalias <name>${_MK_N}${_MK_D}.${_MK_N}"
        print -r -- ""
        return 0
    fi

    if [ "$1" = "-d" ] || [ "$1" = "--remove" ]; then
        name="$2"
        if [ -z "$name" ]; then
            print -u2 -r -- "${_MK_D}usage:${_MK_N} mkalias --remove <name>"
            return 1
        fi
    else
        case "$1" in
            *=*) ;;
            *) print -u2 -r -- "${_MK_D}usage:${_MK_N} mkalias <name>='<command>'" ; return 1 ;;
        esac
        name="${1%%=*}"
        value="${1#*=}"
        if [ -z "$value" ]; then
            print -u2 -r -- "${_MK_R}⚠${_MK_N}  no command given for ${_MK_B}${name}${_MK_N}"
            return 1
        fi
        new="alias ${name}=${(qq)value}"
    fi

    if [[ -z "$name" || "$name" == -* || "$name" == *[[:space:]=\']* ]]; then
        print -u2 -r -- "${_MK_R}⚠${_MK_N}  ${_MK_B}${name}${_MK_N} is not a usable alias name"
        return 1
    fi

    existed=$(MKALIAS_NEW="$new" MKALIAS_NAME="$name" awk -v b="$begin" -v e="$end" '
        BEGIN { new = ENVIRON["MKALIAS_NEW"]; pfx = "alias " ENVIRON["MKALIAS_NAME"] "="; plen = length(pfx) }
        $0 == b { inb = 1; next }
        $0 == e { inb = 0 }
        inb && substr($0, 1, plen) == pfx {
            found = ($0 == new && new != "") ? 2 : 1
        }
        END { print found + 0 }
    ' "$file")

    # Already on disk with this exact value: nothing to write. Still define it
    # in this shell, which may not have sourced the file since it was added.
    if [ "$existed" = "2" ]; then
        builtin alias "${name}=${value}"
        print -r -- "${_MK_D}=${_MK_N}  unchanged ${_MK_B}${name}${_MK_N} ${_MK_D}→ ${value}${_MK_N}"
        return 0
    fi

    if [ -z "$new" ] && [ "$existed" = "0" ]; then
        print -u2 -r -- "${_MK_R}⚠${_MK_N}  ${_MK_B}${name}${_MK_N} is not a managed alias"
        return 1
    fi

    # Capture what we are about to drop, so the message can report it.
    # The running shell is the source of truth when the alias is loaded;
    # fall back to parsing the file for a shell that has not re-sourced yet.
    if [ -z "$new" ]; then
        oldvalue="${aliases[$name]}"
        if [ -z "$oldvalue" ]; then
            oldvalue=$(MKALIAS_NAME="$name" awk -v b="$begin" -v e="$end" '
                BEGIN { pfx = "alias " ENVIRON["MKALIAS_NAME"] "="; plen = length(pfx) }
                $0 == b { inb = 1; next }
                $0 == e { inb = 0 }
                inb && substr($0, 1, plen) == pfx {
                    eq = index($0, "=")
                    print substr($0, eq + 2, length($0) - eq - 2)
                    exit
                }
            ' "$file")
            oldvalue=${oldvalue//"'\\''"/"'"}
        fi
    fi

    [ -n "$new" ] && { _mkalias_check_collision "$name" || return 1; }

    # Rewrite the managed block: replace the matching line, or insert before END
    # NOTE: `new` goes through the environment, not `awk -v`. awk applies
    # backslash escape processing to -v assignments, which both mangles
    # values containing \e and breaks the \' escaping that (qq) emits.
    tmp="${file}.mkalias.$$"
    MKALIAS_NEW="$new" MKALIAS_NAME="$name" awk -v b="$begin" -v e="$end" '
        BEGIN { new = ENVIRON["MKALIAS_NEW"]; pfx = "alias " ENVIRON["MKALIAS_NAME"] "="; plen = length(pfx) }
        $0 == b { print; inb = 1; n = 0; next }
        $0 == e {
            if (inb && new != "") rows[n++] = new
            for (i = 1; i < n; i++) {
                v = rows[i]
                for (j = i - 1; j >= 0 && rows[j] > v; j--) rows[j + 1] = rows[j]
                rows[j + 1] = v
            }
            for (i = 0; i < n; i++) print rows[i]
            inb = 0
        }
        inb && substr($0, 1, plen) == pfx { next }
        inb && /^alias / { rows[n++] = $0; next }
        { print }
    ' "$file" > "$tmp" || { rm -f "$tmp"; echo "Error: could not rewrite $file"; return 1; }

    if [ ! -s "$tmp" ]; then
        rm -f "$tmp"
        print -u2 -r -- "${_MK_R}⚠${_MK_N}  refusing to write an empty ${_MK_D}${file/#$HOME/~}${_MK_N}"
        return 1
    fi

    mv "$tmp" "$file" || { rm -f "$tmp"; return 1; }

    # Apply to the running shell so it works immediately
    if [ -n "$new" ]; then
        builtin alias "${name}=${value}"
        if [ "$existed" = "1" ]; then
            print -r -- "${_MK_C}↻${_MK_N}  updated ${_MK_B}${name}${_MK_N} ${_MK_D}→ ${value}${_MK_N}"
        else
            print -r -- "${_MK_G}✓${_MK_N}  added ${_MK_B}${name}${_MK_N} ${_MK_D}→ ${value}${_MK_N}"
        fi
    else
        builtin unalias "$name" 2>/dev/null
        print -r -- "${_MK_R}✗${_MK_N}  removed ${_MK_B}${name}${_MK_N} ${_MK_D}→ ${oldvalue}${_MK_N}"
    fi
}

# Remove a managed alias. A thin wrapper over `mkalias --remove`, so that
# mkdir/rmdir muscle memory works in either direction.
rmalias() {
    _mkalias_colours
    if [ $# -eq 0 ]; then
        mkalias --title "Remove aliases" >&2
        return 1
    fi
    mkalias --remove "$@"
}
