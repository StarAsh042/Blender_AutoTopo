"""Package Blender_AutoTopology into a Blender-installable zip.

Produces dist/Blender_AutoTopology-<version>.zip with every addon file under a
top-level ``Blender_AutoTopology/`` directory, excluding dev/CI artifacts:
agent and plan-mode scratch directories, ``deliverables``, ``dist``,
``.pytest_cache``, ``.github`` (CI config), any ``__pycache__`` tree,
any ``target`` tree (Rust build output), and stray ``.zip`` bundles
inside ``bin/``.

Development scratch is excluded by *name at any depth*, not by path.
A checkout can hold a ``.agents/worktrees/<branch>/`` snapshot of the
whole project plus editor scratch files at the root, and walking into
either ships a duplicate addon and megabytes of unrelated files.
"""

import ast
import os
import re
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PREFIX = "Blender_AutoTopology"


def addon_version() -> str:
    """Read bl_info version from the addon without importing bpy."""
    init_path = os.path.join(ROOT, "__init__.py")
    with open(init_path, "r", encoding="utf-8") as fh:
        tree = ast.parse(fh.read(), filename=init_path)
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id == "bl_info" for t in node.targets
        ) and isinstance(node.value, ast.Dict):
            for key, value in zip(node.value.keys, node.value.values):
                if isinstance(key, ast.Constant) and key.value == "version":
                    parts = [p.value for p in value.elts]
                    return ".".join(str(p) for p in parts)
    raise RuntimeError(f"bl_info['version'] not found in {init_path}")


VERSION = addon_version()
# AUTOTOPO_DIST lets a test build into a temporary directory instead of
# overwriting the real dist/ the release flow depends on.
DIST = os.environ.get("AUTOTOPO_DIST") or os.path.join(ROOT, "dist")
OUT = os.path.join(DIST, f"Blender_AutoTopology-{VERSION}.zip")

EXCLUDE_DIRS = {
    ".workbuddy-ai",
    ".dsh-ops",
    ".workbuddy",
    # Agent and plan-mode scratch. A worktree under .agents/worktrees/
    # is a full copy of the project; shipping it doubles the archive.
    ".agents",
    ".plan-mode",
    ".claude",
    ".cursor",
    "fbx",
    "tmp",
    "deliverables",
    "dist",
    ".pytest_cache",
    "__pycache__",
    ".git",
    ".github",
    "node_modules",
    "target",
}

EXCLUDE_TOP_FILES = {
    ".gitignore",
    "package_addon.py",
    ".python-version",
    "pytest.ini",
    "requirements-dev.txt",
}

# Scratch files editors and one-off scripts leave at the repo root.
# Matched by pattern so a stray helper cannot ship just because nobody
# remembered to add it here.
# A leading single underscore marks scratch; a leading double underscore
# marks Python protocol files (__init__.py) that must ship.
EXCLUDE_TOP_PATTERNS = (
    re.compile(r"^_(?!_)[^/]*\.(py|txt|md)$"),   # _body.py, _newbody.txt
    re.compile(r"^body.*\.(txt|md)$"),
)

# Invariant: under fail-closed integrity, a shipped addon without its
# manifest (or without the native binaries the manifest covers) cannot run
# any engine. Fail the build loudly instead of producing a dead package.
REQUIRED_ENTRIES = (
    "Blender_AutoTopology/__init__.py",
    "Blender_AutoTopology/bin/integrity.json",
    "Blender_AutoTopology/bin/autotopo_native.dll",
    "Blender_AutoTopology/bin/quadwild/lib_quadwild.dll",
    "Blender_AutoTopology/bin/quadwild/lib_quadpatches.dll",
    "Blender_AutoTopology/bin/autoremesher/autoremesher.exe",
    "Blender_AutoTopology/bin/quadriflow/quadriflow.exe",
)


def should_skip(dirpath, names):
    """Return names to skip at this directory level."""
    skip = set()
    for n in names:
        full = os.path.join(dirpath, n)
        if os.path.isdir(full):
            if n in EXCLUDE_DIRS:
                skip.add(n)
        else:
            # stray zip bundles that shouldn't ship (e.g. bin/*.zip)
            if n.lower().endswith(".zip"):
                skip.add(n)
            if dirpath == ROOT:
                if n in EXCLUDE_TOP_FILES:
                    skip.add(n)
                elif any(p.match(n) for p in EXCLUDE_TOP_PATTERNS):
                    skip.add(n)
    return skip


def main():
    if not os.path.isdir(DIST):
        os.makedirs(DIST)
    # fresh archive
    if os.path.exists(OUT):
        os.remove(OUT)

    entries = []
    for dirpath, dirnames, filenames in os.walk(ROOT):
        rel_dir = os.path.relpath(dirpath, ROOT)
        skip = should_skip(dirpath, dirnames + filenames)
        # prune dirnames in-place so walk doesn't descend
        dirnames[:] = [d for d in dirnames if d not in skip]
        filenames = [f for f in filenames if f not in skip]

        for f in filenames:
            full = os.path.join(dirpath, f)
            rel = os.path.relpath(full, ROOT)
            arcname = os.path.join(PREFIX, rel).replace(os.sep, "/")
            entries.append((full, arcname))

    entries.sort(key=lambda x: x[1])

    arcnames = {arc for _full, arc in entries}
    missing = [e for e in REQUIRED_ENTRIES if e not in arcnames]
    if missing:
        raise RuntimeError(
            "打包缺少必需文件（fail-closed 完整性校验下插件将无法运行）："
            + ", ".join(missing)
        )

    total_bytes = 0
    with zipfile.ZipFile(OUT, "w", zipfile.ZIP_DEFLATED) as z:
        for full, arcname in entries:
            z.write(full, arcname)
            total_bytes += os.path.getsize(full)

    size_mb = total_bytes / (1024 * 1024)
    print(f"Wrote {OUT}")
    print(f"  entries: {len(entries)}")
    print(f"  uncompressed: {size_mb:.2f} MB")
    print(f"  archive size: {os.path.getsize(OUT) / (1024 * 1024):.2f} MB")


if __name__ == "__main__":
    main()