#!/usr/bin/env python3
"""Content-aware config candidate scanner for dotfiles.

Scans ~ and ~/.config (depth 1) for unmanaged configs matching adopt patterns,
inspects candidate contents using secret-scan.py, suppresses pure-noise/empty/
secret-only directories, respects snoozes, and writes structured JSON to
$DOTFILES_STATE_DIR/candidates.json.

Never moves, copies, or symlinks anything.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import sys
import tempfile
import time
from pathlib import Path
from typing import Any


def _load_secret_scan():
    mod_path = Path(__file__).resolve().parent / "secret-scan.py"
    spec = importlib.util.spec_from_file_location("secret_scan", mod_path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


secret_scan = _load_secret_scan()


def human_bytes(n: int) -> str:
    val = float(n)
    for unit in ("B", "KB", "MB", "GB"):
        if val < 1024 or unit == "GB":
            return f"{int(val)}{unit}" if unit == "B" else f"{val:.1f}{unit}"
        val /= 1024.0
    return f"{n}B"


def derive_package_name(rel_path: str, adopt_map: dict[str, str]) -> str:
    if rel_path in adopt_map and adopt_map[rel_path]:
        return adopt_map[rel_path]
    if rel_path.startswith(".config/"):
        raw = rel_path[len(".config/"):].split("/", 1)[0]
        # Strip leading dot so .wrangler -> wrangler (never hidden stow packages)
        pkg = raw.lstrip(".")
        # Strip common config extension for top-level files like .config/starship.toml
        if "." in pkg and "/" not in rel_path[len(".config/"):]:
            stem = Path(pkg).stem
            if stem:
                pkg = stem
        return pkg or raw
    if rel_path.startswith(".") and "/" not in rel_path:
        base = rel_path.lstrip(".")
        if base.endswith("rc") and len(base) > 2:
            return base[:-2]
        return base.split(".", 1)[0].split("_", 1)[0] or base
    return rel_path.lstrip(".").split("/", 1)[0]


def load_adopt_map(path: Path) -> tuple[list[str], dict[str, str]]:
    patterns: list[str] = []
    mapping: dict[str, str] = {}
    if not path.is_file():
        return patterns, mapping
    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if ":" in line:
            pat, pkg = line.split(":", 1)
            pat, pkg = pat.strip(), pkg.strip()
            patterns.append(pat)
            if pkg:
                mapping[pat] = pkg
        else:
            patterns.append(line)
    return patterns, mapping


def load_snoozed(state_dir: Path, now: int) -> dict[str, int]:
    path = state_dir / "snoozed.tsv"
    active: dict[str, int] = {}
    if not path.is_file():
        return active
    changed = False
    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "\t" not in line:
            continue
        rel, ts_str = line.split("\t", 1)
        try:
            expiry = int(ts_str.strip())
        except ValueError:
            changed = True
            continue
        if expiry > now:
            active[rel.strip()] = expiry
        else:
            changed = True
    if changed:
        save_snoozed(state_dir, active)
    return active


def save_snoozed(state_dir: Path, entries: dict[str, int]) -> None:
    state_dir.mkdir(parents=True, exist_ok=True)
    path = state_dir / "snoozed.tsv"
    lines = [f"{rel}\t{ts}\n" for rel, ts in sorted(entries.items())]
    tmp = path.with_suffix(".tsv.tmp")
    tmp.write_text("".join(lines), encoding="utf-8")
    os.replace(tmp, path)


def _symlink_points_into_stow(path: Path, stow_dir: Path) -> bool:
    if not path.is_symlink():
        return False
    try:
        raw_target = os.readlink(path)
    except OSError:
        return False
    if "/dotfiles/stow/" in raw_target:
        return True
    try:
        resolved = path.resolve(strict=False)
        stow_resolved = stow_dir.resolve(strict=False)
        resolved.relative_to(stow_resolved)
        return True
    except (OSError, ValueError):
        return False


def is_managed_by_stow(
    full_path: Path,
    rel_path: str,
    stow_dir: Path,
    adopt_map: dict[str, str],
) -> bool:
    if _symlink_points_into_stow(full_path, stow_dir):
        return True

    pkg = derive_package_name(rel_path, adopt_map)
    if pkg and (stow_dir / pkg / rel_path).exists():
        return True

    # Also check legacy dot-prefixed package name if any
    if rel_path.startswith(".config/"):
        raw_pkg = rel_path[len(".config/"):].split("/", 1)[0]
        if raw_pkg and (stow_dir / raw_pkg / rel_path).exists():
            return True

    # Handle --no-folding directories where child files are symlinked into stow/
    if full_path.is_dir():
        max_depth = 3
        base_depth = len(full_path.parts)
        for root, dirs, files in os.walk(full_path, followlinks=False):
            root_path = Path(root)
            depth = len(root_path.parts) - base_depth
            for name in files:
                if _symlink_points_into_stow(root_path / name, stow_dir):
                    return True
            for d in list(dirs):
                if _symlink_points_into_stow(root_path / d, stow_dir):
                    return True
            if depth >= max_depth:
                dirs[:] = []

    return False


def iter_home_candidates(home: Path) -> list[str]:
    found: list[str] = []
    try:
        for entry in sorted(home.iterdir(), key=lambda p: p.name):
            if entry.name.startswith(".") and entry.name not in (".", ".."):
                found.append(entry.name)
    except OSError:
        pass

    cfg_dir = home / ".config"
    if cfg_dir.is_dir():
        try:
            for entry in sorted(cfg_dir.iterdir(), key=lambda p: p.name):
                found.append(f".config/{entry.name}")
        except OSError:
            pass

    return found


def summarize_suppressed(buckets: dict[str, list[dict[str, Any]]]) -> str:
    parts: list[str] = []
    if buckets["secret"]:
        n = len(buckets["secret"])
        parts.append(f"{n} secret" + ("" if n == 1 else "s"))
    if buckets["noise"]:
        parts.append(f"{len(buckets['noise'])} noise")
    if buckets["binary"]:
        parts.append(f"{len(buckets['binary'])} binary")
    if buckets["empty"]:
        parts.append(f"{len(buckets['empty'])} empty")
    if buckets["large"]:
        parts.append(f"{len(buckets['large'])} large (>512KB)")
    return ", ".join(parts) if parts else "empty directory"


def run_scan(home: Path, dotfiles_dir: Path, state_dir: Path) -> dict[str, Any]:
    stow_dir = dotfiles_dir / "stow"
    patterns_dir = dotfiles_dir / "scripts" / "patterns"

    sens_patterns = secret_scan.load_pattern_file(patterns_dir / "sensitive.txt")
    ign_patterns = secret_scan.load_pattern_file(patterns_dir / "ignore.txt")
    adopt_patterns, adopt_map = load_adopt_map(patterns_dir / "adopt.txt")

    now = int(time.time())
    snoozed_map = load_snoozed(state_dir, now)

    candidates: list[dict[str, Any]] = []
    suppressed: list[dict[str, Any]] = []
    snoozed: list[dict[str, Any]] = []

    for rel_path in iter_home_candidates(home):
        full_path = home / rel_path
        if not full_path.exists() or full_path.is_symlink():
            continue
        if is_managed_by_stow(full_path, rel_path, stow_dir, adopt_map):
            continue

        # Top-level sensitive / ignore checks
        sens_match = secret_scan.match_pattern_list(rel_path, sens_patterns)
        if sens_match:
            continue
        ign_match = secret_scan.match_pattern_list(rel_path, ign_patterns)
        if ign_match:
            continue
        if not secret_scan.match_pattern_list(rel_path, adopt_patterns):
            continue

        if rel_path in snoozed_map:
            days_left = max(1, (snoozed_map[rel_path] - now + 86399) // 86400)
            snoozed.append({
                "rel_path": rel_path,
                "expires_at": snoozed_map[rel_path],
                "days_left": days_left,
            })
            continue

        report = secret_scan.classify_target(
            full_path, home_dir=home, dotfiles_dir=dotfiles_dir
        )
        buckets = report["buckets"]
        configs = buckets["config"]
        secrets = buckets["secret"]

        pkg = derive_package_name(rel_path, adopt_map)

        if not configs:
            suppressed.append({
                "rel_path": rel_path,
                "package": pkg,
                "reason": summarize_suppressed(buckets),
                "secret_count": len(secrets),
                "noise_count": len(buckets["noise"]) + len(buckets["binary"]) + len(buckets["empty"]),
            })
            continue

        candidates.append({
            "rel_path": rel_path,
            "package": pkg,
            "is_dir": report["is_dir"],
            "configs": [
                {"rel": c["rel"], "rel_home": c["rel_home"], "size": c["size"]}
                for c in configs
            ],
            "secrets": [
                {"rel": s["rel"], "rel_home": s["rel_home"], "reason": s["reason"]}
                for s in secrets
            ],
            "large": [
                {"rel": l["rel"], "rel_home": l["rel_home"], "size": l["size"]}
                for l in buckets["large"]
            ],
            "noise_count": len(buckets["noise"]) + len(buckets["binary"]) + len(buckets["empty"]),
            "config_bytes": report["config_bytes"],
            "total_bytes": report["total_bytes"],
            "truncated": report["truncated"],
        })

    result = {
        "scanned_at": now,
        "candidates": candidates,
        "suppressed": suppressed,
        "snoozed": snoozed,
    }

    state_dir.mkdir(parents=True, exist_ok=True)
    cand_json = state_dir / "candidates.json"
    fd, tmp_name = tempfile.mkstemp(prefix=".cand-", dir=str(state_dir))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(result, fh, indent=2)
            fh.write("\n")
        os.replace(tmp_name, cand_json)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise

    (state_dir / "last-scan").write_text(f"{now}\n", encoding="utf-8")

    # Clean up legacy flat candidates.txt if left over
    legacy = state_dir / "candidates.txt"
    if legacy.exists():
        try:
            legacy.unlink()
        except OSError:
            pass

    return result


def print_human(result: dict[str, Any], show_all: bool, color: bool) -> None:
    B = "\033[1m" if color else ""
    D = "\033[2m" if color else ""
    G = "\033[0;32m" if color else ""
    Y = "\033[1;33m" if color else ""
    R = "\033[0;31m" if color else ""
    N = "\033[0m" if color else ""

    cands = result["candidates"]
    suppressed = result["suppressed"]
    snoozed = result["snoozed"]

    if not cands:
        print(f"  {G}✓{N} No new configs.")
    else:
        print(f"  {B}New configs{N} {D}· {len(cands)}{N}")
        print()
        for c in cands:
            print(f"  {B}~/{c['rel_path']}{N}")
            for f in c["configs"][:5]:
                print(f"    {f['rel']:<26} {D}{human_bytes(f['size'])}{N}")
            if len(c["configs"]) > 5:
                print(f"    {D}… +{len(c['configs']) - 5} more{N}")
            for s in c["secrets"][:4]:
                print(f"    {Y}{s['rel']:<26}{N} {R}secret{N}")
            if c["noise_count"]:
                print(f"    {D}{c['noise_count']} noise omitted{N}")
            print()
        print(f"  {D}dotfiles review · dotfiles adopt <path>{N}")

    if show_all:
        if suppressed:
            print()
            print(f"  {D}Auto-suppressed ({len(suppressed)}):{N}")
            for s in suppressed:
                print(f"    {D}· {s['rel_path']:<26} ({s['reason']}){N}")
        if snoozed:
            print()
            print(f"  {D}Snoozed ({len(snoozed)}):{N}")
            for s in snoozed:
                print(f"    {D}· {s['rel_path']:<26} ({s['days_left']}d left){N}")
    elif suppressed or snoozed:
        notes = []
        if suppressed:
            notes.append(f"{len(suppressed)} noise/secret-only suppressed")
        if snoozed:
            notes.append(f"{len(snoozed)} snoozed")
        print(f"  {D}({', '.join(notes)} — run 'dotfiles scan --all' to inspect){N}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Scan home for unmanaged dotfiles")
    parser.add_argument("-q", "--quiet", action="store_true", help="Write state silently")
    parser.add_argument("--json", action="store_true", help="Emit JSON result")
    parser.add_argument("--all", action="store_true", help="Include suppressed and snoozed items")
    args = parser.parse_args(argv)

    home = Path(os.environ.get("HOME", str(Path.home()))).expanduser()
    dotfiles_dir = Path(
        os.environ.get("DOTFILES_DIR", str(Path(__file__).resolve().parents[2]))
    ).expanduser()
    state_dir = Path(
        os.environ.get("DOTFILES_STATE_DIR", str(home / ".local" / "state" / "dotfiles"))
    ).expanduser()

    result = run_scan(home, dotfiles_dir, state_dir)

    if args.json:
        print(json.dumps(result, indent=2))
    elif not args.quiet:
        print_human(result, show_all=args.all, color=sys.stdout.isatty())
    return 0


if __name__ == "__main__":
    sys.exit(main())
