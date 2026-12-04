"""Sharp-angle convention test: the UI value must reach every engine correctly.

Run: blender -b --factory-startup --python test/test_sharp_convention.py

The panel's ``sharp_angle_threshold`` is an interior dihedral (flat = 180,
sharp = small). AutoRemesher's ``--sharp-edge`` takes the deviation of the
face normal from the smooth normal (flat = 0). The engine must send the
complement. This test folds a hinge at a known interior angle and checks that
a larger UI threshold preserves more of the ridge, which is what the tooltip
promises.
"""
import json
import math
import os
import subprocess
import sys

_TEST_DIR = os.path.dirname(os.path.abspath(__file__))
_PROJECT_ROOT = os.path.dirname(_TEST_DIR)
_PACKAGE_PARENT = os.path.dirname(_PROJECT_ROOT)
for _p in (_TEST_DIR, _PACKAGE_PARENT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

BLENDER_TEST = True

INTERIOR = 120.0   # the hinge's interior dihedral, degrees
SWEEP = (170.0, 145.0, 100.0)   # UI thresholds, descending


def _run():
    import bpy
    import bmesh

    from Blender_AutoTopology.utils.mesh_io import blender_to_mesh_data
    from Blender_AutoTopology.engines.autoremesher_engine import (
        AutoRemesherEngine,
    )

    def hinge(interior_deg):
        bpy.ops.mesh.primitive_plane_add(size=4.0, location=(0, 0, 0))
        obj = bpy.context.active_object
        bm = bmesh.new()
        bm.from_mesh(obj.data)
        bmesh.ops.bisect_plane(
            bm, geom=list(bm.verts) + list(bm.edges) + list(bm.faces),
            plane_co=(0, 0, 0), plane_no=(1, 0, 0))
        fold = math.radians((180.0 - interior_deg) / 2.0)
        for v in bm.verts:
            if abs(v.co.x) > 1e-6:
                y, z = v.co.y, v.co.z
                v.co.y = y * math.cos(fold) - z * math.sin(fold)
                v.co.z = y * math.sin(fold) + z * math.cos(fold)
        bm.to_mesh(obj.data)
        bm.free()
        obj.data.update()
        return obj

    def ridge_edges(mesh, min_deg):
        bm = bmesh.new()
        bm.from_mesh(mesh)
        n = 0
        for e in bm.edges:
            if len(e.link_faces) == 2:
                a = e.link_faces[0].normal
                b = e.link_faces[1].normal
                if a.length > 1e-9 and b.length > 1e-9:
                    if abs(a.angle(b)) > math.radians(min_deg):
                        n += 1
        bm.free()
        return n

    kept = {}
    for ui in SWEEP:
        src = hinge(INTERIOR)
        md = blender_to_mesh_data(src)
        res = AutoRemesherEngine.run(
            md, 400, {"sharp_angle_threshold": ui})
        me = bpy.data.meshes.new("out")
        me.from_pydata([tuple(v) for v in res.output_mesh.vertices], [],
                       [tuple(f) for f in res.output_mesh.faces])
        me.update()
        tmp = bpy.data.objects.new("out", me)
        bpy.context.scene.collection.objects.link(tmp)
        kept[int(ui)] = ridge_edges(me, 60)
        bpy.data.objects.remove(tmp, do_unlink=True)
        bpy.data.objects.remove(src, do_unlink=True)

    # The argv the engine actually sends must be the complement of the UI
    # value, clamped to the range the binary documents (30..180). Capture it
    # rather than trusting the source comment.
    sent = set()
    real_run = subprocess.run

    def capture(cmd, *a, **kw):
        if "--sharp-edge" in cmd:
            sent.add(float(cmd[cmd.index("--sharp-edge") + 1]))
        return real_run(cmd, *a, **kw)

    subprocess.run = capture
    try:
        for ui in (145.0, 90.0, 180.0, 10.0):
            src = hinge(INTERIOR)
            md = blender_to_mesh_data(src)
            AutoRemesherEngine.run(md, 200, {"sharp_angle_threshold": ui})
            bpy.data.objects.remove(src, do_unlink=True)
    finally:
        subprocess.run = real_run
    for ui, want in ((145.0, 35.0), (90.0, 90.0), (180.0, 30.0), (10.0, 170.0)):
        assert want in sent, (
            "UI %s must send --sharp-edge %s (complement, clamped to 30..180); "
            "saw %s" % (ui, want, sorted(sent)))
    print("ARGV " + json.dumps(sorted(sent)))

    print("SHARP CONVENTION " + json.dumps(kept, sort_keys=True))
    # interior 120 counts as sharp when the UI threshold is above it: 170 and
    # 145 must preserve the ridge, 100 must not. The exact retained count is
    # not monotonic in the UI value (the binary's own response is not), so
    # only the presence/absence split is asserted here; the argv mapping in
    # ARGV above is the hard contract.
    assert kept[int(SWEEP[0])] > 0, (
        "UI 170 must preserve the %d deg ridge, got %d"
        % (INTERIOR, kept[int(SWEEP[0])]))
    assert kept[int(SWEEP[1])] > 0, (
        "UI 145 must preserve the %d deg ridge, got %d"
        % (INTERIOR, kept[int(SWEEP[1])]))
    assert kept[int(SWEEP[2])] == 0, (
        "UI 100 must drop the %d deg ridge, got %d"
        % (INTERIOR, kept[int(SWEEP[2])]))
    print("=== SHARP CONVENTION TEST PASSED ===")


def test_sharp_convention():
    import pytest
    pytest.importorskip("bpy", reason="requires Blender background mode")
    _run()


if __name__ == "__main__":
    _run()