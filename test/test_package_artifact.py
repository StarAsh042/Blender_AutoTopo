"""Packaging-artifact validation for the Blender addon zip.

Validates the archive produced by ``scripts/package_addon.py``:

* every entry is rooted at the top-level ``Blender_AutoTopology/`` directory;
* required package files/dirs are present;
* dev/CI artifacts are excluded (``deliverables/``, ``.workbuddy-ai/``,
  ``__pycache__/``, ``dist/``, and stray ``.zip`` bundles under ``bin/``);
* the native QuadWild libraries are present;
* the archive is intact (``ZipFile.testzip``) and below a size budget.

Pure pytest — no ``bpy`` needed. If the zip has not been generated yet (or is
older than the sources) the module skips with a clear message, because the
release manager rebuilds it once all contributors have finished.
"""
import os
import sys
import zipfile

import pytest

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

# Stub the addon package in ``sys.modules`` so pytest's rootdir-package
# import never executes its bpy-dependent ``__init__.py`` (the same guard
# the other pure-Python tests get via ``_pkgload``). Without it, running
# this file alone fails at setup with ``ModuleNotFoundError: bpy``.
import _pkgload  # noqa: E402

_pkgload._ensure_packages()

_PROJECT_ROOT = os.path.dirname(_HERE)
# Version has one source: bl_info in __init__.py. Load the packager by
# path (it imports no bpy) and reuse its parser instead of a literal.
import importlib.util as _ilu
_pkg_spec = _ilu.spec_from_file_location(
    "_autotopo_package_addon",
    os.path.join(_PROJECT_ROOT, "scripts", "package_addon.py"),
)
_pkg_mod = _ilu.module_from_spec(_pkg_spec)
_pkg_spec.loader.exec_module(_pkg_mod)
ZIP_PATH = os.path.join(
    _PROJECT_ROOT, "dist", f"Blender_AutoTopology-{_pkg_mod.addon_version()}.zip"
)
PREFIX = "Blender_AutoTopology/"

# Compressed archive with its native binaries is ~24.6 MB. The budget
# was 50 MB, which a duplicate-worktree leak fit inside: the archive
# reached 49.28 MB with 61 MB of .agents/ worktree files compressed in,
# and the size check still passed. 30 MB leaves headroom for binary
# growth while failing on that class of leak.
MAX_ARCHIVE_BYTES = 30 * 1024 * 1024  # 30 MB

REQUIRED_ENTRIES = (
    "Blender_AutoTopology/__init__.py",
    "Blender_AutoTopology/engines/__init__.py",
    "Blender_AutoTopology/ui/operators.py",
    "Blender_AutoTopology/utils/mesh_io.py",
    "Blender_AutoTopology/bin/quadwild/lib_quadwild.dll",
    "Blender_AutoTopology/bin/quadwild/lib_quadpatches.dll",
)

EXCLUDED_SUBSTRINGS = (
    "deliverables/",
    ".workbuddy-ai/",
    "__pycache__/",
    "/dist/",
    "/.agents/",
    "/.plan-mode/",
    "/.claude/",
    "/.cursor/",
)

# Directory names the packager excludes (mirror scripts/package_addon.py)
# so the staleness walk never treats a build/CI cache as a source file.
_WALK_EXCLUDES = {
    ".workbuddy-ai",
    ".workbuddy",
    ".dsh-ops",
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


def _fail_or_skip(message):
    """Fail in CI, skip locally.

    Locally, a missing or stale zip just means "run the packaging step
    first", so skipping is the useful behaviour. In CI the workflow builds
    the zip immediately before pytest, so the artifact is supposed to
    exist and be current. Skipping there would silently drop six checks,
    which is exactly how they went unnoticed before.
    """
    if os.environ.get("GITHUB_ACTIONS") or os.environ.get("CI"):
        pytest.fail(message + "（CI 环境下不接受跳过）")
    pytest.skip(message)


def _skip_if_stale():
    """Skip locally, fail in CI, when the artifact is missing or outdated."""
    if not os.path.exists(ZIP_PATH):
        _fail_or_skip(
            "打包产物尚未生成：先运行 `python scripts/package_addon.py` "
            f"生成 dist/Blender_AutoTopology-{_pkg_mod.addon_version()}.zip"
        )
    zip_mtime = os.path.getmtime(ZIP_PATH)
    newest = 0.0
    newest_file = ""
    for dirpath, dirnames, filenames in os.walk(_PROJECT_ROOT):
        dirnames[:] = [d for d in dirnames if d not in _WALK_EXCLUDES]
        for name in filenames:
            if name.lower().endswith(".zip"):
                continue
            path = os.path.join(dirpath, name)
            try:
                mtime = os.path.getmtime(path)
                rel = os.path.relpath(path, _PROJECT_ROOT)
            except (OSError, ValueError):
                # e.g. a stray file whose name is a Windows device (nul/con);
                # it cannot be part of the shipped artifact.
                continue
            if mtime > newest:
                newest, newest_file = mtime, rel
    if newest > zip_mtime + 1:
        _fail_or_skip(
            f"打包产物已过期（{newest_file} 比 zip 更新）：重新运行 "
            "`python scripts/package_addon.py` 后重试"
        )


def _names():
    with zipfile.ZipFile(ZIP_PATH) as zf:
        return zf.namelist()


def test_archive_exists_and_intact():
    _skip_if_stale()
    with zipfile.ZipFile(ZIP_PATH) as zf:
        assert zf.testzip() is None, "zip 内部 CRC 校验失败（文件损坏）"


def test_top_level_prefix():
    _skip_if_stale()
    names = _names()
    assert names, "zip 为空"
    bad = [n for n in names if not n.startswith(PREFIX)]
    assert not bad, f"存在非 Blender_AutoTopology/ 顶层条目: {bad[:5]}"


def test_required_entries_present():
    _skip_if_stale()
    names = set(_names())
    missing = [entry for entry in REQUIRED_ENTRIES if entry not in names]
    assert not missing, f"缺少关键文件: {missing}"


def test_dev_artifacts_excluded():
    _skip_if_stale()
    names = _names()
    leaked = [
        n for n in names if any(sub in n for sub in EXCLUDED_SUBSTRINGS)
    ]
    assert not leaked, f"开发产物被打包: {leaked[:5]}"
    stray_zip = [
        n for n in names
        if n.startswith(PREFIX + "bin/") and n.lower().endswith(".zip")
    ]
    assert not stray_zip, f"bin/ 下残留 .zip 被打包: {stray_zip}"


def test_root_scratch_files_excluded():
    """One-off helpers at the repo root are not part of the addon.

    A leading single underscore marks scratch; a leading double
    underscore marks a Python protocol file (``__init__.py``) that must
    ship, so the check has to distinguish the two.
    """
    _skip_if_stale()
    names = _names()
    scratch = []
    for name in names:
        if not name.startswith(PREFIX):
            continue
        tail = name[len(PREFIX):]
        if not tail or "/" in tail:
            continue
        if tail.startswith("_") and not tail.startswith("__"):
            scratch.append(tail)
    assert not scratch, f"根目录临时脚本被打包: {scratch[:5]}"


def test_archive_size_budget():
    _skip_if_stale()
    size = os.path.getsize(ZIP_PATH)
    assert size < MAX_ARCHIVE_BYTES, (
        f"归档体积 {size / 1024 / 1024:.1f}MB 超过 "
        f"{MAX_ARCHIVE_BYTES / 1024 / 1024:.0f}MB 预算"
    )
