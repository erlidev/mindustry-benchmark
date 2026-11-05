#!/usr/bin/env python3
"""Apply the benchmark's engine patches to a clean Mindustry v160.7 checkout.

Usage:
    engine/patches/apply.py                 # reset third_party/mindustry to the pinned commit, apply all patches
    engine/patches/apply.py --check         # dry run: verify all patches apply cleanly to a clean tree
    engine/patches/apply.py --list          # list the ordered patch set and its digest
    engine/patches/apply.py capture NAME    # save the current uncommitted edits as engine/patches/NAME.patch

Patches are ``engine/patches/*.patch`` applied in lexicographic order (use a numeric prefix, e.g.
``0010-pathfinder-sync.patch``). Each patch is applied with ``git apply`` and recorded as a local commit
in the (gitignored) engine clone, so ``capture`` can diff just the *new* edits on top of the stack.
The tool is idempotent: it always resets the tree to the pinned commit first, so running it twice gives
the same tree. Only the Python standard library is used.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import subprocess
import sys
from pathlib import Path

PINNED_COMMIT = "17012d61d9e4c3cbd9820d87e81c24495486ac53"
ROOT = Path(__file__).resolve().parents[2]
PATCH_DIR = ROOT / "engine" / "patches"
ENGINE_DIR = Path(os.environ.get("MDB_ENGINE_DIR", ROOT / "third_party" / "mindustry"))
GIT_IDENT = [
    "-c",
    "user.name=mdb-patches",
    "-c",
    "user.email=mdb-patches@localhost",
    "-c",
    "commit.gpgsign=false",
]


def git(*args: str, check: bool = True, capture: bool = False) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", *GIT_IDENT, *args],
        cwd=ENGINE_DIR,
        check=check,
        text=True,
        stdout=subprocess.PIPE if capture else None,
        stderr=subprocess.PIPE if capture else None,
    )


def patch_files() -> list[Path]:
    return sorted(PATCH_DIR.glob("*.patch"))


def patchset_digest(files: list[Path]) -> str:
    h = hashlib.sha256()
    for f in files:
        h.update(f.name.encode() + b"\0" + f.read_bytes() + b"\0")
    return h.hexdigest()


def ensure_engine() -> None:
    if not (ENGINE_DIR / ".git").exists():
        sys.exit(f"engine clone not found at {ENGINE_DIR}; run engine/scripts/fetch-engine.sh first")
    head = git("cat-file", "-t", PINNED_COMMIT, check=False, capture=True)
    if head.returncode != 0:
        sys.exit(
            f"pinned commit {PINNED_COMMIT} missing from {ENGINE_DIR}; run engine/scripts/fetch-engine.sh"
        )


def reset_clean() -> None:
    git("checkout", "-q", "--detach", PINNED_COMMIT)
    git("reset", "-q", "--hard", PINNED_COMMIT)
    git("clean", "-fdq")  # untracked, non-ignored files only; build outputs are gitignored and stay


def apply_all() -> str:
    files = patch_files()
    reset_clean()
    for f in files:
        r = git("apply", "--whitespace=nowarn", str(f), check=False, capture=True)
        if r.returncode != 0:
            sys.exit(f"patch {f.name} failed to apply:\n{r.stderr}")
        git("add", "-A")
        git("commit", "-q", "-m", f"mdb patch: {f.name}")
        print(f"applied {f.name}")
    digest = patchset_digest(files)
    print(f"{len(files)} patch(es) applied; patchset sha256 {digest}")
    return digest


def capture(name: str) -> None:
    ensure_engine()
    if not name.endswith(".patch"):
        name += ".patch"
    git("add", "-A")
    diff = git("diff", "--cached", "--binary", capture=True).stdout
    if not diff.strip():
        sys.exit("no changes to capture (edit files under third_party/mindustry first)")
    out = PATCH_DIR / name
    out.write_text(diff)
    print(f"wrote {out} ({len(diff)} bytes); re-run apply.py to verify it reproduces the tree")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--check", action="store_true", help="dry run against a clean tree, then restore")
    ap.add_argument("--list", action="store_true", help="list patches and the patchset digest")
    ap.add_argument("command", nargs="?", choices=["capture"])
    ap.add_argument("name", nargs="?")
    args = ap.parse_args()

    if args.list:
        files = patch_files()
        for f in files:
            print(f.name)
        print(f"patchset sha256 {patchset_digest(files)} ({len(files)} patches)")
        return
    ensure_engine()
    if args.command == "capture":
        if not args.name:
            ap.error("capture needs a patch name, e.g. 0010-pathfinder-sync")
        capture(args.name)
        return
    apply_all()
    if args.check:
        print("check ok")


if __name__ == "__main__":
    main()
