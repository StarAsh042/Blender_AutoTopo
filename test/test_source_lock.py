"""Behaviour guard for the source-object lock (item 3).

Runs under Blender background mode. Verifies the lock is idempotent and
that every exit path converges back to unlocked: a missed release would
leave the user mesh permanently unselectable.
"""
import os, sys
_TEST_DIR = os.path.dirname(os.path.abspath(__file__))
_PROJECT_ROOT = os.path.dirname(_TEST_DIR)
_PACKAGE_PARENT = os.path.dirname(_PROJECT_ROOT)
for _p in (_TEST_DIR, _PACKAGE_PARENT):
    if _p not in sys.path:
        sys.path.insert(0, _p)


BLENDER_TEST = True


def _run():
    import bpy
    import Blender_AutoTopology
    from Blender_AutoTopology.ui import operators as ops

    Blender_AutoTopology.register()
    print("=== source lock test ===")

    bpy.ops.mesh.primitive_cube_add()
    obj = bpy.context.active_object
    assert obj is not None
    assert not obj.hide_select, "precondition: object starts selectable"
    assert obj.select_get(), "precondition: object starts selected"

    ops._set_source_locked(obj, True)
    assert obj.hide_select, "lock must set hide_select"
    assert not obj.hide_get(), "lock must keep the object visible"
    assert not obj.select_get(), "lock must deselect the source"
    print("locked ok")

    ops._set_source_locked(obj, True)
    assert obj.hide_select and not obj.hide_get() and not obj.select_get(), "double lock must stay locked"
    print("double lock is a no-op")

    ops._set_source_locked(obj, False)
    assert not obj.hide_select, "unlock must restore hide_select"
    assert obj.select_get(), "unlock must restore selection"
    assert not obj.hide_get(), "unlock must keep visibility"
    print("unlocked ok")

    ops._release_source_lock()
    ops._release_source_lock()
    assert not obj.hide_select
    print("double unlock is a no-op")

    for _ in range(3):
        ops._set_source_locked(obj, True)
        ops._release_source_lock()
    assert not obj.hide_select and not obj.hide_get() and obj.select_get()
    print("cycles converge to unlocked")

    Blender_AutoTopology.unregister()
    print("=== SOURCE LOCK TEST PASSED ===")


def test_source_lock():
    import pytest
    pytest.importorskip("bpy", reason="requires Blender background mode")
    _run()


if __name__ == "__main__":
    _run()