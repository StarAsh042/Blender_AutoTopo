"""Undo safety (item 2).

The crash report pinpoints the failure inside undo decode:
  memfile_undosys_step_decode -> BKE_scene_set_background -> access violation
That happens when the scene holds datablocks the undo snapshot never saw. The
pipeline finishes on a timer and builds the result with bpy.data.objects.new +
collection.objects.link, which adds the object without opening an undo step, so
the history and the scene disagree until the next undo walks the mismatch.

Background mode disables undo at startup but undo_push() re-enables it, which is
enough to prove the checkpoint exists and that undo/redo step over the created
object instead of into it.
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
    import inspect
    import bpy
    import Blender_AutoTopo
    from Blender_AutoTopo.ui import operators as ops
    from Blender_AutoTopo.ui.operators import _push_undo_checkpoint

    Blender_AutoTopo.register()
    print("=== undo safety test ===")

    # undo_push must be a no-op, not a crash, when undo is unavailable.
    _push_undo_checkpoint("probe")
    print("checkpoint is safe when undo is unavailable")

    # Enable undo the only way background mode allows.
    bpy.ops.ed.undo_push(message="baseline")
    base_objects = len(bpy.data.objects)
    print("baseline objects=%d meshes=%d" % (base_objects, len(bpy.data.meshes)))

    # Exactly what the timer does on completion: create, then checkpoint.
    me = bpy.data.meshes.new("undo_probe")
    me.from_pydata([(0, 0, 0), (1, 0, 0), (1, 1, 0)], [], [(0, 1, 2)])
    me.update()
    ob = bpy.data.objects.new("undo_probe", me)
    bpy.context.scene.collection.objects.link(ob)
    created = len(bpy.data.objects)
    assert created == base_objects + 1, created
    _push_undo_checkpoint("Retopology result")
    print("created + checkpointed objects=%d" % created)

    # The checkpoint must now top the history, so one undo returns to the
    # pre-creation state instead of decoding a snapshot missing the new object.
    bpy.ops.ed.undo()
    after_undo = len(bpy.data.objects)
    print("after undo objects=%d (expected %d)" % (after_undo, base_objects))
    assert after_undo == base_objects, "undo must step back cleanly"

    bpy.ops.ed.redo()
    after_redo = len(bpy.data.objects)
    print("after redo objects=%d" % after_redo)
    assert after_redo == created, after_redo

    # The handler must create exactly one object even with several scenes.
    src = inspect.getsource(ops._handle_pipeline_done)
    assert "mesh_data_to_blender(" in src
    create_pos = src.index("mesh_data_to_blender(")
    loop_pos = src.index("for scene in bpy.data.scenes:")
    assert create_pos < loop_pos, "output must be created once, before the loop"
    assert "_push_undo_checkpoint(" in src, "completion path must checkpoint"

    # Selection must not go through an operator from a timer callback.
    sel = inspect.getsource(ops._select_output)
    assert "select_all(" not in sel, "selection must use the data API"
    print("handler creates once, selects without an operator")

    Blender_AutoTopo.unregister()
    print("=== UNDO SAFETY TEST PASSED ===")


def test_undo_safety():
    import pytest
    pytest.importorskip("bpy", reason="requires Blender background mode")
    _run()


if __name__ == "__main__":
    _run()
