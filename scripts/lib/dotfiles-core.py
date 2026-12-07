#!/usr/bin/env python3
"""Core engine for the dotfiles CLI.

Handles:
  - Read-only dashboard (`status`) and lightweight shell startup `nudge`
  - Accurate git change collection (tracked + untracked inside stow + non-stow)
  - Commit message generation with deduplication
  - Safe file-level `adopt` (--no-folding) and reversible `unadopt`
  - Permanent `ignore` and time-bounded `snooze`
  - Unified zero-flicker `fzf --multi` TUI (`review`) managing new configs and
    pending repo changes in one workspace, with a clean auto-peeking `--plain`
    inline fallback
  - Package deployment status (`packages`) and safe `commit` / `push`

Stdlib only; uses `fzf`, `bat`, `less`, `stow`, `git` when available.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import termios
import textwrap
import time
import tty
from pathlib import Path
from typing import Any


def _load_sibling(name: str, filename: str):
    mod_path = Path(__file__).resolve().parent / filename
    spec = importlib.util.spec_from_file_location(name, mod_path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


secret_scan = _load_sibling("secret_scan", "secret-scan.py")
dotfiles_scan = _load_sibling("dotfiles_scan", "dotfiles-scan.py")

ADOPT_WARN_BYTES = 25 * 1024 * 1024
INLINE_PEEK_MAX_LINES = 6
INLINE_PEEK_MAX_BYTES = 2048


# ── Terminal / Colors ────────────────────────────────────────────────────────

class Style:
    def __init__(self, enabled: bool) -> None:
        self.enabled = enabled
        self.B = "\033[1m" if enabled else ""
        self.D = "\033[2m" if enabled else ""
        self.R = "\033[0;31m" if enabled else ""
        self.G = "\033[0;32m" if enabled else ""
        self.Y = "\033[1;33m" if enabled else ""
        self.C = "\033[0;36m" if enabled else ""
        self.N = "\033[0m" if enabled else ""


def env_paths() -> tuple[Path, Path, Path]:
    home = Path(os.environ.get("HOME", str(Path.home()))).expanduser()
    dotfiles_dir = Path(
        os.environ.get("DOTFILES_DIR", str(Path(__file__).resolve().parents[2]))
    ).expanduser()
    state_dir = Path(
        os.environ.get("DOTFILES_STATE_DIR", str(home / ".local" / "state" / "dotfiles"))
    ).expanduser()
    return home, dotfiles_dir, state_dir


def human_bytes(n: int) -> str:
    return dotfiles_scan.human_bytes(n)


def human_age(ts: int, now: int | None = None) -> str:
    now = now or int(time.time())
    diff = max(0, now - ts)
    if diff < 60:
        return "just now"
    if diff < 3600:
        return f"{diff // 60}m ago"
    if diff < 86400:
        return f"{diff // 3600}h ago"
    return f"{diff // 86400}d ago"


def truncate(text: str, width: int) -> str:
    if len(text) <= width:
        return text
    return text[: max(1, width - 1)] + "…"


def term_width(default: int = 90) -> int:
    try:
        return shutil.get_terminal_size((default, 24)).columns
    except OSError:
        return default


def read_single_key(prompt: str, *, echo_key: bool = False) -> str:
    sys.stdout.write(prompt)
    sys.stdout.flush()
    if not sys.stdin.isatty():
        line = sys.stdin.readline()
        return line[0] if line else ""
    fd = sys.stdin.fileno()
    old = termios.tcgetattr(fd)
    try:
        tty.setraw(fd)
        ch = sys.stdin.read(1)
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, old)
    if ch in ("\x03", "\x04"):
        sys.stdout.write("\n")
        return "\x03"
    if ch in ("\r", "\n"):
        if echo_key:
            sys.stdout.write("\n")
        return "\n"
    if echo_key:
        sys.stdout.write(ch + "\n")
    sys.stdout.flush()
    return ch


def clear_current_line() -> None:
    if sys.stdout.isatty():
        sys.stdout.write("\r\033[2K")
        sys.stdout.flush()


def run_git(dotfiles_dir: Path, *args: str, check: bool = False) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        ["git", "-C", str(dotfiles_dir), *args],
        capture_output=True,
        check=check,
    )


def git_rev_counts(dotfiles_dir: Path) -> tuple[int, int]:
    ahead = 0
    behind = 0
    r = run_git(dotfiles_dir, "rev-list", "--count", "@{u}..HEAD")
    if r.returncode == 0:
        try:
            ahead = int(r.stdout.decode().strip() or 0)
        except ValueError:
            pass
    r = run_git(dotfiles_dir, "rev-list", "--count", "HEAD..@{u}")
    if r.returncode == 0:
        try:
            behind = int(r.stdout.decode().strip() or 0)
        except ValueError:
            pass
    return ahead, behind


# ── Git Change Collection ────────────────────────────────────────────────────

def parse_porcelain_z(raw: bytes) -> list[tuple[str, str]]:
    """Parse `git status --porcelain=v1 -z -uall` output into (xy, path)."""
    entries: list[tuple[str, str]] = []
    tokens = raw.decode("utf-8", errors="replace").split("\0")
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        if not tok:
            i += 1
            continue
        xy = tok[:2]
        path = tok[3:]
        entries.append((xy, path))
        if xy[0] in ("R", "C") or xy[1] in ("R", "C"):
            i += 2
        else:
            i += 1
    return entries


def tracked_stow_packages(dotfiles_dir: Path) -> set[str]:
    pkgs: set[str] = set()
    for cmd in (
        ("ls-files", "-z", "--", "stow/"),
        ("ls-tree", "-z", "--name-only", "HEAD", "stow/"),
    ):
        r = run_git(dotfiles_dir, *cmd)
        if r.returncode != 0:
            continue
        for p in r.stdout.decode("utf-8", errors="replace").split("\0"):
            if p.startswith("stow/"):
                parts = p.split("/")
                if len(parts) >= 2 and parts[1]:
                    pkgs.add(parts[1])
    return pkgs


def collect_changes(dotfiles_dir: Path) -> list[dict[str, Any]]:
    """Collect all pending git changes grouped cleanly by stow package or repo area."""
    r = run_git(dotfiles_dir, "status", "--porcelain=v1", "-z", "-uall")
    if r.returncode != 0:
        return []

    raw_entries = parse_porcelain_z(r.stdout)
    if not raw_entries:
        return []

    tracked_pkgs = tracked_stow_packages(dotfiles_dir)
    grouped: dict[str, dict[str, Any]] = {}

    for xy, rel in raw_entries:
        rel = rel.rstrip("/")
        if not rel:
            continue

        if rel.startswith("stow/"):
            parts = rel.split("/")
            if len(parts) < 3:
                gid = "other:stow"
                kind = "other"
                name = "stow"
                rel_in_pkg = parts[-1]
            else:
                pkg = parts[1]
                kind = "modified" if pkg in tracked_pkgs else "new"
                gid = f"stow:{pkg}"
                name = pkg
                rel_in_pkg = "/".join(parts[2:])
        else:
            top = rel.split("/", 1)[0] if "/" in rel else "repo"
            gid = f"other:{top}"
            kind = "other"
            name = top
            rel_in_pkg = rel

        if gid not in grouped:
            grouped[gid] = {
                "id": gid,
                "name": name,
                "kind": kind,  # "modified" | "new" | "other"
                "files": [],
                "secret_issues": [],
                "warnings": [],
                "noise_files": [],
                "blocked": False,
                "total_bytes": 0,
                "message": "",
            }

        full = dotfiles_dir / rel
        is_deleted = "D" in xy and not full.exists()
        size = 0
        is_bin = False
        bin_reason = ""
        if not is_deleted and full.is_file():
            try:
                size = full.stat().st_size
            except OSError:
                size = 0
            is_bin, bin_reason = secret_scan.is_binary_file(full)

        if xy == "??":
            fstatus = "untracked"
        elif is_deleted:
            fstatus = "deleted"
        elif "A" in xy:
            fstatus = "added"
        elif "R" in xy:
            fstatus = "renamed"
        else:
            fstatus = "modified"

        grouped[gid]["files"].append({
            "path": rel,
            "rel_in_pkg": rel_in_pkg,
            "xy": xy,
            "status": fstatus,
            "size": size,
            "is_binary": is_bin,
            "bin_reason": bin_reason,
        })
        grouped[gid]["total_bytes"] += size

    groups: list[dict[str, Any]] = []
    for gid, g in grouped.items():
        non_deleted = [f["path"] for f in g["files"] if f["status"] != "deleted"]
        issues = secret_scan.check_repo_files(dotfiles_dir, non_deleted)
        g["secret_issues"] = issues
        g["blocked"] = len(issues) > 0

        warnings: list[str] = []
        noise_files: list[str] = []
        if g["kind"] in ("new", "modified") and g["name"].startswith("."):
            warnings.append(f"hidden package name '{g['name']}'")
        if g["total_bytes"] > ADOPT_WARN_BYTES:
            warnings.append(f"large ({human_bytes(g['total_bytes'])})")
        for f in g["files"]:
            fname = Path(f["path"]).name
            if fname == ".DS_Store":
                warnings.append(f".DS_Store ({f['rel_in_pkg']})")
                if f["status"] == "untracked":
                    noise_files.append(f["path"])
            elif f["is_binary"] and g["kind"] in ("new", "modified"):
                warnings.append(f"binary: {f['rel_in_pkg']} ({f['bin_reason']})")
                if f["status"] == "untracked":
                    noise_files.append(f["path"])
            elif g["kind"] in ("new", "modified") and f["status"] in ("untracked", "added"):
                noise = secret_scan._noise_reason(dotfiles_dir / f["path"], f["rel_in_pkg"])
                if noise and fname not in ("bun.lock", "package-lock.json"):
                    warnings.append(f"{noise}: {f['rel_in_pkg']}")
                    if f["status"] == "untracked":
                        noise_files.append(f["path"])
        g["warnings"] = warnings
        g["noise_files"] = noise_files
        g["message"] = generate_commit_message(g, dotfiles_dir)
        groups.append(g)

    order = {"modified": 0, "new": 1, "other": 2}
    groups.sort(key=lambda x: (order.get(x["kind"], 9), x["name"]))
    return groups


# ── Commit Message Generation ────────────────────────────────────────────────

def _git_diff_text(dotfiles_dir: Path, rel_path: str) -> str:
    r = run_git(dotfiles_dir, "diff", "--", rel_path)
    out = r.stdout.decode("utf-8", errors="replace") if r.returncode == 0 else ""
    if not out:
        r2 = run_git(dotfiles_dir, "diff", "--cached", "--", rel_path)
        out = r2.stdout.decode("utf-8", errors="replace") if r2.returncode == 0 else ""
    return out


def _describe_diff_verb(diff_text: str) -> str:
    adds = sum(1 for ln in diff_text.splitlines() if ln.startswith("+") and not ln.startswith("+++"))
    dels = sum(1 for ln in diff_text.splitlines() if ln.startswith("-") and not ln.startswith("---"))
    if adds > 10 and dels > 10:
        return "reorganise"
    if dels > adds:
        return "simplify"
    if adds > 0 and dels == 0:
        return "extend"
    return "update"


def short_subject(message: str) -> str:
    """Strip conventional prefix (`chore(pkg): `) and body for compact list columns."""
    first = message.splitlines()[0].strip() if message else ""
    m = re.match(r"^[a-z]+(?:\([^)]+\))?:\s*(.+)$", first)
    return m.group(1) if m else first


def commit_subject_line(message: str) -> str:
    return message.splitlines()[0].strip() if message else ""


def commit_body_lines(message: str) -> list[str]:
    lines = message.splitlines()
    if len(lines) <= 1:
        return []
    rest = "\n".join(lines[1:]).strip()
    return rest.splitlines() if rest else []


VALID_COMMIT_TYPES = (
    "feat", "fix", "chore", "docs", "refactor", "perf", "test", "style", "build", "ci"
)

_PAST_TO_IMPERATIVE = {
    "added": "add",
    "updated": "update",
    "removed": "remove",
    "deleted": "delete",
    "fixed": "fix",
    "changed": "change",
    "configured": "configure",
    "created": "create",
    "moved": "move",
    "renamed": "rename",
    "refactored": "refactor",
    "simplified": "simplify",
    "enabled": "enable",
    "disabled": "disable",
    "replaced": "replace",
    "migrated": "migrate",
    "cleaned": "clean",
    "improved": "improve",
    "introduced": "introduce",
    "switched": "switch",
    "dropped": "drop",
    "untracked": "untrack",
    "adopted": "adopt",
}

_ACRONYM_STARTS = ("SSH", "CLI", "TUI", "MCP", "API", "UI", "UX", "URL", "JSON", "YAML", "TOML", "HTML", "CSS", "DNS", "VPN", "GPG", "BATS", "PARAS")


def format_conventional_commit(
    commit_type: str,
    scope: str,
    subject: str,
    body: str = "",
    *,
    force_scope: str | None = None,
) -> str:
    """Normalize into strict Conventional Commits v1.0.0 + 72-char git best practices."""
    ctype = commit_type.strip().lower()
    if ctype not in VALID_COMMIT_TYPES:
        ctype = "chore"

    raw_scope = (force_scope or scope or "dotfiles").strip().lower()
    clean_scope = re.sub(r"[^a-z0-9._-]+", "-", raw_scope).strip("-.") or "dotfiles"

    subj = subject.strip().splitlines()[0].strip().strip("`\"'")
    # Strip accidental duplicate `<type>(<scope>): ` or meta-phrase inside subject
    subj = re.sub(r"^[a-z]+(?:\([^)]+\))?:\s*", "", subj)
    subj = re.sub(r"^(?:if applied,?\s*)?(?:this commit\s+)?(?:will\s+)?", "", subj, flags=re.IGNORECASE)
    subj = subj.rstrip(" .;:!")

    if subj:
        first_word, *rest_words = subj.split(" ", 1)
        low_first = first_word.lower()
        if low_first in _PAST_TO_IMPERATIVE:
            first_word = _PAST_TO_IMPERATIVE[low_first]
        elif not any(first_word.startswith(ac) for ac in _ACRONYM_STARTS):
            first_word = first_word[0].lower() + first_word[1:]
        subj = f"{first_word} {rest_words[0]}" if rest_words else first_word
    else:
        subj = "update config"

    # Omit redundant scope when identical to type (e.g. docs(docs): -> docs:)
    prefix = f"{ctype}: " if clean_scope == ctype else f"{ctype}({clean_scope}): "
    max_subj = max(20, 72 - len(prefix))
    if len(subj) > max_subj:
        cut = subj[:max_subj].rsplit(" ", 1)[0].rstrip(",;:-")
        # Avoid dangling conjunctions/prepositions when trimming
        dangling = {
            "and", "or", "with", "for", "to", "in", "of", "the", "a", "an",
            "from", "by", "on", "at", "as", "into", "across", "via", "over",
            "under", "through", "using", "about", "within", "without",
        }
        words = cut.split()
        while len(words) > 2 and words[-1].lower() in dangling:
            words.pop()
        trimmed = " ".join(words).rstrip(",;:-")
        subj = trimmed if len(trimmed) >= 16 else subj[: max_subj - 1].rstrip() + "…"

    header = f"{prefix}{subj}"

    clean_body = (body or "").strip()
    if clean_body.lower() in ("", "none", "n/a", "null", "-"):
        return header

    paragraphs: list[str] = []
    for para in re.split(r"\n\s*\n", clean_body):
        one_line = " ".join(para.split())
        if not one_line:
            continue
        if re.match(r"^[a-z]{2,}\s", one_line):
            one_line = one_line[0].upper() + one_line[1:]
        paragraphs.append(textwrap.fill(one_line, width=72))

    if not paragraphs:
        return header
    return header + "\n\n" + "\n\n".join(paragraphs)


def _markdown_heading_changes(diff: str) -> tuple[list[str], list[str]]:
    added: list[str] = []
    removed: list[str] = []
    for ln in diff.splitlines():
        if ln.startswith("+## ") and not ln.startswith("+++"):
            added.append(ln[4:].strip())
        elif ln.startswith("-## ") and not ln.startswith("---"):
            removed.append(ln[4:].strip())
    return added, removed


def _opencode_summary(files: list[dict[str, Any]], dotfiles_dir: Path) -> list[str]:
    parts: list[str] = []
    for f in files:
        base = Path(f["rel_in_pkg"]).name
        if base == "opencode.jsonc":
            diff = _git_diff_text(dotfiles_dir, f["path"])
            if '"mcp"' in diff:
                servers = re.findall(r'^\+\s*"([a-zA-Z0-9_-]+)"\s*:\s*\{', diff, re.MULTILINE)
                servers = [s for s in servers if s != "mcp"]
                if servers:
                    parts.append(f"add {', '.join(servers[:3])} mcp")
                    continue
            parts.append("update opencode.jsonc")
        else:
            verb = {"added": "add", "untracked": "add", "deleted": "remove"}.get(f["status"], "update")
            parts.append(f"{verb} {base}")
    return parts


def generate_commit_message(group: dict[str, Any], dotfiles_dir: Path) -> str:
    kind = group["kind"]
    name = group["name"]
    files = group["files"]

    if kind == "new":
        if len(files) == 1:
            short = Path(files[0]["rel_in_pkg"]).name
            return f"chore(dotfiles): adopt {name} ({short})"
        return f"chore(dotfiles): adopt {name} ({len(files)} files)"

    if kind == "other":
        if len(files) == 1:
            f = files[0]
            verb = {"added": "add", "untracked": "add", "deleted": "remove"}.get(f["status"], "update")
            return f"chore({name}): {verb} {Path(f['path']).name}"
        sub_dirs = {f["path"].split("/")[1] for f in files if len(f["path"].split("/")) >= 3}
        if len(sub_dirs) == 1 and name != "repo":
            sub = next(iter(sub_dirs))
            return f"chore({sub}): update {len(files)} files"
        top_names = [Path(f["path"]).name for f in files if not f["path"].endswith(".txt")][:3]
        if top_names and len(files) > 3:
            return f"chore({name}): update {', '.join(top_names[:2])} (+{len(files) - 2})"
        return f"chore({name}): update {len(files)} files"

    parts: list[str] = []
    commit_type = "chore"

    if name == "ssh":
        added_keys = [
            Path(f["rel_in_pkg"]).stem
            for f in files
            if f["rel_in_pkg"].startswith(".ssh/keys/")
            and f["rel_in_pkg"].endswith(".pub")
            and f["status"] in ("added", "untracked")
        ]
        deleted_keys = [
            Path(f["rel_in_pkg"]).stem
            for f in files
            if f["rel_in_pkg"].startswith(".ssh/keys/")
            and f["rel_in_pkg"].endswith(".pub")
            and f["status"] == "deleted"
        ]
        if added_keys:
            lbl = "key" if len(added_keys) == 1 else "keys"
            parts.append(f"add {', '.join(added_keys)} {lbl}")
            commit_type = "feat"
        if deleted_keys:
            lbl = "key" if len(deleted_keys) == 1 else "keys"
            parts.append(f"remove {', '.join(deleted_keys)} {lbl}")

        cfg_files = [f for f in files if f["rel_in_pkg"].endswith("/config") or f["rel_in_pkg"] == ".ssh/config"]
        if cfg_files:
            diff = _git_diff_text(dotfiles_dir, cfg_files[0]["path"])
            new_hosts = [
                ln[6:].strip()
                for ln in diff.splitlines()
                if ln.startswith("+Host ") and not ln.startswith("+++")
            ]
            rem_hosts = [
                ln[6:].strip()
                for ln in diff.splitlines()
                if ln.startswith("-Host ") and not ln.startswith("---")
            ]
            only_new = [h for h in new_hosts if h not in rem_hosts]
            only_rem = [h for h in rem_hosts if h not in new_hosts]
            if only_new and not only_rem:
                lbl = "host" if len(only_new) == 1 else "hosts"
                parts.append(f"add {', '.join(only_new[:3])} {lbl}")
                commit_type = "feat"
            elif only_rem and not only_new:
                lbl = "host" if len(only_rem) == 1 else "hosts"
                parts.append(f"remove {', '.join(only_rem[:3])} {lbl}")
            else:
                parts.append(f"{_describe_diff_verb(diff)} config")
                commit_type = "feat"

    elif name == "zsh":
        for f in files:
            rel = f["rel_in_pkg"]
            base = Path(rel).name
            diff = _git_diff_text(dotfiles_dir, f["path"])
            if base == "functions.zsh":
                funcs = sorted({
                    re.sub(r"^(?:function\s+)?([A-Za-z0-9_-]+)\s*\(\).*", r"\1", ln[1:].strip())
                    for ln in diff.splitlines()
                    if re.match(r"^[+-](?:function\s+)?[A-Za-z0-9_-]+\s*\(\)", ln)
                    and not ln.startswith(("+++", "---"))
                })
                public_funcs = [fn for fn in funcs if not fn.startswith("_")]
                if public_funcs and len(public_funcs) <= 3:
                    parts.append(f"update {', '.join(public_funcs)}")
                else:
                    parts.append("update shell functions")
            elif base in ("zshrc", ".zshrc"):
                added_aliases = [
                    ln[7:].split("=", 1)[0].strip()
                    for ln in diff.splitlines()
                    if ln.startswith("+alias ")
                ]
                if added_aliases:
                    lbl = "alias" if len(added_aliases) == 1 else "aliases"
                    parts.append(f"add {', '.join(added_aliases[:3])} {lbl}")
                elif any(ln.startswith(("+source ", "+zinit ", "+plug ")) for ln in diff.splitlines()):
                    parts.append("update plugins")
                elif any(ln.startswith("+export ") for ln in diff.splitlines()):
                    parts.append("update environment")
                else:
                    content_lines = [
                        ln[1:].strip()
                        for ln in diff.splitlines()
                        if ln.startswith(("+", "-")) and not ln.startswith(("+++", "---"))
                    ]
                    if content_lines and all(c == "" for c in content_lines):
                        parts.append(f"trim whitespace in {base}")
                    else:
                        parts.append(f"update {base}")
            else:
                stem = base[:-4] if base.endswith(".zsh") else base
                parts.append(f"update {stem}")

    elif name == "git":
        for f in files:
            base = Path(f["rel_in_pkg"]).name
            if base in (".gitconfig", "config"):
                parts.append("update git config")
            elif base in (".gitignore", ".gitignore_global", "ignore"):
                parts.append("update global gitignore")
            else:
                parts.append(f"update {base}")

    elif name == "opencode":
        parts.extend(_opencode_summary(files, dotfiles_dir))

    else:
        statuses = {f["status"] for f in files}
        if statuses == {"deleted"} and not (dotfiles_dir / "stow" / name).exists():
            return f"chore(dotfiles): untrack {name}"
        if len(files) == 1:
            f = files[0]
            base = Path(f["rel_in_pkg"]).name
            if base.endswith(".md") and f["status"] == "modified":
                added_h, _ = _markdown_heading_changes(_git_diff_text(dotfiles_dir, f["path"]))
                if added_h:
                    parts.append(f"update {base} ({', '.join(added_h[:3])})")
                else:
                    parts.append(f"update {base}")
            else:
                verb = {"added": "add", "untracked": "add", "deleted": "remove"}.get(f["status"], "update")
                parts.append(f"{verb} {base}")
        else:
            if statuses <= {"added", "untracked"}:
                parts.append(f"add {len(files)} files")
            elif statuses == {"deleted"}:
                parts.append(f"remove {len(files)} files")
            else:
                parts.append(f"update {len(files)} files")

    deduped = list(dict.fromkeys(parts))
    if not deduped:
        return f"chore({name}): update config"
    return f"{commit_type}({name}): {', '.join(deduped)}"


def _heuristic_combined_message(groups: list[dict[str, Any]]) -> str:
    if len(groups) == 1:
        return groups[0]["message"]
    names = [g["name"] for g in groups]
    if all(g["kind"] == "new" for g in groups):
        return f"chore(dotfiles): adopt {', '.join(names[:4])}" + (f" (+{len(names) - 4})" if len(names) > 4 else "")
    scopes = ", ".join(names[:4]) + (f" (+{len(names) - 4})" if len(names) > 4 else "")
    return f"chore(dotfiles): update {scopes}"


def _compact_diff(diff: str, max_chars: int) -> str:
    """Keep +/- lines balanced per hunk so long '-' blocks never starve '+' lines."""
    adds = 0
    dels = 0
    hunks: list[tuple[str, list[str], list[str]]] = []
    cur_hdr = ""
    cur_dels: list[str] = []
    cur_adds: list[str] = []

    for ln in diff.splitlines():
        if ln.startswith(("diff --git ", "index ", "--- ", "+++ ")):
            continue
        if ln.startswith("@@"):
            if cur_hdr or cur_dels or cur_adds:
                hunks.append((cur_hdr, cur_dels, cur_adds))
            cur_hdr, cur_dels, cur_adds = ln, [], []
        elif ln.startswith("-"):
            dels += 1
            cur_dels.append(ln)
        elif ln.startswith("+"):
            adds += 1
            cur_adds.append(ln)
    if cur_hdr or cur_dels or cur_adds:
        hunks.append((cur_hdr, cur_dels, cur_adds))

    out: list[str] = [f"stats: +{adds} / -{dels} lines"]
    used = len(out[0]) + 1
    if not hunks:
        return out[0]

    per_hunk = max(160, (max_chars - used) // max(1, min(len(hunks), 4)))
    for hdr, h_dels, h_adds in hunks[:4]:
        if used >= max_chars:
            break
        block: list[str] = []
        if hdr:
            block.append(hdr)
        # Reserve balanced slices for removals (40%) and additions (60%)
        rem_budget = int(per_hunk * 0.4) if h_adds else per_hunk
        add_budget = int(per_hunk * 0.6) if h_dels else per_hunk

        d_used = 0
        d_shown = 0
        for ln in h_dels:
            if d_used + len(ln) + 1 > rem_budget and d_shown > 0:
                break
            block.append(ln[:160])
            d_used += min(len(ln), 160) + 1
            d_shown += 1
        if d_shown < len(h_dels):
            block.append(f"... ({len(h_dels) - d_shown} more removed lines)")

        a_used = 0
        a_shown = 0
        for ln in h_adds:
            if a_used + len(ln) + 1 > add_budget and a_shown > 0:
                break
            block.append(ln[:160])
            a_used += min(len(ln), 160) + 1
            a_shown += 1
        if a_shown < len(h_adds):
            block.append(f"... ({len(h_adds) - a_shown} more added lines)")

        chunk = "\n".join(block)
        if used + len(chunk) + 1 > max_chars and len(out) > 1:
            break
        out.append(chunk)
        used += len(chunk) + 1

    return "\n".join(out)


def _file_change_info(f: dict[str, Any], dotfiles_dir: Path) -> dict[str, Any]:
    """Compute churn stats and diff/text payload for a single changed file."""
    rel = f["path"]
    status = f["status"]
    if status == "deleted":
        return {"file": f, "adds": 0, "dels": 1, "churn": 1, "label": "deleted", "diff": "", "text": ""}
    if f["is_binary"]:
        return {"file": f, "adds": 1, "dels": 0, "churn": 1, "label": "binary", "diff": "", "text": ""}
    if status in ("untracked", "added"):
        full = dotfiles_dir / rel
        try:
            text = full.read_text(encoding="utf-8", errors="replace")
        except OSError:
            text = ""
        n_lines = max(1, len(text.splitlines())) if text else 0
        return {
            "file": f,
            "adds": n_lines,
            "dels": 0,
            "churn": n_lines,
            "label": f"+{n_lines}",
            "diff": "",
            "text": text,
        }
    diff = _git_diff_text(dotfiles_dir, rel)
    adds = 0
    dels = 0
    for ln in diff.splitlines():
        if ln.startswith("+") and not ln.startswith("+++"):
            adds += 1
        elif ln.startswith("-") and not ln.startswith("---"):
            dels += 1
    return {
        "file": f,
        "adds": adds,
        "dels": dels,
        "churn": adds + dels,
        "label": f"+{adds}/-{dels}",
        "diff": diff,
        "text": "",
    }


def _compact_added_file(text: str, max_chars: int) -> str:
    """Keep header/docstrings and key definitions of newly added files within budget."""
    if len(text) <= max_chars:
        return text
    out: list[str] = []
    used = 0
    import_run = 0
    for ln in text.splitlines():
        stripped = ln.strip()
        if stripped.startswith(("import ", "from ")) and " import " in f" {stripped} ":
            import_run += 1
            if import_run > 3:
                continue
        else:
            import_run = 0
        clipped = ln[:160]
        if used + len(clipped) + 1 > max_chars and out:
            break
        out.append(clipped)
        used += len(clipped) + 1
    return "\n".join(out)


def _render_file_snippet(info: dict[str, Any], cap: int) -> str:
    f = info["file"]
    disp = f["rel_in_pkg"]
    status = f["status"]
    if status == "deleted":
        return f"DELETED file: {disp}\n"
    if f["is_binary"]:
        return f"BINARY file ({status}): {disp}\n"
    if status in ("untracked", "added"):
        body = _compact_added_file(info["text"], max(160, cap - len(disp) - 20))
        return f"ADDED file: {disp} ({info['label']} lines)\n{body}\n"
    compact = _compact_diff(info["diff"], max(180, cap - len(disp) - 24))
    return f"MODIFIED diff: {disp}\n{compact}\n"


def _build_single_group_context(g: dict[str, Any], dotfiles_dir: Path, max_chars: int = 5500) -> str:
    infos = [_file_change_info(f, dotfiles_dir) for f in g["files"]]
    if not infos:
        return ""

    # Sort highest-impact files first so small alphabetical edits never crowd out major additions
    infos.sort(
        key=lambda x: (
            -x["churn"],
            0 if x["file"]["status"] in ("untracked", "added") else 1,
            x["file"]["rel_in_pkg"],
        )
    )

    total_adds = sum(x["adds"] for x in infos)
    total_dels = sum(x["dels"] for x in infos)
    status_counts: dict[str, int] = {}
    for x in infos:
        st = "added" if x["file"]["status"] in ("untracked", "added") else x["file"]["status"]
        status_counts[st] = status_counts.get(st, 0) + 1
    breakdown = ", ".join(f"{cnt} {st}" for st, cnt in sorted(status_counts.items()))
    kind_note = "newly adopted package, " if g["kind"] == "new" else ""

    chunks: list[str] = [
        f"Area: {g['name']} ({kind_note}{len(infos)} file(s): {breakdown}; total +{total_adds}/-{total_dels} lines)\n"
        "Files by impact:\n"
    ]
    for x in infos[:24]:
        st = "added" if x["file"]["status"] in ("untracked", "added") else x["file"]["status"]
        chunks.append(f"- [{st}] {x['file']['rel_in_pkg']} ({x['label']})\n")
    if len(infos) > 24:
        chunks.append(f"- ... (+{len(infos) - 24} more files)\n")
    chunks.append("\n")

    used = sum(len(c) for c in chunks)
    remaining = max(0, max_chars - used)
    if remaining < 200:
        return "".join(chunks)[:max_chars]

    # Allocate a fair budget across the top K highest-impact files so none starves the rest
    top = infos[:8]
    per_file_cap = max(280, min(1800 if len(top) <= 2 else 1100, remaining // len(top)))
    for x in top:
        if used >= max_chars:
            break
        cap = min(per_file_cap, max_chars - used)
        snippet = _render_file_snippet(x, cap)[:cap]
        chunks.append(snippet)
        used += len(snippet)

    return "".join(chunks)


def _build_combined_context(groups: list[dict[str, Any]], dotfiles_dir: Path, max_chars: int = 5500) -> str:
    active = [g for g in groups if not g["blocked"]]
    if not active:
        return ""
    if len(active) == 1:
        return _build_single_group_context(active[0], dotfiles_dir, max_chars=max_chars)

    enriched: list[dict[str, Any]] = []
    for g in active:
        infos = [_file_change_info(f, dotfiles_dir) for f in g["files"]]
        infos.sort(key=lambda x: (-x["churn"], x["file"]["rel_in_pkg"]))
        adds = sum(x["adds"] for x in infos)
        dels = sum(x["dels"] for x in infos)
        enriched.append({
            "group": g,
            "infos": infos,
            "adds": adds,
            "dels": dels,
            "churn": adds + dels,
        })

    # Order areas by total churn descending so major overhauls lead instead of alphabetical order
    enriched.sort(key=lambda e: (-e["churn"], e["group"]["name"]))

    total_files = sum(len(e["infos"]) for e in enriched)
    total_adds = sum(e["adds"] for e in enriched)
    total_dels = sum(e["dels"] for e in enriched)

    chunks: list[str] = [
        f"COMBINED COMMIT across {len(enriched)} areas ({total_files} files; total +{total_adds}/-{total_dels} lines).\n"
        "Summarize the overall changes across ALL major areas — never focus on just one file.\n\n"
        "Areas by impact:\n"
    ]
    for idx, e in enumerate(enriched, start=1):
        g = e["group"]
        subj = commit_subject_line(g.get("message", ""))
        top_files = ", ".join(x["file"]["rel_in_pkg"] for x in e["infos"][:4])
        if len(e["infos"]) > 4:
            top_files += f" (+{len(e['infos']) - 4} more)"
        kind_tag = "adopted" if g["kind"] == "new" else g["kind"]
        chunks.append(
            f"{idx}. {g['name']} [{kind_tag}, {len(e['infos'])} file(s), +{e['adds']}/-{e['dels']}]: {subj}\n"
            f"   files: {top_files}\n"
        )

    used = sum(len(c) for c in chunks)

    # For small multi-area commits (2-3 groups), also include balanced diff excerpts from EVERY group.
    # For larger combined commits (4+ groups), the complete per-area overview keeps focus across all areas.
    if len(enriched) <= 3 and used + 400 < max_chars:
        chunks.append("\nKey diff excerpts (balanced across all areas):\n")
        used = sum(len(c) for c in chunks)
        per_group_cap = max(350, (max_chars - used) // len(enriched))
        for e in enriched:
            if used >= max_chars:
                break
            g = e["group"]
            hdr = f"--- {g['name']} ---\n"
            chunks.append(hdr)
            used += len(hdr)
            g_budget = min(per_group_cap - len(hdr), max_chars - used)
            top_infos = e["infos"][:2]
            if not top_infos or g_budget < 120:
                continue
            per_file_cap = max(120, g_budget // len(top_infos))
            for x in top_infos:
                if used >= max_chars:
                    break
                cap = min(per_file_cap, max_chars - used)
                snippet = _render_file_snippet(x, cap)[:cap]
                chunks.append(snippet)
                used += len(snippet)

    return "".join(chunks)[:max_chars]


def _build_diff_context(groups: list[dict[str, Any]], dotfiles_dir: Path, max_chars: int = 5500) -> str:
    active = [g for g in groups if not g["blocked"]]
    if not active:
        return ""
    if len(active) == 1:
        return _build_single_group_context(active[0], dotfiles_dir, max_chars=max_chars)
    return _build_combined_context(active, dotfiles_dir, max_chars=max_chars)


_FM_INSTRUCTIONS = (
    "You write git commit messages strictly following Conventional Commits v1.0.0 and Chris Beams' 7 rules:\n"
    "- Diff semantics: '+' lines and 'ADDED file:' are ADDITIONS; '-' lines and 'DELETED file:' are REMOVALS. "
    "Look closely at what actually changed on '+' vs '-' lines.\n"
    "- Choose type carefully (do NOT default to chore when a specific type applies):\n"
    "  * feat: new feature, CLI flag, tool config, host, keybinding, or MCP server\n"
    "  * fix: bug fix, input validation, quoting/safety fix, or removing broken/legacy config\n"
    "  * refactor: restructuring or extracting code/config without changing behavior\n"
    "  * docs: documentation-only changes (if scripts/code AND docs changed, use feat/fix/refactor)\n"
    "  * test: test-only changes (ONLY use when test files like *.bats or *.test.* changed)\n"
    "  * chore: routine maintenance, adopting/untracking existing configs, housekeeping\n"
    "- scope: use the suggested scope (or 'dotfiles' when combining multiple areas).\n"
    "- subject: start directly with an imperative present-tense verb (add, fix, update, remove, "
    "configure, extract — NEVER past tense, NEVER meta-phrases like 'this commit' or 'if applied'), "
    "lowercase start, no trailing period, 25-48 chars. NEVER repeat the commit type or scope in the subject "
    "(e.g. write 'extract keymaps into lua/keymaps.lua', NOT 'refactor init.lua to...').\n"
    "- body: leave empty string for simple changes or when subject already tells the whole story; "
    "otherwise 1-2 short factual sentences in present tense. NEVER write filler like 'for better maintainability' "
    "or 'for improved user experience'."
)


def _generate_via_apple_fm(
    groups: list[dict[str, Any]],
    context: str,
    scope_hint: str,
    force_scope: str | None,
) -> str | None:
    fm_bin = os.environ.get("DOTFILES_FM_BIN") or shutil.which("fm") or (
        "/usr/bin/fm" if os.path.exists("/usr/bin/fm") else None
    )
    if not fm_bin:
        return None
    schema_path = Path(__file__).resolve().parent / "commit-schema.json"
    if not schema_path.is_file():
        return None

    if len(groups) > 1:
        user_prompt = (
            f"Suggested scope: {scope_hint}\n"
            "This is a COMBINED commit across multiple areas. Write an overarching subject "
            "summarizing the main theme across the top areas (never focus on just one file), "
            "and use the body (1-2 short factual sentences) to list the main areas changed.\n\n"
            f"{context}"
        )
    else:
        user_prompt = f"Suggested scope: {scope_hint}\n\n{context}"
    try:
        res = subprocess.run(
            [
                fm_bin,
                "respond",
                "--model",
                "system",
                "--no-stream",
                "--greedy",
                "--guardrails",
                "permissive-content-transformations",
                "--schema",
                str(schema_path),
                "--instructions",
                _FM_INSTRUCTIONS,
            ],
            input=user_prompt,
            text=True,
            capture_output=True,
            timeout=20,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None

    if res.returncode != 0 or not res.stdout.strip():
        return None

    try:
        data = json.loads(res.stdout.strip())
    except ValueError:
        return None

    if not isinstance(data, dict) or not data.get("subject"):
        return None

    # Guard against model hallucinating 'test' when no test files were touched
    raw_type = str(data.get("type", "chore")).strip().lower()
    if raw_type == "test":
        has_test_file = any(
            re.search(r"(^|/)(tests?/|[^/]*(_test|\.test|\.spec)\.[^/]+$|[^/]+\.bats$)", f["path"])
            for g in groups
            for f in g["files"]
        )
        if not has_test_file:
            raw_type = "chore" if all(g["kind"] == "new" for g in groups) else "feat"

    # Keep trivial 1-file changes subject-only to avoid noisy filler bodies
    total_files = sum(len(g["files"]) for g in groups)
    body = "" if total_files <= 1 else str(data.get("body", ""))
    return format_conventional_commit(
        raw_type,
        str(data.get("scope", scope_hint)),
        str(data.get("subject", "")),
        body,
        force_scope=force_scope,
    )


def _generate_via_claude(
    groups: list[dict[str, Any]],
    context: str,
    scope_hint: str,
    force_scope: str | None,
) -> str | None:
    claude_bin = shutil.which("claude")
    if not claude_bin:
        return None

    total_files = sum(len(g["files"]) for g in groups)
    body_rule = (
        "Return ONLY the subject line (no body)."
        if total_files <= 1
        else "Return the subject line, optionally followed by a blank line and a 1-2 sentence body wrapped at 72 chars."
    )
    prompt = (
        f"{_FM_INSTRUCTIONS}\n"
        f"Format: <type>({scope_hint}): <imperative summary>\n"
        f"{body_rule}\n"
        "No quotes, no markdown fences, no commentary.\n\n"
        f"{context}"
    )

    try:
        res = subprocess.run(
            [
                claude_bin,
                "-p",
                "--model",
                "haiku",
                "--tools",
                "",
                "--no-session-persistence",
                "--effort",
                "low",
            ],
            input=prompt,
            text=True,
            capture_output=True,
            timeout=25,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None

    if res.returncode != 0 or not res.stdout.strip():
        return None

    lines = [ln.rstrip() for ln in res.stdout.strip().splitlines()]
    first = lines[0].strip().strip("`\"'")
    m = re.match(r"^([a-z]+)(?:\(([^)]+)\))?:\s+(.+)$", first)
    if not m:
        return None
    body = "\n".join(lines[1:]).strip() if total_files > 1 else ""
    return format_conventional_commit(
        m.group(1),
        m.group(2) or scope_hint,
        m.group(3),
        body,
        force_scope=force_scope,
    )


def ai_generate_commit_message(groups: list[dict[str, Any]], dotfiles_dir: Path) -> tuple[str, str]:
    """Generate a Conventional Commit message from real diffs.

    Provider order (DOTFILES_AI_PROVIDER):
      - auto (default): on-device Apple FM (/usr/bin/fm --model system) -> heuristics
      - fm:             on-device Apple FM only -> heuristics
      - claude:         Claude CLI (haiku) -> heuristics
      - off:            heuristics only

    Returns (provider_label, message) where provider_label is "apple-fm", "claude", or "".
    """
    fallback = _heuristic_combined_message(groups)
    provider = os.environ.get("DOTFILES_AI_PROVIDER", "auto").strip().lower()
    if os.environ.get("DOTFILES_AI_COMMIT", "1") == "0" or provider in ("0", "off", "none", "false"):
        return "", fallback

    # Pure untrack deletions are already exact without LLM inference
    if len(groups) == 1:
        g = groups[0]
        if all(f["status"] == "deleted" for f in g["files"]):
            return "", fallback

    context = _build_diff_context(groups, dotfiles_dir)
    if not context.strip():
        return "", fallback

    forced_scope = groups[0]["name"] if len(groups) == 1 else "dotfiles"
    scope_hint = forced_scope

    if provider in ("auto", "fm"):
        msg = _generate_via_apple_fm(groups, context, scope_hint, forced_scope)
        if msg:
            return "apple-fm", msg

    if provider == "claude":
        msg = _generate_via_claude(groups, context, scope_hint, forced_scope)
        if msg:
            return "claude", msg

    return "", fallback


def _run_git_commit(dotfiles_dir: Path, message: str, all_paths: list[str]) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        ["git", "-C", str(dotfiles_dir), "commit", "-F", "-", "--only", "--", *all_paths],
        input=(message.rstrip() + "\n").encode("utf-8"),
        capture_output=True,
        check=False,
    )


# ── Ignore & Snooze ──────────────────────────────────────────────────────────

def append_ignore(dotfiles_dir: Path, home: Path, rel_path: str) -> bool:
    rel = rel_path.lstrip("/")
    if rel.startswith(str(home) + "/"):
        rel = rel[len(str(home)) + 1:]
    ign_file = dotfiles_dir / "scripts" / "patterns" / "ignore.txt"
    existing = set()
    if ign_file.is_file():
        existing = {ln.strip() for ln in ign_file.read_text(encoding="utf-8").splitlines()}

    to_add = [rel]
    if (home / rel).is_dir():
        to_add.append(f"{rel}/*")

    new_lines = [p for p in to_add if p not in existing]
    if not new_lines:
        return False

    with ign_file.open("a", encoding="utf-8") as fh:
        if ign_file.stat().st_size > 0:
            content = ign_file.read_text(encoding="utf-8")
            if not content.endswith("\n"):
                fh.write("\n")
        for p in new_lines:
            fh.write(p + "\n")
    return True


def add_snooze(state_dir: Path, rel_path: str, days: int = 30) -> int:
    now = int(time.time())
    expiry = now + max(1, days) * 86400
    entries = dotfiles_scan.load_snoozed(state_dir, now)
    entries[rel_path.lstrip("/")] = expiry
    dotfiles_scan.save_snoozed(state_dir, entries)
    return expiry


# ── Adopt & Unadopt ──────────────────────────────────────────────────────────

def _remove_from_cached_candidates(state_dir: Path, rel_path: str) -> None:
    cand_file = state_dir / "candidates.json"
    if not cand_file.is_file():
        return
    try:
        data = json.loads(cand_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    before = len(data.get("candidates", []))
    data["candidates"] = [
        c for c in data.get("candidates", []) if c.get("rel_path") != rel_path
    ]
    if len(data["candidates"]) != before:
        cand_file.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def adopt_path(
    raw_path: str,
    home: Path,
    dotfiles_dir: Path,
    state_dir: Path,
    *,
    package: str | None = None,
    all_files: bool = False,
    dry_run: bool = False,
    force: bool = False,
) -> tuple[int, str, str]:
    """Adopt safe config file(s) from raw_path into stow/<pkg> with --no-folding.

    Returns (rc, message, package_name).
    """
    p = Path(raw_path).expanduser()
    if not p.is_absolute():
        p = home / raw_path
    try:
        rel_home = str(p.relative_to(home))
    except ValueError:
        return 1, f"path must be inside {home}: {p}", ""

    if not p.exists() and not p.is_symlink():
        return 1, f"path does not exist: {p}", ""

    stow_dir = dotfiles_dir / "stow"
    _, adopt_map = dotfiles_scan.load_adopt_map(dotfiles_dir / "scripts" / "patterns" / "adopt.txt")

    pkg = package or dotfiles_scan.derive_package_name(rel_home, adopt_map)
    pkg = pkg.lstrip(".")
    if not pkg or "/" in pkg or pkg in (".", ".."):
        return 1, f"invalid package name derived for {rel_home}: '{pkg}'", ""

    if dotfiles_scan._symlink_points_into_stow(p, stow_dir):
        return 0, f"already managed by stow: ~/{rel_home}", pkg

    report = secret_scan.classify_target(p, home_dir=home, dotfiles_dir=dotfiles_dir)
    buckets = report["buckets"]

    if not report["is_dir"]:
        if buckets["secret"]:
            reason = buckets["secret"][0]["reason"]
            return 1, f"refused — secret detected in ~/{rel_home} ({reason})", pkg
        selected = buckets["config"] or buckets["large"]
        if not selected:
            cat_reason = "empty or noise file"
            for cat in ("empty", "noise", "binary"):
                if buckets[cat]:
                    cat_reason = buckets[cat][0]["reason"]
                    break
            if not all_files:
                return 1, f"refused — ~/{rel_home} is {cat_reason} (pass --all-files to override)", pkg
            selected = buckets["empty"] + buckets["noise"] + buckets["binary"]
    else:
        if all_files:
            selected = buckets["config"] + buckets["large"] + buckets["noise"] + buckets["binary"] + buckets["empty"]
        else:
            selected = buckets["config"]
        if not selected:
            summary = dotfiles_scan.summarize_suppressed(buckets)
            return 1, f"nothing safe to adopt in ~/{rel_home} ({summary})", pkg

    to_move: list[tuple[Path, Path]] = []
    for item in selected:
        src = Path(item["path"])
        if dotfiles_scan._symlink_points_into_stow(src, stow_dir):
            continue
        dest = stow_dir / pkg / item["rel_home"]
        if dest.exists() and not force:
            return 1, f"conflict — already exists in stow: {dest.relative_to(dotfiles_dir)}", pkg
        to_move.append((src, dest))

    if not to_move:
        return 0, f"already managed by stow: ~/{rel_home}", pkg

    skipped_secrets = len(buckets["secret"])
    skipped_noise = len(buckets["noise"]) + len(buckets["binary"]) + len(buckets["empty"])

    if dry_run:
        lines = [f"would adopt {len(to_move)} file(s) into stow/{pkg} (--no-folding):"]
        for src, _ in to_move:
            lines.append(f"  + {src.relative_to(home)}")
        if skipped_secrets:
            lines.append(f"  ! {skipped_secrets} secret file(s) left in ~")
        if skipped_noise:
            lines.append(f"  · {skipped_noise} noise file(s) left in ~")
        return 0, "\n".join(lines), pkg

    moved: list[tuple[Path, Path]] = []
    try:
        for src, dest in to_move:
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(src), str(dest))
            moved.append((src, dest))

        stow_cmd = ["stow", "--no-folding", "-d", str(stow_dir), "-t", str(home), pkg]
        res = subprocess.run(stow_cmd, capture_output=True, text=True)
        if res.returncode != 0:
            raise RuntimeError(res.stderr.strip() or res.stdout.strip() or "stow failed")
    except Exception as exc:
        for src, dest in reversed(moved):
            if dest.exists() and not src.exists():
                src.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(dest), str(src))
        pkg_dir = stow_dir / pkg
        if pkg_dir.exists():
            for root, _, _ in os.walk(pkg_dir, topdown=False):
                rp = Path(root)
                if not any(rp.iterdir()):
                    rp.rmdir()
        return 1, f"adoption failed and rolled back: {exc}", pkg

    _remove_from_cached_candidates(state_dir, rel_home)

    notes = []
    if skipped_secrets:
        notes.append(f"{skipped_secrets} secret kept in ~")
    if skipped_noise:
        notes.append(f"{skipped_noise} noise kept in ~")
    suffix = f" ({', '.join(notes)})" if notes else ""
    return 0, f"adopted {len(moved)} file(s) into stow/{pkg}{suffix}", pkg


def _cleanup_empty_dirs(root: Path) -> None:
    if not root.exists():
        return
    for dirpath, _, _ in os.walk(root, topdown=False):
        dp = Path(dirpath)
        try:
            if not any(dp.iterdir()):
                dp.rmdir()
        except OSError:
            pass


def unadopt_package(
    pkg: str,
    home: Path,
    dotfiles_dir: Path,
    *,
    ignore: bool = False,
    force: bool = False,
    dry_run: bool = False,
) -> tuple[int, str]:
    """Move files from stow/<pkg> back to ~, unlink stow symlinks, and remove package."""
    stow_dir = dotfiles_dir / "stow"
    pkg_dir = stow_dir / pkg
    if not pkg_dir.is_dir():
        return 1, f"package not found in stow/: {pkg}"

    r = run_git(dotfiles_dir, "ls-files", "--", f"stow/{pkg}")
    is_tracked = bool(r.stdout.strip())
    if is_tracked and not force:
        return 1, (
            f"package '{pkg}' is already tracked in git — "
            f"run 'dotfiles unadopt {pkg} --force' to untrack and restore to ~"
        )

    ignore_targets: set[str] = set()
    files_in_pkg: list[Path] = []
    for root, _, files in os.walk(pkg_dir):
        for fn in files:
            fp = Path(root) / fn
            files_in_pkg.append(fp)
            rel = str(fp.relative_to(pkg_dir))
            if rel.startswith(".config/"):
                parts = rel.split("/")
                if len(parts) >= 2:
                    ignore_targets.add(f".config/{parts[1]}")
            else:
                ignore_targets.add(rel.split("/", 1)[0])

    folded_links: list[tuple[Path, Path]] = []
    checked_ancestors: set[Path] = set()
    for fp in files_in_pkg:
        rel = fp.relative_to(pkg_dir)
        cur = home / rel
        for anc in [cur] + list(cur.parents):
            if anc == home or anc in checked_ancestors:
                break
            checked_ancestors.add(anc)
            if anc.is_symlink() and anc.is_dir():
                try:
                    resolved = anc.resolve(strict=False)
                    resolved.relative_to(pkg_dir.resolve(strict=False))
                    folded_links.append((anc, resolved))
                except (OSError, ValueError):
                    pass

    if dry_run:
        lines = [f"would unadopt stow/{pkg} ({len(files_in_pkg)} file(s)) back to ~:"]
        for fp in files_in_pkg[:10]:
            lines.append(f"  ← ~/{fp.relative_to(pkg_dir)}")
        if len(files_in_pkg) > 10:
            lines.append(f"  … +{len(files_in_pkg) - 10} more")
        if ignore and ignore_targets:
            lines.append(f"  + ignore: {', '.join(sorted(ignore_targets))}")
        return 0, "\n".join(lines)

    for home_link, stow_src_dir in folded_links:
        if home_link.is_symlink() and stow_src_dir.is_dir():
            home_link.unlink()
            shutil.move(str(stow_src_dir), str(home_link))

    for fp in files_in_pkg:
        if not fp.exists():
            continue
        rel = fp.relative_to(pkg_dir)
        home_target = home / rel
        if home_target.is_symlink():
            if dotfiles_scan._symlink_points_into_stow(home_target, stow_dir):
                home_target.unlink()
            elif not force:
                return 1, f"refused — ~/{rel} is a symlink not pointing into stow/"
        elif home_target.exists() and not force:
            return 1, f"refused — ~/{rel} already exists as a regular file"
        home_target.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(fp), str(home_target))

    if is_tracked and force:
        run_git(dotfiles_dir, "rm", "-r", "--cached", "--quiet", "--", f"stow/{pkg}")

    _cleanup_empty_dirs(pkg_dir)
    if pkg_dir.exists():
        shutil.rmtree(pkg_dir, ignore_errors=True)

    ignored_added: list[str] = []
    if ignore:
        for t in sorted(ignore_targets):
            if append_ignore(dotfiles_dir, home, t):
                ignored_added.append(t)

    msg = f"unadopted '{pkg}' ({len(files_in_pkg)} file(s) restored to ~)"
    if ignored_added:
        msg += f" · ignored {', '.join(ignored_added)}"
    return 0, msg


# ── Packages Listing ─────────────────────────────────────────────────────────

def inspect_packages(home: Path, dotfiles_dir: Path) -> list[dict[str, Any]]:
    stow_dir = dotfiles_dir / "stow"
    if not stow_dir.is_dir():
        return []
    pkgs: list[dict[str, Any]] = []
    for entry in sorted(stow_dir.iterdir(), key=lambda p: p.name):
        if not entry.is_dir() or entry.name == ".git":
            continue
        linked = False
        file_count = 0
        for root, _, files in os.walk(entry):
            for fn in files:
                if fn == ".DS_Store":
                    continue
                file_count += 1
                if not linked:
                    rel = (Path(root) / fn).relative_to(entry)
                    p = home / rel
                    while True:
                        if dotfiles_scan._symlink_points_into_stow(p, stow_dir):
                            linked = True
                            break
                        if p == home or p == p.parent:
                            break
                        p = p.parent
        pkgs.append({"name": entry.name, "deployed": linked, "files": file_count})
    return pkgs


# ── Dashboard & Nudge ────────────────────────────────────────────────────────

def _load_cached_scan(state_dir: Path) -> tuple[int | None, list[dict[str, Any]]]:
    stamp_file = state_dir / "last-scan"
    last_ts: int | None = None
    if stamp_file.is_file():
        try:
            last_ts = int(stamp_file.read_text(encoding="utf-8").strip())
        except ValueError:
            last_ts = None

    cand_file = state_dir / "candidates.json"
    cands: list[dict[str, Any]] = []
    if cand_file.is_file():
        try:
            data = json.loads(cand_file.read_text(encoding="utf-8"))
            cands = data.get("candidates", [])
            if last_ts is None:
                last_ts = data.get("scanned_at")
        except (OSError, ValueError):
            pass
    return last_ts, cands


def cmd_status(args: argparse.Namespace) -> int:
    home, dotfiles_dir, state_dir = env_paths()
    st = Style(sys.stdout.isatty() and not args.json)

    groups = collect_changes(dotfiles_dir)
    ahead, behind = git_rev_counts(dotfiles_dir)
    last_ts, cands = _load_cached_scan(state_dir)
    pkgs = inspect_packages(home, dotfiles_dir)

    mod_pkgs = [g for g in groups if g["kind"] == "modified"]
    new_pkgs = [g for g in groups if g["kind"] == "new"]
    other_grps = [g for g in groups if g["kind"] == "other"]
    blocked_grps = [g for g in groups if g["blocked"]]

    if args.json:
        print(json.dumps({
            "repo": str(dotfiles_dir),
            "ahead": ahead,
            "behind": behind,
            "modified_packages": len(mod_pkgs),
            "new_packages": len(new_pkgs),
            "other_groups": len(other_grps),
            "blocked": len(blocked_grps),
            "last_scan": last_ts,
            "candidates": cands,
            "packages_total": len(pkgs),
            "packages_deployed": sum(1 for p in pkgs if p["deployed"]),
        }, indent=2))
        return 0

    repo_disp = str(dotfiles_dir).replace(str(home), "~", 1)
    print()
    print(f"  {st.B}REPO{st.N}        {st.D}{repo_disp}{st.N}")

    repo_bits: list[str] = []
    if mod_pkgs:
        repo_bits.append(f"{st.Y}{len(mod_pkgs)} modified{st.N}")
    if new_pkgs:
        repo_bits.append(f"{st.G}{len(new_pkgs)} new{st.N}")
    if other_grps:
        repo_bits.append(f"{st.D}{len(other_grps)} other{st.N}")
    if blocked_grps:
        repo_bits.append(f"{st.R}{len(blocked_grps)} secret{st.N}")
    if not repo_bits:
        repo_bits.append(f"{st.G}clean{st.N}")
    if ahead:
        repo_bits.append(f"{st.Y}↑{ahead} unpushed{st.N}")
    if behind:
        repo_bits.append(f"{st.R}↓{behind} behind{st.N}")

    sep = f" {st.D}·{st.N} "
    print(f"              {sep.join(repo_bits)}")
    for g in groups[:8]:
        if g["blocked"]:
            sym = f"{st.R}✗{st.N}"
        elif g["kind"] == "new":
            sym = f"{st.G}+{st.N}"
        elif g["kind"] == "other":
            sym = f"{st.D}·{st.N}"
        else:
            sym = f"{st.Y}~{st.N}"
        suffix = f"  {st.R}secret{st.N}" if g["blocked"] else ""
        print(f"              {sym} {g['name']:<16} {st.D}{short_subject(g['message'])}{st.N}{suffix}")
    if len(groups) > 8:
        print(f"              {st.D}… +{len(groups) - 8} more{st.N}")

    print()
    scan_age = f"last scan {human_age(last_ts)}" if last_ts else "never scanned"
    if cands:
        print(f"  {st.B}CANDIDATES{st.N}  {st.D}{scan_age} · {st.N}{st.C}{len(cands)} new{st.N}")
        for c in cands[:5]:
            nc = len(c.get("configs", []))
            cfg_lbl = "1 config" if nc == 1 else f"{nc} configs"
            extra = f" · {st.Y}{len(c['secrets'])} secret{st.N}" if c.get("secrets") else ""
            print(f"              {st.C}+{st.N} {c['rel_path']:<22} {st.D}{cfg_lbl} ({human_bytes(c.get('config_bytes', 0))}){st.N}{extra}")
        if len(cands) > 5:
            print(f"              {st.D}… +{len(cands) - 5} more{st.N}")
    else:
        print(f"  {st.B}CANDIDATES{st.N}  {st.D}{scan_age} · none{st.N}")

    deployed = sum(1 for p in pkgs if p["deployed"])
    not_dep = len(pkgs) - deployed
    print()
    pkg_line = f"{len(pkgs)} in stow · {deployed} deployed"
    if not_dep:
        pkg_line += f" · {not_dep} not deployed"
    print(f"  {st.B}PACKAGES{st.N}    {st.D}{pkg_line}{st.N}")
    print()
    print(f"  {st.D}dotfiles review · scan · adopt · unadopt · push · help{st.N}")
    print()
    return 0


def cmd_nudge(_args: argparse.Namespace) -> int:
    _, dotfiles_dir, state_dir = env_paths()
    if not (dotfiles_dir / ".git").exists():
        return 0

    _, cands = _load_cached_scan(state_dir)
    home = Path(os.environ.get("HOME", str(Path.home()))).expanduser()
    live_cands = [
        c for c in cands
        if (home / c["rel_path"]).exists() and not (home / c["rel_path"]).is_symlink()
    ]
    cand_count = len(live_cands)

    groups = collect_changes(dotfiles_dir)
    stow_groups = [g for g in groups if g["kind"] in ("modified", "new")]
    pending_pkgs = len(stow_groups)
    blocked_count = sum(1 for g in stow_groups if g["blocked"])

    if cand_count == 0 and pending_pkgs == 0:
        return 0

    parts: list[str] = []
    if cand_count > 0:
        parts.append(f"{cand_count} new config" + ("" if cand_count == 1 else "s"))
    if pending_pkgs > 0:
        parts.append(f"{pending_pkgs} package" + ("" if pending_pkgs == 1 else "s") + " pending")
    if blocked_count > 0:
        parts.append(f"{blocked_count} secret" + ("" if blocked_count == 1 else "s"))

    print(f"dotfiles: {', '.join(parts)}. Run dotfiles review.")
    return 0


# ── Unified Rendering (Preview Pane & Paged Full Diff) ───────────────────────

def _bat_lines(path: Path, max_lines: int, color: bool) -> list[str]:
    if color and shutil.which("bat"):
        r = subprocess.run(
            ["bat", "--color=always", "--style=plain", f"--line-range=:{max_lines}", str(path)],
            capture_output=True,
            text=True,
        )
        if r.returncode == 0:
            return r.stdout.splitlines()
    try:
        return path.read_text(encoding="utf-8", errors="replace").splitlines()[:max_lines]
    except OSError:
        return ["(unreadable)"]


def _file_line_count(path: Path) -> int:
    try:
        with path.open("rb") as fh:
            return sum(1 for _ in fh)
    except OSError:
        return 0


def render_candidate_preview(
    cand: dict[str, Any],
    home: Path,
    *,
    color: bool = True,
    max_lines_per_file: int = 45,
) -> str:
    st = Style(color)
    out: list[str] = [""]
    out.append(f"  {st.B}~/{cand['rel_path']}{st.N}")
    meta = [f"new config · package: {cand['package']}"]
    if cand.get("noise_count"):
        meta.append(f"{cand['noise_count']} noise omitted")
    out.append(f"  {st.D}{' · '.join(meta)}{st.N}")
    out.append("")

    for idx, f in enumerate(cand.get("configs", [])[:5]):
        fp = home / f["rel_home"]
        sz = human_bytes(f["size"])
        out.append(f"  {st.C}{f['rel']}{st.N}  {st.D}{sz}{st.N}")
        lines = _bat_lines(fp, max_lines_per_file, color)
        total = _file_line_count(fp)
        for ln in lines:
            out.append(f"  {st.D}│{st.N} {ln}")
        if total > max_lines_per_file:
            out.append(f"  {st.D}│ … {total - max_lines_per_file} more lines{st.N}")
        out.append("")

    extra_cfgs = len(cand.get("configs", [])) - 5
    if extra_cfgs > 0:
        out.append(f"  {st.D}… +{extra_cfgs} more config file(s){st.N}")
        out.append("")

    if cand.get("secrets"):
        for s in cand["secrets"][:5]:
            out.append(f"  {st.Y}{s['rel']:<28}{st.N}  {st.R}secret{st.N}")
        out.append("")

    return "\n".join(out) + "\n"


def render_group_diff(
    group: dict[str, Any],
    dotfiles_dir: Path,
    *,
    color: bool = True,
    max_lines_per_file: int = 60,
) -> str:
    st = Style(color)
    out: list[str] = [""]
    nf = len(group["files"])
    flbl = "1 file" if nf == 1 else f"{nf} files"
    out.append(f"  {st.B}{group['name']}{st.N}  {st.D}{flbl} · {human_bytes(group['total_bytes'])}{st.N}")
    out.append(f"  {st.D}{commit_subject_line(group['message'])}{st.N}")
    for bl in commit_body_lines(group["message"]):
        out.append(f"  {st.D}{bl}{st.N}")

    if group["secret_issues"]:
        out.append("")
        for iss in group["secret_issues"]:
            rules = ", ".join(
                f"L{f['line']}: {f['rule']}" if f["line"] else f["rule"]
                for f in iss["findings"][:2]
            )
            out.append(f"  {st.R}✗ {iss['file']}{st.N}  {st.D}{rules or iss['reason']}{st.N}")

    if group["warnings"]:
        out.append("")
        for w in group["warnings"][:6]:
            out.append(f"  {st.Y}⚠{st.N} {st.D}{w}{st.N}")
        if len(group["warnings"]) > 6:
            out.append(f"  {st.D}… +{len(group['warnings']) - 6} more warnings{st.N}")

    out.append("")

    for f in group["files"]:
        rel = f["path"]
        full = dotfiles_dir / rel
        if f["status"] == "deleted":
            out.append(f"  {st.R}deleted{st.N}  {f['rel_in_pkg']}")
            continue
        if f["is_binary"]:
            out.append(f"  {st.C}{f['rel_in_pkg']}{st.N}  {st.D}binary · {human_bytes(f['size'])}{st.N}")
            continue
        if f["status"] == "untracked":
            out.append(f"  {st.C}{f['rel_in_pkg']}{st.N}  {st.D}new · {human_bytes(f['size'])}{st.N}")
            if any(iss["file"] == rel for iss in group["secret_issues"]):
                out.append(f"  {st.R}│ (secret — content hidden){st.N}")
                out.append("")
                continue
            lines = _bat_lines(full, max_lines_per_file, color)
            total = _file_line_count(full)
            for ln in lines:
                out.append(f"  {st.D}│{st.N} {ln}")
            if total > max_lines_per_file:
                out.append(f"  {st.D}│ … {total - max_lines_per_file} more lines{st.N}")
            out.append("")
        else:
            diff_args = ["diff", "--color=always" if color else "--color=never", "--", rel]
            r = run_git(dotfiles_dir, *diff_args)
            body = r.stdout.decode("utf-8", errors="replace")
            if not body.strip():
                diff_args = ["diff", "--cached", "--color=always" if color else "--color=never", "--", rel]
                r = run_git(dotfiles_dir, *diff_args)
                body = r.stdout.decode("utf-8", errors="replace")
            if body:
                out.append(f"  {st.C}{f['rel_in_pkg']}{st.N}")
                for ln in body.splitlines():
                    # Skip noisy git header boilerplate (`diff --git`, `index ...`)
                    if ln.startswith(("\033[1mdiff --git", "diff --git", "\033[1mindex ", "index ", "\033[1m--- ", "--- ", "\033[1m+++ ", "+++ ")):
                        continue
                    out.append(f"  {ln}")
                out.append("")

    return "\n".join(out) + "\n"


def page_text(text: str, *, alt_screen: bool = True) -> None:
    if not sys.stdout.isatty():
        sys.stdout.write(text)
        return
    pager = os.environ.get("PAGER", "less")
    if pager == "less":
        cmd = ["less", "-R"] if alt_screen else ["less", "-R", "-F", "-X"]
    else:
        cmd = pager.split()
    try:
        subprocess.run(cmd, input=text.encode("utf-8"), check=False)
    except OSError:
        sys.stdout.write(text)


# ── Unified Zero-Flicker TUI Helpers ─────────────────────────────────────────

def _tui_item_id(kind: str, raw_id: str, group: dict[str, Any] | None = None) -> str:
    if kind == "cand":
        return f"cand:{raw_id}"
    assert group is not None
    if group["blocked"]:
        return f"blk:{group['id']}"
    if group["kind"] == "new":
        return f"new:{group['id']}"
    if group["kind"] == "modified":
        if group.get("noise_files"):
            return f"warn:{group['id']}"
        return f"mod:{group['id']}"
    return f"other:{group['id']}"


def _build_tui_state(
    home: Path,
    dotfiles_dir: Path,
    state_dir: Path,
    *,
    skip_scan: bool = False,
    pkg_filter: list[str] | None = None,
    messages: dict[str, str] | None = None,
    notice: str = "",
) -> dict[str, Any]:
    messages = messages or {}
    cands: list[dict[str, Any]] = []
    if not skip_scan and not pkg_filter:
        cands = dotfiles_scan.run_scan(home, dotfiles_dir, state_dir)["candidates"]

    groups = collect_changes(dotfiles_dir)
    if pkg_filter:
        wanted = set(pkg_filter)
        groups = [g for g in groups if g["name"] in wanted or g["id"] in wanted]

    for g in groups:
        if g["id"] in messages:
            g["message"] = messages[g["id"]]

    items: list[dict[str, Any]] = []
    for c in cands:
        items.append({
            "tui_id": _tui_item_id("cand", c["rel_path"]),
            "item_type": "cand",
            "data": c,
        })
    for g in groups:
        items.append({
            "tui_id": _tui_item_id("group", g["id"], g),
            "item_type": "group",
            "data": g,
        })

    return {
        "home": str(home),
        "dotfiles_dir": str(dotfiles_dir),
        "state_dir": str(state_dir),
        "skip_scan": skip_scan,
        "pkg_filter": pkg_filter or [],
        "messages": messages,
        "notice": notice,
        "items": items,
    }


def _format_tui_rows(state: dict[str, Any]) -> list[str]:
    C = "\033[0;36m"
    G = "\033[0;32m"
    Y = "\033[1;33m"
    R = "\033[0;31m"
    D = "\033[2m"
    B = "\033[1m"
    N = "\033[0m"

    rows: list[str] = []
    for item in state["items"]:
        tid = item["tui_id"]
        if item["item_type"] == "cand":
            c = item["data"]
            nc = len(c.get("configs", []))
            cfg_lbl = "1 config" if nc == 1 else f"{nc} configs"
            bits = [f"{cfg_lbl} · {human_bytes(c.get('config_bytes', 0))}"]
            if c.get("secrets"):
                bits.append(f"{R}{len(c['secrets'])} secret{N}{D}")
            name = truncate(c["rel_path"], 15)
            rows.append(f"{tid}\t{C}new {N} {B}{name:<15}{N}  {D}{' · '.join(bits)}{N}")
        else:
            g = item["data"]
            name = truncate(g["name"], 15)
            subj = truncate(short_subject(g["message"]), 28)
            if g["blocked"]:
                badge = f"{R}✗   {N}"
                tail = f"  {R}secret{N}"
            elif g["kind"] == "new":
                badge = f"{G}+   {N}"
                tail = f"  {D}{human_bytes(g['total_bytes'])}{N}"
            elif g["kind"] == "modified":
                badge = f"{Y}~   {N}"
                tail = f"  {Y}⚠ {len(g['warnings'])}{N}" if g["warnings"] else ""
            else:
                badge = f"{D}·   {N}"
                tail = f"  {D}other{N}"
            rows.append(f"{tid}\t{badge} {name:<15}  {D}{subj:<28}{N}{tail}")
    return rows


def _format_tui_header(state: dict[str, Any]) -> str:
    items = state["items"]
    n_cand = sum(1 for i in items if i["item_type"] == "cand")
    n_pkg = sum(1 for i in items if i["item_type"] == "group" and i["data"]["kind"] in ("modified", "new"))
    n_other = sum(1 for i in items if i["item_type"] == "group" and i["data"]["kind"] == "other")
    n_blk = sum(1 for i in items if i["item_type"] == "group" and i["data"]["blocked"])

    bits: list[str] = []
    if n_cand:
        bits.append(f"{n_cand} new")
    if n_pkg:
        bits.append(f"{n_pkg} package" + ("" if n_pkg == 1 else "s"))
    if n_other:
        bits.append(f"{n_other} other")
    if n_blk:
        bits.append(f"{n_blk} blocked")

    summary = " · ".join(bits) if bits else "all clear — esc to exit"
    notice = state.get("notice", "").strip()
    if notice:
        return f"  {summary}   ·   {notice}"
    return f"  {summary}"


def _refresh_state_file(state_path: Path, notice: str | None = None) -> dict[str, Any]:
    prev = json.loads(state_path.read_text(encoding="utf-8"))
    new_state = _build_tui_state(
        Path(prev["home"]),
        Path(prev["dotfiles_dir"]),
        Path(prev["state_dir"]),
        skip_scan=prev.get("skip_scan", False),
        pkg_filter=prev.get("pkg_filter", []),
        messages=prev.get("messages", {}),
        notice=prev.get("notice", "") if notice is None else notice,
    )
    state_path.write_text(json.dumps(new_state), encoding="utf-8")
    return new_state


def _find_item(state: dict[str, Any], tui_id: str) -> dict[str, Any] | None:
    return next((it for it in state["items"] if it["tui_id"] == tui_id), None)


def cmd_tui_list(args: argparse.Namespace) -> int:
    state_path = Path(args.state_file)
    state = _refresh_state_file(state_path)
    for row in _format_tui_rows(state):
        print(row)
    return 0


def cmd_tui_header(args: argparse.Namespace) -> int:
    state = json.loads(Path(args.state_file).read_text(encoding="utf-8"))
    print(_format_tui_header(state))
    return 0


def cmd_tui_preview(args: argparse.Namespace) -> int:
    state = json.loads(Path(args.state_file).read_text(encoding="utf-8"))
    item = _find_item(state, args.tui_id)
    if not item:
        return 0
    if item["item_type"] == "cand":
        sys.stdout.write(render_candidate_preview(item["data"], Path(state["home"]), color=True))
    else:
        sys.stdout.write(render_group_diff(item["data"], Path(state["dotfiles_dir"]), color=True))
    return 0


def cmd_tui_action(args: argparse.Namespace) -> int:
    state_path = Path(args.state_file)
    state = json.loads(state_path.read_text(encoding="utf-8"))
    home = Path(state["home"])
    dotfiles_dir = Path(state["dotfiles_dir"])
    state_dir = Path(state["state_dir"])
    item = _find_item(state, args.tui_id)
    st = Style(True)

    if not item:
        return 0

    act = args.action
    if act == "diff":
        if item["item_type"] == "cand":
            text = render_candidate_preview(item["data"], home, color=True, max_lines_per_file=500)
        else:
            text = render_group_diff(item["data"], dotfiles_dir, color=True, max_lines_per_file=500)
        page_text(text, alt_screen=True)
        return 0

    if act == "ignore":
        if item["item_type"] != "cand":
            state["notice"] = "ignore applies to new configs only"
            state_path.write_text(json.dumps(state), encoding="utf-8")
            return 0
        rel = item["data"]["rel_path"]
        append_ignore(dotfiles_dir, home, rel)
        _remove_from_cached_candidates(state_dir, rel)
        _refresh_state_file(state_path, notice=f"ignored ~/{rel}")
        return 0

    if act == "snooze":
        if item["item_type"] != "cand":
            state["notice"] = "snooze applies to new configs only"
            state_path.write_text(json.dumps(state), encoding="utf-8")
            return 0
        rel = item["data"]["rel_path"]
        add_snooze(state_dir, rel, days=30)
        _remove_from_cached_candidates(state_dir, rel)
        _refresh_state_file(state_path, notice=f"snoozed ~/{rel} (30d)")
        return 0

    if act == "edit":
        if item["item_type"] != "group":
            state["notice"] = "edit applies to pending commits"
            state_path.write_text(json.dumps(state), encoding="utf-8")
            return 0
        g = item["data"]
        print()
        print(f"  {st.B}{g['name']}{st.N}")
        print(f"  {st.D}current:{st.N} {g['message']}")
        try:
            new_msg = input(f"  {st.C}message ›{st.N} ").strip()
        except (EOFError, KeyboardInterrupt):
            new_msg = ""
        if new_msg:
            state.setdefault("messages", {})[g["id"]] = new_msg
            state["notice"] = f"updated message for {g['name']}"
        else:
            state["notice"] = ""
        state_path.write_text(json.dumps(state), encoding="utf-8")
        return 0

    if act == "ai-msg":
        if item["item_type"] != "group":
            state["notice"] = "ai message applies to pending commits"
            state_path.write_text(json.dumps(state), encoding="utf-8")
            return 0
        g = item["data"]
        print()
        print(f"  {st.D}generating commit message for {g['name']}…{st.N}")
        provider, generated = ai_generate_commit_message([g], dotfiles_dir)
        state.setdefault("messages", {})[g["id"]] = generated
        tag = f"{provider}: " if provider else ""
        state["notice"] = f"{tag}{commit_subject_line(generated)}"
        state_path.write_text(json.dumps(state), encoding="utf-8")
        return 0

    if act == "unadopt":
        if item["item_type"] != "group":
            state["notice"] = "use ^i to ignore a new config"
            state_path.write_text(json.dumps(state), encoding="utf-8")
            return 0
        g = item["data"]
        if g["kind"] != "new":
            state["notice"] = f"'{g['name']}' is tracked — use dotfiles unadopt {g['name']} --force"
            state_path.write_text(json.dumps(state), encoding="utf-8")
            return 0
        print()
        print(f"  {st.B}Unadopt {g['name']}{st.N}  {st.D}({len(g['files'])} file(s) restored to ~){st.N}")
        ans = read_single_key(f"  {st.B}y{st.N}{st.D} unadopt · {st.N}{st.B}i{st.N}{st.D} unadopt & ignore · {st.N}{st.B}⏎{st.N}{st.D} cancel › {st.N}").lower()
        if ans in ("y", "i"):
            rc, msg = unadopt_package(g["name"], home, dotfiles_dir, ignore=(ans == "i"))
            _refresh_state_file(state_path, notice=msg if rc == 0 else f"error: {msg}")
        else:
            state["notice"] = ""
            state_path.write_text(json.dumps(state), encoding="utf-8")
        return 0

    if act == "clean":
        if item["item_type"] != "group" or not item["data"].get("noise_files"):
            state["notice"] = "no untracked noise files in this package"
            state_path.write_text(json.dumps(state), encoding="utf-8")
            return 0
        g = item["data"]
        nfiles = g["noise_files"]
        print()
        print(f"  {st.B}Remove untracked noise in {g['name']}{st.N}")
        for nf in nfiles:
            print(f"    {st.Y}·{st.N} {nf}")
        print()
        ans = read_single_key(f"  {st.B}y{st.N}{st.D} delete {len(nfiles)} file(s) · {st.N}{st.B}⏎{st.N}{st.D} cancel › {st.N}").lower()
        if ans == "y":
            removed = 0
            for nf in nfiles:
                fp = dotfiles_dir / nf
                if fp.is_file() or fp.is_symlink():
                    try:
                        fp.unlink()
                        removed += 1
                    except OSError:
                        pass
            _refresh_state_file(state_path, notice=f"removed {removed} noise file(s) from {g['name']}")
        else:
            state["notice"] = ""
            state_path.write_text(json.dumps(state), encoding="utf-8")
        return 0

    return 0


# ── Unified Zero-Flicker TUI Runner ──────────────────────────────────────────

def _review_unified_tui(
    home: Path,
    dotfiles_dir: Path,
    state_dir: Path,
    st: Style,
    *,
    skip_scan: bool,
    pkg_filter: list[str],
    no_push: bool,
) -> int:
    core_py = Path(__file__).resolve()
    preview_sh = core_py.parent / "dotfiles-preview.sh"

    with tempfile.TemporaryDirectory(prefix="df-tui-") as tmpdir:
        state_path = Path(tmpdir) / "state.json"
        state = _build_tui_state(
            home, dotfiles_dir, state_dir, skip_scan=skip_scan, pkg_filter=pkg_filter
        )
        if not state["items"]:
            print(f"  {st.G}✓{st.N} Nothing to review — dotfiles are clean.")
            return 0
        state_path.write_text(json.dumps(state), encoding="utf-8")

        initial_rows = _format_tui_rows(state)
        initial_header = _format_tui_header(state)

        # Two short lines (<= 45 chars each) so footer never clips even in narrow panes
        footer_transform = (
            'case {1} in '
            'cand:*) printf "  space select · a all · n none · ⏎ adopt\\n  i ignore · s snooze · d view · q quit" ;; '
            'new:*)  printf "  space select · a all · n none · ⏎ commit\\n  d view · e edit · g ai · u unadopt · q quit" ;; '
            'warn:*) printf "  space select · a all · n none · ⏎ commit\\n  d diff · e edit · g ai · x clean · q quit" ;; '
            'blk:*)  printf "  secret blocked — cannot commit\\n  d inspect · u unadopt · q quit" ;; '
            '*)      printf "  space select · a all · n none · ⏎ commit\\n  d diff · e edit · g ai · q quit" ;; '
            'esac'
        )

        label_transform = (
            'if [ "${FZF_SELECT_COUNT:-0}" -gt 0 ]; then '
            'echo " dotfiles review · $FZF_SELECT_COUNT selected "; '
            'else echo " dotfiles review "; fi'
        )

        reload_cmd = f"python3 '{core_py}' _tui-list '{state_path}'"
        hdr_cmd = f"python3 '{core_py}' _tui-header '{state_path}'"
        act_diff = f"execute(python3 '{core_py}' _tui-action diff '{state_path}' {{1}})"
        act_edit = f"execute(python3 '{core_py}' _tui-action edit '{state_path}' {{1}})+reload({reload_cmd})+transform-header({hdr_cmd})"
        act_ai = f"execute(python3 '{core_py}' _tui-action ai-msg '{state_path}' {{1}})+reload({reload_cmd})+transform-header({hdr_cmd})"
        act_ign = f"execute-silent(python3 '{core_py}' _tui-action ignore '{state_path}' {{1}})+reload({reload_cmd})+transform-header({hdr_cmd})"
        act_snz = f"execute-silent(python3 '{core_py}' _tui-action snooze '{state_path}' {{1}})+reload({reload_cmd})+transform-header({hdr_cmd})"
        act_unad = f"execute(python3 '{core_py}' _tui-action unadopt '{state_path}' {{1}})+reload({reload_cmd})+transform-header({hdr_cmd})"
        act_cln = f"execute(python3 '{core_py}' _tui-action clean '{state_path}' {{1}})+reload({reload_cmd})+transform-header({hdr_cmd})"

        bindings = ",".join([
            f"focus:transform-footer({footer_transform})",
            f"multi:transform-border-label({label_transform})",
            "space:toggle+down",
            "tab:toggle+down",
            "shift-tab:toggle+up",
            "j:down",
            "k:up",
            "a:select-all",
            "ctrl-a:select-all",
            "n:deselect-all",
            "ctrl-n:deselect-all",
            "q:abort",
            f"d:{act_diff}",
            f"ctrl-d:{act_diff}",
            f"e:{act_edit}",
            f"ctrl-e:{act_edit}",
            f"g:{act_ai}",
            f"ctrl-g:{act_ai}",
            f"i:{act_ign}",
            f"ctrl-i:{act_ign}",
            f"s:{act_snz}",
            f"ctrl-s:{act_snz}",
            f"u:{act_unad}",
            f"ctrl-u:{act_unad}",
            f"x:{act_cln}",
            f"ctrl-x:{act_cln}",
        ])

        fzf_cmd = [
            "fzf",
            "--no-input",
            "--multi",
            "--ansi",
            "--reverse",
            "--no-sort",
            "--height=88%",
            "--border=rounded",
            "--border-label= dotfiles review ",
            "--gutter= ",
            "--marker=✓ ",
            "--pointer=▸",
            "--delimiter=\t",
            "--with-nth=2..",
            f"--header={initial_header}",
            "--footer=  space select · a all · n none · ⏎ commit\n  d diff · e edit · g ai · q quit",
            "--footer-border=line",
            "--color=border:bright-black,label:bold,pointer:green,marker:green,header:dim,footer:dim,hl:cyan",
            f"--preview=bash '{preview_sh}' '{state_path}' {{1}}",
            "--preview-window=right:52%:border-left:wrap",
            f"--bind={bindings}",
        ]

        res = subprocess.run(
            fzf_cmd,
            input="\n".join(initial_rows) + "\n",
            text=True,
            stdout=subprocess.PIPE,
            stderr=None,
        )

        final_state = json.loads(state_path.read_text(encoding="utf-8"))
        messages = final_state.get("messages", {})

        if res.returncode != 0 or not res.stdout.strip():
            notice = final_state.get("notice", "")
            if notice:
                print(f"  {st.D}{notice}{st.N}")
            return 0

        selected_tids = [ln.split("\t", 1)[0] for ln in res.stdout.splitlines() if ln.strip()]

    # Resolve selected TUI items into adoptions + commits
    selected_cands: list[dict[str, Any]] = []
    selected_group_ids: list[str] = []
    for tid in selected_tids:
        item = _find_item(final_state, tid)
        if not item:
            continue
        if item["item_type"] == "cand":
            selected_cands.append(item["data"])
        else:
            selected_group_ids.append(item["data"]["id"])

    # Adopt selected new candidates first (safe config files only, --no-folding)
    adopted_pkgs: list[str] = []
    if selected_cands:
        print()
        for c in selected_cands:
            rc, msg, pkg = adopt_path(c["rel_path"], home, dotfiles_dir, state_dir)
            if rc != 0:
                print(f"  {st.R}✗{st.N} {msg}")
                return 1
            print(f"  {st.G}✓{st.N} {msg}")
            adopted_pkgs.append(f"stow:{pkg}")

    fresh_groups = collect_changes(dotfiles_dir)
    for g in fresh_groups:
        if g["id"] in messages:
            g["message"] = messages[g["id"]]

    wanted_ids = set(selected_group_ids) | set(adopted_pkgs)
    to_commit = [g for g in fresh_groups if g["id"] in wanted_ids]
    return _confirm_and_commit_interactive(
        to_commit,
        dotfiles_dir,
        st,
        no_push=no_push,
        preset_ids=set(messages.keys()),
    )


def _commit_combined(
    groups: list[dict[str, Any]],
    message: str,
    dotfiles_dir: Path,
    st: Style,
    *,
    no_push: bool = False,
    non_interactive: bool = False,
) -> int:
    blocked = [g for g in groups if g["blocked"]]
    if blocked:
        print(f"  {st.R}✗ Refused — secrets detected in: {', '.join(g['name'] for g in blocked)}{st.N}", file=sys.stderr)
        return 1

    add_paths: list[str] = []
    del_paths: list[str] = []
    for g in groups:
        for f in g["files"]:
            if f["status"] == "deleted":
                del_paths.append(f["path"])
            else:
                add_paths.append(f["path"])
    all_paths = add_paths + del_paths

    if add_paths:
        r = run_git(dotfiles_dir, "add", "--", *add_paths)
        if r.returncode != 0:
            print(f"  {st.R}✗{st.N} failed to stage: {r.stderr.decode().strip()}")
            return 1
    if del_paths:
        run_git(dotfiles_dir, "rm", "--cached", "--ignore-unmatch", "--quiet", "--", *del_paths)

    r = _run_git_commit(dotfiles_dir, message, all_paths)
    if r.returncode != 0:
        err = (r.stderr.decode("utf-8", errors="replace") or r.stdout.decode("utf-8", errors="replace")).strip()
        print(f"  {st.R}✗{st.N} commit failed:")
        for ln in err.splitlines()[:8]:
            print(f"      {ln}")
        run_git(dotfiles_dir, "reset", "--quiet", "HEAD", "--", *all_paths)
        return 1

    print()
    print(f"  {st.G}✓{st.N}  {commit_subject_line(message)}")
    _maybe_push(dotfiles_dir, st, no_push=no_push, non_interactive=non_interactive)
    print()
    return 0


def _print_commit_message(sym: str, message: str, st: Style) -> None:
    print(f"    {sym}  {commit_subject_line(message)}")
    for bl in commit_body_lines(message):
        print(f"       {st.D}{bl}{st.N}")


def _confirm_and_commit_interactive(
    to_commit: list[dict[str, Any]],
    dotfiles_dir: Path,
    st: Style,
    *,
    no_push: bool = False,
    preset_ids: set[str] | None = None,
) -> int:
    if not to_commit:
        print(f"  {st.D}Nothing selected — no commits made.{st.N}")
        return 0

    blocked = [g for g in to_commit if g["blocked"]]
    if blocked:
        print(f"  {st.R}✗ Refused — secrets detected in: {', '.join(g['name'] for g in blocked)}{st.N}", file=sys.stderr)
        for g in blocked:
            for iss in g["secret_issues"]:
                print(f"    · {iss['file']}: {iss['reason']}", file=sys.stderr)
        return 1

    preset = preset_ids or set()
    to_auto = [g for g in to_commit if g["id"] not in preset]
    used_provider = ""
    if to_auto and os.environ.get("DOTFILES_AI_COMMIT", "1") != "0":
        provider_pref = os.environ.get("DOTFILES_AI_PROVIDER", "auto").strip().lower()
        if provider_pref not in ("0", "off", "none", "false"):
            print()
            sys.stdout.write(f"  {st.D}drafting commit message(s) on-device…{st.N}")
            sys.stdout.flush()
            for g in to_auto:
                prov, msg = ai_generate_commit_message([g], dotfiles_dir)
                if prov:
                    used_provider = prov
                    g["message"] = msg
            clear_current_line()

    while True:
        print()
        prov_tag = f" · {used_provider}" if used_provider else ""
        print(f"  {st.B}Commit plan{st.N} {st.D}· {len(to_commit)} selected{prov_tag}{st.N}")
        print()
        for g in to_commit:
            sym = f"{st.G}+{st.N}" if g["kind"] == "new" else (
                f"{st.D}·{st.N}" if g["kind"] == "other" else f"{st.Y}~{st.N}"
            )
            _print_commit_message(sym, g["message"], st)
        print()

        if len(to_commit) == 1:
            prompt = (
                f"  {st.B}⏎{st.N}{st.D} commit · {st.N}"
                f"{st.B}e{st.N}{st.D} edit · {st.N}"
                f"{st.B}g{st.N}{st.D} regenerate · {st.N}"
                f"{st.B}q{st.N}{st.D} cancel › {st.N}"
            )
        else:
            prompt = (
                f"  {st.B}⏎{st.N}{st.D} commit each ({len(to_commit)}) · {st.N}"
                f"{st.B}c{st.N}{st.D} combine into 1 · {st.N}"
                f"{st.B}g{st.N}{st.D} regenerate · {st.N}"
                f"{st.B}q{st.N}{st.D} cancel › {st.N}"
            )

        key = read_single_key(prompt, echo_key=False).lower()
        clear_current_line()

        if key in ("q", "\x1b", "\x03"):
            print(f"  {st.D}· cancelled{st.N}")
            return 0

        if key == "\n":
            return _commit_selected(to_commit, dotfiles_dir, st, no_push=no_push)

        if key == "e" and len(to_commit) == 1:
            print(f"  {st.D}current:{st.N} {commit_subject_line(to_commit[0]['message'])}")
            try:
                new_msg = input(f"  {st.C}message ›{st.N} ").strip()
            except (EOFError, KeyboardInterrupt):
                new_msg = ""
            if new_msg:
                to_commit[0]["message"] = new_msg
            continue

        if key == "g":
            sys.stdout.write(f"  {st.D}regenerating commit message(s)…{st.N}")
            sys.stdout.flush()
            for g in to_commit:
                prov, msg = ai_generate_commit_message([g], dotfiles_dir)
                if prov:
                    used_provider = prov
                g["message"] = msg
            clear_current_line()
            continue

        if key == "c" and len(to_commit) > 1:
            sys.stdout.write(f"  {st.D}drafting combined commit message…{st.N}")
            sys.stdout.flush()
            cprov, combined_msg = ai_generate_commit_message(to_commit, dotfiles_dir)
            clear_current_line()
            while True:
                print()
                ctag = f" · {cprov}" if cprov else ""
                print(f"  {st.B}Combined commit{st.N} {st.D}({len(to_commit)} groups{ctag}){st.N}")
                print()
                _print_commit_message(f"{st.G}✓{st.N}", combined_msg, st)
                print()
                sub_key = read_single_key(
                    f"  {st.B}⏎{st.N}{st.D} commit · {st.N}{st.B}e{st.N}{st.D} edit · {st.N}{st.B}q{st.N}{st.D} back › {st.N}",
                    echo_key=False,
                ).lower()
                clear_current_line()
                if sub_key == "\n":
                    return _commit_combined(to_commit, combined_msg, dotfiles_dir, st, no_push=no_push)
                if sub_key == "e":
                    try:
                        edited = input(f"  {st.C}message ›{st.N} ").strip()
                    except (EOFError, KeyboardInterrupt):
                        edited = ""
                    if edited:
                        combined_msg = edited
                    continue
                break
            continue


# ── Clean Inline Fallback (--plain / non-fzf) ────────────────────────────────

def _print_inline_peek(path: Path, st: Style, max_width: int) -> None:
    lines = _bat_lines(path, INLINE_PEEK_MAX_LINES, st.enabled)
    for ln in lines:
        # Soft-truncate only plain text (avoid cutting mid-ANSI escape)
        if not st.enabled and len(ln) > max_width:
            ln = ln[: max_width - 1] + "…"
        print(f"    {st.D}│{st.N} {ln}")


def _triage_candidates_plain(
    home: Path,
    dotfiles_dir: Path,
    state_dir: Path,
    st: Style,
    *,
    dry_run: bool,
) -> None:
    cands = dotfiles_scan.run_scan(home, dotfiles_dir, state_dir)["candidates"]
    if not cands:
        return

    print()
    print(f"  {st.B}New configs{st.N} {st.D}· {len(cands)}{st.N}")

    if dry_run or not sys.stdin.isatty():
        print()
        for c in cands:
            print(f"  {st.B}~/{c['rel_path']}{st.N}")
            for f in c["configs"][:5]:
                print(f"    {f['rel']:<26} {st.D}{human_bytes(f['size'])}{st.N}")
            if len(c["configs"]) > 5:
                print(f"    {st.D}… +{len(c['configs']) - 5} more{st.N}")
            for s in c["secrets"][:4]:
                print(f"    {st.Y}{s['rel']:<26}{st.N} {st.R}secret{st.N}")
            if c.get("noise_count"):
                print(f"    {st.D}{c['noise_count']} noise omitted{st.N}")
            print()
        return

    cols = max(50, term_width() - 8)
    for c in cands:
        rel = c["rel_path"]
        cfgs = c["configs"]
        print()
        print(f"  {st.B}~/{rel}{st.N}")

        auto_peeked = False
        for f in cfgs[:5]:
            fp = home / f["rel_home"]
            print(f"    {f['rel']:<26} {st.D}{human_bytes(f['size'])}{st.N}")
            if (
                len(cfgs) == 1
                and f["size"] <= INLINE_PEEK_MAX_BYTES
                and _file_line_count(fp) <= INLINE_PEEK_MAX_LINES
            ):
                _print_inline_peek(fp, st, cols)
                auto_peeked = True
        if len(cfgs) > 5:
            print(f"    {st.D}… +{len(cfgs) - 5} more{st.N}")

        for s in c["secrets"][:4]:
            print(f"    {st.Y}{s['rel']:<26}{st.N} {st.R}secret{st.N}")
        if c.get("noise_count"):
            print(f"    {st.D}{c['noise_count']} noise omitted{st.N}")
        print()

        parts = [f"{st.B}a{st.N}{st.D} adopt{st.N}"]
        if not auto_peeked:
            parts.append(f"{st.B}v{st.N}{st.D} preview{st.N}")
        parts.extend([
            f"{st.B}i{st.N}{st.D} ignore{st.N}",
            f"{st.B}s{st.N}{st.D} snooze{st.N}",
            f"{st.B}⏎{st.N}{st.D} skip{st.N}",
        ])
        prompt = f"    {f' {st.D}·{st.N} '.join(parts)}  {st.C}›{st.N} "

        while True:
            key = read_single_key(prompt, echo_key=False).lower()
            clear_current_line()
            if key in ("q", "\x03"):
                print(f"    {st.D}done{st.N}")
                return
            if key == "v":
                page_text(render_candidate_preview(c, home, color=st.enabled, max_lines_per_file=200), alt_screen=True)
                continue
            if key in ("a", "y"):
                rc, msg, _ = adopt_path(rel, home, dotfiles_dir, state_dir)
                icon = f"{st.G}✓{st.N}" if rc == 0 else f"{st.R}✗{st.N}"
                print(f"    {icon} {msg}")
                break
            if key == "i":
                append_ignore(dotfiles_dir, home, rel)
                _remove_from_cached_candidates(state_dir, rel)
                print(f"    {st.D}· ignored ~/{rel}{st.N}")
                break
            if key == "s":
                add_snooze(state_dir, rel, days=30)
                _remove_from_cached_candidates(state_dir, rel)
                print(f"    {st.D}· snoozed 30d{st.N}")
                break
            print(f"    {st.D}· skipped{st.N}")
            break


def _maybe_push(
    dotfiles_dir: Path,
    st: Style,
    *,
    no_push: bool = False,
    non_interactive: bool = False,
) -> None:
    if no_push or non_interactive or not sys.stdin.isatty():
        return
    ahead, _ = git_rev_counts(dotfiles_dir)
    if ahead <= 0:
        return
    print()
    ans = read_single_key(
        f"  {st.D}↑ {ahead} ahead · {st.N}{st.B}⏎{st.N}{st.D} push · {st.N}{st.B}n{st.N}{st.D} skip › {st.N}",
        echo_key=False,
    ).lower()
    clear_current_line()
    if ans == "n":
        print(f"  {st.D}· skipped push (run 'dotfiles push' when ready){st.N}")
    else:
        rp = run_git(dotfiles_dir, "push", "--quiet")
        if rp.returncode == 0:
            print(f"  {st.G}✓{st.N}  pushed to origin")
        else:
            print(f"  {st.R}✗{st.N}  push failed: {rp.stderr.decode().strip()}")


def _commit_selected(
    selected_groups: list[dict[str, Any]],
    dotfiles_dir: Path,
    st: Style,
    *,
    no_push: bool = False,
    non_interactive: bool = False,
) -> int:
    if not selected_groups:
        print(f"  {st.D}Nothing selected — no commits made.{st.N}")
        return 0

    blocked = [g for g in selected_groups if g["blocked"]]
    if blocked:
        print(f"  {st.R}✗ Refused — secrets detected in: {', '.join(g['name'] for g in blocked)}{st.N}", file=sys.stderr)
        for g in blocked:
            for iss in g["secret_issues"]:
                print(f"    · {iss['file']}: {iss['reason']}", file=sys.stderr)
        return 1

    print()
    committed = 0
    for g in selected_groups:
        add_paths = [f["path"] for f in g["files"] if f["status"] != "deleted"]
        del_paths = [f["path"] for f in g["files"] if f["status"] == "deleted"]
        all_paths = add_paths + del_paths

        if add_paths:
            r = run_git(dotfiles_dir, "add", "--", *add_paths)
            if r.returncode != 0:
                print(f"    {st.R}✗{st.N} failed to stage {g['name']}: {r.stderr.decode().strip()}")
                return 1
        if del_paths:
            run_git(dotfiles_dir, "rm", "--cached", "--ignore-unmatch", "--quiet", "--", *del_paths)

        # Commit only this package's paths so unrelated pre-staged entries stay untouched
        r = _run_git_commit(dotfiles_dir, g["message"], all_paths)
        if r.returncode != 0:
            err = (r.stderr.decode("utf-8", errors="replace") or r.stdout.decode("utf-8", errors="replace")).strip()
            print(f"    {st.R}✗{st.N} commit failed for {g['name']}:")
            for ln in err.splitlines()[:8]:
                print(f"        {ln}")
            run_git(dotfiles_dir, "reset", "--quiet", "HEAD", "--", *all_paths)
            return 1

        committed += 1
        print(f"  {st.G}✓{st.N}  {commit_subject_line(g['message'])}")

    if committed:
        _maybe_push(dotfiles_dir, st, no_push=no_push, non_interactive=non_interactive)
    print()
    return 0


def _review_plain_loop(
    groups: list[dict[str, Any]],
    home: Path,
    dotfiles_dir: Path,
    st: Style,
    *,
    no_push: bool,
) -> int:
    selected_ids: set[str] = {
        g["id"] for g in groups if not g["blocked"] and g["kind"] in ("modified", "new")
    }
    messages: dict[str, str] = {g["id"]: g["message"] for g in groups}

    while True:
        if not groups:
            print(f"  {st.G}✓{st.N} Nothing left to review.")
            return 0

        for g in groups:
            g["message"] = messages.get(g["id"], g["message"])
            if g["blocked"]:
                selected_ids.discard(g["id"])

        print()
        blk = sum(1 for g in groups if g["blocked"])
        meta = f"{len(selected_ids)} selected" + (f" · {blk} blocked" if blk else "")
        print(f"  {st.B}Pending changes{st.N} {st.D}· {meta}{st.N}")
        print()

        for idx, g in enumerate(groups, start=1):
            if g["blocked"]:
                box = f"{st.R}✗{st.N}"
                sym = f"{st.R} {st.N}"
            elif g["id"] in selected_ids:
                box = f"{st.G}✓{st.N}"
                sym = f"{st.G}+{st.N}" if g["kind"] == "new" else (
                    f"{st.D}·{st.N}" if g["kind"] == "other" else f"{st.Y}~{st.N}"
                )
            else:
                box = f"{st.D}·{st.N}"
                sym = f"{st.D}+{st.N}" if g["kind"] == "new" else f"{st.D}~{st.N}"

            extra = ""
            if g["blocked"]:
                extra = f"  {st.R}secret{st.N}"
            elif g["warnings"]:
                extra = f"  {st.Y}⚠ {len(g['warnings'])}{st.N}"
            print(f"  {idx:>2}  {box} {sym}  {g['name']:<16} {st.D}{short_subject(g['message'])}{st.N}{extra}")

        print()
        try:
            raw = input(
                f"  {st.B}c{st.N}{st.D} commit · {st.N}{st.B}d N{st.N}{st.D} diff · {st.N}{st.B}t N{st.N}{st.D} toggle · {st.N}{st.B}e N{st.N}{st.D} edit · {st.N}{st.B}u N{st.N}{st.D} unadopt · {st.N}{st.B}q{st.N}{st.D} quit › {st.N}"
            ).strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return 0

        if not raw or raw in ("q", "quit"):
            print(f"  {st.D}No commits made.{st.N}")
            return 0

        parts = raw.split(None, 1)
        verb = parts[0].lower()
        arg = parts[1].strip() if len(parts) > 1 else ""

        def pick_idx(s: str) -> dict[str, Any] | None:
            if not s.isdigit():
                return None
            n = int(s)
            return groups[n - 1] if 1 <= n <= len(groups) else None

        if verb in ("c", "commit", "y"):
            to_commit = [g for g in groups if g["id"] in selected_ids]
            if not to_commit:
                print(f"  {st.Y}Nothing selected. Toggle an item with 't <n>'.{st.N}")
                continue
            return _commit_selected(to_commit, dotfiles_dir, st, no_push=no_push)
        elif verb in ("d", "diff"):
            if arg:
                g = pick_idx(arg)
                if not g:
                    print(f"  {st.Y}Invalid number: {arg}{st.N}")
                    continue
                page_text(render_group_diff(g, dotfiles_dir, color=st.enabled), alt_screen=True)
            else:
                chunks = [render_group_diff(g, dotfiles_dir, color=st.enabled) for g in groups]
                page_text("\n".join(chunks), alt_screen=True)
        elif verb in ("t", "toggle"):
            g = pick_idx(arg)
            if not g:
                print(f"  {st.Y}Usage: t <number>{st.N}")
                continue
            if g["blocked"]:
                print(f"  {st.R}Cannot select '{g['name']}' — secrets detected.{st.N}")
            elif g["id"] in selected_ids:
                selected_ids.remove(g["id"])
            else:
                selected_ids.add(g["id"])
        elif verb in ("e", "edit"):
            g = pick_idx(arg)
            if not g:
                print(f"  {st.Y}Usage: e <number>{st.N}")
                continue
            print(f"  {st.D}current:{st.N} {g['message']}")
            new_msg = input("  message › ").strip()
            if new_msg:
                messages[g["id"]] = new_msg
        elif verb in ("u", "unadopt"):
            g = pick_idx(arg)
            if not g:
                print(f"  {st.Y}Usage: u <number>{st.N}")
                continue
            if g["kind"] != "new":
                print(f"  {st.Y}'{g['name']}' is tracked in git — use 'dotfiles unadopt {g['name']} --force'.{st.N}")
                continue
            rc, msg = unadopt_package(g["name"], home, dotfiles_dir)
            print(f"  {st.G if rc == 0 else st.R}{msg}{st.N}")
            if rc == 0:
                selected_ids.discard(g["id"])
                groups = collect_changes(dotfiles_dir)
        else:
            print(f"  {st.Y}Unknown action '{raw}'. Use c, d [N], t N, e N, u N, or q.{st.N}")


def cmd_review(args: argparse.Namespace) -> int:
    home, dotfiles_dir, state_dir = env_paths()
    st = Style(sys.stdout.isatty())

    # Unified zero-flicker fzf TUI is the default interactive experience
    use_tui = (
        not args.dry_run
        and not args.yes
        and not args.plain
        and sys.stdin.isatty()
        and sys.stdout.isatty()
        and shutil.which("fzf") is not None
    )
    if use_tui:
        return _review_unified_tui(
            home,
            dotfiles_dir,
            state_dir,
            st,
            skip_scan=args.skip_scan,
            pkg_filter=args.pkg,
            no_push=args.no_push,
        )

    # Non-interactive (--dry-run / --yes) or --plain inline fallback
    if not args.skip_scan and not args.pkg:
        _triage_candidates_plain(home, dotfiles_dir, state_dir, st, dry_run=args.dry_run)

    groups = collect_changes(dotfiles_dir)
    if args.pkg:
        wanted = set(args.pkg)
        groups = [g for g in groups if g["name"] in wanted or g["id"] in wanted]

    if not groups:
        print(f"  {st.G}✓{st.N} Nothing to review — dotfiles are clean.")
        return 0

    if args.dry_run:
        print()
        print(f"  {st.B}Pending changes{st.N} {st.D}· {len(groups)}{st.N}")
        print()
        for g in groups:
            if g["blocked"]:
                sym = f"{st.R}✗{st.N}"
            elif g["kind"] == "new":
                sym = f"{st.G}+{st.N}"
            elif g["kind"] == "other":
                sym = f"{st.D}·{st.N}"
            else:
                sym = f"{st.Y}~{st.N}"
            meta = f"{len(g['files'])}f · {human_bytes(g['total_bytes'])}"
            tail = f"  {st.R}secret{st.N}" if g["blocked"] else ""
            print(f"  {sym}  {g['message']}  {st.D}({meta}){st.N}{tail}")
            for iss in g["secret_issues"]:
                print(f"       {st.R}{iss['file']} — {iss['reason']}{st.N}")
            for w in g["warnings"]:
                print(f"       {st.Y}⚠{st.N} {st.D}{w}{st.N}")
        print()
        return 0

    if args.yes:
        targets = groups if args.pkg else [g for g in groups if g["kind"] in ("modified", "new")]
        blocked = [g for g in targets if g["blocked"]]
        if blocked:
            print(f"  {st.R}✗ Refused — secrets detected:{st.N}", file=sys.stderr)
            for g in blocked:
                for iss in g["secret_issues"]:
                    print(f"    · {iss['file']}: {iss['reason']}", file=sys.stderr)
            return 1
        return _commit_selected(
            targets, dotfiles_dir, st, no_push=args.no_push, non_interactive=True
        )

    return _review_plain_loop(groups, home, dotfiles_dir, st, no_push=args.no_push)


# ── Other Commands ───────────────────────────────────────────────────────────

def cmd_adopt(args: argparse.Namespace) -> int:
    home, dotfiles_dir, state_dir = env_paths()
    st = Style(sys.stdout.isatty())
    rc, msg, _ = adopt_path(
        args.path,
        home,
        dotfiles_dir,
        state_dir,
        package=args.package,
        all_files=args.all_files,
        dry_run=args.dry_run,
        force=args.force,
    )
    icon = f"{st.G}✓{st.N}" if rc == 0 else f"{st.R}✗{st.N}"
    out = sys.stdout if rc == 0 else sys.stderr
    print(f"  {icon} {msg}", file=out)
    return rc


def cmd_unadopt(args: argparse.Namespace) -> int:
    home, dotfiles_dir, _ = env_paths()
    st = Style(sys.stdout.isatty())
    rc, msg = unadopt_package(
        args.package,
        home,
        dotfiles_dir,
        ignore=args.ignore,
        force=args.force,
        dry_run=args.dry_run,
    )
    icon = f"{st.G}✓{st.N}" if rc == 0 else f"{st.R}✗{st.N}"
    out = sys.stdout if rc == 0 else sys.stderr
    print(f"  {icon} {msg}", file=out)
    return rc


def cmd_ignore(args: argparse.Namespace) -> int:
    home, dotfiles_dir, state_dir = env_paths()
    st = Style(sys.stdout.isatty())
    rel = args.path.lstrip("/")
    if rel.startswith("~/"):
        rel = rel[2:]
    added = append_ignore(dotfiles_dir, home, rel)
    _remove_from_cached_candidates(state_dir, rel)
    if added:
        print(f"  {st.G}✓{st.N} ignored '{rel}' in scripts/patterns/ignore.txt")
    else:
        print(f"  {st.D}· '{rel}' is already in ignore.txt{st.N}")
    return 0


def cmd_snooze(args: argparse.Namespace) -> int:
    _, _, state_dir = env_paths()
    st = Style(sys.stdout.isatty())
    rel = args.path.lstrip("/")
    if rel.startswith("~/"):
        rel = rel[2:]
    add_snooze(state_dir, rel, days=args.days)
    _remove_from_cached_candidates(state_dir, rel)
    print(f"  {st.G}✓{st.N} snoozed '{rel}' for {args.days} day(s)")
    return 0


def cmd_packages(args: argparse.Namespace) -> int:
    home, dotfiles_dir, _ = env_paths()
    st = Style(sys.stdout.isatty() and not args.json)
    pkgs = inspect_packages(home, dotfiles_dir)
    if args.json:
        print(json.dumps(pkgs, indent=2))
        return 0
    for p in pkgs:
        if p["deployed"]:
            print(f"  {st.G}✓{st.N} {p['name']}")
        else:
            print(f"  {st.D}· {p['name']} (not deployed){st.N}")
    return 0


def cmd_push(_args: argparse.Namespace) -> int:
    _, dotfiles_dir, _ = env_paths()
    st = Style(sys.stdout.isatty())
    ahead, _ = git_rev_counts(dotfiles_dir)
    if ahead == 0:
        print(f"  {st.G}✓{st.N} Already up to date with origin")
        return 0
    r = run_git(dotfiles_dir, "push", "--quiet")
    if r.returncode == 0:
        lbl = "commit" if ahead == 1 else "commits"
        print(f"  {st.G}✓{st.N} Pushed {ahead} {lbl} to origin")
        return 0
    print(f"  {st.R}✗{st.N} Push failed: {r.stderr.decode().strip()}", file=sys.stderr)
    return 1


def cmd_commit(args: argparse.Namespace) -> int:
    _, dotfiles_dir, _ = env_paths()
    st = Style(sys.stdout.isatty())
    groups = collect_changes(dotfiles_dir)
    if not groups:
        print(f"  {st.G}✓{st.N} Nothing to commit")
        return 0

    blocked = [g for g in groups if g["blocked"]]
    if blocked:
        print(f"  {st.R}✗ Refused — secrets detected:{st.N}", file=sys.stderr)
        for g in blocked:
            for iss in g["secret_issues"]:
                print(f"    · {iss['file']}: {iss['reason']}", file=sys.stderr)
        return 1

    print(f"  {st.D}Changes to commit:{st.N}")
    for g in groups:
        for f in g["files"]:
            sym = {"deleted": f"{st.R}-{st.N}", "untracked": f"{st.G}+{st.N}", "added": f"{st.G}+{st.N}"}.get(
                f["status"], f"{st.Y}~{st.N}"
            )
            print(f"    {sym} {f['path']}")
    print()

    if not args.yes and sys.stdin.isatty():
        ans = read_single_key(f"  Commit all with '{args.message}'? {st.D}[y/N]{st.N} ", echo_key=True).lower()
        if ans != "y":
            print(f"  {st.D}Cancelled. Use 'dotfiles review' for per-package commits.{st.N}")
            return 0

    run_git(dotfiles_dir, "add", "-A")
    r = run_git(dotfiles_dir, "commit", "-m", args.message)
    if r.returncode != 0:
        print(f"  {st.R}✗{st.N} Commit failed:\n{r.stderr.decode()}", file=sys.stderr)
        return 1
    print(f"  {st.G}✓{st.N} Committed: {args.message}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="dotfiles", add_help=False)
    sub = parser.add_subparsers(dest="cmd")

    p_st = sub.add_parser("status")
    p_st.add_argument("--json", action="store_true")
    p_st.set_defaults(func=cmd_status)

    p_nudge = sub.add_parser("nudge")
    p_nudge.set_defaults(func=cmd_nudge)

    p_rev = sub.add_parser("review")
    p_rev.add_argument("--dry-run", action="store_true")
    p_rev.add_argument("--plain", action="store_true")
    p_rev.add_argument("--skip-scan", action="store_true")
    p_rev.add_argument("--no-push", action="store_true")
    p_rev.add_argument("-y", "--yes", action="store_true")
    p_rev.add_argument("--pkg", action="append", default=[])
    p_rev.set_defaults(func=cmd_review)

    p_ad = sub.add_parser("adopt")
    p_ad.add_argument("path")
    p_ad.add_argument("-p", "--package")
    p_ad.add_argument("--all-files", action="store_true")
    p_ad.add_argument("--dry-run", action="store_true")
    p_ad.add_argument("--force", action="store_true")
    p_ad.set_defaults(func=cmd_adopt)

    p_un = sub.add_parser("unadopt")
    p_un.add_argument("package")
    p_un.add_argument("--ignore", action="store_true")
    p_un.add_argument("--force", action="store_true")
    p_un.add_argument("--dry-run", action="store_true")
    p_un.set_defaults(func=cmd_unadopt)

    p_ign = sub.add_parser("ignore")
    p_ign.add_argument("path")
    p_ign.set_defaults(func=cmd_ignore)

    p_snz = sub.add_parser("snooze")
    p_snz.add_argument("path")
    p_snz.add_argument("days", nargs="?", type=int, default=30)
    p_snz.set_defaults(func=cmd_snooze)

    p_pkg = sub.add_parser("packages")
    p_pkg.add_argument("--json", action="store_true")
    p_pkg.set_defaults(func=cmd_packages)

    p_push = sub.add_parser("push")
    p_push.set_defaults(func=cmd_push)

    p_cm = sub.add_parser("commit")
    p_cm.add_argument("message")
    p_cm.add_argument("-y", "--yes", action="store_true")
    p_cm.set_defaults(func=cmd_commit)

    # Internal TUI subcommands used by fzf bindings
    p_tl = sub.add_parser("_tui-list")
    p_tl.add_argument("state_file")
    p_tl.set_defaults(func=cmd_tui_list)

    p_th = sub.add_parser("_tui-header")
    p_th.add_argument("state_file")
    p_th.set_defaults(func=cmd_tui_header)

    p_tp = sub.add_parser("_tui-preview")
    p_tp.add_argument("state_file")
    p_tp.add_argument("tui_id")
    p_tp.set_defaults(func=cmd_tui_preview)

    p_ta = sub.add_parser("_tui-action")
    p_ta.add_argument("action")
    p_ta.add_argument("state_file")
    p_ta.add_argument("tui_id")
    p_ta.set_defaults(func=cmd_tui_action)

    args = parser.parse_args(argv)
    if not args.cmd:
        args.json = False
        return cmd_status(args)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
