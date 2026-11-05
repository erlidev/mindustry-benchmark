# Engine patches

Everything we change in the Mindustry v160.7 source lives here as ordered `git` patch files. The engine clone
(`third_party/mindustry`, gitignored) is never edited by hand without capturing the change here: a clean clone
plus `apply.py` must reproduce the exact tree (and `engine/scripts/build-engine.sh` the jar).

## How it works

`apply.py` resets `third_party/mindustry` to the pinned commit `17012d61d9e4c3cbd9820d87e81c24495486ac53`
(`git reset --hard` + `git clean -fd`; ignored build outputs survive), then applies every
`engine/patches/*.patch` in lexicographic order with `git apply`, making one local commit per patch. It is idempotent.

```bash
python3 engine/patches/apply.py          # reset + apply all
python3 engine/patches/apply.py --list   # patch list + sha256 digest of the set
python3 engine/patches/apply.py --check  # same as apply, prints "check ok"
```

`build-engine.sh` runs it automatically and records the patchset digest in `engine/dist/assets/engine-info.properties`.

## Authoring a new patch

1. `python3 engine/patches/apply.py` (puts the tree at pinned commit + all existing patches).
2. Edit files under `third_party/mindustry/` (keep the change minimal, comment *why* with `// mdb:`).
3. `python3 engine/patches/apply.py capture 0030-short-name` - writes the diff of your uncommitted edits
   (relative to the already-applied patches) to `engine/patches/0030-short-name.patch`.
4. `python3 engine/patches/apply.py` again to prove the patch stack reproduces the tree, then
   `engine/scripts/build-engine.sh` and run the tests.
5. Commit the `.patch` file. Name patches `NNNN-topic.patch`; order matters, later patches may depend on earlier ones.
   To change an existing patch, edit it by regenerating: apply the patches before it, edit, capture over the same
   name, and re-capture the dependents (or just re-run capture in sequence).

Do not put generated or binary build products here, and never touch the pinned commit/tag.
