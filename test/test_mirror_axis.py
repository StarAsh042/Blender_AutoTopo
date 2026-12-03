"""Mirror-axis guard (item 1).

The mirror route uses Blender's own bmesh.ops.symmetrize on a bisected
positive half. That produces a strictly symmetric, closed mesh without
the hand-built seam welding that broke the model in manual testing.
"""
import os, sys, math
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
    from Blender_AutoTopology.utils.mesh_io import symmetrize_mesh_data

    Blender_AutoTopology.register()
    print("=== mirror axis test ===")

    # A real mesh from the scene, symmetrized on each axis.
    obj = bpy.context.active_object
    from Blender_AutoTopology.utils.mesh_io import blender_to_mesh_data
    full = blender_to_mesh_data(obj)
    full_v, full_f = full.n_verts, full.n_faces
    for axis in ("X", "Y", "Z"):
        sym = symmetrize_mesh_data(full, axis)
        assert sym.validate(), f"{axis}: symmetrized mesh invalid"
        assert sym.n_verts > 0 and sym.n_faces > 0
        # Strict symmetry: every vertex has a mirrored counterpart.
        idx = {"X":0,"Y":1,"Z":2}[axis]
        v = sym.vertices
        mirrored = v.copy()
        mirrored[:, idx] *= -1.0
        keys = set(map(tuple, __import__("numpy").round(v, 4)))
        hits = sum(1 for p in map(tuple, __import__("numpy").round(mirrored, 4)) if p in keys)
        ratio = hits / len(keys)
        assert ratio >= 0.99, f"{axis}: symmetry ratio {ratio:.3f}"
        # No degenerate faces.
        degenerate = sum(1 for f in sym.faces if len(set(int(i) for i in f)) < len(f))
        assert degenerate == 0, f"{axis}: {degenerate} degenerate faces"
        print(f"axis {axis}: {full_v}/{full_f} -> {sym.n_verts}/{sym.n_faces} sym={ratio:.3f}")

    props = bpy.context.scene.auto_topo
    assert props.mirror_axis == "NONE", props.mirror_axis
    assert props.mirror_space == "WORLD", props.mirror_space
    print("defaults: axis = %s, space = %s" % (props.mirror_axis, props.mirror_space))

    Blender_AutoTopology.unregister()
    print("=== MIRROR AXIS TEST PASSED ===")


def test_mirror_axis():
    import pytest
    pytest.importorskip("bpy", reason="requires Blender background mode")
    _run()


if __name__ == "__main__":
    _run()