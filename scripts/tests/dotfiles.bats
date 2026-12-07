#!/usr/bin/env bats

# Isolated tests for secret-scan.py, scan-configs.sh, dotfiles.sh, pre-commit,
# and rogue.sh. Every test runs inside a throwaway HOME + git repo — never
# touches the real user home or real dotfiles repository.

REAL_DOTFILES_ROOT="$(cd "$(dirname "$BATS_TEST_FILENAME")/../.." && pwd)"
REAL_SCRIPTS_DIR="$REAL_DOTFILES_ROOT/scripts"

# Load-time fuse so a test cannot accidentally hit real $HOME
: "${BATS_FILE_TMPDIR:=$(mktemp -d)}"
export HOME="$BATS_FILE_TMPDIR/fuse-home"
export DOTFILES_DIR="$BATS_FILE_TMPDIR/fuse-dotfiles"
export DOTFILES_STATE_DIR="$BATS_FILE_TMPDIR/fuse-state"

setup() {
    TEST_ROOT="$(mktemp -d)"
    export HOME="$TEST_ROOT/home"
    export DOTFILES_DIR="$TEST_ROOT/dotfiles"
    export DOTFILES_STATE_DIR="$TEST_ROOT/state"

    mkdir -p "$HOME/.config" "$DOTFILES_DIR/stow" "$DOTFILES_DIR/scripts/patterns" "$DOTFILES_DIR/scripts/lib" "$DOTFILES_STATE_DIR"

    # Copy scripts & patterns into isolated repo so ignore.txt edits stay throwaway
    cp "$REAL_SCRIPTS_DIR/dotfiles.sh" "$DOTFILES_DIR/scripts/"
    cp "$REAL_SCRIPTS_DIR/scan-configs.sh" "$DOTFILES_DIR/scripts/"
    cp "$REAL_SCRIPTS_DIR/pre-commit" "$DOTFILES_DIR/scripts/"
    cp "$REAL_SCRIPTS_DIR/rogue.sh" "$DOTFILES_DIR/scripts/"
    cp "$REAL_SCRIPTS_DIR/lib/secret-scan.py" "$DOTFILES_DIR/scripts/lib/"
    cp "$REAL_SCRIPTS_DIR/lib/dotfiles-scan.py" "$DOTFILES_DIR/scripts/lib/"
    cp "$REAL_SCRIPTS_DIR/lib/dotfiles-core.py" "$DOTFILES_DIR/scripts/lib/"
    cp "$REAL_SCRIPTS_DIR/lib/dotfiles-preview.sh" "$DOTFILES_DIR/scripts/lib/"
    cp "$REAL_SCRIPTS_DIR/lib/commit-schema.json" "$DOTFILES_DIR/scripts/lib/"
    cp "$REAL_SCRIPTS_DIR/patterns/"*.txt "$DOTFILES_DIR/scripts/patterns/"
    chmod +x "$DOTFILES_DIR/scripts/"*.sh "$DOTFILES_DIR/scripts/pre-commit" "$DOTFILES_DIR/scripts/lib/"*

    # Initialize isolated git repo with pre-commit hook installed
    git -C "$DOTFILES_DIR" init -q
    git -C "$DOTFILES_DIR" config user.name "Test User"
    git -C "$DOTFILES_DIR" config user.email "test@example.com"
    cp "$DOTFILES_DIR/scripts/pre-commit" "$DOTFILES_DIR/.git/hooks/pre-commit"
    chmod +x "$DOTFILES_DIR/.git/hooks/pre-commit"

    # Seed baseline tracked files
    mkdir -p "$DOTFILES_DIR/stow/ssh/.ssh/keys" "$DOTFILES_DIR/stow/zsh/.config/zsh" "$DOTFILES_DIR/stow/opencode/.config/opencode"
    printf 'Host alpha\n  HostName 10.0.0.1\n' > "$DOTFILES_DIR/stow/ssh/.ssh/config"
    printf '# functions\n' > "$DOTFILES_DIR/stow/zsh/.config/zsh/functions.zsh"
    printf "alias ll='eza -lah'\n" > "$DOTFILES_DIR/stow/zsh/.config/zsh/zshrc"
    printf 'export PATH="$PATH"\n' > "$DOTFILES_DIR/stow/zsh/.zshrc"
    printf '{"$schema":"https://opencode.ai/config.json"}\n' > "$DOTFILES_DIR/stow/opencode/.config/opencode/opencode.jsonc"
    printf '.env\n.DS_Store\n*.log\n' > "$DOTFILES_DIR/.gitignore"

    git -C "$DOTFILES_DIR" add -A
    git -C "$DOTFILES_DIR" commit -q --no-verify -m "chore: initial fixture"
}

teardown() {
    [ -n "$TEST_ROOT" ] && [ -d "$TEST_ROOT" ] && rm -rf "$TEST_ROOT"
}

# ── Secret Scanner & Pre-Commit ──────────────────────────────────────────────

@test "secret-scan catches JSON Cloudflare oauth and refresh tokens without echoing token values" {
    mkdir -p "$HOME/.config/cf-test"
    local tok="cfoat_TESTFAKE1234567890abcdefghij.KLMNOPQRST1234567890"
    printf '{\n  "oauth_token": "%s"\n}\n' "$tok" > "$HOME/.config/cf-test/default.json"

    run python3 "$DOTFILES_DIR/scripts/lib/secret-scan.py" check "$HOME/.config/cf-test/default.json"
    [ "$status" -eq 1 ]
    [[ "$output" == *"cloudflare oauth token"* ]]
    [[ "$output" != *"$tok"* ]]
}

@test "secret-scan catches unquoted API keys in .env and normal files" {
    mkdir -p "$HOME/.config/engram"
    printf 'TYPESAFE_API_KEY=apikey_1234567890abcdef1234567890abcdef\n' > "$HOME/.config/engram/keys.conf"

    run python3 "$DOTFILES_DIR/scripts/lib/secret-scan.py" check "$HOME/.config/engram/keys.conf"
    [ "$status" -eq 1 ]
    [[ "$output" == *"api key token"* ]]
}

@test "secret-scan allows 1Password references and ordinary configs" {
    mkdir -p "$HOME/.config/safeapp"
    cat > "$HOME/.config/safeapp/config.toml" <<'EOF'
api_key = "op://Private/Service/credential"
allow-scripts = "workerd"
theme = "dark"
EOF

    run python3 "$DOTFILES_DIR/scripts/lib/secret-scan.py" check "$HOME/.config/safeapp/config.toml"
    [ "$status" -eq 0 ]
}

@test "pre-commit blocks staged JSON OAuth token and .DS_Store in stow/" {
    mkdir -p "$DOTFILES_DIR/stow/bad/.config/bad"
    printf '{"refresh_token": "cfort_1234567890abcdefghijklmnop.1234567890"}\n' > "$DOTFILES_DIR/stow/bad/.config/bad/default.json"
    git -C "$DOTFILES_DIR" add stow/bad/.config/bad/default.json

    run git -C "$DOTFILES_DIR" commit -m "chore: bad secret"
    [ "$status" -ne 0 ]
    [[ "$output" == *"Secrets or credentials detected"* ]]
}

@test "pre-commit passes on clean config commit" {
    mkdir -p "$DOTFILES_DIR/stow/rex/.config/rex"
    printf 'rex.bind("ctrl+a>r", "client.config.reload")\n' > "$DOTFILES_DIR/stow/rex/.config/rex/init.lua"
    git -C "$DOTFILES_DIR" add stow/rex/.config/rex/init.lua

    run git -C "$DOTFILES_DIR" commit -m "chore(dotfiles): adopt rex (init.lua)"
    [ "$status" -eq 0 ]
}

# ── Content-Aware Scanner ────────────────────────────────────────────────────

@test "scan auto-suppresses noise, empty files, .DS_Store, and secret-only directories" {
    # Noise-only dir
    mkdir -p "$HOME/.config/noisyapp/logs"
    printf 'debug log\n' > "$HOME/.config/noisyapp/logs/app.log"
    printf '{"anonymousId":"abc"}\n' > "$HOME/.config/noisyapp/telemetry.json"
    # Empty config dir
    mkdir -p "$HOME/.config/emptyapp"
    : > "$HOME/.config/emptyapp/config.toml"
    # Secret-only dir with harmless name (caught by content scan)
    mkdir -p "$HOME/.config/authapp"
    printf '{"oauth_token": "cfoat_1234567890abcdefghijklmnop.1234567890"}\n' > "$HOME/.config/authapp/default.json"
    # Top-level sensitive-named dir (excluded by sensitive.txt)
    mkdir -p "$HOME/.config/tokenapp"
    printf 'hello\n' > "$HOME/.config/tokenapp/config.toml"
    # .DS_Store directly inside .config
    printf 'junk\n' > "$HOME/.config/.DS_Store"
    # Genuine config dir
    mkdir -p "$HOME/.config/rex"
    printf 'rex.bind("ctrl+a>r", "client.config.reload")\n' > "$HOME/.config/rex/init.lua"

    run "$DOTFILES_DIR/scripts/scan-configs.sh" --json
    [ "$status" -eq 0 ]

    local actionable
    actionable=$(echo "$output" | python3 -c 'import json,sys; d=json.load(sys.stdin); print(",".join(c["rel_path"] for c in d["candidates"]))')
    [ "$actionable" = ".config/rex" ]

    local suppressed
    suppressed=$(echo "$output" | python3 -c 'import json,sys; d=json.load(sys.stdin); print(",".join(sorted(s["rel_path"] for s in d["suppressed"])))')
    [[ "$suppressed" == *".config/noisyapp"* ]]
    [[ "$suppressed" == *".config/emptyapp"* ]]
    [[ "$suppressed" == *".config/authapp"* ]]
}

@test "scan flags mixed dir with safe config and blocked secret" {
    mkdir -p "$HOME/.config/mixtest"
    printf '#!/bin/sh\necho ok\n' > "$HOME/.config/mixtest/native-host"
    printf 'API_KEY=apikey_1234567890abcdef1234567890abcdef\n' > "$HOME/.config/mixtest/.env"

    run "$DOTFILES_DIR/scripts/scan-configs.sh"
    [ "$status" -eq 0 ]
    [[ "$output" == *".config/mixtest"* ]]
    [[ "$output" == *"secret"* ]]
    [[ "$output" == *"native-host"* ]]
    [[ "$output" != *"apikey_1234567890"* ]]
}

@test "scan respects snooze and ignore" {
    mkdir -p "$HOME/.config/app1" "$HOME/.config/app2"
    printf 'a = 1\n' > "$HOME/.config/app1/config.toml"
    printf 'b = 2\n' > "$HOME/.config/app2/config.toml"

    run "$DOTFILES_DIR/scripts/dotfiles.sh" snooze .config/app1 7
    [ "$status" -eq 0 ]
    run "$DOTFILES_DIR/scripts/dotfiles.sh" ignore .config/app2
    [ "$status" -eq 0 ]

    run "$DOTFILES_DIR/scripts/scan-configs.sh" --json
    [ "$status" -eq 0 ]
    local count
    count=$(echo "$output" | python3 -c 'import json,sys; print(len(json.load(sys.stdin)["candidates"]))')
    [ "$count" -eq 0 ]
}

# ── Adopt & Unadopt ──────────────────────────────────────────────────────────

@test "adopt uses --no-folding and leaves secrets and noise untouched in ~" {
    mkdir -p "$HOME/.config/mixedapp/logs"
    printf 'theme = "nord"\n' > "$HOME/.config/mixedapp/config.toml"
    printf 'API_KEY=apikey_1234567890abcdef1234567890abcdef\n' > "$HOME/.config/mixedapp/.env"
    printf 'log line\n' > "$HOME/.config/mixedapp/logs/run.log"

    run "$DOTFILES_DIR/scripts/dotfiles.sh" adopt "$HOME/.config/mixedapp"
    [ "$status" -eq 0 ]

    # Real directory stays in ~/.config/mixedapp (NOT a folded symlink)
    [ -d "$HOME/.config/mixedapp" ]
    [ ! -L "$HOME/.config/mixedapp" ]
    # Config file is symlinked into stow
    [ -L "$HOME/.config/mixedapp/config.toml" ]
    [ -f "$DOTFILES_DIR/stow/mixedapp/.config/mixedapp/config.toml" ]
    # Secret and noise NEVER entered stow/
    [ -f "$HOME/.config/mixedapp/.env" ]
    [ ! -e "$DOTFILES_DIR/stow/mixedapp/.config/mixedapp/.env" ]
    [ ! -e "$DOTFILES_DIR/stow/mixedapp/.config/mixedapp/logs" ]

    # Re-running adopt is idempotent
    run "$DOTFILES_DIR/scripts/dotfiles.sh" adopt "$HOME/.config/mixedapp"
    [ "$status" -eq 0 ]
    [[ "$output" == *"already managed"* ]]

    # Scanner now sees mixedapp as managed by stow
    run "$DOTFILES_DIR/scripts/scan-configs.sh" --json
    [ "$status" -eq 0 ]
    [[ "$output" != *'"rel_path": ".config/mixedapp"'* ]]
}

@test "adopt strips leading dot from package name and refuses direct secret file" {
    mkdir -p "$HOME/.config/.dottool"
    printf 'opt = true\n' > "$HOME/.config/.dottool/config.toml"

    run "$DOTFILES_DIR/scripts/dotfiles.sh" adopt "$HOME/.config/.dottool"
    [ "$status" -eq 0 ]
    [ -d "$DOTFILES_DIR/stow/dottool" ]
    [ ! -d "$DOTFILES_DIR/stow/.dottool" ]

    printf 'API_KEY=apikey_1234567890abcdef1234567890abcdef\n' > "$HOME/.config/secret.env"
    run "$DOTFILES_DIR/scripts/dotfiles.sh" adopt "$HOME/.config/secret.env"
    [ "$status" -eq 1 ]
    [[ "$output" == *"refused"* ]]
}

@test "unadopt restores both --no-folding and legacy folded symlinks cleanly" {
    # Case 1: --no-folding adopted package
    mkdir -p "$HOME/.config/rex"
    printf 'rex.bind("a","b")\n' > "$HOME/.config/rex/init.lua"
    run "$DOTFILES_DIR/scripts/dotfiles.sh" adopt "$HOME/.config/rex"
    [ "$status" -eq 0 ]

    run "$DOTFILES_DIR/scripts/dotfiles.sh" unadopt rex --ignore
    [ "$status" -eq 0 ]
    [ -f "$HOME/.config/rex/init.lua" ]
    [ ! -L "$HOME/.config/rex/init.lua" ]
    [ ! -d "$DOTFILES_DIR/stow/rex" ]
    grep -qx '.config/rex' "$DOTFILES_DIR/scripts/patterns/ignore.txt"

    # Case 2: legacy folded directory symlink
    mkdir -p "$DOTFILES_DIR/stow/legacy/.config/legacy"
    printf 'hello\n' > "$DOTFILES_DIR/stow/legacy/.config/legacy/conf.ini"
    ln -s "$DOTFILES_DIR/stow/legacy/.config/legacy" "$HOME/.config/legacy"

    run "$DOTFILES_DIR/scripts/dotfiles.sh" unadopt legacy
    [ "$status" -eq 0 ]
    [ -d "$HOME/.config/legacy" ]
    [ ! -L "$HOME/.config/legacy" ]
    [ -f "$HOME/.config/legacy/conf.ini" ]
    [ ! -d "$DOTFILES_DIR/stow/legacy" ]
}

@test "unadopt refuses git-tracked packages without --force" {
    run "$DOTFILES_DIR/scripts/dotfiles.sh" unadopt ssh
    [ "$status" -eq 1 ]
    [[ "$output" == *"already tracked in git"* ]]
}

# ── Review, Dashboard & Nudge ────────────────────────────────────────────────

@test "review groups untracked files under existing packages without creating fake nested packages" {
    # Add untracked pub key inside tracked ssh package
    printf 'ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAItest box\n' > "$DOTFILES_DIR/stow/ssh/.ssh/keys/box.pub"
    printf '\nHost box\n  HostName 10.0.0.2\n' >> "$DOTFILES_DIR/stow/ssh/.ssh/config"

    # Add nested untracked skill dir + backup file inside tracked opencode package
    mkdir -p "$DOTFILES_DIR/stow/opencode/.config/opencode/skills/demo"
    printf '# skill\n' > "$DOTFILES_DIR/stow/opencode/.config/opencode/skills/demo/SKILL.md"
    printf '{}\n' > "$DOTFILES_DIR/stow/opencode/.config/opencode/opencode.jsonc.rea.backup"

    # Edit both zshrc files (must not duplicate "update zshrc, update zshrc")
    printf "alias buu='brew update && brew upgrade'\n" >> "$DOTFILES_DIR/stow/zsh/.config/zsh/zshrc"
    printf '\n\n' >> "$DOTFILES_DIR/stow/zsh/.zshrc"

    run "$DOTFILES_DIR/scripts/dotfiles.sh" review --dry-run --skip-scan
    [ "$status" -eq 0 ]
    [[ "$output" == *"feat(ssh): add box key, add box host"* ]]
    [[ "$output" == *"chore(opencode): add opencode.jsonc.rea.backup, add SKILL.md"* ]]
    [[ "$output" != *"adopt opencode/.config/opencode/skills"* ]]
    [[ "$output" == *"backup file"* ]]
    [[ "$output" == *"add buu alias"* ]]
    [[ "$output" != *"update zshrc, update zshrc"* ]]
}

@test "smart heuristics summarize MCP additions and Markdown headings, and combined commit works" {
    # Modify opencode.jsonc with an MCP server addition
    cat > "$DOTFILES_DIR/stow/opencode/.config/opencode/opencode.jsonc" <<'EOF'
{
  "$schema": "https://opencode.ai/config.json",
  "mcp": {
    "engram": { "type": "local" }
  }
}
EOF
    # Modify a markdown doc with new headings
    mkdir -p "$DOTFILES_DIR/stow/claude/.claude"
    printf '# Rules\n' > "$DOTFILES_DIR/stow/claude/.claude/CLAUDE.md"
    git -C "$DOTFILES_DIR" add stow/claude/.claude/CLAUDE.md
    git -C "$DOTFILES_DIR" commit -q --no-verify -m "chore: seed claude"
    printf '\n## Interface Copy\n\nKeep it clean.\n' >> "$DOTFILES_DIR/stow/claude/.claude/CLAUDE.md"

    run "$DOTFILES_DIR/scripts/dotfiles.sh" review --dry-run --skip-scan
    [ "$status" -eq 0 ]
    [[ "$output" == *"chore(opencode): add engram mcp"* ]]
    [[ "$output" == *"chore(claude): update CLAUDE.md (Interface Copy)"* ]]

    # Test combined commit helper with AI disabled (verifies fallback + single commit)
    DOTFILES_AI_PROVIDER=off run python3 - "$DOTFILES_DIR" <<'PYEOF'
import importlib.util, sys
from pathlib import Path
repo = Path(sys.argv[1])
spec = importlib.util.spec_from_file_location("dc", repo / "scripts/lib/dotfiles-core.py")
dc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(dc)
groups = dc.collect_changes(repo)
prov, msg = dc.ai_generate_commit_message(groups, repo)
assert prov == ""
assert "opencode" in msg and "claude" in msg
rc = dc._commit_combined(groups, msg, repo, dc.Style(False), no_push=True, non_interactive=True)
assert rc == 0
PYEOF
    [ "$status" -eq 0 ]
    [ -z "$(git -C "$DOTFILES_DIR" status --porcelain)" ]
}

@test "Apple FM structured commit enforces Conventional Commits, imperative mood, and 72-char wrap" {
    # Mock /usr/bin/fm returning past tense + trailing period + long body
    local fake_fm="$TEST_ROOT/fake-fm"
    cat > "$fake_fm" <<'EOF'
#!/usr/bin/env bash
cat >/dev/null
cat <<'JSON'
{"type":"feat","scope":"stow","subject":"Added engram and rea MCP servers and CLI prefs.","body":"Configures local engram and rea MCP servers inside opencode.jsonc and adds user interface preferences in cli.json for terminal readability."}
JSON
EOF
    chmod +x "$fake_fm"

    printf '{\n  "mcp": {"engram": {}}\n}\n' > "$DOTFILES_DIR/stow/opencode/.config/opencode/opencode.jsonc"
    printf '{"animations": true}\n' > "$DOTFILES_DIR/stow/opencode/.config/opencode/cli.json"

    DOTFILES_FM_BIN="$fake_fm" DOTFILES_AI_PROVIDER=auto run python3 - "$DOTFILES_DIR" <<'PYEOF'
import importlib.util, subprocess, sys
from pathlib import Path
repo = Path(sys.argv[1])
spec = importlib.util.spec_from_file_location("dc", repo / "scripts/lib/dotfiles-core.py")
dc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(dc)

groups = dc.collect_changes(repo)
assert len(groups) == 1
prov, msg = dc.ai_generate_commit_message(groups, repo)
assert prov == "apple-fm", f"expected apple-fm, got {prov}"
lines = msg.splitlines()
# Subject: locked to opencode scope, imperative 'add', no trailing period, <= 72 chars
assert lines[0] == "feat(opencode): add engram and rea MCP servers and CLI prefs", lines[0]
assert len(lines[0]) <= 72
assert lines[1] == ""
assert all(len(ln) <= 72 for ln in lines[2:]), lines[2:]

# Commit multi-line message via _commit_combined and verify git log preserves body
rc = dc._commit_combined(groups, msg, repo, dc.Style(False), no_push=True, non_interactive=True)
assert rc == 0
logged = subprocess.check_output(["git", "-C", str(repo), "log", "-1", "--format=%B"], text=True).strip()
assert logged == msg

# Verify redundant scope=type collapses (docs(docs): -> docs:)
assert dc.format_conventional_commit("docs", "docs", "Add guide.") == "docs: add guide"

# Verify _compact_diff preserves '+' lines even after 40 '-' lines in a large hunk
big_diff = "@@ -1,40 +1,42 @@\n" + "".join(f"-old_line_{i}\n" for i in range(40)) + "+import logging\n+logger = logging.getLogger()\n"
compact = dc._compact_diff(big_diff, 400)
assert "stats: +2 / -40 lines" in compact
assert "+import logging" in compact
PYEOF
    [ "$status" -eq 0 ]
}

@test "review --yes blocks packages containing secrets and commits clean ones" {
    mkdir -p "$DOTFILES_DIR/stow/leak/.config/leak"
    printf '{"oauth_token": "cfoat_1234567890abcdefghijklmnop.1234567890"}\n' > "$DOTFILES_DIR/stow/leak/.config/leak/default.json"

    run "$DOTFILES_DIR/scripts/dotfiles.sh" review --skip-scan --yes --no-push
    [ "$status" -eq 1 ]
    [[ "$output" == *"secrets detected"* ]]

    # Remove leak, add clean package, verify non-interactive commit succeeds
    rm -rf "$DOTFILES_DIR/stow/leak"
    mkdir -p "$DOTFILES_DIR/stow/rex/.config/rex"
    printf 'rex.bind("a", "b")\n' > "$DOTFILES_DIR/stow/rex/.config/rex/init.lua"

    run "$DOTFILES_DIR/scripts/dotfiles.sh" review --skip-scan --yes --no-push
    [ "$status" -eq 0 ]
    [[ "$output" == *"adopt rex (init.lua)"* ]]

    local log_subj
    log_subj=$(git -C "$DOTFILES_DIR" log -1 --format=%s)
    [ "$log_subj" = "chore(dotfiles): adopt rex (init.lua)" ]
}

@test "plain review stays in loop after diff and supports unadopt + commit" {
    mkdir -p "$DOTFILES_DIR/stow/badpkg/.config/badpkg"
    printf 'x = 1\n' > "$DOTFILES_DIR/stow/badpkg/.config/badpkg/conf.toml"
    mkdir -p "$DOTFILES_DIR/stow/goodpkg/.config/goodpkg"
    printf 'y = 2\n' > "$DOTFILES_DIR/stow/goodpkg/.config/goodpkg/conf.toml"

    # Sequence: d 1 (view diff), u 1 (unadopt badpkg), c (commit remaining goodpkg)
    run bash -c 'printf "d 1\nu 1\nc\n" | "$DOTFILES_DIR/scripts/dotfiles.sh" review --plain --skip-scan --no-push'
    [ "$status" -eq 0 ]
    [[ "$output" == *"unadopted 'badpkg'"* ]]
    [[ "$output" == *"adopt goodpkg (conf.toml)"* ]]
    [ ! -d "$DOTFILES_DIR/stow/badpkg" ]
    [ -f "$HOME/.config/badpkg/conf.toml" ]
}

@test "bare dotfiles is read-only dashboard and nudge counts packages not raw files" {
    mkdir -p "$DOTFILES_DIR/stow/opencode/.config/opencode/extra"
    printf '1\n' > "$DOTFILES_DIR/stow/opencode/.config/opencode/extra/a.txt"
    printf '2\n' > "$DOTFILES_DIR/stow/opencode/.config/opencode/extra/b.txt"
    printf '3\n' > "$DOTFILES_DIR/stow/opencode/.config/opencode/extra/c.txt"

    run "$DOTFILES_DIR/scripts/dotfiles.sh"
    [ "$status" -eq 0 ]
    [[ "$output" == *"REPO"* ]]
    [[ "$output" == *"CANDIDATES"* ]]
    [[ "$output" == *"PACKAGES"* ]]

    run "$DOTFILES_DIR/scripts/dotfiles.sh" nudge
    [ "$status" -eq 0 ]
    [[ "$output" == *"1 package pending"* ]]
}

@test "unified TUI renders candidates and packages together and supports in-place ignore, snooze, and clean" {
    # Mixed candidate with safe config + secret
    mkdir -p "$HOME/.config/mixtest"
    printf '#!/bin/sh\necho ok\n' > "$HOME/.config/mixtest/native-host"
    printf 'API_KEY=apikey_1234567890abcdef1234567890abcdef\n' > "$HOME/.config/mixtest/.env"

    # Second candidate to snooze
    mkdir -p "$HOME/.config/demoapp"
    printf 'mode = "fast"\n' > "$HOME/.config/demoapp/config.toml"

    # Existing tracked package with an untracked backup noise file
    printf '{}\n' > "$DOTFILES_DIR/stow/opencode/.config/opencode/opencode.jsonc.rea.backup"

    local state_file="$TEST_ROOT/tui-state.json"
    python3 - "$state_file" <<'PYEOF'
import json, os, sys
from pathlib import Path
Path(sys.argv[1]).write_text(json.dumps({
    "home": os.environ["HOME"],
    "dotfiles_dir": os.environ["DOTFILES_DIR"],
    "state_dir": os.environ["DOTFILES_STATE_DIR"],
    "skip_scan": False,
    "pkg_filter": [],
    "messages": {},
    "notice": "",
    "items": [],
}))
PYEOF

    # 1. List contains both candidates (cand:...) and warned package (warn:stow:opencode)
    run python3 "$DOTFILES_DIR/scripts/lib/dotfiles-core.py" _tui-list "$state_file"
    [ "$status" -eq 0 ]
    [[ "$output" == *"cand:.config/mixtest"* ]]
    [[ "$output" == *"cand:.config/demoapp"* ]]
    [[ "$output" == *"warn:stow:opencode"* ]]

    # 2. Preview shows safe file contents and single-word secret tag, never raw token
    run bash "$DOTFILES_DIR/scripts/lib/dotfiles-preview.sh" "$state_file" "cand:.config/mixtest"
    [ "$status" -eq 0 ]
    local plain_preview
    plain_preview=$(printf '%s' "$output" | sed $'s/\x1b\\[[0-9;]*m//g')
    [[ "$plain_preview" == *"native-host"* ]]
    [[ "$plain_preview" == *"echo ok"* ]]
    [[ "$plain_preview" == *"secret"* ]]
    [[ "$plain_preview" != *"apikey_1234567890"* ]]

    # 3. In-place ignore removes .config/mixtest and updates header
    run python3 "$DOTFILES_DIR/scripts/lib/dotfiles-core.py" _tui-action ignore "$state_file" "cand:.config/mixtest"
    [ "$status" -eq 0 ]
    grep -qx '.config/mixtest' "$DOTFILES_DIR/scripts/patterns/ignore.txt"

    run python3 "$DOTFILES_DIR/scripts/lib/dotfiles-core.py" _tui-header "$state_file"
    [ "$status" -eq 0 ]
    [[ "$output" == *"ignored ~/.config/mixtest"* ]]

    # 4. In-place snooze hides .config/demoapp
    run python3 "$DOTFILES_DIR/scripts/lib/dotfiles-core.py" _tui-action snooze "$state_file" "cand:.config/demoapp"
    [ "$status" -eq 0 ]
    run python3 "$DOTFILES_DIR/scripts/lib/dotfiles-core.py" _tui-list "$state_file"
    [ "$status" -eq 0 ]
    [[ "$output" != *"cand:.config/demoapp"* ]]

    # 5. In-place clean deletes untracked backup noise file
    run bash -c 'printf "y\n" | python3 "$DOTFILES_DIR/scripts/lib/dotfiles-core.py" _tui-action clean "$1" "warn:stow:opencode"' _ "$state_file"
    [ "$status" -eq 0 ]
    [ ! -e "$DOTFILES_DIR/stow/opencode/.config/opencode/opencode.jsonc.rea.backup" ]
}

@test "unadopt --force classifies removed package as untrack and isolates commits with --only" {
    # Track a package, then force-unadopt it
    mkdir -p "$DOTFILES_DIR/stow/junk/.config/junk"
    printf 'stamp\n' > "$DOTFILES_DIR/stow/junk/.config/junk/dau-stamp"
    git -C "$DOTFILES_DIR" add stow/junk
    git -C "$DOTFILES_DIR" commit -q --no-verify -m "chore: add junk"

    run "$DOTFILES_DIR/scripts/dotfiles.sh" unadopt junk --force
    [ "$status" -eq 0 ]

    # Also modify ssh so we can test committing ONLY ssh without pulling in junk's staged deletion
    printf '\nHost testbox\n  HostName 10.0.0.9\n' >> "$DOTFILES_DIR/stow/ssh/.ssh/config"

    run "$DOTFILES_DIR/scripts/dotfiles.sh" review --dry-run --skip-scan
    [ "$status" -eq 0 ]
    [[ "$output" == *"chore(dotfiles): untrack junk"* ]]
    [[ "$output" != *"adopt junk"* ]]

    # Commit ONLY ssh — junk deletion must stay pending!
    run "$DOTFILES_DIR/scripts/dotfiles.sh" review --pkg ssh --yes --no-push
    [ "$status" -eq 0 ]

    run "$DOTFILES_DIR/scripts/dotfiles.sh" review --dry-run --skip-scan
    [ "$status" -eq 0 ]
    [[ "$output" == *"chore(dotfiles): untrack junk"* ]]
}

# ── Rogue Reference ──────────────────────────────────────────────────────────

@test "rogue bare output is compact and categories stay accurate" {
    run "$DOTFILES_DIR/scripts/rogue.sh"
    [ "$status" -eq 0 ]
    local line_count
    line_count=$(echo "$output" | wc -l | tr -d ' ')
    [ "$line_count" -lt 30 ]
    [[ "$output" == *"ROGUE"* ]]

    run "$DOTFILES_DIR/scripts/rogue.sh" dotfiles
    [ "$status" -eq 0 ]
    [[ "$output" == *"dotfiles adopt"* ]]
    [[ "$output" == *"dotfiles unadopt"* ]]

    run "$DOTFILES_DIR/scripts/rogue.sh" system
    [ "$status" -eq 0 ]
    [[ "$output" == *"mkalias"* ]]
    [[ "$output" == *"rmalias"* ]]

    run "$DOTFILES_DIR/scripts/rogue.sh" transfer
    [ "$status" -eq 0 ]
    [[ "$output" == *"tv shows"* ]]
}

@test "multi-file and combined diff context ranks by impact and covers all areas" {
    # 1. Multi-file single group: tiny alphabetical tweak + large newly added CLI script
    printf '#!/usr/bin/env bash\necho old\n' > "$DOTFILES_DIR/scripts/a-small.sh"
    git -C "$DOTFILES_DIR" add scripts/a-small.sh
    git -C "$DOTFILES_DIR" commit -q --no-verify -m "chore: seed small script"
    printf '#!/usr/bin/env bash\necho updated\n' > "$DOTFILES_DIR/scripts/a-small.sh"

    python3 - "$DOTFILES_DIR/scripts/z-new-cli.py" <<'PYEOF'
import sys
from pathlib import Path
lines = ['#!/usr/bin/env python3', '"""Unified dotfiles CLI engine."""']
lines += [f"import mod_{i}" for i in range(10)]
lines += ["def run_review():", "    return 'unified review loop'"]
lines += [f"def helper_{i}(): return {i}" for i in range(120)]
Path(sys.argv[1]).write_text("\n".join(lines) + "\n", encoding="utf-8")
PYEOF

    # 2. Five more packages (including tiny alphabetical 'aaa' and larger 'zzz')
    mkdir -p "$DOTFILES_DIR/stow/aaa/.config/aaa" \
             "$DOTFILES_DIR/stow/bbb/.config/bbb" \
             "$DOTFILES_DIR/stow/ccc/.config/ccc" \
             "$DOTFILES_DIR/stow/ddd/.config/ddd" \
             "$DOTFILES_DIR/stow/zzz/.config/zzz"
    printf 'flag=1\n' > "$DOTFILES_DIR/stow/aaa/.config/aaa/conf"
    printf 'opt=1\n' > "$DOTFILES_DIR/stow/bbb/.config/bbb/conf"
    printf 'opt=2\n' > "$DOTFILES_DIR/stow/ccc/.config/ccc/conf"
    printf 'opt=3\n' > "$DOTFILES_DIR/stow/ddd/.config/ddd/conf"
    python3 -c 'print("\n".join(f"setting_{i} = {i}" for i in range(60)))' > "$DOTFILES_DIR/stow/zzz/.config/zzz/conf"

    local fake_fm="$TEST_ROOT/fake-fm-combined"
    cat > "$fake_fm" <<'EOF'
#!/usr/bin/env bash
cat >/dev/null
cat <<'JSON'
{"type":"feat","scope":"aaa","subject":"add unified dotfiles CLI and package configs","body":"Adds the dotfiles CLI engine in scripts and adopts aaa, bbb, ccc, ddd, and zzz configs."}
JSON
EOF
    chmod +x "$fake_fm"

    DOTFILES_FM_BIN="$fake_fm" DOTFILES_AI_PROVIDER=auto run python3 - "$DOTFILES_DIR" <<'PYEOF'
import importlib.util, sys
from pathlib import Path
repo = Path(sys.argv[1])
spec = importlib.util.spec_from_file_location("dc", repo / "scripts/lib/dotfiles-core.py")
dc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(dc)

groups = dc.collect_changes(repo)
by_name = {g["name"]: g for g in groups}

# Single multi-file group: z-new-cli.py (134 lines) must appear ahead of a-small.sh (2 lines), and skip excess imports
scripts_ctx = dc._build_diff_context([by_name["scripts"]], repo)
assert "Files by impact:" in scripts_ctx
assert scripts_ctx.index("z-new-cli.py") < scripts_ctx.index("a-small.sh"), scripts_ctx
assert "Unified dotfiles CLI engine" in scripts_ctx
assert "def run_review():" in scripts_ctx
assert "a-small.sh" in scripts_ctx

# Large combined commit (6 groups): ALL groups present, highest-churn ('scripts', then 'zzz') before tiny 'aaa'
all_ctx = dc._build_diff_context(groups, repo)
assert "COMBINED COMMIT across 6 areas" in all_ctx
for name in ("scripts", "aaa", "bbb", "ccc", "ddd", "zzz"):
    assert f"{name} [" in all_ctx, f"missing {name} in combined context:\n{all_ctx}"
assert all_ctx.index("scripts [") < all_ctx.index("zzz [") < all_ctx.index("aaa ["), all_ctx
assert "Key diff excerpts" not in all_ctx  # 4+ areas stay focused on full per-area summary

# Small combined commit (2 groups): includes balanced diff excerpts for BOTH groups
small_ctx = dc._build_diff_context([by_name["aaa"], by_name["zzz"]], repo)
assert "Key diff excerpts" in small_ctx
assert "--- zzz ---" in small_ctx and "--- aaa ---" in small_ctx

# Combined AI generation locks scope to 'dotfiles' even if model emits a single-package scope ('aaa')
prov, msg = dc.ai_generate_commit_message(groups, repo)
assert prov == "apple-fm"
assert msg.startswith("feat(dotfiles): "), msg

# Trimming drops dangling prepositions like 'across' and capitalizes prose body lines
trimmed = dc.format_conventional_commit(
    "feat", "dotfiles",
    "add core dotfiles CLI engine and secret scanning across dotfiles",
    "added CLI core and secret scanning.",
)
subj_line, _, body_line = trimmed.splitlines()
assert not subj_line.endswith(" across"), subj_line
assert body_line.startswith("Added CLI core"), body_line
PYEOF
    [ "$status" -eq 0 ]
}

@test "AI commit type 'test' is kept for files in a test folder and replaced when no test file changed" {
    mkdir -p "$DOTFILES_DIR/scripts/tests" "$DOTFILES_DIR/stow/aaa/.config/aaa"
    printf 'VALUE = 1\n' > "$DOTFILES_DIR/scripts/tests/helper.py"
    printf 'flag=1\n' > "$DOTFILES_DIR/stow/aaa/.config/aaa/conf"

    local fake_fm="$TEST_ROOT/fake-fm-test-type"
    cat > "$fake_fm" <<'EOF'
#!/usr/bin/env bash
cat >/dev/null
echo '{"type":"test","scope":"x","subject":"add shared values","body":""}'
EOF
    chmod +x "$fake_fm"

    DOTFILES_FM_BIN="$fake_fm" DOTFILES_AI_PROVIDER=auto run python3 - "$DOTFILES_DIR" <<'PYEOF'
import importlib.util, sys
from pathlib import Path
repo = Path(sys.argv[1])
spec = importlib.util.spec_from_file_location("dc", repo / "scripts/lib/dotfiles-core.py")
dc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(dc)

by_name = {g["name"]: g for g in dc.collect_changes(repo)}
assert [f["path"] for f in by_name["scripts"]["files"]] == ["scripts/tests/helper.py"], by_name["scripts"]["files"]

prov, msg = dc.ai_generate_commit_message([by_name["scripts"]], repo)
assert prov == "apple-fm" and msg.startswith("test(scripts): "), (prov, msg)

prov, msg = dc.ai_generate_commit_message([by_name["aaa"]], repo)
assert prov == "apple-fm" and msg.startswith("chore(aaa): "), (prov, msg)
PYEOF
    [ "$status" -eq 0 ]
}
