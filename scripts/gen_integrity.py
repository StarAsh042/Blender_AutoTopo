"""Regenerate ``bin/integrity.json`` from the bundled binaries.

Walks ``bin/`` recursively for every loadable binary (``*.dll`` /
``*.exe``) and records its SHA-256, so the addon can verify each one
before loading / executing it (see ``utils/integrity.py``).

Windows loads an executable's *same-directory* DLLs first, so a manifest
that only lists the entry executable is insufficient — a tampered sibling
dependency (e.g. ``Qt5Core.dll``) would still run. This script therefore
covers the whole ``bin/`` tree, including Qt plugin sub-directories.

Hashing and the manifest key are imported from ``utils/integrity.py`` so the
generator and the verifier can never drift apart: one implementation of
SHA-256, one definition of the relative key. Directory links / reparse
points are rejected here for the same reason the verifier rejects them —
``os.walk`` does not descend into them, so silently skipping one would
generate a manifest that looks complete while hiding tampered plugin DLLs.

Run after adding, removing or updating any bundled binary::

    python scripts/gen_integrity.py
"""

import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BIN = os.path.join(ROOT, "bin")
OUT = os.path.join(BIN, "integrity.json")
LOADABLE_EXTS = (".dll", ".exe")

if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from utils.integrity import is_link_like, rel_key_for, sha256_file  # noqa: E402


def collect_files(bin_dir=BIN):
    """Return the manifest mapping for every loadable file under ``bin_dir``.

    Raises ``RuntimeError`` when a sub-directory is a link / reparse point,
    matching ``utils.integrity.verify_tree``'s rejection of the same tree.
    """
    files = {}
    for dirpath, dirs, names in os.walk(bin_dir):
        for name in sorted(dirs):
            full = os.path.join(dirpath, name)
            if is_link_like(full):
                raise RuntimeError(
                    "拒绝符号链接/重解析点目录，无法生成可信清单：%s" % full)
        for name in sorted(names):
            if not name.lower().endswith(LOADABLE_EXTS):
                continue
            full = os.path.join(dirpath, name)
            files[rel_key_for(full)] = sha256_file(full)
    return files


def main():
    try:
        files = collect_files()
    except RuntimeError as exc:
        print("生成失败：%s" % exc, file=sys.stderr)
        return 1

    data = {
        "version": 1,
        "algorithm": "sha256",
        "files": dict(sorted(files.items())),
    }
    with open(OUT, "w", encoding="utf-8") as handle:
        json.dump(data, handle, indent=2)
        handle.write("\n")
    print("wrote %d entries to %s" % (len(files), OUT))
    return 0


if __name__ == "__main__":
    sys.exit(main())
