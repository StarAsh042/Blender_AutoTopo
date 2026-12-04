"""Verify release_native_libs lifts the Windows file lock on the DLLs.

Works on temp copies of the DLLs so the shipped binaries are never
touched.

Run:
  blender --background --python test/test_dll_release.py

Requires the precompiled native libraries (bin/quadwild/*.dll); under
pytest without Blender this module is skipped, and it also skips when
the native libraries are absent.
"""
import os
import sys

_TEST_DIR = os.path.dirname(os.path.abspath(__file__))
_PROJECT_ROOT = os.path.dirname(_TEST_DIR)
_PACKAGE_PARENT = os.path.dirname(_PROJECT_ROOT)
for _p in (_TEST_DIR, _PACKAGE_PARENT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

BLENDER_TEST = True
NATIVE_TEST = True


class _Skip(Exception):
    """Raised when the assertion does not apply on this platform."""


def _run():
    # No pytest here: this module is also run directly via
    # ``blender --background --python test/test_dll_release.py``, where
    # Blender's bundled Python has no pytest. Skips and failures are
    # raised as plain exceptions; the ``test_*`` wrapper below lets pytest
    # interpret them.
    import shutil
    import tempfile
    import unittest.mock as mock

    from Blender_AutoTopology.engines.quadwild_engine import (
        release_native_libs, _bin_dir, _lib_filenames, _load_native_lib,
        is_quadwild_available,
    )

    if not is_quadwild_available():
        raise RuntimeError(
            "QuadWild native libraries not present in bin/quadwild — "
            "cannot run the DLL release test"
        )

    bin_dir = _bin_dir()
    qw_name, qp_name = _lib_filenames()

    tmp = tempfile.mkdtemp(prefix="dll_release_test_")
    qw_tmp = os.path.join(tmp, qw_name)
    qp_tmp = os.path.join(tmp, qp_name)
    shutil.copy(os.path.join(bin_dir, qw_name), qw_tmp)
    shutil.copy(os.path.join(bin_dir, qp_name), qp_tmp)

    print("=== DLL release test (temp copies) ===")
    # The temp copies live outside the addon root, so the SHA-256 manifest
    # lookup (integrity.verify_file -> rel_key_for) can never match them.
    # This test targets release_native_libs()'s Windows file-lock behaviour,
    # not the integrity gate (covered by utils/integrity tests), so verify is
    # stubbed to keep the lock test independent of the shipped manifest.
    patcher = mock.patch(
        "Blender_AutoTopology.utils.integrity.verify_file", return_value=True)
    patcher.start()
    try:
        # 1. Load the temp copies like the engine does
        lib1 = _load_native_lib(qw_tmp)
        lib2 = _load_native_lib(qp_tmp)
        print("loaded:", lib1._handle, lib2._handle)

        # 2. While loaded, delete must fail (this is the uninstall bug).
        # On Windows a loaded DLL cannot be removed; that is the behaviour
        # release_native_libs() exists to lift. Reporting this instead of
        # asserting it made the whole module pass on every platform, so the
        # lock could regress unnoticed. POSIX allows unlinking a open file,
        # so there is nothing to assert there: skip explicitly.
        if os.name != "nt":
            raise _Skip(
                "只有在 Windows 上，加载中的 DLL 才无法删除；"
                "POSIX 允许删除已打开的文件，此断言无意义"
            )
        try:
            os.remove(qw_tmp)
        except PermissionError:
            pass
        else:
            raise AssertionError(
                "加载中的 DLL 被成功删除了。release_native_libs() 存在"
                "的理由就是解除这个锁；如果锁本身不存在，卸载路径的"
                "修复就无从验证。"
            )

        # 3. Release and verify the lock is gone
        release_native_libs()
        os.remove(qw_tmp)
        os.remove(qp_tmp)
        print("OK: files deletable after release_native_libs")

        # 4. Reloading after release must work (registry cleared)
        shutil.copy(os.path.join(bin_dir, qw_name), qw_tmp)
        lib3 = _load_native_lib(qw_tmp)
        assert lib3._handle, "reload failed"
        print("OK: reload after release works, handle:", lib3._handle)
        release_native_libs()
        os.remove(qw_tmp)

        print("=== DLL RELEASE TEST PASSED ===")
    finally:
        patcher.stop()
        shutil.rmtree(tmp, ignore_errors=True)


def test_dll_release():
    import pytest
    pytest.importorskip("bpy", reason="requires Blender background mode")
    try:
        _run()
    except _Skip as exc:
        pytest.skip(str(exc))


if __name__ == "__main__":
    try:
        _run()
    except _Skip as exc:
        print("SKIPPED:", exc)
