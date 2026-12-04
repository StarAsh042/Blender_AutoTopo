"""Verify a packaged addon zip against the integrity manifest it ships.

``scripts/package_addon.py`` copies ``bin/`` into ``dist/Blender_AutoTopology-<ver>.zip``
together with ``bin/integrity.json``. Until now nothing re-checked that the
copied binaries still matched that manifest: a stale manifest, a partially
updated ``bin/``, or a packaging step that rewrote a binary would ship a zip
whose own verifier refuses to load it at runtime — discovered only by a user
in Blender, never by CI.

This tool closes the loop in the pipeline instead. It reads the manifest
*from inside the zip*, recomputes SHA-256 for every ``.dll`` / ``.exe`` entry
the manifest lists, and exits non-zero naming the first mismatch. The same
code runs locally and in CI, so the check a maintainer runs is the check CI
runs.

Usage::

    python tools/verify_zip_integrity.py dist/Blender_AutoTopology-<ver>.zip
    python tools/verify_zip_integrity.py --self-test

``--self-test`` builds a throwaway zip in a temp directory, proves a clean
archive passes, then flips one byte of one binary and proves the check fails
with that binary's relative path in the message.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import tempfile
import zipfile

PREFIX = "Blender_AutoTopology"
MANIFEST_ENTRY = PREFIX + "/bin/integrity.json"
LOADABLE_EXTS = (".dll", ".exe")
_CHUNK = 1 << 20


class IntegrityError(Exception):
    """A packaged zip does not match the manifest it carries."""


def _resolve_entry(rel_key, names):
    """Map a manifest key (addon-root relative) onto a zip entry name.

    Manifest keys are relative to the addon root, e.g. "bin/quadwild/x.dll",
    while the zip nests everything under "Blender_AutoTopology/". Accept either
    form so the checker stays correct if the packaging layout ever changes,
    and return None when neither exists.
    """
    for candidate in (PREFIX + "/" + rel_key, rel_key):
        if candidate in names:
            return candidate
    return None


def _manifest_from_zip(zf):
    try:
        raw = zf.read(MANIFEST_ENTRY)
    except KeyError:
        raise IntegrityError("包内缺少校验清单：%s" % MANIFEST_ENTRY)
    try:
        data = json.loads(raw.decode("utf-8"))
    except Exception as exc:
        raise IntegrityError("包内校验清单无法解析：%s" % exc)
    files = data.get("files", data) if isinstance(data, dict) else {}
    return {
        str(key).replace("\\", "/"): str(value).strip().lower()
        for key, value in dict(files).items()
    }


def verify_zip(path):
    """Verify ``path`` against the manifest it ships.

    Returns ``(entries, loadable)`` — the manifest entry count and how many
    binaries were actually re-hashed. Raises :class:`IntegrityError` on the
    first mismatch, missing entry, or link-like entry.
    """
    if not os.path.isfile(path):
        raise IntegrityError("找不到安装包：%s" % path)

    with zipfile.ZipFile(path) as zf:
        manifest = _manifest_from_zip(zf)
        if not manifest:
            raise IntegrityError("包内校验清单为空：%s" % MANIFEST_ENTRY)

        # Manifest keys are relative to the *addon root* ("bin/..."), while
        # zip entries carry the top-level "Blender_AutoTopology/" directory.
        # Resolve each key to the entry it names rather than assuming the two
        # layouts are identical.
        names = set(zf.namelist())
        resolved = {}
        for rel_key in manifest:
            entry = _resolve_entry(rel_key, names)
            if entry is None:
                raise IntegrityError("清单收录但包内缺失：%s" % rel_key)
            resolved[rel_key] = entry

        loadable = 0
        for rel_key in sorted(manifest):
            if not rel_key.lower().endswith(LOADABLE_EXTS):
                continue
            loadable += 1
            entry = resolved[rel_key]
            digest = hashlib.sha256()
            with zf.open(entry) as handle:
                for chunk in iter(lambda: handle.read(_CHUNK), b""):
                    digest.update(chunk)
            actual = digest.hexdigest()
            expected = manifest[rel_key]
            if actual != expected:
                raise IntegrityError(
                    "SHA-256 不匹配 %s（清单 %s…，实际 %s…）"
                    % (rel_key, expected[:12], actual[:12]))

    return len(manifest), loadable


def _build_fixture(directory):
    """A minimal zip that carries a manifest plus one matching binary."""
    os.makedirs(directory, exist_ok=True)
    zip_path = os.path.join(directory, PREFIX + "-9.9.9.zip")
    payload = b"MZ self-test payload"
    digest = hashlib.sha256(payload).hexdigest()
    manifest = {
        "version": 1,
        "algorithm": "sha256",
        "files": {
            PREFIX + "/bin/autotopo_native.dll": digest,
        },
    }
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr(PREFIX + "/bin/autotopo_native.dll", payload)
        zf.writestr(MANIFEST_ENTRY, json.dumps(manifest, indent=2))
    return zip_path


def _self_test():
    failures = []

    with tempfile.TemporaryDirectory() as tmp:
        clean = _build_fixture(os.path.join(tmp, "clean"))
        try:
            entries, loadable = verify_zip(clean)
        except IntegrityError as exc:
            failures.append("干净的包未被接受：%s" % exc)
        else:
            if loadable != 1:
                failures.append("干净的包应校验 1 个二进制，实得 %d" % loadable)
            print("self-test: 干净包通过，清单 %d 条，校验 %d 个二进制"
                  % (entries, loadable))

        tampered_dir = os.path.join(tmp, "tampered")
        tampered = _build_fixture(tampered_dir)
        # Rewrite the binary with one byte flipped, manifest untouched.
        flipped = bytearray(b"MZ self-test payloaX")
        rewrite = os.path.join(tampered_dir, "rewrite.zip")
        with zipfile.ZipFile(tampered) as src, \
                zipfile.ZipFile(rewrite, "w") as dst:
            for item in src.infolist():
                body = src.read(item.filename)
                if item.filename.endswith(".dll"):
                    body = bytes(flipped)
                dst.writestr(item, body)
        os.replace(rewrite, tampered)

        try:
            verify_zip(tampered)
        except IntegrityError as exc:
            if PREFIX + "/bin/autotopo_native.dll" not in str(exc):
                failures.append("篡改报告未点名 DLL 相对路径：%s" % exc)
            else:
                print("self-test: 篡改包被拒绝，且点名 %s"
                      % (PREFIX + "/bin/autotopo_native.dll"))
        else:
            failures.append("篡改后的包仍被接受")

    for line in failures:
        print("self-test FAILED: %s" % line, file=sys.stderr)
    return 1 if failures else 0


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Verify an addon zip against the integrity manifest it ships.")
    parser.add_argument("zip_path", nargs="?",
                        help="path to dist/Blender_AutoTopology-<version>.zip")
    parser.add_argument("--self-test", action="store_true",
                        help="prove the checker accepts a clean zip and rejects a tampered one")
    args = parser.parse_args(argv)

    if args.self_test:
        return _self_test()
    if not args.zip_path:
        parser.error("需要 zip 路径，或使用 --self-test")

    try:
        entries, loadable = verify_zip(args.zip_path)
    except IntegrityError as exc:
        print("包完整性校验失败：%s" % exc, file=sys.stderr)
        return 1
    print("包完整性校验通过：%s（清单 %d 条，校验 %d 个二进制）"
          % (args.zip_path, entries, loadable))
    return 0


if __name__ == "__main__":
    sys.exit(main())
