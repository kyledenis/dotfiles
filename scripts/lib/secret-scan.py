#!/usr/bin/env python3
"""Shared secret and file-hygiene classifier for dotfiles.

Used by:
  - scripts/lib/dotfiles-scan.py  (candidate discovery)
  - scripts/lib/dotfiles-core.py  (adopt, review, commit gates)
  - scripts/pre-commit            (git pre-commit hook)

Stdlib only. Never prints raw secret values.
"""

from __future__ import annotations

import argparse
import fnmatch
import json
import os
import re
import stat
import subprocess
import sys
from pathlib import Path
from typing import Any

MAX_SCAN_BYTES = 256 * 1024
LARGE_TEXT_BYTES = 512 * 1024

# ── Pattern Rules ────────────────────────────────────────────────────────────

PRIVATE_KEY_RE = re.compile(
    r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----"
)

TOKEN_PREFIX_RULES: list[tuple[str, re.Pattern[str]]] = [
    ("cloudflare oauth token", re.compile(r"\bcfoat_[A-Za-z0-9._-]{20,}")),
    ("cloudflare refresh token", re.compile(r"\bcfort_[A-Za-z0-9._-]{20,}")),
    ("api key token", re.compile(r"\bapikey_[A-Za-z0-9._-]{16,}")),
    ("anthropic/openai api key", re.compile(r"\bsk-(?:proj-|ant-)[A-Za-z0-9_-]{20,}")),
    ("live secret key", re.compile(r"\b(?:sk|rk)_live_[A-Za-z0-9]{16,}")),
    ("github token", re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}")),
    ("github fine-grained pat", re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}")),
    ("aws access key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("slack token", re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}")),
    ("npm token", re.compile(r"\bnpm_[A-Za-z0-9]{20,}")),
    ("pypi token", re.compile(r"\bpypi-[A-Za-z0-9_-]{20,}")),
    ("google api key", re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b")),
    (
        "jwt token",
        re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b"),
    ),
]

SENSITIVE_KEY_NAMES = (
    r"oauth[_-]?token|refresh[_-]?token|access[_-]?token|id[_-]?token|"
    r"auth[_-]?token|_authToken|bearer[_-]?token|"
    r"api[_-]?key|apikey|client[_-]?secret|secret[_-]?key|"
    r"private[_-]?key|password|passwd"
)

JSON_SECRET_RE = re.compile(
    rf'"({SENSITIVE_KEY_NAMES})"\s*:\s*"([^"\n]{{8,}})"',
    re.IGNORECASE,
)

# Env / TOML / YAML / INI key=value or key: value (quoted or unquoted)
KV_SECRET_RE = re.compile(
    rf"^[ \t]*(?:export[ \t]+)?([A-Za-z0-9_.-]*(?:{SENSITIVE_KEY_NAMES}))"
    rf"[ \t]*[:=][ \t]*['\"]?([^\s'\"#,;{{}}()\[\]]{{8,}})['\"]?",
    re.IGNORECASE,
)

PLACEHOLDER_VALUES = {
    "changeme",
    "placeholder",
    "redacted",
    "example",
    "your-api-key",
    "your_api_key",
    "your-token",
    "your_token",
    "xxxxxxxx",
    "********",
    "osxkeychain",
    "keychain",
    "secretservice",
    "wincred",
    "true",
    "false",
    "null",
    "none",
    "undefined",
}

PLACEHOLDER_PREFIXES = (
    "op://",
    "$",
    "${",
    "<",
    "your_",
    "your-",
    "example",
    "dummy",
    "fake_",
    "test_",
    "http://",
    "https://",
    "/",
    "~/",
)

# File-name patterns that are always sensitive regardless of directory depth
SENSITIVE_BASENAME_GLOBS = (
    ".env",
    ".env.*",
    "*.env",
    ".envrc",
    "*.pem",
    "*.key",
    "*.p12",
    "*.pfx",
    "*.jks",
    "*.token",
    "*.secret",
    "*.secrets",
    "*.apikey",
    "id_rsa",
    "id_ed25519",
    "id_ecdsa",
    "id_dsa",
    "*credential*",
    "*secret*",
    "*password*",
)

# Extensions treated as binary/compiled/archived artifacts
BINARY_EXTENSIONS = {
    ".class", ".jar", ".war", ".ear",
    ".gz", ".tgz", ".tar", ".zip", ".7z", ".rar", ".bz2", ".xz", ".zst",
    ".dmg", ".pkg", ".deb", ".rpm",
    ".db", ".sqlite", ".sqlite3", ".ldb",
    ".pyc", ".pyo", ".pyd", ".so", ".dylib", ".dll", ".o", ".a", ".exe", ".bin", ".wasm",
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".icns", ".bmp", ".tiff", ".pdf",
    ".woff", ".woff2", ".ttf", ".otf", ".eot",
    ".mp3", ".mp4", ".mov", ".wav", ".flac",
}

NOISE_DIR_NAMES = {
    "logs", "log",
    "cache", "caches", ".cache", "felixcache", "fscache", "fscache2",
    "compiled-bundles", "cacheddata", "gpucache", "blob_storage",
    "telemetry", "metrics", "outbox", "sessions",
    "tmp", "temp", "node_modules", "__pycache__",
    "buildx", "contexts", "profiles", "extensions",
    "trustlog", "registry", "dictionaries",
}

NOISE_BASENAME_GLOBS: list[tuple[str, str]] = [
    (".DS_Store", "macOS metadata"),
    ("Thumbs.db", "Windows metadata"),
    ("._*", "macOS resource fork"),
    ("*.log", "log file"),
    ("*.log.*", "log file"),
    ("*.lock", "lock file"),
    ("*.pid", "pid file"),
    ("*.sock", "socket file"),
    ("*.socket", "socket file"),
    ("*.tmp", "temp file"),
    ("*.temp", "temp file"),
    ("*.bak", "backup file"),
    ("*.bak-*", "backup file"),
    ("*.backup", "backup file"),
    ("*.orig", "backup file"),
    ("*.swp", "swap file"),
    ("*.swo", "swap file"),
    ("*~", "backup file"),
    ("device_id", "machine identifier"),
    ("device_id.*", "machine identifier"),
    ("installation-id", "machine identifier"),
    ("*-stamp", "runtime stamp"),
    ("*-stamp-*", "runtime stamp"),
    ("active-session.json", "runtime session"),
    ("metrics.json", "telemetry/metrics"),
    ("telemetry.json", "telemetry/metrics"),
    ("state.json", "runtime state"),
    ("update-check*.json", "update cache"),
    ("update-notifier*.json", "update cache"),
    ("*-cache.json", "cache file"),
    ("statsig-cache.json", "feature-flag cache"),
    ("java_home.save", "machine path cache"),
    ("bundle.id", "osgi cache"),
    ("bundle.info", "osgi cache"),
    ("last.java.version", "osgi cache"),
    ("revision.location", "osgi cache"),
]

# Paths inside the dotfiles repo itself that intentionally contain test/scanner patterns
SELF_EXCLUDED_REPO_PREFIXES = (
    "scripts/pre-commit",
    "scripts/lib/secret-scan.py",
    "scripts/tests/",
)


# ── Helpers ──────────────────────────────────────────────────────────────────

def default_dotfiles_dir() -> Path:
    env = os.environ.get("DOTFILES_DIR")
    if env:
        return Path(env)
    return Path(__file__).resolve().parents[2]


def load_pattern_file(path: Path) -> list[str]:
    patterns: list[str] = []
    if not path.is_file():
        return patterns
    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        # Strip optional :package mapping
        patterns.append(line.split(":", 1)[0].strip())
    return patterns


def match_pattern_list(rel_path: str, patterns: list[str]) -> str | None:
    """Return the first matching pattern for a home-relative path, or None."""
    rel = rel_path.lstrip("/")
    name = Path(rel).name
    parts = Path(rel).parts

    for pat in patterns:
        if not pat:
            continue
        if pat.startswith("**/"):
            sub = pat[3:]
            if fnmatch.fnmatch(name, sub) or fnmatch.fnmatch(rel, sub):
                return pat
            if any(fnmatch.fnmatch(p, sub) for p in parts):
                return pat
            continue
        if fnmatch.fnmatch(rel, pat):
            return pat
        if pat.endswith("/*"):
            prefix = pat[:-2]
            if rel == prefix or rel.startswith(prefix + "/"):
                return pat
        # Pure wildcard filename patterns (e.g. *token*, *.pem) match any depth
        if "/" not in pat and ("*" in pat or "?" in pat):
            if fnmatch.fnmatch(name, pat):
                return pat
    return None


def _is_placeholder(value: str) -> bool:
    v = value.strip()
    low = v.lower()
    if low in PLACEHOLDER_VALUES:
        return True
    if any(low.startswith(p) for p in PLACEHOLDER_PREFIXES):
        return True
    # Repeated single char like "aaaaaaaaaa" or "00000000"
    if len(set(v)) <= 2:
        return True
    # Shell variable / interpolation or regex snippet
    if "${" in v or "$(" in v or "\\s" in v or "[^" in v:
        return True
    # Plain prose word with no digits/symbols and short
    if low.isalpha() and len(v) < 16:
        return True
    return False


def is_binary_file(path: Path) -> tuple[bool, str]:
    ext = path.suffix.lower()
    if ext in BINARY_EXTENSIONS:
        return True, f"binary/archive ({ext})"
    try:
        with path.open("rb") as fh:
            chunk = fh.read(8192)
    except OSError:
        return True, "unreadable"
    if b"\x00" in chunk:
        return True, "binary content"
    return False, ""


def scan_file_content(path: Path) -> list[dict[str, Any]]:
    """Scan a single text file for secrets. Returns list of {line, rule}."""
    findings: list[dict[str, Any]] = []
    try:
        with path.open("rb") as fh:
            raw = fh.read(MAX_SCAN_BYTES)
    except OSError:
        return findings

    if b"\x00" in raw[:8192]:
        return findings

    text = raw.decode("utf-8", errors="replace")
    seen: set[tuple[int, str]] = set()

    for lineno, line in enumerate(text.splitlines(), start=1):
        if "secret-scan: ignore" in line:
            continue
        stripped = line.strip()
        if not stripped:
            continue

        if PRIVATE_KEY_RE.search(line):
            key = (lineno, "private key")
            if key not in seen:
                seen.add(key)
                findings.append({"line": lineno, "rule": "private key"})
            continue

        for rule_name, rx in TOKEN_PREFIX_RULES:
            if rx.search(line):
                key = (lineno, rule_name)
                if key not in seen:
                    seen.add(key)
                    findings.append({"line": lineno, "rule": rule_name})

        # Skip pure comments for generic key=value checks
        if stripped.startswith(("#", "//", "--", "/*", "*")):
            continue

        for m in JSON_SECRET_RE.finditer(line):
            field, val = m.group(1), m.group(2)
            if not _is_placeholder(val):
                rule = f"json {field.lower()}"
                key = (lineno, rule)
                if key not in seen:
                    seen.add(key)
                    findings.append({"line": lineno, "rule": rule})

        m = KV_SECRET_RE.match(line)
        if m:
            field, val = m.group(1), m.group(2)
            # Ignore code expressions / function calls / flags
            if not _is_placeholder(val) and not val.startswith(("-", ".")):
                rule = f"credential assignment ({field})"
                key = (lineno, rule)
                if key not in seen:
                    seen.add(key)
                    findings.append({"line": lineno, "rule": rule})

    return findings


def _noise_reason(path: Path, rel_within: str) -> str | None:
    parts = [p.lower() for p in Path(rel_within).parts[:-1]]
    for part in parts:
        if part in NOISE_DIR_NAMES or part.startswith("fscache"):
            return f"runtime dir ({part}/)"

    name = path.name
    for glob_pat, reason in NOISE_BASENAME_GLOBS:
        if fnmatch.fnmatch(name, glob_pat):
            return reason
    return None


def classify_file(
    path: Path,
    *,
    rel_home: str | None = None,
    rel_within: str | None = None,
    sensitive_patterns: list[str] | None = None,
    ignore_patterns: list[str] | None = None,
) -> dict[str, Any]:
    """Classify a single filesystem entry into secret/noise/binary/empty/large/config."""
    rel_h = rel_home or path.name
    rel_w = rel_within or rel_h

    try:
        st = path.lstat()
    except OSError as exc:
        return {
            "path": str(path),
            "rel": rel_w,
            "rel_home": rel_h,
            "category": "noise",
            "reason": f"unreadable ({exc.strerror})",
            "size": 0,
            "findings": [],
        }

    mode = st.st_mode
    if stat.S_ISSOCK(mode) or stat.S_ISFIFO(mode):
        return {
            "path": str(path),
            "rel": rel_w,
            "rel_home": rel_h,
            "category": "noise",
            "reason": "socket/fifo",
            "size": 0,
            "findings": [],
        }

    if stat.S_ISLNK(mode) and not path.exists():
        return {
            "path": str(path),
            "rel": rel_w,
            "rel_home": rel_h,
            "category": "noise",
            "reason": "broken symlink",
            "size": 0,
            "findings": [],
        }

    size = st.st_size
    name = path.name

    # 1. Explicit sensitive filename/path patterns
    if sensitive_patterns:
        matched = match_pattern_list(rel_h, sensitive_patterns)
        if matched:
            return {
                "path": str(path),
                "rel": rel_w,
                "rel_home": rel_h,
                "category": "secret",
                "reason": f"matches sensitive pattern ({matched})",
                "size": size,
                "findings": [{"line": 0, "rule": f"sensitive path ({matched})"}],
            }

    for glob_pat in SENSITIVE_BASENAME_GLOBS:
        if fnmatch.fnmatch(name.lower(), glob_pat.lower()):
            # Public keys are safe
            if name.endswith(".pub"):
                break
            return {
                "path": str(path),
                "rel": rel_w,
                "rel_home": rel_h,
                "category": "secret",
                "reason": f"sensitive filename ({glob_pat})",
                "size": size,
                "findings": [{"line": 0, "rule": f"sensitive filename ({glob_pat})"}],
            }

    # 2. Noise paths/filenames (checked before content scan except secrets?)
    # Always check text content for secrets BEFORE declaring noise if it's a small
    # non-log text file (e.g., cloudflare/config/default.json).
    noise = _noise_reason(path, rel_w)
    if noise is None and ignore_patterns:
        ign = match_pattern_list(rel_h, ignore_patterns)
        if ign:
            noise = f"ignored pattern ({ign})"

    if noise is not None:
        return {
            "path": str(path),
            "rel": rel_w,
            "rel_home": rel_h,
            "category": "noise",
            "reason": noise,
            "size": size,
            "findings": [],
        }

    # 3. Empty files
    if size == 0:
        return {
            "path": str(path),
            "rel": rel_w,
            "rel_home": rel_h,
            "category": "empty",
            "reason": "empty file (0B)",
            "size": 0,
            "findings": [],
        }

    # 4. Binary files
    is_bin, bin_reason = is_binary_file(path)
    if is_bin:
        return {
            "path": str(path),
            "rel": rel_w,
            "rel_home": rel_h,
            "category": "binary",
            "reason": bin_reason,
            "size": size,
            "findings": [],
        }

    # 5. Content secret scan
    findings = scan_file_content(path)
    if findings:
        rules = sorted({f["rule"] for f in findings})
        return {
            "path": str(path),
            "rel": rel_w,
            "rel_home": rel_h,
            "category": "secret",
            "reason": ", ".join(rules[:3]),
            "size": size,
            "findings": findings,
        }

    # 6. Large text files
    if size > LARGE_TEXT_BYTES:
        return {
            "path": str(path),
            "rel": rel_w,
            "rel_home": rel_h,
            "category": "large",
            "reason": f"large text file ({size // 1024}KB)",
            "size": size,
            "findings": [],
        }

    return {
        "path": str(path),
        "rel": rel_w,
        "rel_home": rel_h,
        "category": "config",
        "reason": "text config",
        "size": size,
        "findings": [],
    }


def classify_target(
    target: Path,
    *,
    home_dir: Path | None = None,
    dotfiles_dir: Path | None = None,
    max_files: int = 500,
) -> dict[str, Any]:
    """Walk a candidate file or directory and classify every entry."""
    df_dir = dotfiles_dir or default_dotfiles_dir()
    patterns_dir = df_dir / "scripts" / "patterns"
    sens = load_pattern_file(patterns_dir / "sensitive.txt")
    ign = load_pattern_file(patterns_dir / "ignore.txt")

    home = home_dir or Path.home()

    def to_rel_home(p: Path) -> str:
        try:
            return str(p.relative_to(home))
        except ValueError:
            return p.name

    buckets: dict[str, list[dict[str, Any]]] = {
        "config": [],
        "secret": [],
        "noise": [],
        "binary": [],
        "empty": [],
        "large": [],
    }
    truncated = False
    scanned = 0

    if target.is_file() or target.is_symlink():
        info = classify_file(
            target,
            rel_home=to_rel_home(target),
            rel_within=target.name,
            sensitive_patterns=sens,
            ignore_patterns=ign,
        )
        buckets[info["category"]].append(info)
        scanned = 1
    elif target.is_dir():
        for root, dirs, files in os.walk(target, followlinks=False):
            root_path = Path(root)
            # Prune huge noise directories early, recording them as noise once
            kept_dirs = []
            for d in sorted(dirs):
                d_path = root_path / d
                if d.lower() in NOISE_DIR_NAMES or d.lower().startswith("fscache"):
                    rel_w = str(d_path.relative_to(target)) + "/"
                    buckets["noise"].append({
                        "path": str(d_path),
                        "rel": rel_w,
                        "rel_home": to_rel_home(d_path),
                        "category": "noise",
                        "reason": f"runtime dir ({d}/)",
                        "size": 0,
                        "findings": [],
                    })
                    continue
                kept_dirs.append(d)
            dirs[:] = kept_dirs

            for fname in sorted(files):
                if scanned >= max_files:
                    truncated = True
                    break
                fpath = root_path / fname
                rel_w = str(fpath.relative_to(target))
                info = classify_file(
                    fpath,
                    rel_home=to_rel_home(fpath),
                    rel_within=rel_w,
                    sensitive_patterns=sens,
                    ignore_patterns=ign,
                )
                buckets[info["category"]].append(info)
                scanned += 1
            if truncated:
                break

    config_bytes = sum(f["size"] for f in buckets["config"])
    total_bytes = sum(
        f["size"] for lst in buckets.values() for f in lst
    )

    return {
        "target": str(target),
        "rel_home": to_rel_home(target),
        "is_dir": target.is_dir() and not target.is_symlink(),
        "scanned": scanned,
        "truncated": truncated,
        "config_bytes": config_bytes,
        "total_bytes": total_bytes,
        "buckets": buckets,
    }


def check_repo_files(repo_dir: Path, rel_paths: list[str]) -> list[dict[str, Any]]:
    """Check repo-relative files for secrets (used by review and pre-commit)."""
    patterns_dir = repo_dir / "scripts" / "patterns"
    sens = load_pattern_file(patterns_dir / "sensitive.txt")

    issues: list[dict[str, Any]] = []
    for rel in rel_paths:
        norm = rel.lstrip("./")
        if any(norm == p or norm.startswith(p) for p in SELF_EXCLUDED_REPO_PREFIXES):
            continue
        full = repo_dir / norm
        if not full.is_file():
            continue

        # Derive home-relative path when inside stow/<pkg>/...
        rel_home = norm
        if norm.startswith("stow/"):
            parts = norm.split("/", 2)
            if len(parts) == 3:
                rel_home = parts[2]

        # Check private key in stow/ssh/.ssh/keys/ without .pub
        if norm.startswith("stow/ssh/.ssh/keys/") and not norm.endswith(".pub"):
            issues.append({
                "file": norm,
                "severity": "block",
                "reason": "private SSH key in keys/ (missing .pub extension)",
                "findings": [{"line": 0, "rule": "ssh private key path"}],
            })
            continue

        # Inside stow/, enforce full sensitive path + content check
        if norm.startswith("stow/"):
            info = classify_file(
                full,
                rel_home=rel_home,
                rel_within=rel_home,
                sensitive_patterns=sens,
                ignore_patterns=None,
            )
            if info["category"] == "secret":
                issues.append({
                    "file": norm,
                    "severity": "block",
                    "reason": info["reason"],
                    "findings": info["findings"],
                })
                continue
        else:
            # Outside stow/ (scripts, tools, docs): run content-only secret scan
            findings = scan_file_content(full)
            if findings:
                rules = sorted({f["rule"] for f in findings})
                issues.append({
                    "file": norm,
                    "severity": "block",
                    "reason": ", ".join(rules[:3]),
                    "findings": findings,
                })
                continue

    return issues


# ── CLI ──────────────────────────────────────────────────────────────────────

def cmd_check(args: argparse.Namespace) -> int:
    repo = Path(args.repo).resolve() if args.repo else default_dotfiles_dir()
    files: list[str] = []
    for p in args.paths:
        path = Path(p)
        if not path.is_absolute():
            cand = repo / path
            if cand.exists():
                path = cand
        if path.is_dir():
            for root, _, fnames in os.walk(path):
                for fn in sorted(fnames):
                    fp = Path(root) / fn
                    try:
                        files.append(str(fp.relative_to(repo)))
                    except ValueError:
                        files.append(str(fp))
        else:
            try:
                files.append(str(path.resolve().relative_to(repo)))
            except ValueError:
                files.append(str(path))

    # Support paths outside repo as direct file scans
    issues: list[dict[str, Any]] = []
    repo_rels: list[str] = []
    for f in files:
        p = Path(f)
        if p.is_absolute() and p.is_file():
            info = classify_file(p, rel_home=p.name, rel_within=p.name)
            if info["category"] == "secret":
                issues.append({
                    "file": str(p),
                    "severity": "block",
                    "reason": info["reason"],
                    "findings": info["findings"],
                })
        else:
            repo_rels.append(f)

    if repo_rels:
        issues.extend(check_repo_files(repo, repo_rels))

    if args.json:
        print(json.dumps({"issues": issues}, indent=2))
    else:
        for item in issues:
            lines = ", ".join(
                f"L{f['line']}: {f['rule']}" if f["line"] else f["rule"]
                for f in item["findings"][:3]
            )
            print(f"{item['file']}: {lines or item['reason']}")

    return 1 if issues else 0


def cmd_staged(args: argparse.Namespace) -> int:
    repo = Path(args.repo).resolve() if args.repo else Path.cwd()
    res = subprocess.run(
        ["git", "-C", str(repo), "diff", "--cached", "--name-only", "--diff-filter=ACM", "-z"],
        capture_output=True,
        check=False,
    )
    if res.returncode != 0:
        return 0
    staged = [s for s in res.stdout.decode("utf-8", errors="replace").split("\0") if s]
    issues = check_repo_files(repo, staged)

    if args.json:
        print(json.dumps({"issues": issues}, indent=2))
    else:
        for item in issues:
            lines = ", ".join(
                f"L{f['line']}: {f['rule']}" if f["line"] else f["rule"]
                for f in item["findings"][:3]
            )
            print(f"{item['file']}: {lines or item['reason']}")
    return 1 if issues else 0


def cmd_classify(args: argparse.Namespace) -> int:
    target = Path(args.path).expanduser()
    df_dir = Path(args.dotfiles).resolve() if args.dotfiles else default_dotfiles_dir()
    home_dir = Path(args.home).expanduser() if args.home else Path.home()
    result = classify_target(target, home_dir=home_dir, dotfiles_dir=df_dir)
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        for cat in ("config", "secret", "noise", "binary", "empty", "large"):
            items = result["buckets"][cat]
            if not items:
                continue
            print(f"{cat} ({len(items)}):")
            for item in items:
                print(f"  {item['rel']}  [{item['reason']}]")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Dotfiles secret and hygiene scanner")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_check = sub.add_parser("check", help="Check files/dirs for secrets")
    p_check.add_argument("--repo", help="Dotfiles repo root")
    p_check.add_argument("--json", action="store_true")
    p_check.add_argument("paths", nargs="+")
    p_check.set_defaults(func=cmd_check)

    p_staged = sub.add_parser("staged", help="Check git staged files for secrets")
    p_staged.add_argument("--repo", help="Git repository root")
    p_staged.add_argument("--json", action="store_true")
    p_staged.set_defaults(func=cmd_staged)

    p_cls = sub.add_parser("classify", help="Classify files inside a path")
    p_cls.add_argument("--dotfiles", help="Dotfiles repo root")
    p_cls.add_argument("--home", help="Home directory")
    p_cls.add_argument("--json", action="store_true")
    p_cls.add_argument("path")
    p_cls.set_defaults(func=cmd_classify)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
